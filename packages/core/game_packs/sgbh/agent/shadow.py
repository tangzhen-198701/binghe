"""Single-use, offline evaluation of untrusted model replies. No inference here."""
import math
from dataclasses import dataclass, field
from threading import Lock

from gui_agent.contracts import FrameRef
from .extensions import ModelView, Suggestion, parse_suggestion


@dataclass(frozen=True, slots=True)
class ShadowRequest:
    view: ModelView
    ref: FrameRef
    deadline: float
    _consumed: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)

    def consume(self, response: bytes | None, *, current: FrameRef, now: float) -> Suggestion | None:
        """Pass None on timeout. Even invalid replies consume the request."""
        if not self._consumed.acquire(blocking=False):
            return None
        if response is None or current != self.ref:
            return None
        if not math.isfinite(now) or not math.isfinite(self.deadline) or now >= self.deadline:
            return None
        try:
            return parse_suggestion(response, self.view)
        except ValueError:
            return None
