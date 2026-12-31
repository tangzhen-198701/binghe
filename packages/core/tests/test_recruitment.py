import unittest
from unittest.mock import Mock, call, patch

import numpy as np

from game_packs.sgbh.tasks.report.quest import game_sample
from game_packs.sgbh.tasks.daily.recruitment import recruit


class RecruitmentTests(unittest.TestCase):
    def setUp(self):
        self.home = np.zeros((846, 476, 3), np.uint8)
        self.image = self.home.copy()
        arrow = game_sample("back")
        h, w = arrow.shape[:2]
        self.image[781:781+h, 31:31+w] = arrow
        self.back = call((31+w//2, 781+h//2))
        for left in (36, 266):
            for y in (560, 623):
                self.image[y:y+55, left:left+174] = (36, 196, 255)
        self.task, self.daily = Mock(), Mock()
        self.daily.has_pending.return_value = False
        self.enterContext(patch("game_packs.sgbh.tasks.daily.recruitment.exit_city", side_effect=lambda im: im is self.home))
        self.task.reader.labels.side_effect = lambda im: (
            [("招贤馆", 260, 541)] if im is self.home else
            [("普通招募", 123, 320), ("高级招募", 353, 320), ("下次免费", 123, 544)])
        self.text = ["招募一次1", "招募一次1"]
        self.task.reader.read.side_effect = self.read

    def read(self, image, box, scale):
        self.assertEqual(box[1], 562)
        return self.text[int(box[0] > 200)]

    def execute(self, frames):
        self.task.frame.side_effect = [self.home, self.home] + [self.image]*frames + [self.home]
        recruit(self.task, self.daily)
        return self.task.click.call_args_list

    def test_reward_never_clicks_paid_redraw(self):
        from game_packs.sgbh.tasks.daily.recruitment import reward_exit
        from test_beacon import canvas
        im = canvas(("rewards", 238, 180))
        self.assertIsNone(reward_exit(self.task.reader, im))
        im[745:800,135:340] = (36,196,255)
        self.assertEqual(reward_exit(self.task.reader, im), (238,530))

    def test_no_free_or_countdown_is_back_only(self):
        for label in ("招募一次1", "下次免费", "免费倒计时", "免费10", ""):
            self.text[0] = label
            self.task.click.reset_mock()
            self.assertEqual(self.execute(2), [call((260, 541), 3), self.back])
        self.daily.record.assert_not_called()

    def green(self, index):
        left = 36 + 230*index
        self.image[560:615, left:left+174] = (16, 150, 42)

    def test_gold_is_never_free_even_when_ocr_says_free(self):
        self.text[0] = "招募一次免费"
        self.assertEqual(self.execute(2), [call((260, 541), 3), self.back])

    def test_gold_paid_single_after_free_uses_same_pool_cooldown_and_two_scales(self):
        from game_packs.sgbh.tasks.daily.recruitment import RecruitmentPage
        for caption, timer, expected in [
            ("招募一次","下次免费4分53秒","cost"),
            ("招募十次","下次免费4分53秒",None),
            ("招募一次","今日免费次数:1",None),
            ("招募一次","下次免费",None),
            ("招募一次","下次免费4分65秒",None),
        ]:
            with self.subTest(caption=caption,timer=timer):
                def read(im,box,scale):
                    if box[0] > 200:
                        return "下次免费4分53秒"
                    if box[1] < 560:
                        return timer
                    return "招房一、" if scale == 4 else caption
                self.task.reader.read.side_effect = read
                self.assertEqual(RecruitmentPage(self.task.reader,self.image).single_draw(0),expected)
        self.green(0)
        self.task.reader.read.side_effect = lambda im,box,s: (
            "下次免费4分53秒" if box[1]<560 else "招募一次")
        self.assertIsNone(RecruitmentPage(self.task.reader,self.image).single_draw(0))
        self.task.click.assert_not_called()

    def test_paid_fallback_never_overrides_free_or_conflicting_readings(self):
        from game_packs.sgbh.tasks.daily.recruitment import RecruitmentPage
        for scale,ambiguous in ((4,"招募一次免费"),(2,"招募十次"),(3,"免费")):
            self.task.reader.read.side_effect = lambda im,box,s: (
                "下次免费4分53秒" if box[1]<560 else ambiguous if s == scale
                else "招房一、" if s == 4 else "招募一次")
            self.assertIsNone(RecruitmentPage(self.task.reader,self.image).single_draw(0))

    def test_clipped_plaques_and_split_free_label(self):
        from game_packs.sgbh.tasks.daily.recruitment import RecruitmentPage
        self.green(0)
        self.task.reader.labels.side_effect = None
        self.task.reader.labels.return_value = [("普通招",110,322), ("高级招募/",354,324)]
        self.task.reader.read.side_effect = lambda im, box, scale: (
            "免費" if box[2] == 88 else "招募一次")
        page = RecruitmentPage(self.task.reader, self.image)
        self.assertEqual(page.single_draw(0), (123,587))
        self.assertEqual(page.single_draw(1), "cost")
        self.image[623:678] = 0
        self.assertIsNone(RecruitmentPage(self.task.reader, self.image).layout)

    def test_free_each_pool_once(self):
        for indexes in ([0], [1], [0, 1]):
            self.task.click.reset_mock()
            for i in indexes:
                self.green(i)
            self.text = ["免费" if i in indexes else "招募一次1" for i in range(2)]

            def click(point, delay=2):
                if point[1] == 587:
                    self.text[int(point[0] > 200)] = "招募一次1"
                    self.image[560:615,point[0]-87:point[0]+87] = (36,196,255)

            self.task.click.side_effect = click
            self.assertEqual(self.execute(2+2*len(indexes)), [call((260, 541), 3)] +
                             [call((123+230*i, 587), 3) for i in indexes] + [self.back])
        self.assertEqual(self.daily.confirm.call_count, 4)

    def test_free_reward_and_paid_other_pool_report_success(self):
        from test_beacon import canvas
        from game_packs.sgbh.execution.round_audit import verdict
        self.green(0)
        paid = self.image.copy()
        paid[560:615,36:210] = (36,196,255)
        reward = canvas(("rewards",238,180))
        reward[745:800,135:340] = (36,196,255)
        self.task.reader.read.side_effect = lambda im, box, scale: (
            "招募一次免费" if im is self.image and box[0] < 200 else "招募一次1")
        self.task.frame.side_effect = [self.image, self.image, reward, reward.copy(),
                                       paid, paid.copy(), self.home]
        recruit(self.task, self.daily)
        self.assertEqual(self.task.click.call_args_list, [call((123,587),3),call((238,530)),self.back])
        self.daily.confirm.assert_called_once()
        self.assertEqual(verdict([c.args[0] for c in self.task.log.call_args_list])[0], "有成功记录")

    def hero_result(self):
        self.green(0)
        self.task.stop.wait.return_value = False
        hero = np.zeros_like(self.home)
        hero[780:816,360:452] = (0,190,0)
        words = {774:"恭喜获得精英武将一马谡",632:"武将技能",776:"分享",812:"点击任意位置继续"}
        def read(im, box, scale):
            if box[1] == 562:
                return "招募一次免费" if im is self.image and box[0] < 200 else "招募一次1"
            return words.get(box[1], "")
        self.task.reader.read.side_effect = read
        return hero

    def test_ordinary_new_hero_then_reward_avoids_share_and_paid_redraw(self):
        from test_beacon import canvas
        hero = self.hero_result()
        reward = canvas(("rewards",238,180))
        reward[745:800,135:340] = (36,196,255)
        paid = self.image.copy()
        paid[560:615,36:210] = (36,196,255)
        # The showcase can stay visible for a frame after continuing.
        self.task.frame.side_effect = [self.image, self.image, hero, hero.copy(), hero.copy(), reward,
                                       reward.copy(), paid, paid.copy(), self.home]
        recruit(self.task, self.daily)
        self.assertEqual(self.task.click.call_args_list,
                         [call((123,587),3), call((238,830)), call((238,530)), self.back])
        self.daily.confirm.assert_called_once_with(self.daily.record.return_value)

    def test_new_hero_alone_does_not_confirm_or_repeat_draw(self):
        hero = self.hero_result()
        self.task.frame.side_effect = [self.image, self.image, hero, hero.copy(),
                                       self.image, self.image, self.home]
        recruit(self.task, self.daily)
        self.assertEqual(self.task.click.call_args_list, [call((123,587),3), call((238,830)), self.back])
        self.daily.confirm.assert_not_called()

    def test_new_hero_must_be_verified_and_never_dismissed_twice(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        hero = self.hero_result()
        for second, extra in [(self.home, []), (hero.copy(), [call((238,830))])]:
            self.task.click.reset_mock()
            self.task.frame.side_effect = [self.image, self.image, hero, second] + [hero]*10
            with self.assertRaises(ReportRetry):
                recruit(self.task, self.daily)
            self.assertEqual(self.task.click.call_args_list, [call((123,587),3)] + extra)
            self.daily.confirm.assert_not_called()

    def test_stale_or_pending(self):
        self.green(0)
        self.task.reader.read.side_effect = ["免费", "招募一次1", "", "免费"]
        self.daily.has_pending.side_effect = [False, True]
        self.assertEqual(self.execute(3), [call((260, 541), 3), self.back])
        self.daily.record.assert_not_called()

    def test_unclear_result_stops(self):
        self.green(0)
        self.text = ["免费", "免费"]
        self.assertEqual(self.execute(4), [call((260, 541), 3), call((123, 587), 3), self.back])
        self.daily.confirm.assert_not_called()

    def test_free_counter_decreases_even_if_next_draw_still_free(self):
        self.green(0)
        self.text = ["免费","招募一次1"]
        count = 5
        def labels(im):
            if im is self.home:
                return [("招贤馆",260,541)]
            return [("普通招募",123,320),("高级招募",353,320),
                    (f"今日免费次数:{count}",123,543)]
        def click(point,delay=2):
            nonlocal count
            if point == (123,587):
                count -= 1
        self.task.reader.labels.side_effect = labels
        self.task.click.side_effect = click
        self.assertEqual(self.execute(5),[call((260,541),3),call((123,587),3),self.back])
        self.assertEqual(count,4)
        self.daily.confirm.assert_called_once()
