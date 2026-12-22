"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from opendbc.car.structs import car
from openpilot.sunnypilot.system.params_migration import _migrate_mazda_longitudinal, _migrate_model_bundle_slots


class TestModelBundleSlotMigration(OpenpilotTestCase):
  """Pre-split, a chestnut user's big-model selection lived in the single ActiveBundle.
  The migration seeds both slots; per-source validation later drops whichever does not
  match its own manifest."""

  def test_seeds_chestnut_slot_from_active_bundle(self):
    params = Params()
    bundle = {"ref": "big", "minimumSelectorVersion": 18}
    params.put("ModelManager_ActiveBundle", bundle, block=True)
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") == bundle
    assert params.get("ModelManager_ActiveBundle") == bundle

  def test_noop_when_chestnut_slot_already_set(self):
    params = Params()
    params.put("ModelManager_ActiveBundle", {"ref": "small"}, block=True)
    params.put("ModelManager_ActiveBundleChestnut", {"ref": "big"}, block=True)
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") == {"ref": "big"}

  def test_noop_when_no_selection(self):
    params = Params()
    _migrate_model_bundle_slots(params)
    assert params.get("ModelManager_ActiveBundleChestnut") is None



class TestMazdaLongitudinalMigration(OpenpilotTestCase):
  """Mazda's radar race platforms get openpilot longitudinal by default. A device that has already been in a Mazda
  keeps the setup it had; a new install gets the default."""

  @staticmethod
  def _installed(brand="mazda", alpha=None, radar_mode=None):
    params = Params()
    if brand is not None:
      params.put("CarParamsPersistent", car.CarParams.new_message(brand=brand).to_bytes(), block=True)
    if alpha is not None:
      params.put_bool("AlphaLongitudinalEnabled", alpha, block=True)
    if radar_mode is not None:
      params.put("MazdaRadarMode", radar_mode, block=True)
    _migrate_mazda_longitudinal(params)
    return params

  def test_a_new_install_gets_the_default(self):
    params = self._installed(brand=None)
    assert params.get("MazdaAlphaLong") == 0 and not params.get_bool("MazdaStockCruise")

  def test_the_car_s_own_cruise_stays(self):
    for alpha in (None, False):
      params = self._installed(alpha=alpha)
      assert params.get_bool("MazdaStockCruise") and params.get("MazdaAlphaLong") == 0

  def test_alpha_long_by_the_radar_teardown_stays(self):
    for radar_mode in (None, 0):
      params = self._installed(alpha=True, radar_mode=radar_mode)
      assert params.get("MazdaAlphaLong") == 1 and not params.get_bool("MazdaStockCruise")
      assert params.get_bool("AlphaLongitudinalEnabled")

  def test_alpha_long_by_the_race_is_the_default(self):
    params = self._installed(alpha=True, radar_mode=1)
    assert params.get("MazdaAlphaLong") == 0 and not params.get_bool("MazdaStockCruise")

  def test_another_brand_is_left_alone(self):
    params = self._installed(brand="toyota", alpha=False)
    assert params.get("MazdaAlphaLong") == 0 and not params.get_bool("MazdaStockCruise")

  def test_runs_once(self):
    # a new install's first drives are by the race, with no alpha switch: the next boot must not read that as an
    # old setup on the car's own cruise
    params = self._installed(brand=None)
    params.put("CarParamsPersistent", car.CarParams.new_message(brand="mazda").to_bytes(), block=True)
    _migrate_mazda_longitudinal(params)
    assert not params.get_bool("MazdaStockCruise") and params.get("MazdaAlphaLong") == 0
    # and a car taken off the race since stays off it
    params.put("MazdaAlphaLong", 2, block=True)
    _migrate_mazda_longitudinal(params)
    assert params.get("MazdaAlphaLong") == 2
