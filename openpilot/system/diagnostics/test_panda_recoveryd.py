import unittest

from openpilot.system.diagnostics.panda_recoveryd import HealthSample, RecoveryPolicy


def sample(**overrides) -> HealthSample:
  values = {
    "ignition_on": True,
    "panda_fresh": True,
    "can_fresh": True,
    "bus_fault": False,
    "stopped": True,
    "controls_active": False,
  }
  values.update(overrides)
  return HealthSample(**values)


class TestRecoveryPolicy(unittest.TestCase):
  def test_healthy_never_recovers(self):
    policy = RecoveryPolicy(bad_samples_required=3)
    for now in range(10):
      self.assertFalse(policy.update(float(now), sample())[0])

  def test_requires_repeated_failure(self):
    policy = RecoveryPolicy(bad_samples_required=3, cooldown=0)
    self.assertFalse(policy.update(0, sample(can_fresh=False))[0])
    self.assertFalse(policy.update(1, sample(can_fresh=False))[0])
    recover, reason = policy.update(2, sample(can_fresh=False))
    self.assertTrue(recover)
    self.assertEqual(reason, "CAN stream missing")

  def test_never_recovers_moving_or_active(self):
    for unsafe in (sample(can_fresh=False, stopped=False), sample(can_fresh=False, controls_active=True)):
      policy = RecoveryPolicy(bad_samples_required=1, cooldown=0)
      self.assertFalse(policy.update(0, unsafe)[0])

  def test_recovery_attempts_are_not_limited_by_ignition_cycles(self):
    policy = RecoveryPolicy(bad_samples_required=1, cooldown=0)
    self.assertTrue(policy.update(0, sample(bus_fault=True))[0])
    self.assertTrue(policy.update(1, sample(bus_fault=True))[0])
    policy.update(2, sample(ignition_on=False))
    self.assertTrue(policy.update(3, sample(bus_fault=True))[0])
    self.assertEqual(policy.recoveries, 3)

  def test_healthy_sample_clears_debounce(self):
    policy = RecoveryPolicy(bad_samples_required=2, cooldown=0)
    self.assertFalse(policy.update(0, sample(panda_fresh=False))[0])
    self.assertFalse(policy.update(1, sample())[0])
    self.assertFalse(policy.update(2, sample(panda_fresh=False))[0])


if __name__ == "__main__":
  unittest.main()
