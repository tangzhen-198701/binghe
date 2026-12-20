import unittest
from pathlib import Path

import app


class DesktopTest(unittest.TestCase):
    def test_window_and_profile_root(self):
        window = app.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        ui = app.App(window)
        window.update_idletasks()
        self.assertEqual(
            app.root.resolve(), Path(__file__).resolve().parents[3] / "profiles"
        )
        self.assertEqual(set(ui.board.order),set(app.TASK_OPTIONS))
        self.assertEqual(set(ui.board.arrows),{"每日任务","商队","寻宝"})
        self.assertNotIn("priority",ui.fields)
