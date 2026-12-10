"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The models card while a big model is on its way to the device: what each of
jetlink's steps reads as on the comma 4's small screen, and the two buttons
that come with it.
"""
import os
from unittest import mock

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.ui.sunnypilot.tests.helpers import jetlink_status, render

pytestmark = pytest.mark.usefixtures("gui")

PICK = "Light Speed 2 (November 3, 2026)"
ALIVE = os.getpid()


def fetching(state, **fields):
  return {'state': state, 'pid': ALIVE, 'name': PICK, 'got': 0, 'total': 470 << 20, **fields}


class CardTest(OpenpilotTestCase):
  def setUp(self):
    super().setUp()
    from openpilot.common.params import Params
    from openpilot.selfdrive.ui.ui_state import ui_state
    self.ui = ui_state
    self.params = ui_state.params = Params()
    ui_state.update_params()
    self.saved = ui_state.jetlink, ui_state.started, ui_state.chestnut_present
    ui_state.started, ui_state.chestnut_present = False, False

  def tearDown(self):
    self.ui.jetlink, self.ui.started, self.ui.chestnut_present = self.saved
    super().tearDown()

  def link(self, **fields):
    self.ui.jetlink = jetlink_status(enabled=True, present=True, model=PICK, **fields)

  def task(self):
    from openpilot.selfdrive.ui.sunnypilot.accelerator_link import big_model_task
    return big_model_task()


class TestTheCard(CardTest):
  def test_nothing_on_its_way_says_nothing(self):
    self.link(ready=True)
    assert self.task() is None

  def test_the_comma_downloading_reads_like_the_small_models_download(self):
    self.link(fetch=fetching('downloading', got=117 << 20, speed=6 << 20, eta_s=59))
    task = self.task()
    assert (task.title, task.name, task.tone) == ("downloading", "light speed 2", 'busy')
    assert task.detail == "25% | 59 s left"
    assert task.frac == pytest.approx(0.25, abs=0.01)

  def test_a_download_comes_before_a_drives_join(self):
    # onroad the join speaks for the stand-in; the pick is the download
    self.link(fetch=fetching('downloading', got=10 << 20), progress={'stage': 'connect', 'frac': 0.0, 'msg': '',
                                                                      'code': 'ready_waiting_window'})
    assert self.task().title == "downloading"

  def test_no_internet_is_paused_in_amber(self):
    self.link(fetch=fetching('offline', got=200 << 20, pid=2 ** 22 + 7))
    task = self.task()
    assert (task.title, task.detail, task.tone) == ("paused", "no internet", 'warn')
    assert task.frac == pytest.approx(200 / 470, abs=0.01), "the bar keeps what it has"

  def test_a_waiting_download_says_more_than_a_parked_run_waiting(self):
    self.link(fetch=fetching('offline'), progress={'stage': 'waiting', 'frac': 0.0, 'msg': '', 'code': 'waiting_for_host'})
    assert (self.task().title, self.task().detail) == ("paused", "no internet")

  def test_the_comma_measures_its_own_speed(self):
    # the provisioning run's download carries the speed jetlink measured
    self.link(progress={'stage': 'download', 'frac': 0.5, 'msg': '', 'code': 'downloading',
                        'args': {'got_mb': 235, 'total_mb': 470, 'speed': 5 << 20}})
    assert self.task().detail == "50% | 47 s left"

  def test_the_devices_build_is_a_step_of_its_own(self):
    self.link(progress={'stage': 'build', 'frac': 0.4, 'msg': '', 'code': 'build', 'args': {'eta_s': 170}})
    task = self.task()
    assert (task.title, task.detail) == ("installing", "40% | 3 min left")

  def test_downloaded_says_what_comes_next(self):
    self.link(downloaded=True)
    assert (self.task().title, self.task().detail) == ("downloaded", "sends to device next")
    self.ui.started = True
    assert self.task().detail == "installs when parked"

  def test_a_finished_download_outranks_a_runs_old_waiting(self):
    self.link(downloaded=True, progress={'stage': 'waiting', 'frac': 0.0, 'msg': '', 'code': 'waiting_for_host'})
    assert (self.task().title, self.task().detail) == ("downloaded", "installs when device is on")

  def test_cancel_goes_back_to_what_the_device_has(self):
    from openpilot.selfdrive.ui.sunnypilot.accelerator_link import cancel_target
    self.link(standin="Cinque Terre V3", standin_ref="c" * 40, fetch=fetching('downloading'))
    assert cancel_target(self.task()) == "c" * 40
    self.link(standin="Cinque Terre V3", standin_ref="c" * 40)
    assert cancel_target(self.task()) is None, "nothing being installed"
    self.link(fetch=fetching('downloading'))
    assert cancel_target(self.task()) is None, "nothing to go back to"

  def test_the_list_says_how_far_along_the_pick_is(self):
    from openpilot.selfdrive.ui.sunnypilot.accelerator_link import big_model_note
    self.link(fetch=fetching('downloading', got=235 << 20))
    assert big_model_note("x" * 40, PICK, self.task()) == "downloading 50%"


class TestThePanel(CardTest):
  def panel(self):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
    with mock.patch("openpilot.sunnypilot.jetlink_adapter.status", return_value=self.ui.jetlink):
      layout = ModelsLayoutMici()
      render(layout, 536, 240)
    return layout

  def test_cancel_is_offered_parked_with_something_to_go_back_to(self):
    self.link(standin="Cinque Terre V3", standin_ref="c" * 40, fetch=fetching('downloading'))
    layout = self.panel()
    assert layout.cancel_install_btn.is_visible
    assert (layout.cancel_install_btn.text, layout.cancel_install_btn.value) == ("cancel download", "")
    shown = [item for item in layout.main_items[1:] if item.is_visible]
    assert shown[0] is layout.cancel_install_btn, "first, ahead of select model"
    with mock.patch.object(self.ui.params, "put") as put:
      layout._cancel_install()
    put.assert_called_once_with("ModelManager_DownloadRef", "c" * 40)

  def test_the_card_says_what_drives_meanwhile(self):
    self.link(standin="Cinque Terre V3", standin_ref="c" * 40, fetch=fetching('downloading'))
    assert self.panel().current_model_info.driving_text.text == "active: cinque terre v3"
    self.link(fetch=fetching('downloading'))
    from openpilot.selfdrive.ui.sunnypilot.home_model import carrying_short_name
    assert self.panel().current_model_info.driving_text.text == f"active: {carrying_short_name().lower()}", "no stand-in: the small model"
    self.link(ready=True)
    assert self.panel().current_model_info.driving_text.text == "", "nothing on its way"

  def test_every_step_draws(self):
    # the card's own layout, bar and no bar, at the comma 4's size
    for fields in ({'fetch': fetching('downloading', got=1 << 20)}, {'fetch': fetching('offline')},
                   {'progress': {'stage': 'build', 'frac': 0.5, 'msg': '', 'code': 'build'}}, {'downloaded': True}, {}):
      with self.subTest(fields=fields):
        self.link(**fields)
        self.panel()
