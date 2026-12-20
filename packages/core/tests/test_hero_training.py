import unittest
from threading import Event
from unittest.mock import Mock, patch

import numpy as np

import hero_training as training
from main_task import MainTask


class HeroTrainingTests(unittest.TestCase):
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
            self.task.priority = ("貂蝉",) if enabled else ()
            self.reader.labels.return_value = [("主线任务", 238, 135), ("支线任务", 238, 276),
                                               (goal, 106, 318), ("前往", 400, button)]
            self.reader.read.side_effect = ["击败5次20级以上的流寇", second_read]
            with patch("main_task.building_icon", return_value=None):
                self.task.attempt(self.image)
        self.tap.assert_called_once_with(400, 369, 3)
        self.task.hero.assert_called_once_with(1, 60)
        self.assertFalse(self.task.attempt(self.image))

    def test_card_follows_portrait_and_missing_local_sample_is_safe(self):
        tile = np.random.default_rng(2).integers(0, 256, (80, 72, 3), np.uint8)
        self.image[286:366, 27:99] = tile
        with patch("hero_training.reference", return_value=tile):
            self.assertEqual(training.portrait(self.image, "貂蝉"), (63, 326))
        with patch("hero_training.reference", side_effect=FileNotFoundError):
            self.assertIsNone(training.portrait(self.image, "貂蝉"))

    def test_card_partially_hidden_by_hand_needs_matching_uncovered_pixels(self):
        rng = np.random.default_rng(5)
        tile = rng.integers(0, 256, (80, 72, 3), np.uint8)
        self.image[102:182, 27:99] = tile
        self.image[152:182, 27:99] = (180,200,247)
        with patch("hero_training.reference", return_value=tile):
            self.assertEqual(training.portrait(self.image,"貂蝉"),(63,142))
            self.image[102:152,27:99] //= 2
            self.assertIsNone(training.portrait(self.image,"貂蝉"))

    def test_guide_ring_temporarily_obscures_both_menu_and_portrait(self):
        from quest import reference
        world = reference("raid34").copy()
        roster = self.image.copy()
        empty = self.image.copy()
        ring = world.copy()
        ring[760:846,85:175] = 255
        card = np.random.default_rng(5).integers(0, 256, (80, 72, 3), np.uint8)
        roster[102:182, 27:99] = card
        tiles = {"hero_menu":world[798:841,108:138], "hero_card_貂蝉":card}
        self.reader.read.side_effect = lambda im,*_: "武将列表" if im is empty or im is roster else ""
        self.task.capture.side_effect = [ring, world, empty, roster, self.image]
        self.task.stop = Mock()
        self.task.stop.is_set.return_value = self.task.stop.wait.return_value = False
        with patch("hero_training.reference", side_effect=lambda key:tiles.get(key)):
            self.task.hero(1,60)
        self.assertEqual([a.args[:2] for a in self.tap.call_args_list], [(123,819), (63,142)])

    def test_menu_behind_a_modal_is_not_a_click_target(self):
        from quest import reference
        world = reference("raid34")
        dim = world//2
        self.task.capture.return_value = dim
        self.task.is_map = lambda im: False
        self.task.stop = Mock()
        self.task.stop.is_set.return_value = self.task.stop.wait.return_value = False
        self.reader.read.return_value = ""
        with patch("hero_training.reference", return_value=world[798:841,108:138]):
            self.task.hero(1,60)
        self.tap.assert_not_called()

    def test_skip_only_already_at_target_never_skip_an_unidentified_hero(self):
        self.task.capture.return_value = "panel"
        self.task.upgrade_once = Mock()
        for level, count, expected in [(None, 2, []), (59, 2, ["貂蝉"]), (60, 1, []), (60, 2, ["赵云"])]:
            self.task.upgrade_once.reset_mock()
            with patch("hero_training.is_roster", return_value=True), \
                    patch("hero_training.guided_upgrade", return_value=False), \
                    patch("hero_training.portrait", return_value=(63, 142)), \
                    patch("hero_training.detail_level", side_effect=[level, 57]), \
                    patch("main_task.icon", return_value=(64, 805)):
                self.task.hero(count, 60)
            self.assertEqual([c.args[1] for c in self.task.upgrade_once.call_args_list], expected)

    def test_guide_dismissal_must_leave_the_expected_detail_visible(self):
        for level in (None, 59):
            self.task.capture.side_effect = ["list", "covered", "after"]
            self.task.upgrade_once = Mock()
            with patch("hero_training.is_roster", return_value=True), \
                    patch("hero_training.portrait", return_value=(63, 142)), \
                    patch("hero_training.guided_upgrade", side_effect=[True, False]), \
                    patch("hero_training.detail_level", side_effect=[59, level]), \
                    patch("main_task.icon", return_value=(64, 805)):
                self.task.hero(1, 60)
            if level:
                self.task.upgrade_once.assert_called_once_with("after", "貂蝉", 59)
            else:
                self.task.upgrade_once.assert_not_called()

    @patch("hero_training.guided_upgrade", return_value=False)
    def test_ocr_alone_cannot_authorize_payment(self, guide):
        def read(amount):
            self.reader.labels.return_value = [("升级", 238, 705), (amount, 260, 730)]
            return training.upgrade_offer(self.reader, self.image)

        with patch("hero_training._find", return_value=(188, 730)):
            self.assertIsNone(read("64万/35万"))
            self.image[690:746, 136:340] = (210, 160, 40)
            self.assertIsNone(read("6.4万/35万"))
            self.assertEqual(read("35万/35万"), ((238, 705), 350000, 350000))
            guide.return_value = True
            self.assertIsNone(read("35万/35万"))
            guide.return_value = False
            self.image[724:734, 210:220] = (0, 0, 255)
            self.assertIsNone(read("64万/35万"))
        with patch("hero_training._find", return_value=None):
            self.image[724:734, 210:220] = (255, 255, 255)
            self.assertIsNone(read("64万/35万"))

    def test_recheck_identity_cost_and_exactly_one_level(self):
        offer = ((238, 705), 400000, 350000)
        for level, fresh in [(None, offer), (58, offer), (59, None), (59, (offer[0], 400000, 360000))]:
            with patch("hero_training.detail_level", return_value=level), \
                    patch("hero_training.upgrade_offer", side_effect=[offer, fresh]):
                self.task.upgrade_once(self.image, "貂蝉", 59)
        self.tap.assert_not_called()
        for after in (None, 59, 60, 61):
            self.tap.reset_mock()
            with patch("hero_training.detail_level", side_effect=[59, after]), \
                    patch("hero_training.upgrade_offer", return_value=offer):
                if after == 60:
                    self.task.upgrade_once(self.image, "貂蝉", 59)
                else:
                    with self.assertRaisesRegex(RuntimeError, "不重复"):
                        self.task.upgrade_once(self.image, "貂蝉", 59)
            self.tap.assert_called_once_with(238, 705, 2)
