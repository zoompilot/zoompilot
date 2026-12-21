"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

eps_flash without CAN or firmware: the patch format, what the page offers, the gates, the TX allowlist,
the CCP reader's restart rules, the page's view model and epsflashd's command flow. The flash itself
against the real boot and driver is rehearsed in the emulator (zoompilot-research eps_angle/flash_device).
"""
import json
import os
import random
import threading
import time
from types import SimpleNamespace

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import canio, ccp, epsflashd, patch as P, release as R, session as S, uds_flash as U, view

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
    assert o["why"]["flash"] == "back up first"

  def test_stock_backup_offers_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["flash"] and not o["restore"] and o["patch"]["result_sha256"] == P.sha256(m1)

  def test_test_only_patch_never_offered_on_hardware(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "TEST-ONLY"))], hardware=True)
    assert not o["flash"]

  def test_dump_not_stock_never_offers_flash(self, tmp_path, stock, m1):
    other = patched(stock, [(0x20000, b"\x00\x00")])
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, other), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["flash"] and "never flashed" in o["why"]["flash"]

  def test_dump_failing_its_checks_never_offers_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_STOCK, store_with_backup(tmp_path, stock, ok=False), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert not o["flash"]

  def test_modified_unit_offers_restore_not_flash(self, tmp_path, stock, m1):
    o = S.offers(APP_M1, store_with_backup(tmp_path, stock), [("p", P.make(stock, m1, "x"))], hardware=False)
    assert o["restore"] and not o["flash"]

  def test_modified_f188_alone_is_not_trusted(self, tmp_path, stock, m1):
    p = [("p", P.make(stock, m1, "x"))]
    for v in (False, None):
      o = S.offers({**APP_M1, "verified": v}, store_with_backup(tmp_path, stock), p, hardware=False)
      assert not o["restore"] and not o["flash"]

  @pytest.mark.parametrize("lock,offered", [("first", "release"), ("later", "repair")])
  def test_refused_erase_offers_release_or_repair_only(self, tmp_path, stock, m1, lock, offered):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "aborted after erase", "lock_refusal": lock})
    o = S.offers(BOOT, st, [("p", P.make(stock, m1, "x"))], hardware=False)
    assert [k for k in ("backup", "flash", "restore", "resume", "release", "repair") if o[k]] == [offered]
    j = {"direction": "flash", "lock_refusal": lock}
    assert names(view.buttons({"identity": BOOT, "offers": o, "journal": j})) == ["restore_stock"]
    assert epsflashd.resolve("restore_stock", j, BOOT) == offered
    assert epsflashd.resolve("finish", j, BOOT) is None

  def test_boot_offers_resume_and_restore_only(self, tmp_path, stock, m1):
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "flash", "phase": "erased"})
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
    assert not o["update"] and o["why"]["update"] == "no verified stock backup of this unit"
    o = S.offers({**APP_M1, "verified": False}, store_with_backup(tmp_path, stock), pl, hardware=False)
    assert not o["update"] and not o["restore"] and o["why"]["update"] == "the EPS holds neither stock nor a known release"

  def test_plan_builds_both_images_from_the_stock_backup_and_writes_only_what_differs(self, tmp_path, stock, m1, m1b):
    from openpilot.sunnypilot.system.eps_flash import vbf as V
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
    assert V is not None

  def test_after_a_repair_kept_the_old_release_nothing_destructive_is_offered(self, tmp_path, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    st = store_with_backup(tmp_path, stock)
    st.set_journal({"direction": "repair_old", "phase": "done", "locked": True})
    o = S.offers(self.held(pl[0][1]), st, pl, hardware=False)
    assert not o["update"] and not o["restore"] and not o["flash"]
    assert view.status({"state": "done", "action": "restore_stock", "identity": self.held(pl[0][1]), "offers": o}) == \
      ("Kept old firmware", "A block refused its erase.")

  def test_the_newest_build_is_the_install_target(self, stock, m1, m1b):
    pl = two_releases(stock, m1, m1b)
    assert S.usable_patch(pl, P.sha256(stock), hardware=False)[0][0] == "b.json"
    same = [pl[0], ("c.json", {**pl[1][1], "build": 0x0A})]
    assert S.usable_patch(same, P.sha256(stock), hardware=False)[0] is None

  def test_finish_after_a_cut_update_resumes_the_update(self):
    j = {"direction": "update", "phase": "erased"}
    assert epsflashd.resolve("finish", j, BOOT) == "resume_update"
    assert epsflashd.resolve("restore_stock", j, BOOT) == "resume_restore"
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

  def test_lost_reply_restarts_and_the_data_is_exact(self):
    mem = image(3)[:0x60000]
    f = FakeCcp(mem, drop={7, 40})
    rd = ccp.CcpReader(f)
    assert rd.read(0x5FB80, 0x200) == mem[0x5FB80:0x5FD80]      # crosses the indirection window
    assert rd.restarts == 2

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
    assert view.status(st) == ("Stock firmware", "Start the engine, then back up. About 17 min.")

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
    for i in ({**APP_M1, "verified": False}, {**APP_STOCK, "f188": "KSD5-3210X-B-00"}):
      st = {"identity": i, **GATES_OK, "offers": {"backup": True, "flash": True, "restore": True}}
      assert view.status(st) == ("Unknown firmware", "Not a release this comma knows.")
      assert view.buttons(st) == []

  def test_unfinished_offers_finish_then_restore(self):
    st = {"identity": BOOT, **GATES_OK, "journal": {"direction": "flash", "phase": "erased"},
          "offers": {"restore": True, "resume": True}}
    assert view.status(st) == ("Flash unfinished", "No steering assist until it is finished.")
    assert view.buttons(st) == [("finish", True), ("restore_stock", True)]
    # before any read, an interrupted journal is the same state
    assert view.buttons({**st, "identity": None, "interrupted": True}) == [("finish", True), ("restore_stock", True)]

  def test_an_unfinished_restore_offers_restore_only(self):
    st = {"identity": BOOT, **GATES_OK, "journal": {"direction": "restore", "phase": "erased"},
          "offers": {"restore": True, "resume": True}}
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
    assert view.status({"state": "failed", "action": "install"}) == ("Stopped", "Nothing changed. Try again.")
    assert view.status({"state": "fatal", "action": "install", "journal": {"direction": "flash"}}) == \
      ("Stopped", "Ignition off and on, then finish install.")
    assert view.status({"state": "fatal", "action": "install", "journal": {"direction": "flash", "lock_refusal": "later"}}) == \
      ("Stopped", "Ignition off and on, then restore stock.")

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
    assert epsflashd.resolve("restore_stock", j, BOOT) == "resume_restore"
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
      params.put(epsflashd.COMMAND, {"cmd": "identify", "id": 7})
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
    assert d.result == {"ok": False, "msg": "pandad did not put the panda in the flash safety mode (ELM327)", "fatal": False,
                        "reason": "panda"}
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
    st.set_journal({"direction": "flash", "phase": "erased"})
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
    with pytest.raises(S.Abort, match="not the stock image"):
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
    got = S.identify_known(SimpleNamespace(store=SimpleNamespace(journal=lambda: None)))
    assert got["recognized"] is recognized and got["verified"] is False
    st = {"identity": got, "gates_erase": [], "gates_backup": [], "offers": {"restore": True}}
    assert view.firmware(st) == ("angle" if recognized else "unknown")

  DONE_FLASH = {"direction": "flash", "phase": "done", "target_f188": "KSD5+3210X+C+00",
                "target_sha256": ANGLE_RELEASE["result_sha256"]}

  @pytest.mark.parametrize("journal,recognized", [
    (DONE_FLASH, True),                                                     # a tester's car after its install
    ({**DONE_FLASH, "direction": "update"}, True),
    ({**DONE_FLASH, "phase": "erased"}, False),                             # never finished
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
    got = S.identify_known(SimpleNamespace(store=SimpleNamespace(journal=lambda: journal)))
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
  def test_text(self):
    assert S.key_refused("NegativeResponse: NRC 0x35 to SID 0x27 ") == 0x35
    assert S.key_refused("not flashed: NRC 0x36 to SID 0x27") == 0x36
    assert S.key_refused("NRC 0x22 to SID 0x10") is None and S.key_refused(None) is None
    assert S.programming_refused("NRC 0x22 to SID 0x10 ")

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
    d.update()
    assert d.key_refused() is not None
    d.sm.p = {**OK_PANDA, "ignition": False}
    d.update()
    d.watch.off_since -= epsflashd.KEY_REST_S + 1
    d.update()
    assert d.key_refused() is None

  def test_an_old_refusal_expires(self, tmp_path, monkeypatch):
    d, _ = daemon(tmp_path, monkeypatch)
    d.store().set_key_refusal({"nrc": 0x35, "wall": time.time() - epsflashd.KEY_REFUSAL_MAX_AGE_S - 1})  # noqa: TID251
    d.update()
    assert d.key_refused() is None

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
    assert S.programming_refused(str(e.value))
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
  assert [view.release_name(build=b) for b in (16, 17, 18, 19)] == ["V3", "V4", "V5", "V5.1"]
  assert view.release_name(build=10) is None          # before the numbering: "build 0A"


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
    assert view.card(st) == view.Card("back up", "step 1 of 5", None, "Stay parked, engine on. About 17 min.")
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
  d.handle({"cmd": "install"})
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
  """A unit with a verified stock backup of the real stock image (no dump file: offers reads none)."""
  st = S.Store(str(tmp_path), "VIN1")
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
    assert R.V53_RELEASED is False and R.V6_RELEASED is False and R.OFFERED_NAME == "V5.2" and "V5.2" in EPS_UPDATE_TEXT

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

  def test_v6_waits_for_its_own_switch(self, tmp_path, monkeypatch, shipped):
    # a V6 patch beside V5.3's: V5.3's switch never offers it, for install or update; only V6_RELEASED does
    v53 = next(p for _, p in shipped if p.get("build") == 0x15)
    # one image per ROM variant and stage (the image choice itself: test_eps_flash_v6.py); a unit with no read set gets K-S0
    v6 = {**v53, "name": "V6", "build": A.V6_BUILD, "cal_id": A.CAL_IDS_V6[0], "result_sha256": "66" * 32, "rom": "K",
          "stage": 0}
    pl = [*shipped, ("angle_16.json", v6)]
    assert S.usable_patch(pl, REAL_STOCK, hardware=True)[0][1]["name"] == "V5.2"
    monkeypatch.setattr(R, "V53_RELEASED", True)
    assert S.usable_patch(pl, REAL_STOCK, hardware=True)[0][1]["name"] == "V5.3"
    o = S.offers(self.held(pl, 0x15), real_store(tmp_path), pl, hardware=True)
    assert not o["update"] and o["why"]["update"] == "already the newest release"
    monkeypatch.setattr(R, "V6_RELEASED", True)
    assert S.usable_patch(pl, REAL_STOCK, hardware=True)[0][1]["name"] == "V6"
    o = S.offers(self.held(pl, 0x15), real_store(tmp_path / "b"), pl, hardware=True)
    assert o["update"] and o["update_to"] == A.V6_BUILD

  def test_released_offers_v53_to_every_car(self, tmp_path, monkeypatch, shipped):
    monkeypatch.setattr(R, "V53_RELEASED", True)
    assert S.usable_patch(shipped, REAL_STOCK, hardware=True)[0][1]["name"] == "V5.3"
    o = S.offers(self.held(shipped, 0x14), real_store(tmp_path), shipped, hardware=True)
    assert o["update"] and o["update_to"] == 0x15
    for i, s_ in enumerate((3, None)):
      o = S.offers(APP_STOCK, real_store(tmp_path / str(i), assist_set=s_), shipped, hardware=True)
      assert o["flash"] and o["patch"]["name"] == "V5.3"
