"""Offline trajectories. Never import desktop or device entry points."""
import tempfile
import unittest
from pathlib import Path
from threading import Event

from gui_agent.contracts import Action, Frame, FrameRef
from gui_agent.environment import Replay, Simulator
from gui_agent.journal import Journal
from gui_agent.runner import run
from gui_agent.settings import Settings


class AgentLoopTest(unittest.TestCase):
    def test_only_explicit_zero_cost_skills_may_run(self):
        from dataclasses import replace
        from unittest.mock import patch
        from gui_agent.planner import OPEN, READ, CLOSE
        for cost in (None, False, -1, 1, "0"):
            env = Recorder(Simulator())
            with patch("gui_agent.runner.plan", return_value=(OPEN, READ, replace(CLOSE, cost=cost))):
                result = run(env, ON)
            self.assertEqual((result.reason, env.sent), ("cost_not_free", []))

    def test_simulator_closes_notice_reads_and_restores_map(self):
        env = Simulator(overlay="notice")
        result = run(env, Settings(enabled=True, mode="simulator"))
        self.assertEqual(result.outcome, "success")
        self.assertEqual(result.count, (2, 3))
        self.assertEqual(result.inputs, 3)
        self.assertFalse(result.pending)
        self.assertEqual([e.skill_id for e in result.events if e.status == "verified"],
                         ["notice.close", "drawer.open", "queue.read", "drawer.close"])

    def test_disabled_does_not_observe(self):
        result = run(None, Settings())
        self.assertEqual((result.outcome, result.inputs), ("disabled", 0))

    def test_normal_and_boundaries(self):
        for kind, drawer, count in (("city", False, (0, 3)), ("world", False, (3, 3)),
                                    ("world", True, (1, 2)), ("city", True, (2, 3))):
            with self.subTest(kind=kind, drawer=drawer, count=count):
                env = Recorder(Simulator(kind, drawer, count=count))
                result = run(env, ON)
                self.assertTrue(result.goal_met)
                self.assertEqual((result.map_kind, result.count), (kind, count))
                self.assertEqual(env.sent, (["drawer.open"] if not drawer else []) + ["drawer.close"])
        env = Recorder(Simulator(drawer=True, count=(1, 2), rows=("出征中", "空闲中", "点击解锁")))
        self.assertEqual(run(env, ON).count, (1, 2))
        self.assertEqual(env.sent, ["drawer.close"])

    def test_invalid_or_conflicting_counts_do_not_complete(self):
        for count in ((4, 3), (0, 0)):
            with self.subTest(count=count):
                env = Recorder(Simulator(drawer=True, count=count))
                result = run(env, ON)
                self.assertFalse(result.goal_met)
                self.assertIsNone(result.count)
                self.assertEqual(env.sent, [])
        for changed_after in (1, 2, 3):
            env = replay({"drawer": True, "captures": changed_after},
                         {"drawer": True, "count": [1, 3]})
            result = run(env, REPLAY)
            self.assertFalse(result.goal_met)
            self.assertEqual(env.sent, [])

    def test_not_visible_closes_without_claiming_success(self):
        env = Recorder(Simulator(count=None))
        result = run(env, ON)
        self.assertEqual((result.outcome, result.reason, result.count), ("blocked", "not_visible", None))
        self.assertFalse(result.pending)
        self.assertEqual(env.sent, ["drawer.open", "drawer.close"])

    def test_delayed_notice_invalidates_open_and_replans(self):
        env = replay({"captures": 1}, {"overlay": "notice", "captures": 2, "expect": "notice.close"},
                     {"captures": 2, "expect": "drawer.open"},
                     {"drawer": True, "captures": 4, "expect": "drawer.close"}, {"captures": 2})
        result = run(env, REPLAY)
        self.assertTrue(result.goal_met, result)
        self.assertEqual(result.replans, 1)
        self.assertEqual(env.sent, ["notice.close", "drawer.open", "drawer.close"])

    def test_loading_does_not_reset_notice_replan_budget(self):
        for limit in (0, 1):
            env = replay({"captures": 1}, {"captures": 1, "overlay": "loading"},
                         {"overlay": "notice", "captures": 2, "expect": "notice.close"},
                         {"expect": "drawer.open"}, {"drawer": True, "expect": "drawer.close"}, {})
            result = run(env, Settings(enabled=True, mode="replay", max_replans=limit))
            with self.subTest(limit=limit):
                self.assertEqual((result.goal_met, result.replans, result.inputs), (bool(limit), limit, limit*3))
                if not limit:
                    self.assertEqual(result.reason, "replan_limit")

    def test_map_baseline_not_overwritten_after_interrupt(self):
        env = replay({"captures": 1}, {"overlay": "notice", "expect": "notice.close"},
                     {"map_kind": "world"})
        result = run(env, REPLAY)
        self.assertFalse(result.goal_met)
        self.assertEqual(env.sent, ["notice.close"])
        self.assertTrue(result.pending)

    def test_immediate_handoff_on_risk_before_or_during_check(self):
        for overlay in ("unknown", "payment", "auth", "account", "delete", "injection"):
            for first in (True, False):
                with self.subTest(overlay=overlay, first=first):
                    env = replay(*([] if first else [{"captures": 1}]), {"overlay": overlay})
                    result = run(env, REPLAY)
                    self.assertEqual((result.outcome, env.sent), ("handoff", []))
                    self.assertNotIn("验证码", repr(result))

    def test_repeated_notice_never_reclosed(self):
        env = replay({"overlay": "notice", "expect": "notice.close"}, {"overlay": "notice"})
        self.assertTrue(run(env, REPLAY).pending)
        self.assertEqual(env.sent, ["notice.close"])

    def test_notice_after_read_discards_old_reading(self):
        env = replay({"drawer": True, "captures": 2}, {"overlay": "notice", "expect": "notice.close"},
                     {"drawer": True, "count": [0, 2], "expect": "drawer.close"}, {})
        result = run(env, REPLAY)
        self.assertEqual((result.count, result.replans, env.sent), ((0, 2), 1, ["notice.close", "drawer.close"]))

    def test_changed_row_evidence_same_ratio_requires_new_decision(self):
        env = replay({"drawer": True, "rows": ["出征中", "空闲中", "点击解锁"], "captures": 1},
                     {"drawer": True, "rows": ["空闲中", "出征中", "点击解锁"]})
        result = run(env, REPLAY)
        self.assertEqual((result.reason, env.sent), ("conflicting_evidence", []))

    def test_read_deadline_and_total_deadline(self):
        for seconds, done in ((7, True), (8, False)):
            env = Recorder(Simulator(drawer=True))
            result = run(env, ON, clock=lambda: seconds if env.captures >= 2 else 0)
            self.assertEqual(result.goal_met, done)
        env = Recorder(Simulator(drawer=True))
        result = run(env, Settings(enabled=True, mode="simulator", deadline_ms=500),
                     clock=lambda: .5 if env.captures >= 2 else 0)
        self.assertEqual((result.reason, env.sent), ("deadline", []))

    def test_loading_waits_but_samples_are_bounded(self):
        env = replay({"overlay": "loading", "captures": 2}, {"expect": "drawer.open"},
                     {"drawer": True, "expect": "drawer.close"}, {})
        self.assertTrue(run(env, REPLAY).goal_met)
        env = Recorder(Simulator(overlay="loading"))
        self.assertEqual(run(env, ON).outcome, "handoff")
        self.assertEqual((env.captures, env.sent), (4, []))

    def test_changed_map_or_new_mask_before_close_blocks_target(self):
        for changed in ({"map_kind": "world", "drawer": True}, {"overlay": "payment"}, {"overlay": "unknown"}):
            env = replay({"expect": "drawer.open"}, {"drawer": True, "captures": 3}, changed)
            result = run(env, REPLAY)
            self.assertEqual((result.outcome, result.count, env.sent), ("handoff", None, ["drawer.open"]))

    def test_bad_frame_identity(self):
        for change in ("stale", "backwards", "session", "viewport"):
            with self.subTest(change=change):
                class BadRef(Recorder):
                    def capture(self):
                        f = super().capture()
                        if self.captures == 1:
                            self.first = f.ref
                            return f
                        ref = {"stale": self.first, "backwards": FrameRef(self.session_id, self.first.seq - 1),
                               "session": FrameRef("other", f.ref.seq), "viewport": FrameRef(self.session_id, f.ref.seq, 1)}[change]
                        return Frame(ref, f.pixels, f.labels)
                env = BadRef(Simulator())
                self.assertEqual(run(env, ON).outcome, "handoff")
                self.assertEqual(env.sent, [])

    def test_timeout_reopen_no_resend(self):
        class LostReply(Recorder):
            def send_once(self, action):
                super().send_once(action)
                raise TimeoutError("private detail")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            with Journal(path) as journal:
                env = LostReply(Simulator())
                result = run(env, ON, journal=journal)
                self.assertEqual((result.outcome, result.pending, env.sent), ("pending", True, ["drawer.open"]))
                self.assertNotIn("private detail", repr(result))
            with Journal(path) as journal:
                env = Recorder(Simulator())
                blocked = run(env, ON, journal=journal)
                self.assertTrue(blocked.pending)
                self.assertEqual((env.sent, env.captures), ([], 0))
                self.assertEqual((blocked.events[-1].skill_id, blocked.reason), ("drawer.open", "timeout"))

    def test_unconfirmed_collapse_or_wrong_map_after_close(self):
        for final in ({"drawer": True}, {"map_kind": "world"}, {"overlay": "unknown"}):
            env = replay({"drawer": True, "expect": "drawer.close"}, final)
            result = run(env, REPLAY)
            self.assertEqual((result.pending, result.count, env.sent), (True, None, ["drawer.close"]))

    def test_stop_and_deadline_before_send_or_after(self):
        for n in (0, 2, 3):
            stopped = Event()
            if not n:
                stopped.set()
            class Stopped(Recorder):
                def capture(self):
                    frame = super().capture()
                    if self.captures == n:
                        stopped.set()
                    return frame
            env = Stopped(Simulator())
            result = run(env, ON, stop=stopped)
            self.assertEqual(result.pending, n == 3)
            self.assertEqual(env.sent, ["drawer.open"] if n == 3 else [])
            self.assertEqual(env.captures, n)
        env = Recorder(Simulator())
        result = run(env, ON, clock=lambda: 6.0 if env.captures >= 2 else 0.0)
        self.assertEqual((result.reason, env.sent), ("deadline", []))

    def test_previews_and_limits(self):
        env = Recorder(Simulator(overlay="notice"))
        result = run(env, Settings(enabled=True, mode="shadow"))
        self.assertEqual((result.outcome, result.events[-1].skill_id, env.sent), ("preview", "notice.close", []))
        for args in ({"goal": "transfer"}, {"settings": REPLAY},
                     {"settings": Settings(enabled=True, mode="simulator", allowed_skills=("drawer.open",))},
                     {"settings": Settings(enabled=True, mode="simulator", max_inputs=1)}):
            env = Recorder(Simulator())
            result = run(env, **{"settings": ON, **args})
            self.assertFalse(result.goal_met)
            self.assertEqual(env.sent, [])
        env = replay({"captures": 1}, {"overlay": "notice"})
        result = run(env, Settings(enabled=True, mode="replay", max_replans=0))
        self.assertFalse(result.goal_met)
        self.assertEqual(env.sent, [])


    def test_stop_during_reservation_releases_only_unsent_input(self):
        stop = Event()
        env = Recorder(Simulator())
        with Journal() as journal:
            def clock():
                if journal.pending("simulator/queue.inspect"):
                    stop.set()
                return 0.

            stopped = run(env, ON, stop=stop, clock=clock, journal=journal)
            self.assertEqual((stopped.reason, stopped.inputs, stopped.pending), ("stopped", 0, False))
            self.assertEqual(env.sent, [])
            self.assertTrue(run(env, ON, journal=journal).goal_met)

    def test_notice_requires_budget_for_obscured_map(self):
        for limits in ({"max_inputs": 2}, {"allowed_skills": ("notice.close", "queue.read", "drawer.close")}):
            env = Recorder(Simulator(overlay="notice"))
            result = run(env, Settings(enabled=True, mode="simulator", **limits))
            self.assertFalse(result.goal_met)
            self.assertEqual(env.sent, [])

    def test_loading_discards_candidate_and_requires_two_new_frames(self):
        env = replay({"captures": 1}, {"overlay": "loading", "captures": 1},
                     {"expect": "drawer.open", "captures": 2}, {"drawer": True, "captures": 1},
                     {"overlay": "loading", "captures": 1},
                     {"drawer": True, "expect": "drawer.close", "captures": 4}, {})
        result = run(env, REPLAY)
        self.assertTrue(result.goal_met, result)
        self.assertEqual([e.frame for e in result.events if e.status == "attempted"], [4, 10])

    def test_replay_rejects_early_click_without_reserving_forever(self):
        with Journal() as journal:
            result = run(replay({"captures": 3, "expect": "drawer.open"}, {}), REPLAY, journal=journal)
            self.assertEqual((result.outcome, result.pending, result.inputs), ("failed", False, 0))
            self.assertFalse(journal.pending("replay/queue.inspect"))

    def test_pending_journal_ownership_and_active_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "local.db"
            scope = "replay/queue.inspect"
            with Journal(path) as first, Journal(path) as second:
                ticket = first.reserve(scope, "drawer.open")
                self.assertIsNotNone(ticket)
                self.assertIsNone(second.reserve(scope, "drawer.close"))
                result = run(replay({}), REPLAY, journal=second)
                self.assertEqual((result.pending, result.inputs, result.reason), (True, 0, "unresolved_input"))
                first.resolve(scope, ticket)
                self.assertFalse(second.pending(scope))


ON = Settings(enabled=True, mode="simulator")
REPLAY = Settings(enabled=True, mode="replay")


class Recorder:
    def __init__(self, env):
        self.env = env
        self.session_id = env.session_id
        self.kind = env.kind
        self.captures = 0
        self.sent = []

    def capture(self):
        self.captures += 1
        return self.env.capture()

    def send_once(self, action: Action):
        self.sent.append(action.skill_id)
        self.env.send_once(action)

    def assert_finished(self):
        self.env.assert_finished()


def replay(*stages):
    return Recorder(Replay.from_dict({"version": 1, "stages": list(stages)}))
