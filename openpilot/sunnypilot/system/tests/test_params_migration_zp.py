"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from pathlib import Path

import pytest

from opendbc.car.mazda.values import CAR
from opendbc.car.structs import car
from opendbc.sunnypilot.car.mazda.long_mode import long_offer
from openpilot.common.params import Params, UnknownKeyName
from openpilot.common.test import OpenpilotTestCase
from openpilot.common.version import training_version, training_version_sp
from openpilot.sunnypilot.models.carry_over import CARRY_OVER_KEY
from openpilot.sunnypilot.models.helpers import ACTIVE_BUNDLE_KEYS, REQUIRED_JSON_VERSION
from openpilot.sunnypilot.models.model_name import DEFAULT_MODEL_REF
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.source_auto import AUTO
from openpilot.sunnypilot.system.params_migration_zp import E2E_ASSISTS, E2E_ASSISTS_MIGRATED, MAZDA_LONG_SWITCHED, \
  OLD_LANE_CENTER_READOUT, SMALL_MODEL_SWITCH, SMALL_MODEL_SWITCHED, run_migration_zp


class TestE2EAssistsMigration(OpenpilotTestCase):
  """Existing installs hold the old declared default (off) on disk; the migration turns the
  assists on once, then leaves the driver's choice alone."""

  def test_turns_on_the_materialized_old_default(self):
    params = Params()
    for key in E2E_ASSISTS:
      params.put_bool(key, False, block=True)  # what manager_init wrote under the old default
    run_migration_zp(params)
    assert all(params.get_bool(key) for key in E2E_ASSISTS)
    assert params.get_bool(E2E_ASSISTS_MIGRATED)

  def test_runs_once(self):
    params = Params()
    run_migration_zp(params)
    params.put_bool("ExperimentalModeSetSpeed", False, block=True)  # the driver turns it off
    run_migration_zp(params)
    assert not params.get_bool("ExperimentalModeSetSpeed")


class TestLaneCenterDefault(OpenpilotTestCase):
  """Lane Center Assist is off on a new install (upstream's Blendful default), and the migration
  leaves an existing install's choice alone."""

  def test_stays_as_stored(self):
    params = Params()
    for on in (False, True):
      params.put_bool("Blendful", on, block=True)
      run_migration_zp(params)
      assert params.get_bool("Blendful") is on


class TestLaneCenterUIMigration(OpenpilotTestCase):
  """The old int's debug (2) becomes on; BlendfulReadout, no longer a declared key, is only removed."""

  @staticmethod
  def _old_readout(params: Params) -> Path:
    return Path(params.get_param_path(OLD_LANE_CENTER_READOUT))

  def test_old_readout_is_removed(self):
    params = Params()
    params.put_bool("LaneCenterUI", False, block=True)
    self._old_readout(params).write_bytes(b"1")
    run_migration_zp(params)
    assert not params.get_bool("LaneCenterUI")
    assert not self._old_readout(params).exists()

  def test_old_debug_gets_the_gauge(self):
    params = Params()
    Path(params.get_param_path("LaneCenterUI")).write_bytes(b"2")
    run_migration_zp(params)
    assert params.get_bool("LaneCenterUI")

  def test_no_old_value_leaves_the_setting(self):
    params = Params()
    params.put_bool("LaneCenterUI", False, block=True)  # the driver turned it off
    run_migration_zp(params)
    assert not params.get_bool("LaneCenterUI")

  def test_old_key_is_gone(self):
    with pytest.raises(UnknownKeyName):
      Params().get(OLD_LANE_CENTER_READOUT)


class TestSpeedLimitSourceFold(OpenpilotTestCase):
  """Map-first (the old default, already on disk) and combined become Auto; car and map stand."""

  def test_folds_map_first_and_combined(self):
    params = Params()
    for old in (Policy.map_data_priority, Policy.combined):
      params.put("SpeedLimitPolicy", int(old), block=True)
      run_migration_zp(params)
      assert params.get("SpeedLimitPolicy") == AUTO

  def test_keeps_car_and_map_only(self):
    params = Params()
    for kept in (Policy.car_state_only, Policy.map_data_only, AUTO):
      params.put("SpeedLimitPolicy", int(kept), block=True)
      run_migration_zp(params)
      assert params.get("SpeedLimitPolicy") == kept


class TestSunnypilotTrainingSeed(OpenpilotTestCase):
  """hardwared blocks onroad until sunnypilot's guide is done: only a new install may see it."""

  def test_existing_install_skips_the_guide(self):
    params = Params()
    params.put("CompletedTrainingVersion", training_version, block=True)
    run_migration_zp(params)
    assert params.get("CompletedTrainingVersionSP") == training_version_sp

  def test_new_install_sees_it(self):
    params = Params()
    for stored in (None, "0"):
      if stored is not None:
        params.put("CompletedTrainingVersion", stored, block=True)
      run_migration_zp(params)
      assert params.get("CompletedTrainingVersionSP") is None

  def test_a_guide_left_open_stays_open(self):
    params = Params()
    params.put("CompletedTrainingVersion", training_version, block=True)
    params.put("CompletedTrainingVersionSP", "0", block=True)
    run_migration_zp(params)
    assert params.get("CompletedTrainingVersionSP") == "0"


class TestSmallModelSwitch(OpenpilotTestCase):
  """An empty small slot runs the built-in model: a Mazda is moved onto it once, any other car keeps its pick."""

  SMALL, BIG = ACTIVE_BUNDLE_KEYS["qcom"], ACTIVE_BUNDLE_KEYS["chestnut"]
  FM = {"ref": "fm", "internalName": "FM", "minimumSelectorVersion": REQUIRED_JSON_VERSION}
  SM = {"ref": "sm", "internalName": "SM", "minimumSelectorVersion": REQUIRED_JSON_VERSION}

  @staticmethod
  def _car(brand: str) -> Params:
    params = Params()
    params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
    return params

  def test_other_cars_keep_their_pick(self):
    params = self._car("toyota")
    params.put(self.SMALL, self.FM, block=True)
    run_migration_zp(params)
    assert params.get(self.SMALL) == self.FM
    assert params.get(SMALL_MODEL_SWITCHED) == SMALL_MODEL_SWITCH

  def test_other_cars_keep_a_pick_waiting_to_come_back(self):
    pending = {"qcom": {"ref": "fm", "internalName": "FM"}}
    params = self._car("toyota")
    params.put(CARRY_OVER_KEY, pending, block=True)
    run_migration_zp(params)
    assert params.get(CARRY_OVER_KEY) == pending

  def test_a_pick_waits_for_the_car_to_be_known(self):
    for unknown in (None, "mock"):
      with self.subTest(unknown=unknown):
        Params().remove(SMALL_MODEL_SWITCHED)
        Params().remove("CarParamsPersistent")
        params = self._car(unknown) if unknown else Params()
        params.put(self.SMALL, self.FM, block=True)
        run_migration_zp(params)
        assert params.get(self.SMALL) == self.FM
        assert params.get(SMALL_MODEL_SWITCHED) is None
        run_migration_zp(self._car("mazda"))
        assert params.get(self.SMALL) is None

  def test_a_forced_mazda_is_switched(self):
    params = self._car("mock")
    params.put("CarPlatformBundle", {"brand": "mazda", "platform": "MAZDA_CX5_2022", "name": "X"}, block=True)
    params.put(self.SMALL, self.FM, block=True)
    run_migration_zp(params)
    assert params.get(self.SMALL) is None

  def test_small_pick_is_cleared(self):
    params = self._car("mazda")
    params.put(self.SMALL, self.FM, block=True)
    run_migration_zp(params)
    assert params.get(self.SMALL) is None
    assert params.get(SMALL_MODEL_SWITCHED) == SMALL_MODEL_SWITCH

  def test_a_big_pick_without_its_files_is_kept_and_needs_no_small_one(self):
    # jetlink's: the comma stores the pick, its files are never downloaded here
    big = self.SM | {"models": [{"artifact": {"fileName": "big.pkl", "downloadUri": {"uri": "u", "sha256": "0"}}}]}
    params = self._car("mazda")
    params.put(self.SMALL, self.FM, block=True)
    params.put(self.BIG, big, block=True)
    run_migration_zp(params)
    assert params.get(self.SMALL) is None
    assert params.get(self.BIG) == big

  def test_a_chestnut_keeps_the_old_one_until_the_download(self):
    params = self._car("mazda")
    params.put(self.SMALL, self.FM, block=True)
    params.put(self.BIG, self.SM, block=True)
    run_migration_zp(params)
    assert params.get(self.SMALL) == self.FM
    assert params.get(CARRY_OVER_KEY)["qcom"]["ref"] == DEFAULT_MODEL_REF

  def test_a_later_pick_stands(self):
    for brand in ("mazda", None):  # None: picked on a new install before its first drive, in a Mazda
      with self.subTest(brand=brand):
        for key in (self.SMALL, SMALL_MODEL_SWITCHED, "CarParamsPersistent"):
          Params().remove(key)
        run_migration_zp(self._car(brand) if brand else Params())
        params = self._car("mazda")
        params.put(self.SMALL, self.FM, block=True)
        run_migration_zp(params)
        assert params.get(self.SMALL) == self.FM


class TestMazdaLongSwitch(OpenpilotTestCase):
  """Every install is moved once to openpilot longitudinal by the radar race on the Mazdas it is the default on."""

  ENGINE = [car.CarParams.CarFw(ecu="engine", fwVersion=b"PX2G-188K2-H\x00")]

  def _offer(self, params, candidate=CAR.MAZDA_CX5_2022):
    return long_offer(candidate, True, self.ENGINE, params.get, params.get_bool("AlphaLongitudinalEnabled"))

  @staticmethod
  def _switched(**stored):
    params = Params()
    for key, value in stored.items():
      params.put(key, value, block=True)
    run_migration_zp(params)
    return params

  def test_every_old_setup_gets_the_race(self):
    for stored in (
      {},                                                               # from main on the car's own cruise, or a new install
      {"AlphaLongitudinalEnabled": True},                               # from main on alpha long
      {"MazdaAlphaLong": 0, "MazdaStockCruise": True},                  # an earlier build kept the car's own cruise
      {"MazdaAlphaLong": 1, "AlphaLongitudinalEnabled": True},          # ... or alpha long by the radar teardown
    ):
      with self.subTest(stored=stored):
        for key in ("MazdaAlphaLong", "MazdaStockCruise", "AlphaLongitudinalEnabled", MAZDA_LONG_SWITCHED):
          Params().remove(key)
        offer = self._offer(self._switched(**stored))
        assert offer.on and offer.race and offer.stock_switch

  def test_a_car_the_race_failed_on_stays_off_it(self):
    params = self._switched(MazdaAlphaLong=2, AlphaLongitudinalEnabled=True)
    offer = self._offer(params)
    assert offer.on and offer.failed and not offer.race
    assert params.get_bool(MAZDA_LONG_SWITCHED)

  def test_other_mazdas_keep_the_alpha_switch(self):
    for alpha in (False, True):
      with self.subTest(alpha=alpha):
        Params().remove(MAZDA_LONG_SWITCHED)
        offer = self._offer(self._switched(AlphaLongitudinalEnabled=alpha), CAR.MAZDA_CX5_KE)
        assert offer.alpha_switch and offer.on == alpha and not offer.race

  def test_mazda_cruise_picked_later_stands(self):
    params = self._switched()
    params.put_bool("MazdaStockCruise", True, block=True)
    run_migration_zp(params)
    assert params.get_bool("MazdaStockCruise") and not self._offer(params).on
