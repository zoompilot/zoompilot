"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from collections.abc import Callable
import raylib_nb as rl

from opendbc.sunnypilot.car.interfaces import has_bsm
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import toggle_item_sp, option_item_sp, multiple_button_item_sp, LineSeparatorSP
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller
from openpilot.system.ui.widgets import Widget

from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import is_auto_mode
from openpilot.sunnypilot.selfdrive.controls.lib.lane_change_speed_split import (
  NUDGE_UNDER_PARAM, NUDGE_UNDER_SPEED_MAX, NUDGE_UNDER_SPEED_MIN, NUDGE_UNDER_SPEED_PARAM, NUDGE_UNDER_SPEED_STEP,
)
from openpilot.system.ui.sunnypilot.lib.switch import Switch


class LaneChangeSettingsLayout(Widget):
  def __init__(self, back_btn_callback: Callable):
    super().__init__()
    self._back_button = NavButton(tr("Back"))
    self._back_button.set_click_callback(back_btn_callback)

    items = self._initialize_items()
    self._scroller = Scroller(items, line_separator=False, spacing=0)

  def _initialize_items(self):
    self._lane_change_timer = option_item_sp(
      title=lambda: tr("Auto Lane Change by Blinker"),
      param="AutoLaneChangeTimer",
      description=lambda: tr("Set a timer to delay the auto lane change operation when the blinker is used. " +
                             "No nudge on the steering wheel is required to auto lane change if a timer is set. Default is Nudge.<br>" +
                             "Please use caution when using this feature. Only use the blinker when traffic and road conditions permit."),
      min_value=-1,
      max_value=5,
      value_change_step=1,
      label_callback=(lambda x:
                      tr("Off") if x == -1 else
                      tr("Nudge") if x == 0 else
                      tr("Nudgeless") if x == 1 else
                      f"0.5 {tr('s')}" if x == 2 else
                      f"1 {tr('s')}" if x == 3 else
                      f"2 {tr('s')}" if x == 4 else
                      f"3 {tr('s')}")
    )
    # zoompilot: an auto setting drops back to nudge below this speed; the step below the slowest is off
    self._nudge_under = option_item_sp(
      param=NUDGE_UNDER_SPEED_PARAM,
      title=lambda: tr("Nudge Under"),
      description=lambda: tr("Below this speed, push the wheel to change lanes. Above it, the car changes lanes " +
                             "by itself. Off: no push needed at any speed."),
      min_value=NUDGE_UNDER_SPEED_MIN,
      max_value=NUDGE_UNDER_SPEED_MAX,
      value_change_step=NUDGE_UNDER_SPEED_STEP,
      label_callback=lambda speed: f'{speed} {"km/h" if ui_state.is_metric else "mph"}',
      switch=Switch(NUDGE_UNDER_PARAM, False, tr("Off")),
    )
    self._bsm_delay = toggle_item_sp(
      param="AutoLaneChangeBsmDelay",
      title=lambda: tr("Auto Lane Change: Delay with Blind Spot"),
      description=lambda: tr("Toggle to enable a delay timer for seamless lane changes when blind spot monitoring " +
                             "(BSM) detects a obstructing vehicle, ensuring safe maneuvering."),
    )
    # stored value is the index into lane_change_smoothing.LEVELS, off first
    self._smoothing_level = multiple_button_item_sp(
      title=lambda: tr("Lane Change Smoothing"),
      description=lambda: tr("Slow automatic lane changes to a chosen pace. Off is stock; every pace is gentler " +
                             "than stock. The end-of-maneuver correction keeps its authority at every pace, so the " +
                             "car settles into the new lane without a wheel snap."),
      buttons=[lambda: tr("Off"), lambda: tr("Fast"), lambda: tr("Medium"), lambda: tr("Slow"), lambda: tr("Extra Slow")],
      param="LaneChangeSmoothing",
      button_width=280,
      inline=False,
    )
    # stored value is relc.RoadEdgeMode
    self._road_edge_block = multiple_button_item_sp(
      title=lambda: tr("Block Lane Change: Road Edge Detection"),
      description=lambda: tr("Blocks the lane change if the model sees a road edge on your signaled side. " +
                             "Silent shows the alert without the chime."),
      buttons=[lambda: tr("Off"), lambda: tr("Audible"), lambda: tr("Silent")],
      param="RoadEdgeLaneChangeEnabled",
      button_width=280,
      inline=False,
    )

    items = [
      self._lane_change_timer,
      self._nudge_under,
      LineSeparatorSP(40),
      self._bsm_delay,
      LineSeparatorSP(40),
      self._road_edge_block,
      LineSeparatorSP(40),
      self._smoothing_level,
    ]

    return items

  def _update_state(self):
    super()._update_state()
    self._update_toggles()

  def _render(self, rect):
    self._back_button.set_position(self._rect.x, self._rect.y + 20)
    self._back_button.render()
    # subtract button
    content_rect = rl.Rectangle(rect.x, rect.y + self._back_button.rect.height + 40, rect.width, rect.height - self._back_button.rect.height - 40)
    self._scroller.render(content_rect)

  def show_event(self):
    self._scroller.show_event()

  def _update_toggles(self):
    enable_bsm = ui_state.CP is not None and has_bsm(ui_state.CP, ui_state.CP_SP)
    if not enable_bsm and ui_state.params.get_bool("AutoLaneChangeBsmDelay"):
      ui_state.params.remove("AutoLaneChangeBsmDelay")
    alc_timer = ui_state.params.get("AutoLaneChangeTimer", return_default=True)
    self._bsm_delay.action_item.set_enabled(enable_bsm and is_auto_mode(alc_timer))
    # only an auto mode has anything to drop back to nudge
    self._nudge_under.set_visible(is_auto_mode(alc_timer))
