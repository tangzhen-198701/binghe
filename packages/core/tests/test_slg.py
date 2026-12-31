"""Quantities are discrete observations. Missing, conflicting, and zero differ."""
from dataclasses import replace
import unittest

from game_families.slg import confirmed_quantity, quantity
from gui_agent.contracts import FrameRef, Pause, State
from gui_agent.planner import confirm, read_queue


class SlgTests(unittest.TestCase):
    def test_bounds_and_evidence(self):
        for invalid in (None, True, False, -1, "1", 0.0):
            self.assertIsNone(quantity(invalid))
            self.assertIsNone(confirmed_quantity(1, invalid))
        self.assertIsNone(quantity(3, ceiling=2))
        self.assertEqual(quantity(3, ceiling=3), 3)
        self.assertIsNone(confirmed_quantity(4, 5))
        self.assertEqual(confirmed_quantity(0, 0), 0)

    def test_queue_remains_bounded_and_does_not_accept_boolean_as_one(self):
        frame = State(FrameRef("s", 1), "drawer", point=(1, 2), count=(1, 3))
        with self.assertRaises(Pause):
            confirm(replace(frame, count=(True, 3)), frame)
        for count in ((3, 2), (0, 0), (0, False), (0, None), (-1, 1)):
            with self.assertRaises(Pause):
                read_queue(replace(frame, count=count))
        self.assertEqual(read_queue(replace(frame, count=(0, 3))), (0, 3))
