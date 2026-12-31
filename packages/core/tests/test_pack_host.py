"""Side-by-side offline compatibility and cross-generation safety."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from game_packs import SGBH, builtins_registry
from gui_agent.environment import Replay, Simulator
from gui_agent.host import OfflineHost, rotation_turn
from gui_agent.runner import run
from gui_agent.session import Scope
from gui_agent.settings import Settings
from scheduler.rotation import Rotation, rotate

A = Scope("sgbh", "a", "role")
B = replace(A, account_id="b")
ON = Settings(enabled=True, mode="simulator")
FIXTURE = Path(__file__).resolve().parents[3] / "scripts/fixtures/queue_notice.json"


class HostTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "test"
        self.registry = builtins_registry()
        self.host = OfflineHost(self.registry, self.root)

    def open(self, scope=A, settings=ON, **kwargs):
        return self.host.open(scope, "window", settings, "queue.inspect", **kwargs)

    def test_same_replay_golden_actions_and_restore(self):
        settings = replace(ON, mode="replay")
        before = run(Replay.from_file(FIXTURE), settings)
        with self.open(settings=settings, replay=FIXTURE) as session:
            result = session.run()
            self.assertEqual(result, before)
            self.assertEqual((result.outcome, result.count, result.map_kind), ("success", (2, 3), "city"))
            self.assertEqual([(s.skill_id, s.frame) for s in result.events if s.status == "attempted"],
                             [("notice.close", 2), ("drawer.open", 4), ("drawer.close", 8)])
            self.assertEqual(result.events[-1].frame, 10)
            self.assertEqual(session.run().inputs, 0)

    def test_disabled_no_load_shadow_no_files_unknown_no_input(self):
        with patch.object(self.registry, "resolve", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                self.open(settings=Settings())
        with self.open(settings=replace(ON, mode="shadow")) as session:
            result = session.run()
            self.assertEqual((result.outcome, result.inputs), ("preview", 0))
        self.assertFalse(self.root.exists())
        for params in ({"overlay": "unknown"}, {"overlay": "payment"}, {"count": None},
                       {"overlay": "auth"}, {"count": (4, 3)}, {"map_kind": "world"}):
            before = run(Simulator(**params), ON)
            with patch("game_packs.sgbh.pack.Simulator", return_value=Simulator(**params)), self.open() as session:
                result = session.run()
            self.assertEqual(result, before)
            if "overlay" in params:
                self.assertEqual((result.count, result.inputs), (None, 0))
            if "count" in params:
                self.assertIsNone(result.count)

    def test_cancel_after_input_persists_across_host_restart(self):
        original = Simulator.send_once
        def interrupt(env, action):
            original(env, action)
            stopped.set()
        stopped = Event()
        with patch.object(Simulator, "send_once", interrupt), self.open() as session:
            result = session.run(stop=stopped)
            self.assertEqual((result.pending, result.inputs), (True, 1))
        self.host = OfflineHost(self.registry, self.root)
        with self.open(B) as session:
            self.assertTrue(session.run().goal_met)
        with self.open() as session:
            result = session.run()
            self.assertEqual((result.pending, result.inputs), (True, 0))

    def test_switch_during_perception_and_late_rotation_cannot_commit(self):
        writes = []
        with self.open() as old:
            delayed = rotation_turn({"A": old}, lambda ctx, result: writes.append(ctx))
            original = Simulator.capture
            def interrupt(env):
                frame = original(env)
                old.close()
                return frame
            with patch.object(Simulator, "capture", interrupt):
                self.assertEqual(old.run().inputs, 0)
        with self.open(B) as current:
            delayed("A", Event(), 60)
            self.assertFalse(writes)
            turn = rotation_turn({"B": current}, lambda ctx, result: writes.append(ctx))
            rotate(["B"], Rotation(repeat=False, stagger=0), Event(), 1, turn, lambda *_: None)
            self.assertEqual(writes, [current.context])

    def test_wrong_result_rebound_adapter_and_duplicate_callback_are_rejected(self):
        published = Mock()
        with self.open() as old:
            previous = old.run()
        self.assertFalse(old.deliver(published, previous))
        with self.open(B) as current:
            result = current.run()
            self.assertEqual(result, previous)
            self.assertFalse(current.deliver(published, previous))
            self.assertTrue(current.deliver(published, result))
            self.assertFalse(current.deliver(published, result))
        published.assert_called_once()
        source = Simulator()
        with patch("game_packs.sgbh.pack.Simulator", return_value=source), self.open() as session:
            source.session_id = "rebound"
            self.assertEqual(session.run().reason, "session_changed")

    def test_stale_frame_and_switch_after_send_stay_unconfirmed(self):
        original = Simulator.capture
        def stale(env):
            frame = original(env)
            return replace(frame, ref=replace(frame.ref, session_id="previous"))
        with patch.object(Simulator, "capture", stale), self.open() as session:
            result = session.run()
            self.assertEqual((result.reason, result.inputs), ("stale_frame", 0))
        def revoked(env):
            frame = original(env)
            if frame.ref.seq == 3:
                current.close()
            return frame
        with patch.object(Simulator, "capture", revoked), self.open() as current:
            result = current.run()
            self.assertEqual((result.pending, result.inputs), (True, 1))
        with self.open() as restarted:
            self.assertTrue(restarted.run().pending)

    def test_second_pack_opposite_rule_same_frame_and_goal(self):
        spec = replace(SGBH, game_id="test", skills=())
        class ReadOnly:
            manifest = spec
            def environment(self, replay=None):
                return Simulator(overlay="notice")
            def create_task(self, goal):
                return self
            def execute(self, port):
                self.ref = port.capture().ref
                return port.finish("blocked", "do_not_close")
        self.registry.register(spec, ReadOnly)
        scope = replace(A, game_id="test")
        with self.assertRaises(ValueError):
            self.open(scope)
        settings = Settings.for_pack(spec, enabled=True, mode="simulator")
        with self.open(scope, settings) as session:
            result = session.run()
            self.assertEqual((result.inputs, result.reason), (0, "do_not_close"))
        with self.open() as session:
            self.assertTrue(session.run().goal_met)

    def test_invalid_task_does_not_open_profile_or_orphan_target(self):
        with patch("game_packs.sgbh.pack.ThreeKingdoms.create_task", return_value=object()):
            with self.assertRaisesRegex(ValueError, "invalid_task"):
                self.open()
        self.assertFalse(self.root.exists())
        with self.open() as again:
            self.assertTrue(again.run().goal_met)

    def test_pure_observer_receives_only_image_and_reader(self):
        from gui_agent.synthetic import render
        from game_packs.sgbh.tasks.daily.daily import Daily
        pack = self.registry.resolve("sgbh")
        pixels, labels = render(overlay="payment")
        reader = Mock()
        reader.labels.return_value = labels
        with patch.object(Daily, "frame", side_effect=AssertionError) as frame, \
                patch.object(Daily, "_click", side_effect=AssertionError) as click, \
                patch.object(Daily, "tap", side_effect=AssertionError) as tap, \
                patch.object(Simulator, "send_once", side_effect=AssertionError) as send:
            observation = pack.observe_image(pixels, reader)
            self.assertIn(observation.reason, {"risk", "paid"})
            self.assertIsNone(observation.hint)
            for forbidden in (frame, click, tap, send):
                forbidden.assert_not_called()
