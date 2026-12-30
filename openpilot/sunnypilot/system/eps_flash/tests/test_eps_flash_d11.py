"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash's V6 image, without CAN: the bytes it may change, and the command helper (cmd.py).
"""
import itertools

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, cmd, epsflashd, patch as P, session as S, v6_layout as L
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import V6, ctx_with, pin, store, v6_image, v6_of, v6_patches, v6_stock


@pytest.fixture
def stock(monkeypatch):
  img = v6_stock()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  pin(monkeypatch, P.sha256(v6_image(img)))
  return img


# ------------------------------------------------------------------ what V6 may write

def _variant(stock, p, at):
  b = bytearray(P.apply(p, stock))
  b[at] ^= 1
  return checksums.fix(bytes(b))


class TestV6Ranges:
  """V6 against the unit's own stock dump, whatever runs on the unit now."""

  def test_the_synthetic_images_pass(self, tmp_path, stock):
    pl = v6_patches(stock)
    ctx = ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), pl)
    S.plan_images(ctx, "flash")
    for _, frm in pl:
      if frm is not v6_of(pl):
        S.plan_images(ctx, "update", frm["result_sha256"])

  @pytest.mark.parametrize("at,why", [*((a, f"outside its places \\(0x{a:05X}\\)") for a in
                                        (0x5A000, 0x4F00B, 0x5B1DB, 0x5BFF0, 0x4F004, 0x56659, 0x52000, 0x30020, 0x37F18, 0x37ED6)),
                                      (0x20020, "in blocks 0x10000, 0x20000, 0x30000, 0x40000, 0x50000")])
  @pytest.mark.parametrize("way", ["flash", "update"])
  def test_a_byte_outside_its_places_is_refused(self, tmp_path, stock, monkeypatch, at, why, way):
    """The image is sealed and pinned: this software names it, and it is refused all the same."""
    pl = v6_patches(stock)
    img = _variant(stock, v6_of(pl), at)
    bad = [c for c in pl if c[1] is not v6_of(pl)] + [("v6bad.json", P.make(stock, img, "V6", build=V6, cal_id=0x6222, rom="R"))]
    pin(monkeypatch, P.sha256(img))
    ctx = ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), bad)
    with pytest.raises(S.Abort, match=why):
      S.plan_images(ctx, way, *([pl[0][1]["result_sha256"]] if way == "update" else []))

  def test_one_that_leaves_a_block_alone_is_refused(self, stock):
    tgt = P.apply(v6_of(v6_patches(stock)), stock)
    for a, rest in ((0x40000, "0x10000, 0x30000, 0x50000"), (0x30000, "0x10000, 0x40000, 0x50000")):
      t = bytearray(tgt)
      t[a:a + 0x10000] = stock[a:a + 0x10000]
      assert f"in blocks {rest}:" in S.v6_change_outside(stock, bytes(t))
    assert "differ in size" in S.v6_change_outside(stock, tgt[:-1])

  def test_the_ranges(self):
    # written here once more: a place that moves in v6_layout.py has to move here too
    assert set(L.V6_RANGES) == {
      (0x1D11A, 0x1D13E), (0x1FFE4, 0x1FFE8), (0x37ED7, 0x37ED8), (0x37F17, 0x37F18), (0x42C78, 0x42C7C), (0x48C00, 0x48C04), (0x490CC, 0x490D0),
      (0x479F0, 0x48000), (0x4BB00, 0x4EFFC), (0x4F00C, 0x50000), (0x5665A, 0x5667E), (0x574B0, 0x57BA0), (0x57BA0, 0x57BE8), (0x5B1DC, 0x5BFE4),
      (0x5BFE4, 0x5BFF0), (0x5FF80, 0x5FF82)}
    assert L.V6_BLOCKS == (0x10000, 0x30000, 0x40000, 0x50000)
    assert [r for r in L.V6_RANGES if r[1] <= 0x20000] == [*P.BLOCK1_MAY_CHANGE]
    assert L.V6_AXIS == (40, 80, 90, 100, 120, 160, 200, 220, 240)
    # no guard in any list, and no two lists over each other
    spans = sorted([*L.V6_RANGES, *L.GUARDS])
    assert all(b <= c for (_, b), (c, _) in itertools.pairwise(spans))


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
    rc, sent, lines = self.run(["update"], [status])
    assert rc == 2 and sent is None and why in lines[0]

  def test_sends_the_command_and_follows_it_to_the_end(self):
    idle = {"t": 99.5, "busy": False, "lines": ["old line"], "state": "done", "result": {"ok": True, "msg": "old"}}
    running = {"t": 100.5, "busy": True, "lines": ["old line", "a"], "state": "running", "action": "update"}
    done = {"t": 101.0, "busy": False, "lines": ["a", "b"], "state": "done", "action": "update",
            "result": {"ok": True, "msg": "update done: X"}}
    rc, sent, lines = self.run(["update"], [idle, running, done])
    assert rc == 0 and sent == {"cmd": "update", "id": 7, **NOW}
    assert lines == ["sent update", "a", "b", "OK: update done: X"]

  def test_a_failure_exits_1(self):
    idle = {"t": 99.5, "busy": False}
    failed = {"t": 100.5, "busy": False, "state": "failed", "action": "install", "op_started": 1000.2,
              "result": {"ok": False, "msg": "no V6 here"}}
    rc, sent, lines = self.run(["install"], [idle, failed])
    assert rc == 1 and sent == {"cmd": "install", "id": 7, **NOW} and lines[-1] == "FAILED: no V6 here"

  def test_not_taken(self):
    idle = {"t": 99.5, "busy": False, "state": "done", "action": "update", "op_started": 900.0}
    rc, _, lines = self.run(["update"], [idle])
    assert rc == 1 and "did not take" in lines[-1]

  def test_bad_arguments(self):
    for bad in (["--rom", "X"], ["--rom", "K"], ["--rom", "R"], ["--build", "0x14"], ["--stage", "1"]):
      with pytest.raises(SystemExit):
        cmd.parse(["update", *bad])
    assert cmd.parse(["restore_stock"]).action == "restore_stock"
