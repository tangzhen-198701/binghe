"""Draw a tiny fictional inventory screen. The receiver gets pixels only."""
import cv2
import numpy as np

from game_packs import WJDR
from .inventory import Inventory, Item


def demo_board():
    return Inventory(WJDR.rules_version, "demo", "2026-12-20T20:00:00+08:00",
                     "2026-12-20T22:00:00+08:00",
                     (Item("rose", 40), Item("trade_ticket", 120), Item("unknown_ticket", 3)))


def render(board: Inventory | None):
    lines = ["WINTER / NOTICE"]
    if board is not None:
        if len(board.items) != 3:
            raise ValueError("expected_three_rows")
        lines = ["WINTER / EVENT INVENTORY", f"RULES   {board.ruleset_version}",
                 f"STAGE   {board.stage}", f"NOW     {board.now}", f"END     {board.event_ends_at}"]
        for item in board.items:
            if not item.item_id or len(item.item_id) > 24:
                raise ValueError("invalid_card")
            # A visible end marker distinguishes a lost last glyph from a shorter value.
            key = item.item_id + "/"
            lines.append(f"{key:<26}{item.qty if item.qty is not None else '?'}/")
    canvas = np.full((352, 736, 3), (42, 27, 16), np.uint8)
    for row, line in enumerate(lines):
        if len(line) > 40:
            raise ValueError("invalid_card")
        for col, value in enumerate(line.upper()):
            x, y = 8 + col * 18, 6 + row * 44
            cv2.putText(canvas, value, (x + 1, y + 22), cv2.FONT_HERSHEY_SIMPLEX, .6,
                        (242, 232, 167), 1, cv2.LINE_8)
    return canvas
