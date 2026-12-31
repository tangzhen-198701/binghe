"""Bounded read-only observations. Retrying never replays a gesture."""
from dataclasses import dataclass
from time import monotonic
from operator import eq

from infrastructure.frame_diagnostics import failure


@dataclass(frozen=True)
class Observation:
    image: object
    value: object
    history: tuple
    elapsed_ms: int


def frame_id(image):
    metadata = getattr(image, "metadata", {})
    return metadata.get("frame_id") if isinstance(metadata, dict) else None


def fresh_after(previous, current):
    """Legacy adapters have no serial. Numbered captures must advance."""
    previous_id = frame_id(previous)
    return previous_id is None or (frame_id(current) or 0) > previous_id


def observe(capture, read, *, attempts, interval=.35, matches=2, initial=None,
            ready=bool, defer=None, describe=None, timeout=None, stop=None, first_delay=0, same=eq):
    """capture(delay) must fetch a new frame. Compare page signals, never whole screenshots."""
    if not 1 <= matches <= attempts or min(interval, first_delay) < 0:
        raise ValueError("invalid sampling policy")
    started = monotonic()
    previous = None
    consecutive = 0
    history = []
    image = initial
    last_frame = None
    for i in range(attempts):
        delay = interval if i else first_delay
        if stop is not None and stop.is_set() is True:
            raise InterruptedError
        if timeout is not None and monotonic()-started+delay >= timeout:
            break
        if i or image is None:
            image = capture(delay)
        if stop is not None and stop.is_set() is True:
            raise InterruptedError
        if timeout is not None and monotonic()-started >= timeout:
            break
        if not fresh_after(last_frame, image):
            history.append("重复帧")
            continue
        last_frame = image
        value = read(image)
        valid = ready(value)
        history.append(describe(value) if describe else ("命中" if valid else "未就绪"))
        if timeout is not None and monotonic()-started >= timeout:
            break
        if valid:
            consecutive = consecutive+1 if consecutive and same(value, previous) else 1
            if consecutive >= matches and (not defer or not defer(value) or i+1 == attempts):
                return Observation(image, value, tuple(history), round((monotonic()-started)*1000))
        else:
            consecutive = 0
        previous = value
    return Observation(image, None, tuple(history), round((monotonic()-started)*1000))


def task_capture(task):
    def capture(delay):
        if delay and task.stop.wait(delay):
            raise InterruptedError
        return task.frame()
    return capture


def stable_task(task, read, tries=5, *, label=None, same=eq):
    result = observe(task_capture(task), read, attempts=tries, first_delay=.35,
                     stop=task.stop, timeout=12, same=same)
    if result.value is None and label:
        reason = "页面状态不稳定" if "命中" in result.history else "未识别目标控件"
        failure(task.log, label, result.image, reason, result.history, result.elapsed_ms)
    return result.value


def verify_once(capture, read, expected, delay=0, *, previous=None):
    """Final check before input. A mismatch must not seek another matching frame."""
    if expected is None:
        return False
    image = capture(delay)
    return fresh_after(previous, image) and read(image) == expected


def submit_once(journal, kind, send, *, quantity=1):
    """Leave the intent pending on exceptions or ambiguous outcomes. Never retry input."""
    if journal.has_pending(kind):
        return None
    entry = journal.record(kind, quantity)
    send()
    return entry
