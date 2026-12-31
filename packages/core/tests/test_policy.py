import unittest

from game_packs.sgbh.execution.engine import Rules, in_window
from game_packs.sgbh.execution.runner import validate


class Policy(unittest.TestCase):
    def test_window(self):
        self.assertTrue(in_window("22:00-06:00", 0))
        self.assertFalse(in_window("22:00-06:00", 360))
        self.assertTrue(in_window("08:00-09:00", 480))
        self.assertFalse(in_window("08:00-09:00", 479))
        with self.assertRaises(ValueError):
            in_window("25:00-26:00")

    def test_restart(self):
        r = Rules(":memory:")
        self.addCleanup(r.db.close)
        t = dict(enabled=True, name="A", keep=30, limit=5, start=100)
        self.assertTrue(r.reason(t, ninety := 90, 10))
        self.assertFalse(r.reason(t, 100, 10))
        self.assertFalse(r.reason(t, ninety, 10))
        self.assertTrue(r.reason(t, 39, 10))
        self.assertTrue(r.reason(t, 90, 10))

    def test_invalid(self):
        for kinds in [
            [],
            ["点击", "完成"],
            ["出征", "出征", "完成"],
            ["完成", "出征", "完成"],
        ]:
            with self.assertRaises(ValueError):
                validate(dict(name="A", paid=True, steps=[dict(type=k) for k in kinds]))
