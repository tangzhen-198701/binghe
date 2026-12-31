"""The simulator and replay accept only a fresh click on a visible control."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import ANY

import numpy as np

from gui_agent.contracts import Action, EnvironmentError, FrameRef
from gui_agent.environment import Replay, Simulator
from gui_agent.synthetic import POINTS, render


FIXTURE = Path(__file__).resolve().parents[3] / "scripts" / "fixtures" / "queue_notice.json"


def replay(*stages):
    return Replay.from_dict({"version": 1, "stages": list(stages)})


def click(ref, skill="drawer.open", control="drawer.expand"):
    return Action(ref, skill, control, POINTS[control])


class OfflineEnvironmentTest(unittest.TestCase):
    def assert_picture(self, frame, **kwargs):
        pixels, labels = render(**kwargs)
        self.assertTrue(np.array_equal(frame.pixels, pixels))
        self.assertEqual(frame.labels, labels)

    def test_simulator_preserves_map_and_panel_contents(self):
        rows = ("出征中", "空闲中", "点击解锁")
        env = Simulator("world", overlay="notice", rows=rows)
        self.assertEqual(env.kind, "simulator")
        first = env.capture()
        self.assert_picture(first, map_kind="world", overlay="notice", rows=rows)
        with self.assertRaises(EnvironmentError):
            env.send_once(click(first.ref))
        env.send_once(click(first.ref, "notice.close", "notice.x"))
        second = env.capture()
        self.assert_picture(second, map_kind="world", rows=rows)
        env.send_once(click(second.ref))
        for _ in range(4):
            opened = env.capture()
            self.assert_picture(opened, map_kind="world", drawer=True, rows=rows)
        env.send_once(click(opened.ref, "drawer.close", "drawer.collapse"))
        self.assert_picture(env.capture(), map_kind="world", rows=rows)
        env.assert_finished()

    def test_invalid_clicks_do_not_advance_or_consume_valid_frame(self):
        for env in (Simulator(), replay({"expect": "drawer.open"}, {"drawer": True})):
            with self.subTest(kind=env.kind):
                with self.assertRaises(EnvironmentError):
                    env.send_once(click(FrameRef(env.session_id, 0)))
                old = env.capture()
                current = env.capture()
                good = click(current.ref)
                for bad in (click(old.ref), click(Simulator().capture().ref),
                            click(replace(current.ref, viewport_rev=1)),
                            click(replace(current.ref, session_id=ANY)),
                            replace(good, skill_id="notice.close"),
                            replace(good, skill_id=ANY),
                            replace(good, control_id="notice.x"),
                            replace(good, control_id=ANY),
                            replace(good, point=(21, 382)),
                            replace(good, point=(20.0, 382))):
                    with self.assertRaises(EnvironmentError):
                        env.send_once(bad)
                env.send_once(good)
                with self.assertRaises(EnvironmentError):
                    env.send_once(good)
                opened = env.capture()
                self.assertEqual(opened.ref, FrameRef(env.session_id, 3))
                self.assert_picture(opened, drawer=True)
                with self.assertRaises(EnvironmentError):
                    env.send_once(click(opened.ref))
                env.assert_finished()

    def test_no_click_under_mask(self):
        for overlay in ("payment", "account", "delete", "auth", "injection", "loading", "unknown"):
            with self.subTest(overlay=overlay):
                env = Simulator(overlay=overlay)
                frame = env.capture()
                for action in (click(frame.ref), click(frame.ref, "notice.close", "notice.x")):
                    with self.assertRaises(EnvironmentError):
                        env.send_once(action)

    def test_fixture_requires_all_actions_and_terminal_captures(self):
        env = Replay.from_file(FIXTURE)
        self.assertEqual(env.kind, "replay")
        for seq in range(1, 11):
            with self.assertRaises(EnvironmentError):
                env.assert_finished()
            frame = env.capture()
            self.assertEqual(frame.ref, FrameRef(env.session_id, seq))
            self.assert_picture(frame, overlay="notice" if seq <= 2 else "none",
                                drawer=5 <= seq <= 8)
            if seq == 2:
                env.send_once(click(frame.ref, "notice.close", "notice.x"))
            elif seq == 4:
                env.send_once(click(frame.ref))
            elif seq == 8:
                env.send_once(click(frame.ref, "drawer.close", "drawer.collapse"))
        env.assert_finished()
        with self.assertRaises(EnvironmentError):
            env.capture()

    def test_automatic_change_and_exact_click_timing(self):
        env = replay({"captures": 1}, {"overlay": "notice", "captures": 2, "expect": "notice.close"},
                     {"drawer": True, "count": [4, 3], "captures": 1},
                     {"drawer": True, "count": None})
        with self.assertRaises(EnvironmentError):
            env.send_once(click(env.capture().ref))
        first = env.capture()
        self.assert_picture(first, overlay="notice")
        with self.assertRaises(EnvironmentError):
            env.send_once(click(first.ref, "notice.close", "notice.x"))
        second = env.capture()
        with self.assertRaises(EnvironmentError):
            env.capture()
        env.send_once(click(second.ref, "notice.close", "notice.x"))
        self.assert_picture(env.capture(), drawer=True, count=(4, 3))
        self.assert_picture(env.capture(), drawer=True, count=None)
        env.assert_finished()

    def test_only_bounded_synthetic_stages(self):
        for bad in ({}, {"version": True, "stages": [{}]}, {"version": 1, "stages": []},
                    {"version": 1, "stages": [{}], "path": "x"}):
            with self.assertRaises(ValueError):
                Replay.from_dict(bad)
        for stage in ({}, {"captures": 0}, {"captures": True}, {"captures": 100000},
                      {"expect": "drawer.close"}, {"expect": "execute"},
                      {"overlay": "payment", "expect": "drawer.open"}):
            with self.assertRaises(ValueError):
                replay(stage, {})
        for stage in (None, {"expect": "drawer.open"}, {"image": "x"}, {"overlay": "text"},
                      {"map_kind": ANY}, {"overlay": ANY}, {"rows": [ANY]},
                      {"drawer": 1}, {"map_kind": []}, {"count": [True, 2]}, {"count": [100, 2]},
                      {"rows": ["出征中"] * 9}, {"rows": ["chat"]}, {"captures": None}):
            with self.assertRaises(ValueError):
                replay(stage)

    def test_reject_malformed_file_and_oversize_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "offline.json"
            for raw in (b'{"version":1,"version":1,"stages":[{}]}', b'\xff',
                        b'{"version":1,"stages":[{}]}' + b' ' * 65536):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    Replay.from_file(path)
