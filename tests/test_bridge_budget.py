"""Daily budget persistence and account isolation."""
import hashlib
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from ai_bridge import budget

ACCOUNT = hashlib.sha256(b"private@example.com").hexdigest().upper()
OTHER = hashlib.sha256(b"another").hexdigest().upper()


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.patch = patch("ai_bridge.budget.config_root", return_value=self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
        self.day = "2026-12-11"
        budget.wake(self.now)

    def observe(self, remaining=24, role="secondary", has_five_hour=False, reset=None):
        return budget.observe(ACCOUNT, role, has_five_hour, remaining,
                              reset or self.now + timedelta(days=2), self.now)

    def test_pause_acknowledge_override_and_next_day(self):
        row = self.observe()
        self.assertEqual((row["Days"], row["Threshold"], row["Paused"], row["Warn"]), (2, 24, True, True))
        self.assertTrue(budget.acknowledge(ACCOUNT, self.day, self.now))
        self.assertFalse(self.observe(100)["Warn"])
        self.assertTrue(self.observe(None)["Paused"])
        self.assertEqual(self.observe(None)["Remaining"], 24)
        self.assertEqual(self.observe(100)["Threshold"], 24)
        self.assertFalse(budget.state(ACCOUNT, "primary", self.now)["Paused"])
        self.assertTrue(budget.allow_secondary(ACCOUNT, self.day, self.now))
        self.assertFalse(self.observe(0)["Paused"])
        self.assertTrue(budget.state(ACCOUNT, "secondary", self.now + timedelta(days=1))["Override"])
        budget.wake(self.now + timedelta(days=1))
        self.assertFalse(budget.state(ACCOUNT, "secondary", self.now + timedelta(days=1))["Override"])
        self.assertFalse(budget.allow_secondary(ACCOUNT, self.day, self.now + timedelta(days=1)))

    def test_wake_boundary_and_rest(self):
        taipei = timezone(timedelta(hours=8))
        start = datetime(2026, 12, 12, 6, 30, tzinfo=taipei)
        self.assertEqual(budget.wake(start), "2026-12-11")
        self.assertEqual(budget.active_day(start), "2026-12-11")
        self.assertEqual(budget.wake(start, rested=True), "2026-12-12")
        today_reset = start.replace(hour=20)
        self.assertEqual(budget.observe(ACCOUNT, "secondary", False, 12, today_reset, start)["Days"], 0)
        self.assertEqual(budget.observe(ACCOUNT, "secondary", False, 12, today_reset + timedelta(days=1), start)["Days"], 1)
        self.assertEqual(budget.wake(start - timedelta(days=2), rested=True), "2026-12-12")
        next_day = start + timedelta(days=1)
        self.assertEqual(budget.wake(next_day), "2026-12-12")
        self.assertEqual(budget.wake(next_day.replace(hour=8, minute=0)), "2026-12-13")

    def test_fresh_database_stays_previous_day_until_wake(self):
        fresh = self.now + timedelta(days=4)
        self.assertEqual(budget.active_day(fresh), self.day)
        with tempfile.TemporaryDirectory() as directory, patch("ai_bridge.budget.config_root", return_value=Path(directory)):
            self.assertEqual(budget.active_day(fresh), "2026-12-14")
            self.assertEqual(budget.state(ACCOUNT, "secondary", fresh)["Day"], "2026-12-14")
            self.assertEqual(budget.wake(fresh), "2026-12-15")

    def test_rollover_all_accounts_and_pending_wake_reserve(self):
        for account in (ACCOUNT, OTHER):
            self.assertTrue(budget.observe(account, "secondary", False, 12,
                            self.now + timedelta(days=1), self.now)["Paused"])
            self.assertTrue(budget.acknowledge(account, self.day, self.now))
            self.assertTrue(budget.allow_secondary(account, self.day, self.now))
        later = self.now + timedelta(days=5)
        row = budget.observe(OTHER, "secondary", False, 1, later + timedelta(hours=1), later)
        self.assertEqual(row["Day"], self.day)
        self.assertTrue(row["Override"] and row["Acknowledged"])
        self.assertEqual(budget.wake(later), "2026-12-16")
        for account in (ACCOUNT, OTHER):
            row = budget.state(account, "secondary", later)
            self.assertFalse(row["Paused"] or row["Override"] or row["Acknowledged"])
        reset = later + timedelta(hours=1)
        row = budget.observe(ACCOUNT, "secondary", False, 1, reset, later)
        self.assertEqual((row["Days"], row["Threshold"]), (0, 0))
        pending = later + timedelta(days=5)
        row = budget.observe(OTHER, "secondary", False, 12, pending + timedelta(hours=1), pending)
        self.assertEqual((row["Days"], row["Threshold"], row["Paused"]), (1, 12, True))

    def test_concurrent_wake_is_idempotent(self):
        later = self.now + timedelta(days=1)
        with ThreadPoolExecutor(max_workers=8) as pool:
            days = list(pool.map(lambda _: budget.wake(later), range(20)))
        self.assertEqual(set(days), {"2026-12-12"})

    def test_primary_does_not_prepause_secondary(self):
        self.assertTrue(self.observe(role="primary")["Warn"])
        self.assertFalse(budget.state(ACCOUNT, "secondary", self.now)["Paused"])
        self.assertFalse(budget.allow_secondary(ACCOUNT, self.day, self.now))
        self.assertTrue(self.observe(role="secondary")["Paused"])

    def test_invalid_observations_and_identity(self):
        budget.observe("private@example.com", "secondary", False, 0, self.now + timedelta(days=1), self.now)
        self.assertEqual(budget.active_day(self.now), self.day)
        for has_five_hour, remaining, reset in [(True, 0, self.now + timedelta(days=1)),
                                      (None, 0, self.now + timedelta(days=1)),
                                      (False, float("nan"), self.now + timedelta(days=1)),
                                      (False, 0, self.now), (False, 0, self.now + timedelta(days=8)),
                                      (False, 0, "2026-12-12T00:00:00")]:
            self.assertFalse(budget.observe(OTHER, "secondary", has_five_hour, remaining, reset, self.now)["Paused"])
        self.assertFalse(budget.allow_secondary(OTHER, self.day, self.now))

    def test_confirmed_five_hour_window_exempts_and_missing_sample_keeps_pause(self):
        self.assertTrue(self.observe(12)["Paused"])
        self.assertTrue(self.observe(12, has_five_hour=None)["Paused"])
        exempt = self.observe(12, has_five_hour=True)
        self.assertFalse(exempt["Paused"])
        self.assertFalse(exempt["Warn"])
        self.assertFalse(self.observe(12, has_five_hour=None)["Warn"])

    def test_concurrent_updates_and_no_raw_identity(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda i: self.observe(0 if i == 0 else 100), range(20)))
        self.assertTrue(budget.state(ACCOUNT, "secondary", self.now)["Paused"])
        data = (self.root / "budget.sqlite3").read_bytes()
        self.assertNotIn(b"private@example.com", data)
        self.assertIn(ACCOUNT.encode(), data)


if __name__ == "__main__":
    unittest.main()
