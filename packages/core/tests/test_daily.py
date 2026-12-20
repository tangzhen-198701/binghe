import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
from daily import Daily, Pause, Reader, arena_result, run
from daily_policy import amount, can_buy, can_fight, next_troops, queue_delay, search_levels


class DailyPolicyTests(unittest.TestCase):
    def test_money(self):
        self.assertEqual(amount("2.1万"),21000)
        self.assertIsNone(amount("?2000"))

    def test_limits(self):
        self.assertFalse(can_buy(5199,0,200,0,0,4,True))
        self.assertTrue(can_buy(5200,0,200,0,0,4,True))
        self.assertFalse(can_buy(9000,0,200,4,800,1,True))
        self.assertFalse(can_buy(9000,0,200,0,0,4,False))

    def test_opponent(self):
        self.assertTrue(can_fight(2146000,1945999))
        self.assertTrue(can_fight(2146000,1946000))
        self.assertFalse(can_fight(2146000,1946001))
        self.assertFalse(can_fight(2146000,2146000))
        self.assertFalse(can_fight(2146000,2345999))
        for invalid in (None, 0, -1, True, "", 2146000.5):
            self.assertFalse(can_fight(2146000,invalid))
            self.assertFalse(can_fight(invalid,2146000))

    def test_queue(self):
        self.assertEqual(queue_delay(3,3,[12,20,4],True),4)
        self.assertIsNone(queue_delay(3,3,[12],True))
        self.assertEqual(queue_delay(2,3,[],True),0)
        self.assertEqual(list(search_levels(3)),[3,2,1])

    def test_event_retry(self):
        self.assertEqual(next_troops(16,100,True,True),32)
        self.assertIsNone(next_troops(16,100,True,False))
        self.assertIsNone(next_troops(16,100,False,True))


class GatheringListTests(unittest.TestCase):
    def test_resource_search_rechecks_the_level_before_using_the_common_button(self):
        from quest import reference
        d = self.daily
        d.last = reference("raid7").copy()
        d.refs[61] = self.page(220)
        header = np.random.default_rng(61).integers(0, 256, (37,288,3), dtype=np.uint8)
        d.refs[61][474:511,93:381] = header
        d.reader.read.return_value = "搜索等级:3级"
        with self.assertRaisesRegex(Pause, "资源搜索栏目"):
            d.search_resource(3)
        d.last[474:511,93:381] = header
        d.reader.read.side_effect = ["搜索等级:3级", "搜索等级:4级"]
        with self.assertRaisesRegex(Pause, "搜索等级变化"):
            d.search_resource(3)
        d.tap.assert_not_called()
        d.reader.read.side_effect = None
        d.reader.read.return_value = "搜索等级:3级"
        d.search_resource(3)
        x, y, _ = d.tap.call_args.args
        self.assertTrue(224 <= x <= 249 and 624 <= y <= 655)
        d.last = self.page(100)
        with self.assertRaisesRegex(Pause, "搜索面板"):
            d.search_resource(3)
        d.tap.assert_called_once()

    def test_gathering_never_records_or_dispatches_when_formation_changes(self):
        d = self.daily
        d.record = Mock()
        d.count = Mock(return_value=0)
        d.hit = Mock(return_value=True)
        valid = ["农舍", "军队容量:600/800", "出征"]
        for changed in (["煤矿"], ["农舍", "军队容量:0/800"], ["农舍", "军队容量:810/800"],
                        ["农舍", "军队容量:600/800", "出征10"]):
            with self.subTest(changed=changed), self.assertRaises(Pause):
                d.reader.read.side_effect = valid + changed
                d.dispatch_gathering("农舍")
        d.record.assert_not_called()
        d.tap.assert_not_called()
        d.reader.read.side_effect = valid * 2
        d.dispatch_gathering("农舍")
        d.record.assert_called_once_with("农舍")
        d.tap.assert_called_once()

    def test_gathering_uses_same_world_and_queue_checks_as_report(self):
        d = self.daily
        d.hit = Mock(return_value=False)
        with patch("quest.town_button", return_value=True):
            self.assertTrue(d.home())
        d.reader.read.side_effect = ["一2/3", "2/3", "00:05:00", "00:04:00"]
        self.assertEqual(d.queues(), (2, 0))
        d.reader.read.side_effect = None
        d.reader.read.return_value = "4/3"
        with self.assertRaisesRegex(Pause, "队列数量"):
            d.queues()

    def test_menu_tolerates_hd_alignment_but_rejects_dimmed_or_displaced_title(self):
        d = self.daily
        title = np.random.default_rng(2).integers(0, 256, (52,224,3), dtype=np.uint8)
        d.refs[2] = np.zeros_like(d.last)
        d.refs[2][33:85,123:347] = title
        d.last[31:83,124:348] = title
        self.assertTrue(d.menu())
        d.last[31:83,124:348] = title // 2
        self.assertFalse(d.menu())
        d.last[30:82,124:348] = title
        self.assertFalse(d.menu())

    def setUp(self):
        d = self.daily = Daily.__new__(Daily)
        d.reader, d.tap, d.frame = Mock(), Mock(), Mock()
        d.browser = Mock(mode="background")
        d.stop = Mock()
        d.stop.is_set.return_value = d.stop.wait.return_value = False
        d.log = Mock()
        self.button = np.random.default_rng(18).integers(0, 256, (35,98,3), dtype=np.uint8)
        d.last = self.page(220, 261, 369, 477, 585)
        d.refs = {18: d.last, 32: self.page(240)}

    def page(self, shade, *rows):
        image = np.full((846,476,3), shade, np.uint8)
        for y in rows:
            image[y+52:y+87,352:450] = self.button
        return image

    def test_scroll_finds_later_rows_at_variable_offsets_and_deduplicates(self):
        d = self.daily
        first = d.last
        second = self.page(205, 290, 398)
        d.frame.side_effect = [first, second, second, second]
        food, coal, wood = "采集100单位的食物0/100", "采集50单位的煤1/50", "采集100单位的木材3/100"
        def read(image, box, scale=3):
            if box == (172,67,136,46):
                return "日常任务"
            if box[1] == 398 and scale == 3:
                return "采集1佣单位的木材3/100"
            return {261:food, 369:food, 477:food, 585:coal, 290:coal, 398:wood}[box[1]]
        d.reader.read.side_effect = read
        self.assertEqual(d.daily_rows(), [food, coal, wood])
        self.assertEqual(d.browser.request.call_args_list, [call("scrollQuest")]*3)
        d.tap.assert_not_called()

    def test_changed_tab_stops_before_other_actions(self):
        d = self.daily
        d.frame.return_value = self.page(220)
        d.reader.read.side_effect = ["日常任务"] + ["主线任务"]*12
        with self.assertRaisesRegex(RuntimeError, "任务面板"):
            d.daily_rows()
        d.browser.request.assert_called_once_with("scrollQuest")
        d.tap.assert_not_called()

    def test_stop_during_scroll_discards_partial_list(self):
        d = self.daily
        d.frame.return_value = self.page(220)
        d.reader.read.return_value = "日常任务"
        d.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            d.daily_rows()
        d.browser.request.assert_called_once_with("scrollQuest")
        d.tap.assert_not_called()

    def test_unending_list_aborts_without_using_partial_results(self):
        d = self.daily
        d.frame.side_effect = [self.page(201), self.page(220)] * 8
        d.reader.read.return_value = "日常任务"
        with self.assertRaisesRegex(Pause, "16屏"):
            d.daily_rows()
        self.assertEqual(d.browser.request.call_count, 15)
        d.tap.assert_not_called()


class ArenaTests(unittest.TestCase):
    def setUp(self):
        from quest import reference
        self.d = Mock(spec=Daily)
        self.d.refs = {10: reference("daily/10")}
        self.d.pending_battle.return_value = False
        self.d.check_free_arena.side_effect = lambda: Daily.check_free_arena(self.d)
        self.d.arena_formation.side_effect = lambda: Daily.arena_formation(self.d)
        self.d.hit.side_effect = lambda n,*args: n != 11
        self.d.reader = Mock()
        self.d.last = object()
        self.d.reader.read.return_value = "今日剩余切磋次数:1"

    def test_missing_conflicting_or_zero_attempt_counts_never_tap(self):
        for first, second in (("", ""), ("今日剩余切磋次数:0",)*2,
                              ("今日剩余切磋次数:1", "今日剩余切磋次数:2")):
            self.d.reader.read.side_effect = [first, second]
            with self.assertRaisesRegex(Pause, "免费次数"):
                Daily.fight(self.d)
        self.d.guarded.assert_not_called()
        self.d.tap.assert_not_called()

    def test_only_weakest_eligible_opponent_can_be_confirmed(self):
        self.d.reader.money.side_effect = [2200000, 2400000, None, 2000000, 1900000, None,
                                          2200000, 1900000]
        self.d.arena_frame.return_value = self.d.refs[10]
        Daily.fight(self.d)
        self.d.tap.assert_called_once_with(392, 213+3*85, 2)
        self.d._click.assert_called_once_with(334,806)
        self.d.record.assert_called_once_with("切磋")
        self.d.exit_arena_result.assert_called_once_with(self.d.record.return_value)

    def test_changed_opponent_stops_before_battle(self):
        self.d.reader.money.side_effect = [2200000, 1900000, None, None, None, None,
                                          2200000, 2400000]
        with self.assertRaisesRegex(Pause, "战力"):
            Daily.fight(self.d)
        self.d.record.assert_not_called()
        self.d.tap.assert_not_called()

    def test_weak_arena_template_requires_blue_button_and_two_exact_labels(self):
        from quest import reference
        for label,expected in (("购买",False),("切磋",True)):
            d=self.d
            d.last=reference("daily/7")
            d.hit.side_effect=lambda n,*args: n not in (7,11)
            d.reader.money.side_effect=[2200000,1900000,None,None,None,None,2200000,1900000]
            d.reader.read.side_effect=lambda im,box,*a: label if box[0]==349 else "今日剩余切磋次数:1"
            d.arena_frame.return_value=d.refs[10]
            if expected:
                Daily.fight(d)
                d.tap.assert_called_once_with(392,213,2)
            else:
                with self.assertRaisesRegex(Pause,"切磋按钮"):
                    Daily.fight(d)
                d.tap.assert_not_called()

    def test_resume_only_from_arena_list_and_respect_preview(self):
        d = self.d
        d.stop = None
        d.browser = Mock(mode="background")
        d.log = Mock()
        d.home.return_value = d.menu.return_value = False
        d.arena_list.return_value = True
        with patch("web_ready.wait_ready"):
            run(d, True, ["演武场"])
            d.fight.assert_not_called()
            run(d, False, ["演武场"])
        d.fight.assert_called_once_with()
        d.scan.assert_not_called()
        d.tap.assert_not_called()

    def test_one_frame_of_green_start_is_not_enough(self):
        self.d.reader.money.side_effect = [2299000, 2452000, 2743000, 1767000, 1542000, 548000,
                                          2299000, 548000]
        self.d.arena_formation.side_effect = [True] + [False]*11
        with self.assertRaisesRegex(Pause, "开始战斗"):
            Daily.fight(self.d)
        self.d.tap.assert_called_once_with(392,553,2)
        self.d.record.assert_not_called()


class ReportArenaTests(unittest.TestCase):
    def setUp(self):
        from quest import reference
        directory = Path(self.enterContext(TemporaryDirectory()))
        d = self.d = Daily(Mock(), Mock(), directory, log=Mock())
        self.addCleanup(d.db.close)
        d.refs = {n:reference(f"daily/{n}") for n in (6,7,8,10,11,12,15,18,21)}
        d.refs["formation"] = d.refs[8].copy()
        d.reader.read.side_effect = lambda image, box, *args: {
            (143,138,158,31): "今日剩余切磋次数:1",
            (172,67,136,46): "日常任务",
            (155,783,165,47): "点击任意位置退出",
            (154,689,174,45): "免费刷新(0/5)",
        }.get(box,"")
        d.reader.money.side_effect = [2146000,2765000,2027000,1691000,908000,481000,
                                      2146000,481000]
        self.clicks = []

    def replay(self, *states, target=None):
        states = iter(states)
        def frame(delay=0):
            return self.d.last
        def click(x,y):
            self.clicks.append((x-484,y-182))
            self.d.last = self.d.refs[next(states)]
        self.d.last = self.d.refs[next(states)]
        self.d.browser.click.side_effect = click
        self.d.frame = frame
        return self.d.report_arena(target=target)

    def test_report_threshold_tracks_only_this_confirmed_goal_today(self):
        from dataclasses import replace
        from gameplay import current_rules, rule_session
        from report_goals import parse_goal
        goal = parse_goal("演武场胜利130场121/130")
        target = ("支线任务", goal)
        d = self.d
        def powers(gap):
            d.reader.money.side_effect = [2200000]+[2200000-gap]*5+[2200000,2200000-gap]
        powers(200000)
        self.assertTrue(self.replay(7,8,10,7,6,15,target=target))
        self.assertFalse(d.arena_retry)
        self.assertEqual(d.arena_lead(("主线任务", goal)), 200000)
        self.assertEqual(d.arena_lead(("支线任务",replace(goal,done=122))), 200000)
        with self.assertRaisesRegex(Pause, "倒退"):
            d.arena_lead(("支线任务",replace(goal,done=120)))
        with rule_session(replace(current_rules(),arena_free_refresh_limit=0)):
            powers(299999)
            self.assertFalse(self.replay(7,6,15,target=target))
            self.assertEqual(d.count("切磋"), 1)
            powers(300000)
            self.assertTrue(self.replay(7,8,10,7,6,15,target=target))
            self.assertTrue(d.arena_retry)
            self.assertEqual(d.count("切磋"), 2)
        with rule_session(replace(current_rules(),arena_min_lead=400000)):
            self.assertEqual(d.arena_lead(target), 400000)
        d.day = "2099-01-01"
        self.assertEqual(d.arena_lead(target), 200000)

    def history_screen(self):
        d = self.d
        history = d.refs["history"] = d.refs[7].copy()
        history[188:233,19:99] = (0,150,245)
        history[202:248,120:166] = d.refs[7][532:578,43:89]
        history[229:252,305:338] = (20,210,20)
        original = d.reader.read.side_effect
        d.reader.read.side_effect = lambda im,box,*args: {
            (184,100,107,35): "切磋记录",
            (142,143,159,33): "今日剩余切磋次数:0"
        }.get(box,original(im,box,*args))
        return history

    def test_missed_result_checks_latest_attack_then_returns_without_replay(self):
        self.history_screen()
        self.assertTrue(self.replay(7,8,11,6,"history",6,15))
        self.assertEqual(self.clicks, [(392,553),(334,806),(439,112),(439,82),(439,119),(50,811)])
        self.assertFalse(self.d.pending_battle())
        self.d.log.assert_any_call("演武场 · 切磋记录核实本场胜利")

    def test_interrupted_report_rechecks_history_without_starting_again(self):
        from report_goals import parse_goal
        target = ("日常任务",parse_goal("演武场挑战3场0/3"))
        self.history_screen()
        with self.assertRaisesRegex(Pause, "战斗结果未确认"):
            self.replay(7,8,12,target=target)
        self.assertTrue(self.d.pending_battle())
        self.assertFalse(self.replay(6,"history",6,15,target=target))
        self.assertFalse(self.d.pending_battle())
        self.assertIsNone(self.d.db.execute("SELECT portrait FROM arena_goals").fetchone()[0])
        self.assertEqual(self.clicks.count((334,806)),1)
        self.assertEqual(self.d.arena_lead(target),300000)

    def test_loss_without_reward_or_rank_keeps_duel_and_exit(self):
        loss = self.d.refs["loss"] = self.d.refs[10].copy()
        loss[405:475,205:272] = 0
        loss[465:515] = 0
        loss[426:446,115:149] = (20,20,230)
        self.assertTrue(self.replay(7,8,"loss",6,15))
        self.d.log.assert_any_call("演武场 · 已确认本场结算（失败），点击空白处退出")
        self.assertEqual(self.clicks.count((236,734)),1)

    def test_defense_wrong_portrait_or_stale_history_cannot_confirm(self):
        history = self.history_screen()
        d = self.d
        d.last = history
        portrait = d.refs[7][532:578,43:89]
        self.assertIsNone(d.arena_history_row(2,portrait))
        self.assertIsNone(d.arena_history_row(1,d.refs[7][192:238,43:89]))
        history[229:252,305:338] = (20,20,210)
        self.assertEqual(d.arena_history_row(1,portrait), "失败")
        history[188:233,19:99] = 100
        self.assertFalse(self.replay(7,8,6,"history",6,15))
        self.assertTrue(d.pending_battle())
        self.assertEqual(self.clicks.count((334,806)),1)

    def test_one_battle_returns_via_list_arena_and_report(self):
        self.assertTrue(self.replay(6,7,8,10,11,6,18,15))
        self.assertEqual(self.clicks, [(350,805),(392,553),(334,806),(236,734),
                                       (439,112),(50,811),(448,90)])
        self.assertEqual(self.d.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("切磋","confirmed")])

    def test_zero_attempts_only_closes_list_and_returns(self):
        self.assertFalse(self.replay(11,6,15))
        self.assertEqual(self.clicks, [(439,112),(50,811)])
        self.assertEqual(self.d.count("切磋"), 0)

    def test_failed_report_navigation_skips_without_retrying_the_button(self):
        self.assertFalse(self.replay(15))
        self.assertFalse(self.replay(18,15))
        self.assertEqual(self.clicks, [(448,90)])
        self.assertEqual(self.d.count("切磋"), 0)

    def test_pending_battle_also_blocks_an_independent_daily_fight(self):
        self.d.record("切磋")
        with self.assertRaisesRegex(Pause, "待核实"):
            self.d.fight()
        self.d.browser.click.assert_not_called()

    def test_no_refresh_when_policy_disallows_it(self):
        from dataclasses import replace
        from gameplay import current_rules, rule_session
        self.d.reader.money.side_effect = [2200000]+[2400000]*5
        with rule_session(replace(current_rules(),arena_free_refresh_limit=0)):
            self.assertFalse(self.replay(7,6,15))
        self.assertEqual(self.clicks, [(439,112),(50,811)])
        self.assertEqual(self.d.count("refresh"), 0)

    def test_missing_title_and_placeholder_powers_use_list_only(self):
        self.d.refs["formation"][:65] = 0
        self.d.reader.money.side_effect = [2358000,2713000,2663000,3183000,1681000,209000,
                                          2358000,209000]
        self.assertTrue(self.replay(7,"formation",10,11,6,15))
        self.assertEqual(self.clicks[:3], [(392,553),(334,806),(236,734)])
        self.assertTrue(all(args[0] is self.d.refs[7] for args, _ in self.d.reader.money.call_args_list))
        self.assertEqual(self.d.count("切磋"), 1)

    def test_missing_green_start_leaves_formation_without_battle(self):
        self.d.refs["formation"][780:840,260:411] = 0
        self.assertFalse(self.replay(7,"formation",7,6,15))
        self.assertEqual(self.clicks, [(392,553),(64,806),(439,112),(50,811)])
        self.assertEqual(self.d.count("切磋"), 0)

    def test_purchase_prompt_is_neither_an_entry_nor_proof_of_battle(self):
        with self.assertRaisesRegex(Pause, "未确认"):
            self.replay(12)
        self.assertEqual(self.clicks, [])
        with self.assertRaisesRegex(Pause, "战斗结果未确认"):
            self.replay(7,8,12)
        self.assertEqual(self.clicks, [(392,553),(334,806)])
        self.assertFalse(self.replay(7,6,15))
        self.assertEqual(self.clicks[2:], [(439,112),(50,811)])
        self.assertEqual(self.d.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("切磋","pending")])

    def test_stuck_list_close_is_not_repeated(self):
        with self.assertRaisesRegex(Pause, "未确认"):
            self.replay(11,11)
        self.assertEqual(self.clicks, [(439,112)])

    def test_soft_shifted_scoreboard_without_exit_text(self):
        result = self.d.refs[10]
        shifted = cv2.warpAffine(result, np.float32([[1,0,3.5],[0,1,-4.5]]), (476,846))
        shifted[780:] = 0
        self.d.refs["soft"] = cv2.GaussianBlur(shifted, (5,5), .85)
        self.assertFalse(self.d.hit(10,213,409,50,26,22,im=shifted))
        self.assertFalse(arena_result(shifted//2, result))
        self.assertTrue(self.replay(7,8,"soft",7,6,15))
        self.assertEqual(self.clicks, [(392,553),(334,806),(236,734),(439,112),(50,811)])
        self.assertFalse(self.d.pending_battle())

    def test_restart_exits_only_the_previous_result_retrying_once(self):
        self.d.record("切磋")
        self.assertTrue(self.replay(10,10,11,6,18,15))
        self.assertEqual(self.clicks, [(236,734),(236,734),(439,112),(50,811),(448,90)])
        self.assertFalse(self.d.pending_battle())
        self.assertEqual(self.d.count("切磋"), 1)
        self.d.reader.money.assert_not_called()

    def test_retry_disabled_does_not_resubmit_battle_or_exit(self):
        from dataclasses import replace
        from gameplay import current_rules, rule_session
        with rule_session(replace(current_rules(), arena_exit_retries=0)):
            with self.assertRaisesRegex(Pause, "结算页未关闭"):
                self.replay(7,8,10,10)
        self.assertEqual(self.clicks, [(392,553),(334,806),(236,734)])
        self.assertFalse(self.d.pending_battle())

    def test_timeout_after_start_and_exit_only_retries_capture(self):
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys, "path", [str(device),*sys.path]))
        from browser_connection import PageLoading
        d = self.d
        d.browser.mode = "background"
        d.last = d.refs[7]
        frames = Mock(side_effect=[d.refs[7], d.refs[8], d.refs[8],
                                   PageLoading(), d.refs[10], PageLoading(), d.refs[7]])
        def current(*args):
            d.last = frames(*args)
            return d.last
        d.frame = current
        d.fight()
        self.assertFalse(d.pending_battle())
        self.assertEqual(d.browser.click.call_args_list,
                         [call(876,735),call(818,988),call(720,916)])

    def test_daily_result_preview_is_read_only_then_execution_recovers(self):
        d = self.d
        d.last = d.refs[10]
        d.record("切磋")
        with patch("web_ready.wait_ready"), patch.object(d,"report_arena") as arena:
            run(d, True, ["演武场"])
            arena.assert_not_called()
            self.assertTrue(d.pending_battle())
            run(d, False, ["演武场"])
            arena.assert_called_once_with(resume_result=True)
        d.browser.click.assert_not_called()


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.frame = np.zeros((40, 160, 3), np.uint8)
        self.box = (0, 0, 128, 32)

    def test_normalizes_text_without_starting_a_process(self):
        self.reader.recognize = Mock(return_value="日 常 任 务１２３")
        with patch("subprocess.Popen") as spawn:
            self.assertEqual(self.reader.read(self.frame, self.box, 1), "日常任务123")
        spawn.assert_not_called()

    def test_ingot_balance_rejects_rounded_amounts_and_disagreement(self):
        self.reader.read = Mock(return_value="2.5万")
        self.assertEqual(self.reader.money(self.frame, self.box), 25000)
        self.assertIsNone(self.reader.money(self.frame, self.box, exact=True))
        self.reader.read.side_effect = ["5005", "5004", "", "5005", "5005", "0.5万"]
        self.assertIsNone(self.reader.money(self.frame, self.box, exact=True))
        self.assertEqual(self.reader.money(self.frame, self.box, exact=True), 5005)

    def test_health_check_exercises_recognition(self):
        self.reader.recognize = Mock(return_value="")
        self.reader.check_available()
        region = self.reader.recognize.call_args.args[0]
        self.assertEqual(region.shape, (32, 128, 3))

    def test_transient_failure_rebuilds_engine_and_retries_read_only(self):
        self.reader.engine = Mock()
        self.reader.recognize = Mock(side_effect=[OSError("RPC failed"), "日常任务"])
        with patch("daily.time.sleep") as wait, self.assertLogs("ice", level="ERROR"):
            self.assertEqual(self.reader.read(self.frame, self.box, 1), "日常任务")
        self.assertIsNone(self.reader.engine)
        self.assertEqual(self.reader.recognize.call_count, 2)
        wait.assert_called_once_with(.3)

    def test_persistent_failure_stops_with_original_error(self):
        error = OSError("RPC unavailable 0x800706BA")
        self.reader.recognize = Mock(side_effect=error)
        with patch("daily.time.sleep"), self.assertLogs("ice", level="ERROR") as logs:
            with self.assertRaisesRegex(Pause, "连续失败 3 次.*0x800706BA") as raised:
                self.reader.read(self.frame, self.box, 1)
        self.assertIs(raised.exception.__cause__, error)
        self.assertEqual(self.reader.recognize.call_count, 3)
        self.assertEqual(len(logs.output), 3)
        self.assertIn("logs/errors.log", str(raised.exception))

    def test_drawer_label_retry_retains_same_pixels_and_positions(self):
        labels = [("出征队列2/3", 55, 140)]
        self.reader.recognize = Mock(side_effect=[OSError("RPC unavailable"), labels])
        with patch("daily.time.sleep"), self.assertLogs("ice",level="ERROR"):
            self.assertEqual(self.reader.labels(self.frame), labels)
        first, second = self.reader.recognize.call_args_list
        self.assertIs(first.args[0], second.args[0])
        self.assertEqual(first.kwargs["positions"], (2,2))
        self.assertEqual(first.kwargs, second.kwargs)

    def test_configuration_failure_is_not_retried(self):
        self.reader.recognize = Mock(side_effect=Pause("中文 OCR 语言包缺失"))
        with patch("daily.time.sleep") as wait:
            with self.assertRaisesRegex(Pause, "语言包"):
                self.reader.read(self.frame, self.box, 1)
        self.reader.recognize.assert_called_once()
        wait.assert_not_called()

    def test_invalid_regions_stop_before_recognition(self):
        self.reader.recognize = Mock()
        for box, scale in [((-1, 0, 10, 10), 1), ((0, 0, 0, 10), 1),
                           ((0, 0, 161, 10), 1), ((0, 39, 10, 2), 1),
                           (self.box, 0)]:
            with self.subTest(box=box, scale=scale), self.assertRaisesRegex(Pause, "区域无效"):
                self.reader.read(self.frame, box, scale)
        with self.assertRaises(Pause):
            self.reader.read(None, self.box, 1)
        self.reader.recognize.assert_not_called()

    def test_grayscale_threshold(self):
        self.reader.recognize = Mock(return_value="190/200")
        self.assertEqual(self.reader.read(self.frame[:, :, 0], self.box, 1, 175), "190/200")
        self.assertEqual(self.reader.recognize.call_args.args[0].ndim, 2)

    def test_engine_requires_simplified_chinese(self):
        language, engine = Mock(), Mock()
        engine.is_language_supported.return_value = True
        modules = {
            "winrt.windows.globalization": SimpleNamespace(Language=language),
            "winrt.windows.media.ocr": SimpleNamespace(OcrEngine=engine),
        }
        with patch.dict(sys.modules, modules):
            self.assertIs(Reader._create_engine(), engine.try_create_from_language.return_value)
            language.assert_called_once_with("zh-Hans")
            engine.try_create_from_user_profile_languages.assert_not_called()
            engine.is_language_supported.return_value = False
            with self.assertRaisesRegex(Pause, "中文 OCR 语言包"):
                Reader._create_engine()
            engine.is_language_supported.return_value = True
            engine.try_create_from_language.return_value = None
            with self.assertRaisesRegex(Pause, "初始化失败"):
                Reader._create_engine()

    def test_missing_dependency_has_setup_instruction(self):
        modules = {
            "winrt.windows.graphics.imaging": SimpleNamespace(BitmapPixelFormat=Mock(), SoftwareBitmap=Mock()),
            "winrt.windows.storage.streams": SimpleNamespace(Buffer=Mock()),
        }
        with patch.dict(sys.modules, modules), patch.object(
                self.reader, "_create_engine", side_effect=ImportError("winrt missing")):
            with self.assertRaisesRegex(Pause, "pnpm run setup"):
                self.reader.read(self.frame, self.box, 1)

    def test_close_is_idempotent(self):
        self.reader.engine = Mock()
        self.reader.close()
        self.reader.close()
        self.assertIsNone(self.reader.engine)


    def test_native_ocr_uses_same_frame_and_maps_label_positions(self):
        from daily import text_pixels
        class Frame(np.ndarray):
            pass
        frame = np.zeros((846,476,3),np.uint8).view(Frame)
        for width,height in ((1080,1920),(720,1280)):
            frame.native = np.zeros((height,width,3),np.uint8)
            frame.native[height//2:,width//2:] = 182
            patch = text_pixels(frame,(238,423,238,423))
            self.assertEqual(patch.shape,(height//2,width//2,3))
            self.assertTrue(np.all(patch==182))
            self.reader.recognize = Mock(return_value="01:33:00")
            self.assertEqual(self.reader.read(frame,(238,423,72,25),4),"01:33:00")
            region = self.reader.recognize.call_args.args[0]
            self.assertEqual(region.shape,(100,288,3))
            self.assertTrue(np.all(region==182))
            self.reader.labels(frame)
            self.assertIs(self.reader.recognize.call_args.args[0],frame.native)
            self.assertEqual(self.reader.recognize.call_args.kwargs["positions"],(width/476,height/846))

    def test_native_blank_retry_uses_local_contrast(self):
        class Frame(np.ndarray):
            pass
        frame = self.frame.view(Frame)
        frame.native = np.zeros((80,320,3),np.uint8)
        frame.native[:20,:20] = 255
        self.reader.recognize = Mock(side_effect=["","任务"])
        self.assertEqual(self.reader.read(frame,self.box,3),"任务")
        self.assertEqual(self.reader.recognize.call_args.args[0].ndim,2)
