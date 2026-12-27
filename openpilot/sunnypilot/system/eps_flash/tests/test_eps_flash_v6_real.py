"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

V6 through the kit with the real images, on the kit's simulated unit (V6Car): stock, every older release, the first V6 and V6. Everything of
the kit runs as shipped, its lists, its patches (but for the test-only mark) and its look at the image too. The patches need the stock image and nothing else:
EPS_STOCK_IMAGE, which is not in this repo. Nothing here is a flash of a real EPS.
"""
import json
import os
import struct

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import block1 as B1, checksums, patch as P, session as S, v6_layout as L, vbf as V
from openpilot.sunnypilot.system.eps_flash.tests import v6_car as VC
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import pin

STOCK = os.environ.get("EPS_STOCK_IMAGE", "")
pytestmark = pytest.mark.skipif(not os.path.isfile(STOCK), reason="EPS_STOCK_IMAGE does not name the stock image")
BLOCKS = L.V6_BLOCKS
# the older releases by their names, the first V6 (on cars since 2026-12-24) and V6
OLDER = {"0A": 0x0A, "0C": 0x0C, "V3": 0x10, "V4": 0x11, "V5": 0x12, "V5.1": 0x13, "V5.2": 0x14}
# before V6Car puts its own in their place
REAL = (B1.problems, checksums.report, {n: getattr(S, n) for n in ("STOCK_SHA256", "STOCK_REST_SHA256", "V6_RESULT_SHA256", "V6_EARLIER_SHA256")})
LOAD_RELEASES = S.load_releases
IMG: dict[str, bytes] = {}
PATCH: dict[str, dict] = {}


@pytest.fixture(autouse=True, scope="module")
def images():
  with open(STOCK, "rb") as f:
    IMG["stock"] = f.read()
  for _, p in S.load_patches(S.PATCH_DIRS[:1]):
    name = {REAL[2]["V6_RESULT_SHA256"]: "v6", REAL[2]["V6_EARLIER_SHA256"][0]: "v6 first"}.get(p["result_sha256"]) or \
      next((n for n, b in OLDER.items() if b == p["build"]), None)
    if name is not None:
      IMG[name], PATCH[name] = P.apply(p, IMG["stock"]), p


def v6_patch(img=None, **kw) -> dict:
  img = IMG["v6"] if img is None else img
  return P.make(IMG["stock"], img, "V6", for_car=True, **{"build": A.V6_BUILD, "cal_id": B1.cal_id_of(img), "rom": "R", **kw})


class Real(VC.V6Car):
  def __init__(self, tmp_path, mp, start):
    super().__init__(tmp_path, mp, "new")
    mp.setattr(B1, "problems", REAL[0])
    mp.setattr(checksums, "report", REAL[1])
    mp.setattr(S, "load_releases", LOAD_RELEASES)
    for n, v in REAL[2].items():
      mp.setattr(S, n, v)
    self.img, self.sha = dict(IMG), {n: P.sha256(i) for n, i in IMG.items()}
    self.give([{**p, "test_only": False} for p in PATCH.values()])      # the one lock opened here, while V6 is a test build
    st = self.d.store()
    e = st.backups()[0]
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(IMG["stock"])
    S._write_json(st.backup_path, [{**e, "code_sha256": self.sha["stock"], "assist_sets": [5, 5]}])
    self.eps = VC.V6Eps(IMG[start])
    self.eps.images = list(IMG.values())
    if start == "stock":
      os.remove(st.journal_path)
    else:
      src = "V5.2" if start.startswith("v6") else "stock"
      st.set_journal({"direction": "update" if start.startswith("v6") else "flash", "phase": "done", "source_sha256": self.sha[src],
                      "target_sha256": self.sha[start], "target_f188": V.part_number(IMG[start])})

  def give(self, patches):
    self.patches[:] = patches
    for f in (self.tmp_path / "patches").iterdir():
      f.unlink()
    for i, p in enumerate(patches):
      (self.tmp_path / "patches" / f"{i}.json").write_text(json.dumps(p))

  def install(self):
    self.recover()
    return self.tap("install") and self.is_all("v6")

  def start(self, start):
    """The page's Install from stock, its Update from a release."""
    return self.run("install" if start == "stock" else "update")

  def run(self, action):
    self.page()
    try:
      self.d._run(action)
    except VC.Crash:
      self.eps.on_request = lambda req: None
      self.boot_comma()
      return False
    return self.d.result["ok"]

  def is_all(self, name) -> bool:
    return bytes(self.eps.flash) == IMG[name] and self.held() == name


@pytest.fixture
def car(tmp_path, monkeypatch):
  return lambda start: Real(tmp_path, monkeypatch, start)


# ------------------------------------------------------------------ the images and the kit's lists

def test_the_images_are_the_real_ones():
  assert P.sha256(IMG["stock"]) == REAL[2]["STOCK_SHA256"] and P.sha256(IMG["v6"]) == REAL[2]["V6_RESULT_SHA256"]
  assert set(IMG) == {"stock", *OLDER, "v6 first", "v6"}
  assert {n for n, i in IMG.items() if B1.v6_code(i)} == {"v6 first", "v6"}


def test_v6s_places_are_the_lists():
  """Every byte that differs from stock is in a list, every guard is empty, every place is used, and the four blocks are the four."""
  a, b = IMG["stock"], IMG["v6"]
  diff = [i for i in range(len(a)) if a[i] != b[i]]
  assert [i for i in diff if not any(lo <= i < hi for lo, hi in L.V6_RANGES)] == []
  assert sorted({i & ~0xFFFF for i in diff}) == list(BLOCKS)
  assert all(b[lo:hi] == b"\xFF" * (hi - lo) for lo, hi in L.GUARDS)
  assert all(any(lo <= i < hi for i in diff) for lo, hi in L.V6_RANGES)
  assert struct.unpack(">9h", b[slice(*L.APP_AXIS)]) == struct.unpack(">9h", b[slice(*L.MON_AXIS)]) == L.V6_AXIS


def test_the_two_v6_images_have_the_same_torque_tables():
  """What differs is for whom the raise is on, never how high it is."""
  for span in (L.APP_AXIS, L.APP_TABLE, L.MON_AXIS, L.MON_TABLE):
    assert IMG["v6"][slice(*span)] == IMG["v6 first"][slice(*span)]


def test_the_kits_look_at_every_image():
  assert {n: B1.problems(i, IMG["stock"]) for n, i in IMG.items()} == {n: [] for n in IMG}
  P.check(v6_patch())
  assert S.v6_change_outside(IMG["stock"], IMG["v6"]) is None


@pytest.mark.parametrize("start", ["stock", "V5.2"])
def test_a_test_build_is_offered_to_no_car(car, start):
  c = car(start)
  c.give([{**p, "test_only": p["result_sha256"] == c.sha["v6"]} for p in PATCH.values()])
  assert not {"install", "update"} & {*c.page()[1]}


# ------------------------------------------------------------------ there and back

@pytest.mark.parametrize("start", ["stock", *OLDER])
def test_to_v6_and_back_byte_for_byte(car, start):
  c = car(start)
  assert c.page()[1] == (["install"] if start == "stock" else ["update", "restore_stock"])
  assert c.start(start), c.d.result
  assert c.is_all("v6") and sorted(c.eps.tried) == list(BLOCKS) and not c.locked
  assert c.tap("restore_stock"), c.d.result
  assert bytes(c.eps.flash) == IMG["stock"]
  assert c.install()                                        # and there again


def test_the_first_v6_is_updated_by_command_alone(car):
  c = car("v6 first")
  assert c.page()[1] == ["restore_stock"]
  assert c.run("update") and c.is_all("v6")


@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "half", "written", "erased", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
def test_the_way_back_is_cut(car, block, kind, comma):
  c = car("v6")
  c.page()
  c.cut_at(kind, block, comma)
  c.run("restore_stock")
  got = c.recover()
  if got == "v6":
    # cut before the first erase: V6 is whole and runs. The page wants its Check first and offers Restore stock only then
    assert (kind, block) == ("announced", 0x50000) and bytes(c.eps.flash) == IMG["v6"]
    assert c.page()[1] == ["check"], c.page()
    assert c.tap("check"), c.d.result
    assert c.tap("restore_stock"), c.d.result
    got = c.held()
  assert got == "stock" and bytes(c.eps.flash) == IMG["stock"], c.d.result
  assert c.install()


@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "half", "written", "erased", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
@pytest.mark.parametrize("start", ["stock", "V5.2"])
@pytest.mark.parametrize("button", ["finish", "restore_stock"])
def test_the_way_to_v6_is_cut(car, start, block, kind, comma, button):
  """Whatever is cut and whichever button is taken, the unit ends whole on an image of ours, and from it V6 is reached byte for byte."""
  c = car(start)
  c.page()
  c.cut_at(kind, block, comma)
  c.run("install" if start == "stock" else "update")
  got = c.recover(button)
  assert got in (start, "v6", "stock") and bytes(c.eps.flash) == IMG[got], (got, c.d.result)
  if "check" in c.page()[1]:                                # nothing was erased yet
    assert (kind, block) == ("announced", 0x50000) and got == start and c.tap("check"), c.d.result
  if got == "V5.2":
    assert (kind, block) == ("announced", 0x50000) and c.tap("restore_stock"), c.d.result
  assert got == "v6" or c.install()
  assert c.is_all("v6")


def end_of(c, tries=6) -> str | None:
  """What the page alone can reach: Restore stock while it is there (after its Check), as the runbook says."""
  for _ in range(tries):
    got = c.recover()
    if got in ("stock", "V5.2"):
      break
    offers = c.page()[1]
    if not {"check", "restore_stock"} & set(offers):
      break                         # after two refusals that changed nothing the page stops offering it
    c.tap("check" if "check" in offers else "restore_stock")
  return c.held()


# How the unit answers the erases of block 0x10000: refused once or always and the block unchanged, or damaged by it and erased at the next try
REFUSED = {"once": ["locked", "ok"], "always": ["locked"] * 20, "damaged, then good": ["half", "ok"]}


@pytest.mark.parametrize("how", REFUSED)
@pytest.mark.parametrize("start", ["stock", "V5.2"])
def test_block_10000_refuses_on_the_way_to_v6(car, how, start):
  """0x50000 is erased before it: the unit stands in its boot, without power steering. What ran comes back whole from there, and without
  another erase of 0x10000 where that block is unchanged. V6 is closed on the unit from then on."""
  c = car(start)
  c.eps.erases = {0x10000: list(REFUSED[how])}
  assert not c.start(start)
  assert c.eps.tried == [0x50000, 0x10000] and c.held() is None
  assert c.recover() == start and c.is_all(start) and not c.locked
  assert c.eps.tried.count(0x10000) == (2 if how.startswith("damaged") else 1)
  assert not {"install", "update"} & {*c.page()[1]}
  assert not c.start(start) and c.is_all(start)


@pytest.mark.parametrize("how", REFUSED)
def test_block_10000_refuses_on_the_way_back(car, how):
  """Stock needs that erase. Refused with the block unchanged, V6 is made whole again: power steering, no angle steering."""
  c = car("v6")
  c.page()
  c.eps.erases = {0x10000: list(REFUSED[how])}
  c.tap("restore_stock")
  assert c.eps.tried[:2] == [0x50000, 0x10000]
  got = c.recover()
  if not how.startswith("damaged"):
    assert got == "v6" and c.is_all("v6") and c.locked
  if how == "always":
    assert end_of(c) == "v6" and c.is_all("v6") and c.locked and c.eps.tried.count(0x10000) == 2
    return
  assert end_of(c) == "stock" and bytes(c.eps.flash) == IMG["stock"]
  assert "install" not in c.page()[1]                       # V6 stays closed: that block has refused once


@pytest.mark.parametrize("start,action", [("stock", "install"), ("V5.2", "update"), ("v6", "restore_stock")])
def test_block_10000_damaged_and_never_erased_again(car, start, action):
  """The one end without a way out, in either order: its own erase damaged it, and it takes no other. The unit stays in its boot."""
  c = car(start)
  c.eps.erases = {0x10000: ["half"] * 40}
  assert not c.tap(action)
  assert end_of(c) is None


def rescue_journal() -> dict:
  """What eps_rescue.sh writes for a new comma when the old one is lost with its journal: any part may be damaged, from V5.2."""
  base, blocks = P.sha256(IMG["V5.2"]), [f"0x{a:05X}" for a, _ in S.KIT_BLOCKS]
  return {"direction": "update", "what": "rescue copy: a V6 flash was cut and its journal is lost", "phase": "aborted after erase", "source_sha256": base,
          "target_sha256": S.V6_RESULT_SHA256, "prior_sha256": base, "before_v6_sha256": base, "target_f188": V.part_number(IMG["v6"]),
          "open": blocks, "erased_blocks": blocks, "no_resume": True, "resume": False, "ts": "rescue"}


@pytest.mark.parametrize("way", ["update", "restore_stock"])
@pytest.mark.parametrize("kind", ["half", "erased"])
@pytest.mark.parametrize("block", BLOCKS)
def test_another_comma_with_the_rescue_copy(car, block, kind, way):
  c = car("V5.2" if way == "update" else "v6")
  c.page()
  c.cut_at(kind, block, True)
  c.run(way)
  assert bytes(c.eps.flash) not in (IMG["V5.2"], IMG["stock"])
  c.d.store().set_journal(rescue_journal())
  for _ in range(4):
    offers = c.page()[1]
    if c.held() == "stock" and "install" in offers:
      break
    assert c.tap("check" if "check" in offers else "restore_stock") or c.recover(), c.d.result
  assert bytes(c.eps.flash) == IMG["stock"], (c.page(), c.d.result)
  assert c.install()


# ------------------------------------------------------------------ one stray byte

PLACES = {"monitor's speeds": L.MON_AXIS[0] + 1, "monitor's table": L.MON_TABLE[0] + 1, "CRC-B": L.CRC_B_WORD[0], "letter": L.LETTER[0], "code 1": L.CODE_1[0],
          "code 2": L.CODE_2[0], "code 2, end": L.CODE_2[1] - 1, "code 3": L.CODE_3[0], "code 3, end": L.CODE_3[1] - 1, "code 4": L.CODE_4[0],
          "code 4, end": L.CODE_4[1] - 1, "calibration": L.CAL_MAIN[0], "cal6": L.CAL6[0], "cal53": L.CAL53[0], "speeds": L.APP_AXIS[0] + 1,
          "table": L.APP_TABLE[0] + 1, "sum": L.SUM_WORD[0], **{f"guard {lo:#x}": lo for lo, _ in L.GUARDS}}


@pytest.mark.parametrize("where", PLACES)
def test_a_stray_byte_on_the_unit_is_found(car, where):
  """One wrong byte anywhere V6 writes or keeps empty: that is no V6, and after the way back no stock."""
  c = car("v6")
  for name in ("v6", "stock"):
    assert c.held() == name
    c.eps.flash[PLACES[where]] ^= 1
    c.eps.reset()
    assert c.held() is None
    c.eps.flash[PLACES[where]] ^= 1
    assert name == "stock" or c.tap("restore_stock")


@pytest.mark.parametrize("where", [w for w in PLACES if w not in ("CRC-B", "sum")])
def test_a_stray_byte_in_the_image_is_refused_or_another_pin(car, monkeypatch, where):
  """The same byte in the image itself, sealed again: without a new pin it is never written. With one, still not where a guard, the letter
  or the table is: the kit looks at the image too."""
  c = car("V5.2")
  b = bytearray(IMG["v6"])
  b[PLACES[where]] ^= 1
  b = checksums.fix(bytes(b))
  c.give([PATCH["V5.2"], v6_patch(b)])
  for pinned in (False, True):
    if pinned:
      pin(monkeypatch, P.sha256(b))
    ok = c.start("V5.2")
    looks = pinned and where in LOOKED_AT_BY_THE_PIN_ALONE
    assert ok is looks and bytes(c.eps.flash) == (b if looks else IMG["V5.2"]) and (looks or not c.eps.tried), c.d.result


# the image's meaning inside V6's own code and calibration is the builder's proof; the kit has only the sha for it
LOOKED_AT_BY_THE_PIN_ALONE = ("code 1", "code 2", "code 2, end", "code 3", "code 3, end", "code 4", "code 4, end", "calibration", "cal6", "cal53")


@pytest.mark.parametrize("start", ["stock", "V5.2"])
def test_a_wrong_image_is_refused(car, monkeypatch, start):
  """V5.2 given as V6, V6 with stock's speeds, V6 with speeds of the right order but not V6's, and V6 without its rom mark."""
  c = car(start)

  def with_axis(axis):
    b = bytearray(IMG["v6"])
    for lo, hi in (L.APP_AXIS, L.MON_AXIS):
      b[lo:hi] = struct.pack(">9h", *axis)
    return checksums.fix(bytes(b))
  bad = {"V5.2": P.make(IMG["stock"], IMG["V5.2"], "V6", for_car=True, build=A.V6_BUILD, cal_id=0xFA90, rom="R"),
         "stock's speeds": v6_patch(with_axis((20, 40, 60, 80, 100, 120, 160, 200, 240))),
         "other speeds": v6_patch(with_axis((40, 80, 90, 100, 120, 160, 200, 222, 240))),
         "no rom": {k: v for k, v in v6_patch().items() if k != "rom"}}
  for name, p in bad.items():
    c.give([p] if name == "V5.2" else [PATCH["V5.2"], p])
    pin(monkeypatch, p["result_sha256"])
    assert not c.start(start) and bytes(c.eps.flash) == IMG[start] and not c.eps.tried, name


# ------------------------------------------------------------------ the planted errors: what each new check is for

def test_planted_the_lists_of_before(car, monkeypatch):
  """The kit until 2026-12-22: the patch of this build does not load, a unit that holds it is 'unknown', and Restore stock refuses."""
  c = car("v6")
  monkeypatch.setattr(P, "BLOCK1_MAY_CHANGE", ((0x1D12C, 0x1D13E), (0x1FFE4, 0x1FFE8)))
  c.eps.reset()
  c.d._run("identify")
  c.d._run("restore_stock")
  assert not c.d.result["ok"] and bytes(c.eps.flash) == IMG["v6"] and not c.eps.tried


@pytest.mark.parametrize("lost", [r for r in L.V6_RANGES if r != L.CRC_B_WORD])
def test_planted_a_place_missing_from_the_list(monkeypatch, lost):
  monkeypatch.setattr(L, "V6_RANGES", tuple(r for r in L.V6_RANGES if r != lost))
  assert "a byte outside its places" in S.v6_change_outside(IMG["stock"], IMG["v6"])


def test_planted_a_restore_that_leaves_a_byte(car):
  c = car("v6")
  real = c.eps._answer

  def answer(req):
    got = real(req)
    if req[:4] == b"\x31\x01\x03\x04":                       # everything is written and checked: one byte of V6 comes back
      c.eps.flash[L.CODE_4[0]] = IMG["v6"][L.CODE_4[0]] ^ 0x55
    return got
  c.eps._answer = answer
  c.tap("restore_stock")
  assert c.held() != "stock"
