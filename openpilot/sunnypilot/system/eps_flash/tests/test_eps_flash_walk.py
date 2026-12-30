"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Every state the EPS page can be in, walked. A dead end here is a car without power steering and without a next step, so:
- the page (pure): with every gate met there is a button that can be pressed, or a text that says what to do instead; no button is
  greyed without a reason; a lock can be cleared or the text says what to do; and no message decides anything;
- the presses, on the fake EPS: every button offered does something, or stops with its reason and leaves the reason on the page.
EPS_WALK=full draws every page under every gate and last result, and presses in every state; by default the pages with every gate met,
and the presses of a fixed sample.
"""
import collections
import itertools
import json
import os
import random

import pytest

from openpilot.sunnypilot.system.eps_flash import patch as P, session as S, v6_refusals as V6R, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import KIT, Car

FULL = os.environ.get("EPS_WALK") == "full"
SHIPPED = S.load_patches(S.PATCH_DIRS[:1])
# with V6 for a car, and with a V6 that is for the simulator alone (what a car is not offered)
PATCHES = {car: [(n, {**p, "test_only": not car} if p["result_sha256"] == S.V6_RESULT_SHA256 else p) for n, p in SHIPPED] for car in (True, False)}
SHA = {p["build"]: p["result_sha256"] for _, p in SHIPPED}
V52, V6, STOCK, FORK, NEWER = SHA[0x14], S.V6_RESULT_SHA256, S.STOCK_SHA256, "f0" * 32, "ee" * 32
A, A6 = S.ANGLE_F188, S.V6_F188


def app(**kw):
  return {"where": "app", "f188": A, "modified": True, "verified": False, "recognized": False, **kw}


IDENTITIES = {
  "not read": None,
  "silent": {"where": "none", "f188": None},
  "another EPS": {"where": "other", "f188": "XXXX"},
  "stock": {"where": "app", "f188": S.STOCK_F188, "modified": False},
  "stock, another part": {"where": "app", "f188": "KSD5-3210X-B-00", "modified": False},
  "V5.2": app(recognized=True, result_sha256=V52, build=0x14, cal_id=0xFA90),
  "V6": app(f188=A6, recognized=True, result_sha256=V6, build=0x16, cal_id=0x3FB6),
  "V6, the first": app(f188=A6, recognized=True, result_sha256=S.V6_EARLIER_SHA256[0], build=0x16, cal_id=0x1A15),
  "angle, silent": app(),
  "a fork": app(build=0x15, cal_id=0xAB6A),
  "boot": {"where": "boot", "f188": S.BOOT_F188, "d100": 1},
  "boot, in a session": {"where": "boot", "f188": S.BOOT_F188, "d100": 2},
}


def dump(sha, reads=True):
  return {"code": "x", "code_sha256": sha, "code_ok": True, "reads": reads}


DUMPS = {"none": [], "stock": [dump(STOCK)], "of a release": [dump(V52)], "of a fork": [dump(FORK)], "fork, then stock": [dump(FORK), dump(STOCK)],
         "stock, then fork": [dump(STOCK), dump(FORK)], "stock, file gone": [dump(STOCK, False)]}


def flash(**kw):
  return {"direction": "update", "phase": "done", "source_sha256": V52, "target_sha256": V6, "target_f188": A6, "before_v6_sha256": V52, **kw}


PHASES = ("started", "erased", "aborted before erase", "aborted after erase", "written", "written, application not confirmed", "written, entries differ",
          "done", "releasing", "released")
JOURNALS = {
  "none": None, "empty": {},
  **{f"{d}, {p}": flash(direction=d, phase=p, **({"source_sha256": STOCK} if d == "flash" else {"target_sha256": STOCK} if d == "restore" else {}))
     for d in ("flash", "update", "restore", "repair_old", "check") for p in PHASES},
  **{f"refused {b} x{n}, {p}": flash(phase=p, lock_refusal="first" if b == "0x50000" else "later", refused={b: n}, locked=b != "0x50000")
     for b in S.KIT_NAMES for n in (1, 2, 3) for p in ("aborted after erase", "done", "released")},
  "refused, no way without it": flash(phase="aborted after erase", lock_refusal="later", refused={"0x40000": 3}, stuck=["0x40000"], repair=["0x40000"]),
  "two refused": flash(refused={"0x40000": 1, "0x30000": 1}, locked=True),
  "an older kit's refusal": flash(phase="aborted after erase", lock_refusal="later", erased_blocks=["0x50000"]),
  "an older kit's repair": {"direction": "repair_old", "phase": "done", "locked": True, "source_sha256": V52, "target_sha256": V52,
        "repair": ["0x30000", "0x50000"]},
  "an older kit's repair, cut": {"direction": "restore", "phase": "erased", "locked": True, "source_sha256": STOCK, "target_sha256": STOCK,
        "repair": ["0x50000"]},
  "finish met another block": flash(phase="aborted before erase", no_resume=True),
  "a newer kit's": flash(phase="erased", target_sha256=NEWER), "a newer kit's, done": flash(target_sha256=NEWER),
  "a newer kit's block": flash(phase="erased", open=["0x10000"]), "a newer kit's marks": flash(phase="erased", refused={"0x10000": 1}, locked=True,
        stuck=["0x10000"]),
  "a newer kit's marks, done": flash(refused={"0x10000": 3}, locked=True), "a newer flash left open": flash(newer_open=["0x10000"]),
  "damaged": flash(phase="erased", source_sha256=7), "half": {"direction": "update", "phase": "erased"}, "withdrawn image": flash(phase="erased",
        source_sha256="dd" * 32),
}
COUNTS = {"": {}, **{f"{b} worn": {b: 90} for b in sorted(S.KIT_NAMES)}, "all worn": dict.fromkeys(S.KIT_NAMES, 91)}
BLOCKED = (None, "part", "unknown", "unlisted", "other", "reads", "worn")
GATES = {"met": ([], False), "no engine signal": ([], True), "storage full": (["storage full: 3 MB free, need 32 MB"], False)}
LAST = ({"state": "idle"}, {"state": "failed", "action": "restore_stock", "result": {"ok": False}}, {"state": "fatal", "action": "update",
      "result": {"ok": False}},
        {"state": "done", "action": "restore_stock", "result": {"ok": True}}, {"state": "done", "action": "identify"})

# with no button at all: what the page says, and why nothing could help
NO_BUTTON = {
  "Trying again every 15 s.": "the EPS does not answer: the page reads it again by itself",
  "Wait: reading the EPS.": "not read yet: the page reads it by itself",
  "Not an EPS this comma knows. Send us the log.": "another EPS: nothing here is for it",
  "No backup of this EPS on the comma. Copy it back, or ask us.": "in its boot and no stock dump: there is nothing to write, and the boot cannot be backed up",
  "No stock backup here: no update, no restore.": "it runs a release, no stock dump to build on: copy the backup back; the car drives",
  "Put that version back to finish it.": "it runs, and what is open is in a part only the newer version writes",
  "of it would not erase. Send us the log.": "V6 that runs, and stock was tried twice: the car drives, openpilot does not steer it",
  "erase limit": "it runs, and a part may not be erased again",
}


class WalkStore(S.Store):
  unit_dir = "/nonexistent"      # no record of V6's erases

  def __init__(self, dumps, journal, cycles, blocked):
    self._d, self._j, self._c, self._b = dumps, journal, cycles, blocked

  def backups(self):
    return self._d

  def restore_entry(self):
    return next((e for e in reversed(self._d) if S.dump_kind(e["code_sha256"]) == "stock" and e["reads"]), None)

  def journal(self):
    return self._j

  def cycles(self):
    return self._c

  def blocked(self):
    return self._b


def pages():
  """{(what the page is drawn from): (identity, an example, how many states)} of the whole cross."""
  key, seen, n = S.images_key(SHIPPED), {}, 0
  marks = ("refused", "locked", "stuck", "newer_open", "phase", "direction")
  for (iname, i), (dname, d), (jname, j), (cname, c), lock, b, rel, retry in itertools.product(
      IDENTITIES.items(), DUMPS.items(), JOURNALS.items(), COUNTS.items(), (False, True), BLOCKED, (False, True), (False, True)):
    if b and (i is None or i["where"] not in ("app", "boot")):
      continue
    n += 1
    S.RETRY_MARKED = retry
    ident = i if i is not None or not j else {"where": "boot", "f188": None, "assumed": True}
    blocked = b and {"why": b, "images": key, "where": i["where"], "f188": i["f188"]}
    o = S.offers(ident, WalkStore(d, j, c, blocked), PATCHES[rel], True, locked_out=lock)
    o.pop("patch", None)
    j_ = {k: j[k] for k in marks if k in j} if j else j
    k = json.dumps([iname, o, j_, lock, bool(d), retry], sort_keys=True, default=str)
    if k not in seen:
      seen[k] = [i, o, j, lock, d, (iname, dname, jname, cname, lock, b, rel, retry), 0]
    seen[k][-1] += 1
  return seen, n


def draw(i, o, j, lock, d, gates, asked, last):
  st = {"identity": i, "offers": o, "journal": j, "lock": lock, "backup": d[-1] if d else None, "gates_erase": gates, "gates_backup": [],
        "interrupted": bool(j) and i is None,
        "ask_parked": asked and (i or {}).get("where") == "boot", "car": {"ignition": True, "rested": True}, "log": "x", **last}
  c = view.card(st)
  return st, c, [(a, on) for a, on in view.buttons(st) if a != "log"]


def scrambled(x):
  """Every message in it replaced: the texts of offers' reasons, the journal's and the last result's."""
  if isinstance(x, dict):
    return {k: {q: "#" + str(len(q)) for q in v} if k == "why" and isinstance(v, dict) else "#" if k in ("msg", "error",
          "what") else scrambled(v) for k, v in x.items()}
  return x


def test_every_page_has_a_way_on_or_says_why(monkeypatch):
  monkeypatch.setattr(S, "RETRY_MARKED", S.RETRY_MARKED)
  monkeypatch.setattr(V6R, "journal", lambda store: store.journal())      # read from the disk otherwise
  seen, n = pages()
  bad, none, drawn = [], collections.Counter(), 0
  for i, o, j, lock, d, name, count in seen.values():
    S.RETRY_MARKED = name[-1]
    for (gname, (gates, asked)), last in itertools.product(GATES.items() if FULL else [("met", GATES["met"])], LAST if FULL else LAST[:2]):
      drawn += 1
      st, c, b = draw(i, o, j, lock, d, gates, asked, last)
      text = f"{c.title}: {c.detail}"
      on = [a for a, enabled in b if enabled]
      if not c.detail or "None" in text or "[]" in text:
        bad.append(("no text", name, gname, last, text))
      if b and not on and gname != "storage full":
        bad.append(("greyed with every gate met", name, gname, last, text, b))
      if not b:
        why = next((v for k, v in NO_BUTTON.items() if k in c.detail), None)
        if why is None and last["state"] == "idle" and not gates:          # an unmet gate is its own reason
          bad.append(("no button, no reason", name, gname, last, text))
        elif last["state"] == "idle" and gname == "met":
          none[c.detail] += count
        if "ry again." in c.detail and "15 s" not in c.detail and not gates:
          bad.append(("'try again' without a button", name, gname, last, text))
      if o.get("v6_hold"):
        # V6 with a part that refused: only stock takes the lock off. The card says that it is locked, and why where there is no restore
        if last["state"] == "idle" and gname == "met" and c.title != "angle locked":
          bad.append(("a held V6 does not say it is locked", name, gname, last, text))
      elif lock and (i or {}).get("where") == "app" and not {"check", "backup"} & {a for a, _ in b}:
        bad.append(("locked for good", name, gname, last, text))
      # no message decides: the same page with every text in it replaced
      st2 = scrambled({**st, "offers": o, "journal": j})
      st2["result"] = {**(st.get("result") or {}), "msg": "#"}
      if view.buttons(st2) != view.buttons(st) or view.card(st2) != c:
        bad.append(("a message decided", name, gname, last, text))
  print(f"\n{n} states, {len(seen)} distinct pages, {drawn} drawn; states without a button, by text:")
  for t, k in none.most_common():
    print(f"  {k:7d}  {t}")
  kinds = collections.Counter((b[0], b[1][0], b[4]) for b in bad)
  assert not bad, (len(bad), kinds.most_common(25), bad[:3])


# ------------------------------------------------------------------ the presses

def blank(img, *blocks):
  b = bytearray(img)
  for a in blocks:
    b[a:a + 0x10000] = b"\xFF" * 0x10000
  return bytes(b)


def mix(img, other, *blocks):
  b = bytearray(img)
  for a in blocks:
    b[a:a + 0x10000] = other[a:a + 0x10000]
  return bytes(b)


def flip(img, *at):
  b = bytearray(img)
  for a in at:
    b[a] ^= 1
  return bytes(b)


CONTENT = {
  "stock": lambda g: g["stock"], "old": lambda g: g["old"], "new": lambda g: g["new"], "older": lambda g: g["older"],
  "old, 0x50000 blank": lambda g: blank(g["old"], 0x50000), "old, 0x40000 and 0x50000 blank": lambda g: blank(g["old"], 0x40000, 0x50000),
  "all three blank": lambda g: blank(g["old"], *KIT), "old, 0x30000 stock": lambda g: mix(blank(g["old"], 0x50000), g["stock"], 0x30000),
  "two releases": lambda g: mix(blank(g["old"], 0x50000), g["new"], 0x40000), "a fork in our blocks": lambda g: flip(g["old"], 0x4C100, 0x51234),
  "a newer version's part": lambda g: flip(blank(g["old"], 0x50000), 0x10100), "another project's": lambda g: flip(blank(g["old"], 0x50000), 0x10100, 0x20100),
}


def journals(g):
  h = {k: P.sha256(v) for k, v in g.items()}

  def f(**kw):
    return {"direction": "update", "phase": "erased", "source_sha256": h["old"], "target_sha256": h["new"], "target_f188": A, **kw}
  return {
    "none": None, "empty file": b"", "damaged": b'{"direction": "upd', "a list": b"[]", "{}": {}, "not whole": {"direction": "update", "phase": "erased"},
    "update": f(), "update, done": f(phase="done"), "install": f(direction="flash", source_sha256=h["stock"]), "restore": f(direction="restore",
          target_sha256=h["stock"], resume=True),
    "restore, done": f(direction="restore", target_sha256=h["stock"], phase="done"), "develop's refusal": f(phase="aborted after erase",
          lock_refusal="later", erased_blocks=["0x50000"]),
    "develop's first refusal": f(phase="aborted after erase", lock_refusal="first", erased_blocks=[]),
    "develop's repair": {"direction": "repair_old", "phase": "erased", "source_sha256": h["old"], "target_sha256": h["old"], "repair": ["0x50000"],
          "locked": True},
    "refused": f(phase="aborted after erase", lock_refusal="later", refused={"0x40000": 1}, prior_sha256=h["old"]),
    "refused twice, runs": f(phase="done", refused={"0x40000": 2}, locked=True, target_sha256=h["old"]),
    "a newer kit's": f(target_sha256=NEWER), "a newer kit's, refused": f(target_sha256=NEWER, refused={"0x40000": 1, "0x10000": 1}, open=["0x10000"]),
    "withdrawn image": f(source_sha256="dd" * 32), "marks of a newer kit": f(phase="done", refused={"0x10000": 1}, locked=True),
  }


DUMP_FILES = {"stock": ("stock",), "none": (), "release": ("old",), "other": ("fork",), "other, stock": ("fork", "stock"),
              "stock, damaged": ("stock", "damaged")}


def put(c, content, where, journal, dumps, lock):
  st = c.d.store()
  for p in os.listdir(st.unit_dir):
    if os.path.isfile(os.path.join(st.unit_dir, p)):
      os.remove(os.path.join(st.unit_dir, p))
  for p in os.listdir(st.dumps):
    os.remove(os.path.join(st.dumps, p))
  entries = []
  for k, n in enumerate(DUMP_FILES[dumps]):
    img = {"fork": flip(c.img["old"], 0x4C100), "damaged": b""}.get(n, c.img.get(n))
    with open(os.path.join(st.dumps, f"{k}.bin"), "wb") as f:
      f.write(img)
    entries.append({"ts": str(k), "code": f"{k}.bin", "code_sha256": P.sha256(c.img["stock"] if n == "damaged" else img), "code_ok": True, "assist_set": 5})
  if entries:
    S._write_json(st.backup_path, entries)
  if journal is not None:
    with open(st.journal_path, "wb") as f:
      f.write(journal if isinstance(journal, bytes) else json.dumps(journal).encode())
  S._UNSAVED.clear()
  c.d.params.put_bool("EpsFlashLock", lock)
  c.eps.flash[:], c.eps.writ, c.eps.erases = content, where == "boot", {}
  c.eps.tried.clear()
  c.boot_comma()


FINAL = {view.REASONS[k][1] for k in ("part", "unknown", "unlisted", "other", "reads", "worn", "finish", "backup")} | \
  {view.FOREIGN_CARD, view.PART_CARD, *view.RUNS.values()}


def test_every_button_does_something(tmp_path, monkeypatch):
  c = Car(tmp_path, monkeypatch, "old")
  states = [(cn, w, jn, d, lock) for cn, w, jn, d, lock in itertools.product(CONTENT, ("app", "boot"), journals(c.img), DUMP_FILES, (False, True))
            if w == "boot" or cn in ("stock", "old", "new", "older", "a fork in our blocks")]
  total = len(states)
  if not FULL:
    states = random.Random(5).sample(states, 160)
  js, seen, ends, bad, presses = journals(c.img), set(), collections.Counter(), [], 0
  for cn, w, jn, d, lock in states:
    content = CONTENT[cn](c.img)
    put(c, content, w, js[jn], d, lock)
    page, buttons = c.page()
    o = {k: v for k, v in c.d.snapshot()["offers"].items() if k != "why"}
    j = S.known_part(c.d.store().journal(), c.patches and S.load_patches(c.d.patch_dirs))
    kind = json.dumps([cn, w, page, buttons, o, {k: v for k, v in j.items() if k not in ("cycles", "phase")}], sort_keys=True, default=str)
    if kind in seen:
      continue
    seen.add(kind)
    for b in buttons:
      if b == "backup":
        ends["backup (reads only)"] += 1
        continue
      put(c, content, w, js[jn], d, lock)
      c.page()
      presses += 1
      ok = c.tap(b)
      after = c.page()
      moved = ok or c.eps.tried or after != (page, buttons)
      if not moved and after[0][1] not in FINAL:
        bad.append(("refused at once, page unchanged", cn, w, jn, d, lock, b, c.d.result, after))
      if not ok and not after[1] and after[0][1] not in FINAL:
        bad.append(("nothing left after the press", cn, w, jn, d, lock, b, c.d.result, after))
      # pressed on to the end, with every fault gone: it runs something of ours, or says for good why not
      for _ in range(4):
        if c.held() and c.eps.where == "app" and "check" not in after[1]:
          break
        if not after[1] or after[1] == ["backup"]:
          break
        c.tap(after[1][0])
        after = c.page()
      held = c.held() if c.eps.where == "app" else None
      if held is None and after[0][1] not in FINAL:
        bad.append(("never ends", cn, w, jn, d, lock, b, c.d.result, after))
      ends[f"runs {held}" if held else after[0][1]] += 1
      foreign = (isinstance(js[jn], bytes) and js[jn]) or (isinstance(js[jn], dict) and not S.ours(js[jn], S.load_patches(c.d.patch_dirs)))
      if foreign and ok and b != "backup":
        kept = [n for n in os.listdir(c.d.store().unit_dir) if n.startswith("journal.foreign.")]
        if len(kept) != 1:
          bad.append(("the journal that was not ours is gone", cn, w, jn, d, lock, b, kept))
  print(f"\n{total} states, {len(states)} walked, {len(seen)} distinct, {presses} presses; ends: {dict(ends)}")
  assert not bad, (len(bad), bad[:6])


@pytest.mark.parametrize("name", ["Abort", "FlashError"])
def test_no_message_decides_a_press(tmp_path, monkeypatch, name):
  """The same stops with every message replaced: the same reason, page and buttons."""
  def run(sub, scramble):
    (tmp_path / sub).mkdir()
    c = Car(tmp_path / sub, monkeypatch, "old")
    out = []
    for cn, w, jn in (("old, 0x50000 blank", "boot", "update"), ("old, 0x30000 stock", "boot", "update"), ("a newer version's part", "boot", "a newer kit's"),
                      ("another project's", "boot", "none"), ("a fork in our blocks", "app", "update, done"), ("stock", "app", "restore, done"),
                            ("old", "boot", "refused")):
      put(c, CONTENT[cn](c.img), w, journals(c.img)[jn], "stock", False)
      for b in c.page()[1]:
        put(c, CONTENT[cn](c.img), w, journals(c.img)[jn], "stock", False)
        c.page()
        with monkeypatch.context() as m:
          if scramble:
            cls = {"Abort": S.Abort, "FlashError": S.U.FlashError}[name]
            init = cls.__init__
            m.setattr(cls, "__init__", lambda self, *a, init=init, **kw: init(self, *(["#" * 7] + list(a[1:]) if a and isinstance(a[0], str) else a), **kw))
          c.tap(b)
          out.append((cn, jn, b, c.d.result.get("reason"), c.d.result["ok"], c.page(), list(c.eps.tried)))
    return out
  assert run("a", False) == run("b", True)


ODD = (None, 7, -1.5, True, "", "x", "0x40000", [], [[1]], [None], ["0x40000", {}], {}, {"0x40000": "x"}, {"0x40000": None}, {"a": [1]}, {"0x40000": 1})
FIELDS = ("direction", "phase", "source_sha256", "target_sha256", "prior_sha256", "held_sha256", "refused", "cycles", "open", "erased_blocks", "repair",
          "stuck", "erasing", "lock_refusal", "locked", "no_resume", "refused_on", "newer_open", "resume", "target_f188")


@pytest.mark.parametrize("field", FIELDS)
def test_no_odd_value_in_a_journal_stops_the_page_or_the_restore(tmp_path, monkeypatch, field):
  """Damaged, but still JSON: any field with any kind of value. The page is drawn, and the restore ends on stock or a release."""
  c = Car(tmp_path, monkeypatch, "old")
  base = journals(c.img)
  for name, odd, where in itertools.product(("update", "refused"), ODD, ("app", "boot")):
    put(c, CONTENT["old" if where == "app" else "old, 0x50000 blank"](c.img), where, {**base[name], field: odd}, "stock", False)
    title, buttons = c.page()
    assert title[1] and buttons, (name, odd, where)
    if where == "boot":
      assert "restore_stock" in buttons and c.tap("restore_stock") and c.held() in ("stock", "old", "new"), (name, odd, c.d.result)
      assert c.page()[1], (name, odd)
