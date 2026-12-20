from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from extra_tasks import _claim, alliance_carts, run_treasure, treasure_entry
from quest import reference
from test_beacon import canvas
from test_caravan import Replay, road


class ExtraTasks(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.city = reference("daily/15")
        self.tab = canvas(("back",65,808))
        self.tab[400:430,325:423] = (10,190,70)
        self.lines = [("寻宝",230,28),("个人宝藏",130,92),("盟友宝藏",340,92),
                      ("个人宝藏已完成",120,415),("领取",374,415)]
        self.enterContext(patch("extra_tasks.wait_ready",side_effect=lambda b,frame,*a,**kw:frame()))

    def replay(self,*frames):
        d = Replay(self.folder,*frames)
        self.addCleanup(d.db.close)
        d.reader.labels.return_value = self.lines
        return d

    def test_preview_and_wrong_map_never_tap(self):
        self.assertIsNotNone(treasure_entry(self.city))
        self.assertIsNone(treasure_entry(self.city//2))
        d = self.replay(self.city)
        run_treasure(d,True,("个人宝藏","盟友宝藏"))
        self.assertEqual(d.taps,[])

    def test_selected_tab_and_claim_then_verified_return(self):
        reward = canvas(("rewards",238,190),("continue",238,803))
        d = self.replay(self.city,self.city,self.tab,self.tab,self.tab,self.tab,
                        reward,reward,self.tab,self.tab,self.city)
        run_treasure(d,False,("个人宝藏",))
        self.assertEqual(d.taps,[treasure_entry(self.city),(130,92),(374,415),(238,803),(65,808)])

    def test_unselected_rewards_costs_and_wrong_colour_are_rejected(self):
        self.assertIsNone(_claim(self.tab,self.lines,"盟友宝藏"))
        self.assertIsNone(_claim(self.tab,self.lines+[("购买",33,20)],"个人宝藏"))
        self.assertIsNone(_claim(np.zeros_like(self.tab),self.lines,"个人宝藏"))
        self.assertIsNone(_claim(self.tab,self.lines[:3]+[("领取",374,415)],"个人宝藏"))

    def test_ally_selection_only(self):
        d = self.replay(self.tab,self.tab,self.tab,self.tab,self.city)
        run_treasure(d,False,("盟友宝藏",))
        self.assertEqual(d.taps,[(340,92),(65,808)])

    def test_alliance_avoids_signup_and_other_tab_claims(self):
        im = road()
        im[400:430,325:423] = (10,190,70)
        lines = [("同盟商队",373,737),("同盟商队可领取",113,415),("领取",374,415)]
        for extra,expected in [([("确认报名",260,520)],[]),([],[(373,737),(374,415)]),([],[])]:
            d = self.replay(im)
            d.frame()
            d.reader.labels.return_value = lines+extra
            alliance_carts(d)
            self.assertEqual(d.taps,expected)
        self.assertTrue(d.has_pending("同盟商队领取"))
