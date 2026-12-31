"""Screen geometry for read-only test frames. No interaction with device drivers."""
from dataclasses import dataclass
from math import isfinite

import cv2
import numpy as np

STANDARD = (476, 846)
RATIO = 846 / 476
MIN_WIDTH = 240


class LayoutError(ValueError):
    """A new calibration is required."""


def compatible(w, h):
    return MIN_WIDTH <= w <= 2160 and abs(h - w * RATIO) <= max(3, w * .003)


def _check(x, y, w, h):
    if not (0 <= x < w and 0 <= y < h):
        raise ValueError("outside")


@dataclass(frozen=True)
class Region:
    size: tuple[int, int]
    box: tuple[int, int, int, int]

    def __post_init__(self):
        x, y, w, h = self.box
        if (not all(type(v) is int for v in (*self.size, *self.box))
                or min(x, y) < 0 or x+w > self.size[0] or y+h > self.size[1]
                or not compatible(w, h)):
            raise LayoutError("layout")

    def raw(self, x, y):
        """Continuous pixel coordinates with half-open bounds, like browser canvas."""
        _check(x, y, *STANDARD)
        l, t, w, h = self.box
        return l + x*w/476, t + y*h/846

    def standard(self, x, y):
        l, t, w, h = self.box
        _check(x-l, y-t, w, h)
        return (x-l)*476/w, (y-t)*846/h

    def logical(self, x, y, pixel_ratio):
        if not isfinite(pixel_ratio) or pixel_ratio <= 0:
            raise ValueError("dpi")
        u, v = self.raw(x, y)
        return u/pixel_ratio, v/pixel_ratio

    def raw_box(self, box):
        x, y, width, height = box
        if not (0 <= x < x+width <= 476 and 0 <= y < y+height <= 846):
            raise ValueError("outside")
        l, t, w, h = self.box
        a, b = round(x*w/476), round(y*h/846)
        return l+a, t+b, round((x+width)*w/476)-a, round((y+height)*h/846)-b


class ScreenFrame(np.ndarray):
    """Same OCR pixel protocol as device.GameFrame, without loading a browser."""


def _seams(image, small):
    # A long straight transition between adjoining columns is a possible canvas edge.
    diff = cv2.absdiff(image[:, 1:], image[:, :-1])
    edges = (cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY) > (12 if small else 15)).astype(np.uint8)
    lines = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((11, 1), np.uint8))
    lines = cv2.morphologyEx(lines, cv2.MORPH_OPEN, np.ones((250 if small else 320, 1), np.uint8))
    peaks = np.flatnonzero(lines.any(axis=0))
    # Preserve both edges of a narrow rim. The inner edge can be brighter.
    if len(peaks):
        for group in np.split(peaks, np.flatnonzero(np.diff(peaks) > 3)+1):
            yield int(group[0])+1
            if len(group) > 1:
                yield int(group[-1])+1


def _candidates(image, small=False):
    height, width = image.shape[:2]
    columns = [0, *_seams(image, small), width]
    if len(columns) > 24:
        raise LayoutError("ambiguous")
    diff = cv2.absdiff(image[1:], image[:-1])
    edges = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY) > 7
    for i, left in enumerate(columns):
        for right in columns[i+1:]:
            w = right - left
            if not MIN_WIDTH <= w <= (400 if small else 2160) or w*RATIO > height+7:
                continue
            rows = np.flatnonzero(edges[:, left:right].mean(axis=1) >= .64) + 1
            if len(rows) > 80:
                continue
            bounds = [0, *map(int, rows), height]
            for j, top in enumerate(bounds):
                for bottom in bounds[j+1:]:
                    if not compatible(w, bottom-top):
                        continue
                    # A HUD line may pair with the bottom of the desktop. Both
                    # vertical sides must still be present near both ends.
                    sides = [x for x in (left, right) if 0 < x < width]
                    margin = max(12, w//20)
                    if all(cv2.absdiff(image[y:y+margin, x-1], image[y:y+margin, x]).mean() > 6
                           for x in sides for y in (top, bottom-margin)):
                        # Browser side panels can be exactly as wide as the game.
                        # Ignore near-black padding even with a few floating buttons.
                        sample = image[top+margin:bottom-margin:12, left+margin:right-margin:12]
                        if (sample.max(axis=2) > 30).mean() < .10:
                            continue
                        yield left, top, w, bottom-top


def _pillarboxes(image):
    """Paired black margins remain detectable when scaling softens game edges."""
    dark = image.max(axis=2) <= 12
    ends = np.diff(np.r_[0, dark.mean(axis=0) > .55, 0])
    strips = [(int(a), int(b)) for a,b in zip(np.flatnonzero(ends == 1), np.flatnonzero(ends == -1))
              if b-a >= 48]
    for (a, left), (right, b) in zip(strips, strips[1:]):
        w = right-left
        if not MIN_WIDTH <= w <= 2160:
            continue
        rows = (dark[:,left-40:left-12].mean(axis=1) > .9) & (dark[:,right+12:right+40].mean(axis=1) > .9)
        changes = np.diff(np.r_[0, rows, 0])
        for top, bottom in zip(np.flatnonzero(changes==1), np.flatnonzero(changes==-1)):
            top, bottom = int(top), int(bottom)
            h = bottom-top
            if abs(w*RATIO-h) <= max(5,w*.006) and dark[top:bottom:8,left:right:8].mean() < .85:
                fitted = w if compatible(w, h) else round(h/RATIO)
                if compatible(fitted,h):
                    yield left, top, fitted, h


class ScreenAdapter:
    def __init__(self, profile=None):
        self.profile = profile

    def locate(self, image):
        size = image.shape[1::-1]
        if self.profile is not None:
            if self.profile.size != size:
                raise LayoutError("stale")
            return self.profile
        if compatible(*size):
            return Region(size, (0, 0, *size))
        margins = list(_pillarboxes(image))
        boxes = list(_candidates(image)) or list(_candidates(image, small=True))
        boxes.extend(margins)
        if not boxes:
            raise LayoutError("layout")
        # The same HUD rim produces adjacent transitions. Prefer the outermost
        # full viewport and refuse distinct windows rather than ranking them.
        best = max(margins or boxes, key=lambda box: box[2]*box[3])
        x, y, w, h = best
        for box in boxes:
            bx, by, bw, bh = box
            # Interior HUD seams are not separate windows. Ignore the cropped
            # outer sidebar of a browser only with a complete paired viewport.
            if x <= bx and y <= by and bx+bw <= x+w and by+bh <= y+h:
                continue
            # Compare all four edges in proportion to the actual viewport.
            # A thin toolbar may create several estimates of the bottom edge.
            if (max(abs(x-bx), abs(x+w-bx-bw)) <= max(6, .008*w)
                    and max(abs(y-by), abs(y+h-by-bh)) <= max(6, .008*h)):
                continue
            if box in margins:
                raise LayoutError("ambiguous")
            if margins and (bx == 0 or bx+bw == size[0]) and by > y and bh < .95*h:
                continue
            # At maximized browser sizes the advertising rail shares the
            # header seam and extends to both outer edges of the screenshot.
            # Only discard that open-ended box across a verified black gutter.
            if (margins and bx+bw == size[0] and by+bh == size[1]
                    and abs(by-y) <= 3 and bx >= x+w+48):
                gutter = image[y:y+h:6, x+w+4:bx-4:6]
                if (gutter.max(axis=2) <= 12).mean() > .85:
                    continue
            raise LayoutError("ambiguous")
        # A dark outer column can merge with a dark margin. Only restore
        # one pixel when the height predicts it and the adjacent margin is flat.
        x, y, w, h = best
        if not margins and round(h/RATIO) == w+1 and w < 2160 and x+w+3 < size[0]:
            rim = image[y:y+h, x+w:x+w+4]
            if rim.mean() < 40 and rim[:, 1:].std() < 2:
                best = x, y, w+1, h
        return Region(size, best)

    def adapt(self, image):
        region = self.locate(image)
        x, y, w, h = region.box
        native = image[y:y+h, x:x+w].copy()
        interpolation = cv2.INTER_AREA if w >= 476 else cv2.INTER_LANCZOS4
        view = cv2.resize(native, STANDARD, interpolation=interpolation).view(ScreenFrame)
        view.region = region
        view.source_pixels = native
        # WinRT has a maximum side length. Keep high-resolution ROI pixels separately.
        if h > 2400:
            view.native = cv2.resize(native, (round(w*2400/h), 2400), interpolation=cv2.INTER_AREA)
        elif w < 952:
            view.native = cv2.resize(native, (952, 1692))
        else:
            view.native = native
        return view
