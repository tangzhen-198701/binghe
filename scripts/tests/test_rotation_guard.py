"""Offline checks for the windowless live-test boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import test_rotation_live as live
import app


class RotationGuard(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app, "root", self.directory))
        self.enterContext(patch.object(app, "vision", Mock()))
        self.enterContext(patch.dict("os.environ", LOCALAPPDATA=str(self.directory)))
        self.profile = self.directory / "IceAgeAutoCompanion" / "Chrome" / "Default"
        self.connect = self.enterContext(patch("browser_connection.BrowserConnection"))
        self.connect.return_value.mode = "background"
        self.ready = self.enterContext(patch("web_ready.wait_ready"))
        self.plan = list(app.TASK_OPTIONS.items())
        task = dict(name="贼寇", enabled=True, raid3=True, paid=True, interval=1)
        self.enterContext(patch.object(live, "saved_plan", return_value=(app.load_rules(),task,self.plan)))
        self.enterContext(patch.object(app.logger, "info"))

    def test_missing_profile_never_opens_login(self):
        with self.assertRaisesRegex(RuntimeError, "专用 Chrome"):
            live.run(execute=True)
        self.connect.assert_not_called()

    def test_read_only_stops_before_preparation(self):
        self.profile.mkdir(parents=True)
        with patch.object(app.PlanExecutor, "execute_plan") as execute:
            live.run(execute=False)
        self.connect.assert_called_once_with("background",headless=True)
        self.ready.assert_called_once()
        execute.assert_not_called()
        self.connect.return_value.close.assert_called_once()

    def test_wrong_order_raises_before_game_action(self):
        trace = live.Trace(list(app.TASK_OPTIONS), Mock())
        trace.before_step(1, "每日任务")
        with self.assertRaisesRegex(RuntimeError, "顺序不符"):
            trace.before_step(1, "任务奏报")

    def test_stop_before_second_daily_action(self):
        self.profile.mkdir(parents=True)
        self.enterContext(patch.object(app.PlanExecutor, "daily_session"))
        self.enterContext(patch("extra_tasks.prepare_start"))
        actions = []
        for method, name in zip(("daily","caravan","treasure","beacon"), app.TASK_OPTIONS):
            self.enterContext(patch.object(app.PlanExecutor, method + "_step",
                                           side_effect=lambda *args,n=name,**kwargs: actions.append(n)))
        self.enterContext(patch("runner.cycle", side_effect=lambda *args: actions.append("任务奏报")))
        with patch("runner._wait_between_reports",side_effect=[False,True]) as wait:
            live.run(execute=True)
        self.assertEqual(actions, list(app.TASK_OPTIONS))
        self.assertEqual(wait.call_count, 1)
        self.assertEqual(wait.call_args.args[-1], 60)
        self.connect.return_value.close.assert_called_once()

    def test_login_required_closes_without_executing(self):
        from browser_connection import LoginRequired
        self.profile.mkdir(parents=True)
        self.ready.side_effect = LoginRequired("请登录")
        with patch.object(app.PlanExecutor,"execute_plan") as execute:
            with self.assertRaises(LoginRequired):
                live.run(execute=True)
        execute.assert_not_called()
        self.connect.assert_called_once_with("background",headless=True)
        self.connect.return_value.close.assert_called_once()
