#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

epsflashd: backs up, flashes and restores the Mazda EPS for the developer page, offroad only.

The page writes EpsFlashCommand ({"cmd": ..., "id": n}); this process takes it, runs the session in a
worker thread and publishes EpsFlashStatus (state, gates, identity, offers, progress, per-block CRC
and erase counts, the last log lines) at 2 Hz. While a session runs, EpsFlashSession is set: pandad
then holds the panda in ELM327 safety with power saving off instead of NO_OUTPUT, and hardwared does
not go onroad. EpsFlashLock (persistent) is set from the start of a flash or restore until the EPS
application reports the expected image again; while it is set, selfdrived refuses Mazda steering.

Gates, checked before every action and again before the erase is confirmed:
- offroad (deviceState.started false) and controls stopped (no card, controlsd or selfdrived in managerState);
- ignition on (pandaStates[0] ignitionLine or ignitionCan, which pandad reports raw, also in Force Offroad);
- the car battery (pandaStates[0].voltage, minimum over the last 10 s) above the action's threshold (session.py);
- a Mazda (CarParamsPersistent);
- once the session is set: the panda in ELM327 safety, so that pandad passes our sendcan;
- for a backup or an erase: the car's VIN known (CarParamsPersistent), so the backup is filed under this car;
- for anything that sends a security key: no key refused since the car was last off for KEY_REST_S.

Reading the EPS when the page opens is passive (session.identify_known): no programming session, no key.
The snapshot carries "t" (time.monotonic, shared by every process on the device): the page shows "Flasher not
running" when it goes stale. An error in the loop is published, never fatal to the process.
"""
import json
import os
import threading
import time
from collections import deque

import openpilot.cereal.messaging as messaging
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.system.eps_flash import session as S

COMMAND, STATUS, SESSION, LOCK = "EpsFlashCommand", "EpsFlashStatus", "EpsFlashSession", "EpsFlashLock"
CONTROL_PROCS = ("card", "controlsd", "selfdrived")
ELM327 = car.CarParams.SafetyModel.elm327
VOLTAGE_WINDOW_S = 10.0
KEY_REST_S = 600.0          # ignition off this long clears a key refusal (the EPS's attempt counter resets with it)
KEY_REFUSAL_MAX_AGE_S = 12 * 3600.0


def gate_problems(device_started: bool | None, panda: dict | None, running: set[str], volts: list[float], min_mv: int,
                  brand: str | None, need_elm327: bool, voltage_only: bool = False, vin_known: bool = True,
                  key_refused: bool = False) -> list[str]:
  """Pure: unmet conditions, in the words the page shows."""
  bad = []
  if not voltage_only:
    if device_started is None:
      bad.append("no deviceState")
    elif device_started:
      bad.append("onroad: going offroad")
    if not vin_known:
      bad.append("car not read yet: start the car once with the comma")
    if key_refused:
      bad.append("key refused: car off 10 min first")
    ctl = sorted(running & set(CONTROL_PROCS))
    if ctl:
      bad.append("controls running: " + ", ".join(ctl))
    if brand != "mazda":
      bad.append("not a Mazda (CarParamsPersistent)")
    if panda is None:
      bad.append("no panda")
    elif not panda["ignition"]:
      bad.append("ignition off")
    if need_elm327 and panda is not None and (panda["safety"] != ELM327 or panda["param"] != 1):
      bad.append("panda not in the flash safety mode yet")
  if not volts:
    bad.append("no battery voltage yet")
  elif min(volts) < min_mv:
    bad.append(f"battery {min(volts) / 1000:.2f} V, need {min_mv / 1000:.1f} V (engine running or a charger)")
  return bad


def interrupted(journal: dict | None) -> bool:
  return journal is not None and journal.get("phase") not in ("done", "aborted before erase")


PAGE_ACTIONS = ("identify", "backup", "install", "update", "restore_stock", "finish")


def resolve(action: str, journal: dict | None, identity: dict | None) -> str | None:
  """The page's action as the session step that does it. The page has two words for an unfinished unit,
  "finish install" and "restore stock"; which recovery runs is picked here from the journal:
  a refused first erase (lock bit, nothing erased) -> release; a refused later erase -> repair from the own dump;
  any other stop -> resume the journal's direction (finish) or rewrite the own dump (restore)."""
  j = journal or {}
  where = (identity or {}).get("where")
  in_boot = where == "boot" or (where is None and interrupted(j))
  if action in ("identify", "backup"):
    return action
  if action == "install":
    return "flash" if where == "app" else None
  if action == "update":
    return "update" if where == "app" else None
  if action == "finish":
    if in_boot and j.get("direction") in ("flash", "update") and not j.get("lock_refusal"):
      return "resume_" + j["direction"]
    return None
  if action == "restore_stock":
    if not in_boot:
      return "restore" if where == "app" else None
    return {"first": "release", "later": "repair"}.get(j.get("lock_refusal"), "resume_restore")
  return None


class Daemon:
  def __init__(self, params=None, sm=None, transport_factory=None, store_root=S.ROOT, patch_dirs=S.PATCH_DIRS):
    self.params = params or Params()
    self.sm = sm or messaging.SubMaster(["deviceState", "pandaStates", "managerState"])
    self.transport_factory = transport_factory or self._cereal_transport
    self.store_root, self.patch_dirs = store_root, patch_dirs
    self.volts: deque = deque()
    self.worker: threading.Thread | None = None
    self.status = S.Status()
    self.cancel_flag = threading.Event()
    self.identity: dict | None = None
    self.last_cmd_id = None
    self.result: dict | None = None
    self.action: str | None = None
    self.ign_off_since: float | None = None
    self.error: str | None = None

  @staticmethod
  def _cereal_transport():
    from openpilot.sunnypilot.system.eps_flash.canio import CerealTransport
    return CerealTransport()

  # ---- state from the bus
  def panda(self) -> dict | None:
    if self.sm.recv_frame.get("pandaStates", 0) == 0:
      return None
    ps = self.sm["pandaStates"]
    if not len(ps):
      return None
    p = ps[0]
    return {"ignition": bool(p.ignitionLine or p.ignitionCan), "safety": p.safetyModel, "param": p.safetyParam,
            "voltage": p.voltage}

  def _car_params(self):
    # the last fingerprint, kept across restarts; None before the car has ever been read
    try:
      cp = self.params.get("CarParamsPersistent")
      return messaging.log_from_bytes(cp, car.CarParams) if cp else None
    except Exception:
      return None

  def brand(self) -> str | None:
    cp = self._car_params()
    return cp.brand if cp is not None else None

  def vin(self) -> str | None:
    cp = self._car_params()
    return cp.carVin if cp is not None else None

  def vin_known(self) -> bool:
    return S.unit_key(self.vin()) != "unknown-vin"

  def key_refused(self) -> dict | None:
    return self.store().key_refusal()

  def running(self) -> set[str]:
    if self.sm.recv_frame.get("managerState", 0) == 0:
      return set()
    return {p.name for p in self.sm["managerState"].processes if p.running}

  def gates(self, min_mv: int, voltage_only: bool = False, keyed: bool = False) -> list[str]:
    started = self.sm["deviceState"].started if self.sm.recv_frame.get("deviceState", 0) else None
    return gate_problems(started, self.panda(), self.running(), [v for _, v in self.volts], min_mv, self.brand(),
                         need_elm327=self.params.get_bool(SESSION), voltage_only=voltage_only,
                         vin_known=self.vin_known(), key_refused=keyed and self.key_refused() is not None)

  def update(self):
    self.sm.update(0)
    p = self.panda()
    now = time.monotonic()
    if p is not None and self.sm.updated.get("pandaStates", False):
      self.volts.append((now, p["voltage"]))
    while self.volts and now - self.volts[0][0] > VOLTAGE_WINDOW_S:
      self.volts.popleft()
    # a refused key is forgotten once the car has been off long enough (or the refusal is old)
    if p is not None and not p["ignition"]:
      self.ign_off_since = now if self.ign_off_since is None else self.ign_off_since
    elif p is not None:
      self.ign_off_since = None
    refusal = self.key_refused()
    if refusal is not None:
      rested = self.ign_off_since is not None and now - self.ign_off_since >= KEY_REST_S
      old = time.time() - float(refusal.get("wall", 0)) >= KEY_REFUSAL_MAX_AGE_S  # noqa: TID251 wall clock: survives a reboot
      if rested or old:
        self.store().clear_key_refusal()
        cloudlog.warning("epsflashd: key refusal cleared (" + ("car off" if rested else "old") + ")")

  # ---- the session
  def store(self) -> S.Store:
    return S.Store(self.store_root, S.unit_key(self.vin()))

  def _wait_elm327(self, timeout_s=5.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
      p = self.panda()
      if p is not None and p["safety"] == ELM327 and p["param"] == 1:
        return True
      time.sleep(0.1)
    return False

  def _confirm(self, summary) -> bool:
    # the page's slider before the action was the one confirmation; the session still re-checks the gates here,
    # after its pre-flight and before the first erase, and "stop" up to this point means nothing is erased
    return not self.cancel_flag.is_set()

  def _run(self, action: str):
    store = self.store()
    prev = self.status.snapshot()
    if action == "identify":
      # a read is not an operation: "view log" keeps the last operation's, the read itself goes to read.log
      read_log = f"{store.logs}/read.log"
      try:
        if os.path.getsize(read_log) > 256 * 1024:
          os.replace(read_log, read_log + ".1")
      except OSError:
        pass
      self.status = S.Status(read_log)
      self.status.set(state="running", action=action, log=prev.get("log"), plain=prev.get("plain") or [],
                      steps=prev.get("steps") or [])
    else:
      log_path = f"{store.logs}/{time.strftime('%Y%m%d-%H%M%S')}_{action}.log"
      self.status = S.Status(log_path)
      self.status.set(state="running", action=action, log=log_path)
    ident = self.identity or {}
    self.status.set(from_boot=ident.get("where") == "boot" or (not ident and interrupted(store.journal())))
    self.result = None
    self.params.put_bool(SESSION, True)
    ctx = None
    try:
      if action != "identify" and self.key_refused() is not None:
        raise S.Abort("the EPS refused a key: switch the car off for 10 minutes, then try again")
      if action in ("backup", "install", "update", "restore_stock", "finish") and not self.vin_known():
        raise S.Abort("the car's VIN is not known yet: start the car once with the comma, then try again")
      if not self._wait_elm327():
        raise S.Abort("pandad did not put the panda in the flash safety mode (ELM327)")
      tr = self.transport_factory()
      ctx = S.Ctx(tr, store, self.status, S.load_patches(self.patch_dirs), self.gates, self._confirm,
                  self.cancel_flag.is_set, lambda on: self.params.put_bool(LOCK, on))
      step = resolve(action, store.journal(), self.identity)
      if step == "identify":
        out = {"ok": True, "msg": "read"}
      elif step == "backup":
        e = S.run_backup(ctx)
        out = {"ok": True, "msg": f"backup {e['ts']}: code {e['code_is']}"}
      elif step in ("flash", "restore", "update"):
        j = S.run_flash(ctx, step)
        out = {"ok": True, "msg": f"{step} done: {j['target_f188']}"}
      elif step in ("resume_flash", "resume_update", "resume_restore"):
        j = S.run_flash(ctx, step.split("_")[1], resume=True)
        out = {"ok": True, "msg": f"{step}: {j['target_f188']}"}
      elif step == "release":
        S.release_writ(ctx)
        out = {"ok": True, "msg": "released: the unchanged application runs"}
      elif step == "repair":
        j = S.repair_changed(ctx)
        out = {"ok": True, "msg": f"repaired {', '.join(j['repair'])} from the own dump: {j['target_f188']}"}
      else:
        raise S.Abort(f"nothing to do for {action}")
    except S.Abort as e:
      out = {"ok": False, "msg": str(e), "fatal": e.fatal}
    except Exception as e:
      cloudlog.exception("epsflashd")
      out = {"ok": False, "msg": f"{type(e).__name__}: {e}"}
    if not out["ok"]:
      self.status.set(failed_step=self.status.fail_running())
      nrc = S.key_refused(out["msg"])
      if nrc is not None:
        store.set_key_refusal({"nrc": nrc, "wall": time.time(), "action": action, "msg": out["msg"]})  # noqa: TID251
        self.status.plain("The EPS refused the key. Switch the car off for 10 minutes before trying again.")
      elif S.programming_refused(out["msg"]):
        self.status.plain("The EPS refused to start programming. Try with the engine off and a battery charger.")
      out["reason"] = "key" if nrc is not None else "programming" if S.programming_refused(out["msg"]) else \
        "panda" if "ELM327" in out["msg"] else "vin" if "VIN" in out["msg"] else None
    # read the EPS after every operation (and on "identify"): passive, what the page shows is what the unit holds now
    if ctx is not None and self.params.get_bool(SESSION):
      try:
        self.identity = S.identify_known(ctx, listen_s=1.0)
      except Exception:
        cloudlog.exception("epsflashd identify")
    self.params.put_bool(SESSION, False)
    self.status.line(("OK: " if out["ok"] else "FATAL: " if out.get("fatal") else "FAILED: ") + out["msg"])
    if not out["ok"]:
      self.status.plain("Stopped: nothing changed." if not out.get("fatal") else "Stopped after an erase.")
    self.status.set(state="done" if out["ok"] else "fatal" if out.get("fatal") else "failed", result=out, step="")
    self.status.close()
    self.result = out

  def handle(self, cmd: dict):
    c = cmd.get("cmd")
    busy = self.worker is not None and self.worker.is_alive()
    if c == "stop":
      self.cancel_flag.set()
    elif not busy and c in PAGE_ACTIONS:
      self.cancel_flag.clear()
      self.action = c
      self.worker = threading.Thread(target=self._run, args=(c,), daemon=True)
      self.worker.start()

  def snapshot(self) -> dict:
    busy = self.worker is not None and self.worker.is_alive()
    store = self.store()
    patches = S.load_patches(self.patch_dirs)
    d = self.status.snapshot()
    d["t"] = time.monotonic()
    d["error"] = self.error
    d["busy"] = busy
    d["gates_backup"] = self.gates(S.VOLTAGE_BACKUP_MV)
    d["gates_erase"] = self.gates(S.VOLTAGE_ERASE_MV, keyed=True)
    d["key_refused"] = self.key_refused() is not None
    v = [x for _, x in self.volts]
    d["battery_v"] = round(min(v) / 1000, 2) if v else None
    d["identity"] = self.identity
    j = store.journal()
    # a flash or restore that never reached "done" (cut, power loss, reboot): until the EPS is read, the page
    # assumes it sits in its boot and offers Resume / Restore only, never Flash
    d["interrupted"] = interrupted(j)
    ident = self.identity
    if ident is None and d["interrupted"]:
      ident = {"where": "boot", "f188": None, "assumed": True}
    d["offers"] = S.offers(ident, store, patches, hardware=True) if not busy else {}
    b = store.backups()
    d["backup"] = b[-1] if b else None
    d["backups"] = len(b)
    d["journal"] = j
    d["cycles"] = store.cycles()
    d["lock"] = self.params.get_bool(LOCK)
    d["dumps_dir"] = store.dumps
    return d

  def step(self):
    self.update()
    raw = self.params.get(COMMAND)
    if raw:
      self.params.remove(COMMAND)
      try:
        cmd = raw if isinstance(raw, dict) else json.loads(raw)
      except ValueError:
        cmd = {}
      if cmd.get("id") != self.last_cmd_id:
        self.last_cmd_id = cmd.get("id")
        self.handle(cmd)


def start(d: Daemon) -> None:
  d.params.put_bool(SESSION, False)
  if interrupted(d.store().journal()) and not d.params.get_bool(LOCK):
    d.params.put_bool(LOCK, True)       # the lock was lost (params reset): a unit may sit in its boot


def tick(d: Daemon, publish: bool) -> None:
  """One loop pass. An error is published for the page and logged; the process keeps running, so a session in its
  worker thread is never orphaned and EpsFlashSession is never left set by a dead daemon."""
  try:
    d.step()
    d.error = None
  except Exception as e:
    cloudlog.exception("epsflashd step")
    d.error = f"{type(e).__name__}: {e}"
  if publish:
    try:
      d.params.put(STATUS, d.snapshot())
    except Exception as e:
      cloudlog.exception("epsflashd snapshot")
      d.params.put(STATUS, {"t": time.monotonic(), "error": f"{type(e).__name__}: {e}", "busy": d.worker is not None
                            and d.worker.is_alive()})


def main():
  params = Params()
  params.put_bool(SESSION, False)       # first, before anything that can fail
  d = Daemon(params=params)
  rk = Ratekeeper(10, print_delay_threshold=None)
  try:
    start(d)
  except Exception:
    cloudlog.exception("epsflashd start")
  while True:
    tick(d, rk.frame % 5 == 0)
    rk.keep_time()


if __name__ == "__main__":
  main()
