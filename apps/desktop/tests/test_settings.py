import unittest
from unittest.mock import patch

import app


class Settings(unittest.TestCase):
    def setUp(self):
        self.win = app.Tk()
        self.win.withdraw()
        self.ui = app.App(self.win)
        self.ui.task().update(enabled=False, window="", start=0)
        self.ui.show()

    def tearDown(self):
        self.win.destroy()

    @patch("app.save")
    def test_save(self, save):
        a = self.ui
        a.board.checks["任务奏报"].state(["selected"])
        a.window.insert(0, "22:00-06:00")
        a.fields["start"].insert(0, "1")
        a.commit()
        a.show()
        self.assertEqual(a.window.get(), "22:00-06:00")
        self.assertTrue(a.task()["enabled"])
        save.assert_called_once()
        a.window.insert(0, "X")
        with self.assertRaises(ValueError):
            a.commit()
        a.running = True
        with self.assertRaises(RuntimeError):
            a.commit()

    @patch("app.save")
    def test_preview(self, save):
        a = self.ui
        for control in a.board.checks.values():
            control.state(["!selected"])
        a.board.poll.enabled.state(["!selected"])
        with self.assertRaises(ValueError):
            a.run(True)
        a.board.checks["任务奏报"].state(["selected"])
        a.target.current(0)
        a.run(True)
        self.assertFalse(a.running)
