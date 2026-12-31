"""Offline concurrency checks with no device, shared account or production data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "packages/core"))
from gui_agent.environment import Simulator
from gui_agent.journal import Journal
from gui_agent.runner import run
from gui_agent.settings import Settings


class StabilityTests(unittest.TestCase):
    def test_competing_inputs_have_at_most_one_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pending.sqlite"
            with Journal(path):
                pass
            barrier = Barrier(4, timeout=10)

            def compete(_):
                with Journal(path) as log:
                    barrier.wait()
                    try:
                        return log.reserve("shared", "drawer.open")
                    except sqlite3.OperationalError as error:
                        if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                            raise
                        return None

            with ThreadPoolExecutor(max_workers=4) as pool:
                tickets = list(filter(None, pool.map(compete, range(4))))
            self.assertEqual(len(tickets), 1)
            with Journal(path) as log:
                self.assertIsNone(log.reserve("shared", "drawer.close"))
                log.resolve("shared", tickets[0])
                self.assertIsNone(log.pending("shared"))

    def test_isolated_runs(self):
        settings = Settings(enabled=True, mode="simulator")

        def exercise(i):
            overlay = ("none", "notice", "payment", "unknown", "loading")[i % 5]
            count = (i % 4, 3)
            result = run(Simulator(("city", "world")[i % 2], overlay=overlay, count=count), settings)
            if overlay in ("none", "notice"):
                self.assertEqual((result.outcome, result.inputs, result.count),
                                 ("success", 2 + int(overlay == "notice"), count))
            else:
                self.assertEqual((result.outcome, result.inputs), ("handoff", 0))
            self.assertFalse(result.pending)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(exercise, range(40)))
