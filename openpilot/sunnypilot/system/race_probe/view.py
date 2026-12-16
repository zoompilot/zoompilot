"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the Radar race test page says, for the mici and the tizi alike: one card and the buttons, from raceprobed's
status (RaceProbeStatus). Titles are lower case, the mici's style; the tizi capitalises them. No imports from the
UI, so it is tested on its own.
"""
from collections.abc import Callable
from typing import NamedTuple

ACTIONS = ("start", "stop")
TITLES = {"start": "start test", "stop": "stop"}
STALE_S = 5.0                   # raceprobed writes its status twice a second
START_GRACE_S = 8.0             # going offroad and starting raceprobed, when the page opened onroad

INTRO = "Finds the engine's radar read. Engine on, in park. Up to 40 min."
# what the driver does about each thing the run waits on (raceprobed.Car.blocker)
WAITING = {
  "ignition": ("start engine", "Start the engine and stay in park."),
  "engine": ("start engine", "Start the engine and stay in park."),
  "park": ("shift to park", "The test runs in park only."),
  "moving": ("stop the car", "The test runs stopped, in park."),
  "radar": ("no radar", "The radar is not sending."),
  "mrcc": ("cruise off", "Cancel MRCC."),
  "panda": ("starting", ""),
}
INTERRUPTED = {
  "ignition": "The ignition went off.",
  "engine": "The engine stopped.",
  "park": "The car left park.",
  "moving": "The car moved.",
  "radar": "The radar stopped sending.",
  "mrcc": "MRCC engaged.",
  "panda": "The panda left the test mode.",
}
ERRORS = {
  "no_race": "The panda did not race. Update and try again.",
  "no_telemetry": "No timing from the panda. Update and try again.",
  "bus_errors": "Stopped on CAN bus errors.",
  "analysis": "The result could not be worked out.",
  "crash": "The test stopped unexpectedly.",
}
INCONCLUSIVE = {
  "short": "Too little data. Run it again.",
  "partial": "The timing drifted too little to see every read. Run it again.",
  "contrast": "No clear read point. Run it again.",
  "no_echo": "This engine computer does not echo the request while parked.",
}


class Card(NamedTuple):
  title: str
  sub: str = ""
  bar: float | None = None        # 0..1, None for no bar
  detail: str = ""
  tone: str | None = None         # "busy" (shimmer), "warn", "error" or None
  sub_tone: str | None = None     # "busy": the small line shimmers, something is under way


def stale(st: dict | None, now: float, opened: float) -> bool:
  """raceprobed is not running: no status since the page opened (after a grace), or its last one is old. Idle with
  no page, raceprobed leaves its status alone, so an old one counts from the opening."""
  if not st:
    return now - opened > START_GRACE_S
  t = st.get("t")
  return isinstance(t, (int, float)) and now - max(t, opened) > STALE_S


def busy(st: dict | None) -> bool:
  return (st or {}).get("state") in ("waiting", "running")


def closes(st: dict | None) -> bool:
  """The car left park: the page closes, so the device goes onroad. A run ends on its own first (park, moving)."""
  return bool((st or {}).get("drive")) and (st or {}).get("state") != "running"


def _ms(us) -> str:
  return f"{float(us) / 1000:.2f} ms"


SUBMITTED, SUBMITTING, OFFLINE = "submitted to zoompilot ✓", "submitting to zoompilot...", "connect wifi to submit"


def submission(r: dict | None, queued: Callable[[str], bool], online: bool) -> str:
  """Whether the result reached zoompilot: its report has left the outbox. Empty for a result from before reports."""
  name = (r or {}).get("report")
  if not isinstance(name, str) or not name:
    return ""
  if not queued(name):
    return SUBMITTED
  return SUBMITTING if online else OFFLINE


def result_card(r: dict, sent: str = "") -> Card:
  """sent is submission()'s line; it takes the small line under the title."""
  return _result_card(r, sent)._replace(sub_tone="busy" if sent == SUBMITTING else None)


def _result_card(r: dict, sent: str) -> Card:
  when = r.get("time") or ""
  outcome = r.get("outcome")
  if outcome == "read":
    # the title and the line under it are for the driver; the numbers are for zoompilot:
    # the read (q, ms from the read's tick to 0xFD) or, off the four expected points, its time before 0xFD
    q = r.get("q_ms")
    where = f"Read {q}" if q is not None else "Read"
    numbers = f"{where} ({_ms(r.get('read_us') or 0)}), fit {100 * float(r.get('score') or 0):.0f}%. {when}".strip()
    if r.get("covered"):
      return Card("timing ok", sent or "the race covers this engine", None, numbers)
    return Card("timing differs", sent, None, numbers, "warn")
  dated = (lambda text: f"{text} {when}".strip()) if sent else (lambda text: text)
  if outcome == "takes_all":
    return Card("no lost reads", sent or when, None, dated(f"Every frame taken over {int(r.get('cycles') or 0)} cycles."))
  return Card("no result", sent or when, None, dated(INCONCLUSIVE.get(r.get("why") or "", "Run it again.")), "warn")


def card(st: dict | None, is_stale: bool = False, sent: str = "") -> Card:
  st = st or {}
  state = st.get("state")
  if is_stale:
    return Card("not running", "", None, "The test runs offroad. Open it parked.", "warn")
  if state is None:
    return Card("starting", "", None, "", "busy")
  if state == "waiting":
    title, detail = WAITING.get(st.get("blocker") or "", WAITING["panda"])
    return Card(title, "", None, detail, "busy" if title == "starting" else None)
  if state == "running":
    frac = min(max(float(st.get("progress") or 0.0), 0.0), 1.0)
    eta = st.get("eta_s")
    left = f" | {max(1, round(float(eta) / 60))} min left" if isinstance(eta, (int, float)) else ""
    return Card("testing", f"{100 * frac:.0f}%{left}", frac, "Stay in park, engine on.", "busy")
  end, why = st.get("end"), st.get("why") or ""
  if end == "interrupted":
    return Card("stopped", "", None, INTERRUPTED.get(why, "The car was not ready."), "warn")
  if end == "stopped" and why == "page":
    return Card("stopped", "", None, "The page closed. The test runs while this page is open.", "warn")
  if end == "error":
    return Card("failed", "", None, ERRORS.get(why, ERRORS["crash"]), "error")
  r = st.get("result")
  if isinstance(r, dict):
    return result_card(r, sent)
  return Card("radar race test", "", None, INTRO)


def buttons(st: dict | None, is_stale: bool = False) -> list[tuple[str, bool]]:
  """The actions on offer, in order, each with whether it can be tapped."""
  if busy(st) and not is_stale:
    return [("stop", True)]
  return [("start", bool(st) and not is_stale)]
