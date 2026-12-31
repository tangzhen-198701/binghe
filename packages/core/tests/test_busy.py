import threading
import unittest

from game_packs.sgbh.execution.runner import Rules, cycle


class Busy(unittest.TestCase):
    def test_busy(self):
        actions = []

        class Device:
            def screen(self):
                return True

            def has(self, *args):
                return True

            def click(self, x, y):
                actions.append(x)

        s = dict(type="出征", id="a", button=[0, 0, 4, 4])
        t = dict(
            enabled=True,
            name="A",
            priority=1,
            limit=1,
            paid=True,
            steps=[s, dict(s, type="完成")],
            busy=dict(s, type="队伍忙碌"),
            **{"return": [dict(s, type="不足返回")]},
        )
        r = Rules(":memory:")
        self.addCleanup(r.db.close)
        self.assertFalse(
            cycle([t], Device(), Device(), r, threading.Event(), print, False, 0)
        )
        self.assertEqual(actions, [2, 2])
        self.assertEqual(r.count("A"), 0)
