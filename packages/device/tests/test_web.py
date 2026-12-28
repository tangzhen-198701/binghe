import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from browser_connection import BrowserConnection, CaptureTimeout, PageLoading
from threading import Event, Lock


class WebTests(unittest.TestCase):
    def test_capture_source_change(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.headless = False
        conn.quality_log = Mock()
        for source in ("CDP","合成","CDP"):
            conn.report_quality(dict(width=720,height=1280,reason="慢",source=source))
        self.assertEqual(sum("自动降级" in c.args[0] for c in conn.quality_log.call_args_list),1)

    def test_yingyongbao_cannot_send_input_or_switch_into_a_web_session(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "yingyongbao"
        conn.process = Mock()
        with self.assertRaisesRegex(RuntimeError, "只读"):
            conn.click(484, 182)
        with self.assertRaisesRegex(RuntimeError, "拦截"):
            conn.click_game(0, 0)
        with self.assertRaisesRegex(ValueError, "单独连接"):
            conn.set_mode("background")
        conn.process.stdin.write.assert_not_called()

    def test_compositor_crop_at_both_qualities_and_invalid_frames(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        conn.quality_log = Mock()
        with TemporaryDirectory() as directory:
            conn.directory = Mock()
            conn.directory.name = directory
            path = Path(directory)/"screen.png"
            tab = np.zeros((1350,2300,3),np.uint8)
            tab[35:1288,1340:2045] = (45,95,150)
            cv2.imencode(".png",tab)[1].tofile(path)
            info = dict(game=True,surface=[2300,1350],x=1340,y=35,width=705,height=1253,
                        backing=[705,1253],targetHeight=1920)
            conn.request = Mock(return_value=info)
            for height in (1920,1280):
                info["targetHeight"] = height
                frame = conn.screen(game_only=True)
                self.assertEqual(frame.native.shape,(height,height*9//16,3))
                self.assertEqual(frame.source_pixels.shape, (1253,705,3))
                self.assertIsNone(frame.source_pixels.base)
                self.assertEqual(frame.metadata["source_size"], (705,1253))
                self.assertEqual(frame.metadata["output_size"], (height*9//16,height))
                self.assertFalse(hasattr(frame[:5], "metadata"))
                self.assertEqual(frame.shape,(846,476,3))
                self.assertTrue(np.all(frame.native == (45,95,150)))
            for invalid in (dict(x=1600),dict(surface=[2301,1350]),dict(targetHeight=0),
                            dict(backing=[700,1253]),dict(x=0)):
                conn.request.return_value = dict(info,**invalid)
                with self.assertRaises(PageLoading):
                    conn.screen(game_only=True)

    def test_timeout_signal_only_applies_to_screens(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        conn.closed = False
        conn.process, conn.messages, conn.lock = Mock(), Mock(), Lock()
        conn.messages.get.return_value = {"error":"网页截图超时，等待页面就绪","code":"CAPTURE_TIMEOUT"}
        with self.assertRaises(CaptureTimeout):
            conn.request("screen")
        with self.assertRaises(RuntimeError) as error:
            conn.request("click")
        self.assertNotIsInstance(error.exception, PageLoading)
        conn.messages.get.return_value = {"error":"游戏画布被遮挡，等待页面就绪"}
        with self.assertRaises(PageLoading) as covered:
            conn.request("screen")
        self.assertNotIsInstance(covered.exception, CaptureTimeout)
        conn.messages.get.return_value = {"error":"locator.all: Frame was detached"}
        with self.assertRaises(PageLoading):
            conn.request("screen")
        with self.assertRaises(RuntimeError) as action:
            conn.request("click")
        self.assertNotIsInstance(action.exception, PageLoading)

    def test_headless_is_explicit_and_never_starts_login_or_desktop(self):
        with patch("browser_connection.subprocess.Popen") as start:
            for mode, quiet in (("login",True), ("desktop",True), ("background","true")):
                with self.assertRaises(ValueError):
                    BrowserConnection(mode, headless=quiet)
            start.assert_not_called()

    def test_headless_connection_preserves_game_mode_and_rejects_login(self):
        with patch("browser_connection.subprocess.Popen") as start, \
                patch("browser_connection.threading.Thread"), \
                patch.object(BrowserConnection, "request", return_value="无窗口网页") as request:
            conn = BrowserConnection("background", headless=True)
            try:
                self.assertEqual(conn.mode, "background")
                self.assertEqual(start.call_args.args[0][0], "node")
                request.assert_called_once_with("connect", mode="headless")
                conn.set_mode("background")
                request.assert_called_with("mode", mode="headless")
                with self.assertRaises(ValueError):
                    conn.set_mode("login")
                self.assertEqual(request.call_count, 2)
            finally:
                conn.close()

    def test_toolbar_offset(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        conn.request = Mock()
        with TemporaryDirectory() as directory:
            conn.directory = Mock(name="dir")
            conn.directory.name = directory
            path = Path(directory) / "screen.png"
            cv2.imencode(".png", np.full((945,1920,3), 77, np.uint8))[1].tofile(path)
            frame = conn.screen()
            self.assertEqual(frame.shape, (1032,1920,3))
            self.assertEqual(frame[86,0,0], 0)
            self.assertEqual(frame[87,0,0], 77)
            cv2.imencode(".png", np.full((945,1920,3),255,np.uint8))[1].tofile(path)
            with self.assertRaisesRegex(RuntimeError, "加载"):
                conn.screen()
            cv2.imencode(".png", frame)[1].tofile(path)
            with self.assertRaises(RuntimeError):
                conn.screen()

    def test_local_crop_after_background_capture(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        box = dict(x=112,y=27,width=450,height=800)
        conn.request = Mock(return_value={"game": True, "box": box})
        with TemporaryDirectory() as directory:
            conn.directory = Mock()
            conn.directory.name = directory
            image = np.zeros((945,1920,3),np.uint8)
            image[27:827,112:562] = 95
            cv2.imencode(".png",image)[1].tofile(Path(directory)/"screen.png")
            area = conn.screen(game_only=True)
            self.assertEqual(area.shape,(846,476,3))
            self.assertTrue(np.all(area == 95))
            box["y"] = 300
            with self.assertRaises(PageLoading):
                conn.screen(game_only=True)

    def test_loading_retries_only_capture(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.screen = Mock(side_effect=[PageLoading("加载中"), "ready"])
        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        self.assertEqual(conn.initial_screen(stop, Mock()), "ready")
        self.assertEqual(conn.screen.call_count, 2)
        conn.screen = Mock(side_effect=PageLoading("加载中"))
        with self.assertRaises(PageLoading):
            conn.initial_screen(stop, Mock())
        self.assertEqual(conn.screen.call_count, 5)

    def test_cancel_and_hard_failure(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.screen = Mock(side_effect=RuntimeError("连接断开"))
        stop = Event()
        with self.assertRaisesRegex(RuntimeError, "连接断开"):
            conn.initial_screen(stop, Mock())
        stop.set()
        with self.assertRaises(InterruptedError):
            conn.initial_screen(stop, Mock())
        conn.screen.assert_called_once()

    def test_hd_shares_one_capture_and_reports_only_quality_changes(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        conn.quality_log = Mock()
        with TemporaryDirectory() as directory:
            conn.directory = Mock()
            conn.directory.name = directory
            for width,height in ((1080,1920),(720,1280)):
                pixels = np.zeros((height,width,3),np.uint8)
                pixels[height//2,width//2] = 250
                cv2.imencode(".png",pixels)[1].tofile(Path(directory)/"screen.png")
                info = dict(game=True,width=width,height=height,backing=[476,846],
                            reason="截图超时" if height==1280 else "")
                conn.request = Mock(return_value=info)
                frame = conn.screen(game_only=True)
                conn.request.assert_called_once()
                self.assertEqual(frame.shape,(846,476,3))
                self.assertTrue(np.array_equal(frame.native,pixels))
                self.assertIs(conn.latest_frame[1],frame.native)
                self.assertFalse(hasattr(frame[20:40],"native"))
                conn.screen(game_only=True)
                info["height"] = 846
                with self.assertRaises(PageLoading):
                    conn.screen(game_only=True)
            self.assertEqual(conn.quality_log.call_count,2)
            self.assertIn("自动降级",conn.quality_log.call_args.args[0])
            self.assertIn("原画布限制",conn.quality_log.call_args.args[0])

    def test_viewport_png_crop_preserves_every_native_pixel(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "background"
        with TemporaryDirectory() as directory:
            conn.directory = Mock()
            conn.directory.name = directory
            for w,h in [(1080,1920),(720,1280)]:
                pixels = np.zeros((h+20,w+60,3),np.uint8)
                pixels[10:h+10,30:w+30] = np.arange(w,dtype=np.uint8)[None,:,None]
                pixels[10,30] = (11,22,33)
                pixels[h+9,w+29] = (33,22,11)
                cv2.imencode(".png",pixels)[1].tofile(Path(directory)/"screen.png")
                info = dict(game=True,surface=[w+60,h+20],x=30,y=10,width=w,height=h)
                conn.request = Mock(return_value=info)
                frame = conn.screen(game_only=True)
                self.assertTrue(np.array_equal(frame.native,pixels[10:h+10,30:w+30]))
                self.assertIsNone(frame.native.base)
                info["x"] = 61
                with self.assertRaises(PageLoading):
                    conn.screen(game_only=True)

    def test_switching_to_background_invalidates_old_snapshot(self):
        conn = BrowserConnection.__new__(BrowserConnection)
        conn.mode = "login"
        conn.dev = Mock()
        conn.latest_frame = ("00:00:00",object())
        conn.request = Mock(return_value="可视网页")
        conn.set_mode("background")
        self.assertEqual(conn.dev.serial, "可视网页")
        self.assertIsNone(conn.latest_frame)
        conn.request.assert_called_once_with("mode",mode="background")
        self.assertEqual(conn.mode,"background")
