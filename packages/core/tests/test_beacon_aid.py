import unittest
from pathlib import Path

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon_aid import aid_buttons, aid_target


class BeaconAidTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "game_packs/sgbh/assets" / "aid_buttons.png"
        self.pair = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)

    def frame(self, scale=1, x=80, y=290):
        image = np.zeros((846, 476, 3), np.uint8)
        patch = cv2.resize(self.pair, None, fx=scale, fy=scale)
        h, w = patch.shape[:2]
        image[y:y+h, x:x+w] = patch
        return image

    def test_targets_only_green_button_after_shift_and_resize(self):
        for scale, x, y in [(1, 80, 290), (.9, 34, 212), (1.1, 123, 504)]:
            with self.subTest(scale=scale):
                image = self.frame(scale, x, y)
                left, right = aid_buttons(image)
                self.assertEqual(aid_target(image), right)
                for center, offset in [(left, 62), (right, 198)]:
                    self.assertAlmostEqual(center[0], x+offset*scale, delta=2)
                    self.assertAlmostEqual(center[1], y+20*scale, delta=2)
        for size in ((720, 1280), (1207, 2145)):
            native = cv2.resize(self.frame(), size)
            frame = cv2.resize(native, (476, 846), interpolation=cv2.INTER_LANCZOS4)
            self.assertEqual(aid_target(frame), (278, 310))

    def test_needs_both_labels_an_enabled_green_button_and_a_single_pair(self):
        for rows, columns in [(slice(8, 30), slice(26, 98)), (slice(2, 20), slice(161, 235))]:
            image = self.frame()
            image[290:330, 80:340][rows, columns] = 0
            self.assertIsNone(aid_buttons(image))
            self.assertIsNone(aid_target(image))
        disabled = self.frame()
        right = disabled[290:330, 216:340]
        right[:] = cv2.cvtColor(right, cv2.COLOR_BGR2GRAY)[:, :, None]
        duplicate = self.frame() + self.frame(y=390)
        for image in (disabled, duplicate):
            self.assertIsNone(aid_buttons(image))
            self.assertIsNone(aid_target(image))

    def test_red_icon_or_red_digit_blocks_action_independently(self):
        for start, end in ((262, 280), (282, 294)):
            image = self.frame()
            pixels = image[311:324, start:end]
            pixels[pixels[:, :, 2] >= 130] = (15, 22, 245)
            self.assertEqual(aid_buttons(image), ((142, 310), (278, 310)))
            self.assertIsNone(aid_target(image))

    def test_cannot_spend_on_unclear_or_unrecognized_cost(self):
        for color in ((0, 215, 255), (205, 205, 205), (0, 0, 0)):
            image = self.frame()
            digit = image[311:324, 282:294]
            digit[digit.min(axis=2) > 175] = color
            self.assertIsNone(aid_target(image))
        for start, end in ((261, 281), (265, 270), (285, 292)):
            image = self.frame()
            image[311:324, start:end] = 0
            self.assertIsNone(aid_target(image))
        unknown = self.frame()
        unknown[311:324, 282:294] = (10, 160, 45)
        cv2.putText(unknown, "8", (283, 321), cv2.FONT_HERSHEY_SIMPLEX,
                    .39, (255, 255, 255), 1, cv2.LINE_AA)
        for image in (unknown, cv2.GaussianBlur(self.frame(), (7, 7), .95)):
            self.assertIsNotNone(aid_buttons(image))
            self.assertIsNone(aid_target(image))
