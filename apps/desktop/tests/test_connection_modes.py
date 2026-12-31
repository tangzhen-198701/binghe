import gc
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

import app
from connection_modes import Target, login_routes


class ConnectionModes(unittest.TestCase):
    def setUp(self):
        gc.collect()
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(app, "root", directory))
        self.enterContext(patch.object(app, "file", directory / "tasks.json"))
        self.enterContext(patch.object(app, "logger"))
        self.factory = self.enterContext(patch("app.BrowserWindow"))
        self.factory.side_effect = self.create
        self.windows = []
        self.win = app.Tk()
        self.win.withdraw()
        self.addCleanup(self.win.destroy)
        self.ui = app.App(self.win)

    def create(self, mode, *, headless=False):
        if self.windows:
            self.windows[-1].close.assert_called_once()
        browser = Mock(mode=mode, headless=headless, closed=False, latest_frame=None)
        browser.dev.serial = mode
        browser.process.poll.return_value = None
        self.windows.append(browser)
        return browser

    def select(self, mode):
        self.ui.target.current(mode)
        self.ui.select_mode(object())

    def wait(self):
        deadline = time.monotonic() + 6
        while self.ui.running and time.monotonic() < deadline:
            self.ui.poll()
            time.sleep(.01)
        self.assertFalse(self.ui.running)

    def test_login_guide_selects_an_entry_without_opening_or_merging_accounts(self):
        routes = login_routes("win32")
        ui = self.ui
        ui.apply_route(routes["独立 App · 手机号登录"])
        self.assertEqual((ui.mode, ui.usb_choice()), (Target.USB, ("app", "")))
        self.assertIn("手机号", ui.mode_hint.cget("text"))
        self.assertEqual(str(ui.start_button.cget("state")), "disabled")
        for label in ("微信小游戏", "独立 App · 微信登录"):
            ui.apply_route(routes[label])
            self.assertEqual(ui.mode, Target.YINGYONGBAO)
            self.assertTrue(ui.login_button.instate(["disabled"]))
        ui.apply_route(routes["支付宝网页或手机支付宝"])
        self.assertEqual(ui.mode, Target.VISIBLE)
        self.assertFalse(ui.login_button.instate(["disabled"]))
        for platform in ("darwin", "linux"):
            entries = login_routes(platform)
            self.assertNotIn(Target.YINGYONGBAO, [route.mode for route in entries.values()])
            ui.apply_route(entries["微信小游戏"])
            self.assertEqual((ui.mode, ui.usb_choice()), (Target.USB, ("wechat", None)))
            ui.apply_route(entries["独立 App · 微信登录"])
            self.assertEqual((ui.mode, ui.usb_choice()), (Target.USB, ("app", "")))
        self.factory.assert_not_called()

    def test_login_returns_to_saved_headless_mode_without_restarting_tasks(self):
        ui = self.ui
        ui.connect()
        self.select(Target.HEADLESS)
        ui.connect()
        self.factory.assert_called_with("background", headless=True)
        self.assertEqual(ui.mode_file.read_text(), "headless")
        ui.connect()
        self.assertEqual(len(self.windows), 2)
        ui.open_login()
        self.factory.assert_called_with("login")
        ui.resume_background()
        self.assertEqual(len(self.windows), 4)
        self.factory.assert_called_with("background", headless=True)
        self.assertEqual(ui.mode, Target.HEADLESS)
        self.assertEqual(app.App(self.win).mode, Target.HEADLESS)
        for window in self.windows:
            window.capture_game.assert_not_called()
            window.click.assert_not_called()

    def test_headless_preview_execute_and_maximize_guard(self):
        self.select(Target.HEADLESS)
        ui = self.ui
        ui.connect()
        browser = ui.phone
        browser.capture_game.return_value = np.zeros((846,476,3), np.uint8)
        with patch.object(ui, "execute_plan") as execute, patch("app.messagebox.askyesno") as confirm:
            ui.check_maximized()
            browser.request.assert_not_called()
            ui.run(True)
            self.wait()
            confirm.assert_not_called()
            self.assertTrue(execute.call_args.kwargs["dry"])
            browser.capture_game.assert_called_once()
            confirm.return_value = False
            ui.run(False)
            execute.assert_called_once()
            confirm.return_value = True
            ui.run(False)
            self.wait()
            self.assertFalse(execute.call_args.kwargs["dry"])
            self.assertIs(execute.call_args.args[0], browser)
            self.assertIn("无窗口网页", confirm.call_args.args[1])

    def test_headless_timeout_explains_how_to_reopen_login(self):
        from game_packs.sgbh.navigation.web_ready import wait_ready
        with self.assertRaisesRegex(app.PageLoading, "打开登录窗口"):
            wait_ready(Mock(headless=True), Mock(side_effect=app.PageLoading("等待")),
                       Mock(), self.ui.stop, Mock(), clock=Mock(side_effect=[0,121]))

    def test_headless_missing_profile_and_login_redirect_do_not_switch_or_execute(self):
        ui = self.ui
        self.select(Target.HEADLESS)
        with patch.object(ui, "execute_plan") as execute:
            self.factory.side_effect = app.LoginRequired("缺少配置")
            ui.run(True)
            ui.poll()
            self.assertIsNone(ui.phone)
            self.assertIn("打开登录窗口", ui.log.get("1.0", "end"))
            self.factory.side_effect = self.create
            ui.connect()
            ui.phone.capture_game.side_effect = app.LoginRequired("登录过期")
            ui.run(True)
            self.wait()
            self.assertEqual(len(self.windows), 1)
            self.assertTrue(ui.phone.headless)
            self.assertIsNone(ui.phone.latest_frame)
            execute.assert_not_called()

    def test_window_preview_is_read_only_and_does_not_keep_stale_pixels(self):
        ui = self.ui
        self.select(Target.YINGYONGBAO)
        self.assertEqual(str(ui.start_button.cget("state")), "disabled")
        self.assertTrue(ui.scan_button.instate(["disabled"]))
        ui.connect()
        self.factory.assert_called_once_with("yingyongbao")
        browser = ui.phone
        browser.screen.return_value = np.full((800,450,3), 65, np.uint8)
        with patch.object(ui, "execute_plan") as execute:
            ui.run(False)
            ui.run(True, scan=True)
            ui.run(True)
            self.wait()
            self.assertIn("应用宝", ui.snapshot_window.title())
            browser.screen.assert_called_once()
            browser.screen.side_effect = RuntimeError("窗口已变化")
            ui.preview_window()
            self.wait()
            self.assertIsNone(ui.snapshot_window)
            browser.close.assert_called_once()
            browser.click.assert_not_called()
            execute.assert_not_called()

    def test_cached_view_tracks_new_frames_and_hides_on_mode_change(self):
        ui = self.ui
        self.select(Target.HEADLESS)
        ui.connect()
        pixels = np.zeros((800,450,3), np.uint8)
        ui.phone.latest_frame = ("10:00:00",pixels)
        ui.show_snapshot()
        ui.phone.latest_frame = ("10:00:10",pixels.copy())
        ui.poll()
        self.assertIn("10:00:10", ui.snapshot_window.title())
        ui.phone.screen.assert_not_called()
        self.select(Target.VISIBLE)
        self.assertIsNone(ui.snapshot_window)

    def test_usb_requires_consent_each_time_and_refreshes_the_single_use_adapter(self):
        ui = self.ui
        self.select(Target.USB)
        ui.usb_channel.set("微信小游戏")
        ui.update_usb()
        ui.commit()
        self.assertEqual(app.App(self.win).usb_channel.get(), "微信小游戏")
        first, second = Mock(closed=False), Mock(closed=False)
        first.screen.return_value = np.zeros((800,450,3), np.uint8)
        second.screen.side_effect = RuntimeError("前台已变化")
        with patch("usb_preview.UsbPreview", side_effect=[first,second]) as connect, \
                patch("app.messagebox.askyesno", side_effect=[False,True,True]) as confirm:
            ui.run(False)
            ui.run(True)
            first.screen.assert_not_called()
            ui.run(True)
            self.wait()
            first.screen.assert_called_once()
            first.closed = True
            self.assertIn("安卓 USB", ui.snapshot_window.title())
            ui.preview_window()
            self.wait()
            self.assertEqual(confirm.call_count, 3)
            self.assertEqual(connect.call_count, 2)
            connect.assert_called_with("wechat", None)
            second.screen.assert_called_once()
            self.assertIsNone(ui.snapshot_window)
            first.click.assert_not_called()
            second.click.assert_not_called()

    def test_usb_independent_app_uses_explicit_package(self):
        ui = self.ui
        self.select(Target.USB)
        ui.usb_channel.set("独立 App")
        ui.update_usb()
        with self.assertRaisesRegex(ValueError, "包名"):
            ui.connect()
        ui.package_entry.insert(0, "org.example.game")
        ui.connect()
        self.assertEqual(ui.connected_usb, ("app", "org.example.game"))
        self.assertFalse(ui.needs_connection())
        ui.usb_channel.set("支付宝小游戏")
        ui.update_usb()
        self.assertTrue(ui.needs_connection())
        self.assertEqual(ui.usb_choice(), ("alipay", None))
        with self.assertRaisesRegex(RuntimeError, "只读预览"):
            ui.screen()
