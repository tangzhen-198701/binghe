import gc
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import app
import numpy as np


class Workflow(unittest.TestCase):
    def setUp(self):
        # Release Tk cycles from earlier test cases here, before a worker can collect them.
        gc.collect()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for field, value in dict(
            logger=MagicMock(),  # Simulated failures must not appear in the live assistant log.
            file=Path(temp.name) / "tasks.json",
            vision=app.Vision(temp.name),
            root=Path(temp.name),
            BrowserWindow=MagicMock(),
            select=MagicMock(return_value=[0, 0, 16, 16]),
        ).items():
            change = patch.object(app, field, value)
            change.start()
            self.addCleanup(change.stop)
        self.win = app.Tk()
        self.win.withdraw()
        self.addCleanup(self.win.destroy)
        self.ui = app.App(self.win)
        self.ui.connect()
        self.ui.phone.screen.return_value = np.random.default_rng(1).integers(
            0, 255, (32, 32, 3), dtype=np.uint8
        )

    def test_daily_children_defaults_persistence_and_master(self):
        from game_packs.sgbh.policies.gameplay import DAILY_ITEMS
        from sgbh_ui.task_board import TaskBoard
        board = self.ui.board
        self.assertEqual(tuple(board.daily_checks), DAILY_ITEMS)
        self.assertTrue(set(DAILY_ITEMS) <= set(dict(board.selected())["每日任务"]))
        board.daily_checks["科研加速"].invoke()
        saved = board.snapshot()
        restored = TaskBoard(self.win, saved, board.order, lambda: None)
        self.assertNotIn("科研加速", dict(restored.selected())["每日任务"])
        restored.options["每日任务"]["每日必做"].invoke()
        self.assertEqual(dict(restored.selected())["每日任务"], ("演武场",))
        self.assertTrue(restored.daily_checks["七擒孟获"].instate(["disabled"]))
        restored.options["每日任务"]["每日必做"].invoke()
        for box in restored.daily_checks.values():
            if box.instate(["selected"]):
                box.invoke()
        self.assertEqual(dict(restored.selected())["每日任务"], ("演武场",))

    def test_maximize_probe_reads_ten_frames_and_detects_resize(self):
        a = self.ui
        browser = MagicMock()
        view = dict(state="maximized", viewWidth=2566, viewHeight=1447, resizeCount=2)
        a.stop.clear()
        with patch.object(a, "run_web", side_effect=lambda name, fn: fn(browser)), patch.object(
            a.stop, "wait", return_value=False
        ):
            browser.request.side_effect = [True, view, view]
            a.check_maximized()
            self.assertEqual(browser.method_calls, [
                call.request("maximizeGame"), call.request("viewStatus"),
                *[call.screen(game_only=True)] * 10, call.request("viewStatus")
            ])
            browser.request.side_effect = [True, view, dict(view, resizeCount=3)]
            with self.assertRaises(app.PageLoading):
                a.check_maximized()

    def wait(self):
        a = self.ui
        for _ in range(800):
            a.poll()
            if not a.running:
                return
            time.sleep(0.01)
        self.fail("worker timeout")

    def choose(self,*names):
        controls = dict(self.ui.board.checks, 轮询任务=self.ui.board.poll.enabled)
        for key,control in controls.items():
            if control.instate(["selected"]) != (key in names):
                control.invoke()

    def test_alliance_migration_and_explicit_stop(self):
        from game_packs.sgbh.policies.gameplay import ALLIANCE_OPTIONS, BUILDING_ORDER
        from sgbh_ui.task_board import plan_rows
        from sgbh_ui.poll_board import poll_options
        board = self.ui.board
        poll = board.poll
        self.assertEqual(list(board.options["每日任务"]), ["演武场","每日必做"])
        self.assertTrue(poll.alliance_open)
        self.assertTrue(all(k in poll.selection()["items"] for k in ALLIANCE_OPTIONS))
        saved = board.snapshot()
        saved["每日任务"].update(items=["演武场","领取同盟礼物"],alliance_configured=True)
        migrated = poll_options(None, saved, BUILDING_ORDER)
        self.assertEqual(set(migrated["items"]).intersection(ALLIANCE_OPTIONS), {"领取同盟礼物"})
        self.assertEqual(plan_rows(saved, board.order)["每日任务"][2], ["演武场"])
        self.choose("轮询任务")
        self.assertEqual(board.selected(), [])
        poll.order.reverse()
        poll.options["自动同盟战争"].invoke()
        poll.subtoggle.invoke()
        other = app.App(self.win).board.poll
        self.assertEqual(other.snapshot(), poll.snapshot())
        self.assertFalse(other.alliance_open)
        self.assertNotIn("自动同盟战争", other.selection()["items"])
        self.assertTrue(other.selection()["alliance"])
        poll.alliance.invoke()
        self.assertFalse(poll.selection()["alliance"])
        self.assertFalse(set(poll.selection()["items"]).intersection(ALLIANCE_OPTIONS))

    def test_campaign_migrates_once_and_is_independent_of_alliance(self):
        from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, CAMPAIGN_POLL
        from sgbh_ui.poll_board import poll_options
        poll = self.ui.board.poll
        poll.alliance.invoke()
        self.assertIn(CAMPAIGN_POLL, poll.selection()["items"])
        poll.options[CAMPAIGN_POLL].invoke()
        saved = poll.snapshot()
        self.assertNotIn(CAMPAIGN_POLL, app.App(self.win).board.poll.selection()["items"])
        saved.pop("campaign_configured")
        self.assertIn(CAMPAIGN_POLL, poll_options(saved, None, BUILDING_ORDER)["items"])

    def test_march_gift_migrates_once_and_respects_selection(self):
        from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, MARCH_POLL
        from sgbh_ui.poll_board import poll_options
        poll = self.ui.board.poll
        self.assertIn(MARCH_POLL, poll.selection()["items"])
        poll.options[MARCH_POLL].invoke()
        saved = poll.snapshot()
        self.assertNotIn(MARCH_POLL, app.App(self.win).board.poll.selection()["items"])
        saved.pop("march_configured")
        self.assertIn(MARCH_POLL, poll_options(saved, None, BUILDING_ORDER)["items"])
        active = []
        with patch.object(self.ui, "_execute_plan", side_effect=lambda *a,**kw:
                          active.append(app.current_rules().march_gift)):
            for items in ([], [MARCH_POLL]):
                self.ui.execute_plan(self.ui.phone, [], None, 60, polling=dict(items=items))
        self.assertEqual(active, [False, True])

    def test_free_healing_persists_independently(self):
        from game_packs.sgbh.policies.gameplay import HEAL_POLL
        poll = self.ui.board.poll
        poll.alliance.invoke()
        self.assertEqual(poll.selection()["items"][-1], HEAL_POLL)
        poll.options[HEAL_POLL].invoke()
        self.assertNotIn(HEAL_POLL, app.App(self.win).board.poll.selection()["items"])

    def test_resident_work_independent_of_gifts_and_alliance(self):
        from game_packs.sgbh.policies.gameplay import WORK_POLL
        poll = self.ui.board.poll
        poll.alliance.invoke()
        poll.options["居民献礼"].invoke()
        self.assertIn(WORK_POLL, poll.selection()["items"])
        poll.options[WORK_POLL].invoke()
        self.assertNotIn(WORK_POLL, app.App(self.win).board.poll.selection()["items"])

    def test_nobility_poll_defaults_on_and_remembers_opt_out_without_alliance(self):
        from game_packs.sgbh.policies.gameplay import NOBILITY_POLL
        poll = self.ui.board.poll
        self.assertIn(NOBILITY_POLL, poll.selection()["items"])
        poll.alliance.invoke()
        self.assertIn(NOBILITY_POLL, app.App(self.win).board.poll.selection()["items"])
        poll.options[NOBILITY_POLL].invoke()
        self.assertNotIn(NOBILITY_POLL, app.App(self.win).board.poll.selection()["items"])
        poll.options[NOBILITY_POLL].invoke()
        self.assertIn(NOBILITY_POLL, app.App(self.win).board.poll.selection()["items"])

    def test_mail_poll_defaults_off_and_persists_independently(self):
        from game_packs.sgbh.policies.gameplay import MAIL_POLL
        poll = self.ui.board.poll
        self.assertNotIn(MAIL_POLL, poll.selection()["items"])
        poll.alliance.invoke()
        self.assertTrue(poll.options[MAIL_POLL].instate(["!disabled"]))
        poll.options[MAIL_POLL].invoke()
        self.assertIn(MAIL_POLL, poll.selection()["items"])
        other = app.App(self.win).board.poll
        self.assertIn(MAIL_POLL, other.selection()["items"])
        other.options[MAIL_POLL].invoke()
        self.assertNotIn(MAIL_POLL, app.App(self.win).board.poll.selection()["items"])

    def test_poll_recruit_saved_choice_and_upgrade(self):
        from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, RECRUIT_POLL
        from sgbh_ui.poll_board import poll_options
        poll = self.ui.board.poll
        self.assertIn(RECRUIT_POLL,poll.selection()["items"])
        poll.options[RECRUIT_POLL].invoke()
        saved = poll.snapshot()
        self.assertNotIn(RECRUIT_POLL,poll_options(saved,None,BUILDING_ORDER)["items"])
        saved.pop("recruit_configured")
        self.assertIn(RECRUIT_POLL,poll_options(saved,None,BUILDING_ORDER)["items"])

    def test_only_polling_runs_immediately_and_never_during_preview(self):
        self.choose("轮询任务")
        a = self.ui
        def visit(browser, config):
            self.assertTrue(config["alliance"])
            self.assertIn("空闲研究", config["items"])
            a.stop.set()
        with patch("app.messagebox.askyesno",return_value=True), patch.object(a,"polling_step",side_effect=visit) as run:
            a.run(True)
            self.wait()
            run.assert_not_called()
            a.run(False)
            self.wait()
            run.assert_called_once()

    def test_normal_tasks_do_not_trigger_timed_shortcuts(self):
        policy = app.current_rules()
        observed = []
        with patch.object(self.ui, "daily_step", side_effect=lambda *args, **kw:
                          observed.append((app.current_rules().home_help, app.current_rules().home_gift))):
            self.ui.execute_plan(self.ui.phone, [("每日任务", ("每日必做",))], None, 60, dry=True)
        self.assertEqual(observed, [(False, False)])
        self.assertEqual(app.current_rules(), policy)

    def test_drag_toggle_and_persist(self):
        self.win.deiconify()
        self.win.update()
        board = self.ui.board
        self.assertEqual([name for name,_ in board.selected()],list(app.TASK_OPTIONS))
        self.assertEqual(len(board.arrows),3)
        before = board.selected()
        board.arrows["每日任务"].invoke()
        self.assertEqual(board.selected(),before)
        board.options["商队"]["他人商队"].invoke()
        self.win.update()
        grip = board.grips["烽火台"]
        dest = board.grips["每日任务"].winfo_rooty()-grip.winfo_rooty()+5
        for event,y in (("<ButtonPress-1>",5),("<B1-Motion>",dest),("<ButtonRelease-1>",dest)):
            grip.event_generate(event,x=6,y=y)
            self.win.update()
        self.assertEqual(board.order[0],"烽火台")
        self.assertEqual(dict(board.selected())["商队"],("我的商队","同盟商队"))
        other = app.App(self.win)
        self.assertEqual(other.board.snapshot(),board.snapshot())
        self.assertEqual(other.board.order,board.order)
        self.assertFalse(other.board.details["每日任务"].winfo_manager())

    def test_default_plan_and_reordered_report_repeat_from_the_first_selected_group(self):
        a = self.ui
        calls = []
        for key,name in zip(("daily","caravan","treasure","beacon"),app.TASK_OPTIONS):
            self.enterContext(patch.object(a,key+"_step",side_effect=lambda *args,n=name,**kwargs:calls.append(n)))
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno",return_value=True), \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",side_effect=[False,True,False,True]) as wait, \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *args:calls.append("任务奏报")):
            a.run(False)
            self.wait()
            self.assertEqual(calls,list(app.TASK_OPTIONS)*2)
            self.assertIn("第 2 轮 · 每日任务",a.log.get("1.0","end"))
            self.assertEqual(wait.call_args.args[-1],60)
            calls.clear()
            a.board.move("任务奏报",-4)
            a.run(False)
            self.wait()
            self.assertEqual(calls,["任务奏报",*list(app.TASK_OPTIONS)[:-1]]*2)

    def test_pending_report_yields_to_later_groups_and_revisits_only_selected_children(self):
        from game_packs.sgbh.tasks.daily.daily import Pause
        from game_packs.sgbh.tasks.report.quest import Quest
        a = self.ui
        self.choose("每日任务","商队","任务奏报","寻宝")
        a.board.move("任务奏报",-2)
        a.board.options["寻宝"]["盟友宝藏"].invoke()
        events = []
        def cart(*args):
            events.append("商队")
            if events.count("商队") == 1:
                raise Pause("未确认对决布阵页")
        def cycle(tasks,*args):
            turn = tasks[0]["report_turn"]
            events.append("核实" if turn.pending else "出征")
            turn.pending = Quest(18,17,40,"支线任务")
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno",return_value=True), \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",side_effect=[False,True]), \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=cycle), patch.object(a,"restore_map") as restore, \
                patch.object(a,"daily_step",side_effect=lambda *_,**kw:events.append("每日")), \
                patch.object(a,"caravan_step",side_effect=cart), patch.object(a,"beacon_step") as beacon, \
                patch.object(a,"treasure_step",side_effect=lambda browser,preview,items:events.extend(items)):
            a.run(False)
            self.wait()
        self.assertEqual(events,["每日","商队","出征","个人宝藏","每日","商队","核实","个人宝藏"])
        self.assertEqual(restore.call_count,3)
        beacon.assert_not_called()

    def test_dispatch_recovery_precedes_daily_even_if_treasure_disabled(self):
        a = self.ui
        self.choose("每日任务")
        a.phone.mode = "background"
        steps = []
        with patch("app.messagebox.askyesno",return_value=True), \
                patch("game_packs.sgbh.execution.plan_executor.Daily"),patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start",side_effect=lambda d:steps.append("返回")), \
                patch.object(a,"daily_step",side_effect=lambda *args,**kw:steps.append("每日")):
            a.run(False)
            self.wait()
            self.assertEqual(steps,["返回","每日"])
            a.run(True)
            self.wait()
            self.assertEqual(steps,["返回","每日","每日"])

    def test_start_replays_beacon_reward_and_map_before_report(self):
        from game_packs.sgbh.tasks.beacon.beacon import sample
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.daily.daily import Daily
        from unittest.mock import Mock
        self.choose("烽火台","任务奏报")
        a = self.ui
        city = reference("raid35").copy()
        city[710:774,259:320] = 0
        def canvas(*tiles):
            image = np.zeros_like(city)
            for name,x,y in tiles:
                tile = sample(name)
                h,w = tile.shape[:2]
                top,left = y-h//2,x-w//2
                image[top:top+h,left:left+w] = tile
            return image
        base = [("title",238,17),("back",66,802)]
        stages = [city,canvas(*base,("check",224,195)),
                  canvas(("rewards",238,160),("continue",238,780)),
                  canvas(*base,("refresh",191,419)),city]
        taps = []
        class Playback(Daily):
            def __init__(self, browser, reader, **kwargs):
                super().__init__(browser,reader,**kwargs)
            def frame(self, delay=0):
                self.ensure_active()
                self.last = stages[len(taps)]
                return self.last
            def _click(self,x,y):
                taps.append((x,y))
        a.phone.mode = "background"
        with patch("app.vision.preflight"),patch("app.messagebox.askyesno",return_value=True), \
                patch("game_packs.sgbh.execution.plan_executor.Daily",Playback),patch("game_packs.sgbh.execution.plan_executor.Reader",return_value=Mock()), \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *args:taps.append("奏报")):
            a.run(False)
            self.wait()
        self.assertEqual(taps,[(30,628),(208,215),(238,780),(66,802),"奏报"])
        self.assertIn("已确认返回地图",a.log.get("1.0","end"))

    def test_beacon_last_returns_to_map_without_an_extra_report(self):
        self.choose("烽火台","任务奏报")
        a = self.ui
        a.board.move("任务奏报",-1)
        calls = []
        with patch("app.vision.preflight"),patch("app.messagebox.askyesno",return_value=True), \
                patch("game_packs.sgbh.execution.plan_executor.Daily"),patch("game_packs.sgbh.tasks.beacon.beacon.run_beacon",side_effect=lambda *_:calls.append("烽火台")), \
                patch("game_packs.sgbh.tasks.beacon.beacon.leave_board",side_effect=lambda *_:calls.append("返回")), \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *_:calls.append("奏报")):
            a.run(False)
            self.wait()
        self.assertEqual(calls,["奏报","烽火台","返回"])

    def test_beacon_capture_timeout_hands_off_without_repeating_input(self):
        from browser_connection import PageLoading
        self.choose("烽火台","任务奏报")
        a = self.ui
        with patch("app.vision.preflight"),patch("app.messagebox.askyesno",return_value=True), \
                patch.object(a,"beacon_step",side_effect=PageLoading("网页截图超时")) as beacon, \
                patch.object(a,"restore_map") as restore, \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle",return_value=None) as report:
            a.run(False)
            self.wait()
            beacon.assert_called_once()
            restore.assert_called_once()
            report.assert_called_once()

    def test_daily_capture_timeout_recovers_once_and_continues_remaining_groups(self):
        a = self.ui
        a.phone.mode = "background"
        order = []
        def search(*args, **kwargs):
            order.append("每日任务")
            raise app.CaptureTimeout("网页截图超时，等待页面就绪")
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"), patch.object(a,"daily_step", side_effect=search), \
                patch.object(a,"caravan_step", side_effect=lambda *args: order.append("商队")), \
                patch.object(a,"treasure_step", side_effect=lambda *args: order.append("寻宝")), \
                patch.object(a,"beacon_step", side_effect=lambda *args, **kw: order.append("烽火台")), \
                patch("game_packs.sgbh.navigation.web_ready.reload_map", side_effect=lambda *args: order.append("刷新")), \
                patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda *args: order.append("任务奏报")):
            a.run(False)
            self.wait()
        self.assertEqual(order,["每日任务","刷新","商队","寻宝","烽火台","任务奏报"])
        self.assertIn("本轮暂缓",a.log.get("1.0","end"))

    def test_gift_decision_keeps_dialog_open_and_stops_next_group(self):
        from game_packs.sgbh.tasks.daily.daily import ManualDecision
        a = self.ui
        plan = [("商队",("同盟商队",)),("寻宝",())]
        with patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"), patch.object(a,"restore_map") as restore, \
                patch.object(a,"caravan_step",side_effect=ManualDecision("送礼后等待玩家决定")), \
                patch.object(a,"treasure_step") as treasure:
            with self.assertRaises(ManualDecision):
                a.execute_plan(a.phone,plan,None,0)
        restore.assert_not_called()
        treasure.assert_not_called()

    def test_interrupted_daily_panel_does_not_cancel_subsequent_groups(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry, IncompleteReport
        a = self.ui
        a.phone.mode = "background"
        plan = [("每日任务",("每日必做",)),("商队",("我的商队",))]
        for error in (IncompleteReport("日常任务已扫描16屏，仍未确认到底，暂停"), ReportRetry("任务面板未就绪"),app.PageLoading("游戏画布未就绪或被遮挡，等待页面就绪")):
            with patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"), patch.object(a,"daily_step",side_effect=error) as step, \
                    patch.object(a,"restore_map") as restore,patch("game_packs.sgbh.navigation.web_ready.wait_ready") as wait, \
                    patch.object(a,"caravan_step") as caravan:
                a.execute_plan(a.phone,plan,None,0)
            step.assert_called_once()
            restore.assert_called_once()
            caravan.assert_called_once()
            self.assertEqual(wait.called,isinstance(error,app.PageLoading))

    def test_timeout_after_refresh_only_waits_for_a_verified_map(self):
        a = self.ui
        with patch.object(a.stop, "wait", return_value=False), \
                patch("game_packs.sgbh.navigation.web_ready.reload_map", side_effect=app.CaptureTimeout()) as reload, \
                patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=[app.CaptureTimeout(), True]) as wait:
            a.restore_map(a.phone, capture_timeout=True)
        reload.assert_called_once()
        self.assertEqual(wait.call_count, 2)

    def test_preview_and_login_errors_never_trigger_a_refresh(self):
        a = self.ui
        a.phone.mode = "background"
        plan = [("每日任务",("每日必做",)),("商队",("我的商队",))]
        for dry, error in ((True,app.CaptureTimeout()), (False,app.LoginRequired()),
                           (False,app.PageLoading("页面被遮挡"))):
            with patch("game_packs.sgbh.tasks.treasure.extra_tasks.prepare_start"), patch.object(a,"daily_step",side_effect=error), \
                    patch.object(a,"restore_map") as restore, self.assertRaises(type(error)):
                a.execute_plan(a.phone,plan,None,0,dry=dry)
            restore.assert_not_called()

    def test_failed_daily_checks_map_and_still_reaches_beacon(self):
        from game_packs.sgbh.tasks.daily.daily import Pause
        self.choose("每日任务","烽火台")
        a = self.ui
        with patch("app.messagebox.askyesno",return_value=True), \
                patch.object(a,"daily_step",side_effect=Pause("未确认每日必做入口")), \
                patch.object(a,"restore_map") as restore, patch.object(a,"beacon_step") as beacon:
            a.run(False)
            self.wait()
            restore.assert_called_once_with(a.phone)
            beacon.assert_called_once()
            beacon.reset_mock()
            a.daily_step.side_effect=Pause("账号在其他地方登录，停止")
            a.run(False)
            self.wait()
            beacon.assert_not_called()

    def test_bad_gameplay_file_stops_before_automation(self):
        a = self.ui
        path = app.root / "invalid.json"
        path.write_text('{"version":false}', encoding="utf8")
        self.choose("烽火台")
        with patch("game_packs.sgbh.policies.gameplay.RULES_PATH", path):
            a.run(False)
        self.assertFalse(a.running)
        a.poll()
        self.assertIn("invalid.json", a.log.get("1.0", "end"))
        a.phone.click.assert_not_called()

    def test_show_rules_explains_cultivation_without_tapping(self):
        a = self.ui
        a.show_rules()
        a.poll()
        self.assertIn(app.load_preferences().summary(), a.log.get("1.0", "end"))
        a.phone.click.assert_not_called()

    def test_legacy_speed_reserve_displays_and_enforces_the_floor(self):
        a = self.ui
        a.task()["speed_reserve"] = 200
        a.show()
        field = a.fields["speed_reserve"]
        self.assertEqual(field.get(), "3100")
        field.delete(0, "end")
        field.insert(0, "499")
        with self.assertRaisesRegex(ValueError, "500"):
            a.commit()
        a.phone.click.assert_not_called()

    def test_report_refill_setting(self):
        a = self.ui
        self.assertTrue(a.build_refill.instate(["selected", "!disabled"]))
        a.build_refill.invoke()
        a.commit()
        self.assertIs(a.task()["build_refill"], False)
        a.board.checks["任务奏报"].invoke()
        self.assertFalse(a.task()["enabled"])
        self.assertIs(a.task()["build_refill"],False)
        a.phone.click.assert_not_called()

    def test_combined_run_respects_higher_personal_reserves_from_first_action(self):
        from game_packs.sgbh.policies.gameplay import current_rules
        a = self.ui
        self.choose("烽火台","任务奏报")
        a.build_refill.invoke()
        for key, value in [("keep","137"),("speed_reserve","4000")]:
            a.fields[key].delete(0, "end")
            a.fields[key].insert(0, value)
        snapshots = []
        def capture(*args, **kwargs):
            snapshots.append(current_rules())
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.execution.plan_executor.Daily"), patch("game_packs.sgbh.tasks.beacon.beacon.run_beacon", side_effect=capture), \
                patch("game_packs.sgbh.tasks.beacon.beacon.leave_board"), patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle", side_effect=capture):
            a.run(False)
            self.wait()
        self.assertEqual(len(snapshots), 2)
        self.assertIs(snapshots[0], snapshots[1])
        self.assertEqual(snapshots[0].stamina_reserve, 137)
        self.assertEqual(snapshots[0].build_speed_reserve_minutes, 4000)
        self.assertFalse(snapshots[0].build_refill)

    def test_report_uses_one_session_timer_and_none_for_preview(self):
        a = self.ui
        self.choose("任务奏报")
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno", return_value=True), \
                patch("game_packs.sgbh.execution.plan_executor.run_report"), patch("app.threading.Timer") as timer:
            a.run(True)
            self.wait()
            timer.assert_not_called()
            a.run(False)
            self.wait()
            timer.assert_called_once_with(24 * 3600, a.stop.set)
            timer.return_value.start.assert_called_once()
            timer.return_value.cancel.assert_called_once()

    def test_caravan_lead_saved_and_used_in_standalone_and_combined_runs(self):
        from game_packs.sgbh.policies.gameplay import current_rules
        from game_packs.sgbh.tasks.caravan.caravan_levels import qualifies
        a = self.ui
        board = a.board
        self.assertEqual(board.caravan_lead.get(), "5")
        self.assertEqual(board.loot_selection(), ["传奇", "史诗"])
        board.loot_checks["普通"].invoke()
        self.assertEqual(app.App(self.win).board.loot_selection(), ["传奇", "史诗", "普通"])
        board.lead_input.delete(0, "end")
        board.lead_input.insert(0, "3")
        self.assertEqual(app.App(self.win).board.caravan_lead.get(), "3")
        self.choose("商队")
        seen = []
        def capture(*args, **kwargs):
            self.assertEqual(current_rules().caravan_loot_qualities, ("传奇", "史诗", "普通"))
            seen.append((current_rules().caravan_min_level_lead, qualifies([48,45,45,45,45], [45]*5)))
        with patch("app.messagebox.askyesno",return_value=True) as ask, \
                patch("app.vision.preflight"), patch.object(a,"execute_plan",side_effect=capture):
            a.run(False)
            self.wait()
            self.assertIn("领先至少 3 级", ask.call_args.args[1])
            self.choose(*app.TASK_OPTIONS)
            board.caravan_lead.set("8")
            a.run(False)
            self.wait()
            self.assertIn("领先至少 8 级", ask.call_args.args[1])
        self.assertEqual(seen, [(3, True), (8, False)])
        self.assertEqual(app.App(self.win).board.caravan_lead.get(), "8")

    def test_invalid_or_disabled_caravan_lead(self):
        a = self.ui
        self.choose("商队")
        a.board.caravan_lead.set("6")
        for raw in ("", "-1", "0", "491", "3.5", "abc"):
            a.board.caravan_lead.set(raw)
            with self.assertRaisesRegex(ValueError, "商队"):
                a.run(False)
        self.assertEqual(app.App(self.win).board.caravan_lead.get(), "6")
        a.board.options["商队"]["他人商队"].invoke()
        self.assertTrue(a.board.lead_input.instate(["disabled"]))
        a.board.options["商队"]["他人商队"].invoke()
        a.board.lock(True)
        self.assertTrue(a.board.lead_input.instate(["disabled"]))
        a.board.lock(False)
        self.assertTrue(a.board.lead_input.instate(["!disabled"]))

    def test_empty_caravan_field_does_not_block_other_tasks(self):
        a = self.ui
        self.choose("商队")
        a.board.lead_input.delete(0, "end")
        a.board.options["商队"]["他人商队"].invoke()
        with patch.object(a, "execute_plan") as execute:
            a.run(True)
            self.wait()
            execute.assert_called_once()

    def test_caravan_standalone_is_read_only_until_confirmed(self):
        a = self.ui
        self.choose("商队")
        with patch("game_packs.sgbh.execution.plan_executor.Daily") as daily, \
                patch("game_packs.sgbh.tasks.caravan.caravan.run_caravan") as run, patch("game_packs.sgbh.execution.plan_executor.run_report") as report, \
                patch("app.messagebox.askyesno", return_value=False) as confirm:
            a.inspect()
            self.wait()
            confirm.assert_not_called()
            a.run(False)
            self.assertIn("领先至少 5 级才掠夺，不比较战力", confirm.call_args.args[1])
            self.assertIn("只用现有库存送 1 份，不购买、不补票、不换车",confirm.call_args.args[1])
            self.assertNotIn("200000", confirm.call_args.args[1])
            self.assertEqual(run.call_count, 1)
            confirm.return_value = True
            a.run(False)
            self.wait()
            self.assertEqual(run.call_args_list, [call(daily.return_value, flag, app.TASK_OPTIONS["商队"])
                                                   for flag in (True,False)])
            report.assert_not_called()

    def test_all_three_share_the_connection_scan_and_stop_guards(self):
        a = self.ui
        self.choose("商队","烽火台","任务奏报")
        calls = []
        with patch("app.vision.preflight"), patch("app.messagebox.askyesno", return_value=True), \
                patch.object(a, "caravan_step") as cart, patch.object(a, "beacon_step") as beacon, \
                patch("game_packs.sgbh.execution.plan_executor.run_report") as report,patch("game_packs.sgbh.execution.runner._wait_between_reports",return_value=True), \
                patch("game_packs.sgbh.execution.runner.cycle",side_effect=lambda tasks,browser,*args:calls.append(("奏报",browser,args[-1]))):
            cart.side_effect = lambda browser, dry, items: calls.append(("商队", browser, dry))
            beacon.side_effect = lambda browser, dry, **kw: calls.append(("烽火台", browser, dry))
            report.side_effect = lambda task, browser, *args, **kw: calls.append(("奏报", browser, kw["preview"]))
            a.run(True, scan=True)
            self.wait()
            a.run(True)
            self.wait()
            a.run(False)
            self.wait()
            self.assertEqual(calls, [("奏报", a.phone, True), ("商队", a.phone, True),
                                     ("商队", a.phone, False), ("烽火台", a.phone, False),
                                     ("奏报", a.phone, False)])
            self.assertTrue(all(a.task()["desktop_plan"][n]["enabled"] for n in ("商队","烽火台")))
            cart.side_effect = lambda *_: a.stop.set()
            a.run(False)
            self.wait()
            self.assertEqual(len(calls), 5)

    def test_beacon_is_an_independent_visible_web_task(self):
        a = self.ui
        self.choose("烽火台")
        a.show()
        self.assertTrue(a.scan_button.instate(["disabled"]))
        beacon = MagicMock()
        with patch.dict("sys.modules", {"game_packs.sgbh.tasks.beacon.beacon": beacon}), patch("game_packs.sgbh.execution.plan_executor.Reader") as reader, \
                patch("game_packs.sgbh.execution.plan_executor.Daily") as daily, patch("game_packs.sgbh.execution.plan_executor.execute_daily") as daily_run, \
                patch("game_packs.sgbh.execution.plan_executor.run_report") as raid, patch("app.messagebox.askyesno") as confirm:
            a.inspect()
            self.wait()
            a.run(False)
            self.wait()
            self.assertEqual(beacon.run_beacon.call_args_list,
                             [call(daily.return_value, True), call(daily.return_value, False)])
            daily.assert_called_with(a.phone, reader.return_value, directory=app.root / "daily", stop=a.stop, log=a.events.put)
            self.assertEqual(daily.return_value.db.close.call_count, 2)
            self.assertEqual(reader.return_value.close.call_count, 2)
            daily_run.assert_not_called()
            raid.assert_not_called()
            confirm.assert_called_once()
        self.choose("任务奏报")
        self.assertTrue(a.scan_button.instate(["!disabled"]))

    def test_beacon_rejects_non_web_mode_and_handles_stop(self):
        a = self.ui
        self.choose("烽火台")
        a.show()
        a.target.current(2)
        a.run(False)
        a.poll()
        self.assertFalse(a.running)
        self.assertIn("执行任务需要选择「可视网页」", a.log.get("1.0", "end"))
        a.target.current(3)
        beacon = MagicMock()
        entered = threading.Event()
        def wait_for_stop(daily, preview):
            entered.set()
            if a.stop.wait(2):
                raise InterruptedError
        beacon.run_beacon.side_effect = wait_for_stop
        with patch("app.messagebox.askyesno",return_value=True), patch.dict("sys.modules", {"game_packs.sgbh.tasks.beacon.beacon": beacon}), patch("game_packs.sgbh.execution.plan_executor.Reader"), \
                patch("game_packs.sgbh.execution.plan_executor.Daily"), patch("subprocess.Popen"):
            a.run(False)
            self.assertTrue(a.running)
            self.assertTrue(all(c.instate(["disabled"]) for c in a.board.checks.values()))
            with self.assertRaisesRegex(RuntimeError, "执行"):
                a.run(False)
            self.assertTrue(entered.wait(2), "烽火台尚未进入执行阶段")
            a.stop_all()
            self.wait()
            beacon.run_beacon.assert_called_once()
        self.assertIn("烽火台已中断", a.log.get("1.0", "end"))
        self.assertTrue(all(c.instate(["!disabled"]) for c in a.board.checks.values()))

    def test_combined_run_repeats_beacon_and_report_and_stops_mid_round(self):
        self.enterContext(patch("app.vision.preflight"))
        a = self.ui
        self.choose("烽火台","任务奏报")
        self.assertIn("烽火台",dict(a.board.selected()))
        a.interval.set("0")
        calls = []
        def cycle(tasks, browser, vision, rules, stop, log, preview):
            self.assertIs(browser, a.phone)
            self.assertIs(stop, a.stop)
            calls.append("report")
            if calls.count("report") == 2:
                stop.set()
            return False

        with patch("game_packs.sgbh.execution.plan_executor.Daily") as daily, patch("game_packs.sgbh.tasks.beacon.beacon.run_beacon") as board, \
                patch("game_packs.sgbh.tasks.beacon.beacon.leave_board") as leave, patch("game_packs.sgbh.execution.runner.cycle", side_effect=cycle), \
                patch("app.messagebox.askyesno", return_value=True):
            board.side_effect = lambda d, preview: calls.append("board")
            leave.side_effect = lambda d: calls.append("leave")
            a.run(False)
            self.wait()
            self.assertEqual(calls, ["board", "leave", "report"]*2)
            self.assertIs(daily.call_args.args[0], a.phone)
            self.assertEqual(daily.return_value.db.close.call_count,2)

    def test_combined_preview_scan_cancel_and_failed_handoff(self):
        self.enterContext(patch("app.vision.preflight"))
        a = self.ui
        self.choose("烽火台","任务奏报")
        with patch("game_packs.sgbh.execution.plan_executor.Daily"), patch("game_packs.sgbh.tasks.beacon.beacon.run_beacon") as board, \
                patch("game_packs.sgbh.tasks.beacon.beacon.leave_board") as leave, patch("game_packs.sgbh.execution.plan_executor.run_report") as report, \
                patch("app.messagebox.askyesno", return_value=False) as confirm:
            a.run(False)
            self.assertIn("今日不再提示",confirm.call_args.args[1])
            board.assert_not_called()
            a.run(True)
            self.wait()
            self.assertTrue(board.call_args.args[1])
            leave.assert_not_called()
            report.assert_not_called()
            a.run(True, scan=True)
            self.wait()
            board.assert_called_once()
            self.assertTrue(report.call_args.kwargs["scan"])
            report.reset_mock()
            confirm.return_value = True
            leave.side_effect = InterruptedError
            a.run(False)
            self.wait()
            leave.assert_called_once()
            report.assert_not_called()
            board.side_effect = lambda *_: a.stop.set()
            a.run(False)
            self.wait()
            leave.assert_called_once()
            report.assert_not_called()
            a.phone.click.assert_not_called()

    @patch("app.messagebox.askyesno", return_value=True)
    @patch("app.vision.preflight")
    @patch("game_packs.sgbh.execution.runner.cycle", return_value=True)
    def test_run(self, cycle, preflight, confirm):
        a = self.ui
        a.show()
        self.choose("任务奏报")
        a.interval.set("0")
        a.run(True)
        self.wait()
        a.phone.click.assert_not_called()
        self.assertTrue(cycle.call_args.args[-1])
        self.assertTrue(cycle.call_args.args[0][0]["raid3"])
        cycle.side_effect = lambda *args: a.stop.set()
        a.run(False)
        self.wait()
        self.assertFalse(cycle.call_args.args[-1])
        self.assertEqual(len(cycle.call_args.args[0]), 1)



    def test_background_selection_and_restart(self):
        a = self.ui
        a.tasks[5].update(enabled=True, raid3=True)
        app.save(a.tasks)
        with patch.object(app, "BrowserWindow") as browser:
            restarted = app.App(self.win)
            self.assertEqual(restarted.target.current(), 3)
            self.assertIn("可视网页", restarted.heading.cget("text"))
            restarted.connect()
            browser.assert_called_once_with("background")
            restarted.target.current(0)
            restarted.select_mode(object())
            restarted.screen()
            browser.assert_called_with()
            self.assertEqual(app.App(self.win).target.current(), 0)
            restarted.target.current(2)
            restarted.select_mode(object())
            self.assertEqual(app.App(self.win).target.current(), 3)

    @patch("app.messagebox.askyesno", return_value=True)
    @patch("app.vision.preflight")
    @patch("game_packs.sgbh.execution.runner.cycle")
    def test_background_never_activates_desktop(self, cycle, preflight, confirm):
        a = self.ui
        self.choose("任务奏报")
        a.show()
        a.target.current(0)
        a.connect()
        a.target.current(3)
        a.select_mode(object())
        previous = a.phone
        previous.reset_mock()
        with patch.object(app, "BrowserWindow") as browser:
            a.run(False)
            a.stop.set()
            self.wait()
            previous.close.assert_called_once()
            browser.assert_called_once_with("background")
            browser.return_value.activate.assert_not_called()

    @patch("app.BrowserWindow")
    def test_login_redirect_stays_silent_until_explicit_login(self, browser):
        a = self.ui
        old = a.phone
        old.process.poll.return_value = 0
        a.running = True
        a.events.put(app.LoginRequired("redirect"))
        a.poll()
        browser.assert_not_called()
        a.events.put(None)
        a.poll()
        browser.assert_not_called()
        self.assertIn("打开登录窗口",a.log.get("1.0","end"))
        a.open_login()
        old.close.assert_called_once()
        browser.assert_called_once_with("login")
        self.assertEqual(a.target.current(), 2)
        browser.return_value.process.poll.return_value = None
        a.resume_background()
        a.connect()
        browser.assert_called_once_with("login")
        browser.return_value.set_mode.assert_called_with("background")
        self.assertEqual(a.target.current(), 3)
        self.assertFalse(a.running)
        a.phone.click.assert_not_called()

    @patch("app.BrowserWindow")
    def test_login_and_resume_reuse_live_connection_without_starting_tasks(self, browser):
        a = self.ui
        old = a.phone
        old.process.poll.return_value = None
        a.run = MagicMock()
        a.run_daily = MagicMock()
        a.open_login()
        self.assertEqual(a.connected_target, 2)
        a.resume_background()
        self.assertEqual(a.connected_target, 3)
        self.assertEqual(a.target.get(), "可视网页")
        self.assertEqual(a.mode_file.read_text(encoding="utf8"), "background")
        self.assertIs(a.phone, old)
        self.assertEqual(old.set_mode.call_args_list, [call("login"), call("background")])
        browser.assert_not_called()
        old.close.assert_not_called()
        old.activate.assert_not_called()
        old.screen.assert_not_called()
        old.click.assert_not_called()
        a.run.assert_not_called()
        a.run_daily.assert_not_called()
        self.assertFalse(a.running)

    def test_snapshot_only_displays_cached_pixels(self):
        a = self.ui
        a.connected_target = 3
        a.phone.latest_frame = ("11:12:13",np.zeros((1280,720,3),np.uint8))
        a.running = True
        a.show_snapshot()
        self.assertIn("11:12:13",a.snapshot_window.title())
        a.phone.latest_frame = ("12:34:56",np.zeros((1920,1080,3),np.uint8))
        a.show_snapshot()
        self.assertIn("1080×1920",a.snapshot_window.title())
        a.phone.screen.assert_not_called()
        a.phone.click.assert_not_called()
        a.phone.set_mode.assert_not_called()

    @patch("app.BrowserWindow")
    def test_stop_cancels_login_popup(self, browser):
        a = self.ui
        a.stop.set()
        a.events.put(app.LoginRequired("redirect"))
        a.events.put(None)
        a.poll()
        browser.assert_not_called()
