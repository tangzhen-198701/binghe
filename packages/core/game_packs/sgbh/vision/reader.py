"""SGBH-specific OCR regions and numeric evidence."""
import cv2
import numpy as np

from infrastructure.ocr import WindowsOCR
from game_packs.sgbh.execution.errors import Pause
from game_packs.sgbh.policies.daily_policy import amount


def arena_power_layout(patch, threshold):
    """Check the digit count and decimal spacing independently of OCR on the 476px view."""
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    stats = cv2.connectedComponentsWithStats((gray < threshold).astype(np.uint8))[2][1:]
    glyphs = sorted((int(x), int(w)) for x, _, w, h, _ in stats if h >= 8)
    # The last wide glyph is 万. Reject a missing leading digit or merged strokes.
    if not 2 <= len(glyphs) <= 6 or not 11 <= glyphs[-1][1] <= 17:
        return
    digits = glyphs[:-1]
    if digits[0][0] > 5 or any(not 3 <= w <= 10 for _, w in digits):
        return
    gaps = [b-a-w for (a,w), (b,_) in zip(glyphs, glyphs[1:])]
    # Ordinary digits are 1–3 px apart. A faint decimal still leaves a wider
    # gap before the final digit. Never let a dropped dot grow power tenfold.
    decimal = len(digits) >= 2 and 5 <= gaps[-2] <= 8
    if any(not 1 <= gap <= 3 for i,gap in enumerate(gaps)
           if not decimal or i != len(gaps)-2):
        return
    return len(digits), decimal


def arena_power_text(value):
    if value is None:
        return "未读清"
    return f"{value/10000:.4f}".rstrip("0").rstrip(".") + "万"


class Reader(WindowsOCR):
    """Calibrated SGBH view, currency and arena readings."""
    error_type = Pause

    def read(self, frame, box=(0, 0, 476, 846), scale=3, threshold=None):
        return super().read(frame, box, scale, threshold)

    def money(self, frame, box, threshold=175, *, exact=False):
        readings = []
        for level in (None, threshold, None):
            raw = self.read(frame, box, 4 if len(readings) == 2 else 5, level)
            # Rounded 万 labels are useful for comparing power, never a verified balance.
            value = None if exact and not raw.isdecimal() else amount(raw.strip("《》¥￥"))
            readings.append(value)
        return next((v for v in readings if v and readings.count(v) >= 2), None)

    def arena_power(self, frame, row):
        """Read only the sword value under the name. The gold footer is the player."""
        own = row is None
        box = (183,647,64,24) if own else (132,219+85*row,70,25)
        x,y,w,h = box
        threshold = 118 if own else 140
        patch = frame[y:y+h,x:x+w]
        layout = arena_power_layout(patch, threshold)
        small = not own and getattr(frame,"source_pixels",frame).shape[1] < 476
        if small and not layout:
            layouts = [arena_power_layout(patch, t) for t in (145,150,155,160)]
            valid = {v for v in layouts if v}
            if len(valid) == 1 and layouts.count(None) <= 2:
                layout = valid.pop()
        if not layout:
            return
        length, decimal = layout
        # The two backgrounds have different contrast. Keep both colour and
        # binary readings, and never treat a missing 万 as a raw power value.
        if own:
            wider = (182,645,66,27)
            attempts = ((box,4,None), (box,4,threshold), (wider,3,None), (wider,5,None), (box,3,None))
        else:
            attempts = ((box,4,None), (box,4,threshold), (box,5,None), (box,3,threshold),
                        (box,2,None), (box,4,115), (box,5,145))
        def readings():
            for region, scale, level in attempts:
                yield self.read(frame,region,scale,level)
            if small:
                # Reuse the calibrated pixels to avoid rounding the native
                # crop into the sword. Widen tightly spaced decimal glyphs.
                for ratio, scales in ((1,(2,3,4)), (1.7,(3,4)), (1.75,(3,4))):
                    strip = np.asarray(patch) if ratio == 1 else cv2.resize(
                        patch,None,fx=ratio,fy=1,interpolation=cv2.INTER_CUBIC)
                    for scale in scales:
                        yield self.read(strip,(0,0,strip.shape[1],h),scale)

        previous = None
        for reading in readings():
            raw = reading.strip("《》[]「」")
            if not raw.endswith("万") or sum(c.isdecimal() for c in raw) != length:
                continue
            value = amount(raw)
            if not value or decimal != any(c in raw for c in ".·、,"):
                continue
            if previous is not None:
                return value if value == previous else None
            previous = value
