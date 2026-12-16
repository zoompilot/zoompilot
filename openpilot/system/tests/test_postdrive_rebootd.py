import json

from openpilot.system.postdrive_rebootd import MIN_DRIVE_S, OFFROAD_DELAY_S, PostDriveReboot, blocked_reason, oracle_busy


class FakeParams:
  def __init__(self, **values):
    self.values = values

  def get_bool(self, key):
    return bool(self.values.get(key, False))

  def get(self, key):
    return self.values.get(key)


def drive(tracker, start, seconds, step=1.0):
  t = start
  while t < start + seconds:
    assert not tracker.update(True, t)
    t += step
  return t


class TestPostDriveReboot:
  def test_no_reboot_after_boot_without_a_drive(self):
    tr = PostDriveReboot()
    assert not any(tr.update(False, float(t)) for t in range(0, 3 * OFFROAD_DELAY_S))

  def test_reboots_once_offroad_delay_after_a_drive(self):
    tr = PostDriveReboot()
    t = drive(tr, 0.0, 600)
    assert not tr.update(False, t)
    assert not tr.update(False, t + OFFROAD_DELAY_S - 1)
    assert tr.update(False, t + OFFROAD_DELAY_S)

  def test_short_ignition_blip_is_not_a_drive(self):
    tr = PostDriveReboot()
    t = drive(tr, 0.0, MIN_DRIVE_S - 5)
    assert not any(tr.update(False, t + s) for s in range(0, 2 * OFFROAD_DELAY_S))

  def test_going_onroad_again_restarts_the_offroad_timer(self):
    tr = PostDriveReboot()
    t = drive(tr, 0.0, 600)
    assert not tr.update(False, t + 200)          # quick stop
    t = drive(tr, t + 201, 600)                   # second leg
    assert not tr.update(False, t)
    assert not tr.update(False, t + OFFROAD_DELAY_S - 1)
    assert tr.update(False, t + OFFROAD_DELAY_S)


class TestBlockers:
  def test_clear(self, tmp_path):
    assert blocked_reason(FakeParams(), tmp_path / "missing.json") is None

  def test_pending_power_action(self, tmp_path):
    assert blocked_reason(FakeParams(DoShutdown=True), tmp_path / "x") == "DoShutdown already set"

  def test_update_finalizing(self, tmp_path):
    assert blocked_reason(FakeParams(UpdaterState="finalizing update..."), tmp_path / "x") is not None
    assert blocked_reason(FakeParams(UpdaterState="idle"), tmp_path / "x") is None

  def test_oracle_bringup_in_progress(self, tmp_path):
    status = tmp_path / "status.json"
    status.write_text(json.dumps({"state": "running", "monotonic_ns": 1_000_000_000}))
    assert oracle_busy(status, now_ns=2_000_000_000)
    assert blocked_reason(FakeParams(), status, now_ns=2_000_000_000) == "TSS3 signer bringup in progress"
    # a stale "running" status (daemon killed mid-run) must not block forever
    assert not oracle_busy(status, now_ns=1_000_000_000 + 11 * 60 * 1_000_000_000)

  def test_oracle_idle_states(self, tmp_path):
    status = tmp_path / "status.json"
    for state in ("armed", "complete", "error", "stopped"):
      status.write_text(json.dumps({"state": state, "monotonic_ns": 5}))
      assert not oracle_busy(status, now_ns=6)
    status.write_text("not json")
    assert not oracle_busy(status, now_ns=6)
