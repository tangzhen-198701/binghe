import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from scheduler import rotation
from scheduler.rotation import Rotation, rotate, account_key


class RotationTests(unittest.TestCase):
    def test_bounds(self):
        Rotation(concurrency=1, stagger=0, cooldown=0)
        Rotation(concurrency=30, minutes=1440)
        for field, value in (("concurrency", 0), ("concurrency", 31), ("minutes", False),
                             ("cooldown", -1), ("stagger", 301), ("repeat", 1)):
            with self.assertRaises(ValueError):
                Rotation(**{field: value})
        for key in ["../A", "", "a", "slot-0", "slot-2/..", None]:
            with self.assertRaises(ValueError):
                account_key(key)
        with self.assertRaises(ValueError):
            rotate(["A", "A"], Rotation(), threading.Event(), 1, None, None)

    def test_fifo_and_pause_only_failed_account(self):
        order = []
        def run(key, stop, seconds):
            order.append(key)
            if len(order) == 6:
                stop.set()
            if key == "B":
                raise RuntimeError("登录失效")
        events = []
        rotate(["A", "B", "slot-3"], Rotation(1, 1, 0, 0), threading.Event(), 1,
               run, lambda *args: events.append(args))
        self.assertEqual(order, ["A", "B", "slot-3", "A", "slot-3", "A"])
        self.assertIn(("B", "暂停 · 登录失效"), events)

    def test_refill_while_first_worker_busy(self):
        gate = threading.Event()
        started = threading.Event()
        active, peaks, turns = set(), [], []
        lock = threading.Lock()
        def run(key, stop, seconds):
            if key == "B":
                started.wait(2)
            with lock:
                active.add(key)
                peaks.append(len(active))
                turns.append(key)
            if key == "A":
                started.set()
                gate.wait(4)
            if key == "slot-3":
                gate.set()
            with lock:
                active.remove(key)
        rotate(["A", "B", "slot-3"], Rotation(2, 1, 0, 0, False), threading.Event(), 1,
               run, lambda *args: None)
        self.assertCountEqual(turns, ["A", "B", "slot-3"])
        self.assertEqual(peaks, [1, 2, 2])

    def test_account_state_isolates_nested_database_writes(self):
        from game_packs.sgbh.tasks.city.building_memory import remember
        from game_packs.sgbh.tasks.daily.daily import Daily
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("A", "B"):
                root = Path(tmp) / key
                with patch.object(rotation, "account_state", root):
                    daily = Daily(None, None, directory=Path(tmp))
                    self.assertEqual(daily.queue_database, root / "runs.db")
                    self.assertEqual(Path(daily.db.execute("PRAGMA database_list").fetchone()[2]),
                                     root / "daily/history.db")
                    daily.db.close()
                    remember({"火炉": 1}, key, lambda *args: None)
                    db = sqlite3.connect(root / "buildings.db")
                    self.assertEqual(db.execute("SELECT source FROM observations").fetchall(), [(key,)])
                    db.close()
