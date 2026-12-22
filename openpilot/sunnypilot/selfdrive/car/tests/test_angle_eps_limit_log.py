"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.angleEps passTimerMax and the V6 fields after it (EPS build 0x16: the LIMIT page, 0x6B3 page 6, and opendbc
angle_v6.LimitWatch's log-only checks): copied as the carstate holds them, untouched (zero, hasLimit / hasSpeedCheck false)
before there is anything, and nothing at all from a watch that turned itself off.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom, messaging
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_angle_eps

angle = pytest.importorskip("opendbc.car.mazda.angle", reason="opendbc without the angle EPS")
if not hasattr(angle.Page, "LIMIT"):
  pytest.skip("opendbc without V6's LIMIT page", allow_module_level=True)
from opendbc.car.mazda import angle_v6
from opendbc.car.mazda.angle_v6 import LimitWatch

FIELDS = ("passTimerMax", "hasLimit", "limitSetId", "limitEnvK", "limitFlags", "limitPages", "zonePages", "twinPages", "ratePages",
          "flagPagesHandsOff", "appliedLimit", "appliedSlew", "hasSpeedCheck", "epsSpeedDiff", "epsSpeedDiffMax",
          "wheelRateExcursions", "wheelRateExcursionsHandsOff", "wheelRateRatioMax", "ceilingOverFrames", "ceilingOverMax",
          "wheelRateStopExcursionsHandsOff")


def fill(fb, watch=None):
  msg = messaging.new_message('carStateSP').carStateSP
  fill_angle_eps(msg.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb, angle_watch=watch),
                 SimpleNamespace(angle_sender=None))
  return msg.zoompilot.angleEps


def frame(addr, b0_6):
  return bytes(b0_6) + bytes([angle.fb_checksum(addr, bytes(b0_6))])


def v6_feedback(image="R-S1"):
  fb = angle.AngleFeedback()
  if image not in angle.V6_IMAGES:
    pytest.skip(f"{image} is not one of V6_IMAGES")
  cal_id = angle.CAL_IDS_V6[angle.V6_IMAGES.index(image)]
  fb.add_frame(angle.FB_SLOW_ADDR, frame(angle.FB_SLOW_ADDR, [angle.LAYOUT_VERSION << 4, 0, 0, 0, angle.V6_BUILD,
                                                             *cal_id.to_bytes(2, 'big')]), 0)
  return fb


def page(fb, t, page, b4_6, ctr):
  fb.add_frame(angle.FB_SLOW_ADDR, frame(angle.FB_SLOW_ADDR, [(angle.LAYOUT_VERSION << 4) | ctr, page << 5, 0, 0, *b4_6]), t)


def test_schema_appends_the_fields():
  fields = custom.CarStateZP.AngleEps.schema.fields
  assert {name: fields[name].proto.ordinal.explicit for name in FIELDS} == {name: 26 + i for i, name in enumerate(FIELDS)}


def test_nothing_yet():
  for fb, watch in ((angle.AngleFeedback(), None), (v6_feedback(), LimitWatch()), (SimpleNamespace(cause=0, reason=None), None)):
    a = fill(fb, watch)
    assert not a.hasLimit and not a.hasSpeedCheck
    assert all(getattr(a, f) == 0 for f in FIELDS if not f.startswith("has")), fb


def test_limit_page_and_watch():
  fb, watch = v6_feedback(), LimitWatch()
  page(fb, 10_000_000, angle.Page.SPEED, [0x00, 0x00, 0x50], 1)              # SPD_USED 40 km/h
  page(fb, 20_000_000, angle.Page.LIMIT, [5, 128, 0x45], 2)                  # set 5, env_k 512, RAISED, ZONE, RATE
  watch.update(fb, 41 / 3.6, 0., False)
  a = fill(fb, watch)
  assert a.hasLimit and (a.limitSetId, a.limitEnvK, a.limitFlags) == (5, 512, 0x45)
  assert (a.limitPages, a.zonePages, a.twinPages, a.ratePages, a.flagPagesHandsOff) == (1, 1, 0, 1, 1)
  assert a.hasSpeedCheck and a.epsSpeedDiff == pytest.approx(-1.) and a.epsSpeedDiffMax == pytest.approx(1.)
  # raised at 40 km/h (raw 80): the raised row's own value there, over stock's 1379 u and 909 counts/s
  assert (a.appliedLimit, a.appliedSlew) == (angle_v6.applied_limit("R-S1", 80, True), angle_v6.applied_slew("R-S1", 80, True))
  assert a.appliedLimit == angle_v6.RAISED_ROW[1][1] > 1379 and a.appliedSlew > 909
  page(fb, 30_000_000, angle.Page.TRIM, [0x12, 0x34, angle.MEAS_PASS << 1], 3)
  page(fb, 40_000_000, angle.Page.TRIM, [0x01, 0x00, angle.MEAS_PASS << 1], 4)
  # the largest and the latest from the first MEAS_PASS page on, though no other measurement page came
  a = fill(fb, watch)
  assert (a.passTimerMax, a.passTimer, a.hasMeasurement) == (0x1234, 0x100, False)


def test_a_watch_that_turned_itself_off():
  fb, watch = v6_feedback(), LimitWatch()
  watch.limit_pages, watch.enabled = 7, False
  page(fb, 20_000_000, angle.Page.LIMIT, [5, 128, 0x01], 2)
  a = fill(fb, watch)
  assert a.hasLimit and a.limitPages == 0 and not a.hasSpeedCheck


def test_the_ceiling_and_stop_line_counters_are_copied():
  fb, watch = v6_feedback(), LimitWatch()
  watch.ceiling_over_frames, watch.ceiling_over_max, watch.rate_excursions_stop_hands_off = 7, 40000, 3
  a = fill(fb, watch)
  assert (a.ceilingOverFrames, a.ceilingOverMax, a.wheelRateStopExcursionsHandsOff) == (7, 0x7FFF, 3)
