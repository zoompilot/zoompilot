"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

import pytest

from openpilot.sunnypilot.models import carry_over
from openpilot.sunnypilot.models.carry_over import CARRY_OVER_KEY, carry_over_picks, clear_pick, replace_pick
from openpilot.sunnypilot.models.helpers import ACTIVE_BUNDLE_KEYS, REQUIRED_JSON_VERSION
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams

PICK, PICK_REF = "FM", "b74f5189a74446015c0cf78a4a9f0134a347ae3b"


class FakeBundle:
  def __init__(self, index, internal_name, ref):
    self.index = index
    self.internalName = self.displayName = internal_name
    self.ref = ref


def _catalog():
  return [FakeBundle(0, "C210M", "aaaa"), FakeBundle(28, PICK, PICK_REF), FakeBundle(5, "NV", "bbbb")]


OLD = REQUIRED_JSON_VERSION - 1
QCOM, CHESTNUT = ACTIVE_BUNDLE_KEYS["qcom"], ACTIVE_BUNDLE_KEYS["chestnut"]


def stored(ref, name, version=OLD):
  return {"ref": ref, "internalName": name, "minimumSelectorVersion": version}


@pytest.fixture(autouse=True)
def fresh_process():
  carry_over._carry_over_queued.clear()


def cleared_by_validation(params, source="qcom"):
  """What validate_active_bundles does to a slot it rejects: clears it and hands back the pick."""
  key = ACTIVE_BUNDLE_KEYS[source]
  raw = params.get(key)
  params.remove(key)
  return {source: raw}


class TestCarryOverPicks:
  """A selector bump or a rebuilt catalog entry must not drop a device back to the built-in model."""

  def test_a_stale_pick_is_requeued_by_its_ref(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK)})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, cleared_by_validation(params))
    assert params.get("ModelManager_DownloadRef") == PICK_REF
    assert params.get(CARRY_OVER_KEY) == {"qcom": {"ref": PICK_REF, "internalName": PICK}}

  def test_a_rebuilt_model_is_found_by_its_short_name(self):
    params = FakeParams(**{QCOM: stored("old-ref", PICK)})
    carry_over_picks(params, {"qcom": [FakeBundle(28, PICK, "new"), FakeBundle(61, PICK, "newer")], "chestnut": []},
                     cleared_by_validation(params))
    assert params.get("ModelManager_DownloadRef") == "newer"

  def test_offline_keeps_the_pick_until_the_catalog_arrives(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK)})
    carry_over_picks(params, {"qcom": [], "chestnut": []}, cleared_by_validation(params))
    assert params.get("ModelManager_DownloadRef") is None
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, {})
    assert params.get("ModelManager_DownloadRef") == PICK_REF

  def test_the_pick_is_dropped_once_the_slot_is_filled(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK)})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, cleared_by_validation(params))
    params.put(QCOM, stored(PICK_REF, PICK, REQUIRED_JSON_VERSION))
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, {})
    assert params.get(CARRY_OVER_KEY) is None

  def test_a_model_the_new_catalog_lacks_falls_back_to_the_default(self):
    params = FakeParams(**{QCOM: stored("gone", "GONE")})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, cleared_by_validation(params))
    assert params.get("ModelManager_DownloadRef") is None
    assert params.get(CARRY_OVER_KEY) is None

  def test_a_failed_download_is_not_requeued_in_the_same_process(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK)})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, cleared_by_validation(params))
    params.remove("ModelManager_DownloadRef")
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, {})
    assert params.get("ModelManager_DownloadRef") is None
    assert params.get(CARRY_OVER_KEY) is not None  # retried after a restart

  def test_the_big_model_slot_is_carried_too(self):
    params = FakeParams(**{CHESTNUT: stored("big", "CTV3M")})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": [FakeBundle(3, "CTV3M", "big")]},
                     cleared_by_validation(params, "chestnut"))
    assert params.get("ModelManager_DownloadRef") == "big"

  def test_a_current_pick_whose_catalog_entry_changed_is_carried(self):
    # a big model picked from jetlink's list, then from sunnypilot's once a chestnut is fitted: the pick parses
    # but no longer matches its entry, so validation clears it at the selector version it already had
    params = FakeParams(**{CHESTNUT: stored("mdv3", "MDMV3", REQUIRED_JSON_VERSION)})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": [FakeBundle(16, "MDMV3", "mdv3")]},
                     cleared_by_validation(params, "chestnut"))
    assert params.get("ModelManager_DownloadRef") == "mdv3"

  def test_nothing_cleared_is_left_alone(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK, REQUIRED_JSON_VERSION)})
    carry_over_picks(params, {"qcom": _catalog(), "chestnut": []}, {})
    assert params.get("ModelManager_DownloadRef") is None
    assert params.get(CARRY_OVER_KEY) is None


class TestClearAndReplace:
  CATALOG = {"qcom": [FakeBundle(28, PICK, PICK_REF), FakeBundle(80, "SCM", "new")], "chestnut": []}

  def test_default_drops_the_pick_and_the_one_waiting(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK), CARRY_OVER_KEY: {"qcom": {"ref": "x"}, "chestnut": {"ref": "big"}}})
    clear_pick(params, "qcom")
    assert params.get(QCOM) is None
    assert params.get(CARRY_OVER_KEY) == {"chestnut": {"ref": "big"}}
    clear_pick(params, "chestnut")
    assert params.get(CARRY_OVER_KEY) is None

  def test_the_old_pick_stays_until_the_new_one_is_in(self):
    old = stored(PICK_REF, PICK, REQUIRED_JSON_VERSION)
    params = FakeParams(**{QCOM: old})
    replace_pick(params, "qcom", "new")
    carry_over_picks(params, self.CATALOG, {})
    assert params.get("ModelManager_DownloadRef") == "new"
    assert params.get(QCOM) == old and CARRY_OVER_KEY in params.values  # tried again after a restart
    params.put(QCOM, stored("new", "SCM", REQUIRED_JSON_VERSION))
    carry_over_picks(params, self.CATALOG, {})
    assert params.get(CARRY_OVER_KEY) is None

  def test_a_model_picked_meanwhile_wins(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK, REQUIRED_JSON_VERSION)})
    replace_pick(params, "qcom", "new")
    params.put(QCOM, stored("bbbb", "NV", REQUIRED_JSON_VERSION))
    carry_over_picks(params, self.CATALOG, {})
    assert params.get("ModelManager_DownloadRef") is None
    assert params.get(CARRY_OVER_KEY) is None

  def test_an_old_pick_the_catalog_rebuilt_is_still_replaced(self):
    params = FakeParams(**{QCOM: stored(PICK_REF, PICK)})
    replace_pick(params, "qcom", "new")
    carry_over_picks(params, self.CATALOG, cleared_by_validation(params))
    assert params.get("ModelManager_DownloadRef") == "new"

  def test_nothing_waits_when_it_is_already_the_pick(self):
    params = FakeParams(**{QCOM: stored("new", "SCM")})
    replace_pick(params, "qcom", "new")
    assert params.get(CARRY_OVER_KEY) is None
