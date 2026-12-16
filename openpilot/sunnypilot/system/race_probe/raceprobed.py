#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The parked radar race test (Developer > Radar race test, Mazda): where does this car's PCM read the radar's
CRZ_INFO, and does the race's bus hold cover it? It answers a cruise fault under the radar race that the drive
logs cannot place (CAN in an rlog comes in 10 ms batches).

Offroad only, started from the page. During a run (RaceProbeSession) pandad holds the panda in Mazda's probe mode
(MazdaSafetyFlags.RADAR_RACE | RACE_PROBE) with the race's bus hold off, and publishes the panda's timing of every
cycle. The panda races only a stopped car's radar frames that have ACC off: the PCM echoes the accel in those and
never executes it (opendbc mazda_race.h). This process sends the request the panda splices in, a slow triangle
wave so the echo always moves, and records the echo. It runs until the radar has drifted a full 20 ms turn against
the PCM, then analysis.py finds the read.

The run needs the engine running, the car in park and stopped, and MRCC not engaged; it waits for those and ends
when one is lost, when the page closes, or on the page's stop. The page is the only way to start it: the command
param is blocked from remote settings (sunnylinkd).
"""
import array
import collections
import json
import os
import struct
import time

import numpy as np

from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.system.eps_flash.page import page_holds
from openpilot.sunnypilot.system.race_probe import analysis
from openpilot.sunnypilot.zoomlink import outbox as zoomlink

SESSION, COMMAND, STATUS, RESULT, PAGE = ("RaceProbeSession", "RaceProbeCommand", "RaceProbeStatus",
                                          "RaceProbeResult", "RaceProbePage")
ROOT = "/data/race_probe"

BUS = 0
CRZ_INFO, CRZ_EVENTS, ENGINE_DATA, GEAR, PCM_BEACON = 0x21B, 0x21F, 0x202, 0x228, 0xFD
WANTED = frozenset((CRZ_INFO, CRZ_EVENTS, ENGINE_DATA, GEAR, PCM_BEACON))   # all the test reads off the bus
GEAR_PARK = 1
ENGINE_RUNNING_RPM = 300.0
SAFETY_MODEL_MAZDA = "mazda"            # car.CarParams.SafetyModel
PROBE_PARAM = 8 | 32                    # MazdaSafetyFlags.RADAR_RACE | RACE_PROBE, as pandad sets it

RATE_HZ = 100
IDLE_S = 0.5                            # idle: look for a command this often
POLL_S = 0.1                            # in a session: read the command and the page's heartbeat this often
SEND_S = 0.02                           # the radar's period
WAVE_STEP = 0.04                        # m/s2 per request: about a 2.5 s period over +-1
ECHO_SCALE = 0.0315
OURS_WINDOW_S = 0.15
COMMAND_FRESH_S = 10.0
LIVE_S = 0.5                            # a frame older than this is gone
READY_S = 1.0                           # the car must be ready this long before the race starts
LOST_S = 1.0                            # and a run ends when it has not been for this long
MIN_RUN_S = 60.0
MAX_RUN_S = 40 * 60.0
TURNS_WANTED = 1.05
NO_RACE_S = 5.0                         # the panda must be racing by then
BUS_ERRORS_MAX = 25
STATUS_S = 0.5

# race_telemetry_t (panda board/drivers/race_declarations.h), as pandad publishes it after "RCT1"
TELEMETRY = struct.Struct("<19I4B")
TELEMETRY_FIELDS = ("seq", "fires", "holds", "hold_hits", "hold_misses", "sender_start", "sender_end", "ours_end",
                    "beacon_start", "sender_next", "beacon_next", "sender_per_q8", "beacon_per_q8", "gap_us",
                    "hold_frames", "hold_done", "bus_errors", "hold_t0", "hold_last", "hold_due", "hold_paused",
                    "probe", "pad")
TELEMETRY_MAGIC = b"RCT1"


def parse_telemetry(raw: bytes) -> dict | None:
  if not raw.startswith(TELEMETRY_MAGIC) or len(raw) < len(TELEMETRY_MAGIC) + TELEMETRY.size:
    return None
  return dict(zip(TELEMETRY_FIELDS, TELEMETRY.unpack_from(raw, len(TELEMETRY_MAGIC)), strict=True))


def crz_info_checksum(d) -> int:
  # opendbc mazdacan.crz_info_checksum, kept here so the process needs nothing from the car interface
  return (0xFF - ((sum(d[0:5]) + (d[5] & 0xF0) + (d[6] & 0x3F)) & 0xFF)) & 0xFF


def request_frame(accel: float) -> bytes:
  """openpilot's CRZ_INFO for the race slot: only ACCEL_CMD matters, the panda splices it into the radar's frame."""
  raw = max(0, min(8191, round((accel + 4.0) * 1024)))
  d = bytearray(8)
  d[2] = (raw >> 11) & 0x03
  d[3] = (raw >> 3) & 0xFF
  d[4] = (raw & 0x07) << 5
  d[6] = 1
  d[7] = crz_info_checksum(d)
  return bytes(d)


class Wave:
  def __init__(self):
    self.value, self.step = 0.0, WAVE_STEP

  def next(self) -> float:
    if abs(self.value + self.step) > 1.0:
      self.step = -self.step
    self.value += self.step
    return self.value


class Car:
  """What the test needs of the car, from raw frames on the main bus."""

  def __init__(self):
    self.seen: dict[int, float] = {}
    self.rpm = 0.0
    self.speed = 0.0
    self.gear = 0
    self.acc_active = False

  def update(self, t: float, addr: int, dat: bytes) -> None:
    if len(dat) != 8:
      return
    self.seen[addr] = t
    if addr == ENGINE_DATA:
      self.rpm = ((dat[0] << 8) | dat[1]) * 0.25
      self.speed = ((dat[2] << 8) | dat[3]) * 0.01
    elif addr == GEAR:
      self.gear = dat[0] & 0x07
    elif addr == CRZ_INFO:
      self.acc_active = bool((dat[4] >> 1) & 1)

  def live(self, addr: int, now: float) -> bool:
    return now - self.seen.get(addr, -1e9) < LIVE_S

  def driving(self, now: float) -> bool:
    """Out of park or rolling: the page closes, so the device goes onroad."""
    return (self.live(GEAR, now) and self.gear != GEAR_PARK) or (self.live(ENGINE_DATA, now) and self.speed > 0.0)

  def blocker(self, now: float) -> str | None:
    """Why the race may not run, or None. The order is the order the driver fixes them in."""
    if not (self.live(PCM_BEACON, now) and self.live(ENGINE_DATA, now)):
      return "ignition"
    if self.rpm < ENGINE_RUNNING_RPM:
      return "engine"
    if not self.live(GEAR, now) or self.gear != GEAR_PARK:
      return "park"
    if self.speed > 0.0:
      return "moving"
    if not self.live(CRZ_INFO, now):
      return "radar"
    if self.acc_active:
      return "mrcc"
    return None


class Run:
  """One run's recording."""

  def __init__(self, now: float):
    self.t0 = now
    self.wave = Wave()
    self.next_send = now
    self.sent: collections.deque = collections.deque()    # (t, accel) of recent requests
    # raced cycles: when seen, and the panda's microseconds of the radar's frame end, ours and 0xFD's start
    self.tel_t, self.sender_end, self.ours_end, self.beacon_start = (array.array(c) for c in "dIII")
    self.echo_t, self.echo = array.array("d"), array.array("B")   # each CRZ_EVENTS frame: when seen, byte 3
    self.last_seq: int | None = None
    self.last_fires = 0
    self.last_phase: int | None = None
    self.drift_us = 0
    self.ours = 0
    self.judged = 0
    self.bus_errors0: int | None = None  # the panda's bus error count when the run started

  def request(self, now: float) -> bytes | None:
    if now < self.next_send:
      return None
    self.next_send = max(self.next_send + SEND_S, now - SEND_S)
    accel = self.wave.next()
    self.sent.append((now, accel))
    while self.sent and now - self.sent[0][0] > OURS_WINDOW_S:
      self.sent.popleft()
    return request_frame(accel)

  def on_telemetry(self, t: float, tel: dict) -> None:
    seq, fires = tel["seq"], tel["fires"]
    if self.last_seq is None or seq == self.last_seq:
      self.last_seq, self.last_fires = seq, fires
      return
    # raced: the panda built a frame for every radar frame since the last look
    raced = ((fires - self.last_fires) & 0xFFFFFFFF) == ((seq - self.last_seq) & 0xFFFFFFFF)
    self.last_seq, self.last_fires = seq, fires
    if not raced or tel["beacon_start"] == 0:
      return
    self.tel_t.append(t)
    self.sender_end.append(tel["sender_end"])
    self.ours_end.append(tel["ours_end"])
    self.beacon_start.append(tel["beacon_start"])
    phase = int(analysis.phase_us(tel["sender_end"], tel["beacon_start"]))
    if self.last_phase is not None:
      self.drift_us += int(analysis.wrap_period(phase - self.last_phase))
    self.last_phase = phase

  def on_echo(self, t: float, raw: int) -> None:
    self.echo_t.append(t)
    self.echo.append(raw)
    if self.sent:
      self.judged += 1
      echo = raw * ECHO_SCALE - 4.0
      self.ours += any(abs(echo - a) <= ECHO_SCALE + WAVE_STEP for _, a in self.sent)

  @property
  def turns(self) -> float:
    return abs(self.drift_us) / analysis.PERIOD_US

  def columns(self) -> tuple:
    """(tel_t, sender_end, ours_end, beacon_start, echo_t, echo), as analysis.analyze takes them."""
    return self.tel_t, self.sender_end, self.ours_end, self.beacon_start, self.echo_t, self.echo

  def result(self) -> dict:
    r = analysis.analyze(*self.columns())
    r["ours_pct"] = round(100.0 * self.ours / self.judged, 1) if self.judged else 0.0
    if r["outcome"] != "inconclusive" and r["ours_pct"] < 50.0:
      # the PCM's echo did not follow our request at all: nothing can be read from it
      r |= {"outcome": "inconclusive", "why": "no_echo"}
    return r

  def save(self, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    names = ("tel_t", "sender_end", "ours_end", "beacon_start", "echo_t", "echo")
    np.savez_compressed(path, **{n: np.asarray(c) for n, c in zip(names, self.columns(), strict=True)})


class Daemon:
  """States: idle, waiting (for the car and the panda), running, then idle again with the outcome in the status.
  tick takes what arrived since the last one and returns the request to send, if any."""

  def __init__(self, params, now=time.monotonic, root: str = ROOT):
    self.params = params
    self.now = now
    self.root = root
    self.state = "idle"
    self.car = Car()
    self.run: Run | None = None
    self.cmd_id = None
    self.ready_since: float | None = None
    self.lost_since: float | None = None
    self.blocker: str | None = None
    self.last: dict = {}                 # how the last run ended: {"end": ..., "why": ...} and the result
    self.status_t = 0.0
    self.poll_t = 0.0
    self.page = False                    # the page's heartbeat was fresh at the last poll
    self.status_sent: dict = {}
    stored = params.get(RESULT)
    self.result = stored if isinstance(stored, dict) else None
    self.begin_t = 0.0
    # going onroad stops this process: the page says how the last run ended, after a restart too
    st = params.get(STATUS)
    if isinstance(st, dict):
      if st.get("state") in ("waiting", "running"):
        self.last = {"end": "error", "why": "crash"}   # the process died in a run
      elif st.get("end"):
        self.last = {"end": st["end"], "why": st.get("why") or ""}

  # ---- session
  def begin(self) -> None:
    cloudlog.warning("race probe: session start")
    self.params.put_bool(SESSION, True)
    self.state = "waiting"
    self.ready_since = self.lost_since = None
    self.last = {}
    self.begin_t = self.now()

  def end(self, how: str, why: str = "") -> None:
    cloudlog.warning(f"race probe: session end ({how} {why})")
    self.params.put_bool(SESSION, False)
    self.last = {"end": how, "why": why}
    run, self.run = self.run, None
    now = self.now()
    # where the run got to, for the report: a run that never finishes still says how far it went and what held it
    where = {"state": self.state, "session_s": round(now - self.begin_t)}
    if self.state == "waiting":
      where["blocker"] = self.blocker
    if run is not None:
      where |= {"run_s": round(now - run.t0), "turns": round(run.turns, 3), "cycles": len(run.tel_t),
                "ours_pct": round(100.0 * run.ours / run.judged) if run.judged else None}
    self.state = "idle"
    if how == "done" and run is not None:
      try:
        result = run.result() | {"time": time.strftime("%Y-%m-%d %H:%M"), "run_s": round(self.now() - run.t0)}
        self.result = result
        self.params.put(RESULT, result)
        cloudlog.event("race probe result", result=result)
        run.save(os.path.join(self.root, time.strftime("%Y%m%d-%H%M%S") + ".npz"))
        with open(os.path.join(self.root, "last_result.json"), "w") as f:
          json.dump(result, f)
      except Exception:
        cloudlog.exception("race probe: result")
        self.last = {"end": "error", "why": "analysis"}
    # every run goes to zoompilot, finished or not: a run that never reads tells us about that PCM too
    done = self.last.get("end") == "done"
    report = zoomlink.report("race_probe", {**self.last, **(self.result if done else where)})
    if done and report and self.result is not None:
      # the card says whether the result has gone, from whether this file is still in the outbox
      self.result = self.result | {"report": report}
      self.params.put(RESULT, self.result)

  def command(self) -> str | None:
    cmd = self.params.get(COMMAND)
    if not isinstance(cmd, dict) or cmd.get("id") == self.cmd_id:
      return None
    self.cmd_id = cmd.get("id")
    t = cmd.get("t")
    if not isinstance(t, (int, float)) or not 0.0 <= self.now() - t < COMMAND_FRESH_S:
      return None
    return cmd.get("cmd")

  # ---- one pass
  def tick(self, frames=(), telemetry=(), panda: dict | None = None) -> bytes | None:
    """frames: (t, addr, dat) from the main bus; telemetry: (t, dict), t in seconds on one clock (the log's);
    panda: {"mode", "param", "errors"}."""
    now = self.now()
    for _, addr, dat in frames:
      self.car.update(now, addr, dat)   # liveness on this process's clock; t is the log's, for the echo series
    cmd = None
    if self.state == "idle" or now - self.poll_t >= POLL_S:
      self.poll_t = now
      cmd = self.command()
      self.page = page_holds(self.params.get(PAGE), now)
    out = None
    if self.state == "idle":
      if cmd == "start" and self.page:
        self.begin()
    elif cmd == "stop":
      self.end("stopped")
    elif not self.page:
      self.end("stopped", "page")
    else:
      self.blocker = self.car.blocker(now)
      probing = panda is not None and panda.get("mode") == SAFETY_MODEL_MAZDA and panda.get("param") == PROBE_PARAM
      if self.blocker is None and not probing:
        self.blocker = "panda"
      if self.state == "waiting":
        self.ready_since = None if self.blocker else (self.ready_since or now)
        if self.ready_since is not None and now - self.ready_since >= READY_S:
          self.state = "running"
          self.run = Run(now)
      if self.state == "running":
        out = self.race(now, frames, telemetry, panda or {})
    if now - self.status_t >= STATUS_S:
      self.status_t = now
      st = self.status(now)
      # idle with nobody on the page: written only when it says something new, not twice a second all night
      if self.state != "idle" or self.page or {**st, "t": 0} != {**self.status_sent, "t": 0}:
        self.status_sent = st
        self.params.put(STATUS, st)
    return out

  def race(self, now: float, frames, telemetry, panda: dict) -> bytes | None:
    run = self.run
    assert run is not None
    self.lost_since = None if self.blocker is None else (self.lost_since or now)
    if self.lost_since is not None and now - self.lost_since >= LOST_S:
      self.end("interrupted", self.blocker or "")
      return None
    for t, tel in telemetry:
      run.on_telemetry(t, tel)
    for t, addr, dat in frames:
      if addr == CRZ_EVENTS and len(dat) == 8:
        run.on_echo(t, dat[3])
    elapsed = now - run.t0
    if elapsed >= NO_RACE_S and not run.tel_t:
      self.end("error", "no_race" if run.last_seq is not None else "no_telemetry")
      return None
    errors = panda.get("errors")
    if isinstance(errors, int):
      if run.bus_errors0 is None:
        run.bus_errors0 = errors
      if errors - run.bus_errors0 > BUS_ERRORS_MAX:
        self.end("error", "bus_errors")
        return None
    if (elapsed >= MIN_RUN_S and run.turns >= TURNS_WANTED) or elapsed >= MAX_RUN_S:
      self.end("done")
      return None
    # only while the car is ready: the panda refuses the rest anyway
    return run.request(now) if self.blocker is None else None

  def status(self, now: float) -> dict:
    st: dict = {"t": now, "state": self.state}
    if self.state == "waiting":
      st["blocker"] = self.blocker
    elif self.state == "running" and self.run is not None:
      run = self.run
      elapsed = now - run.t0
      frac = min(run.turns / TURNS_WANTED, 1.0)
      st |= {"elapsed": round(elapsed), "progress": round(max(frac, elapsed / MAX_RUN_S), 3), "cycles": len(run.tel_t),
             "ours_pct": round(100.0 * run.ours / run.judged) if run.judged else None}
      if elapsed >= 20.0 and run.turns > 0.01:
        st["eta_s"] = round(min(elapsed * (TURNS_WANTED - run.turns) / run.turns, MAX_RUN_S - elapsed))
    else:
      st |= self.last
    if self.result is not None:
      st["result"] = self.result
    if self.car.driving(now):
      st["drive"] = True
    return st


def main():
  from openpilot.cereal import messaging
  from openpilot.selfdrive.pandad import can_capnp_to_list, can_list_to_can_capnp

  params = Params()
  params.put_bool(SESSION, False)       # first, before anything that can fail
  d = Daemon(params)
  pm = messaging.PubMaster(["sendcan"])
  can_sock = messaging.sub_sock("can", timeout=0)
  tel_sock = messaging.sub_sock("customReservedRawData0", timeout=0)
  sm = messaging.SubMaster(["pandaStates"])
  rk = Ratekeeper(RATE_HZ, print_delay_threshold=None)
  while True:
    if d.state == "idle":
      # nothing on the bus is parsed; the sockets are emptied so a session starts on fresh frames
      messaging.drain_sock_raw(can_sock)
      messaging.drain_sock_raw(tel_sock)
      try:
        d.tick()
      except Exception:
        cloudlog.exception("race probe")
      if d.state == "idle":
        time.sleep(IDLE_S)
      continue
    frames, telemetry, panda = [], [], None
    try:
      for mono, batch in can_capnp_to_list(messaging.drain_sock_raw(can_sock)):
        frames += [(mono * 1e-9, addr, dat) for addr, dat, src in batch if src == BUS and addr in WANTED]
      for m in messaging.drain_sock(tel_sock):
        tel = parse_telemetry(bytes(m.customReservedRawData0))
        if tel is not None:
          telemetry.append((m.logMonoTime * 1e-9, tel))
      sm.update(0)
      if sm.alive["pandaStates"] and len(sm["pandaStates"]) > 0:
        ps = sm["pandaStates"][0]
        panda = {"mode": str(ps.safetyModel), "param": ps.safetyParam, "errors": ps.canState0.totalErrorCnt}
      out = d.tick(frames, telemetry, panda)
      if out is not None:
        pm.send("sendcan", can_list_to_can_capnp([(CRZ_INFO, out, BUS)], msgtype="sendcan"))
    except Exception:
      cloudlog.exception("race probe")
      if d.state != "idle":
        d.end("error", "crash")
    rk.keep_time()


if __name__ == "__main__":
  main()
