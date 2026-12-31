"""Offline checks for the windowless live-test boundary."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import test_rotation_live as live


original_saved_plan = live.saved_plan


class RotationGuard(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(live, "root", self.directory))
        self.enterContext(patch.object(live, "vision", Mock()))
        self.enterContext(patch.object(live, "chrome_profile", return_value=self.directory / "IceAgeAutoCompanion" / "Chrome"))
        self.profile = self.directory / "IceAgeAutoCompanion" / "Chrome" / "Default"
        self.connect = self.enterContext(patch("browser_connection.BrowserConnection"))
        self.connect.return_value.mode = "background"
        self.ready = self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready"))
        self.plan = list(live.TASK_OPTIONS.items())
        task = dict(name="贼寇", enabled=True, raid3=True, paid=True, interval=1)
        self.enterContext(patch.object(live, "saved_plan", return_value=(live.load_rules(),task,self.plan)))
        self.enterContext(patch.object(live.logger, "info"))

    def test_two_group_run_excludes_arena_and_preserves_child_selection(self):
        import json
        task = dict(name="贼寇", enabled=True, raid3=True, paid=True, interval=1,
                    continuous=True,use_free_slot=True,desktop_plan={
                        name:dict(enabled=True,expanded=True,items=list(items))
                        for name,items in live.TASK_OPTIONS.items()})
        task["desktop_plan"]["每日任务"]["daily_items"] = ["免费招募"]
        path = self.directory / "tasks.json"
        path.write_text(json.dumps([task]),encoding="utf8")
        with patch.object(live,"Reader"):
            policy,_,plan = original_saved_plan(daily_report=True)
        self.assertFalse(policy.repeat_task_plan)
        self.assertEqual(plan,[("每日任务",("每日必做","免费招募")),("任务奏报",())])
        self.assertEqual(json.loads(path.read_text(encoding="utf8")),[task])
        with self.assertRaises(ValueError):
            live.run(execute=True,daily_report=True,include_poll=True)
        self.connect.assert_not_called()

    def test_missing_profile_never_opens_login(self):
        with self.assertRaisesRegex(RuntimeError, "专用 Chrome"):
            live.run(execute=True)
        self.connect.assert_not_called()

    def test_read_only_stops_before_preparation(self):
        self.profile.mkdir(parents=True)
        with patch.object(live.DesktopExecutor, "execute_plan") as execute:
            live.run(execute=False)
        self.connect.assert_called_once_with("background",headless=True)
        self.ready.assert_called_once()
        execute.assert_not_called()
        self.connect.return_value.close.assert_called_once()

    def test_blank_first_frame_refresh_only_before_execution(self):
        from browser_connection import PageLoading
        self.profile.mkdir(parents=True)
        browser = self.connect.return_value
        browser.latest_frame = None
        browser.request.return_value = "画布未就绪"
        self.ready.side_effect = PageLoading("未就绪")
        with patch("game_packs.sgbh.navigation.web_ready.reload_map", side_effect=PageLoading("仍未就绪")) as reload, \
                patch.object(live.DesktopExecutor, "execute_plan") as execute:
            with self.assertRaises(PageLoading):
                live.run(execute=False)
            browser.request.assert_not_called()
            with self.assertRaisesRegex(PageLoading, "仍未就绪"):
                live.run(execute=True)
            browser.latest_frame = ("10:00", object())
            with self.assertRaises(PageLoading):
                live.run(execute=True)
            browser.request.assert_called_once_with("surfaceStatus")
            reload.assert_called_once()
            execute.assert_not_called()

    def test_wrong_order_raises_before_game_action(self):
        trace = live.Trace(list(live.TASK_OPTIONS), Mock())
        trace.before_step(1, "每日任务")
        with self.assertRaisesRegex(RuntimeError, "顺序不符"):
            trace.before_step(1, "任务奏报")

    def test_daily_report_finishes_without_wait_or_second_round(self):
        self.profile.mkdir(parents=True)
        policy, task, _ = live.saved_plan.return_value
        live.saved_plan.return_value = (live.replace(policy, repeat_task_plan=False),task,
                                        [("每日任务", ("每日必做",)),("任务奏报",())])
        self.enterContext(patch.object(live.DesktopExecutor, "daily_session"))
        self.enterContext(patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"))
        actions = []
        self.enterContext(patch.object(live.DesktopExecutor, "daily_step",
                                      side_effect=lambda *a,**k: actions.append(a[2])))
        self.enterContext(patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *a: actions.append("任务奏报")))
        with patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True) as wait:
            live.run(execute=True,daily_report=True)
        self.assertEqual(actions,[("每日必做",),"任务奏报"])
        wait.assert_not_called()
        self.connect.return_value.close.assert_called_once()

    def test_stop_before_second_daily_action(self):
        self.profile.mkdir(parents=True)
        self.enterContext(patch.object(live.DesktopExecutor, "daily_session"))
        self.enterContext(patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"))
        actions = []
        for method, name in zip(("daily","caravan","treasure","beacon"), live.TASK_OPTIONS):
            self.enterContext(patch.object(live.DesktopExecutor, method + "_step",
                                           side_effect=lambda *args,n=name,**kwargs: actions.append(n)))
        self.enterContext(patch("game_packs.sgbh.execution.runner.cycle", side_effect=lambda *args: actions.append("任务奏报")))
        with patch("game_packs.sgbh.execution.runner._wait_between_reports",side_effect=[False,True]) as wait:
            live.run(execute=True)
        self.assertEqual(actions, list(live.TASK_OPTIONS))
        self.assertEqual(wait.call_count, 1)
        self.assertEqual(wait.call_args.args[-1], 60)
        self.connect.return_value.close.assert_called_once()

    def test_login_required_closes_without_executing(self):
        from browser_connection import LoginRequired
        self.profile.mkdir(parents=True)
        self.ready.side_effect = LoginRequired("请登录")
        with patch.object(live.DesktopExecutor,"execute_plan") as execute:
            with self.assertRaises(LoginRequired):
                live.run(execute=True)
        execute.assert_not_called()
        self.connect.assert_called_once_with("background",headless=True)
        self.connect.return_value.close.assert_called_once()

    def test_five_groups_then_single_poll(self):
        self.profile.mkdir(parents=True)
        actions = []
        self.enterContext(patch.object(live.DesktopExecutor, "daily_session"))
        self.enterContext(patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"))
        for method, name in zip(("daily","caravan","treasure","beacon"), live.TASK_OPTIONS):
            self.enterContext(patch.object(live.DesktopExecutor, method + "_step",
                                           side_effect=lambda *args,n=name,**kwargs: actions.append(n)))
        self.enterContext(patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *args: actions.append("任务奏报")))
        self.enterContext(patch.object(live.DesktopExecutor,"polling_step",side_effect=lambda *args: actions.append("轮询任务")))
        with patch("game_packs.sgbh.execution.runner.PollTimer.standalone", lambda timer: timer.callback()):
            live.run(execute=True, include_poll=True)
        self.assertEqual(actions, ["每日任务","商队","烽火台","寻宝","任务奏报","轮询任务"])
        actions.clear()
        with patch("game_packs.sgbh.execution.runner.PollTimer.standalone", lambda timer: timer.callback()):
            live.run(execute=True, include_poll=True, saved_order=True)
        self.assertEqual(actions, [name for name, _ in self.plan] + ["轮询任务"])

    def test_beacon_first_uses_desktop_steps_and_preserves_saved_order(self):
        self.profile.mkdir(parents=True)
        original = self.plan.copy()
        actions = []
        self.enterContext(patch.object(live.DesktopExecutor, "daily_session"))
        self.enterContext(patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"))
        for method, name in zip(("daily","caravan","treasure","beacon"), live.TASK_OPTIONS):
            self.enterContext(patch.object(live.DesktopExecutor, method + "_step",
                                           side_effect=lambda *args,n=name,**kwargs: actions.append(n)))
        self.enterContext(patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *args: actions.append("任务奏报")))
        with patch("game_packs.sgbh.execution.runner._wait_between_reports",side_effect=[False,True]):
            live.run(execute=True, beacon_first=True)
        self.assertEqual(actions, ["烽火台","每日任务","商队","寻宝","任务奏报"])
        self.assertEqual(self.plan, original)
