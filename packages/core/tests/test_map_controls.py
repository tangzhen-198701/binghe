import unittest
from pathlib import Path

import cv2
import numpy as np

from game_packs.sgbh.vision.map_controls import exit_point, report_point, town_point
from game_packs.sgbh.tasks.report.quest import reference


class MapControlsTest(unittest.TestCase):
    def test_world_distance_badge_over_tower_requires_lit_base_and_badge(self):
        frame = reference("raid34").copy()
        cv2.circle(frame, (405, 777), 23, (255, 255, 255), -1)
        cv2.circle(frame, (405, 777), 20, (63, 104, 165), -1)
        cv2.putText(frame, "16", (395, 780), cv2.FONT_HERSHEY_SIMPLEX, .5, (255,255,255), 2)
        self.assertEqual(town_point(frame), (410, 820))
        self.assertIsNone(town_point(frame // 2))
        frame[802:838, 384:436] = 0
        self.assertIsNone(town_point(frame))

    def test_region_map_has_a_different_tower_and_no_report(self):
        # The regional map's tower is higher and the caption differs from raid34.
        source = Path(__file__).resolve().parents[1] / "game_packs/sgbh/assets" / "region_town.png"
        tower = cv2.imdecode(np.fromfile(source, np.uint8), 1)
        image = np.full_like(reference("raid34"), (225, 200, 176))
        image[762:826, 386:438] = tower
        native = cv2.resize(image, (720, 1280))
        for frame in (image, cv2.resize(native, (476, 846), interpolation=cv2.INTER_LANCZOS4)):
            self.assertEqual(town_point(frame), (412, 794))
            self.assertIsNone(exit_point(frame))
            self.assertIsNone(report_point(frame))
        image[762:793, 386:438] = 0
        self.assertIsNone(town_point(image))

    def test_town_and_exit_are_mutually_exclusive(self):
        for name, inside in (("raid35", True), ("raid34", False), ("raidqueue", False)):
            frame = np.roll(reference(name), -5, axis=0)
            self.assertEqual(report_point(frame), (32, 686))
            self.assertEqual(bool(town_point(frame)), not inside)
            self.assertEqual(bool(exit_point(frame)), inside)

    def test_dim_overlays_and_wrong_screens_are_not_controls(self):
        for frame in (reference("raid35") * .8, reference("raid34") * .8,
                      reference("raid7"), reference("raidwelcome")):
            for locate in (town_point, exit_point, report_point):
                self.assertIsNone(locate(frame.astype(np.uint8)))
        self.assertIsNone(report_point(np.roll(reference("raid35"), 20, axis=0)))
        self.assertIsNone(town_point(np.roll(reference("raid34"), -235, axis=1)))
