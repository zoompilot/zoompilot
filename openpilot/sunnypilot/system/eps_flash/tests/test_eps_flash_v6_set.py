"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A V6 update reads the calibration set itself (session.raised_set): a stock backup that never read it is enough, and nothing but two
valid, equal reads of a set V6 raises goes on. A refusal waits for the full compare, which locks angle steering on firmware we do not
know; nothing is erased.
"""
import itertools
import json
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import ccp, checksums, release as R, session as S, vbf as V, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import assist_ram, patched
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car

OLD = {}                                  # a backup from before the field


class SetCar(V6Car):
  def __init__(self, tmp_path, monkeypatch, start="new", *backups):
    super().__init__(tmp_path, monkeypatch, start)
    self.give(*(backups or [OLD]))
    self.asked: list[bytes] = []
    self.eps.on_request = lambda req: self.asked.append(bytes(req))

  def give(self, *fields):
    """One backup of the stock dump per entry of fields: what each says about the set."""
    st = self.d.store()
    e = {k: v for k, v in st.backups()[0].items() if not k.startswith("assist")}
    S._write_json(st.backup_path, [{**e, "ts": f"t{i}", **f} for i, f in enumerate(fields)])

  def change_at(self, n, what):
    """what() right before the n-th look at the learn flag: each read of the set begins with one."""
    real, seen = self.eps.ccp.send, itertools.count(1)

    def send(arb, d):
      if d[0] == ccp.SET_MTA and int.from_bytes(d[4:8], "big") == S.ASSIST_LEARN and next(seen) == n:
        what()
      real(arb, d)
    self.eps.ccp.send = send

  def silent_to(self, *cmds):
    real = self.eps.ccp.send
    self.eps.ccp.send = lambda arb, d: self.eps.ccp.cros.append(bytes(d)) if d[0] in cmds else real(arb, d)

  @property
  def record(self):
    path = os.path.join(self.d.store().unit_dir, S.SET_READS)
    return json.load(open(path)) if os.path.exists(path) else None

  def sent(self) -> list[int]:
    return [c[0] for c in self.eps.ccp.cros]

  def told_off(self) -> bool:
    return "Turn the car fully off before driving." in self.d.status.snapshot()["plain"]

  def refused(self, why: str):
    backups, journal = self.d.store().backups(), self.journal()
    assert not self.start_v6() and why in self.d.result["msg"], self.d.result
    assert self.held() == "new" and not self.eps.tried and not self.locked
    assert self.d.store().backups() == backups and self.journal() == journal and not self.d.result["fatal"]
    assert not self.sent() or self.sent()[-1] == ccp.DISCONNECT


def no_bus():
  raise RuntimeError("no bus")


@pytest.fixture
def car(tmp_path, monkeypatch):
  return lambda *backups, start="new": SetCar(tmp_path, monkeypatch, start, *backups)


# ------------------------------------------------------------------ goes on

@pytest.mark.parametrize("backup", [OLD, {"assist_set": 5}, {"assist_set": None, "assist_set_why": "read failed"}, {"assist_set": 5, "assist_sets": [5, 5]}])
def test_set_5_read_twice_goes_on(car, backup):
  """Also with a set on record: it is read again."""
  c = car(backup)
  before = c.d.store().backups()
  assert c.start_v6() and c.held() == "v6" and not c.locked, c.d.result
  looks = [m for m in c.eps.ccp.cros if m[0] == ccp.SET_MTA and int.from_bytes(m[4:8], "big") == S.ASSIST_LEARN]
  assert len(looks) == 2 and set(c.sent()) <= ccp.READ_ONLY and c.sent()[0] == ccp.CONNECT
  assert c.sent()[-1] == ccp.DISCONNECT and c.sent().count(ccp.DISCONNECT) == 1
  assert c.d.store().backups() == before                    # never an entry made up
  assert [(e["sets"], e["why"]) for e in c.record] == [([5, 5], None)]
  assert not any("assist set not read" in x for x in c.d.status.snapshot()["lines"])


def test_the_read_ends_before_the_first_programming_session(car):
  c = car()
  at = []
  c.eps.on_request = lambda req: at.append(c.sent()[-1:]) if req == b"\x10\x02" else None
  assert c.start_v6() and at and all(x == [ccp.DISCONNECT] for x in at)


def test_the_erase_gates_are_what_is_asked(car):
  """Engine off and 11.3 V, never a backup's engine or charger: the two would exclude each other."""
  c = car()
  asked = []
  c.d.gates = lambda mv, **kw: asked.append(mv) or []
  assert c.start_v6()
  n = len(c.sent())
  assert n and S.VOLTAGE_BACKUP_MV not in asked and S.VOLTAGE_BACKUP_FLOOR_MV not in asked and S.VOLTAGE_ERASE_MV in asked


def test_a_gate_that_is_not_met_comes_before_any_frame(car):
  c = car()
  c.eps.reset()
  c.d._run("identify")
  c.d.gates = lambda mv, **kw: ["engine off: start it"] if mv == S.VOLTAGE_ERASE_MV else []
  c.d._run("update")
  assert not c.d.result["ok"] and c.d.result["reason"] == "gate" and not c.sent() and not c.eps.tried


def test_a_cut_update_is_finished_without_a_read(car):
  """The unit sits in its boot: no application, no CCP, and the update was judged when it began."""
  c = car()
  c.cut_after_write("update", 0x40000)
  n = len(c.sent())
  c.eps.ccp.ram.update(assist_ram(8))
  assert c.tap("finish") and c.held() == "v6" and len(c.sent()) == n


def test_other_updates_read_nothing(car):
  c = car(start="old")
  c.plain = True                          # the page's update, without rom R
  assert c.tap("update") and c.held() == "new" and not c.sent() and c.record is None


def test_the_way_back_reads_nothing(car):
  c = car(start="v6")
  assert c.tap("restore_stock") and c.tap("install") and not c.sent() and c.record is None


# ------------------------------------------------------------------ stops, with nothing erased

@pytest.mark.parametrize("s", [n for n in range(1, 11) if n != 5])
def test_every_other_set(car, s):
  c = car()
  c.eps.ccp.ram.update(assist_ram(s))
  c.refused(f"set {s} is not one V6 raises")
  assert [e["sets"] for e in c.record] == [[s, s]] and c.record[0]["why"]
  assert view.status(c.d.snapshot()) == ("No V6 update", "Nothing changed. The log says why.")


BAD = {"learn pending": ({"learn": 1}, "config learn pending"), "erased": ({"cfg": 0xFFFFFF}, "configuration erased"),
       "not decoded": ({"mode": 0}, "set not decoded"), "out of range": ({"set_id": 11}, "out of range"),
       "inconsistent": ({"off_a": 0x300}, "decode inconsistent")}


@pytest.mark.parametrize("on_record", [OLD, {"assist_set": 5, "assist_sets": [5, 5]}])
@pytest.mark.parametrize("bad", BAD)
def test_a_first_read_that_is_not_valid(car, bad, on_record):
  c = car(on_record)
  c.eps.ccp.ram.update(assist_ram(**BAD[bad][0]))
  c.refused(BAD[bad][1])


@pytest.mark.parametrize("bad", [*BAD, "set 8"])
def test_a_second_read_that_is_not_the_first(car, bad):
  c = car()
  c.change_at(2, lambda: c.eps.ccp.ram.update(assist_ram(8) if bad == "set 8" else assist_ram(**BAD[bad][0])))
  c.refused("two reads differ (5, " + ("8)" if bad == "set 8" else "None)"))


@pytest.mark.parametrize("backups,ok", [([{"assist_set": 8}], False), ([{"assist_sets": [8, 8], "assist_set": 8}], False),
                                        ([{"assist_sets": [5, 8], "assist_set": None}], False),
                                        ([{"assist_set": 8}, {"assist_set": None}], False), ([{"assist_set": 8}, OLD], False),
                                        ([{"assist_set": 8}, {"assist_sets": [5, 5], "assist_set": 5}], True)])
def test_a_backup_that_recorded_another_set(car, backups, ok):
  """The newest one that read a set speaks. A new backup settles it."""
  c = car(*backups)
  if ok:
    assert c.start_v6()
  else:
    c.refused("recorded 8: back up again")


@pytest.mark.parametrize("cmd", [ccp.CONNECT, ccp.SET_MTA, ccp.SHORT_UP, ccp.UPLOAD])
def test_no_answer(car, cmd):
  c = car({"assist_set": 5, "assist_sets": [5, 5]})
  c.silent_to(cmd)
  c.refused("read failed")
  assert c.eps.t < 10.0


def test_the_unit_falls_silent_between_the_reads(car):
  c = car()
  c.change_at(2, lambda: c.silent_to(ccp.CONNECT, ccp.SET_MTA, ccp.SHORT_UP, ccp.UPLOAD))
  c.refused("two reads differ (5, None)")


def test_the_end_of_the_session_is_not_answered(car):
  """It may still be open: no programming session on top of it."""
  c = car()
  c.silent_to(ccp.DISCONNECT)
  c.refused("did not end cleanly")
  assert c.d.result["reason"] == "session" and c.told_off()


@pytest.mark.parametrize("how", ["read failed", "set 8", "stop"])
def test_a_refusal_whose_session_did_not_end_says_so(car, how):
  c = car()
  c.silent_to(ccp.DISCONNECT, *([ccp.UPLOAD] if how == "read failed" else []))
  if how == "set 8":
    c.eps.ccp.ram.update(assist_ram(8))
  elif how == "stop":
    c.change_at(1, c.d.cancel_flag.set)
  c.refused({"read failed": "read failed", "set 8": "set 8 is not", "stop": "stopped while reading"}[how])
  assert "ignition off, wait 10 s" in c.d.result["msg"] and c.d.result["reason"] == "session" and c.told_off()


def test_a_refusal_whose_session_ended_does_not(car):
  c = car()
  c.eps.ccp.ram.update(assist_ram(8))
  c.refused("set 8 is not")
  assert c.d.result["reason"] == "v6" and not c.told_off() and "ignition" not in c.d.result["msg"]


@pytest.mark.parametrize("seen", ["set 5", "set 8", "not decoded", "no answer", "no end", "no bus"])
def test_unknown_firmware_is_locked_whatever_the_set(car, seen):
  """With "+" firmware that is no release of ours the compare comes before the set's refusal: it locks, and is the reason shown."""
  c = car()
  img = checksums.fix(patched(c.img["new"], [(0x4C000, b"some one else")]))
  assert V.part_number(img) == V.part_number(c.img["new"]) and img not in c.img.values()
  c.eps.flash[:] = img
  if seen in ("set 8", "not decoded"):
    c.eps.ccp.ram.update(assist_ram(8) if seen == "set 8" else assist_ram(mode=0))
  elif seen == "no bus":
    c.change_at(1, no_bus)
  elif seen != "set 5":
    c.silent_to(ccp.DISCONNECT, *([ccp.CONNECT] if seen == "no answer" else []))
  assert not c.locked and not c.start_v6() and c.locked, c.d.result
  assert not c.eps.tried and c.eps.flash == img and "neither stock nor a known release" in c.d.result["msg"]
  assert c.told_off() is (seen in ("no answer", "no end"))


@pytest.mark.parametrize("n", [1, 2])
def test_stop_during_the_read(car, n):
  c = car()
  c.change_at(n, c.d.cancel_flag.set)
  c.refused("stopped while reading the assist set")
  assert b"\x10\x02" not in c.asked      # Stop ends at once
  c.d.cancel_flag.clear()
  assert c.start_v6()                     # and nothing is left of it


def test_an_error_of_the_transport_still_ends_the_session(car):
  c = car()
  c.change_at(2, no_bus)
  c.refused("read failed: no bus")


@pytest.mark.parametrize("why", ["no application", "no file", "another image", "no backup", "no disk"])
def test_what_is_asked_before_or_with_it(car, monkeypatch, why):
  c = car({"assist_set": 5, "assist_sets": [5, 5]})
  if why in ("no file", "another image"):
    monkeypatch.setattr(R, "V6_RELEASED", False)
  if why == "no application":
    monkeypatch.setattr(S, "identify", lambda ctx, listen_s=0.0: {"where": "silent"})
    with pytest.raises(S.Abort, match="does not answer") as e:
      S.run_flash(c.ctx(), "update", rom="R")
    assert e.value.reason == "silent" and not e.value.fatal and not c.eps.tried and b"\x10\x02" not in c.asked
  elif why == "no file":
    os.unlink(R.V6_TEST_FILE)
    c.refused("it needs")
  elif why == "another image":
    with open(R.V6_TEST_FILE, "w") as f:
      f.write("ab" * 32)
    c.refused("does not hold the sha256")
  elif why == "no backup":
    st = c.d.store()                      # the dump too: a stock image proves itself without a record
    for n in os.listdir(st.dumps):
      os.unlink(os.path.join(st.dumps, n))
    c.refused("back up first")
  else:
    real_w = S._write_json

    def full(path, obj):
      if os.path.basename(path) == S.SET_READS:
        raise OSError(28, "No space left on device")
      real_w(path, obj)
    monkeypatch.setattr(S, "_write_json", full)
    c.refused("cannot save the assist set")
    assert c.d.result["reason"] == "storage"
  assert bool(c.sent()) is (why == "no disk")


def test_the_record_decides_nothing_for_the_update(car):
  c = car()
  path = os.path.join(c.d.store().unit_dir, S.SET_READS)
  S._write_json(path, [{"ts": "t", "sets": [5, 5], "why": None}])
  c.eps.ccp.ram.update(assist_ram(8))
  c.refused("set 8 is not one V6 raises")
  assert len(c.record) == 2
  c.eps.ccp.ram.update(assist_ram(5))
  with open(path, "w") as f:
    f.write("{")                          # unreadable: begun anew
  assert c.start_v6() and len(c.record) == 1
