"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The angle EPS suspects its own steering law and goes on steering: one press of CANCEL or of the brake ends steering, whatever cruise and the
settings say; without the warning nothing is different. The real MADS and selfdrive machines, and the panda's real code beside them.
"""
import itertools

import pytest

import opendbc.safety.tests.test_mazda as panda_tests
from opendbc.car import structs
from opendbc.safety import ALTERNATIVE_EXPERIENCE
from openpilot.cereal import custom, log
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
from openpilot.sunnypilot.mads.tests.mads_harness import make_mads
from openpilot.sunnypilot.selfdrive.car.car_specific import ANGLE_EPS_ENDED_FRAMES
from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EngagementEvents

EventName = log.OnroadEvent.EventName
EventNameZP = custom.OnroadEventZP.EventName
ButtonType = structs.CarState.ButtonEvent.Type
MODES = {MadsSteeringModeOnBrake.REMAIN_ACTIVE: 0, MadsSteeringModeOnBrake.PAUSE: ALTERNATIVE_EXPERIENCE.MADS_PAUSE_LATERAL_ON_BRAKE,
         MadsSteeringModeOnBrake.DISENGAGE: ALTERNATIVE_EXPERIENCE.MADS_DISENGAGE_LATERAL_ON_BRAKE}


class Drive:
  """selfdrived's order on each carState: events, the cruise machine, MADS; and the panda on the same frames of the car."""

  def __init__(self, mocker, mode):
    self.mads, self.sd = make_mads(mocker, "mazda", prev_available=False)
    self.mads.disengage_on_accelerator, self.mads.steering_mode_on_brake = False, mode
    self.sd.state_machine = StateMachine()
    self.sd.CS_prev = structs.CarState()
    self.car = panda_tests.TestMazdaSafety("test_fwd_hook")
    self.car.setUp()
    self.panda = self.car.safety
    self.panda.set_alternative_experience(ALTERNATIVE_EXPERIENCE.ENABLE_MADS | MODES[mode])
    self.panda.set_mads_params(True, mode == MadsSteeringModeOnBrake.DISENGAGE, mode == MadsSteeringModeOnBrake.PAUSE)
    self.t = 0

  def step(self, n=1, suspect=False, ended=None, cruise=False, main=True, brake=False, cancel=False):
    for _ in range(n):
      cs, prev, sd = structs.CarState(), self.sd.CS_prev, self.sd
      cs.vEgo, cs.brakePressed, cs.cruiseState.available, cs.cruiseState.enabled = 20., brake, main, cruise
      if cancel:
        be = structs.CarState.ButtonEvent()
        be.type, be.pressed, cancel = ButtonType.cancel, True, False
        cs.buttonEvents = [be]
      sd.events.clear()
      sd.events_sp.clear()
      if cruise != prev.cruiseState.enabled:
        sd.events.add(EventName.pcmEnable if cruise else EventName.pcmDisable)
      if brake:
        sd.events.add(EventName.pedalPressed)
      if suspect:
        sd.events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)
      if ended is not None:
        sd.events_sp.zp.add(ended)
      sd.enabled, sd.active = sd.state_machine.update(EngagementEvents(sd.events, sd.events_sp))
      self.mads.update(cs)
      sd.CS_prev = cs
      self.t += 10_000
      self.panda.set_timer(self.t)
      for msg in (self.car._speed_msg(20.), self.car._user_brake_msg(brake),
                  self.car.packer.make_can_msg_safety("CRZ_CTRL", 0, {"CRZ_ACTIVE": cruise, "CRZ_AVAILABLE": main})):
        self.car._rx(msg)
    return self.mads.active, bool(self.panda.get_controls_allowed_lateral())

  def camera_blocked(self):
    return self.panda.safety_fwd_hook(2, 0x243) == -1


@pytest.fixture(params=MODES)
def mode(request):
  return request.param


def engaged(mocker, mode, cruise):
  d = Drive(mocker, mode)
  d.step(5, main=False)
  assert d.step(20, cruise=cruise) == (True, True)
  return d


@pytest.mark.parametrize("cruise", [False, True])
@pytest.mark.parametrize("press", ["cancel", "brake"])
def test_one_press_ends_it_in_every_setting(mocker, mode, cruise, press):
  d = engaged(mocker, mode, cruise)
  assert d.step(50, suspect=True, cruise=cruise) == (True, True)               # the warning alone ends nothing
  assert not d.step(suspect=True, cruise=cruise, **{press: True})[0]           # on the very frame, cruise not even off yet
  assert not d.step(100, suspect=True)[0]                                      # let go: it stays off, also where the brake only pauses
  assert not d.step(100, suspect=True, cruise=True)[0] and not d.sd.enabled    # and SET brings neither back
  assert not (d.step(5, suspect=True, main=False), d.step(20, suspect=True))[1][0]


@pytest.mark.parametrize("cruise", [False, True])
def test_the_foot_already_on_the_brake(mocker, cruise):
  # the warning takes nothing away at its own moment; the next press does
  d = engaged(mocker, MadsSteeringModeOnBrake.REMAIN_ACTIVE, cruise)
  d.step(20, brake=True)
  assert d.step(100, suspect=True, brake=True) == (True, True)
  assert d.step(5, suspect=True)[0] and not d.step(suspect=True, brake=True)[0]
  # pressed for something else in the same frame in which the warning comes: the same
  d = engaged(mocker, MadsSteeringModeOnBrake.REMAIN_ACTIVE, cruise)
  assert d.step(20, suspect=True, brake=True) == (True, True)


@pytest.mark.parametrize("cruise", [False, True])
def test_the_eps_ended_it_itself(mocker, mode, cruise):
  # lateral stays on while the EPS's torque runs out, so that openpilot's STANDBY goes on; then it is off for good, and cruise is left alone
  d = engaged(mocker, mode, cruise)
  for _ in range(ANGLE_EPS_ENDED_FRAMES):
    assert d.step(ended=EventNameZP.angleEpsEnded, cruise=cruise) == (True, True) and d.camera_blocked()      # no frame of the camera to the EPS
  assert not d.step(ended=EventNameZP.angleEpsEndedRestart, cruise=cruise)[0] and not d.mads.enabled
  assert not d.step(100, ended=EventNameZP.angleEpsEndedRestart, cruise=cruise)[0] and d.sd.enabled is cruise
  assert not (d.step(5, ended=EventNameZP.angleEpsEndedRestart, main=False), d.step(20, ended=EventNameZP.angleEpsEndedRestart))[1][0]
  assert not d.step(20, ended=EventNameZP.angleEpsEndedRestart, cruise=True)[0] and not d.sd.enabled


@pytest.mark.parametrize("press", ["cancel", "brake"])
def test_the_camera_stays_out_through_one_press_in_the_fall(mocker, press):
  """Where the brake does not end steering, one CANCEL or the brake while the EPS's torque falls takes cruise away and leaves openpilot's STANDBY on
  the bus. Where it does, or after a second CANCEL, the panda lets the camera's frames through at once: the driver's own act, as ever."""
  d = engaged(mocker, MadsSteeringModeOnBrake.REMAIN_ACTIVE, True)
  d.step(20, ended=EventNameZP.angleEpsEnded, cruise=True)
  for i in range(ANGLE_EPS_ENDED_FRAMES - 20):
    d.step(ended=EventNameZP.angleEpsEnded, brake=press == "brake", cancel=press == "cancel" and i == 0)
    assert d.camera_blocked() and d.mads.active


def test_the_camera_comes_back_afterwards(mocker):
  d = engaged(mocker, MadsSteeringModeOnBrake.REMAIN_ACTIVE, False)
  d.step(ended=EventNameZP.angleEpsEndedRestart)
  d.panda.set_heartbeat_engaged_mads(False)
  for _ in range(3):
    d.panda.mads_heartbeat_engaged_check()
  d.step(ended=EventNameZP.angleEpsEndedRestart)
  assert not d.camera_blocked()                  # so the check above can fail


@pytest.mark.parametrize("cruise,press", itertools.product([False, True], ["cancel", "brake"]))
def test_without_the_warning_nothing_is_different(mocker, mode, cruise, press):
  d = engaged(mocker, mode, cruise)
  steers = d.step(cruise=cruise, **{press: True})[0]
  assert steers is (press == "cancel" or mode == MadsSteeringModeOnBrake.REMAIN_ACTIVE)
  assert d.step(20)[0] is (press == "cancel" or mode != MadsSteeringModeOnBrake.DISENGAGE)


def test_openpilot_never_steers_on_a_panda_that_does_not_allow_it(mocker, mode):
  """The two can only differ one way after the press: the panda allows lateral a little longer, and openpilot sends STANDBY, which steers
  nothing. Its MADS heartbeat ends that after three ticks."""
  for cruise, press in itertools.product([False, True], ["cancel", "brake"]):
    d = engaged(mocker, mode, cruise)
    d.step(20, suspect=True, cruise=cruise)
    for kw in ({press: True}, {}, {}, {}):
      ours, theirs = d.step(5, suspect=True, **kw)
      assert not ours and (theirs or mode != MadsSteeringModeOnBrake.REMAIN_ACTIVE or press == "cancel")
    d.panda.set_heartbeat_engaged_mads(False)
    for _ in range(3):
      d.panda.mads_heartbeat_engaged_check()
    assert d.step(suspect=True) == (False, False)
