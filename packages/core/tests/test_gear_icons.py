import unittest

import cv2
import numpy as np

from game_packs.sgbh.vision.gear_icons import close_corner, red_button, red_slots
from game_packs.sgbh.tasks.report.quest import reference


def badge(image, x, y):
    """A real notification dot from the calibrated city, without its icon."""
    source = reference("raid35")[423:450,36:63]
    v,u = np.ogrid[-13:14,-13:14]
    inside = u*u+v*v < 9**2
    image[y-13:y+14,x-13:x+14][inside] = source[inside]


def resampled(image):
    return cv2.resize(cv2.resize(image, (720,1280)), (476,846))


class GearIconsTest(unittest.TestCase):
    def setUp(self):
        self.image = np.full((846,476,3), 55, np.uint8)

    def slot(self, x, y, size=64, *, empty=False):
        cv2.rectangle(self.image, (x,y), (x+size,y+size), (180,60,70), -1)
        cv2.rectangle(self.image, (x,y), (x+size,y+size), (230,230,230), 3)
        if empty:
            cv2.drawMarker(self.image, (x+size//2,y+size//2), (230,230,230),
                           cv2.MARKER_CROSS, size//2, 6)
        else:
            cv2.line(self.image, (x+10,y+size-10), (x+size-10,y+10), (0,220,240), 8)

    def test_slot_centres_for_marked_items_only(self):
        self.slot(25,200,59)
        self.slot(124,200,59)
        self.slot(316,320,80)
        self.slot(270,520,92)
        for x,y in ((83,201),(395,321),(361,521)):
            badge(self.image,x,y)
        for image in (self.image,resampled(self.image)):
            slots = red_slots(image,710)
            self.assertEqual(len(slots),3)
            for (x,y),(cx,cy) in zip(slots,[(54,229),(356,360),(316,566)]):
                self.assertLessEqual(max(abs(x-cx),abs(y-cy)),4)

    def test_archived_item_art_and_markers(self):
        # The daily reward row supplies real game tiles with rounded corners.
        row = reference("daily/18").copy()
        for x,y in ((141,515),(204,515),(449,315)):
            badge(row,x,y)
        for image in (row,resampled(row)):
            slots = red_slots(image,710)
            self.assertEqual(len(slots),2)
            self.assertTrue(all(abs(y-541) <= 4 and min(abs(x-115),abs(x-178)) <= 4
                                for x,y in slots))

    def test_empty_plus_unrelated_dot_wrong_corner_and_bottom_tab(self):
        self.slot(25,190,empty=True)
        self.slot(220,340)
        self.slot(350,720)
        for point in ((88,190),(220,340),(284,404),(414,720),(133,243)):
            badge(self.image,*point)
        self.assertEqual(red_slots(self.image,710),[])
        for name in ("raidqueue","raid35","daily/22"):
            self.assertEqual(red_slots(reference(name),770),[])

    def test_no_unlit_or_non_round_marker(self):
        self.slot(120,380)
        cv2.rectangle(self.image,(177,373),(191,387),(0,0,255),-1)
        self.assertEqual(red_slots(self.image,710),[])
        badge(self.image,184,380)
        self.assertEqual(red_slots(self.image//2,710),[])
        self.assertEqual(red_slots(self.image,810),[])
        self.assertEqual(red_slots(self.image[:720],710),[])

    def test_forge_dot_must_belong_to_button_containing_label(self):
        for left,colour in ((45,(200,145,45)), (265,(25,180,65))):
            cv2.rectangle(self.image,(left,610),(left+155,664),colour,-1)
        badge(self.image,198,613)
        self.assertTrue(red_button(self.image,(122,636)))
        self.assertFalse(red_button(self.image,(342,636)))
        badge(self.image,418,660)
        self.assertFalse(red_button(self.image,(342,636)))
        badge(self.image,418,611)
        self.assertTrue(red_button(self.image,(342,636)))
        self.assertFalse(red_button(self.image//2,(342,636)))
        self.assertFalse(red_button(self.image,(410,636)))

    def test_blue_button_with_embedded_text(self):
        page = reference("daily/18").copy()
        self.assertFalse(red_button(page,(398,328)))
        badge(page,449,315)
        for image in (page,resampled(page)):
            self.assertTrue(red_button(image,(398,328)))
            self.assertFalse(red_button(image,(398,437)))

    def test_close_only_lit_single_popup_corner(self):
        for name, expected in [("daily/18",(449,89)), ("daily/11",(439,111)),
                               ("daily/12",(439,289))]:
            image = reference(name)
            self.assertEqual(close_corner(image),expected)
            self.assertEqual(close_corner(resampled(image)),expected)
            self.assertIsNone(close_corner(image//2))
        icon = reference("tab_close")
        self.image[110:139,105:134] = icon
        self.image[610:639,405:434] = icon
        self.assertIsNone(close_corner(self.image))
        self.image[100:129,405:434] = icon
        self.image[230:259,405:434] = icon
        self.assertIsNone(close_corner(self.image))
