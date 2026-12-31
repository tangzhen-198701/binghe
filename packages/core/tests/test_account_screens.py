import unittest
from unittest.mock import Mock, patch
from threading import Event

import numpy as np

from game_packs.sgbh.tasks.alliance import alliance_daily
from game_packs.sgbh.tasks.hero import hero_training as hero
from game_packs.sgbh.vision import map_controls
from game_packs.sgbh.tasks.report import quest
from game_packs.sgbh.tasks.city import troop_training
from game_packs.sgbh.tasks.report.main_task import MainTask


class AccountScreens(unittest.TestCase):
    def setUp(self):
        self.im = np.zeros((846,476,3),np.uint8)
        self.reader = Mock()

    def test_lower_daily_icon_and_dimmed_background(self):
        self.im[560:588,13:47] = map_controls._icon("daily/15",13,441,47,469)
        self.assertEqual(map_controls.daily_point(self.im),(30,574))
        self.assertIsNone(map_controls.daily_point(self.im//2))

    def test_story_needs_both_tabs_and_close(self):
        self.reader.read.return_value = "剧情任务"
        for name,x,y in [("main",237,744),("daily",386,744),("close",451,89)]:
            self.assertIsNone(quest.report_title(self.reader,self.im))
            icon = quest.reference("tab_"+name)
            h,w = icon.shape[:2]
            self.im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = icon
        self.assertEqual(quest.report_title(self.reader,self.im),"剧情任务")
        self.assertEqual(quest.report_close(self.reader,self.im),(451,89))

    def test_join_prompt_requires_both_buttons_and_title(self):
        self.im[633,65] = (60,202,249)
        self.im[633,270] = (216,163,59)
        for title in ["","加入同盟"]:
            self.reader.read.side_effect = [title,"创建同盟","加入同盟"]
            self.assertEqual(alliance_daily.join_dismiss(self.reader,self.im), (238,140) if title else None)

    def test_unlock_only_continue_then_recheck_camp(self):
        task = Mock(reader=self.reader)
        self.reader.read.side_effect = ["新土兵解锁!","点击继续","", ""]
        with patch.object(troop_training,"_stable",side_effect=lambda t,read,*a,**kw:read(self.im)), patch.object(
                troop_training,"offer",return_value=None) as offer:
            troop_training._choose(task,Mock(),"弓兵营")
        task.click.assert_called_once_with((238,803),1)
        offer.assert_called_once_with(self.reader,self.im,"弓兵营",False)

    def test_animation_after_upgrade_never_repeats_tap(self):
        tap = Mock()
        task = MainTask(self.reader,Mock(return_value=self.im),tap,Event(),Mock(),500,Mock())
        with patch.object(hero,"upgrade_offer",return_value=((238,705),400000,350000)), patch.object(
                hero,"same_detail",return_value=True), patch.object(hero,"detail_level",side_effect=[60,None,60,61]):
            task.upgrade_once(self.im,hero.FIRST,60)
        tap.assert_called_once_with(238,705,2)

    def test_guided_arrow_wins_over_false_match_on_details(self):
        from game_packs.sgbh.tasks.report import report_build
        self.reader.read.side_effect = lambda im,box,s: "详情" if box[1] == 491 else "21都督府"
        with patch.object(report_build,"locate",side_effect=lambda im,key,*a: (155,478) if key=="poll_upgrade" else None), patch.object(
                report_build,"match_icon",return_value=(143,223)), patch("game_packs.sgbh.vision.task_guides.near_target",side_effect=lambda im,p,r:p==(237,513)):
            self.assertEqual(report_build.menu(self.reader,self.im,"都督府等级达到22级"),("升级","都督府",(237,513)))
            self.assertIsNone(report_build.menu(self.reader,self.im,"仓库等级达到22级"))

    def test_unjoined_donation_only_dismisses_backdrop(self):
        d = Mock(last=self.im)
        d.frame.return_value = self.im
        with patch.object(alliance_daily,"join_dismiss",return_value=(238,140)), patch.object(
                alliance_daily,"wait_for",return_value=self.im), patch.object(alliance_daily,"technology") as tech:
            self.assertFalse(alliance_daily.report_donation(d))
            self.assertIs(d.unjoined,True)
            d.tap.assert_called_once_with(238,140,1)
            tech.assert_not_called()

    def test_production_detail_requires_all_labels_before_backdrop(self):
        from game_packs.sgbh.navigation.return_path import escape
        self.reader.labels.return_value = []
        words = {(0,330,176,38):"铁矿等级6",(80,381,90,31):"耗时",
                 (309,381,90,31):"产出",(192,632,94,48):"升级"}
        self.reader.read.side_effect = lambda im,box,*args: words.get(box,"")
        with patch("game_packs.sgbh.tasks.report.main_task.building_icon",side_effect=lambda im,key:(411,355) if key=="arrow" else None):
            self.assertEqual(escape(self.reader,self.im),("建筑进度详情",(238,314)))
            del words[309,381,90,31]
            self.assertIsNone(escape(self.reader,self.im))
