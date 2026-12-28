"""Offline captures using the same RPC boundary as the browser worker."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import cv2
import numpy as np

from browser_connection import BrowserConnection, GameFrame, PageLoading


class GameFrameTests(TestCase):
    def setUp(self):
        self.conn = BrowserConnection.__new__(BrowserConnection)
        self.conn.mode = "background"
        self.conn.directory = TemporaryDirectory()
        self.addCleanup(self.conn.directory.cleanup)
        self.conn.request = Mock()
        self.path = Path(self.conn.directory.name) / "screen.png"

    def test_composite_keeps_original_crop_and_maps_coordinates_once(self):
        tab = np.zeros((598,780,3), np.uint8)
        crop = tab[97:593,230:509]
        crop[:] = np.arange(279, dtype=np.uint8)[None,:,None]
        cv2.imencode(".png", tab)[1].tofile(self.path)
        info = dict(game=True, surface=[780,598], x=230, y=97, width=279, height=496,
                    backing=[279,496], targetHeight=1280, source="合成")
        self.conn.request.return_value = info
        for headless in (False, True):
            self.conn.headless = headless
            self.conn.request.reset_mock()
            frame = self.conn.capture_game()
            self.conn.request.assert_called_once_with("screen", path=str(self.path))
            self.assertIsInstance(frame, GameFrame)
            self.assertIs(frame.native, self.conn.latest_frame[1])
            self.assertEqual(frame.metadata["source"], "合成")
            np.testing.assert_array_equal(frame.source_pixels, crop)
            np.testing.assert_array_equal(frame, cv2.resize(crop, (476,846), interpolation=cv2.INTER_LANCZOS4))
            for point, expected in (((0,0),(484,182)), ((475,845),(959,1027)), ((238,423),(722,605))):
                self.conn.click_game(*point)
                self.conn.request.assert_called_with("click", x=expected[0], y=expected[1])
            info["y"] = 110
            with self.assertRaises(PageLoading):
                self.conn.capture_game()
            with self.assertRaisesRegex(RuntimeError, "拦截"):
                self.conn.click_game(238,423)
            self.assertEqual(self.conn.request.call_count, 5)
            info["y"] = 97

    def test_login_invalid_points_and_missing_frame_never_reach_worker(self):
        with self.assertRaisesRegex(RuntimeError, "拦截"):
            self.conn.click_game(0,0)
        self.conn.mode = "login"
        with self.assertRaisesRegex(RuntimeError, "登录"):
            self.conn.capture_game()
        with self.assertRaisesRegex(RuntimeError, "拦截"):
            self.conn.click_game(0,0)
        for point in ((476,0), (0,846), (-0.2,0), (0,-1), (float("nan"),0), (0,True), ("0",0)):
            with self.assertRaises(ValueError):
                self.conn.click_game(*point)
        self.conn.request.assert_not_called()

    def test_desktop_only_accepts_its_calibrated_layout(self):
        self.conn.mode = "desktop"
        image = np.zeros((1032,1920,3), np.uint8)
        image[182,484], image[1027,959] = 18, 72
        cv2.imencode(".png",image)[1].tofile(self.path)
        frame = self.conn.capture_game()
        np.testing.assert_array_equal(frame, image[182:1028,484:960])
        self.assertIsNone(frame.native.base)
        self.conn.click_game(0,0)
        self.conn.request.assert_called_with("click", x=484, y=182)
        cv2.imencode(".png",image[:-1])[1].tofile(self.path)
        with self.assertRaisesRegex(RuntimeError, "尺寸变化"):
            self.conn.capture_game()
        with self.assertRaisesRegex(RuntimeError, "拦截"):
            self.conn.click_game(0,0)
