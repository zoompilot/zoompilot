"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

card's 100 Hz path end to end: state_update, state_publish and controls_update into CI.apply,
fed carControl and carControlSP over msgq. A merge that leaves card calling a helper it no longer
imports (the 2026-12-12 convert_carControlSP NameError) fails here instead of on every frame of a drive.
"""
import time
from unittest import mock

import pytest

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from opendbc.car.car_helpers import interfaces


@pytest.mark.parametrize(("platform", "alpha_long"), [("MAZDA_CX5_2022", False), ("MAZDA_CX5_2022", True), ("TOYOTA_RAV4_TSS2", False)])
def test_card_controls_update_runs(platform, alpha_long):
  with OpenpilotPrefix(create_dirs_on_enter=True, clean_dirs_on_exit=True):
    from openpilot.selfdrive.car.card import Car
    from openpilot.sunnypilot.selfdrive.car import interfaces as sunnypilot_interfaces

    params = Params()
    params.put_bool("OpenpilotEnabledToggle", True, block=True)
    CarInterface = interfaces[platform]
    fingerprints = {bus: {} for bus in range(7)}
    CP = CarInterface.get_params(platform, fingerprints, [], alpha_long=alpha_long, is_release=False, docs=False)
    CP_SP = CarInterface.get_params_sp(CP, platform, fingerprints, [], alpha_long=alpha_long, is_release_sp=False, docs=False)
    CI = CarInterface(CP, CP_SP)
    sunnypilot_interfaces.setup_interfaces(CI, params)
    pm = messaging.PubMaster(['can', 'carControl', 'carControlSP', 'onroadEvents'])
    card = Car(CI, CarInterface.RadarInterface(CI.CP, CI.CP_SP))
    assert not card.CP.passive

    apply = mock.patch.object(card.CI, 'apply', wraps=card.CI.apply).start()
    for frame in range(100):
      engaged = frame > 20
      pm.send('can', messaging.new_message('can', 0))
      cc = messaging.new_message('carControl')
      cc.valid = True
      cc.carControl.enabled = cc.carControl.latActive = engaged
      cc.carControl.longActive = engaged and alpha_long
      pm.send('carControl', cc)
      cc_sp = messaging.new_message('carControlSP')
      cc_sp.valid = True
      cc_sp.carControlSP.mads.available = True
      cc_sp.carControlSP.mads.enabled = cc_sp.carControlSP.mads.active = engaged
      pm.send('carControlSP', cc_sp)
      pm.send('onroadEvents', messaging.new_message('onroadEvents', 0))
      time.sleep(0.01)
      card.step()
    mock.patch.stopall()

    assert apply.call_count > 50


def test_card_runs_the_wheel_menu():
  """The wheel menu in card's real loop, on real carState structs: a distance hold opens it, down moves, a distance
  press picks (rainbow mode), and none of those presses are published."""
  from opendbc.car import structs
  BT = structs.CarState.ButtonEvent.Type
  script = {2: (BT.decelCruise, True), 3: (BT.decelCruise, False), 10: (BT.gapAdjustCruise, True), 70: (BT.gapAdjustCruise, False), 75: (BT.decelCruise, True),
            76: (BT.decelCruise, False), 80: (BT.gapAdjustCruise, True), 81: (BT.gapAdjustCruise, False)}
  with OpenpilotPrefix(create_dirs_on_enter=True, clean_dirs_on_exit=True):
    from openpilot.selfdrive.car.card import Car
    from openpilot.sunnypilot.selfdrive.car import interfaces as sunnypilot_interfaces
    params = Params()
    params.put_bool("OpenpilotEnabledToggle", True, block=True)
    params.put_bool("WheelMenu", True, block=True)
    params.put_bool("RainbowMode", False, block=True)
    platform = "TOYOTA_RAV4_TSS2"
    CarInterface = interfaces[platform]
    fingerprints = {bus: {} for bus in range(7)}
    CP = CarInterface.get_params(platform, fingerprints, [], alpha_long=False, is_release=False, docs=False)
    CP_SP = CarInterface.get_params_sp(CP, platform, fingerprints, [], alpha_long=False, is_release_sp=False, docs=False)
    CI = CarInterface(CP, CP_SP)
    sunnypilot_interfaces.setup_interfaces(CI, params)
    pm = messaging.PubMaster(['can', 'carControl', 'carControlSP', 'onroadEvents'])
    card = Car(CI, CarInterface.RadarInterface(CI.CP, CI.CP_SP))
    assert card.CP.openpilotLongitudinalControl
    card.wheel_menu.enabled = True  # read on its 1 s period otherwise

    frame = {"n": 0}
    update = card.CI.update

    def update_with_buttons(can_list):
      CS, CS_SP = update(can_list)
      CS.cruiseState.available = True
      if frame["n"] in script:
        t, pressed = script[frame["n"]]
        CS.buttonEvents = list(CS.buttonEvents) + [structs.CarState.ButtonEvent(pressed=pressed, type=t)]
      return CS, CS_SP
    published = []
    publish = card.state_publish

    def capture(CS, CS_SP, RD):
      published.append(([(str(be.type), be.pressed) for be in CS.buttonEvents], bool(CS_SP.zoompilot.wheelMenu.open),
                        int(CS_SP.zoompilot.wheelMenu.index)))
      return publish(CS, CS_SP, RD)
    with mock.patch.object(card.CI, 'update', update_with_buttons), mock.patch.object(card, 'state_publish', capture):
      for n in range(100):
        frame["n"] = n
        pm.send('can', messaging.new_message('can', 0))
        cc = messaging.new_message('carControl')
        cc.valid = True
        pm.send('carControl', cc)
        cc_sp = messaging.new_message('carControlSP')
        cc_sp.valid = True
        pm.send('carControlSP', cc_sp)
        pm.send('onroadEvents', messaging.new_message('onroadEvents', 0))
        time.sleep(0.005)
        card.step()
    assert not card.wheel_menu.failed
    # with the menu closed a press is published as it came (drive 00000051: they came out "unknown, released")
    seen = [e for events, _, _ in published[:10] for e in events]
    assert ("decelCruise", True) in seen and ("decelCruise", False) in seen
    assert all(t != "unknown" for events, _, _ in published for t, _ in events)
    assert any(is_open for _, is_open, _ in published)
    assert all(events == [] for events, _, _ in published[10:])  # nothing from the menu's presses got out
    assert any(is_open and index == 1 for _, is_open, index in published)
    assert not published[-1][1]  # picked and closed
    assert params.get_bool("RainbowMode") or card.wheel_menu.picked == 1
