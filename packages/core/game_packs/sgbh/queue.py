"""The v1 game policy. Only the host reserves, dispatches and resolves inputs."""
from gui_agent.contracts import Pause, Skill, State
from game_packs.sgbh.agent.perception import Perception
from game_packs.sgbh.agent.planner import CLOSE, CONTROLS, NOTICE, READ, candidate, confirm, plan, read_queue


class QueueInspection:
    controls = CONTROLS

    def __init__(self, planner=plan):
        self.plan = planner
        self.observer = Perception()

    def observe(self, port) -> State:
        frame = port.capture()
        state = self.observer.observe(frame)
        port.check()
        if state.ref != frame.ref:
            raise Pause("stale_state")
        if state.scene in ("map", "drawer"):
            if state.map_kind not in ("city", "world") or port.map_kind not in (None, state.map_kind):
                raise Pause("map_changed")
            port.map_kind = state.map_kind
        elif state.scene not in ("notice", "loading"):
            raise Pause("sensitive" if state.scene == "sensitive" else "unknown_scene")
        return state

    def stable(self, port, *, after: Skill | None = None, inspected: State | None = None) -> State:
        """Require a fresh pair. Only wait for loading or an in-flight transition."""
        first = None
        # Loading invalidates the pair, not the fact that a map plan was interrupted.
        map_seen = inspected is not None
        entry = after is None and inspected is None
        for _ in range(port.settings.max_samples_per_check):
            state = self.observe(port)
            if state.scene == "loading":
                first = None
                continue
            if entry:
                # A drawer already open on entry gets the read-only time budget.
                initial = READ if state.scene == "drawer" else NOTICE
                port.step_deadline = min(port.deadline, port.start + initial.seconds)
                port.check()
            if state.scene == "notice":
                if after or NOTICE.name in port.sent:
                    raise Pause("unexpected_notice")
                if map_seen:
                    if port.replans >= port.settings.max_replans:
                        raise Pause("replan_limit")
                    port.replans += 1
                    port.record("replanned", "notice")
                    map_seen = False
                    first, inspected = None, None
            elif state.scene in ("map", "drawer"):
                map_seen = True
            if first is not None:
                confirm(first, state)
                return state
            if after and state.scene not in after.expected:
                continue
            if inspected is not None:
                confirm(inspected, state)
            first = state
        raise Pause("unconfirmed" if after else "sample_limit")

    def execute(self, port):
        port.step_deadline = min(port.deadline, port.start + NOTICE.seconds)
        state = self.stable(port)
        inspected = None
        count = None
        while True:
            remaining = self.plan(state, inspected=inspected is not None)
            skill = remaining[0]
            rejection = port.authorize(remaining, state.scene)
            if rejection:
                return rejection
            if skill is READ:
                count = read_queue(state)
                port.record("verified" if count is not None else "blocked",
                            "consistent_count" if count is not None else "not_visible")
                inspected = state
                port.current = CLOSE.name
                port.step_deadline = min(port.deadline, port.clock() + CLOSE.seconds)
                state = self.stable(port, inspected=inspected)
                if state.scene == "notice":
                    inspected, count = None, None
                continue
            # For CLOSE, the budget already includes the two pre-send checks.
            if skill is not CLOSE:
                port.step_deadline = min(port.deadline, port.clock() + skill.seconds)
            state = port.send_and_verify(skill, candidate(skill, state),
                                         lambda: self.stable(port, after=skill))
            if skill is CLOSE:
                port.current = "queue.inspect"
                port.assert_finished()
                port.check()
                if count is None:
                    return port.finish("blocked", "not_visible")
                return port.finish("success", count=count)
            inspected = None
