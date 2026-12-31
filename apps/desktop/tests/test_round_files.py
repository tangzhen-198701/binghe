import tempfile
import unittest
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, patch

import app


class RoundFiles(unittest.TestCase):
    def test_worker_writer_requires_own_directory_and_escapes_label(self):
        from sgbh_ui import desktop_runtime
        from datetime import datetime
        (self.temp / "config").mkdir()
        config = self.temp / "config/development.json"
        config.write_text('{"desktop_round_reports":true}', encoding="utf8")
        with patch.object(desktop_runtime, "BASE", self.temp):
            runner = desktop_runtime.DesktopExecutor(Queue(), profiles=self.temp / "profiles/accounts/B", vision=Mock())
            runner.account = "A"
            self.assertIsNone(runner.report_writer())
            runner.account = "B"
            runner.account_label = "../<角色>"
            report = Mock(start=datetime.now(), end=datetime.now(), title="测试", problem="", raw=[])
            path = runner.report_writer()(report, [])
            self.assertEqual(path.parent, self.logs / "B")
            self.assertIn("B ../&lt;角色&gt;", path.read_text(encoding="utf8"))
            config.write_text('{"desktop_round_reports":false}', encoding="utf8")
            self.assertIsNone(runner.report_writer())

    def setUp(self):
        self.executor = app.PlanExecutor(Queue())
        self.browser = Mock(mode="offline")
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.logs = self.temp / "冰河时代日志"
        from devtools import round_file
        self.enterContext(patch.object(round_file,"desktop",return_value=self.temp))
        self.enterContext(patch.object(self.executor,"report_writer",return_value=round_file.write_report))

    def test_scan_table_retains_raw_log_and_escapes_ocr(self):
        from datetime import datetime
        from devtools.round_file import render
        report = Mock(start=datetime.now(), end=datetime.now(), title="测试", problem="", raw=[])
        self.assertNotIn("任务扫描明细",render(report, []))
        report.raw.append(("12:42:00","每日任务","扫描明细 · 日常任务第2屏 · 同盟捐助20次 18/20<script> · 未执行，本轮已尝试"))
        html = render(report, [])
        self.assertIn("任务扫描明细（1 条）",html)
        self.assertEqual(html.count("18/20&lt;script&gt;"),2)
        self.assertNotIn("<script>",html)
        report.raw.extend([
            ("12:42:01","任务奏报","扫描明细 · 主线任务第1屏 · 铁矿等级达到21级 20/21 · 待核对同行前往"),
            ("12:42:02","任务奏报","扫描明细 · 支线任务第1屏 · 拥有4件20级传奇装备 3/4 · 未执行，跳过传奇装备持有任务"),
        ])
        html = render(report,[])
        self.assertIn("任务扫描明细（3 条）",html)
        self.assertIn("支线任务第1屏",html)
        self.assertIn("跳过传奇装备持有任务",html)

    def test_two_rounds_generate_distinct_html_and_no_preview_files(self):
        e = self.executor
        def simulate(*args,**kw):
            for number in (1,2):
                args[6](number,lambda:Mock(deferred=False,pending=False))
        messages = iter(["个人宝藏 · 第一次未确认入口 <script>", "个人宝藏 · 已领取第二次奖励"])
        e.treasure_step = lambda *args:e.events.put(next(messages))
        with patch.object(app.vision,"preflight"),patch("game_packs.sgbh.execution.plan_executor.run_task_plan",side_effect=simulate):
            e.execute_plan(self.browser,[("寻宝",("个人宝藏",)),("任务奏报",())],{"raid3":True},60)
        self.assertEqual(list(self.temp.iterdir()), [self.logs])
        paths = sorted(self.logs.glob("冰河时代任务执行记录*.html"))
        self.assertEqual(len(paths),2)
        self.assertRegex(paths[0].name,r"记录\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.html$")
        first,second = [p.read_text(encoding="utf8") for p in paths]
        self.assertIn("尝试失败",first)
        self.assertIn("&lt;script&gt;",first)
        self.assertNotIn("第一次",second)
        self.assertIn("第二次",second)
        e.treasure_step = Mock()
        e.execute_plan(self.browser,[("寻宝",("个人宝藏",))],None,60,dry=True)
        self.assertEqual(len(list(self.logs.iterdir())),2)

    def test_standalone_report_boundaries_and_scan(self):
        e = self.executor
        with patch.object(app.vision,"preflight"), patch("game_packs.sgbh.execution.runner.Rules"), patch("game_packs.sgbh.execution.runner.cycle"), \
             patch("game_packs.sgbh.execution.runner._wait_between_reports",side_effect=[False,True]):
            e.execute_plan(self.browser,[("任务奏报",())],{"raid3":True},60)
        self.assertEqual(len(list(self.logs.iterdir())),2)
        with patch.object(app.vision,"preflight"),patch("game_packs.sgbh.execution.plan_executor.run_report"):
            e.execute_plan(self.browser,[("任务奏报",())],{"raid3":True},60,scan=True)
        self.assertEqual(len(list(self.logs.iterdir())),2)

    def test_release_defaults_to_log_only(self):
        with patch.object(app, "root", self.temp / "profiles"):
            self.assertIsNone(app.PlanExecutor(Queue()).report_writer())

    def test_menghuo_only_in_current_verified_poll(self):
        from datetime import date
        e = self.executor
        config = {"items":["领兵续训","七擒孟获"],"alliance":False}
        seen = []
        e.polling_step = lambda browser,c: seen.append(c["items"])
        def simulate(*args,**kwargs):
            for day in (None,date.today().isoformat(),None,"2000-01-01"):
                e.menghuo_card_day = day
                kwargs["poll"].callback()
        with patch.object(e,"_execute_plan",side_effect=simulate):
            e.execute_plan(self.browser,[],None,60,polling=config)
        self.assertEqual(seen,[["领兵续训"],["领兵续训","七擒孟获"],["领兵续训"],["领兵续训"]])
        self.assertEqual(config["items"],["领兵续训","七擒孟获"])

    def test_poll_runs_independently(self):
        e = self.executor
        def poll(*args):
            e.events.put(("轮询任务","执行中"))
            e.events.put("训兵 · 已核实弓兵营正在训练397个弓兵牙门将")
            e.stop.set()
        e.polling_step = poll
        e.execute_plan(self.browser,[],None,60,polling={"items":["领兵续训"],"alliance":False})
        path, = self.logs.iterdir()
        content = path.read_text(encoding="utf8")
        self.assertIn("轮询任务第 1 次",content)
        self.assertIn("有成功记录",content)
