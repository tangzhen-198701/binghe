"""Coordinate checks for annotation and demonstration, without opening a window."""
import unittest
from io import BytesIO

from PIL import Image

from apps.desktop.learning_center.viewer import Viewport, decode, selection


class ViewerTests(unittest.TestCase):
    def test_centering_and_background_are_not_clickable(self):
        wide = Viewport.fit(876, 846)
        self.assertEqual(wide, Viewport(200, 0, 476, 846))
        self.assertEqual(wide.locate(200, 0), (0, 0))
        self.assertEqual(wide.locate(675, 845), (475, 845))
        for point in ((199, 400), (676, 400), (310, -1), (310, 846)):
            self.assertIsNone(wide.locate(*point))
        tall = Viewport.fit(238, 823)
        self.assertEqual(tall, Viewport(0, 200, 238, 423))
        self.assertEqual(tall.locate(237, 622), (475, 845))
        self.assertIsNone(tall.locate(130, 199))
        self.assertIsNone(tall.locate(130, 623))

    def test_simulator_controls_round_trip_at_common_window_sizes(self):
        for width, height in ((200, 220), (491, 593), (1201, 846), (1080, 1920)):
            with self.subTest(width=width, height=height):
                view = Viewport.fit(width, height)
                for x, y in ((420, 184), (20, 382), (248, 382), (475, 845), (0, 0)):
                    cx, cy = view.project(x, y)
                    self.assertTrue(0 <= cx < width and 0 <= cy < height)
                    px, py = view.locate(cx, cy)
                    self.assertLessEqual(max(abs(px - x), abs(py - y)), 2)

    def test_drag_both_directions_rejects_tiny_or_off_image_boxes(self):
        for start, end in (((2, 5), (6, 9)), ((6, 9), (2, 5)), ((2, 9), (6, 5))):
            self.assertEqual(selection(start, end), (2, 5, 4, 4))
        for end in (None, (6, 8), (5, 11), (2, 5)):
            self.assertIsNone(selection((2, 5), end))
        self.assertIsNone(selection(None, (20, 20)))

    def test_only_expected_png_size_is_rendered(self):
        def sample(fmt="PNG", size=(476, 846)):
            buf = BytesIO()
            Image.new("RGB", size).save(buf, fmt)
            return buf.getvalue()

        self.assertEqual(decode(sample()).size, (476, 846))
        for payload in (sample("JPEG"), sample(size=(846, 476)), b"invalid", sample()[:50]):
            with self.assertRaises(ValueError):
                decode(payload)
