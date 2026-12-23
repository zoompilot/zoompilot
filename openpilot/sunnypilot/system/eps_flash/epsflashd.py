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
- the engine (ENGINE_DATA 0x202 on bus 0, listen only): off for an erase; running, or a charger, for a backup;
- a Mazda (CarParamsPersistent);
- once the session is set: the panda in ELM327 safety, so that pandad passes our sendcan;
- for a backup or an erase: the car's VIN known (CarParamsPersistent), so the backup is filed under this car;
- for anything that sends a security key: no key refused since the car was last off for KEY_REST_S;
- for an erase from the running application (install, update, restore): the ignition came on with the engine off
  REST_S before it (or its bus gone quiet; CarWatch), and the engine has not run since. A recovery from the boot is
  exempt: it is already past the programming session.

While the page is open (EpsFlashPage fresh) epsflashd sets EpsFlashListen: pandad then keeps the CAN transceivers on
with the ignition off (safety unchanged, nothing is sent), so the bus going quiet is seen. Ignition, engine and bus
events go to logs/car.log, one line each, so a refusal can be read against what the car did.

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
from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
from openpilot.sunnypilot.system.eps_flash import session as S, view
from openpilot.sunnypilot.system.eps_flash.page import boot_clock, boot_id, eps_page_holds, PAGE
from openpilot.sunnypilot.system.race_probe.car import GEAR, Car

COMMAND, STATUS, SESSION, LOCK = "EpsFlashCommand", "EpsFlashStatus", "EpsFlashSession", "EpsFlashLock"
CONTROL_PROCS = ("card", "controlsd", "selfdrived")
ELM327 = car.CarParams.SafetyModel.elm327
VOLTAGE_WINDOW_S = 10.0
KEY_REST_S = 600.0          # ignition off this long clears a key refusal (the EPS's attempt counter resets with it)
KEY_REFUSAL_MAX_AGE_S = 12 * 3600.0
# ENGINE_DATA on bus 0 at 100 Hz, RPM big-endian 16 bit at 0.25 rpm/bit. 40 route starts of this car (2026-12-07):
# engine off reads 0.75 rpm, a running engine 500 rpm and up within 1.2 s of cranking.
ENGINE_ID, ENGINE_BUS = 0x202, 0
MIN_FREE_MB = 32.0    # before an erase: the journal, the counts and the log take well under 1 MB
COMMAND_MAX_AGE_S = 10.0    # a tap older than this is not run; params' writer can be seconds late (page.FRESH_S)
ALERTS_EVERY_S = 5.0        # the home screen's alerts
FLUSH_EVERY_S = 30.0        # what the disk refused is offered to it again
SPEED_WAIT_S = 3.0    # for the speed frame asked for right before the EPS enters its boot
DRIVE_FRESH_S = 3.0   # gear and speed (race_probe.car): the can socket keeps 1 batch in 10, a gear frame about 1/s
ENGINE_RUNNING_RPM = 300.0
ENGINE_FRESH_S = 1.0
SESSION_BATCHES = 8       # can messages looked at a pass during a session: 16 ms and more of the bus, ENGINE_DATA comes every 10
LISTEN = "EpsFlashListen"
# The rest before an erase from the application: the ignition comes on with the engine off REST_S before it. The
# EPS judges each ignition cycle. The owner's car, 2026-12-15: the ignition on 14 s after the engine stopped and the
# programming session asked 159 s after the stop was refused (NRC 0x22); off 3 s and on again 211 s after the stop,
# asked at 237 s, accepted. Either the ignition-on or a time between 160 and 237 s decides: REST_S covers both.
# The bus quiet for BUS_QUIET_S (the modules asleep) before the ignition-on also counts when QUIET_ENDS_REST; not yet
# proven on a car: car.log records both, so the next installs tell.
REST_S = 240.0
BUS_QUIET_S = 5.0
QUIET_ENDS_REST = True
# The EPS answers only with the ignition on, so the read the page asks for when it opens fails with the car off. While
# the page is open, the EPS is read again by itself AUTO_READ_AFTER_S after the ignition comes on (the EPS up), and
# every AUTO_READ_EVERY_S while it gives no answer.
AUTO_READ_AFTER_S = 2.0
AUTO_READ_EVERY_S = 15.0
LOG_MAX = 256 * 1024        # car.log and read.log roll over to .1 past this
# the car watch's record across restarts (CarWatch)
WATCH_FILE = "car_watch.json"
WATCH_BEAT_S = 10.0
WATCH_GAP_S = 30.0
WATCH_MAX_AGE_S = 7 * 24 * 3600.0
WATCH_BEAT_OFF_MAX_S = 3600.0   # no heartbeat once the engine has been off this long: the rest is long done
# With the ignition off and no rest known (a fresh start of this process, a comma update), the panda listens to the
# bus PROBE_LISTEN_S out of every PROBE_EVERY_S without the page, until the bus is seen asleep: a car parked a while
# needs no wait, and nobody has to open the page with the car off first.
PROBE_LISTEN_S = 15.0
PROBE_EVERY_S = 60.0
BOOT_RESUME_S = 300.0           # later than this after the boot, the car may have been driven unwatched (onroad)


def gate_problems(device_started: bool | None, panda: dict | None, running: set[str], volts: list[float], min_mv: int,
                  brand: str | None, need_elm327: bool, voltage_only: bool = False, vin_known: bool = True,
                  key_refused: bool = False, engine: bool | None = None, engine_need: str | None = None,
                  rest: str | None = "") -> list[str]:
  """Pure: unmet conditions, in the words the page shows. engine: True running, False off, None not seen.
  engine_need: "off" (an erase), "on_or_charger" (a backup) or None (no engine condition).
  rest (an erase from the application; "" not checked): CarWatch.rest_problem, None when rested. Only advice: the
  EPS itself says whether it is ready (it accepts or refuses 10 02, and a refusal changes nothing), so a rest not
  seen does not block; the page shows how to get it ready after a refusal."""
  bad = []
  if not voltage_only:
    if device_started is None:
      bad.append("no deviceState")
    elif device_started:
      bad.append("onroad: going offroad")
    if not vin_known:
      bad.append("car not read yet: start the car once with the comma")
    if key_refused:
      bad.append("key refused: ignition off 10 min first")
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
    ign = panda is not None and panda["ignition"]
    if engine_need == "off" and S.ERASE_NEEDS_ENGINE_OFF and ign:
      if engine is None:
        bad.append(S.NO_ENGINE)
      elif engine:
        bad.append("engine running: switch the engine off" if rest == "" else
                   f"engine running: switch it off, then {REST_S / 60:.0f} min")
    if engine_need == "on_or_charger" and ign and not engine and (not volts or min(volts) < S.CHARGER_MV):
      bad.append("engine off: start the engine (or a charger)")
  if not volts:
    bad.append("no battery voltage yet")
  elif min(volts) < min_mv:
    how = "charger on" if engine_need == "off" else "engine running or a charger"
    bad.append(f"battery {min(volts) / 1000:.2f} V, need {min_mv / 1000:.1f} V ({how})")
  return bad


def rotate(path: str, max_bytes: int = LOG_MAX) -> None:
  """A log past max_bytes becomes path.1 (the one before is dropped)."""
  try:
    if os.path.getsize(path) > max_bytes:
      os.replace(path, path + ".1")
  except OSError:
    pass


def interrupted(journal: dict | None) -> bool:
  return journal is not None and journal.get("phase") not in ("done", "released", "aborted before erase")


PAGE_ACTIONS = ("identify", "check", "backup", "install", "update", "restore_stock", "finish")
WRITES_EPS = ("install", "update", "restore_stock", "finish")      # page actions that can change the EPS image


def resolve(action: str, journal: dict | None, identity: dict | None) -> str | None:
  """The page's action as the session step that does it. The page has two words for an unfinished unit,
  "finish install" (the journal's own direction, session.finishable) and "restore stock" (session.recover: the unit's CRCs decide)."""
  j = journal or {}
  where = (identity or {}).get("where")
  if action == "restore_stock" and where == "none" and S.recoverable(j):
    return "recover_restore"
  in_boot = where == "boot" or (where is None and interrupted(j))
  if action in ("identify", "backup"):
    return action
  if action == "check":
    return "check" if where == "app" else None
  if action == "install":
    return "flash" if where == "app" else None
  if action == "update":
    return "update" if where == "app" else None
  if action == "finish":
    if in_boot and j.get("direction") in ("flash", "update") and not S.refusal(j):
      return "resume_" + j["direction"]
    return None
  if action == "restore_stock":
    if not in_boot:
      return "restore" if where == "app" else None
    return "recover"
  return None


class CarWatch:
  """Ignition, engine and bus 0, fed once a loop: the one record of them (the rest gate, the key rest, the refusal
  hint). The rest: the ignition comes on with the engine off REST_S before it (or the bus seen quiet, the modules
  asleep, since the engine stopped), and the engine does not run in that ignition cycle. Waiting with the ignition on
  counts toward REST_S, but an ignition that came on early needs switching off and on again (rest_problem "cycle").
  With the ignition off the engine is off (a push button start: the engine stops only with the ignition, or in i-stop
  while driving). Bus silence only counts while the panda listens (power save off): with the transceivers off nothing
  is heard.

  The watch is kept in a file (path) so a restart of this process, or of the comma, does not lose the time: the comma
  shuts itself down with the car off and its battery under 11.8 V, and the ignition then boots it; leaving the page
  goes onroad, where this process does not run. A record is taken up again only when it can be trusted: this process
  back within WATCH_GAP_S of its last write, or the comma booted after it (it was off, so the car was) and this
  process started within BOOT_RESUME_S of the boot. Otherwise the engine counts as off from now."""

  def __init__(self, log=None, path: str | None = None, wall_offset: float | None = None):
    """path: the record kept across restarts (None: memory only). wall_offset: the wall clock minus the monotonic
    clock the feed uses, so offset + t is wall time and the offset itself is when the comma booted."""
    self.log = log or (lambda msg: None)
    self.path = path
    self.wall_offset = time.time() - time.monotonic() if wall_offset is None else wall_offset  # noqa: TID251
    self.saved_at: float | None = None
    self.ign: bool | None = None
    self.off_since: float | None = None     # the ignition, for the key rest
    self.on_since: float | None = None
    self.engine_on = False
    self.engine_off_since: float | None = None   # None while the engine runs
    self.quiet = False                      # the bus seen quiet since the engine stopped
    self.engine_ran = False                 # the engine ran since the ignition came on (the refusal hint)
    self.on_engine_off_s: float | None = None   # the engine off this long when the ignition came on (None: not seen)
    self.on_quiet = False                   # the bus seen quiet before the ignition came on
    self.listen_since: float | None = None
    self.last_frame: float | None = None    # the last bus 0 frame heard while listening in this off period
    self.quiet_after_s: float | None = None

  def awake(self, now: float) -> bool:
    return self.listen_since is not None and self.last_frame is not None and now - self.last_frame < BUS_QUIET_S

  def bus(self) -> str:
    """"asleep", "awake" or "unknown" (not listening), for the page while the car is off."""
    if self.quiet_after_s is not None:
      return "asleep"
    return "awake" if self.listen_since is not None else "unknown"

  def off_s(self, now: float) -> float | None:
    return now - self.off_since if self.ign is False and self.off_since is not None else None

  def on_s(self, now: float) -> float | None:
    return now - self.on_since if self.ign and self.on_since is not None else None

  def engine_off_s(self, now: float) -> float | None:
    return now - self.engine_off_since if self.engine_off_since is not None else None

  def rest_due(self, now: float) -> bool:
    """The engine has rested: the ignition may come on."""
    off = self.engine_off_s(now)
    return off is not None and (off >= REST_S or (QUIET_ENDS_REST and self.quiet))

  def rested(self, now: float) -> bool:
    """This ignition cycle began after the rest, and the engine has not run in it."""
    return bool(self.ign) and not self.engine_ran and not self.engine_on and self.on_engine_off_s is not None and \
      (self.on_engine_off_s >= REST_S or (QUIET_ENDS_REST and self.on_quiet))

  def rest_problem(self, now: float) -> str | None:
    """None, "running", "wait" (the engine off under REST_S), "cycle" (rested, but the ignition came on early) or
    "unknown" (on, the engine off, but the ignition came on before the watch: a comma restart with the car parked)."""
    if self.rested(now):
      return None
    if self.engine_on or self.engine_off_since is None:
      return "running"
    if self.ign and self.on_engine_off_s is None and not self.engine_ran:
      return "unknown"
    return "cycle" if self.rest_due(now) else "wait"

  def _ignition_on(self, now: float, engine_off_s: float | None, quiet: bool) -> None:
    self.on_engine_off_s, self.on_quiet = engine_off_s, quiet

  def wants_listen(self, now: float) -> bool:
    """The bus check without the page: the ignition off, no rest known yet, a PROBE_LISTEN_S slice of the minute."""
    if self.ign is not False or self.off_since is None or self.quiet or self.rest_due(now):
      return False
    return (now - self.off_since) % PROBE_EVERY_S < PROBE_LISTEN_S

  def _engine(self, now: float, on: bool) -> None:
    if on == self.engine_on and (on or self.engine_off_since is not None):
      return
    if on:
      self.log("engine started")
      self.engine_off_since, self.quiet, self.engine_ran = None, False, True
    else:
      if self.engine_on:
        self.log("engine stopped")
      self.engine_off_since = now
    self.engine_on = on
    self._save(now)

  def feed(self, now: float, ign: bool | None, engine: bool | None, frames: int, power_save: bool | None) -> None:
    if ign is None:
      return
    if self.ign is None:
      self.ign = ign
      self.off_since, self.on_since = (None, now) if ign else (now, None)
      if not self._resume(now, ign):
        self.engine_off_since = None if ign and engine else now
        self.engine_on = self.engine_ran = bool(ign and engine)
        self._ignition_on(now, None, False)      # on at start: its ignition-on not seen
        self.log("watching: ignition " + ("on" if ign else "off") + (", engine running" if self.engine_on else
                                                                    ", engine off from now"))
      self._save(now)
    elif ign != self.ign:
      self.ign = ign
      if ign:
        self.on_since, self.engine_ran = now, False
        self._ignition_on(now, self.engine_off_s(now) or 0.0, self.quiet)
        self.log(f"ignition on, engine off {self.on_engine_off_s:.0f} s" + (", bus was quiet" if self.on_quiet else "") +
                 ": " + ("rested" if self.rested(now) else "NOT rested"))
      else:
        self.log("ignition off" + (", engine ran this cycle" if self.engine_ran else ""))
        self.off_since, self.on_since = now, None
        self.listen_since, self.last_frame, self.quiet_after_s = None, None, None
        self._engine(now, False)
        self.engine_ran = False
      self._save(now)
    self._beat(now)
    if self.ign:
      if engine is not None:
        self._engine(now, engine)
      return
    # off: listen for the bus going quiet
    if power_save is False:
      if self.listen_since is None:
        self.listen_since = now
        self.log(f"listening to the bus {now - self.off_since:.0f} s after off")
    elif self.listen_since is not None:
      # frames missed while deaf: a later listen counts silence from its own start
      self.listen_since, self.last_frame = None, None
      self.log("stopped listening to the bus")
    if self.listen_since is None or self.quiet_after_s is not None:
      return
    if frames:
      self.last_frame = now
    since = self.last_frame if self.last_frame is not None else self.listen_since
    if now - since >= BUS_QUIET_S:
      self.quiet_after_s, self.quiet = round(since - self.off_since, 1), True
      self.log(f"bus quiet {self.quiet_after_s:.0f} s after off" if self.last_frame is not None else
               f"bus already quiet when listening began, {self.listen_since - self.off_since:.0f} s after off")
      self._save(now)

  # ---- the record across restarts
  def _wall(self, t: float) -> float:
    return self.wall_offset + t

  def _save(self, now: float) -> None:
    if self.path is None or self.ign is None:
      return
    since = self.on_since if self.ign else self.off_since
    eoff = self.engine_off_since
    rec = {"ign": self.ign, "since": self._wall(since if since is not None else now), "seen": self._wall(now),
           "engine_off_since": self._wall(eoff) if eoff is not None else None, "quiet": self.quiet,
           "engine_ran": self.engine_ran, "on_engine_off_s": self.on_engine_off_s, "on_quiet": self.on_quiet}
    self.saved_at = now
    try:
      os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
      tmp = self.path + ".tmp"
      with open(tmp, "w") as f:
        json.dump(rec, f)
      os.replace(tmp, self.path)
    except OSError:
      cloudlog.exception("epsflashd: car watch not saved")

  def _beat(self, now: float) -> None:
    if self.saved_at is not None and now - self.saved_at < WATCH_BEAT_S:
      return
    off = self.engine_off_s(now)
    if off is None or off < WATCH_BEAT_OFF_MAX_S:
      self._save(now)

  def _load(self) -> dict | None:
    if self.path is None:
      return None
    try:
      with open(self.path) as f:
        rec = json.load(f)
      return rec if isinstance(rec, dict) and isinstance(rec.get("ign"), bool) else None
    except S.UNREADABLE:
      return None

  def _resume(self, now: float, ign: bool) -> bool:
    """At the first feed: take up the record a restart left, where it can be trusted. True when it was."""
    rec = self._load()
    if rec is None:
      return False
    try:
      since, seen = float(rec["since"]), float(rec["seen"])
      eoff = float(rec["engine_off_since"]) if rec.get("engine_off_since") is not None else None
    except (KeyError, TypeError, ValueError):
      return False
    wall, boot = self._wall(now), self.wall_offset
    gap = wall - seen
    if not (0 <= seen - since <= WATCH_MAX_AGE_S and 0 <= gap <= WATCH_MAX_AGE_S) or \
       (eoff is not None and not 0 <= seen - eoff <= WATCH_MAX_AGE_S):
      return False            # a clock that moved: trust nothing
    if gap <= WATCH_GAP_S:
      how = f"record {gap:.0f} s old"
    elif boot > seen and wall - boot <= BOOT_RESUME_S:
      # the comma was off, so the car was: the engine stopped by the boot at the latest. Later than that the car may
      # have been driven (the comma boots on the ignition, this process waits for offroad): the bus check finds out
      how, eoff = f"comma booted {wall - boot:.0f} s ago", boot if eoff is None else eoff
    else:
      return False            # the engine may have run while nobody watched
    self.engine_off_since = now - (wall - eoff) if eoff is not None else None
    self.engine_on = eoff is None
    self.quiet = bool(rec.get("quiet")) and eoff is not None
    if rec["ign"] == ign:
      if ign:
        self.on_since, self.engine_ran = now - (wall - since), bool(rec.get("engine_ran"))
        on_off = rec.get("on_engine_off_s")
        self._ignition_on(now, float(on_off) if on_off is not None else None, bool(rec.get("on_quiet")))
      else:
        self.off_since = now - (wall - since)
    elif ign:
      # the ignition came on unseen: by the boot (the panda powers the comma up on it), or after the last record
      edge = boot if boot > seen else seen
      self._ignition_on(now, max(edge - eoff, 0.0) if eoff is not None else 0.0, self.quiet)
      self.engine_ran = False
    state = "running" if eoff is None else f"off {wall - eoff:.0f} s" + (", bus was quiet" if self.quiet else "")
    if ign:
      state += f", {self.on_engine_off_s:.0f} s when the ignition came on" if self.on_engine_off_s is not None else \
        ", the ignition on before the watch"
    self.log(f"watching: ignition {'on' if ign else 'off'}, engine {state} ({how}): " +
             ("rested" if self.rested(now) else "NOT rested"))
    return True


class Daemon:
  def __init__(self, params=None, sm=None, transport_factory=None, store_root=S.ROOT, patch_dirs=S.PATCH_DIRS):
    self.params = params or Params()
    self.sm = sm or messaging.SubMaster(["deviceState", "pandaStates", "managerState", "can"])
    self.transport_factory = transport_factory or self._cereal_transport
    self.store_root, self.patch_dirs = store_root, patch_dirs
    self.volts: deque = deque()
    self.worker: threading.Thread | None = None
    self.status = S.Status()
    self.cancel_flag = threading.Event()
    self.identity: dict | None = None
    self.parked = False
    self.flush_at = 0.0
    self.alerts_at = 0.0
    self.alerted: dict[str, str | None] = {}        # what each home screen alert says now
    self.disk_errors: dict[str, str] = {}
    self.last_cmd_id = None
    self.result: dict | None = None
    self.action: str | None = None
    self.rom: str | None = None       # "R": the command asked for V6 ({"cmd": "update", "rom": "R"})
    self.build: int | None = None     # the command named a release by its build (session.COMMANDED); never on the page
    self.bad_ask: str | None = None   # why the command names no image a car may get: refused before any frame
    self.error: str | None = None
    self.rpm: tuple[float, float] | None = None     # (monotonic, rpm) of the last ENGINE_DATA
    self.kph: tuple[float, float] | None = None       # the speed in the same frame
    self.car = Car(DRIVE_FRESH_S)                   # gear and speed, for the page to close out of park
    self.can_sock = None                            # every can message, while a session runs
    self.rx0: int | None = None                     # the panda's bus 0 receive count, for the frames since
    self.watch = CarWatch(self._car_log, path=os.path.join(store_root, WATCH_FILE))
    self.listening = False
    self.auto_read_at: float | None = None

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
            "voltage": p.voltage, "power_save": bool(getattr(p, "powerSaveEnabled", True)),
            "rx0": getattr(getattr(p, "canState0", None), "totalRxCnt", None)}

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

  def unit(self) -> str:
    """The store's key: the VIN, or the dongle id once a fingerprint has run on a car that sends no VIN."""
    cp = self._car_params()
    if cp is None:
      return "unknown-vin"
    return S.unit_key(cp.carVin, self.params.get("DongleId"))

  def vin_known(self) -> bool:
    return self.unit() != "unknown-vin"

  def key_refused(self) -> dict | None:
    return self.store().key_refusal()

  def engine(self) -> bool | None:
    """True running, False off, None when ENGINE_DATA has not been seen in the last ENGINE_FRESH_S."""
    if self.rpm is None or time.monotonic() - self.rpm[0] > ENGINE_FRESH_S:
      return None
    return self.rpm[1] > ENGINE_RUNNING_RPM

  def standstill(self) -> str | None:
    """None at speed 0, "moving", or "absent": ENGINE_DATA's SPEED (0x202, bus 0, from the engine computer, so it is there
    with the engine off and with the EPS in its boot; the erase gates already need this frame for the engine), read from a
    frame that arrives after the call. The main loop keeps feeding it while a session runs."""
    t0 = time.monotonic()
    while time.monotonic() - t0 < SPEED_WAIT_S:
      kph = self.kph
      if kph is not None and kph[0] > t0:
        return "moving" if kph[1] > 0.0 else None
      time.sleep(0.02)
    return "absent"

  def running(self) -> set[str]:
    if self.sm.recv_frame.get("managerState", 0) == 0:
      return set()
    return {p.name for p in self.sm["managerState"].processes if p.running}

  def _from_boot(self) -> bool:
    ident = self.identity or {}
    return ident.get("where") == "boot" or (not ident and interrupted(self.store().journal()))

  def gates(self, min_mv: int, voltage_only: bool = False, keyed: bool = False) -> list[str]:
    # the session asks by threshold: the erase threshold is an erase (engine off), any other a backup
    started = self.sm["deviceState"].started if self.sm.recv_frame.get("deviceState", 0) else None
    need = None if voltage_only else "off" if min_mv == S.VOLTAGE_ERASE_MV else "on_or_charger"
    # the rest and a clean ignition cycle are asked of an erase from the application; a unit in its boot is past them
    rest = need == "off" and not self._from_boot()
    bad = gate_problems(started, self.panda(), self.running(), [v for _, v in self.volts], min_mv, self.brand(),
                        need_elm327=self.params.get_bool(SESSION), voltage_only=voltage_only,
                        vin_known=self.vin_known(), key_refused=keyed and self.key_refused() is not None,
                        engine=self.engine(), engine_need=need,
                        rest=self.watch.rest_problem(time.monotonic()) if rest else "")
    if need == "off" and self.kph is not None and time.monotonic() - self.kph[0] <= ENGINE_FRESH_S and self.kph[1] > 0.0:
      bad.append("car moving")
    if need == "off":
      try:
        free = self.store().free_mb()
      except OSError:
        free = 0.0
      if free < MIN_FREE_MB:
        bad.append(f"storage full: {free:.0f} MB free, need {MIN_FREE_MB:.0f} MB")
    if need == "off" and self._refused_this_ignition():
      bad.append("erase refused: ignition off and on first")      # one try per ignition cycle
    return bad

  def _refused_this_ignition(self) -> bool:
    """The car watch keeps the time of the ignition-on across restarts of this process (CarWatch); where it could not
    be trusted the ignition counts as new, and the EPS has been through its own reset then (the boot's S3)."""
    at, on = (self.store().journal() or {}).get("refused_on"), self.watch.on_since
    return isinstance(at, (int, float)) and on is not None and abs(self.watch._wall(on) - at) < 5.0

  def _car_log(self, msg: str) -> None:
    cloudlog.info("epsflashd car: " + msg)
    if not self.vin_known():
      return
    path = os.path.join(self.store().logs, "car.log")
    rotate(path)
    try:
      with open(path, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
      cloudlog.exception("epsflashd car.log")

  def _listen(self, now: float) -> None:
    # pandad keeps the transceivers on with the ignition off while this is set: with the page open, or for the car
    # watch's short bus check
    want = eps_page_holds(self.params.get(PAGE), now) or self.watch.wants_listen(now)
    if want != self.listening:
      self.params.put_bool(LISTEN, want)
      self.listening = want

  def _can(self) -> list:
    """The bus since about 10 ms ago. The SubMaster keeps the last message only: 10 ms of it, but 2 ms during a session
    (pandad.cc), which most frames are not in, so then the last SESSION_BATCHES are read."""
    frames = list(self.sm["can"]) if self.sm.updated.get("can", False) else []
    if self.worker is None or not self.worker.is_alive():
      self.can_sock = None
      return frames
    if self.can_sock is None:
      self.can_sock = messaging.sub_sock("can")
    for raw in messaging.drain_sock_raw(self.can_sock)[-SESSION_BATCHES:]:
      frames += messaging.log_from_bytes(raw).can
    return frames

  def update(self):
    self.sm.update(0)
    p = self.panda()
    now = time.monotonic()
    if p is not None and self.sm.updated.get("pandaStates", False):
      self.volts.append((now, p["voltage"]))
    while self.volts and now - self.volts[0][0] > VOLTAGE_WINDOW_S:
      self.volts.popleft()
    for c in self._can():
      if c.src == ENGINE_BUS and c.address in (ENGINE_ID, GEAR):
        self.car.update(now, c.address, bytes(c.dat))
        if c.address == ENGINE_ID and len(c.dat) >= 2:
          self.rpm = (now, ((c.dat[0] << 8) | c.dat[1]) * 0.25)
        if c.address == ENGINE_ID and len(c.dat) >= 4:
          self.kph = (now, ((c.dat[2] << 8) | c.dat[3]) * 0.01)
    # bus 0 frames from the panda's own count: the can socket here keeps only its latest batch (1 in 10)
    rx0 = p["rx0"] if p is not None else None
    frames = (rx0 - self.rx0) & 0xFFFFFFFF if rx0 is not None and self.rx0 is not None else 0
    self.rx0 = rx0
    self._listen(now)
    self.watch.feed(now, p["ignition"] if p is not None else None, self.engine(), frames,
                    p["power_save"] if p is not None else None)
    self._auto_read(now)

  def _forget_key(self, now: float) -> None:
    """A refused key is forgotten once the car has been off long enough (or the refusal is old)."""
    refusal = self.key_refused()
    if refusal is not None:
      off_s = self.watch.off_s(now)
      rested = off_s is not None and off_s >= KEY_REST_S
      old = time.time() - float(refusal.get("wall", 0)) >= KEY_REFUSAL_MAX_AGE_S  # noqa: TID251 wall clock: survives a reboot
      if rested or old:
        how = self.store().clear_key_refusal()
        cloudlog.warning("epsflashd: key refusal cleared (" + ("car off" if rested else "old") + "): " + how)

  def _disk(self, job, *args) -> None:
    """Housekeeping of the loop that needs the disk. A disk that fails must not keep the page's commands from being read: said once."""
    try:
      job(*args)
      self.disk_errors.pop(job.__name__, None)
    except OSError as e:
      if self.disk_errors.get(job.__name__) != str(e):
        self.disk_errors[job.__name__] = str(e)
        cloudlog.exception(f"epsflashd {job.__name__}")

  def _auto_read(self, now: float) -> None:
    """Read the EPS by itself while the page is open, the ignition on and the EPS not answering yet."""
    on = self.watch.on_s(now)
    # the probe listens only with the ignition off, so with it on, listening is the page
    if not self.listening or on is None or on < AUTO_READ_AFTER_S:
      return
    if (self.identity or {}).get("where") in ("app", "boot"):
      return
    if self.worker is not None and self.worker.is_alive():
      return
    # once per ignition-on, then every AUTO_READ_EVERY_S
    first = self.auto_read_at is None or self.auto_read_at < now - on
    if not first and now - self.auto_read_at < AUTO_READ_EVERY_S:
      return
    self.auto_read_at = now
    self._car_log("ignition on, EPS not read: reading it")
    self.handle({"cmd": "identify"})

  # ---- the session
  def store(self) -> S.Store:
    return S.Store(self.store_root, self.unit())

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
    """The worker. Whatever happens in it, the page gets an end: a job that died must not look like one that runs."""
    try:
      self._operate(action)
    except Exception as e:
      cloudlog.exception("epsflashd worker")
      fatal = bool(self.status.snapshot().get("erased"))
      self.result = {"ok": False, "msg": f"{type(e).__name__}: {e}", "fatal": fatal}
      self.params.put_bool(SESSION, False)
      self.status.set(state="fatal" if fatal else "failed", result=self.result, step="")

  def _operate(self, action: str):
    store = self.store()
    prev = self.status.snapshot()
    if action == "identify":
      # a read is not an operation: "view log" keeps the last operation's, the read itself goes to read.log
      read_log = f"{store.logs}/read.log"
      rotate(read_log)
      self.status = S.Status(read_log)
      self.status.set(state="running", action=action, log=prev.get("log"), plain=prev.get("plain") or [],
                      steps=prev.get("steps") or [], op=prev.get("op"), op_started=prev.get("op_started"))
    else:
      log_path = f"{store.logs}/{time.strftime('%Y%m%d-%H%M%S')}_{action}.log"
      self.status = S.Status(log_path)
      self.status.set(state="running", action=action, log=log_path, op=action,
                      op_at=time.monotonic(), op_started=time.time())  # noqa: TID251  (wall time, for the log page's date)
    ident = self.identity or {}
    # a unit in its boot, or one recovered through its start-up window: no stop once it runs
    self.status.set(from_boot=ident.get("where") == "boot" or (not ident and interrupted(store.journal())) or
                    resolve(action, store.journal(), self.identity) == "recover_restore")
    self.result = None
    self.params.put_bool(SESSION, True)
    ctx = None
    try:
      if self.bad_ask is not None:
        raise S.Abort(self.bad_ask, reason="image")
      if action != "identify" and self.key_refused() is not None:
        raise S.Abort("the EPS refused a key: ignition off for 10 minutes, then try again", reason="rest")
      if action in ("backup", "install", "update", "restore_stock", "finish") and not self.vin_known():
        raise S.Abort("the car's VIN is not known yet: start the car once with the comma, then try again", reason="vin")
      if not self._wait_elm327():
        raise S.Abort("pandad did not put the panda in the flash safety mode (ELM327)", reason="panda")
      tr = self.transport_factory()
      ctx = S.Ctx(tr, store, self.status, S.load_patches(self.patch_dirs), self.gates, self._confirm,
                  self.cancel_flag.is_set, lambda on: self.params.put_bool(LOCK, on), standstill=self.standstill,
                  parked=self.parked, was_locked=self.params.get_bool(LOCK))
      step = resolve(action, store.journal(), self.identity)
      if step == "identify":
        out = {"ok": True, "msg": "read"}
      elif step == "check":
        out = {"ok": True, "msg": f"checked: {S.check_running(ctx)['image']}"}
      elif step == "backup":
        e = S.run_backup(ctx)
        out = {"ok": True, "msg": f"backup {e['ts']}: code {e['code_is']}"}
      elif step in ("flash", "restore", "update"):
        j = S.run_flash(ctx, step, **({"rom": self.rom} if self.rom is not None and step == "update" else {}),
                        **({"build": self.build} if self.build is not None else {}))
        out = {"ok": True, "msg": f"{step} done: {j['target_f188']}"}
      elif step in ("resume_flash", "resume_update"):
        j = S.run_flash(ctx, step.split("_")[1], resume=True)
        out = {"ok": True, "msg": f"{step}: {j['target_f188']}"}
      elif step == "recover_restore":
        j = S.recover_and_resume(ctx)
        out = {"ok": True, "msg": f"recovered through the start-up window and restored: {j['target_f188']}"}
      elif step == "recover":
        j = S.recover(ctx)
        out = {"ok": True, "msg": "released: the unchanged application runs" if j["phase"] in ("released", "releasing") else
               f"{j['what']}: {j['target_f188']}"}
      else:
        raise S.Abort(f"nothing to do for {action}", reason="changed")
    except S.Abort as e:
      out = {"ok": False, "msg": str(e), "fatal": e.fatal, "reason": S.reason_of(e), "gates": e.gates}
    except Exception as e:
      cloudlog.exception("epsflashd")
      out = {"ok": False, "msg": f"{type(e).__name__}: {e}", "reason": S.reason_of(e)}
    erased = bool(self.status.snapshot().get("erased"))
    if not out["ok"]:
      out["fatal"] = bool(out.get("fatal")) or erased
    j = store.journal()
    if out.get("fatal") and erased and S.refusal(j) and self.watch.on_since is not None:
      store.keep_journal({**(j or {}), "refused_on": self.watch._wall(self.watch.on_since)})      # outlives this process
    if not out["ok"]:
      self.status.set(failed_step=self.status.fail_running())
      if out["reason"] == "key":
        store.set_key_refusal({"wall": time.time(), "action": action, "msg": out["msg"]})  # noqa: TID251
        self.status.plain("The EPS refused the key. Ignition off for 10 min, then try again.")
      elif out["reason"] == "programming":
        out["context"] = self._refusal_context(ctx)
        self.status.line("refusal context: " + json.dumps(out["context"], default=str))
        if self.watch.rest_problem(time.monotonic()) is not None:
          out["hint"] = "cycle"
          self.status.plain(f"The EPS is not ready. Engine off {REST_S / 60:.0f} min, then ignition off and on " +
                            "(START twice, no brake) and try again.")
        else:
          out["hint"] = "charger"
          self.status.plain("The EPS is not ready. Switch the engine off and charge the battery, then try again.")
      stopped_by = out.get("gates") or self.status.snapshot().get("stopped_by")
      if stopped_by:
        out["gates"], out["reason"] = stopped_by, out["reason"] or "gate"
    # read the EPS after every operation (and on "identify"): passive, what the page shows is what the unit holds now
    if ctx is not None and self.params.get_bool(SESSION):
      try:
        self.identity = S.identify_known(ctx, listen_s=1.0)
      except Exception:
        cloudlog.exception("epsflashd identify")
    self.params.put_bool(SESSION, False)
    self.status.line(("OK: " if out["ok"] else "FATAL: " if out.get("fatal") else "FAILED: ") + out["msg"])
    if not out["ok"]:
      locked = ctx is not None and not ctx.was_locked and self.params.get_bool(LOCK)
      self.status.plain("Stopped after an erase." if out.get("fatal") else
                        "Stopped. The EPS is unchanged, but openpilot will not steer until its firmware is known." if locked else
                        "Stopped: nothing changed.")
    if action in (*WRITES_EPS, "check", "backup"):          # these two find an EPS that something else changed
      # card reuses the last fingerprint's firmware list until the comma restarts: drop it, so the next ignition
      # reads the EPS's new version (the angle-mode toggle follows carFw) without a restart
      self.params.remove("CarParamsCache")
    self.status.set(state="done" if out["ok"] else "fatal" if out.get("fatal") else "failed", result=out, step="")
    self.status.close()
    self.result = out

  def _refusal_context(self, ctx) -> dict:
    """What we saw, and what the EPS reports, when it refused programming (logged; the page's hint uses engine_ran)."""
    now = time.monotonic()
    v = [x for _, x in self.volts]
    out = {"engine": self.engine(), "rpm": self.rpm[1] if self.rpm else None,
           "battery_min_v": round(min(v) / 1000, 2) if v else None,
           "battery_now_v": round(v[-1] / 1000, 2) if v else None,
           "ignition_on_s": round(on_s) if (on_s := self.watch.on_s(now)) is not None else None,
           "engine_ran_this_cycle": self.watch.engine_ran}
    if ctx is not None:
      try:
        out.update(S.refusal_context(ctx))
      except Exception as e:
        cloudlog.exception("epsflashd refusal context")
        out["eps_read_error"] = f"{type(e).__name__}: {e}"
    return out

  def handle(self, cmd: dict):
    c = cmd.get("cmd")
    busy = self.worker is not None and self.worker.is_alive()
    if c == "stop":
      self.cancel_flag.set()
    elif not busy and c in PAGE_ACTIONS:
      self.cancel_flag.clear()
      self.action = c
      # V6 is one image, asked for by rom R (D17a). A command naming another ROM or a stage is refused, not run as if it had
      # named nothing
      rom = cmd.get("rom")
      self.rom = rom if rom == "R" else None
      bad = [f"{k} {cmd[k]}" for k in ("rom", "stage") if cmd.get(k) is not None and (k, cmd[k]) != ("rom", "R")]
      if self.rom is not None and c != "update":
        bad.append(f"rom R with {c}")
      build = cmd.get("build")
      self.build = build if type(build) is int and ({"install": "flash"}.get(c, c), build) in S.COMMANDED and self.rom is None else None
      if build is not None and self.build is None:
        bad.append(f"build {build} with {c}")
      self.bad_ask = f"no EPS image for {', '.join(bad)}: nothing sent" if bad else None
      self.parked = cmd.get("parked") is True      # what the page asked and the driver confirmed, for this run only
      self.worker = threading.Thread(target=self._run, args=(c,), daemon=True)
      self.worker.start()

  def _offers(self, ident: dict | None, store: S.Store) -> dict:
    return S.offers(ident, store, S.load_patches(self.patch_dirs), hardware=True, locked_out=self.params.get_bool(LOCK))

  def snapshot(self) -> dict:
    busy = self.worker is not None and self.worker.is_alive()
    store = self.store()
    d = self.status.snapshot()
    d["t"] = time.monotonic()
    d["error"] = self.error
    d["busy"] = busy
    d["gates_backup"] = self.gates(S.VOLTAGE_BACKUP_MV)
    d["gates_erase"] = self.gates(S.VOLTAGE_ERASE_MV, keyed=True)
    # a unit read in its boot without the engine's frame: the page asks the driver instead (session._gates)
    d["ask_parked"] = S.NO_ENGINE in d["gates_erase"] and S.sits_in_boot(self.identity)
    if d["ask_parked"]:
      d["gates_erase"].remove(S.NO_ENGINE)
    d["key_refused"] = self.key_refused() is not None
    v = [x for _, x in self.volts]
    d["battery_v"] = round(min(v) / 1000, 2) if v else None
    d["engine"] = self.engine()
    now = time.monotonic()
    d["drive"] = self.car.driving(now)
    w = self.watch
    d["car"] = {"ignition": w.ign, "off_s": w.off_s(now), "bus": w.bus(), "rested": w.rested(now),
                "rest": w.rest_problem(now), "engine_off_s": w.engine_off_s(now), "engine_ran": w.engine_ran,
                "rest_s": REST_S}
    d["identity"] = self.identity
    j = store.journal()
    # a flash or restore that never reached "done" (cut, power loss, reboot): until the EPS is read, the page
    # assumes it sits in its boot and offers Resume / Restore only, never Flash
    d["interrupted"] = interrupted(j)
    ident = self.identity
    if ident is None and d["interrupted"]:
      ident = {"where": "boot", "f188": None, "assumed": True}
    d["offers"] = self._offers(ident, store) if not busy else {}
    b = store.backups()
    d["backup"] = b[-1] if b else None
    d["backups"] = len(b)
    d["journal"] = j
    d["cycles"] = store.cycles()
    d["lock"] = self.params.get_bool(LOCK)
    d["dumps_dir"] = store.dumps
    return d

  def home_alerts(self, st: dict) -> dict[str, str | None]:
    """What of this snapshot a driver has to hear without opening the page, as {offroad alert: its %1, None for not shown}: a unit that may sit in its
    boot (no power steering), and an update for one that runs a release of ours. Stock is nobody's to change: no alert."""
    ident, j = st["identity"] or {}, st["journal"]
    where = ident.get("where")
    boot = where == "boot" or (where != "app" and interrupted(j))
    out: dict[str, str | None] = {"Offroad_EpsUnfinished": ("is" if where == "boot" else "may be") if boot else None, "Offroad_EpsUpdate": None}
    if boot:
      return out
    if where != "app":
      # not read since the comma started: what the last flash left there
      sha = S.journal_image(j, (j or {}).get("target_f188"))
      if sha in (None, S.STOCK_SHA256):
        return out
      ident = {"where": "app", "modified": True, "recognized": True, "result_sha256": sha}
      st = {"identity": ident, "journal": j, "offers": self._offers(ident, self.store())}
    if not (ident.get("modified") and S.trusted(ident)):
      return out
    if not st["offers"].get("check") and not view.risky("update", st):
      out["Offroad_EpsUpdate"] = view.offered_name(st)
    return out

  def update_alerts(self, st: dict, now: float):
    if now < self.alerts_at or st["busy"]:
      return
    self.alerts_at = now + ALERTS_EVERY_S
    for key, extra in self.home_alerts(st).items():
      if key not in self.alerted or self.alerted[key] != extra:
        set_offroad_alert(key, extra is not None, extra)
        self.alerted[key] = extra

  def step(self):
    self.update()
    now = time.monotonic()
    self._disk(self._forget_key, now)
    if now >= self.flush_at and not (self.worker is not None and self.worker.is_alive()):
      self.flush_at = now + FLUSH_EVERY_S
      self._disk(self.store().flush)
    raw = self.params.get(COMMAND)
    if raw:
      self.params.remove(COMMAND)
      try:
        cmd = raw if isinstance(raw, dict) else json.loads(raw)
      except S.UNREADABLE:
        cmd = {}
      if not isinstance(cmd, dict) or cmd.get("id") == self.last_cmd_id:
        return
      self.last_cmd_id = cmd.get("id")
      why = stale_command(cmd)
      if why is not None:
        cloudlog.error(f"epsflashd: {why}, dropped: {cmd}")      # the page shows what it showed: the buttons as they were
        return
      self.handle(cmd)


def stale_command(cmd: dict) -> str | None:
  """Why a command may not run, or None: it carries the boot it was given in and that boot's clock (page.stamp), never the
  wall clock, which jumps when it syncs. One without them, from another boot or too old is a tap nobody expects any more."""
  at = cmd.get("at")
  if not isinstance(at, (int, float)) or isinstance(at, bool) or not isinstance(cmd.get("boot"), str):
    return "command without its time"
  if cmd["boot"] != boot_id():
    return "command from another boot"
  age = boot_clock() - at
  return None if -0.5 <= age <= COMMAND_MAX_AGE_S else f"command {age:.1f} s old"


def start(d: Daemon) -> None:
  d.params.remove(COMMAND)              # a tap from before this process
  d.params.put_bool(SESSION, False)
  d.params.put_bool(LISTEN, False)
  j = d.store().journal()
  if (interrupted(j) or (j or {}).get(S.V6R.HOLD)) and not d.params.get_bool(LOCK):
    d.params.put_bool(LOCK, True)       # the lock was lost (params reset): a unit may sit in its boot, or on a held V6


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
      st = d.snapshot()
      d.params.put(STATUS, st)
    except Exception as e:
      cloudlog.exception("epsflashd snapshot")
      try:
        d.params.put(STATUS, {"t": time.monotonic(), "error": f"{type(e).__name__}: {e}", "busy": d.worker is not None
                              and d.worker.is_alive()})
      except Exception:
        cloudlog.exception("epsflashd status")      # the page goes stale; a flash in the worker goes on
      return
    try:
      d.update_alerts(st, time.monotonic())
    except Exception:
      cloudlog.exception("epsflashd alerts")


def main():
  params = Params()
  params.remove(COMMAND)                # first, before anything that can fail
  params.put_bool(SESSION, False)
  params.put_bool(LISTEN, False)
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
