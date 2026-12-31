"""Local synthetic screens only. A replay contains data, never code or image paths."""
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from . import synthetic
from gui_agent.contracts import Action, EnvironmentError, Frame, FrameRef, InputRejected
from gui_agent.settings import strict_json


_CONTROLS = {
    "notice.close": "notice.x",
    "drawer.open": "drawer.expand",
    "drawer.close": "drawer.collapse",
}
_OVERLAYS = ("none", "notice", "payment", "auth", "account", "delete", "unknown", "injection", "loading")
_MAX_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class _Screen:
    map_kind: str = "city"
    drawer: bool = False
    overlay: str = "none"
    count: tuple[int, int] | None = (2, 3)
    rows: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (type(self.map_kind) is not str or self.map_kind not in ("city", "world")
                or type(self.overlay) is not str or self.overlay not in _OVERLAYS
                or type(self.drawer) is not bool):
            raise ValueError("invalid synthetic screen")
        # Permit e.g. 4/3 so the agent can be tested against contradictory evidence.
        if self.count is not None and (
            type(self.count) is not tuple or len(self.count) != 2
            or any(type(n) is not int or not 0 <= n <= 99 for n in self.count)
        ):
            raise ValueError("invalid synthetic counts")
        if (type(self.rows) is not tuple or len(self.rows) > synthetic.MAX_ROWS
                or any(type(row) is not str or row not in synthetic.ROW_STATUS for row in self.rows)):
            raise ValueError("invalid synthetic rows")

    @property
    def visible_skill(self) -> str | None:
        if self.overlay == "notice":
            return "notice.close"
        if self.overlay != "none":
            return None
        return "drawer.close" if self.drawer else "drawer.open"


class _Session:
    def __init__(self) -> None:
        self.session_id = uuid4().hex
        self._seq = 0
        self._last: FrameRef | None = None
        self._bound = False

    def bind(self, session_id: str) -> None:
        if self._bound or self._seq or not session_id:
            raise ValueError("environment_already_used")
        self._bound = True
        self.session_id = session_id

    def _read(self, screen: _Screen) -> Frame:
        pixels, labels = synthetic.render(screen.map_kind, screen.drawer, screen.overlay,
                                          screen.count, rows=screen.rows)
        self._seq += 1
        self._last = FrameRef(self.session_id, self._seq)
        return Frame(self._last, pixels, labels)

    def _consume(self, action: Action, screen: _Screen) -> None:
        skill = screen.visible_skill
        if skill is None or self._last is None:
            raise InputRejected("no available control")
        control = _CONTROLS[skill]
        if (type(action) is not Action or type(action.ref) is not FrameRef
                or type(action.ref.session_id) is not str
                or type(action.ref.seq) is not int or type(action.ref.viewport_rev) is not int
                or type(action.skill_id) is not str or type(action.control_id) is not str
                or type(action.point) is not tuple or any(type(n) is not int for n in action.point)
                or action != Action(self._last, skill, control, synthetic.POINTS[control])):
            raise InputRejected("stale frame or wrong action")
        self._last = None


class Simulator(_Session):
    """Only accepted inputs change the scene. Re-observation is always possible."""

    kind = "simulator"

    def __init__(self, map_kind: str = "city", drawer: bool = False, overlay: str = "none",
                 count: tuple[int, int] | None = (2, 3), *, rows: tuple[str, ...] = ()) -> None:
        super().__init__()
        self._screen = _Screen(map_kind, drawer, overlay, count, rows)

    def capture(self) -> Frame:
        return self._read(self._screen)

    def send_once(self, action: Action) -> None:
        self._consume(action, self._screen)
        if action.skill_id == "notice.close":
            self._screen = replace(self._screen, overlay="none")
        else:
            self._screen = replace(self._screen, drawer=action.skill_id == "drawer.open")

    def assert_finished(self) -> None:
        """The simulator has no scripted sequence to consume."""


@dataclass(frozen=True, slots=True)
class _Stage:
    screen: _Screen
    captures: int | None
    expect: str | None

    @classmethod
    def parse(cls, data: object, *, final: bool) -> "_Stage":
        fields = {"map_kind", "drawer", "overlay", "count", "rows", "captures", "expect"}
        if type(data) is not dict or data.keys() - fields:
            raise ValueError("invalid replay stage")
        count, rows = data.get("count", [2, 3]), data.get("rows", [])
        if (count is not None and type(count) is not list) or type(rows) is not list:
            raise ValueError("invalid replay arrays")
        screen = _Screen(data.get("map_kind", "city"), data.get("drawer", False),
                         data.get("overlay", "none"), None if count is None else tuple(count), tuple(rows))
        captures = data.get("captures")
        if "captures" in data and (type(captures) is not int or not 1 <= captures <= 64):
            raise ValueError("invalid replay capture count")
        expect = data.get("expect")
        if "expect" in data and (final or type(expect) is not str or expect != screen.visible_skill):
            raise ValueError("expected action unavailable")
        if not final and captures is None and expect is None:
            raise ValueError("missing replay transition")
        return cls(screen, captures, expect)


class Replay(_Session):
    """Expect a click after exactly N captures, or auto-advance if no click is specified.

    Omitting N allows extra observations. The final stage must be observed and
    cannot accept clicks. Every stage fully describes its own synthetic screen.
    """

    kind = "replay"

    def __init__(self, stages: tuple[_Stage, ...]) -> None:
        super().__init__()
        self._stages = stages
        self._index = 0
        self._reads = 0

    @classmethod
    def from_dict(cls, data: object) -> "Replay":
        if (type(data) is not dict or data.keys() != {"version", "stages"}
                or type(data["version"]) is not int or data["version"] != 1):
            raise ValueError("invalid replay manifest")
        stages = data["stages"]
        if type(stages) is not list or not 1 <= len(stages) <= 128:
            raise ValueError("invalid replay length")
        return cls(tuple(_Stage.parse(s, final=i == len(stages) - 1) for i, s in enumerate(stages)))

    @classmethod
    def from_file(cls, path: Path) -> "Replay":
        if path.drive.startswith("\\\\") or path.suffix.lower() != ".json" or not path.is_file():
            raise ValueError("expected a local replay JSON file")
        with path.open("rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise ValueError("replay file too large")
        return cls.from_dict(strict_json(data))

    def _advance(self) -> None:
        self._index += 1
        self._reads = 0

    def capture(self) -> Frame:
        stage = self._stages[self._index]
        if self._reads == stage.captures:
            if stage.expect or self._index == len(self._stages) - 1:
                raise EnvironmentError("unexpected extra capture")
            self._advance()
            stage = self._stages[self._index]
        frame = self._read(stage.screen)
        self._reads += 1
        return frame

    def send_once(self, action: Action) -> None:
        stage = self._stages[self._index]
        if not stage.expect or (stage.captures is not None and self._reads != stage.captures):
            raise InputRejected("unexpected click")
        self._consume(action, stage.screen)
        self._advance()

    def assert_finished(self) -> None:
        final = self._stages[-1]
        if (self._index != len(self._stages) - 1 or not self._reads
                or (final.captures and self._reads != final.captures)):
            raise EnvironmentError("incomplete replay")
