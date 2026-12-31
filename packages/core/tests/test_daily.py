import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
from game_packs.sgbh.tasks.daily.daily import Daily, Pause, Reader, arena_result, run
from game_packs.sgbh.policies.daily_policy import amount, can_buy, can_fight, next_troops, queue_delay, search_levels


class DailyPolicyTests(unittest.TestCase):
    def test_daily_includes_building_in_shared_report_objectives(self):
        from game_packs.sgbh.tasks.daily.daily import daily_objectives
        from game_packs.sgbh.policies.gameplay import current_rules
        d = Mock(queue_database=":memory:")
        d.menu.return_value = True
        d.scan.return_value = {"每日任务": (220,)}
        with patch("game_packs.sgbh.tasks.report.quest.read_task",return_value=[]) as scan:
            daily_objectives(d,current_rules())
        task = scan.call_args.kwargs["main"]
        self.assertIn("建筑",task.policy.main_objectives)
        d.tap.assert_called_once_with(200,260,3)

    def test_resource_heading_resampled_with_selected_pointer(self):
        from game_packs.sgbh.tasks.report.quest import reference
        d = Daily.__new__(Daily)
        d.refs = {61:reference("daily/61")}
        d.last = cv2.resize(cv2.resize(d.refs[61],(721,1280)),(476,846),interpolation=cv2.INTER_AREA)
        d.last[674:679] = 0
        d.last[674:679,189:200] = (180,215,240)
        with patch("game_packs.sgbh.tasks.report.quest.match_icon",return_value=None):
            self.assertTrue(d.selected_resource("农舍"))
            self.assertFalse(d.selected_resource("伐木场"))
            d.last[468:517] = 0
            self.assertFalse(d.selected_resource("农舍"))

    def test_gather_count_title_with_progress(self):
        from game_packs.sgbh.tasks.daily.daily import GATHER_COUNT
        for text in ("采集4次", "采集4次0/4", "采集12次12/12"):
            self.assertIsNotNone(GATHER_COUNT.fullmatch(text))
        for text in ("采集4次0/5", "采集4次0/", "采集250000单位的木材0/250000"):
            self.assertIsNone(GATHER_COUNT.fullmatch(text))

    def test_money(self):
        self.assertEqual(amount("2.1万"),21000)
        self.assertIsNone(amount("?2000"))

    def test_limits(self):
        self.assertFalse(can_buy(5199,0,200,0,0,4,True))
        self.assertFalse(can_buy(5200,0,200,0,0,4,True))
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
    def test_missing_search_defers_without_sending(self):
        from game_packs.sgbh.tasks.daily.daily import GatherUnavailable
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        d = self.daily
        d.handoff = True
        d.browser = Mock(mode="background")
        d.home = Mock(return_value=True)
        d.gather_slot = Mock(side_effect=AssertionError("unexpected queue check"))
        d.leave_resource = Mock()
        with patch("game_packs.sgbh.tasks.report.quest.enter_world"), patch("game_packs.sgbh.tasks.report.quest.open_search",side_effect=ReportRetry("未找到搜索入口")), self.assertRaises(GatherUnavailable):
            d.gather("农舍")
        d.leave_resource.assert_called_once_with(None)
        d.tap.assert_not_called()

    def test_resource_search_rechecks_the_level_before_using_the_common_button(self):
        from game_packs.sgbh.tasks.report.quest import reference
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
        d.frame.return_value = np.zeros((846,476,3), dtype=np.uint8)
        d.record = Mock()
        d.count = Mock(return_value=0)
        d.hit = Mock(return_value=True)
        valid = ["农舍", "军队容量·600/800", "出征"]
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

    def test_wood_capacity_rereads_fused_digits_before_dispatch(self):
        d = self.daily
        d.frame.return_value = np.zeros((846,476,3), dtype=np.uint8)
        d.record = Mock()
        d.count = Mock(return_value=0)
        d.hit = Mock(return_value=True)
        readings = ["伐木场","军队容量:19m6/80400","·19m6/80400","·19016/80400","出征"]
        d.reader.read.side_effect = readings * 2
        d.dispatch_gathering("伐木场")
        d.record.assert_called_once_with("伐木场")
        d.tap.assert_called_once()

    def test_gathering_uses_same_world_and_queue_checks_as_report(self):
        d = self.daily
        d.hit = Mock(return_value=False)
        with patch("game_packs.sgbh.tasks.report.quest.town_button", return_value=True):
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
        notes = [c.args[0] for c in d.log.call_args_list if c.args[0].startswith("扫描明细")]
        self.assertEqual(len(notes), 3)
        self.assertIn("第2屏", notes[-1])
        self.assertEqual(d.browser.request.call_args_list, [call("scrollQuest")]*3)
        d.tap.assert_not_called()

    def test_short_label_is_for_logs_only(self):
        from game_packs.sgbh.tasks.report.report_goals import scan_label
        reader = self.daily.reader
        reader.read.side_effect = ["每日登录","每日登录","每日登录","日登录"]
        self.assertEqual(scan_label(reader,self.daily.last,"",584),"每日登录")
        self.assertEqual(scan_label(reader,self.daily.last,"",584),"")

    def test_scan_logs_rows_before_leaving_and_does_not_dispatch(self):
        d = self.daily
        d.browser.mode = "preview"
        d.frame.return_value = d.last
        d.reader.read.side_effect = lambda im, box, *args: "日常任务" if box[0] == 172 else {
            261:"同盟捐助20次18/20", 369:"未接入活动", 477:"采集100单位的木材3/100", 585:"采集4次"
        }[box[1]]
        d.daily_rows(resources={"煤矿"})
        lines = [c.args[0] for c in d.log.call_args_list]
        self.assertEqual(len(lines), 4)
        for row, reason in zip(lines, ["18/20 · 未执行，本次仅扫描采集", "未匹配任务规则", "未选该资源", "不单独派遣"]):
            self.assertIn("扫描明细 · 日常任务第1屏", row)
            self.assertIn(reason, row)
        d.tap.assert_not_called()

    def test_late_offline_reward_blocks_daily_icon(self):
        d = self.daily
        d.home = d.in_city = Mock(return_value=True)
        d.menu = lambda: d.tap.call_count == 2
        d.frame.return_value = d.last
        with patch("game_packs.sgbh.vision.map_controls.daily_point", return_value=(30,455)), \
             patch("game_packs.sgbh.tasks.report.quest.welcome", side_effect=[True,True,False]), \
             patch("game_packs.sgbh.tasks.report.quest.control", return_value=(236,659)):
            d.open_menu()
        self.assertEqual(d.tap.call_args_list,[call(236,659,3),call(30,455)])

    def test_daily_reopens_after_guide_swallowed_first_tap(self):
        d = self.daily
        d.home = d.in_city = Mock(return_value=True)
        d.menu = lambda: d.tap.call_count == 2
        d.frame.return_value = d.last
        with patch("game_packs.sgbh.vision.map_controls.daily_point", return_value=(30,455)):
            d.open_menu()
        self.assertEqual(d.tap.call_count,2)

    def test_daily_navigation_invalidates_old_frame_before_scroll(self):
        d = self.daily
        d.frame.return_value = d.last
        d.reader.read.side_effect = lambda image,box,*a: "日常任务" if box[0]==172 else {
            261:"同盟捐助20次0/20",369:"完成3次普通招募1/3",477:"采集250000单位的木材37095/250000"
        }.get(box[1],"研究1次科技0/1")
        follow = Mock(return_value=True)
        self.assertIsNone(d.daily_rows(follow))
        self.assertEqual([row[0].kind for row in follow.call_args.args[1]],["同盟捐助","招募","科研"])
        d.browser.request.assert_not_called()

    def test_daily_completed_resource_tick_is_not_missing_progress(self):
        image = self.page(160)
        image[586:618,26:451] = (200,206,225)
        cv2.polylines(image,[np.array([[394,654],[400,659],[411,649]])],False,(25,225,85),3)
        self.daily.reader.read.return_value = "采集250000单位的食物"
        self.assertEqual(list(self.daily.visible_daily_rows(image)),[])
        self.assertIn("已显示完成",str(self.daily.log.call_args_list))
        self.daily.tap.assert_not_called()

    def test_wood_strip_without_matching_button_retries_unreadable_title(self):
        image = self.page(160)
        image[586:618,26:451] = (200,206,225)
        wood = "采集250000单位的木材37095/250000"
        self.daily.reader.read.side_effect = ["", "采集250000单位的木材37O95/250000", wood]
        self.assertEqual(list(self.daily.visible_daily_rows(image)),[wood])
        self.daily.tap.assert_not_called()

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

    def test_daily_uses_configured_scroll_limit(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules,rule_session
        d = self.daily
        d.frame.side_effect = [self.page(201),self.page(220)] * 8
        d.reader.read.return_value = "日常任务"
        with rule_session(replace(current_rules(),report_scan_limit=8)):
            with self.assertRaisesRegex(Pause, "8屏"):
                d.daily_rows()
        self.assertEqual(d.browser.request.call_count,7)
        d.tap.assert_not_called()

    def test_unending_list_aborts_without_using_partial_results(self):
        d = self.daily
        d.frame.side_effect = [self.page(201), self.page(220)] * 8
        d.reader.read.return_value = "日常任务"
        with self.assertRaisesRegex(Pause, "16屏"):
            d.daily_rows()
        self.assertEqual(d.browser.request.call_count, 15)
        d.tap.assert_not_called()


class GatherExitTests(unittest.TestCase):
    def test_retry_only_when_daily_title_and_close_stay_visible(self):
        from game_packs.sgbh.tasks.daily.daily import leave_gather_list
        for title, expected in [("日常任务",2),("其他界面",1)]:
            d = Mock()
            d.menu.return_value = False
            d.home.side_effect = [False,False,True]
            d.reader.read.return_value = title
            leave_gather_list(d)
            self.assertEqual(d.guarded.call_count,expected)

    def test_unknown_exit_never_dispatches_or_repeats_close(self):
        from game_packs.sgbh.tasks.daily.daily import leave_gather_list
        d = Mock()
        d.menu.return_value = d.home.return_value = d.hit.return_value = False
        with self.assertRaisesRegex(Pause,"未确认返回地图"):
            leave_gather_list(d)
        d.guarded.assert_called_once()
        d.gather.assert_not_called()


class DailyCardTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready"))
        self.enterContext(patch("game_packs.sgbh.navigation.home_actions.daily_entry"))
        self.leave = self.enterContext(patch("game_packs.sgbh.tasks.daily.daily.leave_daily"))
        d = self.d = Mock(stop=None)
        d.last = np.zeros((846,476,3),dtype=np.uint8)
        d.in_city.return_value = False
        d.home.return_value = True
        d.arena_page.return_value = "演武场"
        d.scan.side_effect = lambda target: Daily.scan(d, target)
        d.visible_cards.return_value = {"每日任务": (351, True), "演武场": (559, False)}

    def test_arena_precedes_gather_even_when_panel_times_out(self):
        from game_packs.sgbh.tasks.report.quest import reference
        d = self.d
        # Replay the two offsets with a completed daily card and no arena stamp.
        template = reference("daily/2")
        d.refs = {2: template}
        d.last = template.copy()
        d.last[351:520] = template[391:560]
        d.last[559:728] = template[598:767]
        d.last[606:681,356:448] = 0
        d.visible_cards.side_effect = lambda: Daily.visible_cards(d)
        cards = Daily.visible_cards(d)
        self.assertEqual(cards["每日任务"], (351, True))
        self.assertEqual(cards["演武场"], (559, False))
        d.daily_rows.side_effect = Pause("任务面板未就绪")
        with self.assertRaisesRegex(Pause, "任务面板未就绪"):
            run(d, False, ["农舍", "演武场"])
        self.assertEqual(d.tap.call_args_list, [call(200,599,3), call(350,805,3), call(200,391,3)])
        d.fight.assert_called_once_with()
        self.leave.assert_called_once_with(d)
        d.browser.request.assert_not_called()

    def test_daily_cards_follow_horizontal_rounding(self):
        from game_packs.sgbh.tasks.report.quest import reference
        template = reference("daily/2")
        self.d.refs = {2:template}
        for dx in (-2,1,2):
            self.d.last = template.copy()
            self.d.last[558:727,20+dx:448+dx] = template[598:767,20:448]
            self.assertEqual(Daily.visible_cards(self.d)["演武场"][0],558)

    def test_completed_or_changed_card_never_clicked(self):
        d = self.d
        for first, second in [((559,True),(559,True)), ((559,False),(559,True)),
                              ((559,False),(552,False)), ((559,False),None)]:
            d.visible_cards.side_effect = [{"演武场":first}, {"演武场":second} if second else {}]
            run(d, False, ["演武场"])
            d.tap.assert_not_called()
            d.fight.assert_not_called()

    def test_partial_card_relocated_before_click(self):
        d = self.d
        d.last = np.zeros((846,476,3), np.uint8)
        d.visible_cards.side_effect = [{"演武场":(650,False)}] + [{"演武场":(610,False)}]*2
        run(d, False, ["演武场"])
        self.assertEqual(d.tap.call_args_list[0], call(200,650,3))
        d.fight.assert_called_once_with()
        d.daily_rows.assert_not_called()


class ArenaTests(unittest.TestCase):
    def setUp(self):
        from game_packs.sgbh.tasks.report.quest import reference
        self.d = Mock(spec=Daily)
        self.d.refs = {10: reference("daily/10")}
        self.d.pending_battle.return_value = False
        self.d.check_free_arena.side_effect = lambda: Daily.check_free_arena(self.d)
        self.d._arena_match.side_effect = lambda n, target: Daily._arena_match(self.d,n,target)
        self.d.arena_formation.side_effect = lambda: Daily.arena_formation(self.d)
        self.d.hit.side_effect = lambda n,*args: n != 11
        self.d.reader = Mock()
        self.d.last = reference("daily/7")
        self.d.reader.read.return_value = "今日剩余切磋次数:1"

    def test_composited_counter_and_five_rows_choose_the_matching_blue_button(self):
        d = self.d
        d.reader.read.side_effect = ["今日剩余切磋次数:5]", "今日剩余切磋次数:5",
                                     "《日剩余切磋次数:5,", "今日剩余切磋次数：5"]
        d.reader.arena_power.side_effect = [2573000,3617000,3529000,682000,350000,250000,
                                            2573000,250000]
        d.arena_frame.return_value = d.refs[10]
        Daily.fight(d, single=True)
        self.assertEqual([c.args[1] for c in d.reader.arena_power.call_args_list],
                         [None,0,1,2,3,4,None,4])
        d.report.assert_any_call("演武场 · 剩余 5 次，我方 257.3万，对手上限 237.3万，"
                                 "列表 361.7万、352.9万、68.2万、35万、25万")
        d.tap.assert_called_once_with(392,553,2)
        d.guarded.assert_not_called()

    def test_twenty_wan_boundary_uses_the_correct_row_without_reading_refresh(self):
        d = self.d
        d.reader.arena_power.side_effect = [2573000,2374000,2373000,3000000,None,None,2573000,2373000]
        d.arena_frame.return_value = d.refs[10]
        Daily.fight(d, single=True)
        d.tap.assert_called_once_with(392,298,2)
        self.assertTrue(all(c.args[1][1] < 170 for c in d.reader.read.call_args_list))
        d.guarded.assert_not_called()

    def test_count_retries_only_the_counter_and_rejects_refresh_or_price(self):
        d = self.d
        d.reader.read.side_effect = ["今日剩余切磋次数:5", "", "今日剩余切蹉次数5"]
        self.assertEqual(d.check_free_arena(),5)
        self.assertTrue(all(c.args[1][1] < 170 for c in d.reader.read.call_args_list))
        d.reader.read.side_effect = ["今日剩余切蹉次数:5", "今日剩东切磋次数:5", "今日剩余切磋次数:5"]
        self.assertEqual(d.check_free_arena(),5)
        self.assertEqual(d.reader.read.call_args.args[1], (147,137,152,31))
        for bad in ("免费刷新(0/5)", "5", "今日剩余切磋次数:51", "今日剩余切磋次数:6",
                    "购买切磋次数:5", "今日剩余切磋次数:5/5"):
            d.reader.read.side_effect = [bad,bad]
            with self.subTest(bad=bad), self.assertRaisesRegex(Pause,"免费次数"):
                d.check_free_arena()

    def test_count_change_or_disabled_button_prevents_selection(self):
        from game_packs.sgbh.tasks.report.quest import reference
        d = self.d
        for count, image in [(4,7),(5,11)]:
            d.last = reference(f"daily/{image}")
            d.reader.read.side_effect = ["今日剩余切磋次数:5"]*2 + [f"今日剩余切磋次数:{count}"]*2
            d.reader.arena_power.side_effect = [2573000,2373001,2373000,None,None,None,2573000,2373000]
            with self.subTest(count=count), self.assertRaisesRegex(Pause,"免费次数变化|切磋按钮"):
                Daily.fight(d)
        d.tap.assert_not_called()
        d._click.assert_not_called()

    def test_missing_conflicting_or_zero_attempt_counts_never_tap(self):
        for first, second in (("", ""), ("今日剩余切磋次数:0",)*2,
                              ("今日剩余切磋次数:1", "今日剩余切磋次数:2")):
            self.d.reader.read.side_effect = [first, second]
            with self.assertRaisesRegex(Pause, "免费次数"):
                Daily.fight(self.d)
        self.d.guarded.assert_not_called()
        self.d.tap.assert_not_called()

    def test_only_weakest_eligible_opponent_can_be_confirmed(self):
        self.d.reader.arena_power.side_effect = [2200000, 2400000, None, 2000000, 1900000, None,
                                                2200000, 1900000]
        self.d.arena_frame.return_value = self.d.refs[10]
        Daily.fight(self.d, single=True)
        self.d.tap.assert_called_once_with(392, 213+3*85, 2)
        self.d._click.assert_called_once_with(334,806)
        self.d.record.assert_called_once_with("切磋")
        self.d.exit_arena_result.assert_called_once_with(self.d.record.return_value)

    def test_changed_opponent_stops_before_battle(self):
        self.d.reader.arena_power.side_effect = [2200000, 1900000, None, None, None, None,
                                                2200000, 2400000]
        with self.assertRaisesRegex(Pause, "战力"):
            Daily.fight(self.d)
        self.d.record.assert_not_called()
        self.d.tap.assert_not_called()

    def test_weak_arena_template_requires_blue_button_and_two_exact_labels(self):
        from game_packs.sgbh.tasks.report.quest import reference
        for label,expected in (("购买",False),("切磋",True)):
            d=self.d
            d.last=reference("daily/7")
            d.hit.side_effect=lambda n,*args: n not in (7,11)
            d.reader.arena_power.side_effect=[2200000,1900000,None,None,None,None,2200000,1900000]
            d.reader.read.side_effect=lambda im,box,*a: label if box[0]==349 else "今日剩余切磋次数:1"
            d.arena_frame.return_value=d.refs[10]
            if expected:
                Daily.fight(d, single=True)
                d.tap.assert_called_once_with(392,213,2)
            else:
                with self.assertRaisesRegex(Pause,"切磋按钮"):
                    Daily.fight(d)
                d.tap.assert_not_called()

    def test_resume_from_rankings_and_respect_preview(self):
        d = self.d
        d.stop, d.browser, d.log = None, Mock(mode="background"), Mock()
        d.home.return_value = d.menu.return_value = False
        d.arena_page.return_value = "演武场"
        d.arena_list.side_effect = [False, False, True]
        with patch("game_packs.sgbh.navigation.web_ready.wait_ready"), patch("game_packs.sgbh.tasks.daily.daily.arena_result", return_value=False):
            run(d, True, ["演武场"])
            d.tap.assert_not_called()
            d.fight.assert_not_called()
            run(d, False, ["演武场"])
        d.tap.assert_called_once_with(350,805,3)
        d.fight.assert_called_once_with()

    def test_resume_only_from_arena_list_and_respect_preview(self):
        d = self.d
        d.stop = None
        d.browser = Mock(mode="background")
        d.log = Mock()
        d.home.return_value = d.menu.return_value = False
        d.arena_list.return_value = True
        with patch("game_packs.sgbh.navigation.web_ready.wait_ready"):
            run(d, True, ["演武场"])
            d.fight.assert_not_called()
            run(d, False, ["演武场"])
        d.fight.assert_called_once_with()
        d.scan.assert_not_called()
        d.tap.assert_not_called()

    def test_one_frame_of_green_start_is_not_enough(self):
        self.d.reader.arena_power.side_effect = [2299000, 2452000, 2743000, 1767000, 1542000, 548000,
                                                2299000, 548000]
        self.d.arena_formation.side_effect = [True] + [False]*11
        with self.assertRaisesRegex(Pause, "开始战斗"):
            Daily.fight(self.d)
        self.d.tap.assert_called_once_with(392,553,2)
        self.d.record.assert_not_called()


class ReportArenaTests(unittest.TestCase):
    def test_small_arena_label_requires_list_and_matching_counts(self):
        from game_packs.sgbh.tasks.report.quest import reference
        class Frame(np.ndarray):
            pass
        d = Daily.__new__(Daily)
        d.refs = {n:reference(f"daily/{n}") for n in (7,11)}
        d.reader = Mock()
        d.last = d.refs[7].copy().view(Frame)
        d.last.source_pixels = cv2.resize(d.last,(280,496))
        for tail in ("1","0","2","11","购买:1"):
            d.reader.read.side_effect = ["令日剩余次:1","令日剩余切次:"+tail]
            if tail=="1":
                self.assertEqual(d.check_free_arena(),1)
            else:
                with self.assertRaises(Pause):
                    d.check_free_arena()
        d.last[142:167,150:282] = 0
        d.reader.read.side_effect = ["令日剩余次:1"]*2
        with self.assertRaises(Pause):
            d.check_free_arena()

    def test_scaled_arena_entry_and_list(self):
        from game_packs.sgbh.tasks.daily.daily import open_arena_list
        d = self.d
        def scaled(n):
            small = cv2.resize(d.refs[n], (279,496), interpolation=cv2.INTER_AREA)
            encoded = cv2.imencode(".webp", small, [cv2.IMWRITE_WEBP_QUALITY,80])[1]
            return cv2.resize(cv2.imdecode(encoded,1), (476,846))
        lobby, opponents = scaled(6), scaled(7)
        d.last = lobby
        self.assertEqual(d.arena_page(), "演武场")
        d.last = opponents
        self.assertEqual(d.arena_page(), "列表")
        d.tap = Mock()
        frames = iter([None, lobby, opponents, lobby, lobby, opponents])
        def capture(delay):
            d.last = next(frames)
            if d.last is None:
                d.last = np.zeros_like(lobby)
            return d.last
        d.arena_frame = capture
        open_arena_list(d)
        d.tap.assert_called_once_with(350,805,3)
        self.assertIs(d.last, opponents)

    def test_arena_entry_does_not_click_overlay_or_retry_input(self):
        from game_packs.sgbh.tasks.daily.daily import open_arena_list
        d = self.d
        d.arena_frame = Mock()
        d.tap = Mock()
        d.last = d.refs[6] // 2
        with self.assertRaisesRegex(Pause, "未核实演武场"):
            open_arena_list(d)
        d.last = d.refs[7]
        open_arena_list(d)
        d.tap.assert_not_called()
        d.last = d.refs[6]
        with self.assertRaisesRegex(Pause, "不重复点击"):
            open_arena_list(d)
        d.tap.assert_called_once_with(350,805,3)

    def setUp(self):
        from game_packs.sgbh.tasks.report.quest import reference
        directory = Path(self.enterContext(TemporaryDirectory()))
        d = self.d = Daily(Mock(), Mock(), directory, log=Mock())
        self.addCleanup(d.db.close)
        d.refs = {n:reference(f"daily/{n}") for n in (6,7,8,10,11,12,15,18,21)}
        d.refs["formation"] = d.refs[8].copy()
        d.reader.read.side_effect = lambda image, box, *args: {
            (143,138,158,31): "今日剩余切磋次数:1",
            (150,139,149,30): "今日剩余切磋次数:1",
            (172,67,136,46): "日常任务",
            (155,783,165,47): "点击任意位置退出",
            (154,689,174,45): "免费刷新(0/5)",
        }.get(box,"")
        d.reader.arena_power.side_effect = [2146000,2765000,2027000,1691000,908000,481000,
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

    def daily_sequence(self, *states):
        """Advance only on a click. Each returned list has its own count and opponents."""
        d = self.d
        pages = iter(states)
        self.remaining = []

        def advance():
            page = next(pages)
            if isinstance(page, tuple):
                count, powers = page
                self.remaining.append(count)
                d.last = d.refs[11 if count == 0 else 7].copy()
                d.reader.read.side_effect = lambda image, box, *args: (
                    f"今日剩余切磋次数:{count}" if box[1] in (137,138,139) else "")
                d.reader.arena_power.side_effect = lambda image, row: 2573000 if row is None else powers[row]
            else:
                d.last = d.refs[page]

        def click(x,y):
            self.clicks.append((x-484,y-182))
            advance()

        advance()
        d.frame = lambda delay=0: d.last
        d.browser.click.side_effect = click

    def test_daily_uses_five_free_attempts_and_leaves_only_after_zero(self):
        from game_packs.sgbh.tasks.daily.daily import run_daily_arena
        d = self.d
        d.scan = Mock(return_value={"演武场":(559,False)})
        d.menu = Mock(return_value=False)
        self.daily_sequence(15,6,
            (5,[3617000,3529000,682000,350000,250000]),8,10,10,
            (4,[2201000,2547000,1969000,993000,1619000]),8,10,
            (3,[350000,250000,3617000,3529000,682000]),8,10,
            (2,[2374000,2380000,2373000,2600000,2700000]),8,10,
            (1,[682000,2700000,2374000,2547000,1619000]),8,10,
            (0,[]),6,15)
        with patch("game_packs.sgbh.navigation.town_queue.queue_map",side_effect=lambda im: im is d.refs[15]):
            run_daily_arena(d,resume_gather=True)
        self.assertEqual(self.remaining,[5,4,3,2,1,0])
        self.assertEqual([y for x,y in self.clicks if x==392],[553,468,298,383,213])
        self.assertEqual(self.clicks.count((334,806)),5)
        self.assertEqual(self.clicks.count((236,734)),6)
        self.assertEqual(self.clicks[-2:],[(439,112),(50,811)])
        self.assertEqual(len(self.clicks),20)
        self.assertEqual(d.count("切磋"),5)
        self.assertFalse(d.pending_battle())
        self.assertEqual(d.count("refresh"),0)
        d.log.assert_any_call("演武场 · 剩余 0 次，今日免费切磋已用完")

    def test_daily_unchanged_increased_unreadable_or_skipped_counts_do_not_repeat(self):
        for after in (4,5,"?",2):
            self.clicks.clear()
            self.daily_sequence((4,[250000]*5),8,10,(after,[]))
            with self.subTest(after=after), self.assertRaisesRegex(Pause,"次数"):
                self.d.fight()
            self.assertEqual(self.clicks,[(392,213),(334,806),(236,734)])

    def test_daily_reopens_verified_arena_after_result_and_rechecks_power(self):
        self.daily_sequence((2,[250000]*5),8,10,6,(1,[2700000]*4+[682000]),8,10,(0,[]))
        self.assertTrue(self.d.fight())
        self.assertEqual(self.clicks,[(392,213),(334,806),(236,734),(350,805),
                                      (392,553),(334,806),(236,734)])

    def test_daily_waits_out_stale_count_and_never_reopens_after_last_attempt(self):
        d = self.d
        self.daily_sequence((2,[250000]*5),8,10,(1,[350000]*5),8,10,6)
        read = d.check_free_arena
        stale = [2,2]
        def delayed(**kwargs):
            if kwargs.get("allow_zero") and stale:
                return stale.pop()
            return read(**kwargs)
        d.check_free_arena = delayed
        self.assertTrue(d.fight())
        self.assertFalse(stale)
        self.assertEqual(self.clicks,[(392,213),(334,806),(236,734)]*2)

    def test_daily_stop_or_ambiguous_history_prevents_another_attempt(self):
        d = self.d
        self.daily_sequence((3,[250000]*5),8,10,(2,[]))
        with patch.object(d,"next_arena_count",side_effect=InterruptedError), self.assertRaises(InterruptedError):
            d.fight()
        self.assertEqual(self.clicks,[(392,213),(334,806),(236,734)])
        self.clicks.clear()
        self.daily_sequence((2,[250000]*5),8,6)
        with patch.object(d,"verify_arena_history",return_value=False), patch.object(d,"next_arena_count") as after:
            self.assertFalse(d.fight())
            after.assert_not_called()
        self.assertTrue(d.pending_battle())
        self.assertEqual(self.clicks,[(392,213),(334,806)])

    def test_daily_can_stop_after_one_or_when_no_safe_opponent_remains(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        for enabled in (False,True):
            self.clicks.clear()
            self.daily_sequence((5,[250000]*5),8,10,(4,[2374000]*5))
            with rule_session(replace(current_rules(),arena_use_all_free=enabled,arena_free_refresh_limit=0)):
                if enabled:
                    with self.assertRaisesRegex(Pause,"免费刷新"):
                        self.d.fight()
                else:
                    self.assertTrue(self.d.fight())
            self.assertEqual(self.clicks,[(392,213),(334,806),(236,734)])

    def test_report_threshold_tracks_only_this_confirmed_goal_today(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        from game_packs.sgbh.tasks.report.report_goals import parse_goal
        goal = parse_goal("演武场胜利130场121/130")
        target = ("支线任务", goal)
        d = self.d
        def powers(gap):
            d.reader.arena_power.side_effect = [2200000]+[2200000-gap]*5+[2200000,2200000-gap]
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

    def test_history_waits_for_popup_without_clicking_again(self):
        self.history_screen()
        with patch.object(self.d,"arena_history_open",side_effect=[False,False,True,True,True]):
            self.assertTrue(self.replay(7,8,11,6,"history",6,15))
        self.assertEqual(self.clicks.count((439,82)),1)
        self.assertEqual(self.clicks.count((334,806)),1)

    def test_missed_result_checks_latest_attack_then_returns_without_replay(self):
        self.history_screen()
        self.assertTrue(self.replay(7,8,11,6,"history",6,15))
        self.assertEqual(self.clicks, [(392,553),(334,806),(439,112),(439,82),(439,119),(50,811)])
        self.assertFalse(self.d.pending_battle())
        self.d.log.assert_any_call("演武场 · 切磋记录核实本场胜利")

    def test_interrupted_report_rechecks_history_without_starting_again(self):
        from game_packs.sgbh.tasks.report.report_goals import parse_goal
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
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        self.d.reader.arena_power.side_effect = [2200000]+[2400000]*5
        with rule_session(replace(current_rules(),arena_free_refresh_limit=0)):
            self.assertFalse(self.replay(7,6,15))
        self.assertEqual(self.clicks, [(439,112),(50,811)])
        self.assertEqual(self.d.count("refresh"), 0)

    def test_missing_title_and_placeholder_powers_use_list_only(self):
        self.d.refs["formation"][:65] = 0
        self.d.reader.arena_power.side_effect = [2358000,2713000,2663000,3183000,1681000,209000,
                                                2358000,209000]
        self.assertTrue(self.replay(7,"formation",10,11,6,15))
        self.assertEqual(self.clicks[:3], [(392,553),(334,806),(236,734)])
        self.assertTrue(all(args[0] is self.d.refs[7] for args, _ in self.d.reader.arena_power.call_args_list))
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
        self.d.reader.arena_power.assert_not_called()

    def test_retry_disabled_does_not_resubmit_battle_or_exit(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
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
        d.fight(single=True)
        self.assertFalse(d.pending_battle())
        self.assertEqual(d.browser.click.call_args_list,
                         [call(876,735),call(818,988),call(720,916)])

    def test_daily_result_preview_is_read_only_then_execution_recovers(self):
        d = self.d
        d.last = d.refs[10]
        d.record("切磋")
        with patch("game_packs.sgbh.navigation.web_ready.wait_ready"), patch.object(d,"report_arena") as arena:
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

    def test_arena_recognizes_decimal_and_whole_wan_in_separate_rows(self):
        from game_packs.sgbh.tasks.report.quest import reference
        image = reference("daily/7")
        self.reader.read = Mock(side_effect=["2146万","214·6万","214,6万"])
        self.assertEqual(self.reader.arena_power(image,None),2146000)
        self.assertTrue(all(c.args[1][1] >= 645 for c in self.reader.read.call_args_list))
        self.reader.read = Mock(return_value="217万")
        self.assertEqual(self.reader.arena_power(reference("daily/11"),3),2170000)
        self.reader.read = Mock(return_value="48.1万")
        self.assertEqual(self.reader.arena_power(image,4),481000)

    def test_small_opponent_rechecks_preserve_decimal_and_unit(self):
        from game_packs.sgbh.tasks.report.quest import reference
        class Frame(np.ndarray):
            pass
        im = reference("daily/7").copy().view(Frame)
        im.source_pixels = cv2.resize(im,(280,496))
        for raw,expected in (("48.1万",481000),("4.1万",None),("481万",None),("48.1",None)):
            self.reader.read = Mock(side_effect=lambda frame,*args: "" if frame is im else raw)
            self.assertEqual(self.reader.arena_power(im,4),expected)
        self.reader.read = Mock(side_effect=[""]*7+["48.1万","46.1万"])
        self.assertIsNone(self.reader.arena_power(im,4))

    def test_arena_rejects_lost_digits_or_unit_and_conflicting_powers(self):
        from game_packs.sgbh.tasks.report.quest import reference
        image = reference("daily/7")
        for raw in ("2146万","14.6万","214.6","2146","1218",""):
            with self.subTest(raw=raw):
                self.reader.read = Mock(return_value=raw)
                self.assertIsNone(self.reader.arena_power(image,None))
        self.reader.read = Mock(side_effect=["214.6万","214.8万"])
        self.assertIsNone(self.reader.arena_power(image,None))
        self.reader.read = Mock()
        self.assertIsNone(self.reader.arena_power(np.zeros_like(image),None))
        self.reader.read.assert_not_called()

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
        with patch("game_packs.sgbh.tasks.daily.daily.time.sleep") as wait, self.assertLogs("ice", level="ERROR"):
            self.assertEqual(self.reader.read(self.frame, self.box, 1), "日常任务")
        self.assertIsNone(self.reader.engine)
        self.assertEqual(self.reader.recognize.call_count, 2)
        wait.assert_called_once_with(.3)

    def test_persistent_failure_stops_with_original_error(self):
        error = OSError("RPC unavailable 0x800706BA")
        self.reader.recognize = Mock(side_effect=error)
        with patch("game_packs.sgbh.tasks.daily.daily.time.sleep"), self.assertLogs("ice", level="ERROR") as logs:
            with self.assertRaisesRegex(Pause, "连续失败 3 次.*0x800706BA") as raised:
                self.reader.read(self.frame, self.box, 1)
        self.assertIs(raised.exception.__cause__, error)
        self.assertEqual(self.reader.recognize.call_count, 3)
        self.assertEqual(len(logs.output), 3)
        self.assertIn("logs/errors.log", str(raised.exception))

    def test_drawer_label_retry_retains_same_pixels_and_positions(self):
        labels = [("出征队列2/3", 55, 140)]
        self.reader.recognize = Mock(side_effect=[OSError("RPC unavailable"), labels])
        with patch("game_packs.sgbh.tasks.daily.daily.time.sleep"), self.assertLogs("ice",level="ERROR"):
            self.assertEqual(self.reader.labels(self.frame), labels)
        first, second = self.reader.recognize.call_args_list
        self.assertIs(first.args[0], second.args[0])
        self.assertEqual(first.kwargs["positions"], (2,2))
        self.assertEqual(first.kwargs, second.kwargs)

    def test_configuration_failure_is_not_retried(self):
        self.reader.recognize = Mock(side_effect=Pause("中文 OCR 语言包缺失"))
        with patch("game_packs.sgbh.tasks.daily.daily.time.sleep") as wait:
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

    @unittest.skipIf(sys.platform == "darwin", "WinRT only")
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

    @unittest.skipIf(sys.platform == "darwin", "WinRT only")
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
        from game_packs.sgbh.tasks.daily.daily import text_pixels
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
