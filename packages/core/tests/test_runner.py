import threading
import unittest

from game_packs.sgbh.execution.runner import *


class Fake:
    def __init__(self):
        self.actions = []

    def screen(self):
        return 1

    def has(self, im, s, k):
        return True

    def click(self, x, y):
        self.actions.append(x)

    def number(self, im, box):
        return box


class Replay(unittest.TestCase):
    def test_desktop_restart_preserves_pending_without_charging_again_or_accepting_a_changed_row(self):
        from contextlib import closing
        from pathlib import Path
        import sqlite3
        from tempfile import TemporaryDirectory
        from game_packs.sgbh.tasks.report.quest import Quest
        path = Path(self.enterContext(TemporaryDirectory())) / "runs.db"
        goal = Quest(18, 17, 40, "支线任务", "以上")
        first = DesktopRules(path)
        with closing(first.db):
            turn = first.track_report(print, rotating=True)
            with self.assertRaisesRegex(RuntimeError, "未记录"):
                first.reserve("贼寇")
            turn.pending = goal
            first.reserve("贼寇")
            self.assertEqual(first.count("贼寇"), 1)
        second = DesktopRules(path)
        with closing(second.db):
            replay = second.track_report(lambda message: None, rotating=False)
            self.assertEqual(replay.pending, goal)
            with self.assertRaises(sqlite3.IntegrityError):
                second.reserve("贼寇")
            self.assertEqual(second.count("贼寇"), 1)
            replay.pending = goal._replace(source="日常任务")
            with self.assertRaisesRegex(RuntimeError, "变化"):
                second.confirm_dispatch()
            replay.pending = goal
            second.confirm_dispatch()
            self.assertEqual(second.count("贼寇"), 1)
        third = DesktopRules(path)
        with closing(third.db):
            self.assertIsNone(third.track_report(print, rotating=True).pending)

    def test_plan_reuses_rules_and_pending_march_and_waits_between_whole_rounds(self):
        from unittest.mock import Mock, patch
        from game_packs.sgbh.tasks.report.quest import Quest
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        task = {"raid3": True}
        events = []
        pending = Quest(18,17,40,"支线任务")
        def run_round(number, report):
            events.append(number)
            state = report()
            self.assertIs(state.pending, None if number == 1 else pending)
            state.pending = pending
            events.append("next")
        with patch("game_packs.sgbh.execution.runner.cycle", side_effect=lambda *args: events.append("report")) as step:
            run_task_plan(task,self.p,self.p,":memory:",stop,Mock(),run_round,interval=60)
        self.assertEqual(events, [1,"report","next",2,"report","next"])
        self.assertEqual([c.args[0] for c in stop.wait.call_args_list],[60,60])
        first, second = step.call_args_list
        self.assertIs(first.args[3], second.args[3])
        self.assertNotIn("report_turn",task)

    def test_plan_can_finish_after_one_pass_without_polling(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import load_rules, rule_session
        from unittest.mock import Mock
        stop, run_round = Mock(), Mock()
        stop.is_set.return_value = False
        with rule_session(replace(load_rules(), repeat_task_plan=False)):
            run_task_plan({},self.p,self.p,":memory:",stop,Mock(),run_round,interval=60)
        run_round.assert_called_once()
        stop.wait.assert_not_called()

    def test_only_active_web_report_can_claim_after_dispatch_limit(self):
        from unittest.mock import Mock, patch
        rules = Mock()
        phone = Mock(mode="background")
        task = dict(self.tasks[0], name="流寇", paid=True, raid3=True)
        with patch("game_packs.sgbh.tasks.world.rogue.run_rogue") as run:
            rules.reason.return_value = "已达每日上限"
            cycle([task],phone,self.p,rules,self.stop,Mock(),False)
            self.assertTrue(run.call_args.args[0]["rewards_only"])
            self.assertNotIn("rewards_only",task)
            cycle([task],phone,self.p,rules,self.stop,Mock(),True)
            cycle([task],self.p,self.p,rules,self.stop,Mock(),False)
            rules.reason.return_value = "不在执行时段"
            cycle([task],phone,self.p,rules,self.stop,Mock(),False)
            run.assert_called_once()
        rules.reserve.assert_not_called()

    def test_report_keeps_polling_after_a_completed_round_until_stop(self):
        from unittest.mock import Mock, patch
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch("game_packs.sgbh.execution.runner.cycle", return_value=True) as step:
            run_report({}, self.p, self.p, ":memory:", stop, Mock(), preview=False, scan=False, interval=300)
        self.assertEqual(step.call_count, 2)
        self.assertEqual([c.args[0] for c in stop.wait.call_args_list], [300,300])
        stop.set.assert_not_called()

    def setUp(self):
        self.p = Fake()
        self.stop = threading.Event()
        step = dict(
            type="出征",
            id="a",
            button=[2, 0, 4, 4],
            back=[6, 0, 4, 4],
            energy=55,
            cost=10,
        )
        t = dict(
            enabled=True,
            priority=1,
            paid=True,
            keep=50,
            limit=2,
            steps=[step, dict(step, type="完成")],
        )
        self.tasks = [
            dict(t, name=n, keep=k)
            for n, k in zip(["山贼", "贼寇", "烽火台"], [50, 50, 30])
        ]

    def play(self, dry=False):
        rules = Rules(":memory:")
        self.addCleanup(rules.db.close)
        return cycle(
            self.tasks, self.p, self.p, rules, self.stop, lambda x: None, dry, 0
        )

    def test_skip(self):
        self.assertTrue(self.play())
        self.assertEqual(self.p.actions, [8, 8, 4])

    def test_safe(self):
        self.play(True)
        self.p.has = lambda *a: False
        with self.assertRaises(RuntimeError):
            self.play()
        self.stop.set()
        with self.assertRaises(InterruptedError):
            self.play()
        self.assertFalse(self.p.actions)
