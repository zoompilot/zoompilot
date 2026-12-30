"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.angleEps hasMeasurement and the item M fields after it (EPS build 0x15 with EN_M: measurement pages on page TRIM's
slot, SET 11-14): raw as opendbc decodes them from frames, untouched (zero, hasMeasurement false) before the first of them.
The pass timer (SET 15, EPS rc4 on) is the u16 in bytes 4-5, big-endian, TCNT_1 counts; 0 before the first.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom, messaging
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_angle_eps

angle = pytest.importorskip("opendbc.car.mazda.angle", reason="opendbc without the angle EPS")
if not hasattr(angle, "MEAS_LAG_A"):
  pytest.skip("opendbc without item M", allow_module_level=True)


def fill(fb):
  msg = messaging.new_message('carStateSP').carStateSP
  fill_angle_eps(msg.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb), SimpleNamespace(angle_sender=None))
  return msg.zoompilot.angleEps


def frame(addr, b0_6):
  return bytes(b0_6) + bytes([angle.fb_checksum(addr, bytes(b0_6))])


def feedback():
  fb = angle.AngleFeedback()
  fb.add_frame(angle.FB_SLOW_ADDR, frame(angle.FB_SLOW_ADDR, [angle.LAYOUT_VERSION << 4, 0, 0, 0, angle.BUILD_ID,
                                                             *angle.CAL_ID.to_bytes(2, 'big')]), 0)
  return fb


def meas(fb, t, sel, hi, lo, ctr=3):
  fb.add_frame(angle.FB_SLOW_ADDR, frame(angle.FB_SLOW_ADDR, [(angle.LAYOUT_VERSION << 4) | ctr, angle.Page.TRIM << 5, 0, 0,
                                                             hi & 0xFF, lo & 0xFF, sel << 1]), t)


def test_schema_appends_the_fields():
  fields = custom.CarStateZP.AngleEps.schema.fields
  numbers = {name: fields[name].proto.ordinal.explicit for name in
             ("thetaTrimLearn", "hasMeasurement", "coarseOffset", "coarseConf", "lagSample", "absOkB", "fineBad", "passTimer")}
  assert numbers == {"thetaTrimLearn": 18, "hasMeasurement": 19, "coarseOffset": 20, "coarseConf": 21, "lagSample": 22,
                     "absOkB": 23, "fineBad": 24, "passTimer": 25}


def test_no_measurement_yet():
  for fb in (angle.AngleFeedback(), feedback(), SimpleNamespace(cause=0, reason=None)):
    a = fill(fb)
    assert not a.hasMeasurement and (a.coarseOffset, a.coarseConf, a.lagSample, a.absOkB, a.fineBad, a.passTimer) == (0,) * 6


def test_measurement_pages():
  fb = feedback()
  meas(fb, 10_000_000, angle.MEAS_LAG_A, -5, 0x81)
  a = fill(fb)
  # only the lag page so far: the others untouched
  assert a.hasMeasurement and (a.lagSample, a.absOkB, a.coarseOffset, a.coarseConf, a.fineBad) == (-5, 0x81, 0, 0, 0)
  meas(fb, 20_000_000, angle.MEAS_CONF, 0xFF, 0xFE, 4)
  meas(fb, 30_000_000, angle.MEAS_LAG_F, 9, 1, 5)
  meas(fb, 40_000_000, angle.MEAS_OFF, -24000 >> 8, -24000 & 0xFF, 6)
  a = fill(fb)
  assert (a.coarseOffset, a.coarseConf, a.lagSample, a.absOkB, a.fineBad, a.passTimer) == (-24000, 0xFFFE, 9, 0x81, 1, 0)
  # the SAS invalid on the sample's tick: -128 as sent; a TRIM page (SET 0..10) or SET 15 changes none of it
  meas(fb, 50_000_000, angle.MEAS_LAG_A, -128, 0, 7)
  meas(fb, 60_000_000, 7, 0x10, 0x00, 8)
  meas(fb, 70_000_000, 15, 0x12, 0x34, 9)
  a = fill(fb)
  assert (a.coarseOffset, a.coarseConf, a.lagSample, a.absOkB, a.fineBad) == (-24000, 0xFFFE, -128, 0, 1)
  # was "fb.pass_timer is None" while code 15 was reserved; rc4 build g made it the pass timer
  assert fb.pass_timer == 0x1234 and a.passTimer == 0x1234
  meas(fb, 80_000_000, angle.MEAS_PASS, 0xFF, 0xFF, 10)
  assert fill(fb).passTimer == 0xFFFF


def test_the_pass_timer_alone():
  """V6 keeps this one of the measurement pages; the places of the others carry the ordinary TRIM page. It is logged all the same, and
  nothing claims a measurement that never came."""
  fb = feedback()
  for k in range(16):
    timer = 3000 + k
    page = (angle.MEAS_PASS, timer >> 8, timer & 0xFF) if k % 8 == 7 else (5, 0xFF, 0xF0)       # SET 5, trim -16
    meas(fb, 10_000_000 * (k + 1), *page, ctr=k % 15 + 1)
    a = fill(fb)
    last = 0 if k < 7 else 3007 if k < 15 else 3015
    assert (a.passTimer, a.passTimerMax) == (last, last)
    assert not a.hasMeasurement and (a.coarseOffset, a.coarseConf, a.lagSample, a.absOkB, a.fineBad) == (0,) * 5
    assert fb.assist_set == 5 and a.thetaTrim == pytest.approx(fb.trim_deg) and fb.trim_deg < 0 and not fb.permanent_fault
