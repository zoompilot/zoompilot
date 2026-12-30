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
