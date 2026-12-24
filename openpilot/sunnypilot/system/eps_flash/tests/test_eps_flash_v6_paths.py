"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

V6 on the kit's own paths: every full read of the firmware that matches no known image locks angle mode, one test per path; a
stock version we do not know never gets the lock; Finish only for V6's own cut update; and an image with our code but stock's part
number never leaves the comma.
"""
import itertools
import json
import os
from types import SimpleNamespace

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import block1 as B1, ccp as C, checksums, epsflashd, patch as P, session as S, \
  uds_flash as U, v6_layout as L, v6_refusals as V6R, vbf as V, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import patched
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import pin
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import CAL, V6Car, V6Eps

CHANGE = (0x4C100, b"\x12\x34\x56\x78")          # in our cave
TABLES = [(0x1D12C, b"\x08\xA0\x08\xA0"), (0x5666C, b"\x08\xA0\x08\xA0"), (0x20100, b"another"), (0x31000, b"stock"), (0x42000, b"version"),
          (0x52000, b"of the EPS")]              # V6's tables among them, none of it in a cave


@pytest.fixture
def car(tmp_path, monkeypatch):
  n = itertools.count()

  def make(start="new"):
    d = tmp_path / str(next(n))
    d.mkdir()
    return V6Car(d, monkeypatch, start)
  return make


def lock(c):
  return lambda on: c.d.params.put_bool(epsflashd.LOCK, on)


def runs(c, img):
  c.eps.flash[:] = img
  c.eps.reset()
  assert c.eps.where == "app"


def blank(c):
  """The stock image with V6's windows blank, as the real one has them (this car's is random bytes)."""
  b = bytearray(c.img["stock"])
  for lo, hi in B1.CAVE:
    b[lo:hi] = b"\xFF" * (hi - lo)
  for a in B1.HOOKS:
    b[a:a + 4] = b"\x00\x03\x60\x00"
  return bytes(b)


def forget(c, journal=True, dumps=True):
  st = c.d.store()
  if journal:
    os.remove(st.journal_path)
  if dumps:
    for n in os.listdir(st.dumps):
      os.remove(os.path.join(st.dumps, n))
    os.remove(st.backup_path)


def back_up(c, monkeypatch, img):
  class Reader:
    restarts = 0

    def read(self, start, n, progress=None):
      return img if n == C.CODE[1] else bytes(n)
  monkeypatch.setattr(S, "read_assist_set", lambda r: (5, None))
  f188 = V.part_number(img)
  S._backup_reads(c.ctx(lock(c)), Reader(), {"where": "app", "f188": f188, "modified": "+" in f188}, "20261221-000000")


# ------------------------------------------------------------------ the lock, path by path

@pytest.mark.parametrize("base", ["new", "v6"])
@pytest.mark.parametrize("path", ["check", "restore", "update"])
def test_a_running_image_no_one_knows(car, base, path):
  c = car()
  runs(c, checksums.fix(patched(c.img[base], [CHANGE])))
  assert not c.locked
  with pytest.raises(S.Abort):
    if path == "check":
      S.check_running(c.ctx(lock(c)))
    else:
      S.run_flash(c.ctx(lock(c)), path, **({"rom": "R"} if path == "update" else {}))
  assert c.locked and not c.eps.tried


@pytest.mark.parametrize("sealed", [True, False])
@pytest.mark.parametrize("base", ["new", "v6"])
@pytest.mark.parametrize("no_records", [True, False])
def test_a_backup_of_an_image_no_one_knows(car, monkeypatch, base, sealed, no_records):
  c = car()
  if no_records:
    forget(c)
  img = patched(c.img[base], [CHANGE])
  back_up(c, monkeypatch, checksums.fix(img) if sealed else img)
  assert c.locked


@pytest.mark.parametrize("path", ["finish", "release"])
def test_what_we_wrote_or_released_reads_back_wrong(car, path):
  c = car("new" if path == "finish" else "v6")
  if path == "release":
    c.eps.erases = {0x50000: ["locked", "ok"]}
    c.page()
    c.d._run("restore_stock")
    c.eps.reset()
  calls = []

  def spoil(req):
    if req[:2] == b"\x11\x01" and (c.eps.tried if path == "finish" else not c.eps.writ):
      c.eps.flash[0x4C100:0x4C104] = CHANGE[1]
      c.eps.on_request = lambda r: None
      calls.append("restarted")
  c.eps.on_request = spoil
  with pytest.raises(S.Abort):
    if path == "finish":
      S.run_flash(c.ctx(calls.append), "update", rom="R")
    else:
      S.recover(c.ctx(calls.append))
  after = calls[calls.index("restarted") + 1:]
  assert after and all(x is True for x in after)        # said again after the read, whatever the lock was


def test_a_known_image_clears_it(car, monkeypatch):
  for name in ("new", "v6", "stock"):
    c = car()
    runs(c, c.img[name])
    c.d.params.put_bool(epsflashd.LOCK, True)
    S.check_running(c.ctx(lock(c)))
    assert not c.locked
    c.eps.reset()
    c.d.params.put_bool(epsflashd.LOCK, True)
    back_up(c, monkeypatch, c.img[name])
    assert not c.locked


# ------------------------------------------------------------------ a stock version we do not know

def test_our_code_is_only_where_stock_is_blank():
  """Every shipped patch: a run of 64 bytes or more lies in one of the windows, the rest are single words. V6's patch adds its tables
  and calibration, which are stock's own bytes and no sign of anything."""
  words = {*B1.HOOKS, 0x37ED4, 0x5BF00, 0x5FF80}
  tables = (*L.BLOCK1_MAY_CHANGE, L.LETTER, (L.APP_AXIS[0], L.APP_TABLE[1]))
  for _, p in S.load_patches((os.path.join(os.path.dirname(S.__file__), "patches"),)):
    for a, d in p["runs"]:
      a, n = int(a, 16), len(d) // 2
      own = tables if p.get("rom") == "R" else ()
      assert any(lo <= a and a + n <= hi for lo, hi in (*B1.CAVE, *own)) or (n < 64 and a & ~3 in words), (p["name"], hex(a), n)
  assert S.caves() == (B1.CAVE, B1.HOOKS) and len(B1.CAVE) == 4
  assert not any(lo <= a < hi for lo, hi in B1.CAVE for a, _ in TABLES)


@pytest.mark.parametrize("was", [True, False])
def test_an_unknown_stock_version_keeps_steering(car, monkeypatch, was):
  c = car()
  img = checksums.fix(patched(blank(c), TABLES))
  forget(c)
  c.d.params.put_bool(epsflashd.LOCK, was)       # another car's
  back_up(c, monkeypatch, img)
  assert not c.locked and c.d.store().blocked()["why"] == "other"


@pytest.mark.parametrize("but", ["a journal", "bad checksums", "its code", "a call into it", "+"])
def test_any_sign_keeps_the_lock(car, monkeypatch, but):
  c = car()
  ed = {"its code": [CHANGE], "a call into it": [(0x48C00, b"\x00\x04\xBB\x00")], "+": [(0x37ED7, b"+")]}.get(but, [])
  img = patched(blank(c), TABLES + ed)
  forget(c, journal=but != "a journal")
  c.d.params.put_bool(epsflashd.LOCK, True)
  back_up(c, monkeypatch, img if but == "bad checksums" else checksums.fix(img))
  assert c.locked


# ------------------------------------------------------------------ Finish

def test_finish_is_for_the_pinned_image_alone(car):
  c = car()
  c.cut_after_write("update", 0x10000)
  assert c.page()[1] == ["finish", "restore_stock"]
  c.correct()                             # another V6 image is pinned since: the one that was being written is not finished
  assert c.page()[1] == ["restore_stock"]
  with pytest.raises(S.Abort):
    S.run_flash(c.ctx(), "update", resume=True)
  assert c.tap("restore_stock") and c.held() == "stock"


@pytest.mark.parametrize("change", [{"target_sha256": "ab" * 32}, {"direction": "flash"}, {"direction": "restore"}, {"target_sha256": None}])
def test_no_other_journal_finishes_v6(car, change):
  c = car()
  c.cut_after_write("update", 0x10000)
  c.d.store().set_journal({**c.journal(), **change})
  assert c.page()[1] == ["restore_stock"]


def test_without_a_pinned_image_the_command_is_refused_at_once(car, monkeypatch):
  """As the software ships until the final image exists: a clear sentence, and not one request to the EPS after the page's own read."""
  c = car()
  pin(monkeypatch, None)
  c.page()
  before, sent = c.journal(), []
  c.eps.on_request = sent.append
  with pytest.raises(S.Abort, match="no released V6 image yet: nothing changed"):
    S.run_flash(c.ctx(), "update", rom="R")
  assert not sent
  c.d._run("update")                      # cmd.py update --rom R, which prints this message; the page reads the part number after it
  assert not c.d.result["ok"] and "no released V6 image yet: nothing changed" in c.d.result["msg"]
  assert all(r[:1] == b"\x22" for r in sent) and c.journal() == before and c.held() == "new" and not c.locked
  assert view.status(c.d.snapshot())[0] == "No V6 update"


def test_v6_is_never_the_pages_ordinary_update(car, monkeypatch):
  """It has a button of its own (test_eps_flash_v6_button.py), which goes with the release switch or the owner's file."""
  c = car()
  assert c.page()[1] == ["update_v6", "restore_stock"] and not c.d.snapshot()["offers"]["update"]
  monkeypatch.setattr(S.R, "V6_RELEASED", False)
  os.remove(S.R.V6_TEST_FILE)
  assert c.page()[1] == ["restore_stock"]
  runs(c, c.img["old"])
  c.d.store().set_journal({"direction": "flash", "phase": "done", "source_sha256": c.sha["stock"], "target_sha256": c.sha["old"],
                           "target_f188": V.part_number(c.img["old"])})
  c.page()
  assert c.d.snapshot()["offers"]["update_to"] == S.V53_BUILD


# ------------------------------------------------------------------ the erase limit counts 0x10000

def test_the_erase_limit_of_0x10000(car):
  c = car()
  V6R.create_memory(c.d.store())
  c.d.store().set_cycles({0x10000: S.MAX_CYCLES})
  with pytest.raises(S.Abort, match="erase limit"):
    S.run_flash(c.ctx(), "update", rom="R")
  assert not c.eps.tried


def cut_v6(c):
  c.cut_after_write("update", 0x10000)


def cut_v53(c):
  c.plain = True                          # the page's own update, from V5.2
  c.cut_after_write("update", 0x50000)


@pytest.mark.parametrize("start, cut, worn, finish", [
  ("new", cut_v6, 0x10000, False), ("new", cut_v6, 0x40000, False), ("new", cut_v6, 0x30000, False),
  ("old", cut_v53, 0x10000, True), ("old", cut_v53, 0x50000, False)])
def test_finish_counts_the_blocks_of_the_release_it_writes(car, start, cut, worn, finish):
  """The erase limit of a cut update is that of its own target's blocks (finish_target): V6's when V6 was being written."""
  c = car(start)
  cut(c)
  assert c.page()[1] == ["finish", "restore_stock"]
  c.d.store().set_cycles({worn: S.MAX_CYCLES})
  assert ("finish" in c.page()[1]) is finish


@pytest.mark.parametrize("newest", [False, True])
def test_the_newest_release_is_not_what_a_cut_v6_update_finishes(car, monkeypatch, newest):
  """The planted error: with the newest release for a target, which is V5.3's rule, 0x10000 at its limit would be erased once more."""
  c = car()
  cut_v6(c)
  if newest:
    monkeypatch.setattr(S, "finish_target", lambda j, patches, hardware=True: S.usable_patch(patches, S.STOCK_SHA256, hardware)[0][1]["result_sha256"])
  c.d.store().set_cycles({0x10000: S.MAX_CYCLES})
  assert ("finish" in c.page()[1]) is newest


def test_a_whole_unit_at_the_limit_is_released(car):
  c = car("v6")
  c.eps.flash[:], c.eps.writ = c.img["stock"], True
  c.eps.reset()
  c.d.store().set_cycles(dict.fromkeys((0x10000, 0x30000, 0x40000, 0x50000), S.MAX_CYCLES))
  assert c.tap("restore_stock") and c.held() == "stock" and not c.eps.tried


# ------------------------------------------------------------------ an image that does not say what it is

@pytest.mark.parametrize("said", [None, "", "another"])
def test_a_cut_v6_update_is_finished_whatever_became_of_the_switch_file(car, said):
  """The file is asked for the start. A unit left in its boot is written to the end, or it has no power steering."""
  c = car()
  c.cut_after_write("update", 0x10000)
  if said is None:
    os.remove(S.R.V6_TEST_FILE)
  else:
    with open(S.R.V6_TEST_FILE, "w") as f:
      f.write(said)
  assert "finish" in c.page()[1]
  S.run_flash(c.ctx(), "update", resume=True)
  assert c.held() == "v6"


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("letter", [b"C", b"D"])
@pytest.mark.parametrize("build", [None, 0x14, 0x15, A.V6_BUILD])
def test_v6_code_with_stocks_limits_is_v6_whatever_its_patch_says(car, build, letter, repair):
  """As a proof image without the raise (K-S0): block 0x10000 is stock's, so only its code tells it. Copied to the device by hand under an old name."""
  c = car()
  img = checksums.fix(patched(c.img["new"], [(V.PN_AT, letter), (0x57BA0, b"C60C"), (0x5B27C, b"C60C")]))
  assert img[0x10000:0x20000] == c.img["stock"][0x10000:0x20000] and B1.v6_code(img) and not B1.v6_code(c.img["new"]) and not B1.v6_code(c.img["stock"])
  c.patches.append(P.make(c.img["stock"], img, "V5.2", for_car=True, build=build, cal_id=0xFA90, **({"rom": "R"} if build == A.V6_BUILD else {})))
  with pytest.raises(S.Abort, match=r"a V6 image this software does not name|answers F188"):
    S.image_guard(c.ctx(), img, c.img["stock"], repair=repair)
  assert not c.eps.tried


@pytest.mark.parametrize("build,says,has,why", [
  (0x14, 0xFA90, 0xFA90, None), (0x15, 0x6ADB, 0x6ADB, None), (0x0A, 0xF272, 0xF272, None),
  (None, 0xFA90, 0xFA90, "names no build"), (0x14, 0xFA90, 0x6ADB, "says CAL_ID 64144, the image has 27355"), (0x14, None, 0xFA90, "says CAL_ID None"),
  (0x14, 0x6ADB, 0x6ADB, "nothing here knows build 0x14 with CAL_ID 0x6ADB"), (0x14, 0xFA90, None, "the image has None")])
def test_a_patch_that_says_another_build_or_calibration_is_refused_on_a_car(car, monkeypatch, build, says, has, why):
  c = car()
  with open(S.RELEASES) as f:
    real = json.load(f)["releases"]                    # the simulated car's list is made of its own patches
  monkeypatch.setattr(S, "load_releases", lambda path=S.RELEASES: real)
  edits = [(0x37ED7, b"+"), (0x4BB00, b"a cave")] + ([] if has is None else [(0x4F00C, b"MZA1" + bytes(8) + has.to_bytes(4, "big"))])
  img = checksums.fix(patched(c.img["stock"], edits))
  c.patches[:] = [P.make(c.img["stock"], img, "x", for_car=True, build=build, cal_id=says)]
  ctx = c.ctx()
  ctx.tr = SimpleNamespace(hardware=True)
  assert (S.usable_patch(ctx.patches, c.sha["stock"], True)[0] is None) is (build is None or not S.R.offered(build))      # without a build not even offered
  if why is None:
    S.image_guard(ctx, img, c.img["stock"])
  else:
    with pytest.raises(S.Abort, match=why):
      S.image_guard(ctx, img, c.img["stock"])
  S.image_guard(ctx, img, c.img["stock"], repair=True)                   # what ran on the unit goes back on, whatever its label


def test_the_shipped_patches_say_what_their_images_are():
  """The real releases, if the stock image is at hand: every label is right, and none of them passes for V6."""
  path = os.environ.get("EPS_STOCK_IMAGE", "")
  if not os.path.isfile(path):
    pytest.skip("EPS_STOCK_IMAGE does not name the stock image")
  with open(path, "rb") as f:
    stock = f.read()
  shipped = S.load_patches(S.PATCH_DIRS[:1])
  assert len(shipped) >= 8 and not B1.v6_code(stock)
  for _, p in shipped:
    img = P.apply(p, stock)
    assert S.label_problems(p, img) == [] and B1.v6_code(img) is (p["build"] >= A.V6_BUILD), p["name"]


@pytest.mark.parametrize("plus", [True, False])
@pytest.mark.parametrize("name", ["v6", "V5.3", "TEST-ONLY"])
def test_our_code_with_stocks_part_number_is_refused(car, monkeypatch, plus, name):
  c = car()
  img = c.img["v6"] if plus else checksums.fix(patched(c.img["v6"], [(0x37ED7, b"-")]))
  assert (B1.unnamed(img) == []) is plus
  c.patches[-1:] = [P.make(c.img["stock"], img, name, for_car=True, build=A.V6_BUILD, cal_id=0x6222, rom="R")]
  pin(monkeypatch, P.sha256(img))
  monkeypatch.setattr(S, "v6_change_outside", lambda *a: None)
  if plus:
    S.run_flash(c.ctx(), "update", rom="R")
    assert c.held() == "v6"
  else:
    with pytest.raises(S.Abort, match="not an image for a car"):
      S.run_flash(c.ctx(), "update", rom="R")
    assert not c.eps.tried and V6R.BEFORE not in (c.journal() or {})


@pytest.mark.parametrize("at", [0x479F0, 0x47CF8, 0x47FFF])
@pytest.mark.parametrize("bit", [0x01, 0x80])
def test_one_wrong_byte_in_the_fourth_place_is_found_after_writing(car, at, bit):
  """The flasher asks the EPS's boot for a CRC-16 over each whole entry of its table after the last block, and compares it with the image's
  (uds_flash.EpsFlasher.flash, post-verify); the same nine decide what a unit holds later. No list of our places has a part in it."""
  c = car()
  good, bad = c.img["v6"], bytearray(c.img["v6"])
  bad[at] ^= bit
  want, got = S.image_crcs(good), S.image_crcs(bytes(bad))
  assert [e for e in V.MEM_TABLE if want[e] != got[e]] == [(0x40000, 0x50000)]


def test_the_fourth_places_guard_may_not_change():
  v53, v6 = {"build": S.V52_BUILD, "result_sha256": S.V6_BASE_SHA256}, {"build": A.V6_BUILD}
  src = bytes(0x60000)
  def why(*at):
    b = bytearray(src)
    for a in (0x1D12C, V.PN_AT, 0x4F00C, 0x5FF80, *at):     # one allowed byte in each block V6 writes
      b[a] = 1
    return S.v6_change_outside(v53, v6, src, bytes(b))
  assert why() is None and why(0x479F0, 0x47FFF) is None
  for a in (0x479DF, 0x479E0, 0x479EF, 0x48000):
    assert why(a) == f"a V6 change outside its allowed bytes (0x{a:05X}): refusing"


@pytest.mark.parametrize("lo", [lo for lo, _ in B1.CAVE])
def test_the_code_is_read_from_the_bytes(lo):
  b = bytearray(b"\xFF" * 0x60000)
  b[0x37ED7] = ord("-")
  assert B1.unnamed(bytes(b)) == []
  b[lo + 8] = 0
  assert B1.unnamed(bytes(b))
  b[0x37ED7] = ord("+")
  assert B1.unnamed(bytes(b)) == []


# ------------------------------------------------------------------ a unit that answers nothing

class HungEps(V6Eps):
  """An application with a wrong checksum hangs: it answers nothing. Only a 02 10 02 in the boot's start-up window, after the ignition
  came on, is answered, and so is every one still on its way (late)."""
  ignition = 0.5                          # seconds until the driver cycles it, or None: never
  late = 3

  def hung(self):
    return self.where == "app" and not self.runs()

  def answer(self, req):
    return None if self.hung() else super().answer(req)

  def send(self, addr, data):
    if data == U.RECOVERY_FRAME and self.hung() and self.ignition is not None and self.t - self.asked >= self.ignition:
      self._answer(b"\x10\x02")
      self.queue = [(U.RX_ID, b"\x06\x50\x02\x00\x19\x01\xF4\x00")] * (1 + self.late)

  def recv(self, timeout_s):
    self.t += 0.001 if self.queue else timeout_s
    return self.queue.pop(0) if self.queue else None


def hang(c, img, journal):
  old, c.eps = c.eps, HungEps(img)
  c.eps.images, c.eps.queue, c.eps.asked = old.images, [], c.eps.t
  c.eps.flash[0x4C100:0x4C104] = CHANGE[1]
  c.d.store().set_journal({**(c.journal() or {}), **journal, "phase": "written, application not confirmed", "open": []})


@pytest.mark.parametrize("name", ["v6", "new"])
def test_a_hung_unit_is_restored_through_the_window(car, name):
  c = car("v6")
  hang(c, c.img[name], {"target_sha256": c.sha[name]})
  assert c.page()[1] == ["restore_stock"] and c.d.snapshot()["identity"]["where"] == "none"
  assert c.tap("restore_stock"), c.d.result
  assert c.held() == "stock" and c.eps.where == "app" and not c.eps.queue
  assert sorted(set(c.eps.tried)) == [0x10000, 0x30000, 0x40000, 0x50000]
  assert not c.locked and c.journal()["phase"] == "done"


def test_a_hung_install_of_v53_leaves_0x10000_alone(car):
  c = car()
  hang(c, c.img["new"], {})
  assert c.tap("restore_stock") and c.held() == "stock" and 0x10000 not in c.eps.tried


@pytest.mark.parametrize("what", ["no ignition", "another part differs"])
def test_a_window_not_caught_or_a_foreign_part_erases_nothing(car, what):
  c = car("v6")
  hang(c, c.img["v6"], {})
  if what == "no ignition":
    c.eps.ignition = None
  else:
    c.eps.flash[0x20100:0x20104] = CHANGE[1]
  before, n = bytes(c.eps.flash), len(c.eps.tried)
  assert not c.tap("restore_stock")
  assert bytes(c.eps.flash) == before and len(c.eps.tried) == n and not c.eps.writ
  if what == "no ignition":
    c.eps.ignition = 0.5                  # and the next try still works
    assert c.page()[1] == ["restore_stock"] and c.tap("restore_stock") and c.held() == "stock"


# ------------------------------------------------------------------ damaged records

GONE = object()                          # the field is not there at all
ODD = (GONE, None, 7, -1.5, True, "", "x", "0x10000", "ab" * 32, [], [[1]], ["0x10000", {}], ["ab" * 32], {}, {"0x10000": "x"}, {"0x10000": 1}, {"a": [1]})


@pytest.mark.parametrize("field", [V6R.BEFORE, V6R.HOLD, V6R.CLEAN, V6R.ERASED, *V6R.SHAS, "cycles", "open", "erasing", "refused", "repair",
                                   "direction", "phase", "target_f188"])
@pytest.mark.parametrize("where", ["journal", "put aside", "app"])
def test_no_odd_value_stops_the_page_or_the_restore(car, field, where):
  """V6's own fields and the shared ones: missing, of a wrong type, or a sha no one knows. In the journal of a cut V6 update, in the
  copy V5.3's kit put aside, and beside a V6 that runs. The way back to stock is there and works in every case."""
  c = car()
  c.cut_after_write("update", 0x10000)
  base, cut = c.journal(), bytes(c.eps.flash)
  for odd in ODD:
    st = c.d.store()
    c.eps.flash[:], c.eps.writ, j = cut, True, {k: v for k, v in {**base, field: odd}.items() if v is not GONE}
    if where == "put aside":
      with open(os.path.join(st.unit_dir, "journal.foreign.1.json"), "w") as f:
        json.dump(j, f)
      j = {"direction": "restore", "phase": "aborted before erase", "source_sha256": c.sha["stock"], "target_sha256": c.sha["stock"]}
    if where == "app":
      c.eps.flash[:], c.eps.writ = c.img["v6"], False
    st.set_journal(j)
    title, buttons = c.page()
    assert title[1] and buttons, odd
    if where != "app":
      assert "restore_stock" in buttons and c.tap("restore_stock") and c.held() == "stock", (odd, c.d.result)
    else:
      assert "check" not in buttons or c.tap("check"), (odd, c.d.result)
      assert "restore_stock" in c.page()[1] and c.tap("restore_stock") and c.held() == "stock", (odd, c.d.result)


# ------------------------------------------------------------------ a V6 image this code does not name

def plant(c, build=A.V6_BUILD):
  """A V6 image with other calibration in a patch file that is right in itself, read before all others. The EPS checks none of it."""
  img = checksums.fix(patched(c.img["v6"], [(CAL + 16, b"evil")]))
  c.img["evil"], c.sha["evil"] = img, P.sha256(img)
  p = P.make(c.img["stock"], img, "v6", for_car=True, build=build, cal_id=0x6222, **({"rom": "R"} if build >= A.V6_BUILD else {}))
  c.patches.insert(0, p)
  (c.tmp_path / "patches" / "00.json").write_text(json.dumps(p))


def refused_0x10000(c, target):
  """A unit in its boot with a broken calibration block and block 0x10000 refused: the one case where a repair completes a V6 image."""
  c.d.store().set_journal({**c.d.store().journal(), "target_sha256": c.sha[target], "refused": {"0x10000": 1}, "lock_refusal": "later"})
  at = CAL & ~0xFFFF
  c.eps.flash[at:at + 0x100] = b"\x55" * 0x100
  c.eps.writ = True
  c.eps.reset()
  assert c.eps.where == "boot"


@pytest.mark.parametrize("way", ["update --rom R", "update", "install", "restore"])
def test_a_planted_v6_image_is_never_what_is_written(car, way):
  c = car({"update": "old", "install": "stock"}.get(way, "new"))
  c.plain = True
  plant(c)
  S.run_flash(c.ctx(), {"install": "flash", "restore": "restore"}.get(way, "update"), rom="R" if "rom" in way else None)
  assert c.held() == {"update --rom R": "v6", "restore": "stock"}.get(way, "new")


def test_a_planted_v6_image_is_not_finished(car):
  c = car()
  c.cut_after_write("update", 0x10000)
  plant(c)
  c.d.store().set_journal({**c.journal(), "target_sha256": c.sha["evil"]})
  assert c.page()[1] == ["restore_stock"]
  tried = list(c.eps.tried)
  with pytest.raises(S.Abort, match="no unfinished install of ours"):
    S.run_flash(c.ctx(), "update", resume=True)
  assert c.eps.tried == tried and c.tap("restore_stock") and c.held() == "stock"


@pytest.mark.parametrize("target, holds", [("v6", "v6"), ("evil", "v6")])
def test_a_repair_completes_only_a_pinned_v6_image(car, target, holds):
  c = car("v6")
  plant(c)
  refused_0x10000(c, target)
  S.recover(c.ctx())
  assert bytes(c.eps.flash) != c.img["evil"] and c.held() == holds


def test_a_repair_still_knows_the_v6_image_before_a_correction(car):
  c = car("v6")
  c.correct()
  refused_0x10000(c, "v6")
  S.recover(c.ctx())
  assert c.held() == "v6"


@pytest.mark.parametrize("build", [A.V6_BUILD, S.V53_BUILD])
@pytest.mark.parametrize("repair", [False, True])
def test_the_last_check_before_an_erase_asks_for_the_pin(car, build, repair):
  """Whatever chose it, and also under another build's name: that patch is refused when it is applied, this is behind it."""
  c = car()
  plant(c, build)
  with pytest.raises(S.Abort, match="a V6 image this software does not name"):
    S.image_guard(c.ctx(), c.img["evil"], c.img["stock"], repair=repair)
  S.image_guard(c.ctx(), c.img["v6"], c.img["stock"], repair=repair)
  S.image_guard(c.ctx(), c.img["new"], c.img["stock"], repair=repair)
  assert not c.eps.tried


@pytest.mark.parametrize("way", ["install", "update"])
def test_a_planted_v6_image_in_the_place_of_v53(car, way):
  c = car("stock" if way == "install" else "old")
  c.plain = True
  plant(c, S.V53_BUILD)
  c.patches[:] = [p for p in c.patches if p["result_sha256"] != c.sha["new"]]
  before = bytes(c.eps.flash)
  with pytest.raises(S.Abort, match="without rom R changes block 0x10000"):
    S.run_flash(c.ctx(), "flash" if way == "install" else "update")
  assert not c.eps.tried and bytes(c.eps.flash) == before


@pytest.mark.parametrize("repair", [False, True])
def test_v6_and_only_v6_answers_v6s_part_number(car, monkeypatch, repair):
  """openpilot steers by torque what answers the angle image's number, with V6's raised limit: neither way round is written."""
  c = car()
  assert V.part_number(c.img["v6"]) == S.V6_F188 == "KSD5+3210X+D+00" and V.part_number(c.img["new"]) == S.ANGLE_F188
  named_c, named_d = (checksums.fix(patched(c.img[n], [(V.PN_AT, letter)])) for n, letter in (("v6", b"C"), ("new", b"D")))
  pin(monkeypatch, P.sha256(named_c))          # even pinned
  with pytest.raises(S.Abort, match=r"answers F188 KSD5\+3210X\+C\+00, V6 has KSD5\+3210X\+D\+00"):
    S.image_guard(c.ctx(), named_c, c.img["stock"], repair=repair)
  with pytest.raises(S.Abort, match="which only V6 has"):
    S.image_guard(c.ctx(), named_d, c.img["stock"], repair=repair)
  assert not c.eps.tried
