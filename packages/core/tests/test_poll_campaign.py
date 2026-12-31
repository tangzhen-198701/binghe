import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.events import poll_campaign as campaign
from game_packs.sgbh.tasks.daily.daily import Pause
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.tasks.report.quest import game_sample


def canvas():
    return np.zeros((846,476,3), np.uint8)


def paste(im, name, x, y):
    sample = game_sample("campaign_" + name)
    h, w = sample.shape[:2]
    im[y:y+h,x:x+w] = sample


class Recognition(unittest.TestCase):
    def test_open_coin_chest_requires_timer_and_auto_button(self):
        im = canvas()
        im[665:735,353:451] = (72,145,232)
        im[742:760,354:400] = (225,202,30)
        with patch.object(campaign,"page",return_value=("关卡",)):
            self.assertIsNone(campaign.chest(im))
            im[785:831,389:450] = (220,155,45)
            self.assertEqual(campaign.chest(im),(402,707))
            im[742:760] = 0
            self.assertIsNone(campaign.chest(im))

    def test_return_recovers_blank_crop_only_with_matching_restart_label(self):
        reader = Mock()
        reader.read.side_effect = ["","返回","返回"]
        lines = [("返回",122,643),("重新开始",354,643)]
        self.assertEqual(campaign.failure(reader,canvas(),lines),(122,643))
        reader.read.side_effect = [""]
        self.assertIsNone(campaign.failure(reader,canvas(),lines[:1]))

    def test_completed_chapter_is_not_a_fight(self):
        im = canvas()
        paste(im, "next_chapter",199,789)
        self.assertIsNone(campaign.page(im))
        with patch.object(campaign,"back",return_value=(65,804)):
            self.assertEqual(campaign.page(im),("章节完成",(246,803),(65,804)))

    def test_unrated_requires_verified_formation(self):
        reader = Mock()
        reader.read.return_value = ""
        with patch.object(campaign,"page",return_value=("配阵",(335,809))), \
                patch.object(campaign,"main_icon",return_value=None):
            self.assertIsNone(campaign.formation(reader,canvas()))
            reader.read.side_effect = ["一键上阵",""]
            self.assertEqual(campaign.formation(reader,canvas()),(None,None,None,(335,809)))

    def test_stage_header_and_plain_button_agree(self):
        reader = Mock()
        for raw in ("第37一10关","37-10"):
            reader.read.return_value = raw
            self.assertEqual(campaign.stage(reader,canvas(),(184,9,108,28)), "37-10")
        for raw in ("第37一10", "奖励37-10关", "第37一10关卡"):
            reader.read.return_value = raw
            self.assertIsNone(campaign.stage(reader,canvas(),(184,9,108,28)))

    def test_only_ready_chapter_card_not_progress_or_red_dot(self):
        im = canvas()
        im[75:143,328:471] = (91,150,198)
        paste(im, "chapter_title", 333, 81)
        im[115:129,336:402] = (119,233,62)
        im[70:85,453:468] = (0,0,241)
        self.assertIsNone(campaign.chapter_prize(im))
        paste(im, "chapter_ready", 336, 115)
        self.assertEqual(campaign.chapter_prize(im), (369,122))
        with rule_session(replace(current_rules(),campaign_chapter_rewards=False)):
            self.assertIsNone(campaign.chapter_prize(im))
        self.assertIsNone(campaign.chapter_prize(im//2))
        im[:103] = 0
        self.assertIsNone(campaign.chapter_prize(im))

    def test_reward_footer_confirmation_and_safe_empty_area(self):
        reader = Mock()
        reader.labels.return_value = []
        im = canvas()
        im[758:797,173:303] = (46,21,9)
        self.assertIsNone(campaign.reward_action(reader, im))
        paste(im,"campaign_reward",139,138)
        self.assertEqual(campaign.reward_action(reader, im), ("关闭奖励",(238,779)))
        im[785:811,202:274] = game_sample("continue")
        self.assertEqual(campaign.reward_action(reader, im), ("点击继续",(238,798)))
        paste(im, "confirm", 210, 649)
        self.assertEqual(campaign.reward_action(reader, im), ("确认",(239,666)))
        im[:320] = 0
        self.assertIsNone(campaign.reward_action(reader, im))
        reader.labels.return_value = [("恭喜获得六品锦盔", 230, 181)]
        self.assertEqual(campaign.reward_action(reader, im), ("确认",(239,666)))
        for message in ("是否开启自动挂机","消耗元宝","自选奖励","取消"):
            reader.labels.return_value = [("获得奖励",237,181),(message,237,255)]
            self.assertIsNone(campaign.reward_action(reader, im))

    def test_map_state_takes_priority_over_home_label(self):
        im = canvas()
        paste(im, "home", 36, 815)
        with patch.object(campaign, "queue_map", return_value="城外"):
            self.assertEqual(campaign.entrance(im), ("讨伐",(55,828)))
            paste(im, "hosting", 19, 824)
            self.assertEqual(campaign.entrance(im), ("托管中",None))
        self.assertIsNone(campaign.entrance(im))

    def test_no_generic_confirmation_or_next_stage(self):
        im = canvas()
        paste(im, "confirm", 318, 539)
        self.assertIsNone(campaign.confirm(im))
        paste(im, "prompt", 96, 388)
        self.assertEqual(campaign.confirm(im), (347,556))
        im = canvas()
        paste(im, "auto", 116, 677)
        self.assertIsNone(campaign.victory(im))
        paste(im, "victory", 300, 125)
        self.assertEqual(campaign.victory(im), (170,694))
        self.assertIsNone(campaign.victory(im//2))

    def test_pause_only_anchors_controls(self):
        im = canvas()
        paste(im, "pause", 425, 469)
        self.assertIsNone(campaign.controls(im))
        for y in (535,586):
            im[y-20:y+21,421:462] = (232,145,42)
        self.assertEqual(campaign.controls(im), ((441,535),(441,586)))
        paste(im, "skill", 425, 524)
        self.assertEqual(campaign.controls(im), (None,(441,586)))
        paste(im, "double", 424, 573)
        self.assertEqual(campaign.controls(im), (None,None))

    def test_loss_uses_only_a_verified_return_button(self):
        reader = Mock()
        reader.labels.return_value = [("返回", 235, 690)]
        reader.read.return_value = "返回"
        self.assertEqual(campaign.failure(reader, canvas()), (235,690))
        reader.read.return_value = "再战"
        self.assertIsNone(campaign.failure(reader, canvas()))


class Campaign(unittest.TestCase):
    def test_defeat_lock_persists_until_growth(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertFalse(campaign.retry_blocked(db,current_rules(),Mock()))
            campaign.campaign_state(db,True)
            self.assertTrue(campaign.retry_blocked(db,current_rules(),Mock()))
            self.assertFalse(campaign.retry_blocked(db,replace(current_rules(),campaign_retry_after_growth=False),Mock()))
            campaign.campaign_state(db,False)
            self.assertFalse(campaign.retry_blocked(db,current_rules(),Mock()))

    def setUp(self):
        self.d = Mock()
        self.d.frame.side_effect = lambda *a:self.d.last
        self.taps = []
        self.d.tap.side_effect = self.tap
        self.d.last = "home"
        self.trans = {}
        self.hub = ("南征北战",(235,707),(64,815))
        self.chap = ("关卡",(243,811),(65,803))
        self.form = ("配阵",(334,806),(64,806))
        self.states = {"hub":self.hub,"hub2":self.hub,"chapter":self.chap,"available":self.chap,
                       "chapter2":self.chap,"formation":self.form}
        self.pair = ("36-5",2546000,2446000,(334,806))
        self.enterContext(patch.multiple(campaign,
            queue_map=lambda im: im in ("home","auto"),
            entrance={"home":("讨伐",(55,828)),"auto":("托管中",None)}.get,
            page=self.states.get, chest={"hub":(332,671),"chapter":(404,710)}.get,
            stage=lambda *_:"36-5", formation=lambda *_:self.pair,
            reward_panel={"chest":("领取",(237,593))}.get,
            reward_action=lambda r,im: {"reward":("点击继续",(236,789)), "total":("点击继续",(237,824)),
                                         "bonus":("确认",(239,666))}.get(im),
            chapter_prize=lambda im:(369,122) if im=="available" else None,
            controls={"manual":((441,535),(441,586)),"slow":(None,(441,586)),
                      "ready":(None,None)}.get, victory={"win":(170,694)}.get,
            confirm={"ask":(347,556)}.get,
            failure=lambda r,im:(237,698) if im=="loss" else None))

    def tap(self,x,y,delay):
        self.taps.append((self.d.last,x,y))
        self.d.last = self.trans[self.d.last].pop(0)

    def route(self, *pages):
        self.trans = {}
        for src, dst in zip(pages,pages[1:]):
            self.trans.setdefault(src, []).append(dst)
        self.d.last = pages[0]
        campaign.run_campaign(self.d)

    def test_completed_chapter_still_collects_top_right_prize(self):
        self.states["available"] = self.states["cleared"] = ("章节完成",(246,803),(65,804))
        self.route("home","available","bonus","cleared","chapter2","formation","win","ask","auto")
        self.assertEqual(self.taps[1:5], [("available",369,122),("bonus",239,666),
                                         ("cleared",246,803),("chapter2",243,811)])

    def test_direct_chapter_formation(self):
        self.states["cleared"] = ("章节完成",(246,803),(65,804))
        for own,enemy in [(None,None),(16685,16685),(2546000,None)]:
            self.taps.clear()
            self.pair = (None,own,enemy,(334,806))
            with rule_session(replace(current_rules(), campaign_start_unrated=True)):
                self.route("home","cleared","formation","win","ask","auto")
            self.assertEqual(self.taps[1:3],[("cleared",246,803),("formation",334,806)])
        self.taps.clear()
        self.route("home","cleared","cleared","home")
        self.assertEqual(self.taps[1:],[("cleared",246,803),("cleared",65,804)])
        with rule_session(replace(current_rules(),campaign_next_chapter=False,campaign_start_unrated=False)):
            self.taps.clear()
            self.route("home","cleared","home")
            self.assertEqual(self.taps[1:],[("cleared",65,804)])
            self.assertIsNone(campaign.battle_start(self.pair,None,current_rules(),Mock()))

    def test_previous_loss_still_collects_chest_without_start(self):
        with patch.object(campaign,"campaign_state",return_value=True):
            self.route("home","chapter","chest","reward","chapter2","home")
        self.assertEqual([s for s,x,y in self.taps],
                         ["home","chapter","chest","reward","chapter2"])

    def test_overview_and_direct_entry_claim_once_then_enable_hosting(self):
        for pages in (("hub","chest","reward","hub2","chapter"),("chapter","chest","reward","chapter2")):
            self.taps.clear()
            self.route("home",*pages,"formation","win","ask","auto")
            self.assertEqual([s for s,x,y in self.taps],["home",*pages,"formation","win","ask"])
            self.assertEqual(self.taps[-3:], [("formation",334,806),("win",170,694),("ask",347,556)])
            self.taps.clear()
            campaign.run_campaign(self.d)
            self.assertEqual(self.taps,[])

    def test_checkpoint_and_chapter_prize_from_both_routes(self):
        for pages in (("hub","chest","reward","hub2","total","available","bonus","chapter"),
                      ("total","available","bonus","chapter","chest","reward","chapter2")):
            self.taps.clear()
            self.route("home",*pages,"formation","win","ask","auto")
            self.assertEqual([s for s,x,y in self.taps],["home",*pages,"formation","win","ask"])
            self.assertEqual([t for t in self.taps if t[0] in ("total","available","bonus")],
                             [("total",237,824),("available",369,122),("bonus",239,666)])

    def test_chapter_reward_cannot_replay_without_a_page_change(self):
        for pending in ("total", "available"):
            self.taps.clear()
            with self.assertRaises(Pause):
                self.route("home",pending,pending)
            self.assertEqual([s for s,x,y in self.taps],["home",pending])

    def test_late_prize_after_a_stale_card_is_acknowledged_once(self):
        frames = iter(["available"]*5 + ["bonus"]*3 + ["chapter"]*2)
        tap = Mock()
        state = campaign.arrival(self.d.reader, lambda _:next(frames), tap, self.d.report)
        self.assertEqual(state, self.chap)
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(369,122),(239,666)])

    def test_power_gate_exactly_twenty_or_unreadable_or_wrong_stage(self):
        for number, enemy in [("36-5",2746001),("36-5",None),("36-6",2446000)]:
            self.pair = (number,2546000,enemy,(334,806)) if enemy else None
            self.taps.clear()
            self.route("home","hub","chest","reward","hub2","chapter","formation","chapter2","hub","home")
            self.assertEqual(self.taps[-3:], [("formation",64,806),("chapter2",65,803),("hub",64,815)])

    def test_just_below_limit_starts_and_failure_returns(self):
        self.pair = ("36-5",2546000,2746000,(334,806))
        self.route("home","chapter","chest","reward","chapter2","formation","manual","slow","loss","chapter2","home")
        self.assertEqual(self.taps[-5:],[("formation",334,806),("manual",441,535),
                                       ("slow",441,586),("loss",237,698),("chapter2",65,803)])

    def test_defeat_exit_report_requires_confirmed_map(self):
        import sqlite3
        from contextlib import closing
        for end in ("home","unknown"):
            self.d.report.reset_mock()
            self.taps.clear()
            self.d.last = "loss"
            self.trans = {"loss":["chapter2"],"chapter2":[end]}
            with closing(sqlite3.connect(":memory:")) as db:
                if end == "home":
                    campaign.battle(self.d,db)
                else:
                    with self.assertRaises(Pause):
                        campaign.battle(self.d,db)
                self.assertTrue(campaign.campaign_state(db))
            self.assertEqual(self.taps,[("loss",237,698),("chapter2",65,803)])
            self.assertEqual("结算后已核实返回地图" in str(self.d.report.call_args_list),end=="home")

    def test_no_repeat_when_control_stays_unchanged(self):
        self.d.last = "manual"
        self.trans = {"manual":["manual","manual"]}
        with patch("game_packs.sgbh.tasks.events.poll_campaign.time.monotonic",side_effect=[0,1,2,3,121]), self.assertRaises(Pause):
            campaign.battle(self.d)
        self.assertEqual(self.taps, [("manual",441,535),("manual",441,586)])

    def test_already_set_or_unrecognized_prompt_does_not_click(self):
        self.d.last = "ready"
        with patch("game_packs.sgbh.tasks.events.poll_campaign.time.monotonic",side_effect=[0,1,121]), self.assertRaises(Pause):
            campaign.battle(self.d)
        self.assertFalse(self.taps)
        with self.assertRaises(Pause):
            self.route("home","chapter","chest","reward","chapter2","formation","win","other")
        self.assertEqual(self.taps[-1],("win",170,694))
