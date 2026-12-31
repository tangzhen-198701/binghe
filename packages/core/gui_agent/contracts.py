"""Small values shared by the local observer, planner and offline adapters."""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np


class EnvironmentError(RuntimeError):
    """The offline environment cannot prove or perform this transition."""


class InputRejected(EnvironmentError):
    """The environment guarantees the input was rejected before dispatch."""


class Pause(Exception):
    """A fixed reason code, never UI content."""


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    scene: str
    control: str | None
    expected: tuple[str, ...]
    seconds: int = 5
    cost: int | None = None

    @property
    def free(self):
        return type(self.cost) is int and self.cost == 0


@dataclass(frozen=True, slots=True)
class FrameRef:
    session_id: str
    seq: int
    viewport_rev: int = 0


@dataclass(frozen=True, slots=True, eq=False)
class Frame:
    ref: FrameRef
    pixels: "np.ndarray" = field(repr=False)
    labels: tuple[tuple[str, int, int], ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class State:
    ref: FrameRef
    scene: str
    map_kind: str | None = None
    point: tuple[int, int] | None = None
    count: tuple[int, int] | None = None
    reason: str = ""
    row_codes: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Action:
    ref: FrameRef
    skill_id: str
    control_id: str
    point: tuple[int, int]


class ObservationFrame(Protocol):
    """Pixel and structured sources share identity, never fallback data."""

    @property
    def ref(self) -> FrameRef: ...


class OfflineEnvironment(Protocol):
    kind: str
    session_id: str

    def capture(self) -> ObservationFrame: ...
    def send_once(self, action: Action) -> None: ...
    def assert_finished(self) -> None: ...
