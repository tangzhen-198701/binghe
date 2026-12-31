import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import account_pool
from connection_modes import Target, available_targets, login_routes


class MacDesktopTests(unittest.TestCase):
    def test_saved_windows_mode_cannot_point_at_a_different_mac_action(self):
        import app
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, "root", root))
        self.enterContext(patch.object(app, "file", root / "tasks.json"))
        self.enterContext(patch.object(app, "sys", SimpleNamespace(platform="darwin")))
        (root / "connection-mode.txt").write_text("yingyongbao", encoding="utf8")
        window = app.Tk()
        self.addCleanup(window.destroy)
        window.withdraw()
        ui = app.App(window)
        self.assertEqual(ui.mode, Target.VISIBLE)
        for target in available_targets("darwin"):
            ui.choose_target(target)
            ui.select_mode()
            self.assertEqual(ui.mode, target)
        self.assertIsNone(ui.phone)
        self.assertFalse(ui.running)

    def test_mac_connection_menu(self):
        modes = available_targets("darwin")
        self.assertEqual(modes, (Target.USB, Target.LOGIN, Target.VISIBLE, Target.HEADLESS))
        self.assertTrue(all(route.mode in modes for route in login_routes("darwin").values()))
        self.assertEqual(available_targets("win32"), tuple(Target))

    def test_mac_login_uses_the_same_private_profile_as_web_worker(self):
        with tempfile.TemporaryDirectory() as home, patch.object(account_pool.sys, "platform", "darwin"), \
                patch.object(Path, "home", return_value=Path(home)), patch.object(Path, "is_file", return_value=True), \
                patch.object(account_pool.subprocess, "Popen") as launch:
            base = Path(home) / "Library/Application Support/IceAgeAutoCompanion/DualLoginTest"
            for key in ("A", "B", "slot-10"):
                self.assertEqual(account_pool.profile(key), base / key)
                account_pool.open_account(key)
                args = launch.call_args.args[0]
                self.assertEqual(args[0], str(Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")))
                self.assertIn("--user-data-dir=" + str(base / key), args)
            with self.assertRaises(ValueError):
                account_pool.open_account("../A")
            self.assertEqual(launch.call_count, 3)
