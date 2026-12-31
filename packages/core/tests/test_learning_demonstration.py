"""Tests for visual demonstrations in the in-memory queue simulator."""
import unittest
from dataclasses import replace
from unittest.mock import patch

import cv2
import numpy as np

from gui_agent.contracts import Frame, FrameRef
from gui_agent.demonstration import Demo, automate, validate
from gui_agent.environment import Simulator
from gui_agent.synthetic import POINTS, render


class DemonstrationTests(unittest.TestCase):
    def test_manual_clicks_preserve_actual_point_and_prelabel_before_and_after(self):
        d = Demo(count=(0, 3))
        self.assertFalse(d.done)
        self.assertEqual(d.steps, [])
        self.assertEqual((d.current.scene, d.current.control), ("notice", "notice.x"))
        original = d.current
        self.assertIsNone(d.click(423, 184))
        self.assertEqual(d.steps[0].before, original)
        self.assertEqual(d.steps[0].point, (423, 184))
        self.assertEqual(d.current.scene, "city")
        d.click(20, 382)
        opened, read = d.steps[1:]
        self.assertEqual((opened.after, read.before, read.after), (d.current,) * 3)
        self.assertEqual((read.point, d.current.scene, d.current.count), (None, "drawer", (0, 3)))
        d.click(248, 382)
        episode = d.finish()
        self.assertTrue(d.done)
        self.assertEqual([t.skill for t in episode.steps],
                         ["notice.close", "drawer.open", "queue.read", "drawer.close"])
        self.assertEqual(episode.steps[-1].after, d.steps[0].after)
        self.assertIsNone(validate(episode))
        with self.assertRaises(ValueError):
            d.click(20, 382)

    def test_misses_and_incomplete_steps_never_advance(self):
        d = Demo("world", False, (3, 3))
        first = d.current
        x, y, w, h = first.box
        for point in ((-1, 0), (248, 382), (x + w, y), (x, y + h), (20., 382), (True, 382)):
            with self.subTest(point=point), self.assertRaises(ValueError):
                d.click(*point)
        self.assertEqual((d.current, d.steps), (first, []))
        d.click(x, y)
        self.assertEqual(d.current.count, (3, 3))
        with self.assertRaises(ValueError):
            d.finish()
        d.click(*POINTS["drawer.collapse"])
        self.assertEqual(d.finish().steps[-1].after.scene, "world")

    def test_automatic_recording_and_original_pixels(self):
        episode = automate("world", False, (3, 5))
        self.assertEqual(len(episode.steps), 3)
        self.assertIsNone(validate(episode))
        for shot in (episode.steps[0].before, episode.steps[0].after):
            decoded = cv2.imdecode(np.frombuffer(shot.png, np.uint8), cv2.IMREAD_COLOR)
            source, _ = render("world", shot.scene == "drawer", count=(3, 5))
            np.testing.assert_array_equal(decoded, source)
            x, y, w, h = shot.box
            self.assertEqual((x + w // 2, y + h // 2), POINTS[shot.control])

    def test_styles_are_distinct_per_scene_and_reproducible(self):
        samples = {}
        for variant in range(16):
            episode = automate(variant=variant)
            for step in episode.steps:
                shot = step.before
                samples.setdefault(shot.scene, set()).add(shot.png)
        self.assertEqual({scene: len(values) for scene, values in samples.items()},
                         {"city": 16, "notice": 16, "drawer": 16})
        self.assertEqual(automate(variant=7), automate(variant=7))

    def test_replay_rejects_forged_images_labels_steps_and_coordinates(self):
        ep = automate()
        first, *others = ep.steps
        bad = [replace(first, point=None), replace(first, point=(0, 0)), replace(first, skill="transfer"),
               replace(first, before=replace(first.before, png=first.before.png + b"other")),
               replace(first, after=replace(first.after, box=(0, 0, 10, 12))),
               replace(first, after=replace(first.after, control="drawer.collapse")),
               replace(first, after=replace(first.after, scene="world"))]
        for forged in [None, replace(ep, steps=ep.steps[:-1]), replace(ep, steps=ep.steps[::-1]),
                       replace(ep, steps=ep.steps * 2), replace(ep, variant=1), replace(ep, steps=(None,)),
                       *(replace(ep, steps=(item, *others)) for item in bad)]:
            with self.assertRaises(ValueError):
                validate(forged)

    def test_invalid_scenario(self):
        for option in ({"map_kind": "file"}, {"notice": 1}, {"count": None}, {"count": [1, 2]},
                       {"count": (2, 1)}, {"count": (1, 10)}, {"count": (0, 0)},
                       {"count": (False, 1)}, {"variant": True}, {"variant": -1}, {"variant": 16}):
            with self.subTest(option=option), self.assertRaises(ValueError):
                Demo(**option)

    def test_no_image_encoded_when_evidence_is_sensitive_or_unknown(self):
        for overlay in ("auth", "delete", "payment", "account", "injection", "unknown"):
            with self.subTest(overlay=overlay):
                def blocked(env):
                    return Frame(FrameRef(env.session_id, 1), *render(overlay=overlay))

                with patch.object(Simulator, "capture", blocked), patch("cv2.imencode") as encode:
                    with self.assertRaises(ValueError):
                        Demo()
                    encode.assert_not_called()

    def test_changed_session_invalidates_an_unsubmitted_click(self):
        with patch("gui_agent.demonstration.Simulator", return_value=Simulator()) as factory:
            d = Demo(notice=False)
            env = factory.return_value
            env.session_id = "another-session"
            with patch.object(env, "send_once") as send:
                with self.assertRaises(ValueError):
                    d.click(*POINTS["drawer.expand"])
                send.assert_not_called()

    def test_failure_after_send_freezes_demo_without_recording(self):
        d = Demo()
        original = Simulator.send_once

        def lost_result(env, action):
            original(env, action)
            raise TimeoutError("private test detail")

        with patch.object(Simulator, "send_once", lost_result):
            with self.assertRaises(ValueError) as failure:
                d.click(*POINTS["notice.x"])
            self.assertNotIn("private test detail", str(failure.exception))
        self.assertEqual(d.steps, [])
        with self.assertRaises(ValueError):
            d.click(*POINTS["notice.x"])
        with self.assertRaises(ValueError):
            d.finish()
