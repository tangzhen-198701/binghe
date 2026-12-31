"""The closed skill set and goal decomposition for queue.inspect."""
from game_families.slg import confirmed_quantity, quantity
from gui_agent.contracts import Action, Pause, Skill, State


NOTICE = Skill("notice.close", "notice", "notice.x", ("map", "drawer"), cost=0)
OPEN = Skill("drawer.open", "map", "drawer.expand", ("drawer",), cost=0)
READ = Skill("queue.read", "drawer", None, ("drawer",), 8, cost=0)
CLOSE = Skill("drawer.close", "drawer", "drawer.collapse", ("map",), cost=0)
CONTROLS = {s.name: s.control for s in (NOTICE, OPEN, READ, CLOSE)}


def plan(state: State, *, inspected: bool) -> tuple[Skill, ...]:
    """Recompute dependencies from evidence, never from the previous input."""
    if state.scene == "notice":
        # Budget for a folded map. Inspect again before deciding whether to open.
        return (NOTICE, OPEN, READ, CLOSE)
    if state.scene == "map":
        return (OPEN, READ, CLOSE)
    if state.scene == "drawer":
        return (CLOSE,) if inspected else (READ, CLOSE)
    raise Pause("unsupported_scene")


def confirm(first: State, second: State) -> None:
    if (first.scene, first.map_kind) != (second.scene, second.map_kind):
        raise Pause("scene_changed")
    if (first.count, first.reason, first.row_codes) != (second.count, second.reason, second.row_codes):
        raise Pause("conflicting_evidence")
    if first.count is not None and any(confirmed_quantity(a, b) is None
                                      for a, b in zip(first.count, second.count, strict=True)):
        raise Pause("invalid_count")
    if first.point is None or second.point is None:
        raise Pause("missing_control")
    if max(abs(a - b) for a, b in zip(first.point, second.point, strict=True)) > 3:
        raise Pause("control_moved")


def candidate(skill: Skill, state: State) -> Action:
    if not skill.free:
        raise Pause("cost_not_free")
    if skill.control is None or state.scene != skill.scene or state.point is None:
        raise Pause("wrong_control")
    return Action(state.ref, skill.name, skill.control, state.point)


def read_queue(state: State) -> tuple[int, int] | None:
    if state.scene != READ.scene:
        raise Pause("wrong_scene")
    if state.count is None and state.reason == "not_visible":
        return None
    if state.count is None or state.reason:
        raise Pause("invalid_count")
    used, total = state.count
    if not quantity(total) or quantity(used, ceiling=total) is None:
        raise Pause("invalid_count")
    return state.count
