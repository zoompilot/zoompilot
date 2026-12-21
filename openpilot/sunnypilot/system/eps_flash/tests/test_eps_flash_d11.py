"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash's D11 kit changes, without CAN: the lock record (locks.json) and its per-block scope, the explicit ROM choice,
the bytes a V6-to-V6 change may write, the owner's test switch, Repair's one retry of a changed refused block, and the
command helper. Each refusal has a case the kit before D11 let through. The flash against the real boot is rehearsed in
the emulator (zoompilot-research eps_angle/flash_device/rehearse_v6.py).
"""
import hashlib
import json
import os
import re

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, cmd, epsflashd, patch as P, release as R, session as S
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import APP_STOCK, BOOT, Recorder, daemon, wait
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import V6, TestRefusedErase, ctx_with, held, mix, \
  pick, store, unit_of, v6_patches, v6_stock

BLOCK = {"block": "0x10000", "kind": "nrc72", "ts": "t-lock"}


@pytest.fixture
def stock(monkeypatch):
  img = v6_stock()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  return img


@pytest.fixture
def released(monkeypatch):
  monkeypatch.setattr(R, "V6_RELEASED", True)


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


def locked(st, *entries):
  for e in entries:
    st.add_lock(e)
  return st


# ------------------------------------------------------------------ K1: the lock record

class TestLockRecord:
  @pytest.mark.parametrize("err,kind", [(S.U.NegativeResponse(0x31, 0x72), "nrc72"), (S.U.NegativeResponse(0x31, 0x22), "nrc"),
                                        (S.U.FlashError("FF00 erase: got 71 01 FF 00 20, want 71 01 FF 00 10.."), "driver")])
  def test_each_refusal_kind_writes_an_entry(self, tmp_path, err, kind):
    _, j, ctx = TestRefusedErase().run(tmp_path, err)
    assert j["refusal_kind"] == kind
    locks = ctx.store.locks()
    assert [(e["block"], e["kind"], e["direction"]) for e in locks] == [("0x10000", kind, "flash")]
    assert locks[0]["ts"] == j["refusal_ts"]

  def test_a_first_refusal_is_recorded_too_and_locks_the_unit(self, tmp_path):
    _, j, ctx = TestRefusedErase().run(tmp_path, S.U.NegativeResponse(0x31, 0x72), ff00=0x50000, erased=())
    assert j["lock_refusal"] == "first" and [e["block"] for e in ctx.store.locks()] == ["0x50000"]
    assert S.lock_scope(ctx.store) == "unit"

  def test_a_timeout_writes_nothing(self, tmp_path):
    _, _, ctx = TestRefusedErase().run(tmp_path, S.U.Timeout("no response to 31 01 FF 00"))
    assert ctx.store.locks() == [] and not os.path.exists(ctx.store.locks_path)

  def test_the_record_survives_later_journals(self, tmp_path):
    _, _, ctx = TestRefusedErase().run(tmp_path, S.U.NegativeResponse(0x31, 0x72))
    ctx.store.set_journal({"direction": "flash", "phase": "done", "ts": "later"})
    assert [e["block"] for e in ctx.store.locks()] == ["0x10000"] and S.lock_scope(ctx.store) == "0x10000"

  def test_migration_from_an_old_locked_journal(self, tmp_path, stock):
    st = store(tmp_path, stock, [5, 5])
    # a Repair's journal from the kit before D11: no locks.json, no refusal kind
    st.set_journal({"direction": "repair_old", "phase": "done", "locked": True, "lock_refusal": "later",
                    "refused_block": "0x10000", "ts": "r1"})
    assert [(e["block"], e["kind"]) for e in st.locks()] == [("0x10000", "unknown")]
    assert len(st.locks()) == 1 and S.lock_scope(st) == "unit"          # once, and unknown is a whole-unit lock
    with open(st.locks_path) as f:
      assert json.load(f)[0]["migrated"] is True

  def test_a_repair_journal_after_d11_is_not_migrated_again(self, tmp_path, stock):
    st = store(tmp_path, stock, [5, 5])
    st.add_lock({"block": "0x10000", "kind": "nrc72", "ts": "t0"})
    st.set_journal({"direction": "repair_old", "phase": "done", "locked": True, "lock_refusal": "later",
                    "refused_block": "0x10000", "refusal_ts": "t0", "ts": "r1"})
    assert len(st.locks()) == 1 and S.lock_scope(st) == "0x10000"

  def test_an_unreadable_record_locks_the_unit(self, tmp_path, stock):
    st = store(tmp_path, stock, [5, 5])
    with open(st.locks_path, "w") as f:
      f.write("{not json")
    assert S.lock_scope(st) == "unit"

  def test_the_status_publishes_the_locked_blocks(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    assert d.snapshot()["locked_blocks"] == []
    d.store().add_lock(dict(BLOCK))
    d.store().add_lock({"block": None, "kind": "nrc72", "ts": "x"})
    assert d.snapshot()["locked_blocks"] == ["0x10000", "unit"]


# ------------------------------------------------------------------ K2: per-block scope

class TestLockScope:
  def test_k_unit_with_0x10000_locked_keeps_restore_v5_and_k_never_r(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    k0 = pick(pl, "K", 0)[1]
    st = locked(store(tmp_path, stock, [5, 5]), BLOCK)
    # the journal is a later, successful flash: the kit before D11 read only the journal and offered everything
    st.set_journal({"direction": "flash", "phase": "done", "ts": "later"})
    o = S.offers(held(k0), st, pl, hardware=False)
    assert o["restore"]
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert not o["flash"] and o["why"]["flash"] == S.LOCKED_BLOCK1        # the default on set 5 is R-S0
    assert S.lock_blocks_image(st, stock, P.apply(pick(pl, "K", 0)[1], stock)) is None
    assert S.lock_blocks_image(st, stock, P.apply(pl[0][1], stock)) is None          # V5.x
    assert S.lock_blocks_image(st, stock, P.apply(pick(pl, "R", 0)[1], stock)) == S.LOCKED_BLOCK1

  def test_unreleased_the_page_still_offers_v5_from_stock(self, tmp_path, stock, no_v6_test):
    pl = v6_patches(stock)
    st = locked(store(tmp_path, stock, [5, 5]), BLOCK)
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and o["patch"]["name"] == "V5.2"

  def test_r_unit_with_0x10000_locked_moves_stage_never_restores(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    r0 = pick(pl, "R", 0)[1]
    st = locked(store(tmp_path, stock, [5, 5]), BLOCK)
    st.set_journal({"direction": "repair_old", "phase": "done", "lock_refusal": "later", "locked": True,
                    "refused_block": "0x10000", "refusal_ts": "t-lock", "ts": "r"})
    o = S.offers(held(r0), st, pl, hardware=False)
    assert not o["restore"] and o["why"]["restore"] == S.LOCKED_BLOCK1
    assert o["stages"] == [1, 2]

  def test_a_0x30000_lock_stays_whole_unit(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    k0, r0 = pick(pl, "K", 0)[1], pick(pl, "R", 0)[1]
    st = locked(store(tmp_path, stock, [5, 5]), {"block": "0x30000", "kind": "nrc72", "ts": "t"})
    st.set_journal({"direction": "flash", "phase": "done", "ts": "later"})
    o = S.offers(held(k0), st, pl, hardware=False)
    assert not o["restore"] and o["why"]["restore"] == "a block refused its erase: stock cannot be written"
    assert S.offers(APP_STOCK, st, pl, hardware=False)["why"]["flash"] == "a block refused its erase: no install"
    o = S.offers(held(pl[0][1]), st, pl, hardware=False)
    assert not o["update"] and o["why"]["update"] == "a block refused its erase: no update"
    assert S.offers(held(r0), st, pl, hardware=False)["stages"] == []
    assert S.lock_blocks_image(st, stock, stock) == S.LOCKED_UNIT

  @pytest.mark.parametrize("entry", [{"block": None, "kind": "nrc72"}, {"block": "0x10000", "kind": "unknown"}])
  def test_no_block_or_an_unknown_kind_is_whole_unit(self, tmp_path, stock, entry):
    st = locked(store(tmp_path, stock, [5, 5]), entry)
    assert S.lock_scope(st) == "unit"

  def run_flash(self, tmp_path, stock, pl, st, direction="flash", **kw):
    r = Recorder()
    ctx = ctx_with(tmp_path, st, pl)
    ctx.tr = r
    with pytest.raises(S.Abort) as e:
      S.run_flash(ctx, direction, **kw)
    return e.value, r, st

  def test_run_flash_refuses_an_r_install_with_zero_frames(self, tmp_path, stock, v6_test):
    pl = v6_patches(stock)
    st = locked(store(tmp_path, stock, [5, 5]), BLOCK)
    st.set_journal({"direction": "flash", "phase": "done", "ts": "later"})
    e, r, st = self.run_flash(tmp_path, stock, pl, st, rom="R")
    assert S.LOCKED_BLOCK1 in str(e) and "nothing sent" in str(e) and r.sent == []
    assert st.journal() == {"direction": "flash", "phase": "done", "ts": "later"}

  def test_run_flash_lets_a_k_install_past_the_lock(self, tmp_path, stock, v6_test):
    pl = v6_patches(stock)
    st = locked(store(tmp_path, stock, [5, 5]), BLOCK)
    e, r, _ = self.run_flash(tmp_path, stock, pl, st, rom="K")
    assert "refused its erase" not in str(e) and r.sent != []      # it went on to read the EPS (no answer here)

  def test_run_flash_refuses_everything_on_a_whole_unit_lock(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = locked(store(tmp_path, stock, [5, 5]), {"block": "0x30000", "kind": "nrc", "ts": "t"})
    for direction in ("flash", "restore", "update"):
      e, r, _ = self.run_flash(tmp_path, stock, pl, st, direction)
      assert str(e) == "a block refused its erase: nothing sent" and r.sent == []


# ------------------------------------------------------------------ K3: explicit ROM choice

class TestRomChoice:
  def pick(self, pl, st, held_p=None, stage=None, rom=None):
    return S.usable_patch(pl, S.STOCK_SHA256, False, st, held_p["result_sha256"] if held_p else None, stage, rom)

  def test_set_5_with_rom_k_gets_k_s0_from_stock_and_from_v5(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    assert self.pick(pl, st, rom="K")[0][1]["name"] == "V6 K-S0"
    assert self.pick(pl, st, pl[0][1], rom="K")[0][1]["name"] == "V6 K-S0"
    assert self.pick(pl, st)[0][1]["name"] == "V6 R-S0"            # the default is unchanged

  def test_set_2_with_rom_r_is_refused(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    assert self.pick(pl, store(tmp_path, stock, [2, 2]), rom="R") == (None, "the set is not qualified: K-S0 only")
    assert self.pick(pl, store(tmp_path / "b", stock, [5, 5]), stage=1, rom="R") == (None, "S0 first")

  def test_k_unit_with_rom_r_on_set_5_gets_r_s0(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    k0 = pick(pl, "K", 0)[1]
    st = store(tmp_path, stock, [5, 5])
    cand, _ = self.pick(pl, st, k0, rom="R")
    assert cand[1]["name"] == "V6 R-S0"
    src, tgt, _ = S.plan_images(ctx_with(tmp_path, st, pl), "update", k0["result_sha256"], rom="R")
    assert (src, tgt) == (P.apply(k0, stock), P.apply(cand[1], stock))
    assert self.pick(pl, st, k0) == (None, "K-S0 is the only V6 image for this unit")      # no rom: as before
    assert self.pick(pl, st, k0, stage=1, rom="R") == (None, "K-S0 is the only V6 image for this unit")

  def test_k_unit_with_rom_r_on_an_unqualified_set_is_refused(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    k0 = pick(pl, "K", 0)[1]
    assert self.pick(pl, store(tmp_path, stock, [2, 2]), k0, rom="R") == (None, "K-S0 is the only V6 image for this unit")

  def test_r_unit_with_rom_k_is_refused(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    r0 = pick(pl, "R", 0)[1]
    assert self.pick(pl, store(tmp_path, stock, [5, 5]), r0, rom="K") == (None, "R to K: Restore stock, then install")
    assert self.pick(pl, store(tmp_path / "b", stock, [5, 5]), r0, stage=1, rom="R")[0][1]["name"] == "V6 R-S1"

  def test_the_daemon_passes_rom_and_stage_for_flash_and_update_only(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    got = []
    steps = {"update": "update", "install": "flash", "restore_stock": "restore"}
    monkeypatch.setattr(S, "run_flash", lambda ctx, step, **kw: got.append((step, kw)) or {"target_f188": "x"})
    monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: steps[action])
    monkeypatch.setattr(S, "identify_known", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    for c in ({"cmd": "update", "rom": "R"}, {"cmd": "update", "rom": "X"}, {"cmd": "update", "rom": "K", "stage": 0},
              {"cmd": "install", "rom": "K"}, {"cmd": "restore_stock", "rom": "R"}):
      d.handle(c)
      wait(d)
    assert got == [("update", {"rom": "R"}), ("update", {}), ("update", {"stage": 0, "rom": "K"}), ("flash", {"rom": "K"}),
                   ("restore", {})]


# ------------------------------------------------------------------ K4: what a V6-to-V6 change may write

def _variant(stock, p, at):
  b = bytearray(P.apply(p, stock))
  b[at] ^= 1
  return checksums.fix(bytes(b))


class TestV6Ranges:
  def test_the_synthetic_pairs_pass(self, tmp_path, stock, released):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    ctx = ctx_with(tmp_path, st, pl)
    k0, r0 = pick(pl, "K", 0)[1], pick(pl, "R", 0)[1]
    for frm, kw in ((r0, {"stage": 1}), (r0, {"stage": 2}), (k0, {"rom": "R"})):
      S.plan_images(ctx, "update", frm["result_sha256"], **kw)

  @pytest.mark.parametrize("at", [0x5A000, 0x57B40, 0x4F00B, 0x5BF0C])
  def test_a_stage_change_outside_v6_b9s_ranges_is_refused(self, tmp_path, stock, released, at):
    # the kit before D11 compared only below 0x40000: these, all in the cal blocks, went through
    pl = v6_patches(stock)
    r0, r1 = pick(pl, "R", 0)[1], pick(pl, "R", 1)[1]
    bad = [c for c in pl if c[1] is not r1] + [("r1bad.json", P.make(stock, _variant(stock, r1, at), "V6 R-S1", build=V6,
                                                                     cal_id=0x6111, rom="R", stage=1))]
    with pytest.raises(S.Abort, match=f"outside its allowed bytes \\(0x{at:05X}\\)"):
      S.plan_images(ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), bad), "update", r0["result_sha256"], stage=1)

  @pytest.mark.parametrize("at", [0x4F000, 0x5666A, 0x1D140, 0x30020])
  def test_a_k_to_r_change_outside_its_ranges_is_refused(self, tmp_path, stock, released, at):
    pl = v6_patches(stock)
    k0, r0 = pick(pl, "K", 0)[1], pick(pl, "R", 0)[1]
    img = _variant(stock, r0, at)
    if at < 0x20000:
      # block 0x10000 beyond the tables: the patch format refuses it already (P.check); the range check is the second net
      assert S.v6_change_outside(k0, r0, P.apply(k0, stock), img) is not None
      return
    bad = [c for c in pl if c[1] is not r0] + [("r0bad.json", P.make(stock, img, "V6 R-S0", build=V6, cal_id=0x6001,
                                                                     rom="R", stage=0))]
    with pytest.raises(S.Abort, match="outside its allowed bytes"):
      S.plan_images(ctx_with(tmp_path, store(tmp_path, stock, [5, 5]), bad), "update", k0["result_sha256"], rom="R")

  def test_r_to_k_is_never_an_update(self, stock):
    assert S.v6_change_outside({"rom": "R"}, {"rom": "K"}, stock, stock) == "a V6 change R -> K is not an update"

  def test_the_ranges(self):
    assert S.V6_STAGE_RANGES == ((0x4F00C, 0x50000), (0x57B00, 0x57B40), (0x5BF00, 0x5BF0C), (0x5FF80, 0x5FF82))
    assert S.K_TO_R_RANGES == ((0x1D12C, 0x1D13E), (0x1FFE4, 0x1FFE8), (0x5666C, 0x5667E), *S.V6_STAGE_RANGES)
    assert S.K_TO_R_RANGES[:2] == P.BLOCK1_MAY_CHANGE


REPORT = os.environ.get("EPS_V6_IMAGES_JSON")
IMAGES = os.environ.get("EPS_V6_IMAGES")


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
  stage-change windows are V6_STAGE_RANGES, and every pair it reports lies inside the kit's list for that pair."""
  def report(self):
    with open(REPORT) as f:
      return json.load(f)

  def test_the_builders_cal_windows_are_v6_stage_ranges(self):
    rules = {v["rule"] for v in self.report()["pairs"].values() if v["rule"] != "information"}
    assert rules
    for rule in rules:
      got = {(int(a, 16), int(b, 16) + 1) for a, b in re.findall(r"0x([0-9A-Fa-f]+)-0x([0-9A-Fa-f]+)", rule)}
      assert got == set(S.V6_STAGE_RANGES), rule

  @pytest.mark.parametrize("pair,allowed", [("R-S0 vs R-S1", "stage"), ("R-S0 vs R-S2", "stage"), ("R-S1 vs R-S2", "stage"),
                                            ("K-S0 vs R-S0", "k_to_r")])
  def test_every_reported_difference_is_allowed(self, pair, allowed):
    spans = S.V6_STAGE_RANGES if allowed == "stage" else S.K_TO_R_RANGES
    for lo, hi, _ in self.report()["pairs"][pair]["ranges"]:
      assert any(a <= int(lo, 16) and int(hi, 16) < b for a, b in spans), (pair, lo, hi)

  @pytest.mark.skipif(not (IMAGES and os.path.isdir(IMAGES)), reason="EPS_V6_IMAGES (the four built images) not set")
  @pytest.mark.parametrize("x,y", [("R-S0", "R-S1"), ("R-S0", "R-S2"), ("R-S1", "R-S2"), ("K-S0", "R-S0")])
  def test_the_real_images_match_the_report_and_pass(self, x, y):
    img = {}
    for n in (x, y):
      with open(os.path.join(IMAGES, f"{n}.bin"), "rb") as f:
        img[n] = f.read()
    rep = self.report()
    shas = {n: rep["images"][n].get("image_sha256") or rep["images"][n].get("sha256") for n in (x, y)}
    if all(shas.values()):
      assert shas == {n: hashlib.sha256(img[n]).hexdigest() for n in (x, y)}
    got = [(lo, hi) for lo, hi in _ranges(img[x], img[y])]
    assert got == [(int(lo, 16), int(hi, 16)) for lo, hi, _ in rep["pairs"][f"{x} vs {y}"]["ranges"]]
    assert S.v6_change_outside({"rom": x[0]}, {"rom": y[0]}, img[x], img[y]) is None
    if x[0] == "R":
      assert S.v6_change_outside({"rom": "R"}, {"rom": "R"}, img[y], img[x]) is None      # a step back too


# ------------------------------------------------------------------ K5: the owner's test switch

class TestTestSwitch:
  def test_without_the_file_explicit_commands_get_no_v6(self, tmp_path, stock, no_v6_test):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    assert not R.offered(V6, True) and not R.offered(V6)
    for kw in ({"rom": "K"}, {"stage": 0}, {"rom": "R"}):
      cand, why = S.usable_patch(pl, S.STOCK_SHA256, False, st, **kw)
      assert cand is None and why.startswith("V6 is not offered here"), kw
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st)[0][1]["name"] == "V5.2"

  def test_with_the_file_explicit_commands_take_v6_and_the_page_is_unchanged(self, tmp_path, stock, v6_test):
    pl = v6_patches(stock)
    st = store(tmp_path, stock, [5, 5])
    assert R.offered(V6, True) and not R.offered(V6) and R.V6_RELEASED is False
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st, rom="K")[0][1]["name"] == "V6 K-S0"
    r0 = pick(pl, "R", 0)[1]
    assert S.usable_patch(pl, S.STOCK_SHA256, False, st, r0["result_sha256"], 1)[0][1]["name"] == "V6 R-S1"
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and o["patch"]["name"] == "V5.2"
    o = S.offers(held(r0), st, pl, hardware=False)
    assert o["restore"] and o["stages"] == [] and not o["update"]        # recognised and restorable, nothing offered
    o = S.offers(held(pl[0][1]), st, pl, hardware=False)
    assert not o["update"] and o["why"]["update"] == "already the newest release"

  def test_the_switch_path(self):
    assert R.V6_TEST_FILE == "/data/eps_flash/v6_test"


# ------------------------------------------------------------------ K6: Repair's one retry

class TestRepairRetry:
  def setup(self, stock, kind, junk=True, j_extra=None):
    pl = v6_patches(stock)
    r0 = P.apply(pick(pl, "R", 0)[1], stock)
    j0 = {"direction": "flash", "source_sha256": P.sha256(stock), "target_sha256": P.sha256(r0),
          "erased_blocks": ["0x50000"], "refused_block": "0x10000", "refusal_kind": kind, **(j_extra or {})}
    eb08 = bytearray(stock)
    if junk:
      eb08[0x10000:0x20000] = bytes(range(256)) * 256      # the refused erase left block 0x10000 half done
    unit = mix({0x10000: bytes(eb08), 0x30000: stock, 0x40000: stock, 0x50000: None})
    cands = S.repair_candidates(pl, {"ts": "t0", "code_sha256": P.sha256(stock)}, stock, j0)
    return pl, j0, unit, cands

  @pytest.mark.parametrize("kind", ["nrc", "driver"])
  def test_a_changed_refused_block_is_retried_once(self, stock, kind):
    _, j0, unit, cands = self.setup(stock, kind)
    assert S.repair_pick(cands, unit_of(unit), S.repair_erasable(j0)) is None        # the kit before D11: fatal here
    a = S.repair_retry(None, j0, cands, unit_of(unit))
    assert a == 0x10000
    _, img, changed = S.repair_pick(cands, unit_of(unit), S.repair_erasable(j0) | {a})
    assert img == stock and [x for x, _ in changed] == [0x10000, 0x50000]

  def test_nrc72_is_never_retried(self, stock):
    _, j0, unit, cands = self.setup(stock, "nrc72")
    assert S.repair_retry(None, j0, cands, unit_of(unit)) is None
    _, j0, unit, cands = self.setup(stock, "nrc72", junk=False)      # the lock bit left EB08 alone: no retry needed
    assert S.repair_pick(cands, unit_of(unit), S.repair_erasable(j0))[1] == stock

  def test_once_per_refusal(self, stock):
    _, j0, unit, cands = self.setup(stock, "driver", j_extra={"refused_retry": True})
    assert S.repair_retry(None, j0, cands, unit_of(unit)) is None

  def test_an_unchanged_refused_block_is_not_retried(self, stock):
    _, j0, unit, cands = self.setup(stock, "nrc", junk=False)
    assert S.repair_retry(None, j0, cands, unit_of(unit)) is None

  def test_the_kind_comes_from_the_record_for_a_journal_without_it(self, tmp_path, stock):
    _, j0, unit, cands = self.setup(stock, None, j_extra={"refusal_ts": "t9"})
    st = locked(store(tmp_path, stock, [5, 5]), {"block": "0x10000", "kind": "driver", "ts": "t9"})
    assert S.repair_retry(st, j0, cands, unit_of(unit)) == 0x10000

  def repair(self, tmp_path, monkeypatch, stock, j0, unit):
    st = store(tmp_path, stock, [5, 5])
    st.set_journal(j0)
    ctx = ctx_with(tmp_path, st, v6_patches(stock))
    ran = []
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(BOOT))
    monkeypatch.setattr(S, "crc_entries", lambda ctx, img: unit)
    monkeypatch.setattr(S, "compare_crcs", lambda u, img: unit_of(u)(img))
    monkeypatch.setattr(S.V, "build_app_vbf", lambda src, tgt, blocks=None: b"")
    monkeypatch.setattr(S, "drivers", lambda: (b"", b""))
    monkeypatch.setattr(S, "_run_flasher", lambda ctx, f, j, fn, ev=None: ran.append(dict(j)))
    monkeypatch.setattr(S, "_finish", lambda ctx, f, j, tgt, pn: j)
    monkeypatch.setattr(S.U, "EpsFlasher", lambda *a, **kw: None)
    monkeypatch.setattr(S.V, "part_number", lambda img: "PN")
    return S.repair_changed(ctx), ran, st

  def test_repair_journals_the_retry_and_keeps_the_block_out_of_erasable(self, tmp_path, monkeypatch, stock):
    _, j0, unit, _ = self.setup(stock, "driver", j_extra={"refusal_ts": "t1", "lock_refusal": "later", "ts": "t1"})
    j, ran, _ = self.repair(tmp_path, monkeypatch, stock, j0, unit)
    assert j["refused_retry"] is True and j["repair"] == ["0x10000", "0x50000"] and "0x10000" not in j["erasable"]
    assert j["refusal_ts"] == "t1" and len(ran) == 1

  def test_a_second_time_is_fatal_as_before(self, tmp_path, monkeypatch, stock):
    _, j0, unit, _ = self.setup(stock, "driver", j_extra={"refused_retry": True, "lock_refusal": "later", "ts": "t2"})
    with pytest.raises(S.Abort, match="no image can be completed") as e:
      self.repair(tmp_path, monkeypatch, stock, j0, unit)
    assert e.value.fatal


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


class TestCmd:
  def run(self, argv, statuses):
    p, c, lines = Params(statuses), Clock(), []
    rc = cmd.main(argv, params=p, now=c, sleep=c.sleep, out=lines.append, cmd_id=7, wall=lambda: 1000.0)
    return rc, p.put_.get(epsflashd.COMMAND), lines

  @pytest.mark.parametrize("status,why", [(None, "no status"), ({"t": 90.0, "busy": False}, "s old"),
                                          ({"t": 99.5, "busy": True}, "is running")])
  def test_refused_unless_fresh_and_idle(self, status, why):
    rc, sent, lines = self.run(["update", "--rom", "K"], [status])
    assert rc == 2 and sent is None and why in lines[0]

  def test_sends_the_command_and_follows_it_to_the_end(self):
    idle = {"t": 99.5, "busy": False, "lines": ["old line"], "state": "done", "result": {"ok": True, "msg": "old"}}
    running = {"t": 100.5, "busy": True, "lines": ["old line", "a"], "state": "running", "action": "update"}
    done = {"t": 101.0, "busy": False, "lines": ["a", "b"], "state": "done", "action": "update",
            "result": {"ok": True, "msg": "update done: X"}}
    rc, sent, lines = self.run(["update", "--rom", "R", "--stage", "0"], [idle, running, done])
    assert rc == 0 and sent == {"cmd": "update", "id": 7, "rom": "R", "stage": 0}
    assert lines == ["sent update rom R stage 0", "a", "b", "OK: update done: X"]

  def test_a_failure_exits_1(self):
    idle = {"t": 99.5, "busy": False}
    failed = {"t": 100.5, "busy": False, "state": "failed", "action": "install", "op_started": 1000.2,
              "result": {"ok": False, "msg": "V6 is not offered here"}}
    rc, sent, lines = self.run(["install", "--rom", "K"], [idle, failed])
    assert rc == 1 and sent == {"cmd": "install", "id": 7, "rom": "K"} and lines[-1] == "FAILED: V6 is not offered here"

  def test_not_taken(self):
    idle = {"t": 99.5, "busy": False, "state": "done", "action": "update", "op_started": 900.0}
    rc, _, lines = self.run(["update"], [idle])
    assert rc == 1 and "did not take" in lines[-1]

  def test_bad_arguments(self):
    with pytest.raises(SystemExit):
      cmd.parse(["update", "--rom", "X"])
    with pytest.raises(SystemExit):
      cmd.parse(["update", "--stage", "3"])
    assert cmd.parse(["restore_stock"]).rom is None


def test_the_release_switch_stays_off():
  assert R.V6_RELEASED is False and R.offered(V6) is False
