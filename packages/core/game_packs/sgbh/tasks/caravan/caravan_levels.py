"""Read the five roster or escort level labels, without using player or town levels."""
import cv2
import numpy as np

from infrastructure.ocr import text_pixels
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.quest import game_sample


def qualifies(own, enemy):
    for team in (own, enemy):
        if (not isinstance(team, (tuple, list)) or len(team) != 5
                or not all(type(n) is int and 1 <= n <= 99 for n in team)):
            return False
    return sum(own) - sum(enemy) >= current_rules().caravan_min_level_lead


def _digit(glyph):
    # Normalize only the connected white strokes. Portraits and faction icons
    # under the black outline otherwise give false OCR readings (60 vs 69).
    image = cv2.resize(glyph, (20, 30), interpolation=cv2.INTER_AREA)
    atlas = game_sample("cart_level_digits")[:, :, 0]
    scores = sorted((cv2.matchTemplate(image, tile, cv2.TM_CCORR_NORMED)[0,0], n)
                    for n, tile in enumerate(np.hsplit(atlas, 10)))
    if scores[-1][0] >= .85 and scores[-1][0] - scores[-2][0] >= .035:
        return int(scores[-1][1])


def _level(area, roster):
    # Work on native text pixels where available, at 2.5 times canvas scale.
    image = cv2.resize(area, (135, 53) if roster else (113, 50), interpolation=cv2.INTER_CUBIC)
    mask = (image.min(axis=2) > 167).astype(np.uint8) * 255
    label = game_sample("cart_level_text")[:, :, 0]
    if roster:
        label = cv2.resize(label, (62, 30))
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(mask[:, :80], label, cv2.TM_CCORR_NORMED))
    if score < .70:
        return None
    height = 30 if roster else 22
    _, regions, boxes, _ = cv2.connectedComponentsWithStats(mask)
    parts = []
    for idx, (left, top, w, h, _) in enumerate(boxes[1:], 1):
        if (left >= x + label.shape[1] and abs(top+h/2 - y - label.shape[0]/2) <= 3
                and abs(h-height) <= 2 and .28*h <= w <= .83*h):
            glyph = (regions[top:top+h, left:left+w] == idx).astype(np.uint8)*255
            parts.append((left, _digit(glyph)))
    parts.sort()
    if (len(parts) != 2 or not parts[0][1] or parts[1][1] is None
            or not .52*height <= parts[1][0]-parts[0][0] <= 1.05*height):
        return None
    return parts[0][1]*10 + parts[1][1]


def levels(im, *, roster):
    values = []
    for i in range(5):
        box = ((33 + 116*(i%4), 194 + 184*(i//4), 54, 21) if roster
               else (68 + round(79.3*i), 563, 45, 20))
        value = _level(text_pixels(im, box), roster)
        if value is None:
            return None
        values.append(value)
    return tuple(values)
