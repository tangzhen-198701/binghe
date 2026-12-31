"""Offline report navigation with real row/button detection and simulated OCR."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.report.quest import read_task, reference, rows
from game_packs.sgbh.tasks.report.report_goals import Goal, parse_goal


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
        self.daily = self.enterContext(patch("game_packs.sgbh.tasks.report.main_task.Daily"))
        self.improve = self.enterContext(patch("game_packs.sgbh.tasks.hero.equipment.improve"))
        self.enterContext(rule_session(replace(current_rules(), main_objectives=("演武场","讨伐","武器"))))
        self.enterContext(patch("game_packs.sgbh.tasks.report.main_task.load_preferences",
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

    def test_training_and_arena_screenshot_rows(self):
        self.main.policy = replace(self.main.policy, main_objectives=("训练","演武场"), train_troops=True)
        self.main.build_db = Mock()
        self.text = "训练100000位5级以上的步兵68177/100000"
        with patch("game_packs.sgbh.tasks.city.troop_training.follow_training") as train:
            self.assertTrue(self.follow())
            goal = train.call_args.args[-1]
            self.assertEqual((goal.camp,goal.level,goal.done,goal.total),("步兵营",5,68177,100000))
            self.assertFalse(self.follow())
            train.assert_called_once()
            self.text = "训练30个弓兵0/30"
            self.assertTrue(self.follow())
            self.assertEqual(train.call_args.args[-1].camp,"弓兵营")
            self.assertFalse(self.follow())
            for text in ("训练30个弓兵30/30","训练30个弓兵0/31","训练30个步兵"):
                self.assertIsNone(parse_goal(text))
        self.text = "演武场胜利200场181/200"
        self.assertTrue(self.follow())
        self.daily.return_value.report_arena.assert_called_once_with(
            target=("支线任务", Goal("演武场","演武场胜利200场",181,200)))
        for text in ("训练100000位5级以上的步兵100000/100000","训练100000位5级以上的步兵68177/10000",
                     "训练100000位5级以上的步兵","训练10位0级以上的骑兵2/10","训练10位5级以上的士兵1/10"):
            self.assertIsNone(parse_goal(text))
        self.assertEqual(parse_goal("训练10位5级以上的弓兵0/10").camp, "弓兵营")

    def test_daily_failed_donation_then_free_recruit_research_and_wood(self):
        from game_packs.sgbh.tasks.daily.daily import daily_actions, daily_targets
        d = Mock(reader=self.reader,stop=self.stop,log=self.log)
        d.frame.side_effect = lambda *args: self.screen
        d.scan.return_value = {"每日任务": (350, False)}
        d.count.return_value = self.daily.return_value.count.return_value = 0
        d.has_pending.return_value = False
        self.title, self.screen = "日常任务", page(393)
        policy = replace(current_rules(),main_objectives=("同盟捐助","招募","科研"))
        follow = daily_actions(d,policy,policy.main_objectives)
        pages = iter(["同盟捐助20次0/20","完成3次普通招募2/3","研究1次科技0/1","研究1次科技1/1"])
        def read_rows(action, resources):
            self.assertEqual(resources, {"伐木场"})
            self.text = next(pages)
            if action(self.screen,self.candidates()):
                return None
            return ["采集250000单位的木材37095/250000"]
        d.daily_rows.side_effect = read_rows
        with patch("game_packs.sgbh.tasks.alliance.alliance_daily.report_donation",return_value=False) as donate, \
             patch("game_packs.sgbh.tasks.daily.recruitment.recruit") as recruit, patch("game_packs.sgbh.tasks.city.research.accelerate",return_value=8) as use, \
             patch("game_packs.sgbh.tasks.city.research.Daily",return_value=self.daily.return_value), patch("game_packs.sgbh.tasks.daily.daily.leave_gather_list"):
            _, targets = daily_targets(d, {"伐木场"}, 3, policy, follow)
        self.assertEqual(targets, ["伐木场"])
        self.assertEqual(d.scan.call_count,4)
        donate.assert_called_once()
        recruit.assert_called_once()
        use.assert_called_once()
        self.daily.return_value.confirm.assert_called_once_with(8)

    def test_daily_recovers_alliance_exit_once_before_resuming_scan(self):
        from game_packs.sgbh.tasks.daily.daily import daily_actions, Pause
        d = Mock(reader=self.reader,frame=self.frame,tap=self.tap,stop=self.stop,log=self.log)
        self.title, self.screen, self.text = "日常任务", page(393), "同盟捐助20次14/20"
        policy = replace(current_rules(),main_objectives=("同盟捐助",))
        with patch("game_packs.sgbh.navigation.return_path.restore_known",return_value=True) as restore, patch(
                "game_packs.sgbh.tasks.alliance.alliance_daily.report_donation",side_effect=Pause("同盟 · 等待返回同盟首页")) as donate:
            follow = daily_actions(d,policy,("同盟捐助",))
            self.assertTrue(follow(self.screen,self.candidates()))
            self.assertFalse(follow(self.screen,self.candidates()))
            donate.assert_called_once()
            restore.assert_called_once()

    def test_daily_scan_handles_donation_then_recruit_once_on_fresh_pages(self):
        from game_packs.sgbh.tasks.daily.daily import daily_actions
        d = Mock(reader=self.reader,frame=self.frame,tap=self.tap,stop=self.stop,log=self.log)
        self.title, self.screen = "日常任务", page(393)
        policy = replace(current_rules(), main_objectives=("同盟捐助","招募"))
        follow = daily_actions(d,policy,("同盟捐助","招募"))
        with patch("game_packs.sgbh.tasks.alliance.alliance_daily.report_donation") as donate, patch("game_packs.sgbh.tasks.daily.recruitment.recruit") as recruit:
            for text in ("同盟捐助20次0/20","完成3次普通招募1/3"):
                self.text = text
                self.assertTrue(follow(self.screen,self.candidates()))
                self.assertFalse(follow(self.screen,self.candidates()))
            donate.assert_called_once()
            recruit.assert_called_once()
            self.assertEqual(self.tap.call_count,2)

    def test_same_round_daily_and_report_share_attempts_but_new_poll_can_recheck(self):
        from game_packs.sgbh.tasks.daily.daily import gather_round
        self.title,self.text,self.screen = "日常任务","完成3次普通招募1/3",page(393)
        self.main.policy = replace(self.main.policy,main_objectives=("招募",))
        with patch("game_packs.sgbh.tasks.daily.recruitment.recruit") as recruit:
            with gather_round():
                self.assertTrue(self.follow())
                self.main.tried.clear()
                self.assertFalse(self.follow())
            self.main.tried.clear()
            self.assertTrue(self.follow())
            self.assertEqual(recruit.call_count,2)

    def test_failed_daily_entry_leaves_one_report_retry(self):
        from game_packs.sgbh.tasks.daily.daily import gather_round, daily_actions
        self.title,self.text,self.screen = "日常任务","同盟捐助20次0/20",page(393)
        self.main.policy = replace(self.main.policy, main_objectives=("同盟捐助",))
        d = Mock(reader=self.reader,frame=self.frame,tap=self.tap,stop=self.stop,log=self.log)
        with gather_round(), patch("game_packs.sgbh.tasks.alliance.alliance_daily.report_donation", side_effect=[False, True]) as donate:
            follow = daily_actions(d,self.main.policy,("同盟捐助",))
            self.assertTrue(follow(self.screen,self.candidates()))
            self.assertFalse(follow(self.screen,self.candidates()))
            self.assertTrue(self.follow())
            self.main.tried.clear()
            self.assertFalse(self.follow())
            self.assertEqual(donate.call_count,2)
            self.assertNotIn("同盟捐助", self.main.tried)

    def test_unstable_tree_before_leave_failure_allows_one_report_visit(self):
        from game_packs.sgbh.tasks.daily.daily import gather_round, daily_actions, Pause
        self.title,self.text,self.screen = "日常任务","同盟捐助20次18/20",page(393)
        self.main.policy = replace(self.main.policy,main_objectives=("同盟捐助",))
        d = Mock(reader=self.reader,frame=self.frame,tap=self.tap,stop=self.stop,log=self.log)
        def unstable(bot):
            bot.donation_not_started = True
            raise Pause("同盟 · 等待返回同盟首页")
        with gather_round(), patch("game_packs.sgbh.navigation.return_path.restore_known",return_value=True), \
                patch("game_packs.sgbh.tasks.alliance.alliance_daily.report_donation",side_effect=unstable) as donate:
            follow = daily_actions(d,self.main.policy,("同盟捐助",))
            self.assertTrue(follow(self.screen,self.candidates()))
            self.assertFalse(follow(self.screen,self.candidates()))
            donate.side_effect = None
            donate.return_value = True
            self.assertTrue(self.follow())
            self.assertFalse(self.follow())
            self.assertEqual(donate.call_count,2)

    def test_daily_donation_requires_correct_progress_source_and_limit(self):
        for text in ("同盟捐助20次20/20", "同盟捐助20次0/10", "同盟捐助20次",
                     "同盟捐助20次21/20", "同盟捐助20次0/20领取"):
            self.assertIsNone(parse_goal(text))
        self.assertEqual(parse_goal("同盟捐助20次0/20"), Goal("同盟捐助", "同盟捐助20次", 0, 20))
        self.text, self.screen = "同盟捐助20次19/20", page(393)
        self.main.policy = replace(self.main.policy, main_objectives=("同盟捐助",))
        self.assertFalse(self.follow())
        self.title = "日常任务"
        self.main.policy = replace(self.main.policy, alliance_donation_limit=0)
        self.assertFalse(self.follow())
        self.main.policy = replace(self.main.policy, alliance_donation_limit=20)
        with patch("game_packs.sgbh.tasks.alliance.alliance_daily.report_donation") as run:
            self.assertTrue(self.follow())
            self.assertFalse(self.follow())
            run.assert_called_once_with(self.daily.return_value)
        self.tap.assert_called_once_with(400, 463, 3)

    def test_recruit_only_from_incomplete_enabled_daily_row(self):
        for suffix in ("3/3", "4/3", "0/4", "", "0/3领取"):
            self.assertIsNone(parse_goal("完成3次普通招募" + suffix))
        self.text, self.screen = "完成3次普通招募2/3", page(393)
        self.main.policy = replace(self.main.policy, main_objectives=("招募",))
        self.assertFalse(self.follow())
        self.title = "日常任务"
        with patch("game_packs.sgbh.tasks.daily.recruitment.recruit") as run:
            self.assertTrue(self.follow())
            self.assertFalse(self.follow())
            run.assert_called_once_with(self.main, self.daily.return_value)
        self.tap.assert_called_once_with(400,463,3)

    def test_research_go_opens_acceleration_directly_and_pending_blocks_replay(self):
        self.title, self.text, self.screen = "日常任务","研究1次科技0/1",page(393)
        self.main.policy = replace(self.main.policy,main_objectives=("科研",))
        daily = self.daily.return_value
        daily.count.side_effect = [0,1]
        with patch("game_packs.sgbh.tasks.city.research.accelerate",return_value=8) as run:
            self.assertTrue(self.follow())
            self.main.tried.clear()
            self.assertFalse(self.follow())
            run.assert_called_once_with(self.main,daily,"科研加速·日常任务·研究1次科技·0/1")
        self.tap.assert_called_once_with(400,463,3)
        self.main.leave.assert_not_called()
        from game_packs.sgbh.tasks.city.research import check_progress
        with patch("game_packs.sgbh.tasks.city.research.Daily",return_value=daily):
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
        bot.count.side_effect = lambda name: int(name in ("煤矿","农舍"))
        bot.has_pending.side_effect = lambda name: name == "煤矿"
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

    def test_uncertain_gather_reserves_budget_and_other_resource_requires_verified_slot(self):
        self.title,self.screen = "日常任务",page(393)
        bot = self.daily.return_value
        bot.count.return_value = 0
        bot.has_pending.side_effect = lambda name: name == "农舍"
        for count,enabled,wood in (("1/4",True,True),(None,True,False),("1/4",False,False)):
            self.main.tried.clear()
            self.main.gather_tried.clear()
            self.main.gather_pending.clear()
            self.main.gather_sent = 0
            self.main.policy = replace(self.main.policy,main_objectives=("采集",),gather_limit=2,
                                       gather_continue_after_pending=enabled)
            bot.report_gather.reset_mock()
            bot.report_gather.side_effect = [None,True]
            with patch("game_packs.sgbh.tasks.report.quest.available_world_march",return_value=count) as queue:
                for name,expected in (("食物",True),("食物",False),("木材",wood),("煤",False)):
                    self.text = f"采集75000单位的{name}0/75000"
                    self.assertEqual(self.follow(),expected)
                self.assertEqual(queue.call_count,int(enabled))
            self.assertIn("农舍",self.main.gather_pending)
            self.assertEqual(self.main.gather_sent,1+int(wood))
            self.assertEqual([c.args[0] for c in bot.report_gather.call_args_list],
                             ["农舍","伐木场"] if wood else ["农舍"])

    def test_campaign_and_equipment_are_separate_and_honor_material_preference(self):
        self.screen, self.text = page(410), "讨伐通过35一10关349/350"
        self.assertTrue(self.follow())
        self.main.campaign.assert_called_once_with()
        self.screen, self.text = page(396), "拥有2件20级普通装备1/2"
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

    def test_recover_one_failed_objective_without_replaying_it(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        self.main.recover_map = Mock()
        self.daily.return_value.report_arena.side_effect = ReportRetry("页面未返回")
        self.scan()
        self.assertEqual(self.actions.count((400,682)), 1)
        self.main.recover_map.assert_called_once_with(wait_queue=False)

    def test_empty_level_order_skips_navigation(self):
        self.main.policy = replace(self.main.policy,main_objectives=("武将",))
        self.text = "将1名武将提升至70级0/1"
        turn = SimpleNamespace(blocked=False,used=set(),plan=dict(version=1,level=[]))
        with patch("game_packs.sgbh.tasks.hero.hero_plan.active",return_value=turn):
            self.assertFalse(self.follow())
            self.tap.assert_not_called()
            self.assertIn("升级顺序为空",str(self.log.call_args))

    def test_stage_goal_requires_an_enabled_account_order(self):
        self.main.policy = replace(self.main.policy,main_objectives=("升星",))
        self.text = "培养1个武将至4星2阶0/1"
        goal = parse_goal(self.text)
        self.assertEqual((goal.level,goal.star_stage,goal.done,goal.total),(4,2,0,1))
        for invalid in ("4星2阶1/1","4星0阶0/1","4星5阶0/1","5星1阶0/1","4星2阶0/2"):
            self.assertIsNone(parse_goal("培养1个武将至"+invalid))
        turn = SimpleNamespace(blocked=False,used=set(),plan=dict(version=1,star=[]))
        with patch("game_packs.sgbh.tasks.hero.hero_plan.active",return_value=turn),patch("game_packs.sgbh.tasks.hero.hero_walk.cultivate") as cultivate:
            self.assertFalse(self.follow())
            self.assertIn("升星顺序为空",str(self.log.call_args))
            turn.plan["star"] = ["d"]
            self.assertTrue(self.follow())
            cultivate.assert_called_once_with(self.main,self.daily.return_value,"star",4,stage=2)
            self.assertFalse(self.follow())

    def test_daily_hero_and_guided_star(self):
        self.title = "日常任务"
        self.main.policy = replace(self.main.policy, main_objectives=("武将","升星"))
        self.main.hero = Mock()
        self.text = "将1名武将升级到65级0/1"
        self.assertTrue(self.follow())
        self.main.hero.assert_called_once_with(1,65)
        self.text = "培养3个武将至4星2/3"
        with patch("game_packs.sgbh.tasks.hero.guided_star.promote") as promote:
            self.assertTrue(self.follow())
            promote.assert_called_once_with(self.main,self.daily.return_value,4,stage=0)
            self.assertFalse(self.follow())
        self.assertIsNone(parse_goal("培养3个武将至4星2/4"))
        self.assertIsNone(parse_goal("培养3个武将至6星2/3"))

    def test_account_equipment_goals_use_separate_visits(self):
        turn = SimpleNamespace(blocked=False, used=set(), plan=dict(version=2, enhance=[], forge=["b"]))
        with patch("game_packs.sgbh.tasks.hero.hero_plan.active", return_value=turn):
            self.text = "进行装备强化1次0/1"
            self.assertFalse(self.follow())
            turn.plan["enhance"] = ["a"]
            self.assertTrue(self.follow())
            self.assertFalse(self.follow())
            self.text = "装备锻造1次0/1"
            self.assertTrue(self.follow())
            self.assertFalse(self.follow())
            self.assertEqual(self.improve.call_count, 2)
            self.assertEqual(self.main.tried, {"装备强化","装备锻造"})

    def test_hero_and_equipment_visible_after_pinned_build(self):
        self.main.attempted = True
        self.main.policy = replace(self.main.policy, main_objectives=("武将", "武器"))
        self.main.hero = Mock()
        self.text = "将1名武将提升至65级0/1"
        self.assertTrue(self.follow())
        self.main.hero.assert_called_once_with(1, 65)
        self.text = "拥有4件20级传奇装备3/4"
        self.assertFalse(self.follow())
        self.improve.assert_not_called()

    def test_scroll_then_reopen_and_rescan_without_repeating_battle(self):
        self.daily.return_value.report_arena.return_value = False
        self.scan()
        self.assertEqual(self.actions.count((32,691)), 2)
        self.assertEqual(self.actions.count((400,682)), 1)
        self.daily.return_value.report_arena.assert_called_once_with(
            target=("支线任务",parse_goal(self.text)))
        self.log.assert_any_call("支线任务 · 演武场胜利130场 121/130")
        self.log.assert_any_call("扫描明细 · 支线任务第2屏 · 演武场胜利130场 121/130 · 已核实同行前往，开始尝试，结果见动作日志")

    def test_scan_records_pinned_and_skipped_side_rows(self):
        self.text = "拥有4件20级传奇装备3/4"
        original = self.read
        self.reader.read.side_effect = lambda im,box,*a: (
            "铁矿等级达到21级20/21" if self.title == "主线任务" and box == (12,148,455,40)
            else original(im,box,*a))
        self.scan()
        self.log.assert_any_call("扫描明细 · 主线任务第1屏 · 铁矿等级达到21级20/21 · 未执行，本次未启用")
        self.log.assert_any_call("扫描明细 · 支线任务第2屏 · 拥有4件20级传奇装备 3/4 · 未执行，跳过传奇装备持有任务")
        self.assertNotIn((400,682),self.actions)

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
