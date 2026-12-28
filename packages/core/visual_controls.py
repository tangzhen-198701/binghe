"""Shared game controls. Scores locate candidates, they never authorize input."""
import re
from dataclasses import dataclass
import cv2


def green_tick(crop):
    green = cv2.inRange(crop, (34,105,125), (85,255,255))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(green)[2][1:]:
        if 14 <= w <= 28 and 10 <= h <= 22 and .25 < area/(w*h) < .65:
            # A tick has a raised right end and a low middle, unlike green text.
            mask = green[y:y+h,x:x+w]
            if (mask[:h//3,2*w//3:].any() and mask[-h//3:,w//4:2*w//3].any()
                    and mask[h//3:3*h//4,:w//4].any() and not mask[:h//5,:w//3].any()):
                return True
    return False




@dataclass(frozen=True)
class Match:
    center: tuple
    score: float
    brightness_error: float


def match(image, template, bounds, minimum=.81, *, grayscale=False):
    left, top, right, bottom = bounds
    region = image[top:bottom, left:right]
    h, w = template.shape[:2]
    if region.shape[0] < h or region.shape[1] < w:
        return

    def soften(pixels):
        if grayscale:
            pixels = cv2.cvtColor(pixels, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(pixels, (5, 5), 1)

    scores = cv2.matchTemplate(soften(region), soften(template), cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score >= minimum:
        error = float(cv2.absdiff(region[y:y+h, x:x+w], template).mean())
        if grayscale or error < 38:
            return Match((left+x+w//2, top+y+h//2), score, error)


def consensus(reader, image, regions, pattern, *, fallback_threshold=None):
    """A second crop may recover missing digits, never overrule conflicting numbers."""
    seen = set()
    passes = (None,) if fallback_threshold is None else (None, fallback_threshold)
    for threshold in passes:
        for box, scales in regions:
            values = [reader.read(image, box, scale) if threshold is None
                      else reader.read(image, box, scale, threshold) for scale in scales]
            valid = [v for v in values if re.fullmatch(pattern, v)]
            seen.update(valid)
            if len(seen) > 1:
                return
            if len(valid) >= 2:
                return valid[0]


def counter(reader, image, regions, *, fallback_threshold=None):
    text = consensus(reader, image, regions, r"(?:0|[1-9]\d?)/[1-9]\d?",
                     fallback_threshold=fallback_threshold)
    if text:
        current, total = map(int, text.split("/"))
        if current <= total:
            return current, total


def stacked_buttons(image, head, *, width, height, offset, hsv, gap, tolerance=18, extra_hsv=None):
    """Require two distinct aligned controls before returning the top rectangle."""
    x, y = head
    colors = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(colors, *hsv)
    if extra_hsv:
        mask |= cv2.inRange(colors, *extra_hsv)
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    buttons = sorted((top, left, w, h) for left, top, w, h in map(cv2.boundingRect, contours)
                     if width[0] <= w <= width[1] and height[0] <= h <= height[1]
                     and abs(left+w//2-x) <= tolerance and offset[0] <= top-y <= offset[1])
    if len(buttons) == 2:
        top, left, w, h = buttons[0]
        if gap[0] <= buttons[1][0]-top-h <= gap[1]:
            return left, top, w, h
