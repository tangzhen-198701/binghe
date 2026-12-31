from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.navigation.home_actions import home_session, loot_panel, on_entry
from game_packs.sgbh.execution.polling import march_rewards
from game_packs.sgbh.tasks.report.quest import game_sample, reference


def stamp(im, name, x, y):
    icon = game_sample(name)
    h, w = icon.shape[:2]
    im[y-h//2:y-h//2+h, x-w//2:x-w//2+w] = icon


def panel():
    im = np.zeros((846,476,3),np.uint8)
    stamp(im,"home_loot_title",237,126)
    stamp(im,"allytask_cross",439,126)
    im[660:714,152:323] = (13,179,42)
    stamp(im,"home_loot_all",237,685)
    return im


def prize():
    im = np.zeros((846,476,3),np.uint8)
    stamp(im,"rewards",237,173)
    stamp(im,"continue",237,799)
    return im


class MarchLoot(unittest.TestCase):
    def setUp(self):
        self.enterContext(home_session())
        self.enterContext(rule_session(replace(current_rules(), home_gift=False, home_help=False)))
        self.d = Mock()
        self.d.stop.wait.return_value = self.d.stop.is_set.return_value = False
        self.d.last = reference("raidqueue")
        self.clear = self.d.last.copy()
        self.clear[190:207,195:211] = 0
        self.d.frame.side_effect = lambda *a:self.d.last
        self.clicks = []

    def replay(self, *sequence):
        frames = iter(sequence)
        def tap(x,y,delay):
            self.clicks.append((x,y))
            self.d.last = next(frames)
            return self.d.last
        self.d.tap.side_effect = tap
        march_rewards(self.d)

    def test_world_map_claim_and_close_list_after_continue(self):
        self.replay(panel(),prize(),panel(),self.clear)
        self.assertEqual(self.clicks, [(189,212),(237,687),(237,799),(439,126)])
        self.assertIs(self.d.last, self.clear)

    def test_from_town_returns_to_town_after_collecting(self):
        outside = self.d.last
        self.d.last = reference("raid35")
        with patch("game_packs.sgbh.execution.polling.enter_world",return_value=outside) as exit_city, \
                patch("game_packs.sgbh.execution.polling.return_to_town",return_value=self.d.last) as back:
            self.replay(panel(),prize(),self.clear)
            exit_city.assert_called_once()
            back.assert_called_once()
        self.assertEqual(self.clicks, [(189,212),(237,687),(237,799)])

    def test_single_claim_excludes_already_claimed_and_prefers_all(self):
        im = panel()
        im[308:350,350:450] = (0,160,50)
        with patch("game_packs.sgbh.tasks.daily.daily.Reader") as reader:
            reader.return_value.read.return_value = "领取"
            self.assertEqual(loot_panel(im), ("一键领取",(237,687)))
            im[650:730] = 0
            self.assertEqual(loot_panel(im), ("领取",(400,329)))
            reader.return_value.read.return_value = "已领取"
            self.assertEqual(loot_panel(im), ("关闭",(439,126)))
            reader.return_value.read.return_value = "领取"
            self.replay(im,prize(),self.clear)
        self.assertEqual(self.clicks, [(189,212),(400,329),(237,799)])

    def test_unrelated_or_dimmed_panel_is_not_a_claim(self):
        im = panel()
        self.assertIsNone(loot_panel(im//2))
        im[105:150] = 0
        self.assertIsNone(loot_panel(im))
        self.assertIsNone(loot_panel(prize()))

    def test_slow_result_never_repeats_claim(self):
        frames = iter([self.d.last,panel(),panel(),panel(),prize(),prize()])
        self.d.frame.side_effect = lambda:next(frames)
        self.d.tap.side_effect = [panel(),panel(),self.clear]
        self.assertIs(on_entry(self.d.last,self.d.frame,self.d.tap,self.d.stop,self.d.log), self.clear)
        self.assertEqual([c.args[:2] for c in self.d.tap.call_args_list],
                         [(189,212),(237,687),(237,799)])
