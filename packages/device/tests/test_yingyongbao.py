import unittest
from dataclasses import replace
from pathlib import PureWindowsPath
from unittest.mock import Mock, patch

import numpy as np

import yingyongbao as yyb


ROOT = PureWindowsPath(r"D:\Programs\Tencent\Androws\WmpfRuntime")
HOST = ROOT / "5.10.8200.431" / "runtime" / "WeChatAppEx.exe"
GAME = yyb._Window(55, 12, HOST, "GameHost", "三国：冰河时代", 270, 500, False)


def fake_windows(*windows):
    """Use real selection code with no system calls or running applications."""
    api = yyb._Windows.__new__(yyb._Windows)
    api.root = ROOT
    api.callback = lambda fn: fn
    api.user = user = Mock()
    by_handle = {w.hwnd: w for w in windows}
    api._host = Mock(side_effect={w.pid: w.host for w in windows}.get)

    def fill_rect(hwnd, rect):
        rect._obj.right = by_handle[hwnd].width
        rect._obj.bottom = by_handle[hwnd].height
        return True

    user.EnumWindows.side_effect = lambda cb, _: all(cb(hwnd, 0) for hwnd in by_handle)
    user.GetWindowTextW.side_effect = lambda hwnd, buf, _: setattr(buf, "value", by_handle[hwnd].title) or 1
    user.GetClassNameW.side_effect = lambda hwnd, buf, _: setattr(buf, "value", by_handle[hwnd].kind) or 1
    user.GetWindowThreadProcessId.side_effect = lambda hwnd, pid: setattr(pid._obj, "value", by_handle[hwnd].pid) or 1
    user.GetClientRect.side_effect = fill_rect
    user.IsIconic.side_effect = lambda hwnd: by_handle[hwnd].minimized
    return api


class WindowSelection(unittest.TestCase):
    def test_standalone_title_and_app_specific_runtime(self):
        store = replace(GAME, hwnd=1, pid=2, title="腾讯应用宝")
        browser = replace(GAME, hwnd=2, pid=3, host=PureWindowsPath(r"C:\Browser\chrome.exe"))
        for title in ("三国：冰河时代", "三国: 冰河时代", "三国冰河时代"):
            target = replace(GAME, title=title)
            self.assertEqual(fake_windows(store, browser, target).find(), target)
        for bad in (store, browser, replace(GAME, title="三国：冰河时代 攻略"),
                    replace(GAME, host=PureWindowsPath(r"C:\Weixin\WeChatAppEx.exe")),
                    replace(GAME, host=ROOT / "unrelated" / "runtime" / HOST.name)):
            with self.assertRaisesRegex(RuntimeError, "未找到"):
                fake_windows(bad).find()

    def test_ambiguous_minimized_hidden_and_nonportrait_are_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "多个"):
            fake_windows(GAME, replace(GAME, hwnd=66)).find()
        with self.assertRaisesRegex(RuntimeError, "最小化"):
            fake_windows(replace(GAME, minimized=True)).find()
        hidden = fake_windows(GAME)
        hidden.user.IsWindowVisible.return_value = False
        with self.assertRaisesRegex(RuntimeError, "未找到"):
            hidden.find()
        for width, height in ((0, 0), (214, 399), (960, 540)):
            with self.assertRaisesRegex(RuntimeError, "竖屏"):
                fake_windows(replace(GAME, width=width, height=height)).find()

    def test_no_desktop_or_input_fallback(self):
        from maa.define import MaaWin32InputMethodEnum as Input, MaaWin32ScreencapMethodEnum as Capture

        with patch("maa.controller.Win32Controller") as create, patch("maa.toolkit.Toolkit.init_option", return_value=True):
            ctrl = create.return_value
            self.assertIs(yyb._connect(55), ctrl)
            create.assert_called_once_with(55, screencap_method=Capture.FramePool,
                                           mouse_method=Input.Null, keyboard_method=Input.Null)
            ctrl.set_screenshot_use_raw_size.assert_called_once_with(True)
            ctrl.post_connection.return_value.wait.return_value.succeeded = False
            with self.assertRaisesRegex(RuntimeError, "无法连接"):
                yyb._connect(55)


class ReadOnlyPreview(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.find.return_value = GAME
        self.ctrl = Mock()
        self.job = self.ctrl.post_screencap.return_value.wait.return_value
        self.job.succeeded = True
        with patch.object(yyb, "sys", platform="win32"), patch.object(yyb, "_Windows", return_value=self.api), \
                patch.object(yyb, "_connect", return_value=self.ctrl) as connect:
            self.preview = yyb.YingYongBaoWindow()
            connect.assert_called_once_with(GAME.hwnd)

    def test_fresh_raw_bgr_and_idempotent_close(self):
        image = np.zeros((500, 270, 3), np.uint8)
        image[120:360, 90:170] = (40, 130, 240)
        self.job.get.return_value = image
        output = self.preview.screen()
        self.assertIn("应用宝", self.preview.dev.serial)
        self.assertFalse(hasattr(self.preview, "click"))
        self.assertFalse(np.shares_memory(output, image))
        np.testing.assert_array_equal(output, image)
        self.preview.close()
        self.preview.close()
        with self.assertRaisesRegex(RuntimeError, "已关闭"):
            self.preview.screen()
        self.ctrl.post_screencap.assert_called_once_with()

    def test_window_reuse_or_resize_discards_picture(self):
        self.api.find.return_value = replace(GAME, pid=999)
        with self.assertRaisesRegex(RuntimeError, "改变"):
            self.preview.screen()
        self.ctrl.post_screencap.assert_not_called()
        self.api.find.side_effect = [GAME, replace(GAME, height=450)]
        with self.assertRaisesRegex(RuntimeError, "丢弃"):
            self.preview.screen()

    def test_failed_or_empty_frames_never_reuse_previous_capture(self):
        self.job.succeeded = False
        with self.assertRaisesRegex(RuntimeError, "采集失败"):
            self.preview.screen()
        self.job.get.assert_not_called()
        self.job.succeeded = True
        black = np.zeros((500, 270, 3), np.uint8)
        black[:40] = 255
        for image in (None, black, np.full_like(black, 255), black[:, :, 0],
                      np.zeros((270, 500, 3), np.uint8), black.astype(float)):
            self.job.get.return_value = image
            with self.assertRaises(RuntimeError):
                self.preview.screen()
