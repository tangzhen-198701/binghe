"""Offline report navigation with real row/button detection and simulated OCR."""
from dataclasses import replace
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from gameplay import current_rules, rule_session
from main_task import MainTask
from quest import read_task, reference, rows
from report_goals import Goal, parse_goal


class GoalTextTests(unittest.TestCase):
    def test_research_requires_own_incomplete_counter(self):
        self.assertEqual(parse_goal("研究1次科技0/1"),Goal("科研","研究1次科技",0,1))
        for text in ("研究1次科技1/1","研究1次科技0/2","研究1次科技","同盟研究1次科技0/1",
                     "太学院等级达到20级19/20","捐献1次科技0/1"):
            self.assertIsNone(parse_goal(text))

    def test_gather_needs_an_unfinished_matching_quantity_and_resource(self):
        for name, resource, total in (("食物","农舍",250000),("木材","伐木场",250000),
                                      ("煤","煤矿",125000),("铁","铁矿",75000)):
            title = f"采集{total}单位的{name}"
            self.assertEqual(parse_goal(f"{title}0/{total}"),
                             Goal("采集",title,0,total,resource=resource))
            for counter in (f"{total}/{total}", f"0/{total+1}", "1/0", "0", "1/2领取"):
                self.assertIsNone(parse_goal(title+counter))
        for text in ("获得75000单位的铁0/75000","采集3次0/3","采集75000单位的银0/75000"):
            self.assertIsNone(parse_goal(text))

    def test_progress_and_goal_type(self):
        for raw, expected in [
            ("演武场胜利130场117/130", Goal("演武场", "演武场胜利130场", 117, 130)),
            ("演武场挑战3场0/3", Goal("演武场", "演武场挑战3场", 0, 3)),
            ("在演武场中切磋5次(2/5)", Goal("演武场", "在演武场中切磋5次", 2, 5)),
            ("讨伐通过35一10关349/350", Goal("讨伐", "讨伐通过35一10关", 349, 350)),
            ("讨伐通过35-10关349/350", Goal("讨伐", "讨伐通过35-10关", 349, 350)),
            ("拥有2件20级传奇装备1/2", Goal("武器", "拥有2件20级传奇装备", 1, 2, 20, "传奇")),
            ("拥有1件20级传奇装备0/1", Goal("武器", "拥有1件20级传奇装备", 0, 1, 20, "传奇")),
            ("强化普通武器3次1/3", Goal("武器", "强化普通武器3次", 1, 3)),
            ("强化3次武将装备1/3", Goal("武器","强化3次武将装备",1,3)),
            ("进行装备强化1次0/1", Goal("武器","进行装备强化1次",0,1)),
            ("将武将装备强化至20级0/1", Goal("武器","将武将装备强化至20级",0,1,20)),
            ("将2件武将装备升级至20级0/2", Goal("武器", "将2件武将装备升级至20级", 0, 2, 20)),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(parse_goal(raw), expected)

    def test_missing_mismatched_completed_or_unrelated_progress_is_ignored(self):
        for raw in ("演武场挑战3场", "演武场挑战3场0/2", "演武场胜利130场130/130",
                    "讨伐通过35一10关", "讨伐通过35-10关350/350", "讨伐通过35-10关351/350",
                    "拥有1件20级传奇装备", "拥有2件20级传奇装备1/1", "强化普通武器3次0/4",
                    "演武场挑战3场0/3领取", "购买演武场次数3次0/3", "击败5次20级流寇0/5",
                    "将武将装备强化至20级0/3","强化3次武将装备3/3"):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_goal(raw))


def page(top=None, *, offset=0):
    image = np.full((846,476,3), 233, np.uint8)
    controls = [("main",120,743), ("daily",365,743), ("close",449,90)]
    if top is not None:
        image[top:top+32,26:451] = (200,206,225)
        controls.append(("go",400,top+70+offset))
    for name,x,y in controls:
        icon = reference("tab_"+name)
        h,w = icon.shape[:2]
        left,upper = x-w//2,y-h//2
        image[upper:upper+h,left:left+w] = icon
    return image


class GoalNavigationTests(unittest.TestCase):
    def setUp(self):
        self.phone, self.reader, self.tap, self.stop, self.log = [Mock() for _ in range(5)]
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.reader.labels.return_value = []
        self.reader.read.side_effect = self.read
        self.text = "演武场胜利130场121/130"
        self.title = "主线任务"
        self.screen = page(612)
        self.daily = self.enterContext(patch("main_task.Daily"))
        self.improve = Mock()
        self.enterContext(patch.dict(sys.modules, equipment=SimpleNamespace(improve=self.improve)))
        self.enterContext(rule_session(replace(current_rules(), main_objectives=("演武场","讨伐","武器"))))
        self.enterContext(patch("main_task.load_preferences",
                                return_value=SimpleNamespace(allow_equipment_fodder=True)))
        self.main = MainTask(self.reader, self.frame, self.tap, self.stop, self.log, 500, Mock())
        self.main.campaign, self.main.leave = Mock(), Mock()

    def frame(self):
        return self.screen

    def read(self, image, box, *args):
        if box == (172,67,136,46):
            return self.title
        if box[2:] == (440,36):
            return self.text
        if box[2:] == (56,28):
            return "前往"
        return ""

    def candidates(self):
        other = []
        self.assertEqual(list(rows(self.reader,self.screen,other)), [])
        return other

    def follow(self):
        return self.main.follow(self.phone,self.screen,self.title,self.candidates())

    def test_research_go_opens_acceleration_directly_and_pending_blocks_replay(self):
        self.title, self.text, self.screen = "日常任务","研究1次科技0/1",page(393)
        self.main.policy = replace(self.main.policy,main_objectives=("科研",))
        daily = self.daily.return_value
        daily.count.side_effect = [0,1]
        with patch("research.accelerate",return_value=8) as run:
            self.assertTrue(self.follow())
            self.main.tried.clear()
            self.assertFalse(self.follow())
            run.assert_called_once_with(self.main,daily,"科研加速·日常任务·研究1次科技·0/1")
        self.tap.assert_called_once_with(400,463,3)
        self.main.leave.assert_not_called()
        from research import check_progress
        with patch("research.Daily",return_value=daily):
            check_progress(self.main,self.phone,self.screen,self.title)
            daily.confirm.assert_not_called()
            self.text = "研究1次科技1/1"
            check_progress(self.main,self.phone,self.screen,self.title)
            daily.confirm.assert_called_once_with(8)
            self.assertIsNone(self.main.research_check)

    def test_daily_challenge_and_side_victory_share_one_attempt(self):
        self.title, self.text, self.screen = "日常任务", "演武场挑战3场0/3", page(393)
        self.daily.return_value.report_arena.return_value = False
        self.assertTrue(self.follow())
        self.title, self.text, self.screen = "主线任务", "演武场胜利130场121/130", page(612)
        self.assertFalse(self.follow())
        self.tap.assert_called_once_with(400,463,3)
        self.daily.return_value.report_arena.assert_called_once_with(
            target=("日常任务", parse_goal("演武场挑战3场0/3")))
        self.daily.return_value.db.close.assert_called_once_with()

    def test_gather_go_uses_the_right_row_once_and_respects_budget_and_history(self):
        self.title, self.screen = "日常任务", page(393)
        self.main.policy = replace(self.main.policy,main_objectives=("采集",),gather_limit=2)
        bot = self.daily.return_value
        bot.count.side_effect = lambda name: int(name == "煤矿")
        bot.report_gather.return_value = True
        for name, expected in (("煤",False),("食物",True),("食物",False),("铁",True),("木材",False)):
            self.text = f"采集75000单位的{name}0/75000"
            self.assertEqual(self.follow(),expected)
        self.assertEqual([c.args[0] for c in bot.report_gather.call_args_list],["农舍","铁矿"])
        self.assertEqual(self.tap.call_count,2)
        self.tap.assert_called_with(400,463,3)

    def test_gather_disabled_changed_counter_and_zero_limit_never_go(self):
        self.title, self.screen = "日常任务", page(393)
        self.text = "采集125000单位的煤0/125000"
        self.assertFalse(self.follow())
        self.main.policy = replace(self.main.policy,main_objectives=("采集",),gather_limit=0)
        self.assertFalse(self.follow())
        self.main.policy = replace(self.main.policy,gather_limit=3)
        old = self.candidates()
        self.text = "采集125000单位的煤500/125000"
        self.assertFalse(self.main.follow(self.phone,self.screen,self.title,old))
        self.tap.assert_not_called()
        self.daily.assert_not_called()

    def test_campaign_and_equipment_are_separate_and_honor_material_preference(self):
        self.screen, self.text = page(410), "讨伐通过35一10关349/350"
        self.assertTrue(self.follow())
        self.main.campaign.assert_called_once_with()
        self.screen, self.text = page(396), "拥有2件20级传奇装备1/2"
        self.main.preferences.allow_equipment_fodder = False
        self.assertFalse(self.follow())
        self.improve.assert_not_called()
        self.tap.assert_called_once_with(400,480,3)
        self.main.preferences.allow_equipment_fodder = True
        self.assertTrue(self.follow())
        self.assertFalse(self.follow())
        self.improve.assert_called_once_with(self.main,self.daily.return_value,parse_goal(self.text))
        self.assertEqual(self.main.leave.call_count, 2)

    def test_clipped_rows_missing_progress_and_completed_rows_cannot_navigate(self):
        self.screen = page(670)
        self.assertFalse(self.follow())
        self.screen = page(393)
        for text in ("演武场挑战3场","演武场挑战3场3/3","拥有1件20级传奇装备","讨伐通过35-10关"):
            self.text = text
            self.assertFalse(self.follow())
        self.tap.assert_not_called()
        self.daily.assert_not_called()

    def test_pinned_campaign_also_requires_progress_and_fresh_confirmation(self):
        self.screen = page(146)
        self.reader.labels.return_value = [("主线任务",210,120), ("支线任务",200,260)]
        def read(image, box, *args):
            if box in ((0,120,476,70),(12,148,455,40)):
                return self.text
            return self.read(image,box,*args)
        self.reader.read.side_effect = read
        self.text = "讨伐通过35-10关"
        self.assertFalse(self.main.attempt(self.screen))
        self.assertFalse(self.follow())
        self.tap.assert_not_called()
        self.text = "讨伐通过35-10关349/350"
        self.assertTrue(self.follow())
        self.tap.assert_called_once_with(400,216,3)
        self.main.campaign.assert_called_once_with()

    def test_fresh_page_must_match_title_progress_and_same_button(self):
        original = self.screen
        candidates = self.candidates()
        self.assertEqual(len(candidates), 1)
        for change in ("title","counter","moved","neighbor","label"):
            with self.subTest(change=change):
                self.screen = page(612,offset={"moved":-4,"neighbor":-108}.get(change,0))
                self.title = "日常任务" if change=="title" else "主线任务"
                self.text = "演武场胜利130场122/130" if change=="counter" else "演武场胜利130场121/130"
                def read(image, box, *args):
                    if change=="label" and image is self.screen and box[2:]==(56,28):
                        return "领取"
                    return self.read(image,box,*args)
                self.reader.read.side_effect = read
                self.assertFalse(self.main.follow(self.phone,original,"主线任务",candidates))
                self.assertFalse(self.main.tried)
        self.tap.assert_not_called()
        self.daily.assert_not_called()

    def scan(self, navigate=True):
        # Every reopening starts from the map. Only the second side page has a goal.
        city, first, second = reference("raid35"), page(), page(612)
        self.screen = city
        self.actions = []
        def tap(x,y,delay):
            self.actions.append((x,y))
            if (x,y) == (32,691):
                self.assertIs(self.screen,city)
                self.title, self.screen = "主线任务", first
            elif y == 743:
                self.title, self.screen = ("主线任务" if x==120 else "日常任务"), first
            elif (x,y) in ((400,682),(449,90)):
                self.screen = city
            else:
                self.fail(f"Unexpected click {(x,y)}")
        def scroll(command):
            self.assertEqual(command,"scrollQuest")
            if self.title == "主线任务":
                self.screen = second
        self.tap.side_effect = tap
        self.phone.request.side_effect = scroll
        result = read_task(self.phone,self.reader,self.frame,self.tap,self.stop,self.log,navigate,self.main)
        self.assertEqual(result, [])
        self.assertIs(self.screen,city)
        self.assertGreater(self.phone.request.call_count, 0)

    def test_scroll_then_reopen_and_rescan_without_repeating_battle(self):
        self.daily.return_value.report_arena.return_value = False
        self.scan()
        self.assertEqual(self.actions.count((32,691)), 2)
        self.assertEqual(self.actions.count((400,682)), 1)
        self.daily.return_value.report_arena.assert_called_once_with(
            target=("支线任务",parse_goal(self.text)))
        self.log.assert_any_call("支线任务 · 演武场胜利130场 121/130")

    def test_same_counter_after_confirmed_battle_retries_once_then_rescans(self):
        daily = self.daily.return_value
        daily.report_arena.return_value = True
        daily.arena_retry = False
        self.scan()
        self.assertEqual(self.actions.count((32,691)), 3)
        self.assertEqual(self.actions.count((400,682)), 2)
        self.assertEqual(daily.report_arena.call_count, 2)
        self.assertIsNone(self.main.arena_check)

    def test_counter_advance_does_not_retry_or_mix_challenges_with_wins(self):
        daily = self.daily.return_value
        daily.report_arena.return_value = True
        daily.arena_retry = False
        self.assertTrue(self.follow())
        self.title, self.text = "日常任务", "演武场挑战3场0/3"
        self.assertFalse(self.follow())
        self.title, self.text = "主线任务", "演武场胜利130场122/130"
        self.assertFalse(self.follow())
        self.log.assert_any_call("演武场 · 演武场胜利130场 进度 121 → 122/130")
        self.assertIsNone(self.main.arena_check)
        self.assertEqual(daily.report_arena.call_count, 1)

    def test_completed_counter_before_reward_is_not_another_battle(self):
        self.daily.return_value.report_arena.return_value = True
        self.text = "演武场胜利130场129/130"
        self.assertTrue(self.follow())
        self.text = "演武场胜利130场130/130"
        self.main.arena_reward(self.screen, self.title, 682)
        self.assertIsNone(self.main.arena_check)
        self.log.assert_any_call("演武场 · 演武场胜利130场 129 → 130/130，已完成")
        self.assertFalse(self.follow())

    def test_prior_retry_or_ambiguous_progress_never_retries_this_round(self):
        daily = self.daily.return_value
        daily.report_arena.return_value = daily.arena_retry = True
        self.assertTrue(self.follow())
        for bad in ("演武场胜利130场", "演武场挑战130场121/130", "演武场胜利130场121/130"):
            self.text = bad
            self.assertFalse(self.follow())
        self.assertEqual(daily.report_arena.call_count, 1)

    def test_scan_only_never_follows_a_goal(self):
        self.scan(navigate=False)
        self.assertNotIn((400,682),self.actions)
        self.assertFalse(self.main.attempted)
        self.daily.assert_not_called()

    def test_disabled_goal_is_ignored_even_after_scrolling(self):
        self.main.policy = replace(self.main.policy, main_objectives=())
        self.scan()
        self.assertNotIn((400,682),self.actions)
        self.daily.assert_not_called()
