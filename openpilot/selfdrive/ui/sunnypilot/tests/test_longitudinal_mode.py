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
