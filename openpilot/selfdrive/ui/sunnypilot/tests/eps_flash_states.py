"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

EpsFlashStatus snapshots for the mici and the tizi EPS firmware page tests: every state either page draws. No UI
imports, so each test module still picks its own UI.
"""
from openpilot.sunnypilot.system.eps_flash.session import BACKUP_STEPS, V52_RESULT_SHA256, V6_RESULT_SHA256, flash_steps
from openpilot.sunnypilot.system.eps_flash.view import REASONS, V6_WHY

APP_STOCK = {"where": "app", "f188": "KSD5-3210X-C-00", "modified": False}
APP_M1 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": True, "image": "m1.json",
          "build": 0x0A, "cal_id": 0x0101}
BOOT = {"where": "boot", "f188": "KJ01-3210X-A-00", "d100": 1}
GATES_OK = {"gates_erase": [], "gates_backup": [], "battery_v": 13.62}
ENGINE_OFF = ["battery 12.12 V, need 12.5 V (engine running or a charger)"]
BACKUP = {"backup": {"ts": "20261206-120000", "code_is": "stock", "code_ok": True}}


def car(**kw):
  """epsflashd's car watch: ignition on after a rest, engine never ran."""
  return {"car": {"ignition": True, "off_s": None, "bus": "unknown", "rested": True, "engine_off_s": 300.0,
                  "engine_ran": False, "rest_s": 240.0, **kw}}
LOG = "/data/eps_flash/JM3TEST/logs/20261207-101500_install.log"


def steps(seq, upto, state="run", pct=None):
  """seq with every step before key `upto` done and `upto` in `state`."""
  out, seen = [], False
  for k, label in seq:
    if k == upto:
      out.append({"k": k, "label": label, "state": state, "pct": pct if state == "run" else None})
      seen = True
    else:
      out.append({"k": k, "label": label, "state": "todo" if seen else "done", "pct": None})
  return out


INSTALL = flash_steps("flash")
UPDATE = flash_steps("update", n_erase=2, n_write=2)
# the releases as shipped: a V5 unit (build 0x12) with V5.1 (0x13) offered
APP_V5 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "recognized": True, "build": 0x12,
          "result_sha256": "24c06ac3a230df0dc0bae04d8a3a9d646e0a591a7581f057142e5b1497a1595c"}
UPDATE_OFFERS = {"backup": True, "restore": True, "update": True, "update_to": 0x13,
                 "patch": {"result_sha256": "cedbe5c7e45751ba2728418f7c1aca81946921bae673f5edb8c6c5b306616df1"}}
APP_V52 = {**APP_V5, "build": 0x14, "result_sha256": V52_RESULT_SHA256}
APP_V6 = {**APP_V5, "f188": "KSD5+3210X+D+00", "build": 0x16, "verified": True, "result_sha256": V6_RESULT_SHA256}
V6_OFFERS = {"backup": True, "restore": True, "v6": True}
RESTORE = flash_steps("restore")
PLAIN = ["Checking the EPS before erasing.", "Checks passed, erasing.", "Part 1 of 3 written and checked."]

STATES = {
  "reading": {"busy": True, "state": "running", "action": "identify"},
  "ignition_off": {"identity": None, "gates_erase": ["onroad: turn on Force Offroad first", "ignition off"],
                   "gates_backup": ["onroad: turn on Force Offroad first", "ignition off"]},
  "stock_no_backup": {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True}},
  "stock_no_backup_parked_off": {"identity": APP_STOCK, "gates_erase": ["ignition off"], "gates_backup": ["ignition off"],
                                 "offers": {"backup": True}},
  "backing_up": {"busy": True, "state": "running", "action": "backup", "pct": 31, "log": LOG,
                 "eta_s": 690, "steps": steps(BACKUP_STEPS, "code1", pct=24)},
  "backup_compare_failed": {"state": "failed", "action": "backup", "identity": APP_STOCK, **GATES_OK, "log": LOG,
                            "op": "backup", "op_started": 1_796_638_500.0,
                            "offers": {"backup": True}, "steps": steps(BACKUP_STEPS, "compare", "fail"),
                            "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "The two reads differ: no backup saved."]},
  "backed_up": {"state": "done", "action": "backup", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG,
                "op": "backup", "op_started": 1_796_638_500.0, "steps": steps(BACKUP_STEPS, "", "done"),
                "offers": {"backup": True, "flash": True},
                "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "Read settings 1 of 2.", "Read settings 2 of 2.",
                          "Backup saved.", "Copy /data/eps_flash off the device."]},
  "stock_backed_up": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}},
  "guide_engine_running": {"identity": APP_STOCK, **BACKUP, "gates_backup": [], "engine": True,
                           "gates_erase": ["engine running: switch it off, then 4 min"],
                           "offers": {"backup": True, "flash": True},
                           **car(rested=False, engine_off_s=None, engine_ran=True)},
  "guide_car_off_countdown": {"identity": APP_STOCK, **BACKUP, "gates_backup": ["ignition off"],
                              "gates_erase": ["ignition off"], "offers": {"backup": True, "flash": True},
                              **car(ignition=False, off_s=37.0, bus="awake", rested=False, engine_off_s=37.0)},
  "guide_ignition_on_countdown": {"identity": APP_STOCK, **BACKUP, "gates_backup": [],
                                  "gates_erase": [], "battery_v": 11.6,
                                  "offers": {"backup": True, "flash": True}, **car(rested=False, engine_off_s=50.0)},
  "guide_ignition_on": {"identity": APP_STOCK, **BACKUP, "gates_backup": ["ignition off"], "gates_erase": ["ignition off"],
                        "offers": {"backup": True, "flash": True},
                        **car(ignition=False, off_s=130.0, engine_off_s=130.0)},
  "guide_install": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}, **car()},
  "stock_engine_off": {"identity": APP_STOCK, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP,
                       "offers": {"backup": True, "flash": True}},
  "installing_check": {"busy": True, "state": "running", "action": "install", "pct": 0, "log": LOG,
                       "steps": steps(INSTALL, "check")},
  "installing_erase": {"busy": True, "state": "running", "action": "install", "pct": 0, "erasing_started": True,
                       "log": LOG, "steps": steps(INSTALL, "erase2")},
  "installing_write": {"busy": True, "state": "running", "action": "install", "pct": 62, "erasing_started": True,
                       "log": LOG, "steps": steps(INSTALL, "write2", pct=86)},
  "installing_restart": {"busy": True, "state": "running", "action": "install", "pct": 99, "erasing_started": True,
                         "log": LOG, "steps": steps(INSTALL, "restart")},
  "installed": {"state": "done", "action": "install", "log": LOG, "identity": APP_M1, **GATES_OK, **BACKUP,
                "offers": {"backup": True, "restore": True}, "steps": steps(INSTALL, "final", "done"), "plain": PLAIN},
  "angle_firmware": {"identity": APP_M1, **GATES_OK, **BACKUP, "offers": {"backup": True, "restore": True}},
  "stopped_before_erase": {"state": "failed", "action": "install", "identity": APP_STOCK, **GATES_OK, **BACKUP,
                           "log": LOG, "offers": {"backup": True, "flash": True}, "steps": steps(INSTALL, "check", "fail"),
                           "plain": ["Checking the EPS before erasing.", "Stopped: nothing changed."]},
  "stopped_after_erase": {"state": "fatal", "action": "install", "identity": BOOT, **GATES_OK, **BACKUP, "log": LOG,
                          "interrupted": True, "journal": {"direction": "flash", "phase": "aborted after erase"},
                          "offers": {"resume": True, "restore": True}, "steps": steps(INSTALL, "write2", "fail"),
                          "plain": PLAIN + ["Stopped after an erase."]},
  "unfinished": {"identity": BOOT, **GATES_OK, **BACKUP, "lock": True, "interrupted": True,
                 "journal": {"direction": "flash", "phase": "aborted after erase"}, "offers": {"resume": True, "restore": True}},
  "unfinished_engine_off": {"identity": BOOT, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP, "interrupted": True,
                            "journal": {"direction": "flash", "phase": "aborted after erase"},
                            "offers": {"resume": True, "restore": True}},
  "unfinished_lock_refused": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True,
                              "journal": {"direction": "flash", "phase": "aborted after erase", "lock_refusal": "later"},
                              "offers": {"restore": True}},
  "unfinished_ask_parked": {"identity": BOOT, **GATES_OK, **BACKUP, "lock": True, "interrupted": True, "ask_parked": True,
                            "journal": {"direction": "flash", "phase": "aborted after erase"}, "offers": {"resume": True, "restore": True}},
  "stock_check": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "lock": True, "offers": {"backup": True, "flash": True, "check": True},
                  "journal": {"direction": "restore", "phase": "written"}},
  "restored_not_checked": {"state": "done", "action": "restore_stock", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG, "lock": True,
                           "offers": {"backup": True, "check": True}, "journal": {"direction": "restore", "phase": "written"}},
  "restoring": {"busy": True, "state": "running", "action": "restore_stock", "pct": 40, "erasing_started": True,
                "log": LOG, "steps": steps(RESTORE, "write2", pct=20)},
  "restored": {"state": "done", "action": "restore_stock", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG,
               "offers": {"backup": True, "flash": True}},
  "angle_update_available": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": UPDATE_OFFERS},
  "angle_update_engine_off": {"identity": APP_V5, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP,
                              "offers": UPDATE_OFFERS},
  # the owner's screen, 2026-12-15: angle unit, an update offered, the battery low and the rest not seen
  "angle_update_low_unrested": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                                "gates_erase": ["battery 11.40 V, need 11.5 V (charger on)"],
                                **car(rested=False, engine_off_s=20.0)},
  "angle_update_unrested": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                            "gates_erase": [], "battery_v": 12.4,
                            **car(rested=False, engine_off_s=20.0)},
  # the comma restarted (an update) with the car parked and the ignition already on: the button at once
  "angle_update_parked_unknown": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                                  "gates_erase": [], "battery_v": 12.4, **car(rested=False, rest="unknown")},
  "stock_install_parked_unknown": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True},
                                   **car(rested=False, rest="unknown")},
  "angle_update_car_off": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                           "gates_erase": ["ignition off"], **car(ignition=False, off_s=37.0, rested=False, engine_off_s=37.0)},
  "angle_update_car_off_low": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                               "battery_v": 11.7, "gates_erase": ["ignition off"],
                               **car(ignition=False, off_s=37.0, rested=False, engine_off_s=37.0)},
  "angle_update_refused": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS, "gates_erase": [],
                           "state": "failed", "action": "update", "result": {"reason": "programming", "hint": "cycle"},
                           **car(rested=False, engine_off_s=160.0)},
  "angle_update_key_refused": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                               "key_refused": True,
                               "gates_erase": ["key refused: ignition off 10 min first",
                                               "battery 11.40 V, need 11.5 V (charger on)",
                                               ]},
  "updating_read": {"busy": True, "state": "running", "action": "update", "pct": 0, "log": LOG,
                    "steps": steps(UPDATE, "held")},
  "updating_erase": {"busy": True, "state": "running", "action": "update", "pct": 0, "erasing_started": True,
                     "log": LOG, "steps": steps(UPDATE, "erase2")},
  "updating_write": {"busy": True, "state": "running", "action": "update", "pct": 70, "erasing_started": True,
                     "log": LOG, "steps": steps(UPDATE, "write2", pct=40)},
  "updated": {"state": "done", "action": "update", "log": LOG, "identity": {**APP_M1, "build": 0x0B}, **GATES_OK,
              **BACKUP, "offers": {"backup": True, "restore": True}, "steps": steps(UPDATE, "final", "done"),
              "plain": ["Checking the EPS before erasing.", "Checks passed, erasing.", "Part 2 of 3 written and checked.",
                        "Part 3 of 3 written and checked.", "The EPS restarted.", "All checks match the new firmware."]},
  "update_stopped_after_erase": {"state": "fatal", "action": "update", "identity": BOOT, **GATES_OK, **BACKUP,
                                 "log": LOG, "interrupted": True,
                                 "journal": {"direction": "update", "phase": "aborted after erase"},
                                 "offers": {"resume": True, "restore": True}, "steps": steps(UPDATE, "write1", "fail")},
  "update_unfinished": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True,
                        "journal": {"direction": "update", "phase": "aborted after erase"},
                        "offers": {"resume": True, "restore": True}},
  "update_kept_old": {"state": "done", "action": "restore_stock", "log": LOG, "identity": APP_V5, **GATES_OK, **BACKUP,
                      "journal": {"direction": "repair_old", "phase": "done", "locked": True},
                      "offers": {"backup": True}},
  "angle_marked": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": UPDATE_OFFERS,
                   "journal": {"direction": "repair_old", "phase": "done", "locked": True, "refused": {"0x40000": 1}}},
  **{f"runs_{w}": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "lock": True,
                   "offers": {"backup": True, "check": True, "blocked": w}} for w in ("part", "unknown")},
  "stock_locked_no_dump": {"identity": APP_STOCK, **GATES_OK, "lock": True, "offers": {"backup": True}},
  "stock_locked_no_dump_off": {"identity": APP_STOCK, "gates_erase": ["ignition off"], "gates_backup": ["ignition off"], "lock": True,
                               "offers": {"backup": True}},
  "angle_marked_part_1": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": {**UPDATE_OFFERS, "update_erases": ["0x40000", "0x50000"]},
                          "journal": {"direction": "repair_old", "phase": "done", "locked": True, "refused": {"0x30000": 1}}},
  "reads_differ": {"identity": {**APP_M1, "verified": False}, **GATES_OK, "lock": True, "action": "backup", "state": "failed",
                   "result": {"ok": False, "reason": "reads"}, "offers": {"backup": True, "backup_first": True, "blocked": "reads"}},
  "reads_differ_opened": {"identity": {**APP_M1, "verified": False}, "gates_erase": ["engine running: switch it off, then 4 min"],
                          "gates_backup": [], "lock": True, "offers": {"backup": True, "check": True, "blocked": "reads"}},
  "angle_marked_twice": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": {"backup": True, "restore": True},
                         "journal": {"direction": "repair_old", "phase": "done", "locked": True, "refused": {"0x40000": 2}}},
  "angle_locked_check": {"identity": APP_V5, **GATES_OK, **BACKUP, "lock": True, "offers": {**UPDATE_OFFERS, "check": True},
                         "journal": {"direction": "update", "phase": "done"}},
  "unknown_check": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "lock": True,
                    "offers": {"backup": True, "check": True}, "journal": {"direction": "update", "phase": "erased"}},
  "unknown_foreign": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "lock": True,
                      "offers": {"backup": True, "check": True, "blocked": "unknown"}},
  "unknown_backup_first": {"identity": {**APP_M1, "verified": False}, **GATES_OK, "lock": True, "offers": {"backup": True, "backup_first": True}},
  **{f"boot_blocked_{w}": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True, "offers": {"restore": True, "blocked": w}}
     for w in ("part", "unknown", "worn")},
  "running_newer_kit": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "offers": {"backup": True, "check": True, "blocked": "part"}},
  **{f"stopped_{w}": {"state": "failed", "action": "restore_stock", "identity": BOOT, **GATES_OK, **BACKUP, "log": LOG, "interrupted": True,
                      "offers": {"restore": True}, "result": {"ok": False, "msg": "", "reason": w}}
     for w in REASONS if w != "programming"},
  "stock_newer_open": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}, "journal": {"newer_open": ["0x10000"]}},
  "angle_no_dump": {"identity": APP_V5, **GATES_OK, "offers": {"backup": True, "no_dump": True}},
  "angle_worn_one": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": {**UPDATE_OFFERS, "restore": False, "worn": [0x30000]}},
  "angle_locked_other_dump": {"identity": APP_V5, **GATES_OK, **BACKUP, "lock": True, "offers": {"backup": True, "backup_first": True,
        "blocked": "part", "no_dump": True}},
  **{f"stock_{w}": {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True, "blocked": w}} for w in ("unlisted", "other")},
  "backed_up_unlisted": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "action": "backup", "state": "done", "lock": True,
                         "offers": {"backup": True, "blocked": "unlisted"}},
  "stock_no_release": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "no_release": True}},
  "stock_other_part": {"identity": {**APP_STOCK, "f188": "KSD5-3210X-B-00"}, **GATES_OK, "offers": {"backup": True, "no_dump": True}},
  "another_eps": {"identity": {"where": "other", "f188": "XXXX"}, **GATES_OK, "offers": {"no_dump": True}},
  "angle_worn": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": {"backup": True, "worn": [0x50000]}},
  "stock_worn": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "worn": [0x30000, 0x50000]}},
  "stopped_runs_check": {"state": "fatal", "action": "update", "identity": APP_V5, **GATES_OK, **BACKUP, "log": LOG, "lock": True,
                         "offers": {"backup": True, "check": True}, "journal": {"direction": "update", "phase": "written"}},
  "storage_full": {"identity": APP_V5, "gates_erase": ["storage full: 3 MB free, need 32 MB"], "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS},
  "checking": {"busy": True, "state": "running", "action": "check", "log": LOG, "steps": steps([("check", "Check EPS"), ("restart", "Restart EPS")], "check")},
  "check_car_moving": {"state": "failed", "action": "check", "identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "log": LOG,
                       "offers": {"backup": True, "check": True}, "result": {"ok": False, "msg": "", "reason": "moving"}},
  "check_no_speed": {"state": "failed", "action": "check", "identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "log": LOG,
                     "offers": {"backup": True, "check": True}, "result": {"ok": False, "msg": "", "reason": "speed"}},
  "check_failed": {"state": "failed", "action": "check", "identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "log": LOG,
                   "offers": {"backup": True, "check": True}, "result": {"ok": False, "msg": "", "reason": "unknown"}},
  "stock_marked": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True},
                   "journal": {"direction": "restore", "phase": "done", "locked": True, "refused": {"0x30000": 2}}},
  "stock_marked_retry": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True},
                         "journal": {"direction": "restore", "phase": "done", "locked": True, "refused": {"0x30000": 1}}},
  "will_not_erase": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True, "offers": {"restore": True},
                     "journal": {"direction": "restore", "phase": "aborted after erase", "lock_refusal": "later", "stuck": ["0x40000"]}},
  "unfinished_no_backup": {"identity": BOOT, **GATES_OK, "offers": {"resume": False, "restore": False, "no_dump": True}},
  "v6_offered": {"identity": APP_V52, **GATES_OK, **BACKUP, "offers": V6_OFFERS, **car()},
  "v6_offered_low": {"identity": APP_V52, "gates_erase": ["battery 11.21 V, need 11.3 V (charger on)"], "gates_backup": [], **BACKUP,
                     "offers": V6_OFFERS, **car()},
  "v6_offered_unrested": {"identity": APP_V52, **GATES_OK, **BACKUP, "offers": V6_OFFERS, **car(rested=False)},
  "v6_offered_rest_unknown": {"identity": APP_V52, **GATES_OK, **BACKUP, "offers": V6_OFFERS, **car(rested=False, rest="unknown")},
  "v6_offered_engine_on": {"identity": APP_V52, "gates_erase": ["engine running: switch it off, then 4 min"], "gates_backup": [], **BACKUP,
                           "engine": True, "offers": V6_OFFERS, **car(rested=False)},
  "v6_updating": {"busy": True, "state": "running", "action": "update", "pct": 40, "erasing_started": True, "log": LOG, "offers": {},
                  "identity": APP_V52, "steps": steps(flash_steps("update", n_erase=4, n_write=4), "write2", pct=40)},
  "v6_updated": {"state": "done", "action": "update", "op": "update", "log": LOG, "identity": APP_V6, **GATES_OK, **BACKUP,
                 "offers": {"backup": True, "restore": True}},
  "v6_runs": {"identity": APP_V6, **GATES_OK, **BACKUP, "offers": {"backup": True, "restore": True}, **car()},
  "v6_refused_before_erase": {"state": "failed", "action": "update", "log": LOG, "identity": APP_V52, **GATES_OK, **BACKUP, "offers": V6_OFFERS,
                              "result": {"ok": False, "msg": "", "reason": "v6"}, **car()},
  **{f"v6_why_{w}": {"identity": APP_V52, **GATES_OK, **BACKUP, "offers": {**V6_OFFERS, "v6": False, "v6_why": w}, **car()} for w in V6_WHY},
  "unknown_firmware": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "offers": {"backup": True}},
}
