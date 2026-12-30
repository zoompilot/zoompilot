"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Regression coverage for MICI parameter-to-display contracts.

import os

import pytest
from unittest import mock

from opendbc.car.mazda.values import MazdaFlags

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests.helpers import jetlink_status, render, touch, wait_until


def wait_for_param(params, key, timeout=2.0):
  """Widgets write with a non-blocking put(), which lands on a background thread."""
  import time
  deadline = time.monotonic() + timeout
  last = params.get(key)
  while time.monotonic() < deadline:
    time.sleep(0.005)
    val = params.get(key)
    if val != last:
      return val
    last = val
  return last


class TestFloatParamScaling:
  """Float params store the physical value; the picker works in an x100 integer domain.

  Getting this wrong is a 100x error in a steering gain, and nothing about the UI looks broken:
  the label just reads 0.02 instead of 2.5. Mirrors OptionControlSP.use_float_scaling on TICI.
  """

  @pytest.mark.parametrize(("param", "stored", "expected_ui"), [
    ("TorqueParamsOverrideLatAccelFactor", 2.5, 250),   # params_keys.h default
    ("TorqueParamsOverrideLatAccelFactor", 1.0, 100),
    ("TorqueParamsOverrideFriction", 0.1, 10),          # params_keys.h default
  ])
  def test_reads_scaled_up(self, params, param, stored, expected_ui):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamOption

    params.put(param, stored, block=True)
    opt = BigParamOption("t", param, min_value=1, max_value=500, float_param=True,
                         label_callback=lambda x: f"{x / 100}")
    assert opt._read_value() == expected_ui
    assert opt.value == str(stored)  # label divides back down

  def test_writes_scaled_down(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.number_picker import NumberPickerScreen

    param = "TorqueParamsOverrideLatAccelFactor"
    params.put(param, 1.0, block=True)
    picker = NumberPickerScreen(title="t", param=param, min_value=1, max_value=500, float_param=True)
    idx = next(i for i, item in enumerate(picker._picker_items) if item.raw_value == 250)
    picker._center_index = lambda: idx
    picker._commit_value()
    assert wait_for_param(params, param) == pytest.approx(2.5), "picker must divide by 100 on write"

  def test_round_trip_is_lossless(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.number_picker import NumberPickerScreen

    param = "TorqueParamsOverrideFriction"
    for physical in (0.05, 0.1, 0.5, 1.0):
      params.put(param, 0.99, block=True)  # something else, so the write below is observable
      picker = NumberPickerScreen(title="t", param=param, min_value=1, max_value=100, float_param=True)
      target = int(physical * 100)
      idx = next(i for i, item in enumerate(picker._picker_items) if item.raw_value == target)
      picker._center_index = lambda i=idx: i
      picker._commit_value()
      assert wait_for_param(params, param) == pytest.approx(physical), f"{physical} did not survive"

      # and the value we just wrote reads back as the same picker position
      assert NumberPickerScreen(title="t", param=param, min_value=1, max_value=100,
                                float_param=True)._read_value() == target

  def test_int_params_are_not_scaled(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamOption

    params.put("BlinkerMinLateralControlSpeed", 25, block=True)
    opt = BigParamOption("t", "BlinkerMinLateralControlSpeed", min_value=0, max_value=255)
    assert opt._read_value() == 25


class TestMultiParamValueMapping:
  """BigMultiParamToggleSP stores the option index by default, or a mapped value with `values=`."""

  def test_alc_modes_map_to_stored_value_not_index(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import ALC_LABELS
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP

    w = BigMultiParamToggleSP("t", "AutoLaneChangeTimer", list(ALC_LABELS.values()), values=list(ALC_LABELS))
    for mode, label in ALC_LABELS.items():
      params.put("AutoLaneChangeTimer", mode, block=True)
      w.refresh()
      assert w.value == label, f"mode {mode} showed {w.value}"

  def test_unset_resolves_to_declared_default(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import ALC_LABELS
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
    from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode

    # The declared default is nudge (0), while off is stored as -1.
    params.remove("AutoLaneChangeTimer")
    w = BigMultiParamToggleSP("t", "AutoLaneChangeTimer", list(ALC_LABELS.values()), values=list(ALC_LABELS))
    assert w.value == ALC_LABELS[AutoLaneChangeMode.NUDGE]

  def test_tap_writes_mapped_value_and_wraps(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import ALC_LABELS
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
    from openpilot.system.ui.lib.application import MousePos
    from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode

    modes = list(ALC_LABELS)
    params.put("AutoLaneChangeTimer", modes[-1], block=True)
    w = BigMultiParamToggleSP("t", "AutoLaneChangeTimer", list(ALC_LABELS.values()), values=modes)
    w.refresh()
    w._handle_mouse_release(MousePos(0, 0))
    # wraps to the first option, and stores -1 (the mode) rather than 0 (the index)
    assert w.value == ALC_LABELS[AutoLaneChangeMode.OFF]
    assert params.get("AutoLaneChangeTimer") == AutoLaneChangeMode.OFF

  def test_speed_limit_source_tap_stores_every_option(self, params):
    # the options are Policy members; Params raised on them, and the UI went down with it
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import SL_SOURCE_LABELS
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
    from openpilot.system.ui.lib.application import MousePos

    sources = list(SL_SOURCE_LABELS)
    params.put("SpeedLimitPolicy", int(sources[0]), block=True)
    w = BigMultiParamToggleSP("t", "SpeedLimitPolicy", list(SL_SOURCE_LABELS.values()), values=sources)
    w.refresh()
    for source in sources[1:] + sources[:1]:
      w._handle_mouse_release(MousePos(0, 0))
      assert params.get("SpeedLimitPolicy") == source
      assert w.value == SL_SOURCE_LABELS[source]

  def test_blocked_option_is_skipped(self, params):
    """Speed limit assist needs ICBM: while engaged with ICBM off a tap steps over it."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import SL_MODE_ASSIST, SL_MODE_LABELS
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
    from openpilot.system.ui.lib.application import MousePos

    params.put("SpeedLimitMode", SL_MODE_ASSIST - 1, block=True)
    w = BigMultiParamToggleSP("t", "SpeedLimitMode", SL_MODE_LABELS)
    blocked = {SL_MODE_ASSIST}
    w.set_blocked_options(lambda: blocked)
    w.refresh()
    w._handle_mouse_release(MousePos(0, 0))
    assert params.get("SpeedLimitMode") == 0  # warning -> off, past assist
    blocked = set()
    params.put("SpeedLimitMode", SL_MODE_ASSIST - 1, block=True)
    w.refresh()
    w._handle_mouse_release(MousePos(0, 0))
    assert wait_for_param(params, "SpeedLimitMode") == SL_MODE_ASSIST

  @pytest.mark.parametrize("key", ["TorqueControlTune", "TorqueControlTuneBig"])
  def test_torque_tune_unset_shows_declared_default(self, params, key):
    """controlsd_ext resolves an unset param through the params_keys.h default with
    return_default, so each size's selector must agree. If these drift, the UI claims a tune
    the car isn't running."""
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
    from openpilot.sunnypilot.selfdrive.controls.lib.torque_tune import versions_by_label

    versions = versions_by_label()
    assert list(versions.values()) == sorted(versions.values()), "must be oldest-first"

    params.remove(key)
    w = BigMultiParamToggleSP("t", key, list(versions), values=list(versions.values()))
    assert versions[w.value] == pytest.approx(float(params.get(key, return_default=True)))

    for label, version in versions.items():
      params.put(key, version, block=True)
      w.refresh()
      assert w.value == label


class TestDependentSettings:
  """A setting whose parent makes it inert locks, still showing the user's value on a grey pill."""

  def test_locks_while_dependency_unmet_and_keeps_param(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamControlSP

    applies = True
    params.put_bool("AutoLaneChangeBsmDelay", True, block=True)
    w = BigParamControlSP("t", "AutoLaneChangeBsmDelay", depends_on=lambda: applies)

    w.refresh()
    assert w._checked and w.enabled and not w.superseded

    applies = False
    w.refresh()
    assert w._checked, "the stored value stays on screen"
    assert w.superseded, "an inert on pill draws grey"
    assert not w.enabled, "must not accept input while inert"
    assert params.get_bool("AutoLaneChangeBsmDelay"), "user's choice must survive"

    applies = True
    w.refresh()
    assert w._checked and w.enabled and not w.superseded

  def test_no_dependency_behaves_like_upstream(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamControlSP

    params.put_bool("AutoLaneChangeBsmDelay", True, block=True)
    w = BigParamControlSP("t", "AutoLaneChangeBsmDelay")
    w.refresh()
    assert w._checked and w.enabled and not w.superseded


class TestSubPanelSelfRefresh:
  """gui_app renders only the top 2 nav-stack widgets, so a layout cannot drive a sub-panel
  nested under another sub-panel. Panels refresh themselves instead."""

  def test_rendering_the_panel_refreshes_its_items(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamControlSP, SubPanelSP

    params.put_bool("AutoLaneChangeBsmDelay", False, block=True)
    toggle = BigParamControlSP("t", "AutoLaneChangeBsmDelay")
    panel = SubPanelSP([toggle])
    assert not toggle._checked

    # an external writer (sunnylink, another panel) changes the param
    params.put_bool("AutoLaneChangeBsmDelay", True, block=True)
    render(panel)
    assert toggle._checked, "panel must pick up param changes without a parent driving it"

  def test_nested_panel_still_gates_itself(self, params):
    """The depth-3 case: self-tune sub-panel under the torque sub-panel."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    params.put_bool("LiveTorqueParamsToggle", False, block=True)
    params.put_bool("LiveTorqueParamsRelaxedToggle", True, block=True)
    layout = SteeringLayoutMici()

    render(layout._tq_self_tune_view)
    assert layout._tq_relaxed._checked and layout._tq_relaxed.superseded, "inert child shows its value, greyed"
    assert not layout._tq_relaxed.enabled
    assert params.get_bool("LiveTorqueParamsRelaxedToggle"), "and must keep its value"

    params.put_bool("LiveTorqueParamsToggle", True, block=True)
    render(layout._tq_self_tune_view)
    assert layout._tq_relaxed.enabled and not layout._tq_relaxed.superseded, "applies again when self-tune returns"


class TestSteeringLayoutBadges:
  def test_bsm_badge_hidden_when_auto_lane_change_cannot_feed_it(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode

    monkeypatch.setattr(SteeringLayoutMici, "_car_has_bsm", staticmethod(lambda: True))
    layout = SteeringLayoutMici()
    params.put_bool("AutoLaneChangeBsmDelay", True, block=True)

    for mode, expected in [(AutoLaneChangeMode.NUDGELESS, True), (AutoLaneChangeMode.NUDGE, False),
                           (AutoLaneChangeMode.OFF, False), (AutoLaneChangeMode.THREE_SECONDS, True)]:
      params.put("AutoLaneChangeTimer", mode, block=True)
      layout._update_state()
      shown = "bsm" in (layout._lane_change_btn._badge_labels or [])
      assert shown is expected, f"mode {mode}: badge shown={shown}"
      assert params.get_bool("AutoLaneChangeBsmDelay"), "badge suppression must not clear the param"

    # a car without BSM never shows it, even in an auto mode
    monkeypatch.setattr(SteeringLayoutMici, "_car_has_bsm", staticmethod(lambda: False))
    layout._update_state()
    assert "bsm" not in (layout._lane_change_btn._badge_labels or [])


  def test_nudge_under_badges_and_gating(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode
    monkeypatch.setattr(ui_state, "is_metric", False)

    layout = SteeringLayoutMici()
    params.put("AutoLaneChangeTimer", AutoLaneChangeMode.ONE_SECOND, block=True)
    params.put("AutoLaneChangeNudgeUnderSpeed", 45, block=True)
    params.put_bool("AutoLaneChangeNudgeUnder", True, block=True)
    btn = layout._lc_nudgeless_btn

    # only the lane change panel updates while it is open: the steering layout underneath does not
    render(layout._lc_view)
    assert btn.enabled and btn._badge_labels[:2] == ["1 s", "nudge <45"]
    layout._update_state()
    assert layout._lane_change_btn._badge_labels[:2] == ["1 s", "nudge <45"]

    # tapping nudge greys the nudgeless entry in the same panel, with no parent update
    layout._lc_mode._store(1)
    render(layout._lc_view)
    assert not btn.enabled and btn._disabled
    assert params.get_bool("AutoLaneChangeNudgeUnder"), "the stored choice survives"

    layout._lc_mode._store(2)
    render(layout._lc_view)
    assert btn.enabled and params.get("AutoLaneChangeTimer") == AutoLaneChangeMode.ONE_SECOND


class TestAlcModeToggle:
  def test_every_delay_reads_nudgeless(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import AlcModeToggle
    for raw, label in [(-1, "off"), (0, "nudge"), (1, "nudgeless"), (3, "nudgeless"), (5, "nudgeless")]:
      params.put("AutoLaneChangeTimer", raw, block=True)
      assert AlcModeToggle("t").value == label

  def test_nudgeless_restores_the_delay(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import AlcModeToggle
    params.put("AutoLaneChangeTimer", 4, block=True)
    w = AlcModeToggle("t")
    w._store(1)
    assert params.get("AutoLaneChangeTimer") == 0
    w._store(2)
    assert params.get("AutoLaneChangeTimer") == 4, "back to nudgeless keeps the 2 s delay"
    w._store(0)
    assert params.get("AutoLaneChangeTimer") == -1


class TestBlinkerPauseMici:
  def test_blinker_pauses_steering_is_off_in_its_picker(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state
    monkeypatch.setattr(ui_state, "is_metric", False)
    params.put_bool("BlinkerPauseLateralControl", False, block=True)
    params.put("BlinkerMinLateralControlSpeed", 20, block=True)
    layout = SteeringLayoutMici()
    speed, delay = layout._blinker_speed, layout._blinker_delay
    assert speed.value == "off" and not delay.enabled
    params.put_bool("BlinkerPauseLateralControl", True, block=True)
    speed.refresh()
    assert speed.value == "under 20 mph" and delay.enabled
    assert [item.display_label for item in speed.create_picker_screen()._picker_items[:3]] == ["off", "5", "10"]


class TestRoadEdgeLaneChange:
  """RoadEdgeLaneChangeEnabled is ungated (matches TICI lane_change_settings) and works even
  with auto lane change off, so it must keep the lane-change entry button alive on its own."""

  def test_tap_cycles_modes(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.sunnypilot.selfdrive.controls.lib.relc import RoadEdgeMode
    from openpilot.system.ui.lib.application import MousePos

    params.put("RoadEdgeLaneChangeEnabled", RoadEdgeMode.OFF, block=True)
    layout = SteeringLayoutMici()
    render(layout._lc_view)  # sub-panel self-refresh must not fight the tap
    assert layout._lc_road_edge.enabled, "toggle is ungated — no BSM/timer/offroad dependency"

    for mode in (RoadEdgeMode.AUDIBLE, RoadEdgeMode.SILENT, RoadEdgeMode.OFF):
      layout._lc_road_edge._handle_mouse_release(MousePos(0, 0))
      assert params.get("RoadEdgeLaneChangeEnabled") == mode
      render(layout._lc_view)
      assert params.get("RoadEdgeLaneChangeEnabled") == mode, "self-refresh must not flip the tap back"

  def test_legacy_bool_reads_as_audible(self, params):
    """The param was a bool: a stored "1" must still mean blocking, with the chime."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import ROAD_EDGE_LABELS, SteeringLayoutMici
    from openpilot.sunnypilot.selfdrive.controls.lib.relc import RoadEdgeMode, read_road_edge_mode

    params.put_bool("RoadEdgeLaneChangeEnabled", True, block=True)
    assert read_road_edge_mode(params) == RoadEdgeMode.AUDIBLE
    layout = SteeringLayoutMici()
    assert layout._lc_road_edge.value == ROAD_EDGE_LABELS[RoadEdgeMode.AUDIBLE]

  def test_out_of_range_clamps(self, params):
    from openpilot.sunnypilot.selfdrive.controls.lib.relc import RoadEdgeMode, read_road_edge_mode

    params.put("RoadEdgeLaneChangeEnabled", 7, block=True)
    assert read_road_edge_mode(params) == RoadEdgeMode.SILENT
    params.put("RoadEdgeLaneChangeEnabled", -1, block=True)
    assert read_road_edge_mode(params) == RoadEdgeMode.OFF

  @pytest.mark.parametrize("mode", [1, 2])
  def test_button_badge_when_only_road_edge_on(self, params, mode):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeMode
    from openpilot.sunnypilot.selfdrive.controls.lib.relc import RoadEdgeMode

    params.put("AutoLaneChangeTimer", AutoLaneChangeMode.OFF, block=True)
    params.put_bool("AutoLaneChangeBsmDelay", False, block=True)
    params.put("RoadEdgeLaneChangeEnabled", mode, block=True)
    layout = SteeringLayoutMici()
    layout._update_state()
    assert "road-edge" in (layout._lane_change_btn._badge_labels or [])
    assert not layout._lane_change_btn._disabled

    params.put("RoadEdgeLaneChangeEnabled", RoadEdgeMode.OFF, block=True)
    layout._update_state()
    assert layout._lane_change_btn._disabled, "everything off must still read disabled"


class TestDisplayScreenSaver:
  def test_timeout_gated_on_toggle_but_keeps_value(self, params):
    """Gated the way the file gates its brightness timer: set_enabled from _update_state.
    The stored timeout must survive the toggle being off."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.display import DisplayLayoutMici

    params.put_bool("ScreenSaverEnabled", False, block=True)
    params.put("ScreenSaverTimeout", 300, block=True)
    layout = DisplayLayoutMici()
    layout._update_state()
    assert not layout._screensaver_timeout.enabled, "timeout must reject input while saver is off"
    assert params.get("ScreenSaverTimeout") == 300, "gating must not touch the stored value"

    params.put_bool("ScreenSaverEnabled", True, block=True)
    layout._update_state()
    assert layout._screensaver_timeout.enabled
    assert layout._screensaver_timeout.value == "5 minutes", "300 s must read as minutes"

  def test_toggle_writes_param(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.display import DisplayLayoutMici
    from openpilot.system.ui.lib.application import MousePos

    params.put_bool("ScreenSaverEnabled", True, block=True)
    layout = DisplayLayoutMici()
    layout._update_state()
    layout._screensaver._handle_mouse_release(MousePos(0, 0))
    assert not params.get_bool("ScreenSaverEnabled")
    layout._update_state()
    assert not layout._screensaver_timeout.enabled, "gate must follow the tap"


class TestJerkAwareToggle:
  """LateralJerkTorqueController and NNLC are mutually exclusive (ui_state and the car interface
  both force-disable the pair); the layout must gate the toggles the same way or a tap on one
  while the other is on re-creates the conflict and gets both silently wiped at the next init."""

  def test_jerk_aware_locked_while_nnlc_on(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    params.put_bool("NeuralNetworkLateralControl", True, block=True)
    layout = SteeringLayoutMici()
    render(layout._tq_view)
    assert not layout._jerk_aware_toggle.enabled

    params.put_bool("NeuralNetworkLateralControl", False, block=True)
    render(layout._tq_view)
    assert layout._jerk_aware_toggle.enabled

  def test_jerk_aware_locked_while_every_model_size_runs_v2(self, params):
    """v2 forces the jerk-aware controller off; one size on another tune keeps it meaningful."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    params.put_bool("EnforceTorqueControl", True, block=True)
    params.put("TorqueControlTune", 2.0, block=True)
    params.put("TorqueControlTuneBig", 2.0, block=True)
    layout = SteeringLayoutMici()
    render(layout._tq_view)
    assert not layout._jerk_aware_toggle.enabled

    params.put("TorqueControlTuneBig", 1.0, block=True)
    render(layout._tq_view)
    assert layout._jerk_aware_toggle.enabled

  def test_nnlc_locked_while_jerk_aware_on(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.sunnypilot.selfdrive.car.tests.fakes import mazda_cp

    old_cp = ui_state.CP
    ui_state.CP = mazda_cp()
    try:
      params.put_bool("LateralJerkTorqueController", True, block=True)
      layout = SteeringLayoutMici()
      layout._update_state()
      assert not layout._nnlc_toggle.enabled

      params.put_bool("LateralJerkTorqueController", False, block=True)
      layout._update_state()
      assert layout._nnlc_toggle.enabled
    finally:
      ui_state.CP = old_cp

  def test_torque_button_reflects_jerk_aware_without_enforce(self, params):
    """Jerk-aware works without EnforceTorqueControl, so the entry button must not read
    'disabled' while it is the only thing on."""
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    layout = SteeringLayoutMici()
    params.put_bool("EnforceTorqueControl", False, block=True)
    params.put_bool("LateralJerkTorqueController", True, block=True)
    layout._update_state()
    assert "jerk-aware" in (layout._torque_settings_btn._badge_labels or [])
    assert not layout._torque_settings_btn._disabled

    params.put_bool("LateralJerkTorqueController", False, block=True)
    layout._update_state()
    assert layout._torque_settings_btn._disabled


class TestMadsLimitedCallSignature:
  """get_mads_limited_brands grew a params argument upstream (Tesla MADS screen activation).
  The call only executes with a fingerprinted car AND CarParamsSP present, which no other
  test provides, so a stale call site renders fine in tests and TypeErrors on the device."""

  def test_update_state_with_fingerprinted_car(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.sunnypilot.selfdrive.car.tests.fakes import mazda_cp

    CP = mazda_cp()
    CP.flags = int(MazdaFlags.HAS_BSM)

    class _CPSP:
      flags = 0

    old_cp, old_cp_sp = ui_state.CP, ui_state.CP_SP
    ui_state.CP, ui_state.CP_SP = CP, _CPSP()
    try:
      layout = SteeringLayoutMici()
      layout._update_state()  # raises TypeError if the call site misses an argument
      assert layout._mads_limited is False
    finally:
      ui_state.CP, ui_state.CP_SP = old_cp, old_cp_sp


    # State-only tests do not cover widget overrides that depend on upstream drawing internals.

LAYOUT_TARGETS = [
  ("cruise", "CruiseLayoutMici"),
  ("developer", "DeveloperLayoutMiciSP"),
  ("display", "DisplayLayoutMici"),
  ("models", "ModelsLayoutMici"),
  ("settings", "SettingsLayoutSP"),
  ("software", "SoftwareLayoutSP"),
  ("steering", "SteeringLayoutMici"),
  ("sunnylink", "SunnylinkLayoutMici"),
  ("trips", "TripsLayoutMici"),
  ("vehicle", "VehicleLayoutMici"),
  ("visuals", "VisualsLayoutMici"),
]

# sunnypilot's own pages, whose rows carry no descriptions: drawn only
SP_LAYOUT_TARGETS = [
  ("bluetooth", "BluetoothLayoutMici"),
  ("bluetooth", "ConnectedPhonesMici"),
]


class TestCruiseBadges:
  """The speed limit button's icbm badge follows the stored mode. Which setups move speed limits
  through ICBM is icbm_moves_speed_limits, tested on its own; this checks the layout wiring."""

  @pytest.mark.parametrize(("mode", "shown"), [(3, True), (2, False)])
  def test_speed_limit_badge_follows_mode(self, params, mode, shown):
    from opendbc.car.structs import car
    from openpilot.cereal import custom
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    params.put("CarParamsPersistent", car.CarParams.new_message(
      brand="mazda", pcmCruise=True, alphaLongitudinalAvailable=True, openpilotLongitudinalControl=True).to_bytes(), block=True)
    params.put("CarParamsSPPersistent", custom.CarParamsSP.new_message(
      intelligentCruiseButtonManagementAvailable=True).to_bytes(), block=True)
    params.put_bool("AlphaLongitudinalEnabled", True, block=True)
    params.put("SpeedLimitMode", mode, block=True)
    saved = ui_state.CP, ui_state.CP_SP, ui_state.has_longitudinal_control, ui_state.has_icbm
    try:
      ui_state.update_params()
      layout = CruiseLayoutMici()
      render(layout)
      assert ("icbm" in (layout._speed_limit_btn._badge_labels or [])) == shown
    finally:
      ui_state.CP, ui_state.CP_SP, ui_state.has_longitudinal_control, ui_state.has_icbm = saved
      for key in ("CarParamsPersistent", "CarParamsSPPersistent", "AlphaLongitudinalEnabled", "SpeedLimitMode"):
        params.remove(key)


class TestSubtitleAreaRenders:
  """BigButtonSP's three subtitle modes are drawn, not stored, so each needs a real frame."""

  def _button(self, **kwargs):
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigButtonSP
    return BigButtonSP("Lane change", **kwargs)

  def test_badges_render(self, params):
    btn = self._button()
    btn.set_badges([("road-edge", "on"), ("bsm-delay", "on")])
    assert btn._badge_labels == ["road-edge", "bsm-delay"]
    render(btn)

  def test_wrapped_badges_render(self, params):
    # more pills than fit on one row exercises the multi-row layout in _draw_badges
    btn = self._button()
    btn.set_badges([(f"badge-{i}", "on") for i in range(8)])
    render(btn)

  def test_overflow_collapses_to_plus_n(self, params):
    # rows past the subtitle area used to stack up over the title; the excess becomes a "+N" pill
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BADGE_GAP, badge_rows, fit_badge_rows
    labels = [f"badge-{i}" for i in range(8)]
    assert len(badge_rows(labels, 322)) > 2
    rows = fit_badge_rows(labels, 322, 2)
    shown = [label for row in rows for label, _, _ in row]
    assert len(rows) == 2
    assert shown[-1] == f"+{len(labels) - len(shown) + 1}"
    assert shown[:-1] == labels[:len(shown) - 1], "keeps the leading labels, in order"
    assert all(sum(w for _, w, _ in row) + BADGE_GAP * (len(row) - 1) <= 322 for row in rows)

  def test_lane_change_pills_fit_two_rows(self, params):
    # the tile's usual full set: every setting on, nothing hidden behind "+N"
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import fit_badge_rows
    labels = ["1 s", "nudge <60", "bsm", "road-edge", "medium"]
    rows = fit_badge_rows(labels, self._button()._subtitle_width_hint(), 2)
    assert [label for row in rows for label, _, _ in row] == labels

  def test_disabled_pill_renders(self, params):
    btn = self._button()
    btn.set_disabled()
    assert btn._disabled
    render(btn)

  def test_plain_value_subtitle_renders(self, params):
    # upstream's own path: no badges, so _draw_content must fall through to BigButton
    btn = self._button(value="on")
    assert btn._badge_labels is None
    render(btn)


class TestReleaseNotes:
  """The notes only exist as params updated writes, so the button has to read the right pair."""

  def _button(self, params, current=b"<h1>old</h1>", new=b"<h1>new</h1>", available=False):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.software import ReleaseNotesButton

    params.put("UpdaterCurrentDescription", "0.1 / develop / abc / 2026-01-01", block=True)
    params.put("UpdaterNewDescription", "0.2 / develop / def / 2026-01-02", block=True)
    params.put("UpdaterCurrentReleaseNotes", current, block=True)
    params.put("UpdaterNewReleaseNotes", new, block=True)
    params.put_bool("UpdateAvailable", available, block=True)
    return ReleaseNotesButton()

  def test_shows_installed_version(self, params):
    btn = self._button(params)
    render(btn)
    assert btn.get_value() == "0.1"
    btn._click_callback()
    assert "old" in [e.content for e in btn._page._content.elements]

  def test_shows_pending_version(self, params):
    btn = self._button(params, available=True)
    render(btn)
    assert btn.get_value() == "0.2"
    btn._click_callback()
    assert "new" in [e.content for e in btn._page._content.elements]

  def test_page_renders_without_notes(self, params):
    btn = self._button(params, current=b"")
    btn._click_callback()
    render(btn._page)

  def test_page_renders_changelog(self, params):
    # the real thing: the first CHANGELOG.md block, parsed the way updated does it
    from openpilot.common.basedir import BASEDIR
    from openpilot.system.updated.updated import parse_release_notes

    btn = self._button(params, current=parse_release_notes(BASEDIR))
    btn._click_callback()
    render(btn._page)
    assert len(btn._page._content.elements) > 1


class TestUpdateAlert:
  """The alert is the only place a staged update announces itself, so it owns the notes flow."""

  def _alerts(self, params, available=True):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.offroad_alerts import UPDATE_KEY, MiciOffroadAlertsSP

    params.put("UpdaterNewDescription", "2026.09.07-13 / develop / 259190d / Sep 07", block=True)
    params.put("UpdaterNewReleaseNotes", b"<h1>zoompilot v2026.09.07-13</h1>", block=True)
    params.put_bool(UPDATE_KEY, available, block=True)

    layout = MiciOffroadAlertsSP()
    pending = {alert.key: params.get(alert.key) for alert in layout.sorted_alerts}
    pending["UpdaterNewDescription"] = params.get("UpdaterNewDescription")
    layout._refresh(pending)
    return layout

  def test_alert_points_at_the_notes(self, params):
    item = self._alerts(params)._update_item
    assert item.alert_data.visible
    assert "zoompilot 2026.09.07-13, Sep 07" in item.alert_data.text
    assert "blog.comma.ai" not in item.alert_data.text
    # the item re-split the new text, so the card knows how tall it has to be
    assert item._body_text == "Tap to read what's new."

  def test_no_alert_without_an_update(self, params):
    item = self._alerts(params, available=False)._update_item
    assert not item.alert_data.visible
    assert item.alert_data.text == ""

  def test_click_opens_the_new_notes(self, params):
    layout = self._alerts(params)
    layout._update_item._click_callback()
    assert "zoompilot v2026.09.07-13" in [e.content for e in layout._notes_page._content.elements]

  def test_install_slider_follows_the_staged_update(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.software import ReleaseNotesPage

    page = ReleaseNotesPage()
    params.put_bool("UpdateAvailable", True, block=True)
    assert page._install.is_visible
    render(page)  # the slider only has a rect once the page lays it out under the notes
    assert page._install.rect.height > 0

    params.put_bool("UpdateAvailable", False, block=True)
    assert not page._install.is_visible
    render(page)


class TestLayoutsSurviveRender:
  """Post-sync guard. A layout that imports and updates cleanly can still crash on draw."""

  @pytest.mark.parametrize(("module", "cls"), LAYOUT_TARGETS + SP_LAYOUT_TARGETS)
  def test_layout_renders(self, params, module, cls):
    import importlib

    mod = importlib.import_module(f"openpilot.selfdrive.ui.sunnypilot.mici.layouts.{module}")
    layout = getattr(mod, cls)()
    render(layout)
    render(layout)  # second frame: first one only populates the scroller's visible set

  @pytest.mark.parametrize(("module", "cls"), LAYOUT_TARGETS + SP_LAYOUT_TARGETS)
  def test_every_scroller_item_renders(self, params, module, cls):
    # The scroller culls anything off screen, so rendering the layout alone only proves the
    # top of the list draws. Draw every item so a break further down cannot hide behind a
    # scroll position no test ever reaches.
    import importlib

    mod = importlib.import_module(f"openpilot.selfdrive.ui.sunnypilot.mici.layouts.{module}")
    layout = getattr(mod, cls)()
    render(layout)
    items = layout._scroller.items
    assert items, f"{cls} rendered no items, so this guard would pass vacuously"
    for item in items:
      render(item)

  def test_home_layout_renders(self, params):
    # the boot screen, and the only SP layout that is not a scroller
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP

    render(MiciHomeLayoutSP())

  def test_home_shows_long_then_speed_assist_after_network(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP
    from openpilot.selfdrive.ui.sunnypilot.onroad.speed_assist_badge import STATUS_ICON_HEIGHT
    from openpilot.selfdrive.ui.ui_state import ui_state

    home = MiciHomeLayoutSP()
    assert home._status_bar_layout.widgets[2:4] == [home._long_icon, home._speed_assist_icon]
    # upstream's footer icons are 40 px of ink, and so are ours
    assert home._long_icon.rect.height == home._speed_assist_icon.rect.height == STATUS_ICON_HEIGHT
    for has_long, speed_assist, long_shown, assist_shown in ((True, True, True, True), (True, False, True, False),
                                                             (False, True, False, False)):
      monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
      monkeypatch.setattr(ui_state, "speed_assist", speed_assist)
      assert home._long_icon.is_visible == long_shown
      assert home._speed_assist_icon.is_visible == assist_shown
    render(home)

  @pytest.mark.parametrize("status, shown", [(None, False), ({"enabled": True, "connected": 0}, True), ({"enabled": True, "connected": 1}, True)])
  def test_home_bluetooth_icon(self, params, status, shown):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP

    if status is not None:
      params.put("SunnylinkLocalBluetoothStatus", status, block=True)
    try:
      home = MiciHomeLayoutSP()
      render(home)
      render(home)
      assert home._bluetooth_icon.is_visible == shown
    finally:
      params.remove("SunnylinkLocalBluetoothStatus")

  def test_bluetooth_follows_network_in_settings(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.settings import SettingsLayoutSP

    labels = [getattr(w, "text", "") for w in SettingsLayoutSP()._scroller.items]
    assert labels[labels.index("network") + 1] == "bluetooth"

  def test_home_long_press_switches_speed_assist(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "has_longitudinal_control", True)
    try:
      for start in (True, False):
        ui_state.set_speed_assist(start)
        MiciHomeLayoutSP()._long_press_callback()
        assert params.get_bool("ExperimentalModeSetSpeed") is (not start)
        assert ui_state.speed_assist is (not start)
    finally:
      params.remove("ExperimentalModeSetSpeed")

  def test_home_knows_the_port_jetlink_holds(self, params, monkeypatch):
    # a Jetson enumerates as nothing comma knows; with the link holding the port it is not unknown
    from types import SimpleNamespace
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "usb_connected", True)
    monkeypatch.setattr(ui_state, "usb_unknown", True)
    home = MiciHomeLayoutSP()
    for jetlink, shown in ((None, True), (SimpleNamespace(holds_port=False), True), (SimpleNamespace(holds_port=True), False)):
      monkeypatch.setattr(ui_state, "jetlink", jetlink)
      ui_state._enforce_usb_port()
      home._set_chestnut_visibility()
      assert home._usb_icon.is_visible == shown

  def test_home_model_toggle_reaches_both_homes(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot import home_model
    from openpilot.selfdrive.ui.sunnypilot.layouts.home import HomeLayoutSP
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.home import MiciHomeLayoutSP
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(home_model, "carrying_short_name", lambda: "MDMV3")
    for on, name in ((False, None), (True, "MDMV3")):
      params.put_bool("HomeShowActiveModel", on, block=True)
      ui_state.update_params()
      assert ui_state.home_model_name == name
      render(MiciHomeLayoutSP())
      render(HomeLayoutSP())

  def test_home_model_name_takes_the_footer_gap(self, params, monkeypatch):
    # right of the last visible icon, left of the alerts pill while it shows
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts import home as home_mod
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "home_model_name", "MDMV3")
    home = home_mod.MiciHomeLayoutSP()
    drawn = []
    monkeypatch.setattr(home_mod, "gui_label", lambda rect, text, *a, **k: drawn.append((rect, text)))

    render(home, 536, 240)
    rect, text = drawn[-1]
    assert text == "mdmv3"
    assert rect.x + rect.width == 536 - home_mod.HOME_PADDING

    home.set_callbacks(alert_count_callback=lambda: 2)
    render(home, 536, 240)
    rect, _ = drawn[-1]
    assert rect.x + rect.width <= home._alerts_pill.rect.x


class TestRowDescriptions:
  """A long press opens a row's description; a row without one only shakes."""

  # toggles, developer and software keep upstream's rows; trips rows are read-only stats
  @pytest.mark.parametrize(("module", "cls"), [t for t in LAYOUT_TARGETS if t[0] not in ("developer", "software", "toggles", "trips", "vehicle")])
  def test_every_setting_has_a_description(self, params, module, cls):
    import importlib
    from openpilot.selfdrive.ui.mici.layouts.settings.settings import SettingsBigButton
    from openpilot.selfdrive.ui.mici.widgets.button import BaseButton
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigButtonSP, SubPanelSP

    layout = getattr(importlib.import_module(f"openpilot.selfdrive.ui.sunnypilot.mici.layouts.{module}"), cls)()
    rows = list(layout._scroller.items)
    for view in vars(layout).values():
      if isinstance(view, SubPanelSP):
        rows += view._scroller.items
    # rows that open a panel have none, like upstream's
    settings = [r for r in rows if isinstance(r, BaseButton) and not isinstance(r, (BigButtonSP, SettingsBigButton))]
    assert settings, f"{cls} has no setting rows, so this guard would pass vacuously"
    missing = [getattr(r, "text", type(r).__name__) for r in settings if r._long_press_callback == r.trigger_shake]
    assert not missing, f"{cls} rows without a description: {missing}"


class TestAcceleratorProgressRenders:
  """the models panel's provisioning line; the layout sweep above runs with no progress set"""

  STAGES = ['download', 'connect', 'upload', 'build', 'failed']

  def _info(self, stage=None, frac=0.0, msg='', drops=0, mode='usb', **fields):
    from openpilot.selfdrive.ui.ui_state import ui_state
    saved = ui_state.jetlink
    progress = {'stage': stage, 'frac': frac, 'msg': msg, 'drops': drops} if stage else None
    ui_state.jetlink = jetlink_status(present=True, mode=mode, progress=progress, **fields)
    try:
      from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import _model_info
      return _model_info()
    finally:
      ui_state.jetlink = saved

  @pytest.mark.parametrize("stage", STAGES)
  def test_every_stage_gives_a_line(self, params, stage):
    active, header, info = self._info(stage, 0.42)
    assert active and header and info

  def _task(self, stage, frac=0.0, msg='', drops=0, mode='usb'):
    """The card's step, which replaces the provisioning line while jetlink works."""
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.selfdrive.ui.sunnypilot.accelerator_link import big_model_task
    saved = ui_state.jetlink
    ui_state.jetlink = jetlink_status(present=True, mode=mode, progress={'stage': stage, 'frac': frac, 'msg': msg, 'drops': drops})
    try:
      return big_model_task()
    finally:
      ui_state.jetlink = saved

  def test_a_percentage_is_shown_while_working(self, params):
    task = self._task('download', 0.42)
    assert task.frac == 0.42 and task.detail.startswith('42%')

  @pytest.mark.parametrize("stage, frac, msg, drops, mode, shown", [
    # a join has nothing to measure, and "getting ready" alone does not separate an
    # unplugged device from one six seconds from ready
    ('connect', 0.0, 'waiting for jetlink', 0, 'usb', ('connecting', 'waiting for jetlink')),
    ('download', 0.45, 'downloading', 0, 'usb', ('downloading', '45%')),
    # jetlink counts the drops; the card names the cable, and on iOS the phone app too
    ('connect', 0.0, 'reconnecting', 2, 'usb', ('reconnecting', 'check cable | 2 drops')),
    ('connect', 0.0, 'waiting for jetlink', 3, 'ios', ('reconnecting', 'check cable or app | 3 drops')),
  ])
  def test_the_card_names_the_step(self, params, stage, frac, msg, drops, mode, shown):
    task = self._task(stage, frac, msg, drops, mode)
    assert (task.title, task.detail) == shown

  def test_the_stand_in_is_named_while_the_pick_is_not_ready(self, params):
    assert self._info(enabled=True, model='ResAction Preview', standin='Cinque Terre V3')[1:] == \
      ('big model', 'cinque terre v3 for now')

  def test_failure_says_so_rather_than_showing_100_percent(self, params):
    _, _, info = self._info('failed', 1.0)
    assert '100%' not in info

  def test_ready_falls_back_to_the_normal_line(self, params):
    # 'ready' is the steady state: the panel must go back to naming the model,
    # not sit on a finished progress bar forever.
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts import models as models_layout
    ready = self._info('ready', 1.0)
    from openpilot.selfdrive.ui.ui_state import ui_state
    saved = ui_state.jetlink
    ui_state.jetlink = jetlink_status(present=True)
    try:
      assert ready == models_layout._model_info()
    finally:
      ui_state.jetlink = saved

  @pytest.mark.parametrize("stage", STAGES)
  def test_the_panel_draws_with_progress_set(self, params, stage):
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici

    saved = ui_state.jetlink
    ui_state.jetlink = jetlink_status(present=True, progress={'stage': stage, 'frac': 0.5, 'msg': ''})
    try:
      layout = ModelsLayoutMici()
      render(layout)
      render(layout)
      for item in layout._scroller.items:
        render(item)
      render(layout.current_model_info)
    finally:
      ui_state.jetlink = saved


class TestAcceleratorLinkToggle:
  """off, usb or ios in one param, and the control is hidden on a device it means nothing to"""

  PARAM = "JetlinkLink"

  @staticmethod
  def _accelerators(installed=False, **fields):
    """ui_state's jetlink snapshot for the block: None, no jetlink here, unless
    it is installed or a field says there is something to show."""
    from unittest import mock
    from openpilot.selfdrive.ui.ui_state import ui_state
    status = jetlink_status(**fields) if installed or any(fields.values()) else None
    return mock.patch.object(ui_state, "jetlink", status)

  @staticmethod
  def _toggle():
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
    return ModelsLayoutMici().link_toggle

  @staticmethod
  def _tap(widget):
    """A press and a release through Widget.render, as a finger makes them."""
    for pressed in (True, False):
      touch(lambda: render(widget), 10, 10, pressed=pressed, released=not pressed)

  def test_the_value_line_says_what_each_mode_is_for(self, params):
    params.remove(self.PARAM)
    toggle = self._toggle()
    assert toggle.get_value() == "off"
    for index, value in enumerate(("off", "usb", "iOS")):
      params.put(self.PARAM, index, block=True)
      toggle.refresh()
      assert toggle.get_value() == value

  def test_absent_reads_as_off(self, params):
    from openpilot.selfdrive.ui.sunnypilot.accelerator_link import link_mode

    params.remove(self.PARAM)
    assert link_mode() == "off"
    for index, mode in enumerate(("off", "usb", "ios")):
      params.put(self.PARAM, index, block=True)
      assert link_mode() == mode

  def test_tap_cycles_off_usb_ios(self, params):
    from openpilot.system.ui.lib.application import MousePos

    params.remove(self.PARAM)
    toggle = self._toggle()
    assert toggle.get_value() == "off"
    # the small model is the model manager's: the toggle never touches the runner cache
    with mock.patch.object(params, "remove", wraps=params.remove) as remove, \
         mock.patch('openpilot.selfdrive.ui.sunnypilot.mici.layouts.models.ui_state.is_offroad', return_value=True):
      for index in (1, 2, 0):
        toggle._handle_mouse_release(MousePos(0, 0))
        assert params.get(self.PARAM) == index
    assert "ModelRunnerTypeCache" not in {c.args[0] for c in remove.call_args_list}

  def test_refresh_follows_the_param(self, params):
    params.remove(self.PARAM)
    toggle = self._toggle()
    params.put(self.PARAM, 2, block=True)
    toggle.refresh()
    assert toggle.get_value() == "iOS"

  def test_link_toggle_cannot_change_after_ignition(self, params):
    params.put(self.PARAM, 2, block=True)
    toggle = self._toggle()
    with mock.patch('openpilot.selfdrive.ui.sunnypilot.mici.layouts.models.ui_state.is_offroad', return_value=False):
      # drawn disabled, as the model buttons beside it are onroad, so a
      # refused tap never animates with nothing changing
      assert not toggle.enabled
      self._tap(toggle)
      assert params.get(self.PARAM) == 2
      assert toggle.get_value() == "iOS", "the pills must not show a mode the param does not have"
    with mock.patch('openpilot.selfdrive.ui.sunnypilot.mici.layouts.models.ui_state.is_offroad', return_value=True):
      assert toggle.enabled
      self._tap(toggle)
      assert params.get(self.PARAM) == 0

  def test_layout_hides_the_toggle_until_it_means_something(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici

    params.remove(self.PARAM)
    with self._accelerators():
      layout = ModelsLayoutMici()
      assert not layout.link_toggle.is_visible
      assert layout.link_toggle in layout._scroller.items
    with self._accelerators(present=True):
      layout = ModelsLayoutMici()
      assert layout.link_toggle.is_visible
      render(layout)
      render(layout)
      render(layout.link_toggle)

  def test_refresh_spins_beside_the_toggle_until_both_catalogs_are_stamped(self, params):
    # sunnypilot's refresh, as upstream: the model manager restamps each catalog it
    # refetches, the big-model one extended for the accelerator or not
    import time
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
    from openpilot.selfdrive.ui.sunnypilot.model_info import MODEL_SYNC_KEYS

    params.put(self.PARAM, 1, block=True)
    for key in MODEL_SYNC_KEYS:
      params.put(key, 1, block=True)
    with self._accelerators(present=True), \
         mock.patch('openpilot.selfdrive.ui.sunnypilot.mici.layouts.models.ui_state.is_offroad', return_value=True):
      layout = ModelsLayoutMici()
      button = layout.refresh_btn

      def shown():
        render(layout.select_view)
        return button.get_value(), button.enabled

      assert layout.link_toggle.is_visible and button in layout.select_view._scroller.items
      assert shown() == ("", True)
      layout._refresh_models()
      deadline = time.monotonic() + 2.0
      while any(params.get(key) for key in MODEL_SYNC_KEYS):
        assert time.monotonic() < deadline, "the refresh never zeroed the sync keys"
        time.sleep(0.005)
      assert shown() == ("fetching...", False)
      params.put(MODEL_SYNC_KEYS[0], 2, block=True)
      assert shown() == ("fetching...", False)
      params.put(MODEL_SYNC_KEYS[1], 2, block=True)
      assert shown() == ("", True)


class TestDefaultBigModelMici:
  """The big-models button names whose default an empty slot runs. The rule is
  model_info.default_model_name (test_model_info.py); this is the button reading it."""

  def test_without_a_chestnut_the_accelerator_names_its_default(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state
    from openpilot.system.ui.lib.application import gui_app

    params.remove("ModelManager_ActiveBundleChestnut")
    pushed = []
    monkeypatch.setattr(gui_app, "push_widget", lambda w: pushed.append(w))
    monkeypatch.setattr(ui_state, "chestnut_present", False)
    with mock.patch.object(ui_state, "jetlink", jetlink_status(present=True, default_model="Cinque Terre V3 Model")):
      layout = ModelsLayoutMici()
      render(layout)
      layout._show_folders()
      buttons = pushed[-1]._scroller.items
      for button in buttons:
        render(button)
    assert buttons[1].get_value().removesuffix(" (active)") == "cinque terre v3 model (default)"


class TestAlphaLongSwitchMici:
  """The alpha switch is the saved preference, editable offroad or disengaged onroad."""

  @pytest.mark.parametrize("engaged", [True, False])
  def test_switch_locks_only_while_engaged(self, params, monkeypatch, engaged):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import UIState
    monkeypatch.setattr(UIState, "engaged", property(lambda _: engaged))
    toggles = AlphaLongitudinalTogglesMici()
    render(toggles._alpha_long_toggle)
    assert toggles._alpha_long_toggle.enabled == (not engaged)

  @pytest.mark.parametrize("started", [True, False])
  def test_switch_cycles_onroad_only(self, params, monkeypatch, started):
    # set_alpha_longitudinal is shared by the tizi and mici switches
    from openpilot.selfdrive.ui.ui_state import ui_state
    monkeypatch.setattr(ui_state, "started", started)
    params.put_bool("OnroadCycleRequested", False, block=True)
    ui_state.set_alpha_longitudinal(False)
    assert not params.get_bool("AlphaLongitudinalEnabled")
    # card reads the switch at fingerprint: onroad needs a cycle, offroad the next start does it
    assert params.get_bool("OnroadCycleRequested") == started

  def test_force_offroad_writes_the_preference_only(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.settings import SettingsLayoutSP
    from openpilot.system.ui.lib.application import gui_app
    layout = SettingsLayoutSP()
    pushed = []
    monkeypatch.setattr(gui_app, "push_widget", lambda w: pushed.append(w))
    layout._handle_always_offroad(True)
    pushed[-1]._confirm_callback()
    assert wait_for_param(params, "OffroadModeRequested") is True
    assert not params.get_bool("OffroadMode")  # applied by hardwared, never the UI


class TestAlphaLongitudinalPanelMici:
  """The alpha switch and Set Speed Assist head Cruise, once, with no sub-panel."""

  def test_moved_switches_appear_once(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP

    developer = DeveloperLayoutMiciSP()
    assert developer._alpha_long_toggle not in developer._scroller.items

    cruise = CruiseLayoutMici()
    alpha = cruise._alpha_long
    assert [key for key, _ in alpha._refresh_toggles] == ["AlphaLongitudinalEnabled", "MazdaStockCruise", "ExperimentalModeSetSpeed"]
    # the radar mode sits right under the alpha switch it belongs to
    assert alpha.items == [alpha._stock_cruise_toggle, alpha._alpha_long_toggle, alpha._radar_mode_toggle, alpha._set_speed_toggle]
    assert cruise._scroller.items[:4] == alpha.items

  def test_settings_opens_the_sp_panels(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.settings import SettingsLayoutSP
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.driving import DrivingLayoutMiciSP
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.software import SoftwareLayoutSP
    from openpilot.system.ui.lib.application import gui_app

    buttons = {btn.text: btn for btn in SettingsLayoutSP()._scroller.items if hasattr(btn, "text")}
    pushed = []
    monkeypatch.setattr(gui_app, "push_widget", lambda w: pushed.append(w))
    for label, cls in (("driving", DrivingLayoutMiciSP), ("developer", DeveloperLayoutMiciSP), ("software", SoftwareLayoutSP)):
      buttons[label]._click_callback()
      assert type(pushed[-1]) is cls

  @pytest.mark.parametrize("has_long", [True, False])
  def test_driving_personality_is_in_cruise(self, params, monkeypatch, has_long):
    from opendbc.car.structs import car
    from openpilot.cereal import custom
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.driving import DrivingLayoutMiciSP
    from openpilot.selfdrive.ui.ui_state import ui_state

    driving = DrivingLayoutMiciSP()
    driving.show_event()   # upstream still refreshes its own toggle
    assert driving._personality_toggle not in driving._scroller.items
    assert driving._initial_cruise_speed in driving._scroller.items

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=has_long))
    monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
    monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
    cruise = CruiseLayoutMici()
    assert cruise._scroller.items.index(cruise._personality) == len(cruise._alpha_long.items)
    assert cruise._personality.is_visible == has_long
    for value, label in enumerate(("aggressive", "standard", "relaxed")):   # as the wheel's distance button writes it
      params.put("LongitudinalPersonality", value, block=True)
      render(cruise)
      assert cruise._personality.value == label

  @pytest.mark.parametrize(("alpha", "has_long", "alpha_visible", "assist_visible"), [
    (True, False, True, True),  # alpha off: assist locked
    (True, True, True, True),
    (False, True, False, True),  # openpilot long without alpha
    (False, False, False, False),  # stock ACC only: nothing to switch
  ])
  def test_rows_show_only_where_they_can_act(self, params, monkeypatch, alpha, has_long, alpha_visible, assist_visible):
    from opendbc.car.structs import car
    from opendbc.sunnypilot.car.mazda.long_mode import LongOffer
    from openpilot.cereal import custom
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(alphaLongitudinalAvailable=alpha, openpilotLongitudinalControl=has_long))
    monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
    monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
    monkeypatch.setattr(ui_state, "long_offer", LongOffer(alpha_switch=alpha, on=has_long))
    monkeypatch.setattr(ui_state, "is_release", False)
    cruise = CruiseLayoutMici()
    render(cruise)
    assert cruise._alpha_long._alpha_long_toggle.is_visible == alpha_visible
    assert cruise._alpha_long._set_speed_toggle.is_visible == assist_visible

  @pytest.mark.parametrize(("car", "settings", "stock_cruise", "alpha", "radar", "active"), [
    # a radar race platform: longitudinal with no alpha switch, and the way back to the car's own cruise
    ({}, {}, True, False, False, None),
    # held on the alpha interface after the race failed here
    ({}, {"MazdaAlphaLong": 2}, False, True, True, "active\n(failed here)"),
    # an older body: alpha long, the race untested
    ({"platform": "MAZDA_CX5_KE"}, {}, False, True, True, "active\n(untested)"),
    # a part the race fails on: alpha long by the teardown only
    ({"pcm": b'DENY-188K2-A'}, {}, False, True, False, None),
    # a stock older EPS, and another brand: no longitudinal
    ({"long_capable": False}, {}, False, False, False, None),
    ({"brand": "toyota", "long_capable": False}, {}, False, False, False, None),
  ])
  def test_mazda_rows_follow_how_longitudinal_is_offered(self, params, mazda_car, monkeypatch, car, settings, stock_cruise, alpha, radar,
                                                         active):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr("opendbc.car.mazda.values.RACE_DENIED_PCM_PREFIXES", (b'DENY-',))
    mazda_car(settings, **car)
    monkeypatch.setattr(ui_state, "is_release", False)
    toggles = AlphaLongitudinalTogglesMici()
    toggles.update_state()
    assert toggles._stock_cruise_toggle.is_visible == stock_cruise
    assert toggles._alpha_long_toggle.is_visible == alpha
    assert toggles._radar_mode_toggle.is_visible == radar
    if radar:
      assert toggles._radar_mode_toggle._options[1] == active
      # a car taken off the race says so on the choice it was left on
      assert toggles._radar_mode_toggle._options[0] == ("disabled\n(active failed)" if "failed" in active else "disabled (default)")

  def test_mazda_cruise_switch_sets_longitudinal_and_cycles_onroad(self, params, mazda_car, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    mazda_car()
    monkeypatch.setattr(ui_state, "started", True)
    toggles = AlphaLongitudinalTogglesMici()
    assert ui_state.has_longitudinal_control
    toggles._stock_cruise_toggle._toggle_callback(True)
    assert params.get_bool("MazdaStockCruise") and params.get_bool("OnroadCycleRequested")
    assert not ui_state.has_longitudinal_control
    toggles._stock_cruise_toggle._toggle_callback(False)
    assert not params.get_bool("MazdaStockCruise") and ui_state.has_longitudinal_control
    params.remove("OnroadCycleRequested")

  def test_untested_label_keeps_the_choice(self, params, mazda_car):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici

    mazda_car({"MazdaRadarMode": 1}, platform="MAZDA_CX5_KE")
    toggles = AlphaLongitudinalTogglesMici()
    toggles.update_state()
    assert toggles._radar_mode_toggle.value == "active\n(untested)" and params.get("MazdaRadarMode") == 1

  def test_radar_method_follows_the_alpha_switch(self, params, monkeypatch):
    from opendbc.car.structs import car
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand="mazda", alphaLongitudinalAvailable=True,
                                                                  carFw=[{'ecu': 'engine', 'fwVersion': b'PX2G-188K2-H'}]))
    monkeypatch.setattr(ui_state, "started", False)
    toggles = AlphaLongitudinalTogglesMici()
    for on in (False, True, False):
      ui_state.set_alpha_longitudinal(on)
      assert toggles._radar_mode_toggle.enabled == on

  def test_radar_mode_defaults_to_teardown(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici

    params.remove("MazdaRadarMode")
    toggles = AlphaLongitudinalTogglesMici()
    toggles.refresh()
    assert toggles._radar_mode_toggle.value == "disabled (default)"

  @pytest.mark.parametrize("engaged", [False, True])
  def test_radar_mode_locks_while_engaged_and_cycles_onroad(self, params, monkeypatch, engaged):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(type(ui_state), "engaged", property(lambda self: engaged))
    monkeypatch.setattr(ui_state, "started", True)
    monkeypatch.setattr(ui_state, "has_longitudinal_control", True)
    params.remove("MazdaRadarMode")  # the module shares one params dir
    toggles = AlphaLongitudinalTogglesMici()
    assert toggles._radar_mode_toggle.enabled == (not engaged)
    if engaged:
      return
    toggle = toggles._radar_mode_toggle
    toggle._handle_mouse_release(None)  # a tap
    assert toggle.value == "active" and params.get("MazdaRadarMode") == 1
    # card reads it at the car start: onroad the change cycles onroad
    assert params.get_bool("OnroadCycleRequested")
    toggle._handle_mouse_release(None)
    assert toggle.value == "disabled (default)" and params.get("MazdaRadarMode") == 0

class TestOverriddenToggles:
  """A toggle another setting overrides draws a grey pill; one only locked onroad keeps its green one."""

  @pytest.mark.parametrize("has_long", [False, True])
  def test_e2e_toggles_lock_without_openpilot_long(self, params, monkeypatch, has_long):
    from opendbc.car.structs import car
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.alpha_longitudinal import AlphaLongitudinalTogglesMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(alphaLongitudinalAvailable=True, openpilotLongitudinalControl=has_long))
    monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
    params.put_bool("ExperimentalModeSetSpeed", True, block=True)
    try:
      layout = AlphaLongitudinalTogglesMici()
      layout.refresh()
      layout.update_state()
      toggle = layout._set_speed_toggle
      assert toggle.enabled == has_long
      assert toggle._checked, "locking must keep the stored value"
      assert toggle.superseded == (not has_long)
    finally:
      params.remove("ExperimentalModeSetSpeed")

  def test_onroad_lock_keeps_the_green_pill(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "is_offroad", lambda: False)
    layout = SteeringLayoutMici()
    layout._update_state()
    assert not layout._mads_toggle.enabled
    assert not layout._mads_toggle.superseded

  @pytest.mark.parametrize("bsm", [False, True])
  def test_blind_spot_locks_without_bsm(self, params, monkeypatch, bsm):
    from opendbc.car.structs import car
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.visuals import VisualsLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand="mazda", flags=int(MazdaFlags.HAS_BSM) if bsm else 0))
    toggle = VisualsLayoutMici()._toggles["BlindSpot"]
    assert toggle.enabled == bsm
    assert toggle.superseded == (not bsm)

  @pytest.mark.parametrize("mode", [0, 1])
  def test_speed_limit_settings_lock_with_the_mode_off(self, params, monkeypatch, mode):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.system.ui.lib.application import gui_app

    params.put("SpeedLimitMode", mode, block=True)
    params.put("SpeedLimitOffsetType", 1, block=True)
    monkeypatch.setattr(gui_app, "widget_in_stack", lambda w: True)
    try:
      layout = CruiseLayoutMici()
      layout._update_speed_limit_state(False, False, False, 1)
      for item in (layout._sl_source, layout._sl_offset_type, layout._sl_offset_value):
        assert item.enabled == bool(mode)
      for item in (layout._sl_source, layout._sl_offset_type):
        assert item.superseded == (not mode)
    finally:
      params.remove("SpeedLimitMode")
      params.remove("SpeedLimitOffsetType")

  def test_tja_button_overrides_main_cruise_and_unified(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    monkeypatch.setattr(SteeringLayoutMici, "_is_mazda", staticmethod(lambda: True))
    layout = SteeringLayoutMici()
    layout._mads_limited = False
    layout._mads_toggle.set_checked(True)
    layout._mads_unified.set_checked(True)
    layout._mads_tja.set_checked(False)
    assert layout._mads_unified.enabled and not layout._mads_unified.superseded
    layout._mads_tja.set_checked(True)
    assert not layout._mads_unified.enabled and layout._mads_unified.superseded
    assert layout._mads_unified._checked

  def test_tja_onroad_lock_keeps_the_green_pill(self, params, monkeypatch):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "is_offroad", lambda: False)
    layout = SteeringLayoutMici()
    layout._mads_toggle.set_checked(True)
    assert not layout._mads_tja.enabled
    assert not layout._mads_tja.superseded

  def test_manual_realtime_locks_self_tune(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici

    layout = SteeringLayoutMici()
    layout._tq_self_tune.set_checked(True)
    layout._tq_relaxed.set_checked(True)
    layout._tq_custom.set_checked(True)
    layout._tq_manual_rt.set_checked(True)
    for item in (layout._tq_self_tune, layout._tq_relaxed):
      assert not item.enabled and item.superseded
    layout._tq_manual_rt.set_checked(False)
    for item in (layout._tq_self_tune, layout._tq_relaxed):
      assert item.enabled and not item.superseded


class TestOnroadOverlays:
  def test_left_blind_spot_hides_the_long_indicator(self, params, monkeypatch):
    # both sit at the top left; the right blind spot leaves it alone
    from openpilot.selfdrive.ui.sunnypilot.onroad.blind_spot_indicators import BlindSpotIndicators
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "blindspot", True)
    bsm = BlindSpotIndicators()
    assert not bsm.left_detected
    bsm._blind_spot_right_alpha_filter.x = 1.
    assert bsm.detected and not bsm.left_detected
    bsm._blind_spot_left_alpha_filter.x = 1.
    assert bsm.left_detected
    monkeypatch.setattr(ui_state, "blindspot", False)
    assert not bsm.left_detected


class TestModelsPanelMici:
  """The models panel: the tici panel's driving options, in the order the user set."""

  @staticmethod
  def _options():
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models_zp import ModelOptions
    return ModelOptions()

  @staticmethod
  def _centered(picker) -> str:
    """The label the picker opens on."""
    picker.show_event()
    return picker._picker_items[round(-picker._scroll_panel.get_offset() / picker._item_width)].display_label

  def test_order(self, params):
    from openpilot.selfdrive.ui.mici.widgets.button import BigButton
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
    layout = ModelsLayoutMici()
    items = [item for item in layout.main_items[1:]
             if item not in (layout.cancel_download_btn, layout.cancel_install_btn)]
    assert [item.text for item in items] == ["select model", "lane center assist",
                                             "lane turn desires", "steer delay",
                                             "camera offset", "jetlink", "smooth big model"]
    # the model list's upkeep sits under select model, after the two slots
    assert [item.text for item in layout.select_view._scroller.items] == ["small models", "big models", "refresh models", "clear cache"]
    assert {item._get_label_font_size() for item in items} == {BigButton("t")._get_label_font_size()}, "a long title shrinks its font"

  def test_lane_center_is_a_plain_toggle(self, params):
    params.put_bool("Blendful", False, block=True)
    lane_center = self._options().lane_center
    assert not lane_center._checked
    params.put_bool("Blendful", True, block=True)
    lane_center.refresh()
    assert lane_center._checked

  def test_live_steer_delay_is_live_in_its_picker(self, params):
    params.put_bool("LagdToggle", True, block=True)
    steer_delay = self._options().steer_delay
    assert steer_delay.value == "live"
    picker = steer_delay.create_picker_screen()
    assert self._centered(picker) == "live"
    assert [item.display_label for item in picker._picker_items[:2]] == ["live", "0.05"]

  def test_lane_turn_desires_is_off_in_its_picker(self, params):
    params.put_bool("LaneTurnDesire", False, block=True)
    params.put("LaneTurnValue", 19.0, block=True)
    lane_turn = self._options().lane_turn
    assert lane_turn.value == "off"
    picker = lane_turn.create_picker_screen()
    assert self._centered(picker) == "off"
    assert [item.display_label for item in picker._picker_items[:3]] == ["off", "5", "6"]
    # picking a speed turns the desires on; picking off keeps the speed
    for idx, desire, speed in ((15, True, 19.0), (0, False, 19.0)):
      picker._scroll_to_index(idx)
      render(picker)  # the centre item is read off the laid-out positions
      picker._commit_value()
      wait_until(lambda want=(desire, speed): (params.get_bool("LaneTurnDesire"), params.get("LaneTurnValue")) == want)
      lane_turn.refresh()
      assert lane_turn.value == ("19 mph" if desire else "off")

  @pytest.mark.parametrize(("metric", "label", "centered"), [(False, "19 mph", "19"), (True, "31 km/h", "31")])
  def test_lane_turn_speed_reads_mph_in_either_unit(self, params, monkeypatch, metric, label, centered):
    from openpilot.selfdrive.ui.ui_state import ui_state
    monkeypatch.setattr(ui_state, "is_metric", metric)
    params.put_bool("LaneTurnDesire", True, block=True)
    params.put("LaneTurnValue", 19.0, block=True)
    speed = self._options().lane_turn
    assert speed.value == label
    # 19 mph is off the whole-km/h grid: the picker opens on the nearest
    assert self._centered(speed.create_picker_screen()) == centered

  def test_steer_delay_and_camera_offset_labels(self, params):
    params.put_bool("LagdToggle", False, block=True)
    params.put("LagdToggleDelay", 0.2, block=True)
    params.put("CameraOffset", -0.05, block=True)
    options = self._options()
    assert options.steer_delay.value == "0.20 s"
    assert options.camera_offset.value == "-0.05 m"


class TestLongIndicatorWholePixels:
  def test_stack_sits_on_whole_pixels(self, params, monkeypatch):
    import raylib_nb as rl
    from openpilot.selfdrive.ui.sunnypilot.mici.onroad import long_indicator as li

    drawn = []
    monkeypatch.setattr(li.rl, "draw_texture_ex", lambda tex, pos, *_: drawn.append(pos))
    sp = li.LongIndicatorSP()
    for rect_y in (0.0, 0.25, 10.5):
      rect = rl.Rectangle(0, rect_y, 72, 240)
      for txt, y in [*sp._icons, (sp._txt_speed_dial, 120)]:
        sp._draw_centered(txt, rect, y, 1.0)
        pos = drawn[-1]
        assert pos.x == int(pos.x) and pos.y == int(pos.y)
        # within half a pixel of where upstream centres it
        assert abs(pos.x - (rect.x + (rect.width - txt.width) / 2)) <= 0.5
        assert abs(pos.y - (rect.y + y - txt.height / 2)) <= 0.5


class TestSpeedAssistGauge:
  """The home footer's and the tizi button's Set Speed Assist gauge."""

  def test_outlines_fill_their_ink_box(self):
    import numpy as np
    from openpilot.selfdrive.ui.sunnypilot.onroad.speed_assist_badge import GAUGE_ASPECT, gauge_outlines
    ink = np.vstack(gauge_outlines(40.0))
    assert np.allclose(ink.min(axis=0), (0, 0), atol=1e-3)
    assert np.allclose(ink.max(axis=0), (GAUGE_ASPECT * 40, 40), atol=1e-3)

  def test_arrow_ends_on_the_needle(self):
    import math
    from openpilot.selfdrive.ui.sunnypilot.onroad import speed_assist_badge as b
    swoosh = b._UNIT[2]
    tip = swoosh[b.SWOOSH_SEGMENTS + 2]
    assert math.degrees(math.atan2(tip[1], tip[0])) % 360 == pytest.approx(b.NEEDLE_DEG % 360, abs=1e-3)

  def test_gauge_draws(self, params):
    from openpilot.selfdrive.ui.sunnypilot.onroad.speed_assist_badge import draw_gauge, draw_gauge_on_dial
    draw_gauge(10, 10, 40, 0.9)
    draw_gauge_on_dial(96, 96, 96, 1.0)


class TestModelPathMode:
  """The path's color is the longitudinal state: grey under MADS lateral-only, green with the car's own
  ACC engaged, the acceleration colors with openpilot longitudinal."""

  @pytest.mark.parametrize(("status", "cruise", "op_long", "expected"), [
    ("LAT_ONLY", False, False, "lat_only"),
    ("LAT_ONLY", False, True, "lat_only"),  # alpha long fitted, cruise not engaged
    ("OVERRIDE", False, True, "lat_only"),  # steering override under MADS lateral-only
    ("ENGAGED", True, False, "stock"),
    ("ENGAGED", True, True, "accel"),
    ("LONG_ONLY", True, True, "accel"),
  ])
  def test_path_follows_longitudinal(self, params, monkeypatch, status, cruise, op_long, expected):
    import numpy as np
    import raylib_nb as rl
    from openpilot.selfdrive.ui.mici.onroad import model_renderer
    from openpilot.selfdrive.ui.ui_state import UIState, UIStatus, ui_state
    from openpilot.system.ui.lib.polygon import Gradient

    monkeypatch.setattr(ui_state, "status", UIStatus[status])
    monkeypatch.setattr(ui_state, "rainbow_path", False)
    monkeypatch.setattr(UIState, "cruise_engaged", property(lambda _: cruise))
    drawn = []
    monkeypatch.setattr(model_renderer, "draw_polygon", lambda rect, pts, color=None, gradient=None: drawn.append(color or gradient))
    renderer = model_renderer.ModelRenderer()
    renderer._rect = rl.Rectangle(0, 0, 464, 240)
    renderer._path.projected_points = np.zeros((4, 2), dtype=np.float32)
    monkeypatch.setattr(UIState, "long_ready", property(lambda _: cruise and op_long))
    renderer._visible = 1.0  # faded in, as _render sets it while not disengaged
    accel = Gradient(start=(0.0, 1.0), end=(0.0, 0.0), colors=[rl.WHITE, rl.WHITE], stops=[0.0, 1.0])
    renderer._path_gradient = accel
    renderer._draw_path()
    assert len(drawn) == 1
    assert drawn[0] is {"lat_only": model_renderer.LAT_ONLY_PATH_GRADIENT, "stock": model_renderer.STOCK_PATH_GRADIENT, "accel": accel}[expected]

  @pytest.mark.parametrize(("status", "dimmed"), [("ENGAGED", False), ("LAT_ONLY", False), ("OVERRIDE", False),
                                                  ("LONG_ONLY", True), ("DISENGAGED", True)])
  def test_wheel_dims_unless_steering(self, monkeypatch, status, dimmed):
    # cruise on with lateral off (MADS longitudinal-only) dims like disengaged; override stays bright
    from types import SimpleNamespace

    import raylib_nb as rl
    from openpilot.selfdrive.ui.mici.onroad import DIMMED_ICON_ALPHA, hud_renderer
    from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state

    monkeypatch.setattr(ui_state, "status", UIStatus[status])
    monkeypatch.setattr(ui_state, "started", True)
    msgs = {'carState': SimpleNamespace(steeringAngleDeg=0.)}
    monkeypatch.setattr(ui_state, "sm", type("SM", (), {"frame": 0, "recv_frame": {'carState': 1}, "__getitem__": lambda self, k: msgs[k]})())
    monkeypatch.setattr(ui_state, "_started_frame", 0)
    drawn = []
    monkeypatch.setattr(hud_renderer.rl, "draw_texture_pro", lambda tex, src, dst, origin, rot, color: drawn.append(color))
    hud = hud_renderer.HudRenderer()
    for frame in range(1, 200):
      ui_state.sm.frame = frame
      drawn.clear()
      hud._draw_steering_wheel(rl.Rectangle(0, 0, 100, 240))
    wheel = drawn[0]  # then its highlight
    assert wheel.a == pytest.approx(255 * (DIMMED_ICON_ALPHA if dimmed else 1.0), abs=2)

  @pytest.mark.parametrize(("status", "drawn_as"), [("LAT_ONLY", "ENGAGED"), ("LONG_ONLY", "DISENGAGED")])
  def test_status_fade_draws_mads_by_steering(self, monkeypatch, status, drawn_as):
    # lane lines, wheel and torque bar are green only while openpilot steers; the confidence ball keeps its own colors
    import raylib_nb as rl
    from openpilot.selfdrive.ui.mici.onroad.status import StatusFade
    from openpilot.selfdrive.ui.ui_state import UIStatus, ui_state

    monkeypatch.setattr(ui_state, "status", UIStatus[status])
    fade = StatusFade(0.1)
    for frame in range(1, 200):
      ui_state.sm.frame = frame
      fade.weight(UIStatus.ENGAGED)
    # a caller that names no MADS color: lateral-only takes the engaged one, longitudinal-only the disengaged one
    colors = {UIStatus.ENGAGED: rl.Color(0, 255, 64, 255), UIStatus.OVERRIDE: rl.Color(255, 255, 255, 255),
              UIStatus.DISENGAGED: rl.Color(200, 200, 200, 255)}
    drawn = fade.color(colors)
    assert (drawn.r, drawn.g, drawn.b) == pytest.approx(tuple(getattr(colors[UIStatus[drawn_as]], c) for c in "rgb"), abs=2)
    assert fade.weight(UIStatus[status]) == pytest.approx(1.0, abs=0.01)


class TestCurveSpeed:
  """One multi toggle after the two Slow for Curves toggles; grey with both of them off."""

  @pytest.mark.parametrize(("has_long", "vision", "map_", "superseded"), [
    (True, True, False, False),
    (True, False, True, False),
    (True, False, False, True),
    (False, True, True, True),
  ])
  def test_follows_slow_for_curves(self, params, monkeypatch, has_long, vision, map_, superseded):
    from opendbc.car.structs import car
    from openpilot.cereal import custom
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
    from openpilot.selfdrive.ui.ui_state import ui_state

    monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=has_long))
    monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
    monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
    monkeypatch.setattr(ui_state, "has_icbm", False)
    params.put_bool("SmartCruiseControlVision", vision, block=True)
    params.put_bool("SmartCruiseControlMap", map_, block=True)
    params.put("CurveSpeedProfile", 0, block=True)
    try:
      cruise = CruiseLayoutMici()
      items = cruise._scroller.items
      assert items.index(cruise._curve_speed) == items.index(cruise._scc_m_toggle) + 1 == items.index(cruise._scc_v_toggle) + 2
      render(cruise)
      toggle = cruise._curve_speed
      assert toggle.superseded == superseded
      assert toggle.value == "gentle", "a grey pill keeps the stored value"
      assert toggle._off_index is None  # every profile is on
    finally:
      for key in ("SmartCruiseControlVision", "SmartCruiseControlMap", "CurveSpeedProfile"):
        params.remove(key)

  def test_tap_stores_the_next_profile(self, params):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici

    params.put("CurveSpeedProfile", 1, block=True)
    try:
      toggle = CruiseLayoutMici()._curve_speed
      assert toggle.value == "normal"
      toggle._handle_mouse_release(None)
      assert params.get("CurveSpeedProfile") == 2
      assert toggle.value == "sporty"
    finally:
      params.remove("CurveSpeedProfile")
