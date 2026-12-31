"""Fail-closed recognition for the synthetic, lossless offline frames only."""
import re
from functools import lru_cache

import numpy as np

from game_packs.sgbh.navigation.startup_prompts import RISK
from game_packs.sgbh.navigation.town_queue import _arrow, _read_panel

from gui_agent.contracts import Frame, State
from .synthetic import MAX_ROWS, POINTS, ROW_STATUS, render


class _PanelReader:
    """Translate full-frame OCR into the crop expected by town_queue."""

    def __init__(self, labels, top):
        self.lines = labels
        self.top = top

    def labels(self, panel):
        height, width = panel.shape[:2]
        return [(text, x, y-self.top) for text, x, y in self.lines
                if 0 <= x < width and self.top <= y < self.top + height]

    def read(self, image, box, scale, threshold=None):
        # A simulated OCR miss cannot be repaired by inventing another crop.
        return ""


@lru_cache(maxsize=6)
def _template(kind="city", drawer=False, overlay="none"):
    return render(kind, drawer, overlay)


def _drawer_template(kind, labels):
    """Reconstruct the exact allowed artwork. Only the legacy reader decides occupancy."""
    if not labels:
        return None
    heading = labels[0][0]
    if heading == "建造队列":
        return render(kind, True, count=None)
    ratio = re.fullmatch(r"出征队列([0-9]{1,2})/([0-9]{1,2})", heading)
    if ratio:
        return render(kind, True, count=tuple(map(int, ratio.groups())))
    rows = tuple(text for text, _, _ in labels[2::2])
    if heading == "出征队列" and rows and all(s in ROW_STATUS for s in rows):
        return render(kind, True, rows=rows)


def _drawer_state(frame, kind, point):
    top = point[1] - 200
    panel = frame.pixels[top:point[1]+210, :233]
    headings, count = _read_panel(_PanelReader(frame.labels, top), panel)
    if count is None:
        other_section = len(headings) == 1 and headings[0][1] == "建造队列"
        reason = "not_visible" if other_section else "invalid_count"
        return State(frame.ref, "drawer", kind, point, reason=reason)
    # A usable slot after a locked slot contradicts the visible queue layout.
    statuses = [s for s, _, _ in frame.labels[2::2]]
    if any(s not in ("点击解锁", "未解锁") for s in statuses[count[1]:]):
        return State(frame.ref, "drawer", kind, point, reason="invalid_count")
    return State(frame.ref, "drawer", kind, point, count,
                 row_codes=tuple(ROW_STATUS.index(status) for status in statuses))


def _valid_frame(image, labels):
    return (isinstance(image, np.ndarray) and image.dtype == np.uint8
            and image.shape == (846, 476, 3)
            and isinstance(labels, tuple) and len(labels) <= 1 + 2 * MAX_ROWS
            and all(isinstance(line, tuple) and len(line) == 3
                    and type(line[0]) is str and len(line[0]) <= 64
                    and type(line[1]) is int and type(line[2]) is int for line in labels))


class Perception:
    def observe(self, frame: Frame) -> State:
        image, labels = frame.pixels, frame.labels
        unknown = State(frame.ref, "unknown")
        if not _valid_frame(image, labels):
            return unknown

        # 出征 is a risk word in a dialog but also part of ordinary drawer lines.
        text = "".join(s for s, _, _ in labels).replace("出征队列", "").replace("出征中", "")
        if RISK.search(text) or "付款" in text:
            return State(frame.ref, "sensitive")
        for overlay in ("notice", "loading"):
            expected, lines = _template(overlay=overlay)
            if labels == lines and np.array_equal(image, expected):
                point = POINTS["notice.x"] if overlay == "notice" else None
                return State(frame.ref, overlay, point=point)

        for kind in ("city", "world"):
            sky = _template(kind, False)[0][:150]
            if not np.array_equal(image[:150], sky):
                continue
            for opened, control in ((False, "drawer.expand"), (True, "drawer.collapse")):
                x, y = POINTS[control]
                arrow = _template(kind, opened)[0][y-18:y+18, x-13:x+13]
                point = _arrow(image, x-20, x+20, arrow)
                if point is None:
                    continue
                # Any extra cross, other handle, mask or unrecognised text invalidates
                # the whole frame. Never infer a map from an underlying lit control.
                template = _drawer_template(kind, labels) if opened else _template(kind, False)
                if template and labels == template[1] and np.array_equal(image, template[0]):
                    if opened:
                        return _drawer_state(frame, kind, point)
                    return State(frame.ref, "map", kind, point)
        return unknown
