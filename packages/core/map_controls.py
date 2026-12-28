"""Locate the reversible map controls on the current game frame."""
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np


@lru_cache(None)
def _icon(name, left=0, top=0, right=None, bottom=None):
    path = Path(__file__).resolve().parents[2] / "profiles" / f"{name}.png"
    if name.startswith("home_") or name in ("back", "region_town", "mall_title", "mall_back"):
        path = Path(__file__).with_name("beacon_assets") / f"{name}.png"
    return cv2.imdecode(np.fromfile(path, np.uint8), 1)[top:bottom, left:right].copy()


def _locate(image, box, icons, scales):
    left, top, right, bottom = box
    region = image[top:bottom, left:right]
    if not region.size:
        return None
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    for scale in scales:
        for icon in icons:
            sample = icon if scale == 1 else cv2.resize(icon, None, fx=scale, fy=scale)
            h, w = sample.shape[:2]
            if h > region.shape[0] or w > region.shape[1]:
                continue
            # Search in grayscale, then check colour only at the candidate.
            scores = cv2.matchTemplate(gray, cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY),
                                       cv2.TM_SQDIFF_NORMED)
            error, _, (x, y), _ = cv2.minMaxLoc(scores)
            if error >= .10:
                continue
            # A dark panel can leave the whole underlying map recognisable.
            patch = region[y:y+h, x:x+w]
            if (patch.mean() >= .88 * sample.mean()
                    and cv2.matchTemplate(patch, sample, cv2.TM_SQDIFF_NORMED)[0, 0] < .085):
                return left + x + w//2, top + y + h//2
    return None


def mall_back_point(image):
    """Both the shop header and its round back arrow stay fixed as offers scroll."""
    if image.shape != (846, 476, 3):
        return None

    def locate(name, left, top, right, bottom):
        area = image[top:bottom, left:right]
        sample = _icon(name)
        h, w = sample.shape[:2]
        _, score, _, (x,y) = cv2.minMaxLoc(cv2.matchTemplate(area, sample, cv2.TM_CCOEFF_NORMED))
        patch = area[y:y+h, x:x+w]
        if score >= .83 and patch.mean() >= .88 * sample.mean() and cv2.absdiff(patch, sample).mean() < 19:
            return left+x+w//2, top+y+h//2

    if locate("mall_title", 196, 55, 280, 115):
        return locate("mall_back", 5, 747, 79, 826)


def town_point(image):
    """Match tower base and 城镇 together, excluding the changing sky."""
    h, w = image.shape[:2]
    scales = (1, .97, 1.03, .94, 1.06)
    point = _locate(image, (max(0, w-210), max(0, h-160), w, h),
                    (_icon("raid34", 384, 774, 436, 838), _icon("region_town")), scales)
    if point or (h, w) != (846, 476):
        return point
    # A distance badge can cover the roof on a remote world target. Keep
    # the click below it and require the badge as well as the lit caption.
    base = _locate(image, (365, 784, 462, 846), (_icon("raid34", 384, 802, 436, 838),), scales)
    if base:
        x, y = base
        # On some targets the distance circle is over the left edge of
        # the tower. Keep the same area and brightness checks in both cases.
        for left in (x-30, x-50):
            badge = image[y-64:y-18, left:left+50]
            brown = cv2.inRange(badge, (46, 81, 135), (78, 120, 184))
            white = cv2.inRange(badge, (224, 224, 224), (255, 255, 255))
            if cv2.countNonZero(brown) >= 660 and cv2.countNonZero(white) >= 95:
                return base


def exit_point(image):
    """Locate the scroll-shaped 出城 button, including the alternate layout."""
    h, w = image.shape[:2]
    return _locate(image, (w//2, h//2, w, h),
                   (_icon("exit_city", 6, 13, 86, 104), _icon("raid35", 365, 732, 451, 839)),
                   (1, .97, 1.03, .9, 1.1, 1.17, 1.25))


def report_point(image):
    """The left scroll opens the report. Ignore similar icons elsewhere."""
    h, w = image.shape[:2]
    # Tests and desktop captures may include black borders outside the game.
    box = (0, 663, 64, 719) if (h, w) == (846, 476) else (0, h*3//4, w//3, h)
    return _locate(image, box, (_icon("raid35", 14, 673, 50, 709),
                                _icon("home_report")), (1, .96, 1.04))


def daily_point(image):
    """The daily menu moves vertically with the rest of the city HUD."""
    return _locate(image, (0, 420, 68, 605),
                   (_icon("daily/15", 13, 441, 47, 469),), (1, .96, 1.04))
