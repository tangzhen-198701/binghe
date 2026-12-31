import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from infrastructure import frame_diagnostics as diag
from infrastructure.sampling import observe, submit_once, verify_once
from game_packs.sgbh.vision.visual_controls import counter


class Sampling(unittest.TestCase):
    def test_partial_and_late_controls(self):
        capture = Mock(side_effect=["title", None, "button", "button"])
        result = observe(capture, lambda v: v, initial="title", attempts=6,
                         defer=lambda v: v == "title")
        self.assertEqual(result.value, "button")
        self.assertEqual(capture.call_count, 4)
        self.assertEqual(observe(Mock(return_value="title"), str, attempts=4,
                                 defer=lambda v: True).value, "title")

    def test_duplicate_frame_id_cannot_authorize(self):
        image = Mock(metadata={"frame_id": 9})
        result = observe(Mock(return_value=image), lambda _: True, attempts=3)
        self.assertIsNone(result.value)
        self.assertEqual(result.history[-1], "重复帧")
        self.assertFalse(verify_once(lambda _: image, lambda _: True, True, previous=image))
        older = Mock(metadata={"frame_id": 8})
        self.assertFalse(verify_once(lambda _: older, lambda _: True, True, previous=image))

    def test_small_motion_allows_only_adjacent_matches(self):
        result = observe(Mock(side_effect=[10, None, 12, 31, 34]), lambda x: x, attempts=5,
                         same=lambda a, b: abs(a-b) <= 4)
        self.assertEqual(result.value, 34)
        self.assertEqual(len(result.history), 5)

    def test_timeout_and_stop(self):
        capture = Mock()
        self.assertIsNone(observe(capture, bool, attempts=3, timeout=0).value)
        capture.assert_not_called()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            observe(capture, bool, attempts=2, stop=stop)
        capture.assert_not_called()

    def test_no_retry_at_point_of_input(self):
        capture = Mock(side_effect=["changed","old"])
        self.assertFalse(verify_once(capture, str, "old"))
        capture.assert_called_once()
        db = Mock()
        db.has_pending.side_effect = [False, True]
        sequence = []
        db.record.side_effect = lambda *args: sequence.append("pending") or 3
        def send():
            sequence.append("input")
            raise TimeoutError
        with self.assertRaises(TimeoutError):
            submit_once(db, "test", send)
        self.assertIsNone(submit_once(db, "test", send))
        self.assertEqual(sequence, ["pending", "input"])

    def test_conflicting_digits_fail_closed(self):
        for data in (["1/20","1/20","7/20"], ["","1/20","", "2/20","2/20","2/20"]):
            reader = Mock()
            reader.read.side_effect = data
            self.assertIsNone(counter(reader, None, [((),range(3))]*2))

    def test_development_only_and_retention(self):
        class Frame(np.ndarray):
            pass
        image = np.zeros((846,476,3),np.uint8).view(Frame)
        image.metadata = {"frame_id": 17}
        image.source_pixels = np.zeros((843,474,3),np.uint8)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root/"development.json"
            with patch.object(diag,"CONFIG",config), patch.object(diag,"DIRECTORY",root):
                diag.failure(Mock(),"page",image,"failed")
                self.assertEqual(list(root.iterdir()), [])
                config.write_text('{"recognition_diagnostics":true}')
                diag.failure(Mock(),"page",image,"failed")
                record, = root.glob("frame-*.json")
                self.assertEqual(json.loads(record.read_text("utf8"))["source_size"], [474,843])
                self.assertTrue(record.with_suffix(".png").exists())
                diag.prune(root, time.time()+8*86400, diag.LIMIT)
                self.assertEqual(list(root.iterdir()), [config])
                diag.failure(Mock(),"page",image,"failed")
                diag.prune(root, time.time(), 1)
                self.assertEqual(list(root.iterdir()), [config])
