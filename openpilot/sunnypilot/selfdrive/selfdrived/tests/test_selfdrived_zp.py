"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pytest

from openpilot.cereal import custom, log, messaging
from opendbc.car import structs
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import EventName, Events
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.controls.lib.relc import RoadEdgeMode
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_SP_ZP, EVENTS_ZP
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET
from openpilot.sunnypilot.selfdrive.selfdrived.selfdrived_zp import DISTANCE_LONG_PRESS, PARAMS_READ_FRAMES, SelfdrivedZP

ButtonType = structs.CarState.ButtonEvent.Type
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
AudibleAlert = structs.CarControl.HUDControl.AudibleAlert
AlertSize = log.SelfdriveState.AlertSize


def cs_sp(farther: bool = False, stock_ecu: str = "notNeeded", gap_bars: int = 0):
  msg = messaging.new_message('carStateSP').carStateSP
  msg.zoompilot.distanceFarther = farther
  msg.zoompilot.stockGapBars = gap_bars
  msg.zoompilot.stockEcu = stock_ecu
  return msg


def car_state(gap: bool | None = None, available: bool = True):
  CS = messaging.new_message('carState').carState
  CS.cruiseState.available = available
  CS.buttonEvents = [] if gap is None else [{'type': ButtonType.gapAdjustCruise, 'pressed': gap}]
  return CS


class FakeICBM:
  def __init__(self):
    self.activations = []

  def update_activation(self, CS_SP):
    self.activations.append(CS_SP.zoompilot.distanceFarther)


class Selfdrived:
  """The helper as selfdrived drives it: the update, then upstream's personality step on a
  gapAdjustCruise release, behind the helper's guard."""

  def __init__(self, op_long: bool = True, speed_assist: bool = True, stock_ecu: str = "notNeeded"):
    self.stock_ecu = stock_ecu
    self.params = FakeParams(ExperimentalModeSetSpeed=speed_assist)
    self.zp = SelfdrivedZP(structs.CarParams(openpilotLongitudinalControl=op_long), self.params)
    self.personality = 1
    self.icbm = FakeICBM()
    self.events, self.events_sp = Events(), EventsSP()

  def step(self, CS=None, farther: bool = False, gap_bars: int = 0) -> None:
    CS = CS or car_state()
    self.events.clear()
    self.events_sp.clear()
    self.personality = self.zp.update(CS, cs_sp(farther, self.stock_ecu, gap_bars), self.events, self.events_sp, self.icbm,
                                      self.personality)
    if self.zp.CP.openpilotLongitudinalControl:
      if any(not be.pressed and be.type == ButtonType.gapAdjustCruise for be in CS.buttonEvents) and self.zp.gap_release_steps:
        self.personality = (self.personality - 1) % 3
        self.events.add(EventName.personalityChanged)

  def hold_gap(self, frames: int) -> None:
    self.step(car_state(True))
    for _ in range(frames - 1):
      self.step()
    self.step(car_state(False))


class TestSpeedAssistSwitch:
  def test_long_press_switches_speed_assist_only(self):
    sd = Selfdrived()
    sd.hold_gap(DISTANCE_LONG_PRESS + 5)
    assert sd.zp.speed_assist is False
    assert sd.params.values["ExperimentalModeSetSpeed"] is False
    assert sd.personality == 1 and not sd.events.has(EventName.personalityChanged)

  def test_long_press_raises_the_alert_once(self):
    sd = Selfdrived()
    raised = 0
    sd.step(car_state(True))
    for _ in range(DISTANCE_LONG_PRESS * 3):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert raised == 1

  def test_a_release_while_cruise_is_unavailable_ends_the_hold(self):
    sd = Selfdrived()
    sd.step(car_state(True))
    sd.step(car_state(available=False))
    sd.step(car_state(False, available=False))
    for _ in range(DISTANCE_LONG_PRESS * 2):
      sd.step()
      assert not sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert sd.zp.speed_assist is True

  def test_a_release_before_the_takeover_ends_the_hold(self):
    sd = Selfdrived()
    sd.step(car_state(True))
    sd.stock_ecu = "starting"
    sd.step(car_state(False))
    sd.stock_ecu = "notNeeded"
    for _ in range(DISTANCE_LONG_PRESS * 2):
      sd.step()
    assert sd.zp.speed_assist is True

  def test_short_press_steps_personality_only(self):
    sd = Selfdrived()
    sd.hold_gap(DISTANCE_LONG_PRESS // 2)
    assert sd.zp.speed_assist is True
    assert sd.personality == 0

  def test_press_after_a_long_press_steps_again(self):
    sd = Selfdrived()
    sd.hold_gap(DISTANCE_LONG_PRESS + 5)
    sd.hold_gap(5)
    assert sd.personality == 0

  def test_no_switch_without_openpilot_longitudinal(self):
    sd = Selfdrived(op_long=False)
    sd.hold_gap(DISTANCE_LONG_PRESS + 5)
    assert sd.params.values["ExperimentalModeSetSpeed"] is True

  def test_a_long_press_survives_a_poll_before_its_write_lands(self):
    # put_bool writes on a background thread; a poll before it lands must not switch back
    sd = Selfdrived()
    pending = {}
    put_bool = sd.params.put_bool
    sd.params.put_bool = lambda key, val, block=False: pending.__setitem__(key, val) if key == "ExperimentalModeSetSpeed" else put_bool(key, val)
    raised = 0
    sd.step(car_state(True))
    for _ in range(DISTANCE_LONG_PRESS + 5):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    sd.step(car_state(False))
    for _ in range(PARAMS_READ_FRAMES):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert sd.zp.speed_assist is False
    put_bool("ExperimentalModeSetSpeed", pending["ExperimentalModeSetSpeed"])
    for _ in range(PARAMS_READ_FRAMES * 2):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert sd.zp.speed_assist is False and raised == 1

  def test_a_switch_from_the_ui_is_announced_once(self):
    sd = Selfdrived()
    sd.params.values["ExperimentalModeSetSpeed"] = False
    raised = 0
    for _ in range(PARAMS_READ_FRAMES * 3):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert sd.zp.speed_assist is False
    assert raised == 1

  def test_a_long_press_is_not_announced_again_from_the_param(self):
    sd = Selfdrived()
    sd.hold_gap(DISTANCE_LONG_PRESS + 5)
    raised = 0
    for _ in range(PARAMS_READ_FRAMES * 3):
      sd.step()
      raised += sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert raised == 0

  def test_no_announcement_without_openpilot_longitudinal(self):
    sd = Selfdrived(op_long=False)
    sd.params.values["ExperimentalModeSetSpeed"] = False
    for _ in range(PARAMS_READ_FRAMES * 2):
      sd.step()
      assert not sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)

  def test_alert_names_the_new_state(self):
    alert = EVENTS_ZP[EventNameZP.speedAssistSwitched][ET.WARNING]
    sd = Selfdrived()
    for text in ("Speed Assist Off", "Speed Assist On"):
      sd.hold_gap(DISTANCE_LONG_PRESS + 5)
      assert alert(None, None, None, False, 0, None).alert_text_1 == text


class TestStockGapBars:
  """Where the stock cruise keeps hearing the wheel's distance buttons (Mazda's live radar under
  the radar race), its bars on the dash are the one setting: the personality follows them and the
  buttons step nothing here."""

  @pytest.mark.parametrize("bars, personality", [(1, 0), (2, 1), (3, 1), (4, 2)])
  def test_the_personality_follows_the_bars(self, bars, personality):
    sd = Selfdrived()
    sd.personality = (personality + 1) % 3
    sd.step(gap_bars=bars)
    assert sd.personality == personality
    assert sd.params.values['LongitudinalPersonality'] == personality

  def test_the_first_bars_are_not_announced(self):
    sd = Selfdrived()
    sd.step(gap_bars=1)
    assert sd.personality == 0
    assert not sd.events.has(EventName.personalityChanged)

  def test_a_press_is_announced_once(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.step(gap_bars=1)
    assert sd.personality == 0
    assert sd.events.has(EventName.personalityChanged)
    sd.step(gap_bars=1)
    assert not sd.events.has(EventName.personalityChanged)

  def test_the_two_middle_bars_share_a_personality_quietly(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.step(gap_bars=3)
    assert sd.personality == 1
    assert not sd.events.has(EventName.personalityChanged)

  def test_the_buttons_step_nothing(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.step(car_state(True), gap_bars=2)
    sd.step(car_state(False), gap_bars=2)
    assert sd.personality == 1
    sd.step(farther=True, gap_bars=2)
    sd.step(farther=False, gap_bars=2)
    assert sd.personality == 1
    assert not sd.events.has(EventName.personalityChanged)

  def test_the_buttons_stay_the_dashs_while_its_bars_are_hidden(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.step(car_state(True))
    sd.step(car_state(False))
    assert sd.personality == 1

  def test_a_setting_made_elsewhere_goes_back_to_the_bars_quietly(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.personality = 2
    sd.step(gap_bars=2)
    assert sd.personality == 1
    assert not sd.events.has(EventName.personalityChanged)

  def test_a_long_press_still_switches_speed_assist(self):
    sd = Selfdrived()
    sd.step(gap_bars=2)
    sd.step(car_state(True), gap_bars=2)
    for _ in range(DISTANCE_LONG_PRESS):
      sd.step(gap_bars=2)
    assert sd.params.values['ExperimentalModeSetSpeed'] is False
    sd.step(car_state(False), gap_bars=2)
    assert sd.personality == 1

  def test_not_without_openpilot_longitudinal(self):
    sd = Selfdrived(op_long=False)
    sd.step(gap_bars=1)
    assert sd.personality == 1


class TestDistanceFarther:
  """The wheel's second distance button reaches selfdrived as a level on carStateSP; the helper
  turns it into one release edge, the opposite direction to upstream's gapAdjustCruise cycle."""

  def test_a_farther_release_steps_the_personality_up(self):
    sd = Selfdrived()
    sd.step(farther=True)
    sd.step(farther=False)
    assert sd.personality == 2
    assert sd.events.has(EventName.personalityChanged)
    assert sd.params.values['LongitudinalPersonality'] == 2

  def test_held_steps_once_on_release(self):
    sd = Selfdrived()
    for _ in range(5):
      sd.step(farther=True)
    assert sd.personality == 1
    sd.step(farther=False)
    sd.step(farther=False)
    assert sd.personality == 2

  def test_upstreams_gap_release_in_the_same_frame_steps_alone(self):
    sd = Selfdrived()
    sd.step(car_state(True), farther=True)
    sd.step(car_state(False), farther=False)
    assert sd.personality == 0

  def test_no_step_without_openpilot_longitudinal(self):
    sd = Selfdrived(op_long=False)
    sd.step(farther=True)
    sd.step(farther=False)
    assert sd.personality == 1

  def test_icbm_follows_card_every_frame(self):
    sd = Selfdrived(op_long=False)
    for farther in (True, False, True):
      sd.step(farther=farther)
    assert sd.icbm.activations == [True, False, True]


# before the takeover, and after the hand-back (which engages normally but is not ours)
NOT_OWNED = ["starting", "restored"]


class TestStockEcuNotOwned:
  """Before the takeover (and after a hand-back) the car is lateral-only to the driver: the
  distance buttons change nothing and nothing is announced."""

  @pytest.mark.parametrize("state", NOT_OWNED)
  def test_buttons_change_nothing(self, state):
    sd = Selfdrived(stock_ecu=state)
    sd.hold_gap(1)
    assert sd.personality == 1 and not sd.events.has(EventName.personalityChanged)
    sd.step(farther=True)
    sd.step()
    assert sd.personality == 1 and not sd.events.has(EventName.personalityChanged)
    sd.hold_gap(DISTANCE_LONG_PRESS)
    assert sd.params.get_bool("ExperimentalModeSetSpeed") and not sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)
    assert sd.params.get("LongitudinalPersonality") is None

  @pytest.mark.parametrize("state", NOT_OWNED)
  def test_a_switch_from_the_ui_is_not_announced(self, state):
    sd = Selfdrived(stock_ecu=state)
    sd.params.put_bool("ExperimentalModeSetSpeed", False)
    for _ in range(PARAMS_READ_FRAMES):
      sd.step()
      assert not sd.events_sp.zp.has(EventNameZP.speedAssistSwitched)

  def test_buttons_work_from_ready(self):
    sd = Selfdrived(stock_ecu="starting")
    sd.hold_gap(1)
    sd.stock_ecu = "ready"
    sd.hold_gap(1)
    assert sd.personality == 0 and sd.events.has(EventName.personalityChanged)


class TestRoadEdgeAlert:
  @pytest.mark.parametrize("mode, audible", [(RoadEdgeMode.AUDIBLE, AudibleAlert.prompt), (RoadEdgeMode.SILENT, AudibleAlert.none)])
  def test_silent_drops_only_the_chime(self, mode, audible):
    sd = Selfdrived()
    sd.params.put("RoadEdgeLaneChangeEnabled", mode)
    for _ in range(PARAMS_READ_FRAMES):
      sd.step()
    alert = EVENTS_SP_ZP[EventNameSP.laneChangeRoadEdge][ET.WARNING](None, None, None, False, 0, 0)
    assert alert.audible_alert == audible
    assert alert.alert_size == AlertSize.small, "the on-screen alert is the same in both modes"


class TestKeyOff:
  """The car reported key-off: the device's own teardown raises nothing (route 00000080, D, MADS active:
  commIssue at +0.366 s as plannerd, radard and modeld stopped before selfdrived)."""

  TEARDOWN = (EventName.commIssue, EventName.commIssueAvgFreq, EventName.canError, EventName.canBusMissing,
              EventName.controlsMismatch, EventName.locationdTemporaryError)

  @staticmethod
  def run(key_off: bool, *names, static=()):
    events, events_sp = Events(), EventsSP()
    for name in static:
      events.add(name, static=True)
    for name in names:
      events.add(name)
    msg = cs_sp()
    msg.zoompilot.keyOff = key_off
    SelfdrivedZP.drop_events_after_key_off(msg, events, events_sp)
    return events

  @pytest.mark.parametrize("name", TEARDOWN)
  def test_dropped_after_key_off(self, name):
    assert self.run(True, name).names == []

  @pytest.mark.parametrize("name", TEARDOWN)
  def test_kept_while_the_car_is_on(self, name):
    assert self.run(False, name).names == [name]

  def test_static_events_stay(self):
    assert self.run(True, EventName.commIssue, static=(EventName.dashcamMode,)).names == [EventName.dashcamMode]

  def test_zoompilots_own_events_drop_too(self):
    events, events_sp = Events(), EventsSP()
    events_sp.add(EventNameSP.laneTurnLeft)
    events_sp.zp.add(EventNameZP.raceLost)  # an immediate disable
    msg = cs_sp()
    msg.zoompilot.keyOff = True
    SelfdrivedZP.drop_events_after_key_off(msg, events, events_sp)
    assert events_sp.names == []

  def test_the_update_drops_them(self):
    sd = Selfdrived()
    sd.events.add(EventName.commIssue)
    msg = cs_sp()
    msg.zoompilot.keyOff = True
    sd.zp.update(car_state(), msg, sd.events, sd.events_sp, sd.icbm, sd.personality)
    assert EventName.commIssue not in sd.events.names


class TestShownOnce:
  """An alert raised for one frame, through the real AlertManager with a startup banner over it."""

  READY, BANNER, SWITCHED = "bigModelReady/permanent", "stockEcuInitializing/permanent", "speedAssistSwitched/warning"

  @staticmethod
  def _screen(banner: range, ready: tuple = (), switched: tuple = (), limit: tuple = ("", ())) -> list[str]:
    """What is on screen, one entry per change, from the frames each event is raised on."""
    sm = {s: getattr(messaging.new_message(s), s) for s in ('modelDataV2SP', 'longitudinalPlanSP', 'controlsState')}
    sm['carStateSP'] = cs_sp(stock_ecu="starting")
    AM, zp, seen = AlertManager(), Selfdrived().zp, [""]
    for frame in range(600):
      events_sp = EventsSP()
      if frame in ready:
        events_sp.add(EventNameSP.bigModelReady)
      if frame in limit[1]:   # the plan's message, seen for five of selfdrived's frames
        events_sp.add(getattr(EventNameSP, limit[0]))
      if frame in switched:
        events_sp.zp.add(EventNameZP.speedAssistSwitched)
      if frame in banner:
        events_sp.zp.add(EventNameZP.stockEcuInitializing)
      AM.add_many(frame, events_sp.create_alerts([ET.PERMANENT, ET.WARNING], [structs.CarParams(), car_state(), sm, False, 0, None]))
      AM.process_alerts(frame, set())
      zp.end_covered_alert(AM)
      if AM.current_alert.alert_type != seen[-1]:
        seen.append(AM.current_alert.alert_type)
    return seen[1:]

  def test_covered_it_does_not_come_back_until_raised_again(self):
    assert self._screen(range(80, 130), ready=(0, 300)) == [self.READY, self.BANNER, "", self.READY, ""]

  def test_raised_under_the_banner_it_shows_after(self):
    assert self._screen(range(100), ready=(50,)) == [self.BANNER, self.READY, ""]

  @pytest.mark.parametrize("name", ["speedLimitActive", "speedLimitChanged"])
  def test_covered_adjusting_to_does_not_come_back(self, name):
    assert self._screen(range(80, 130), limit=(name, range(5))) == [f"{name}/warning", self.BANNER, ""]

  def test_any_other_alert_comes_back(self):
    assert self._screen(range(50, 80), switched=(0,)) == [self.SWITCHED, self.BANNER, self.SWITCHED, ""]
