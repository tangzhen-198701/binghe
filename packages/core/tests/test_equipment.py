"""Exercise navigation and spend checks without accessing a game or live history."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.policies.cultivation import Preferences
from game_packs.sgbh.tasks.daily.daily import Daily
from game_packs.sgbh.tasks.hero.equipment import improve, materials
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.report_goals import parse_goal


def lines(*texts):
    return [(text, 220, 320+i*30) for i,text in enumerate(texts)]


class EquipmentTests(TestCase):
    def test_wear_retry_needs_matching_captions_color_and_no_prompt(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _wear_button
        reader = self.task.reader
        reader.labels.return_value = [("自动穿戴",324,717)]
        reader.read.return_value = "全部脱下"
        self.assertIsNone(_wear_button(self.image,_labels(reader,self.image)))
        self.image[700:735,55:200] = (230,165,45)
        self.assertEqual(_wear_button(self.image,_labels(reader,self.image)),(324,717))
        reader.read.side_effect = ["全部脱下",""]
        self.assertIsNone(_wear_button(self.image,_labels(reader,self.image)))
        reader.labels.return_value.append(("提示",220,200))
        self.assertIsNone(_wear_button(self.image,_labels(reader,self.image)))

    def test_forge_button_recovery_does_not_turn_epic_into_legendary(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _point, _item
        self.named_gear()
        reader = self.task.reader
        reader.labels.return_value = [v for v in self.data["named"] if v[0] not in ("传奇","锻造")]
        self.image[752:797,50:200] = (230,165,45)
        reader.read.side_effect = ["史诗","","史诗","史诗","锻造","锻造"]
        result = _labels(reader,self.image)
        self.assertEqual(_point(result,"锻造"),(126,776))
        self.assertEqual(_point(result,"史诗"),(133,241))
        self.assertIsNone(_item(result,self.goal))
        reader.read.side_effect = ["史诗","","传奇","传奇","锻造","锻造"]
        self.assertIsNone(_point(_labels(reader,self.image),"传奇"))

    def test_tile_plus_requires_explicit_cross_and_no_conflicting_number(self):
        from game_packs.sgbh.tasks.hero.equipment import _tile_level
        reader = self.task.reader
        reader.read.return_value = "25"
        self.assertIsNone(_tile_level(reader,self.image))
        self.image[219:227,81] = 255
        self.image[222:224,78:85] = 255
        self.assertEqual(_tile_level(reader,self.image),"+25")
        reader.read.side_effect = ["25","425","25","25"]
        self.assertIsNone(_tile_level(reader,self.image))

    def test_ambiguous_epic_name_needs_full_corroboration(self):
        from game_packs.sgbh.tasks.hero.equipment import _tile_name
        reader = self.task.reader
        reader.read.side_effect = ["六台战靴","六台战靴","六合战靴","六合战靴"]
        self.assertEqual(_tile_name(reader,self.image,True),"六合战靴")
        reader.read.side_effect = ["六台战靴","六台战靴","六合战靴"] + [""]*5
        self.assertIsNone(_tile_name(reader,self.image,True))
        reader.read.side_effect = ["六台战靴","六合护臂"]
        self.assertIsNone(_tile_name(reader,self.image,True))

    def test_merged_epic_title_also_needs_local_confirmation(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _item
        reader = self.task.reader
        reader.labels.return_value = [("装备详情",237,177),("+22六台战靴",136,220),
                                      ("史诗",133,241),("脱下",408,223),("更换",405,264)]
        goal = parse_goal("强化装备1次0/1")
        reader.read.side_effect = ["六台战靴","八台战靴","六合战靴","六合战靴"]
        self.assertEqual(_item(_labels(reader,self.image),goal),"六合战靴")
        reader.read.return_value = "六台护臂"
        reader.read.side_effect = None
        self.assertIsNone(_item(_labels(reader,self.image),goal))

    def test_fill_recovery_ignores_dimmed_button_and_prompt(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _panel
        self.named_gear()
        reader = self.task.reader
        reader.labels.return_value = [v for v in self.data["preview"] if v[0]!="自动填充"]
        reader.read.return_value = "自动填充"
        self.assertEqual(_panel(_labels(reader,self.image),"强化"),(166,671))
        reader.labels.return_value.append(("提示",238,233))
        self.assertIsNone(_panel(_labels(reader,self.image),"强化"))
        reader.labels.return_value.pop()
        self.image[640:700,80:240] = 0
        self.assertIsNone(_panel(_labels(reader,self.image),"强化"))

    def setUp(self):
        self.furnace = self.enterContext(patch("game_packs.sgbh.tasks.city.building_memory.furnace_level",return_value=15))
        self.prefs = Preferences(("貂蝉","赵云"),True,False)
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
        self.enterContext(patch("game_packs.sgbh.tasks.hero.equipment.training.is_hero", return_value=True))
        self.enterContext(patch("game_packs.sgbh.tasks.hero.equipment.training.detail_level", return_value=59))
        self.slots = self.enterContext(patch("game_packs.sgbh.vision.gear_icons.red_slots", return_value=[(82,535)]))
        self.badge = self.enterContext(patch("game_packs.sgbh.vision.gear_icons.red_button", return_value=False))
        self.enterContext(patch("game_packs.sgbh.vision.gear_icons.close_corner", return_value=(436,150)))
        self.image = np.zeros((846,476,3), np.uint8)
        self.image[680:736,278:426] = (35,180,65)
        self.image[623:680,267:436] = (35,180,65)
        self.image[623:680,56:190] = (35,180,65)

    def replay(self, *pages):
        self.task.frame.return_value = self.image
        self.task.reader.labels.side_effect = [self.data[p] for p in ("hero","worn","worn","worn",*pages)]
        improve(self.task,self.history,self.goal)
        return [c.args[0] for c in self.task.click.call_args_list]

    def ordered(self):
        from game_packs.sgbh.tasks.hero.hero_plan import Turn, empty
        turn = Turn(Path(self.enterContext(TemporaryDirectory())), self.task.log)
        turn.plan = dict(empty(), version=7, enhance=["q", "d"], forge=["d", "q"])
        turn.roster["heroes"] = [dict(id="d", name="貂蝉"), dict(id="q", name="小乔")]
        self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_plan.active", return_value=turn))
        self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_walk.roster"))
        self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_walk.first"))
        self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_walk.stable", return_value=(62,818)))
        self.seek = self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_walk.seek", return_value=(self.image, None)))
        def identify(im, rows):
            return self.seek.call_args.args[-1] if im is self.image else None
        self.enterContext(patch("game_packs.sgbh.tasks.hero.hero_walk.identify", side_effect=identify))
        self.task.frame.return_value = np.zeros_like(self.image)
        return turn

    def test_saved_orders_independent_wait_and_no_substitute(self):
        turn = self.ordered()
        enhance = parse_goal("进行装备强化1次0/1")
        forge = parse_goal("装备锻造1次0/1")
        turn.plan["wait_forge"] = True
        with patch("game_packs.sgbh.tasks.hero.equipment._improve_hero", side_effect=["short","submitted","short"]) as act:
            for goal in (enhance, enhance, forge, forge):
                improve(self.task, self.history, goal)
        self.assertEqual([(c.args[3], c.args[-1]) for c in act.call_args_list],
                         [("小乔","enhance"),("貂蝉","enhance"),("貂蝉","forge")])
        self.assertEqual([c.args[-1]["id"] for c in self.seek.call_args_list], ["q","d","d"])
        self.task.select_card.assert_not_called()
        self.assertFalse(turn.blocked)

    def test_no_order_no_wear_and_ambiguous_result_stops_turn(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        turn = self.ordered()
        turn.plan["enhance"] = []
        improve(self.task, self.history, parse_goal("进行装备强化1次0/1"))
        self.task.frame.assert_not_called()
        with patch("game_packs.sgbh.tasks.hero.equipment._improve_hero", return_value="uncertain") as act:
            with self.assertRaises(ReportRetry):
                improve(self.task, self.history, parse_goal("装备锻造1次0/1"))
            self.assertTrue(turn.blocked)
            act.assert_called_once()
        self.task.select_card.assert_not_called()
        self.task.click.assert_not_called()

    def test_account_enhancement_never_forges_and_forge_never_enhances(self):
        turn = self.ordered()
        self.badge.return_value = True
        for title, pages, forbidden in (
                ("进行装备强化1次0/1", ["强化","filled","filled","up"], (125,610)),
                ("装备锻造1次0/1", ["锻造","stone","stone","forged"], (330,610))):
            self.task.click.reset_mock()
            self.task.frame.side_effect = [np.zeros_like(self.image)] + [self.image]*15
            self.task.reader.labels.side_effect = [self.data[p] for p in
                ("hero","worn","worn","worn","worn","detail",*pages,"detail")]
            improve(self.task, self.history, parse_goal(title))
            actions = [c.args[0] for c in self.task.click.call_args_list]
            self.assertNotIn(forbidden, actions)
            self.assertEqual(actions.count((345,653)), 1)
        self.assertFalse(turn.blocked)
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备强化","confirmed"),("装备锻造","confirmed")])

    def test_ordered_forge_reserve_and_next_hero(self):
        self.ordered()
        self.badge.return_value = True
        self.task.policy = replace(current_rules(), forge_stone_reserve=101)
        # Each seek supplies the first attribute frame, then capture one frame per sheet.
        self.task.frame.side_effect = ([np.zeros_like(self.image)] + [self.image]*8
                                       + [np.zeros_like(self.image)] + [self.image]*10)
        self.data["enough"] = self.data["锻造"] + lines("锻造石:106/5")
        start = ("hero","worn","worn","worn","worn","detail","锻造")
        self.task.reader.labels.side_effect = [self.data[p] for p in
            (*start,"stone","detail",*start,"enough","enough","forged","detail")]
        improve(self.task, self.history, parse_goal("装备锻造1次0/1"))
        self.assertEqual([c.args[-1]["id"] for c in self.seek.call_args_list], ["d","q"])
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备锻造","confirmed")])

    def test_ordered_disabled_enhance_and_pending_do_not_enter(self):
        self.ordered()
        self.task.policy = replace(current_rules(), allow_equipment_enhance=False)
        improve(self.task, self.history, parse_goal("进行装备强化1次0/1"))
        self.history.record("装备强化")
        improve(self.task, self.history, parse_goal("装备锻造1次0/1"))
        self.task.frame.assert_not_called()
        self.task.click.assert_not_called()

    def test_wearer_must_match_before_wear(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        turn = self.ordered()
        self.task.frame.side_effect = [np.zeros_like(self.image), self.image, self.image.copy()]
        self.task.reader.labels.side_effect = [self.data[p] for p in ("hero","worn","worn")]
        with self.assertRaises(ReportRetry):
            improve(self.task, self.history, parse_goal("装备锻造1次0/1"))
        self.assertEqual([c.args[0] for c in self.task.click.call_args_list], [(427,820)])
        self.assertTrue(turn.blocked)

    def test_wear_only_after_specific_hero_and_red_slot_only(self):
        self.slots.return_value = []
        self.assertEqual(self.replay(), [(427,820),(350,706)])
        self.task.click.reset_mock()
        with patch("game_packs.sgbh.tasks.hero.equipment.training.is_hero", return_value=False):
            self.task.select_card.return_value = None
            self.assertEqual(self.replay(), [])
        self.image[680:736] = 128
        self.assertEqual(self.replay(), [(427,820)])

    def test_ineligible_equipment_closes_even_when_forge_text_is_missing(self):
        self.data["epic"] = [("装备详情",238,177), ("六台护臂",150,221), ("史诗",134,241),
                             ("脱下",410,224), ("更换",410,265), ("强化",350,776)]
        self.assertEqual(self.replay("epic")[-2:],[(82,535),(436,150)])

    def test_matching_gear_upgrade_and_marked_forge_then_leave_both_popups(self):
        self.badge.return_value = True
        self.assertEqual(self.replay("detail","强化","filled","filled","up","detail",
                                     "锻造","stone","stone","forged","detail"),
                         [(427,820),(350,706),(82,535),(330,610),(122,653),(345,653),(436,150),
                          (125,610),(122,653),(345,653),(436,150),(436,150)])
        self.assertEqual(self.history.db.execute("SELECT kind,state FROM actions").fetchall(),
                         [("装备强化","confirmed"),("装备锻造","confirmed")])

    def test_no_forge_with_inactive_unmarked_button(self):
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
        self.task.policy = replace(self.task.policy,allow_equipment_forge=False)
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
                    self.task.reader.read.return_value = "149/150"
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

    def test_furnace_gate_and_legendary_only_forge_exact_cost(self):
        self.furnace.return_value = 14
        self.assertEqual(self.replay(),[])
        self.task.frame.assert_not_called()
        self.furnace.return_value = 15
        self.named_gear()
        self.goal = parse_goal("装备锻造1次0/1")
        self.image[752:797,40:208] = (220,165,45)
        self.badge.return_value = False
        self.task.reader.read.return_value = "150/150"
        actions = self.replay("named","direct","direct","done","named")
        self.assertIn((238,670),actions)
        self.assertNotIn((349,777),actions)
        self.task.click.reset_mock()
        self.data["named"][2] = ("史诗",133,241)
        self.assertNotIn((126,777),self.replay("named"))

    def test_reject_epic_and_close_without_confirm_or_retry(self):
        self.data["warning"] = [("提示",237,290),("强化材料中包含史诗装备,是否强化?",237,393),
                               ("取消",126,543),("确定",347,543)]
        self.image[515:570,40:210] = (40,70,240)
        actions = self.replay("detail","强化","filled","filled","warning","强化","detail")
        self.assertEqual(actions[-3:],[(126,543),(436,150),(436,150)])
        self.assertNotIn((347,543),actions)
        self.assertEqual(self.history.db.execute("SELECT state FROM actions").fetchall(),[("cancelled",)])

    def test_empty_submission_is_not_success(self):
        self.data["none"] = self.data["强化"]+[("请先选择强化的材料",238,214)]
        actions = self.replay("detail","强化","filled","filled","none","detail")
        self.assertEqual(actions.count((345,653)),1)
        self.assertFalse(self.history.has_pending("装备强化"))
        self.assertEqual(self.history.db.execute("SELECT state FROM actions").fetchone(),("cancelled",))

    def test_digit_and_item_merged_with_art_on_native_canvas(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _level, _item
        self.named_gear()
        self.task.reader.labels.return_value = [("@428麒须锦鍪",122,220)]+[
            row for row in self.data["named"] if row[0]!="麒须锦盔"]
        for names,expected in [(["麒须锦鍪","麒须锦鍪"],"麒须锦鍪"),(["麒须锦鍪","其他盔"],None)]:
            self.task.reader.read.side_effect = names+["+28","+28"]
            result = _labels(self.task.reader,self.image)
            self.assertEqual(_item(result,self.goal),expected)
            self.assertEqual(_level(result,"强化"),28)

    def test_missing_enhance_text_requires_two_local_reads_and_button(self):
        from game_packs.sgbh.tasks.hero.equipment import _labels, _point
        self.named_gear()
        self.task.reader.labels.return_value = self.data["preview"][:-1]+[("强倦",312,671)]
        for reads,expected in [(["强化","强倦"],None),(["强化","强化"],(310,671))]:
            self.task.reader.read.side_effect = reads
            self.assertEqual(_point(_labels(self.task.reader,self.image),"强化",400,795),expected)
        self.image[640:700,240:380] = 0
        self.assertIsNone(_point(_labels(self.task.reader,self.image),"强化",400,795))

    def mark_fodder(self,x,hue):
        self.image[436:455,x-9:x+10] = (64,73,216)
        self.image[443:446,x-5:x+6] = 255
        self.image[460:485,x-56:x-49] = cv2.cvtColor(
            np.array([[[hue,180,220]]],np.uint8),cv2.COLOR_HSV2BGR)[0,0]

    def test_selected_epic_is_rejected_before_submission(self):
        from game_packs.sgbh.vision.gear_icons import selected_materials
        for x,h in ((95,107),(180,107),(264,133)):
            self.mark_fodder(x,h)
        self.assertEqual(selected_materials(self.image),("稀有","稀有","史诗"))
        actions = self.replay("detail","强化","filled","detail")
        self.assertNotIn((345,653),actions)
        self.assertEqual(actions[-2:],[(436,150)]*2)
        self.assertEqual(self.history.count("装备强化"),0)

    def test_icon_preview_requires_level_change_and_selected_materials(self):
        from game_packs.sgbh.tasks.hero.equipment import _filled_preview
        before = (21,self.image[433:632,39:439].copy())
        self.image[250:270,380:397] = (85,205,142)
        self.task.reader.read.return_value = "2122"
        rows = [("22级",51,230)]
        self.assertFalse(_filled_preview(self.task.reader,self.image,rows,before))
        self.image[440:480,60:100] = 255
        self.assertFalse(_filled_preview(self.task.reader,self.image,rows,before))
        self.mark_fodder(95,107)
        self.task.reader.read.return_value = "21》22"
        self.assertTrue(_filled_preview(self.task.reader,self.image,rows,before))
        self.assertFalse(_filled_preview(self.task.reader,self.image,rows+lines("消耗元宝"),before))
