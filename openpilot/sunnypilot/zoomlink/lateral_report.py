"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A Mazda's steering against its limits in zoomlink, for tuning: drive_summary's feature for every Mazda drive, torque or
angle EPS, whose "lateral" report is queued on its own like the race's. Everything is from the qlog (10 Hz).

Steering demand and delivery are both lateral accel, so torque and angle drives compare: the controller's desired
curvature and the curvature the car made (controlsState), each times vEgo squared.

- cells: {"<speed bin>,<demand bin>": [s, saturated s, at limit s, steerSaturated shown s, driver pressing s,
  then s in each error bin]} over the time openpilot steered. Bins: SPEED_EDGES_KPH, DEMAND_EDGES on |desired|,
  ERROR_EDGES on |desired - actual|. Sums of seconds, so drives and devices add up.
- episodes: the first MAX_EPISODES spells of saturation (the controller's saturated flag, or the angle EPS at its
  torque limit) of EPISODE_MIN_S or more, a gap under EPISODE_GAP_S joining two: when, how long, the speed, the worst
  error with the demand and delivery at it, every flag seen (FLAGS), the driver's largest torque, and how it ended
  (clear, driver, off, or the fault that ended it); episode_count counts them all
- camera_faults: the first MAX_EPISODES onsets of the car's own camera's fault class (carStateSP.zoompilot
  cameraFaultClass: 1 vehicle or EPS frame fault, 3 sun, glare or fog, 4 internal, 5 view blocked or dark): when, the
  class, how long (null: still there at the end of the drive), the speed, whether openpilot steered, and for how long the
  camera's view flag had been on; a change of class is an end and an onset. camera_fault_counts: {class: onsets}, all of
  them. Both are left out of a drive without one, and of every log from before the field
- mode: carParams.steerControlType (angle on the angle EPS firmware)
- bins: the edges and the cell layout above, so the server labels and sums cells by them
"""
from bisect import bisect_right

from openpilot.sunnypilot.zoomlink.feature import Feature

SPEED_EDGES_KPH = (20, 40, 60, 80, 100)
DEMAND_EDGES = (0.5, 1., 1.5, 2., 2.5, 3.)     # |desired lateral accel|, m/s^2
ERROR_EDGES = (0.1, 0.2, 0.4, 0.8, 1.6)        # |desired - actual lateral accel|, m/s^2
CELL_TIMES = ("s", "sat_s", "limit_s", "alert_s", "pressed_s")
BINS = {"speed_kph": SPEED_EDGES_KPH, "demand": DEMAND_EDGES, "error": ERROR_EDGES, "times": CELL_TIMES}
MAX_DT_S = 0.2              # controlsState gaps longer than this (a missing segment) add no time
EPISODE_GAP_S = 0.5
EPISODE_MIN_S = 0.3
MAX_EPISODES = 100
SATURATED_ALERT = "steerSaturated/"
# carStateSP.zoompilot.angleEps flags, in this order: never set on a torque EPS
FLAGS = ("limit", "dsat", "clip", "tclamp", "assist", "oppose")
NO_FLAGS = (False,) * len(FLAGS)


class Lateral(Feature):
  NAME = "lateral"
  SERVICES = ("controlsState", "carStateSP")
  REPORT_KEYS = ("m", "lat_m", "eps_firmware", "git_commit", "git_branch", "start")

  @staticmethod
  def detect(cp) -> bool:
    return cp.brand == "mazda"

  def __init__(self, drive):
    super().__init__(drive)
    self.mode = ""
    self.cells: dict[str, list[float]] = {}
    self.flags = NO_FLAGS
    self.ep: dict | None = None
    self.episodes: list[dict] = []
    self.episode_count = 0
    self.camera_class = 0
    self.camera_fault: dict = {}                  # the latest onset's entry, which its end completes
    self.camera_fault_at = 0.
    self.camera_view_since: float | None = None   # when the camera's view flag came on, None while off
    self.camera_faults: list[dict] = []
    self.camera_fault_counts: dict[str, int] = {}

  def claim(self, cp) -> bool:
    if not self.detect(cp):
      return False
    self.mode = str(cp.steerControlType)
    return True

  def on_msg(self, e, at: float) -> None:
    if e.which() == "controlsState":
      self._sample(e.controlsState, at)
    else:
      zp = e.carStateSP.zoompilot
      self._camera(zp.cameraFaultClass, zp.cameraViewMonitor, at)
      a = zp.angleEps   # all False on a torque EPS
      self.flags = (a.atLimit, a.dSat, a.stockClip, a.targetClamp, a.driverAssist, a.driverOppose)

  def _camera(self, fault_class: int, view: bool, at: float) -> None:
    if not view:
      self.camera_view_since = None
    elif self.camera_view_since is None:
      self.camera_view_since = at
    if fault_class == self.camera_class:
      return
    if self.camera_class:
      self.camera_fault["dur"] = round(at - self.camera_fault_at, 1)
    self.camera_class, self.camera_fault_at = fault_class, at
    if fault_class:
      n = str(fault_class)
      self.camera_fault_counts[n] = self.camera_fault_counts.get(n, 0) + 1
      self.camera_fault = {"t": round(at, 1), "class": fault_class, "dur": None, "kph": round(self.drive.v * 3.6),
                           "lat": self.drive.lat_active, "view_s": round(at - self.camera_view_since, 1) if view else 0.}
      if len(self.camera_faults) < MAX_EPISODES:
        self.camera_faults.append(self.camera_fault)

  def _sample(self, cs, at: float) -> None:
    d = self.drive
    dt = self.dt(at, MAX_DT_S)
    if not d.lat_active or not dt:
      self._end("driver" if d.pressed else "off")
      return
    v2 = d.v * d.v
    des, act = cs.desiredCurvature * v2, cs.curvature * v2
    err = abs(des - act)
    lcs = cs.lateralControlState
    sat = bool(getattr(getattr(lcs, lcs.which()), "saturated", False))
    limit = self.flags[0]
    alert = d.alert.startswith(SATURATED_ALERT)
    cell = self.cells.setdefault(f"{bisect_right(SPEED_EDGES_KPH, d.v * 3.6)},{bisect_right(DEMAND_EDGES, abs(des))}",
                                 [0.] * (len(CELL_TIMES) + len(ERROR_EDGES) + 1))
    for i, on in enumerate((True, sat, limit, alert, d.pressed)):
      cell[i] += dt * on
    cell[len(CELL_TIMES) + bisect_right(ERROR_EDGES, err)] += dt

    ep = self.ep
    if sat or limit:
      if ep is None:
        ep = self.ep = {"t": at, "kph": d.v * 3.6, "err": -1., "seen": set(), "tq": 0., "hit": at}
      ep["hit"] = at + dt
      if err > ep["err"]:
        ep.update(err=err, des=des, act=act)
    if ep is not None:
      ep["seen"].update(n for n, on in zip(("sat", "alert", "pressed") + FLAGS, (sat, alert, d.pressed) + self.flags, strict=True)
                        if on)
      ep["tq"] = max(ep["tq"], abs(d.torque))
      if not (sat or limit) and at - ep["hit"] > EPISODE_GAP_S:
        self._end("clear")

  def _end(self, how: str) -> None:
    ep, self.ep = self.ep, None
    if ep is None or ep["hit"] - ep["t"] < EPISODE_MIN_S:
      return
    self.episode_count += 1
    if len(self.episodes) < MAX_EPISODES:
      self.episodes.append({"t": round(ep["t"], 1), "dur": round(ep["hit"] - ep["t"], 1), "kph": round(ep["kph"]),
                            "err": round(ep["err"], 2), "des": round(ep["des"], 2), "act": round(ep["act"], 2),
                            "flags": sorted(ep["seen"]), "tq": round(ep["tq"]), "end": ep.get("end", how)})

  def on_alert(self, name: str, fault: bool, at: float, mono: int, qlog: str) -> None:
    if fault and self.ep is not None:
      self.ep["end"] = name

  def summary(self) -> dict:
    self._end("open")
    times = [round(sum(c[i] for c in self.cells.values()), 1) for i in range(len(CELL_TIMES))]
    camera = {"camera_faults": self.camera_faults, "camera_fault_counts": self.camera_fault_counts} if self.camera_faults else {}
    return {"lateral": {"mode": self.mode, **dict(zip(CELL_TIMES, times, strict=True)), "bins": BINS,
                        "cells": {k: [round(x, 1) for x in c] for k, c in sorted(self.cells.items())},
                        "episodes": self.episodes, "episode_count": self.episode_count, **camera}}

  def report(self, s: dict, onroad) -> dict:
    return s["lateral"]
