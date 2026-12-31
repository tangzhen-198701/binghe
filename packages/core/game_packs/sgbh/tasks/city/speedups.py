"""Visual speedup inventory and whole-job planning for building and research."""
from functools import lru_cache
from typing import NamedTuple
import re

import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import reference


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
    return _digits(glyphs(tile))


@lru_cache(None)
def small_digits():
    """Extra individual glyphs from small-window construction screenshots."""
    from game_packs.sgbh.tasks.report.quest import game_sample
    result = []
    for digits in ("6","53"):
        masks = glyphs(game_sample("build_stack_"+digits))
        if len(masks) == len(digits):
            result.extend(zip(digits, masks))
    slider = game_sample("build_slider_6").min(axis=2)
    for threshold in (155,175):
        mask = (slider > threshold).astype(np.uint8)
        x,y,w,h = cv2.boundingRect(mask)
        result.append(("6", cv2.resize(mask[y:y+h,x:x+w].astype(np.float32),(12,16))))
    return result


def slider_digit(crop):
    """Read only one isolated centered digit when WinRT returns no text."""
    if crop.shape != (37,72,3):
        return None
    votes = []
    for threshold in (155,175):
        mask = (crop.min(axis=2)>threshold).astype(np.uint8)
        boxes = cv2.connectedComponentsWithStats(mask)[2][1:]
        if len(boxes) != 1:
            return None
        x,y,w,h,_ = boxes[0]
        if not (3 <= w <= 12 and 9 <= h <= 16 and abs(x+w/2-36)<=3 and abs(y+h/2-18)<=3):
            return None
        glyph = cv2.resize(mask[y:y+h,x:x+w].astype(np.float32),(12,16))
        votes.append(_digits([glyph]) or _digits([glyph],small_digits()))
    return votes[0] if votes[0] == votes[1] else None


def slider_pair(crop):
    """Two centered, separate digits. The caller also verifies total time."""
    if crop.shape != (37,72,3):
        return None
    votes = []
    for threshold in (155,175):
        mask = (crop.min(axis=2)>threshold).astype(np.uint8)
        boxes = sorted(cv2.connectedComponentsWithStats(mask)[2][1:].tolist())
        if len(boxes) != 2:
            return None
        left,right = boxes
        if (abs(left[0]+right[0]+right[2]-72)>6
                or not 0 <= right[0]-left[0]-left[2] <= 4
                or abs(left[1]-right[1])>2 or abs(left[3]-right[3])>2):
            return None
        masks = []
        for x,y,w,h,_ in boxes:
            if not (3 <= w <= 12 and 9 <= h <= 16 and abs(y+h/2-18)<=3):
                return None
            masks.append(cv2.resize(mask[y:y+h,x:x+w].astype(np.float32),(12,16)))
        votes.append(_digits(masks))
    return votes[0] if votes[0] == votes[1] else None


def _digits(masks, extra=()):
    digits = ""
    for mask in masks:
        errors = {}
        for digit, sample in (*examples(), *extra):
            errors[digit] = min(errors.get(digit,1), float(np.abs(mask-sample).mean()))
        first, second = sorted(errors,key=errors.get)[:2]
        if errors[first] > .16 or errors[second]-errors[first] < .025:
            return None
        digits += first
    return int(digits) if digits and digits[0]!="0" else None


def inventory(image, *, research_reader=None, training_reader=None):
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
            if not count and kind in ("build","all") and research_reader is None and training_reader is None:
                count = _digits(glyphs(tile),small_digits())
            reader = research_reader if kind == "research" else training_reader if kind in ("troop","all") else None
            if reader is not None and not count:
                # Some font sizes distort a digit. Require two matching reads and
                # the same number of complete glyphs before accepting the stack.
                length = len(glyphs(tile))
                if length:
                    reads = [reader.read(tile,(35,54,46,27),s) for s in (3,4,5)]
                    values = [v for v in reads if re.fullmatch(r"[1-9]\d{0,3}",v)]
                    if len(values) >= 2 and len(set(values)) == 1 and len(values[0]) == length:
                        count = int(values[0])
            if count:
                used.append((x,y))
                result.append(Item(kind,minutes,count,(x+size//2,y+size//2)))
    return result


def construction_counts(items):
    """Only the construction screen allows pooling universal and hammer tiles."""
    result = {}
    for kind, minutes, count, _ in items:
        if kind not in ("all","build"):
            continue
        if (type(minutes) is not int or minutes not in (1,60) or type(count) is not int
                or count <= 0 or (kind,minutes) in result):
            return {}
        result[kind,minutes] = count
    return result


def construction_affordable(counts, seconds, reserve):
    """Pool usable minutes, rounding the entire remaining timer up once."""
    if not seconds or seconds <= 0 or reserve < 0:
        return False
    minutes = (seconds+59)//60
    total = sum(m*n for (_,m),n in counts.items())
    return total - reserve >= minutes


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

