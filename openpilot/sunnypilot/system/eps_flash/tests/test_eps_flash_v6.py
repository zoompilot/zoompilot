"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash for V6, without CAN or firmware: block 0x10000 in the kit (Repair, part texts, block order, restore source,
refused erase), the pre-flash guard on block 0x10000 images (block1.py), the image choice by calibration set and stage,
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
from openpilot.sunnypilot.system.eps_flash import block1 as B1, checksums, epsflashd, patch as P, release as R, \
  session as S, uds_flash as U, vbf as V, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import APP_M1, APP_STOCK, BOOT, FakeCcp, assist_ram, \
  ctx_for, daemon, names, wait

SIZE = P.SIZE
STOCK_TABLE = (1724, 1724, 1552, 1379, 862, 862, 862, 862, 862)     # 0x5666C = 0x1D12C on the stock image
AXIS = (20, 40, 60, 80, 100, 120, 160, 200, 240)
RAISED = (2208, 2208, 1900, 1720, 1360, 1300, 1095, 862, 862)       # D09's ROM R table (D02's V6-B1 table superseded)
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


def v6_image(stock: bytes, rom="R", stage=0, table=RAISED) -> bytes:
  """A V6 image: F188 '+', a dummy cave in 0x40000, a dummy cal6 per stage at 0x57B00; R: both tables raised. Sealed."""
  b = bytearray(stock)
  b[0x37ED7] = ord("+")
  b[0x4BB00:0x4BB10] = b"V6 cave, dummy.."
  b[0x57B00:0x57B10] = b"C60C" + bytes([stage, rom == "R"]) + bytes(10)
  if rom == "R":
    for span in (B1.APP_TABLE, B1.MON_TABLE):
      _put(b, span, table)
  return checksums.fix(bytes(b))


def v5_image(stock: bytes) -> bytes:
  b = bytearray(stock)
  b[0x37ED7] = ord("+")
  b[0x30010:0x30013] = b"\x01\x02\x03"
  b[0x4BB00:0x4BB08] = b"V5 cave."
  return checksums.fix(bytes(b))


@pytest.fixture
def stock(monkeypatch):
  img = v6_stock()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  return img


@pytest.fixture
def released(monkeypatch):
  monkeypatch.setattr(R, "V6_RELEASED", True)


def v6_patches(stock):
  """V5.2-like build 0x14, then V6: K-S0, R-S0, R-S1, R-S2."""
  out = [("v52.json", P.make(stock, v5_image(stock), "V5.2", build=0x14, cal_id=0xFA90))]
  for rom, stage, cal in (("K", 0, 0x6000), ("R", 0, 0x6001), ("R", 1, 0x6111), ("R", 2, 0x6222)):
    out.append((f"v6_{rom}{stage}.json", P.make(stock, v6_image(stock, rom, stage), f"V6 {rom}-S{stage}", build=V6,
                                               cal_id=cal, rom=rom, stage=stage)))
  return out


def pick(patches, rom, stage):
  return next(c for c in patches if c[1].get("rom") == rom and c[1].get("stage") == stage)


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
    assert B1.problems(v6_image(stock, "R"), stock) == []
    assert B1.problems(v6_image(stock, "K"), stock) == []
    assert B1.problems(v5_image(stock), stock) == []
    assert B1.touches(v6_image(stock, "R"), stock) and not B1.touches(v6_image(stock, "K"), stock)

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
    ("a knot below stock", lambda b: [_put(b, s, RAISED[:4] + (861,) * 5) for s in (B1.APP_TABLE, B1.MON_TABLE)], True,
     "outside"),
    ("a table that rises", lambda b: [_put(b, s, RAISED[:5] + (2000,) + RAISED[6:]) for s in (B1.APP_TABLE, B1.MON_TABLE)],
     True, "rises"),
    ("an axis moved", lambda b: [_put(b, s, (10,) + AXIS[1:]) for s in (B1.APP_AXIS, B1.MON_AXIS)], True, "axis"),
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

  def test_the_kit_refuses_before_any_frame(self, tmp_path, stock, released):
    bad = bytearray(v6_image(stock))
    _put(bad, B1.MON_TABLE, STOCK_TABLE)
    bad = checksums.fix(bytes(bad))
    pl = [("bad.json", P.make(stock, bad, "TEST-ONLY bad", build=V6, cal_id=0x6001, rom="R", stage=0))]
    from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import Recorder
    r = Recorder()
    ctx = ctx_for(tmp_path, r, pl)
    ctx.store = store(tmp_path, stock, [5, 5])
    with pytest.raises(S.Abort, match=r"failed its checks, nothing erased: .*not byte-equal"):
      S.run_flash(ctx, "flash")
    assert r.sent == [] and ctx.store.journal() is None


# ------------------------------------------------------------------ patch format

class TestPatchV6:
  def test_rom_and_stage_round_trip_and_reach_the_release_line(self, stock):
    p = P.make(stock, v6_image(stock), "V6 R-S0", for_car=True, build=V6, cal_id=0x6001, rom="R", stage=0)
    P.check(p)
    assert (p["rom"], p["stage"]) == ("R", 0) and P.release_entry(p)["rom"] == "R"
    old = P.make(stock, v5_image(stock), "V5.2", for_car=True, build=0x14, cal_id=1)
    assert "rom" not in P.release_entry(old) and "stage" not in P.release_entry(old)

  def test_a_k_image_never_writes_block_0x10000(self, stock):
    with pytest.raises(P.PatchError, match="stock-ROM"):
      P.check(P.make(stock, v6_image(stock, "R"), "x", rom="K", stage=0))

  def test_an_r_image_changes_only_the_monitor_table_and_crc_b_in_block_0x10000(self, stock):
    b = bytearray(v6_image(stock))
    b[0x1D200] ^= 1
    with pytest.raises(P.PatchError, match="outside the monitor table"):
      P.check(P.make(stock, checksums.fix(bytes(b)), "x", rom="R", stage=0))

  @pytest.mark.parametrize("k,v", [("rom", "X"), ("stage", 3), ("stage", "0")])
  def test_bad_fields(self, stock, k, v):
    p = P.make(stock, v6_image(stock), "x", rom="R", stage=0)
    p[k] = v
    with pytest.raises(P.PatchError):
      P.check(p)


# ------------------------------------------------------------------ the calibration set and the image choice

class TestQualifiedSet:
  @pytest.mark.parametrize("reads,want", [
    ([[5, 5]], 5), ([[8, 8]], 8), ([[2, 2]], None), ([[5, 8]], None), ([5], None), ([5, 5], 5), ([8, 5], None),
    ([[5, 5], [None, None]], None), ([None], None), ([[5, None]], None), ([[5, 5], [5, 5]], 5)])
  def test_two_reads_of_a_raised_set(self, tmp_path, stock, reads, want):
    s, why = S.qualified_set(store(tmp_path, stock, *reads))
    assert s == want and (why == "" if want else why)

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
    assert S.qualified_set(S.Store(str(tmp_path), "VIN1"))[0] is None


class TestChoice:
  def test_v6_off_leaves_the_v5_path_alone(self, tmp_path, stock):
    pl = v6_patches(stock)
    assert S.usable_patch(pl, S.STOCK_SHA256, False, store(tmp_path, stock, [5, 5]))[0][1]["name"] == "V5.2"

  @pytest.mark.parametrize("reads,want", [([[5, 5]], "V6 R-S0"), ([[8, 8]], "V6 R-S0"), ([[2, 2]], "V6 K-S0"),
                                          ([None], "V6 K-S0"), ([5], "V6 K-S0"), ([[5, 8]], "V6 K-S0")])
  def test_install_gets_r_s0_on_a_raised_set_else_k_s0(self, tmp_path, stock, released, reads, want):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, *reads)
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and o["patch"]["name"] == want

  def test_a_stage_is_never_skipped_at_install(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    cand, why = S.usable_patch(pl, S.STOCK_SHA256, False, store(tmp_path, stock, [5, 5]), None, 1)
    assert cand is None and why == "S0 first"

  def test_a_v5_unit_updates_to_its_s0(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    for reads, want in (([[5, 5]], "V6 R-S0"), ([[3, 3]], "V6 K-S0")):
      o = S.offers(held(pl[0][1]), store(tmp_path / str(want), stock, *reads), pl, hardware=False)
      assert o["update"] and o["update_to"] == V6 and o["patch"]["name"] == want

  def test_an_r_unit_moves_stage_only_when_asked(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    r0, r1, r2 = (pick(pl, "R", k)[1] for k in range(3))
    o = S.offers(held(r0), st, pl, hardware=False)
    assert not o["update"] and "stage change is asked for" in o["why"]["update"] and o["restore"]
    assert o["stages"] == [1, 2]
    assert S.offers(held(r2), st, pl, hardware=False)["stages"] == [0, 1]
    for frm, to, want in ((r0, 1, r1), (r1, 2, r2), (r2, 1, r1), (r1, 0, r0), (r2, 0, r0)):
      cand, why = S.usable_patch(pl, S.STOCK_SHA256, False, st, frm["result_sha256"], to)
      assert cand[1] is want and S._newer(pl, cand[1], frm["result_sha256"]), (frm["name"], to, why)

  def test_set_8_stops_at_s1(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [8, 8])
    r0 = pick(pl, "R", 0)[1]
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st, r0["result_sha256"], 1)[0][1]["name"] == "V6 R-S1"
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st, r0["result_sha256"], 2) == (None, "S2 is not offered for set 8")
    assert S.offers(held(r0), st, pl, hardware=False)["stages"] == [1]

  def test_a_k_unit_has_nothing_else(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    k0 = pick(pl, "K", 0)[1]
    for reads in ([[5, 5]], [[2, 2]]):
      o = S.offers(held(k0), store(tmp_path / str(reads), stock, *reads), pl, hardware=False)
      assert not o["update"] and o["why"]["update"] == "K-S0 is the only V6 image for this unit" and o["restore"]
      assert "stages" not in o

  def test_an_r_unit_whose_set_no_longer_qualifies_is_offered_restore_only(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    r0 = pick(pl, "R", 0)[1]
    o = S.offers(held(r0), store(tmp_path, stock, [5, 5], [2, 2]), pl, hardware=False)
    assert not o["update"] and "restore only" in o["why"]["update"] and o["restore"] and o["stages"] == []

  def test_two_images_for_one_stage_or_one_without_a_stage_are_refused(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    dup = [*pl, ("dup.json", {**pick(pl, "R", 0)[1], "result_sha256": "ab" * 32})]
    assert S.usable_patch(dup, S.STOCK_SHA256, False, st) == (None, "2 patches for V6 R-S0: keep one")
    bare = [*pl[:1], ("v6.json", {k: v for k, v in pick(pl, "R", 0)[1].items() if k != "stage"})]
    assert S.usable_patch(bare, S.STOCK_SHA256, False, st)[1] == "a V6 patch without its ROM variant and stage: keep it out"

  def test_a_stage_change_rewrites_only_the_cal_blocks(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    ctx = ctx_with(tmp_path, st, pl)
    r0, r1 = pick(pl, "R", 0)[1], pick(pl, "R", 1)[1]
    src, tgt, _ = S.plan_images(ctx, "update", r0["result_sha256"], stage=1)
    assert V.plan(src, tgt) == ([V.GUARD], [V.GUARD])
    # an image named S1 that also changes code below 0x40000 is not a stage change
    b = bytearray(P.apply(r1, stock))
    b[0x30020] ^= 1
    bad = [*[c for c in pl if c[1] is not r1], ("r1bad.json", P.make(stock, checksums.fix(bytes(b)), "V6 R-S1", build=V6,
                                                                     cal_id=0x6111, rom="R", stage=1))]
    with pytest.raises(S.Abort, match="outside its allowed bytes"):
      S.plan_images(ctx_with(tmp_path, st, bad), "update", r0["result_sha256"], stage=1)


# ------------------------------------------------------------------ block 0x10000 in the kit

class TestBlockOrder:
  def test_r_s0_erases_0x10000_second_and_writes_it_first(self, stock):
    erase, data = V.plan(stock, v6_image(stock, "R"))
    assert erase == [(0x50000, 0x60000), (0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000)]
    assert data == [(0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000)]
    assert V.plan(v6_image(stock, "R"), stock) == (erase, data)

  def test_k_s0_never_touches_0x10000(self, stock):
    for src, tgt in ((stock, v6_image(stock, "K")), (v6_image(stock, "K"), stock)):
      erase, data = V.plan(src, tgt)
      assert (0x10000, 0x20000) not in erase + data

  def test_every_block_v6_writes_is_a_kit_block(self, stock):
    for rom in "KR":
      assert set(V.plan(stock, v6_image(stock, rom))[1]) <= set(S.KIT_BLOCKS)


def plan_of(blocks):
  data = [(a, a + (0x10000 if a >= 0x10000 else 0x2000)) for a in sorted(blocks)]
  return SimpleNamespace(erase=[data[-1]] + data[:-1], data=data, vbf=SimpleNamespace(blocks=data))


class TestParts:
  def test_part_texts_follow_the_plan(self, tmp_path):
    ctx = ctx_for(tmp_path, NOCAN)
    ev = S._on_event(ctx, {}, "flash")
    ev.planned(plan_of([0x10000, 0x30000, 0x40000, 0x50000]))
    ev("erase", block=0x50000)
    ev("erased", block=0x50000)
    ev("erase", block=0x10000)
    assert ev.state["ff00"] == 0x10000
    ev("erased", block=0x10000)
    ev("download", block=0x10000, done=0, total=0x10000)
    ev("crc", block=0x10000, got=1, want=1)
    assert ctx.status.d["plain"] == ["Erasing part 4 of 4.", "Erasing part 1 of 4.", "Part 1 of 4 written and checked."]
    assert ev.state["ff00"] is None
    ev2 = S._on_event(ctx_for(tmp_path / "b", NOCAN), {}, "flash")
    ev2.planned(plan_of([0x40000, 0x50000]))
    assert (ev2.part(0x40000), ev2.part(0x50000), ev2.part(0x10000)) == ("part 1 of 2", "part 2 of 2", None)


class TestRefusedErase:
  def run(self, tmp_path, err, ff00=0x10000, erased=(0x50000,)):
    ctx = ctx_for(tmp_path, NOCAN)
    ctx.sleep = lambda s: None
    j = {"direction": "flash"}
    ev = S._on_event(ctx, j, "flash")
    ev.planned(plan_of([0x10000, 0x30000, 0x40000, 0x50000]))
    for a in erased:
      ev("erase", block=a)
      ev("erased", block=a)
    if ff00 is not None:
      ev("erase", block=ff00)
    f = SimpleNamespace(erased=True, erased_session=set(erased))

    def fn():
      raise err
    with pytest.raises(S.Abort) as e:
      S._run_flasher(ctx, f, j, fn, ev)
    return e.value, j, ctx

  @pytest.mark.parametrize("err", [U.NegativeResponse(0x31, 0x72), U.NegativeResponse(0x31, 0x22),
                                   U.FlashError("FF00 erase: got 71 01 FF 00 20, want 71 01 FF 00 10..")])
  def test_a_refusal_of_0x10000_is_later_and_names_the_way_back(self, tmp_path, err):
    e, j, ctx = self.run(tmp_path, err)
    assert e.fatal and j["lock_refusal"] == "later" and j["refused_block"] == "0x10000" and j["erased_blocks"] == ["0x50000"]
    assert "refused the erase of 0x10000" in str(e) and "never been erased" in str(e) and "Restore stock" in str(e)
    assert "The EPS refused to erase part 1 of 4." in ctx.status.d["plain"]
    st = {"state": "fatal", "action": "install", "journal": j}
    assert view.status(st) == ("Stopped", "Ignition off and on, then restore stock.")
    assert epsflashd.resolve("restore_stock", j, BOOT) == "repair" and epsflashd.resolve("finish", j, BOOT) is None

  def test_a_cut_during_the_erase_is_not_a_refusal(self, tmp_path):
    e, j, _ = self.run(tmp_path, U.Timeout("no response to 31 01 FF 00"))
    assert e.fatal and "lock_refusal" not in j and "Resume" in str(e)

  def test_the_first_erase_refused_is_still_release(self, tmp_path):
    e, j, _ = self.run(tmp_path, U.NegativeResponse(0x31, 0x72), ff00=0x50000, erased=())
    assert j["lock_refusal"] == "first" and "Release" in str(e)

  def test_a_negative_answer_to_another_routine_is_not_a_refusal(self, tmp_path):
    _, j, _ = self.run(tmp_path, U.NegativeResponse(0x31, 0x22), ff00=None)
    assert "lock_refusal" not in j


def unit_of(unit: bytes):
  """{entry: (unit CRC, img CRC)} as compare_crcs gives it, on plain bytes (no cipher)."""
  def f(img):
    return {e: (V.crc16(unit[e[0]:e[1]]), V.crc16(img[e[0]:e[1]])) for e in V.MEM_TABLE}
  return f


def mix(blocks: dict) -> bytes:
  """A unit's flash block by block: {table entry start: image, or None for erased}; the rest from the first image."""
  base = bytearray(next(v for v in blocks.values() if v is not None))
  for a, img in blocks.items():
    e = V.MEM_TABLE[V.table_index(a)]
    base[e[0]:e[1]] = img[e[0]:e[1]] if img is not None else b"\xFF" * (e[1] - e[0])
  return bytes(base)


class TestRepair:
  OWN = {"ts": "t0", "code_sha256": None}

  def cands(self, stock, pl, j0):
    own = {"ts": "t0", "code_sha256": P.sha256(stock)}
    return S.repair_candidates(pl, own, stock, j0)

  def test_install_refused_at_0x10000_completes_stock(self, stock):
    pl = v6_patches(stock)
    r0 = P.apply(pick(pl, "R", 0)[1], stock)
    unit = mix({0x10000: stock, 0x30000: stock, 0x50000: None})
    j0 = {"direction": "flash", "source_sha256": P.sha256(stock), "target_sha256": P.sha256(r0), "erased_blocks": ["0x50000"]}
    _, img, changed = S.repair_pick(self.cands(stock, pl, j0), unit_of(unit), S.repair_erasable(j0))
    assert img == stock and changed == [(0x50000, 0x60000)]

  def test_update_refused_at_0x10000_completes_the_old_release(self, stock):
    pl = v6_patches(stock)
    v5, r0 = P.apply(pl[0][1], stock), P.apply(pick(pl, "R", 0)[1], stock)
    unit = mix({0x10000: v5, 0x30000: v5, 0x40000: v5, 0x50000: None})
    j0 = {"direction": "update", "source_sha256": P.sha256(v5), "target_sha256": P.sha256(r0), "erased_blocks": ["0x50000"]}
    cands = self.cands(stock, pl, j0)
    assert [n.split(" ")[0] for n, _ in cands] == ["old", "own"]
    name, img, changed = S.repair_pick(cands, unit_of(unit), S.repair_erasable(j0))
    assert img == v5 and changed == [(0x50000, 0x60000)] and name.startswith("old release")

  @pytest.mark.parametrize("refused,erased,rewrite", [(0x10000, ["0x50000"], [0x50000]),
                                                     (0x30000, ["0x10000", "0x50000"], [0x10000, 0x50000]),
                                                     (0x40000, ["0x10000", "0x30000", "0x50000"], None)])
  def test_restore_refused_completes_the_release_being_restored_from(self, stock, refused, erased, rewrite):
    pl = v6_patches(stock)
    r0 = P.apply(pick(pl, "R", 0)[1], stock)
    blocks = {a: (None if f"0x{a:05X}" in erased else r0) for a in (0x10000, 0x30000, 0x40000, 0x50000)}
    unit = mix(blocks)
    j0 = {"direction": "restore", "source_sha256": P.sha256(r0), "target_sha256": P.sha256(stock), "erased_blocks": erased}
    cands = self.cands(stock, pl, j0)
    assert [n.split(" ")[0] for n, _ in cands] == ["own", "release"]
    got = S.repair_pick(cands, unit_of(unit), S.repair_erasable(j0))
    if rewrite is None:
      # 0x40000 holds R-S0's cal and refused: R-S0 still needs nothing there; stock needs it -> R-S0
      assert got[1] == r0 and [a for a, _ in got[2]] == [0x10000, 0x30000, 0x50000]
    else:
      assert got[1] == r0 and [a for a, _ in got[2]] == rewrite

  def test_nothing_reachable_is_none(self, stock):
    pl = v6_patches(stock)
    v5 = P.apply(pl[0][1], stock)
    unit = mix({0x10000: None, 0x30000: v5, 0x40000: v5, 0x50000: None})
    j0 = {"direction": "flash", "source_sha256": P.sha256(stock), "erased_blocks": ["0x50000"]}
    assert S.repair_pick(self.cands(stock, pl, j0), unit_of(unit), S.repair_erasable(j0)) is None

  def test_a_cut_repair_keeps_what_took_an_erase(self):
    j_cut = {"erased_blocks": ["0x50000"], "erasable": ["0x10000", "0x50000"]}
    assert S.repair_erasable(j_cut) == {0x10000, 0x50000}


# ------------------------------------------------------------------ restore source and resume

class TestRestoreSource:
  def test_the_source_is_the_image_the_unit_holds_not_a_guess(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    ctx = ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), pl)
    r0 = pick(pl, "R", 0)[1]
    src, tgt, _ = S.plan_images(ctx, "restore", r0["result_sha256"])
    assert src == P.apply(r0, stock) and tgt == stock
    assert (0x10000, 0x20000) in V.plan(src, tgt)[1]
    with pytest.raises(S.Abort, match="not known"):
      S.plan_images(ctx, "restore", None)
    with pytest.raises(S.Abort, match="no patch file on the device for the image the EPS holds"):
      S.plan_images(ctx, "restore", "cd" * 32)

  @pytest.mark.parametrize("jd,direction,want", [("flash", "flash", (None, "T")), ("flash", "restore", ("T", None)),
                                                ("update", "update", ("S", "T")), ("update", "restore", ("T", None)),
                                                ("restore", "restore", ("S", None)), ("repair_old", "restore", ("S", None))])
  def test_a_resume_follows_the_journal(self, jd, direction, want):
    assert S._resume_shas(direction, {"direction": jd, "source_sha256": "S", "target_sha256": "T"}) == want

  def test_resume_finishes_the_journal_target_even_after_the_choice_moved(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    ctx = ctx_with(tmp_path, st, pl)
    k0 = pick(pl, "K", 0)[1]
    _, tgt, _ = S.plan_images(ctx, "flash", None, None, k0["result_sha256"])
    assert tgt == P.apply(k0, stock)           # the set now says R-S0; the journal says K-S0 was being written
    with pytest.raises(S.Abort, match="no longer on the device"):
      S.plan_images(ctx, "flash", None, None, "ef" * 32)
    # an unfinished stage change (Resume, Release) rebuilds both of its images without the stage being asked again
    r0, r2 = pick(pl, "R", 0)[1], pick(pl, "R", 2)[1]
    src, tgt, _ = S.plan_images(ctx, "update", r0["result_sha256"], None, r2["result_sha256"])
    assert (src, tgt) == (P.apply(r0, stock), P.apply(r2, stock))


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
    assert o["recover"] is want and not any(o[k] for k in ("flash", "update", "restore", "resume", "release", "repair"))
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
    assert view.status(st) == ("Stopped", "Ignition off and on, then restore stock.")

  def test_the_daemon_runs_the_recovery_and_offers_no_stop(self, tmp_path, monkeypatch, stock):
    d, _ = daemon(tmp_path, monkeypatch)
    st = d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(stock)
    st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True})
    st.set_journal({"direction": "flash", "phase": "written, application not confirmed"})
    d.identity = dict(NONE)
    calls = []
    monkeypatch.setattr(S, "recover_and_resume", lambda ctx, direction: calls.append(direction) or
                        {"target_f188": S.STOCK_F188})
    monkeypatch.setattr(S, "identify_known", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    d.handle({"cmd": "restore_stock"})
    wait(d)
    assert calls == ["restore"] and d.result["ok"] and d.status.snapshot()["from_boot"]

  def test_the_window_is_caught_after_the_image_is_built(self, monkeypatch, tmp_path):
    # recover_and_resume hands run_flash a window call; run_flash calls it only after everything is built and checked
    seen = {}
    monkeypatch.setattr(S, "run_flash", lambda ctx, direction, **kw: seen.update(kw, direction=direction) or {})
    S.recover_and_resume(ctx_for(tmp_path, NOCAN), "restore")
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


class TestStageCommand:
  def test_a_stage_reaches_the_session_only_when_asked(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    got = []
    monkeypatch.setattr(S, "run_flash", lambda ctx, step, **kw: got.append(kw) or {"target_f188": "x"})
    monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "update")
    monkeypatch.setattr(S, "identify_known", lambda ctx, listen_s=0.0: dict(APP_M1))
    for cmd in ({"cmd": "update", "stage": 1}, {"cmd": "update"}, {"cmd": "update", "stage": True}):
      d.handle(cmd)
      wait(d)
    assert got == [{"stage": 1}, {}, {}]


def test_the_kit_blocks_cover_0x10000():
  assert (0x10000, 0x20000) in S.KIT_BLOCKS and not hasattr(S, "PART")
  assert R.V6_QUAL_SETS == (5, 8) and R.V6_RELEASED is False
