"""Compatibility API for the original single-game offline entry point."""
import time
from threading import Event
from typing import Callable

from game_packs import SGBH
from gui_agent.contracts import OfflineEnvironment
from gui_agent.journal import Journal
from gui_agent.runtime import Report, Step, execute
from gui_agent.settings import Settings


def plan(*args, **kwargs):
    from .planner import plan as legacy_plan
    return legacy_plan(*args, **kwargs)


def run(env: OfflineEnvironment, settings: Settings, *, goal: str = "queue.inspect",
        stop: Event | None = None, clock: Callable[[], float] = time.monotonic,
        journal: Journal | None = None) -> Report:
    """Each call owns its state. Share a file-backed Journal for restart safety."""
    if not settings.enabled:
        return Report("disabled", "disabled")
    if settings.manifest != SGBH or goal not in SGBH.goals or goal not in settings.allowed_goals:
        return Report("not_run", "goal_disabled")
    if env.kind not in ("simulator", "replay") or settings.mode not in (env.kind, "shadow"):
        return Report("not_run", "environment_denied")
    if journal is None:
        with Journal() as local:
            return run(env, settings, goal=goal, stop=stop, clock=clock, journal=local)
    from game_packs.sgbh.queue import QueueInspection
    return execute(env, settings, goal, QueueInspection(plan), journal, stop=stop, clock=clock)
