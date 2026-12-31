import unittest

import cv2
import numpy as np

from gui_agent.screen_adapter import ScreenAdapter, Region, LayoutError
from game_packs.sgbh.tasks.report.quest import reference


def window(w, h, boxes, fill=36):
    image = np.full((h, w, 3), fill, np.uint8)
    for x, y, width, height in boxes:
        image[y:y+height, x:x+width] = cv2.resize(reference("raid35"), (width, height))
    return image


class ScreenAdapterTests(unittest.TestCase):
    def test_browser_right_rail_requires_black_gutter(self):
        from unittest.mock import patch
        viewport = (612,276,701,1246)
        image = np.full((1528,2560,3), 100, np.uint8)
        with patch("gui_agent.screen_adapter._pillarboxes", return_value=[viewport]), \
                patch("gui_agent.screen_adapter._candidates", return_value=[
                    (612,278,703,1250), (1855,275,705,1253)]):
            with self.assertRaisesRegex(LayoutError, "ambiguous"):
                ScreenAdapter().locate(image)
            image[276:1522,1315:1855] = 0
            self.assertEqual(ScreenAdapter().locate(image).box, viewport)
            with patch("gui_agent.screen_adapter._pillarboxes", return_value=[
                    viewport, (1855,275,705,1253)]):
                with self.assertRaisesRegex(LayoutError, "ambiguous"):
                    ScreenAdapter().locate(image)

    def test_same_view_with_several_browser_border_estimates(self):
        from unittest.mock import patch
        viewport = (455, 168, 701, 1246)
        image = np.zeros((1461,2390,3), np.uint8)
        with patch("gui_agent.screen_adapter._pillarboxes", return_value=[viewport]), \
                patch("gui_agent.screen_adapter._candidates", return_value=[
                    (455,167,702,1247), (455,170,703,1252)]):
            self.assertEqual(ScreenAdapter().locate(image).box, viewport)

    def test_small_content_with_pillarboxes(self):
        for width in (240, 270, 293, 313, 319):
            h = round(width*846/476)
            box = (410, 86, width, h)
            img = window(1280, 720, [box], 55)
            img[86:86+h,100:410] = img[86:86+h,410+width:1020] = 0
            self.assertEqual(ScreenAdapter().adapt(img).region.box, box)
        with self.assertRaises(LayoutError):
            Region((1280,720), (100,86,239,425))

    def test_dark_side_panels_with_floating_controls_are_not_games(self):
        image = window(1405, 762, [(371,184,322,572)], 48)
        image[184:756,48:371] = 0
        image[184:756,693:1017] = 0
        image[205:235,905:995] = 58
        image[245:275,905:995] = 58
        self.assertEqual(ScreenAdapter().locate(image).box, (371,184,322,572))

    def test_minimum_zoom_and_dark_rim(self):
        for w, color in ((320,32), (320,255), (381,32), (595,0), (952,0)):
            box = (681, 100, w, round(w*846/476))
            with self.subTest(box=box):
                self.assertEqual(ScreenAdapter().locate(window(2060,1820,[box],color)).box, box)

    def test_ocr_sees_only_the_inner_image(self):
        from unittest.mock import Mock
        from gui_agent.observation import observe
        from game_packs.sgbh.tasks.daily.daily import Reader
        view = ScreenAdapter().adapt(window(2560, 1600, [(610, 50, 810, 1440)]))
        reader = Reader()
        reader._recognize = Mock(return_value=[("城池", 200, 240)])
        state = observe(view, reader)
        self.assertEqual(state.scene, "city")
        self.assertEqual(state.region.box, (610,50,810,1440))
        self.assertEqual(reader._recognize.call_args_list[0].args[0].shape, (1692,952,3))
        self.assertFalse(hasattr(state, "native"))

    def test_scaled_window_letterbox_tablet_and_longscreen(self):
        for w, h, box in [(1920, 1080, (484, 182, 476, 846)),
                          (2560, 1440, (1234, 96, 720, 1280)),
                          (1080, 2400, (0, 240, 1080, 1920)),
                          (1179, 2556, (0, 210, 1179, 2096)),
                          (1536, 2048, (192, 0, 1152, 2048)),
                          (720, 1280, (0, 0, 720, 1280)),
                          (3840, 2160, (900, 0, 1080, 1920))]:
            with self.subTest(w=w, h=h):
                image = window(w, h, [box], 0 if w == 1080 else 235)
                view = ScreenAdapter().adapt(image)
                self.assertEqual(view.region.box, box)
                self.assertEqual(view.shape, (846, 476, 3))
                self.assertFalse(hasattr(view[:16], "native"))
                self.assertFalse(np.shares_memory(image, view.native))
                self.assertEqual(view.source_pixels.shape[1::-1], box[2:])
                self.assertEqual(view.region.raw_box((0,0,476,846)), box)

    def test_mapping_and_dpi(self):
        region = Region((1920, 2400), (100, 120, 1080, 1920))
        self.assertEqual(region.raw(238, 423), (640, 1080))
        self.assertEqual(region.logical(238, 423, 2), (320, 540))
        for p in [(0,0), (101, 321), (475,845)]:
            np.testing.assert_allclose(region.standard(*region.raw(*p)), p)
        for p in [(-1,2), (476,0), (10,float("nan"))]:
            with self.assertRaises(ValueError):
                region.raw(*p)
        with self.assertRaises(ValueError):
            region.standard(1180, 120)

    def test_ambiguous_stale_and_dynamic(self):
        boxes = [(30, 22, 476, 846), (700, 22, 476, 846)]
        both = window(1200, 920, boxes)
        with self.assertRaisesRegex(LayoutError, "ambiguous"):
            ScreenAdapter().adapt(both)
        profile = Region((1200,920), boxes[1])
        self.assertEqual(ScreenAdapter(profile).adapt(both).region, profile)
        with self.assertRaises(LayoutError):
            ScreenAdapter(profile).adapt(both[:-1])
        for image in (window(1080, 2400, [(0,0,1080,2400)]), window(1920,1080,[])):
            with self.assertRaises(LayoutError):
                ScreenAdapter().adapt(image)
        for box in [(0,0,1080,2400), (5,5,1080,1920), (0,0,100,178)]:
            with self.assertRaises(ValueError):
                Region((1080,2400), box)
