from unittest import TestCase
from unittest.mock import Mock
import cv2
import numpy as np

from game_packs.sgbh.tasks.hero.hero_roster import Card, visible, bonuses, _covered_troop
from game_packs.sgbh.tasks.hero.guided_star import universal_type, single_stock


class RosterTests(TestCase):
    def test_occluded_badge_requires_hand_color_and_two_intact_agreeing_edges(self):
        hsv = np.zeros((846,476,3),np.uint8)
        target = Card((180,147),"传奇","蜀","")
        peers = [Card((x,331),"史诗","吴","步兵") for x in (64,180)]
        hsv[196:209,131:138] = (12,80,240)
        for c in [target,*peers]:
            x,y = c.point
            hsv[y+53:y+60,x-32:x-29] = (60,175,220)
            hsv[y+53,x-32:x-29] = (60,175,100)
        image = cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR)
        tips = [(84,142)]
        self.assertEqual(_covered_troop(image,hsv,target,peers,tips),"步兵")
        self.assertEqual(_covered_troop(image,hsv,target,peers,[]),"")
        self.assertEqual(_covered_troop(image,hsv,target,peers[:1],tips),"")
        conflict = Card(peers[0].point,"传奇","魏","弓兵")
        self.assertEqual(_covered_troop(image,hsv,target,peers+[conflict],tips),"")
        hsv[200:207,148:151] = (12,80,240)
        self.assertEqual(_covered_troop(image,hsv,target,peers,tips),"")

    def test_level_order_within_tier_skip_locked(self):
        hsv = np.zeros((846,476,3),np.uint8)
        for x,y,h,v in [(10,64,103,245),(126,64,141,245),(242,64,18,245),
                        (10,248,18,245),(126,248,18,110)]:
            hsv[y:y+3,x:x+105] = (h,165,v)
            hsv[y:y+160,x:x+3] = (h,165,v)
        cards = visible(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR))
        self.assertEqual([c.point for c in cards],[(296,146),(64,330),(180,146),(64,146)])
        self.assertEqual(visible(None),[])

    def test_blue_border_does_not_mask_infantry(self):
        hsv = np.zeros((846,476,3),np.uint8)
        hsv[64:67,10:115] = (103,165,245)
        hsv[64:224,10:13] = (103,165,245)
        badge = hsv[193:211,13:31]
        y,x = np.ogrid[:18,:18]
        badge[abs(y-10)+abs(x-10)>10] = (103,165,245)
        badge[5:14,5:14] = (58,190,210)
        cards = visible(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR))
        self.assertEqual(cards[0].troop,"步兵")

    def test_march_requires_three_types_and_separates_bonuses(self):
        for nation,enemy in (("群","魏"),("吴","蜀"),("蜀","魏"),("魏","吴")):
            team = [Card((0,0),"传奇",nation,t) for t in ("骑兵","步兵","弓兵")]
            self.assertEqual(bonuses(team,enemy),(20,0 if nation=="群" else 20))
            self.assertEqual(bonuses(team,nation),(20,0))
            self.assertIsNone(bonuses(team[:2]+[team[0]]))
            self.assertIsNone(bonuses(team[:2]))

    def test_isolated_stock_digit_and_ambiguous_readings(self):
        reader = Mock()
        image = np.zeros((846,476,3),np.uint8)
        image[701:713,82:91] = 255
        reader.read.return_value = "555"
        self.assertEqual(single_stock(reader,image,183),(5,))
        reader.read.side_effect = ["555","555","666"]
        self.assertIsNone(single_stock(reader,image,183))
        image[701:713,93:102] = 255
        self.assertIsNone(single_stock(reader,image,183))

    def test_shard_type_must_be_identifiable(self):
        hsv = np.zeros((846,476,3),np.uint8)
        for h,kind in [(18,"传奇"),(141,"史诗"),(106,"稀有"),(52,None)]:
            hsv[661:698,38:73] = (h,200,245)
            self.assertEqual(universal_type(cv2.cvtColor(hsv,cv2.COLOR_HSV2BGR),180),kind)
