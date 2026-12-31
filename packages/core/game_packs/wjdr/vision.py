"""Exact character templates for the M4 grid. No labels, sidecar or source document."""
from functools import lru_cache
import re
import string

import cv2
import numpy as np

from gui_agent.contracts import Pause
from .inventory import Inventory, Item


@lru_cache(maxsize=1)
def _alphabet():
    glyphs = {}
    for char in string.ascii_uppercase + string.digits + " :+-_/":
        tile = np.full((32, 18, 3), (42, 27, 16), np.uint8)
        cv2.putText(tile, char, (1, 22), cv2.FONT_HERSHEY_SIMPLEX, .6, (242, 232, 167), 1, cv2.LINE_8)
        glyphs[tile.tobytes()] = char
    return glyphs


def observe_image(pixels: np.ndarray) -> Inventory:
    if (not isinstance(pixels, np.ndarray) or pixels.shape != (352, 736, 3)
            or pixels.dtype != np.uint8):
        raise Pause("unknown_scene")
    # Outside the text grid any change invalidates the surface.
    margin = pixels.copy()
    lines = []
    glyphs = _alphabet()
    for y in range(6, 352, 44):
        margin[y:y+32, 8:728] = (42, 27, 16)
        lines.append("".join(glyphs.get(pixels[y:y+32, x:x+18].tobytes(), "?")
                             for x in range(8, 728, 18)))
    if np.any(margin != (42, 27, 16)):
        raise Pause("unknown_scene")
    if lines[0].rstrip() == "WINTER / NOTICE":
        raise Pause("notice_needs_review")
    if lines[0].rstrip() != "WINTER / EVENT INVENTORY":
        raise Pause("unknown_scene")
    fields = []
    for line, label in zip(lines[1:5], ("RULES", "STAGE", "NOW", "END"), strict=True):
        if line[:8] != label.ljust(8):
            raise Pause("unknown_scene")
        fields.append(line[8:].rstrip())
    version, stage, now, end = fields
    items = []
    for line in lines[5:]:
        if line[25] != " " or line[33:].strip():
            raise Pause("unknown_scene")
        key, text = line[:25].rstrip().lower(), line[26:33].rstrip()
        item_id = key[:-1] if re.fullmatch("[a-z][a-z0-9_]*/", key) else None
        qty = int(text[:-1]) if re.fullmatch("[0-9]{1,6}/", text) else None
        items.append(Item(item_id, qty))
    return Inventory(version.lower(), stage.lower(), now, end, tuple(items))
