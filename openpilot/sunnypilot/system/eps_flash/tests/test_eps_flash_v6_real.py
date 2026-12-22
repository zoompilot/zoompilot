"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

V6 through the kit with the real images, on the kit's simulated unit (V6Car): stock, V5.2, V5.3 and the newest trial build of V6. Everything
of the kit runs as shipped, its lists and its look at the image too; only V6's three locks (placeholder mark, pin, switch file) are opened,
for this simulated unit. The images are not in this repo: EPS_STOCK_IMAGE, EPS_V52_IMAGE, EPS_V53_IMAGE, EPS_V6_CARLIKE. Nothing here is a
flash of a real EPS.
"""
import json
import os
import struct

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import block1 as B1, checksums, patch as P, release as R, session as S, v6_layout as L, vbf as V
from openpilot.sunnypilot.system.eps_flash.tests import v6_car as VC
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import pin

ENV = {"stock": "EPS_STOCK_IMAGE", "v52": "EPS_V52_IMAGE", "v53": "EPS_V53_IMAGE", "v6": "EPS_V6_CARLIKE"}
pytestmark = pytest.mark.skipif(not all(os.path.isfile(os.environ.get(e, "")) for e in ENV.values()), reason=f"{', '.join(ENV.values())} not set")
BLOCKS = L.BASE_TO_V6_BLOCKS
# before V6Car puts its own in their place
REAL = (B1.problems, checksums.report, {n: getattr(S, n) for n in ("STOCK_SHA256", "STOCK_REST_SHA256", "V52_RESULT_SHA256", "V53_RESULT_SHA256",
                                                                   "V6_BASE_SHA256")})
IMG: dict[str, bytes] = {}


@pytest.fixture(autouse=True, scope="module")
def images():
  for n, e in ENV.items():
    with open(os.environ[e], "rb") as f:
      IMG[n] = f.read()


def v6_patch(img=None, **kw) -> dict:
  img = IMG["v6"] if img is None else img
  return P.make(IMG["stock"], img, "V6 trial", for_car=True, **{"build": A.V6_BUILD, "cal_id": B1.cal_id_of(img), "rom": "R", **kw})


class Real(VC.V6Car):
  def __init__(self, tmp_path, mp, start):
    super().__init__(tmp_path, mp, "new")
    mp.setattr(B1, "problems", REAL[0])
    mp.setattr(checksums, "report", REAL[1])
    for n, v in REAL[2].items():
      mp.setattr(S, n, v)
    mp.setattr(R, "V53_RELEASED", False)                   # as shipped: the page's Install writes V5.2
    self.img, self.sha = dict(IMG), {n: P.sha256(i) for n, i in IMG.items()}
    self.give([P.make(IMG["stock"], IMG["v52"], "V5.2", for_car=True, build=S.V52_BUILD, cal_id=A.CAL_ID_R9C),
               P.make(IMG["stock"], IMG["v53"], "V5.3", for_car=True, build=S.V53_BUILD, cal_id=A.CAL_ID_R9G), v6_patch()])
    pin(mp, self.sha["v6"])
    st = self.d.store()
    e = st.backups()[0]
    with open(os.path.join(st.dumps, "c1.bin"), "wb") as f:
      f.write(IMG["stock"])
    S._write_json(st.backup_path, [{**e, "code_sha256": self.sha["stock"], "assist_sets": [5, 5]}])
    self.eps = VC.V6Eps(IMG[start])
    self.eps.images = list(IMG.values())
    src = "v52" if start == "v6" else "stock"
    st.set_journal({"direction": "update" if start == "v6" else "flash", "phase": "done", "source_sha256": self.sha[src],
                    "target_sha256": self.sha[start], "target_f188": V.part_number(IMG[start])})

  def give(self, patches):
    self.patches[:] = patches
    for f in (self.tmp_path / "patches").iterdir():
      f.unlink()
    for i, p in enumerate(patches):
      (self.tmp_path / "patches" / f"{i}.json").write_text(json.dumps(p))

  def install_v52(self):
    self.recover()
    return self.tap("install")

  def is_all(self, name) -> bool:
    return bytes(self.eps.flash) == IMG[name] and self.held() == name


@pytest.fixture
def car(tmp_path, monkeypatch):
  return lambda start: Real(tmp_path, monkeypatch, start)


# ------------------------------------------------------------------ the images and the kit's lists

def test_the_images_are_the_real_ones():
  assert [P.sha256(IMG[n]) for n in ("stock", "v52", "v53")] == [REAL[2][k] for k in ("STOCK_SHA256", "V52_RESULT_SHA256", "V53_RESULT_SHA256")]
  assert REAL[2]["V6_BASE_SHA256"] == REAL[2]["V52_RESULT_SHA256"] and REAL[2]["V6_BASE_SHA256"].startswith("64d140e7") and B1.v6_code(IMG["v6"])


def test_v6s_places_are_the_lists():
  """Every byte that differs from V5.2 is in a list, every guard is empty, every place is used, and the four blocks are the four."""
  a, b = IMG["v52"], IMG["v6"]
  diff = [i for i in range(len(a)) if a[i] != b[i]]
  assert [i for i in diff if not any(lo <= i < hi for lo, hi in L.BASE_TO_V6_RANGES)] == []
  assert sorted({i & ~0xFFFF for i in diff}) == list(BLOCKS)
  assert all(b[lo:hi] == b"\xFF" * (hi - lo) for lo, hi in L.GUARDS)
  assert all(any(lo <= i < hi for i in diff) for lo, hi in L.BASE_TO_V6_RANGES)
  assert struct.unpack(">9h", b[slice(*L.APP_AXIS)]) == struct.unpack(">9h", b[slice(*L.MON_AXIS)]) == L.V6_AXIS


def test_the_kits_look_at_every_image():
  assert {n: B1.problems(i, IMG["stock"]) for n, i in IMG.items()} == {n: [] for n in IMG}
  P.check(v6_patch())
  old, new = {"build": S.V52_BUILD, "result_sha256": S.V52_RESULT_SHA256}, {"build": A.V6_BUILD, "rom": "R"}
  assert S.v6_change_outside(old, new, IMG["v52"], IMG["v6"]) is None


def test_todays_locks_still_refuse(car, monkeypatch):
  c = car("v52")
  monkeypatch.setattr(R, "V6_PLACEHOLDERS", True)
  assert not c.start_v6() and "no released V6 image yet" in c.d.result["msg"] and c.is_all("v52") and not c.eps.tried
  monkeypatch.setattr(R, "V6_PLACEHOLDERS", False)
  os.unlink(R.V6_TEST_FILE)
  assert not c.start_v6() and "it needs" in c.d.result["msg"] and c.is_all("v52") and not c.eps.tried


# ------------------------------------------------------------------ there and back

def test_from_v52_to_v6_and_back_byte_for_byte(car):
  c = car("v52")
  assert c.start_v6(), c.d.result
  assert c.is_all("v6") and sorted(c.eps.tried) == list(BLOCKS)
  assert c.tap("restore_stock"), c.d.result
  assert bytes(c.eps.flash) == IMG["stock"]
  assert c.install_v52() and c.is_all("v52"), c.d.result
  assert c.start_v6() and c.is_all("v6")                    # and there again


@pytest.mark.parametrize("start", ["stock", "v53"])
def test_v6_starts_from_v52_alone(car, start):
  c = car(start)
  assert not c.start_v6() and bytes(c.eps.flash) == IMG[start] and not c.eps.tried
  assert start == "stock" or "V6 starts from V5.2" in c.d.result["msg"]


@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "half", "written", "erased", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
def test_the_way_back_is_cut(car, block, kind, comma):
  c = car("v6")
  c.page()
  c.cut_at(kind, block, comma)
  c.run("restore_stock")
  assert bytes(c.eps.flash) != IMG["v52"]
  got = c.recover()
  if got == "v6":
    # cut before the first erase: V6 is whole and runs. The page wants its Check first and offers Restore stock only then
    assert (kind, block) == ("announced", 0x50000) and bytes(c.eps.flash) == IMG["v6"]
    assert c.page()[1] == ["check"], c.page()
    assert c.tap("check"), c.d.result
    assert c.tap("restore_stock"), c.d.result
    got = c.held()
  assert got == "stock" and bytes(c.eps.flash) == IMG["stock"], c.d.result
  assert c.install_v52() and c.is_all("v52")


@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "half", "written", "erased", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
def test_the_way_to_v6_is_cut(car, block, kind, comma):
  """Whatever is cut, the unit ends whole on one of the four images, and from it V5.2 is reached byte for byte."""
  c = car("v52")
  c.eps.reset()
  c.d._run("identify")
  c.cut_at(kind, block, comma)
  c.run("update")
  got = c.recover()
  assert got in ("v52", "v6", "stock") and bytes(c.eps.flash) == IMG[got], (got, c.d.result)
  assert not (got == "v52" and (kind, block) != ("announced", 0x50000))
  if got == "v6":
    if "restore_stock" not in c.page()[1]:
      assert c.tap("check"), c.d.result
    assert c.tap("restore_stock"), c.d.result
  assert (got == "v52" or c.install_v52()) and c.is_all("v52")


def end_of(c, tries=6) -> str | None:
  """What the page alone can reach: Restore stock while it is there (after its Check), as the runbook says."""
  for _ in range(tries):
    got = c.recover()
    if got in ("stock", "v52"):
      break
    offers = c.page()[1]
    if not {"check", "restore_stock"} & set(offers):
      break                         # after two refusals that changed nothing the page stops offering it
    c.tap("check" if "check" in offers else "restore_stock")
  return c.held()


# How the unit answers the erases of block 0x10000: refused once or always and the block unchanged, or damaged by it and erased at the next try
REFUSED = {"once": ["locked", "ok"], "always": ["locked"] * 20, "damaged, then good": ["half", "ok"]}


@pytest.mark.parametrize("how", REFUSED)
def test_block_10000_refuses_on_the_way_to_v6(car, how):
  """0x50000 is erased before it: the unit stands in its boot, without power steering. V5.2 comes back whole from there, and without
  another erase of 0x10000 where that block is unchanged. V6 is closed on the unit from then on."""
  c = car("v52")
  c.eps.erases = {0x10000: list(REFUSED[how])}
  assert not c.start_v6()
  assert c.eps.tried == [0x50000, 0x10000] and c.held() is None
  assert c.recover() == "v52" and c.is_all("v52") and not c.locked
  assert c.eps.tried.count(0x10000) == (2 if how.startswith("damaged") else 1)
  assert not c.start_v6() and c.is_all("v52")


@pytest.mark.parametrize("how", REFUSED)
def test_block_10000_refuses_on_the_way_back(car, how):
  """Stock and V5.2 both need that erase. Refused with the block unchanged, V6 is made whole again: power steering, no angle steering."""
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
  assert c.install_v52() and c.is_all("v52")


@pytest.mark.parametrize("start,action", [("v52", "update"), ("v6", "restore_stock")])
def test_block_10000_damaged_and_never_erased_again(car, start, action):
  """The one end without a way out, in either order: its own erase damaged it, and it takes no other. The unit stays in its boot."""
  c = car(start)
  c.eps.erases = {0x10000: ["half"] * 40}
  assert not (c.start_v6() if action == "update" else c.tap(action))
  assert end_of(c) is None


def rescue_journal() -> dict:
  """What eps_rescue.sh writes for a new comma when the old one is lost with its journal: any part may be damaged, from V6's base."""
  base, blocks = S.V6_BASE_SHA256, [f"0x{a:05X}" for a, _ in S.KIT_BLOCKS]
  return {"direction": "update", "what": "rescue copy: a V6 flash was cut and its journal is lost", "phase": "aborted after erase", "source_sha256": base,
          "target_sha256": S.V6_RESULT_SHA256, "prior_sha256": base, "before_v6_sha256": base, "target_f188": V.part_number(IMG["v6"]),
          "open": blocks, "erased_blocks": blocks, "no_resume": True, "resume": False, "ts": "rescue"}


@pytest.mark.parametrize("way", ["update", "restore_stock"])
@pytest.mark.parametrize("kind", ["half", "erased"])
@pytest.mark.parametrize("block", BLOCKS)
def test_another_comma_with_the_rescue_copy(car, block, kind, way):
  c = car("v52" if way == "update" else "v6")
  c.eps.reset()
  c.d._run("identify")
  if way == "restore_stock":
    c.page()
  c.cut_at(kind, block, True)
  c.run(way)
  assert bytes(c.eps.flash) not in (IMG["v52"], IMG["stock"])
  c.d.store().set_journal(rescue_journal())
  for _ in range(4):
    offers = c.page()[1]
    if c.held() == "stock" and "install" in offers:
      break
    assert c.tap("check" if "check" in offers else "restore_stock") or c.recover(), c.d.result
  assert bytes(c.eps.flash) == IMG["stock"], (c.page(), c.d.result)
  assert c.install_v52() and c.is_all("v52")


# ------------------------------------------------------------------ one stray byte

PLACES = {"monitor's speeds": L.MON_AXIS[0] + 1, "monitor's table": L.MON_TABLE[0] + 1, "CRC-B": L.CRC_B_WORD[0], "letter": L.LETTER[0], "code 1": L.CODE_1[0],
          "code 2": L.CODE_2[0], "code 2, end": L.CODE_2[1] - 1, "code 3": L.CODE_3[0], "code 3, end": L.CODE_3[1] - 1, "code 4": L.CODE_4[0],
          "code 4, end": L.CODE_4[1] - 1, "calibration": L.CAL_MAIN[0], "cal6": L.CAL6[0], "cal53": L.CAL53[0], "speeds": L.APP_AXIS[0] + 1,
          "table": L.APP_TABLE[0] + 1, "sum": L.SUM_WORD[0], **{f"guard {lo:#x}": lo for lo, _ in L.GUARDS}}


@pytest.mark.parametrize("where", PLACES)
def test_a_stray_byte_on_the_unit_is_found(car, where):
  """One wrong byte anywhere V6 writes or keeps empty, after the way back: that is no V5.2, and on V6 it is no V6."""
  c = car("v6")
  assert c.held() == "v6"
  c.eps.flash[PLACES[where]] ^= 1
  c.eps.reset()
  assert c.held() is None
  c.eps.flash[PLACES[where]] ^= 1
  assert c.tap("restore_stock") and c.install_v52() and c.is_all("v52")
  c.eps.flash[PLACES[where]] ^= 1
  assert c.held() is None


@pytest.mark.parametrize("where", [w for w in PLACES if w not in ("CRC-B", "sum")])
def test_a_stray_byte_in_the_image_is_refused_or_another_pin(car, monkeypatch, where):
  """The same byte in the image itself, sealed again: without a new pin it is never written. With one, still not where a guard, the letter
  or the table is: the kit looks at the image too."""
  c = car("v52")
  b = bytearray(IMG["v6"])
  b[PLACES[where]] ^= 1
  b = checksums.fix(bytes(b))
  for patches, pinned in (([*c.patches[:2], v6_patch(b)], False), ([*c.patches[:2], v6_patch(b)], True)):
    c.give(patches)
    if pinned:
      pin(monkeypatch, P.sha256(b))
    ok = c.start_v6()
    looks = pinned and where in LOOKED_AT_BY_THE_PIN_ALONE
    assert ok is looks and bytes(c.eps.flash) == (b if looks else IMG["v52"]) and (looks or not c.eps.tried), c.d.result


# the image's meaning inside V6's own code and calibration is the builder's proof; the kit has only the sha for it
LOOKED_AT_BY_THE_PIN_ALONE = ("code 1", "code 2", "code 2, end", "code 3", "code 3, end", "code 4", "code 4, end", "calibration", "cal6", "cal53")


def test_a_wrong_image_is_refused(car, monkeypatch):
  """V5.3 given as V6, V6 with stock's speeds, V6 with speeds of the right order but not V6's, and V6 without its rom mark."""
  c = car("v52")

  def with_axis(axis):
    b = bytearray(IMG["v6"])
    for lo, hi in (L.APP_AXIS, L.MON_AXIS):
      b[lo:hi] = struct.pack(">9h", *axis)
    return checksums.fix(bytes(b))
  bad = {"V5.3": P.make(IMG["stock"], IMG["v53"], "V6", for_car=True, build=A.V6_BUILD, cal_id=A.CAL_ID_R9G, rom="R"),
         "stock's speeds": v6_patch(with_axis((20, 40, 60, 80, 100, 120, 160, 200, 240))),
         "other speeds": v6_patch(with_axis((40, 80, 90, 100, 120, 160, 200, 222, 240))),
         "no rom": {k: v for k, v in v6_patch().items() if k != "rom"}}
  for name, p in bad.items():
    c.give([*c.patches[:2], p])
    pin(monkeypatch, p["result_sha256"])
    assert not c.start_v6() and bytes(c.eps.flash) == IMG["v52"] and not c.eps.tried, name


# ------------------------------------------------------------------ the planted errors: what each new check is for

def test_planted_the_lists_of_before(car, monkeypatch):
  """The kit until 2026-12-22: the patch of this build does not load, a unit that holds it is 'unknown', and Restore stock refuses."""
  c = car("v6")
  monkeypatch.setattr(P, "BLOCK1_MAY_CHANGE", ((0x1D12C, 0x1D13E), (0x1FFE4, 0x1FFE8)))
  c.eps.reset()
  c.d._run("identify")
  c.d._run("restore_stock")
  assert not c.d.result["ok"] and bytes(c.eps.flash) == IMG["v6"] and not c.eps.tried


@pytest.mark.parametrize("lost", [r for r in L.BASE_TO_V6_RANGES if r != L.CRC_B_WORD])
def test_planted_a_place_missing_from_the_list(monkeypatch, lost):
  old, new = {"build": S.V52_BUILD, "result_sha256": S.V52_RESULT_SHA256}, {"build": A.V6_BUILD, "rom": "R"}
  monkeypatch.setattr(S, "V6_BASE_RANGES", tuple(r for r in L.BASE_TO_V6_RANGES if r != lost))
  assert "outside its allowed bytes" in S.v6_change_outside(old, new, IMG["v52"], IMG["v6"])


def test_planted_another_base(car, monkeypatch):
  c = car("v52")
  monkeypatch.setattr(S, "V6_BASE_SHA256", S.V53_RESULT_SHA256)
  assert not c.start_v6() and c.is_all("v52") and not c.eps.tried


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
