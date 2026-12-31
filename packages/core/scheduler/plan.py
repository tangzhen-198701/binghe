"""Visit one ordered plan on its owning worker. Never retry a submitted step."""


def plan_steps(plan, stop, events, *, dry, continue_after_plan, number, before_step):
    """Emit progress before each step. The game owns execution and recovery."""
    for i, (name, items) in enumerate(plan, 1):
        if stop.is_set():
            raise InterruptedError
        later = i < len(plan) or continue_after_plan
        events.put((name, "预览中" if dry else "执行中"))
        events.put(f"[{i}/{len(plan)}] {name}" + (" · " + "、".join(items) if items else ""))
        if before_step is not None:
            before_step(number, name)
        yield i, name, items, later
