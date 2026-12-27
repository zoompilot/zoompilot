"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Mazda's radar race in zoomlink: a finished race drive's "race" report (drive_summary finds the drive and its race
faults), with a snapshot of what the bus and the panda showed around each fault. The rlog holds what the qlog does
not: every CAN frame, the panda's RCT1 race telemetry, carStateSP at 100 Hz.

- cause: carStateSP.zoompilot.raceLost as the fault came on (inhibit / radarTaken / frozen), as carstate saw it
- echo: the PCM's 0x21F echo in the window, per echo ours / radar / stale (carstate's tolerance and window)
- order: for the cycles behind a stale echo, whether a radar-bus frame with an ID above 0x21C came between the radar's
  0x21B and 0xFD ("higher": ours was already out, so the PCM's read is not in the burst) or only lower IDs ("lower":
  a train ran into the burst ahead of ours). Needs the raw bus order, so it is only possible here.
- rct: the panda's race telemetry over the window, the fields that place the race and the read
- car: speed, accel, pedals and openpilot's accel at the fault

Cheap on the device: offroad, at most MAX_SNAPSHOTS segments per drive, given up as soon as the car starts, and each
segment streamed by logstream, which parses only the window's messages of the services read here.
"""
import os

from openpilot.sunnypilot.system.race_probe import telemetry
from openpilot.sunnypilot.system.race_probe.car import CRZ_INFO, PCM_BEACON
from openpilot.sunnypilot.zoomlink.feature import Feature
from openpilot.sunnypilot.zoomlink import drives, logstream

CRZ_EVENTS = 0x21F
OURS_SRC = 128
ECHO_SCALE = 0.0315            # CRZ_EVENTS.ACCEL_CMD_ECHO (0.0315, -4)
BEFORE_NS = 5_000_000_000
AFTER_NS = 1_000_000_000
# The race lost the PCM's command (Mazda carstate.update_race): raceLost, or raceOff for the loss that ended its
# trial. accFaulted is the PCM's own inhibit.
RACE_FAULTS = ("accFaulted", "raceLost", "raceOff")
RADAR_ENDED = "radarEndedCruise"  # the radar ended cruise on its own (below): reported with the race's faults
PEDAL_CLEAR_S = 1.0            # no pedal this long before it, or the driver ended cruise
MAX_SNAPSHOTS = 3
RCT_FIELDS = ("gap_us", "holds", "hold_hits", "hold_misses", "hold_paused", "bus_errors", "read", "read_moves",
              "read_phase", "cal_state", "cal_source", "bus_open")
SERVICES = ("can", "customReservedRawData0", "carState", "carStateSP", "carControl")
REPORT_KEYS = ("m", "long_m", "faults", "fault_times", "git_commit", "git_branch", "start")


def snapshot(rlog: str, fault_ns: int) -> dict:
  """The fault's snapshot from its segment's rlog; times in s from the fault."""
  from opendbc.car.mazda.mazdacan import crz_info_accel
  from opendbc.car.mazda.values import CarControllerParams
  tol, window_ns = CarControllerParams.RACE_ECHO_TOL, int(CarControllerParams.RACE_ECHO_WINDOW_T * 1e9)

  def rel(t: int) -> float:
    return round((t - fault_ns) * 1e-9, 2)

  out: dict = {"cause": "none", "echo": {"ours": 0, "radar": 0, "stale": 0}, "order": {"higher": 0, "lower": 0},
               "first_stale": None, "rct": {"t": [], **{k: [] for k in RCT_FIELDS}}, "car": {}}
  ours: list[tuple[int, float]] = []
  radar_accel = 0.
  cycle_ids: list[int] | None = None   # radar-bus IDs since the radar's 0x21B in this cycle
  cycle_class = None                   # the last finished cycle's order
  long_active, op_accel = False, 0.

  for e in logstream.events(rlog, SERVICES, fault_ns - BEFORE_NS, fault_ns + AFTER_NS):
    t, w = e.logMonoTime, e.which()
    if w == "can":
      for c in e.can:
        addr, src = c.address, c.src
        if addr == CRZ_INFO and src == OURS_SRC:
          if c.dat[4] & 0x02:   # ACC_ACTIVE: a race frame, not a read request (as interface.py counts them)
            ours.append((t, crz_info_accel(c.dat)))
        elif src != 0:
          continue
        elif addr == CRZ_INFO:
          radar_accel = crz_info_accel(c.dat)
          cycle_ids = []
        elif addr == PCM_BEACON:
          if cycle_ids is not None:
            cycle_class = "higher" if any(i > CRZ_INFO + 1 for i in cycle_ids) else "lower"
          cycle_ids = None
        elif addr == CRZ_EVENTS and len(c.dat) == 8:
          ours = [(to, a) for to, a in ours if t - to <= window_ns]
          if ours:
            echo = c.dat[3] * ECHO_SCALE - 4.
            kind = "ours" if any(abs(echo - a) <= tol for _, a in ours) else "radar" if abs(echo - radar_accel) <= tol else "stale"
            out["echo"][kind] += 1
            if kind == "stale":
              if out["first_stale"] is None:
                out["first_stale"] = rel(t)
              if cycle_class is not None:
                out["order"][cycle_class] += 1
        elif cycle_ids is not None:
          cycle_ids.append(addr)
    elif w == "customReservedRawData0":
      tel = telemetry.parse(bytes(e.customReservedRawData0))
      if tel is not None:
        out["rct"]["t"].append(rel(t))
        for k in RCT_FIELDS:
          out["rct"][k].append(tel.get(k))
    elif w == "carStateSP":
      cause = str(e.carStateSP.zoompilot.raceLost)
      if t <= fault_ns + 200_000_000 and cause != "none":   # the cause as the fault came on (card runs ahead)
        out["cause"] = cause
    elif w == "carControl":
      long_active, op_accel = e.carControl.longActive, e.carControl.actuators.accel
    elif w == "carState" and t <= fault_ns:
      cs = e.carState
      out["car"] = {"v": round(cs.vEgo, 2), "a": round(cs.aEgo, 2), "gas": cs.gasPressed, "brake": cs.brakePressed,
                    "standstill": cs.standstill, "long_active": long_active, "op_accel": round(op_accel, 2)}
  if not out["rct"]["t"]:   # a build whose panda sends no race telemetry
    out["rct"] = None
  return out


def is_race(cp) -> bool:
  from opendbc.car.mazda.values import radar_race
  return cp.brand == "mazda" and radar_race(cp)


class Race(Feature):
  """drive_summary's feature for a radar race drive: notes its race faults, then reports it with their snapshots.

  The radar can also end cruise itself, with no fault in openpilot: it drops CRZ_AVAILABLE (cruiseState.available)
  while cruise is still on, shows FCW_ALARM 6, and offers cruise again ~6 s later. It did so when a hold put the PCM's
  CRZ_EVENTS behind its frame on some cycles and not others (route ff7df7d6f9c3403b/00000043). Each such drop with no
  pedal in the PEDAL_CLEAR_S before it counts as a race fault, RADAR_ENDED in the report's faults."""
  NAME = "race"
  VERSION = 2                    # 2: the radar ending cruise
  SERVICES = ("carState",)
  REPORT_KEYS = REPORT_KEYS
  detect = staticmethod(is_race)

  def __init__(self, drive):
    super().__init__(drive)
    self.faults: list[list] = []   # [qlog, logMonoTime, s into the drive] per race fault
    self.radar_ended: list[float] = []   # s into the drive per radar-ended cruise
    self.cruise = (False, False)   # (enabled, available) at the carState before
    self.pedal_at = -PEDAL_CLEAR_S

  def on_alert(self, name: str, fault: bool, at: float, mono: int, qlog: str) -> None:
    if fault and name in RACE_FAULTS:
      self.faults.append([qlog, mono, at])

  def on_msg(self, e, at: float) -> None:
    cs = e.carState
    if cs.brakePressed or cs.gasPressed:
      self.pedal_at = at
    enabled, available = self.cruise
    if enabled and available and not cs.cruiseState.available and not cs.accFaulted and at - self.pedal_at > PEDAL_CLEAR_S:
      self.radar_ended.append(round(at, 1))
    self.cruise = (cs.cruiseState.enabled, cs.cruiseState.available)

  def summary(self) -> dict:
    return {"radar_ended": len(self.radar_ended)} if self.radar_ended else {}

  def report(self, s: dict, onroad) -> dict:
    """The race-fault count and the first MAX_SNAPSHOTS faults' snapshots. A snapshot whose rlog is gone or cut off
    is left out, and so is every one after the car starts."""
    snaps = []
    for qlog, mono, at in self.faults[:MAX_SNAPSHOTS]:
      rlog = os.path.join(os.path.dirname(qlog), drives.LOG_FILE)
      if onroad():
        break
      try:
        if os.path.isfile(rlog):
          snaps.append({"t": at, **snapshot(rlog, mono)})
      except Exception:
        continue
    out = {"race_faults": len(self.faults) + len(self.radar_ended), "snapshots": snaps}
    if self.radar_ended:
      out["radar_ended"] = len(self.radar_ended)
      out["faults"] = {**s.get("faults", {}), RADAR_ENDED: len(self.radar_ended)}
      out["fault_times"] = sorted(s.get("fault_times", []) + [[RADAR_ENDED, at] for at in self.radar_ended],
                                  key=lambda f: f[1])
    return out
