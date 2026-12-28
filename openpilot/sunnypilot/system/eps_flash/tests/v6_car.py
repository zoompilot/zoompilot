"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

test_eps_flash.py's Car with V6 beside three releases from before it: "new" is the newest of those, the one most tests start from.
"""
import json
import os

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import checksums, epsflashd, patch as P, session as S, \
  v6_refusals as V6R, vbf as V
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import assist_ram, CAL, Car, Crash, FakeCcp, FakeEps, patched, v6_over
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash_v6 import pin

FF00 = b"\x31\x01\xFF\x00"


class V6Eps(FakeEps):
  """odd: {block: answer}, one erase request answered so, the block unchanged. refusals: every (block, how) so far;
  standing: blocks whose last erase was refused; killed: blocks that held one of `images` right before the erase that damaged
  them for ever. ccp: the application's CCP slave, silent in the boot."""

  def __init__(self, img):
    super().__init__(img)
    self.odd: dict[int, bytes] = {}
    self.refusals: list[tuple[int, str]] = []
    self.standing: set[int] = set()
    self.killed: set[int] = set()
    self.images: list[bytes] = []
    self.ccp = FakeCcp(b"", ram=assist_ram(5))

  def send(self, arb, d):
    if self.where == "app":
      self.ccp.send(arb, d)

  def recv(self, timeout_s):
    if self.ccp.q:
      return self.ccp.q.pop(0)
    self.t += timeout_s
    return None

  def erase(self, a):
    todo = self.erases.get(a) or ["ok"]
    how = todo[0]
    if how in ("locked", "half"):
      self.refusals.append((a, how))
      self.standing.add(a)
    if todo == ["half"] and any(self.flash[a:a + 0x10000] == i[a:a + 0x10000] for i in self.images):
      self.killed.add(a)
    ok = super().erase(a)
    if ok:
      self.standing.discard(a)
    return ok

  def _answer(self, req):
    a = int.from_bytes(req[4:8], "big")
    if req[:4] == FF00 and a in self.odd:
      self.tried.append(a)
      self.refusals.append((a, "odd"))
      self.standing.add(a)
      self.writ = True
      return self.odd.pop(a)
    return super()._answer(req)


class V6Car(Car):
  def __init__(self, tmp_path, monkeypatch, start="new"):
    super().__init__(tmp_path, monkeypatch, "new" if start == "v6" else start, v6=False)
    v6 = v6_over(self.img["stock"], [(0x37ED7, b"+"), (0x48C00, b"\0\x04\xC0\0")])
    assert v6[0x10000:0x20000] != self.img["new"][0x10000:0x20000] and V.part_number(v6) == S.V6_F188
    self.img["v6"] = v6
    p = P.make(self.img["stock"], v6, "v6", for_car=True, build=A.V6_BUILD, cal_id=0x6222, rom="R")
    self.patches.append(p)
    (self.tmp_path / "patches" / "16.json").write_text(json.dumps(p))
    self.sha = {n: P.sha256(i) for n, i in self.img.items()}
    pin(monkeypatch, self.sha["v6"])
    st = self.d.store()
    S._write_json(st.backup_path, [{**e, "assist_sets": [5, 5]} for e in st.backups()])
    self.eps = V6Eps(self.img[start])
    self.eps.images = list(self.img.values())
    if start == "v6":
      self.d.store().set_journal({"direction": "update", "phase": "done", "source_sha256": self.sha["new"], "target_sha256": self.sha["v6"],
                                  "target_f188": V.part_number(v6), V6R.BEFORE: self.sha["new"]})

  def correct(self):
    """Makes the next update V6's calibration correction: from here "v6" is the earlier V6 image."""
    b = checksums.fix(patched(self.img["v6"], [(CAL + 16, b"rowz")]))
    self.img["v6b"], self.sha["v6b"] = b, P.sha256(b)
    self.eps.images.append(b)
    p = P.make(self.img["stock"], b, "v6b", for_car=True, build=A.V6_BUILD, cal_id=0x6223, rom="R")
    self.patches.append(p)
    (self.tmp_path / "patches" / "16b.json").write_text(json.dumps(p))
    pin(self.monkeypatch, self.sha["v6b"])
    self.monkeypatch.setattr(S, "V6_EARLIER_SHA256", (self.sha["v6"],))

  def ctx(self, lock=lambda on: None):
    return S.Ctx(self.eps, self.d.store(), S.Status(), [(p["name"], p) for p in self.patches], lambda mv, **kw: [], lambda s: True,
                 lambda: False, lock, was_locked=self.locked)

  @property
  def locked(self) -> bool:
    return self.d.params.get_bool(epsflashd.LOCK)

  def start_v6(self) -> bool:
    """The page's Update, or cmd.py's."""
    self.eps.reset()
    self.d._run("identify")
    self.d._run("update")
    return self.d.result["ok"]

  def cut_at(self, kind: str, block: int | None = None, comma: bool = False) -> None:
    """The next run of the unit is cut once, at a state that can change what the kit does next (D17g g2):
    announced (the erase is in the journal, not sent), half (half of the block's data written), written (the block is right,
    nobody was told), erased / saved (the block's erase / write is done and recorded, the next step not begun), whole (every
    block right, before 0304), running (0304 done, before the reset), restarted (the application is asked for the first time
    after the reset). comma: the comma dies too, else only the EPS's power goes."""
    seen = {"reset": False, "last": None}

    def cut(req):
      sid, x = req[0], self.eps.xfer
      a = int.from_bytes(req[4:8], "big")
      hit = {"announced": req[:4] == FF00 and a == block, "half": sid == 0x37 and x and x[0] == block, "written": sid == 0x37 and x and x[0] == block,
             "whole": req[:4] == b"\x31\x01\x03\x04", "running": req[:2] == b"\x11\x01", "restarted": seen["reset"],
             "erased": seen["last"] == ("erased", block), "saved": seen["last"] == ("saved", block)}[kind]
      seen["last"] = ("erased", a) if req[:4] == FF00 else ("saved", x[0]) if sid == 0x37 and x else None
      if req[:2] == b"\x11\x01":
        seen["reset"] = True
      if not hit:
        return
      self.eps.on_request = lambda req: None
      if kind == "half":
        self.eps.flash[block:block + len(x[1]) // 2] = x[1][:len(x[1]) // 2]
      elif kind == "written":
        self.eps._answer(req)
      self.eps.reset()
      if comma:
        raise Crash
      raise TimeoutError
    self.eps.on_request = cut

  def die_writing(self, name: str, n: int, after: bool) -> None:
    """The comma dies at the n-th write of the unit's file `name`, before or after it is on the disk."""
    real, seen = os.replace, {"n": 0}

    def replace(a, b):
      if os.path.basename(b) != name:
        return real(a, b)
      seen["n"] += 1
      if seen["n"] != n:
        return real(a, b)
      if after:
        real(a, b)
      self.monkeypatch.setattr(os, "replace", real)
      raise Crash
    self.monkeypatch.setattr(os, "replace", replace)
    self.real_replace = real

  def run(self, action: str) -> bool:
    """One command of the daemon. False: the comma died, and is back."""
    try:
      self.d._run(action)
      return True
    except Crash:
      self.boot_comma()
      return False
    finally:
      self.eps.on_request = lambda req: None
      if hasattr(self, "real_replace"):
        self.monkeypatch.setattr(os, "replace", self.real_replace)

  def cut_after_write(self, action, block) -> None:
    """The power goes right after `block` was written."""
    self.d._run("identify")
    self.cut_at("written", block)
    self.run(action)
