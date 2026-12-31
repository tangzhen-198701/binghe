"""Regression checks for the noon rotation. No account, browser or live actions."""
import unittest
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.daily import daily
from game_packs.sgbh.tasks.report import quest
from game_packs.sgbh.tasks.events import poll_campaign
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.execution.round_audit import verdict


class Recovery(unittest.TestCase):
    def test_resource_search_twilight_needs_clear_snow_and_magnifier(self):
        im = np.zeros((846,476,3),np.uint8)
        with patch("game_packs.sgbh.tasks.report.quest.search_panel",return_value=True), patch("game_packs.sgbh.navigation.town_queue.drawer_handle",return_value=(18,381)), \
             patch("game_packs.sgbh.tasks.report.quest.search_icon",return_value=(41,403)) as lens:
            for tint in ((246,182,171),(201,134,137)):
                im[321:350,174:203] = tint
                tap = Mock()
                quest.tap_clear_snow(im,tap,98,422)
                tap.assert_called_once_with(188,335,1.5)
                im[329:340,182:194] = 0
                with self.assertRaises(quest.ReportRetry):
                    quest.tap_clear_snow(im,tap,98,422)
            im[321:350,174:203] = tint
            lens.return_value = None
            with self.assertRaises(quest.ReportRetry):
                quest.tap_clear_snow(im,tap,98,422)

    def test_expanded_march_list_blocks_old_blank(self):
        im = np.zeros((846,476,3), np.uint8)
        im[300:360,173:205] = (252,218,208)
        tap = Mock()
        with patch('game_packs.sgbh.tasks.report.quest.search_panel',return_value=True), patch('game_packs.sgbh.navigation.town_queue.drawer_handle',return_value=(18,381)):
            quest.tap_clear_snow(im,tap,98,422)
            x,y,_ = tap.call_args.args
            self.assertTrue(173 < x < 205 and 300 < y < 360)
            im[300:360,173:205:2] = 0
            with self.assertRaises(quest.ReportRetry):
                quest.tap_clear_snow(im,tap,98,422)

    def test_full_offer_blocks_other_resources_only_this_round(self):
        d = Mock()
        d.count.return_value = 0
        d.frame.return_value = d.last = quest.reference("daily/34")
        policy = current_rules()
        with daily.gather_round(), patch("game_packs.sgbh.tasks.report.quest.queue_offer_close",return_value=(440,298)), patch.object(d,"home",return_value=True):
            d.tap.return_value = d.last
            daily.Daily.leave_resource(d,None)
            self.assertIn("队列已满",daily.gather_block(d,"铁矿",policy))
        with daily.gather_round():
            self.assertFalse(daily.gather_block(d,"铁矿",policy))

    def test_tips_defeat_exit_requires_specific_labels(self):
        reader = Mock()
        reader.read.return_value = "点击任意位置退出"
        lines = [("小技巧",237,351),("提升武将",129,402),("取得更强力的武将",166,477),
                 ("点击任意位置退出",238,816)]
        im = np.zeros((846,476,3),np.uint8)
        self.assertEqual(poll_campaign.failure(reader,im,lines),(238,816))
        self.assertIsNone(poll_campaign.failure(reader,im,lines[1:]))
        self.assertIsNone(poll_campaign.failure(reader,im,lines[:-1]))

    def test_success_then_normal_dedup(self):
        self.assertEqual(verdict(["训兵 · 已核实步兵营正在训练471个步兵校尉",
                                  "训练 · 本轮已尝试，跳过重复前往"])[0],"有成功记录")
        self.assertEqual(verdict(["主页 · 领取爱心下方的黄色礼物","主页 · 已确认宝箱奖励，点击继续"])[0],"有成功记录")

    def test_skip_and_unknown_differ_from_execution_failure(self):
        for line,state in [("库存6366分钟，保留3100分钟，工期3357分钟，未确认能完工，跳过加速","条件不满足"),
                           ("升星 · 星级或蓝箭头未连续核实","尝试失败"),
                           ("烽火台 · 未确认获得奖励和点击继续，未重复领取，本轮跳过","待核实"),
                           ("烽火台 · 未确认获得奖励和点击继续，未重复领取","待核实")]:
            self.assertEqual(verdict([line])[0],state)

    def test_normal_filters_and_confirmed_loot(self):
        skipped = "他人商队 · 史诗马车，护卫合计 298，我方领先 +3 级 跳过"
        won = "商队 · 已核实掠夺次数 1 → 0"
        self.assertEqual(verdict([skipped,won])[0],"有成功记录")
        self.assertEqual(verdict([skipped,won,"他人商队 · 未核实护卫"])[0],"有成功也有异常")
        self.assertEqual(verdict(["主页 · 已确认宝箱奖励，点击继续","居民献礼 · 暂无可核实的新礼盒"])[0],"有成功记录")
        self.assertEqual(verdict(["行军 · 已确认获得奖励，点击继续"])[0],"有成功记录")
        self.assertEqual(verdict(["信函领取 · 征战按钮置灰，暂无可确认奖励","信函领取 · 同盟已领取，确认奖励提示"])[0],"有成功记录")

    def test_campaign_stays_with_campaign_when_line_also_mentions_heroes(self):
        from game_packs.sgbh.execution.round_audit import Round
        report = Round("普通",[("每日任务",("每日必做","群雄讨董"))],current_rules())
        report.enter("每日任务")
        report.record("讨伐 · 上次战败后未确认武将培养提升，本次仅检查宝箱")
        self.assertEqual(report.timeline[-1][2],"讨伐")

    def test_switch_dialog_misread_cancel_cannot_authorize_a_switch(self):
        from game_packs.sgbh.tasks.alliance import alliance_board as ab
        im = np.zeros((846,476,3),np.uint8)
        im[516:568,24:160] = (30,40,220)
        reader = Mock()
        reader.labels.return_value = [("提示",237,290),("主公是否切换至其他车厢",238,394),
                                      ("直接切换",238,542),("补票切换",384,542)]
        reader.read.side_effect = lambda im,box,s:"顺消" if s==3 else "取消"
        self.assertEqual(ab.dialog(reader,im),("switch",(92,542)))
        reader.read.side_effect = lambda im,box,s:"取消" if s==2 else "顺消"
        self.assertIsNone(ab.dialog(reader,im))

    def test_gift_requires_stock_and_one(self):
        from game_packs.sgbh.tasks.alliance import alliance_board as ab
        reader = Mock()
        im = np.zeros((846,476,3),np.uint8)
        for x in (132,344):
            im[630:680,x-75:x+75] = (220,160,40)
        im[445:459,403:406] = 255
        im[445:449,401:404] = 255
        labels = [("商队贈礼",238,163),("是否加入商车并赠送礼物",238,308),("送出礼物",343,655)]
        reader.labels.return_value = labels
        reader.read.return_value = "1"
        self.assertEqual(ab.dialog(reader,im),("送出礼物",(343,655)))
        for value in ("0","","-1","1元","01"):
            reader.read.return_value = value
            self.assertIsNone(ab.dialog(reader,im))
        reader.read.return_value = "3"
        for extra in [("购买",215,332),("2",404,452),("补票",344,655)]:
            reader.labels.return_value = labels+[extra]
            self.assertIsNone(ab.dialog(reader,im))
        reader.labels.return_value = labels
        im[445:459,395:398] = 255
        self.assertIsNone(ab.dialog(reader,im))

    def test_guided_arrow_needs_visible_strokes(self):
        from test_star_upgrade import detail
        from game_packs.sgbh.tasks.hero import star_upgrade as star
        im = detail(16)
        im[504:540,364:402] = 0
        im[510:533,374:392] = (223,153,44)
        im[514:519,375:391] = 255
        im[518:532,378:388] = 255
        with patch("game_packs.sgbh.vision.task_guides.near_target",return_value=True):
            self.assertEqual(star.detail(im,star.GUIDED,guided=True),(16,(383,522)))
            im[514:532,375:391] = 0
            self.assertIsNone(star.detail(im,star.GUIDED,guided=True))

    def test_hero_level_full_text_fallback(self):
        from game_packs.sgbh.tasks.hero import hero_training as hero
        reader = Mock()
        reader.read.return_value = ""
        reader.labels.return_value = [("等级59",83,574),("等级4",242,659)]
        self.assertEqual(hero.detail_level(reader,None,hero.FIRST),59)
        reader.labels.return_value.append(("等级58",83,574))
        self.assertIsNone(hero.detail_level(reader,None,hero.FIRST))

    def test_disabled_xp_with_red_cost_is_a_shortage_only(self):
        from game_packs.sgbh.tasks.hero import hero_training as hero
        im = np.zeros((846,476,3),np.uint8)
        im[690:746,136:340] = 145
        im[724:732,202:245] = (0,0,220)
        reader = Mock()
        reader.read.return_value = "升级"
        with patch.object(hero,"guided_upgrade",return_value=False), patch.object(hero,"_find",return_value=(175,730)):
            self.assertIsNone(hero.upgrade_offer(reader,im))
            reason = hero.upgrade_block_reason(reader,im)
            self.assertIn("经验不足",reason)
            self.assertEqual(verdict(["武将 · "+reason])[0],"条件不满足")
            im[724:732,202:245] = 145
            self.assertNotIn("经验不足",hero.upgrade_block_reason(reader,im))

    def test_stalled_speed_menu_never_repeats(self):
        from game_packs.sgbh.tasks.report.main_task import MainTask
        stop,tap = Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        im = np.zeros((846,476,3),np.uint8)
        reader = Mock()
        reader.labels.return_value = []
        reader.read.return_value = ""
        task = MainTask(reader,lambda:im,tap,stop,Mock(),3100,Mock())
        task.build_target = "使节馆舍等级达到22级"
        with patch.object(task,"building_menu",return_value=("加速","使节馆舍",(272,505))):
            self.assertIsNone(task.build())
        self.assertEqual(tap.call_count,1)

    def test_mail_button_ocr_on_selected_tab_only(self):
        from game_packs.sgbh.tasks.daily import mail_rewards as mail
        im = np.zeros((846,476,3),np.uint8)
        reader = Mock()
        reader.labels.return_value = [("一键已读领取",322,662)]
        reader.read.return_value = "一键已读领取"
        with patch.object(mail,"page",return_value=(0,(),None)):
            self.assertEqual(mail.tab_state(im,0,reader)[0],(322,662))
            self.assertIsNone(mail.tab_state(im,1,reader))
            reader.read.return_value = "删除所有已读"
            self.assertIsNone(mail.tab_state(im,0,reader))

    def test_claim_can_verify_disappearance_without_reclick(self):
        from game_packs.sgbh.tasks.beacon import beacon
        from test_beacon import board
        d = Mock()
        d.last = board(("check",224,195),("blue_tip",208,245))
        after = board()
        d.frame.return_value = after
        self.assertEqual(beacon.claim(d,[(208,215)],None),1)
        self.assertEqual(d.tap.call_count,1)
        d.frame.return_value = d.last
        with self.assertRaises(daily.Pause):
            beacon.claim(d,[(208,215)],None)
        self.assertEqual(d.tap.call_count,2)

    def test_campaign_arrives_at_defeat_locks_retry(self):
        from game_packs.sgbh.tasks.report.main_task import MainTask
        from contextlib import closing
        import sqlite3
        reader,stop,tap = Mock(),Mock(),Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        im = np.zeros((846,476,3),np.uint8)
        reader.read.return_value = "点击任意位置退出"
        reader.labels.return_value = [("小技巧",237,351),("提升武将",129,402),
            ("取得更强力的武将",166,477),("点击任意位置退出",238,816)]
        task = MainTask(reader,lambda:im,tap,stop,Mock(),300,Mock())
        with closing(sqlite3.connect(":memory:")) as db, patch("game_packs.sgbh.tasks.events.poll_campaign.page",return_value=None):
            task.build_db = db
            task.campaign()
            self.assertTrue(poll_campaign.campaign_state(db))
            self.assertEqual(tap.call_count,1)
            self.assertEqual(tap.call_args.args[:2],(238,816))

    def test_event_absence_requires_readable_menu(self):
        from game_packs.sgbh.tasks.events import dongzhuo
        d = Mock()
        d.last = np.zeros((846,476,3),np.uint8)
        with patch("game_packs.sgbh.tasks.events.dongzhuo.find_event_card",return_value=None):
            for lines,expected in [([("每日任务",70,355),("演武场",70,570)],"条件不满足"),
                                  ([],"尝试失败")]:
                d.reader.labels.return_value = lines
                dongzhuo._card(d)
                self.assertEqual(verdict([d.report.call_args.args[0]])[0],expected)

    def test_build_menu_can_drift_by_two_pixels(self):
        from game_packs.sgbh.tasks.report.main_task import MainTask
        stop,tap,reader = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader.labels.return_value = []
        reader.read.return_value = ""
        im = np.zeros((846,476,3),np.uint8)
        task = MainTask(reader,lambda:im,tap,stop,Mock(),3100,Mock())
        task.build_target = "使节馆舍等级达到22级"
        points = [("加速","使节馆舍",(x,505)) for x in [272,274]*3]
        with patch.object(task,"building_menu",side_effect=points):
            task.build()
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(274,505)])

    def test_delayed_dong_result_only_closes_verified_notice(self):
        from game_packs.sgbh.tasks.events import dongzhuo
        im = np.zeros((846,476,3),np.uint8)
        reader = Mock()
        fields = {145:"新纪录",32:"对董卓大军造成了12345的伤害,刷新了今天的伤害记录!",151:"确定"}
        reader.read.side_effect = lambda _,box,s:fields.get(box[0],"")
        with patch.object(dongzhuo,"locate",return_value=(441,286)):
            self.assertEqual(dongzhuo.record_close(reader,im),(441,286))
            fields[32] = "购买12345"
            self.assertIsNone(dongzhuo.record_close(reader,im))

    def test_timer_only_selects_matching_pinned_target(self):
        from game_packs.sgbh.tasks.report.report_build import centered
        task = Mock(build_target="使节馆舍等级达到22级")
        task.reader.labels.return_value = [("时1分30秒",243,423),("使节馆舍等级达到22级(21/22)",152,692)]
        task.reader.read.return_value = "时1分30秒"
        with patch("game_packs.sgbh.navigation.town_queue.queue_map",return_value="城内"):
            self.assertEqual(centered(task,None),(238,400))
            task.build_target = "铁矿等级达到22级"
            self.assertIsNone(centered(task,None))

    def test_first_card_navigation_retries_only_on_verified_roster(self):
        from game_packs.sgbh.tasks.report.main_task import MainTask
        from game_packs.sgbh.tasks.hero import hero_training as hero
        reader,stop,tap = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        roster = np.zeros((846,476,3),np.uint8)
        detail = roster.copy()
        reader.read.side_effect = lambda im,*_: "武将列表" if im is roster else "等级64"
        reader.labels.return_value = []
        for second,expected in [(roster,2),(detail,1)]:
            tap.reset_mock()
            task = MainTask(reader,Mock(side_effect=[roster,roster,second,detail]),tap,stop,Mock(),300,Mock())
            with patch.object(hero,"first_card",side_effect=lambda im:(64,145) if im is roster else None), \
                    patch.object(hero,"guided_upgrade",return_value=False),patch.object(task,"upgrade_once") as upgrade:
                task.hero(1,65)
                self.assertEqual(tap.call_count,expected)
                upgrade.assert_called_once_with(detail,hero.FIRST,64)

    def test_right_clipped_hand_maps_to_last_roster_column(self):
        from game_packs.sgbh.tasks.hero.guided_star import guided_slot
        im = np.zeros((846,476,3),np.uint8)
        palm = quest.game_sample("guide_palm")[:,:,0] > 127
        visible = palm[:,:62]
        im[510:510+len(palm),414:][visible] = (177,207,248)
        self.assertEqual(guided_slot(im),(2,3))
        im[510:510+len(palm),414:] = (177,207,248)
        self.assertIsNone(guided_slot(im))

    def test_notice_is_not_a_generic_confirmation(self):
        from game_packs.sgbh.tasks.beacon import beacon
        im = np.zeros((846,476,3),np.uint8)
        for x in (247,360):
            im[427:460,x-43:x+43] = (201,156,44)
        im[498:516,172:189] = (16,20,31)
        reader = Mock()
        words = {158:"明日同盟角逐开启,领取军情可获得积分或奖励。今日领取无法计入,是否领取?",
                 200:"确定",310:"取消",192:"今日不再提示!"}
        reader.read.side_effect = lambda im,b,s: words.get(b[0],"")
        self.assertEqual(beacon.contest_notice(reader,im),"未勾选")
        im[503:510,176:185] = (50,211,54)
        self.assertEqual(beacon.contest_notice(reader,im),"已勾选")
        words[158] += "消耗元宝"
        self.assertIsNone(beacon.contest_notice(reader,im))

    def test_contest_confirmation_never_toggles_twice(self):
        from game_packs.sgbh.tasks.beacon import beacon
        d = Mock()
        d.last = "off"
        def frame(delay):
            return d.last
        def tap(x,y,delay):
            d.last = "on" if x==180 else "reward"
        d.frame.side_effect = frame
        d.tap.side_effect = tap
        with patch("game_packs.sgbh.tasks.beacon.beacon.contest_notice",side_effect=lambda r,i: {"off":"未勾选","on":"已勾选"}.get(i)):
            beacon.accept_contest(d)
            self.assertEqual([a.args[:2] for a in d.tap.call_args_list],[(180,506),(247,443)])
            d.last = "off"
            d.tap.side_effect = None
            d.tap.reset_mock()
            with self.assertRaises(daily.Pause):
                beacon.accept_contest(d)
            self.assertEqual(d.tap.call_count,1)

    def test_title_inside_tooltip_wins_over_background(self):
        from game_packs.sgbh.tasks.alliance.alliance_board import tooltip
        lines = [("同日月",53,73),("武将装备高级随机宝箱",168,81),("已拥有:42",116,106)]
        self.assertEqual(tooltip(lines,(106,248)),"武将装备高级随机宝箱")
        self.assertIsNone(tooltip(lines+[("武将碎片",158,80)],(106,248)))

    def test_training_missing_initial_glyph_requires_timer_and_order(self):
        from game_packs.sgbh.tasks.city.troop_training import busy_button
        im = np.zeros((846,476,3),np.uint8)
        im[698:741,248:287] = (200,150,40)
        fields = {286:"加速",110:"练中",151:"正在训练471个步兵校尉",197:"步兵什长",282:"05:55:29"}
        reader = Mock()
        reader.read.side_effect = lambda im,b,s: fields.get(b[0],"")
        self.assertEqual(busy_button(reader,im,"步兵营"),(350,718))
        self.assertIsNone(busy_button(reader,im,"骑兵营"))
        for prefix in ("丨","|","\\"):
            fields[110] = prefix+"练中"
            self.assertEqual(busy_button(reader,im,"步兵营"),(350,718))
        fields[110] = "未练中"
        self.assertIsNone(busy_button(reader,im,"步兵营"))
        fields[110] = "丨练中"
        fields[282]="00:00:00"
        self.assertIsNone(busy_button(reader,im,"步兵营"))
        fields[282]="05:85:29"
        self.assertIsNone(busy_button(reader,im,"步兵营"))
