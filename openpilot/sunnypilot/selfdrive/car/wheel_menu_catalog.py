"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the wheel menu's four favorites can be: settings sunnylink already lets you change while driving, and a bookmark.

A setting is eligible only if sunnylink's own rules for it (settings_ui.json) carry no "offroad only", no "not while
engaged" and no "needs an onroad cycle", anywhere: what can't change in motion there can't here. Each has a fixed id
(the favorites are stored as ids, WheelMenuFavorite1-4, since sunnylink's option widgets hold numbers); ids are never
reused. Labels, options, ranges and units come from settings_ui.json, so they match sunnylink; LABELS only shortens
titles too long for a row.
"""
import json
import os
from dataclasses import dataclass, field

# sunnypilot/selfdrive/car -> sunnypilot/sunnylink: found from here, whatever the checkout's layout
SETTINGS_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "sunnylink", "settings_ui.json")
FAVORITE_PARAMS = tuple(f"WheelMenuFavorite{n}" for n in range(1, 9))  # up to 8; the menu shows 4 at a time and scrolls
BOOKMARK_ID = 4
NONE_ID = 0  # a slot left empty: the menu shows only the others, with no gap
BOOKMARK_KEY = "bookmark"
NOT_IN_MOTION = ("offroad_only", "not_engaged")

# Fixed ids. Never renumber or reuse: a favorite is stored as one. Left out though sunnylink allows them in motion:
# WheelMenu (picking it would close the menu for good), and device and service settings no one changes from the wheel
# (DeviceBootMode, MaxTimeOffroad, OnroadUploads, EnableGithubRunner, EnableCopyparty, QuickBootToggle,
# ShowAdvancedControls).
_ALL_IDS: dict[int, str] = {
  1: "ExperimentalModeSetSpeed", 2: "RainbowMode", 3: "HomeShowActiveModel", BOOKMARK_ID: BOOKMARK_KEY,
  5: "LongitudinalPersonality",  # 6-8: kept for Stop Sign Assist's settings, when it merges
  9: "CurveSpeedProfile", 10: "SpeedLimitMode", 11: "SpeedLimitPolicy", 12: "SpeedLimitOffsetType",
  13: "SpeedLimitValueOffset", 14: "CustomAccShortPressIncrement", 15: "CustomAccLongPressIncrement",
  16: "DisengageOnAccelerator", 17: "AutoLaneChangeTimer", 18: "AutoLaneChangeNudgeUnder",
  19: "AutoLaneChangeNudgeUnderSpeed", 20: "RoadEdgeLaneChangeEnabled", 21: "LaneChangeSmoothing",
  22: "AutoLaneChangeBsmDelay", 23: "BlinkerPauseLateralControl", 24: "BlinkerMinLateralControlSpeed",
  25: "BlinkerLateralReengageDelay", 26: "Blendful", 27: "BigModelSmoothing", 28: "LaneTurnDesire",
  29: "LaneTurnValue", 30: "LagdToggle", 31: "LagdToggleDelay", 32: "CameraOffset",
  33: "OnroadScreenOffBrightness", 34: "OnroadScreenOffTimer", 35: "InteractivityTimeout", 36: "ScreenSaverEnabled",
  37: "ScreenSaverTimeout", 38: "BlindSpot", 39: "TorqueBar", 40: "LaneCenterUI", 41: "ConfidenceBall",
  42: "ShowTurnSignals", 43: "RoadNameToggle", 44: "StandstillTimer", 45: "RocketFuel", 46: "ChevronInfo",
  47: "DevUIInfo", 48: "TrueVEgoUI", 49: "HideVEgoUI", 50: "GreenLightAlert", 51: "LeadDepartAlert",
  52: "IsLdwEnabled", 53: "AlwaysOnDM", 54: "IsMetric", 55: "QuietMode", 56: "NavigationEnabled", 57: "ShowDebugInfo",
}
# Taken off the pickers after a first look from the wheel (2026-12-30): display, blind spot, blinker, nudge and
# button-step settings no one changes while driving, and personality (the distance button's own job). Their ids
# stay retired, never reused; a slot set to one takes its default.
RETIRED = (5, 14, 15, 16, 18, 19, 22, 23, 24, 25, 33, 34, 35, 36, 37, 38, 44, 45, 49, 53, 54)
IDS: dict[int, str] = {i: key for i, key in _ALL_IDS.items() if i not in RETIRED}

# sunnylink's pickers list the favorites by group, "Group · name" (the menu itself shows just the name)
GROUP_ORDER = ("Driving", "Speed limit", "Lanes", "Alerts", "Screen")
GROUPS: dict[str, str] = {
  "ExperimentalModeSetSpeed": "Driving", "CurveSpeedProfile": "Driving", "BigModelSmoothing": "Driving",
  "LagdToggle": "Driving", "LagdToggleDelay": "Driving", "CameraOffset": "Driving",
  "SpeedLimitMode": "Speed limit", "SpeedLimitPolicy": "Speed limit", "SpeedLimitValueOffset": "Speed limit",
  "SpeedLimitOffsetType": "Speed limit",
  "AutoLaneChangeTimer": "Lanes", "RoadEdgeLaneChangeEnabled": "Lanes", "LaneChangeSmoothing": "Lanes", "Blendful": "Lanes",
  "LaneTurnDesire": "Lanes", "LaneTurnValue": "Lanes", "IsLdwEnabled": "Lanes",
  "GreenLightAlert": "Alerts", "LeadDepartAlert": "Alerts", "QuietMode": "Alerts", "NavigationEnabled": "Alerts",
  "RainbowMode": "Screen", "HomeShowActiveModel": "Screen", "ChevronInfo": "Screen", "ConfidenceBall": "Screen",
  "DevUIInfo": "Screen", "LaneCenterUI": "Screen", "RoadNameToggle": "Screen", "TorqueBar": "Screen", "TrueVEgoUI": "Screen",
  "ShowDebugInfo": "Screen", "ShowTurnSignals": "Screen",
}
PICKER_NAMES = {"SpeedLimitMode": "Mode"}  # where the name would repeat its group


def picker_label(entry: "Entry") -> str:
  """The favorite's name in sunnylink's pickers: its group first, so a list of 36 reads by section."""
  group = GROUPS.get(entry.key)
  return f"{group} \u00b7 {PICKER_NAMES.get(entry.key, entry.label)}" if group else entry.label


def picker_order(entry: "Entry") -> tuple:
  """None, then the bookmark, then the groups in GROUP_ORDER, alphabetical within each."""
  if entry.id == BOOKMARK_ID:
    return (0, "")
  group = GROUPS.get(entry.key)
  return (1 + (GROUP_ORDER.index(group) if group in GROUP_ORDER else len(GROUP_ORDER)), picker_label(entry).lower())
DEFAULT_FAVORITES = (1, 2, 3, BOOKMARK_ID, NONE_ID, NONE_ID, NONE_ID, NONE_ID)

LABELS: dict[str, str] = {  # short labels where sunnylink's titles don't fit a row
  "ExperimentalModeSetSpeed": "Set Speed Assist", "RainbowMode": "Rainbow mode", "HomeShowActiveModel": "Model on home",
  BOOKMARK_KEY: "Drop a bookmark", "LongitudinalPersonality": "Personality",
  "CurveSpeedProfile": "Curve speed",
  "SpeedLimitMode": "Speed limit", "SpeedLimitPolicy": "Limit source", "SpeedLimitOffsetType": "Limit offset type",
  "SpeedLimitValueOffset": "Limit offset", "CustomAccShortPressIncrement": "Short press step",
  "CustomAccLongPressIncrement": "Long press step", "DisengageOnAccelerator": "Gas disengages",
  "AutoLaneChangeTimer": "Auto lane change", "AutoLaneChangeNudgeUnder": "Nudge under",
  "AutoLaneChangeNudgeUnderSpeed": "Nudge under speed", "RoadEdgeLaneChangeEnabled": "Road edge block",
  "LaneChangeSmoothing": "Lane change smooth", "AutoLaneChangeBsmDelay": "Blind spot delay",
  "BlinkerPauseLateralControl": "Blinker pauses steer", "BlinkerMinLateralControlSpeed": "Blinker pause under",
  "BlinkerLateralReengageDelay": "Re-engage delay", "Blendful": "Lane center assist", "BigModelSmoothing": "Smooth big model",
  "LaneTurnDesire": "Lane turn desires", "LaneTurnValue": "Lane turn speed", "LagdToggle": "Live steer delay",
  "LagdToggleDelay": "Steer delay", "CameraOffset": "Camera offset", "OnroadScreenOffBrightness": "Onroad brightness",
  "OnroadScreenOffTimer": "Brightness delay", "InteractivityTimeout": "Interactivity", "ScreenSaverEnabled": "Screen saver",
  "ScreenSaverTimeout": "Saver duration", "BlindSpot": "Blind spot", "TorqueBar": "Steering arc",
  "LaneCenterUI": "Lane center gauge", "ConfidenceBall": "Confidence ball", "ShowTurnSignals": "Turn signals",
  "RoadNameToggle": "Road name", "StandstillTimer": "Standstill timer", "RocketFuel": "Accel bar",
  "ChevronInfo": "Chevron metrics", "DevUIInfo": "Developer UI", "TrueVEgoUI": "True speed", "HideVEgoUI": "Hide speed",
  "GreenLightAlert": "Green light alert", "LeadDepartAlert": "Lead depart alert", "IsLdwEnabled": "Lane departure warn",
  "AlwaysOnDM": "Always-on DM", "IsMetric": "Metric", "QuietMode": "Quiet mode", "NavigationEnabled": "Navigation",
  "ShowDebugInfo": "UI debug",
}


@dataclass(frozen=True)
class Entry:
  id: int
  key: str
  label: str
  kind: str                      # "toggle", "choice" (options), "range" (min/max/step), "action" (the bookmark)
  options: tuple = field(default_factory=tuple)   # ((value, label), ...) for a choice
  min: float = 0.0
  max: float = 0.0
  step: float = 1.0
  unit: object = None            # a string, or {"metric": ..., "imperial": ...}

  @property
  def adjustable(self) -> bool:
    return self.kind in ("choice", "range")


def _items(node):
  if isinstance(node, dict):
    if "key" in node and "widget" in node:
      yield node
    for v in node.values():
      yield from _items(v)
  elif isinstance(node, list):
    for v in node:
      yield from _items(v)


def changeable_in_motion(meta: dict) -> bool:
  """sunnylink's own rule: nothing that stops it changing while driving, anywhere in the item's rules."""
  rules = json.dumps(meta.get("enablement", []))
  if any(f'"{t}"' in rules for t in NOT_IN_MOTION):
    return False
  return not meta.get("needs_onroad_cycle") and not meta.get("blocked") and meta.get("widget") != "info"


def settings_meta(path: str = SETTINGS_JSON) -> dict[str, dict]:
  with open(path) as f:
    data = json.load(f)
  meta: dict[str, dict] = {}
  for item in _items(data):
    meta.setdefault(item["key"], item)
  return meta


def _entry(i: int, key: str, meta: dict) -> Entry | None:
  label = LABELS.get(key, meta.get("title", key))
  widget = meta.get("widget")
  if widget == "toggle":
    return Entry(i, key, label, "toggle")
  options = tuple((o["value"], str(o.get("label", o["value"]))) for o in meta.get("options", []) if isinstance(o, dict))
  if options:
    return Entry(i, key, label, "choice", options=options)
  if all(k in meta for k in ("min", "max")):
    return Entry(i, key, label, "range", min=float(meta["min"]), max=float(meta["max"]),
                 step=float(meta.get("step", 1)), unit=meta.get("unit"))
  return None


def load_catalog(path: str = SETTINGS_JSON) -> dict[int, Entry]:
  """id -> Entry, for the ids whose sunnylink setting is still there and still changeable in motion."""
  catalog = {BOOKMARK_ID: Entry(BOOKMARK_ID, BOOKMARK_KEY, LABELS[BOOKMARK_KEY], "action")}
  try:
    meta = settings_meta(path)
  except (OSError, ValueError):
    meta = {}
  for i, key in IDS.items():
    if key == BOOKMARK_KEY or key not in meta or not changeable_in_motion(meta[key]):
      continue
    entry = _entry(i, key, meta[key])
    if entry is not None:
      catalog[i] = entry
  return catalog


def favorites(params, catalog: dict[int, Entry]) -> list[Entry]:
  """The favorites, in order, less any slot set to None (NONE_ID): the rows below move up, no gap. A slot set to an
  id that isn't (or is no longer) eligible takes its default."""
  out = []
  for slot, param in enumerate(FAVORITE_PARAMS):
    try:
      i = int(params.get(param, return_default=True))
    except (TypeError, ValueError):
      i = -1
    entry = catalog.get(i) if i != NONE_ID else None
    if entry is None and i != NONE_ID and DEFAULT_FAVORITES[slot] != NONE_ID:
      entry = catalog.get(DEFAULT_FAVORITES[slot]) or catalog[BOOKMARK_ID]
    if entry is not None:
      out.append(entry)
  return out


def unit_text(entry: Entry, metric: bool) -> str:
  if isinstance(entry.unit, dict):
    return str(entry.unit.get("metric" if metric else "imperial", ""))
  if entry.unit == "second":
    return "s"
  if entry.unit == "meters":
    return "m"
  return str(entry.unit or "")


def value_text(entry: Entry, value, metric: bool = False) -> str:
  """How a value reads in a row's pill: on/off, an option's label, or a number with its unit."""
  if entry.kind == "toggle":
    return "on" if value else "off"
  if entry.kind == "choice":
    for v, label in entry.options:
      if v == value:
        return label
    return str(value)
  if entry.kind == "range":
    decimals = max(0, len(f"{entry.step:g}".split(".")[1]) if "." in f"{entry.step:g}" else 0)
    unit = unit_text(entry, metric)
    return f"{float(value or 0):.{decimals}f}{' ' + unit if unit else ''}"
  return ""


def step_value(entry: Entry, value, direction: int):
  """One step up (+1) or down (-1): a range clamps at its ends, a choice moves through its options and stops at the
  ends too (no wrap: holding past the end mustn't jump to the other extreme)."""
  if entry.kind == "range":
    v = float(value if value is not None else entry.min) + direction * entry.step
    v = min(max(v, entry.min), entry.max)
    return round(v, 6)
  if entry.kind == "choice":
    values = [v for v, _ in entry.options]
    i = values.index(value) if value in values else 0
    return values[min(max(i + direction, 0), len(values) - 1)]
  return value
