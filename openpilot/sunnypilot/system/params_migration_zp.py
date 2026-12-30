"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

zoompilot's boot hook beside sunnypilot's run_migration: one-time param migrations and the
offroad car-default seeds. Each migration keys on a marker param without a default:
manager_init writes every declared default to disk, so a changed default never reaches a device
that has booted before.
"""
from pathlib import Path

from opendbc.sunnypilot.car.mazda.long_mode import HOLD_NONE, HOLD_PARAM, HOLD_RACE_FAILED, STOCK_CRUISE_PARAM
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.common.version import training_version, training_version_sp
from openpilot.sunnypilot.models.carry_over import clear_pick, has_pick, replace_pick
from openpilot.sunnypilot.models.helpers import get_active_bundle, get_selected_bundle
from openpilot.sunnypilot.models.model_name import DEFAULT_MODEL_REF
from openpilot.sunnypilot.selfdrive.car.mazda_torque_seed import seed_car_defaults_offroad
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Policy
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.source_auto import AUTO
from openpilot.sunnypilot.system.params_migration import _resolve_brand

E2E_ASSISTS_MIGRATED = "ExperimentalAssistsDefaultOn"
E2E_ASSISTS = ("ExperimentalModeSetSpeed",)
MAZDA_LONG_SWITCHED = "MazdaLongDefaultOn"
OLD_LANE_CENTER_READOUT = "BlendfulReadout"
SMALL_MODEL_SWITCHED = "SmallModelSwitchedTo"
SMALL_MODEL_SWITCH = "Smoked Cheddar"  # changed by hand to move Mazdas again: a sync's new default must not


def _migrate_e2e_assists_on(params: Params) -> None:
  # Set Speed Assist became default on 2026-10-26; turn it on once for every install, after which
  # the driver's choice stands. (Lead Follow Assist was folded into it 2026-10-27.)
  if params.get_bool(E2E_ASSISTS_MIGRATED):
    return
  try:
    for key in E2E_ASSISTS:
      params.put_bool(key, True, block=True)
    params.put_bool(E2E_ASSISTS_MIGRATED, True, block=True)
    cloudlog.info(f"params_migration_zp: turned on {', '.join(E2E_ASSISTS)}")
  except Exception:
    cloudlog.exception("params_migration_zp: e2e assists migration failed, retrying next boot")


def _migrate_lane_center_ui(params: Params) -> None:
  # LaneCenterUI was an off/gauge/debug int 2026-11-08 and became the 3X gauge's bool 2026-11-11, when
  # the debug overlay went: a stored debug (2), which a bool read takes as off, becomes on. The comma
  # 4's older BlendfulReadout, no longer a declared key and now read by nothing, is only removed. No
  # marker: a restored backup can still carry either.
  try:
    Path(params.get_param_path(OLD_LANE_CENTER_READOUT)).unlink(missing_ok=True)
    path = Path(params.get_param_path("LaneCenterUI"))
    if path.is_file() and path.read_bytes().strip() == b"2":
      params.put_bool("LaneCenterUI", True, block=True)
      cloudlog.info("params_migration_zp: LaneCenterUI debug folded into the gauge")
  except Exception:
    cloudlog.exception("params_migration_zp: LaneCenterUI migration failed, retrying next boot")


def _fold_speed_limit_sources(params: Params) -> None:
  # Car-first, map-first and combined became one Auto source 2026-11-05. No marker: the settings
  # can no longer write 3 or 4, but a restored backup can.
  try:
    if params.get("SpeedLimitPolicy", return_default=True) in (Policy.map_data_priority, Policy.combined):
      params.put("SpeedLimitPolicy", int(AUTO), block=True)
      cloudlog.info("params_migration_zp: SpeedLimitPolicy folded into Auto")
  except Exception:
    cloudlog.exception("params_migration_zp: SpeedLimitPolicy fold failed, retrying next boot")


def _seed_sunnypilot_training(params: Params) -> None:
  # sunnypilot's training guide came with the 2026-12-27 sync and hardwared blocks onroad on it. A device
  # that finished comma's training before then skips it. No marker: manager_init writes the default next,
  # so the param is only missing on the first boot after the update or a fresh install.
  try:
    if params.get("CompletedTrainingVersionSP") is None and params.get("CompletedTrainingVersion") == training_version:
      params.put("CompletedTrainingVersionSP", training_version_sp, block=True)
      cloudlog.info("params_migration_zp: sunnypilot training marked done")
  except Exception:
    cloudlog.exception("params_migration_zp: sunnypilot training seed failed")


def _switch_small_model(params: Params) -> None:
  # A Mazda moves to the built-in small model once, as openpilot longitudinal is its default, after which the
  # driver's choice stands. Any other car keeps its pick; with none it runs the built-in model anyway.
  if params.get(SMALL_MODEL_SWITCHED) == SMALL_MODEL_SWITCH:
    return
  try:
    brand = _resolve_brand(params)
    if has_pick(params, "qcom") and brand in ("", "mock"):
      return  # no car recognized yet: decided on the first boot after one is
    if brand != "mazda":
      cloudlog.info(f"params_migration_zp: small model kept on {brand or 'a new install'}")
    elif get_active_bundle(params, chestnut=True) is not None and get_selected_bundle(params, "qcom") is not None:
      # modeld_v2 cannot load the built-in model beside a chestnut's big one: swap once the download is in
      replace_pick(params, "qcom", DEFAULT_MODEL_REF)
    else:
      clear_pick(params, "qcom")
      cloudlog.info(f"params_migration_zp: small model switched to {SMALL_MODEL_SWITCH}")
    params.put(SMALL_MODEL_SWITCHED, SMALL_MODEL_SWITCH, block=True)
  except Exception:
    cloudlog.exception("params_migration_zp: small model switch failed, retrying next boot")


def _switch_mazda_long(params: Params) -> None:
  # zoompilot 1.0 moves every install to openpilot longitudinal by the radar race once, on the Mazdas it is the
  # default on (long_mode.long_offer; no other car reads these params), after which Use Mazda Cruise stands. That
  # takes in the car's own cruise and alpha long by the radar teardown. A car the race failed on stays off it.
  if params.get_bool(MAZDA_LONG_SWITCHED):
    return
  try:
    if params.get(HOLD_PARAM) != HOLD_RACE_FAILED:
      params.put(HOLD_PARAM, HOLD_NONE, block=True)
      params.put_bool(STOCK_CRUISE_PARAM, False, block=True)
    params.put_bool(MAZDA_LONG_SWITCHED, True, block=True)
    cloudlog.info(f"params_migration_zp: Mazda longitudinal on by default, {HOLD_PARAM} {params.get(HOLD_PARAM)}")
  except Exception:
    cloudlog.exception("params_migration_zp: Mazda longitudinal switch failed, retrying next boot")


def run_migration_zp(params: Params) -> None:
  _seed_sunnypilot_training(params)
  _migrate_e2e_assists_on(params)
  _migrate_lane_center_ui(params)
  _fold_speed_limit_sources(params)
  _switch_small_model(params)
  _switch_mazda_long(params)
  seed_car_defaults_offroad(params)
