"""Report gathering replay with local frames and simulated OCR, no live dispatch."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from dataclasses import replace
from game_packs.sgbh.policies.gameplay import current_rules, rule_session

from game_packs.sgbh.tasks.daily.daily import Daily, GatherUnavailable
from game_packs.sgbh.tasks.report.quest import reference


class GatheringReport(unittest.TestCase):
    def setUp(self):
        self.phone, self.stop, self.reader = Mock(mode="background"), Mock(), Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.bot = Daily(self.phone,self.reader,Path(self.enterContext(TemporaryDirectory())),
                         stop=self.stop,log=Mock())
        self.addCleanup(self.bot.db.close)
        self.refs = self.bot.refs = {n: reference(f"daily/{n}").copy() for n in
                                     (15,21,23,24,26,28,29,30,31,32,33,34,35,42,61,62)}
        # These replays advance the gathering state on every tap. Isolate
        # the unrelated handshake on the map and replay it separately below.
        for n in (15,34):
            self.refs[n][710:774,259:320] = 0
        self.phone.screen.side_effect = lambda game_only: self.bot.last
        self.reader.read.side_effect = self.read
        self.recover = Mock()
        self.counts = ("1/3","2/3")
        self.name = "农舍"
        self.clicks = []

    def read(self, image, box, *args):
        if box == (139,201,31,20):
            return self.counts[int(image is self.refs[34])]
        if box == (173,519,135,33):
            for n,level in [(26,7),(28,7),(29,6),(30,5),(31,4),(35,3),(62,7)]:
                if image is self.refs[n]:
                    return f"搜索等级:{level}级"
            return "搜索等级:4级"
        if box in ((170,130,94,35),(182,74,111,42)):
            return self.name
        return {(5,708,240,37):"军队容量:21119/77530",(180,806,118,34):"出征"}.get(box,"")

    def replay(self, *states):
        states = iter(states)
        self.bot.last = self.refs[next(states)]
        def click(x,y):
            self.clicks.append((x-484,y-182))
            self.bot.last = self.refs[next(states)]
        self.phone.click.side_effect = click
        return self.bot.report_gather("农舍",self.recover)

    def test_handshake_during_gathering_refreshes_the_map_once(self):
        self.bot.last = reference("daily/34")
        self.bot.set_execution(True)
        self.bot.frame()
        self.bot.frame()
        self.phone.click.assert_called_once()

    def test_exit_closes_only_a_stable_queue_offer(self):
        self.bot.last = self.refs[34]
        for second in ((440,298), None):
            with (patch.object(self.bot,"tap",return_value=self.refs[34]) as tap,
                  patch("game_packs.sgbh.tasks.report.quest.queue_offer_close",side_effect=[(440,298),second]),
                  patch.object(self.bot,"home",return_value=True)):
                self.bot.leave_resource(self.recover)
                if second:
                    tap.assert_called_once_with(440,298)
                else:
                    tap.assert_not_called()

    def test_full_queue_before_formation_is_logged_without_dispatch(self):
        self.bot.last = self.refs[33]
        with patch("game_packs.sgbh.tasks.report.quest.queue_offer_close",return_value=(430,250)), self.assertRaisesRegex(GatherUnavailable,"队列已满"):
            self.bot.dispatch_gathering("农舍")
        self.assertIn("农舍 配兵前提示出征队列已满",str(self.bot.log.call_args_list))
        self.phone.click.assert_not_called()

    def test_full_queue_covering_search_defers_without_clicking(self):
        self.counts = ("4/4","4/4")
        with rule_session(replace(current_rules(),gather_queue_precheck=True)), patch("game_packs.sgbh.tasks.report.quest.search_icon", return_value=None):
            self.assertIsNone(self.replay(34))
        self.assertEqual(self.clicks, [])

    def test_daily_keeps_selected_level_then_marches_once(self):
        self.bot.last = self.refs[24]
        self.phone.click.side_effect = lambda x,y: setattr(self.bot, "last", next(frames))
        frames = iter(self.refs[n] for n in (35,32,33,34))
        with patch.object(self.bot, "queues", return_value=(2,0)):
            self.assertTrue(self.bot.gather_from_search("农舍",1))
        self.assertEqual(self.phone.click.call_count,4)

    def test_daily_miss_does_not_change_level_or_retry(self):
        self.bot.last = self.refs[24]
        self.phone.click.side_effect = lambda x,y: setattr(self.bot, "last", self.refs[31])
        with self.assertRaisesRegex(GatherUnavailable,"默认等级"):
            self.bot.gather_from_search("农舍",1)
        self.assertEqual(self.phone.click.call_count,2)

    def test_unknown_result_does_not_lower_level(self):
        self.assertFalse(self.replay(24,31,31,34))
        self.assertNotIn((70,562),self.clicks)
        self.assertEqual(len(self.clicks),3)

    def test_wood_stops_at_one_after_explicit_misses(self):
        bot = self.bot
        bot.select_resource = Mock(return_value=2)
        bot.search_resource = Mock(return_value=True)
        bot.gather_button = Mock(return_value=False)
        bot.level = Mock(side_effect=[2,1])
        bot.selected_resource = Mock(return_value=True)
        bot.guarded = Mock()
        with self.assertRaisesRegex(GatherUnavailable,"未找到可采集资源"):
            bot.gather_from_search("伐木场",0,report=True)
        self.assertEqual([c.args for c in bot.search_resource.call_args_list],
                         [(2,"伐木场"),(1,"伐木场")])
        bot.guarded.assert_called_once()
        self.assertEqual(bot.guarded.call_args.args[2],(70,562))

    def test_default_then_explicit_miss_then_one_direct_march(self):
        original = self.read
        messages = iter(["", "没有找到目标", ""])
        self.reader.read.side_effect = lambda im,box,*args: (
            next(messages) if box == (171,193,134,38) else original(im,box,*args))
        self.assertTrue(self.replay(24,31,31,35,32,33,34))
        self.assertNotIn((404,561),self.clicks)
        self.assertEqual(self.clicks.count((70,562)),1)
        self.assertEqual(self.clicks[-2:],[(236,297),(237,814)])
        self.assertEqual(self.bot.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("农舍","confirmed")])
        self.recover.assert_not_called()

    def test_faction_bonus_needs_food_symbol_and_no_conflicting_resource(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        f = self.refs[33].copy()
        f[:130] = 0
        f[55:88,164:311] = game_sample("gather_faction")
        self.name = ""
        self.assertTrue(self.bot.resource_name_matches(f,"农舍",formation=True))
        self.assertFalse(self.bot.resource_name_matches(f,"煤矿",formation=True))
        self.name = "铁矿"
        self.assertFalse(self.bot.resource_name_matches(f,"农舍",formation=True))
        self.name = ""
        f[742:774,5:38] = 0
        self.assertFalse(self.bot.resource_name_matches(f,"农舍",formation=True))

    def test_guided_world_search_opens_before_checking_queue(self):
        from game_packs.sgbh.tasks.report.quest import game_sample, search_icon
        world = self.refs[34].copy()
        world[320:445,:85] = 0
        world[364:413,14:42] = game_sample("search_hint")
        self.assertEqual(search_icon(world),(42,402))
        self.refs[80] = world
        with patch("game_packs.sgbh.tasks.report.quest.open_search", side_effect=lambda *a:setattr(self.bot,"last",self.refs[24]) or self.refs[24]) as opened:
            self.assertTrue(self.replay(80,31,32,33,34))
            opened.assert_called_once()

    def test_report_search_timeout_recovers_without_sending(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        with patch("game_packs.sgbh.tasks.report.quest.open_search",side_effect=ReportRetry("点击放大镜后未确认搜索面板")), \
             patch("game_packs.sgbh.tasks.report.quest.search_icon",return_value=(41,403)),patch.object(self.bot,"leave_resource") as leave:
            self.assertIsNone(self.replay(34))
        leave.assert_called_once_with(self.recover)
        self.assertFalse(self.clicks)
        self.assertIn("未派兵",str(self.bot.log.call_args_list))

    def test_partial_lens_requires_guide_hand_and_world_hud(self):
        from game_packs.sgbh.tasks.report.quest import game_sample, search_icon
        world = self.refs[34].copy()
        world[315:553,:120] = 0
        world[364:413,14:42] = game_sample("search_hint")
        world[375:435,31:86] = game_sample("search_hand")
        self.assertEqual(search_icon(world), (42,402))
        with patch("game_packs.sgbh.tasks.report.quest.town_button",return_value=None):
            self.assertIsNone(search_icon(world))
        world[375:435,42:86] = 0
        self.assertIsNone(search_icon(world))
        world[385:438,47:94] = game_sample("search_hand_mid")
        self.assertEqual(search_icon(world), (42,402))

    def test_confirmed_dispatch_allows_next_round_only_and_pending_blocks(self):
        from game_packs.sgbh.tasks.daily.daily import gather_round, gather_block
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        from dataclasses import replace
        rules = replace(current_rules(),gather_limit=1,gather_repeat_incomplete=True)
        self.bot.record("农舍",state="confirmed")
        self.assertTrue(gather_block(self.bot,"农舍",replace(rules,gather_repeat_incomplete=False)))
        with rule_session(rules), gather_round():
            self.assertTrue(self.replay(24,31,32,33,34))
            with gather_round():
                self.assertIn("本轮已提交",gather_block(self.bot,"农舍",rules))
                self.assertIn("上限",gather_block(self.bot,"伐木场",rules))
        with gather_round():
            self.assertFalse(gather_block(self.bot,"农舍",rules))
            self.bot.record("农舍")
            self.assertIn("待核实",gather_block(self.bot,"农舍",rules))

    def test_delayed_queue_update_after_dispatch(self):
        with patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=["1/3","1/3","","2/3"]):
            self.assertTrue(self.replay(24,31,32,33,34))
        self.assertEqual(self.clicks.count((237,814)),1)

    def test_unchanged_queue_leaves_pending_not_another_dispatch(self):
        self.counts = ("1/3","1/3")
        self.assertIsNone(self.replay(24,31,32,33,34))
        self.assertEqual(self.clicks.count((237,814)),1)
        self.assertEqual(self.bot.db.execute("SELECT state FROM actions").fetchone(),("pending",))

    def test_full_queue_only_returns_to_map(self):
        self.counts = ("3/3","3/3")
        with rule_session(replace(current_rules(),gather_queue_precheck=True)), patch("game_packs.sgbh.tasks.report.quest.dismiss_search",side_effect=lambda image,tap: tap(97,422)):
            self.assertIsNone(self.replay(24,34))
        self.assertEqual(self.clicks,[(97,422)])
        self.assertEqual(self.bot.count("农舍"),0)

    def test_report_unreadable_queue_does_not_block_submission(self):
        def unreadable(*args):
            self.assertIn((237,814), self.clicks)
            return ""
        with patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=unreadable), patch("game_packs.sgbh.tasks.report.quest.town_queue_check") as drawer, \
                patch("game_packs.sgbh.tasks.daily.daily.failure") as diagnostic:
            self.assertIsNone(self.replay(24,31,32,33,34))
        self.assertIn("搜索画面 未读到，出征后 未读到",diagnostic.call_args.args[3])
        drawer.assert_not_called()
        self.assertEqual(self.clicks.count((237,814)),1)
        self.assertTrue(self.bot.has_pending("农舍"))

    def test_daily_closes_obscuring_march_list_before_magnifier(self):
        self.bot.last = self.refs[34]
        clicks = []
        def tap(x,y,*args):
            clicks.append((x,y))
            if x == 42:
                self.bot.last = self.refs[24]
        with patch("game_packs.sgbh.tasks.daily.daily.check_home",return_value=self.bot.last), patch("game_packs.sgbh.tasks.report.quest.enter_world",return_value=self.bot.last), \
                patch("game_packs.sgbh.tasks.world.bandit_formation.march_header",return_value=(60,211)), \
                patch("game_packs.sgbh.tasks.report.quest.search_icon",side_effect=lambda *a,**k: (42,402) if clicks else None), \
                patch.object(self.bot,"tap",side_effect=tap),patch.object(self.bot,"gather_from_search",return_value=True):
            self.assertTrue(self.bot.gather("伐木场"))
        self.assertEqual(clicks,[(60,211),(42,402)])

    def test_daily_skips_slot_and_does_not_wait_even_with_full_header(self):
        self.bot.last = self.refs[34]
        self.bot.gather_from_search = Mock(return_value=True)
        with patch("game_packs.sgbh.tasks.daily.daily.check_home",return_value=self.bot.last), patch("game_packs.sgbh.tasks.report.quest.open_search") as search, patch("game_packs.sgbh.tasks.report.quest.queue_count") as count, patch.object(self.bot,"gather_slot") as slot:
            self.assertTrue(self.bot.gather("农舍"))
        slot.assert_not_called()
        count.assert_not_called()
        search.assert_called_once()
        self.bot.gather_from_search.assert_called_once_with("农舍",None)

    def test_waits_for_banner_before_two_coal_title_checks(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        self.name = "煤矿"
        panel = self.refs[33].copy()
        covered = panel.copy()
        logo = game_sample("gather_faction")
        h,w = logo.shape[:2]
        covered[55:55+h,165:165+w] = logo
        self.bot.last = covered
        self.phone.screen.side_effect = [covered, panel, panel, panel]
        self.bot.tap = Mock()
        self.bot.dispatch_gathering("煤矿")
        self.assertEqual(self.phone.screen.call_count, 4)
        self.bot.tap.assert_called_once_with(237,814,5)

    def test_wrong_or_occupied_target_never_opens_formation(self):
        self.bot.last = self.refs[32].copy()
        self.name = "煤矿"
        with self.assertRaisesRegex(GatherUnavailable,"名称"):
            self.bot.open_resource("农舍")
        self.name = "农舍"
        self.bot.last[242:269,358:384] = 0
        with self.assertRaisesRegex(GatherUnavailable,"无人"):
            self.bot.open_resource("农舍")
        self.phone.click.assert_not_called()

    def test_carousel_reveals_iron_and_checks_its_label_and_pointer(self):
        iron = self.refs[62].copy()
        iron[753:798,274:314] = self.refs[61][753:798,374:414]
        iron[753:798,374:414] = 0
        self.bot.last = self.refs[23]
        self.phone.request.side_effect = lambda *a,**kw: setattr(self.bot,"last",iron)
        self.reader.read.side_effect = lambda im,box,*args: (
            "铁矿" if box == (372,762,44,29) else "搜索等级:7级")
        self.assertEqual(self.bot.select_resource("铁矿"),7)
        self.phone.request.assert_called_once_with("scrollSearch",direction="left")
        self.phone.click.assert_called_once_with(878,926)
        self.reader.read.side_effect = lambda *a: "煤矿"
        self.assertIsNone(self.bot.resource_tab("铁矿"))

    def test_different_selected_resource_blocks_search(self):
        self.bot.last = self.refs[61]
        self.assertEqual(self.bot.resource_tab("伐木场"),294)
        self.assertTrue(self.bot.selected_resource("煤矿"))
        with self.assertRaises(GatherUnavailable):
            self.bot.search_resource(4,"伐木场")
        self.phone.click.assert_not_called()

    def test_iron_snapped_to_edge_requires_previously_read_glyph_and_arrow(self):
        import numpy as np
        d = self.bot
        d.last = self.refs[62].copy()
        d.last[753:798,346:386] = self.refs[61][753:798,374:414]
        d.last[753:798,386:416] = 0
        d.last[702:775,424:432] = (120,155,210)
        d.last[674:679,431:442] = (196,223,239)
        glyph = np.random.default_rng(6).integers(0,255,(23,20,3),dtype=np.uint8)
        d.last[764:787,446:466] = glyph
        self.assertFalse(d.selected_resource("铁矿"))
        d._iron_glyph = glyph
        self.assertTrue(d.selected_resource("铁矿"))
        d.last[674:679,431:442] = 0
        self.assertFalse(d.selected_resource("铁矿"))
