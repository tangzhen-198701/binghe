from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from queue import SimpleQueue
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from game_packs.sgbh.tasks.daily.daily import Pause
from game_packs.sgbh.tasks.treasure.extra_tasks import prepare_start
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.tasks.hero.hero_walk import scan_account
from game_packs.sgbh.tasks.report.quest import ReportRetry, reference
from game_packs.sgbh.navigation.startup_prompts import StartupPrompts, notice
from test_beacon import canvas
from test_caravan import Replay


def panel(*, cross=True, buttons=True):
    im = canvas(("work_close", 440, 184)) if cross else canvas()
    im[208:680,25:451] = (153,205,244)
    if buttons:
        im[536:584,163:313] = (29,172,42)
        im[606:654,163:313] = (216,151,40)
    return im


class StartupTests(TestCase):
    def setUp(self):
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys, "path", [str(device), *sys.path]))
        self.city = reference("daily/15")
        self.claim = panel()
        self.ok = panel()
        self.text = [("系统提示",238,184), ("今日奖励已备好",238,330)]

    def replay(self, *frames):
        d = Replay(Path(self.enterContext(TemporaryDirectory())), *frames)
        self.addCleanup(d.db.close)
        d.reader.labels.side_effect = lambda im: self.text + (
            [("领取",238,560), ("确定",238,630)] if im is self.claim else [("确定",238,630)])
        d.reader.read.side_effect = lambda im, box, scale: "领取" if box[1] == 536 else "确定"
        return d

    def test_entry_claim_before_ok_before_cross(self):
        d = self.replay(self.claim,self.claim,self.ok,self.ok,self.city)
        prepare_start(d)
        self.assertEqual(d.taps, [(238,560),(238,630)])
        self.assertIs(d.last, self.city)

    def test_map_then_delayed_welcome_and_notice(self):
        im = reference("raidwelcome")
        d = self.replay(self.city, im, im, self.ok, self.ok, self.city)
        prepare_start(d)
        self.assertEqual(len(d.taps),2)
        self.assertEqual(d.taps[-1], (238,630))
        self.assertIs(d.last,self.city)

    def enter_scan(self, d, **options):
        from game_packs.sgbh.execution.plan_executor import TaskExecutor
        executor = TaskExecutor(SimpleQueue(), profiles=Path("."), vision=None)
        turn = SimpleNamespace(blocked=False)
        d.stop.wait = lambda _: False
        with patch("scheduler.rotation.hero_turn", turn, create=True), \
                patch.object(executor, "daily_session", return_value=nullcontext(d)), \
                patch.object(executor, "restore_map"):
            executor.execute_plan(SimpleNamespace(mode="background"), [], None, 0, **options)
        return turn

    def test_late_welcome_during_hero_map_check_revalidates_before_opening_roster(self):
        welcome = reference("raidwelcome")
        d = self.replay()
        def frames():
            yield from [self.city]*4
            while not d.taps:
                yield welcome
            while len(d.taps) == 1:
                yield self.city
            # A blank list cannot authorize opening a hero or spending resources.
            yield canvas()
        d.frames = frames()
        self.assertTrue(self.enter_scan(d).blocked)
        self.assertEqual(d.taps, [(235,659),(123,818)])

    def test_startup_and_hero_scan_share_one_welcome_claim(self):
        welcome = reference("raidwelcome")
        d = self.replay(welcome, welcome, self.city, self.city, welcome, welcome, self.city)
        with patch("game_packs.sgbh.navigation.startup_prompts.failure"), self.assertRaises(Pause):
            self.enter_scan(d)
        self.assertEqual(d.taps, [(235,659)])

    def test_refresh_after_scan_timeout_does_not_replay_welcome_in_new_session(self):
        from browser_connection import CaptureTimeout
        from game_packs.sgbh.execution.plan_executor import TaskExecutor
        welcome = reference("raidwelcome")
        executor = TaskExecutor(SimpleQueue(), profiles=Path("."), vision=None)
        for after_click in ((), (self.city,)):
            with self.subTest(map_seen=bool(after_click)):
                start = self.replay()
                def frames():
                    yield from (self.city, self.city, welcome, welcome, *after_click)
                    raise CaptureTimeout("领取后截图超时")
                start.frames = frames()
                start.browser.mode = "background"
                recovery = self.replay(welcome, welcome, self.city)
                sessions = [nullcontext(start), nullcontext(recovery)]
                turn = SimpleNamespace(blocked=False)
                with patch("scheduler.rotation.hero_turn", turn, create=True), \
                        patch.object(executor, "daily_session", side_effect=sessions), \
                        patch("game_packs.sgbh.navigation.startup_prompts.failure"), self.assertRaises(Pause):
                    executor.execute_plan(start.browser, [], None, 0)
                self.assertEqual(start.taps, [(235,659)])
                self.assertEqual(recovery.taps, [])
                self.assertTrue(turn.blocked)

    def test_welcome_during_scan_requires_fresh_frame_and_same_claim_position(self):
        from browser_connection import GameFrame
        welcome = GameFrame(reference("raidwelcome"))
        for second in (welcome, GameFrame(np.roll(welcome, 2, axis=1))):
            with self.subTest(repeated=second is welcome):
                d = self.replay(*([self.city]*2), welcome, second, canvas())
                self.enter_scan(d)
                self.assertFalse(d.taps)

    def test_hero_entry_does_not_claim_unstable_disabled_or_manual_welcome(self):
        welcome = reference("raidwelcome")
        for option in ("startup_prompts", "poll_claim_welcome"):
            with self.subTest(option=option), rule_session(replace(current_rules(), **{option:False})):
                d = self.replay(*([self.city]*3), welcome, welcome)
                self.enter_scan(d)
                self.assertFalse(d.taps)
        d = self.replay(*([self.city]*3), welcome, canvas())
        self.enter_scan(d)
        self.assertFalse(d.taps)
        for mode in ("dry", "scan"):
            d = self.replay(welcome, welcome)
            self.enter_scan(d, **{mode:True})
            self.assertFalse(d.taps)
        d = self.replay(welcome, welcome)
        with self.assertRaises(ReportRetry):
            scan_account(d, force=True)
        self.assertFalse(d.taps)

    def test_close_or_inert_title_only_on_verified_notice(self):
        for cross, point in ((True, (440,184)), (False,(238,184))):
            im = panel(cross=cross,buttons=False)
            d = self.replay(im,im,self.city)
            d.reader.labels.side_effect = lambda _:self.text
            d.reader.read.side_effect = lambda *_:"系统提示"
            StartupPrompts(d).capture()
            self.assertEqual(d.taps, [point])
        im = panel(cross=False,buttons=False)
        d = self.replay(im,im,self.city)
        d.reader.labels.side_effect = lambda _:self.text+[("点击任意位置关闭",238,660)]
        StartupPrompts(d).capture()
        self.assertEqual(d.taps, [(238,660)])

    def test_no_guess_on_sensitive_choice_or_ambiguous_control(self):
        d = self.replay(self.ok)
        for message in ("需要购买", "消耗100元宝", "是否退出", "其他设备登录", "授权", "取消",
                        "重连", "选择角色", "确定"):
            d.reader.labels.side_effect = lambda _:self.text+[(message,238,410),("确定",238,630)]
            self.assertIsNone(notice(self.ok, d.reader))
        d.reader.labels.side_effect = lambda _:self.text+[("领取",238,560)]
        d.reader.read.side_effect = lambda *_:"购买并领取"
        self.assertIsNone(notice(self.claim, d.reader))
        self.assertIsNone(notice(panel(buttons=False), d.reader))
        d.reader.labels.side_effect = lambda _:[("确定",238,630)]
        self.assertIsNone(notice(self.ok, d.reader))

    def test_unstable_disabled_and_stuck_never_repeat(self):
        d = self.replay(self.claim,self.ok)
        StartupPrompts(d).capture()
        self.assertFalse(d.taps)
        with rule_session(replace(current_rules(), startup_prompts=False)):
            d = self.replay(self.claim,self.claim)
            StartupPrompts(d).capture()
            self.assertFalse(d.taps)
        d = self.replay(self.claim,self.claim,self.claim,self.claim)
        with patch("game_packs.sgbh.navigation.startup_prompts.failure"), self.assertRaises(Pause):
            StartupPrompts(d).capture()
        self.assertEqual(d.taps, [(238,560)])
