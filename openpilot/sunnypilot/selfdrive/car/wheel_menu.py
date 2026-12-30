"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The wheel menu: up to eight favorite settings (chosen in sunnylink, from those it lets you change while driving,
or the bookmark), picked from the steering wheel and shown semi-transparent over the camera view so the road stays in sight.

  - Hold the distance button OPEN_FRAMES (0.5 s, the hold that switched Set Speed Assist) and the menu opens.
  - Up and down move through it; a press of the distance button picks the highlighted favorite. A toggle switches,
    the bookmark drops, and the menu closes.
  - A favorite with a range or options (Camera offset, Curve speed, ...) opens it instead: up and down step its
    value, a distance press saves it. Nothing is written until then.
  - With nothing pressed for IDLE_FRAMES (4 s) it closes; a value being adjusted is dropped, not saved.

Runs in card, before the cruise speed sees the buttons: while the menu is open, presses of the speed buttons (and
their releases) are taken out of carState, so the set speed never moves and a press can't engage. A release of a
press made before the menu opened still goes through, so the cruise helper's hold timers never stick. With the menu
on, the distance button reaches selfdrived only as a short press (press and release in one frame) when it wasn't the
menu's: the follow distance still steps on a short press, and selfdrived's own hold never fires.

Only with openpilot longitudinal: on a car whose own cruise reads the buttons, it would still see the presses.
"""
from opendbc.car import structs
from openpilot.cereal import custom
from openpilot.common.params import Params, ParamKeyType
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import Entry, favorites, load_catalog, step_value

ButtonType = structs.CarState.ButtonEvent.Type

PARAM = "WheelMenu"
OPEN_FRAMES = 50       # card runs at 100 Hz: a 0.5 s hold of the distance button
IDLE_FRAMES = 400      # 4 s with nothing pressed: back to the full road view
PICKED_SHOW_FRAMES = 150  # the UI shows what a pick changed for 1.5 s
PARAMS_FRAMES = 100

UP = (ButtonType.accelCruise, ButtonType.resumeCruise)
DOWN = (ButtonType.decelCruise, ButtonType.setCruise)
SPEED_BUTTONS = UP + DOWN


def _event(button_type, pressed: bool):
  return structs.CarState.ButtonEvent(pressed=bool(pressed), type=button_type)


def _copies(events) -> list:
  """Fresh copies of button events. CS is a capnp message in card: putting its own buttonEvents elements back into
  it blanks them (the list is re-made before they're read), and every up/down came out as unknown, released, so the
  set speed never changed (drive 00000051)."""
  return [_event(be.type, be.pressed) for be in events]


def read_value(params, entry: Entry):
  if entry.kind == "toggle":
    return params.get_bool(entry.key)
  return params.get(entry.key, return_default=True)


def write_value(params, entry: Entry, value) -> None:
  """Write in the setting's own type (a FLOAT setting gets a float, an INT one an int)."""
  if entry.kind == "toggle":
    params.put_bool(entry.key, bool(value))
    return
  t = params.get_type(entry.key) if hasattr(params, "get_type") else None
  if t == ParamKeyType.INT:
    value = int(round(float(value)))
  elif t == ParamKeyType.FLOAT:
    value = float(value)
  params.put(entry.key, value)


SLA_PROMPT = custom.LongitudinalPlanSP.SpeedLimit.AssistState.preActive


def sla_prompting(lp_sp) -> bool:
  """Speed Limit Assist is asking for + or - (its preActive prompt). Those presses are its, so the menu steps aside."""
  try:
    return lp_sp is not None and lp_sp.speedLimit.assist.state == SLA_PROMPT
  except Exception:
    return False


class WheelMenu:
  def __init__(self, CP: structs.CarParams, params: Params | None = None, catalog: dict[int, Entry] | None = None):
    self.long = CP.openpilotLongitudinalControl
    self.params = params or Params()
    self.frame = 0
    self.enabled = False
    self.items: list[Entry] = []
    self.open = False
    self.index = 0
    self.idle = 0
    self.gap_held = 0           # frames the distance button has been down, 0 while up
    self.gap_owned = False      # this distance press opened the menu: its release picks nothing
    self.owned: set = set()     # speed buttons pressed while open: their releases are the menu's too
    self.adjusting = False      # a favorite with a range or options is open: up and down step `pending`
    self.pending = None
    self.picked = -1            # the slot last picked, for the UI's note
    self.picked_frames = 0xFFFF
    self.failed = False
    try:  # built in card's __init__: a fault here must leave the menu off, never stop card from starting
      self.catalog = catalog if catalog is not None else load_catalog()
      self._read_params()
    except Exception:
      cloudlog.exception("wheel menu failed to start, off for this drive")
      self.catalog, self.failed = {}, True

  def _read_params(self) -> None:
    self.enabled = self.long and self.params.get_bool(PARAM)
    if not self.open:  # never change the list under someone using it
      self.items = favorites(self.params, self.catalog)

  def safe_update(self, CS, wm_msg, long_ready: bool, lp_sp=None) -> None:
    """update() and fill() for card: a fault here turns the menu off for the drive and leaves the buttons as the
    car sent them. card is the car's control loop; a menu must never stop it."""
    if self.failed:
      return
    events = _copies(CS.buttonEvents)
    try:
      self.update(CS, long_ready, sla_prompting(lp_sp))
      self.fill(wm_msg)
    except Exception:
      cloudlog.exception("wheel menu failed, off for this drive")
      self.failed = True
      CS.buttonEvents = events
      try:
        wm_msg.open = False
      except Exception:
        pass

  def update(self, CS, long_ready: bool = True, yield_buttons: bool = False) -> None:
    """Take the menu's presses out of CS.buttonEvents (in place) and step the menu. long_ready: openpilot
    longitudinal with nothing stock reading the buttons (Mazda's cruise before the radar takeover still does).
    yield_buttons: something else on screen wants up/down now (Speed Limit Assist's prompt): an open menu closes,
    with any change unsaved, and a hold doesn't open it, so the presses reach it. Releases of presses the menu
    already took are still swallowed, so none arrives on its own as a speed change."""
    self.frame += 1
    if self.frame % PARAMS_FRAMES == 0:
      self._read_params()
    self.picked_frames = min(self.picked_frames + 1, 0xFFFF)
    if not (self.enabled and long_ready and self.items):  # every favorite set to None: as if it were off
      if self.open or self.gap_held or self.owned:
        self._close()
        self.gap_held, self.gap_owned, self.owned = 0, False, set()
      return

    if yield_buttons and self.open:
      self._close()
    events_out = []
    gap_released = False
    for be in CS.buttonEvents:
      if be.type == ButtonType.gapAdjustCruise:
        if be.pressed:
          self.gap_held = max(self.gap_held, 1)
        else:
          gap_released = True
        continue  # the distance button reaches selfdrived only as the short press below
      if be.type in SPEED_BUTTONS:
        if be.pressed and self.open:
          self.owned.add(be.type)
          self._move(-1 if be.type in UP else 1)
          continue
        if not be.pressed and be.type in self.owned:
          self.owned.discard(be.type)
          continue
      if be.type == ButtonType.cancel and be.pressed and self.open:
        self._close()  # and cancel still does what it does
      events_out.append(_event(be.type, be.pressed))

    if self.gap_held and not gap_released:
      self.gap_held += 1
      if not self.open and self.gap_held >= OPEN_FRAMES and CS.cruiseState.available and self.items \
         and not yield_buttons:
        self.open, self.index, self.idle, self.gap_owned = True, 0, 0, True
        self.adjusting, self.pending = False, None

    if gap_released:
      held = self.gap_held
      self.gap_held = 0
      if self.gap_owned:
        self.gap_owned = False      # the hold that opened it
        self.idle = 0
      elif self.open:
        self._pick()
      elif held < OPEN_FRAMES:
        events_out += [_event(ButtonType.gapAdjustCruise, True), _event(ButtonType.gapAdjustCruise, False)]

    if self.open:
      pressed_now = self.gap_held or self.owned
      self.idle = 0 if pressed_now else self.idle + 1
      if self.idle >= IDLE_FRAMES or not CS.cruiseState.available:
        self._close()               # an adjustment not saved is dropped

    if events_out != [] or len(CS.buttonEvents):
      CS.buttonEvents = events_out  # fresh copies only (_copies)

  def _move(self, step: int) -> None:
    """step: -1 for up, +1 for down. In the list, up moves up; adjusting, up raises the value."""
    self.idle = 0
    if self.adjusting:
      self.pending = step_value(self.items[self.index], self.pending, -step)
      return
    self.index = (self.index + step) % len(self.items)

  def _pick(self) -> None:
    entry = self.items[self.index]
    if self.adjusting:
      write_value(self.params, entry, self.pending)
      self._picked()
      return
    if entry.adjustable:
      self.adjusting, self.pending, self.idle = True, read_value(self.params, entry), 0
      return
    if entry.kind == "toggle":
      write_value(self.params, entry, not read_value(self.params, entry))
    self._picked()                  # the bookmark is the UI's to send

  def _picked(self) -> None:
    self.picked, self.picked_frames = self.index, 0
    self._close()

  def _close(self) -> None:
    self.open = False
    self.idle = 0
    self.adjusting, self.pending = False, None

  def fill(self, wm) -> None:
    wm.open = self.open
    wm.index = self.index
    wm.picked = self.picked if self.picked_frames < PICKED_SHOW_FRAMES else -1
    wm.pickedFrames = self.picked_frames
    wm.favorites = [e.id for e in self.items]
    wm.adjusting = self.adjusting
    wm.pending = float(self.pending) if self.adjusting and self.pending is not None else 0.0
