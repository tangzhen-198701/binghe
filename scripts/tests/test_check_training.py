import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.devtools import check_training as check


class TrainingCheck(unittest.TestCase):
    def test_progress_does_not_abort_before_green_tick(self):
        self.assertFalse(check.check_failed("训兵 · 点击步兵营待领取绿勾，等待核实头像或空闲行"))
        self.assertFalse(check.check_failed("训兵 · 已定位步兵营士兵头像，点击领取"))
        for text in ("步兵营开训结果待核实，不重复提交", "步兵营领取或定位结果不明，等待复查",
                     "步兵营资源不足，已关闭补齐", "未确认队列栏，本次暂缓"):
            self.assertTrue(check.check_failed("训兵 · " + text))

    def test_wait_until_claim_guard_expires(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(check, "ROOT", root))
        (root / "profiles").mkdir()
        self.assertEqual(check.retry_delay(), 0)
        with closing(sqlite3.connect(root / "profiles/runs.db")) as db:
            db.executescript("""
                CREATE TABLE troop_training(camp TEXT PRIMARY KEY,state TEXT);
                CREATE TABLE troop_checked(camp TEXT PRIMARY KEY,stamp INTEGER);
                INSERT INTO troop_training VALUES('步兵营','claiming'),('骑兵营','confirmed');
                INSERT INTO troop_checked VALUES('步兵营',1000),('骑兵营',1200);
            """)
        for now, expected in ((1000,300),(1299,1),(1300,0),(1301,0)):
            with patch.object(check.time, "time", return_value=now):
                self.assertEqual(check.retry_delay(),expected)
