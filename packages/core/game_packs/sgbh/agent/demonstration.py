"""Capture consented queue demonstrations on the built-in simulator only.

No screen hooks, text entry, image imports, device handles, or file storage.
Manual and automatic demonstrations share the same checks and recorder.
"""
from dataclasses import dataclass, field

import cv2
import numpy as np

from gui_agent.contracts import State
from .environment import Simulator
from .perception import Perception
from .planner import CLOSE, NOTICE, OPEN, READ, candidate, confirm, read_queue


@dataclass(frozen=True, slots=True)
class Shot:
    png: bytes = field(repr=False)
    scene: str
    control: str
    box: tuple[int, int, int, int]
    count: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class Transition:
    before: Shot
    after: Shot
    skill: str
    point: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class Episode:
    map_kind: str
    notice: bool
    count: tuple[int, int]
    variant: int
    steps: tuple[Transition, ...]


def _integers(values, size):
    return type(values) is tuple and len(values) == size and all(type(v) is int for v in values)


# Every scene in a given synthetic episode uses the same theme. No offsets,
# labels, scenario IDs or class-dependent color hints are stamped onto the image.
_TINTS = (
    (0, 0, 0), (255, 209, 155), (235, 159, 184), (190, 237, 175),
    (129, 181, 255), (172, 141, 213), (120, 228, 237), (204, 218, 117),
    (68, 42, 28), (113, 80, 40), (67, 101, 56), (74, 48, 109),
    (42, 76, 124), (80, 109, 117), (98, 37, 73), (49, 101, 104),
)


def _shot(image: np.ndarray, state: State, variant: int) -> Shot:
    """Style trusted pixels only after validating the canonical sensor frames."""
    skill = {"map": OPEN, "drawer": CLOSE, "notice": NOTICE}[state.scene]
    x, y = state.point
    # The drawn arrow fills 27 x 37 pixels. Give the small cross a square hit area.
    half_w, half_h = (14, 14) if skill is NOTICE else (13, 18)
    box = (x - half_w, y - half_h, 2 * half_w + 1, 2 * half_h + 1)
    if variant:
        tint = np.array(_TINTS[variant], dtype=np.uint16)
        colors = (np.arange(256, dtype=np.uint16)[:, None] * 4 + tint) // 5
        image = cv2.LUT(image, colors.astype(np.uint8).reshape(256, 1, 3))
    ok, png = cv2.imencode(".png", image)
    if not ok:
        raise ValueError("encoding_failed")
    scene = state.map_kind if state.scene == "map" else state.scene
    return Shot(png.tobytes(), scene, skill.control, box, state.count)


class Demo:
    """A click on the displayed control records one verified transition.

    The simulator receives a single canonical control action. The trajectory
    preserves the actual human point in the original 476 x 846 image space.
    """

    def __init__(self, map_kind="city", notice=True, count=(2, 3), variant=0):
        if (type(map_kind) is not str or map_kind not in ("city", "world")
                or type(notice) is not bool or not _integers(count, 2)
                or not 0 <= count[0] <= count[1] <= 9 or count[1] == 0
                or type(variant) is not int or not 0 <= variant < len(_TINTS)):
            raise ValueError("invalid_demo")
        self._scenario = (map_kind, notice, count, variant)
        self._env = Simulator(map_kind, overlay="notice" if notice else "none", count=count)
        self._session = self._env.session_id
        self._observer = Perception()
        self._seq = 0
        self._steps: list[Transition] = []
        self._next = NOTICE if notice else OPEN
        self._failed = False
        self._current = self._observe(self._next, snapshot=True)

    @property
    def current(self) -> Shot:
        return self._current

    @property
    def steps(self) -> list[Transition]:
        return self._steps.copy()

    @property
    def done(self) -> bool:
        return self._next is None and not self._failed

    def _observe(self, expected, *, snapshot):
        map_kind, _, count, variant = self._scenario
        pair = []
        for _ in range(2):
            frame = self._env.capture()
            self._seq += 1
            ref = frame.ref
            if (self._env.session_id != self._session or ref.session_id != self._session
                    or type(ref.seq) is not int or ref.seq != self._seq
                    or type(ref.viewport_rev) is not int or ref.viewport_rev != 0):
                raise ValueError("stale_frame")
            state = self._observer.observe(frame)
            if (state.ref != ref or state.scene != expected.scene or state.point is None
                    or (expected is not NOTICE and state.map_kind != map_kind)
                    or (expected is CLOSE and read_queue(state) != count)):
                raise ValueError("unexpected_frame")
            pair.append(state)
        confirm(*pair)
        return _shot(frame.pixels, state, variant) if snapshot else state

    def click(self, x: int, y: int) -> None:
        if self._failed or self.done:
            raise ValueError("demo_stopped")
        left, top, width, height = self.current.box
        if (type(x) is not int or type(y) is not int
                or not left <= x < left + width or not top <= y < top + height):
            raise ValueError("outside_target")
        skill = self._next
        following = {NOTICE: OPEN, OPEN: CLOSE, CLOSE: None}[skill]
        try:
            # Recheck after human think time. Never retry an uncertain send.
            state = self._observe(skill, snapshot=False)
            self._env.send_once(candidate(skill, state))
            after = self._observe(following or OPEN, snapshot=True)
        except Exception:
            self._failed = True
            raise ValueError("demo_handoff") from None
        self._steps.append(Transition(self.current, after, skill.name, (x, y)))
        if skill is OPEN:
            # The two post-open frames already proved the same queue reading.
            self._steps.append(Transition(after, after, READ.name, None))
        self._current, self._next = after, following

    def finish(self) -> Episode:
        if not self.done:
            raise ValueError("incomplete_demo")
        return Episode(*self._scenario, tuple(self._steps))


def automate(map_kind="city", notice=True, count=(2, 3), variant=0) -> Episode:
    demo = Demo(map_kind, notice, count, variant)
    for _ in range(3):
        x, y, w, h = demo.current.box
        demo.click(x + w // 2, y + h // 2)
        if demo.done:
            break
    return demo.finish()


def validate(episode: Episode) -> None:
    """Replay semantic clicks and compare all observations, including exact PNGs.

    Supplied image bytes are never decoded, rendered or trusted for replay.
    """
    if (type(episode) is not Episode or type(episode.steps) is not tuple
            or len(episode.steps) not in (3, 4)):
        raise ValueError("invalid_episode")
    demo = Demo(episode.map_kind, episode.notice, episode.count, episode.variant)
    for step in episode.steps:
        if type(step) is not Transition or type(step.skill) is not str:
            raise ValueError("invalid_step")
        for shot in (step.before, step.after):
            if (type(shot) is not Shot or type(shot.png) is not bytes
                    or type(shot.scene) is not str or type(shot.control) is not str
                    or not _integers(shot.box, 4)
                    or (shot.count is not None and not _integers(shot.count, 2))):
                raise ValueError("invalid_shot")
        if step.point is not None:
            if not _integers(step.point, 2):
                raise ValueError("invalid_point")
            demo.click(*step.point)
    if demo.finish() != episode:
        raise ValueError("replay_mismatch")
