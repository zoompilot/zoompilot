"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash for V6, without CAN or firmware: block 0x10000 in the kit (Repair, part texts, block order, restore source,
refused erase), the pre-flash guard on block 0x10000 images (block1.py), the V6 choice by the release held and the calibration set,
and the recovery of a unit that answers nothing. The images are synthetic, built here (a random image with the stock
ceiling table and axes, sealed); the flash itself against the real boot is rehearsed in the emulator
(zoompilot-research eps_angle/flash_device/rehearse_v6.py).
"""
import os
import random
import struct
from types import SimpleNamespace

import pytest

from opendbc.car.mazda import angle as A
from opendbc.car.mazda.unasked_torque import V6_END_FALL, V6_END_FALL_PROVISIONAL
from openpilot.sunnypilot.system.eps_flash import block1 as B1, checksums, epsflashd, patch as P, \
  session as S, v6_layout as L, vbf as V, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import APP_M1, APP_STOCK, FakeCcp, assist_ram, \
  ctx_for, daemon, names, wait

SIZE = P.SIZE
STOCK_TABLE = (1724, 1724, 1552, 1379, 862, 862, 862, 862, 862)     # 0x5666C = 0x1D12C on the stock image
AXIS = (20, 40, 60, 80, 100, 120, 160, 200, 240)
RAISED = (2208, 1500, 1300, 1250, 1200, 1100, 920, 862, 862)        # on V6's own speeds, L.V6_AXIS
V6 = A.V6_BUILD
NOCAN = SimpleNamespace(hardware=False, sleep=lambda s: None)    # a transport no test here sends on


def _put(b: bytearray, span, values) -> None:
  b[span[0]:span[1]] = struct.pack(">9h", *values)


def v6_stock(seed=3) -> bytes:
  """A random image shaped like the stock one where V6 looks: the ceiling tables and axes, the F188 immediates, sealed."""
  b = bytearray(random.Random(seed).randbytes(SIZE))
  for span in (B1.APP_TABLE, B1.MON_TABLE):
    _put(b, span, STOCK_TABLE)
  for span in (B1.APP_AXIS, B1.MON_AXIS):
    _put(b, span, AXIS)
  b[0x37ED6:0x37ED8] = b"\xE2-"
  b[0x37F16:0x37F18] = b"\xE0C"
  return checksums.fix(bytes(b))


def v6_image(stock: bytes, cal=1, table=RAISED) -> bytes:
  """A V6 image: F188 '+', a dummy cave in 0x40000, a dummy cal6 (cal: another one is a correction), both
  tables raised, on V6's own speeds. Sealed."""
  b = bytearray(stock)
  b[0x37ED7], b[0x37F17] = ord("+"), ord("D")
  b[0x4BB00:0x4BB10] = b"V6 cave, dummy.."
  b[L.CAL6[0]:L.CAL6[0] + 16] = b"C60C" + bytes([cal]) + bytes(11)
  for span in (B1.APP_AXIS, B1.MON_AXIS):
    _put(b, span, L.V6_AXIS)
  for span in (B1.APP_TABLE, B1.MON_TABLE):
    _put(b, span, table)
  return checksums.fix(bytes(b))


def v5_image(stock: bytes) -> bytes:
  b = bytearray(stock)
  b[0x37ED7] = ord("+")
  b[0x30010:0x30013] = b"\x01\x02\x03"
  b[0x4BB00:0x4BB08] = b"V5 cave."
  return checksums.fix(bytes(b))


def v51_image(stock: bytes) -> bytes:
  """Another release from before V6. As v6_image without the tables and with its own cave."""
  b = bytearray(stock)
  b[0x37ED7] = ord("+")
  b[0x4BB00:0x4BB09] = b"V53 cave."
  return checksums.fix(bytes(b))


def pin(monkeypatch, sha: str | None) -> None:
  """This software names the image."""
  monkeypatch.setattr(S, "V6_RESULT_SHA256", sha)


@pytest.fixture
def stock(monkeypatch):
  img = v6_stock()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  pin(monkeypatch, P.sha256(v6_image(img)))
  return img


def v6_patches(stock):
  """V5.2 and V5.1, V6 (the pinned image), and an earlier V6 whose calibration it corrects."""
  return [("v52.json", P.make(stock, v5_image(stock), "V5.2", build=0x14, cal_id=0xFA90)),
          ("v6.json", P.make(stock, v6_image(stock), "V6", build=V6, cal_id=0x6222, rom="R")),
          ("v6_early.json", P.make(stock, v6_image(stock, 0), "V6 early", build=V6, cal_id=0x6111, rom="R")),
          ("v51.json", P.make(stock, v51_image(stock), "V5.1", build=0x13, cal_id=0xFA90))]


def v51_of(patches):
  return next(p for _, p in patches if p.get("build") == 0x13)


def v6_of(patches, name="V6"):
  return next(p for _, p in patches if p["name"] == name)


def store(tmp_path, stock, *reads, name="VIN1") -> S.Store:
  """A unit with its stock dump and one backup per entry of reads: an int or None (one read, the old format) or a list
  (the two reads a backup takes now)."""
  st = S.Store(str(tmp_path), name)
  with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
    f.write(stock)
  for i, r in enumerate(reads or [None]):
    e = {"ts": f"t{i}", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True}
    if isinstance(r, list):
      e.update(assist_sets=r, assist_set=r[0] if len(set(r)) == 1 else None)
    else:
      e["assist_set"] = r
    st.add_backup(e)
  return st


def ctx_with(tmp_path, st, patches):
  return S.Ctx(SimpleNamespace(hardware=False, sleep=lambda s: None), st, S.Status(), patches,
               lambda mv, voltage_only=False: [], lambda s: True, lambda: False, lambda on: None)


def held(p):
  return {**APP_M1, "result_sha256": p["result_sha256"], "build": p.get("build")}


# ------------------------------------------------------------------ guard 5 (block1.py)

class TestBlock1Guard:
  def test_a_sealed_raised_image_and_a_stock_rom_image_pass(self, stock):
    assert B1.problems(stock, stock) == []
    assert B1.problems(v6_image(stock), stock) == []
    assert B1.problems(v5_image(stock), stock) == []
    assert B1.touches(v6_image(stock), stock) and not B1.touches(v51_image(stock), stock)

  def test_the_checks_agree_with_the_vendored_tool(self, stock):
    for img in (stock, v6_image(stock), bytes(random.Random(9).randbytes(SIZE))):
      a, b, _ = B1.CRC_B
      assert B1.crc32_mpeg2(img[a:b]) == checksums.crc32_raw(img[a:b])
      assert B1.sum16(img) == checksums.sum16(img)
    assert B1.crc_b_residue(v6_image(stock)) == checksums.CRC_RESIDUE

  def bad(self, stock, edit, seal=True):
    b = bytearray(v6_image(stock))
    edit(b)
    return checksums.fix(bytes(b)) if seal else bytes(b)

  @pytest.mark.parametrize("what,edit,seal,want", [
    ("stale CRC-B word", lambda b: _put(b, B1.MON_TABLE, (2100,) * 2 + RAISED[2:]) or _put(b, B1.APP_TABLE, (2100,) * 2 +
                                                                                           RAISED[2:]), "sum_only", "CRC-B"),
    ("wrong SUM-16", lambda b: b.__setitem__(slice(0x5FF80, 0x5FF82), b"\x00\x01"), False, "SUM-16"),
    ("monitor copy left stock, sealed", lambda b: _put(b, B1.MON_TABLE, STOCK_TABLE), True, "not byte-equal"),
    ("application copy left stock, sealed", lambda b: _put(b, B1.APP_TABLE, STOCK_TABLE), True, "not byte-equal"),
    ("another monitor byte, sealed", lambda b: b.__setitem__(0x1D200, b[0x1D200] ^ 1), True, "differ from the stock dump"),
    ("the CRC-A word", lambda b: b.__setitem__(0x1FFE0, b[0x1FFE0] ^ 1), "sum_only", "differ from the stock dump"),
    ("a byte past the CRC words", lambda b: b.__setitem__(0x1FFF0, b[0x1FFF0] ^ 1), True, "differ from the stock dump"),
    ("a knot above 0x8A0", lambda b: [_put(b, s, (0x8A1,) + RAISED[1:]) for s in (B1.APP_TABLE, B1.MON_TABLE)], True,
     "outside"),
    ("a knot below stock", lambda b: [_put(b, s, RAISED[:7] + (861,) * 2) for s in (B1.APP_TABLE, B1.MON_TABLE)], True,
     "outside"),
    ("a table that rises", lambda b: [_put(b, s, RAISED[:5] + (2000,) + RAISED[6:]) for s in (B1.APP_TABLE, B1.MON_TABLE)],
     True, "rises"),
    ("an axis moved", lambda b: [_put(b, s, (10,) + AXIS[1:]) for s in (B1.APP_AXIS, B1.MON_AXIS)], True, "axis"),
    ("V6's axis but for one", lambda b: [_put(b, s, L.V6_AXIS[:8] + (242,)) for s in (B1.APP_AXIS, B1.MON_AXIS)], True, "is not V6's"),
    ("stock's axis under V6's table", lambda b: [_put(b, s, AXIS) for s in (B1.APP_AXIS, B1.MON_AXIS)], True, "is not V6's"),
    ("the monitor's axis left stock", lambda b: _put(b, B1.MON_AXIS, AXIS), True, "the monitor speed axis"),
    ("the application's axis left stock", lambda b: _put(b, B1.APP_AXIS, AXIS), True, "the application speed axis"),
    ("a guard written", lambda b: b.__setitem__(0x5BFF0, b[0x5BFF0] ^ 1), True, "beside V6's code"),
  ])
  def test_each_rule_refuses(self, stock, what, edit, seal, want):
    if seal == "sum_only":
      b = bytearray(v6_image(stock))
      edit(b)
      struct.pack_into(">H", b, 0x5FF80, checksums.sum16(bytes(b)))
      img = bytes(b)
    else:
      img = self.bad(stock, edit, seal)
    got = B1.problems(img, stock)
    assert any(want in g for g in got), (what, got)

  def table_problems(self, stock, app, mon=None):
    return B1.problems(self.bad(stock, lambda b: (_put(b, B1.APP_TABLE, app), _put(b, B1.MON_TABLE, mon or app))), stock)

  def test_the_table_never_rises(self, stock):
    assert self.table_problems(stock, RAISED) == []
    for k in range(8):                      # anywhere, by one
      t = list(RAISED)
      t[k + 1] = t[k] + 1
      got = self.table_problems(stock, tuple(t))
      assert any(f"rises with speed from {L.V6_AXIS[k] / 2:g} to {L.V6_AXIS[k + 1] / 2:g} km/h" in g for g in got), (k, got)

  @pytest.mark.parametrize("which", ["app", "mon"])
  def test_a_rise_in_one_copy_only(self, stock, which):
    up = (*RAISED[:4], 1260, *RAISED[5:])
    got = self.table_problems(stock, *((up, RAISED) if which == "app" else (RAISED, up)))
    assert any("not byte-equal" in g for g in got) and any("rises" in g for g in got)

  def test_stocks_limit_is_taken_at_the_same_speed(self, stock):
    """V6's knots are at other speeds than stock's. At 45 km/h stock's own limit is 1120, between its knots at 40 and 50."""
    assert B1.limit(AXIS, STOCK_TABLE, 90) == 1379 + (862 - 1379) / 2 == 1120.5
    ok = (1760, 1379, 1121, 1000, 1000, 1000, 920, 862, 862)
    assert self.table_problems(stock, ok) == []
    # planted: one unit under it there, though knot 2 is far over what a comparison of knot with knot would ask for knot 4 (862)
    assert self.table_problems(stock, (*ok[:2], 1120, *ok[3:])) == ["the ceiling at 40.5 km/h is 1353.1, outside 1353.15..2208"]
    # planted: under stock's only between two knots, where stock's bends at 30 km/h and this one is straight
    assert self.table_problems(stock, (1724, *ok[1:]))[0].startswith("the ceiling at 20.5 km/h is ")

  def test_every_speed_of_the_table_is_compared(self, stock, monkeypatch):
    # planted: only the knots of V6's own axis looked at
    seen = []
    real = B1.limit
    monkeypatch.setattr(B1, "limit", lambda axis, vals, raw: (seen.append(raw), real(axis, vals, raw))[1])
    assert B1.problems(v6_image(stock), stock) == [] and set(seen) == set(range(601))

  def test_the_kit_refuses_before_any_frame(self, tmp_path, stock, monkeypatch):
    bad = bytearray(v6_image(stock))
    _put(bad, B1.MON_TABLE, (2100,) * 2 + RAISED[2:])        # not the application's copy
    bad = checksums.fix(bytes(bad))
    v51 = v51_of(v6_patches(stock))
    pl = [("v51.json", v51), ("bad.json", P.make(stock, bad, "TEST-ONLY bad", build=V6, cal_id=0x6111, rom="R"))]
    pin(monkeypatch, P.sha256(bad))
    monkeypatch.setattr(S, "identify_full", lambda ctx, listen_s=0.0: {**held(v51), "verified": True})
    from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import Recorder
    r = Recorder()
    ctx = ctx_for(tmp_path, r, pl)
    ctx.store = store(tmp_path, stock, [5, 5])
    before = {"direction": "flash", "phase": "done", "target_sha256": v51["result_sha256"]}
    ctx.store.set_journal(before)
    before = ctx.store.journal()
    with pytest.raises(S.Abort, match=r"failed its checks, nothing erased: .*not byte-equal"):
      S.run_flash(ctx, "update")
    assert r.sent == [] and ctx.store.journal() == before


# ------------------------------------------------------------------ patch format

class TestPatchV6:
  def test_rom_round_trips_and_reaches_the_release_line(self, stock):
    p = P.make(stock, v6_image(stock), "V6", for_car=True, build=V6, cal_id=0x6001, rom="R")
    P.check(p)
    assert p["rom"] == "R" and P.release_entry(p)["rom"] == "R"
    old = P.make(stock, v5_image(stock), "V5.2", for_car=True, build=0x14, cal_id=1)
    assert "rom" not in P.release_entry(old)

  def test_only_a_patch_with_rom_r_writes_block_0x10000(self, stock):
    P.check(P.make(stock, v51_image(stock), "x"))
    with pytest.raises(P.PatchError, match="without rom R changes block 0x10000"):
      P.check(P.make(stock, v6_image(stock), "x"))

  def test_an_r_image_changes_only_the_monitor_table_and_crc_b_in_block_0x10000(self, stock):
    b = bytearray(v6_image(stock))
    b[0x1D200] ^= 1
    with pytest.raises(P.PatchError, match="outside the monitor table"):
      P.check(P.make(stock, checksums.fix(bytes(b)), "x", rom="R"))

  @pytest.mark.parametrize("at", [B1.APP_AXIS[0], B1.MON_AXIS[0]])
  @pytest.mark.parametrize("k", range(9))
  def test_a_patch_moves_the_speeds_only_to_v6s_own(self, stock, at, k):
    b = bytearray(v6_image(stock))
    b[at + 2 * k + 1] ^= 2                   # one speed of one copy, 1 km/h off
    with pytest.raises(P.PatchError, match="changes the torque table's speeds to others than V6's"):
      P.check(P.make(stock, checksums.fix(bytes(b)), "x", rom="R"))

  def test_the_applications_speeds_need_rom_r(self, stock):
    b = bytearray(v51_image(stock))
    _put(b, B1.APP_AXIS, L.V6_AXIS)
    with pytest.raises(P.PatchError, match="to others than V6's"):
      P.check(P.make(stock, checksums.fix(bytes(b)), "x"))

  @pytest.mark.parametrize("k,v", [("rom", "X"), ("rom", "K"), ("rom", 1)])
  def test_bad_fields(self, stock, k, v):
    p = P.make(stock, v6_image(stock), "x", rom="R")
    p[k] = v
    with pytest.raises(P.PatchError):
      P.check(p)


# ------------------------------------------------------------------ the calibration set and the image choice

class TestSetReads:
  def test_the_backup_reads_the_set_twice(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    e = S.run_backup(ctx_for(tmp_path, FakeCcp(stock, ram=assist_ram(5))))
    assert e["assist_sets"] == [5, 5] and e["assist_set"] == 5

  def test_reads_that_differ_are_unread(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))

    class Flip(FakeCcp):
      learn_reads = 0

      def send(self, arb, d):
        from openpilot.sunnypilot.system.eps_flash import ccp
        if d[0] == ccp.SET_MTA and int.from_bytes(d[4:8], "big") == S.ASSIST_LEARN:
          self.learn_reads += 1
          if self.learn_reads == 2:      # the second read finds set 8
            self.ram.update(assist_ram(8))
        super().send(arb, d)
    e = S.run_backup(ctx_for(tmp_path, Flip(stock, ram=assist_ram(5))))
    assert e["assist_set"] is None and "two reads differ (5, 8)" in e["assist_set_why"]


class TestChoice:
  def test_install_and_update_write_the_pinned_image(self, tmp_path, stock):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, None)                       # no set on record either
    assert S.offers(APP_STOCK, st, pl, hardware=False)["patch"]["result_sha256"] == S.V6_RESULT_SHA256
    for p in (pl[0][1], v51_of(pl)):
      st.set_journal({"direction": "flash", "phase": "done", "target_sha256": p["result_sha256"]})
      o = S.offers(held(p), st, pl, hardware=False)
      assert o["update"] and o["patch"]["result_sha256"] == S.V6_RESULT_SHA256

  def test_an_earlier_v6_image_gets_the_corrected_one_by_command_only(self, tmp_path, stock, monkeypatch):
    pl = v6_patches(stock)
    early, v6 = v6_of(pl, "V6 early"), v6_of(pl)
    monkeypatch.setattr(S, "V6_EARLIER_SHA256", (early["result_sha256"],))
    st = store(tmp_path, stock, [5, 5])
    st.set_journal({"direction": "update", "phase": "done", "target_sha256": early["result_sha256"]})
    o = S.offers(held(early), st, pl, hardware=False)
    assert not o["update"] and o["restore"] and o["why"]["update"] == "already V6"
    src, tgt, _ = S.plan_images(ctx_with(tmp_path, st, pl), "update", early["result_sha256"])
    assert V.plan(src, tgt) == ([V.GUARD], [V.GUARD])
    with pytest.raises(S.Abort, match="already holds the newest"):
      S.plan_images(ctx_with(tmp_path, st, pl), "update", v6["result_sha256"])

  def test_only_the_pinned_image_is_written(self, stock, monkeypatch):
    pl = v6_patches(stock)
    pick = lambda pl, hardware=False: S.usable_patch(pl, S.STOCK_SHA256, hardware)  # noqa: E731
    gone = (None, "the V6 image is not on this device")
    assert pick(pl)[0][1] is v6_of(pl)
    assert pick([c for c in pl if c[1] is not v6_of(pl)]) == gone                    # an earlier one is not a stand-in
    assert pick(pl, hardware=True) == gone                                           # test-only
    car = [(n, {**p, "test_only": False}) for n, p in pl]
    assert pick(car, hardware=True)[0][1]["name"] == "V6"
    assert S.usable_patch(car, "ab" * 32, True) == gone                              # another stock image
    for odd in ({"rom": None}, {"build": 0x15}):
      assert pick([(n, {**p, **odd}) for n, p in car]) == gone
    monkeypatch.setattr(S, "V6_RESULT_SHA256", None)
    assert pick(car) == gone


# ------------------------------------------------------------------ block 0x10000 in the kit

class TestResume:
  def test_a_cut_update_rebuilds_its_own_images(self, tmp_path, stock, monkeypatch):
    """Finish: both images of the V6 update that was cut, also when the kit's byte ranges moved since
    it started: the unit sits in its boot, and its journal's target was checked."""
    pl = v6_patches(stock)
    ctx = ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), pl)
    v51, v6 = v51_of(pl), v6_of(pl)
    monkeypatch.setattr(L, "V6_RANGES", ())
    src, tgt, _ = S.plan_images(ctx, "update", v51["result_sha256"], v6["result_sha256"])
    assert (src, tgt) == (P.apply(v51, stock), P.apply(v6, stock))
    with pytest.raises(S.Abort, match="outside its places"):
      S.plan_images(ctx, "update", v51["result_sha256"])
    with pytest.raises(S.Abort, match="no longer on the device"):
      S.plan_images(ctx, "update", v51["result_sha256"], "ef" * 32)


class TestBlockOrder:
  def test_v6_erases_0x10000_second_and_writes_it_first(self, stock):
    erase, data = V.plan(stock, v6_image(stock))
    assert erase == [(0x50000, 0x60000), (0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000)]
    assert data == [(0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000)]
    assert V.plan(v6_image(stock), stock) == (erase, data)

  def test_v51_to_v6_is_all_four_with_0x10000_the_first(self, stock):
    # 0x10000 before 0x30000: no V5 ever erased it, so if it is refused the others are still untouched. 0x50000 holds the start word:
    # erased first and written last, no cut in between leaves an image that starts
    erase, data = V.plan(v51_image(stock), v6_image(stock))
    assert erase == [(0x50000, 0x60000), (0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000)]
    assert data == [(0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000)]

  def test_every_block_v6_writes_is_a_kit_block(self, stock):
    assert set(V.plan(stock, v6_image(stock))[1]) <= set(S.KIT_BLOCKS)


def plan_of(blocks):
  data = [(a, a + (0x10000 if a >= 0x10000 else 0x2000)) for a in sorted(blocks)]
  return SimpleNamespace(erase=[data[-1]] + data[:-1], data=data, vbf=SimpleNamespace(blocks=data))


class TestParts:
  def test_part_texts_follow_the_plan(self, tmp_path):
    """The page's part numbers: the older releases' three stay 1 to 3 on either kit, 0x10000 is the fourth."""
    ctx = ctx_for(tmp_path, NOCAN)
    ev = S._on_event(ctx, {}, "flash")
    ev.planned(plan_of([0x10000, 0x30000, 0x40000, 0x50000]))
    ev("erase", block=0x50000)
    ev("erased", block=0x50000)
    ev("erase", block=0x10000)
    ev("erased", block=0x10000)
    ev("download", block=0x10000, done=0, total=0x10000)
    ev("crc", block=0x10000, got=1, want=1)
    assert ctx.status.d["plain"] == ["Erasing part 3 of 4.", "Erasing part 4 of 4.", "Part 4 of 4 written and checked."]
    ctx = ctx_for(tmp_path / "b", NOCAN)
    ev = S._on_event(ctx, {}, "flash")
    ev.planned(plan_of([0x40000, 0x50000]))
    ev("erase", block=0x50000)
    assert ctx.status.d["plain"] == ["Erasing part 3 of 3."]


# ------------------------------------------------------------------ restore source and resume

# ------------------------------------------------------------------ a unit that answers nothing: recovery

NONE = {"where": "none", "f188": None}


class TestRecovery:
  @pytest.mark.parametrize("journal,want", [
    ({"direction": "flash", "phase": "written, application not confirmed"}, True),
    ({"direction": "flash", "phase": "aborted after erase"}, True), ({"direction": "update", "phase": "erased"}, True),
    ({"direction": "restore", "phase": "written"}, True), ({"direction": "flash", "phase": "done"}, False),
    ({"direction": "flash", "phase": "aborted before erase"}, False),
    ({"direction": "flash", "phase": "aborted after erase", "lock_refusal": "later"}, False), (None, False)])
  def test_offered_after_an_unfinished_flash_of_ours(self, tmp_path, stock, journal, want):
    st = store(tmp_path, stock, [5, 5])
    if journal:
      st.set_journal(journal)
    o = S.offers(NONE, st, v6_patches(stock), hardware=False)
    assert o["recover"] is want and not any(o[k] for k in ("flash", "update", "restore", "resume", "check"))
    assert (epsflashd.resolve("restore_stock", journal, NONE) == "recover_restore") is want
    snap = {"identity": NONE, "offers": o, "gates_erase": [], "journal": journal}
    assert names(view.buttons(snap)) == (["restore_stock"] if want else [])
    assert view.status(snap) == ("No EPS answer", "Tap restore stock." if want else "Trying again every 15 s.")

  def test_no_own_dump_no_recovery(self, tmp_path, stock):
    st = S.Store(str(tmp_path), "V")
    st.set_journal({"direction": "flash", "phase": "written"})
    assert not S.offers(NONE, st, [], hardware=False)["recover"]

  def test_while_the_window_is_open_the_page_says_cycle_the_ignition(self):
    st = {"busy": True, "state": "running", "action": "restore_stock", "window": True, "pct": 0}
    assert view.status(st) == ("Restoring", "Ignition off 5 s, then on.")
    assert len(view.WINDOW) <= view.LINE_MAX

  def test_a_stopped_install_that_left_no_answer_says_restore(self):
    st = {"state": "fatal", "action": "install", "journal": {"direction": "flash"}, "offers": {"recover": True},
          "identity": NONE}
    assert view.status(st) == ("Stopped", "Turn the ignition off, then on, and restore stock.")

  def test_the_daemon_runs_the_recovery_and_offers_no_stop(self, tmp_path, monkeypatch, stock):
    d, _ = daemon(tmp_path, monkeypatch)
    st = d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(stock)
    st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True})
    st.set_journal({"direction": "flash", "phase": "written, application not confirmed"})
    d.identity = dict(NONE)
    calls = []
    monkeypatch.setattr(S, "recover_and_resume", lambda ctx: calls.append("restore") or {"target_f188": S.STOCK_F188})
    monkeypatch.setattr(S, "identify_known", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    d.handle({"cmd": "restore_stock"})
    wait(d)
    assert calls == ["restore"] and d.result["ok"] and d.status.snapshot()["from_boot"]

  def test_the_window_is_caught_after_the_image_is_built(self, monkeypatch, tmp_path):
    # recover_and_resume hands run_flash a window call; run_flash calls it only after everything is built and checked
    seen = {}
    monkeypatch.setattr(S, "run_flash", lambda ctx, direction, **kw: seen.update(kw, direction=direction) or {})
    S.recover_and_resume(ctx_for(tmp_path, NOCAN))
    assert seen["direction"] == "restore" and seen["resume"] and seen["recovered"] and callable(seen["window"])


class LateAnswers:
  """Answers to recovery frames still on their way, 3 ms apart, then nothing."""
  def __init__(self, n):
    self.t, self.q = 0.0, [(0.003 * (k + 1), (0x738, b"\x06\x50\x02\x00\x19\x01\xF4\x00")) for k in range(n)]

  def now(self):
    return self.t

  def recv(self, timeout_s):
    if self.q and self.q[0][0] <= self.t + timeout_s:
      self.t = max(self.t, self.q[0][0])
      return self.q.pop(0)[1]
    self.t += timeout_s
    return None


class TestDrain:
  def test_late_answers_are_read_before_the_first_request(self):
    tr = LateAnswers(4)
    assert S.drain(tr) == 4 and not tr.q and tr.t == pytest.approx(0.012 + 0.05)

  def test_never_more_than_half_a_second_of_the_session_timer(self):
    tr = LateAnswers(1000)
    assert S.drain(tr) < 1000 and tr.t <= 0.5 + 0.05


def test_the_kit_blocks_cover_0x10000():
  assert (0x10000, 0x20000) in S.KIT_BLOCKS and S.PART == {0x30000: 1, 0x40000: 2, 0x50000: 3, 0x10000: 4}


def test_the_shipped_v6_is_the_one_openpilot_drives():
  lines = [p for _, p in S.load_patches((S.PATCH_DIRS[0],))] + S.load_releases()
  v6 = [p for p in lines if (p.get("build") or 0) >= V6]
  assert all(p.get("rom") == "R" and p["build"] == V6 for p in v6)
  for sha in (S.V6_RESULT_SHA256, *S.V6_EARLIER_SHA256):
    ours = [p for p in v6 if p["result_sha256"] == sha]
    assert len(ours) == 2                 # the patch, and its line in the releases file: without that the page does not know the running unit
    # openpilot means the same image by that CAL_ID. 0x6222 is what it listed before it read LAW_SUSPECT (0x6B3 SPEED bit 21): an openpilot
    # that would drive this EPS without the driver's warning must not know its calibration
    assert {A.V6_IMAGE_SHA256[p["cal_id"]] for p in ours} == {sha} and 0x6222 not in A.CAL_IDS_V6
  assert len(v6) == 2 * len(A.CAL_IDS_V6)
  assert V6_END_FALL is not None, "curve missing: openpilot would tell a healthy fall after V6's own end as a fault"
  assert not V6_END_FALL_PROVISIONAL, "the curve is an earlier build's"
