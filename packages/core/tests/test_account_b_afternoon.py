import unittest
from unittest.mock import Mock, patch
from dataclasses import replace
import numpy as np

from game_packs.sgbh.tasks.events import campaign_rewards
from game_packs.sgbh.tasks.hero import hero_training
from game_packs.sgbh.tasks.report import report_build
from game_packs.sgbh.tasks.city import troop_training
from game_packs.sgbh.tasks.hero.hero_roster import Card


class AfternoonB(unittest.TestCase):
    def setUp(self):
        self.im = np.zeros((846,476,3),np.uint8)
        self.reader = Mock()

    def test_arrow_wobble_only_on_identical_full_bar(self):
        step = report_build.Progress(("伐木场",5),309,True,(412,352))
        self.assertTrue(report_build.same_progress(step,replace(step,button=(411,352))))
        for update in [dict(button=(406,352)),dict(pixels=305),dict(identity=("铁矿",5)),dict(ready=False)]:
            self.assertFalse(report_build.same_progress(step,replace(step,**update)))

    def test_recruitable_card_is_not_an_owned_hero(self):
        first = Card((64,147),"传奇","","")
        second = Card((180,147),"传奇","群","骑兵")
        self.im[190:215,25:84] = (0,190,0)
        self.reader.read.return_value = "可招募"
        with patch("game_packs.sgbh.tasks.hero.hero_roster.visible",return_value=[first,second]), patch.object(hero_training,"is_roster",return_value=True):
            self.assertEqual(hero_training.owned_cards(self.reader,self.im),[second])
            self.assertTrue(hero_training.still_first(self.reader,self.im,second.point,second))
            self.assertFalse(hero_training.still_first(self.reader,self.im,first.point,first))

    def test_hero_award_only_continues_at_footer(self):
        self.im[780:816,360:452] = (0,190,0)
        words = {774:"恭喜获得精英武将一潘凤",812:"点击任意位置继续",632:"武将技能",776:"分享"}
        self.reader.read.side_effect = lambda im,box,s:words.get(box[1],"")
        self.assertEqual(campaign_rewards.reward_action(self.reader,self.im),("新武将展示点继续",(238,830)))
        words[812] = "分享"
        self.assertIsNone(campaign_rewards.reward_action(self.reader,self.im))

    def test_missing_cavalry_needs_next_section_and_two_camps(self):
        self.reader.labels.return_value = [("训兵队列",38,310),("出征队列",38,506)]
        rows = {"步兵营":("空闲中",(203,343)),"弓兵营":("空闲中",(203,390))}
        self.assertTrue(troop_training.two_camp_drawer(self.reader,self.im,rows))
        self.reader.labels.return_value = [("训兵队列",38,310)]
        self.assertFalse(troop_training.two_camp_drawer(self.reader,self.im,rows))

    def test_slow_capture_does_not_add_two_more_screenshots(self):
        from game_packs.sgbh.tasks.report.quest import wait_report_scroll
        before,frame,stop = Mock(),Mock(),Mock()
        before.metadata = {"frame_id":206,"elapsed_ms":4908}
        stop.wait.return_value = False
        wait_report_scroll(before,frame,stop)
        frame.assert_not_called()
        self.assertAlmostEqual(stop.wait.call_args.args[0],3.5,delta=.1)
