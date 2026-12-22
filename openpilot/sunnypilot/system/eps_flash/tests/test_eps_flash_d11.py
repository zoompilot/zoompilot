"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash's V6 update, without CAN: the bytes a V5.3 -> V6 or a V6 -> V6 change may write, the owner's test switch, the builder's
report and the command helper (cmd.py).
"""
import hashlib
import json
import os
import re

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, cmd, epsflashd, patch as P, release as R, session as S
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import APP_STOCK
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import V6, ctx_with, held, \
  store, v53_image, v53_of, v6_image, v6_of, v6_patches, v6_stock


@pytest.fixture
def stock(monkeypatch):
  img = v6_stock()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  monkeypatch.setattr(S, "V53_RESULT_SHA256", P.sha256(v53_image(img)))
  monkeypatch.setattr(S, "V6_RESULT_SHA256", P.sha256(v6_image(img)))
  return img


@pytest.fixture
def released(monkeypatch):
  monkeypatch.setattr(R, "V53_RELEASED", True)


@pytest.fixture
def v6_test(tmp_path, monkeypatch):
  """The owner's switch file present (release.V6_TEST_FILE), V6 not released."""
  f = tmp_path / "v6_test"
  f.write_text("")
  monkeypatch.setattr(R, "V6_TEST_FILE", str(f))
  return f


@pytest.fixture
def no_v6_test(tmp_path, monkeypatch):
  monkeypatch.setattr(R, "V6_TEST_FILE", str(tmp_path / "absent"))


# ------------------------------------------------------------------ K1: the lock record

# ------------------------------------------------------------------ K2: per-block scope

# ------------------------------------------------------------------ D17 5.4: a released refusal of 0x50000

FIRST = {"block": "0x50000", "kind": "nrc72", "ts": "f1"}


# ------------------------------------------------------------------ K4, K12: what an update to V6 may write

def _variant(stock, p, at):
  b = bytearray(P.apply(p, stock))
  b[at] ^= 1
  return checksums.fix(bytes(b))


class TestV6Ranges:
  def test_the_synthetic_pairs_pass(self, tmp_path, stock, v6_test):
    pl = v6_patches(stock)
    ctx = ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), pl)
    for frm in (v53_of(pl), v6_of(pl, "V6 early")):
      S.plan_images(ctx, "update", frm["result_sha256"], rom="R")

  def refused(self, tmp_path, stock, monkeypatch, pl, frm, img, why):
    """img, sealed and pinned as the final V6 image, over frm."""
    bad = [c for c in pl if c[1] is not v6_of(pl)] + [("v6bad.json", P.make(stock, img, "V6", build=V6, cal_id=0x6222, rom="R"))]
    monkeypatch.setattr(S, "V6_RESULT_SHA256", P.sha256(img))
    with pytest.raises(S.Abort, match=why):
      S.plan_images(ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), bad), "update", frm["result_sha256"], rom="R")

  @pytest.mark.parametrize("at", [0x5A000, 0x57B40, 0x4F00B, 0x5BF0C])
  def test_a_correction_outside_the_calibration_is_refused(self, tmp_path, stock, v6_test, monkeypatch, at):
    # the kit before D11 compared only below 0x40000: these, all in the cal blocks, went through
    pl = v6_patches(stock)
    self.refused(tmp_path, stock, monkeypatch, pl, v6_of(pl, "V6 early"), _variant(stock, v6_of(pl), at),
                 f"outside its allowed bytes \\(0x{at:05X}\\)")

  @pytest.mark.parametrize("at,why", [(0x4F004, "outside its allowed bytes \\(0x4F004\\)"), (0x5666A, "outside its allowed bytes \\(0x5666A\\)"),
                                      (0x52000, "outside its allowed bytes \\(0x52000\\)"),
                                      (0x30020, "outside its allowed bytes \\(0x30020\\)"), (0x37F18, "outside its allowed bytes \\(0x37F18\\)"),
                                      (0x20020, "in blocks 0x10000, 0x20000, 0x30000, 0x40000, 0x50000")])
  def test_v53_to_v6_outside_its_ranges_is_refused(self, tmp_path, stock, v6_test, monkeypatch, at, why):
    # the kit before D17 compared V6 with V6 only: from V5.3 any image went through
    pl = v6_patches(stock)
    self.refused(tmp_path, stock, monkeypatch, pl, v53_of(pl), _variant(stock, v6_of(pl), at), why)

  def test_v53_to_v6_that_leaves_a_block_alone_is_refused(self, stock):
    pl = v6_patches(stock)
    v53, v6 = v53_of(pl), v6_of(pl)
    src, tgt = P.apply(v53, stock), bytearray(P.apply(v6, stock))
    for a, rest in ((0x40000, "0x10000, 0x30000, 0x50000"), (0x30000, "0x10000, 0x40000, 0x50000")):
      t = bytearray(tgt)
      t[a:a + 0x10000] = src[a:a + 0x10000]
      assert f"in blocks {rest}, not those" in S.v6_change_outside(v53, v6, src, bytes(t))

  def test_no_other_pair_is_an_update(self, stock):
    pl = v6_patches(stock)
    assert S.v6_change_outside(pl[0][1], v6_of(pl), stock, stock) == "a V6 change V5.2 -> V6 is not an update"

  def test_the_ranges(self):
    assert S.V6_CAL_RANGES == ((0x4F00C, 0x50000), (0x57B00, 0x57B40), (0x5BF00, 0x5BF0C), (0x5FF80, 0x5FF82))
    assert S.V53_TO_V6_RANGES[:3] == ((0x1D12C, 0x1D13E), (0x1FFE4, 0x1FFE8), (0x37F17, 0x37F18))
    assert S.V53_TO_V6_RANGES[3] == (0x5666C, 0x5667E)
    assert S.V53_TO_V6_RANGES[:2] == P.BLOCK1_MAY_CHANGE and S.V53_TO_V6_BLOCKS == (0x10000, 0x30000, 0x40000, 0x50000)


REPORT = os.environ.get("EPS_V6_IMAGES_JSON")
IMAGES = os.environ.get("EPS_V6_IMAGES")
V53_IMAGE = os.environ.get("EPS_V53_IMAGE")      # the frozen V5.3 image (session.V53_RESULT_SHA256)


def _ranges(a: bytes, b: bytes):
  out, i = [], 0
  while i < len(a):
    if a[i] != b[i]:
      j = i
      while j + 1 < len(a) and a[j + 1] != b[j + 1]:
        j += 1
      out.append((i, j))
      i = j + 1
    else:
      i += 1
  return out


@pytest.mark.skipif(not (REPORT and os.path.isfile(REPORT)), reason="EPS_V6_IMAGES_JSON (the builder's v6_images.json) not set")
class TestBuilderReport:
  """The builder's diff report (cfw/builder/build_v6_images.py, v6_images.json) against the kit's range lists: its
  calibration windows are V6_CAL_RANGES. The images are test images until the final one exists."""
  def report(self):
    with open(REPORT) as f:
      return json.load(f)

  def test_the_builders_cal_windows_are_the_correction_ranges(self):
    rules = {v["rule"] for v in self.report()["pairs"].values() if v["rule"] != "information"}
    assert rules
    for rule in rules:
      got = {(int(a, 16), int(b, 16) + 1) for a, b in re.findall(r"0x([0-9A-Fa-f]+)-0x([0-9A-Fa-f]+)", rule)}
      assert got == set(S.V6_CAL_RANGES), rule

  def test_every_reported_difference_is_allowed(self):
    for lo, hi, _ in self.report()["pairs"]["R-S1 vs R-S2"]["ranges"]:
      assert any(a <= int(lo, 16) and int(hi, 16) < b for a, b in S.V6_CAL_RANGES), (lo, hi)

  @pytest.mark.skipif(not (IMAGES and os.path.isdir(IMAGES)), reason="EPS_V6_IMAGES (the built images) not set")
  def test_the_real_images_match_the_report_and_pass(self):
    img, rep = {}, self.report()
    for n in ("R-S1", "R-S2"):
      with open(os.path.join(IMAGES, f"{n}.bin"), "rb") as f:
        img[n] = f.read()
      want = rep["images"][n].get("image_sha256") or rep["images"][n].get("sha256")
      assert want is None or want == hashlib.sha256(img[n]).hexdigest()
    got = [(lo, hi) for lo, hi in _ranges(img["R-S1"], img["R-S2"])]
    assert got == [(int(lo, 16), int(hi, 16)) for lo, hi, _ in rep["pairs"]["R-S1 vs R-S2"]["ranges"]]
    v6 = {"build": V6, "rom": "R"}
    assert S.v6_change_outside(v6, v6, img["R-S1"], img["R-S2"]) is None      # a cal-only pair is a correction

  @pytest.mark.skipif(not (IMAGES and V53_IMAGE and os.path.isfile(V53_IMAGE)), reason="EPS_V6_IMAGES and EPS_V53_IMAGE not set")
  def test_the_real_v53_to_v6_passes(self):
    with open(V53_IMAGE, "rb") as f, open(os.path.join(IMAGES, "R-S1.bin"), "rb") as g:
      v53, r1 = f.read(), g.read()
    assert hashlib.sha256(v53).hexdigest() == S.V53_RESULT_SHA256
    assert S.v6_change_outside({"build": 0x15, "result_sha256": S.V53_RESULT_SHA256}, {"build": V6, "rom": "R"},
                               v53, r1) is None


# ------------------------------------------------------------------ K5: the owner's test switch

class TestTestSwitch:
  def test_without_the_file_there_is_no_v6(self, tmp_path, stock, no_v6_test):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    assert not R.offered(V6, True) and not R.offered(V6)
    cand, why = S.usable_patch(pl, S.STOCK_SHA256, False, st, v53_of(pl)["result_sha256"], "R")
    assert cand is None and why.startswith("V6 is not offered here")
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st)[0][1]["name"] == "V5.2"

  def test_with_the_file_a_command_takes_v6_and_the_page_is_unchanged(self, tmp_path, stock, v6_test):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    assert R.offered(V6, True) and not R.offered(V6) and R.V6_RELEASED is False
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st, v53_of(pl)["result_sha256"], "R")[0][1]["name"] == "V6"
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and o["patch"]["name"] == "V5.2"
    for p in (v53_of(pl), v6_of(pl)):                                     # recognised and restorable, nothing offered
      o = S.offers(held(p), st, pl, hardware=False)
      assert o["restore"] and not o["update"] and o["why"]["update"] == "already the newest release"

  def test_the_switch_path(self):
    assert R.V6_TEST_FILE == "/data/eps_flash/v6_test"


# ------------------------------------------------------------------ K6: Repair's one retry

# ------------------------------------------------------------------ K7: the command helper

class Params:
  def __init__(self, statuses):
    self.statuses, self.put_ = list(statuses), {}

  def get(self, k):
    assert k == epsflashd.STATUS
    return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

  def put(self, k, v):
    assert k == epsflashd.COMMAND
    self.put_[k] = v


class Clock:
  def __init__(self):
    self.t = 100.0

  def __call__(self):
    return self.t

  def sleep(self, s):
    self.t += s


NOW = {"at": 12.5, "boot": "this one"}    # page.stamp(): epsflashd drops a command without it


class TestCmd:
  def run(self, argv, statuses):
    p, c, lines = Params(statuses), Clock(), []
    cmd.stamp = lambda: dict(NOW)
    rc = cmd.main(argv, params=p, now=c, sleep=c.sleep, out=lines.append, cmd_id=7, wall=lambda: 1000.0)
    return rc, p.put_.get(epsflashd.COMMAND), lines

  @pytest.mark.parametrize("status,why", [(None, "no status"), ({"t": 90.0, "busy": False}, "s old"),
                                          ({"t": 99.5, "busy": True}, "is running")])
  def test_refused_unless_fresh_and_idle(self, status, why):
    rc, sent, lines = self.run(["update", "--rom", "R"], [status])
    assert rc == 2 and sent is None and why in lines[0]

  def test_sends_the_command_and_follows_it_to_the_end(self):
    idle = {"t": 99.5, "busy": False, "lines": ["old line"], "state": "done", "result": {"ok": True, "msg": "old"}}
    running = {"t": 100.5, "busy": True, "lines": ["old line", "a"], "state": "running", "action": "update"}
    done = {"t": 101.0, "busy": False, "lines": ["a", "b"], "state": "done", "action": "update",
            "result": {"ok": True, "msg": "update done: X"}}
    rc, sent, lines = self.run(["update", "--rom", "R"], [idle, running, done])
    assert rc == 0 and sent == {"cmd": "update", "id": 7, "rom": "R", **NOW}
    assert lines == ["sent update rom R", "a", "b", "OK: update done: X"]

  def test_a_failure_exits_1(self):
    idle = {"t": 99.5, "busy": False}
    failed = {"t": 100.5, "busy": False, "state": "failed", "action": "install", "op_started": 1000.2,
              "result": {"ok": False, "msg": "V6 is not offered here"}}
    rc, sent, lines = self.run(["install", "--rom", "R"], [idle, failed])
    assert rc == 1 and sent == {"cmd": "install", "id": 7, "rom": "R", **NOW} and lines[-1] == "FAILED: V6 is not offered here"

  def test_not_taken(self):
    idle = {"t": 99.5, "busy": False, "state": "done", "action": "update", "op_started": 900.0}
    rc, _, lines = self.run(["update"], [idle])
    assert rc == 1 and "did not take" in lines[-1]

  def test_bad_arguments(self):
    for bad in (["--rom", "X"], ["--rom", "K"], ["--stage", "1"]):
      with pytest.raises(SystemExit):
        cmd.parse(["update", *bad])
    assert cmd.parse(["restore_stock"]).rom is None


def test_the_release_switch_stays_off():
  assert R.V6_RELEASED is False and R.offered(V6) is False
