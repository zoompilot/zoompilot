"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Lane Turn Desire in zoomlink: drive_summary's feature for every drive, whose "lane_turn" report is queued on its own
once the drive has finished, when a blinker was on under the speed setting at least once. Everything is from the qlog:
the planner's state (modelDataV2SP.zoompilot.laneTurn, lane_turn_planner.py) and the turn desire sent
(laneTurnDirection) at 2 Hz, the car and the controls at 10 Hz. A pulse is so placed to within half a second.

An episode is one blinker under the speed setting, from the planner arming to the blinker going off (or the speed
rising over the setting). It is a turn when the car gains 45 deg toward that side, as the planner counts its done, by
AFTER_S past the episode's end: one in seven blinkers is off again before the turn is that far round. The turn starts
at the last moment the car was still going straight (curvature toward the turn under STRAIGHT_CURVATURE) or stood
still.

- on, mph: the Lane Turn Desire setting and its speed; model, big_model: the models chosen (initData params)
- groups: per side and model size ("Lb" left on the big model, "Rs" right on the small one), sums that add up over
  drives and devices:
  turns, nonturns; plan and sent: how far before the start of the turn the planner fired and the desire was first
  sent, as counts per bins.lead_m, the first for none by then (sent only with the setting on); trig: turns the
  model's forecast fired, and the waiting car; nt_plan, nt_sent: episodes that were no turn the planner fired on and a
  desire was sent on; fought, nt_fought: episodes with FOUGHT_S or more of driver torque against the turn while
  openpilot steered, before the turn started (fight_s: those seconds on turns); overrides: episodes the driver's
  override turned the desire down in (laneTurn.overridden); after_s: seconds the desire was still sent once the car
  had turned; vision_s: seconds the vision curve control held the speed in the AFTER_S after it; peak, nt_peak: the
  model's highest turn forecast before the turn started, as counts per bins.peak
- episodes: the first MAX_EPISODES, each with when, side, model size, speed, and the above for it; episode_count
"""
import json
from bisect import bisect_right
from typing import NamedTuple

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_desire import LANE_CHANGE_SPEED_MIN
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_guard import STOP_SPEED
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_planner import DONE_HEADING, TurnHeading
from openpilot.sunnypilot.zoomlink.feature import Feature

LEAD_EDGES_M = (8, 15, 25)
PEAK_EDGES = (0.1, 0.25, 0.4, 0.6, 0.8)
BINS = {"lead_m": LEAD_EDGES_M, "peak": PEAK_EDGES}
STRAIGHT_CURVATURE = 0.015  # 1/m toward the turn: under it the car has not started turning
STILL_SPEED = 0.3           # m/s
FOUGHT_S = 0.5
AFTER_S = 5.
MAX_CAR_DT_S = 0.2          # carState gaps longer than this (a missing segment) add nothing
MAX_PLAN_DT_S = 1.          # and the 2 Hz messages'
MAX_EPISODES = 60
MAX_SPEED_MPH = round(LANE_CHANGE_SPEED_MIN * CV.MS_TO_MPH, 1)   # the setting is capped here
PARAMS = ("LaneTurnDesire", "LaneTurnValue", "ModelManager_ActiveBundle", "ModelManager_ActiveBundleChestnut")
SIDES = {"turnLeft": ("L", 1.), "turnRight": ("R", -1.)}   # steering torque is left positive, curvature right positive


class Mark(NamedTuple):
  """A moment in an episode: when, the distance driven, and by then the driver's seconds against the turn and the
  model's highest turn forecast."""
  at: float
  dist: float
  against: float = 0.
  peak: float = 0.


def _name(bundle: bytes | None) -> str:
  try:
    return str(json.loads(bundle or b"{}").get("displayName", ""))[:64]
  except (ValueError, AttributeError):
    return ""


def _group() -> dict:
  return {"turns": 0, "nonturns": 0, "fought": 0, "nt_fought": 0, "fight_s": 0., "overrides": 0, "after_s": 0., "vision_s": 0.,
          "trig": [0, 0], "nt_plan": 0, "nt_sent": 0, "plan": [0] * (len(LEAD_EDGES_M) + 2), "sent": [0] * (len(LEAD_EDGES_M) + 2),
          "peak": [0] * (len(PEAK_EDGES) + 1), "nt_peak": [0] * (len(PEAK_EDGES) + 1)}


def _lead_bin(lead: float | None) -> int:
  return 0 if lead is None else 1 + bisect_right(LEAD_EDGES_M, lead)


class LaneTurn(Feature):
  NAME = "lane_turn"
  BACKFILL = False
  SERVICES = ("initData", "carState", "controlsState", "modelDataV2SP", "drivingModelData", "longitudinalPlanSP")
  REPORT_KEYS = ("m", "lat_m", "git_commit", "git_branch", "start")

  @staticmethod
  def detect(cp) -> bool:
    return True

  def __init__(self, drive):
    super().__init__(drive)
    self.params: dict[str, bytes] | None = None
    self.on = False
    self.big = False
    self.ep: dict | None = None
    self.ended: tuple[dict, float] | None = None   # the episode just over, and until when it can still become a turn
    self.after: tuple[dict, float] | None = None   # the turn just made, and until when it is watched
    self.eps: list[dict] = []

  def on_msg(self, e, at: float) -> None:
    w = e.which()
    if w == "carState":
      self._car(at)
    elif w == "controlsState":
      self._heading(e.controlsState.curvature, at)
    elif w == "modelDataV2SP":
      self._plan(e.modelDataV2SP, at)
    elif w == "longitudinalPlanSP":
      self._vision(str(e.longitudinalPlanSP.longitudinalPlanSource) == "sccVision", at)
    elif w == "drivingModelData":
      self.big = e.drivingModelData.big
    elif self.params is None:   # initData: one per segment, the settings from the first
      self.params = {p.key: bytes(p.value) for p in e.initData.params.entries if p.key in PARAMS}
      self.on = self.params.get("LaneTurnDesire") == b"1"

  def _car(self, at: float) -> None:
    d, ep = self.drive, self.ep
    dt = self.dt(at, MAX_CAR_DT_S, "car")
    if ep is not None and d.lat_active and d.pressed and d.torque * ep["sign"] < 0 and d.v > STOP_SPEED:
      ep["against"] += dt   # a hand on the wheel of a stopped car is no fight

  def _turned(self, ep: dict, at: float) -> None:
    ep["turn"] = True
    self.after = (ep, at + AFTER_S)

  def _heading(self, curvature: float, at: float) -> None:
    dt = self.dt(at, MAX_CAR_DT_S, "controls")
    if self.ended is not None and at > self.ended[1]:
      self.ended = None
    for ep in (self.ep, self.ended[0] if self.ended is not None else None):
      if ep is None or ep["turn"]:
        continue
      # the heading gained, as the planner counts it: its done is seen up to half a second late, or not at all when
      # the blinker went off first, and a car straight again by then has not just started its turn
      toward = -curvature * ep["sign"]
      if ep["heading"].update(toward, self.drive.v, dt) >= DONE_HEADING:
        self._turned(ep, at)
      elif toward < STRAIGHT_CURVATURE or self.drive.v < STILL_SPEED:
        ep["start"] = Mark(at, self.drive.dist, ep["against"], ep["peak"])

  def _plan(self, sp, at: float) -> None:
    dt = self.dt(at, MAX_PLAN_DT_S, "plan")
    plan = sp.zoompilot.laneTurn
    side, sent, state = str(plan.direction), str(sp.laneTurnDirection), str(plan.state)
    self.on = self.on or sent != "none"
    if self.ep is not None and side != self.ep["dir"]:
      self.ended, self.ep = (self.ep, at + AFTER_S), None
    if self.ep is None and side in SIDES:
      self.ep = {"dir": side, "side": SIDES[side][0], "sign": SIDES[side][1], "t": at, "big": bool(self.big), "kph": self.drive.v * 3.6,
                 "turn": False, "fire": None, "trig": "", "sent": None, "against": 0., "peak": 0., "start": Mark(at, self.drive.dist),
                 "override": False, "after_s": 0., "vision_s": 0., "heading": TurnHeading()}
      self.eps.append(self.ep)
    ep = self.ep
    if ep is None:
      return
    if state == "done" and not ep["turn"]:
      self._turned(ep, at)
    if ep["turn"]:
      ep["after_s"] += dt * (sent == side)
      return
    ep["peak"] = max(ep["peak"], plan.turnProb)
    ep["override"] = ep["override"] or plan.overridden
    if ep["fire"] is None and state == "fired":
      ep["fire"], ep["trig"] = Mark(at, self.drive.dist), str(plan.trigger)
    if ep["sent"] is None and sent == side:
      ep["sent"] = Mark(at, self.drive.dist)

  def _vision(self, active: bool, at: float) -> None:
    dt = self.dt(at, MAX_PLAN_DT_S, "vision")
    if self.after is not None:
      ep, until = self.after
      if at > until:
        self.after = None
      elif active:
        ep["vision_s"] += dt

  @staticmethod
  def _record(ep: dict) -> dict:
    """The episode as reported. A pulse counts when it came before the turn started: on a blinker that was no turn,
    at any time."""
    turn = ep["turn"]
    start = ep["start"] if turn else Mark(float("inf"), 0., ep["against"], ep["peak"])
    plan, sent = (None if m is None or m.at > start.at else max(0., start.dist - m.dist) for m in (ep["fire"], ep["sent"]))
    return {"t": round(ep["t"], 1), "side": ep["side"], "big": ep["big"], "kph": round(ep["kph"]), "turn": turn,
            "trig": ep["trig"] if plan is not None else "", "plan_m": round(plan) if turn and plan is not None else None,
            "sent": sent is not None, "sent_m": round(sent) if turn and sent is not None else None,
            "fight_s": round(start.against, 1), "peak": round(start.peak, 2), "override": bool(ep["override"]),
            "after_s": round(ep["after_s"], 1), "vision_s": round(ep["vision_s"], 1)}

  def summary(self) -> dict:
    groups: dict[str, dict] = {}
    records = [self._record(ep) for ep in self.eps]
    for r in records:
      g = groups.setdefault(r["side"] + ("b" if r["big"] else "s"), _group())
      fought, peak = r["fight_s"] >= FOUGHT_S, bisect_right(PEAK_EDGES, r["peak"])
      g["overrides"] += r["override"]
      if r["turn"]:
        g["turns"] += 1
        g["fought"] += fought
        g["fight_s"] += r["fight_s"]
        g["after_s"] += r["after_s"]
        g["vision_s"] += r["vision_s"]
        g["peak"][peak] += 1
        g["plan"][_lead_bin(r["plan_m"])] += 1
        if self.on:
          g["sent"][_lead_bin(r["sent_m"])] += 1
        if r["trig"]:
          g["trig"][r["trig"] == "waiting"] += 1
      else:
        g["nonturns"] += 1
        g["nt_fought"] += fought
        g["nt_plan"] += bool(r["trig"])
        g["nt_sent"] += r["sent"]
        g["nt_peak"][peak] += 1
    for g in groups.values():
      g.update({k: round(g[k], 1) for k in ("fight_s", "after_s", "vision_s")})
    p = self.params or {}
    try:
      mph = min(MAX_SPEED_MPH, float(p.get("LaneTurnValue", b"")))
    except ValueError:
      mph = None
    return {"lane_turn": {"on": self.on, "mph": mph, "model": _name(p.get("ModelManager_ActiveBundle")),
                          "big_model": _name(p.get("ModelManager_ActiveBundleChestnut")), "bins": BINS,
                          "groups": dict(sorted(groups.items())), "episodes": records[:MAX_EPISODES], "episode_count": len(records)}}

  def report(self, s: dict, onroad) -> dict:
    return s["lane_turn"]

  def on_drive(self, route: str, s: dict, onroad=lambda: False) -> None:
    if s["lane_turn"]["episode_count"]:   # a drive with no blinker under the setting, or from before the planner, says nothing
      super().on_drive(route, s, onroad)
