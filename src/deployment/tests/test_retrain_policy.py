"""Tests for retrain_policy.decide, the detector's new-data check (policy: model_thresholds.json)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import retrain_policy  # noqa: E402

DAY = retrain_policy.DAY
NOW = 1_800_000_000
POLICY = retrain_policy.load_policy()
TRAINED = {
    "inat_photos": 10_000,
    "trained_at": NOW - 60 * DAY,
    "inat_images": "gs://poisson-app/inaturalist/x",
}


class DecideTest(unittest.TestCase):
    def test_policy_values(self):
        self.assertEqual(POLICY["min_new_data"], 0.2)
        self.assertEqual(POLICY["min_days_between"], 30)

    def test_enough_new_data_and_old_enough_retrains(self):
        retrain, reason = retrain_policy.decide(TRAINED, 12_000, NOW, POLICY)
        self.assertTrue(retrain, reason)

    def test_not_enough_new_data(self):
        retrain, reason = retrain_policy.decide(TRAINED, 11_999, NOW, POLICY)
        self.assertFalse(retrain)
        self.assertIn("+20%", reason)  # 19.99% rounds to 20% in the message, but stays under the policy

    def test_too_recent(self):
        recent = {**TRAINED, "trained_at": NOW - 10 * DAY}
        retrain, reason = retrain_policy.decide(recent, 20_000, NOW, POLICY)
        self.assertFalse(retrain)
        self.assertIn("under 30 days old", reason)

    def test_no_data_json_never_retrains_automatically(self):
        for trained in (None, {}, {"inat_photos": 0, "trained_at": NOW}):
            retrain, reason = retrain_policy.decide(trained, 50_000, NOW, POLICY)
            self.assertFalse(retrain)
            self.assertIn("by hand", reason)


if __name__ == "__main__":
    unittest.main()
