from dataclasses import replace
import re
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.world import bandit_formation as fight
from game_packs.sgbh.policies.gameplay import load_rules, rule_session
from game_packs.sgbh.tasks.report.quest import ReportRetry


class Formation(TestCase):
    def setUp(self):
        self.phone = Mock()
        self.stop = Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.reader = Mock()
        self.reader.read.side_effect = self.read
        self.power = 11122879
        self.count = 83860
        self.odds = "胜券在握"
        self.page = 0
        self.rows = [(390,398),(390,496),(390,593)]
        self.enterContext(patch.object(fight, "knobs", side_effect=lambda _:self.rows))

    def read(self, im, box, scale=3):
        return {(108,73,260,46): "目标:流寇",
                (5,708,240,37): f"军队容量:{self.count}/83860",
                (4,741,217,34): "战力m122879" if scale == 3 else f"战力·{self.power}",
                (295,734,170,50): self.odds}[box]

    def frame(self):
        im = np.full((846,476,3), 43, np.uint8)
        im[335:611,10:94] = 10 + self.page*8
        return im

    def run_plan(self, target=2150000):
        return fight.reinforce(self.reader, self.phone, self.frame, self.stop, Mock(), target,
                               self.frame(), lambda _: self.odds == "胜券在握")

    def test_live_middle_dot_and_no_drag_on_victory(self):
        self.assertTrue(fight.verified_formation(self.reader, self.frame()))
        self.assertFalse(re.fullmatch(fight.POWER, "战力m122879"))
        self.run_plan()
        self.run_plan(target=self.power+1)
        self.phone.request.assert_not_called()

    def test_no_label_requires_strictly_greater_and_nonempty_force(self):
        self.odds = ""
        self.run_plan(self.power-1)
        self.phone.request.assert_not_called()
        for target in (self.power, self.power+1):
            with self.assertRaises(ReportRetry):
                self.run_plan(target)
        with rule_session(replace(load_rules(), bandit_power_without_odds=False)), self.assertRaises(ReportRetry):
            self.run_plan()
        self.count = 0
        with self.assertRaises(ReportRetry):
            self.run_plan()

    def test_warning_or_unreadable_pixels_never_use_power_fallback(self):
        self.odds = "胜负难料"
        with self.assertRaises(ReportRetry):
            self.run_plan()
        self.odds = ""
        im = self.frame()
        im[753:761,330:360] = (0,200,0)
        self.assertFalse(fight.odds_absent(self.reader, im))

    def test_more_than_twelve_pages_then_reverse_from_middle(self):
        self.odds = "胜负难料"
        self.count = 100
        self.page = 2
        directions = []
        def change(command, **kw):
            if command == "scrollFormation":
                directions.append(kw["direction"])
                self.page = min(17, self.page+1) if kw["direction"] == "up" else self.page-1
                if self.page == 0:
                    self.rows = [(162,398)]
            else:
                self.assertEqual(command, "quantityDrag")
                self.assertEqual(kw["direction"], 390)
                self.count += 1
                self.power += 100
                self.odds = "胜券在握"
        self.phone.request.side_effect = change
        self.run_plan()
        self.assertGreater(directions.count("up"), 12)
        self.assertIn("down", directions)
        self.assertEqual(self.count, 101)

    def test_partial_drags_can_continue_while_advancing(self):
        self.count = 20
        self.odds = "胜负难料"
        self.rows = [(162,398)]
        def move(command, **kw):
            self.assertEqual(command, "quantityDrag")
            self.count += 1
            self.power += 100
            self.rows = [(kw["x"]+2,398)]
            if self.count == 66:
                self.odds = "胜券在握"
        self.phone.request.side_effect = move
        self.run_plan()
        self.assertEqual(self.phone.request.call_count, 46)

    def test_interrupted_does_not_act(self):
        self.stop.is_set.return_value = True
        with self.assertRaises(InterruptedError):
            self.run_plan()
        self.phone.request.assert_not_called()
