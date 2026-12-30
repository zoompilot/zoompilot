"""The wheel menu: opened by a distance-button hold, moved with up and down, picked with the distance button, closed
after 4 s idle. Its presses never reach the cruise speed or selfdrived."""
from types import SimpleNamespace as NS

from opendbc.car import structs
from openpilot.sunnypilot.selfdrive.car import wheel_menu as wm
from openpilot.common.params import ParamKeyType
from openpilot.sunnypilot.selfdrive.car.wheel_menu import WheelMenu
from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import BOOKMARK_ID, load_catalog

BT = structs.CarState.ButtonEvent.Type


TYPES = {"SpeedLimitValueOffset": ParamKeyType.INT, "CurveSpeedProfile": ParamKeyType.INT,
         "CameraOffset": ParamKeyType.FLOAT}
DEFAULTS = {"WheelMenuFavorite1": 1, "WheelMenuFavorite2": 2, "WheelMenuFavorite3": 3, "WheelMenuFavorite4": 4,
            **{f"WheelMenuFavorite{n}": 0 for n in range(5, 9)},
            "SpeedLimitValueOffset": 0, "CurveSpeedProfile": 1, "CameraOffset": 0.0}
CATALOG = load_catalog()


class FakeParams:
  def __init__(self, **values):
    self.values = {"WheelMenu": True, **values}

  def get_bool(self, key):
    return bool(self.values.get(key, False))

  def get(self, key, return_default=False):
    return self.values.get(key, DEFAULTS.get(key) if return_default else None)

  def get_type(self, key):
    return TYPES.get(key, ParamKeyType.BOOL)

  def put_bool(self, key, val, block=False):
    self.values[key] = bool(val)

  def put(self, key, val, block=False):
    self.values[key] = val


def cs(*events, available=True):
  return NS(buttonEvents=[structs.CarState.ButtonEvent(pressed=p, type=t) for t, p in events],
            cruiseState=NS(available=available))


def menu(**values):
  return WheelMenu(NS(openpilotLongitudinalControl=True), FakeParams(**values), CATALOG)


def step(m, *events, long_ready=True, available=True):
  c = cs(*events, available=available)
  m.update(c, long_ready)
  return [(be.type, be.pressed) for be in c.buttonEvents]


def hold_open(m):
  out = step(m, (BT.gapAdjustCruise, True))
  for _ in range(wm.OPEN_FRAMES):
    out += step(m)
  assert m.open
  out += step(m, (BT.gapAdjustCruise, False))
  assert m.open  # releasing the hold that opened it picks nothing
  return out


def test_a_distance_hold_opens_it_and_reaches_selfdrived_as_nothing():
  m = menu()
  out = hold_open(m)
  assert out == []  # no gap events: no personality step, and selfdrived's own hold never fires
  assert m.index == 0


def test_a_short_distance_press_still_steps_the_follow_distance():
  m = menu()
  out = step(m, (BT.gapAdjustCruise, True))
  for _ in range(10):
    out += step(m)
  out += step(m, (BT.gapAdjustCruise, False))
  assert out == [(BT.gapAdjustCruise, True), (BT.gapAdjustCruise, False)]  # one short press, on release
  assert not m.open


def test_up_and_down_move_it_and_never_reach_the_cruise_speed():
  m = menu()
  hold_open(m)
  assert step(m, (BT.decelCruise, True)) == [] and m.index == 1
  assert step(m, (BT.decelCruise, False)) == []  # the release would have changed the speed
  assert step(m, (BT.accelCruise, True), (BT.accelCruise, False)) == [] and m.index == 0
  assert step(m, (BT.resumeCruise, True)) == [] and m.index == len(m.items) - 1  # wraps
  assert step(m, (BT.resumeCruise, False)) == []
  assert step(m, (BT.setCruise, True), (BT.setCruise, False)) == [] and m.index == 0  # set can't engage either


def test_a_speed_button_held_before_it_opened_is_still_let_go():
  m = menu()
  assert step(m, (BT.accelCruise, True)) == [(BT.accelCruise, True)]
  hold_open(m)
  assert step(m, (BT.accelCruise, False)) == [(BT.accelCruise, False)]  # the cruise helper's timer ends


def test_a_distance_press_picks_and_closes():
  m = menu(RainbowMode=False)
  hold_open(m)
  step(m, (BT.decelCruise, True), (BT.decelCruise, False))
  assert m.items[m.index].key == "RainbowMode"
  assert step(m, (BT.gapAdjustCruise, True)) == []
  assert step(m, (BT.gapAdjustCruise, False)) == []
  assert not m.open and m.params.values["RainbowMode"] is True
  assert m.picked == 1


def test_the_first_item_is_set_speed_assist():
  m = menu(ExperimentalModeSetSpeed=True)
  hold_open(m)
  step(m, (BT.gapAdjustCruise, True), (BT.gapAdjustCruise, False))
  assert m.params.values["ExperimentalModeSetSpeed"] is False


def test_a_bookmark_pick_is_left_to_the_ui():
  m = menu()
  hold_open(m)
  for _ in range(3):
    step(m, (BT.decelCruise, True), (BT.decelCruise, False))
  step(m, (BT.gapAdjustCruise, True), (BT.gapAdjustCruise, False))
  w = NS()
  m.fill(w)
  assert not w.open and w.picked == 3 and w.pickedFrames == 0 and w.favorites[3] == BOOKMARK_ID


def test_it_closes_after_4_s_with_nothing_pressed():
  m = menu()
  hold_open(m)
  for _ in range(wm.IDLE_FRAMES - 2):
    step(m)
  assert m.open
  step(m, (BT.decelCruise, True), (BT.decelCruise, False))  # a press starts the 4 s again
  for _ in range(wm.IDLE_FRAMES - 2):
    step(m)
  assert m.open
  step(m)
  step(m)
  assert not m.open


def test_off_or_not_ready_it_changes_nothing():
  for m, ready in ((menu(WheelMenu=False), True), (menu(), False)):
    out = step(m, (BT.gapAdjustCruise, True), long_ready=ready)
    for _ in range(wm.OPEN_FRAMES + 5):
      out += step(m, long_ready=ready)
    out += step(m, (BT.decelCruise, True), (BT.gapAdjustCruise, False), long_ready=ready)
    assert not m.open
    assert out == [(BT.gapAdjustCruise, True), (BT.decelCruise, True), (BT.gapAdjustCruise, False)]


def test_cancel_closes_it_and_still_cancels():
  m = menu()
  hold_open(m)
  assert step(m, (BT.cancel, True)) == [(BT.cancel, True)]
  assert not m.open


def test_it_closes_when_cruise_goes_unavailable():
  m = menu()
  hold_open(m)
  step(m, available=False)
  assert not m.open


def test_a_fault_turns_it_off_and_leaves_the_buttons_alone():
  m = menu()

  def boom(*a, **k):
    raise RuntimeError("bug")
  m.update = boom
  c = cs((BT.decelCruise, True))
  w = NS(open=True)
  m.safe_update(c, w, True)
  assert m.failed and w.open is False
  assert [(be.type, be.pressed) for be in c.buttonEvents] == [(BT.decelCruise, True)]
  m.safe_update(c, w, True)  # and stays out of the way


def capnp_cs(*events, available=True):
  """A CarState as card has it: a capnp message, events inside its own list (as VW's carstate builds them)."""
  from opendbc.car.structs import car
  c = car.CarState.new_message()
  c.buttonEvents = [structs.CarState.ButtonEvent(pressed=p, type=t) for t, p in events]
  c.cruiseState.available = available
  return c


def test_on_a_capnp_car_state_a_closed_menu_passes_every_press_as_it_came():
  # drive 00000051: putting the message's own elements back blanked them; every up/down came out "unknown,
  # released" and the set speed never changed
  m = menu()
  for name in ("accelCruise", "decelCruise", "setCruise", "resumeCruise", "cancel"):
    for pressed in (True, False):
      c = capnp_cs((getattr(BT, name), pressed))
      m.safe_update(c, NS(), True)
      assert [(str(be.type), be.pressed) for be in c.buttonEvents] == [(name, pressed)]


def test_on_a_capnp_car_state_the_menu_still_works():
  m = menu(RainbowMode=False)
  c = capnp_cs((BT.gapAdjustCruise, True))
  m.safe_update(c, NS(), True)
  for _ in range(wm.OPEN_FRAMES):
    m.safe_update(capnp_cs(), NS(), True)
  c = capnp_cs((BT.gapAdjustCruise, False), (BT.decelCruise, True))
  m.safe_update(c, NS(), True)
  assert m.open and m.index == 1 and len(c.buttonEvents) == 0
  c = capnp_cs((BT.decelCruise, False), (BT.gapAdjustCruise, True))
  m.safe_update(c, NS(), True)
  assert len(c.buttonEvents) == 0
  c = capnp_cs((BT.gapAdjustCruise, False))
  m.safe_update(c, NS(), True)
  assert not m.open and m.params.values["RainbowMode"] is True and len(c.buttonEvents) == 0
  c = capnp_cs((BT.gapAdjustCruise, True), (BT.gapAdjustCruise, False))  # a short press, closed: passes as one
  m.safe_update(c, NS(), True)
  assert [(str(be.type), be.pressed) for be in c.buttonEvents] == [("gapAdjustCruise", True), ("gapAdjustCruise", False)]


def test_a_fault_on_a_capnp_car_state_leaves_the_presses_intact():
  m = menu()

  def boom(*a, **k):
    raise RuntimeError("bug")
  m.update = boom
  c = capnp_cs((BT.decelCruise, True))
  m.safe_update(c, NS(), True)
  assert [(str(be.type), be.pressed) for be in c.buttonEvents] == [("decelCruise", True)]


def pick(m):
  step(m, (BT.gapAdjustCruise, True))
  step(m, (BT.gapAdjustCruise, False))


def press(m, t):
  step(m, (t, True))
  step(m, (t, False))


def test_the_favorites_come_from_their_settings_and_fall_back_to_defaults():
  m = menu(WheelMenuFavorite1=13, WheelMenuFavorite2=999, WheelMenuFavorite3=9)
  assert [e.key for e in m.items] == ["SpeedLimitValueOffset", "RainbowMode", "CurveSpeedProfile", "bookmark"]


def test_a_range_favorite_opens_steps_and_saves_only_on_a_distance_press():
  m = menu(WheelMenuFavorite1=13, SpeedLimitValueOffset=0)  # Limit offset, -30..30
  hold_open(m)
  pick(m)
  assert m.open and m.adjusting and m.pending == 0
  press(m, BT.accelCruise)                  # up raises it
  press(m, BT.accelCruise)
  press(m, BT.decelCruise)
  assert m.pending == 1 and m.params.values["SpeedLimitValueOffset"] == 0  # nothing written yet
  pick(m)
  assert not m.open and m.params.values["SpeedLimitValueOffset"] == 1 and isinstance(m.params.values["SpeedLimitValueOffset"], int)


def test_a_range_stops_at_its_ends():
  m = menu(WheelMenuFavorite1=13, SpeedLimitValueOffset=28)
  hold_open(m)
  pick(m)
  for _ in range(5):
    press(m, BT.accelCruise)
  assert m.pending == 30
  for _ in range(70):
    press(m, BT.decelCruise)
  assert m.pending == -30


def test_an_adjustment_left_alone_is_dropped_not_saved():
  m = menu(WheelMenuFavorite1=13, SpeedLimitValueOffset=0)
  hold_open(m)
  pick(m)
  press(m, BT.accelCruise)
  for _ in range(wm.IDLE_FRAMES + 2):
    step(m)
  assert not m.open and not m.adjusting and m.params.values["SpeedLimitValueOffset"] == 0


def test_cancel_drops_an_adjustment():
  m = menu(WheelMenuFavorite1=13, SpeedLimitValueOffset=0)
  hold_open(m)
  pick(m)
  press(m, BT.accelCruise)
  step(m, (BT.cancel, True))
  assert not m.open and m.params.values["SpeedLimitValueOffset"] == 0


def test_a_choice_favorite_steps_through_its_options():
  m = menu(WheelMenuFavorite1=9, CurveSpeedProfile=1)  # Curve speed: Gentle 0, Normal 1, Sporty 2
  hold_open(m)
  pick(m)
  press(m, BT.accelCruise)
  assert m.pending == 2
  press(m, BT.accelCruise)
  assert m.pending == 2                     # stops at the end, no wrap to Gentle
  pick(m)
  assert m.params.values["CurveSpeedProfile"] == 2


def test_a_float_range_writes_a_float():
  m = menu(WheelMenuFavorite1=32, CameraOffset=0.0)  # Camera offset, -0.35..0.35 m by 0.01
  hold_open(m)
  pick(m)
  press(m, BT.accelCruise)
  pick(m)
  assert m.params.values["CameraOffset"] == 0.01 and isinstance(m.params.values["CameraOffset"], float)


def test_the_list_never_changes_while_open():
  m = menu()
  hold_open(m)
  m.params.values["WheelMenuFavorite1"] = 13
  m._read_params()
  assert m.items[0].key == "ExperimentalModeSetSpeed"
  step(m, (BT.cancel, True))
  m._read_params()
  assert m.items[0].key == "SpeedLimitValueOffset"


def test_a_fault_while_starting_leaves_it_off_not_card():
  class Broken(FakeParams):
    def get_bool(self, key):
      raise RuntimeError("bug")
  m = WheelMenu(NS(openpilotLongitudinalControl=True), Broken(), CATALOG)
  assert m.failed
  c = cs((BT.decelCruise, True))
  m.safe_update(c, NS(), True)
  assert [(be.type, be.pressed) for be in c.buttonEvents] == [(BT.decelCruise, True)]


# drive feedback: the menu showed over Speed Limit Assist's prompt. Its + and - are the prompt's.
def prompt_step(m, *events, prompt=True):
  c = cs(*events)
  m.update(c, True, prompt)
  return [(be.type, be.pressed) for be in c.buttonEvents]


def test_a_speed_limit_prompt_closes_it_unsaved_and_up_reaches_the_prompt():
  m = menu(WheelMenuFavorite1=13, SpeedLimitValueOffset=0)
  hold_open(m)
  pick(m)
  press(m, BT.accelCruise)
  assert m.adjusting and m.pending == 1
  assert prompt_step(m) == [] and not m.open
  assert m.params.values["SpeedLimitValueOffset"] == 0  # the unsaved change is dropped
  assert prompt_step(m, (BT.accelCruise, True)) == [(BT.accelCruise, True)]
  assert prompt_step(m, (BT.accelCruise, False)) == [(BT.accelCruise, False)]


def test_a_hold_during_a_speed_limit_prompt_does_not_open_it():
  m = menu()
  prompt_step(m, (BT.gapAdjustCruise, True))
  for _ in range(wm.OPEN_FRAMES + 10):
    prompt_step(m)
  assert not m.open
  prompt_step(m, (BT.gapAdjustCruise, False))
  assert not m.open
  hold_open(m)  # and once the prompt is gone it opens as always


def test_a_press_the_menu_took_is_not_let_go_as_a_speed_change_when_a_prompt_closes_it():
  m = menu()
  hold_open(m)
  assert step(m, (BT.accelCruise, True)) == []
  assert prompt_step(m) == [] and not m.open
  assert prompt_step(m, (BT.accelCruise, False)) == []  # its release alone would raise the set speed


def test_card_passes_the_speed_limit_state():
  from openpilot.cereal import custom
  states = custom.LongitudinalPlanSP.SpeedLimit.AssistState
  assert wm.sla_prompting(NS(speedLimit=NS(assist=NS(state=states.preActive))))
  assert not wm.sla_prompting(NS(speedLimit=NS(assist=NS(state=states.active))))
  assert not wm.sla_prompting(None) and not wm.sla_prompting(NS())  # anything odd: no prompt, never a fault
  m = menu()
  hold_open(m)
  c = cs()
  m.safe_update(c, NS(), True, NS(speedLimit=NS(assist=NS(state=states.preActive))))
  assert not m.open and not m.failed


# None in a slot: that row is left out and the others move up, no gap
def test_a_slot_set_to_none_is_left_out_and_the_rest_move_up():
  m = menu(WheelMenuFavorite1=0, WheelMenuFavorite2=13, WheelMenuFavorite3=0, WheelMenuFavorite4=4)
  assert [e.key for e in m.items] == ["SpeedLimitValueOffset", "bookmark"]
  hold_open(m)
  press(m, BT.decelCruise)
  assert m.index == 1
  press(m, BT.decelCruise)
  assert m.index == 0  # wraps over two rows, not four


def test_every_slot_none_is_as_if_the_menu_were_off():
  m = menu(WheelMenuFavorite1=0, WheelMenuFavorite2=0, WheelMenuFavorite3=0, WheelMenuFavorite4=0)
  assert m.items == []
  out = step(m, (BT.gapAdjustCruise, True))
  for _ in range(wm.OPEN_FRAMES + 20):
    out += step(m)
  out += step(m, (BT.gapAdjustCruise, False))
  assert not m.open
  assert out == [(BT.gapAdjustCruise, True), (BT.gapAdjustCruise, False)]  # the hold reaches selfdrived as it came
  assert step(m, (BT.accelCruise, True), (BT.accelCruise, False)) == [(BT.accelCruise, True), (BT.accelCruise, False)]


def test_up_to_eight_favorites_in_any_slots():
  m = menu(WheelMenuFavorite1=13, WheelMenuFavorite2=0, WheelMenuFavorite3=0, WheelMenuFavorite4=2,
           WheelMenuFavorite6=9, WheelMenuFavorite8=4)
  assert [e.key for e in m.items] == ["SpeedLimitValueOffset", "RainbowMode", "CurveSpeedProfile", "bookmark"]
  m = menu(**{f"WheelMenuFavorite{n}": i for n, i in zip(range(1, 9), (1, 2, 3, 4, 9, 10, 11, 13), strict=True)})
  assert len(m.items) == 8
  hold_open(m)
  for _ in range(7):
    press(m, BT.decelCruise)
  assert m.index == 7
  press(m, BT.decelCruise)
  assert m.index == 0  # wraps over all eight


def test_a_bad_id_in_a_new_slot_is_left_out_not_a_bookmark():
  m = menu(WheelMenuFavorite5=999)
  assert [e.key for e in m.items] == ["ExperimentalModeSetSpeed", "RainbowMode", "HomeShowActiveModel", "bookmark"]


def test_a_slot_set_to_a_retired_favorite_takes_its_default():
  m = menu(WheelMenuFavorite1=54, WheelMenuFavorite5=45)  # Metric and Accel bar, taken off the pickers
  assert [e.key for e in m.items] == ["ExperimentalModeSetSpeed", "RainbowMode", "HomeShowActiveModel", "bookmark"]
