import unittest
from unittest.mock import MagicMock, patch
import app

class CaptureTest(unittest.TestCase):
    def test_bounds(self):
        self.assertIsNone(app.selection_box((10,10),(10,10),1,100,100))
        self.assertEqual(app.selection_box((-20,10),(500,500),.5,100,100),[0,20,100,80])
        self.assertEqual(app.selection_box((30,40),(10,20),1,100,100),[10,20,20,20])

    @patch('app.messagebox.showerror')
    def test_cancel(self, popup):
        obj=app.App.__new__(app.App)
        obj.events=MagicMock()
        obj.on_error(app.CaptureCancelled,app.CaptureCancelled(),None)
        popup.assert_not_called()
        obj.events.put.assert_called_once()
