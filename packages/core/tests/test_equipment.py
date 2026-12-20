"""Exercise navigation and spend checks without accessing a game or live history."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from cultivation import Preferences
from daily import Daily
from equipment import improve, materials
from gameplay import current_rules
from report_goals import parse_goal


def lines(*texts):
    return [(text, 220, 320+i*30) for i,text in enumerate(texts)]


class EquipmentTests(TestCase):
    def setUp(self):
        self.prefs = Preferences(("貂蝉","赵云"),True,False,False)
        self.task = Mock(preferences=self.prefs, policy=current_rules())
        self.task.stop.is_set.return_value = False
        self.task.stop.wait.return_value = False
        self.history = Daily(Mock(), Mock(), Path(self.enterContext(TemporaryDirectory())))
        self.addCleanup(self.history.db.close)
        self.goal = parse_goal("拥有1件20级传奇装备0/1")
        self.data = {
            "hero":[("装备",427,820),("升级",240,710)],
            "worn":[("全部脱下",120,706), ("自动穿戴",350,706)],
            "detail":[("传奇头盔",190,200), ("强化等级19",205,320), ("强化",330,610), ("锻造",125,610)],
            "强化":[("装备强化",232,110),("传奇头盔",200,210),("强化等级19",208,260),
                  ("自动填充",122,653),("强化",345,653)],
            "锻造":[("装备锻造",232,110),("传奇头盔",200,210),("锻造等级2",208,260),
                  ("自动填充",122,653),("强化",345,653)],
        }
        self.data["filled"] = self.data["强化"] + lines("已选2件","灰装未穿戴+0","绿色装备未穿戴0级")
        self.data["stone"] = self.data["锻造"] + lines("锻造石:105/5")
        for page, action, level in [("up", "强化", 20), ("forged", "锻造", 3)]:
            self.data[page] = self.data[action].copy()
            self.data[page][2] = (f"{action}等级{level}",208,260)
        self.enterContext(patch("equipment.training.is_hero", return_value=True))
        self.enterContext(patch("equipment.training.detail_level", return_value=59))
        self.slots = self.enterContext(patch("gear_icons.red_slots", return_value=[(82,535)]))
        self.badge = self.enterContext(patch("gear_icons.red_button", return_value=False))
        self.enterContext(patch("gear_icons.close_corner", return_value=(436,150)))
        self.image = np.zeros((846,476,3), np.uint8)
        self.image[680:736,278:426] = (35,180,65)
        self.image[623:680,267:436] = (35,180,65)
        self.image[623:680,56:190] = (35,180,65)

    def replay(self, *pages):
        self.task.frame.return_value = self.image
        self.task.reader.labels.side_effect = [self.data[p] for p in ("hero","worn","worn","worn",*pages)]
        improve(self.task,self.history,self.goal)
        return [c.args[0] for c in self.task.click.call_args_list]

    def test_wear_only_after_specific_hero_and_red_slot_only(self):
        self.slots.return_value = []
        self.assertEqual(self.replay(), [(427,820),(350,706)])
        self.task.click.reset_mock()
        with patch("equipment.training.is_hero", return_value=False):
            self.task.hero_card.return_value = None
            self.assertEqual(self.replay(), [])
        self.image[680:736] = 128
        self.assertEqual(self.replay(), [(427,820)])

    def test_matching_gear_upgrade_and_marked_forge_then_leave_both_popups(self):
        self.badge.return_value = True
        self.assertEqual(self.replay("detail","强化","filled","filled","up","detail",
                                     "锻造","stone","stone","forged","detail"),
                         [(427,820),(350,706),(82,535),(330,610),(122,653),(345,653),(436,150),
                          (125,610),(122,653),(345,653),(436,150),(436,150)])
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备强化","confirmed"),("装备锻造","confirmed")])

    def test_no_forge_without_its_own_badge(self):
        actions = self.replay("detail","强化","filled","filled","up","detail")
        self.assertEqual(actions.count((345,653)),1)
        self.assertNotIn((125,610),actions)
        self.assertEqual(actions[-2:],[(436,150)]*2)

    def named_gear(self):
        self.slots.return_value = [(238,495),(92,619)]
        self.badge.return_value = True
        self.data["named"] = [("装备详情",238,177),("麒须锦盔",157,219),("传奇",133,241),
                              ("脱下",409,225),("更换",409,266),("强化",349,777),("锻造",126,777)]
        self.data["preview"] = [("强化",237,104),("21级",51,230),("27/170",259,230),
                                ("自动填充",166,670),("强化",309,670)]
        self.data["empty"] = self.data["preview"] + [("当前没有可消耗的强化材料及装备",238,495),
                                ("当前强化材料及道具不足",122,609),("获取更多",400,608)]
        self.data["direct"] = [("装备锻造",238,144),("麒须锦盔",238,266),
                               ("2",218,293),("3",261,293),("锻造",238,670)]
        self.data["done"] = self.data["direct"][:2]+[("3>4",238,293),("锻造",238,670)]
        self.image[644:694,70:391] = (230,165,45)
        tile = np.random.default_rng(2).integers(0,255,(33,57,3),dtype=np.uint8)
        for x,y in ((40,228),(208,145),(208,193)):
            self.image[y:y+33,x:x+57] = tile
        self.goal = parse_goal("拥有1件30级传奇装备0/1")
        self.task.reader.read.return_value = "250/150"
        stone = self.image[534:612,199:277]
        stone[:] = (20,135,238)
        cv2.line(stone,(28,20),(47,25),(250,250,255),6)
        cv2.line(stone,(37,23),(31,48),(250,250,255),4)

    def test_equipped_named_helmet_no_materials_then_direct_stone_forge(self):
        self.named_gear()
        actions = self.replay("named","empty","named","direct","direct","done","named")
        self.assertEqual(actions,[(427,820),(350,706),(92,619),(349,777),(436,150),
                                  (126,777),(238,670),(436,150),(436,150)])
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备锻造","confirmed")])

    def test_icon_only_enhancement_matches_detail_and_level_before_commit(self):
        self.named_gear()
        self.badge.return_value = False
        self.data["selected"] = self.data["preview"] + lines("已选1件","灰装未穿戴+0")
        self.data["higher"] = [("22级",51,230)] + [v for v in self.data["preview"] if v[0]!="21级"]
        self.data["higher"].append(("当前强化材料及道具不足",122,609))
        actions = self.replay("named","preview","selected","selected","higher","named")
        self.assertEqual(actions[3:],[(349,777),(166,670),(309,670),(436,150),(436,150)])
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备强化","confirmed")])

    def test_rejects_other_item_between_detail_and_enhancement(self):
        self.named_gear()
        self.image[145:178,208:265] = 0
        self.assertEqual(self.replay("named","preview")[-2:],[(349,777),(436,150)])
        self.assertEqual(self.history.count("装备强化"),0)

    def test_plus_on_detail_not_forge_level_or_other_slot(self):
        self.named_gear()
        self.goal = parse_goal("拥有1件20级传奇装备0/1")
        self.data["named"] += [("+21",93,222),("等级2",83,271),("+14",210,74)]
        self.assertNotIn((349,777),self.replay("named"))

    def test_no_direct_forge_for_red_balance_missing_hammer_or_insufficient_stock(self):
        for case in ("red","other","reserve","changed","unknown","extra"):
            with self.subTest(case=case):
                self.task.click.reset_mock()
                self.named_gear()
                if case == "red":
                    self.image[591:601,220:235] = (0,0,240)
                if case == "other":
                    self.image[550:590,220:250] = 0
                if case == "reserve":
                    self.task.reader.read.return_value = "249/150"
                if case == "unknown":
                    self.data["direct"][2] = ("?",218,293)
                if case == "extra":
                    self.data["direct"].append(("消耗元宝10",110,590))
                pages = ["named","empty","named","direct"]
                if case == "changed":
                    self.task.reader.read.side_effect = ["250/150"]*2 + ["251/150"]*2
                    pages.append("direct")
                actions = self.replay(*pages,"named")
                self.task.reader.read.side_effect = None
                self.assertNotIn((238,670),actions)
                self.assertEqual(self.history.count("装备锻造"),0)

    def test_disabled_forge_and_wrong_equipment_category(self):
        self.named_gear()
        self.task.policy = replace(self.task.policy,allow_equipment_forge=False)
        self.assertNotIn((126,777),self.replay("named","empty","named"))
        self.task.click.reset_mock()
        self.goal = parse_goal("强化普通武器1次0/1")
        self.assertNotIn((349,777),self.replay("named"))

    def test_target_quality_level_and_slot_must_match(self):
        for name,level in [("普通头盔",19),("传奇头盔",20),("专属武器",1)]:
            self.task.click.reset_mock()
            self.data["detail"][:2] = [(name,190,200),(f"强化等级{level}",205,320)]
            self.assertNotIn((330,610),self.replay("detail"))

    def test_selection_checks_entire_batch_and_preference(self):
        valid = ["已选1件","灰装未穿戴+0"]
        self.assertTrue(materials(lines(*valid), "强化",self.prefs,100))
        self.assertIsNone(materials(lines(*valid), "强化",replace(self.prefs,allow_equipment_fodder=False),100))
        for entry in ["蓝装未穿戴+0","绿装已穿戴+0","灰装未穿戴+1","灰装未穿戴","灰装+0","已锁定"]:
            self.assertIsNone(materials(lines("已选1件",entry),"强化",self.prefs,100))
        for entry in ["消耗元宝1","购买","消耗玄铁1","锻造石:150/20","蓝装未穿戴+0"]:
            self.assertIsNone(materials(lines(*valid,entry),"强化",self.prefs,100))
        self.assertIsNone(materials(lines("已选2件",valid[1]),"强化",self.prefs,100))
        self.assertIsNone(materials(lines("锻造石:105/5"),"强化",self.prefs,100))
        self.assertIsNone(materials(lines("锻造石:104/5"),"锻造",self.prefs,100))
        self.assertIsNone(materials(lines("锻造石:105/5"),"锻造",self.prefs,101))

    def test_selection_changed_between_two_frames_no_commit(self):
        self.data["changed"] = self.data["强化"] + lines("已选1件","灰装未穿戴+0")
        actions = self.replay("detail","强化","filled","changed","detail")
        self.assertNotIn((345,653),actions)
        self.assertEqual(self.history.count("装备强化"),0)

    def test_stop_before_commit_does_not_write_a_pending_order(self):
        self.task.stop.is_set.return_value = True
        with self.assertRaises(InterruptedError):
            self.replay("detail","强化","filled","filled")
        self.assertEqual(self.history.count("装备强化"),0)

    def test_ambiguous_result_blocks_replay_across_runs(self):
        self.badge.return_value = True
        actions = self.replay("detail","强化","filled","filled",*(["filled"]*5))
        self.assertEqual(actions.count((345,653)),1)
        self.assertNotIn((125,610),actions)
        self.task.click.reset_mock()
        self.assertEqual(self.replay(),[])
        self.assertEqual(self.history.db.execute("SELECT state FROM actions").fetchall(),[("pending",)])
