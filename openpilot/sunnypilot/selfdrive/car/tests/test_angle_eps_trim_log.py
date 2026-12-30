"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.angleEps thetaTrim / thetaTrimLearn: the angle EPS's THETA trim (0x6B3 page TRIM, build 0x14) reaches the log
from frames as opendbc decodes them, and is 0 / false before the first TRIM page.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import messaging
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_angle_eps

angle = pytest.importorskip("opendbc.car.mazda.angle", reason="opendbc without the angle EPS")


def fill(fb):
  msg = messaging.new_message('carStateSP').carStateSP
  fill_angle_eps(msg.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb), SimpleNamespace(angle_sender=None))
  return msg.zoompilot.angleEps


def frame(addr, b0_6):
  return bytes(b0_6) + bytes([angle.fb_checksum(addr, bytes(b0_6))])


def test_trim_from_a_trim_page():
  fb = angle.AngleFeedback()
  fb.add_frame(angle.FB_SLOW_ADDR, frame(angle.FB_SLOW_ADDR, [angle.LAYOUT_VERSION << 4, 0, 0, 0, angle.BUILD_ID,
                                                             *angle.CAL_ID.to_bytes(2, 'big')]), 0)
  counts = (-1229) & 0xFFFF
  page = frame(angle.FB_SLOW_ADDR, [(angle.LAYOUT_VERSION << 4) | 3, angle.Page.TRIM << 5, 0, 0, counts >> 8, counts & 0xFF, 1])
  fb.add_frame(angle.FB_SLOW_ADDR, page, 10_000_000)
  a = fill(fb)
  assert a.thetaTrim == pytest.approx(-1229 / 4096, abs=1e-6) and a.thetaTrimLearn


def test_no_trim_page_yet():
  a = fill(angle.AngleFeedback())
  assert a.thetaTrim == 0. and not a.thetaTrimLearn
  a = fill(SimpleNamespace(cause=0, reason=None))   # a carstate without the fields
  assert a.thetaTrim == 0. and not a.thetaTrimLearn
