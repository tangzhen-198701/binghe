from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.daily.daily import Daily, Pause


class GameDeviceTests(TestCase):
    def setUp(self):
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys, "path", [str(device), *sys.path]))
        self.device = SimpleNamespace(capture_game=Mock(), click_game=Mock())
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.daily = Daily(self.device, None, folder, log=Mock())
        self.addCleanup(self.daily.db.close)
        self.daily.hit = Mock(return_value=False)

    def test_device_receives_local_points_even_without_browser_mode(self):
        image = np.zeros((846,476,3), np.uint8)
        self.device.capture_game.return_value = image
        self.assertIs(self.daily.frame(), image)
        self.daily._click(475,845)
        self.device.click_game.assert_called_once_with(475,845)
        with self.assertRaisesRegex(Pause, "坐标"):
            self.daily._click(0,846)
        self.device.capture_game.return_value = image[:-1]
        with self.assertRaisesRegex(Pause, "尺寸"):
            self.daily.frame()
        self.device.click_game.assert_called_once()

    def test_web_retries_frames_but_never_retries_input(self):
        from browser_connection import GameFrame, PageLoading
        self.device.mode = "background"
        frame = GameFrame(np.zeros((1280,720,3), np.uint8))
        self.device.capture_game.side_effect = [PageLoading("加载中"), frame]
        with patch("game_packs.sgbh.tasks.daily.daily.time.sleep"):
            self.assertIs(self.daily.frame(), frame)
        self.assertEqual(self.device.capture_game.call_count, 2)
        self.device.click_game.side_effect = RuntimeError("区域已移动")
        with self.assertRaisesRegex(RuntimeError, "移动"):
            self.daily._click(42,55)
        self.device.click_game.assert_called_once_with(42,55)

    def test_legacy_desktop_keeps_full_window_coordinates(self):
        desktop = Mock(mode="desktop")
        screen = np.zeros((1032,1920,3), np.uint8)
        screen[182,484] = 90
        desktop.screen.return_value = screen
        self.daily.browser = desktop
        np.testing.assert_array_equal(self.daily.frame(), screen[182:1028,484:960])
        self.daily._click(0,0)
        desktop.click.assert_called_once_with(484,182)
