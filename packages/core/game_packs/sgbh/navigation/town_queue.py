"""Read the queue drawer on the city and world maps without selecting a row."""
import re

import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import exit_city, match_icon, reference, search_panel, town_button


def _arrow(image, left, right, template, limit=.08):
    # Keep the chevron's brightness so a modal overlay cannot pass this check.
    top = 325 if len(image) >= 600 else 0
    area = image[top:top+115 if top else None, left:right]
    h, w = template.shape[:2]
    if area.shape[0] < h or area.shape[1] < w:
        return None
    score, _, (x,y), _ = cv2.minMaxLoc(cv2.matchTemplate(area, template, cv2.TM_SQDIFF_NORMED))
    if score < limit:
        return left+x+w//2, top+y+h//2


def drawer_handle(image):
    """The world map's magnifier sits behind the translucent right chevron."""
    for sample in ("raid35", "raidqueue"):
        template = reference(sample)[367:397,7:29]
        point = _arrow(image, 0, 37, template)
        if not point:
            # Snow and rooftops show through the rim. Only accept a near
            # match if the inner arrow independently agrees at that centre.
            point = _arrow(image, 0, 37, template, .09)
            if not point or _arrow(image, 0, 37, template[4:-4,4:-4], .06) != point:
                continue
        x,y = point
        # Require the lit chevron itself, even when the lens and the
        # surrounding button border are visible through an overlay.
        tip = image[y-9:y+9,x-7:x+4]
        if np.count_nonzero(tip.min(axis=2) > 180) >= 32:
            return point


def queue_map(image):
    inside, outside = bool(exit_city(image)), town_button(image)
    if inside == outside:
        return None
    if outside:
        # A target card leaves both the town button and the arrow lit.
        # Its bookmark/share controls also appear on locked targets.
        if (match_icon(image[:430,65:411], reference("raid34")[61:102,310:389],
                       .86, (1,.97,1.03)) or search_panel(image[440:710])):
            return None
    return "城内" if inside else "城外"


def _collapse(image):
    arrow = reference("collapse_queue")
    point = _arrow(image, 227, 276, arrow)
    if not point:
        # The moving right edge can be clipped. Match the bright tip, then
        # require the same continuous panel margin as for a complete arrow.
        tip = _arrow(image, 236, 257, arrow[:,:11])
        if not tip:
            # A passing sparkle can cover the chevron and a strip of its margin.
            point = _arrow(image, 227, 276, arrow, .13)
            if point:
                x, y = point
                edge = image[y-190:y+200,x-27:x-19]
                heading = reference("daily/22")[303:320,9:67]
                if (edge.shape[:2] == (390,8) and (edge.mean(axis=2) < 125).mean() > .85
                        and match_icon(image[y-90:y-38,:90], heading, .79, (1,))):
                    return point
            return None
        point = tip[0]+5, tip[1]
    x,y = point
    # The dark vertical margin must run the height of the open drawer.
    edge = image[y-190:y+200,x-27:x-19]
    if edge.shape[:2] == (390,8) and (edge.mean(axis=2) < 110).mean() > .85:
        return point


def is_drawer_open(image):
    return _collapse(image) is not None


_HEADINGS = ("建造队列", "训兵队列", "训练队列", "研究队列", "居民献礼", "同盟捐助", "出征队列", "行军队列")
_MARCH = re.compile(r"(?:出征|行军)队列:?(?:已用|已占用)?([0-9]/[1-9]|\([0-9]/[1-9]\))")
_TIMER = re.compile(r"[0-9]{2}:[0-5][0-9]:[0-5][0-9]")
_NUMBERED = re.compile(r"(?:出征|行军)队列[0-9]+")
_STATUS = re.compile(rf"空闲中|点击解锁|未解锁|(?:出征|行军|返回|归来|返程|采集|驻守|集结|增援)中|{_TIMER.pattern}")


def white_timer(reader, panel, center):
    # A green progress bar can obscure white digits in grayscale.
    digits = panel[center-10:center+10,54:179].min(axis=2)
    padded = np.pad(digits,3)
    value = reader.read(padded,(0,0,padded.shape[1],padded.shape[0]),6,160)
    return value if _TIMER.fullmatch(value) else ""


def _march_rows(reader, panel, lines, heading, top, bottom):
    """Read the numbered rows up to the first locked slot, never the row shortcuts."""
    def field(center, pattern):
        text = "".join(t for t,x,y in lines if 65 <= x <= 170 and abs(y-center) <= 6)
        if pattern.fullmatch(text):
            return text
        # Whole-panel OCR can merge the gold name and the white status.
        box = (58, center-10, 118, 20)
        for scale, threshold in ((4,None), (4,150), (3,None), (5,None)):
            text = reader.read(panel, box, scale, threshold)
            if pattern.fullmatch(text):
                return text
        return ""

    used = 0
    for index in range(1, 11):
        # On the normalized 476 × 846 map each two-line row is about 47.6 px tall.
        center = top + 23 + round((index-1)*47.6)
        if center + 28 > bottom:
            return None
        expected = f"{heading}{index}"
        merged = [t for t,x,y in lines if 65 <= x <= 170 and abs(y-center-9) <= 6]
        if len(merged) == 1 and merged[0].startswith(expected) and _STATUS.fullmatch(merged[0][len(expected):]):
            status = merged[0][len(expected):]
        else:
            if field(center, _NUMBERED) != expected:
                return None
            status = field(center+18, _STATUS)
            if not status:
                # A timer can only mark an already numbered row occupied.
                status = white_timer(reader,panel,center+18)
        if status in ("点击解锁", "未解锁"):
            return (used, index-1) if index > 1 else None
        if not status:
            return None
        if status != "空闲中":
            used += 1


def _read_panel(reader, panel):
    # labels() must see only the drawer, not the uncropped native capture
    # retained by the browser's ndarray subclass.
    panel = np.asarray(panel)
    lines = sorted(reader.labels(panel), key=lambda item: item[1])
    headings = []
    counts = []
    for text,x,y in lines:
        name = next((s for s in _HEADINGS if text.startswith(s)), None)
        if not name or x > 90:
            continue
        headings.append((y,name))
        if name in ("出征队列","行军队列"):
            # Windows OCR may split the ratio off into a separate fragment.
            row = "".join(t for t,_,v in lines if abs(v-y) <= 5)
            if "/" not in row and not any(s in row for s in ("空闲", "可用", "剩余")):
                # A narrow slash and digit may merge into one Chinese glyph.
                # Widen just the region after the four-character heading.
                strip = panel[max(0,y-14):y+14,:230]
                numbers = cv2.resize(strip[:,69:], None, fx=1.5, fy=1, interpolation=cv2.INTER_CUBIC)
                wide = np.hstack((strip[:,:69], numbers))
                row = reader.read(wide, (0,0,wide.shape[1],wide.shape[0]), 2)
            match = _MARCH.fullmatch(row)
            if match:
                used, total = map(int, match[1].strip("()").split("/"))
                if used <= total:
                    counts.append((used,total))
            elif text == name and "/" not in row:
                bottom = min((v for t,u,v in lines if v > y and u <= 90 and t in _HEADINGS),
                             default=len(panel))
                count = _march_rows(reader, panel, lines, name, y, bottom)
                if count is not None:
                    counts.append(count)
    return sorted(headings), counts[0] if len(counts) == 1 else None


def _summary(reader, panel, headings):
    # White digits over green progress bars are clearer in the darkest
    # colour channel. Timers are informational only, never proof of a slot.
    for i,(y,name) in enumerate(headings):
        bottom = headings[i+1][0] if i+1 < len(headings) else len(panel)
        timers = []
        for center in range(y+42,bottom-9,47):
            value = white_timer(reader,panel,center)
            if value:
                timers.append(value)
        yield " ".join([name,*timers])


def scan_town_queues(phone, reader, frame, tap, stop, log) -> tuple[int,int] | None:
    """Return verified occupied/total only after closing on the original map."""
    if stop.is_set():
        raise InterruptedError
    image = frame()
    location = queue_map(image)
    if not location:
        return None

    def same_map():
        if stop.is_set():
            raise InterruptedError
        image = frame()
        return image if queue_map(image) == location else None

    if not is_drawer_open(image):
        handle = drawer_handle(image)
        if not handle:
            return None
        log(f"{location} · 展开左侧队列栏")
        tap(*handle, 1)
        image = same_map()

    count = None
    previous = None
    # A reopened drawer may retain its position. If we did not see the
    # first heading, also check above the original viewport.
    seen_top = False
    direction = "down"
    for page in range(10):
        if image is None or not (arrow := _collapse(image)):
            return None
        y = arrow[1]
        panel = image[y-200:y+210,:233]
        headings, first = _read_panel(reader, panel)
        seen_top |= any(name == "建造队列" for _,name in headings)
        if headings:
            log(f"{location}队列 · " + "，".join(_summary(reader, panel, headings)))
        if first is not None:
            if stop.wait(.6):
                raise InterruptedError
            image = same_map()
            if image is None or not (arrow := _collapse(image)):
                return None
            y = arrow[1]
            _, second = _read_panel(reader, image[y-200:y+210,:233])
            if first == second:
                count = first
            break
        if any(n in ("出征队列", "行军队列") for _,n in headings) and page >= 2:
            if getattr(image, "metadata", None) and previous is not None and cv2.absdiff(previous,panel[:,5:49]).mean() < 3:
                from infrastructure.frame_diagnostics import failure
                failure(log, location, image, "未读清完整出征队列，保留现场")
        # The left icon column stays still at the end, unlike ticking timers.
        icons = panel[:,5:49]
        if previous is not None and cv2.absdiff(previous,icons).mean() < 3:
            if seen_top or direction == "up":
                break
            direction = "up"
        if page == 9:
            break
        previous = icons.copy()
        if stop.is_set():
            raise InterruptedError
        phone.request("scrollTown",direction=direction)
        if stop.wait(1):
            raise InterruptedError
        image = same_map()

    # Recheck the chevron before closing. Never click a row or a shortcut.
    image = same_map()
    if image is None or not (arrow := _collapse(image)):
        return None
    tap(*arrow, 1)
    image = same_map()
    if image is None or is_drawer_open(image) or not drawer_handle(image):
        log(f"{location} · 未确认队列栏收起，等待重新核对")
        return None
    if count is None:
        log(f"{location} · 未读到连续一致的出征占用和总数")
    else:
        log(f"{location} · 出征队列已用 {count[0]}/{count[1]}")
    return count
