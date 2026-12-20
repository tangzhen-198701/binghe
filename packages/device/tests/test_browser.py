import unittest
from unittest.mock import MagicMock, patch
from browser import BrowserWindow

class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.window=BrowserWindow.__new__(BrowserWindow)
        self.window.hwnd=42
        self.window.api=MagicMock()
        self.window.api.IsWindow.return_value=True
        self.window.api.IsIconic.return_value=False
        self.window.ctrl=MagicMock()

    @patch.object(BrowserWindow,'valid',return_value=True)
    def test_guards(self,valid):
        w=self.window
        w.check()
        w.api.GetForegroundWindow.return_value=5
        with self.assertRaises(RuntimeError): w.click(10,20)
        w.ctrl.post_click.assert_not_called()
        w.api.GetForegroundWindow.return_value=42
        w.click(10,20)
        w.ctrl.post_click.assert_called_once_with(10,20)
        w.api.IsIconic.return_value=True
        with self.assertRaises(RuntimeError): w.check()
        w.api.IsWindow.return_value=False
        with self.assertRaises(RuntimeError): w.check()
