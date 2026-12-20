import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch

import numpy as np
from device import PACKAGE, Phone, Vision, crop


class DeviceTests(TestCase):
    @patch("maa.toolkit.Toolkit")
    @patch("maa.controller.AdbController")
    @patch.dict("sys.modules", adbutils=MagicMock())
    def test_phone(self, ctrl, tool):
        import adbutils as adb
        dev = MagicMock()
        adb.adb.device_list.return_value = []
        with self.assertRaises(RuntimeError):
            Phone()
        adb.adb.device_list.return_value = [dev]
        phone = Phone()
        with self.assertRaises(RuntimeError):
            phone.click(1, 2)
        dev.app_current.return_value.package = PACKAGE
        phone.click(1, 2)
        ctrl.return_value.post_click.assert_called_once_with(1, 2)
        ctrl.return_value.post_screencap.return_value.wait.return_value.get.return_value = np.full(
            (10, 10, 3), 100
        )
        phone.screen()
        ctrl.return_value.post_screencap.return_value.wait.return_value.succeeded = (
            False
        )
        with self.assertRaises(RuntimeError):
            phone.screen()
        ctrl.return_value.post_click.return_value.wait.return_value.succeeded = False
        with self.assertRaises(RuntimeError):
            phone.click(1, 2)
        ctrl.return_value.post_connection.return_value.wait.return_value.succeeded = (
            False
        )
        with self.assertRaises(RuntimeError):
            Phone()
        tool.init_option.return_value = False
        with self.assertRaises(RuntimeError):
            Phone()

    def test_regions(self):
        with tempfile.TemporaryDirectory() as root:
            v = Vision(root)
            im = np.random.default_rng(5).integers(0, 255, (60, 60, 3), dtype=np.uint8)
            with self.assertRaises(ValueError):
                crop(im, [10, 10, 55, 55])
            with self.assertRaises(ValueError):
                v.load("../secret")
            v.save("a", im)
            s = dict(id="a", type="点击", guard=[0, 0, 20, 20], button=[20, 20, 20, 20])
            v.preflight([dict(enabled=True, steps=[s])])
            s["guard"] = [0, 0, 2, 2]
            with self.assertRaises(ValueError):
                v.preflight([dict(enabled=True, steps=[s])])
