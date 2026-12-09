"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import numpy as np
import pytest

from opendbc.car import DT_CTRL
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.mazda.eps_model import (SLEW_COUNTS_PER_S, FadeEstimate, ceiling, ceiling_lookup, flat_span, request_for,
                                         small_signal_gain, steady_delivered)


class TestStatic:
  # What the 2022 CX-5 was measured to deliver before the firmware was read (mazda-lateral.md);
  # the measured 1148 at low speed is this 1117 plus the friction term on a rising request.
  @pytest.mark.parametrize("kph, counts", [(10, 1117), (30, 1117), (40, 995), (50, 622), (100, 622)])
  def test_ceiling(self, kph, counts):
    assert ceiling(kph) == pytest.approx(counts, abs=1)

  @pytest.mark.parametrize("kph, gain", [(20, 1.41), (40, 1.41), (45, 1.175), (50, 0.94), (120, 0.94)])
  def test_small_signal_gain(self, kph, gain):
    assert small_signal_gain(kph) == pytest.approx(gain, abs=0.005)
    assert steady_delivered(100, kph) / 100 == pytest.approx(gain, abs=0.005)

  def test_low_speed_knee(self):
    # past 660 counts the map's slope falls to 0.28; it is flat from 1320
    assert (steady_delivered(990, 20) - steady_delivered(660, 20)) / 330 == pytest.approx(0.28, abs=0.01)
    assert steady_delivered(1321, 20) == pytest.approx(steady_delivered(2000, 20))

  @pytest.mark.parametrize("kph", [10, 30, 38, 42, 45, 48, 60, 100])
  @pytest.mark.parametrize("delivered", [-500, -100, 0, 50, 300, 580])
  def test_request_for_inverts_steady_delivered(self, kph, delivered):
    assert steady_delivered(request_for(delivered, kph), kph) == pytest.approx(delivered, abs=0.5)

  @pytest.mark.parametrize("kph", [10, 36, 40, 45, 50, 80])
  def test_request_for_stops_at_the_ceiling(self, kph):
    r = request_for(1e4, kph)
    assert steady_delivered(r, kph) == pytest.approx(ceiling(kph), abs=0.5)
    assert steady_delivered(r - 20, kph) < ceiling(kph) - 1
    assert request_for(-1e4, kph) == -r

  def test_request_envelope_reaches_the_plateau(self):
    from opendbc.car.mazda.values import CarControllerParams
    assert CarControllerParams.EPS_STEER_MAX >= round(request_for(1e4, 0.))

  def test_ceiling_lookup_is_the_function(self):
    bp, vals = ceiling_lookup()
    for kph in np.arange(0., 180., 0.25):
      assert np.interp(kph * CV.KPH_TO_MS, bp, vals) == pytest.approx(ceiling(kph), abs=2.)

  def test_slew(self):
    assert SLEW_COUNTS_PER_S == pytest.approx(933, abs=1)

  @pytest.mark.parametrize("a, b, span", [(0, 660, 0), (650, 670, 10), (660, 1320, 660), (1300, 1400, 20), (1320, 1500, 0),
                                          (-700, -1000, 300), (-1000, 1000, 680), (800, 800, 0)])
  def test_flat_span(self, a, b, span):
    assert flat_span(a, b) == flat_span(b, a) == span


class TestFadeEstimate:
  def test_ramp_leads_the_eps(self):
    f = FadeEstimate(DT_CTRL)
    out = [f.update(True) for _ in range(250)]
    # 2 s ramp, started 30 ms ahead of the observed edge
    assert out[0] == pytest.approx((0.01 + 0.03) / 2.0)
    assert out[99] == pytest.approx((1.0 + 0.03) / 2.0)
    assert out[-1] == 1.0

  def test_decays_with_a_two_second_time_constant(self):
    f = FadeEstimate(DT_CTRL)
    for _ in range(300):
      f.update(True)
    out = [f.update(False) for _ in range(200)]
    assert out[-1] == pytest.approx(np.exp(-1.0), rel=0.01)

  def test_reentry_ramps_from_where_the_decay_left_it(self):
    f = FadeEstimate(DT_CTRL)
    for _ in range(300):
      f.update(True)
    for _ in range(100):
      f.update(False)
    left = f.fade
    assert f.update(True) == pytest.approx(left + (0.01 + 0.03) / 2.0)
