import unittest

from game_packs.sgbh.execution.engine import Rules


class TestRules(unittest.TestCase):
    def test_midnight_rechecks_start_energy_and_daily_limit(self):
        day = [1]
        r = Rules(":memory:", lambda: day[0])
        self.addCleanup(r.db.close)
        t = dict(name="流寇", enabled=True, limit=1, keep=0, start=80, raid3=True)
        self.assertFalse(r.reason(t, 80, 10))
        self.assertFalse(r.reason(t, 30, 10))
        r.reserve(t["name"])
        self.assertEqual(r.reason(t), "已达每日上限")
        day[0] += 1
        self.assertEqual(r.reason(t, 30, 10), "未达到开始体力")
        self.assertFalse(r.reason(t, 80, 10))

    def test_rules(self):
        day = [1]
        r = Rules(":memory:", lambda: day[0])
        self.addCleanup(r.db.close)
        t = dict(name="山贼", enabled=True, limit=1, keep=50)
        self.assertTrue(r.reason(t, 55, 10))
        self.assertFalse(r.reason(dict(t, keep=30), 55, 10))
        self.assertFalse(r.reason(t, 60, 10))
        r.reserve("山贼")
        self.assertTrue(r.reason(t))
        day[0] += 1
        self.assertFalse(r.reason(t))
