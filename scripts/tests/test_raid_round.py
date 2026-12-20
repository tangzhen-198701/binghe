"""Offline checks for the CLI dispatcher. Run from the repository root."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import raid_round


class RaidRoundTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.rules = raid_round.GuardedRules(base / "runs.db")
        self.addCleanup(self.rules.db.close)
        self.tasks = [dict(name="流寇", enabled=True, limit=2)]
        self.vision = self.enterContext(patch.object(raid_round, "Vision"))
        self.enterContext(patch.object(raid_round, "BrowserConnection"))
        self.enterContext(patch.object(raid_round, "WebRound"))
        self.enterContext(patch.object(raid_round.threading, "Thread"))
        event = self.enterContext(patch.object(raid_round.threading, "Event")).return_value
        event.wait.return_value = event.is_set.return_value = False
        self.cycle = self.enterContext(patch.object(raid_round, "cycle"))

    def test_idle_web_round_does_not_require_a_marker(self):
        self.cycle.return_value = True
        self.assertEqual(raid_round.run_round(self.tasks, self.rules, True), 0)
        self.assertFalse(self.rules.marker.exists())

    def test_web_must_confirm_each_dispatch(self):
        self.rules.reserve("流寇")
        with self.assertRaises(RuntimeError):
            self.rules.reserve("流寇")
        self.rules.confirm_dispatch()
        self.rules.reserve("流寇")
        self.rules.confirm_dispatch()
        self.assertEqual(self.rules.count("流寇"), 2)
        self.assertFalse(self.rules.marker.exists())

    def test_cycle_success_alone_does_not_clear_unconfirmed_web_dispatch(self):
        def unverified(*args):
            self.rules.reserve("流寇")
            return True
        self.cycle.side_effect = unverified
        self.assertEqual(raid_round.run_round(self.tasks, self.rules, True), 2)
        self.assertTrue(self.rules.marker.exists())
        self.assertEqual(raid_round.run_round(self.tasks, self.rules, True), 2)
        self.cycle.assert_called_once()

    def test_changed_marker_never_cleared(self):
        self.rules.reserve("流寇")
        self.rules.marker.write_text("other")
        with self.assertRaises(RuntimeError):
            self.rules.confirm_dispatch()
        self.assertEqual(self.rules.marker.read_text(), "other")

    def test_foreground_success_clears_its_single_dispatch(self):
        def returned(*args):
            self.rules.reserve("流寇")
            return True
        self.cycle.side_effect = returned
        self.assertEqual(raid_round.run_round(self.tasks, self.rules, False), 0)
        self.assertFalse(self.rules.marker.exists())

    def test_idle_hours_and_daily_limit_poll_only_on_web(self):
        for reason in ("不在执行时段", "已达每日上限"):
            with patch.object(self.rules, "reason", return_value=reason):
                self.assertEqual(raid_round.run_round(self.tasks, self.rules, True), 0)
                self.assertEqual(raid_round.run_round(self.tasks, self.rules, False), 2)
        self.vision.assert_not_called()
        self.cycle.assert_not_called()

    def test_daily_limit_still_allows_web_report_to_collect_rewards(self):
        self.tasks[0]["raid3"] = True
        with patch.object(self.rules, "reason",return_value="已达每日上限"):
            self.assertEqual(raid_round.run_round(self.tasks,self.rules,True),0)
        self.cycle.assert_called_once()
        self.assertFalse(self.rules.marker.exists())
