import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import app
import account_logs
import account_pool
import rotation_panel
from scheduler.rotation import Rotation


class AccountPanelTests(unittest.TestCase):
    def test_concurrent_turn_logs_are_isolated_and_preview_is_read_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(account_logs, "desktop", return_value=Path(tmp)):
            root = Path(tmp) / "冰河时代日志"
            barrier = threading.Barrier(2)
            def turn(key, stop, duration, plan, report):
                if not plan["preview"]:
                    self.assertEqual(plan["label"], "同名/角色")
                    barrier.wait(timeout=5)
                report(key, f"独立记录-{key}")
            def run(preview):
                plan = dict(preview=preview, labels=dict.fromkeys("AB", "同名/角色"))
                account_pool.supervise(("A","B"), Rotation(stagger=0, repeat=False),
                                       threading.Event(), 1, plan, Mock(), Mock())
            with patch.object(account_pool, "turn", turn), patch("account_logs.time.strftime", side_effect=lambda fmt:fmt):
                run(True)
                self.assertFalse(root.exists())
                run(False)
                run(False)
            for key, other in (("A","B"), ("B","A")):
                paths = list((root / key).glob("*.log"))
                self.assertEqual(len(paths), 2)
                for path in paths:
                    body = path.read_text(encoding="utf8")
                    self.assertIn("独立记录-" + key, body)
                    self.assertNotIn("独立记录-" + other, body)
                    self.assertIn("本轮执行完毕", body)

    def test_export_failure_does_not_skip_or_repeat_turn(self):
        report = Mock()
        with patch("account_logs.desktop", side_effect=PermissionError("拒绝")), patch("account_pool.turn") as turn:
            account_pool.supervise(("B",), Rotation(repeat=False), threading.Event(), 1,
                                   dict(preview=False), report, Mock())
            turn.assert_called_once()
            self.assertIn("桌面日志创建失败", str(report.call_args_list))

    def test_panel_uses_same_confirmed_plan_and_never_connects_single_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win = app.Tk()
            win.withdraw()
            try:
                def profile(key):
                    return root / key
                for key in ("A", "B"):
                    (profile(key) / "Default").mkdir(parents=True)
                settings = root / "rotation.json"
                with patch.object(app, "root", root), patch.object(app, "file", root / "tasks.json"), \
                     patch.object(account_pool, "ROOT", root), \
                     patch.object(rotation_panel, "SETTINGS", settings), \
                     patch.object(rotation_panel, "profile", profile), \
                     patch.object(rotation_panel, "load_settings", return_value=({"A":"一", "B":"二"}, Rotation())), \
                     patch.object(app, "BrowserWindow", side_effect=AssertionError):
                    ui = app.App(win)
                    ui.start_button.invoke()
                    panel = ui.rotation_panel
                    panel.select_all()
                    panel.inputs["concurrency"].set("2")
                    with patch("rotation_panel.messagebox.askyesno", return_value=False), \
                         patch("rotation_panel.threading.Thread") as thread:
                        panel.start()
                        self.assertFalse(ui.running)
                        thread.assert_not_called()
                    ui.target.current(app.Target.VISIBLE)
                    with patch("rotation_panel.messagebox.askyesno", return_value=True) as confirm, \
                         patch("rotation_panel.threading.Thread") as thread:
                        panel.start()
                        self.assertTrue(ui.running)
                        keys, options, _, _, job, report, done = thread.call_args.kwargs["args"]
                        self.assertEqual(keys, ("A", "B"))
                        self.assertEqual(options.concurrency, 2)
                        self.assertEqual(account_pool.load_settings(settings)[1], options)
                        stored = json.loads(json.dumps(job))
                        self.assertEqual(stored["policy"], repr(app.load_rules().for_task(stored["overrides"])))
                        self.assertFalse(stored["preview"])
                        self.assertIs(stored["headless"], False)
                        self.assertIn("可视网页", confirm.call_args.args[1])
                        report("A", "测试")
                        report("B", "乙号独立记录")
                        panel.window.after_cancel(panel.timer)
                        panel.tick()
                        self.assertIn("测试", panel.log.get("1.0", "end"))
                        panel.choose_log("B")
                        self.assertIn("乙号独立记录", panel.log.get("1.0", "end"))
                        self.assertNotIn("测试", panel.log.get("1.0", "end"))
                        self.assertEqual(panel.table.selection(), ("A", "B"))
                        panel.stop()
                        self.assertTrue(ui.stop.is_set())
                        done()
                        panel.window.after_cancel(panel.timer)
                        panel.tick()
                        self.assertFalse(ui.running)
                        self.assertEqual(panel.table.set("A", "state"), "测试")
                        ui.target.current(app.Target.HEADLESS)
                        panel.table.selection_set("B")
                        (profile("A") / "Default").rmdir()
                        panel.preview()
                        self.assertEqual(thread.call_args.kwargs["args"][0], ("B",))
                        preview = thread.call_args.kwargs["args"][4]
                        self.assertTrue(preview["preview"])
                        self.assertIs(preview["headless"], True)
                        confirm.assert_called_once()
            finally:
                win.destroy()

    def test_worker_skips_browser_and_preserves_last_poll_while_both_tasks_wait(self):
        import os
        import sqlite3
        from contextlib import closing
        import account_worker
        from game_packs.sgbh.policies.gameplay import WORK_POLL, HEAL_POLL, load_rules

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "profiles" / "accounts" / "A"
            (state / "daily").mkdir(parents=True)
            with closing(sqlite3.connect(state / "daily" / "history.db", isolation_level=None)) as db:
                db.execute("CREATE TABLE poll_checks(task TEXT PRIMARY KEY, started REAL)")
                db.executemany("INSERT INTO poll_checks VALUES (?,?)", [(WORK_POLL,1000), (HEAL_POLL,1120)])
            job = dict(key="A", policy=repr(load_rules().for_task({})), task=None, plan=[], preview=False,
                       polling=dict(items=[WORK_POLL, HEAL_POLL], alliance=False), overrides={})
            messages = []
            with patch.object(account_worker, "BASE", Path(tmp)), patch.dict(os.environ, ICE_ROTATION_KEY="A"), \
                    patch("infrastructure.diagnostics.configure"), patch("scheduler.rotation.account_state"), \
                    patch("game_packs.sgbh.execution.poll_clock.time") as clock, patch("browser_connection.BrowserConnection") as chrome, \
                    patch.object(account_worker.Events, "put", side_effect=messages.append):
                clock.time.return_value = 2800
                account_worker.run(job)
                chrome.assert_not_called()
            self.assertIn("剩余 00:30:00", messages[0])
            self.assertIn("剩余 00:32:00", messages[1])
            self.assertFalse((state / "last_poll").exists())
            self.assertFalse((state / "tasks.json").exists())

    def test_worker_process_rejects_changed_policy_before_opening_browser(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(account_pool, "ROOT", Path(tmp)):
            messages = []
            with self.assertRaisesRegex(RuntimeError, "玩法设置已变化"):
                account_pool.turn("slot-10000", threading.Event(), 20,
                                  dict(overrides={}, policy="invalid"), lambda *a: messages.append(a))
            self.assertIn("玩法设置已变化", messages[-1][1])

    def test_turn_signals_timeout_before_closing_worker_input(self):
        from unittest.mock import MagicMock
        child = MagicMock()
        child.poll.return_value = None
        child.returncode = 2
        child.stdout = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(account_pool, "ROOT", Path(tmp)), \
                patch("account_pool.subprocess.Popen") as process:
            process.return_value.__enter__.return_value = child
            with self.assertRaisesRegex(RuntimeError, "单轮超时"):
                account_pool.turn("A", threading.Event(), 0, {}, Mock())
            self.assertEqual(child.stdin.write.call_args.args, (b"T",))
            child.stdin.close.assert_called_once()

    def test_report_and_poll_yield_after_one_round(self):
        from game_packs.sgbh.execution.plan_executor import TaskExecutor
        with tempfile.TemporaryDirectory() as tmp:
            runner = TaskExecutor(Mock(), profiles=tmp, vision=Mock())
            runner.polling_step = Mock()
            phone = Mock(mode="offline")
            with patch("game_packs.sgbh.execution.runner.cycle") as cycle, patch("game_packs.sgbh.execution.runner.PollTimer.standalone", side_effect=AssertionError), \
                    patch("game_packs.sgbh.execution.runner._wait_between_reports", side_effect=AssertionError):
                runner.execute_plan(phone, [("任务奏报", ())], {"enabled": True}, 60, single_round=True)
                cycle.assert_called_once()
                runner.execute_plan(phone, [], None, 60, polling={"items": ["信函"]}, single_round=True)
                runner.polling_step.assert_called_once()
