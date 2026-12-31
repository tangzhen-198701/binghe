import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.hero import hero_training as training
from game_packs.sgbh.tasks.report.main_task import MainTask


class HeroTrainingTests(unittest.TestCase):
    def test_power_retry_must_agree_with_any_valid_initial_number(self):
        task = Mock(priority=(),reader=self.reader)
        self.reader.read.side_effect = ["3M477","311477","311477","311477"]
        training.describe_detail(task,self.image,59)
        self.assertIn("战力311477",task.log.call_args.args[0])
        task.log.reset_mock()
        self.reader.read.side_effect = ["","113477","311477","311477"]
        training.describe_detail(task,self.image,59)
        task.log.assert_not_called()

    def setUp(self):
        self.reader, self.tap = Mock(), Mock()
        self.task = MainTask(self.reader, Mock(), self.tap, Event(), Mock(), 500, Mock())
        self.task.priority = ("貂蝉", "赵云")
        self.image = np.zeros((846, 476, 3), np.uint8)

    def test_only_a_specific_unfinished_level_goal(self):
        self.assertEqual(training.level_goal("将5名武将提升至60级2/5"), (5, 60))
        self.assertEqual(training.level_goal("将1名武将提升至60级"), (1, 60))
        for text in ("将1名武将提升至60级1/1", "将1名武将提升至60级0/2",
                     "拥有2件20级武将装备", "培养1个武将至4星", "将0名武将提升至60级"):
            self.assertIsNone(training.level_goal(text))

    def test_only_first_side_row_with_matching_text_button_and_permission(self):
        goal = "将1名武将提升至60级"
        self.task.leave, self.task.hero = Mock(), Mock()
        for button, second_read, enabled in [(478, goal, True), (369, "", True),
                                              (369, goal, False), (369, goal, True)]:
            self.task.attempted = False
            self.task.priority = ()
            self.task.policy = replace(self.task.policy, main_objectives=("武将",) if enabled else ())
            self.reader.labels.return_value = [("主线任务", 238, 135), ("支线任务", 238, 276),
                                               (goal, 106, 318), ("前往", 400, button)]
            self.reader.read.side_effect = ["击败5次20级以上的流寇", second_read]
            with patch("game_packs.sgbh.tasks.report.main_task.building_icon", return_value=None):
                self.task.attempt(self.image)
        self.tap.assert_called_once_with(400, 369, 3)
        self.task.hero.assert_called_once_with(1, 60)
        self.assertFalse(self.task.attempt(self.image))

    def test_card_follows_portrait_and_missing_local_sample_is_safe(self):
        tile = np.random.default_rng(2).integers(0, 256, (80, 72, 3), np.uint8)
        self.image[286:366, 27:99] = tile
        with patch("game_packs.sgbh.tasks.hero.hero_training.reference", return_value=tile):
            self.assertEqual(training.portrait(self.image, "貂蝉"), (63, 326))
        with patch("game_packs.sgbh.tasks.hero.hero_training.reference", side_effect=FileNotFoundError):
            self.assertIsNone(training.portrait(self.image, "貂蝉"))

    def test_card_partially_hidden_by_hand_needs_matching_uncovered_pixels(self):
        rng = np.random.default_rng(5)
        tile = rng.integers(0, 256, (80, 72, 3), np.uint8)
        self.image[102:182, 27:99] = tile
        self.image[152:182, 27:99] = (180,200,247)
        with patch("game_packs.sgbh.tasks.hero.hero_training.reference", return_value=tile):
            self.assertEqual(training.portrait(self.image,"貂蝉"),(63,142))
            self.image[102:152,27:99] //= 2
            self.assertIsNone(training.portrait(self.image,"貂蝉"))

    def test_guide_ring_temporarily_obscures_both_menu_and_portrait(self):
        from game_packs.sgbh.tasks.report.quest import reference
        world = reference("raid34").copy()
        roster = self.image.copy()
        empty = self.image.copy()
        ring = world.copy()
        ring[760:846,85:175] = 255
        card = np.random.default_rng(5).integers(0, 256, (80, 72, 3), np.uint8)
        for x in (10,126,242,358):
            roster[65:236,x:x+107] = 175
            roster[102:182,x+17:x+89] = card
        tiles = {"hero_menu":world[798:841,108:138], "hero_card_貂蝉":card}
        self.reader.read.side_effect = lambda im,*_: "武将列表" if im is empty or im is roster else ""
        self.task.capture.side_effect = [ring, world, empty, roster, self.image]
        self.task.stop = Mock()
        self.task.stop.is_set.return_value = self.task.stop.wait.return_value = False
        with patch("game_packs.sgbh.tasks.hero.hero_training.reference", side_effect=lambda key:tiles.get(key)):
            self.task.hero(1,60)
        self.assertEqual([a.args[:2] for a in self.tap.call_args_list], [(123,819), (64,145)])

    def test_home_partial_helmet_under_tutorial_hand(self):
        from game_packs.sgbh.tasks.report.quest import reference
        tile = reference("hero_menu")
        partial = tile[:round(tile.shape[0]*.4),:round(tile.shape[1]*.8)]
        self.image[798:798+partial.shape[0],109:109+partial.shape[1]] = partial
        self.reader.read.return_value = ""
        self.assertEqual(training.home_menu(self.reader,self.image),(123,819))

    def test_first_slot_without_names_for_multi_goal(self):
        roster = self.image.copy()
        rng = np.random.default_rng(4)
        for x in (10,126,242,358):
            roster[65:236,x:x+107] = rng.integers(60,250,(171,107,3),np.uint8)
        roster[150:211,115:130] = 220
        self.assertEqual(training.first_card(roster),(64,145))
        self.assertIsNone(training.first_card(roster//2))
        self.assertIsNone(training.first_card(self.image))
        self.task.priority = ()
        panel = roster.copy()
        self.reader.read.side_effect = ["武将列表","等级63","等级63","等级64"]
        self.task.capture.side_effect = [roster,panel,panel,panel]
        with patch("game_packs.sgbh.tasks.hero.hero_training.portrait",side_effect=AssertionError), \
             patch("game_packs.sgbh.tasks.hero.hero_training.is_hero",side_effect=AssertionError), \
             patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade",return_value=False), \
             patch("game_packs.sgbh.tasks.hero.hero_training.upgrade_offer",return_value=((238,705),400000,350000)):
            self.task.hero(3,65)
        self.assertEqual([a.args[:2] for a in self.tap.call_args_list],[(64,145),(238,705)])
        self.assertFalse(training.same_detail(panel,self.image))

    def test_menu_behind_a_modal_is_not_a_click_target(self):
        from game_packs.sgbh.tasks.report.quest import reference
        world = reference("raid34")
        dim = world//2
        self.task.capture.return_value = dim
        self.task.is_map = lambda im: False
        self.task.stop = Mock()
        self.task.stop.is_set.return_value = self.task.stop.wait.return_value = False
        self.reader.read.return_value = ""
        with patch("game_packs.sgbh.tasks.hero.hero_training.reference", return_value=world[798:841,108:138]):
            self.task.hero(1,60)
        self.tap.assert_not_called()

    def test_skip_only_already_at_target_never_skip_an_unidentified_hero(self):
        self.task.policy = replace(self.task.policy, hero_level_first=False)
        self.task.capture.return_value = "panel"
        self.task.upgrade_once = Mock()
        for level, count, expected in [(None, 2, []), (59, 2, ["貂蝉"]), (60, 1, []), (60, 2, ["赵云"])]:
            self.task.upgrade_once.reset_mock()
            with patch("game_packs.sgbh.tasks.hero.hero_training.is_roster", return_value=True), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade", return_value=False), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.portrait", return_value=(63, 142)), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.detail_level", side_effect=[level, 57]), \
                    patch("game_packs.sgbh.tasks.report.main_task.icon", return_value=(64, 805)):
                self.task.hero(count, 60)
            self.assertEqual([c.args[1] for c in self.task.upgrade_once.call_args_list], expected)

    def test_moving_hand_must_be_unique_and_over_experience_button(self):
        with patch("game_packs.sgbh.tasks.hero.hero_training._find",return_value=None):
            for tips,expected in [([(241,706)],True), ([(68,803)],False),
                                  ([(241,706),(235,700)],False),([],False)]:
                with patch("game_packs.sgbh.vision.task_guides.fingertips",return_value=tips):
                    self.assertEqual(training.guided_upgrade(self.image),expected)

    def test_insufficient_xp_is_a_condition_not_a_recognition_failure(self):
        from game_packs.sgbh.execution.round_audit import verdict
        with patch("game_packs.sgbh.tasks.hero.hero_training.upgrade_offer",return_value=None), \
             patch("game_packs.sgbh.tasks.hero.hero_training.upgrade_block_reason",return_value="经验不足，升级按钮置灰且余额为红色"), \
             patch("infrastructure.frame_diagnostics.failure") as failure:
            self.assertFalse(self.task.upgrade_once(self.image,training.FIRST,65))
            self.assertEqual(verdict([self.task.log.call_args.args[0]])[0],"条件不满足")
            failure.assert_not_called()
            self.tap.assert_not_called()

    def test_insufficient_first_hero_checks_next_and_stops_after_one(self):
        self.task.capture.return_value = self.image
        self.task.select_card = Mock(side_effect=[(training.FIRST,(64,146)),(training.FIRST,(180,146))])
        self.task.upgrade_once = Mock(side_effect=[False,None])
        with patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade",return_value=False), \
             patch("game_packs.sgbh.tasks.hero.hero_training.detail_level",side_effect=[65,60]), \
             patch("game_packs.sgbh.tasks.report.main_task.icon",return_value=(65,804)):
            self.task.hero(1,70)
        self.assertEqual([c.args[-1] for c in self.task.upgrade_once.call_args_list],[65,60])
        self.assertEqual([c.args[:2] for c in self.tap.call_args_list],[(64,146),(65,804),(180,146)])

    def test_guide_dismissal_must_leave_the_expected_detail_visible(self):
        self.task.policy = replace(self.task.policy, hero_level_first=False)
        for level in (None, 59):
            self.task.capture.side_effect = ["list", "covered", "after"]
            self.task.upgrade_once = Mock()
            with patch("game_packs.sgbh.tasks.hero.hero_training.is_roster", return_value=True), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.portrait", return_value=(63, 142)), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade", side_effect=[True, False]), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.detail_level", side_effect=[59, level]), \
                    patch("game_packs.sgbh.tasks.report.main_task.icon", return_value=(64, 805)):
                self.task.hero(1, 60)
            if level:
                self.task.upgrade_once.assert_called_once_with("after", "貂蝉", 59)
            else:
                self.task.upgrade_once.assert_not_called()

    @patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade", return_value=False)
    def test_ocr_alone_cannot_authorize_payment(self, guide):
        def read(amount):
            self.reader.labels.return_value = [("升级", 238, 705), (amount, 260, 730)]
            return training.upgrade_offer(self.reader, self.image)

        with patch("game_packs.sgbh.tasks.hero.hero_training._find", return_value=(188, 730)):
            self.assertIsNone(read("64万/35万"))
            self.image[690:746, 136:340] = (210, 160, 40)
            self.assertIsNone(read("6.4万/35万"))
            self.assertIsNone(read("35万/35万"))
            self.assertEqual(read("36万/35万"), ((238, 705), 360000, 350000))
            guide.return_value = True
            self.assertIsNone(read("35万/35万"))

            guide.return_value = False
            self.image[724:734, 210:220] = (0, 0, 255)
            self.assertIsNone(read("64万/35万"))
        with patch("game_packs.sgbh.tasks.hero.hero_training._find", return_value=None):
            self.image[724:734, 210:220] = (255, 255, 255)
            self.assertIsNone(read("64万/35万"))

    def test_hd_scroll_allows_one_affordable_upgrade(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        self.image[690:746,136:340] = (210,160,40)
        self.reader.labels.return_value = [("升级",238,705),("84·1万/55万",250,730)]
        self.assertIsNone(training.upgrade_offer(self.reader,self.image))
        tile = game_sample("hero_xp_hd")
        self.image[721:738,174:195] = tile
        self.assertEqual(training.upgrade_offer(self.reader,self.image),((238,705),841000,550000))
        self.image[721:738,174:195] = tile//2
        self.assertIsNone(training.upgrade_offer(self.reader,self.image))

    def test_small_xp_scroll_requires_correct_slot_and_colour(self):
        import cv2
        tile = np.random.default_rng(7).integers(0,256,(18,22,3),np.uint8)
        small = cv2.resize(tile,None,fx=.96,fy=.96)
        box = (140,705,170,47)
        with patch("game_packs.sgbh.tasks.hero.hero_training._sample",return_value=tile):
            self.image[721:738,172:193] = small
            self.assertEqual(training._find(self.image,"xp",box),(182,729))
            self.image[721:738,172:193] = small//2
            self.assertIsNone(training._find(self.image,"xp",box))
            self.image[721:738,240:261] = small
            self.assertIsNone(training._find(self.image,"xp",box))

    def test_local_upgrade_price_supports_partial_progress_towards_goal(self):
        self.image[690:746,136:340] = (210,160,40)
        self.reader.labels.return_value = []
        self.reader.read.side_effect = lambda im,box,s: "升级" if box[1] == 687 else "59.1万/55万"
        with patch("game_packs.sgbh.tasks.hero.hero_training.guided_upgrade",return_value=False), \
             patch("game_packs.sgbh.tasks.hero.hero_training._find",return_value=(184,734)):
            self.assertEqual(training.upgrade_offer(self.reader,self.image),((238,705),591000,550000))
            self.reader.read.side_effect = lambda im,box,s: "升级" if box[1] == 687 else "54.9万/55万"
            self.assertIsNone(training.upgrade_offer(self.reader,self.image))

    def test_recheck_identity_cost_and_exactly_one_level(self):
        offer = ((238, 705), 400000, 350000)
        for level, fresh in [(None, offer), (58, offer), (59, None), (59, (offer[0], 400000, 360000))]:
            with patch("game_packs.sgbh.tasks.hero.hero_training.detail_level", return_value=level), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.upgrade_offer", side_effect=[offer, fresh]):
                self.task.upgrade_once(self.image, "貂蝉", 59)
        self.tap.assert_not_called()
        for after in (None, 59, 60, 61):
            self.tap.reset_mock()
            with patch("game_packs.sgbh.tasks.hero.hero_training.detail_level", side_effect=[59]+[after]*5), \
                    patch("infrastructure.frame_diagnostics.failure"), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.upgrade_offer", return_value=offer):
                if after == 60:
                    self.task.upgrade_once(self.image, "貂蝉", 59)
                else:
                    with self.assertRaisesRegex(RuntimeError, "不重复"):
                        self.task.upgrade_once(self.image, "貂蝉", 59)
            self.tap.assert_called_once_with(238, 705, 2)
