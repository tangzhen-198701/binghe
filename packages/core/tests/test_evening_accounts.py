import unittest
from unittest.mock import Mock,patch
import numpy as np

from game_packs.sgbh.tasks.hero import hero_training
from game_packs.sgbh.tasks.hero import star_upgrade
from game_packs.sgbh.tasks.events import poll_campaign
from game_packs.sgbh.tasks.report.quest import game_sample
from test_star_upgrade import popup


class EveningAccounts(unittest.TestCase):
    def test_short_xp_price_is_measured_from_scroll_edge(self):
        im = np.zeros((846,476,3),np.uint8)
        im[690:746,136:340] = (210,160,40)
        im[721:738,185:206] = game_sample("hero_xp_hd")
        reader = Mock()
        reader.labels.return_value = [("升级",238,705),("巛6·6万/1万",241,727)]
        reader.read.side_effect = lambda im,b,s: "升级" if b[1]==687 else ("6·6万/1万" if b[0]>=207 else "6万/1万")
        self.assertEqual(hero_training.upgrade_offer(reader,im),((238,705),66000,10000))
        im[721:738,185:206] = 0
        self.assertIsNone(hero_training.upgrade_offer(reader,im))

    def test_red_shard_count_needs_whole_page_agreement(self):
        im = popup(19,False)
        im[602:612,216:220] = (0,0,240)
        reader = Mock()
        reader.read.side_effect = lambda im,b,s,*args: "升星" if b[0]==195 else ("5n20" if b[0]==0 else "5/120")
        for label,expected in [("5/120",(5,120)),("6/120",None)]:
            reader.labels.return_value = [(label,240,615)]
            state = star_upgrade.dialog(reader,im)
            self.assertEqual(state.shards,expected)
            self.assertIsNone(state.button)

    def test_delayed_formation_needs_two_matching_readings(self):
        ready = ("3-5",100000,110000,(335,809))
        missing = ("3-5",None,None,(335,809))
        other = ("3-5",100000,310000,(335,809))
        for values,expected in [([None,missing,ready,ready],ready),([ready,other],None),([missing]*4,None)]:
            with patch.object(poll_campaign,"formation",side_effect=values):
                self.assertEqual(poll_campaign.read_formation(Mock(),Mock(),False),expected)

    def test_archer_name_ignores_only_plaque_edge_noise(self):
        from game_packs.sgbh.tasks.city import troop_training as troop
        reader = Mock()
        reader.read.side_effect = lambda im,b,s:{197:"、`·弓兵营",135:"详情",194:"升级"}.get(b[0],"")
        with patch.object(troop,"locate",side_effect=lambda im,k,*a:(318,481) if k=="training_radial" else None):
            im = np.zeros((846,476,3),np.uint8)
            self.assertEqual(troop.training_menu(reader,im,"弓兵营"),(322,481))
            self.assertIsNone(troop.training_menu(reader,im,"步兵营"))

    def test_settled_scroll_returns_latest_frame_for_title_check(self):
        from game_packs.sgbh.tasks.report import quest
        from test_account_a_afternoon import NumberedFrame
        stop = Mock()
        stop.wait.return_value = False
        first,second = NumberedFrame(80,2),NumberedFrame(80,3)
        frame = Mock(side_effect=[first,second])
        latest = quest.wait_report_scroll(NumberedFrame(0,1),frame,stop)
        self.assertIs(latest,second)
