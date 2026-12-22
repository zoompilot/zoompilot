"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The power goes at any point of a flash, any number of times, in any order: every state that this can leave on a unit is followed until no
new one appears. In each of them the unit never runs a mix of blocks, and Restore stock ends with all four blocks as in the own dump.
"""
import json
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import epsflashd, patch as P, session as S, vbf as V
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import Crash
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car, V6Eps

BLOCKS = [a for a, _ in S.KIT_BLOCKS]
# where the power can go (V6Car.cut_at), and "erasing": inside the erase, half of the block is gone
CUTS = [(k, b) for k in ("announced", "erasing", "erased", "half", "written", "saved") for b in BLOCKS] + \
       [(k, None) for k in ("whole", "running", "restarted")]
NOISE = {"ts", "cycles", "wall", "refusal_log", "error", "what"}      # when and how often, and texts for the log: the kit decides nothing by them
LEAST = {("v6", False): (445, 21160), ("v6", True): (445, 21360), ("new", True): (1602, 81095)}      # states and cuts on 2026-12-22
COUNTERS = ("erase_cycles.json", "marker_writes.json")


class States:
  def __init__(self, tmp_path, monkeypatch, start):
    self.c = V6Car(tmp_path, monkeypatch, start)
    self.c.plain = True
    self.dir = self.c.d.store().unit_dir
    self.runs = self.cuts = self.states = 0          # flashes tried, those of them that a cut met, different states
    monkeypatch.setattr(epsflashd.cloudlog, "exception", lambda *a, **k: None)

  def save(self):
    files = {}
    for root, _, names in os.walk(self.dir):
      for n in names:
        if not root.endswith("logs"):
          with open(os.path.join(root, n), "rb") as f:
            files[os.path.relpath(os.path.join(root, n), self.dir)] = f.read()
    return bytes(self.c.eps.flash), self.c.eps.writ, self.c.locked, files

  def load(self, s):
    """The unit, the comma's files and its lock as they were, on a comma that has just started."""
    flash, writ, locked, files = s
    for root, _, names in os.walk(self.dir):
      for n in names:
        os.remove(os.path.join(root, n))
    for n, b in files.items():
      with open(os.path.join(self.dir, n), "wb") as f:
        f.write(b)
    e = self.c.eps
    e.flash[:], e.writ, e.erases, e.odd, e.on_request = flash, writ, {}, {}, lambda req: None
    e.tried.clear()
    e.reset()
    self.c.d.params.put_bool("EpsFlashLock", locked)
    self.c.d.rom = self.c.d.build = None
    self.c.boot_comma()

  @staticmethod
  def key(s):
    """What can change what the kit does next. Not the times, and of the erase counts only that there are some (90 is another test's)."""
    flash, writ, locked, files = s

    def clean(x):
      if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items() if k not in NOISE}
      return sorted((clean(v) for v in x), key=str) if isinstance(x, list) else x
    texts = {}
    for n, b in files.items():
      if n.endswith(".json"):
        j = json.loads(b)
        texts[n] = json.dumps(sorted(j) if n in COUNTERS else clean(j), sort_keys=True)
    return P.sha256(flash), writ, locked, json.dumps(texts, sort_keys=True)

  def ways(self, commands):
    """What can be done with the unit now: the page's buttons, and the commands of cmd.py."""
    c = self.c
    out = [b for b in c.page()[1] if b != "backup"]
    return out + ([w for w in ("update --rom R", "install --build 0x14", "update --build 0x15", "restore_stock") if w not in out] if commands else [])

  def do(self, way):
    """The button or the command; True when it ended as wanted. A comma that dies starts again."""
    c, (action, *opts) = self.c, way.split()
    self.runs += 1
    c.page()
    c.d.rom = "R" if opts == ["--rom", "R"] else None
    c.d.build = int(opts[1], 16) if opts[:1] == ["--build"] else None
    self.hit, self.quiet, hook = False, False, c.eps.on_request
    try:
      c.d._run(action)
      ok = c.d.result["ok"]
    except Crash:
      ok = False
    self.hit = c.eps.on_request is not hook or any(len(v) == 1 for v in c.eps.erases.values())
    self.quiet = not c.eps.tried          # nothing was erased
    c.eps.on_request, c.eps.erases = lambda req: None, {}
    c.boot_comma()
    return ok

  def go_home(self, path):
    """Restore stock, tapped until stock runs. An application that runs with an open journal is checked first; no more than those two."""
    for button in ("check", "restore_stock"):
      if button in (now := self.c.page()[1]):
        assert self.do(button), (path, button, self.c.d.result, self.blocks())
      else:
        assert button == "check", (path, now, self.c.page()[0], self.blocks())

  def cut(self, kind, block, comma):
    if kind == "erasing":
      self.c.eps.erases = {block: ["cut", "ok"]}
    else:
      self.c.cut_at(kind, block, comma)

  def never_a_mix(self, what):
    """A unit whose application runs holds one whole image that we know."""
    self.c.eps.reset()
    if self.c.eps.where == "app":
      assert self.c.held() is not None, (what, self.blocks())

  def blocks(self):
    """{block: the images that have it so}."""
    f = bytes(self.c.eps.flash)
    return {f"0x{a:05X}": [n for n, i in self.c.img.items() if i[a:a + 0x10000] == f[a:a + 0x10000]] for a in BLOCKS}

  def follow(self, commands=False, comma=True, limit=None):
    """Every state that cuts can reach from here. For each: it is no mix, and Restore stock without a cut puts all of stock back.
    commands: with everything that cmd.py can ask for too. comma: the comma's power goes with the car's as well."""
    first = self.save()
    todo, seen, ends = [(first, "start")], {self.key(first)}, {}
    while todo:
      s, path = todo.pop(0)
      self.load(s)
      self.never_a_mix(path)
      held = self.c.held() if self.c.eps.where == "app" else None
      ways = self.ways(commands)
      if held != "stock":
        self.go_home(path)
        assert bytes(self.c.eps.flash) == self.c.img["stock"] and self.c.eps.where == "app" and not self.c.eps.writ and not self.c.locked, (path, self.blocks())
      ends[held] = ends.get(held, 0) + 1
      if held not in (None, "v6") and path != "start":
        continue                          # home, or no V6 car any more
      for way in ways:
        for kind, block, dies in [(None, None, False), *((k, b, m) for k, b in CUTS for m in ((False, True) if comma and k != "erasing" else (False,)))]:
          self.load(s)
          if kind:
            self.cut(kind, block, dies)
          ok = self.do(way)
          where = f"{path} > {way}" + (f" cut {kind} {block and hex(block)}{' comma' if dies else ''}" if kind else "")
          self.never_a_mix(where)
          if kind and not self.hit:
            continue                      # this cut is not on its way
          self.cuts += bool(kind)
          n = self.save()
          k = self.key(n)
          if k not in seen:
            seen.add(k)
            self.states = len(seen)
            todo.append((n, where))
            assert limit is None or len(seen) <= limit, "more states than can be"
          if not kind and not ok and self.quiet:
            break                         # refused before the first erase: there is nothing to cut
    return len(seen), ends


def test_every_way_back_from_v6(tmp_path, monkeypatch):
  """In every run of the suite: the car's power alone is cut."""
  s = States(tmp_path, monkeypatch, "v6")
  states, ends = s.follow(comma=False)
  print(f"{states} states, {s.cuts} cuts, {s.runs} flashes; running in them: {ends}")
  assert states >= 236 and s.cuts >= 5890          # as on 2026-12-22: the test has not become smaller
  assert set(ends) == {None, "v6", "stock"}      # in the boot, V6 whole, stock whole


@pytest.mark.parametrize("start,commands", [("v6", False), ("v6", True), ("new", True)])
def test_every_way_with_a_dying_comma(tmp_path, monkeypatch, start, commands):
  """The whole of it, for a change of the kit or of the image: the comma's power goes too, every command, and the way up from V5.3."""
  if not os.environ.get("EPS_FLASH_ALL_CUTS"):
    pytest.skip("8 to 40 minutes each: EPS_FLASH_ALL_CUTS=1")
  s = States(tmp_path, monkeypatch, start)
  states, ends = s.follow(commands)
  print(f"{states} states, {s.cuts} cuts, {s.runs} flashes; running in them: {ends}")
  assert states >= LEAST[start, commands][0] and s.cuts >= LEAST[start, commands][1]
  assert {None, "v6", "stock"} <= set(ends) <= {None, "v6", "stock", "new"}


class Deaf(V6Eps):
  """The unit answers stock's checksum for 0x10000, whatever is in it: to the kit it looks done."""
  crc = b""

  def _answer(self, req):
    if req[:4] == b"\x31\x01\xFF\x01" and int.from_bytes(req[4:8], "big") == S.OTHER_BLOCK[0]:
      return b"\x71\x01\xFF\x01\x10" + self.crc
    return super()._answer(req)


@pytest.mark.parametrize("noticed", [True, False])
def test_a_restore_without_0x10000_is_found(tmp_path, monkeypatch, noticed):
  """Planted: the restore out of the boot leaves V6's 0x10000 as it is, once with the kit's own end check at work and once past it."""
  s = States(tmp_path, monkeypatch, "v6")
  if noticed:
    run = S.run_flash
    monkeypatch.setattr(S, "run_flash", lambda ctx, d, **kw: run(ctx, d, **{**kw, **({"dump_blocks": [a for a in kw["dump_blocks"] if a != S.OTHER_BLOCK[0]]}
                                                                                     if kw.get("dump_blocks") else {})}))
  else:
    s.c.eps.__class__ = Deaf
    a, b = S.OTHER_BLOCK
    s.c.eps.crc = V.crc16(s.c.img["stock"][a:b]).to_bytes(2, "big")
  with pytest.raises(AssertionError) as e:
    s.follow(limit=60)
  assert "'0x10000': ['v6']" in str(e.value)
