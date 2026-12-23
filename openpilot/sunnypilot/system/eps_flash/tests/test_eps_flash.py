"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash without CAN or firmware: the patch format, what the page offers, the gates, the TX allowlist,
the CCP reader's restart rules, the page's view model and epsflashd's command flow. The flash itself
against the real boot and driver is rehearsed in the emulator (zoompilot-research eps_angle/flash_device).
"""
import functools
import glob
import json
import os
import random
import shutil
import threading
import time
from types import SimpleNamespace

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import block1 as B1, v6_refusals as V6R
from openpilot.sunnypilot.system.eps_flash import canio, ccp, checksums, epsflashd, page, patch as P, release as R, session as S, uds_flash as U, vbf as V, view

SIZE = P.SIZE


def image(seed=1) -> bytes:
  return random.Random(seed).randbytes(SIZE)


def patched(stock: bytes, edits) -> bytes:
  b = bytearray(stock)
  for a, d in edits:
    b[a:a + len(d)] = d
  return bytes(b)


@pytest.fixture
def stock(monkeypatch):
  img = image()
  monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(img))
  return img


@pytest.fixture
def m1(stock):
  return patched(stock, [(0x30010, b"\x01\x02\x03"), (0x37ED7, b"+"), (0x37F17, b"+"), (0x5FF80, b"\xAA\xBB")])


def store_with_backup(tmp_path, code: bytes, ok=True) -> S.Store:
  st = S.Store(str(tmp_path), "VIN1")
  with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
    f.write(code)
  st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(code), "code_ok": ok})
  return st


# ------------------------------------------------------------------ patch

class TestPatch:
  def test_round_trip(self, stock, m1):
    p = P.make(stock, m1, "TEST-ONLY-x.bin")
    assert p["test_only"] and p["changed_bytes"] == 7
    assert P.apply(p, stock) == m1

  def test_for_car_needs_the_flag_and_a_name_without_test_only(self, stock, m1):
    assert P.make(stock, m1, "car.bin", for_car=True)["test_only"] is False
    assert P.make(stock, m1, "TEST-ONLY-car.bin", for_car=True)["test_only"] is True
    assert P.make(stock, m1, "car.bin")["test_only"] is True

  def test_wrong_dump_refused(self, stock, m1):
    p = P.make(stock, m1, "x")
    with pytest.raises(P.PatchError, match="not the stock image"):
      P.apply(p, patched(stock, [(0x20000, b"\x00")]))

  def test_wrong_result_sha_refused(self, stock, m1):
    p = P.make(stock, m1, "x")
    p["result_sha256"] = "0" * 64
    with pytest.raises(P.PatchError, match="result sha256"):
      P.apply(p, stock)

  @pytest.mark.parametrize("addr", [0x0, 0x7FFF, 0x8000, 0xBFFF])
  def test_boot_and_eeprom_emulation_area_never_patched(self, stock, addr):
    with pytest.raises(P.PatchError, match="outside the application area"):
      P.make(stock, patched(stock, [(addr, bytes([stock[addr] ^ 1]))]), "x")
    p = P.make(stock, patched(stock, [(0x30000, bytes([stock[0x30000] ^ 1]))]), "x")
    p["runs"].append([f"0x{addr:X}", "00"])
    with pytest.raises(P.PatchError, match="outside the application area"):
      P.check(p)

  def test_load_rejects_other_files(self, tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"format": "other"}))
    with pytest.raises(P.PatchError):
      P.load(str(f))


# ------------------------------------------------------------------ offers

APP_STOCK = {"where": "app", "f188": "KSD5-3210X-C-00", "modified": False}
APP_M1 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": True}
BOOT = {"where": "boot", "f188": "KJ01-3210X-A-00"}


class TestOffers:
  def test_no_backup_offers_backup_only(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, S.Store(str(tmp_path), "V"), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert (o["backup"], o["flash"], o["restore"], o["resume"]) == (True, False, False, False)
    assert "back up first" in o["why"]["flash"] and o["no_dump"]

  def test_stock_backup_offers_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["flash"] and not o["restore"] and o["patch"]["result_sha256"] == P.sha256(m1)

  def test_test_only_patch_never_offered_on_hardware(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "TEST-ONLY"))], hardware=True)
    assert not o["flash"]

  def test_dump_not_stock_never_offers_flash(self, tmp_path, stock, m1):
    other = patched(stock, [(0x20000, b"\x00\x00")])
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, other), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["flash"] and o["no_dump"] and "back up first" in o["why"]["flash"]

  def test_a_dump_counts_by_its_bytes_not_by_its_record(self, tmp_path, stock, m1):
    """What a dump is, is decided in one place: the file is the stock image byte for byte (its record may be wrong or gone),
    or it is not (its record may say stock)."""
    pl = [("p", P.make(stock, m1, "x"))]
    st = store_with_backup(tmp_path, stock, ok=False)
    assert S.offers(APP_STOCK, st, pl, hardware=False)["flash"]
    with open(os.path.join(st.dumps, "c1.bin"), "r+b") as f:
      f.write(b"\0")
    os.utime(os.path.join(st.dumps, "c1.bin"), (1, 1))
    assert st.restore_entry() is None and not S.offers(APP_STOCK, st, pl, hardware=False)["flash"]
    assert [S.dump_kind(x, pl) for x in (P.sha256(stock), P.sha256(m1), "ff" * 32, None)] == ["stock", "release", "other", "other"]

  def test_the_newest_stock_dump_that_reads_back_is_used(self, tmp_path, stock, m1):
    """The advice for another project's firmware, followed: a dump of it, then its own restore, then a dump of stock. And a
    first dump whose file is empty or gone. No dump is ever deleted."""
    st = store_with_backup(tmp_path, patched(m1, [(0x4C000, b"fork")]))
    assert st.restore_entry() is None
    for n in ("c2.bin", "c3.bin"):
      with open(os.path.join(st.dumps, n), "wb") as f:
        f.write(stock)
      st.add_backup({"ts": n, "code": n, "code_sha256": P.sha256(stock), "code_ok": True})
    pl = [("p", P.make(stock, m1, "x"))]
    assert st.restore_entry()["code"] == "c3.bin" and S.offers(APP_STOCK, st, pl, hardware=False)["flash"]
    open(os.path.join(st.dumps, "c3.bin"), "wb").close()
    assert st.restore_entry()["code"] == "c2.bin"
    S._write_json(st.backup_path, [st.backups()[0]])            # the list forgot it: the file proves itself
    assert st.restore_entry()["code"] == "c2.bin"
    os.remove(os.path.join(st.dumps, "c2.bin"))
    assert st.restore_entry() is None and sorted(os.listdir(st.dumps)) == ["c1.bin", "c3.bin"]

  def test_modified_unit_offers_restore_not_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_M1, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["restore"] and not o["flash"]

  def test_modified_f188_alone_is_not_trusted(self, tmp_path, stock, m1):
    p = [("p", P.make(stock, m1, "x"))]
    for v in (False, None):
      o = S.offers({**APP_M1, "verified": v}, store_with_backup(tmp_path, stock), p, hardware=False)
      assert not o["restore"] and not o["flash"]

  @pytest.mark.parametrize("lock", ["first", "later"])
  def test_after_a_refused_erase_only_restore_is_offered(self, tmp_path, stock, m1, lock):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "aborted after erase", "lock_refusal": lock, "source_sha256": P.sha256(stock),
                    "target_sha256": P.sha256(m1)})
    o = S.offers(BOOT, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert [k for k in ("backup", "flash", "restore", "resume") if o[k]] == ["restore"]
    assert names(view.buttons({"identity": BOOT, "offers": o})) == ["restore_stock"]
    assert epsflashd.resolve("restore_stock", st.journal(), BOOT) == "recover" and epsflashd.resolve("finish", st.journal(), BOOT) is None

  def test_boot_offers_resume_and_restore_only(self, tmp_path, stock, m1):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "erased", "source_sha256": P.sha256(stock), "target_sha256": P.sha256(m1)})
    o = S.offers(BOOT, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert (o["backup"], o["flash"], o["restore"], o["resume"]) == (False, False, True, True)

  def test_boot_without_own_dump_offers_nothing(self, tmp_path, stock, m1):
    o = S.offers(BOOT, S.Store(str(tmp_path), "V"), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not any(o[k] for k in ("backup", "flash", "restore", "resume"))

  def test_restore_never_writes_a_patch_result_back(self, tmp_path, stock, m1):
    st = store_with_backup(tmp_path, m1)      # the only dump was taken after the flash
    o = S.offers(APP_M1, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["restore"]


# ------------------------------------------------------------------ gates

OK_PANDA = {"ignition": True, "safety": epsflashd.ELM327, "param": 1, "voltage": 13600}


def gates(**kw):
  a = {"device_started": False, "panda": OK_PANDA, "running": set(), "volts": [13600] * 10, "min_mv": S.VOLTAGE_ERASE_MV,
       "brand": "mazda", "need_elm327": True}
  a.update(kw)
  return epsflashd.gate_problems(**a)


@pytest.fixture
def m1b(m1):
  """A newer release: the same image with a different calibration byte in 0x40000 (and 0x50000's validity area
  untouched), as patch build 0x0B."""
  return patched(m1, [(0x4EC10, b"\x5F\x86")])


def two_releases(stock, m1, m1b):
  return [("a.json", P.make(stock, m1, "a", build=0x0A, cal_id=0xF272)),
          ("b.json", P.make(stock, m1b, "b", build=0x0B, cal_id=0x5F86))]


class TestUpdate:
  def held(self, p):
    return {**APP_M1, "result_sha256": p["result_sha256"], "build": p["build"]}

  def test_an_older_release_offers_update_and_restore(self, tmp_path, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    o = S.offers(self.held(pl[0][1]), store_with_backup(tmp_path, stock), pl, hardware=False)
    assert o["update"] and o["update_to"] == 0x0B and o["restore"] and not o["flash"]
    st = {"identity": self.held(pl[0][1]), "gates_erase": [], "gates_backup": [], "offers": o}
    assert view.status(st) == ("Angle firmware", "build 0A, update to 0B")
    assert view.buttons(st) == [("update", True), ("restore_stock", True)]

  def test_the_newest_release_offers_restore_only(self, tmp_path, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    o = S.offers(self.held(pl[1][1]), store_with_backup(tmp_path, stock), pl, hardware=False)
    assert not o["update"] and o["why"]["update"] == "already the newest release" and o["restore"]

  def test_refused_without_a_stock_backup_or_for_an_unknown_image(self, tmp_path, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    o = S.offers(self.held(pl[0][1]), S.Store(str(tmp_path / "none"), "V"), pl, hardware=False)
    assert not o["update"] and o["why"]["update"] == "no verified stock backup of this unit" and o["no_dump"]
    o = S.offers({**APP_M1, "verified": False}, store_with_backup(tmp_path, stock), pl, hardware=False)
    assert not o["update"] and not o["restore"] and o["why"]["update"] == "the EPS holds neither stock nor a known release"

  def test_plan_builds_both_images_from_the_stock_backup_and_writes_only_what_differs(self, tmp_path, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    ctx = S.Ctx(SimpleNamespace(hardware=False, sleep=time.sleep), store_with_backup(tmp_path, stock), S.Status(), pl,
                lambda mv, voltage_only=False: [], lambda s: True, lambda: False, lambda on: None)
    src, tgt, what = S.plan_images(ctx, "update", pl[0][1]["result_sha256"])
    assert (src, tgt) == (m1, m1b) and what == "update a.json -> b.json"
    blocks = [a for a in range(0x30000, 0x60000, 0x10000) if src[a:a + 0x10000] != tgt[a:a + 0x10000]]
    assert blocks == [0x40000]          # plus 0x50000, which the flasher always erases first and writes last
    with pytest.raises(S.Abort, match="neither stock nor a known release"):
      S.plan_images(ctx, "update", "f" * 64)
    with pytest.raises(S.Abort, match="already holds the newest"):
      S.plan_images(ctx, "update", pl[1][1]["result_sha256"])

  def test_after_a_repair_kept_the_old_release_an_update_may_be_tried_once_more(self, tmp_path, monkeypatch, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "repair_old", "phase": "done", "locked": True})
    o = S.offers(self.held(pl[0][1]), st, pl, hardware=False)
    assert o["update"] and o["restore"] and not o["flash"]              # an old kit's journal counts as one refusal
    monkeypatch.setattr(S, "RETRY_MARKED", False)
    o = S.offers(self.held(pl[0][1]), st, pl, hardware=False)
    assert not o["update"] and o["restore"] and not o["flash"]          # the restore is what can clear the mark
    assert view.status({"state": "done", "action": "restore_stock", "identity": self.held(pl[0][1]), "offers": o}) == \
      ("Stock not restored", "The EPS works, on angle firmware. You can try again.")
    assert view.status({"state": "done", "action": "restore_stock", "identity": self.held(pl[0][1]), "journal": st.journal()}) == \
      ("Stock not restored", "The EPS works. A part of it would not erase.")

  def test_the_newest_build_is_the_install_target(self, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    assert S.usable_patch(pl, P.sha256(stock), hardware=False)[0][0] == "b.json"
    same = [pl[0], ("c.json", {**pl[1][1], "build": 0x0A})]
    assert S.usable_patch(same, P.sha256(stock), hardware=False)[0] is None

  def test_finish_after_a_cut_update_resumes_the_update(self):
    j = {"direction": "update", "phase": "erased"}
    assert epsflashd.resolve("finish", j, BOOT) == "resume_update"
    assert epsflashd.resolve("restore_stock", j, BOOT) == "recover"
    assert epsflashd.resolve("update", None, APP_M1) == "update"
    st = {"identity": BOOT, "gates_erase": [], "journal": j, "offers": {"resume": True, "restore": True}}
    assert view.buttons(st) == [("finish", True), ("restore_stock", True)]


class TestReleases:
  """releases.json lists every released image as hashes and names; each line keeps its patch in patches/."""

  def test_the_list_holds_no_image_bytes(self):
    with open(S.RELEASES) as f:
      d = json.load(f)
    assert d["format"] == "zoompilot-eps-releases/1"
    for r in d["releases"]:
      assert set(r) <= set(P.RELEASE_KEYS)
      assert all(not isinstance(v, str) or len(v) <= 64 for v in r.values())

  def test_every_release_keeps_its_patch_and_every_car_patch_is_listed(self):
    listed = {r["result_sha256"] for r in S.load_releases()}
    shipped = S.load_patches(S.PATCH_DIRS[:1])
    assert listed <= {p["result_sha256"] for _, p in shipped}, "a released image lost its patch"
    assert {p["result_sha256"] for _, p in shipped if not p["test_only"]} <= listed, "a car patch is not in releases.json"

  def test_a_release_and_its_patch_share_a_name(self):
    # the name is what the flasher shows and what the onroad alert asks for (selfdrived events_zp EPS_UPDATE_TEXT: "V5.2")
    patches = {p["result_sha256"]: p["name"] for _, p in S.load_patches(S.PATCH_DIRS[:1])}
    releases = S.load_releases()
    assert all(r["name"] == patches[r["result_sha256"]] for r in releases)
    assert len({r["name"] for r in releases}) == len(releases)
    assert {(r["build"], r["name"]) for r in releases} >= {(0x0A, "angle 0A target"), (0x0C, "angle 0C r8q"), (0x10, "V3"), (0x11, "V4"), (0x12, "V5"),
                                                           (0x13, "V5.1"), (0x14, "V5.2")}

  def test_v53_release_is_frozen(self):
    # FREEZE(V5.3): fails until cal_target_r9g's image hash (session.V53_RESULT_SHA256) and CAL_ID (opendbc
    # angle.CAL_ID_R9G) are filled in from INTERFACE_CHANGES.md FROZEN, with one releases.json line "V5.3" and one patch
    # (patches/angle_15_r9g.json, made from that image) that agree with them
    assert S.V53_RESULT_SHA256 is not None, "V5.3 image not frozen: fill in session.V53_RESULT_SHA256"
    assert S.V53_RESULT_SHA256 != R9D_TEST_SHA256, "that is cal_target_r9d's test image, superseded by r9g"
    assert A.CAL_ID_R9G != A.CAL_ID_UNFROZEN, "V5.3 calibration not frozen: fill in opendbc angle.CAL_ID_R9G"
    v53 = [r for r in S.load_releases() if r["build"] == S.V53_BUILD]
    assert [(r["name"], r["cal_id"], r["result_sha256"], r["stock_sha256"]) for r in v53] == \
      [("V5.3", A.CAL_ID_R9G, S.V53_RESULT_SHA256, S.STOCK_SHA256)]
    patches = [p for _, p in S.load_patches(S.PATCH_DIRS[:1]) if p.get("build") == S.V53_BUILD]
    assert len(patches) == 1 and P.release_entry(patches[0]) == v53[0] and not patches[0]["test_only"]

  def test_nothing_of_v53_ships_before_its_freeze(self):
    # until the freeze no V5.3 image, release line or patch, and never r9d's superseded test image
    shipped = S.load_patches(S.PATCH_DIRS[:1])
    assert R9D_TEST_SHA256 not in {r["result_sha256"] for r in S.load_releases()} | {p["result_sha256"] for _, p in shipped}
    if S.V53_RESULT_SHA256 is None:
      assert not [r for r in S.load_releases() if r["build"] >= S.V53_BUILD]
      assert not [p for _, p in shipped if _build_of(p) >= S.V53_BUILD]

  def test_release_entry(self, stock, m1):
    e = P.release_entry(P.make(stock, m1, "car.bin", for_car=True, build=0x0A, cal_id=0xF272))
    assert e["build"] == 0x0A and e["cal_id"] == 0xF272 and "runs" not in e


class TestGates:
  def test_all_met(self):
    assert gates() == []

  @pytest.mark.parametrize("kw,text", [
    ({"device_started": True}, "onroad"),
    ({"device_started": None}, "no deviceState"),
    ({"running": {"controlsd", "ui"}}, "controls running: controlsd"),
    ({"running": {"card"}}, "controls running: card"),
    ({"panda": {**OK_PANDA, "ignition": False}}, "ignition off"),
    ({"panda": None}, "no panda"),
    ({"brand": "toyota"}, "not a Mazda"),
    ({"panda": {**OK_PANDA, "safety": 0}}, "flash safety mode"),
    ({"panda": {**OK_PANDA, "param": 0}}, "flash safety mode"),
    ({"volts": []}, "no battery voltage"),
    ({"volts": [13600, 11290, 13600]}, "battery 11.29 V, need 11.3 V"),
  ])
  def test_each_gate(self, kw, text):
    g = gates(**kw)
    assert len(g) == 1 and text in g[0], g

  def test_erase_floor_is_the_owner_decision(self):
    # 11.3 V (2026-12-15): a rested battery may try an erase with the engine off; below the floor never
    assert S.VOLTAGE_ERASE_MV == 11300 and S.CHARGER_MV == 12500
    rested = [12120, 11490, 12300]          # the owner's car at its accepted 10 02 read 11.49 V
    assert gates(volts=rested, engine=False, engine_need="off") == []
    assert gates(volts=[11600, 11290], engine=False, engine_need="off") == \
      ["battery 11.29 V, need 11.3 V (charger on)"]

  def test_erase_needs_the_engine_off(self):
    assert gates(engine=False, engine_need="off") == []
    assert gates(engine=True, engine_need="off") == ["engine running: switch the engine off"]
    assert gates(engine=None, engine_need="off") == ["no engine signal yet"]
    # ignition off says ignition, not engine
    assert gates(engine=None, engine_need="off", panda={**OK_PANDA, "ignition": False}) == ["ignition off"]
    assert gates(engine=False, engine_need="off", volts=[11200]) == ["battery 11.20 V, need 11.3 V (charger on)"]

  def test_backup_needs_the_engine_or_a_charger(self):
    b = {"min_mv": S.VOLTAGE_BACKUP_MV, "engine_need": "on_or_charger"}
    assert gates(engine=True, volts=[13600], **b) == []
    assert gates(engine=False, volts=[13000], **b) == []                 # a charger
    assert gates(engine=False, volts=[12300], **b) == ["engine off: start the engine (or a charger)"]
    assert gates(engine=None, volts=[12300], **b) == ["engine off: start the engine (or a charger)"]
    assert gates(engine=False, volts=[11800], **b) == ["engine off: start the engine (or a charger)",
                                                       "battery 11.80 V, need 12.0 V (engine running or a charger)"]
    # the floor check during a backup is voltage only
    assert gates(engine=False, volts=[11800], min_mv=S.VOLTAGE_BACKUP_FLOOR_MV, voltage_only=True) == []

  def test_elm327_only_required_once_the_session_is_set(self):
    assert gates(panda={**OK_PANDA, "safety": 0}, need_elm327=False) == []

  def test_voltage_only(self):
    assert gates(device_started=True, panda=None, brand=None, voltage_only=True) == []


# ------------------------------------------------------------------ TX allowlist

class Recorder:
  hardware = False

  def __init__(self):
    self.sent = []

  def send(self, a, d):
    self.sent.append((a, bytes(d)))

  def recv(self, t):
    return None

  def now(self):
    return 0.0

  def sleep(self, s):
    pass


class TestTx:
  @pytest.mark.parametrize("arb", [0x730, 0x6B0])
  def test_allowed(self, arb):
    r = Recorder()
    canio.GuardedTransport(r).send(arb, bytes(8))
    assert r.sent == [(arb, bytes(8))]

  @pytest.mark.parametrize("arb,data,bus", [
    (0x731, bytes(8), 0), (0x7DF, bytes(8), 0), (0x243, bytes(8), 0), (0x6B1, bytes(8), 0),
    (0x730, bytes(7), 0), (0x730, bytes(8), 1), (0x6B0, bytes(8), 2),
  ])
  def test_refused(self, arb, data, bus):
    with pytest.raises(canio.TxRefused):
      canio.check_tx(arb, data, bus)
    r = Recorder()
    if bus == 0:
      with pytest.raises(canio.TxRefused):
        canio.GuardedTransport(r).send(arb, data)
      assert r.sent == []


# ------------------------------------------------------------------ CCP reader

class FakeCcp:
  """A CCP slave with the KSD5 application's translation rules: SET_MTA into 0x10000-0x3FFFF lands in
  0x5xxxx; into 0x5FC00-0x5FDFF a RAM pointer; sequential UPLOAD reads through. Drops chosen replies."""
  hardware = False

  def __init__(self, mem: bytes, drop=(), ram=None):
    self.mem, self.mta, self.q, self.t = mem, 0, [], 0.0
    self.drop = set(drop)
    self.n_upload = 0
    self.cros = []
    self.ram = dict(ram or {})    # RAM bytes by address (0xFFF8xxxx); 0 where not given

  def send(self, arb, d):
    assert arb == ccp.CRO_ID
    self.cros.append(bytes(d))
    cmd, ctr = d[0], d[1]
    rep = bytearray([0xFF, 0, ctr, 0, 0, 0, 0, 0])
    if cmd == ccp.SET_MTA:
      a = int.from_bytes(d[4:8], "big")
      if ccp.ALIAS_LO <= a < ccp.ALIAS_HI:
        a = 0x50000 | (a & 0xFFFF)
      elif ccp.INDIRECT_LO <= a < ccp.INDIRECT_HI:
        a = 0xFFF81000
      self.mta = a
    elif cmd == ccp.SHORT_UP:
      rep[3:7] = self.mta.to_bytes(4, "big")
    elif cmd == ccp.UPLOAD:
      k = d[2]
      if self.mta >= 0xFFF80000:
        rep[3:3 + k] = bytes(self.ram.get(self.mta + i, 0) for i in range(k))
      else:
        rep[3:3 + k] = self.mem[self.mta:self.mta + k] if self.mta < len(self.mem) else bytes(k)
      self.mta += k
      self.n_upload += 1
      if self.n_upload in self.drop:
        return
    elif cmd == ccp.GET_VERSION:
      rep[3:5] = b"\x02\x01"
    self.q.append((ccp.DTO_ID, bytes(rep)))

  def recv(self, timeout_s):
    if self.q:
      return self.q.pop(0)
    self.t += timeout_s
    return None

  def now(self):
    return self.t

  def sleep(self, s):
    self.t += s


class PassCcp(FakeCcp):
  """The KSD5 application's timing: a 4 ms pass reads one mailbox (a second CRO in it overwrites the first) and answers it; one
  reply on the bus, one waiting for it, a third lost (0x39ABA). delay: each way between the client and the bus, plus the
  bus's own wait, now and then longer than a pass. loss: frames lost each way. Reading past the end is a crash."""

  def __init__(self, mem, seed, delay=0.002, loss=0.0):
    super().__init__(mem)
    self.r, self.delay, self.loss = random.Random(seed), delay, loss
    self.tx, self.rx, self.wire, self.mail, self.wait = [], [], [], None, None
    self.next_pass, self.replies_lost, self.open, self.most, self.top = 0.001, 0, set(), 0, 0

  def _bus(self):
    return 0.0003 + (self.r.uniform(0.002, 0.010) if self.r.random() < 0.1 else self.r.uniform(0, 0.001))

  def send(self, arb, d):
    if d[0] == ccp.UPLOAD:
      self.open.add(d[1])
      self.most = max(self.most, len(self.open))
    if self.r.random() >= self.loss:
      self.tx.append((max([self.t + self.delay + self._bus()] + [t for t, _ in self.tx]), bytes(d)))

  def _pass(self):
    now = self.next_pass
    self.next_pass += 0.004
    if self.mail is not None:
      super().send(ccp.CRO_ID, self.mail)
      self.top = max(self.top, self.mta if self.mta < 0xFFF80000 else 0)
      self.mail = None
      self.replies_lost += self.wait is not None
      self.wait = self.q.pop()[1]
    if self.wait is not None and (not self.wire or self.wire[-1] <= now):
      self.wire = [now + self._bus()]
      if self.r.random() >= self.loss:
        self.rx.append((self.wire[0] + self.delay, self.wait))
      self.wait = None
    elif self.wire and self.wire[-1] <= now:
      self.wire = []

  def recv(self, timeout_s):
    end = self.t + timeout_s
    while True:
      t = min([self.next_pass] + [x[0] for x in self.tx[:1] + self.rx[:1]])
      if t > end:
        self.t = max(self.t, end)
        return None
      self.t = max(self.t, t)
      if self.rx and self.rx[0][0] <= t:
        d = self.rx.pop(0)[1]
        if d[2] in self.open:
          self.open = {c for c in self.open if (d[2] - c) & 0xFF > 128}      # it and every earlier one are settled
        return ccp.DTO_ID, d
      if self.tx and self.tx[0][0] <= t:
        self.mail = self.tx.pop(0)[1]
      else:
        self._pass()


class TestCcp:
  def test_never_sends_a_write_or_program_command(self):
    rd = ccp.CcpReader(FakeCcp(bytes(16)))
    for cmd in (0x03, 0x18, 0x10, 0x22, 0x05, 0x0E, 0x08, 0x0C, 0x0D):  # DNLOAD, PROGRAM, CLEAR_MEMORY, START_STOP, ..
      with pytest.raises(ccp.CcpError, match="read-only"):
        rd.send([cmd, 0])
    # DISCONNECT only as end of session: a temporary one leaves the app's connected state for a later resume
    with pytest.raises(ccp.CcpError, match="end of session"):
      rd.send([ccp.DISCONNECT, 0, 0x00])

  def test_disconnect_is_end_of_session_to_our_station(self):
    f = FakeCcp(bytes(16))
    rd = ccp.CcpReader(f)
    assert rd.disconnect()
    assert f.cros == [bytes([ccp.DISCONNECT, 1, 0x01, 0, 0x11, 0x17, 0, 0])]

  def test_disconnect_after_a_cancel_and_without_a_reply(self):
    # sent even when the session was cancelled; a slave that never answers costs the retries, never an exception
    f = FakeCcp(bytes(16))
    f.send = (lambda orig: (lambda a, d: None if d[0] == ccp.DISCONNECT else orig(a, d)))(f.send)
    logs = []
    rd = ccp.CcpReader(f, log=logs.append, cancelled=lambda: True)
    assert not rd.disconnect()
    assert logs and "DISCONNECT" in logs[0]

    def boom(a, d):
      raise OSError("bus gone")
    f.send = boom
    assert not ccp.CcpReader(f).disconnect()

  def test_reads_through_the_alias_window_from_0xff00(self):
    mem = image(2)[:0x60000]
    f = FakeCcp(mem)
    rd = ccp.CcpReader(f)
    assert rd.read(0x10000 - 0x20, 0x60) == mem[0xFFE0:0x10040]
    f2 = FakeCcp(mem)
    out = ccp.CcpReader(f2).read(0x10100, 0x20)
    assert out == mem[0x10100:0x10120]
    assert f2.cros[0][4:8] == (0xFF00).to_bytes(4, "big")      # SET_MTA restarted below the window

  def test_a_lost_reply_is_read_again_and_the_data_is_exact(self):
    mem = image(3)[:0x60000]
    for drop, gaps in (({7}, 1), ({7, 40}, 1), ({7, 110}, 2), ({102}, 1)):      # 102 UPLOADs a run
      f = FakeCcp(mem, drop=drop)
      rd = ccp.CcpReader(f)
      assert rd.read(0x5FB80, 0x200) == mem[0x5FB80:0x5FD80]      # crosses the indirection window
      assert rd.restarts == gaps, drop

  def test_a_gap_in_the_alias_window_costs_one_more_read_from_0xff00(self):
    mem = image(4)[:0x60000]
    f = FakeCcp(mem, drop={600, 1200, 1800})
    rd = ccp.CcpReader(f)
    assert rd.read(0x10000, 0x3000) == mem[0x10000:0x13000]
    assert rd.restarts == 3
    assert [int.from_bytes(c[4:8], "big") for c in f.cros if c[0] == ccp.SET_MTA] == [0xFF00, 0xFF00]

  @pytest.mark.parametrize("seed", range(6))
  def test_losses_everywhere(self, seed):
    # replies and requests lost at random, on an EPS with one mailbox and a 4 ms pass: exact, never past the end
    mem = image(5)[:0x60000]
    f = PassCcp(mem, seed, loss=0.01)
    assert ccp.CcpReader(f).read(0x5F000, 0x1000) == mem[0x5F000:]
    assert f.top <= 0x60000

  @pytest.mark.parametrize("delay", [0.0005, 0.002, 0.006, 0.012])
  def test_two_in_flight_never_lose_a_reply(self, delay):
    mem = image(6)[:0x60000]
    f = PassCcp(mem, 1, delay=delay)
    rd = ccp.CcpReader(f)
    assert rd.read(0x4000, 0x2000) == mem[0x4000:0x6000]
    assert rd.restarts == 0 and f.replies_lost == 0 and f.most == 2
    one_at_a_time = 0x2000 / 5 * (2 * delay + 0.004)
    assert f.t < one_at_a_time or delay < 0.001

  def test_an_eps_that_answers_nothing_but_mta0_ends(self):
    f = FakeCcp(bytes(0x60000))
    f.send = (lambda orig: (lambda a, d: None if d[0] == ccp.UPLOAD else orig(a, d)))(f.send)
    with pytest.raises(ccp.NoResponse):
      ccp.CcpReader(f).read(0, 0x1000)

  def test_cancel_in_a_run_waits_for_what_is_in_flight(self):
    f = PassCcp(bytes(0x60000), 1)
    rd = ccp.CcpReader(f, cancelled=lambda: f.n_upload >= 50)
    with pytest.raises(ccp.Cancelled):
      rd.read(0, 0x4000)
    assert f.mail is None and f.wait is None and not f.tx and not f.open      # nothing left for the DISCONNECT to run into

  def test_restart_limit(self):
    f = FakeCcp(bytes(0x60000), drop=set(range(1, 10000)))
    with pytest.raises(ccp.NoResponse):
      ccp.CcpReader(f).read(0x30000, 0x100, max_restarts=3)

  def test_mta_readback_mismatch_refused(self):
    f = FakeCcp(bytes(0x60000))
    f.send = (lambda orig: (lambda a, d: (orig(a, d), setattr(f, "mta", f.mta + 1) if d[0] == ccp.SET_MTA else None)))(f.send)
    with pytest.raises(ccp.CcpError, match="MTA0 reads back"):
      ccp.CcpReader(f).set_mta(0x30000)


# ------------------------------------------------------------------ view model

def names(bt):
  return [a for a, _ in bt]


GATES_OK = {"gates_erase": [], "gates_backup": []}
ENGINE_OFF = ["battery 11.42 V, need 11.5 V (charger on)"]


class TestView:
  """One status card, one primary action per state; a steps card while something runs or after it stopped."""

  def test_before_the_first_read(self):
    assert view.status(None) == ("EPS firmware", "Wait: reading the EPS.")
    assert names(view.buttons(None)) == []

  def test_stock_without_backup_offers_back_up_only(self):
    st = {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True, "flash": False}}
    assert view.buttons(st) == [("backup", True)]
    assert view.status(st) == ("Stock firmware", "Start the engine, then back up. About 10 min.")

  def test_stock_with_backup_offers_install_only(self):
    st = {"identity": APP_STOCK, **GATES_OK, "backup": {"ts": "t"}, "offers": {"backup": True, "flash": True}}
    assert view.buttons(st) == [("install", True)]
    st["log"] = "/data/eps_flash/VIN/logs/x_backup.log"
    assert view.buttons(st) == [("install", True), ("log", True)]

  def test_an_unmet_gate_is_the_subtitle_and_greys_without_a_hint(self):
    st = {"identity": APP_STOCK, "gates_erase": ENGINE_OFF, "gates_backup": [], "backup": {"ts": "t"},
          "offers": {"backup": True, "flash": True}}
    assert view.status(st) == ("Stock firmware", "Battery 11.4 V, needs 11.5 V. Charge the battery.")
    assert view.buttons(st) == [("install", False)]
    st["gates_erase"] = ["onroad: going offroad", "ignition off"]
    assert view.status(st) == ("Stock firmware", "Wait: going offroad. Press START twice, no brake, for ignition on.")

  def test_engine_wording(self):
    base = {"identity": APP_STOCK, "gates_backup": [], "backup": {"ts": "t"}, "offers": {"backup": True, "flash": True}}
    running = ["engine running: switch the engine off"]
    assert view.status({**base, "gates_erase": running, "battery_v": 13.6}) == \
      ("Stock firmware", "Switch the engine off.")
    assert view.status({**base, "gates_erase": ["no engine signal yet"]}) == ("Stock firmware", "Wait: reading the engine.")
    nob = {**base, "backup": None, "offers": {"backup": True, "flash": False}, "gates_erase": running, "battery_v": 11.8}
    assert view.status({**nob, "gates_backup": ["engine off: start the engine (or a charger)"]}) == \
      ("Stock firmware", "Start the engine, or charge the battery.")
    assert view.status({**nob, "gates_backup": ["battery 11.80 V, need 12.0 V (engine running or a charger)"]}) == \
      ("Stock firmware", "Battery 11.8 V, needs 12.0 V. Start the engine, or charge the battery.")
    assert view.buttons({**nob, "gates_backup": ["engine off: start the engine (or a charger)"]}) == [("backup", False)]

  def test_backup_shows_minutes_left_then_the_install_needs(self):
    st = {"identity": APP_STOCK, "busy": True, "state": "running", "action": "backup", "pct": 34, "eta_s": 1490}
    assert view.status(st) == ("Backing up", "34%, 25 min left")
    assert view.status({**st, "eta_s": None}) == ("Backing up", "34%")
    done = {"identity": APP_STOCK, "state": "done", "action": "backup", "gates_backup": [], "backup": {"ts": "t"},
            "offers": {"backup": True, "flash": True}, "battery_v": 13.7,
            "gates_erase": ["engine running: switch the engine off"]}
    assert view.status(done) == ("Backed up", "Switch the engine off.")
    assert view.status({**done, "gates_erase": ENGINE_OFF}) == ("Backed up", "Battery 11.4 V, needs 11.5 V. Charge the battery.")
    assert view.status({**done, "gates_erase": []}) == ("Backed up", "Copy the backup off the comma.")

  def test_angle_firmware_offers_restore(self):
    st = {"identity": {**APP_M1, "verified": True, "build": 0x0A}, **GATES_OK, "offers": {"restore": True}}
    assert view.status(st) == ("Angle firmware", "build 0A")
    assert view.buttons(st) == [("restore_stock", True)]

  def test_unknown_firmware_offers_nothing_destructive(self):
    for i, line in (({**APP_M1, "verified": False}, view.BACKUP_FIRST), ({**APP_STOCK, "f188": "KSD5-3210X-B-00"}, view.OTHER_F188)):
      st = {"identity": i, **GATES_OK, "offers": {"backup": True, "flash": True, "restore": True}}
      assert view.status(st) == ("Unknown firmware", line)
      assert view.buttons(st) == [("backup", True)]

  def test_unfinished_offers_finish_then_restore(self):
    st = {"identity": BOOT, **GATES_OK, "journal": {"direction": "flash", "phase": "erased"},
          "offers": {"restore": True, "resume": True}}
    assert view.status(st) == ("Flash unfinished", "No steering assist until it is finished.")
    assert view.buttons(st) == [("finish", True), ("restore_stock", True)]
    # before any read, an interrupted journal is the same state
    assert view.buttons({**st, "identity": None, "interrupted": True}) == [("finish", True), ("restore_stock", True)]

  def test_an_unfinished_restore_offers_restore_only(self):
    st = {"identity": BOOT, **GATES_OK, "journal": {"direction": "restore", "phase": "erased"},
          "offers": {"restore": True, "resume": False}}
    assert names(view.buttons(st)) == ["restore_stock"]

  def test_progress_is_one_number(self):
    assert view.status({"busy": True, "action": "backup", "pct": 62}) == ("Backing up", "62%")
    assert view.status({"busy": True, "action": "install", "pct": 62}) == ("Installing", "62%. Keep the ignition on.")
    assert view.status({"busy": True, "action": "restore_stock", "pct": 5}) == ("Restoring", "5%. Keep the ignition on.")

  def test_stop_only_where_it_changes_nothing(self):
    assert names(view.buttons({"busy": True, "action": "backup"})) == ["stop"]
    assert names(view.buttons({"busy": True, "action": "install"})) == ["stop"]
    assert names(view.buttons({"busy": True, "action": "install", "erasing_started": True})) == []
    assert names(view.buttons({"busy": True, "action": "finish", "from_boot": True})) == []
    assert names(view.buttons({"busy": True, "action": "identify"})) == []

  def test_results(self):
    assert view.status({"state": "done", "action": "backup"}) == ("Backed up", "Copy the backup off the comma.")
    assert view.status({"state": "done", "action": "install"}) == ("Installed", "Ignition off and on to clear the dash.")
    assert view.status({"state": "done", "action": "restore_stock"}) == ("Restored", "Ignition off and on to clear the dash.")
    st = {"action": "install", "identity": BOOT}
    assert view.status({**st, "state": "failed", "offers": {"restore": True}}) == ("Stopped", "Nothing changed. Try again.")
    assert view.status({**st, "state": "fatal", "offers": {"resume": True, "restore": True}}) == \
      ("Stopped", "Ignition off and on, then finish install.")
    assert view.status({**st, "state": "fatal", "offers": {"restore": True}}) == ("Stopped", "Ignition off and on, then restore stock.")

  def test_steps_window_follows_the_current_step(self):
    seq = [{"k": k, "label": l, "state": s, "pct": p} for k, l, s, p in
           (("a", "Check backup", "done", None), ("b", "Build image", "done", None), ("c", "Write 1/3", "run", 40),
            ("d", "Verify 1/3", "todo", None))]
    st = {"busy": True, "action": "install", "steps": seq}
    assert view.steps(st) == [("Build image", "ok", "done"), ("Write 1/3", "40%", "run"), ("Verify 1/3", "", "todo")]
    seq[2]["state"] = "fail"
    assert view.steps({"state": "fatal", "action": "install", "steps": seq})[1] == ("Write 1/3", "failed", "fail")
    assert view.steps({"state": "done", "action": "install", "steps": seq}) is None
    assert len(view.steps_all(st)) == 4

  def test_flash_steps_follow_the_flasher_order(self):
    labels = [label for _, label in S.flash_steps("flash")]
    assert labels[:5] == ["Check backup", "Build image", "Unlock EPS", "Load flash driver", "Check EPS"]
    assert labels[5:8] == ["Erase 1/3", "Erase 2/3", "Erase 3/3"]
    assert labels[8:14] == ["Write 1/3", "Verify 1/3", "Write 2/3", "Verify 2/3", "Write 3/3", "Verify 3/3"]
    assert labels[14:] == ["Check whole flash", "Restart EPS", "Check new firmware"]
    assert S.flash_steps("restore")[-1][1] == "Check stock firmware"
    assert [label for _, label in S.BACKUP_STEPS] == ["Read firmware", "Check firmware", "Read settings", "Check stock"]

  def test_the_log_page_leads_with_how_it_ended(self):
    started = time.mktime((2026, 12, 7, 10, 15, 0, 0, 0, -1))
    done = [{"label": "Erase 1/2", "state": "done"}, {"label": "Write 1/2", "state": "done"}]
    st = {"op": "update", "op_started": started, "steps": done, "action": "identify", "state": "done"}
    assert view.log_title(st) == "update log" and view.log_title({}) == "last log"
    assert view.log_title({"op": "restore_stock"}) == "restore log"
    assert view.log_card(st) == view.Card("updated", "update, Dec 7, 10:15", None, "All 2 steps ok.")
    failed = {**st, "steps": [done[0], {"label": "Write 1/2", "state": "fail"}]}
    assert view.log_card(failed) == view.Card("stopped", "update, Dec 7, 10:15", None, "Failed at: Write 1/2.", "warn")
    cut = {**st, "steps": [done[0], {"label": "Write 1/2", "state": "todo"}]}
    assert view.log_card(cut).title == "stopped"
    for c in (view.log_card(x) for x in (st, failed, cut, {"op": "restore_stock"})):
      assert len(c.title) <= view.CARD_HEADER_MAX and len(c.detail) <= 2 * view.CARD_DETAIL_MAX, c

  def test_every_text_fits_one_line(self):
    states = [{}, {"state": "fatal", "action": "install"}, {"state": "failed", "action": "backup"},
              {"identity": APP_M1}, {"identity": {**APP_M1, "verified": True}}, {"identity": BOOT},
              {"identity": APP_STOCK, "gates_backup": ["no panda", "ignition off", "onroad: x", "controls running: y"]}]
    for st in states:
      title, line = view.status(st)
      # a gate is a sentence that wraps (the mici test measures it); a title is one line
      assert len(title) <= view.LINE_MAX and len(line) <= view.TEXT_BUDGET and "\n" not in line
    for a, t in view.TITLES.items():
      assert len(t) <= view.LINE_MAX, a
    for t in view.SLIDER.values():
      assert len(t) <= view.LINE_MAX


class TestSteps:
  def test_a_stop_marks_the_running_step_and_a_smaller_plan_keeps_states(self):
    st = S.Status()
    st.steps(S.flash_steps("flash"))
    st.step("backup", "done")
    st.step("image", "run")
    st.resize_steps(S.flash_steps("flash", n_erase=2, n_write=2))
    assert [s["state"] for s in st.d["steps"][:3]] == ["done", "run", "todo"]
    assert sum(s["k"].startswith("erase") for s in st.d["steps"]) == 2
    assert st.fail_running() == "Build image" and st.d["steps"][1]["state"] == "fail"
    assert st.fail_running() is None


class TestResolve:
  """The page's two words for an unfinished unit pick the recovery from the journal."""

  def test_actions(self):
    j = {"direction": "flash", "phase": "erased"}
    assert epsflashd.resolve("install", None, APP_STOCK) == "flash"
    assert epsflashd.resolve("install", j, BOOT) is None
    assert epsflashd.resolve("finish", j, BOOT) == "resume_flash"
    assert epsflashd.resolve("finish", j, None) == "resume_flash"
    assert epsflashd.resolve("restore_stock", j, BOOT) == "recover"
    assert epsflashd.resolve("restore_stock", None, {**APP_M1, "verified": True}) == "restore"
    assert epsflashd.resolve("finish", {"direction": "restore", "phase": "erased"}, BOOT) is None
    assert epsflashd.resolve("finish", None, APP_STOCK) is None
    assert epsflashd.resolve("backup", None, APP_STOCK) == "backup"


# ------------------------------------------------------------------ daemon

def _declared_keys() -> set[str]:
  import re
  from pathlib import Path
  h = Path(__file__).resolve().parents[4] / "common" / "params_keys.h"
  return set(re.findall(r'^\s*\{"(\w+)",', h.read_text(), re.M))


DECLARED_KEYS = _declared_keys()


class FakeParams:
  """Params with the device's key check: a key not in params_keys.h raises, as the real Params does
  (UnknownKeyName). A lenient fake once hid epsflashd reading a "CarVin" key that does not exist."""
  def __init__(self, d=None):
    self.d = {}
    for k, v in (d or {}).items():
      self.put(k, v)

  def _check(self, k):
    if k not in DECLARED_KEYS:
      raise KeyError(f"unknown param {k}")

  def get(self, k):
    self._check(k)
    return self.d.get(k)

  def put(self, k, v):
    self._check(k)
    self.d[k] = v

  def get_bool(self, k):
    self._check(k)
    return bool(self.d.get(k, False))

  def put_bool(self, k, v):
    self._check(k)
    self.d[k] = bool(v)

  def remove(self, k):
    self._check(k)
    self.d.pop(k, None)


VIN = "JM3TEST0000000001"


def car_params_bytes(brand="mazda", vin=VIN) -> bytes:
  from opendbc.car.structs import car
  return car.CarParams.new_message(brand=brand, carVin=vin).to_bytes()


class FakeSM:
  def __init__(self, started=False, panda=OK_PANDA, running=(), rpm=0.75):
    self.started, self.p, self.running, self.rpm = started, panda, running, rpm
    self.recv_frame = {"deviceState": 1, "pandaStates": 1, "managerState": 1}
    self.updated = {"pandaStates": True, "can": rpm is not None}

  def update(self, t):
    pass

  def __getitem__(self, k):
    if k == "deviceState":
      return SimpleNamespace(started=self.started)
    if k == "can":
      raw = int(self.rpm / 0.25)
      other = 0x0C80 if self.rpm < 300 else 0      # another bus reads the opposite engine state: ignored
      return [SimpleNamespace(address=0x202, src=0, dat=bytes([raw >> 8, raw & 0xFF]) + bytes(6)),
              SimpleNamespace(address=0x202, src=2, dat=bytes([other >> 8, other & 0xFF]) + bytes(6))]
    if k == "pandaStates":
      p = self.p
      return [SimpleNamespace(ignitionLine=p["ignition"], ignitionCan=False, safetyModel=p["safety"],
                              safetyParam=p["param"], voltage=p["voltage"])]
    return SimpleNamespace(processes=[SimpleNamespace(name=n, running=True) for n in self.running])


def test_engine_data_is_seen_in_the_short_can_messages_of_a_session(tmp_path, monkeypatch):
  # pandad sends a can message every 2 ms then: ENGINE_DATA is in one of five, never in the last one here
  from openpilot.selfdrive.pandad import can_list_to_can_capnp as pack
  d = daemon(tmp_path, monkeypatch, rpm=None)[0]
  short = [pack([(0x202, bytes([0x0C, 0x80, 0x01, 0x00]) + bytes(4), 0)])] + [pack([(0x9E, bytes(8), 0)])] * 5
  monkeypatch.setattr(epsflashd.messaging, "sub_sock", lambda name, **kw: name)
  monkeypatch.setattr(epsflashd.messaging, "drain_sock_raw", lambda sock: short)
  d.update()
  assert d.engine() is None and d.can_sock is None      # no session: the SubMaster's message, and there is none here
  d.worker = SimpleNamespace(is_alive=lambda: True)
  d.update()
  assert d.engine() is True and d.kph[1] == 2.56
  d.worker = None
  d.update()
  assert d.can_sock is None


def daemon(tmp_path, monkeypatch, **sm):
  params = FakeParams({"CarParamsPersistent": car_params_bytes()})
  d = epsflashd.Daemon(params=params, sm=FakeSM(**sm), transport_factory=Recorder, store_root=str(tmp_path),
                       patch_dirs=())
  monkeypatch.setattr(d, "brand", lambda: "mazda")
  return d, params


def wait(d, s=3.0):
  end = time.monotonic() + s
  while d.worker is not None and d.worker.is_alive() and time.monotonic() < end:
    time.sleep(0.01)


class TestDaemon:
  def test_command_runs_once_per_id_and_session_param_brackets_it(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)
    seen = []

    def fake_identify(ctx, listen_s=0.0):
      seen.append(params.get_bool(epsflashd.SESSION))
      return dict(APP_STOCK)
    monkeypatch.setattr(S, "identify", fake_identify)
    for _ in range(3):
      params.put(epsflashd.COMMAND, {"cmd": "identify", "id": 7, **page.stamp()})
      d.step()
      wait(d)
    assert seen == [True]
    assert params.get_bool(epsflashd.SESSION) is False
    snap = d.snapshot()
    assert snap["state"] == "done" and snap["identity"]["f188"] == "KSD5-3210X-C-00"
    assert snap["offers"]["backup"] and not snap["offers"]["flash"]
    assert snap["log"] is None          # a read is not an operation: no log file, no "view log"

  def test_session_aborts_if_pandad_never_switches_to_elm327(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch, panda={**OK_PANDA, "safety": 0})
    monkeypatch.setattr(d, "_wait_elm327", lambda timeout_s=5.0: False)
    d.handle({"cmd": "identify"})
    wait(d)
    assert not d.result["ok"] and not d.result["fatal"] and d.result["reason"] == "panda"
    assert view.status(d.snapshot()) == ("Panda not ready", "Restart the comma.")
    assert params.get_bool(epsflashd.SESSION) is False

  def test_the_slider_is_the_only_confirmation_and_stop_still_wins(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    assert d._confirm({}) is True
    d.handle({"cmd": "stop"})
    assert d._confirm({}) is False

  def test_no_second_session_while_one_runs(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    gate = threading.Event()
    calls = []

    def slow(ctx, listen_s=0.0):
      calls.append(1)
      gate.wait(2)
      return dict(APP_STOCK)
    monkeypatch.setattr(S, "identify", slow)
    d.handle({"cmd": "identify"})
    time.sleep(0.05)
    d.handle({"cmd": "install"})
    assert d.snapshot()["busy"] and d.snapshot()["offers"] == {}
    gate.set()
    wait(d)
    assert calls == [1] and d.action == "identify"

  def test_gates_read_from_the_bus(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch, started=True, running=("controlsd",))
    d.update()
    g = d.gates(S.VOLTAGE_ERASE_MV)
    assert any("onroad" in x for x in g) and any("controlsd" in x for x in g)

  def test_interrupted_journal_offers_resume_before_any_read(self, tmp_path, monkeypatch, stock, m1):
    d, _ = daemon(tmp_path, monkeypatch)
    st = d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(stock)
    st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True})
    monkeypatch.setattr(S, "load_patches", lambda dirs: [("p", P.make(stock, m1, "x", for_car=True, build=0x14, cal_id=1))])
    st.set_journal({"direction": "flash", "phase": "erased", "source_sha256": P.sha256(stock), "target_sha256": P.sha256(m1)})
    snap = d.snapshot()
    assert snap["interrupted"] and names(view.buttons(snap)) == ["finish", "restore_stock"]
    assert not snap["offers"]["flash"]

  @pytest.mark.parametrize("phase,want", [("done", False), ("aborted before erase", False), ("started", True),
                                          ("erased", True), ("aborted after erase", True), ("written", True),
                                          ("written, application not confirmed", True)])
  def test_interrupted(self, phase, want):
    assert epsflashd.interrupted({"phase": phase}) is want
    assert epsflashd.interrupted(None) is False


# ------------------------------------------------------------------ backup first

def ctx_for(tmp_path, tr, patches=()):
  st = S.Store(str(tmp_path), "VIN1")
  return S.Ctx(tr, st, S.Status(), list(patches), lambda mv, voltage_only=False: [], lambda s: True, lambda: False,
               lambda on: None)


class FlippingCcp(FakeCcp):
  """The second code pass reads one byte differently (an unstable read)."""

  def __init__(self, mem, flip_after):
    super().__init__(bytearray(mem))
    self.flip_after = flip_after

  def send(self, arb, d):
    super().send(arb, d)
    if self.n_upload == self.flip_after:
      self.mem[0x20000] ^= 0xFF


class TestBackupFirst:
  def test_flash_without_a_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    with pytest.raises(S.Abort, match="back up first"):
      S.run_flash(ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))]), "flash")
    assert r.sent == []

  def test_restore_without_a_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    with pytest.raises(S.Abort, match="back up first"):
      S.run_flash(ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))]), "restore")
    assert r.sent == []

  def test_flash_with_a_non_stock_backup_sends_nothing(self, tmp_path, stock, m1):
    r = Recorder()
    ctx = ctx_for(tmp_path, r, [("p", P.make(stock, m1, "x"))])
    other = patched(stock, [(0x20000, b"\x00")])
    with open(os.path.join(ctx.store.dumps, "c.bin"), "wb") as f:
      f.write(other)
    ctx.store.add_backup({"ts": "t", "code": "c.bin", "code_sha256": P.sha256(other), "code_ok": True})
    with pytest.raises(S.Abort, match="no dump of this unit"):
      S.run_flash(ctx, "flash")
    assert r.sent == []

  def test_backup_with_passes_that_differ_is_not_recorded(self, tmp_path, monkeypatch, stock):
    # not the known stock image, so a second read must match the first
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    other = patched(stock, [(0x20000, b"\x00")])
    per_pass = 0x60000 // 5 + 1
    f = FlippingCcp(other, flip_after=per_pass + 10)
    ctx = ctx_for(tmp_path, f)
    with pytest.raises(S.Abort, match="two code passes differ"):
      S.run_backup(ctx)
    assert f.cros[-1][0] == ccp.DISCONNECT and f.cros[-1][2] == 0x01   # an aborted backup ends its session too
    assert ctx.store.backups() == []
    assert len([n for n in os.listdir(ctx.store.dumps) if "_code_" in n]) == 2      # both kept for a look

  def test_known_stock_is_read_once_and_settings_once(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    f = FakeCcp(stock)
    ctx = ctx_for(tmp_path, f)
    e = S.run_backup(ctx)
    assert e["code_sha256"] == P.sha256(stock) and e["code_is"] == "stock" and e["code_proof"] == "known stock image"
    # CONNECT first, DISCONNECT (end of session) last, once each
    assert f.cros[0][0] == ccp.CONNECT and f.cros[-1][0] == ccp.DISCONNECT
    assert sum(c[0] == ccp.DISCONNECT for c in f.cros) == 1 and sum(c[0] == ccp.CONNECT for c in f.cros) == 1
    assert ctx.store.backups() == [e] and "code_2" not in e and "data_2" not in e
    assert sorted(os.listdir(ctx.store.dumps)) == sorted([e["code"], e["data"]])
    # one code read and one data read: the 2026-12-14 backup's 2064 s of reads becomes about 1000 s (and the assist set's
    # 1 + 0x18 bytes)
    assert f.n_upload == -(-0x60000 // 5) + -(-0x8000 // 5) + 1 + -(-0x18 // 5)

  def test_a_cancelled_backup_still_disconnects(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    f = FakeCcp(stock)
    ctx = ctx_for(tmp_path, f)
    ctx.cancelled = lambda: f.n_upload > 100
    with pytest.raises(S.Abort, match="backup stopped"):
      S.run_backup(ctx)
    assert f.cros[-1][0] == ccp.DISCONNECT and ctx.store.backups() == []

  def test_another_image_is_read_twice_and_recorded_with_both_dumps(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    other = patched(stock, [(0x20000, b"\x00")])
    ctx = ctx_for(tmp_path, FakeCcp(other))
    e = S.run_backup(ctx)
    assert e["code_is"] == "unknown image" and e["code_proof"] == "two equal reads"
    for k in ("code", "code_2", "data"):
      assert os.path.exists(os.path.join(ctx.store.dumps, e[k]))


def test_daemon_reads_vin_and_brand_from_the_last_fingerprint(tmp_path):
  params = FakeParams({"CarParamsPersistent": car_params_bytes()})
  d = epsflashd.Daemon(params=params, sm=FakeSM(), transport_factory=Recorder, store_root=str(tmp_path), patch_dirs=())
  assert d.vin() == VIN and d.brand() == "mazda"
  assert d.store().unit_dir.endswith(VIN)


def test_daemon_starts_before_any_fingerprint(tmp_path):
  # a fresh install: no CarParamsPersistent yet. main()'s first steps must not raise (on the device they did:
  # UnknownKeyName CarVin, a crash loop, and the page stuck on "reading")
  params = FakeParams()
  d = epsflashd.Daemon(params=params, sm=FakeSM(), transport_factory=Recorder, store_root=str(tmp_path), patch_dirs=())
  assert d.vin() is None and d.brand() is None
  assert d.store().unit_dir.endswith("unknown-vin")
  epsflashd.interrupted(d.store().journal())
  d.step()
  params.put("EpsFlashStatus", d.snapshot())


def test_every_param_the_flasher_names_is_declared():
  import re
  from pathlib import Path
  root = Path(epsflashd.__file__).resolve().parent
  ui = root.parents[2] / "selfdrive" / "ui" / "sunnypilot" / "mici" / "layouts" / "eps_flash.py"
  names = set()
  for f in [*root.glob("*.py"), ui]:
    names |= set(re.findall(r'params\.(?:get|get_bool|put|put_bool|remove)\("(\w+)"', f.read_text()))
  names |= {epsflashd.COMMAND, epsflashd.STATUS, epsflashd.SESSION, epsflashd.LOCK, epsflashd.LISTEN, epsflashd.PAGE}
  assert names and names <= DECLARED_KEYS, names - DECLARED_KEYS


# ------------------------------------------------------------------ reads are passive, keys, errors, staleness

ANGLE_RELEASE = {"name": "angle 0A target", "build": 10, "cal_id": 62066, "result_sha256": "ab" * 32,
                 "result_f188": "KSD5+3210X+C+00"}


def _no_programming(monkeypatch):
  """Any step that enters the programming session, sends a key or loads a driver fails the test."""
  def boom(*a, **k):
    raise AssertionError("a page read entered programming")
  for name in ("enter_programming", "enter_programming_boot", "unlock", "load_driver"):
    monkeypatch.setattr(U.EpsFlasher, name, boom)
  monkeypatch.setattr(S, "crc_entries", boom)


class TestPassiveRead:
  @pytest.mark.parametrize("ident,recognized", [
    ({"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "build": 10, "cal_id": 62066}, True),
    ({"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "build": 10, "cal_id": 1}, False),
    ({"where": "app", "f188": "KSD5+3210X+C+00", "modified": True}, False),          # no IDENT heard
    ({"where": "app", "f188": "KSD5+3210X+Z+00", "modified": True, "build": 10, "cal_id": 62066}, False),
  ])
  def test_a_modified_unit_is_recognized_by_what_it_broadcasts(self, monkeypatch, ident, recognized):
    _no_programming(monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(ident))
    monkeypatch.setattr(S, "load_releases", lambda path=S.RELEASES: [ANGLE_RELEASE])
    got = S.identify_known(SimpleNamespace(store=SimpleNamespace(journal=lambda: None, blocked=lambda: None), patches=[]))
    assert got["recognized"] is recognized and got["verified"] is False
    st = {"identity": got, "gates_erase": [], "gates_backup": [], "offers": {"restore": True}}
    assert view.firmware(st) == ("angle" if recognized else "unknown")

  DONE_FLASH = {"direction": "flash", "phase": "done", "target_f188": "KSD5+3210X+C+00",
                "target_sha256": ANGLE_RELEASE["result_sha256"]}

  @pytest.mark.parametrize("journal,recognized", [
    (DONE_FLASH, True),                                                     # a tester's car after its install
    ({**DONE_FLASH, "direction": "update"}, True),
    ({**DONE_FLASH, "phase": "erased"}, False),                             # never finished
    ({**DONE_FLASH, "phase": "written"}, False),                            # the page's check proves it (check_running)
    ({**DONE_FLASH, "direction": "repair_old"}, True),
    ({**DONE_FLASH, "phase": "releasing", "held_sha256": ANGLE_RELEASE["result_sha256"], "target_sha256": "11" * 32}, True),
    ({**DONE_FLASH, "phase": "released", "held_sha256": "11" * 32}, False),
    ({**DONE_FLASH, "direction": "restore"}, False),
    ({**DONE_FLASH, "target_sha256": "00" * 32}, False),                    # not a released image
    ({**DONE_FLASH, "target_f188": "KSD5+3210X+Z+00"}, False),              # the unit reports another F188
    # an update stopped before any erase (the owner's car, 2026-12-15): the unit holds the source it checked
    ({"direction": "update", "phase": "aborted before erase", "erased_blocks": [], "target_sha256": "11" * 32,
      "source_sha256": ANGLE_RELEASE["result_sha256"]}, True),
    ({"direction": "update", "phase": "aborted after erase", "erased_blocks": ["0x50000"], "target_sha256": "11" * 32,
      "source_sha256": ANGLE_RELEASE["result_sha256"]}, False),
    (None, False),
  ])
  def test_a_silent_unit_is_recognized_by_its_own_finished_flash(self, monkeypatch, journal, recognized):
    # the EPS sends 0x6B3 only while openpilot steers it by angle: parked it is silent
    _no_programming(monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: {"where": "app", "f188": "KSD5+3210X+C+00",
                                                                  "modified": True})
    monkeypatch.setattr(S, "load_releases", lambda path=S.RELEASES: [ANGLE_RELEASE])
    got = S.identify_known(SimpleNamespace(store=SimpleNamespace(journal=lambda: journal, blocked=lambda: None), patches=[]))
    assert got["recognized"] is recognized and got["verified"] is False
    st = {"identity": got, "gates_erase": [], "gates_backup": [], "offers": {"restore": True}}
    assert view.firmware(st) == ("angle" if recognized else "unknown")
    if recognized:
      assert got["recognized_by"] == "journal" and got["build"] == ANGLE_RELEASE["build"]
      assert view.status(st) == ("Angle firmware", "build 0A")

  def test_the_page_read_never_enters_programming(self, tmp_path, monkeypatch):
    _no_programming(monkeypatch)
    d, _ = daemon(tmp_path, monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: {"where": "app", "f188": "KSD5+3210X+C+00",
                                                                  "modified": True, "build": 10, "cal_id": 62066})
    monkeypatch.setattr(S, "load_releases", lambda path=S.RELEASES: [ANGLE_RELEASE])
    d.handle({"cmd": "identify"})
    wait(d)
    assert d.result["ok"] and d.identity["recognized"]

  def test_offers_trust_a_recognized_unit(self, tmp_path, stock, m1):
    p = [("p", P.make(stock, m1, "x"))]
    ident = {**APP_M1, "verified": False, "recognized": True}
    assert S.offers(ident, store_with_backup(tmp_path, stock), p, hardware=False)["restore"]
    assert not S.offers({**ident, "recognized": False}, store_with_backup(tmp_path, stock), p, hardware=False)["restore"]


class _FakeFlasher:
  def __init__(self, *a, **k):
    self.calls = []
    self.uds = SimpleNamespace(keepalive_on=False)

  def identify(self):
    self.calls.append("identify")
    return "app", None

  def read_did(self, did):
    return b"\x01"

  def enter_programming(self):
    self.calls.append("10 02")

  def check_boot(self):
    self.calls.append("check")

  def unlock(self):
    self.calls.append("27")
    raise U.NegativeResponse(0x27, 0x35)


def test_a_failed_check_still_leaves_programming(tmp_path, monkeypatch, stock):
  made = []
  monkeypatch.setattr(U, "EpsFlasher", lambda *a, **k: made.append(_FakeFlasher()) or made[-1])
  left = []
  monkeypatch.setattr(S, "_leave_programming", lambda ctx, f: left.append(f))
  monkeypatch.setattr(S.V, "use_image", lambda img: None)     # the test image has no real boot block
  ctx = ctx_for(tmp_path, Recorder())
  with pytest.raises(U.NegativeResponse):
    S.crc_entries(ctx, stock)
  assert made[0].calls == ["identify", "10 02", "check", "27"] and left == [made[0]]


class TestKeyRefusal:
  def test_the_reason_is_taken_from_the_exception_never_from_its_text(self):
    no = U.NegativeResponse
    assert [S.reason_of(no(0x27, n)) for n in (0x35, 0x36, 0x37, 0x22)] == ["key"] * 3 + [None]
    assert S.reason_of(no(0x10, 0x22)) == "programming" and S.reason_of(no(0x10, 0x31)) is None and S.reason_of(None) is None
    wrapped = S.Abort("whatever")
    wrapped.__cause__ = no(0x27, 0x35)
    assert S.reason_of(wrapped) == "key" and S.reason_of(S.Abort("NRC 0x35 to SID 0x27")) is None
    assert S.reason_of(OSError(30, "Read-only file system")) == "storage" and S.reason_of(TimeoutError()) is None

  def test_one_refusal_blocks_every_key_until_the_car_was_off(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    runs = []

    def refused(ctx, step, resume=False):
      runs.append(step)
      raise U.NegativeResponse(0x27, 0x35)
    monkeypatch.setattr(S, "run_flash", refused)
    monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "flash")
    d.handle({"cmd": "install"})
    wait(d)
    assert runs == ["flash"] and d.result["reason"] == "key"
    snap = d.snapshot()
    assert snap["key_refused"] and view.status(snap) == ("Key refused", "Ignition off for 10 min, then try again.")
    assert any("key refused" in g for g in snap["gates_erase"]) and not any("key" in g for g in snap["gates_backup"])
    assert view.buttons(snap) and all(not enabled for a, enabled in view.buttons(snap) if a != "log")
    # a second try sends nothing
    sent = []
    d.transport_factory = lambda: sent.append(1) or Recorder()
    d.handle({"cmd": "install"})
    wait(d)
    assert runs == ["flash"] and sent == [] and not d.result["ok"]
    # ignition on: kept; off for 10 minutes: cleared
    d.step()
    assert d.key_refused() is not None
    d.sm.p = {**OK_PANDA, "ignition": False}
    d.step()
    d.watch.off_since -= epsflashd.KEY_REST_S + 1
    d.step()
    assert d.key_refused() is None

  def test_an_old_refusal_expires(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    d.store().set_key_refusal({"nrc": 0x35, "wall": time.time() - epsflashd.KEY_REFUSAL_MAX_AGE_S - 1})  # noqa: TID251
    d.step()
    assert d.key_refused() is None

  @pytest.mark.parametrize("what", ["good file", "garbage", "folder", "no rights", "read-only directory", "error on delete"])
  def test_the_wait_ends_whatever_the_disk_does(self, tmp_path, monkeypatch, what):
    """The review's test_k. Until the car was off for 10 minutes anything of that name counts as a refused key; then it is over, once, and
    the loop takes commands before, at and after it."""
    d, params = daemon(tmp_path, monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    told = []
    monkeypatch.setattr(epsflashd.cloudlog, "warning", told.append)
    monkeypatch.setattr(epsflashd.cloudlog, "exception", lambda m: told.append("EXCEPTION " + m))
    st = d.store()
    path, folder = st.key_refusal_path, st.unit_dir
    if what == "folder":
      os.makedirs(os.path.join(path, "x"))
    elif what in ("garbage", "no rights"):
      with open(path, "w") as f:
        f.write("{")
      os.chmod(path, 0 if what == "no rights" else 0o600)
    else:
      st.set_key_refusal({"nrc": 0x35, "wall": time.time()})  # noqa: TID251
    if what == "read-only directory":
      os.chmod(folder, 0o555)
    if what == "error on delete":
      def broken(*a):
        raise OSError(5, "Input/output error")
      monkeypatch.setattr(S.os, "remove", broken)
      monkeypatch.setattr(S.os, "rename", broken)

    def tap(n):
      params.put(epsflashd.COMMAND, {"cmd": "identify", "id": n, **page.stamp()})
      epsflashd.tick(d, True)
      wait(d)
      assert params.get(epsflashd.COMMAND) is None and d.last_cmd_id == n and d.error is None and "error" in params.get(epsflashd.STATUS)
      return params.get(epsflashd.STATUS)["key_refused"]
    try:
      assert tap(1) and tap(2) and not told
      monkeypatch.setattr(d.watch, "off_s", lambda now: epsflashd.KEY_REST_S + 1)
      assert [tap(n) for n in range(3, 8)] == [False] * 5 and d.key_refused() is None
      assert len(told) == 1 and "key refusal cleared (car off)" in told[0]
      kept = what in ("read-only directory", "error on delete")
      assert ("not counted again in this run" in told[0]) is kept and os.path.lexists(path) is kept
      assert ("moved away" in told[0]) is (what == "folder") is os.path.isdir(path + ".old1")
      # the next refusal counts again, saved or not
      monkeypatch.setattr(d.watch, "off_s", lambda now: None)
      d.store().set_key_refusal({"nrc": 0x36, "wall": time.time()})  # noqa: TID251
      assert d.key_refused()["nrc"] == 0x36 and tap(9)
    finally:
      os.chmod(folder, 0o755)

  @pytest.mark.parametrize("what", ["the unit's folder is a file", "dumps is a file", "no right to the unit's folder", "no right to the patches",
                                    "the flush fails"])
  def test_a_disk_that_fails_on_every_pass_leaves_the_commands_working(self, tmp_path, monkeypatch, what):
    d, params = daemon(tmp_path, monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    told = []
    monkeypatch.setattr(epsflashd.cloudlog, "exception", told.append)
    folder, locked = d.store().unit_dir, None
    if "file" in what:
      gone = folder if "unit" in what else os.path.join(folder, "dumps")
      shutil.rmtree(gone)
      open(gone, "w").close()
    elif "right" in what:
      locked = folder if "unit" in what else str(tmp_path / "locked")
      os.makedirs(locked, exist_ok=True)
      if "patches" in what:
        d.patch_dirs = (locked, *d.patch_dirs)
      os.chmod(locked, 0)
    else:
      def flush(self):
        raise OSError(5, "Input/output error")
      monkeypatch.setattr(S.Store, "flush", flush)
    try:
      for n in range(1, 5):
        d.flush_at = 0.0
        params.put(epsflashd.COMMAND, {"cmd": "identify", "id": n, **page.stamp()})
        epsflashd.tick(d, True)
        wait(d)
        st = params.get(epsflashd.STATUS)
        assert params.get(epsflashd.COMMAND) is None and d.last_cmd_id == n and d.error is None and "offers" in st, (n, st)
        assert d.result["ok"] and d.identity["where"] == "app"
      assert [t for t in told if "car.log" not in t] == (["epsflashd flush"] if "flush" in what else [])      # said once; the car log is no loop
    finally:
      if locked is not None:
        os.chmod(locked, 0o755)

  def test_programming_refused_says_what_to_try(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))

    def refused(ctx, step, resume=False):
      raise U.NegativeResponse(0x10, 0x22)
    monkeypatch.setattr(S, "run_flash", refused)
    monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "flash")
    d.handle({"cmd": "install"})
    wait(d)
    assert d.result["reason"] == "programming" and d.key_refused() is None
    assert view.status(d.snapshot())[0] == "EPS not ready"
    # nothing seen of a rest: how to get the EPS ready
    assert view.card(d.snapshot()) == view.Card("eps not ready", "", None, "Press START once for ignition off. Wait 4 min.")

  def test_a_refusal_logs_its_context_and_names_the_ignition_cycle(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch, rpm=800.0)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    monkeypatch.setattr(S, "refusal_context", lambda ctx: {"eps_session": "default", "eps_volts": 12.0})

    def refused(ctx, step, resume=False):
      raise U.NegativeResponse(0x10, 0x22)
    monkeypatch.setattr(S, "run_flash", refused)
    monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "flash")
    d.update()                       # the engine runs this ignition cycle
    d.sm.rpm = 0.75
    d.update()                       # then is switched off, the ignition stays on
    assert d.engine() is False and d.watch.engine_ran
    d.handle({"cmd": "install"})
    wait(d)
    ctx = d.result["context"]
    assert ctx["engine_ran_this_cycle"] and ctx["engine"] is False and ctx["eps_volts"] == 12.0
    assert ctx["ignition_on_s"] is not None and ctx["battery_min_v"] == 13.6
    assert any("refusal context" in line for line in d.status.snapshot()["lines"])
    assert view.status(d.snapshot()) == ("EPS not ready", "Engine off 4 min, then ignition off and on.")
    # an ignition cycle forgets the engine
    d.sm.p = {**OK_PANDA, "ignition": False}
    d.update()
    assert not d.watch.engine_ran


def test_no_backup_or_erase_before_the_car_was_read(tmp_path):
  params = FakeParams()
  d = epsflashd.Daemon(params=params, sm=FakeSM(), transport_factory=Recorder, store_root=str(tmp_path), patch_dirs=())
  sent = []
  d.transport_factory = lambda: sent.append(1) or Recorder()
  d.handle({"cmd": "backup"})
  wait(d)
  assert sent == [] and d.result["reason"] == "vin"
  assert any("car not read" in g for g in d.gates(S.VOLTAGE_BACKUP_MV))
  assert view.gate_text(d.gates(S.VOLTAGE_BACKUP_MV)).startswith("Start the car once")


def test_a_car_without_a_vin_is_filed_under_the_dongle_id(tmp_path):
  # a fingerprint ran, but the car never answered the VIN request (carVin all zeros)
  params = FakeParams({"CarParamsPersistent": car_params_bytes(vin="0" * 17), "DongleId": "3663f4e4a6e9e177"})
  d = epsflashd.Daemon(params=params, sm=FakeSM(), transport_factory=Recorder, store_root=str(tmp_path), patch_dirs=())
  assert d.vin_known()
  assert d.store().unit_dir.endswith("dongle-3663f4e4a6e9e177")
  assert not any("car not read" in g for g in d.gates(S.VOLTAGE_BACKUP_MV))


def test_unit_key():
  assert S.unit_key(VIN, "abc123") == VIN
  assert S.unit_key("0" * 17, "abc123") == "dongle-abc123"
  assert S.unit_key("", None) == "unknown-vin"
  assert S.unit_key("0" * 17, "") == "unknown-vin"


class TestLoop:
  def test_an_error_is_published_and_the_loop_lives(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)

    def bad():
      raise RuntimeError("boom")
    monkeypatch.setattr(d, "update", bad)
    epsflashd.tick(d, publish=True)
    st = params.get(epsflashd.STATUS)
    assert st["error"] == "RuntimeError: boom" and isinstance(st["t"], float)
    assert view.status(st) == ("Flasher error", "RuntimeError: boom")
    monkeypatch.undo()

  def test_a_failing_snapshot_still_publishes(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)

    def bad():
      raise ValueError("bad json")
    monkeypatch.setattr(d, "snapshot", bad)
    epsflashd.tick(d, publish=True)
    assert params.get(epsflashd.STATUS)["error"] == "ValueError: bad json"

  def test_start_clears_a_stale_session(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)
    params.put_bool(epsflashd.SESSION, True)
    epsflashd.start(d)
    assert params.get_bool(epsflashd.SESSION) is False


class TestStale:
  def test_no_status_after_the_grace_is_a_dead_flasher(self):
    assert not view.stale(None, now=10.0, opened=8.0)
    assert view.stale(None, now=10.0 + view.START_GRACE_S, opened=10.0 - 0.1)
    assert view.status(None, True) == ("Flasher not running", "Restart the comma.")

  def test_an_old_status_is_a_dead_flasher(self):
    assert not view.stale({"t": 100.0}, now=101.0, opened=0.0)
    assert view.stale({"t": 100.0}, now=100.0 + view.STALE_S + 0.1, opened=0.0)
    assert not view.stale({"state": "idle"}, now=1e9, opened=0.0)      # an old daemon without "t"

  def test_the_daemon_stamps_its_status(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    t = d.snapshot()["t"]
    assert abs(time.monotonic() - t) < 1.0


def test_patches_are_parsed_once_until_they_change(tmp_path, monkeypatch, stock, m1):
  calls = []
  real = P.load

  def counting(path):
    calls.append(path)
    return real(path)
  monkeypatch.setattr(P, "load", counting)
  path = tmp_path / "p.json"
  path.write_text(json.dumps(P.make(stock, m1, "x")))
  a = S.load_patches((str(tmp_path),))
  b = S.load_patches((str(tmp_path),))
  assert len(calls) == 1 and a[0][1] is b[0][1]
  st = os.stat(path)
  os.utime(path, (st.st_atime + 5, st.st_mtime + 5))
  S.load_patches((str(tmp_path),))
  assert len(calls) == 2


def test_backup_reminder_until_install():
  st = {"identity": APP_STOCK, "gates_erase": [], "gates_backup": [], "backup": {"ts": "t"},
        "offers": {"backup": True, "flash": True}}
  assert view.status(st) == ("Stock firmware", "Copy the backup off the comma.")


def rest(d):
  """The car watch as after a rest and a clean ignition-on (the rest is TestCarWatch's)."""
  d.watch.engine_off_since = time.monotonic() - 2 * epsflashd.REST_S
  d.watch.on_engine_off_s, d.watch.engine_ran = epsflashd.REST_S, False


RUNNING_FROM_APP = "engine running: switch it off, then 4 min"


class TestEngine:
  def test_engine_state_from_engine_data_on_bus_0(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch, rpm=0.75)
    assert d.engine() is None                      # nothing read yet
    d.update()
    rest(d)
    assert d.engine() is False
    assert d.snapshot()["engine"] is False
    assert d.gates(S.VOLTAGE_ERASE_MV, keyed=True) == []
    d.sm.rpm = 720.0
    d.update()
    assert d.engine() is True
    assert d.snapshot()["gates_erase"] == [RUNNING_FROM_APP]
    assert d.snapshot()["gates_backup"] == []

  def test_a_stale_engine_reading_blocks_the_erase(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch, rpm=0.75)
    d.update()
    rest(d)
    d.rpm = (d.rpm[0] - epsflashd.ENGINE_FRESH_S - 0.1, d.rpm[1])
    assert d.engine() is None
    assert d.gates(S.VOLTAGE_ERASE_MV) == ["no engine signal yet"]

  def test_out_of_park_or_rolling_reads_as_driving(self, tmp_path, monkeypatch):
    import time as _time
    d, _ = daemon(tmp_path, monkeypatch, rpm=720.0)
    from openpilot.sunnypilot.system.race_probe.car import ENGINE_DATA, GEAR, GEAR_PARK
    now = _time.monotonic()
    car = d.car
    assert not car.driving(now) and d.snapshot()["drive"] is False
    car.update(now, GEAR, bytes([GEAR_PARK]) + bytes(7))
    assert not car.driving(now)
    car.update(now, GEAR, bytes([4]) + bytes(7))
    assert car.driving(now)
    car.update(now - epsflashd.DRIVE_FRESH_S - 1, GEAR, bytes([4]) + bytes(7))
    car.update(now, ENGINE_DATA, bytes([0x0B, 0xB8, 0x00, 0xFA]) + bytes(4))   # 750 rpm, 2.5 km/h
    assert car.driving(now), "a stale gear, but rolling"
    car.update(now, ENGINE_DATA, bytes([0x0B, 0xB8, 0, 0]) + bytes(4))
    assert not car.driving(now)

  def test_the_session_erase_check_asks_for_the_engine_off(self, tmp_path, monkeypatch):
    # session.py re-checks with ctx.gates(VOLTAGE_ERASE_MV) right before the erase: that is the engine-off check
    d, _ = daemon(tmp_path, monkeypatch, rpm=900.0)
    d.update()
    assert RUNNING_FROM_APP in d.gates(S.VOLTAGE_ERASE_MV)
    assert d.gates(S.VOLTAGE_BACKUP_MV) == []
    assert d.gates(S.VOLTAGE_BACKUP_FLOOR_MV, voltage_only=True) == []


class FakeUds:
  """Scripted answers by request; an int is an NRC."""
  def __init__(self, answers):
    self.answers, self.sent, self.keepalive_on = {k: list(v) for k, v in answers.items()}, [], False

  def request(self, req, p2_s=None, quiet=False, retries=0):
    self.sent.append(bytes(req))
    a = self.answers[bytes(req)].pop(0)
    if isinstance(a, int):
      raise U.NegativeResponse(req[0], a)
    return a


def flasher_with(uds):
  f = U.EpsFlasher.__new__(U.EpsFlasher)
  f.uds, f.on_event, f.log = uds, (lambda *a, **k: None), U.Log(None)
  f.tr = SimpleNamespace(sleep=lambda s: None, now=lambda: 0.0)
  return f


PROG_OK = bytes([0x50, 0x02, 0x00, 0x19, 0x01, 0xF4])


class TestProgrammingRetries:
  def test_a_direct_accept_needs_no_retry(self):
    u = FakeUds({b"\x10\x02": [PROG_OK]})
    flasher_with(u).enter_programming()
    assert u.sent == [b"\x10\x02"] and u.keepalive_on

  def test_refused_then_accepted_through_the_extended_session(self):
    u = FakeUds({b"\x10\x02": [0x22, PROG_OK], b"\x10\x03": [bytes([0x50, 0x03, 0, 0x19, 1, 0xF4])]})
    flasher_with(u).enter_programming()
    assert u.sent == [b"\x10\x02", b"\x10\x03", b"\x10\x02"] and u.keepalive_on

  def test_refused_every_time_sends_only_session_requests_and_keeps_the_first_reason(self):
    u = FakeUds({b"\x10\x02": [0x22, 0x22, 0x12], b"\x10\x03": [bytes([0x50, 0x03, 0, 0, 0, 0])],
                 b"\x10\x01": [bytes([0x50, 0x01, 0, 0, 0, 0])] * 2})
    with pytest.raises(U.NegativeResponse) as e:
      flasher_with(u).enter_programming()
    assert S.reason_of(e.value) == "programming"
    assert u.sent == [b"\x10\x02", b"\x10\x03", b"\x10\x02", b"\x10\x01", b"\x10\x02", b"\x10\x01"]
    assert all(r[0] == 0x10 for r in u.sent) and not u.keepalive_on      # never a key, never a download

  def test_another_refusal_is_not_retried(self):
    u = FakeUds({b"\x10\x02": [0x33]})
    with pytest.raises(U.NegativeResponse):
      flasher_with(u).enter_programming()
    assert u.sent == [b"\x10\x02"]


class TestRefusalContext:
  def _ctx(self, monkeypatch, answers):
    u = FakeUds(answers)
    monkeypatch.setattr(U, "Uds", lambda tr, log, **k: u)
    return SimpleNamespace(tr=None), u

  def test_reads_what_the_eps_measures_in_the_default_session(self, monkeypatch):
    ctx, u = self._ctx(monkeypatch, {b"\x22\xD1\x11": [b"\x62\xD1\x11\x7A"], b"\x22\xF4\x0C": [b"\x62\xF4\x0C\x00\x03"],
                                     b"\x22\xF4\x0D": [b"\x62\xF4\x0D\x00"]})
    assert S.refusal_context(ctx) == {"eps_session": "default", "eps_volts": 12.2, "eps_rpm": 0.75, "eps_kph": 0}
    assert all(r[0] == 0x22 for r in u.sent)

  def test_falls_back_to_the_extended_session_and_leaves_it(self, monkeypatch):
    ctx, u = self._ctx(monkeypatch, {
      b"\x22\xD1\x11": [0x31, b"\x62\xD1\x11\x8B"], b"\x22\xF4\x0C": [0x31, b"\x62\xF4\x0C\x0C\x80"],
      b"\x22\xF4\x0D": [0x31, b"\x62\xF4\x0D\x00"], b"\x10\x03": [b"\x50\x03\x00\x19\x01\xF4"],
      b"\x10\x01": [b"\x50\x01\x00\x19\x01\xF4"]})
    out = S.refusal_context(ctx)
    assert out["eps_session"] == "extended" and out["eps_volts"] == 13.9 and out["eps_rpm"] == 800.0
    assert u.sent[-1] == b"\x10\x01" and b"\x10\x02" not in u.sent and not any(r[0] == 0x27 for r in u.sent)


# ------------------------------------------------------------------ the car watch, the rest gates and the guided card

class TestCarWatch:
  """The rest: the ignition comes on with the engine off REST_S before it (advice: the EPS has the last word)."""
  def feed(self, w, t, ign, engine=False, frames=0, power_save=False):
    w.feed(t, ign, engine, frames, power_save)

  def test_off_then_on_after_the_rest_is_ready_at_once(self):
    log = []
    w = epsflashd.CarWatch(log.append)
    self.feed(w, 0, True, engine=True)
    assert w.engine_ran and not w.rested(0)
    self.feed(w, 1, False, power_save=True)           # car off: the engine stops with it
    self.feed(w, 1 + epsflashd.REST_S, True)
    assert w.rested(1 + epsflashd.REST_S) and not w.engine_ran
    assert log[-1] == f"ignition on, engine off {epsflashd.REST_S:.0f} s: rested"

  def test_an_early_ignition_needs_a_cycle(self):
    # the owner's car, 2026-12-15: on 14 s after the stop, still refused at 159 s; off and on again later: accepted
    w = epsflashd.CarWatch()
    self.feed(w, 0, True, engine=True)
    self.feed(w, 1, False, power_save=True)
    self.feed(w, 15, True)
    assert w.rest_problem(15) == "wait"
    t = 1 + epsflashd.REST_S
    self.feed(w, t, True)
    assert not w.rested(t) and w.rest_problem(t) == "cycle"
    self.feed(w, t + 1, False, power_save=True)
    self.feed(w, t + 4, True)
    assert w.rested(t + 4) and w.rest_problem(t + 4) is None

  def test_no_history_counts_from_now(self):
    w = epsflashd.CarWatch()
    self.feed(w, 0, True)                             # ignition on, engine off, nothing known before
    assert not w.rested(0) and w.engine_off_s(0) == 0
    self.feed(w, epsflashd.REST_S, True)
    assert w.rest_problem(epsflashd.REST_S) == "unknown"     # its ignition-on unseen: the EPS may well be ready

  def test_the_engine_starting_spends_the_rest(self):
    w = epsflashd.CarWatch()
    self.feed(w, 0, False)
    self.feed(w, epsflashd.REST_S, True)
    assert w.rested(epsflashd.REST_S)
    self.feed(w, epsflashd.REST_S + 1, True, engine=True)
    assert not w.rested(epsflashd.REST_S + 1) and w.engine_ran
    self.feed(w, epsflashd.REST_S + 2, True, engine=None)     # a stale engine signal is not a stop
    assert w.engine_on

  def test_the_bus_going_quiet_ends_the_wait_early(self):
    log = []
    w = epsflashd.CarWatch(log.append)
    self.feed(w, 0, True, engine=True)
    self.feed(w, 1, False, frames=40)
    for t in range(2, 30):
      self.feed(w, t, False, frames=40 if t < 20 else 0)
    assert w.bus() == "asleep" and w.quiet_after_s == 18 and "bus quiet 18 s after off" in log
    self.feed(w, 41, True)
    assert w.rested(41)

  def test_the_bus_reads_awake_while_frames_come(self):
    w = epsflashd.CarWatch()
    self.feed(w, 0, False, frames=10)
    self.feed(w, 1, False, frames=10)
    assert w.bus() == "awake"

  def test_an_unwatched_bus_is_never_called_quiet(self):
    w = epsflashd.CarWatch()
    self.feed(w, 0, False, power_save=True)
    for t in range(1, 60):
      self.feed(w, t, False, power_save=True)
    assert w.quiet_after_s is None and w.bus() == "unknown"


class TestCarWatchRecord:
  """The car watch across a restart of epsflashd (leaving the page goes onroad) or of the comma (car_watch.json)."""
  W0 = 1_800_000_000.0     # wall clock at the first comma's boot

  def watch(self, tmp_path, boot_wall, log=None):
    return epsflashd.CarWatch(log.append if log is not None else None, path=str(tmp_path / epsflashd.WATCH_FILE),
                              wall_offset=boot_wall)

  def test_a_comma_shut_down_during_the_rest_keeps_it(self, tmp_path):
    w = self.watch(tmp_path, self.W0)
    w.feed(90, True, True, 0, True)
    w.feed(100, False, False, 0, True)        # car off at boot + 100 s
    w.feed(130, False, False, 0, True)        # then the comma shuts down (battery under 11.8 V)
    # START twice 200 s after the car went off: the panda boots the comma, the flasher starts 40 s later
    log = []
    w2 = self.watch(tmp_path, self.W0 + 300, log)
    w2.feed(40, True, False, 0, True)
    assert w2.engine_off_s(40) == 240 and w2.on_engine_off_s == 200
    assert w2.rested(40) is (200 >= epsflashd.REST_S) and "comma booted" in log[0]

  def test_leaving_the_page_keeps_the_ignition_cycle(self, tmp_path):
    # the page left with the ignition on: onroad, the flasher killed; back on the page 20 s later
    w = self.watch(tmp_path, self.W0)
    w.feed(0, False, False, 0, True)
    t = epsflashd.REST_S + 10
    w.feed(t, True, False, 0, True)           # a good ignition-on
    assert w.rested(t)
    w2 = self.watch(tmp_path, self.W0)
    w2.feed(t + 20, True, False, 0, True)
    assert w2.rested(t + 20) and w2.engine_off_s(t + 20) == t + 20

  def test_a_long_gap_counts_from_now(self, tmp_path):
    w = self.watch(tmp_path, self.W0)
    w.feed(0, True, False, 0, True)
    gap = epsflashd.WATCH_GAP_S + 5
    w2 = self.watch(tmp_path, self.W0)
    w2.feed(gap, True, False, 0, True)
    assert w2.engine_off_s(gap) == 0 and not w2.rested(gap)

  def test_a_late_start_after_the_boot_counts_from_now(self, tmp_path):
    # the comma booted on the ignition but the flasher came up later (onroad until the page): maybe driven
    w = self.watch(tmp_path, self.W0)
    w.feed(100, False, False, 0, True)
    w2 = self.watch(tmp_path, self.W0 + 1000)
    t = epsflashd.BOOT_RESUME_S + 1
    w2.feed(t, True, False, 0, True)
    assert w2.engine_off_s(t) == 0

  def test_a_running_engine_in_the_record_counts_from_the_boot(self, tmp_path):
    w = self.watch(tmp_path, self.W0)
    w.feed(100, True, True, 0, True)
    w2 = self.watch(tmp_path, self.W0 + 200)
    w2.feed(30, True, False, 0, True)
    assert w2.engine_off_s(30) == 30

  def test_a_moved_clock_trusts_nothing(self, tmp_path):
    w = self.watch(tmp_path, self.W0)
    w.feed(100, False, False, 0, True)
    w2 = self.watch(tmp_path, self.W0 - 10_000)            # wall clock went backwards
    w2.feed(40, True, False, 0, True)
    assert w2.engine_off_s(40) == 0

  def test_no_record_and_a_bad_record(self, tmp_path):
    (tmp_path / epsflashd.WATCH_FILE).write_text("not json")
    w = self.watch(tmp_path, self.W0)
    w.feed(0, True, False, 0, True)
    assert w.engine_off_s(0) == 0


class TestRestGates:
  def test_the_rest_is_advice_the_eps_decides(self):
    # a rest not seen never blocks: the EPS accepts or refuses 10 02 itself, and a refusal changes nothing
    for rest in (None, "wait", "cycle", "running"):
      assert gates(engine=False, engine_need="off", rest=rest) == []
    assert gates(engine=True, engine_need="off", rest="running") == ["engine running: switch it off, then 4 min"]

  def test_a_recovery_from_the_boot_skips_them(self):
    assert gates(engine=True, engine_need="off", rest="") == ["engine running: switch the engine off"]

  def test_the_daemon_never_blocks_on_the_rest(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    d.update()
    d.identity = dict(APP_STOCK)
    assert d.watch.rest_problem(time.monotonic()) == "unknown"       # nothing known: the ignition-on unseen
    assert d.gates(S.VOLTAGE_ERASE_MV) == []

  def test_listen_follows_the_page_and_events_reach_car_log(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch)
    d.update()
    assert not params.get_bool(epsflashd.LISTEN)
    params.put(epsflashd.PAGE, time.monotonic())
    d.update()
    assert params.get_bool(epsflashd.LISTEN)
    params.put(epsflashd.PAGE, time.monotonic() - 10)
    d.update()
    assert not params.get_bool(epsflashd.LISTEN)
    with open(os.path.join(d.store().logs, "car.log")) as f:
      assert "watching: ignition on, engine off from now" in f.read()
    assert d.snapshot()["car"]["ignition"] is True

  def test_the_watch_listens_without_the_page_while_the_rest_is_unknown(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch, panda={**OK_PANDA, "ignition": False})
    monkeypatch.setattr(d, "panda", lambda: {**OK_PANDA, "ignition": False, "power_save": True, "rx0": 0})
    d.update()            # the first reading starts the watch; the next tick asks for the bus
    d.update()
    assert params.get_bool(epsflashd.LISTEN)


class TestBusProbe:
  """With the ignition off and no rest known, the bus is checked a slice of each minute without the page."""
  def test_a_slice_of_each_minute_until_the_bus_sleeps(self):
    log = []
    w = epsflashd.CarWatch(log.append)
    w.feed(0, False, False, 0, True)                  # a fresh start, the car off: nothing known
    assert w.wants_listen(0) and w.wants_listen(epsflashd.PROBE_LISTEN_S - 1)
    assert not w.wants_listen(epsflashd.PROBE_LISTEN_S)
    assert w.wants_listen(epsflashd.PROBE_EVERY_S)
    for t in range(1, 8):                             # a car parked a while: quiet at once
      w.feed(t, False, False, 0, False)
    assert w.quiet and w.rest_due(8) and not w.wants_listen(epsflashd.PROBE_EVERY_S)

  def test_no_probe_with_the_ignition_on_or_after_the_rest(self):
    w = epsflashd.CarWatch()
    w.feed(0, True, False, 0, True)
    assert not w.wants_listen(0)
    w = epsflashd.CarWatch()
    w.feed(0, False, False, 0, True)
    assert not w.wants_listen(epsflashd.REST_S + epsflashd.PROBE_EVERY_S * 4)


class TestUnknownRest:
  """An ignition-on before the watch began (a comma restart, an update) is neither early nor late: unknown."""
  def test_on_at_start_is_unknown_and_a_seen_edge_is_known(self):
    w = epsflashd.CarWatch()
    w.feed(0, True, False, 0, True)
    assert w.on_engine_off_s is None and w.rest_problem(0) == "unknown" and not w.rested(0)
    w.feed(1, False, False, 0, True)
    w.feed(2, True, False, 0, True)
    assert w.rest_problem(2) == "wait"

  def test_the_record_keeps_it(self, tmp_path):
    path = str(tmp_path / epsflashd.WATCH_FILE)
    w = epsflashd.CarWatch(path=path, wall_offset=1_800_000_000.0)
    w.feed(0, True, False, 0, True)
    w2 = epsflashd.CarWatch(path=path, wall_offset=1_800_000_000.0)
    w2.feed(10, True, False, 0, True)
    assert w2.rest_problem(10) == "unknown"

  def test_the_button_is_offered_at_once(self):
    v5 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "recognized": True, "build": 18,
          "result_sha256": "24c06ac3a230df0dc0bae04d8a3a9d646e0a591a7581f057142e5b1497a1595c"}
    car = {"ignition": True, "rested": False, "engine_ran": False, "engine_off_s": 10.0, "rest_s": 240.0}
    st = {"identity": v5, "gates_erase": [], "gates_backup": [], "engine": False,
          "offers": {"update": True, "update_to": 19}, "car": {**car, "rest": "unknown"}}
    c = view.card(st)
    assert (c.title, c.detail) == ("update", "Parked 4 min? Tap update.") and c.sub == view.angle_line(st)
    assert view.card({**st, "car": {**car, "rest": "wait"}}).title == "engine off"
    assert view.card(stock_ready(car={**car, "rest": "unknown"})) == \
      view.Card("install", "step 4 of 5", None, "Parked 4 min? Tap install.")


def test_the_page_names_releases_as_released():
  v5 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "recognized": True, "build": 18,
        "result_sha256": "24c06ac3a230df0dc0bae04d8a3a9d646e0a591a7581f057142e5b1497a1595c"}
  st = {"identity": v5, "gates_erase": [], "gates_backup": [],
        "offers": {"update": True, "update_to": 19,
                   "patch": {"result_sha256": "cedbe5c7e45751ba2728418f7c1aca81946921bae673f5edb8c6c5b306616df1"}}}
  assert view.status(st) == ("Angle firmware", "V5, update to V5.1")
  ours = {(r["build"], r["cal_id"]): r["name"] for r in S.load_releases()}
  assert [view.release_name(None, *p) for p in ours if p[0] >= 0x10] == ["V3", "V4", "V5", "V5.1", "V5.2", "V5.3", "V6"]
  assert view.release_name(None, 0x0A, 0xF272) is None          # before the numbering: "build 0A"
  assert [view.release_name(build=b) for b in range(0x10, 0x20)] == [None] * 16      # a build number alone names nothing


def test_the_battery_reading_never_equals_its_need():
  assert view.gate_text(["battery 11.29 V, need 11.3 V (charger on)"]) == \
    "Battery 11.29 V, needs 11.3 V. Charge the battery."
  assert view.gate_text(["battery 11.12 V, need 11.3 V (charger on)"]) == "Battery 11.1 V, needs 11.3 V. Charge the battery."


def test_a_stop_by_a_check_before_the_erase_says_which(tmp_path, monkeypatch):
  d, _ = daemon(tmp_path, monkeypatch)
  monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))

  def dipped(ctx, step, resume=False):
    ctx.status.set(stopped_by=["battery 11.29 V, need 11.3 V (charger on)"])
    raise S.Abort("stopped, nothing erased: not confirmed")
  monkeypatch.setattr(S, "run_flash", dipped)
  monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "flash")
  d.handle({"cmd": "install"})
  wait(d)
  assert d.result["reason"] == "gate"
  assert view.status(d.snapshot()) == ("Stopped", "Battery 11.29 V, needs 11.3 V. Charge the battery.")


class TestAutoRead:
  """The EPS answers only with the ignition on: with the page open, it is read again once the ignition is on."""

  def test_ignition_on_reads_the_eps_by_itself(self, tmp_path, monkeypatch):
    d, params = daemon(tmp_path, monkeypatch, panda={**OK_PANDA, "ignition": False})
    reads = []
    monkeypatch.setattr(d, "handle", lambda cmd: reads.append(cmd["cmd"]))
    params.put(epsflashd.PAGE, time.monotonic())
    d.identity = {"where": None}
    d.update()
    assert reads == []                                   # ignition off: the EPS cannot answer
    d.sm.p = OK_PANDA
    d.update()
    assert reads == []                                   # just on: the EPS still starting
    d.watch.on_since -= epsflashd.AUTO_READ_AFTER_S
    d.update()
    d.update()
    assert reads == ["identify"]                         # once
    d.auto_read_at -= epsflashd.AUTO_READ_EVERY_S
    d.update()
    assert reads == ["identify"] * 2                     # again while it gives no answer
    d.identity = dict(APP_M1)
    d.auto_read_at -= epsflashd.AUTO_READ_EVERY_S
    d.update()
    assert reads == ["identify"] * 2                     # answered: done

  def test_not_without_the_page(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    reads = []
    monkeypatch.setattr(d, "handle", lambda cmd: reads.append(cmd["cmd"]))
    d.update()
    d.watch.on_since -= epsflashd.AUTO_READ_AFTER_S
    d.update()
    assert reads == []

  def test_the_page_says_ignition_on_instead_of_an_error(self):
    off = {"identity": {"where": None}, "state": "failed", "action": "identify", "result": {"msg": "no answer"},
           "car": {"ignition": False}}
    assert view.status(off) == ("Ignition on", "Press START twice, no brake, to read the EPS.")
    assert view.status({**off, "identity": None, "car": {"ignition": True}})[0] == "Can't read EPS"


class TestGateText:
  def test_the_battery_goes_first_and_whole_sentences_only(self):
    gates = ["engine running: switch it off, then 4 min", "battery 11.40 V, need 11.5 V (charger on)"]
    assert view.gate_text(gates) == "Battery 11.4 V, needs 11.5 V. Charge the battery."
    assert view.gate_text(gates[:1]) == "Switch the engine off, then wait 4 min."
    assert view.gate_text(["onroad: going offroad", "ignition off"]) == \
      "Wait: going offroad. Press START twice, no brake, for ignition on."
    # a second sentence only where it fits the three lines
    assert view.gate_text(["ignition off", "no engine signal yet"]) == "Press START twice, no brake, for ignition on."
    assert view.gate_text(["ignition off", "no engine signal yet"], parts=1) == "Press START twice, no brake, for ignition on."


def stock_ready(**kw):
  st = {"identity": APP_STOCK, **GATES_OK, "backup": {"ts": "t"}, "offers": {"backup": True, "flash": True},
        "car": {"ignition": True, "rested": True, "engine_ran": False, "engine_off_s": 300.0, "rest_s": 240.0,
                "bus": "unknown", "off_s": None}, "engine": False}
  for k, v in kw.items():
    if k == "car":
      st["car"] = {**st["car"], **v}
    else:
      st[k] = v
  return st


class TestGuide:
  """The stock install path as the owner's five steps, on the download card."""

  def test_step_1_back_up_with_the_engine_running(self):
    st = {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True}}
    assert view.card(st) == view.Card("back up", "step 1 of 5", None, "Stay parked, engine on. About 10 min.")
    off = {**st, "gates_backup": ["engine off: start the engine (or a charger)"]}
    assert view.card(off) == view.Card("start engine", "step 1 of 5", None, "Start the engine and stay parked.")
    low = {**st, "gates_backup": ["battery 11.80 V, need 12.0 V (engine running or a charger)"]}
    assert view.card(low).tone == "warn"
    run = {"identity": APP_STOCK, "busy": True, "state": "running", "action": "backup", "pct": 62, "eta_s": 780}
    assert view.card(run) == view.Card("backing up", "step 1 of 5", 0.62, "62% | 13 min left", "busy")

  def test_step_2_car_off_counts_down(self):
    wait = {"rested": False, "engine_off_s": 37.0, "rest_s": 240.0}
    assert view.card(stock_ready(car={**wait, "ignition": False})) == \
      view.Card("engine off", "step 2 of 5", 37 / 240, "3:23 left. Keep the engine off.", "busy")
    # on now (the backup's engine, or on too soon): switch it off first
    assert view.card(stock_ready(car={**wait, "ignition": True})).detail == "Press START once for ignition off. Wait 4 min."
    low = stock_ready(car={**wait, "ignition": False}, battery_v=11.6)
    assert view.card(low).detail == "3:23 left. Charge the battery."
    assert view.card(stock_ready(engine=True, car={"rested": False, "engine_off_s": None})) == \
      view.Card("engine off", "step 2 of 5", None, "Switch the engine off. Wait 4 min.")

  def test_step_3_ignition_on_without_the_engine(self):
    st = stock_ready(car={"ignition": False, "rested": False, "engine_off_s": 241.0, "rest_s": 240.0})
    assert view.card(st) == view.Card("ignition on", "step 3 of 5", None, "Press START twice, no brake.")
    early = stock_ready(car={"ignition": True, "rested": False, "engine_off_s": 241.0, "rest_s": 240.0})
    assert view.card(early).title == "engine off"
    assert view.card(stock_ready()).title == "install"

  def test_step_4_install_then_step_5(self):
    assert view.card(stock_ready()) == view.Card("install", "step 4 of 5", None, "Tap install. About 1 min.")
    low = stock_ready(gates_erase=["battery 11.42 V, need 11.5 V (charger on)"], battery_v=11.42)
    assert view.card(low) == view.Card("install", "step 4 of 5", None, "Battery 11.4 V, needs 11.5 V. Charge the battery.",
                                       "warn")
    run = {"busy": True, "state": "running", "action": "install", "pct": 40}
    assert view.card(run) == view.Card("installing", "step 4 of 5", 0.4, "40% | keep the ignition on", "busy")
    assert view.card({"state": "done", "action": "install"}) == view.Card("installed", "step 5 of 5", None, "Ignition off and on to clear the dash.")

  def test_other_states_are_the_status_on_the_same_card(self):
    st = {"identity": BOOT, **GATES_OK, "journal": {"direction": "flash"}, "offers": {"resume": True}}
    assert view.card(st) == view.Card("flash unfinished", "", None, "No steering assist until it is finished.")
    assert view.card({"state": "failed", "action": "install"}).tone == "warn"
    assert view.card(None, is_stale=True) == view.Card("flasher not running", "", None, "Restart the comma.", "error")

  def test_the_backup_note_until_the_install(self):
    assert view.note(stock_ready()) == view.NOTE_BACKUP
    assert view.note({"identity": APP_M1, "backup": {"ts": "t"}}) is None

  def test_every_card_text_is_short(self):
    cards = [view.card(stock_ready(**kw)) for kw in (
      {}, {"car": {"rested": False}}, {"car": {"engine_ran": True}}, {"car": {"ignition": False, "off_s": 3.0, "bus": "awake"}},
      {"car": {"ignition": False, "off_s": 130.0}}, {"gates_erase": ["onroad: going offroad", "ignition off"]})]
    cards += [view.card({"busy": True, "state": "running", "action": a, "pct": 99, "eta_s": 3000})
              for a in ("backup", "install")]
    for c in cards:
      # the detail wraps under the step line (the mici test measures it)
      assert len(c.title) <= view.CARD_HEADER_MAX and len(c.detail) <= 2 * view.CARD_DETAIL_MAX, c


def test_bus_frames_come_from_the_panda_count_not_the_can_batch(tmp_path, monkeypatch):
  # epsflashd's can socket keeps only its latest batch (1 in 10 at its 10 Hz): the panda's own bus 0 count misses none
  d, _ = daemon(tmp_path, monkeypatch, panda={**OK_PANDA, "ignition": False})
  seen = []
  monkeypatch.setattr(d.watch, "feed", lambda now, ign, engine, frames, power_save: seen.append(frames))
  for rx in (100, 140, 140, 3):        # a wrap of the 32-bit count reads as the frames since
    monkeypatch.setattr(d, "panda", lambda rx=rx: {**OK_PANDA, "ignition": False, "power_save": False, "rx0": rx})
    d.update()
  assert seen == [0, 40, 0, (3 - 140) & 0xFFFFFFFF]


def test_a_write_drops_the_fingerprint_cache_so_the_new_eps_is_read(tmp_path, monkeypatch):
  # card reuses CarParamsCache's carFw until the comma restarts; the angle-mode toggle follows carFw
  d, params = daemon(tmp_path, monkeypatch)
  monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
  monkeypatch.setattr(S, "identify_known", lambda ctx, listen_s=0.0: dict(APP_M1))
  monkeypatch.setattr(S, "run_flash", lambda ctx, step, resume=False: {"target_f188": "KSD5+3210X+C+00"})
  monkeypatch.setattr(epsflashd, "resolve", lambda action, j, i: "flash" if action == "install" else action)
  params.put("CarParamsCache", b"old")
  d.handle({"cmd": "identify"})
  wait(d)
  assert params.get("CarParamsCache") == b"old"
  monkeypatch.setattr(S, "run_backup", lambda ctx: {"ts": "t", "code_is": "stock"})
  monkeypatch.setattr(S, "check_running", lambda ctx: {"image": "V5.2"})
  for cmd in ("install", "check", "backup"):       # the last two find what something else changed
    params.put("CarParamsCache", b"old")
    d.handle({"cmd": cmd})
    wait(d)
    assert d.result["ok"] and params.get("CarParamsCache") is None


def test_the_page_closes_when_the_car_leaves_park_but_never_under_a_job():
  from openpilot.sunnypilot.system.eps_flash import view as v
  assert v.running({"busy": True}) and not v.running({"busy": False})


# ------------------------------------------------------------------ V5.3 and the car's assist set

R9D_TEST_SHA256 = "d2d3180396b80f85f117b14e461095095f20240c14c88caac356e9fbbff42d2c"   # cal_target_r9d, set_mask 0x130


def _build_of(p: dict) -> int:
  return S._build(p)


def assist_ram(set_id=5, learn=0, cfg=0x123456, mode=1, off_a=None, off_b=None) -> dict:
  """The EPS RAM the backup reads for the assist set (session.ASSIST_LEARN, ASSIST_BLOCK), as the stock decode leaves it."""
  off_a = (set_id - 1) * 0x300 if off_a is None else off_a
  off_b = (set_id - 1) * 0x80 if off_b is None else off_b
  block = (cfg.to_bytes(4, "big") + set_id.to_bytes(4, "big") + bytes([mode, 0, 0, 0]) + off_a.to_bytes(4, "big") +
           bytes(4) + off_b.to_bytes(4, "big"))
  ram = {S.ASSIST_LEARN: learn}
  ram.update({S.ASSIST_BLOCK[0] + i: b for i, b in enumerate(block)})
  return ram


def v53_patches(stock, m1):
  return [("v53.json", P.make(stock, m1, "V5.3", build=0x15, cal_id=A.CAL_ID_R9G))]


def backup_with_set(tmp_path, stock, assist_set, why=None) -> S.Store:
  st = store_with_backup(tmp_path, stock)
  e = st.backups()[0]
  e["assist_set"] = assist_set
  if why is not None:
    e["assist_set_why"] = why
  S._write_json(st.backup_path, [e])
  return st


class TestAssistSet:
  @pytest.fixture(autouse=True)
  def released(self, monkeypatch):
    # these test V5.3's install gate itself: as after the release switch (TestReleaseSwitch has the gated state)
    monkeypatch.setattr(R, "V53_RELEASED", True)

  def test_the_allowed_list_is_the_receivers(self):
    # every set (owner, 2026-12-20): one constant, shared with the receiver
    assert S.A.V53_ALLOWED_SETS == A.V53_ALLOWED_SETS == tuple(range(1, 11))

  @pytest.mark.parametrize("set_id", range(1, 11))
  def test_backup_reads_and_records_the_set(self, tmp_path, monkeypatch, stock, set_id):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    f = FakeCcp(stock, ram=assist_ram(set_id))
    e = S.run_backup(ctx_for(tmp_path, f))
    assert e["assist_set"] == set_id and "assist_set_why" not in e
    assert f.cros[-1][0] == ccp.DISCONNECT
    # only reads were sent: SET_MTA, SHORT_UP and UPLOAD between CONNECT and DISCONNECT
    assert {c[0] for c in f.cros} <= {ccp.CONNECT, ccp.SET_MTA, ccp.SHORT_UP, ccp.UPLOAD, ccp.DISCONNECT}

  @pytest.mark.parametrize("kw,why", [({"learn": 1}, "config learn pending"), ({"cfg": 0xFFFFFF}, "configuration erased"),
                                      ({"mode": 0}, "set not decoded"), ({"set_id": 11}, "out of range"),
                                      ({"set_id": 0, "off_a": 0, "off_b": 0}, "out of range"), ({"off_a": 0x300}, "decode inconsistent")])
  def test_an_inconsistent_decode_is_unread(self, tmp_path, monkeypatch, stock, kw, why):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    e = S.run_backup(ctx_for(tmp_path, FakeCcp(stock, ram=assist_ram(**kw))))
    assert e["assist_set"] is None and why in e["assist_set_why"]

  def test_a_failed_set_read_still_backs_up_and_disconnects(self, tmp_path, monkeypatch, stock):
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: dict(APP_STOCK))
    f = FakeCcp(stock, ram=assist_ram(5))
    orig = f.send

    def send(arb, d):
      # no reply to any SET_MTA into RAM other than MTA0's read-back
      if d[0] == ccp.SET_MTA and int.from_bytes(d[4:8], "big") >= 0xFFF80000:
        f.cros.append(bytes(d))
        return
      orig(arb, d)
    f.send = send
    e = S.run_backup(ctx_for(tmp_path, f))
    assert e["assist_set"] is None and "read failed" in e["assist_set_why"] and e["code_is"] == "stock"
    assert f.cros[-1][0] == ccp.DISCONNECT

  @staticmethod
  def _past_the_check(tmp_path, ctx):
    """run_flash up to the image plan (stopped there): the lines it logged, and nothing sent."""
    def past(*a, **k):
      raise S.Abort("past the set check")
    import unittest.mock as mock
    with mock.patch.object(S, "plan_images", past), pytest.raises(S.Abort, match="past the set check"):
      S.run_flash(ctx, "flash")
    return ctx.status.snapshot()["lines"]

  @pytest.mark.parametrize("set_id", range(1, 11))
  def test_every_set_is_offered_v53_without_a_warning(self, tmp_path, stock, m1, set_id):
    st = backup_with_set(tmp_path, stock, set_id)
    pl = v53_patches(stock, m1)
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and S.v53_set_warning(st, pl[0][1]) is None
    r = Recorder()
    ctx = ctx_for(tmp_path, r, pl)
    ctx.store = st
    assert not any("assist set" in x for x in self._past_the_check(tmp_path, ctx)) and r.sent == []

  @pytest.mark.parametrize("store", ["no_set_field", "unread", "invalid"])
  def test_an_unread_or_invalid_set_warns_and_installs(self, tmp_path, stock, m1, store):
    st = (store_with_backup(tmp_path, stock) if store == "no_set_field" else
          backup_with_set(tmp_path, stock, None, "read failed") if store == "unread" else
          backup_with_set(tmp_path, stock, None, "set word 0xb out of range"))
    pl = v53_patches(stock, m1)
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and not o["why"].get("flash")
    r = Recorder()
    ctx = ctx_for(tmp_path, r, pl)
    ctx.store = st
    lines = self._past_the_check(tmp_path, ctx)
    assert [x for x in lines if "warning: assist set not read" in x], lines

  def test_the_update_is_offered_whatever_the_set(self, tmp_path, stock, m1, m1b):
    pl = [("a.json", P.make(stock, m1, "V5.2", build=0x14, cal_id=0xFA90)),
          ("b.json", P.make(stock, m1b, "V5.3", build=0x15, cal_id=A.CAL_ID_R9G))]
    held = {**APP_M1, "result_sha256": pl[0][1]["result_sha256"], "build": 0x14}
    for i, (s_, why) in enumerate(((2, None), (None, "read failed"), (8, None))):
      o = S.offers(held, backup_with_set(tmp_path / str(i), stock, s_, why), pl, hardware=False)
      assert o["update"] and o["update_to"] == 0x15

  def test_an_older_release_has_no_set_warning(self, tmp_path, stock, m1):
    st = backup_with_set(tmp_path, stock, None, "read failed")
    pl = [("p", P.make(stock, m1, "V5.2", build=0x14, cal_id=0xFA90))]
    assert S.v53_set_warning(st, pl[0][1]) is None
    o = S.offers(APP_STOCK, st, pl, hardware=False)
    assert o["flash"] and "assist_set" not in o

  def test_the_newest_read_set_counts(self, tmp_path, stock):
    st = backup_with_set(tmp_path, stock, 5)
    st.add_backup({"ts": "t2", "code": "c1.bin", "code_sha256": "x", "code_ok": True, "assist_set": None,
                   "assist_set_why": "read failed"})
    assert S.recorded_assist_set(st) == (5, "")

  def test_no_install_confirmation_for_the_set(self):
    # the flash-time refusal and its "install anyway" are gone: the daemon and the session take no such flag
    import inspect
    assert "set_unknown_ok" not in inspect.signature(S.run_flash).parameters
    assert not hasattr(S, "v53_set_gate") and not hasattr(epsflashd.Daemon, "set_unknown_ok")


# ------------------------------------------------------------------ the V5.3 release switch

REAL_STOCK = "a7cb3861d8477bf17005695272feeb0a875b9ddba7be82d2e68b6358f7d6528c"


def real_store(tmp_path, assist_set=5) -> S.Store:
  """A unit with a verified stock backup of the real stock image. The image is not in the repo: its file is taken as read."""
  st = S.Store(str(tmp_path), "VIN1")
  st._reads_back = lambda e: True
  st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": REAL_STOCK, "code_ok": True, "assist_set": assist_set})
  return st


class TestReleaseSwitch:
  @pytest.fixture
  def shipped(self):
    """The shipped patches with a V5.3 one: the frozen patches/angle_15_r9g.json, or before the freeze V5.2's runs under
    V5.3's build and name."""
    shipped = S.load_patches(S.PATCH_DIRS[:1])
    if any(p.get("build") == 0x15 for _, p in shipped):
      return shipped
    v52 = next(p for _, p in shipped if p.get("build") == 0x14)
    v53 = {**v52, "name": "V5.3", "build": 0x15, "cal_id": A.CAL_ID_R9G, "result_sha256": "53" * 32}
    return [*shipped, ("angle_15.json", v53)]

  def held(self, shipped, build):
    p = next(p for _, p in shipped if p.get("build") == build)
    return {**APP_M1, "result_sha256": p["result_sha256"], "build": build}

  def test_the_switch_is_off(self):
    from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EPS_UPDATE_TEXT
    assert R.V53_RELEASED is False and R.OFFERED_NAME == "V5.2" and "V5.2" in EPS_UPDATE_TEXT

  def test_gated_install_and_update_offer_v52(self, tmp_path, shipped):
    assert S.usable_patch(shipped, REAL_STOCK, hardware=True)[0][1]["name"] == "V5.2"
    o = S.offers(APP_STOCK, real_store(tmp_path), shipped, hardware=True)
    assert o["flash"] and o["patch"]["name"] == "V5.2"
    o = S.offers(self.held(shipped, 0x13), real_store(tmp_path / "b"), shipped, hardware=True)
    assert o["update"] and o["update_to"] == 0x14

  def test_gated_v53_unit_is_recognised_and_never_downgraded(self, tmp_path, shipped):
    # an EPS already on V5.3 (the owner's test car): restore offered, no "update" back to V5.2
    o = S.offers(self.held(shipped, 0x15), real_store(tmp_path), shipped, hardware=True)
    assert not o["update"] and o["why"]["update"] == "already the newest release" and o["restore"]

  def test_released_offers_v53_to_every_car(self, tmp_path, monkeypatch, shipped):
    monkeypatch.setattr(R, "V53_RELEASED", True)
    assert S.usable_patch(shipped, REAL_STOCK, hardware=True)[0][1]["name"] == "V5.3"
    o = S.offers(self.held(shipped, 0x14), real_store(tmp_path), shipped, hardware=True)
    assert o["update"] and o["update_to"] == 0x15
    for i, s_ in enumerate((3, None)):
      o = S.offers(APP_STOCK, real_store(tmp_path / str(i), assist_set=s_), shipped, hardware=True)
      assert o["flash"] and o["patch"]["name"] == "V5.3"


# ------------------------------------------------------------------ a refused erase, against a boot that answers

KIT = (0x30000, 0x40000, 0x50000)


class PlainSecrets:
  """No byte cipher, any key: what is tested is the order of things, not the boot's secrets."""
  enc_bytes = dec_bytes = staticmethod(bytes)
  key = staticmethod(lambda seed: seed)


PLAIN = PlainSecrets()
_report = functools.lru_cache(maxsize=256)(checksums.report)


class Crash(BaseException):
  """The comma dies here: nothing after it runs, no except Exception sees it."""


class FakeEps:
  """The unit at UDS level, as uds_flash's transport: flash content, "Writ", sessions, and per block what its next
  erases do. erases: {block: [outcome, ...]}, the last one repeats; "ok", "locked" (NRC 0x72, unchanged), "half" (NRC
  0x72, half erased), "cut" (half erased, the power fails). The byte cipher is left out (PLAIN)."""
  hardware = False

  def __init__(self, img: bytes):
    self.flash, self.writ, self.t = bytearray(img), False, 0.0
    self.erases: dict[int, list[str]] = {}
    self.tried: list[int] = []
    self.on_request = lambda req: None
    self.reset()

  def now(self):
    return self.t

  def sleep(self, s):
    self.t += s
    if s > 5.0:
      self.reset()          # S3: no request for 5 s ends the boot's session

  def reset(self):
    self.session, self.driver, self.xfer, self.fresh = 1, None, None, set()
    self.where = "boot" if self.writ or not self.valid() else "app"

  def valid(self):
    return self.flash[0xC000:0xC002] == b"\x48\x37" and self.flash[0x5FFFE:] == b"\xB7\xC8"

  def runs(self):
    """An application that starts: no "Writ", valid words, and its own checksums right (it hangs on a wrong one)."""
    return not self.writ and all(ok for *_, ok in checksums.report(bytes(self.flash)))

  def erase(self, a) -> bool:
    self.tried.append(a)
    todo = self.erases.get(a) or ["ok"]
    how = todo.pop(0) if len(todo) > 1 else todo[0]
    if how == "locked":
      return False
    self.flash[a:a + (0x10000 if how == "ok" else 0x8000)] = b"\xFF" * (0x10000 if how == "ok" else 0x8000)
    if how == "cut":
      self.reset()
      raise TimeoutError
    self.fresh.add(a)
    return how == "ok"

  def answer(self, req: bytes) -> bytes | None:
    self.on_request(req)
    try:
      return self._answer(req)
    except TimeoutError:
      return None

  def _answer(self, req):
    sid, sub = req[0], req[1:4]
    word = lambda k: int.from_bytes(req[k:k + 4], "big")  # noqa: E731
    if sid == 0x22:
      pn = V.part_number(self.flash).encode().ljust(24, b"\0") if self.where == "app" else U.BOOT_F188
      return b"\x62" + req[1:3] + {b"\xF1\x88": pn, b"\xF1\x11": U.APP_F111, b"\xF1\x70": U.BOOT_F170,
                                  b"\xD1\x00": bytes([self.session])}[req[1:3]]
    if sid == 0x3E:
      return b"\x7E\x00"
    if req == b"\x10\x02":
      self.where, self.session, self.driver, self.fresh = "boot", 2, None, set()
      return b"\x50\x02\x00\x19\x01\xF4"
    if req in (b"\x10\x01", b"\x11\x01"):
      self.reset()
      return bytes([sid + 0x40, 1])
    if sid == 0x27:
      return b"\x67\x01\0\0\0"
    if sid == 0x34:
      self.xfer = (word(3), bytearray())
      return b"\x74\x20\x04\x02"
    if sid == 0x36:
      self.xfer[1].extend(req[2:])
      return req[:2].replace(b"\x36", b"\x76", 1)
    if sid == 0x37:
      (a, d), self.xfer = self.xfer, None
      if a == V.DRIVER_ADDR:
        self.driver = V.driver_role(bytes(d))
      elif d:
        assert a in self.fresh, "a block is only written after its erase"
        self.flash[a:a + len(d)] = d
      return b"\x77" + V.crc16(bytes(d)).to_bytes(2, "big")
    if sub == b"\x01\x03\x01":
      return b"\x71\x01\x03\x01\x10" if self.driver != "guard" or self.erase(0x50000) else b"\x7F\x31\x22"
    if sub == b"\x01\xFF\x00":
      assert self.driver == "production"
      self.writ = True
      return b"\x71\x01\xFF\x00\x10" if self.erase(word(4)) else b"\x7F\x31\x72"
    if sub == b"\x01\xFF\x01":
      return b"\x71\x01\xFF\x01\x10" + V.crc16(bytes(self.flash[word(4):word(4) + word(8)])).to_bytes(2, "big")
    assert sub == b"\x01\x03\x04"
    self.writ = self.writ and not self.valid()
    return b"\x71\x01\x03\x04\x10" + (b"\x02" if self.valid() else b"\x01")


class FakeIsoTp:
  def __init__(self, tr, log, **kw):
    self.tr = tr

  def send(self, payload):
    self.r = self.tr.answer(bytes(payload))

  def recv(self, timeout_s):
    r, self.r = self.r, None
    self.tr.t += 0.01 if r else timeout_s
    return r


class Car:
  """A unit, the comma's daemon and its page. tap() is a button; the ignition is cycled before each. What the unit
  holds is named: "stock", "older", "old", "new" (releases of build 0x13, 0x14 and 0x15) or None."""

  def __init__(self, tmp_path, monkeypatch, start: str, released=True):
    monkeypatch.setattr(V, "use_image", lambda img: PLAIN)
    monkeypatch.setattr(V, "secrets", lambda: PLAIN)
    monkeypatch.setattr(checksums, "report", lambda img: _report(bytes(img)))
    monkeypatch.setattr(U, "IsoTp", FakeIsoTp)
    monkeypatch.setattr(R, "V53_RELEASED", released)
    b = bytearray(image(7))
    b[0x37F16:0x37F18], b[0x37ED6:0x37ED8] = b"\xE0C", b"\xE2-"
    b[0x4C000:0x4C200], b[0x51000:0x51100] = b"\xFF" * 0x200, b"\xFF" * 0x100      # blank in stock: the releases' code goes there
    for lo, hi in B1.CAVE:                # V6's windows too: all blank in the real stock image
      b[lo:hi] = b"\xFF" * (hi - lo)
    stock = checksums.fix(bytes(b))
    into = [(0x37ED7, b"+"), (0x48C00, b"\0\x04\xC0\0")]
    old = checksums.fix(patched(stock, [*into, (0x4C000, b"angle five two" * 8)]))
    older = checksums.fix(patched(stock, [*into, (0x4C000, b"angle five one" * 8)]))
    new = checksums.fix(patched(stock, [*into, (0x4C000, b"angle five three" * 8), (0x51000, b"cave" * 20)]))
    monkeypatch.setattr(S, "STOCK_SHA256", P.sha256(stock))
    monkeypatch.setattr(S, "STOCK_REST_SHA256", P.sha256(stock[:0x30000]))
    self.img = {"stock": stock, "older": older, "old": old, "new": new}
    self.patches = [P.make(stock, i, n, for_car=True, build=b, cal_id=cal) for n, i, b, cal in
                    (("older", older, 0x13, 0xFA90), ("old", old, 0x14, 0xFA90), ("new", new, 0x15, 0x6ADB))]
    monkeypatch.setattr(S, "load_releases", lambda path=S.RELEASES: [P.release_entry(p) for p in self.patches])
    (tmp_path / "patches").mkdir()
    for p in self.patches:
      (tmp_path / "patches" / f"{p['build']:02x}.json").write_text(json.dumps(p))
    self.tmp_path, self.monkeypatch = tmp_path, monkeypatch
    self.eps = FakeEps(self.img[start])
    self.boot_comma()
    st = self.d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(stock)
    st.add_backup({"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(stock), "code_ok": True, "assist_set": 5})
    if start != "stock":                  # parked, only the journal names the release
      st.set_journal({"direction": "flash", "phase": "done", "source_sha256": P.sha256(stock), "target_sha256": P.sha256(self.img[start]),
                      "target_f188": V.part_number(self.img[start])})

  def boot_comma(self):
    params = getattr(self, "d", None) and self.d.params
    self.d, _ = daemon(self.tmp_path, self.monkeypatch)
    self.d.params = params or self.d.params
    self.d.patch_dirs = (str(self.tmp_path / "patches"),)
    self.d.transport_factory = lambda: self.eps
    self.d.gates = lambda mv, **kw: []
    self.d.standstill = lambda: None
    epsflashd.start(self.d)

  def page(self):
    """The ignition off and on, the page opened: (title, line), the buttons."""
    self.eps.reset()
    self.d._run("identify")
    st = self.d.snapshot()
    return view.status(st), [b for b, _ in view.buttons(st) if b != "log"]

  def tap(self, button: str) -> bool:
    assert button in self.page()[1]
    try:
      self.d._run(button)
    except Crash:
      self.eps.on_request = lambda req: None
      self.boot_comma()
      return False
    return self.d.result["ok"]

  def held(self):
    return next((n for n, i in self.img.items() if i == bytes(self.eps.flash)), None) if self.eps.runs() else None

  def journal(self):
    return self.d.store().journal()

  def recover(self, button="restore_stock", tries=4) -> str | None:
    """Tap until the unit runs; what it holds then, or None after `tries`."""
    for _ in range(tries):
      offered = self.page()[1]
      if self.held() and self.eps.where == "app":
        break
      self.tap(button if button in offered else offered[0])
    return self.held()


START = {"install": "stock", "update": "old", "restore_stock": "new"}


class TestRefusedErase:
  """NRC 0x72 to an erase: the block is locked and unchanged, or its erase failed and changed it. Whatever is offered
  next must end on an image that runs, or, where a block never erases, in one clear message."""

  @pytest.fixture
  def car(self, tmp_path, monkeypatch):
    return lambda start, **kw: Car(tmp_path, monkeypatch, start, **kw)

  @pytest.mark.parametrize("action", START)
  @pytest.mark.parametrize("block", KIT)
  def test_an_erase_that_failed_half_way_is_tried_once_more(self, car, action, block):
    if (action, block) == ("update", 0x30000):
      pytest.skip("the releases share 0x30000: an update never erases it")
    c = car(START[action])
    c.eps.erases = {block: ["half", "ok"]}
    assert not c.tap(action)
    assert c.recover() in ("stock", START[action])
    # 0x50000 with its end words left goes through the guard driver first (review M1): one erase more
    assert c.eps.tried.count(block) == (3 if block == 0x50000 else 2) and not c.journal().get("locked")
    _, buttons = c.page()                 # and the unit is not left out in the cold: every way on is offered
    assert buttons == (["install"] if c.held() == "stock" else ["update", "restore_stock"] if c.held() == "old" else ["restore_stock"])

  @pytest.mark.parametrize("action", START)
  @pytest.mark.parametrize("block", KIT)
  def test_a_locked_block_is_never_tried_again_and_the_unit_keeps_its_image(self, car, action, block):
    if (action, block) == ("update", 0x30000):
      pytest.skip("the releases share 0x30000: an update never erases it")
    c = car(START[action])
    c.eps.erases = {block: ["locked"]}
    assert not c.tap(action)
    assert c.recover() == START[action]
    assert c.eps.tried.count(block) == 1
    assert c.page()[0][0] == {"install": "Stock firmware", "update": "V5.2 firmware", "restore_stock": "V5.3 firmware"}[action]
    # 0x50000 first: nothing was erased and another try is open; later: no more erases on this unit
    assert bool(c.journal().get("locked")) is (block != 0x50000)

  @pytest.mark.parametrize("action", ["install", "update"])
  @pytest.mark.parametrize("cut", KIT)
  @pytest.mark.parametrize("block", KIT)
  @pytest.mark.parametrize("how", ["locked", "half"])
  @pytest.mark.parametrize("then", ["finish", "restore_stock"])
  def test_a_refusal_after_a_cut(self, car, action, cut, block, how, then):
    c = car(START[action])
    if action == "update" and (cut == 0x30000 or (block == 0x30000 and then == "finish")):
      pytest.skip("the releases share 0x30000: an update never erases it")
    c.eps.erases = {cut: ["cut", "ok"]}
    assert not c.tap(action) and c.page()[1] == ["finish", "restore_stock"]
    c.eps.erases = {block: [how, "ok"]}
    assert not c.tap(then)
    assert c.recover() in c.img
    assert c.eps.tried.count(block) <= 4

  @pytest.mark.parametrize("written", KIT)
  @pytest.mark.parametrize("then", ["finish", "restore_stock"])
  @pytest.mark.parametrize("block", [0x40000, 0x50000])
  def test_a_block_that_already_holds_the_new_release_completes_it(self, car, written, then, block):
    # the comma dies once a block is written, then a block that may hold the new release's bytes refuses
    if written == 0x30000:
      pytest.skip("the releases share 0x30000: an update never writes it")
    c = car("old")

    def cut(req):
      if req[0] == 0x37 and c.eps.xfer[0] == written:
        c.eps._answer(req)
        raise Crash
    c.eps.on_request = cut
    assert not c.tap("update")
    c.eps.erases = {block: ["locked", "ok"]}
    assert not c.tap(then)
    assert c.recover() in (["new"] if written >= block else c.img)

  def test_restore_after_a_cut_update_keeps_the_release_that_ran(self, car):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"], 0x40000: ["locked"]}
    assert not c.tap("update")
    for _ in range(3):                    # the restore's own cuts must not lose it either
      c.eps.erases[0x50000] = ["cut", "ok"]
      assert not c.tap("restore_stock")
      assert c.journal()["prior_sha256"] == P.sha256(c.img["old"])
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x40000": 1}
    assert c.recover() == "old" and c.journal()["locked"]

  @pytest.mark.parametrize("action,block", [("install", 0x50000), ("update", 0x40000), ("restore_stock", 0x30000)])
  def test_a_block_that_never_erases_ends_in_one_message(self, car, action, block):
    c = car(START[action])
    c.eps.erases = {block: ["half"]}
    assert not c.tap(action)
    for n in range(2, 6):
      assert "stuck" not in c.journal() or n > S.MAX_REFUSALS
      c.boot_comma()                      # the count is the journal's, not the comma's
      assert not c.tap("restore_stock") and c.journal()["refused"][f"0x{block:05X}"] == n       # one try a tap
      final = ("No steering assist", f"Part {S.PART[block]} of the EPS will not erase. Send us the log.")
      assert (view.status(c.d.snapshot()) == final) is (c.page()[0] == final) is (n >= S.MAX_REFUSALS)
    c.eps.erases = {}                     # the message is final, the button is not
    assert c.page()[1] == ["restore_stock"] and c.recover() in c.img and not c.journal().get("locked")

  def test_another_block_refusing_during_the_repair(self, car):
    c = car("old")
    c.eps.erases = {0x40000: ["locked"], 0x30000: ["ok", "half", "ok"], 0x50000: ["ok", "half", "ok"]}
    assert not c.tap("restore_stock")                                     # 0x40000
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x40000": 1, "0x50000": 1}
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x30000": 1, "0x40000": 1, "0x50000": 1}
    assert c.tap("restore_stock") and c.held() == "old" and c.journal()["refused"] == {"0x40000": 1} and c.journal()["locked"]

  @pytest.mark.parametrize("bad", [0x30000, 0x50000])
  def test_an_unchanged_block_is_tried_again_only_when_no_image_does_without_it(self, car, bad):
    # stock in 0x30000 and the old release in 0x40000: no image is whole without erasing one of them
    c = car("old")
    c.eps.flash[0x30000:0x40000], c.eps.writ = c.img["stock"][0x30000:0x40000], True
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "source_sha256": P.sha256(c.img["old"]),
                             "target_sha256": P.sha256(c.img["stock"]), "erased_blocks": [], "lock_refusal": "first" if bad == 0x50000 else "later",
                             "refused": {f"0x{bad:05X}": 1}, "prior_sha256": P.sha256(c.img["old"])})
    c.eps.erases = {0x50000: ["locked", "ok"]} if bad == 0x50000 else {}
    if bad == 0x50000:
      assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x50000": 2} and c.page()[1] == ["restore_stock"]
    assert c.tap("restore_stock") and c.held() == "stock"
    assert c.eps.tried.count(0x30000) == 0 and c.journal()["refused"] == ({"0x30000": 1} if bad == 0x30000 else {})

  MARKED = [("stock", "install", 0x30000), ("stock", "install", 0x40000), ("stock", "install", 0x50000),
            ("old", "update", 0x40000), ("old", "update", 0x50000), ("older", "update", 0x40000), ("older", "update", 0x50000),
            *((s, "restore_stock", b) for s in ("old", "new") for b in KIT)]

  @pytest.mark.parametrize("start,action,block", MARKED)
  @pytest.mark.parametrize("again", ["locked", "half", "ok"])
  def test_a_second_refusal_ends_on_the_image_it_was_running(self, car, start, action, block, again):
    c = car(start)
    c.eps.erases = {block: ["locked", again, "ok"]}
    assert not c.tap(action) and c.tap("restore_stock") and c.held() == start
    (_, line), buttons = c.page()
    part, warned = f"Part {S.PART[block]}", view.confirm(action, c.d.snapshot())
    assert action in buttons and part in warned and "could leave the car without power steering" in warned and "send us the log" in warned
    assert line == ("Part 1 refused: tap update. A restore could leave the car without power steering."
                    if block == 0x30000 and "update" in buttons else f"{part} refused an erase. Trying again could leave the car without power steering.")
    assert view.slider(action, c.d.snapshot()) == "may stop power\nsteering: slide"
    if again == "ok":
      assert c.tap(action) and c.held() == ("stock" if action == "restore_stock" else "new") and not c.journal()["refused"]
      return
    assert not c.tap(action) and c.journal()["refused"] == {f"0x{block:05X}": 2}
    end = c.recover()
    # an erase that failed half-way erased it all the same: only then may a restore end on stock, as it was asked to
    assert end == start or (again == "half" and action == "restore_stock" and end == "stock")
    if again == "locked":               # twice: nothing but a restore
      buttons = c.page()[1]
      assert c.journal()["refused"] == {f"0x{block:05X}": 2} and buttons == (["backup"] if start == "stock" else ["restore_stock"])
      with pytest.raises(S.Abort):
        S.run_flash(SimpleNamespace(status=S.Status(), store=c.d.store(), patches=[], gates=lambda mv: []), "update")
      if start != "stock":
        c.eps.erases = {}
        assert c.tap("restore_stock") and c.held() == "stock" and c.page()[1] == ["install"] and c.tap("install")
    else:
      assert not c.journal()["refused"]

  def test_a_marked_block_an_update_does_not_need_is_no_bar(self, car):
    c = car("old")
    c.eps.erases = {0x30000: ["locked"]}
    assert not c.tap("restore_stock") and c.tap("restore_stock") and c.tap("update") and c.held() == "new"
    assert c.journal()["refused"] == {"0x30000": 1} and c.page()[0] == ("V5.3 firmware", view._warning("Part 1", False))

  def test_the_closed_policy(self, car, monkeypatch):
    monkeypatch.setattr(S, "RETRY_MARKED", False)
    c = car("old")
    c.eps.erases = {0x40000: ["locked"]}
    assert not c.tap("update") and c.tap("restore_stock") and c.held() == "old"
    assert c.page() == (("V5.2 firmware", "Part 2 refused: no updates. A restore could leave the car without power steering."), ["restore_stock"])

  def test_the_mark_outlives_a_cut_restore(self, car):
    c = car("old")
    c.eps.erases = {0x30000: ["locked"], 0x50000: ["ok", "ok", "cut", "ok"]}
    assert not c.tap("restore_stock") and c.tap("restore_stock")
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x30000": 1} and c.journal()["locked"]
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x30000": 2} and "stuck" not in c.journal()
    assert c.tap("restore_stock") and c.held() == "old" and c.journal()["locked"]

  def test_stock_that_refused_offers_no_install_and_says_why(self, car):
    c = car("stock")
    c.eps.erases = {0x30000: ["locked"]}
    for _ in range(2):
      assert not c.tap("install") and c.tap("restore_stock") and c.held() == "stock"
    assert c.page() == (("Stock firmware", "The EPS works. Part 1 refused its erase: no install."), ["backup"])
    assert view.card({**c.d.snapshot(), "gates_erase": [], "gates_backup": []}).detail == c.page()[0][1]      # not "back up"

  def die(self, now):
    if now:
      raise Crash

  @pytest.mark.parametrize("start,when", [("old", "started"), ("new", "started"), ("old", "restart"), ("old", "lock"), ("new", "lock")])
  def test_a_running_unit_in_doubt_is_checked_not_guessed(self, car, start, when):
    # the comma dies before the first erase, or as the new image is started, or before the lock was cleared
    c = car(start)
    if when == "started":
      c.eps.on_request = lambda req: self.die(req[0] == 0x34 and c.d.params.get_bool("EpsFlashLock"))
    elif when == "restart":
      c.eps.on_request = lambda req: self.die(req[0] == 0x11 and len(c.eps.tried) >= 2)
    else:
      c.d.params.put_bool("EpsFlashLock", True)
    if when != "lock":
      assert not c.tap("update" if start == "old" else "restore_stock")
    held, n = "new" if when == "restart" else start, len(c.eps.tried)
    (title, line), buttons = c.page()
    assert c.held() == held and c.d.params.get_bool("EpsFlashLock")
    assert line == (view.UNLOCK_CHECK if when == "lock" else view.CHECK_FIRST) and "steering assist for 10 s" in line
    assert buttons == ["check"] and title == ("Angle locked" if when == "lock" else "Unknown firmware")
    c.eps.on_request = lambda req: self.die(req[:4] == b"\x31\x01\xFF\x01")     # the check itself cut: the same doubt
    assert not c.tap("check") and c.page()[1] == buttons and c.held() == held and c.d.params.get_bool("EpsFlashLock")
    assert c.tap("check") and not c.d.params.get_bool("EpsFlashLock") and len(c.eps.tried) == n
    assert c.page()[1] == (["restore_stock"] if held == "new" else ["update", "restore_stock"]) and c.held() == held

  @pytest.mark.parametrize("problem,title", [("moving", "Car moving"), ("absent", "No speed signal")])
  @pytest.mark.parametrize("start,action", [("stock", "install"), ("old", "update"), ("old", "restore_stock"), ("old", "check"), ("boot", "restore_stock")])
  def test_the_eps_never_leaves_its_application_in_a_car_that_may_roll(self, car, problem, title, start, action):
    c = car("old" if start == "boot" else start)
    if start == "boot":
      c.eps.erases = {0x50000: ["cut", "ok"]}
      assert not c.tap("update")
    if action == "check":
      os.remove(c.d.store().journal_path)
    seen, n = [], len(c.eps.tried)
    c.eps.on_request = lambda req: seen.append(bytes(req))
    c.d.standstill = lambda: problem
    assert not c.tap(action) and view.status(c.d.snapshot())[0] == title
    assert not {b"\x10\x02", b"\x11\x01"} & {*seen} and len(c.eps.tried) == n
    c.d.standstill = lambda: None
    assert c.tap(action)

  def test_the_speed_is_read_after_it_was_asked_for(self, tmp_path, monkeypatch):
    monkeypatch.setattr(epsflashd, "SPEED_WAIT_S", 0.3)
    d, _ = daemon(tmp_path, monkeypatch)
    d.kph = (time.monotonic(), 0.0)
    assert d.standstill() == "absent"                      # an old frame is no answer
    for kph, want in ((0.0, None), (0.4, "moving")):
      t = threading.Timer(0.1, lambda kph=kph: setattr(d, "kph", (time.monotonic(), kph)))
      t.start()
      assert d.standstill() == want
      assert ("car moving" in d.gates(S.VOLTAGE_ERASE_MV)) is (want is not None)
    raw = bytes([0x03, 0x20, 0x01, 0x2C, 0, 0, 0, 0])      # 200 rpm, 3 km/h
    monkeypatch.setattr(FakeSM, "__getitem__", lambda self, k, get=FakeSM.__getitem__: [SimpleNamespace(address=0x202, src=0, dat=raw)]
                        if k == "can" else get(self, k))
    d.update()
    assert d.kph[1] == pytest.approx(3.0) and d.standstill() == "absent"

  def silent(self, c, monkeypatch, kph=None, rpm=0.0):
    """The car with only the ENGINE_DATA side of the real gates: absent, or the frame given."""
    monkeypatch.setattr(epsflashd, "SPEED_WAIT_S", 0.05)
    c.frame = (kph, rpm)
    c.d.engine = lambda: None if c.frame[0] is None else c.frame[1] > 300
    c.d.standstill = lambda: "absent" if c.frame[0] is None else "moving" if c.frame[0] > 0 else None
    c.d.gates = lambda mv, **kw: ([S.NO_ENGINE] if c.d.engine() is None else ["engine running: switch the engine off"] if c.d.engine() else []) + \
      (["car moving"] if c.frame[0] else []) + list(getattr(c, "bad", []))

  def confirm_and_tap(self, c, button, parked=True):
    """As the page: the question shown, the command with its answer, the worker's run."""
    c.eps.reset()
    c.d._run("identify")
    st = c.d.snapshot()
    asked = view.ask_parked(st)
    assert (button, True) in view.buttons(st) or not asked
    c.d.handle({"cmd": button, "parked": asked and parked})
    wait(c.d)
    return asked, c.d.result["ok"]

  @pytest.mark.parametrize("how,button", [("cut", "restore_stock"), ("cut", "finish"), ("locked first", "restore_stock"),
                                          ("locked later", "restore_stock"), ("half", "restore_stock")])
  def test_a_unit_in_its_boot_is_recovered_without_the_engine_computer(self, car, monkeypatch, how, button):
    c = car("old")
    block = 0x40000 if how == "locked later" else 0x50000
    c.eps.erases = {block: [how.split()[0], "ok"]}
    assert not c.tap("update")
    self.silent(c, monkeypatch)
    assert self.confirm_and_tap(c, button, parked=False) == (True, False) and len(c.eps.tried) == 1 + (block == 0x40000)      # not confirmed
    asked, ok = self.confirm_and_tap(c, button)
    assert asked and ok and c.held() == {"finish": "new", "cut": "stock"}.get(button if button == "finish" else how, "old")
    log = open(c.d.status.log_path).read()
    assert "the driver confirmed parked, engine off" in log
    # it runs, and the rule for a running unit is back: no second read without a speed, so the lock stays until a check
    assert c.d.params.get_bool("EpsFlashLock")
    st = c.d.snapshot()
    assert not view.ask_parked(st) and view.buttons(st)[0] == ("check", False)
    c.d.handle({"cmd": "check", "parked": True})                          # the word does not count for a running unit
    wait(c.d)
    assert not c.d.result["ok"] and c.d.params.get_bool("EpsFlashLock")
    c.frame = (0.0, 0.0)
    assert c.tap("check") and not c.d.params.get_bool("EpsFlashLock") and "check" not in c.page()[1]

  @pytest.mark.parametrize("frame", [(3.0, 0.0), (0.0, 800.0)])
  def test_a_frame_that_is_there_is_obeyed_also_in_the_boot(self, car, monkeypatch, frame):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    self.silent(c, monkeypatch)
    c.frame = frame
    c.d.handle({"cmd": "restore_stock", "parked": True})
    wait(c.d)
    assert not c.d.result["ok"] and len(c.eps.tried) == 1 and not view.ask_parked(c.d.snapshot())

  @pytest.mark.parametrize("bad", ["battery 11.02 V, need 11.3 V (charger on)", "controls running: card", "panda not in the flash safety mode yet"])
  def test_the_word_replaces_no_other_gate(self, car, monkeypatch, bad):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    self.silent(c, monkeypatch)
    c.bad = [bad]
    c.d.handle({"cmd": "restore_stock", "parked": True})
    wait(c.d)
    assert not c.d.result["ok"] and bad in c.d.result["msg"] and len(c.eps.tried) == 1

  @pytest.mark.parametrize("start", ["running", "programming"])
  def test_in_its_boot_is_read_never_assumed(self, car, monkeypatch, start):
    c = car("old")
    self.silent(c, monkeypatch)
    c.d.store().set_journal({**c.journal(), "direction": "update", "phase": "aborted after erase"})      # the journal says boot
    c.d.identity = {"where": "boot", "f188": "KJ01-3210X-A-00", "d100": 1}                       # and so did an earlier read
    if start == "programming":
      c.eps.where, c.eps.session = "boot", 2
    c.d.handle({"cmd": "restore_stock", "parked": True})
    wait(c.d)
    assert not c.d.result["ok"] and S.NO_ENGINE in c.d.result["msg"] and not c.eps.tried
    assert not S.sits_in_boot({"where": "boot", "f188": None, "assumed": True}) and not S.sits_in_boot(None)

  @pytest.mark.parametrize("before", [True, False])
  def test_a_car_that_starts_to_roll_stops_the_run_only_before_the_first_erase(self, car, monkeypatch, before):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    self.silent(c, monkeypatch)
    c.eps.on_request = lambda req: setattr(c, "frame", (2.0, 0.0)) if req[:4] == (b"\x31\x01\xFF\x01" if before else b"\x31\x01\xFF\x00") else None
    n = len(c.eps.tried)
    assert self.confirm_and_tap(c, "restore_stock") == (True, not before)
    if before:
      assert len(c.eps.tried) == n and "restore_stock" in c.page()[1]
    else:                                   # finished; the read at the end would stop the assist of a rolling car
      assert c.held() == "stock" and c.eps.where == "app" and c.d.params.get_bool("EpsFlashLock")
      c.frame, c.eps.on_request = (0.0, 0.0), lambda req: None
      assert c.page() == (("Check needed", view.UNLOCK_CHECK), ["check"]) and c.tap("check") and c.page()[1] == ["install"]

  def test_a_restore_whose_end_was_cut_gets_its_lock_cleared(self, car):
    c = car("old")
    c.eps.on_request = lambda req: self.die(req[0] == 0x11 and len(c.eps.tried) >= 3)
    assert not c.tap("restore_stock") and c.held() == "stock"
    assert c.page()[1] == ["check"] and c.d.params.get_bool("EpsFlashLock")
    assert c.tap("check") and not c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["install"]

  FORK = [(0x14, 0x205E), (0x15, 0xAB6A), (0x16, 0xAB6A), (0x17, 0xA730), (0x18, 0x7B8B), (0x19, 0x0DB3)]

  def fork_unit(self, car, monkeypatch, pair, journal, silent=False, released=True):
    """A car whose EPS holds a public fork's image: our F188, our build numbers, its own cal_id."""
    c = car("old", released=released)
    c.eps.flash[0x4C000:0x4C00B] = b"fork of it "
    c.eps.flash[:] = checksums.fix(bytes(c.eps.flash))
    c.fork = bytes(c.eps.flash)
    if not journal:
      os.remove(c.d.store().journal_path)
    say = [] if silent else [(0x6B3, bytes([0, 0, 0, 0, pair[0], pair[1] >> 8, pair[1] & 0xFF, 0]))]
    monkeypatch.setattr(c.eps, "listen", lambda ids, s: list(say), raising=False)
    return c

  @pytest.mark.parametrize("pair", FORK)
  @pytest.mark.parametrize("journal", [True, False])
  @pytest.mark.parametrize("released", [True, False])
  def test_a_forks_image_is_never_taken_for_ours(self, car, monkeypatch, pair, journal, released):
    c = self.fork_unit(car, monkeypatch, pair, journal, released=released)
    (title, line), buttons = c.page()                        # our journal says V5.2, the EPS says otherwise
    i, st = c.d.identity, c.d.snapshot()
    assert (i["build"], i["cal_id"], i["recognized"]) == (*pair, False) and "result_sha256" not in i
    assert title == "Unknown firmware" and "V5" not in line and "V5" not in view.angle_line(st) and buttons == ["check"]
    assert not st["offers"]["update"] and not st["offers"]["restore"]
    assert view.release_name(None, *pair) is None
    assert not c.tap("check") and view.status(c.d.snapshot()) == ("Unknown firmware", view.RUNS["unknown"])
    assert c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["check"] and not c.eps.tried
    for action in ("update", "restore_stock"):               # not offered; and asked all the same
      c.d._run(action)
      assert not c.d.result["ok"] and "neither stock nor a known release" in c.d.result["msg"]
    assert not c.eps.tried and bytes(c.eps.flash) == c.fork and c.d.params.get_bool("EpsFlashLock")

  @pytest.mark.parametrize("action", ["update", "restore_stock"])
  def test_a_silent_fork_unit_is_found_out_before_the_first_erase(self, car, monkeypatch, action):
    c = self.fork_unit(car, monkeypatch, self.FORK[0], journal=True, silent=True)
    assert c.page()[0][0] == "Angle firmware"                # parked it says nothing, and our journal says V5.2
    assert not c.tap(action) and not c.eps.tried and bytes(c.eps.flash) == c.fork
    assert c.page() == (("Unknown firmware", view.RUNS["unknown"]), ["check"]) and c.d.params.get_bool("EpsFlashLock")

  def test_a_fork_unit_whose_backup_is_the_fork_is_told_so(self, car, monkeypatch):
    c = self.fork_unit(car, monkeypatch, self.FORK[0], journal=False)
    st = c.d.store()
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(c.fork)
    S._write_json(st.backup_path, [{"ts": "t", "code": "c1.bin", "code_sha256": P.sha256(c.fork), "code_ok": True}])
    assert c.page() == (("Unknown firmware", view.BACKUP_FIRST), ["backup"])      # an old dump says nothing of what runs now
    asked = []
    c.eps.on_request = lambda req: asked.append(bytes(req))
    for action in ("check", "update", "restore_stock"):
      c.d._run(action)
      assert not c.d.result["ok"]
    assert b"\x10\x02" not in asked and bytes(c.eps.flash) == c.fork         # it never left its application

  # ---- the rule for a unit in its boot: Restore stock is always there, and the nine CRCs decide what it does

  def cut_unit(self, car, start="old", blank=(0x50000,), foreign=()):
    """In its boot, 0x50000 erased; foreign: addresses changed in parts this kit never writes."""
    c = car(start)
    for a in blank:
      c.eps.flash[a:a + 0x10000] = b"\xFF" * 0x10000
    for a in foreign:
      c.eps.flash[a] ^= 1
    c.eps.writ = True
    return c

  def again(self, c):
    """The same directory, for another unit."""
    S._UNSAVED.clear()
    shutil.rmtree(c.tmp_path)
    c.tmp_path.mkdir()

  def put_journal(self, c, j):
    """The bytes of a journal, as another kit left them."""
    raw = j if isinstance(j, bytes) else json.dumps({k: P.sha256(c.img[v]) if isinstance(v, str) and v in c.img else v for k, v in j.items()},
                                                    indent=2).encode()
    with open(c.d.store().journal_path, "wb") as f:
      f.write(raw)
    return raw

  def kept(self, c):
    d = c.d.store().unit_dir
    return {n: open(os.path.join(d, n), "rb").read() for n in sorted(os.listdir(d)) if n.startswith("journal.foreign")}

  def files(self, c):
    """Everything in the unit's directory but the logs."""
    d = c.d.store().unit_dir
    return {n: open(os.path.join(d, n), "rb").read() for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)) and n != "blocked.json"}

  EE = "ee" * 32
  FOREIGN_JOURNALS = [
    {"direction": "update", "phase": "erased", "source_sha256": "old", "target_sha256": EE},                  # a newer kit's update
    {"direction": "update", "phase": "erased", "source_sha256": EE, "target_sha256": "old"},
    {"direction": "restore", "phase": "started", "resume": True, "source_sha256": "old", "target_sha256": "stock", "prior_sha256": EE},
    {"direction": "repair_old", "phase": "releasing", "source_sha256": "old", "target_sha256": "old", "held_sha256": EE},
    {"direction": "update", "phase": "started", "source_sha256": "old", "target_sha256": "new", "open": ["0x10000", "0x50000"]},
    {"direction": "update", "phase": "erased", "source_sha256": 7, "target_sha256": "new"},                    # damaged, still valid JSON
    {"direction": "update", "phase": "erased", "source_sha256": "old", "target_sha256": "new", "erased_blocks": [None]},
    b"{", b"[]", b"null", b'"x"', b'{"direction": "update", "source_sha', b"\xff\xfe\x00",
  ]

  @pytest.mark.parametrize("n", range(len(FOREIGN_JOURNALS)))
  @pytest.mark.parametrize("what", [(), (0x10100,), (0x20100,), (0x10100, 0xE100)])
  def test_any_journal_and_the_crcs_decide(self, car, n, what):
    c = self.cut_unit(car, foreign=what)
    raw = self.put_journal(c, self.FOREIGN_JOURNALS[n])
    c.boot_comma()
    (title, line), buttons = c.page()
    # journal 4 is this kit's to read: an update to V5.3 with 0x10000 open, which no Finish of V5.3 would write
    told = "This version cannot finish it. Restore stock." if n == 4 else "No steering assist until it is finished."
    assert buttons == ["restore_stock"] and (title, line) == ("Flash unfinished", told)     # before a press
    assert c.d.params.get_bool("EpsFlashLock") or not isinstance(self.FOREIGN_JOURNALS[n], dict)
    before, held = self.files(c), bytes(c.eps.flash)
    if not what or what == (0x10100,):      # 0x10000 is this kit's too: put back like the other three
      assert c.tap("restore_stock") and c.held() == "stock" and list(self.kept(c).values()) == ([] if n == 4 else [raw])
      assert (0x10000 in c.eps.tried) is (bool(what) or n == 4) and c.page()[0][1] != view.NEWER_OPEN and c.page()[1] == ["install"]
      return
    for _ in range(3):
      assert not c.tap("restore_stock") and self.files(c) == before and bytes(c.eps.flash) == held and not c.eps.tried
      want = view.PART_CARD if what == (0x10100,) else view.FOREIGN_CARD
      assert view.status(c.d.snapshot())[1] == want and c.page() == (("No steering assist", want), ["restore_stock"])
      assert c.d.params.get_bool("EpsFlashLock")
    assert (S.NEWER if want == view.PART_CARD else S.FOREIGN) in view.log_lines(c.d.status.snapshot()) + [S.NEWER, S.FOREIGN]
    c.eps.flash[:] = c.img["old"][:0x30000] + bytes(c.eps.flash[0x30000:])          # the other tool put its part back: asked again
    assert c.tap("restore_stock") and c.held() == "stock" and not c.d.store().blocked()

  def test_the_reason_of_a_press_goes_with_the_images_and_the_unit(self, car, monkeypatch):
    c = self.cut_unit(car, foreign=(0x20100,))
    assert not c.tap("restore_stock") and c.page()[0][1] == view.FOREIGN_CARD
    b = c.d.store().blocked()
    assert b["why"] == "unknown" and len(b["crcs"]) == 9 and b["images"] and b["where"] == "boot"
    monkeypatch.setattr(S, "images_key", lambda patches: "another kit")
    assert c.page()[0] == ("Flash unfinished", "No steering assist until it is finished.")
    monkeypatch.undo()

  @pytest.mark.parametrize("held", ["old", "stock"])
  def test_the_marks_of_a_newer_kit_on_our_blocks_count(self, car, held):
    """Its journal says 0x40000 refused: the unit is released when it is whole, and that block is not simply erased again."""
    c = car(held)
    c.eps.writ, c.eps.erases = True, {0x40000: ["locked"], 0x50000: ["ok"]}
    j = {"direction": "update", "phase": "aborted after erase", "source_sha256": held, "target_sha256": self.EE, "refused": {"0x40000": 1, "0x10000": 2},
         "cycles": {"0x40000": 7, "0x10000": 3}, "refused_on": 5.0, "lock_refusal": "later"}
    self.put_journal(c, j)
    assert c.tap("restore_stock") and not c.eps.tried and c.held() == held                      # whole: released, nothing erased
    now = c.journal()
    assert now["refused"] == {"0x40000": 1} and now["cycles"]["0x40000"] == 7 and now["locked"]
    assert [e["block"] for e in V6R.memory(c.d.store())] == ["0x10000"]       # kept, and V6 stays closed on this unit
    self.again(c)
    c = self.cut_unit(car, held)
    c.eps.erases = {0x40000: ["locked"], 0x50000: ["ok"]}
    self.put_journal(c, j)
    assert c.tap("restore_stock") and c.eps.tried == [0x50000] and c.held() == held             # the image that does without it

  @pytest.mark.parametrize("marks", [{}, {"refused": {}}, {"refused": {"0x10000": 1}}, {"refused": {"0x50000": 2}}])
  def test_a_newer_kits_first_refusal_counts_without_a_number(self, car, marks):
    """lock_refusal "first" alone: 0x50000 refused. A whole unit is released, its block not erased again."""
    c = car("old")
    c.eps.writ, c.eps.erases = True, {0x50000: ["locked"]}
    self.put_journal(c, {"direction": "update", "phase": "aborted after erase", "source_sha256": "old", "target_sha256": self.EE,
                         "lock_refusal": "first", **marks})
    assert c.tap("restore_stock") and not c.eps.tried and c.held() == "old"
    assert c.journal()["refused"]["0x50000"] == (marks.get("refused") or {}).get("0x50000", 1)

  def test_a_unit_that_is_stock_whole_is_released_not_rewritten(self, car):
    c = car("stock")
    c.eps.writ = True
    for journal in (True, False):
      if journal:
        self.put_journal(c, self.FOREIGN_JOURNALS[0])
      assert c.tap("restore_stock") and not c.eps.tried and c.held() == "stock"
      c.eps.writ = True
      os.remove(c.d.store().journal_path)

  @pytest.mark.parametrize("j", [{"open": ["0x10000"]}, {"erasing": "0x10000"}, {"erased_blocks": ["0x50000", "0x10000"]}])
  def test_a_newer_flash_left_open_in_its_own_part_is_said_until_that_version_ends_it(self, car, j):
    """0x10000 reads right, but a cut erase can read right: this kit writes it again, so nothing is left open."""
    c = self.cut_unit(car)
    self.put_journal(c, {"direction": "update", "phase": "erased", "source_sha256": "old", "target_sha256": self.EE, **j})
    assert c.tap("restore_stock") and c.held() == "stock"
    assert 0x10000 in c.eps.tried and c.page()[0][1] != view.NEWER_OPEN and c.page()[1] == ["install"]
    assert c.tap("install") and "newer_open" not in c.journal() and c.page()[0][1] != view.NEWER_OPEN

  @pytest.mark.parametrize("at", range(1, 10))
  @pytest.mark.parametrize("how", ["timeout", "nrc"])
  def test_part_of_an_answer_decides_nothing(self, car, at, how):
    c = self.cut_unit(car)
    self.put_journal(c, self.FOREIGN_JOURNALS[0])
    n, answer = [0], c.eps._answer

    def broken(req):
      n[0] += req[:4] == b"\x31\x01\xFF\x01"
      if n[0] >= at and req[:4] == b"\x31\x01\xFF\x01":
        return None if how == "timeout" else b"\x7F\x31\x31"
      return answer(req)
    c.page()
    c.eps._answer = broken
    before, held = self.files(c), bytes(c.eps.flash)
    c.d._run("restore_stock")
    assert view.status(c.d.snapshot()) == view.REASONS["read"] and self.files(c) == before and bytes(c.eps.flash) == held and not c.eps.tried
    c.eps._answer = answer
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "stock"

  def test_a_refused_key_still_holds_every_press(self, car):
    c = self.cut_unit(car)
    c.d.store().set_key_refusal({"wall": time.time()})  # noqa: TID251
    c.page()
    asked = []
    c.eps.on_request = lambda req: asked.append(req[0])
    c.d._run("restore_stock")
    assert view.status(c.d.snapshot())[0] == "Key refused" and 0x27 not in asked and 0x10 not in asked

  @pytest.mark.parametrize("name,n", [("one", 1), ("many", 60)])
  def test_a_foreign_journal_is_kept_as_it_was_before_ours_is_written(self, car, name, n):
    c = car("old")
    st, raws = c.d.store(), []
    for k in range(n):
      raws.append(self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "ts": str(k)}))
      st.set_journal({"direction": "check", "phase": "done", "source_sha256": P.sha256(c.img["old"])})
      assert json.load(open(st.journal_path))["direction"] == "check"
    kept = self.kept(c)
    numbered = {k: v for k, v in kept.items() if k != "journal.foreign.more"}
    assert len(numbered) == min(n, S.MAX_FOREIGN) and set(numbered.values()) == set(raws[:S.MAX_FOREIGN])
    assert kept.get("journal.foreign.more", b"") == b"".join(x + b"\n" for x in raws[S.MAX_FOREIGN:])
    self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "ts": "0"})                 # the same one again: kept once
    st.keep_journal({"direction": "check", "phase": "done"})
    assert self.kept(c) == kept

  @pytest.mark.parametrize("action,start", [("check", "old"), ("update", "old"), ("restore_stock", "old"), ("install", "stock"), ("restore_stock", "boot")])
  def test_every_action_keeps_it_first_or_writes_nothing(self, car, monkeypatch, action, start):
    """And with a disk that cannot keep it: before the first erase that is a stop, with its text."""
    for disk in (False, True):
      c = self.cut_unit(car) if start == "boot" else car(start)
      raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done"})
      c.d.params.put_bool("EpsFlashLock", action == "check")
      c.d.identity = None
      c.page()
      if disk:
        c.d._run(action)
        assert c.d.result["ok"] and raw in self.kept(c).values()
        continue
      c.monkeypatch.setattr(S, "open", lambda path, mode="r": (_ for _ in ()).throw(OSError(30, "Read-only file system"))
                            if "foreign" in str(path) and "r" not in mode else open(path, mode), raising=False)
      c.d._run(action)
      with open(c.d.store().journal_path, "rb") as f:
        assert f.read() == raw and not c.eps.tried and not self.kept(c)
      if action != "check":
        assert view.status(c.d.snapshot()) == view.REASONS["storage"]
      c.monkeypatch.setattr(S, "open", open, raising=False)
      self.again(c)

  def test_a_read_only_disk_stops_every_flash_before_the_first_erase_in_plain_words(self, car, monkeypatch):
    for start, action in (("stock", "install"), ("old", "update"), ("old", "restore_stock"), ("boot", "restore_stock")):
      c = self.cut_unit(car) if start == "boot" else car(start)
      c.page()

      def read_only(path, obj):
        raise OSError(30, "Read-only file system")
      write = S._write_json
      c.monkeypatch.setattr(S, "_write_json", read_only)
      c.d._run(action)
      assert view.status(c.d.snapshot()) == view.REASONS["storage"] and not c.eps.tried and not c.d.result["fatal"]
      c.monkeypatch.setattr(S, "_write_json", write)
      self.again(c)

  def test_check_on_a_running_foreign_image_writes_no_journal(self, car):
    for foreign in (True, False):
      c = car("old")
      c.eps.flash[0x10100] ^= 1
      raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done", "target_f188": "KSD5+3210X+C+00"}) if foreign else \
        open(c.d.store().journal_path, "rb").read()
      if not foreign:
        c.d.params.put_bool("EpsFlashLock", True)
      before = self.files(c)
      assert c.page()[1] == ["check"] and not c.tap("check")
      assert self.files(c) == before and open(c.d.store().journal_path, "rb").read() == raw and not c.eps.tried
      assert c.page() == (("Unknown firmware", view.RUNS["part" if foreign else "unknown"]), ["check"]) and c.d.params.get_bool("EpsFlashLock")
      c.eps.flash[0x10100] ^= 1
      assert c.tap("check") and not c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["update", "restore_stock"]
      assert (raw in self.kept(c).values()) is foreign
      self.again(c)

  @pytest.mark.parametrize("missing", ["14.json", "15.json"])
  @pytest.mark.parametrize("locked", [True, False])
  def test_a_good_unit_whose_patch_is_missing_keeps_its_journal(self, car, locked, missing):
    c = car("old" if missing == "14.json" else "new")
    c.page()
    os.remove(c.tmp_path / "patches" / missing)
    c.d.params.put_bool("EpsFlashLock", locked)
    before = open(c.d.store().journal_path).read()
    for action in ("check", "restore_stock", "update"):
      c.d._run(action)
      assert not c.d.result["ok"] and view.status(c.d.snapshot())[1] == view.RUNS["part"]
      assert open(c.d.store().journal_path).read() == before and not c.eps.tried
      assert c.d.params.get_bool("EpsFlashLock")          # nothing here proves the image: the version that knows it does
    # and in its boot: only our own blocks are unknown, so stock goes back
    c.eps.flash[0x50000:0x60000], c.eps.writ = b"\xFF" * 0x10000, True
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "stock"

  @pytest.mark.parametrize("start,action", [("stock", "install"), ("old", "update"), ("old", "restore_stock")])
  def test_marks_of_a_newer_kit_do_not_make_our_own_flash_foreign(self, car, start, action):
    """The review's test_q: 0x10000 refused once, long ago, for a newer kit; then a flash of ours is cut."""
    c = car(start)
    j = c.journal() or {"direction": "restore", "phase": "done", "source_sha256": P.sha256(c.img["stock"]), "target_sha256": P.sha256(c.img["stock"])}
    c.d.store().set_journal({**j, "refused": {"0x10000": 5}, "locked": True, "stuck": ["0x10000"]})
    before = c.page()
    assert action in before[1] and "refused" not in before[0][1]
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap(action)
    assert c.page()[1] == (["finish", "restore_stock"] if action != "restore_stock" else ["restore_stock"])
    assert c.tap(c.page()[1][0]) and not self.kept(c) and not c.journal().get("refused") and not c.journal().get("locked")
    assert "0x10000" in [e["block"] for e in V6R.memory(c.d.store())]         # the mark moved where no journal can lose it

  def test_a_restore_asked_of_a_stock_unit_says_what_is_wrong(self, car):
    c = car("stock")
    c.page()
    c.d._run("restore_stock")
    assert view.status(c.d.snapshot()) == view.REASONS["changed"] and c.held() == "stock" and c.page()[1] == ["install"]

  def test_finish_that_meets_another_block_leaves_restore(self, car):
    """The review's case: an update never writes 0x30000, and it holds stock. Finish cannot; the restore can."""
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    c.eps.flash[0x30000:0x40000] = c.img["stock"][0x30000:0x40000]
    assert c.page()[1] == ["finish", "restore_stock"] and not c.tap("finish")
    assert view.status(c.d.snapshot()) == view.REASONS["finish"] and c.page()[1] == ["restore_stock"]
    assert c.tap("restore_stock") and c.held() == "stock" and not c.d.params.get_bool("EpsFlashLock")

  def test_the_guard_drivers_refusal_counts_for_this_ignition(self, car):
    c = car("old")
    c.eps.erases = {0x50000: ["half"]}
    gates = lambda: [g for g in epsflashd.Daemon.gates(c.d, S.VOLTAGE_ERASE_MV) if "refused" in g]  # noqa: E731
    for on in (100.0, 200.0):                          # by FF00, then by the guard driver's own erase
      c.d.watch.on_since = on
      assert not gates() and not c.tap("restore_stock") and gates() and c.d.result["fatal"]

  def test_no_journal_of_our_own_kits_is_foreign(self, tmp_path):
    patches = S.load_patches(S.PATCH_DIRS[:1])
    shipped = {p["build"]: p["result_sha256"] for _, p in patches}
    # every image a kit of ours could write into a journal: the releases ever pushed, none dropped and none replaced, and stock
    assert {b: x[:16] for b, x in shipped.items()} == {
      0x0A: "a2785ae31f5e344f", 0x0C: "c61a26eb52c19937", 0x10: "040128a6ae9e0d43", 0x11: "36e29edb8c8a40b8", 0x12: "24c06ac3a230df0d",
      0x13: "cedbe5c7e45751ba", 0x14: "64d140e769d595c1", 0x15: "6b75894084ad94cf", 0x16: "19393dc82d1a3173"}
    images = (*shipped.values(), S.STOCK_SHA256)
    for src in images:
      for tgt in images:
        for d in ("flash", "update", "restore", "repair_old"):
          j = {"direction": d, "phase": "erased", "source_sha256": src, "target_sha256": tgt, "erased_blocks": ["0x30000", "0x40000", "0x50000"]}
          assert S.ours(j, patches) and S.ours({**j, "refused": {"0x10000": 1}, "stuck": ["0x10000"], "locked": True}, patches)
          if tgt == shipped[0x16]:                              # V6: only its own update is finished
            assert S.finishable(j, patches) is (src != tgt and d == "update")
            continue
          assert S.finishable(j, patches) is \
            (src != tgt and (d == "flash" or (d == "update" and src not in (shipped[0x14], shipped[0x15], shipped[0x16]))))       # V5.2 is offered
    assert S.ours({}, patches) and S.ours({"direction": "repair_old", "phase": "done", "locked": True}, patches)      # an older kit's
    j = {"direction": "flash", "source_sha256": S.STOCK_SHA256, "target_sha256": "cc" * 32}
    assert not S.ours(j, patches) and S.ours(j, [*patches, ("t", {"result_sha256": "cc" * 32, "test_only": True})])

  def test_an_untruthful_dump_list_does_not_make_a_journal_ours(self, car):
    """A newer kit's read-back is in the list, its journal names it, cut in the first erase of 0x50000. 0x10000 is still ours."""
    for part in (False, True):
      c = self.cut_unit(car, foreign=(0x10100,) if part else ())
      raw = self.put_journal(c, self.FOREIGN_JOURNALS[1])
      c.d.store().add_backup({"ts": "u", "code": "v6.bin", "code_sha256": self.EE, "code_ok": True})
      assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and (0x10000 in c.eps.tried) is part
      assert c.held() == "stock" and list(self.kept(c).values()) == [raw]
      self.again(c)

  def test_another_units_journal_in_this_units_directory(self, car):
    """Filed under the dongle id, or an EPS replaced in the same car: the images are ours, and the CRCs, not the journal, decide."""
    c = self.cut_unit(car, "older")
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "source_sha256": P.sha256(c.img["old"]), "lock_refusal": "later",
                             "target_sha256": P.sha256(c.img["stock"]), "prior_sha256": P.sha256(c.img["old"]), "refused": {"0x40000": 1}, "erased_blocks": []})
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "older"

  def test_an_unlisted_image_does_not_steer_even_with_the_lock_off(self):
    """The second line behind the lock: opendbc's host and the panda list the build and calibration pairs that may drive (its tests
    hold them to it)."""
    ours_ = {(r["build"], r["cal_id"]) for r in S.load_releases()}
    assert not ours_ & {*self.FORK}
    for pair in self.FORK:
      assert pair not in A.FIRMWARES

  @pytest.mark.parametrize("pair", FORK)
  def test_an_update_is_never_offered_by_build_number(self, pair):
    pl = [("p", {"stock_sha256": S.STOCK_SHA256, "result_sha256": "aa" * 32, "build": 0x15, "test_only": False})]
    ident = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": False, "recognized": False, "build": pair[0], "cal_id": pair[1]}
    st = SimpleNamespace(backups=lambda: [{"code_ok": True, "code_sha256": S.STOCK_SHA256}], journal=lambda: None, cycles=dict,
                         restore_entry=lambda: {"code_sha256": S.STOCK_SHA256}, blocked=lambda: None)
    o = S.offers(ident, st, pl, hardware=True, locked_out=True)
    assert o["check"] and not (o["update"] or o["restore"] or o["flash"])

  def test_a_check_that_finds_another_image_keeps_the_lock(self, car):
    c = car("old")
    os.remove(c.d.store().journal_path)
    c.eps.flash[0x20100] ^= 1
    assert not c.tap("check") and c.d.params.get_bool("EpsFlashLock") and not c.eps.tried
    assert S.FOREIGN in view.log_lines(c.d.status.snapshot()) and c.page() == (("Unknown firmware", view.RUNS["unknown"]), ["check"])

  def test_an_old_journal_that_lost_the_release_takes_the_lowest_never_the_newest(self, car):
    c = car("older", released=False)
    c.eps.erases = {0x50000: ["cut"], 0x30000: ["locked"]}
    assert not c.tap("update")                                    # V5.1 -> V5.2, cut
    c.eps.flash[0x40000:0x50000], c.eps.erases[0x50000] = b"\xFF" * 0x10000, ["ok"]
    assert not c.tap("restore_stock")
    self.age(c, source_sha256=None)
    c.monkeypatch.setattr(R, "V53_RELEASED", True)                # a later kit, with V5.3 out
    assert c.recover() == "older"

  def test_the_guessed_source_of_an_old_resumed_restore_is_no_image_the_unit_held(self, car):
    """The old kit writes the newest release it knows as the source of a second restore. Here that is V5.3, not released and never on it."""
    c = car("older", released=False)
    c.eps.flash[0x40000:0x60000] = b"\xFF" * 0x20000
    c.eps.writ, c.eps.erases = True, {0x30000: ["locked"]}
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "resume": True, "lock_refusal": "later", "refused": {"0x30000": 1},
                             "source_sha256": P.sha256(c.img["new"]), "target_sha256": P.sha256(c.img["stock"]), "erased_blocks": ["0x50000"]})
    assert c.tap("restore_stock") and c.held() == "older" and 0x30000 not in c.eps.tried

  def test_a_block_refused_and_cut_does_not_keep_another_cut_one_from_its_rewrite(self, car):
    c = car("old")
    c.eps.flash[0x50000:0x60000], c.eps.writ = b"\xFF" * 0x10000, True      # the other two read right, and both were cut on their last page
    c.eps.erases = {0x40000: ["locked"]}
    old, stock = P.sha256(c.img["old"]), P.sha256(c.img["stock"])
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "lock_refusal": "later", "refused": {"0x40000": 1},
                             "open": ["0x30000", "0x40000", "0x50000"], "source_sha256": old, "target_sha256": stock, "prior_sha256": old})
    assert c.tap("restore_stock") and c.held() == "old" and 0x30000 in c.eps.tried and 0x40000 not in c.eps.tried

  def test_a_release_that_is_not_out_is_never_guessed(self, monkeypatch):
    crcs = lambda *kit: dict.fromkeys(V.MEM_TABLE, 1) | dict(zip(S.V5_BLOCKS, kit, strict=True))  # noqa: E731
    monkeypatch.setattr(R, "V53_RELEASED", False)
    got, own = crcs(2, 9, 9), (crcs(1, 1, 1), -1)
    later = {"0x15": (crcs(2, 5, 5), 0x15), "0x16": (crcs(2, 6, 6), 0x16)}       # they alone share the block
    assert S.pick_image(got, {"own": own, **later}, ["own", None], {0x30000: 1}).sha == "own"
    first = {"0x0A": (crcs(2, 4, 4), 0x0A)}                                      # the only one that is out, though openpilot does not drive it
    assert S.pick_image(got, {"own": own, **later, **first}, ["own", None], {0x30000: 1}).sha == "0x0A"

  @pytest.mark.parametrize("driven", [True, False])
  def test_a_lost_name_goes_to_a_release_openpilot_still_drives(self, car, monkeypatch, driven):
    """All releases share 0x30000. An old kit's journal lost the name, and only that block is left, refused: 0x0A is the lowest build
    that fits, but openpilot no longer drives it. Where it drives none of them, the lowest is still better than no steering assist."""
    c = car("stock", released=False)
    first = checksums.fix(patched(c.img["stock"], [(0x37ED7, b"+"), (0x48C00, b"\0\x04\xC0\0"), (0x4C000, b"angle, first" * 8)]))
    c.img["first"] = first
    c.patches.append(P.make(c.img["stock"], first, "first", for_car=True, build=0x0A, cal_id=0xF272))
    (c.tmp_path / "patches" / "0a.json").write_text(json.dumps(c.patches[-1]))
    if not driven:
      monkeypatch.setattr(S.A, "BUILDS", (0x15,))                 # and V5.3 is not released: never taken
    c.eps.flash[0x30000:0x60000] = c.img["old"][0x30000:0x40000] + b"\xFF" * 0x20000
    c.eps.writ, c.eps.erases = True, {0x30000: ["locked"]}
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "resume": True, "lock_refusal": "later", "locked": True,
                             "refused": {"0x30000": 1}, "target_sha256": P.sha256(c.img["stock"])})
    assert c.tap("restore_stock") and c.held() == ("older" if driven else "first") and 0x30000 not in c.eps.tried
    # the update leaves the refused part alone; a restore needs it, and a second refusal closes the updates: the page says which first
    assert view.card(c.d.snapshot()).detail == "The EPS works. Part 1 of it would not erase. Tap update."
    (_, line), buttons = c.page()
    assert buttons == ["update", "restore_stock"] and view.card(c.d.snapshot()).detail == line
    assert line == "Part 1 refused: tap update. A restore could leave the car without power steering."
    assert "without power steering" in view.confirm("update", c.d.snapshot())
    n = len(c.eps.tried)
    assert c.tap("update") and c.held() == "old" and 0x30000 not in c.eps.tried[n:]
    assert c.page() == (("V5.2 firmware", view._warning("Part 1", False)), ["restore_stock"])

  def test_one_try_per_ignition_cycle(self, car, monkeypatch):
    c = car("old")
    c.eps.erases = {0x40000: ["half", "ok"]}
    c.d.watch.on_since = 100.0
    gates = lambda: [g for g in epsflashd.Daemon.gates(c.d, S.VOLTAGE_ERASE_MV) if "refused" in g]  # noqa: E731
    assert not gates() and not c.tap("update") and gates()
    on = c.d.watch._wall(100.0)
    c.boot_comma()                        # the daemon restarts: the watch takes the ignition-on up again from its record
    c.d.watch.on_since = on - c.d.watch.wall_offset
    assert gates()
    assert view.gate_text(gates()) == "Ignition off for 10 s, then on, then try again."
    c.d.watch.on_since += 100.0
    assert not gates()

  @pytest.mark.parametrize("dump", [True, False])
  @pytest.mark.parametrize("how", ["locked", "half", "ok"])
  def test_a_new_comma_on_a_unit_left_in_its_boot(self, car, dump, how):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"], 0x40000: [how, "ok"] if how != "locked" else [how]}
    assert not c.tap("update")
    os.remove(c.d.store().journal_path)
    if not dump:
      os.remove(c.d.store().backup_path)
      os.remove(os.path.join(c.d.store().dumps, "c1.bin"))
    c.boot_comma()
    if dump:
      assert c.page()[1] == ["restore_stock"] and c.recover() == ("old" if how == "locked" else "stock")
    else:
      assert c.page() == (("No steering assist", "No backup of this EPS on the comma. Copy it back, or ask us."), [])

  @pytest.mark.parametrize("action", START)
  @pytest.mark.parametrize("block", [0x40000, 0x50000])
  @pytest.mark.parametrize("how", ["locked", "half"])
  def test_the_comma_dying_at_any_journal_write(self, tmp_path, monkeypatch, action, block, how):
    """Before and after every write of the journal, in the run that meets the refusal and in the recovery."""
    write = S._write_json
    for at in range(1, 120):
      (tmp_path / str(at)).mkdir()
      c = Car(tmp_path / str(at), monkeypatch, START[action])
      c.eps.erases = {block: [how, "ok"] if how == "half" else [how]}
      left = [at]

      def dying(path, obj, left=left):
        if not path.endswith("journal.json"):
          return write(path, obj)
        left[0] -= 1
        if left[0] == 0:
          raise Crash
        write(path, obj)
        left[0] -= 1
        if left[0] == 0:
          raise Crash
      monkeypatch.setattr(S, "_write_json", dying)
      c.tap(action)
      end = c.recover(tries=6)
      assert end in c.img, (at, c.journal())
      if left[0] > 0:
        break
    assert 8 < at < 119

  @pytest.mark.parametrize("block,how", [(0x40000, "locked"), (0x40000, "half"), (0x50000, "half")])
  def test_the_comma_dying_during_the_repair(self, tmp_path, monkeypatch, block, how):
    for k, (sid, n) in enumerate([(0x10, 1), (0x10, 2), (0x34, 1), (0x34, 2), (0x34, 3), (0x31, 12), (0x31, 14), (0x11, 1), (0x11, 2)]):
      (tmp_path / str(k)).mkdir()
      c = Car(tmp_path / str(k), monkeypatch, "old")
      c.eps.erases = {block: [how, "ok"] if how == "half" else [how]}
      assert not c.tap("restore_stock")
      left = [n]

      def die(req, left=left, sid=sid):
        left[0] -= req[0] == sid
        if left[0] == 0:
          raise Crash
      c.eps.on_request = die
      c.tap("restore_stock")
      assert c.recover() in ("old", "stock")
      assert c.eps.tried.count(block) <= 3 if how == "half" else c.eps.tried.count(block) == 1

  # ---- journals of the kit before this change: no prior_sha256, no count, a repair that names no refusal

  OLD_KEYS = ("prior_sha256", "refused", "erasing", "held_sha256", "stuck")

  def age(self, c, **kw):
    c.d.store().set_journal({k: v for k, v in (c.journal() | kw).items() if k not in self.OLD_KEYS})

  @pytest.mark.parametrize("action", START)
  @pytest.mark.parametrize("block", KIT)
  @pytest.mark.parametrize("how", ["locked", "half"])
  def test_a_unit_already_stuck_recovers_without_touching_its_journal(self, car, action, block, how):
    if (action, block) == ("update", 0x30000):
      pytest.skip("the releases share 0x30000: an update never erases it")
    c = car(START[action])
    c.eps.erases = {block: [how, "ok"]}
    assert not c.tap(action)
    self.age(c)
    assert c.recover() in ("stock", START[action])

  @pytest.mark.parametrize("block", [0x30000, 0x40000])
  @pytest.mark.parametrize("cuts", [1, 2])
  def test_an_old_restore_after_a_cut_finds_the_release_by_crc(self, car, block, cuts):
    c = car("old")
    c.eps.erases = {0x50000: ["cut"]}
    assert not c.tap("update")
    self.age(c)
    for _ in range(cuts - 1):
      assert not c.tap("restore_stock")
      self.age(c)
    c.eps.erases = {block: ["locked"]}
    assert not c.tap("restore_stock")
    self.age(c, source_sha256=P.sha256(c.img["new"]))
    assert c.recover() == "old"

  def test_an_old_repair_that_was_cut_is_repaired_again(self, car):
    c = car("old")
    c.eps.erases = {0x40000: ["locked"], 0x50000: ["ok", "cut", "ok"]}
    assert not c.tap("restore_stock") and not c.tap("restore_stock")
    j = c.journal()
    assert j["direction"] == "repair_old" and j["repair"] == ["0x30000", "0x50000"]
    self.age(c, lock_refusal=None)
    assert c.page()[1] == ["restore_stock"] and c.recover() == "old" and c.eps.tried.count(0x40000) == 1

  def test_no_journal_at_all(self, car):
    c = car("old")
    c.eps.erases = {0x40000: ["locked"], 0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    os.remove(c.d.store().journal_path)
    assert c.recover() == "old"

  # ---- the guards

  @pytest.mark.parametrize("held", ["old", "new"])
  def test_a_release_not_offered_is_completed_only_on_a_unit_that_held_it(self, car, held):
    c = car(held, released=False)
    c.eps.erases = {0x30000: ["locked"]}
    assert not c.tap("restore_stock")
    os.remove(c.d.store().journal_path)               # nothing names the release: only the blocks do
    c.d.store().set_journal({"direction": "restore", "resume": True, "phase": "aborted after erase", "lock_refusal": "later",
                             "erased_blocks": ["0x50000"]})
    assert c.recover() == held
    c.eps.flash[0x40000:0x60000] = b"\xFF" * 0x20000   # and with its own blocks gone, an offered one, the lowest
    c.eps.writ = True
    c.d.store().set_journal({"direction": "restore", "resume": True, "phase": "aborted after erase", "lock_refusal": "later",
                             "erased_blocks": ["0x50000"]})
    assert c.recover() == "older"

  @pytest.mark.parametrize("hardware", [True, False])
  def test_a_test_only_image_is_released_but_never_written_on_hardware(self, car, monkeypatch, hardware):
    c = car("old")
    held = c.d.store().journal()
    for p in c.patches:
      p["test_only"] = True
      (c.tmp_path / "patches" / f"{p['build']:02x}.json").write_text(json.dumps(p))
    monkeypatch.setattr(c.eps, "hardware", hardware, raising=False)
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0, identify=S.identify: identify(ctx))
    c.eps.erases = {0x50000: ["locked", "ok"], 0x30000: ["locked"]}
    assert not c.tap("restore_stock") and c.tap("restore_stock") and c.held() == "old"     # nothing written
    c.d.store().set_journal(held)
    assert not c.tap("restore_stock")                                                      # 0x30000 now
    # on hardware the test-only image is not completed: only stock is tried, which needs 0x30000
    assert c.tap("restore_stock") is not hardware and c.eps.tried.count(0x30000) == (2 if hardware else 1)
    assert c.held() == (None if hardware else "old")

  def test_the_pick_is_by_crc_and_refuses_a_difference_outside(self):
    crcs = lambda *kit: dict.fromkeys(V.MEM_TABLE, 1) | dict(zip(S.V5_BLOCKS, kit, strict=True))  # noqa: E731
    images = {"own": (crcs(1, 1, 1), -1), "old": (crcs(2, 2, 2), 0x14), "older": (crcs(2, 3, 3), 0x13)}
    b30, b40, b50 = S.V5_BLOCKS

    def pick(got, named, refused, **kw):
      p = S.pick_image(got, images, named, refused, **kw)
      return p and p[:2]
    assert pick(crcs(2, 2, 2), ["own"], {0x50000: 1}) == ("old", [])
    assert pick(crcs(2, 2, 9), ["own"], {0x30000: 1}) == ("old", [b50])                 # 0x40000 is its own
    assert pick(crcs(2, 9, 9), ["own", "older"], {0x30000: 1}) == ("older", [b40, b50])
    assert pick(crcs(2, 9, 9), ["own"], {0x30000: 1}) == ("own", [b30, b40, b50])       # not a release: none was held
    assert pick(crcs(2, 9, 9), ["own", None], {0x30000: 1}) == ("older", [b40, b50])    # the journal lost it: the lowest build
    images["first"] = (crcs(2, 4, 4), 0x0A)                                             # lower still, but openpilot does not drive it
    assert pick(crcs(2, 9, 9), ["own", None], {0x30000: 1}) == ("older", [b40, b50])
    assert pick(crcs(2, 4, 9), ["own", None], {0x30000: 1}) == ("first", [b50])         # held: a block only it has
    assert pick(crcs(2, 9, 9), ["own", None, "first"], {0x30000: 1}) == ("first", [b40, b50])           # or named
    del images["first"]
    assert pick(crcs(2, 9, 9), ["own", None], {0x40000: 1}) == ("own", [b30, b40, b50])
    assert pick(crcs(9, 9, 9), ["own", "old", None], {0x30000: 1}) == ("own", [b30, b40, b50])
    assert pick(crcs(2, 1, 9), ["own", "older"], {0x30000: 2, 0x40000: 1}) == ("older", [b40, b50])   # the fewest refusals
    assert pick(crcs(2, 1, 9), ["own", "older"], {0x30000: 1, 0x40000: 1}) == ("own", [b30, b50])
    assert pick(crcs(2, 2, 2), ["own"], {}, weak={0x40000}) == ("old", [b40])
    assert pick(crcs(1, 2, 9), ["own", "old"], {}, weak={0x40000}) == ("own", [b40, b50])              # a weak block is no loss
    twin = {"own": (crcs(1, 1, 1), -1), "old": (crcs(1, 1, 2), 0x14)}      # they differ in 0x50000 alone: a tie but for that
    assert S.pick_image(crcs(1, 1, 2), twin, ["own", "old"], {})[:2] == ("old", [])         # whole goes first, whatever the order
    assert pick({**crcs(2, 2, 9), (0x20000, 0x30000): 5}, ["own", None], {}) is None

  @pytest.mark.parametrize("weak", [True, False])
  def test_a_block_cut_on_its_last_page_is_rewritten_even_where_it_reads_right(self, car, weak):
    c = car("stock")

    def cut(req):
      if req[0] == 0x37 and c.eps.xfer[0] == 0x40000:
        c.eps._answer(req)                 # every page reads right; the last one was cut
        raise Crash
    c.eps.on_request = cut
    assert not c.tap("install") and c.journal()["open"] == ["0x40000", "0x50000"]
    if not weak:
      c.d.store().set_journal({**c.journal(), "open": []})          # an old kit's journal cannot name it
    c.eps.erases = {0x30000: ["locked"]}
    assert not c.tap("restore_stock") and c.journal()["open"] == (["0x40000", "0x50000"] if weak else ["0x50000"])
    n = len(c.eps.tried)
    assert c.tap("restore_stock") and c.held() == "new" and (0x40000 in c.eps.tried[n:]) is weak and "open" not in c.journal()

  def test_a_weak_block_that_refuses_is_left(self, car):
    c = car("old")
    c.eps.erases = {0x40000: ["locked"]}
    assert not c.tap("restore_stock")
    c.d.store().set_journal({**c.journal(), "open": ["0x40000"]})
    assert c.tap("restore_stock") and c.held() == "old" and c.eps.tried.count(0x40000) == 1

  def test_a_failed_check_is_not_a_refused_erase(self, car):
    c = car("stock")
    crc, answer = [0], c.eps._answer

    def refuse_the_twelfth(req):
      crc[0] += req[:4] == b"\x31\x01\xFF\x01"
      return b"\x7F\x31\x72" if crc[0] == 12 and req[:4] == b"\x31\x01\xFF\x01" else answer(req)
    c.eps._answer = refuse_the_twelfth               # after 0x50000 was erased
    assert not c.tap("install") and "lock_refusal" not in c.journal()
    assert c.page()[1] == ["finish", "restore_stock"] and c.recover("finish") == "new"

  @pytest.mark.parametrize("after", [False, True])
  def test_a_full_disk_stops_a_flash_only_before_the_first_erase(self, car, monkeypatch, after):
    c = car("old")
    write = S._write_json

    def full(path, obj):
      if bool(c.eps.tried) is after:
        raise OSError("disk full")
      write(path, obj)
    monkeypatch.setattr(S, "_write_json", full)
    assert c.tap("update") is after
    assert (c.held() == "new" and len(c.eps.tried) == 2) if after else (c.held() == "old" and not c.eps.tried)

  @pytest.mark.parametrize("what", ["journal.json", "erase_cycles.json", "marker_writes.json", ".log", ""])
  @pytest.mark.parametrize("lasting", [True, False])
  @pytest.mark.parametrize("action", ["update", "restore_stock"])
  def test_no_write_the_disk_refuses_stops_a_flash_after_the_first_erase(self, tmp_path, monkeypatch, what, lasting, action):
    """The n-th write (and, lasting, every one after it) refused, for each n: before the first erase nothing is erased,
    after it the flash ends as if nothing had happened, and what was refused is on the disk once it has room."""
    write, real_open = S._write_json, open
    want = {"update": "new", "restore_stock": "stock"}[action]
    for at in range(1, 200):
      (tmp_path / str(at)).mkdir()
      c = Car(tmp_path / str(at), monkeypatch, "old")
      c.page()
      left, tried_at = [at], []

      def refuse(path, left=left, tried_at=tried_at, c=c):
        if not path.endswith(what) or left[0] < 0:
          return
        left[0] -= 1
        if left[0] <= 0:
          tried_at.append(len(c.eps.tried))
          left[0] = 0 if lasting else -1
          raise OSError(28, "No space left on device")

      class Log:
        def __init__(self, path):
          self.path, self.f = path, real_open(path, "a")

        def write(self, t, refuse=refuse):
          refuse(self.path)
          self.f.write(t)

        def flush(self):
          self.f.flush()

        def close(self, refuse=refuse):
          self.f.close()
          refuse(self.path)
      monkeypatch.setattr(S, "_write_json", lambda path, obj, refuse=refuse: refuse(path) or write(path, obj))
      monkeypatch.setattr(S, "open", lambda path, mode="r", Log=Log: Log(path) if mode == "a" else real_open(path, mode), raising=False)
      c.d._run(action)
      ok = c.d.result["ok"]
      if c.eps.tried:
        assert ok and c.held() == want and not c.d.params.get_bool("EpsFlashLock"), (at, tried_at, c.d.result)
      else:
        assert not ok and c.held() == "old" and c.eps.where == "app", (at, tried_at, c.d.result)
      left[0] = -1                                     # room again
      if ok:
        c.d.store().flush()                            # the main loop, with no session running
        assert not [p for p in S._UNSAVED if p.startswith(str(c.tmp_path))]
        done = json.loads(real_open(c.d.store().cycles_path).read())["erase_cycles"]
        assert done == {f"0x{a:05X}": c.eps.tried.count(a) for a in KIT if a in c.eps.tried}
        assert json.loads(real_open(c.d.store().journal_path).read())["phase"] == "done"
      if not tried_at:
        break
    assert 1 < at < 199

  @pytest.mark.parametrize("text", ["", "{", "[]", "null", '{"erase_cycles": []}', '{"erase_cycles": {"0x50000": "x"}}'])
  @pytest.mark.parametrize("name", ["erase_cycles.json", "backup.json", "journal.json", "marker_writes.json", "car_watch.json"])
  def test_no_unreadable_file_bars_a_recovery(self, car, name, text):
    """What an older kit leaves on a full disk (an empty erase_cycles.json), and the same for every file the kit reads."""
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update") and c.d.store().cycles()["0x50000"] == 1
    there = glob.glob(os.path.join(str(c.tmp_path), "**", name), recursive=True)
    for p in there or [str(c.tmp_path / name)]:
      with open(p, "w") as f:
        f.write(text)
    c.boot_comma()
    if name == "backup.json" and text == "[]":
      return                              # a list that can be read and is empty: this unit was never backed up
    assert "restore_stock" in c.page()[1]
    assert c.tap("restore_stock") and c.held() == "stock" and c.page()[1] == ["install"]
    assert c.d.store().cycles()["0x50000"] == c.eps.tried.count(0x50000) == 3      # one by the guard driver

  def test_the_counts_survive_an_empty_counter_of_an_older_kit(self, car):
    """Its journal has no copy: the logs do."""
    c = car("old")
    st = c.d.store()
    with open(os.path.join(st.logs, "20261201-000000_update.log"), "w") as f:
      f.write("== P/E cycles: 0x50000 erase #88\n== P/E cycles: 0x50000 erase #89\n== P/E cycles: 0x40000 erase #12\n")
    open(st.cycles_path, "w").close()
    assert st.cycles() == {"0x50000": 89, "0x40000": 12}
    assert c.tap("update") and c.d.store().cycles() == {"0x50000": 90, "0x40000": 13}
    assert "cannot be read" in open(c.d.status.log_path).read()
    open(st.cycles_path, "w").close()
    c.page()
    c.d._run("restore_stock")
    assert "part 3 of the EPS has reached its erase limit (90)" in c.d.result["msg"] and c.held() == "new"       # the limit still holds

  def wear(self, c, block, n=90):
    st = c.d.store()
    st.set_cycles({int(a, 16): k for a, k in st.cycles().items()} | {block: n})

  @pytest.mark.parametrize("block", KIT)
  @pytest.mark.parametrize("start", ["stock", "old", "new"])
  def test_a_running_unit_at_the_erase_limit_is_told_so(self, car, start, block):
    c = car(start)
    self.wear(c, block, 89)
    assert c.page()[1] == {"stock": ["install"], "old": ["update", "restore_stock"], "new": ["restore_stock"]}[start]
    self.wear(c, block)
    line = c.page()[0][1]
    on = [b for b, enabled in view.buttons(c.d.snapshot()) if enabled and b not in ("log", "backup")]
    if start == "old" and block == 0x30000:
      assert on == ["update"] and c.tap("update") and c.held() == "new"        # which does not need that part
      return
    assert on == [] and line == f"The EPS works. Part {S.PART[block]} has reached its erase limit: no more changes."
    for action in ("install", "update", "restore_stock"):
      c.d._run(action)
      assert not c.d.result["ok"] and not c.d.result["fatal"] and not c.eps.tried and c.held() == start
    assert not c.d.params.get_bool("EpsFlashLock")

  @pytest.mark.parametrize("block", KIT)
  @pytest.mark.parametrize("how", ["cut", "locked", "half"])
  def test_a_unit_in_its_boot_at_the_erase_limit_is_told_so_once(self, car, block, how):
    c = car("old")
    c.eps.erases = {0x50000 if how == "cut" else 0x40000: [how, "ok"] if how != "locked" else [how]}
    assert not c.tap("update")
    self.wear(c, block)
    before = self.files(c)
    for _ in range(3):
      n = len(c.eps.tried)
      if c.eps.where == "app" or c.tap("restore_stock"):
        break
      assert len(c.eps.tried) == n and self.files(c) == before and view.status(c.d.snapshot())[1] == view.REASONS["worn"][1]
    if how != "cut" and (block == 0x30000 or how == "locked") and block != 0x50000:
      assert c.held() == "old"                    # completed without that part
      return
    want = (["finish"] if how == "cut" and block == 0x30000 else []) + ["restore_stock"]         # an update does without 0x30000
    assert c.page() == (("No steering assist", view.REASONS["worn"][1]), want)                    # a wrong count is not guessed down

  def test_the_guard_drivers_erase_may_pass_the_limit_by_one(self, car):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")                    # half erased, its end words left: the guard driver erases it first
    self.wear(c, 0x50000, 89)
    assert c.tap("restore_stock") and c.held() == "stock" and c.d.store().cycles()["0x50000"] == 91

  @pytest.mark.parametrize("where", ["identify", "check_after", "crc_entries"])
  @pytest.mark.parametrize("step", ["erased", "written"])
  def test_any_error_after_an_erase_ends_fatal_on_the_page(self, car, monkeypatch, where, step):
    c = car("old")

    def broken(*a, **kw):
      raise RuntimeError("boom")
    target = (S, where) if where != "check_after" else (U.EpsFlasher, where)

    def hook(req):
      if (req[:4] == b"\x31\x01\xFF\x00") if step == "erased" else (req[0] == 0x11 and c.eps.tried):
        monkeypatch.setattr(*target, broken)
        if step == "erased":
          raise RuntimeError("boom")
    c.page()
    c.eps.on_request = hook
    c.d._run("update")
    assert c.d.result["fatal"] and c.d.status.d["state"] == "fatal" and not c.d.params.get_bool("EpsFlashSession")
    assert "Nothing changed" not in view.status(c.d.snapshot())[1] and "Stopped after an erase." in view.log_lines(c.d.status.snapshot())

  def test_a_worker_that_dies_leaves_no_running_page(self, car, monkeypatch):
    c = car("old")
    monkeypatch.setattr(c.d, "_operate", lambda action: 1 / 0)
    c.d._run("update")
    assert c.d.status.d["state"] == "failed" and not c.d.params.get_bool("EpsFlashSession")
    c.d.status.set(erased=True)
    c.d._run("update")
    assert c.d.status.d["state"] == "fatal"

  @pytest.mark.parametrize("case", ["daemon restart", "crash before start()", "reboot", "clock back", "clock forward", "no fields", "old kit's page",
                                    "slow device", "pressed now"])
  def test_only_a_tap_of_now_is_run(self, car, monkeypatch, case):
    """The review's case: a restore given to a daemon that died was run, and erased, by the next one."""
    c = car("old")
    clock, boot = [1000.0], ["boot A"]
    for m in (page, epsflashd):
      monkeypatch.setattr(m, "boot_clock", lambda: clock[0])
      monkeypatch.setattr(m, "boot_id", lambda: boot[0])
    monkeypatch.setattr(epsflashd.Daemon, "update", lambda self: None)
    cmd = {"cmd": "restore_stock", "id": 1, "parked": True, **page.stamp()}
    c.page()
    shown = c.page()
    wall = time.time                      # noqa: TID251
    if case == "daemon restart":
      c.d.params.put(epsflashd.COMMAND, cmd)
      c.boot_comma()                      # start() removes it
      assert not c.d.params.get(epsflashd.COMMAND)
    elif case == "crash before start()":
      c.d.last_cmd_id, clock[0] = None, 1020.0
    elif case == "reboot":
      boot[0], clock[0] = "boot B", 1003.0
    elif case in ("clock back", "clock forward"):       # the wall clock has no say
      jump = -86400 * 400 if case == "clock back" else 86400 * 400
      monkeypatch.setattr(time, "time", lambda: wall() + jump)
      clock[0] = 1000.4
    elif case == "no fields":
      cmd = {k: v for k, v in cmd.items() if k not in ("at", "boot")}
    elif case == "old kit's page":
      cmd = {"cmd": "restore_stock", "id": 1, "t": 1000.0, "at": True, "boot": None}
    elif case == "slow device":
      clock[0] = 1006.0
    if case != "daemon restart":
      c.d.params.put(epsflashd.COMMAND, cmd)
    c.d.step()
    wait(c.d)
    runs = case in ("clock back", "clock forward", "slow device", "pressed now")
    assert not c.d.params.get(epsflashd.COMMAND) and bool(c.eps.tried) is runs and c.held() == ("stock" if runs else "old")
    if not runs:                          # dropped: the page is as it was, and the next tap works
      assert c.d.status.d["state"] != "running" and c.page() == shown
      c.d.params.put(epsflashd.COMMAND, {"cmd": "restore_stock", "id": 2, **page.stamp()})
      c.d.step()
      wait(c.d)
      assert c.held() == "stock"

  def test_a_broken_command_is_dropped(self, car, monkeypatch):
    c = car("old")
    monkeypatch.setattr(epsflashd.Daemon, "update", lambda self: None)
    for raw in ([1], "{", "[]", 5):
      c.d.params.put(epsflashd.COMMAND, raw)
      epsflashd.tick(c.d, publish=False)
      assert not c.d.params.get(epsflashd.COMMAND) and c.d.worker is None

  def test_the_boot_clock_is_one_for_all_processes(self):
    import subprocess
    import sys
    code = "import time; print(time.clock_gettime(getattr(time, 'CLOCK_BOOTTIME', time.CLOCK_MONOTONIC)))"
    a = page.boot_clock()
    b = float(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout)
    assert a <= b <= page.boot_clock() and page.stamp()["boot"] == page.boot_id() != ""

  BREAK = {      # one thing wrong with one file, from the V6 session's list
    "journal, half": lambda s: open(s.journal_path, "r+").truncate(60), "journal, empty": lambda s: open(s.journal_path, "w").close(),
    "journal, a folder": lambda s: (os.remove(s.journal_path), os.mkdir(s.journal_path)),
    "journal, no rights": lambda s: os.chmod(s.journal_path, 0),
    "journal, endless": lambda s: open(s.journal_path, "w").write('{"a":' + "[" * 200000),
    "backup list, empty": lambda s: open(s.backup_path, "w").close(), "backup list, gone": lambda s: os.remove(s.backup_path),
    "counts, empty": lambda s: open(s.cycles_path, "w").close(),
    "counts, a folder": lambda s: (os.path.exists(s.cycles_path) and os.remove(s.cycles_path), os.mkdir(s.cycles_path)),
    "key file, a folder": lambda s: None, "blocked, garbage": lambda s: open(s.blocked_path, "w").write('{"why": 5}'),
    "blocked, a folder": lambda s: os.mkdir(s.blocked_path), "marker, garbage": lambda s: open(s.marker_path, "w").write("[["),
    "marker, a folder": lambda s: (os.path.exists(s.marker_path) and os.remove(s.marker_path), os.mkdir(s.marker_path)),
    "a foreign journal, a folder": lambda s: os.mkdir(os.path.join(s.unit_dir, "journal.foreign.7.json")),
    "50 foreign, and more a folder": lambda s: ([open(os.path.join(s.unit_dir, f"journal.foreign.{i}.json"), "w").write(str(i)) for i in range(1, 51)],
                                                os.mkdir(os.path.join(s.unit_dir, "journal.foreign.more")), open(s.journal_path, "r+").truncate(60)),
  }

  @pytest.mark.parametrize("which", BREAK)
  @pytest.mark.parametrize("start,action", [("old", "update"), ("stock", "install"), ("new", "restore_stock")])
  def test_one_file_out_of_order_never_bars_the_restore(self, car, which, start, action):
    c = car(start)
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap(action)
    st = c.d.store()
    before = open(st.journal_path, "rb").read()
    self.BREAK[which](st)
    c.boot_comma()
    assert "restore_stock" in c.page()[1] and c.tap("restore_stock") and c.held() == "stock" and c.page()[1] == ["install"]
    if which == "journal, no rights":
      kept = os.path.join(st.unit_dir, "journal.foreign.1.json")
      os.chmod(kept, 0o600)
      assert open(kept, "rb").read() == before

  def test_a_journal_that_can_neither_be_read_nor_moved(self, car, monkeypatch):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    st = c.d.store()
    os.remove(st.journal_path)
    os.mkdir(st.journal_path)
    monkeypatch.setattr(S.os, "rename", lambda a, b: (_ for _ in ()).throw(OSError(1, "Operation not permitted")))
    c.boot_comma()
    assert c.tap("restore_stock") and c.held() == "stock" and "going on with the journal in memory" in open(c.d.status.log_path).read()

  def test_finish_is_not_offered_where_it_would_only_stop(self, car):
    """An update's journal with a block refused twice and no lock_refusal: closed, so only the restore is left."""
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    c.d.store().set_journal({**c.journal(), "refused": {"0x40000": 2}})
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "stock"

  @pytest.mark.parametrize("locked", [True, False])
  def test_a_stop_before_the_erase_leaves_the_lock_as_it_was(self, car, locked):
    c = car("stock")
    c.page()                              # the EPS is read first, or the press ends before it reaches the EPS
    c.d.params.put_bool("EpsFlashLock", locked)
    asked = []
    c.eps.on_request = lambda req: asked.append(bytes(req[:4]))
    c.d.cancel_flag.set()
    c.d._run("install")
    assert asked.count(b"\x31\x01\xFF\x01") >= 9 and not c.eps.tried and c.journal()["phase"] == "aborted before erase"
    assert not c.d.result["ok"] and c.d.params.get_bool("EpsFlashLock") is locked and c.held() == "stock"

  def test_blocks_left_open_stay_known_after_a_stop_before_the_erase(self, car):
    c = car("old")
    c.eps.erases = {0x40000: ["cut", "ok"]}
    assert not c.tap("update") and c.journal()["open"] == ["0x40000", "0x50000"]
    for b in ("finish", "restore_stock"):
      c.page()
      c.d.cancel_flag.set()
      c.d._run(b)
      c.d.cancel_flag.clear()
      assert not c.d.result["ok"] and c.journal()["open"] == ["0x40000", "0x50000"] and "erasing" not in c.journal()
    # the last stop there is: 0x50000 is noted as begun, and then its count cannot be saved, so it is not
    c.d.store().set_journal({**c.journal(), "open": ["0x40000"]})
    c.page()
    write, n = S._write_json, len(c.eps.tried)

    def refuse(path, obj):
      if "0x50000" in (c.journal() or {}).get("open", []) or refused:
        refused.append(path)
        raise OSError(28, "No space left on device")
      write(path, obj)
    refused = []
    c.monkeypatch.setattr(S, "_write_json", refuse)
    c.d._run("restore_stock")
    assert view.status(c.d.snapshot()) == view.REASONS["storage"] and len(c.eps.tried) == n and refused
    assert c.journal()["open"] == ["0x40000"] and "erasing" not in c.journal()

  @pytest.mark.parametrize("how", ["check", "backup"])
  def test_the_marks_survive_a_check_and_a_backup(self, car, monkeypatch, how):
    c = car("old")
    c.eps.erases = {0x40000: ["locked"]}
    assert not c.tap("update") and c.tap("restore_stock") and c.journal()["refused"] == {"0x40000": 1}
    c.d.params.put_bool("EpsFlashLock", True)
    if how == "check":
      assert c.tap("check")
    else:
      self.back_up(c, monkeypatch)
    j = c.journal()
    assert j["direction"] == "check" and j["refused"] == {"0x40000": 1} and j["locked"] and not c.d.params.get_bool("EpsFlashLock")

  def test_a_worn_block_is_asked_for_last(self, car):
    """0x30000 (stock) refused once, 0x40000 (old) at its limit: stock would need the worn one, the old release the refused one."""
    c = self.cut_unit(car)
    c.eps.flash[0x30000:0x40000] = c.img["stock"][0x30000:0x40000]
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "lock_refusal": "later", "refused": {"0x30000": 1},
                             "source_sha256": P.sha256(c.img["old"]), "target_sha256": P.sha256(c.img["stock"]), "prior_sha256": P.sha256(c.img["old"])})
    self.wear(c, 0x40000)
    assert c.tap("restore_stock") and c.held() == "old" and 0x40000 not in c.eps.tried and 0x30000 in c.eps.tried

  @pytest.mark.parametrize("open_", [[], ["0x50000"]])
  def test_stock_whole_at_the_erase_limit_is_released(self, car, open_):
    """The review's test_w: the 90th erase, and the comma dies after the last block was written. It needs no erase any more."""
    c = car("stock")
    c.eps.writ = True
    c.d.store().set_journal({"direction": "restore", "phase": "erased", "resume": True, "source_sha256": P.sha256(c.img["old"]),
                             "target_sha256": P.sha256(c.img["stock"]), "open": open_})
    self.wear(c, 0x50000)
    assert c.tap("restore_stock") and not c.eps.tried and c.held() == "stock" and not c.d.params.get_bool("EpsFlashLock")

  def test_a_release_is_read_back_before_the_lock_goes(self, car):
    c = car("old")
    c.eps.writ, c.eps.erases = True, {0x50000: ["locked"]}
    c.d.store().set_journal({"direction": "restore", "phase": "aborted after erase", "lock_refusal": "first", "refused": {"0x50000": 1},
                             "source_sha256": P.sha256(c.img["old"]), "target_sha256": P.sha256(c.img["stock"])})
    c.d.params.put_bool("EpsFlashLock", True)
    c.page()
    n = [0]

    def on(req):
      n[0] += req[0] == 0x11
      if n[0] == 2 and req[0] == 0x11:                    # as it starts, a byte is not what the boot read
        c.eps.flash[0x20100] ^= 1
    c.eps.on_request = on
    c.d._run("restore_stock")
    assert not c.d.result["ok"] and c.d.params.get_bool("EpsFlashLock") and c.journal()["phase"] == "releasing"

  def test_a_dump_file_that_is_not_stock_is_never_taken_for_one(self, car):
    c = car("old")
    st = c.d.store()
    os.remove(os.path.join(st.dumps, "c1.bin"))
    os.remove(st.backup_path)
    for n, img in (("a.bin", c.img["old"]), ("b.bin", c.img["stock"][:-1] + b"\0"), ("c.bin", b"")):
      with open(os.path.join(st.dumps, n), "wb") as f:
        f.write(img)
    assert st.restore_entry() is None and c.page()[1] == []
    with open(os.path.join(st.dumps, "d.bin"), "wb") as f:
      f.write(c.img["stock"])
    assert st.restore_entry()["code"] == "d.bin" and c.page()[1] == ["update", "restore_stock"]

  def test_an_update_to_a_release_this_version_does_not_offer(self, car, monkeypatch):
    """V5.2 to V5.3, cut; then back on a version without V5.3. It was being written, but it cannot be finished here."""
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    monkeypatch.setattr(R, "V53_RELEASED", False)
    c.boot_comma()
    assert c.page() == (("Flash unfinished", "This version cannot finish it. Restore stock."), ["restore_stock"])
    c.d._run("finish")
    assert not c.d.result["ok"] and c.tap("restore_stock") and c.held() == "stock" and c.page()[1] == ["install"]

  def test_a_restore_in_the_boot_needs_no_release(self, car):
    c = car("old")
    c.eps.erases = {0x50000: ["cut", "ok"]}
    assert not c.tap("update")
    for f in (c.tmp_path / "patches").iterdir():
      f.unlink()
    c.boot_comma()
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "stock"
    assert c.page() == (("Stock firmware", view.NO_RELEASE), ["backup"])

  @pytest.mark.parametrize("many", [False, True])
  def test_a_disk_that_cannot_keep_a_foreign_journal(self, car, monkeypatch, many):
    """No empty or half copies, none on a page update, the journal itself untouched until a whole copy is there; also when a next
    action comes while ours still waits in memory, and with the numbered files used up."""
    c = car("old")
    st = c.d.store()
    raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done"})
    for k in range(S.MAX_FOREIGN if many else 0):
      with open(os.path.join(st.unit_dir, f"journal.foreign.{k + 1}.json"), "w") as f:
        f.write(str(k))
    kept = self.kept(c)
    real, full, tries = open, [True], [0]

    class Full:
      def __init__(self, f):
        self.f = f

      def write(self, b):
        tries[0] += 1
        raise OSError(28, "No space left on device")

      def __enter__(self):
        return self

      def __exit__(self, *a):
        self.f.close()
    c.monkeypatch.setattr(S, "open", lambda p, m="r", real=real, full=full, **kw: Full(real(p, m, **kw)) if full[0] and "foreign" in str(p) and m[0] in "wxa"
                          else real(p, m, **kw), raising=False)
    c.d.params.put_bool("EpsFlashLock", True)
    assert c.tap("check") and tries[0] == 1
    for _ in range(30):
      c.d.snapshot()
    assert tries[0] == 1 and self.kept(c) == kept and real(st.journal_path, "rb").read() == raw
    for _ in range(3):
      st.flush()
    assert tries[0] == 4 and self.kept(c) == kept and real(st.journal_path, "rb").read() == raw
    full[0] = False
    if many:
      st.flush()
    else:
      assert c.tap("update") and c.held() == "new"
    new = {k: v for k, v in self.kept(c).items() if k not in kept}
    assert new == ({"journal.foreign.more": raw + b"\n"} if many else {"journal.foreign.1.json": raw})
    assert json.load(real(st.journal_path))["direction"] == ("check" if many else "update")
    c.monkeypatch.setattr(S, "_write_json", lambda p, o: (_ for _ in ()).throw(OSError(28, "full")))      # only ours is refused now
    more = self.kept(c)
    for _ in range(5):
      self.put_journal(c, raw)
      st.keep_journal({"direction": "check", "phase": "done"})
      st.flush()
    assert self.kept(c) == more

  def test_the_warning_of_a_refusal_is_not_hidden_by_a_newer_versions_note(self, car):
    c = car("old")
    c.d.store().set_journal({**c.journal(), "newer_open": ["0x10000"]})
    assert c.page()[0] == ("Angle firmware", view.NEWER_OPEN)
    c.d.store().set_journal({**c.journal(), "refused": {"0x40000": 1}, "locked": True})
    title, line = c.page()[0]
    assert title == "Newer flash open" and line == view._warning("Part 2", False) and "steering: slide" in view.slider("update", c.d.snapshot())

  # ---- the angle lock is one param of the comma, EpsFlashLock, that this kit and a newer one share

  def test_our_lock_can_be_cleared_by_another_kit(self, car):
    """Our half of "ours locked, theirs clears": the param is all there is. Once their kit proved its own image and wrote its journal,
    nothing here locks again, at the start or on the page, and the page still says it does not know the image."""
    c = car("old")
    c.eps.flash[0x10100] ^= 1                       # theirs is running
    assert not c.d.params.get_bool("EpsFlashLock")
    c.page()
    c.d._run("check")
    assert c.d.params.get_bool("EpsFlashLock") and c.page() == (("Unknown firmware", view.RUNS["unknown"]), ["check"])
    c.d.params.put_bool("EpsFlashLock", False)
    self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done"})
    c.boot_comma()
    assert c.page()[0] == ("Unknown firmware", view.FOREIGN_CARD) and not c.d.params.get_bool("EpsFlashLock")

  def test_another_kits_lock_is_cleared_by_our_proof_only(self, car):
    """Our half of "theirs locked, ours clears": nine CRCs equal to an image we know. Their journal is kept, and nothing locks again."""
    c = car("old")
    raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "erased"})
    c.boot_comma()                                  # an unfinished journal, whoever's: locked at every start
    assert c.d.params.get_bool("EpsFlashLock")
    c.eps.flash[0x10100] ^= 1
    c.page()
    assert not c.tap("check") and c.d.params.get_bool("EpsFlashLock") and c.page() == (("Unknown firmware", view.RUNS["part"]), ["check"])
    c.eps.flash[0x10100] ^= 1                       # their kit put V5.2 back
    assert c.tap("check") and not c.d.params.get_bool("EpsFlashLock") and list(self.kept(c).values()) == [raw]
    c.boot_comma()
    assert not c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["update", "restore_stock"]

  @pytest.mark.parametrize("locked", [True, False])
  @pytest.mark.parametrize("journal", ["ours", "newer, done", "newer, held", "none", "broken"])
  @pytest.mark.parametrize("runs", ["old", "old, damaged", "newer", "newer, damaged", "stock"])
  def test_one_check_leaves_the_lock_as_the_unit_deserves(self, car, runs, journal, locked):
    """The V6 session's lockstep, sequence A: what runs, whose journal, and the lock as another kit left it; then one check here."""
    c = car("stock" if runs == "stock" else "old")
    if "newer" in runs:
      c.eps.flash[0x10100] ^= 1
    if "damaged" in runs:
      c.eps.flash[0x4C100:0x4C104] = b"\x12\x34\x56\x78"
    c.eps.flash[:] = checksums.fix(bytes(c.eps.flash)) if "," in runs else c.eps.flash
    held = {"direction": "restore", "phase": "released", "source_sha256": self.EE, "target_sha256": "stock", "held_sha256": self.EE,
            "refused": {"0x40000": 1}, "locked": True, "v6_hold": True, "lock_refusal": "later"}
    raw = None
    if journal == "none":
      if os.path.exists(c.d.store().journal_path):
        os.remove(c.d.store().journal_path)
    elif journal != "ours":
      raw = self.put_journal(c, {"newer, done": {**self.FOREIGN_JOURNALS[0], "phase": "done"}, "newer, held": held, "broken": b"{"}[journal])
    c.d.params.put_bool("EpsFlashLock", locked)
    c.boot_comma()
    offered, before = "check" in c.page()[1], c.d.params.get_bool("EpsFlashLock")
    good = runs in ("old", "stock")
    c.d._run("check")
    now = c.d.params.get_bool("EpsFlashLock")
    assert offered or not before              # a lock is never on without its button
    assert c.d.result["ok"] is good and now is not good
    if raw is not None:
      assert raw == open(c.d.store().journal_path, "rb").read() if not good else raw in self.kept(c).values()

  def test_a_damaged_release_is_locked_whoevers_journal_it_is(self, car):
    """One bad byte in a part no check of the application covers: it runs, and sends the pair that may steer."""
    for foreign in (True, False):
      c = car("old")
      if foreign:
        self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done"})
      before = open(c.d.store().journal_path, "rb").read()
      c.eps.flash[0x20100] ^= 1
      c.page()
      c.d._run("check")
      assert not c.d.result["ok"] and c.d.params.get_bool("EpsFlashLock") and open(c.d.store().journal_path, "rb").read() == before
      assert c.page()[0] == ("Unknown firmware", view.RUNS["unknown"])
      self.again(c)

  @pytest.mark.parametrize("block", [0x50000, 0x40000])
  def test_a_refusal_on_a_full_disk_is_still_known_afterwards(self, car, monkeypatch, block):
    c = car("old")
    c.eps.erases = {block: ["locked"]}
    write, full = S._write_json, [True]

    def refuse(path, obj):
      if c.eps.tried and full[0]:
        raise OSError(28, "No space left on device")
      write(path, obj)
    monkeypatch.setattr(S, "_write_json", refuse)
    assert not c.tap("update") and c.journal()["refused"] == {f"0x{block:05X}": 1} and c.page()[1] == ["restore_stock"]
    full[0] = False
    c.d.store().flush()
    assert json.loads(open(c.d.store().journal_path).read())["refused"] == {f"0x{block:05X}": 1}
    assert c.recover() == "old" and c.eps.tried.count(block) == 1

  def test_no_erase_is_begun_on_a_full_disk(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    assert S.Store(str(tmp_path), "V").free_mb() > 0
    monkeypatch.setattr(S.Store, "free_mb", lambda self: 3.0)
    gates = [g for g in d.gates(S.VOLTAGE_ERASE_MV) if "storage" in g]
    assert gates == ["storage full: 3 MB free, need 32 MB"] and not [g for g in d.gates(S.VOLTAGE_BACKUP_MV) if "storage" in g]
    assert view.gate_text(gates) == "The comma's storage is full. Delete drives, then try again."
    monkeypatch.setattr(S.Store, "free_mb", lambda self: 5000.0)
    assert not [g for g in d.gates(S.VOLTAGE_ERASE_MV) if "storage" in g]

  # ---- the comma of another car: its angle lock came along, its records did not

  def back_up(self, c, monkeypatch, reads=None):
    """A backup's reads, of what the unit holds."""
    reads = iter(reads or [])
    reader = SimpleNamespace(restarts=0, read=lambda a, n, progress=None: next(reads, bytes(c.eps.flash)) if n == ccp.CODE[1] else bytes(n))
    monkeypatch.setattr(S, "read_assist_set", lambda r: (5, None))
    ctx = S.Ctx(c.eps, c.d.store(), S.Status(), S.load_patches(c.d.patch_dirs), lambda mv, **kw: [], None, None,
                lambda on: c.d.params.put_bool("EpsFlashLock", on), was_locked=c.d.params.get_bool("EpsFlashLock"))
    S._backup_reads(ctx, reader, S.identify(ctx), "20261221-000000")

  @staticmethod
  def lose_dump(c):
    st = c.d.store()
    for n in [st.backup_path, os.path.join(st.dumps, "c1.bin"), st.journal_path]:
      if os.path.exists(n):
        os.remove(n)

  @staticmethod
  def unknown(c, name) -> bytes:
    """An image that is neither stock nor a release, with its checksums put right (it starts) unless it says otherwise."""
    stock, old, new = c.img["stock"], c.img["old"], c.img["new"]
    hurt, minus, rest = (0x4C010, b"\x12\x34"), (0x37ED7, b"-"), (0x20100, b"\x12\x34")
    b = bytearray(image(9))                         # another stock version: every block differs, the caves are blank
    b[0x37F16:0x37F18], b[0x37ED6:0x37ED8] = b"\xE0C", b"\xE2-"
    b[0x4C000:0x4C200], b[0x51000:0x51100] = b"\xFF" * 0x200, b"\xFF" * 0x100
    for lo, hi in B1.CAVE:                # V6's windows too: all blank in the real stock image
      b[lo:hi] = b"\xFF" * (hi - lo)
    b[0xC000:0xC002], b[0x5FFFE:] = b"\x48\x37", b"\xB7\xC8"
    img = {
      "damaged": patched(new, [hurt]), "damaged, checksums wrong": patched(new, [hurt]), "damaged outside too": patched(new, [hurt, rest]),
      "damaged, stock's number": patched(new, [hurt, minus]), "a release with stock's number": patched(new, [minus]),
      "damaged in and out, stock's number": patched(new, [hurt, minus, rest]), "two releases mixed": old[:0x50000] + new[0x50000:],
      "two mixed, stock's number": patched(old[:0x50000] + new[0x50000:], [minus]),
      "a fork": patched(stock, [(0x37ED7, b"+"), (0x45000, b"its own code" * 9), (0x20100, b"fork")]),
      "a fork, stock's number": patched(stock, [(0x45000, b"its own code" * 9)]),
      "an early build": patched(stock, [(0x37ED7, b"+"), (0x4C020, b"an early one" * 5)]),
      "only the way in": patched(bytes(b), [(0x48C00, b"\0\x04\xC0\x10")]), "only the cave": patched(bytes(b), [(0x4C020, b"code")]),
      "a byte of stock, our blocks": patched(stock, [(0x45000, b"\x12\x34")]), "a byte of stock, elsewhere": patched(stock, [rest]),
      "another stock version": bytes(b), "another number": patched(bytes(b), [(0x37F17, b"D")]),
    }[name]
    return img if "wrong" in name else checksums.fix(img)

  # by a backup (every byte read), by a check (nine CRCs): True locks, None leaves the lock as it was
  WHO_LOCKS = {"damaged": (True, True), "damaged, checksums wrong": (True, True), "damaged outside too": (True, True),
               "damaged, stock's number": (True, True), "a release with stock's number": (True, True), "two releases mixed": (True, True),
               "two mixed, stock's number": (True, True), "a fork": (True, True), "a fork, stock's number": (True, True),
               "an early build": (True, True), "only the way in": (True, None), "only the cave": (True, None),
               "a byte of stock, our blocks": (True, True), "a byte of stock, elsewhere": (None, None),
               "damaged in and out, stock's number": (True, None), "another stock version": (None, None), "another number": (None, None)}

  @pytest.mark.parametrize("locked", [False, True])
  @pytest.mark.parametrize("how", ["backup", "backup, stock dump here", "check"])
  @pytest.mark.parametrize("name", WHO_LOCKS)
  def test_what_may_steer_by_angle_is_locked_and_nothing_else(self, car, monkeypatch, name, how, locked):
    """The lock stops all of openpilot's steering, torque too. So an image that is or may be angle firmware gets it, and a stock version
    we do not know does not lose its steering because its owner made a backup.
    Stock with a damaged byte: in our three blocks it is our stock with other content, which is what an angle image is, so it locks;
    elsewhere nothing of an angle image is there and it does not. (A real one with a wrong checksum does not start at all.)
    Damage in and out of our blocks with stock's part number: a check has only nine CRCs and cannot tell it from another stock version,
    so the lock stays as it was. Angle mode cannot start on it: opendbc chooses it by the exact part number KSD5+3210X+C+00, so such a
    unit gets torque mode, and the panda then refuses angle frames. A backup, which reads the bytes, locks it."""
    c = car("new")
    c.eps.flash[:] = self.unknown(c, name)
    if how == "backup":
      self.lose_dump(c)
    c.d.params.put_bool("EpsFlashLock", locked)
    c.page()
    if how == "check":
      c.d._run("check")
      assert not c.d.result["ok"]
    else:
      self.back_up(c, monkeypatch)
    locks = self.WHO_LOCKS[name][how == "check"]
    # no journal and no dump of this unit, and nothing of an angle image in it: a lock that is on came from another car
    left = locked and how != "backup"
    assert c.d.params.get_bool("EpsFlashLock") is (left if locks is None else True)
    if name == "another number" and how == "check":
      return                                 # the page offers it no check
    title, line = c.page()[0]
    buttons = c.page()[1]
    assert title != "Stock firmware" and buttons and set(buttons) <= {"check", "backup"}       # never an install it would only stop
    if locks is None or "number" in name or "byte" in name or "only" in name:
      assert line == view.REASONS["unlisted" if c.d.params.get_bool("EpsFlashLock") else "other"][1]
    if how == "backup, stock dump here" and name in ("another stock version", "a byte of stock, elsewhere") and not locked:
      assert buttons == ["backup"] and "another image" in c.d.snapshot()["offers"]["why"]["flash"]
      c.d._run("install")                    # and asked all the same: it reads first, and stops
      assert not c.d.result["ok"] and not c.eps.tried and not c.d.params.get_bool("EpsFlashLock")
    # the way out: the EPS holds a release again
    c.eps.flash[:] = c.img["old"]
    c.page()
    self.back_up(c, monkeypatch)
    assert not c.d.params.get_bool("EpsFlashLock") and c.page()[0][0] in ("Angle firmware", "V5.2 firmware")

  def test_the_drawn_card_says_what_the_backup_found(self, car, monkeypatch):
    """Both screens draw view.card: the five steps must not ask for the same backup again. Right after it, too."""
    c = car("stock")
    self.lose_dump(c)
    for name, why in (("another stock version", "other"), ("damaged, stock's number", "unlisted")):
      c.eps.flash[:] = self.unknown(c, name)
      c.page()
      assert why == "unlisted" or view.card(c.d.snapshot()).title == "back up"
      self.back_up(c, monkeypatch)
      c.page()
      st = c.d.snapshot()
      assert view.card(st) == view.Card("unknown firmware", "", None, view.REASONS[why][1])
      assert view.card({**st, "action": "backup", "state": "done"}).detail == view.REASONS[why][1]
    c.eps.flash[:] = c.img["stock"]
    self.back_up(c, monkeypatch)
    c.page()
    assert c.d.snapshot()["offers"]["blocked"] is None and c.page()[1] == ["install"]
    for name in ("damaged, stock's number", "a fork"):         # a stock dump is here now, so check eps is offered: still what it found first
      c.eps.flash[:] = self.unknown(c, name)
      self.daemon_backup(c, monkeypatch, [])
      card = view.card(c.d.snapshot())
      assert c.d.result["ok"] and c.page()[1] == ["check"] and card.title == "backed up" and "openpilot will not steer" in card.detail, card

  @pytest.mark.parametrize("known", [True, False])
  def test_an_early_end_of_a_backup_leaves_no_unknown_angle_firmware_unlocked(self, car, monkeypatch, known):
    """Two reads that differ, and a list the disk does not take. A release this comma proved keeps its state after a bad transfer."""
    c = car("new")
    if not known:
      self.lose_dump(c)
      c.eps.flash[:] = self.unknown(c, "damaged")
    good = bytes(c.eps.flash)
    with pytest.raises(S.Abort):
      self.back_up(c, monkeypatch, [patched(good, [(0x4C010, b"\0")]), good])
    assert c.d.params.get_bool("EpsFlashLock") is not known
    c.d.params.put_bool("EpsFlashLock", False)
    monkeypatch.setattr(S.Store, "add_backup", lambda s, e: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    with pytest.raises(OSError):
      self.back_up(c, monkeypatch)
    assert c.d.params.get_bool("EpsFlashLock") is not known

  FREED = {"all hold": True, "checksums wrong": False, "reads differ": False, "its part number": False, "code where stock is blank": False,
           "a way into it": False, "our stock, changed blocks": False, "the angle page": False, "no stock part number": False,
           "a journal": False, "a journal that cannot be read": False, "only an old copy of one": False}

  @pytest.mark.parametrize("case", FREED)
  def test_a_lock_from_another_car_on_an_unknown_stock_version(self, car, monkeypatch, case):
    """The comma was moved with its lock on. The backup clears it only when every condition holds; here one at a time does not."""
    c = car("stock")
    self.lose_dump(c)
    img = self.unknown(c, {"its part number": "a fork", "code where stock is blank": "only the cave", "a way into it": "only the way in",
                           "our stock, changed blocks": "a byte of stock, our blocks"}.get(case, "another stock version"))
    c.eps.flash[:] = patched(img, [(0x45000, b"\x12\x34")]) if case == "checksums wrong" else img
    st = c.d.store()
    if case == "a journal":
      self.put_journal(c, {"direction": "check", "phase": "done"})
    elif case == "a journal that cannot be read":
      os.mkdir(st.journal_path)
    elif case == "only an old copy of one":
      open(os.path.join(st.unit_dir, "journal.foreign.1.json"), "w").close()
    elif case == "the angle page":
      c.eps.listen = lambda ids, s: [(0x6B3, bytes([0, 0, 0, 0, 0x15, 0x6A, 0xDB, 0]))]
    elif case == "no stock part number":
      monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0, identify=S.identify: {**identify(ctx, listen_s), "f188": "KSD5-3210X"})
    c.d.params.put_bool("EpsFlashLock", True)
    if case == "reads differ":
      with pytest.raises(S.Abort):
        self.back_up(c, monkeypatch, [img, patched(img, [(0x45000, b"\0")])])
    else:
      self.back_up(c, monkeypatch)
      assert st.blocked()["why"] == ("other" if self.FREED[case] else "part" if case == "its part number" else "unlisted")
    assert c.d.params.get_bool("EpsFlashLock") is not self.FREED[case]

  def test_copies_of_foreign_journals_that_cannot_be_read(self, car):
    """They are in nobody's way, and nothing is written over them."""
    for full in (False, True):
      c = car("old")
      st = c.d.store()
      for k in range(S.MAX_FOREIGN if full else 1):
        os.mkdir(os.path.join(st.unit_dir, f"journal.foreign.{k + 1}.json"))
      more = os.path.join(st.unit_dir, "journal.foreign.more")
      with open(more, "wb") as f:
        f.write(b"kept")
      os.chmod(more, 0)
      raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "done"})
      assert c.tap("check")
      with open(os.path.join(st.unit_dir, f"journal.foreign.{(S.MAX_FOREIGN if full else 1) + 1}.json"), "rb") as f:
        assert f.read() == raw
      os.chmod(more, 0o600)
      with open(more, "rb") as f:
        assert f.read() == b"kept"
      assert c.journal()["direction"] == "check"
      self.again(c)

  def test_the_part_number_the_eps_reports_locks_on_its_own(self, car, monkeypatch):
    """It says "+", and the bytes read show stock's "-" and nothing of an angle image: something is not what it says, so it locks."""
    c = car("stock")
    self.lose_dump(c)
    c.eps.flash[:] = img = self.unknown(c, "another stock version")
    assert S.may_be_angle(img, S.load_patches(c.d.patch_dirs)) is None
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0, identify=S.identify: {**identify(ctx), "f188": "KSD5+3210X+C+00", "modified": True})
    self.back_up(c, monkeypatch)
    assert c.d.params.get_bool("EpsFlashLock")

  @pytest.mark.parametrize("dump", [True, False])
  def test_a_driver_with_another_projects_firmware_is_told_what_he_loses_and_the_way_back(self, car, monkeypatch, dump):
    """As both screens draw it (view.card). While the lock is on: openpilot will not steer, and until when. Stock is back, by the other
    project's software: the press that lets it steer again, and why. In the boot, where nothing steers, the texts stay as they were."""
    c = car("stock")
    if not dump:
      self.lose_dump(c)
    press = lambda: c.d._run("check") if dump else self.back_up(c, monkeypatch)  # noqa: E731
    show = lambda: (c.page(), view.card(c.d.snapshot()))[1]  # noqa: E731
    c.eps.flash[:] = self.unknown(c, "a fork")
    assert "steer" not in show().detail.replace("steering assist", "") and not c.d.params.get_bool("EpsFlashLock")
    press()
    assert c.d.params.get_bool("EpsFlashLock")
    for card in (view.card(c.d.snapshot()), show()) if dump else (show(),):
      assert (card.title, card.detail) == ("unknown firmware", view.RUNS["unknown" if dump else "part"]), card
    assert all("openpilot will not steer until" in t and "stock" in t for t in view.RUNS.values())
    c.eps.flash[:] = c.img["stock"]
    card = show()
    assert card == view.Card(*(("check needed", "", None, view.UNLOCK_CHECK) if dump else ("back up", "", None, view.UNLOCK_BACKUP)))
    assert "let openpilot steer again" in card.detail and c.page()[1] == (["check"] if dump else ["backup"])
    if not dump:
      st = {**c.d.snapshot(), "gates_backup": ["ignition off"]}
      assert view.card(st).detail == view.UNLOCK_START and "let openpilot steer again" in view.UNLOCK_START
    press()
    assert not c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["install"] and "again" not in show().detail
    boot = {"identity": {"where": "boot", "d100": 1, "f188": "KJ01-3210X-A-00"}, "lock": True, "offers": {"restore": True, "blocked": "part"}}
    assert view.status(boot) == ("No steering assist", view.PART_CARD)
    pressed = {**boot, "state": "failed", "action": "restore_stock", "result": {"ok": False, "reason": "unknown"}}
    assert view.status(pressed) == ("Unknown firmware", view.FOREIGN_CARD)

  @pytest.mark.parametrize("dump", [True, False])
  @pytest.mark.parametrize("case", ["one is the proven image", "neither is", "neither is, nothing proven", "stock's number"])
  def test_two_reads_that_differ(self, car, monkeypatch, case, dump):
    """The review's test_u. A release the journal proves loses nothing to one bad transfer: the other read is that image. Else the lock
    goes on, and the page and the log say so and why, right after it and when the page is opened again, with the engine still running."""
    c = car("stock" if "stock" in case else "old")
    good, journal = bytes(c.eps.flash), c.journal()
    if not dump:
      self.lose_dump(c)
      if journal is not None:
        c.d.store().set_journal(journal)
    if "nothing" in case:
      os.remove(c.d.store().journal_path)
    hurt = patched(good, [(0x20100, b"\x12\x34")])
    reads = [good if "one is" in case else hurt, patched(hurt, [(0x50010, b"\0\1")])]
    self.daemon_backup(c, monkeypatch, reads)
    locks = "neither" in case
    st, log = c.d.snapshot(), " ".join(view.log_lines(c.d.status.snapshot()))
    assert not c.d.result["ok"] and c.d.params.get_bool("EpsFlashLock") is locks and c.d.store().backups() == ([] if not dump else c.d.store().backups()[:1])
    assert ("openpilot will not steer" in log) is locks and ("nothing changed" in log) is not locks
    if not locks:
      assert view.card(st).detail == ("Nothing changed. Try again." if dump or c.held() == "stock" else "V5.2. No stock backup here: no update, no restore.")
      return
    assert view.card(st).detail == view.REASONS["reads"][1] and "differ" in view.REASONS["reads"][1] and "will not steer" in view.REASONS["reads"][1]
    c.boot_comma()
    c.d.gates = lambda mv, **kw: ["engine running: switch it off, then 4 min"] if kw.get("keyed") else []
    c.page()
    assert view.card(c.d.snapshot()).detail == view.REASONS["reads"][1] and c.page()[1] == (["check"] if dump else ["backup"])
    c.d.gates = lambda mv, **kw: []
    if dump:                                 # either way out: nine CRCs, or a read that is whole
      c.d._run("check")
    else:
      self.daemon_backup(c, monkeypatch, [])
    c.page()
    assert not c.d.params.get_bool("EpsFlashLock") and c.d.store().blocked() is None and c.d.identity["recognized"]

  def daemon_backup(self, c, monkeypatch, reads):
    """The daemon's own back up; reads: what each pass returns, then what the unit holds."""
    got = list(reads)
    monkeypatch.setattr(S.C, "CcpReader", lambda *a, **k: SimpleNamespace(
      restarts=0, connect=lambda: None, disconnect=lambda: True,
      read=lambda a, n, progress=None: (got.pop(0) if got else bytes(c.eps.flash)) if n == ccp.CODE[1] else bytes(n)))
    monkeypatch.setattr(S, "read_assist_set", lambda r: (5, None))
    c.d._run("backup")

  def test_what_an_update_erases_comes_from_the_patches(self, car):
    """Not from "all releases share 0x30000": a later one that changes that part too is not offered as the way around a refusal there."""
    c = car("old")
    pl, sha = S.load_patches(c.d.patch_dirs), {n: P.sha256(i) for n, i in c.img.items()}
    for held in ("older", "old"):
      assert S.update_blocks(pl, sha[held], sha["new"]) == {a for a, _ in V.plan(c.img[held], c.img["new"])[0]} | {0x50000} == {0x40000, 0x50000}
    assert S.update_blocks(pl, "ee" * 32, sha["new"]) == S.update_blocks(pl, sha["old"], None) == {a for a, _ in S.KIT_BLOCKS}      # V6's 0x10000 too
    assert S.update_blocks(pl, sha["old"], sha["old"]) == {0x50000}                           # the first erase of every flash, needed or not
    c.d.store().set_journal({**c.journal(), "refused": {"0x30000": 1}, "locked": True})
    assert "tap update" in c.page()[0][1] and c.d.snapshot()["offers"]["update_erases"] == ["0x40000", "0x50000"]
    self.wear(c, 0x30000)
    assert c.page()[1] == ["update"]                                                          # it does not need the worn part
    later = checksums.fix(patched(c.img["new"], [(0x30010, b"\x12\x34"), (0x4C000, b"angle, later")]))
    (c.tmp_path / "patches" / "15.json").write_text(json.dumps(P.make(c.img["stock"], later, "later", for_car=True, build=0x15, cal_id=0x6ADB)))
    S._PATCH_CACHE.clear()
    pl = S.load_patches(c.d.patch_dirs)
    assert S.update_blocks(pl, sha["old"], P.sha256(later)) == {a for a, _ in V.plan(c.img["old"], later)[0]} == set(KIT)
    assert c.page()[1] == [] or "update" not in c.page()[1]                                    # it would need the worn part
    self.wear(c, 0x30000, 0)
    assert "update" in c.page()[1] and c.page()[0][1] == view._warning("Part 1", False)       # possible, but no way around it

  def test_the_shipped_updates_leave_part_1_alone(self):
    pl = S.load_patches((os.path.join(os.path.dirname(S.__file__), "patches"),))
    shas = {p["build"]: p["result_sha256"] for _, p in pl if p["stock_sha256"] == S.STOCK_SHA256}
    v6 = shas.pop(0x16)
    assert S.update_blocks(pl, shas[0x14], v6) == {0x10000, 0x30000, 0x40000, 0x50000}           # V6's writes its part number there
    assert len(shas) == 8 and all(S.update_blocks(pl, h, shas[n]) == {0x40000, 0x50000} for h in shas.values() for n in (0x14, 0x15) if h != shas[n])

  @pytest.mark.parametrize("how", ["a folder", "no rights", "read only"])
  def test_a_leftover_beside_a_newer_kits_journal_does_not_bar_the_restore(self, car, how):
    """The review's test_f: something else has the name of the copy's temporary file."""
    c = self.cut_unit(car)
    raw = self.put_journal(c, {**self.FOREIGN_JOURNALS[0], "phase": "erased"})
    tmp = os.path.join(c.d.store().unit_dir, "journal.foreign.tmp")
    if how == "a folder":
      os.makedirs(os.path.join(tmp, "x"))
    else:
      with open(tmp, "wb") as f:
        f.write(b"\xff\x00{")
      os.chmod(tmp, 0 if how == "no rights" else 0o444)
    c.boot_comma()
    assert c.tap("restore_stock") and c.held() == "stock" and self.kept_file(c, 1) == raw

  @staticmethod
  def kept_file(c, n):
    with open(os.path.join(c.d.store().unit_dir, f"journal.foreign.{n}.json"), "rb") as f:
      return f.read()

  # ---- from the review: one case for each mutant that these tests had let through

  def cut_update(self, car):
    """V5.2 to V5.3, stopped after 0x50000 was erased: in its boot, our own journal."""
    c = car("old")
    c.eps.flash[0x50000:0x60000], c.eps.writ = b"\xFF" * 0x10000, True
    c.d.params.put_bool("EpsFlashLock", True)
    c.d.store().set_journal({"direction": "update", "phase": "erased", "source_sha256": P.sha256(c.img["old"]), "target_sha256": P.sha256(c.img["new"]),
                             "open": ["0x50000"]})
    return c

  @staticmethod
  def say(c, cmd, **kw):
    c.d.handle({"cmd": cmd, **kw})
    wait(c.d, 20.0)

  def test_a_newer_kits_half_cut_block_is_written_again(self, car):
    # 0x40000 reads right but its erase was begun and never finished; 0x30000 refuses, so V5.2 is completed, not stock
    c = car("old")
    c.eps.flash[0x50000:0x60000], c.eps.writ, c.eps.erases = b"\xFF" * 0x10000, True, {0x30000: ["locked"]}
    self.put_journal(c, {"direction": "update", "phase": "aborted after erase", "source_sha256": self.EE, "target_sha256": "dd" * 32, "prior_sha256": self.EE,
                         "lock_refusal": "later", "refused": {"0x30000": 1}, "open": ["0x40000", "0x50000"]})
    c.page()
    self.say(c, "restore_stock")
    assert c.held() == "old" and sorted(c.eps.tried) == [0x40000, 0x50000]

  @pytest.mark.parametrize("age,runs", [(0.0, True), (9.9, True), (10.1, False), (15.0, False), (18.9, False), (-0.4, True), (-0.6, False), (-60.0, False)])
  def test_only_a_tap_of_the_last_ten_seconds_is_run(self, car, monkeypatch, age, runs):
    c = self.cut_update(car)
    monkeypatch.setattr(epsflashd, "boot_clock", lambda: 5000.0)
    monkeypatch.setattr(epsflashd.Daemon, "update", lambda s: None)
    c.page()
    c.d.params.put(epsflashd.COMMAND, {"cmd": "restore_stock", "id": 1, "at": 5000.0 - age, "boot": page.boot_id()})
    c.d.step()
    wait(c.d, 20.0)
    assert bool(c.eps.tried) is runs and not c.d.params.get(epsflashd.COMMAND)

  def test_the_drivers_word_is_for_one_command(self, car):
    c = self.cut_update(car)
    c.d.gates, c.d.standstill = lambda mv, **k: [S.NO_ENGINE], lambda: "absent"
    c.eps.erases = {0x50000: ["cut", "ok"]}
    c.page()
    self.say(c, "restore_stock", parked=True)
    assert c.eps.tried == [0x50000]                                         # confirmed, and cut
    c.page()
    self.say(c, "restore_stock")
    assert not c.d.result["ok"] and c.eps.tried == [0x50000]                # not asked again: not run

  def test_a_car_that_moves_beats_the_drivers_word(self, car):
    # the speed frame comes back, above 0, between the gates and the programming session
    c = self.cut_update(car)
    c.d.gates, c.d.standstill = lambda mv, **k: [S.NO_ENGINE], lambda: "moving"
    c.page()
    seen = []
    c.eps.on_request = lambda q: seen.append(bytes(q))
    self.say(c, "restore_stock", parked=True)
    assert not c.eps.tried and b"\x10\x02" not in seen and view.status(c.d.snapshot())[0] == "Car moving"

  @pytest.mark.parametrize("first", [True, False])
  def test_without_the_word_a_missing_engine_signal_stops_the_erase(self, car, first):
    # not there when the button is pressed (first), or there then and gone at the last gate before the erase
    c = self.cut_update(car)
    gates = [[S.NO_ENGINE]] if first else [[], [S.NO_ENGINE]]
    c.page()
    c.d.gates, c.d.standstill = lambda mv, **k: gates.pop(0) if len(gates) > 1 and not k else gates[0], lambda: None
    if not first:
      c.d.snapshot = dict                                             # the page's own look must not use up the first answer
    self.say(c, "restore_stock")
    c.d.__dict__.pop("snapshot", None)
    assert not c.d.result["ok"] and not c.eps.tried and "no engine signal" in json.dumps(c.d.result)

  @pytest.mark.parametrize("nrc", [0x22, 0x72])
  def test_an_error_after_the_guard_drivers_erase_is_no_refusal(self, car, nrc):
    # valid end words over a half-written 0x50000: the guard driver erases it (well), then the read after it is answered with an error
    c = self.cut_update(car)
    c.eps.flash[0x50000:0x60000] = b"\xFF" * 0x8000 + c.img["old"][0x58000:0x60000]
    assert c.eps.valid()
    real, armed = c.eps._answer, [True]

    def once(q):
      if armed[0] and c.eps.driver == "guard" and c.eps.tried and q[:4] == b"\x31\x01\xFF\x01":
        armed[0] = False
        return bytes([0x7F, 0x31, nrc])
      return real(q)
    c.page()
    c.eps._answer = once
    self.say(c, "restore_stock")
    assert not armed[0] and c.eps.tried == [0x50000] and c.d.result["fatal"]
    assert not c.journal().get("refused") and not c.journal().get("lock_refusal")

  def test_a_released_unit_is_named_by_what_it_holds(self, car):
    # V5.2 to V5.3, whole, and then 0x50000 refused: released without an erase. The journal's source is V5.2, the unit holds V5.3
    c = car("new")
    c.eps.writ = True
    c.d.params.put_bool("EpsFlashLock", True)
    c.d.store().set_journal({"direction": "update", "phase": "aborted after erase", "source_sha256": P.sha256(c.img["old"]),
                             "target_sha256": P.sha256(c.img["new"]), "prior_sha256": P.sha256(c.img["old"]), "lock_refusal": "first",
                             "refused": {"0x50000": 1}})
    assert c.tap("restore_stock") and c.held() == "new" and not c.eps.tried
    assert c.page()[0][0] == "V5.3 firmware" and c.d.identity["result_sha256"] == P.sha256(c.img["new"])

  def test_one_bad_read_locks_nothing(self, car, monkeypatch):
    c = car("old")
    good = bytes(c.eps.flash)
    with pytest.raises(S.Abort):
      self.back_up(c, monkeypatch, [patched(good, [(0x4C010, b"\0")]), good])
    assert not c.d.params.get_bool("EpsFlashLock") and c.d.store().blocked() is None
    self.back_up(c, monkeypatch, [good, good])
    assert not c.d.params.get_bool("EpsFlashLock") and c.page()[1] == ["update", "restore_stock"]

  @pytest.mark.parametrize("how", ["backup", "check"])
  def test_the_angle_page_on_the_bus_is_one_more_reason(self, car, monkeypatch, how):
    """Only while openpilot steers; parked the EPS is silent, and nothing else here counts on it."""
    c = car("new")
    c.eps.flash[:] = self.unknown(c, "another stock version")
    c.page()
    c.eps.listen = lambda ids, s: [(0x6B3, bytes([0, 0, 0, 0, 0x15, 0x6A, 0xDB, 0]))]
    if how == "check":
      c.d._run("check")
    else:
      self.back_up(c, monkeypatch)
    assert c.d.params.get_bool("EpsFlashLock")

  def test_the_real_images(self):
    """Every shipped release on the real stock image (where that is on disk): its caves are blank in stock and used in every release; each
    locks when it is not known, also with stock's part number; stock that is damaged elsewhere, or all new with blank caves, does not."""
    path = os.environ.get("EPS_STOCK_IMAGE", "")
    if not os.path.exists(path):
      pytest.skip("no stock image on disk (EPS_STOCK_IMAGE)")
    stock = open(path, "rb").read()
    patches = S.load_patches((os.path.join(os.path.dirname(S.__file__), "patches"),))
    where, words = S.caves()
    assert P.sha256(stock) == S.STOCK_SHA256 and P.sha256(stock[:0x30000]) == S.STOCK_REST_SHA256 and S.may_be_angle(stock, patches) is None
    assert {0x48C00, 0x490CC} <= set(words) and all(not stock[a:b].strip(b"\xff") for a, b in where) and len(where) >= 2
    assert len(patches) == 9
    for k, (_, p) in enumerate(patches):
      others, img = patches[:k] + patches[k + 1:], P.apply(p, stock)
      minus = patched(img, [(V.SEP_AT, b"-")])
      assert S.may_be_angle(img, others) == "its part number" and S.may_be_angle(minus, others) == "code where stock is blank"
      far = patched(minus, [(0x20100, b"\x12\x34"), *((a, b"\xff" * (b - a)) for a, b in where)])
      assert S.may_be_angle(far, patches) == "a call into blank flash"
    assert S.may_be_angle(patched(stock, [(0x20100, b"\x12\x34")]), patches) is None
    assert S.may_be_angle(patched(stock, [(0x45000, b"\x12\x34")]), patches) == "our stock with changed blocks"
    for seed in range(20):
      assert S.may_be_angle(patched(image(seed), [(V.SEP_AT - 1, b"\xE2-"), *((a, b"\xff" * (b - a)) for a, b in where)]), patches) is None

  @pytest.mark.parametrize("holds", ["old", "stock", "fork"])
  @pytest.mark.parametrize("locked", [True, False])
  def test_a_comma_from_another_car_finds_out_by_a_backup(self, car, monkeypatch, holds, locked):
    c = car("old" if holds == "fork" else holds)
    if holds == "fork":
      c.eps.flash[0x20100] ^= 1
    self.lose_dump(c)
    c.d.params.put_bool("EpsFlashLock", locked)
    c.boot_comma()
    title, buttons = c.page()
    assert buttons == ["backup"]
    if holds != "stock":
      assert title == ("Unknown firmware", view.BACKUP_FIRST)
    if holds == "fork":
      monkeypatch.setattr(S.checksums, "report", lambda img: [("x", 0, 0, True)])
    self.back_up(c, monkeypatch)
    title, buttons = c.page()
    assert c.d.params.get_bool("EpsFlashLock") is (holds == "fork")
    if holds == "stock":
      assert buttons == ["install"]
    elif holds == "old":
      assert title == ("Angle firmware", "V5.2. No stock backup here: no update, no restore.") and buttons == []
    else:
      assert title == ("Unknown firmware", view.RUNS["part"]) and buttons == ["backup"]       # read whole, and none of ours

  def test_the_guard_drivers_own_erase_counts(self, car):
    # the end words survive a half erase of 0x50000: the next run erases it through the guard driver, and that is refused
    c = car("old")
    c.eps.erases = {0x50000: ["half"]}
    assert not c.tap("restore_stock") and c.eps.valid()
    assert not c.tap("restore_stock") and c.journal()["refused"] == {"0x50000": 2}
    assert not c.tap("restore_stock") and c.journal()["stuck"] == ["0x50000"]
    assert len(c.eps.tried) == 3
