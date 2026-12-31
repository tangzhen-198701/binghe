import sys
import unittest
from types import SimpleNamespace
from unittest.mock import call, patch

import cv2
import numpy as np

from usb_preview import UsbPreview


def device(serial="private-id", state="device", transport=12):
    return SimpleNamespace(serial=serial, state=state, transport_id=transport)


def foreground(package="com.tencent.mm", token="a1b2", policy="showing=false"):
    return ["mWakefulness=Awake", policy,
            f"  mCurrentFocus=Window{{{token} u0 {package}/.GameActivity}}"]


def encode(image):
    return cv2.imencode(".png", image)[1].tobytes()


class OptionalUsbTests(unittest.TestCase):
    def test_missing_mac_usb_dependency_only_blocks_usb(self):
        preview = UsbPreview("wechat")
        with patch.object(sys, "platform", "darwin"), patch.dict(sys.modules, {"adbutils": None}):
            with self.assertRaisesRegex(RuntimeError, "bash start.command --usb-setup"):
                preview.screen()
        self.assertTrue(preview.closed)


class UsbPreviewTests(unittest.TestCase):
    def setUp(self):
        self.factory = self.enterContext(patch("adbutils.AdbClient"))
        self.client = self.factory.return_value
        self.client.list.return_value = [device()]
        self.usb = self.client.make_connection.return_value.__enter__.return_value
        self.usb.read_string_block.return_value = "private-id"
        self.shell = self.client.device.return_value.shell
        self.image = np.zeros((192, 108, 3), np.uint8)
        self.image[45:140, 20:80] = (25, 90, 200)

    def test_single_local_usb_capture_with_no_input_or_identity_exposure(self):
        preview = UsbPreview("wechat")
        self.factory.assert_not_called()
        self.assertFalse(preview.closed)
        with self.assertRaises(AttributeError):
            preview.closed = True
        self.assertIn("微信", preview.dev.serial)
        self.assertNotIn("private-id", preview.dev.serial)
        self.assertFalse(hasattr(preview, "click"))
        self.shell.side_effect = [*foreground(), encode(self.image), *foreground()]
        np.testing.assert_array_equal(preview.screen(), self.image)
        self.assertTrue(preview.closed)
        self.factory.assert_called_once_with(host="127.0.0.1", port=5037, socket_timeout=5)
        self.client.device.assert_called_once_with(transport_id=12)
        self.assertEqual(self.usb.send_command.call_args_list, [call("host-usb:get-serialno")] * 2)
        with self.assertRaisesRegex(RuntimeError, "结束"):
            preview.screen()
        commands = [item.args[0] for item in self.shell.call_args_list]
        self.assertEqual(commands.count(["screencap", "-p"]), 1)
        self.assertTrue(all(c == ["screencap", "-p"] or c[0] == "dumpsys"
                            or isinstance(c, str) and c.startswith("dumpsys ") for c in commands))
        preview.close()
        preview.close()

    def test_alipay_and_explicit_app(self):
        package = "com.eg.android.AlipayGphone"
        self.shell.side_effect = [*foreground(package), encode(self.image), *foreground(package)]
        np.testing.assert_array_equal(UsbPreview("alipay").screen(), self.image)
        package = "example.game.alpha"
        self.shell.side_effect = [f"package:{package}", *foreground(package), encode(self.image),
                                  *foreground(package)]
        np.testing.assert_array_equal(UsbPreview("app", package).screen(), self.image)
        self.shell.assert_any_call(["pm", "list", "packages", "-3", package], timeout=4)
        self.shell.side_effect = [f"package:{package}Other"]
        with self.assertRaisesRegex(RuntimeError, "第三方"):
            UsbPreview("app", package).screen()

    def test_invalid_channel_package_or_closed_preview_never_touches_adb(self):
        for package in (None, "", "nosuffix", "a.b;id", "a..b", "a.0", "a.b\n", "a.b x", "a." + "b"*254,
                        "android.system", "com.android.settings", "com.google.android.systemui",
                        "com.tencent.mm", "com.eg.android.AlipayGphone"):
            with self.subTest(package=package), self.assertRaises(ValueError):
                UsbPreview("app", package)
        for channel in ("unknown", "wechat", "alipay"):
            with self.assertRaises(ValueError):
                UsbPreview(channel, "other.app")
        preview = UsbPreview("wechat")
        preview.close()
        with self.assertRaises(RuntimeError):
            preview.screen()
        self.factory.assert_not_called()

    def test_device_must_be_unique_authorized_and_usb(self):
        for devices in ([], [device(), device("second")], [device(state="unauthorized")],
                        [device(state="offline")], [device("emulator-5554")],
                        [device("192.0.2.1:5555")], [device(transport=None)], [device("not-usb")]):
            self.client.list.return_value = devices
            with self.subTest(devices=devices), self.assertRaises(RuntimeError):
                UsbPreview("wechat").screen()
        self.client.device.assert_not_called()

    def test_unverifiable_lock_screen_and_nonfocused_hosts_block_capture(self):
        for response in (["mWakefulness=Asleep", "showing=false"], ["mWakefulness=Awake", ""],
                         ["mWakefulness=Awake", "showing=false mKeyguardShowing=true"],
                         foreground("com.tencent.mm.Other"), [*foreground()[:2], "mCurrentFocus=null"],
                         [*foreground()[:2], "mCurrentFocus=Window{ffff u0 NotificationShade}"]):
            self.shell.side_effect = response
            with self.subTest(response=response), self.assertRaisesRegex(RuntimeError, "解锁|前台"):
                UsbPreview("wechat").screen()
        self.assertNotIn(["screencap", "-p"], [c.args[0] for c in self.shell.call_args_list])

    def test_post_capture_checks_reject_changed_focus_lock_or_transport(self):
        for after in (foreground(token="new"), foreground(package="other.app"), foreground(policy="showing=true")):
            self.shell.side_effect = [*foreground(), encode(self.image), *after]
            with self.assertRaisesRegex(RuntimeError, "变化|前台|解锁"):
                UsbPreview("wechat").screen()
        for devices in ([], [device(transport=40)], [device(), device("new")]):
            self.client.list.side_effect = [[device()], devices]
            self.shell.side_effect = [*foreground(), encode(self.image), *foreground()]
            with self.assertRaisesRegex(RuntimeError, "变化|连接"):
                UsbPreview("wechat").screen()

    def test_decode_failure_black_frame_and_native_errors(self):
        black = np.zeros_like(self.image)
        black[:12] = 255
        for raw in (b"invalid PNG", encode(black), encode(np.full_like(black, 255))):
            self.shell.side_effect = [*foreground(), raw, *foreground()]
            with self.assertRaisesRegex(RuntimeError, "截图|黑屏"):
                UsbPreview("wechat").screen()
        self.shell.side_effect = OSError("private-id disconnected")
        with self.assertRaisesRegex(RuntimeError, "读取失败") as failure:
            UsbPreview("wechat").screen()
        self.assertNotIn("private-id", str(failure.exception))
