"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

import pytest
from opendbc.car.structs import car
from opendbc.sunnypilot.car.mazda.long_mode import LongOffer

from openpilot.selfdrive.ui.sunnypilot.longitudinal_mode import longitudinal_reachable


@pytest.mark.parametrize(("cp", "offer", "reachable"), [
  (None, LongOffer(), True),  # before the first drive
  (car.CarParams.new_message(), LongOffer(alpha_switch=True), True),   # one alpha switch away
  (car.CarParams.new_message(), LongOffer(stock_switch=True), True),   # a Mazda on its own cruise: one switch away too
  (car.CarParams.new_message(), LongOffer(on=True), True),
  (car.CarParams.new_message(), LongOffer(), False),
])
def test_hidden_only_without_any_longitudinal(cp, offer, reachable):
  assert longitudinal_reachable(SimpleNamespace(CP=cp, long_offer=offer)) == reachable


@pytest.mark.parametrize(("alpha", "stock_cruise"), [(True, True), (False, False)])
def test_params_pass_never_shows_the_alpha_switch_for_a_mazda_on_the_race(mazda_car, params, monkeypatch, alpha, stock_cruise):
  # the pass runs beside the render thread: upstream's value from the alpha switch, corrected later in the same
  # pass, flickered the home screen's longitudinal and Set Speed Assist icons
  from openpilot.selfdrive.ui.ui_state import UIState, ui_state

  CP = mazda_car({"AlphaLongitudinalEnabled": alpha, "MazdaStockCruise": stock_cruise})
  params.put("CarParamsPersistent", CP.to_bytes(), block=True)
  seen = []

  def record(self, name, value):
    if name == "has_longitudinal_control":
      seen.append(value)
    object.__setattr__(self, name, value)

  monkeypatch.setattr(UIState, "__setattr__", record, raising=False)
  try:
    ui_state.update_params()
  finally:
    params.remove("CarParamsPersistent")
  assert set(seen) == {not stock_cruise}
