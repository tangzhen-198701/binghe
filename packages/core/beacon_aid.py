"""Recognize the paired actions on a beacon ally's map popup."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


@lru_cache(None)
def _sample():
    path = Path(__file__).with_name("beacon_assets") / "aid_buttons.png"
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def _match(pair, x, y, w, h, margin=4):
    # Keep text and cost matches separate so red costs can still be recognized
    # as an ally popup without ever authorizing the action.
    left, top = x-margin, max(0, y-margin)
    area = pair[top:y+h+margin, left:x+w+margin]
    template = _sample()[y:y+h, x:x+w]
    scores = cv2.matchTemplate(cv2.GaussianBlur(area, (3, 3), .75),
                               cv2.GaussianBlur(template, (3, 3), .75),
                               cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    return score, left+dx, top+dy


def _locate(im):
    blue = cv2.inRange(im, (155, 105, 0), (255, 215, 110))
    found = None
    for contour in cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        left, top, width, height = cv2.boundingRect(contour)
        # The 260 x 40 reference has 122 pixels of blue fill, inset by 1 px.
        scale = width / 122
        if not (.82 <= scale <= 1.18 and 27*scale < height < 41*scale):
            continue
        x, y = left-1, top-1
        right, bottom = x+round(260*scale), y+round(40*scale)
        if x < 0 or y < 0 or right > im.shape[1] or bottom > im.shape[0]:
            continue
        pair = cv2.resize(im[y:bottom, x:right], (260, 40))
        green = cv2.inRange(pair[4:34, 140:256], (0, 120, 0), (70, 228, 110))
        if np.count_nonzero(green) < .46*green.size:
            continue
        if _match(pair, 26, 8, 72, 22)[0] < .83 or _match(pair, 161, 2, 74, 18)[0] < .83:
            continue
        if found is not None:
            return None
        centers = tuple((x+round(cx*scale), y+round(20*scale)) for cx in (62, 198))
        found = centers, pair, x, y, scale
    return found


def aid_buttons(im):
    """Return the blue 军队援助 and green 协助盟友 centers, regardless of cost."""
    found = _locate(im)
    return found[0] if found else None


def aid_target(im):
    """Only the green action with the known gold stamina icon and white 5 is safe."""
    found = _locate(im)
    if not found:
        return None
    centers, pair, x, y, scale = found
    score, cx, cy = _match(pair, 181, 21, 33, 13)
    if score < .85 or _match(pair, 202, 21, 12, 13)[0] < .82:
        return None
    # Inspect unresampled pixels. A second resize can erase white strokes or
    # blend a red warning into the adjacent green button.
    cost = im[y+round(cy*scale):y+round((cy+13)*scale),
              x+round(cx*scale):x+round((cx+33)*scale)]
    b, g, r = cv2.split(cost.astype(np.int16))
    if np.any((r >= 115) & (g < .42*r) & (b < .66*r)):
        return None
    icon = cost[:, :round(20*scale)]
    gold = cv2.inRange(cv2.cvtColor(icon, cv2.COLOR_BGR2HSV), (12, 105, 125), (32, 255, 255))
    digits = cost[:, round(21*scale):]
    white = digits.min(axis=2)
    if np.count_nonzero(gold) < .28*gold.size or np.count_nonzero(white >= 218) < 5 or white.max() < 236:
        return None
    return centers[1]
