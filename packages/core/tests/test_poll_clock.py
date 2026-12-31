import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from game_packs.sgbh.tasks.city import healing
from game_packs.sgbh.execution import poll_clock
from game_packs.sgbh.execution import polling
from game_packs.sgbh.tasks.city import resident_work
from game_packs.sgbh.tasks.daily.daily import Pause
from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, HEAL_POLL, WORK_POLL, current_rules
from game_packs.sgbh.execution.round_audit import verdict


class PollClockTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = 1_800_000_000
        self.messages = []
        clock = Mock()
        clock.time.side_effect = lambda: self.now
        self.enterContext(patch.object(poll_clock, "time", clock))
        self.enterContext(patch.object(polling, "time", clock))
        self.config = dict(items=[HEAL_POLL, WORK_POLL], order=BUILDING_ORDER, alliance=False)
        self.city = Mock()
        self.enterContext(patch.multiple(polling, queue_map=lambda *_:"城内", _collapse=lambda *_:None,
                                         welcome=lambda *_:False, gift_result=lambda *_:None,
                                         dismiss=Mock(), return_to_town=self.city))

    def account(self, key):
        directory = self.root / key / "daily"
        directory.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(directory / "history.db", isolation_level=None)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE IF NOT EXISTS actions(day TEXT,kind TEXT,state TEXT)")
        d = Mock(db=db, day="2026-12-29")
        d.report.side_effect = lambda *args: self.messages.append(" ".join(map(str, args)))
        return d

    def poll(self, d, *items):
        config = dict(self.config, items=items) if items else self.config
        polling.run_poll(d, config, ":memory:", Mock())

    def test_independent_accounts_restart_boundary_and_no_catch_up(self):
        calls = []
        def work(d, checked):
            calls.append("work")
            self.now += 120
            checked()
        def heal(d, task, checked):
            calls.append("heal")
            checked()
        start = self.now
        with patch.multiple(polling, run_resident_work=work, run_healing=heal):
            a = self.account("A")
            self.poll(a)
            a.db.close()
            self.now = start + 1800
            self.poll(self.account("B"))
            self.assertEqual(calls, ["work", "heal"]*2)
            self.now = start + 3599
            a = self.account("A")
            self.city.reset_mock()
            self.poll(a)
            self.city.assert_not_called()
            a.frame.assert_not_called()
            self.assertIn("剩余 00:00:01", self.messages[-3])
            self.assertIn("剩余 00:02:01", self.messages[-2])
            self.assertEqual(verdict([self.messages[-3]])[0], "跳过")
            self.now += 1
            self.poll(a, HEAL_POLL)
            self.city.assert_not_called()
            self.poll(a)  # Healing becomes due while the work check is running.
            self.assertEqual(calls, ["work", "heal"]*3)
            self.now += 86400
            self.poll(a)
            self.poll(a)
            self.assertEqual(calls, ["work", "heal"]*4)

    def test_no_badge_empty_and_running_count_as_checks(self):
        for state in ("empty", "running"):
            d = self.account(state)
            with patch.multiple(resident_work, queue_map=lambda *_:"城内", entry=lambda _:None), \
                    patch.multiple(healing, open_hospital=lambda *_:True, stable=lambda *_:(state,),
                                   queue_map=lambda *_:"城内"):
                self.poll(d)
                d.tap.assert_not_called()
                self.city.reset_mock()
                self.poll(d)
                self.city.assert_not_called()

    def test_unreadable_before_submission_can_retry(self):
        d = self.account("A")
        with patch.object(polling, "run_resident_work", side_effect=Pause("页面不稳定")) as work, \
                patch.multiple(healing, open_hospital=lambda *_:True, queue_map=lambda *_:"城内"), \
                patch.object(healing, "stable", side_effect=[("blocked",), ("ordinary",10,(1,2),"01:00",None)]):
            self.poll(d)
            self.poll(d)
            self.assertEqual(work.call_count, 2)
            self.assertEqual(self.city.call_count, 4)
            d.tap.assert_not_called()
            self.assertIsNone(poll_clock.waiting(d.db, HEAL_POLL, 3600, self.now))

    def test_unconfirmed_heal_or_interrupted_submission_is_not_replayed(self):
        d = self.account("A")
        with patch.multiple(healing, open_hospital=lambda *_:True, queue_map=lambda *_:"城内"), \
                patch.object(healing, "stable", side_effect=[("ready",10,(238,818)), None]), \
                patch("infrastructure.frame_diagnostics.failure"):
            d.has_pending.return_value = False
            self.poll(d, HEAL_POLL)
            self.poll(d, HEAL_POLL)
            d.tap.assert_called_once()
            d.confirm.assert_not_called()
        def interrupted(d, checked):
            checked()
            raise InterruptedError
        with patch.object(polling, "run_resident_work", side_effect=interrupted) as work:
            with self.assertRaises(InterruptedError):
                self.poll(d, WORK_POLL)
            d.db.close()
            self.poll(self.account("A"))
            work.assert_called_once()

    def test_read_only_preflight_only_skips_fully_waiting_poll_only_turns(self):
        policy = current_rules()
        job = dict(preview=False, task=None, plan=[], polling=self.config)
        def skip(key="A", **options):
            return poll_clock.skip_browser(job | options, self.root / key, policy, self.messages.append)
        self.assertFalse(skip())
        self.assertFalse((self.root / "A").exists())
        d = self.account("A")
        self.assertFalse(skip())
        poll_clock.run_check(d, WORK_POLL, 3600, lambda checked: checked())
        self.assertFalse(skip())
        self.assertTrue(skip(polling=dict(self.config, items=[WORK_POLL])))
        poll_clock.run_check(d, HEAL_POLL, 3600, lambda checked: checked())
        self.assertTrue(skip())
        self.assertFalse(skip("B"))
        for change in (dict(plan=[("每日任务", [])]), dict(preview=True), dict(hero_scan=True),
                       dict(polling=dict(self.config, alliance=True)),
                       dict(polling=dict(self.config, items=[WORK_POLL, "空闲建造"]))):
            self.assertFalse(skip(**change))
        self.now += 3600
        self.assertFalse(skip())

    def test_time_rollback_or_invalid_record_never_authorizes_submission(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE poll_checks(task TEXT, started REAL)")
            for value in ("bad", -1, self.now+1):
                db.execute("DELETE FROM poll_checks")
                db.execute("INSERT INTO poll_checks VALUES(?,?)", (WORK_POLL, value))
                self.assertIn("时间异常", poll_clock.waiting(db, WORK_POLL, 3600, self.now))
