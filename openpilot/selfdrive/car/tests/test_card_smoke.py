"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

card's 100 Hz path end to end: state_update, state_publish and controls_update into CI.apply,
fed carControl and carControlSP over msgq. A merge that leaves card calling a helper it no longer
imports (the 2026-12-12 convert_carControlSP NameError) fails here instead of on every frame of a drive.
"""
import contextlib
import time
from unittest import mock

import pytest

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from opendbc.car import structs
from opendbc.car.car_helpers import interfaces


@contextlib.contextmanager
def _card_harness(platform: str = "MAZDA_CX5_2022", alpha_long: bool = False):
  with OpenpilotPrefix(create_dirs_on_enter=True, clean_dirs_on_exit=True):
    from openpilot.selfdrive.car.card import Car
    from openpilot.sunnypilot.selfdrive.car import interfaces as sunnypilot_interfaces

    params = Params()
    params.put_bool("OpenpilotEnabledToggle", True)
    CarInterface = interfaces[platform]
    fingerprints = {bus: {} for bus in range(7)}
    CP = CarInterface.get_params(platform, fingerprints, [], alpha_long=alpha_long, is_release=False, docs=False)
    CP_SP = CarInterface.get_params_sp(CP, platform, fingerprints, [], alpha_long=alpha_long, is_release_sp=False, docs=False)
    CI = CarInterface(CP, CP_SP)
    sunnypilot_interfaces.setup_interfaces(CI, params)

    pm = messaging.PubMaster(['can', 'carControl', 'carControlSP', 'onroadEvents', 'pandaStates'])
    card = Car(CI, CarInterface.RadarInterface(CI.CP, CI.CP_SP))
    sendcan_sock = messaging.sub_sock('sendcan', conflate=False)
    assert not card.CP.passive

    def step(can: bool = True, engaged: bool = False, panda: bool = True,
             safety_model=None, safety_param=None, panda_valid: bool = True):
      if can:
        pm.send('can', messaging.new_message('can', 0))
      if panda:
        cfgs = card.CP.safetyConfigs
        ps_msg = messaging.new_message('pandaStates', len(cfgs))
        ps_msg.valid = panda_valid
        for ps, cfg in zip(ps_msg.pandaStates, cfgs):
          ps.safetyModel = cfg.safetyModel if safety_model is None else safety_model
          ps.safetyParam = cfg.safetyParam if safety_param is None else safety_param
        pm.send('pandaStates', ps_msg)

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

      if can:
        time.sleep(0.01)
      card.step()

    yield card, params, sendcan_sock, step


@pytest.mark.parametrize(("platform", "alpha_long"), [("MAZDA_CX5_2022", False), ("MAZDA_CX5_2022", True), ("TOYOTA_RAV4_TSS2", False)])
def test_card_controls_update_runs(platform, alpha_long):
  with _card_harness(platform, alpha_long) as (card, _params, _sendcan_sock, step):
    with mock.patch.object(card.CI, 'apply', wraps=card.CI.apply) as apply:
      for frame in range(100):
        step(engaged=frame > 20)

      assert apply.call_count > 50


def test_card_skips_sendcan_on_can_timeout():
  with _card_harness() as (card, params, sendcan_sock, step):
    with mock.patch.object(card.CI, 'apply', wraps=card.CI.apply) as apply:
      # Warm up with healthy CAN ticks and matching panda safety model
      for _ in range(5):
        step()
      calls_before_stall = apply.call_count
      assert calls_before_stall > 0
      assert params.get_bool("ControlsReady")
      assert len(messaging.drain_sock_raw(sendcan_sock)) > 0

      # Simulate pandad CAN RX stall: no `can` messages published -> socket times out
      for _ in range(3):
        step(can=False)
      assert card.can_rcv_cum_timeout_counter == 3
      assert apply.call_count == calls_before_stall
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 0

      # CAN resumes -> CI.apply and sendcan resume immediately
      step()
      assert apply.call_count == calls_before_stall + 1
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 1


def test_card_waits_for_panda_safety_model():
  with _card_harness() as (card, _params, sendcan_sock, step):
    with mock.patch.object(card.CI, 'apply', wraps=card.CI.apply) as apply:
      # 1. Missing pandaStates -> fail closed, no CI.apply or sendcan
      for _ in range(3):
        step(panda=False)
      assert apply.call_count == 0
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 0

      # 2. Mismatched safetyModel (noOutput) -> still blocked
      for _ in range(2):
        step(safety_model=structs.CarParams.SafetyModel.noOutput)
      assert apply.call_count == 0
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 0

      # 3. Matching safetyModel but mismatched safetyParam -> still blocked
      for _ in range(2):
        step(safety_param=card.CP.safetyConfigs[0].safetyParam + 1)
      assert apply.call_count == 0
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 0

      # 4. Matching safetyModel and safetyParam but valid=False -> still blocked
      for _ in range(2):
        step(panda_valid=False)
      assert apply.call_count == 0
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 0

      # 5. Matching safetyModel, safetyParam, and valid=True -> unblocks immediately
      step()
      assert apply.call_count == 1
      assert len(messaging.drain_sock_raw(sendcan_sock)) == 1
