"""Opt-in, synchronous offline runner. There is no live input or model path."""
from contextlib import nullcontext
import sqlite3
import time
from dataclasses import dataclass
from threading import Event
from typing import Callable

from .contracts import Action, EnvironmentError, FrameRef, InputRejected, ObservationFrame, OfflineEnvironment, Pause, Skill
from .journal import Journal
from .session import Expired
from .settings import Settings


@dataclass(frozen=True, slots=True)
class Step:
    skill_id: str
    status: str
    frame: int | None
    reason: str = ""
    control_id: str | None = None


@dataclass(frozen=True, slots=True)
class Report:
    outcome: str
    reason: str = ""
    map_kind: str | None = None
    count: tuple[int, int] | None = None
    inputs: int = 0
    replans: int = 0
    pending: bool = False
    events: tuple[Step, ...] = ()
    details: object | None = None  # Immutable result owned by the selected task.

    @property
    def goal_met(self) -> bool:
        return self.outcome == "success"


class _Run:
    def __init__(self, env: OfflineEnvironment, settings: Settings, journal: Journal,
                 stop: Event, clock: Callable[[], float], task, goal: str, guard, context):
        self._env, self.settings, self.journal = env, settings, journal
        self.kind = context.environment if context else env.kind
        self.scope = f"{self.kind}/{goal}"
        self.session = context.session_id if context else env.session_id
        self.clock, self.stop = clock, stop
        self.start = clock()
        self.deadline = self.start + settings.deadline_ms / 1000
        self.step_deadline = self.deadline
        self.task, self.guard = task, guard
        self.controls = getattr(task, "controls", {})
        self._authorized = None
        self.ref: FrameRef | None = None
        self.map_kind: str | None = None
        self.sent: set[str] = set()
        self.replans = 0
        self.pending = False
        self.ticket: str | None = None
        self.events: list[Step] = []
        self.current = goal

    def record(self, status: str, reason: str = "") -> None:
        self.events.append(Step(self.current, status, self.ref.seq if self.ref else None,
                                reason, self.controls.get(self.current)))

    def finish(self, outcome: str, reason: str = "", count=None, *, details=None) -> Report:
        if self.pending:
            outcome = "pending"
            if self.ticket:
                try:
                    with self.guard():
                        self.journal.note(self.scope, self.ticket, reason)
                except Expired:
                    pass
                except sqlite3.Error:
                    # The durable reservation still blocks any retry.
                    reason = "journal_error"
        if outcome not in ("preview", "success"):
            self.record(outcome, reason)
        return Report(outcome, reason, self.map_kind, count, len(self.sent),
                      self.replans, self.pending, tuple(self.events), details)

    def check(self) -> None:
        with self.guard():
            self._check_local()

    def _check_local(self) -> None:
        if self.clock() >= self.step_deadline:
            raise Pause("deadline")
        if self._env.session_id != self.session or self._env.kind != self.kind:
            raise Pause("session_changed")
        if self.stop.is_set():
            raise Pause("stopped")

    def capture(self) -> ObservationFrame:
        self.check()
        frame = self._env.capture()
        self.check()
        ref = frame.ref
        if (not self.session or ref.session_id != self.session or type(ref.seq) is not int
                or ref.seq < 0 or type(ref.viewport_rev) is not int or ref.viewport_rev < 0
                or (self.ref and (ref.seq <= self.ref.seq or ref.viewport_rev != self.ref.viewport_rev))):
            raise Pause("stale_frame")
        self.ref = ref
        self._authorized = None
        return frame

    def assert_finished(self):
        self._env.assert_finished()

    def authorize(self, remaining: tuple[Skill, ...], scene: str) -> Report | None:
        self._authorized = None
        self.current = remaining[0].name
        if not all(type(s) is Skill and s.free for s in remaining):
            return self.finish("blocked", "cost_not_free")
        if any(s.name not in self.settings.allowed_skills for s in remaining):
            return self.finish("not_run", "skill_disabled")
        if self.settings.mode == "shadow":
            self.record("preview", scene)
            return self.finish("preview")
        needed = sum(s.control is not None for s in remaining)
        if len(self.sent) + needed > self.settings.max_inputs:
            return self.finish("blocked", "input_limit")
        self._authorized = remaining[0]
        return None

    def send_and_verify(self, skill: Skill, action: Action, verify):
        if (self._authorized is not skill or not skill.control or self.ref is None
                or action.skill_id != skill.name or action.control_id != skill.control
                or self.controls.get(skill.name) != skill.control):
            raise Pause("wrong_control")
        self._authorized = None
        if action.ref != self.ref or skill.name in self.sent:
            raise Pause("duplicate_or_stale")
        with self.guard():
            self._check_local()
            self._dispatch(skill, action)
        post = verify()
        with self.guard():
            self._check_local()
            if post.ref != self.ref or self.ref.seq <= action.ref.seq or post.scene not in skill.expected:
                raise Pause("unconfirmed")
            self.journal.resolve(self.scope, self.ticket)
            self.pending = False
            self.record("verified", post.scene)
        return post

    def _dispatch(self, skill: Skill, action: Action):
        token = self.ticket = self.journal.reserve(self.scope, skill.name)
        if token is None:
            self.pending = True
            raise Pause("unresolved_input")
        self.pending = True
        try:
            self._check_local()
        except Pause:
            # No dispatch occurred, so this reservation alone can be released.
            self.journal.resolve(self.scope, token)
            self.pending = False
            raise
        self.sent.add(skill.name)
        self.record("attempted")
        try:
            self._env.send_once(action)
        except InputRejected:
            self.sent.remove(skill.name)
            self.journal.resolve(self.scope, token)
            self.pending = False
            raise

    def execute(self) -> Report:
        existing = self.journal.pending(self.scope)
        if existing:
            self.pending = True
            self.current, reason = existing
            return self.finish("pending", reason)
        return self.task.execute(self)


def execute(env: OfflineEnvironment, settings: Settings, goal: str, driver, journal: Journal,
            *, stop=None, clock=time.monotonic, guard=nullcontext, context=None) -> Report:
    task = _Run(env, settings, journal, stop or Event(), clock, driver, goal, guard, context)
    try:
        return task.execute()
    except Expired:
        return task.finish("handoff", "session_changed")
    except Pause as exc:
        return task.finish("handoff", str(exc))
    except sqlite3.Error:
        return task.finish("handoff", "journal_error")
    except TimeoutError:
        return task.finish("handoff", "timeout")
    except EnvironmentError:
        return task.finish("failed", "environment_mismatch")
    except Exception:
        # Adapters may include raw text in exceptions. Never expose it in reports.
        return task.finish("handoff", "adapter_error")
