"""Visual speedup inventory and whole-job planning for building and research."""
from functools import lru_cache
from typing import NamedTuple
import re

import cv2
import numpy as np

from quest import reference


class Item(NamedTuple):
    kind: str
    minutes: int
    count: int
    point: tuple


# Labels of the digit samples in the supplied reference tiles, never live inventory.
SAMPLES = {"troop": ("2234","59"), "all": ("134","82"),
           "build": ("1320","1"), "research": ("786","3")}


def glyphs(tile):
    mask = (tile[58:77,33:78].min(axis=2) > 155).astype(np.uint8)
    boxes = sorted(cv2.connectedComponentsWithStats(mask)[2][1:], key=lambda b:b[0])
    if not boxes or boxes[-1][0]+boxes[-1][2] < 39:
        return []
    result = []
    for x,y,w,h,n in boxes:
        if x == 0 or not (3 <= w <= 10 and 9 <= h <= 13):
            return []
        result.append(cv2.resize(mask[y:y+h,x:x+w].astype(np.float32),(12,16)))
    return result


@lru_cache(None)
def examples():
    result = []
    for kind, texts in SAMPLES.items():
        for minutes, digits in zip((1,60),texts):
            masks = glyphs(reference(f"main_{kind}{minutes}"))
            if len(masks) != len(digits):
                raise ValueError("加速数字样本不完整")
            result.extend(zip(digits,masks))
    return result


def quantity(tile):
    digits = ""
    for mask in glyphs(tile):
        errors = {}
        for digit, sample in examples():
            errors[digit] = min(errors.get(digit,1), float(np.abs(mask-sample).mean()))
        first, second = sorted(errors,key=errors.get)[:2]
        if errors[first] > .16 or errors[second]-errors[first] < .025:
            return None
        digits += first
    return int(digits) if digits and digits[0]!="0" else None


def inventory(image, *, research_reader=None):
    result = []
    for minutes in (1,60):
        # Identify duration by the header and arrows, category by the lower-left badge.
        header = reference(f"main_build{minutes}")[3:43,6:76]
        candidates = []
        for size in (82,79,85,75,90,70,96):
            if min(image.shape[:2]) < size:
                continue
            factor = size/82
            template = cv2.resize(header,None,fx=factor,fy=factor)
            scores = cv2.matchTemplate(image,template,cv2.TM_CCOEFF_NORMED)
            ys,xs = np.where((scores >= .79) & (scores == cv2.dilate(scores,np.ones((9,9),np.uint8))))
            candidates.extend((float(scores[y,x]),int(x)-round(6*factor),
                               int(y)-round(3*factor),size) for y,x in zip(ys,xs))
        used = []
        for _,x,y,size in sorted(candidates,reverse=True):
            if x<0 or y<0 or y+size>image.shape[0] or x+size>image.shape[1]:
                continue
            if any(abs(x-a)<35 and abs(y-b)<35 for a,b in used):
                continue
            tile = cv2.resize(image[y:y+size,x:x+size],(82,82))
            scores = []
            for kind in SAMPLES:
                badge = reference(f"main_{kind}{minutes}")[42:75,7:33]
                score = cv2.matchTemplate(tile[38:79,3:37],badge,cv2.TM_CCOEFF_NORMED).max()
                scores.append((score,kind))
            scores.sort(reverse=True)
            score, kind = scores[0]
            if score < .8 or score-scores[1][0]<.1:
                continue
            count = quantity(tile)
            if kind == "research" and research_reader is not None and not count:
                # Some font sizes distort a digit. Require two matching reads and
                # the same number of complete glyphs before accepting the stack.
                length = len(glyphs(tile))
                if length:
                    reads = [research_reader.read(tile,(35,54,46,27),s) for s in (3,4,5)]
                    values = [v for v in reads if re.fullmatch(r"[1-9]\d{0,3}",v)]
                    if len(values) >= 2 and len(set(values)) == 1 and len(values[0]) == length:
                        count = int(values[0])
            if count:
                used.append((x,y))
                result.append(Item(kind,minutes,count,(x+size//2,y+size//2)))
    return result


def usable(items, category="build"):
    counts = {}
    for kind,m,n,_ in items:
        if kind == category and category in ("build","research") and m in (1,60):
            if (kind,m) in counts or type(n) is not int or n <= 0:
                return {}
            counts[kind,m] = n
    return counts


def plan(items, remaining, reserve, category="build"):
    """Find a complete affordable combination before the first item is used."""
    counts = usable(items, category)
    total = sum(m*n for (_,m),n in counts.items())
    if not remaining or remaining <= 0 or reserve < 0 or total-reserve < remaining:
        return []
    hours = sum(n for (_,m),n in counts.items() if m==60)
    singles = sum(n for (_,m),n in counts.items() if m==1)
    use_hours = min(hours,remaining//60)
    use_minutes = remaining-60*use_hours
    if use_minutes > singles:
        if use_hours >= hours or (use_hours+1)*60 > total-reserve:
            return []
        use_hours += 1
        use_minutes = 0
    # Avoid splitting a research charge when one exact stack suffices.
    if category == "research" and use_hours and use_minutes and singles >= remaining:
        return [(category,1,remaining)]
    return [(category,m,n) for m,n in ((60,use_hours),(1,use_minutes)) if n]


def remaining_seconds(lines):
    timers = []
    for text,_,_ in lines:
        text = re.sub(r"(?<=\d)[.：](?=\d)",":",text).replace(":,",":")
        match = re.fullmatch(r"(?:建造|建筑|升级|建造升级)?(?:剩余时间|剩余|倒计时)?:?(?:(\d+)天)?(\d{1,3}):([0-5]\d):([0-5]\d)",text)
        if match:
            d,h,m,s = match.groups()
            timers.append(int(d or 0)*86400+int(h)*3600+int(m)*60+int(s))
    return timers[0] if len(timers)==1 else None

