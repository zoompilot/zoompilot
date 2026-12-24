"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What a driver hears about the EPS away from its page: the home screen's alerts, and the question before an uninstall.
"""
import json
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import epsflashd, release as R, session as S, view
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car


@pytest.fixture
def car(tmp_path, monkeypatch):
  return lambda start="new": V6Car(tmp_path, monkeypatch, start)


def alerts(c):
  """(unfinished, update), before the EPS was read and after: the same news."""
  c.d.identity = None
  before = tuple(c.d.home_alerts(c.d.snapshot()).values())
  c.eps.reset()
  c.d._run("identify")
  return before, tuple(c.d.home_alerts(c.d.snapshot()).values())


@pytest.mark.parametrize("start,update", [("stock", None), ("older", "V"), ("old", "V"), ("new", "V6"), ("v6", None)])
def test_an_update_is_announced_to_a_car_that_runs_ours(car, start, update):
  c = car(start)
  before, after = alerts(c)
  assert before == after and after[0] is None, (before, after)
  assert (after[1] is None) == (update is None) and (update != "V6" or after[1] == "V6")
  assert after[1] == view.offered_name(c.d.snapshot()) or start == "stock"       # the page of a stock car offers, the home screen does not ask


def test_no_v6_news_while_it_is_unreleased_and_has_no_file(car, monkeypatch):
  monkeypatch.setattr(R, "V6_RELEASED", False)
  c = car()
  os.remove(R.V6_TEST_FILE)
  assert alerts(c) == ((None, None), (None, None))


def test_an_unfinished_update_is_told_until_it_is_finished(car):
  c = car()
  c.plain = False
  c.cut_at("half", 0x10000)
  c.eps.reset()
  c.d._run("identify")
  c.d.rom = "R"
  c.d._run("update")
  assert not c.eps.runs()
  before, after = alerts(c)
  assert before == ("may be", None) and after == ("is", None)
  assert c.tap("finish") and c.held() == "v6"
  assert alerts(c) == ((None, None), (None, None))


def test_an_update_that_may_cost_the_steering_is_not_advertised(car):
  c = car("old")
  assert alerts(c)[1][1]
  c.d.store().set_journal({**c.journal(), "refused": {"0x40000": 1}, "locked": True})
  assert alerts(c) == ((None, None), (None, None))


def test_the_alerts_are_written_only_when_they_change(car, monkeypatch):
  c, said = car(), []
  monkeypatch.setattr(epsflashd, "set_offroad_alert", lambda *a: said.append(a))
  alerts(c)
  for t in (100.0, 101.0, 106.0, 112.0):
    c.d.update_alerts(c.d.snapshot(), t)
  assert said == [("Offroad_EpsUnfinished", False, None), ("Offroad_EpsUpdate", True, "V6")]
  monkeypatch.setattr(R, "V6_RELEASED", False)
  os.remove(R.V6_TEST_FILE)
  c.d.update_alerts(c.d.snapshot(), 118.0)
  assert said[2:] == [("Offroad_EpsUpdate", False, None)]


def test_the_alerts_have_a_text_and_a_param():
  from openpilot.common.params import Params
  from openpilot.selfdrive.selfdrived.alertmanager import OFFROAD_ALERTS
  assert OFFROAD_ALERTS["Offroad_EpsUnfinished"]["severity"] > 0 > OFFROAD_ALERTS["Offroad_EpsUpdate"]["severity"]
  for key in ("Offroad_EpsUnfinished", "Offroad_EpsUpdate"):
    assert Params().check_key(key) and "%1" in OFFROAD_ALERTS[key]["text"]


@pytest.mark.parametrize("start,asks", [("stock", False), ("old", True), ("new", True), ("v6", True)])
def test_an_uninstall_asks_where_the_backup_is_needed(car, start, asks):
  c = car(start)
  root = c.d.store().root
  assert S.needs_its_backup(root) == asks
  if asks:
    assert c.tap("restore_stock") and c.held() == "stock" and not S.needs_its_backup(root), "stock again: nothing is lost"


def test_a_cut_install_asks_too_and_no_backup_does_not(car, tmp_path):
  c = car("stock")
  c.cut_at("half", 0x30000)
  assert not c.tap("install") and S.needs_its_backup(c.d.store().root)
  st = c.d.store()
  for n in os.listdir(st.dumps):
    os.remove(os.path.join(st.dumps, n))
  assert not S.needs_its_backup(st.root), "nothing here to lose"
  assert not S.needs_its_backup(str(tmp_path / "none"))
  with open(st.journal_path, "w") as f:
    f.write("{")
  S.needs_its_backup(st.root)                   # a broken record is no reason to fail


@pytest.mark.parametrize("sha,asks", [("stock", False), ("new", True)])
def test_a_check_changes_nothing(car, sha, asks):
  c = car()
  st = c.d.store()
  st.set_journal({"direction": "check", "phase": "done", "source_sha256": c.sha[sha], "target_sha256": c.sha[sha]})
  assert json.load(open(st.journal_path))["direction"] == "check" and S.needs_its_backup(st.root) == asks
