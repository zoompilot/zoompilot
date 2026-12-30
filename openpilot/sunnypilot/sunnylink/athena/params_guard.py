"""
Copyright (c) 2021-, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
# Parameters that should never be remotely modified
BLOCKED_PARAMS = {
  "AdbEnabled",
  "AthenadUploadQueue",  # athenad uploads any path listed here
  "BluetoothAllowed",
  "BluetoothEnabled",
  "CompletedSunnylinkConsentVersion",
  "CompletedTrainingVersion",
  "CompletedTrainingVersionSP",
  "DoReboot",  # manager exits at once, even onroad
  "DoShutdown",
  "DoUninstall",
  "GithubUsername",  # Could grant SSH access
  "GithubSshKeys",   # Direct SSH key injection
  "HasAcceptedTerms",
  "HasAcceptedTermsSP",
  "OnroadCycleRequested",      # Prevent remote cycle trigger
  "ParamsVersion",         # Device-managed version counter
}

# zoompilot
BLOCKED_PARAMS |= {
  "EpsFlashCommand",  # EPS flashing is started from the device's own page only (sunnypilot/system/eps_flash)
  "EpsFlashLock",
  "EpsFlashPage",
  "EpsFlashSession",  # set, it holds the device offroad and manager's shutdown waits on it
  "EpsFlashStatus",
  "LateralExcitationMode",  # developer test modes: offroad-only on the device, manager stops their daemon mid-run
  "LateralManeuverMode",
  "RaceProbeCommand",  # the parked radar race test is started from the device's own page only (sunnypilot/system/race_probe)
  "RaceProbePage",
  "RaceProbeResult",
  "RaceProbeSession",  # set, it holds the device offroad and pandad puts the panda in Mazda's probe mode
  "RaceProbeStatus",
}

# Written by the device alone: a remote write of the key goes to the request it stands for
REDIRECTED_PARAMS = {
  "OffroadMode": "OffroadModeRequested",  # hardwared applies it, after any stock ECU hand-back
}

# Read at fingerprint or process start (settings_ui.json needs_onroad_cycle): applied as the
# device's own toggles do, never while engaged, and onroad a change cycles the onroad state
ONROAD_CYCLE_PARAMS = {
  "AlphaLongitudinalEnabled",
  "MazdaStockCruise",
  "OpenpilotEnabledToggle",
  "RecordAudio",
  "RecordFront",
  "ToyotaEnforceStockLongitudinal",
  "ToyotaStopAndGoHack",
  "ToyotaTSS2Smooth",
}

# Written offroad only; onroad the device's own toggle is the way.
OFFROAD_ONLY_PARAMS = {
  "MazdaEpsAngleMode",  # the angle EPS's steering mode, read at fingerprint
  "MazdaRadarMode",  # alpha long's radar mode, read at fingerprint
}


def is_local_param(key: str) -> bool:
  return key.startswith("SunnylinkLocal")


def remote_write_refusal(params, key: str) -> str | None:
  """Why a remote write of key (after REDIRECTED_PARAMS) is refused right now, or None. For sunnylink and Bluetooth alike."""
  if key in BLOCKED_PARAMS or is_local_param(key):
    return "is not available"
  if key in OFFROAD_ONLY_PARAMS and not params.get_bool("IsOffroad"):
    return "can only change offroad"
  if params.get_bool("IsEngaged"):
    # once on, the only change left is turning it off, always allowed
    if key in ONROAD_CYCLE_PARAMS or (key == "OffroadModeRequested" and not params.get_bool(key)):
      return "can't change while engaged"
  return None


def request_onroad_cycle(params, key: str, before) -> None:
  """After a write of an ONROAD_CYCLE_PARAMS key. hardwared holds the cycle for any stock ECU hand-back first."""
  if key in ONROAD_CYCLE_PARAMS and not params.get_bool("IsOffroad") and params.get(key) != before:
    params.put_bool("OnroadCycleRequested", True, block=True)
