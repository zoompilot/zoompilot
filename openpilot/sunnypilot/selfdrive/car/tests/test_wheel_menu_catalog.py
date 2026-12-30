"""The wheel menu's favorites: only settings sunnylink lets you change while driving, and sunnylink's pickers offer
exactly them."""
import json

from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import (NONE_ID, BOOKMARK_ID, FAVORITE_PARAMS, IDS, changeable_in_motion,
                                                                    load_catalog, picker_label, picker_order, settings_meta, step_value,
                                                                    value_text)


def test_every_favorite_is_changeable_in_motion_by_sunnylinks_own_rules():
  meta = settings_meta()
  for i, key in IDS.items():
    if i == BOOKMARK_ID:
      continue
    assert key in meta, f"{key} is no longer a sunnylink setting"
    assert changeable_in_motion(meta[key]), f"{key} can't be changed while driving: it can't be a favorite"


def test_offroad_or_not_engaged_or_onroad_cycle_settings_are_refused():
  assert not changeable_in_motion({"widget": "toggle", "enablement": [{"type": "offroad_only"}]})
  assert not changeable_in_motion({"widget": "toggle", "enablement": [{"type": "any", "rules": [{"type": "not_engaged"}]}]})
  assert not changeable_in_motion({"widget": "toggle", "needs_onroad_cycle": True})


def test_the_catalog_has_them_all_and_the_menu_itself_isnt_one():
  catalog = load_catalog()
  assert set(catalog) == set(IDS)
  assert "WheelMenu" not in {e.key for e in catalog.values()}
  assert all(not k.startswith("WheelMenuFavorite") for k in IDS.values())


def test_sunnylinks_favorite_pickers_offer_exactly_the_catalog():
  meta = settings_meta()
  catalog = load_catalog()
  for param in FAVORITE_PARAMS:
    values = [o["value"] for o in meta[param]["options"]]
    assert values[0] == NONE_ID and set(values) == set(catalog) | {NONE_ID}, param  # None first, then the catalog
    labels = {o["value"]: o["label"] for o in meta[param]["options"]}
    assert labels[NONE_ID] == "None" and all(labels[i] == picker_label(e) for i, e in catalog.items())
    assert values[1:] == [e.id for e in sorted(catalog.values(), key=picker_order)], param  # by group, then name
  assert NONE_ID not in IDS  # never a setting's id


def test_values_read_and_step():
  c = load_catalog()
  limit, curve, offset = c[13], c[9], c[32]
  assert value_text(limit, -3) == "-3 mph" and value_text(offset, 0.05) == "0.05 m"
  assert value_text(curve, 1) == "Normal" and value_text(c[2], True) == "on"
  assert step_value(limit, 30, 1) == 30 and step_value(limit, -30, -1) == -30
  assert step_value(curve, 0, -1) == 0


def test_a_missing_settings_file_leaves_only_the_bookmark(tmp_path):
  assert set(load_catalog(str(tmp_path / "none.json"))) == {BOOKMARK_ID}
  bad = tmp_path / "bad.json"
  bad.write_text("{")
  assert set(load_catalog(str(bad))) == {BOOKMARK_ID}
  json.dumps({})


def test_retired_favorites_are_off_the_pickers_and_never_reused():
  from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import RETIRED
  meta = settings_meta()
  assert not set(RETIRED) & set(IDS) and NONE_ID not in RETIRED and BOOKMARK_ID not in RETIRED
  for param in FAVORITE_PARAMS:
    assert not {o["value"] for o in meta[param]["options"]} & set(RETIRED), param
  assert len(IDS) == 57 - len(RETIRED) - 3  # less 6-8, kept for Stop Sign Assist
  assert 5 in RETIRED and 42 in IDS  # personality off (the distance button's job), turn signals kept


def test_every_favorite_is_in_a_group_and_the_pickers_read_by_group():
  from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import GROUP_ORDER, GROUPS
  catalog = load_catalog()
  for e in catalog.values():
    if e.id != BOOKMARK_ID:
      assert GROUPS.get(e.key) in GROUP_ORDER, e.key
  labels = [picker_label(e) for e in sorted(catalog.values(), key=picker_order)]
  assert labels[0] == "Drop a bookmark"
  groups = [lbl.split(" \u00b7 ")[0] for lbl in labels[1:]]
  assert groups == sorted(groups, key=GROUP_ORDER.index)  # each group together, in order
  assert "Speed limit \u00b7 Mode" in labels  # not "Speed limit · Speed limit"
  assert catalog[42].label == "Turn signals"  # the menu row keeps the short name
