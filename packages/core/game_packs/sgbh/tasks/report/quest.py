"""Read quest counters and current stamina from the calibrated web view."""
from functools import lru_cache
from game_packs.sgbh.paths import ROOT, ASSETS
import re
import time
from datetime import date
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple

import cv2
import numpy as np
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.vision.map_controls import exit_point, report_point, town_point


class ReportRetry(RuntimeError):
    """Recheck the map or objective without replaying any previous action."""


class TroopShortage(ReportRetry):
    """The game explicitly reported a shortage before dispatch."""


def check_troop_shortage(reader, image):
    # A free march slot and a zero-power lineup say nothing about reserves.
    text = reader.read(image, (0, 100, 476, 660), 2)
    if isinstance(text, str) and "兵员不足" in re.sub(r"\s+", "", text):
        raise TroopShortage("流寇 · 当前兵员不足，本轮不出征，下轮重新核实")


class IncompleteReport(RuntimeError):
    """The page limit was reached without enough evidence to act on a partial list."""


@lru_cache(None)
def game_sample(name):
    data = ASSETS / (name + ".png")
    return cv2.imdecode(np.fromfile(data, np.uint8), cv2.IMREAD_COLOR)


@lru_cache(None)
def reference(name):
    return cv2.imdecode(np.fromfile(ROOT / "profiles" / f"{name}.png", np.uint8), 1)


def match_icon(area, template, threshold=.8, scales=(1, .9, 1.1, 1.17, 1.25)):
    best = None
    for scale in scales:
        icon = cv2.resize(template, None, fx=scale, fy=scale)
        h, w = icon.shape[:2]
        if h > area.shape[0] or w > area.shape[1]:
            continue
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(area, icon, cv2.TM_CCOEFF_NORMED))
        if score >= threshold:
            threshold = score
            best = x + w//2, y + h//2
    return best


def welcome(im):
    """Both the offline-reward heading and its claim button must be present."""
    sample = reference("raidwelcome")
    return bool(match_icon(im[120:225, 100:375], sample[140:197, 130:349], .89)
                and match_icon(im[610:710, 120:350], sample[630:688, 148:322], .86))


def exit_city(im):
    return exit_point(im)


def town_button(im):
    return town_point(im) is not None


def return_to_town(image, frame, tap, stop, log):
    """Only the lit 城镇 button can initiate a transition. Verify 出城 afterwards."""
    if exit_city(image):
        return image
    point = town_point(image)
    if not point:
        raise ReportRetry("尚未确认城镇入口")
    if stop.wait(.5):
        raise InterruptedError
    current = frame()
    fresh = town_point(current)
    if (not fresh or max(abs(a-b) for a,b in zip(point,fresh)) > 4
            or search_panel(current) or exit_city(current)):
        raise ReportRetry("城镇按钮变化或页面被遮挡")
    if stop.is_set():
        raise InterruptedError
    log("地图 · 点击右下角城镇，回城核对奏报和队列")
    tap(*fresh, 3)
    from game_packs.sgbh.navigation.town_queue import is_drawer_open, queue_map
    # A search tutorial can consume the first navigation tap. Never retry
    # through a transition, an open panel, or an unverified map.
    retry = bool(guided_search_hint(current))
    for index in range(10):
        current = frame()
        if exit_city(current) and not town_button(current):
            return current
        if retry:
            point = town_point(current)
            retry = (point is not None and max(abs(a-b) for a,b in zip(point,fresh)) <= 4
                     and not search_panel(current) and not exit_city(current)
                     and queue_map(current) == "城外" and not is_drawer_open(current))
            if retry and index == 4:
                if stop.is_set():
                    raise InterruptedError
                log("地图 · 搜索引导后连续五帧仍在城外，重试一次回城")
                tap(*point, 3)
                retry = False
        if stop.wait(1):
            raise InterruptedError
    raise ReportRetry("等待城内地图加载")


def enter_world(image, frame, is_world, tap, stop, log):
    """Retry only the reversible city navigation while the same exit remains visible."""
    point = exit_city(image)
    if not point or is_world(image):
        return image
    for attempt in range(3):
        if stop.is_set():
            raise InterruptedError
        log(f"城内地图 · 点击出城（{attempt+1}/3）")
        tap(*point,6)
        previous = None
        for _ in range(12):
            if stop.is_set():
                raise InterruptedError
            current = frame()
            if is_world(current):
                return current
            city = exit_city(current)
            if city and city == previous:
                # Aim at the corroborated 出城 caption rather than the top of the icon.
                x,y = city
                left,top = max(0,x-50),max(0,y+10)
                caption = match_icon(current[top:y+65,left:x+50],
                                     reference("exit_city")[70:108,13:80],.75)
                if caption:
                    point = (left+caption[0],top+caption[1])
                    break
            previous = city
            if stop.wait(1.5):
                raise InterruptedError
        else:
            raise ReportRetry("出城后未确认城外地图，未见稳定的出城按钮，停止点击")
    raise ReportRetry("三次点击出城后仍在城内，请检查游戏弹窗或网络")


def collapse_arrow(im):
    # The bright left chevron moves with the queue drawer. A right chevron opens it.
    return match_icon(im, reference("collapse_queue"), .86, (1,.95,1.05,.9,1.1,1.2))


def search_button(im):
    panel = reference("raid7")
    scales = (1, .97, 1.03)
    label = match_icon(im, panel[622:658,198:276], .88, scales)
    if label:
        return label
    # Soft text can survive a resize poorly. Require the entire blue button
    # plus both level controls in the same layout before accepting it.
    button = match_icon(im, panel[616:665,153:322], .85, scales)
    if button:
        x, y = button
        for left in (52, 385):
            cx, cy = x + left + 19 - 237, y - 77
            region = im[max(0,cy-30):cy+30, max(0,cx-30):cx+30]
            if not match_icon(region, panel[544:582,left:left+38], .8, scales):
                break
        else:
            return button
    # Resource search has a disabled minus at level 1. Require the full
    # button and its own heading in the same sheet instead.
    resource = reference("daily/24")
    button = match_icon(im, resource[616:665,153:322], .80, scales)
    if button:
        x,y = button
        header = im[max(0,y-185):max(0,y-116),max(0,x-205):x+205]
        if match_icon(header,resource[477:508,99:377],.77,scales):
            return button


def search_panel(im):
    # The magnifier remains visible behind the open sheet.
    return search_button(im) is not None


def bandit_tab(image):
    # Resource collection can leave this carousel scrolled several cards to the right.
    label = reference("raid7")[764:788,17:63]
    point = match_icon(image[753:798], label, .85, (1,.97,1.03))
    if point:
        return point[0], point[1]+753
    # Limited events can occupy slot one. Match the entire mounted bandit
    # tile including its label, then recheck the search heading after tapping.
    tile = match_icon(image[690:799], game_sample("bandit_tab"), .91, (1,.97,1.03))
    if tile:
        return tile[0], tile[1]+690


def reveal_bandit_tab(image, phone, frame, stop, log):
    for attempt in range(3):
        if stop.is_set():
            raise InterruptedError
        if not search_panel(image):
            break
        if point := bandit_tab(image):
            return point
        if attempt == 2:
            break
        log("搜索 · 流寇分类不在可见区域，向右滑动底部分类栏")
        phone.request("scrollSearch")
        if stop.wait(1):
            raise InterruptedError
        image = frame()
    raise ReportRetry("未确认搜索面板中的流寇分类，停止点击")


def guided_search_hint(im):
    # Require both the partly visible lens and a finger next to it. During
    # the animation the finger can obscure the drawer chevron entirely.
    partial = match_icon(im[315:553,:90], game_sample("search_hint"), .60, (1,))
    if partial:
        x, y = partial
        region = im[315+y-22:315+y+70, x:x+90]
        if any(match_icon(region, game_sample(key), .71, (1,))
               for key in ("search_hand", "search_hand_mid", "search_hand_far",
                           "guided_search_finger", "guided_search_near")):
            return partial
        from game_packs.sgbh.vision.task_guides import near_target
        if near_target(im,(x+14,315+y+14),38):
            return partial
    return None


def search_icon(im, *, retry=False):
    left = im[:, :max(90,im.shape[1]//3)]
    full = match_icon(left, reference("search")[18:66,10:54])
    if full:
        return (full[0]+9, full[1]+11) if retry else full
    # The collapsed queue's hit area extends beyond the white chevron.
    # Aim at the gold tip of the exposed handle, then the lower-right inset.
    handle = match_icon(left, reference("exposed_search"), .88)
    if handle:
        x, y = handle
        return (x+7, y) if retry else (x+3, y-2)
    part = match_icon(left, reference("search_right"), .86)
    if part:
        x, y = part
        return (x+4, y+11) if retry else (x+1, y+9)
    edge = match_icon(left, reference("raid6")[397:416,18:48], .94, (1,))
    if edge:
        x, y = edge
        return (x+12, y-1) if retry else (x+8, y-3)
    # A quest's pointing hand can cover the exposed half of the lens.
    # Require the world HUD and the lens behind the collapsed drawer.
    if town_button(im):
        hint = match_icon(im[315:553,:90], game_sample("search_hint"), .86, (1,))
        if not hint:
            hint = guided_search_hint(im)
        if hint:
            x, y = hint
            return x + (18 if retry else 14), 315 + y + 14
    return None


def bandit_victory_hd(im):
    # The HD canvas renders this label differently from raid31. Keep the
    # original OCR, target and cost checks in both callers.
    text = im[748:768,352:420]
    sample = game_sample("bandit_victory_hd")
    return (text.shape == sample.shape
            and cv2.matchTemplate(text, sample, cv2.TM_CCOEFF_NORMED)[0,0] >= .96
            and cv2.absdiff(text, sample).mean() < 8)


def active_plus(im):
    area = im[300:625, 240:]
    icon = reference("raid12")[380:420, 404:444]
    blue = cv2.inRange(area, (140, 85, 0), (255, 225, 115))
    candidates = []
    for contour in cv2.findContours(blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if not (29 <= w <= 54 and 29 <= h <= 54):
            continue
        a, b = max(0, x-6), max(0, y-6)
        point = match_icon(area[b:y+h+8, a:x+w+8], icon)
        if point:
            candidates.append((240+a+point[0], 300+b+point[1]))
    return min(candidates, key=lambda p: p[1], default=None)


def open_search(frame, tap, stop, delay, log=None, *, extra_panel=None, march_reader=None):
    from game_packs.sgbh.tasks.world.bandit_formation import march_header
    header_closed = False
    exited = False
    collapses = searches = 0
    waiting = 0
    for _ in range(12):
        if stop.is_set():
            raise InterruptedError
        im = frame()
        if search_panel(im) or (extra_panel and extra_panel(im)):
            return im
        if waiting:
            waiting -= 1
        elif (march_reader and not header_closed and town_button(im)
              and (header := march_header(march_reader,im))):
            if march_header(march_reader,frame()) != header:
                continue
            tap(*header,1)
            header_closed = True
            if log:
                log("搜索 · 已点击行军标题收起列表，重新找搜索")
            continue
        elif arrow := collapse_arrow(im):
            if collapses >= 2:
                raise ReportRetry("队列伸缩栏仍展开，未点击被遮挡的搜索入口")
            if log:
                log("搜索 · 识别到队列伸缩栏，点击向左箭头收起")
            tap(*arrow, 1)
            collapses += 1
            waiting = 1
            continue
        elif searches < 2 and (not searches or town_button(im)):
            point = search_icon(im, retry=bool(searches))
            if point:
                if log:
                    action = "已确认仍在地图，换点重试" if searches else "点击放大镜"
                    log(f"搜索 · {action}（{point[0]}, {point[1]}）")
                tap(*point, delay)
                searches += 1
                waiting = 1
                continue
            if not exited and not searches and (city := exit_city(im)):
                tap(*city, 6)
                exited = True
                continue
        if stop.wait(1):
            raise InterruptedError
    if searches:
        raise ReportRetry("点击放大镜后未确认搜索面板")
    raise ReportRetry("出城后未找到搜索入口" if exited else "未找到搜索入口或出城按钮")


class Quest(NamedTuple):
    level: int
    done: int
    total: int
    source: str = ""
    comparison: str = "以上"

    def search_target(self, policy):
        return self.level

    @property
    def key(self):
        return self.source, self.level, self.total, self.comparison


@dataclass
class ReportTurn:
    """Evidence shared by all visits to the report in one desktop session."""
    pending: Quest | None = None
    completed_before_claim: Quest | None = None
    deferred: bool = False
    rotating: bool = True


def priority(item):
    """Higher minimum levels first, then fewer remaining actions."""
    return item.done >= item.total, -item.level, item.total - item.done


def select_task(report, previous=None, dispatched=False):
    if previous:
        match = next((q for q in report if q.key == previous.key), None)
        if not match or match.done < previous.done + int(dispatched):
            raise ReportRetry("任务进度未增加或任务变化，暂停出征")
    if not report:
        raise ReportRetry("没有识别到流寇任务，暂停出征")
    return min(report, key=priority)


def parse_quest(text):
    # Only accept a complete single-player objective. A beacon row needs its own route.
    text = re.sub(r"\((\d{1,4}/\d{1,4})\)$", r"\1", text)
    target = r"(?P<level>\d{1,2})级(?P<qualifier>及以上|以上)?的?[流贼]寇"
    times = r"(?P<count>\d{1,4})次"
    for body in (times + target, target + times):
        match = re.fullmatch("击败" + body + r"(?P<done>\d{1,4})/(?P<total>\d{1,4})", text)
        if match:
            level, required, done, total = map(int, match.group("level","count","done","total"))
            if level and required == total and 0 <= done <= total and total > 0:
                return Quest(level, done, total, comparison=match["qualifier"] or "")


def wait_profile(reader, frame, hit, tap, stop, log):
    """Retry a missed map tap once. A profile or popup ends that retry window."""
    dismissed = retried = False
    previous = None
    for _ in range(12):
        if stop.is_set():
            raise InterruptedError
        image = frame()
        if hit(image, 23, 26, 494, 21, 27, 20):
            return image
        if not dismissed and not retried and hit(image, 34, 384, 806, 52, 31, 22):
            avatar = control(image, "头像")
            if avatar == previous:
                retried = True
                log("头像页 · 连续两帧仍在城外地图，重新点击头像一次")
                tap(*avatar, 4)
                continue
            previous = avatar
        elif not dismissed:
            previous = None
            prompt = (182, 766, 110, 33)
            # At high DPI, excess side padding can make OCR drop the first glyph.
            prompts = ((prompt, 3), ((191, 766, 95, 30), 2), (prompt, 2), (prompt, 4))
            if (any(reader.read(image, box, scale) == "点击继续" for box, scale in prompts)
                    and any(re.fullmatch(r"[1-9]\d*人觉得你很赞[!！]?",
                                         reader.read(image, (133, 517, 210, 56), s))
                            for s in (2, 3, 4))):
                log("头像页 · 关闭「广受赞誉」提示，继续核对体力")
                dismissed = True
                x, y, w, h = prompt
                tap(x + w//2, y + h//2, 1.5)
                continue
        if stop.wait(1.5):
            raise InterruptedError
    raise RuntimeError("头像页未就绪，未找到体力图标，请检查弹窗")


def stamina(reader, frame):
    from infrastructure.ocr import text_pixels
    digits = text_pixels(frame,(48,502,53,13)).min(axis=2)
    votes = Counter()
    for scale in (5, 4, 6, 3, 7):
        enlarged = cv2.resize(digits,(53*scale,13*scale),interpolation=cv2.INTER_CUBIC)
        for threshold in (150, 170, 190, 140, 200):
            mask = np.where(enlarged > threshold, 0, 255).astype(np.uint8)
            padded = np.pad(mask, 30, constant_values=255)
            raw = reader.read(padded, (0,0,padded.shape[1],padded.shape[0]), 1)
            match = re.fullmatch(r"(-?\d{1,3})/200", raw)
            if match:
                value = int(match[1])
                votes[value] += 1
        if len(votes) >= 1 and scale != 5:
            value, count = votes.most_common(1)[0]
            if count >= 3 and count * 4 >= sum(votes.values()) * 3:
                return value
    return None


def task_strips(image):
    yield (12, 148, 455, 40), 216, (4, 5, 3)
    # Locate the beige title strips even when the list stops between rows.
    patch = image[:, 26:451].astype(np.int16)
    mask = np.max(np.abs(patch - [200, 206, 225]), axis=2) < 20
    lines = np.flatnonzero(mask.mean(axis=1) > .38)
    for group in np.split(lines, np.flatnonzero(np.diff(lines) > 1)+1):
        if not 18 <= len(group) <= 42 or not 152 < group[0] < 685:
            continue
        y = int(group[0])
        yield (15,y-2,440,36), y + 70, (3, 4, 5)


def rows(reader, image, other=None, observe=None):
    for box, button_y, scales in task_strips(image):
        label = ""
        for scale in scales:
            text = reader.read(image, box, scale)
            label = label or text
            quest = parse_quest(text)
            if quest:
                label = text
                yield quest, button_y
                break
            if other is not None and text and button_y <= 690:
                from game_packs.sgbh.tasks.report.report_goals import parse_goal
                goal = parse_goal(text)
                if goal:
                    other.append((goal, box, button_y, scale))
                    label = text
                    break
            if (button_y != 216 and text and '击败' not in text and '流寇' not in text
                    and not (other is not None and re.search("居民|训练|级以上|武场|切磋|装备|武器|讨伐|采集|研究|科技|招募|捐助|武将|传奇装", text))):
                break
        if observe and (button_y == 216 or button_y >= 250):
            observe(label, button_y)


# These rectangles select samples from archived images only. Search the live frame.
CONTROL_SAMPLES = {
    "返回": [(23, 32, 784, 60, 34), (10, 34, 789, 62, 34)],
    "流寇": [(7, 17, 764, 46, 24)],
    "加级": [(7, 385, 544, 38, 38)],
    "减级": [(7, 52, 544, 38, 38)],
    "攻击": [(9, 217, 284, 44, 40)],
    "平均分配": [(10, 45, 624, 84, 26)],
    "清空兵力": [(10, 194, 624, 86, 24)],
    "出征": [(31, 191, 803, 90, 24)],
    "欢迎": [("welcome", 148, 630, 174, 58)],
}


def avatar_frame(image):
    """Locate the gold rim on the calibrated game view, excluding the portrait and red dot."""
    return (_avatar_rim(image, reference("raid34")[14:77, 7:70])
            or _avatar_rim(image, game_sample("avatar_ornate"))
            or _floral_avatar(image))


def _floral_avatar(image):
    """Use the badge as anchor on the calibrated view, then require four lit edges."""
    badge = match_icon(image[:110, :160], reference("raid34")[28:61, 73:113], .8, (1,))
    if not badge:
        return None
    x, y = badge[0] - 55, badge[1]
    if min(x, y) < 31:
        return None
    rim = image[y-31:y+32, x-31:x+32]
    b, g, r = cv2.split(rim.astype(np.int16))
    coral = (r > 205) & (r-g > 33) & (r-b > 38) & (g > 68)
    edges = (coral[:6], coral[-6:], coral[:, :6], coral[:, -6:])
    if min(edge.mean() for edge in edges) >= .4 and coral[8:-8, 8:-8].mean() < .3:
        return x, y, 1
    return None


def _avatar_rim(image, rim):
    area = image[:155, :195]
    mask = np.ones(rim.shape[:2], np.uint8)
    mask[5:-5, 5:-5] = 0
    mask[:17, -15:] = 0
    # Absolute colour error also rejects a dimmed map behind a popup.
    best, point = 32**2, None
    for scale in (1, .9, 1.1, 1.17, 1.25):
        template = cv2.resize(rim, None, fx=scale, fy=scale)
        h, w = template.shape[:2]
        if h > area.shape[0] or w > area.shape[1]:
            continue
        edge = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)
        scores = cv2.matchTemplate(area, template, cv2.TM_SQDIFF, mask=edge)
        error, _, (x, y), _ = cv2.minMaxLoc(scores)
        mse = error / (3 * cv2.countNonZero(edge))
        if mse < best:
            best = mse
            point = x + w//2, y + h//2, scale
    return point


def control(image, name):
    if name == "搜索":
        button = search_button(image)
        if button:
            return button
        raise RuntimeError("未确认搜索面板的搜索按钮，停止点击")
    if name == "头像":
        frame = avatar_frame(image)
        if frame is None:
            raise RuntimeError("未识别左上角头像金框，请检查遮挡或弹窗，停止点击")
        x, y, scale = frame
        # The badge is 55 pixels right of the rim centre. Ignore its notification dot.
        left, top = x + round(35*scale) - 6, y - round(17*scale) - 6
        nearby = image[top:top+round(33*scale)+12, left:left+round(40*scale)+12]
        if match_icon(nearby, reference("raid34")[28:61, 73:113], .8, (scale,)):
            return x, y
        raise RuntimeError("未确认左上角头像右侧的徽章，停止点击")
    for sample, x, y, w, h in CONTROL_SAMPLES[name]:
        template = reference(f"raid{sample}")[y:y+h, x:x+w]
        point = match_icon(image, template, .85, (1, .97, 1.03))
        if point:
            return point
    raise RuntimeError(f"未识别到{name}控件，停止点击")


def dismiss_search(image, tap):
    x, y = control(image, "搜索")
    tap_clear_snow(image, tap, x - 140, y - 218)


def tap_clear_snow(image, tap, x, y):
    # The target occupies the centre. Use clear snow between it and the queue drawer.
    if 80 <= x <= 112 and 405 <= y <= 440:
        patch = image[y-8:y+9,x-8:x+9]
        day = reference("raid9")[414:431,89:106]
        # Night snow is blue. Check both colour and texture to exclude units and trees.
        night = (np.max(np.abs(patch.mean(axis=(0,1)) - (194,130,108))) < 12
                 and patch.std(axis=(0,1)).max() < 7)
        if night or cv2.absdiff(patch, day).mean() < 14:
            tap(x, y, 1.5)
            return
        # Overlapping drawer and search controls can also open the sheet
        # before any target has been selected.
        from game_packs.sgbh.navigation.town_queue import drawer_handle
        portrait = match_icon(image[76:158,92:175], reference("raid9")[78:156,94:173], .90, (1,))
        sheet = search_panel(image)
        yellow = cv2.inRange(patch, (0,190,207), (55,237,255))
        bandit = (portrait and cv2.countNonZero(yellow) > 160 and (sheet or town_button(image))
                  and match_icon(image[277:331,199:276], reference("raid9")[284:324,217:261], .88, (1,)))
        # At dusk the same snow is pink. Require both card controls as
        # well as uniform colour before using this additional background.
        if (portrait and (sheet or town_button(image))
                and patch.std(axis=(0,1)).max() < 7
                and np.max(np.abs(patch.mean(axis=(0,1)) - (205,146,126))) < 10
                and match_icon(image[277:331,199:276], reference("raid9")[284:324,217:261], .88, (1,))):
            tap(x, y, 1.5)
            return
        if sheet and not portrait and drawer_handle(image):
            # An expanded march list can cover both the original snow and
            # magnifier. Stay between that list and the centered target.
            lens = search_icon(image)
            for cy in (335,320,290):
                snow = image[cy-14:cy+15,174:203]
                if snow.std(axis=(0,1)).max() >= 7:
                    continue
                colour = snow.mean(axis=(0,1))
                # Require a visible magnifier for the two twilight tints.
                if (np.max(np.abs(colour - (250,216,206))) < 12 or
                        (lens and any(np.max(np.abs(colour - tint)) < 10
                                      for tint in ((246,182,171),(201,134,137))))):
                    tap(188,cy,1.5)
                    return
        if bandit or (sheet and not portrait and drawer_handle(image) and search_icon(image)):
            snow = image[419:448,365:394]
            # Day, night and dawn have different snow tints.
            colours = (day.mean(axis=(0,1)), (194,130,108), (205,146,126), (202,135,137))
            if (snow.std(axis=(0,1)).max() < 7 and
                    any(np.max(np.abs(snow.mean(axis=(0,1)) - c)) < 10 for c in colours)):
                tap(379,433,1.5)
                return
    raise ReportRetry("未确认搜索目标左侧的空白区域，停止点击")


def report_map(image):
    """Both map controls and a normally lit scroll must be visible, even at night."""
    if not (town_button(image) or exit_city(image)):
        return False
    return report_point(image) is not None


def task_control(image, name, row=None):
    if name == "tasks":
        point = report_point(image)
        if point and (town_button(image) or exit_city(image)):
            return point
        raise ReportRetry("未识别地图上的任务奏报卷轴")
    icon = reference("tab_" + name)
    top, bottom = (max(0,row-42), row+42) if row else (0, len(image))
    point = match_icon(image[top:bottom], icon, .84, (1, .96, 1.04))
    if name == "go" and row:
        # Native and resampled 前往 labels differ slightly. Check the button
        # colour as well as correlation, row position and the caller's OCR.
        if not point:
            match = match_icon(image[top:bottom,332:465], reference("main_go"), .80, (1,.96,1.04))
            if match:
                point = match[0]+332,match[1]
        if point and 350 < point[0] < 450 and abs(point[1]+top-row) <= 12:
            x,y = point[0],point[1]+top
            button = cv2.cvtColor(image[y-15:y+15,x-43:x+43], cv2.COLOR_BGR2HSV)
            if np.mean(cv2.inRange(button,(85,110,112),(111,255,255)) > 0) > .60:
                return x,y
        point = None
    if not point:
        raise ReportRetry(f"任务控件未识别，停止点击 ({name})")
    return point[0], point[1]+top


def reward_buttons(reader, image, title):
    """Only inspect complete green action buttons in the task list's right column."""
    top = 174 if title == "主线任务" else 254
    area = image[top:714, 332:465]
    green = cv2.inRange(cv2.cvtColor(area, cv2.COLOR_BGR2HSV), (32,100,90), (90,255,255))
    contours = cv2.findContours(green, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    for x,y,w,h in sorted(map(cv2.boundingRect, contours), key=lambda box: box[1]):
        if not (85 <= w <= 118 and 33 <= h <= 48 and 0 < y < len(area)-h):
            continue
        if np.mean(green[y:y+h,x:x+w] > 0) < .55:
            continue
        box = (332+x, top+y, w, h)
        if any(re.fullmatch(r"领取[·•.。]?", reader.read(image,box,scale)) for scale in (4,5,3)):
            yield box[0]+w//2, box[1]+h//2


def report_title(reader, image):
    titles = ("主线任务", "日常任务")
    title = reader.read(image, (172,67,136,46))
    if title == "剧情任务" and _report_controls(image, story=True):
        return title
    if title in titles:
        return title
    # The wide crop can include the decorative border. Never infer the
    # active tab from the two labels at the bottom, which are always present.
    source = getattr(image, "source_pixels", None)
    if isinstance(source, np.ndarray) and source.ndim >= 2 and source.shape[1] < 476:
        box = (187,70,102,36)
        candidate = reader.read(image, box, 3)
        if candidate in titles and reader.read(image, box, 4) == candidate:
            return candidate


def _report_controls(image, story=False):
    # Recovery requires the two tabs and the close control in their own regions.
    for name, left, top, right, bottom in (("close",420,64,476,113),
                                          ("main",175 if story else 0,710,302,780),
                                          ("daily",227,710,476,780)):
        point = match_icon(image[top:bottom,left:right], reference("tab_"+name), .84, (1,.96,1.04))
        if not point:
            return
        if name == "close":
            close = (point[0]+left,point[1]+top)
    return close


def report_close(reader, image):
    close = _report_controls(image)
    if close and report_title(reader, image):
        return close


def task_page(reader, frame, tap, stop, title, after_claim=False, *, initial=None):
    for _ in range(12):
        if stop.is_set():
            raise InterruptedError
        image = initial if initial is not None else frame()
        initial = None
        if after_claim:
            more = match_icon(image[400:], reference("main_next"), .88, (1,.96,1.04))
            if more:
                tap(more[0],more[1]+400,1.5)
                after_claim = False
                continue
        if (report_title(reader,image) == title
                and np.mean(image[310:690,:,1] > 180) > .2):
            return image
        if stop.wait(2):
            raise InterruptedError
    raise ReportRetry("任务面板未就绪")


def same_report_page(previous, region, before, current):
    if previous is None:
        return False
    delta = cv2.absdiff(previous, region)
    if delta.mean() < 2:
        return True
    # Minor resampling changes between browser and canvas captures. Ignore
    # pinned headers, empty OCR and clipped rows when comparing scroll positions.
    return (len(before) == len(current) >= 2 and len({t for t,_ in before}) >= 2
            and all(t == u and abs(y-z) <= 3 for (t,y),(u,z) in zip(before,current))
            and delta.mean() < 5 and np.percentile(delta,95) < 18)


def task_list_view(image):
    # Average subpixel differences between canvas PNGs and browser crops.
    # Only the end-of-list comparison uses this thumbnail, never OCR or input.
    return cv2.resize(image[310:699,15:345], (55,65), interpolation=cv2.INTER_AREA)


def wait_report_scroll(before, frame, stop):
    """Shorten the settling delay only when a new list position has stopped moving."""
    from infrastructure.sampling import frame_id, fresh_after
    started = time.monotonic()
    # A slow browser capture may itself take longer than the entire delay.
    # Two probes are useful only when they can fit in the remaining budget.
    if frame_id(before) is not None and (before.metadata.get("elapsed_ms") or 0) < 1250:
        if stop.wait(.65):
            raise InterruptedError
        first = frame()
        if fresh_after(before,first) and time.monotonic()-started < 1.95:
            view = task_list_view(first)
            if cv2.absdiff(view,task_list_view(before)).mean() >= 5:
                if stop.wait(.3):
                    raise InterruptedError
                second = frame()
                if fresh_after(first,second) and cv2.absdiff(view,task_list_view(second)).mean() < 2:
                    return second
    # Delayed gestures, repeated frames and the bottom of the list keep the
    # full delay. Callers still verify the panel title and end-of-list evidence.
    if stop.wait(max(0,3.5-(time.monotonic()-started))):
        raise InterruptedError


def _report_home(image, frame, tap, stop, log):
    from game_packs.sgbh.navigation.home_actions import check_home
    try:
        return check_home(image, frame, tap, stop, log)
    except RuntimeError as error:
        from browser_connection import PageLoading
        if not isinstance(error, PageLoading):
            raise
        # Stay inside hunt's retry loop, including its outstanding dispatch.
        raise ReportRetry(str(error)) from error


def read_task(phone, reader, frame, tap, stop, log, navigate=True, main=None, eligible=None,
              *, claim_rewards=False, on_completed=None, _reward_attempts=None, _resume_main=False, opened=False):
    """A running report may claim green rewards without following any 前往."""
    from game_packs.sgbh.navigation.town_queue import is_drawer_open, scan_town_queues
    from game_packs.sgbh.tasks.report.main_task import task_source
    from game_packs.sgbh.tasks.report.report_goals import scan_note
    if not navigate:
        main = None
    found = {}
    # Switching tabs or reopening after a task may show the same unconfirmed reward.
    attempts = {} if _reward_attempts is None else _reward_attempts
    can_claim = navigate or claim_rewards
    claim_before_switch = can_claim and current_rules().claim_before_tab_switch

    seen_scans = set()

    def record_rows(image, title, *, completed_only=False, other=None, screen=1, anchors=None):
        from game_packs.sgbh.tasks.report.report_goals import parse_goal, scan_label, scan_note, unmatched_scan_reason, visible_progress
        from game_packs.sgbh.vision.visual_controls import green_tick
        from game_packs.sgbh.tasks.report.main_task import objective, task_source, visit_key, equipment_skip, cultivation_skip
        from game_packs.sgbh.tasks.daily.daily import daily_visits

        def observe(text, y):
            if anchors is not None and 310 <= y <= 680 and len(text) >= 4:
                anchors.append((text,y))
            if title == "日常任务" and y == 216:
                return
            goal = parse_goal(text)
            source = task_source(title,y)
            kind = goal.kind if goal else objective(text) if source == "主线任务" else None
            visit = visit_key(goal) if goal else kind
            status = cv2.cvtColor(image[y-22:y+25,363:439], cv2.COLOR_BGR2HSV)
            if y > 690:
                reason = "本屏未显示完整，等待下屏核对"
            elif green_tick(status):
                reason = "已显示完成，不再前往"
                if (can_claim and title == "日常任务" and text == "完成3次普通招募"
                        and current_rules().skip_completed_recruit
                        and getattr(phone,"recruit_complete_day",None) != date.today()
                        and all(reader.read(image,(15,y-72,440,36),s) == text for s in (3,4))):
                    phone.recruit_complete_day = date.today()
                    log("免费招募 · 今日普通招募进度已满，已核实同行绿勾")
            elif (progress := visible_progress(text)) and progress[0] >= progress[1]:
                reason = "进度显示达标，不再前往" if progress[0] == progress[1] else "未执行，进度读数超出目标值"
            elif not navigate:
                reason = "本次不前往，仅扫描或领奖"
            elif quest := parse_quest(text):
                reason = ("本次仅登记流寇，未安排该目标出征" if eligible is not None and
                          not eligible(quest._replace(source=source)) else
                          "流寇任务等扫描全部列表后另行核对")
            elif not kind:
                reason = unmatched_scan_reason(text)
            elif not main or kind not in main.policy.main_objectives:
                reason = "未执行，本次未启用"
            elif goal and goal.quality == "传奇" and goal.title.endswith("装备"):
                reason = "未执行，跳过传奇装备持有任务"
            elif kind in ("招募","同盟捐助","居民事件") and source != "日常任务":
                reason = "未执行，该玩法仅从日常任务执行"
            elif kind == "训练" and (not main.policy.train_troops or main.build_db is None):
                reason = "未执行，训兵开关关闭或缺少兵营记录库"
            elif kind == "同盟捐助" and not main.policy.alliance_donation_limit:
                reason = "未执行，捐助上限为零"
            elif kind == "武器" and goal and (skip := equipment_skip(main, goal)):
                reason = "未执行，" + skip
            elif kind in ("武将","升星") and goal and (skip := cultivation_skip(goal)):
                reason = "未执行，" + skip
            elif kind == "采集" and goal.resource in main.gather_pending:
                reason = "已尝试，派遣结果待核实，不重复派遣该资源"
            elif kind == "采集" and goal.resource in main.gather_tried:
                reason = "未执行，该资源本轮已检查，不重复前往"
            elif kind == "采集" and kind in main.tried:
                reason = "未执行，先前采集需核实队列或派遣结果，本资源尚未尝试"
            elif kind == "采集" and main.gather_sent >= main.policy.gather_limit:
                reason = "未执行，本轮采集派遣额度已用完"
            elif kind == "建筑" and main.retry_target and not main.attempted:
                reason = "待重新前往一次，首次未定位建筑操作"
            elif visit in main.tried:
                reason = "未执行，本轮已尝试或检查"
            elif daily_visits() is not None and visit in daily_visits():
                reason = "未执行，其他任务组本轮已尝试该玩法"
            else:
                reason = "待核对同行前往"
            label = scan_label(reader, image, text, y-72)
            scan_note(log, seen_scans, source, screen, label, reason, y)

        visible = {}
        observer = observe if not completed_only else None
        for quest, button_y in rows(reader,image,other,observer):
            # One claim can remove several rewards, including rows other than the one tapped.
            if completed_only and quest.done != quest.total:
                continue
            source = "支线任务" if title == "主线任务" and button_y != 216 else title
            quest = quest._replace(source=source)
            if completed_only and on_completed:
                on_completed(quest)
            if found.get(quest.key) != quest:
                log(f"{source} · {quest.level}级{quest.comparison}流寇 {quest.done}/{quest.total}" +
                    (" · 已完成" if quest.done == quest.total else ""))
            found[quest.key] = quest
            visible[quest] = button_y
        return visible

    def claim_visible(image, title, screen=1):
        if main and isinstance(getattr(main, "research_check", None), tuple):
            from game_packs.sgbh.tasks.city.research import check_progress
            check_progress(main, phone, image, title)
        attempted_rewards = attempts.setdefault(title, [])
        before = len(attempted_rewards)
        while can_claim:
            for x,y in reward_buttons(reader, image, title):
                # Consecutive objectives can have identical art and only one different glyph.
                name = reader.read(image,(17,y-68,315,38),4)
                row = cv2.resize(image[y-64:y+22,20:328],(77,22),interpolation=cv2.INTER_AREA)
                if not any((name == old_name if name and old_name else cv2.absdiff(row,old).mean() < 2)
                           for old_name,old in attempted_rewards):
                    break
            else:
                break
            if len(attempted_rewards) >= 64:
                raise RuntimeError("任务奖励列表持续变化，暂停领取")
            record_rows(image, title, completed_only=True)
            if main and main.arena_check:
                main.arena_reward(image, title, y)
            if stop.is_set():
                raise InterruptedError
            attempted_rewards.append((name,row))
            scan_note(log,seen_scans,task_source(title,y if title != "主线任务" or y > 260 else 216),
                      screen,name,"已核实同行领取按钮，任务已完成，开始领奖",y)
            log(f"{title} · 点击领取已完成任务奖励" + (f" · {name}" if name else ""))
            # A verified green reward on this exact row proves completion,
            # independently of whether the claim itself succeeds.
            if (title == "日常任务" and name == "完成3次普通招募"
                    and reader.read(image,(17,y-68,315,38),3) == name):
                phone.recruit_complete_day = date.today()
                log("免费招募 · 今日普通招募进度已满，已核实同行领取按钮")
            tap(x,y,1.5)
            image = task_page(reader, frame, tap, stop, title, after_claim=True)
        return image, len(attempted_rewards) != before

    # The game draws the HUD before the map and the offline-reward overlay.
    if stop.wait(3):
        raise InterruptedError
    image = frame()
    if opened:
        if not report_title(reader,image):
            raise ReportRetry("每日必做未打开主线或日常任务")
    else:
        if not can_claim and welcome(image):
            raise ReportRetry("欢迎回家弹窗遮挡奏报，扫描不领取，请关闭后再扫描")
        if is_drawer_open(image):
            scan_town_queues(phone, reader, frame, tap, stop, log)
            image = frame()
            if is_drawer_open(image):
                raise ReportRetry("等待队列栏收起后再打开奏报")
        if claim_rewards and getattr(phone, "mode", None) == "background":
            # This is also the boundary between consecutive main objectives.
            image = _report_home(image, frame, tap, stop, log)

        if (main and getattr(phone, "mode", None) == "background"
                and "居民事件" in main.policy.main_objectives and "居民事件" not in main.tried):
            from game_packs.sgbh.tasks.city.resident import event_point, handle_event
            if event_point(image):
                from contextlib import closing
                from game_packs.sgbh.tasks.daily.daily import Daily
                main.tried.add("居民事件")
                resident_daily = Daily(phone, reader, stop=stop, log=log)
                with closing(resident_daily.db):
                    try:
                        handle_event(main, resident_daily)
                    except ReportRetry as error:
                        log(str(error))
                        if not main.recover_map:
                            raise
                        main.recover_map(wait_queue=False)
                image = frame()

        def city_report(image):
            log("奏报 · 城外未找到可用卷轴，检查城镇入口")
            image = return_to_town(image, frame, tap, stop, log)
            if is_drawer_open(image):
                scan_town_queues(phone, reader, frame, tap, stop, log)
                image = frame()
                if is_drawer_open(image):
                    raise ReportRetry("等待城内队列栏收起")
            return task_control(image, "tasks")

        try:
            point = task_control(image, "tasks")
        except ReportRetry:
            point = city_report(image)
        for attempt in range(3):
            if stop.is_set():
                raise InterruptedError
            tap(*point, 4)
            image = frame()
            if report_title(reader,image):
                break
            if stop.wait(3):
                raise InterruptedError
            image = frame()
            if report_title(reader,image):
                break
            if attempt == 1 and getattr(phone, "mode", None) == "background" and town_button(image):
                point = city_report(image)
                continue
            if attempt or not report_map(image):
                raise ReportRetry("任务面板未打开，请确认地图状态")
            point = task_control(image, "tasks")
            log("奏报 · 首次点击后仍在地图，已核实卷轴，重新打开一次")
    # After a side objective the daily list may already have been scanned
    # end to end. Finish the main tab first, then re-read daily rewards once.
    main_first = bool(main and (not main.attempted or _resume_main))
    for tab in ((1,0) if main_first else (0,1)):
        first = frame()
        title = report_title(reader,first)
        if title not in ("日常任务","主线任务","剧情任务"):
            if stop.wait(3):
                raise InterruptedError
            first = frame()
            title = report_title(reader,first)
        if title != ("主线任务" if tab else "日常任务"):
            if title == "剧情任务":
                # Only leave the story tab. Never scan its rows for rewards or navigation.
                image = first
                log("奏报 · 识别到剧情任务，切换到" + ("主线任务" if tab else "日常任务"))
            elif title not in ("日常任务","主线任务"):
                raise ReportRetry("任务标签无法确认")
            elif claim_before_switch:
                image = task_page(reader, frame, tap, stop, title)
                image, _ = claim_visible(image, title)
            else:
                image = frame()
            tap(*task_control(image, "main" if tab else "daily"), 4)
        previous = None
        stationary = 0
        before_rows = []
        title = "主线任务" if tab else "日常任务"
        limit = current_rules().report_scan_limit
        settled = None
        for page in range(limit):
            image = task_page(reader, frame, tap, stop, title, initial=settled)
            settled = None
            image, claimed = claim_visible(image, title, page+1)
            if claimed:
                previous = None
                stationary = 0
            tried_before = main.tried.copy() if main and isinstance(main.tried, set) else set()
            if main:
                main.phone = phone
            try:
                other = [] if main else None
                anchors = []
                visible = record_rows(image,title,other=other,screen=page+1,anchors=anchors)
                acted = tab and page == 0 and main and not main.attempted and main.attempt(image)
                if not acted:
                    acted = other and main.follow(phone,image,title,other,
                        on_decision=lambda goal,y,reason: scan_note(
                            log,seen_scans,task_source(title,y),page+1,
                            f"{goal.title}{goal.done}/{goal.total}",reason,y))
            except ReportRetry as error:
                # Only resume after a newly attempted objective. Preserve all
                # journals and tried flags across the recursive scan.
                failed = main.tried - tried_before if main else set()
                if not failed or not main.recover_map or stop.is_set():
                    raise
                log(f"奏报 · {error}，跳过{'、'.join(sorted(failed))}，恢复后继续扫描")
                main.recover_map(wait_queue=False)
                acted = True
            if acted:
                log("已返回地图，重新扫描任务奏报")
                updated = read_task(phone, reader, frame, tap, stop, log, navigate, main, eligible,
                                    claim_rewards=claim_rewards, on_completed=on_completed,
                                    _reward_attempts=attempts, _resume_main=bool(tab and (not main_first or _resume_main)))
                completed = {k:q for k,q in found.items() if q.done == q.total}
                completed.update((q.key,q) for q in updated)
                return sorted(completed.values(), key=priority)
            region = task_list_view(image)
            if same_report_page(previous,region,before_rows,anchors):
                stationary += 1
                if stationary >= 2:
                    break
            else:
                stationary = 0
            previous, before_rows = region, anchors
            if stop.is_set():
                raise InterruptedError
            if page == limit-1:
                from infrastructure.frame_diagnostics import failure
                failure(log,title,image,"滚动未确认到底", [str(row) for row in anchors])
                raise IncompleteReport(f"{title}已扫描{limit}屏，仍未确认到底，暂停")
            log(f"奏报 · {title} · 已检查第{page+1}屏，继续下滑")
            phone.request("scrollQuest")
            settled = wait_report_scroll(image,frame,stop)
    report = sorted(found.values(), key=priority)
    # Keep all progress evidence, but never follow 前往 for a deferred target.
    pending = [q for q in report if q.done < q.total and (eligible is None or eligible(q))]
    for index, q in enumerate(pending, 1):
        log(f"优先级 {index} · {q.source} · {q.level}级流寇 {q.done}/{q.total}，剩余{q.total-q.done}次")
    y = visible.get(pending[0]) if pending and navigate else None
    if pending and navigate and main and getattr(phone,"mode",None) == "background":
        goal = pending[0]
        wanted = "日常任务" if goal.source == "日常任务" else "主线任务"
        if not y or y >= 690:
            # The highest priority row may have scrolled off screen. Switch
            # tabs to restart the list, then locate the same progress again.
            for dest in (("主线任务" if wanted == "日常任务" else "日常任务"), wanted):
                if dest == title:
                    continue
                tap(*task_control(image,"main" if dest == "主线任务" else "daily"),2)
                title = dest
                image = task_page(reader,frame,tap,stop,title)
            previous = None
            for page in range(limit):
                y = record_rows(image,title,screen=page+1).get(goal)
                if y and y < 690:
                    break
                view = task_list_view(image)
                if page == limit-1 or previous is not None and cv2.absdiff(previous,view).mean()<2:
                    break
                previous = view
                phone.request("scrollQuest")
                if stop.wait(2):
                    raise InterruptedError
                image = task_page(reader,frame,tap,stop,title)
        fresh = task_page(reader,frame,tap,stop,wanted)
        if not y or y >= 690 or record_rows(fresh,wanted).get(goal) != y:
            tap(*task_control(fresh,"close"),2)
            raise ReportRetry("未重新核实流寇任务行，暂缓出征")
        image = fresh
    if y and y < 690 and (reader.read(image,(349,y-23,107,46)) == "前往" or
                          reader.read(image,(348,y-23,104,39),4) == "前往"):
        tap(*task_control(image, "go", y), 3)
    else:
        tap(*task_control(image, "close"), 2)
        if pending and navigate and main and getattr(phone,"mode",None) == "background":
            raise ReportRetry("流寇任务未确认同行前往，不从地图盲搜")
    return report


def search_level(reader, image):
    raw = reader.read(image,(173,519,135,33),4)
    match = re.fullmatch(r"搜索等级:(\d{1,2})级",raw)
    if not match:
        raise RuntimeError("未确认搜索等级 " + raw)
    return int(match[1])


def queue_count(reader, image):
    # Names behind the translucent queue header can extend into its margins.
    # Isolate the white digits first, keeping the larger crop for older canvases.
    for box, scale, threshold in (((139,201,31,20), 3, 160),
                                  ((139,201,31,20), 4, None),
                                  ((136,198,39,27), 3, None),
                                  ((136,198,39,27), 5, None)):
        raw = reader.read(image, box, scale, threshold)
        if re.fullmatch(r"[0-9]/[1-9]",raw) and raw[0] <= raw[2]:
            return raw
    return ""


def available_world_march(reader, frame):
    """Read-only result recovery: two fresh map frames with a verified free queue."""
    from infrastructure.sampling import fresh_after
    from game_packs.sgbh.navigation.town_queue import queue_map
    before = frame()
    if (not isinstance(before,np.ndarray) or before.shape != (846,476,3)
            or queue_map(before) != "城外" or search_panel(before)):
        return
    count = queue_count(reader,before)
    if not count or int(count[0]) >= int(count[2]):
        return
    after = frame(.4)
    if (isinstance(after,np.ndarray) and after.shape == (846,476,3)
            and fresh_after(before,after) and queue_map(after) == "城外" and not search_panel(after)
            and queue_count(reader,after) == count):
        return count


def queue_offer_close(reader, image):
    """Only the X on the extra march queue offer, never its action buttons."""
    point = match_icon(image[226:331,400:470], reference("tab_close"), .92, (1,))
    if point:
        y = point[1] + 226
        if (reader.read(image, (176,y-18,124,36), 3) == "出征队列"
                and reader.read(image, (99,y+33,270,35), 3) == "您可以通过以下途径获得行军队列"):
            return point[0] + 400, y
    return None


def full_queue_on_map(reader, image):
    if not town_button(image) or search_panel(image):
        return False
    count = queue_count(reader, image)
    return bool(count) and count[0] == count[2]


def dispatch_cost_confirmed(reader, image):
    # OCR can render the gold stamina icon between the label and cost as punctuation.
    for scale in (4, 3, 5):
        text = reader.read(image, (165,805,145,32), scale)
        match = re.fullmatch(r"出征、?([0-9]+)", text)
        if match:
            return match[1] == "10"
    return False


def town_queue_check(phone, reader, frame, tap, stop, log, *, on_wait=None):
    """Try the drawer on the current map before considering a trip back to town."""
    from game_packs.sgbh.navigation.town_queue import drawer_handle, is_drawer_open, queue_map, scan_town_queues
    revisit_after = 0

    def drawer(location):
        count = scan_town_queues(phone, reader, frame, tap, stop, log)
        current = frame()
        if location == "城外" and search_panel(current):
            # A guided magnifier can intercept the drawer handle. Do not tap
            # the same position again or use the obscured march count.
            log("城外 · 队列箭头被搜索引导覆盖，关闭搜索后回城核对")
            dismiss_search(current, tap)
            current = frame()
            if queue_map(current) != location or is_drawer_open(current):
                raise ReportRetry("搜索引导关闭后未确认原地图")
            return current, None
        if queue_map(current) != location or is_drawer_open(current):
            raise ReportRetry("未确认原地图和队列栏已收起")
        if count is not None:
            used, total = count
            if 0 <= used <= total and 1 <= total <= 9:
                return current, f"{used}/{total}"
        return current, ""

    def recover(image):
        nonlocal revisit_after
        # A delayed search sheet can cover the map after the first HUD read.
        if search_panel(image):
            dismiss_search(image, tap)
            image = frame()
            if search_panel(image) or not town_button(image):
                raise ReportRetry("等待搜索面板收起后再读行军队列")
        if town_button(image):
            if queue_map(image) == "城外" and guided_search_hint(image):
                log("城外 · 搜索引导挡住队列入口，直接回城核对")
                count = None
            else:
                image, count = drawer("城外")
            if count:
                return image, count
            if count is None:
                return_to_town(image, frame, tap, stop, log)
                return drawer("城内")
            # Some drawers show only timers. Re-read the unobstructed world header.
            first = queue_count(reader, image)
            if first:
                if stop.wait(.6):
                    raise InterruptedError
                image = frame()
                if queue_map(image) != "城外" or is_drawer_open(image):
                    raise ReportRetry("城外地图已变化，等待复核行军栏")
                if queue_count(reader, image) == first:
                    return image, first
            # The city drawer shows the same marches. Don't reopen it just
            # because this map's drawer lists statuses instead of a ratio.
            if (report_point(image) and drawer_handle(image)) or time.monotonic() < revisit_after:
                return image, ""
        return_to_town(image, frame, tap, stop, log)
        city, count = drawer("城内")
        if count:
            return city, count
        if on_wait and on_wait(city):
            city = frame()
            if not exit_city(city):
                raise ReportRetry("关闭奏报后等待城内地图")
        log("城内 · 未核实出征占用，出城复查行军栏")
        revisit_after = time.monotonic() + 300
        return enter_world(city, frame, town_button, tap, stop, log), ""

    return recover


def wait_for_teams(reader, frame, hit, stop, log, **options):
    current, waited, _ = verified_teams(reader, frame, hit, stop, log, **options)
    return current, waited


def verified_teams(reader, frame, hit, stop, log, *, image=None,
                   started_day=None, expected_total=None, reason=None, timeout=None, free_slot=False,
                   recover=None, label="流寇", retry_after=None, on_wait=None, defer_busy=False):
    """Require two clear readings. Task reports may use an available slot."""
    from game_packs.sgbh.navigation.town_queue import is_drawer_open
    started_day = date.today() if started_day is None else started_day
    if timeout is None:
        timeout = current_rules().report_hours * 3600
    deadline = time.monotonic() + timeout
    invalid = empty = 0
    reads_left = current_rules().handoff_queue_reads if defer_busy else None
    waited = False
    last_count = None
    next_log = 0
    while True:
        if stop.is_set():
            raise InterruptedError
        if date.today() != started_day:
            raise ReportRetry("等待队伍期间已跨日，需要重新核对任务")
        if time.monotonic() >= deadline:
            raise RuntimeError("等待队伍达到本次运行时限，任务已停止")
        if reason is not None:
            message = reason()
            if message:
                raise ReportRetry("等待队伍期间暂停：" + message)
        current = frame() if image is None else image
        image = None
        world = hit(current,34,384,806,52,31,22)
        opened = recover and world and is_drawer_open(current)
        count = queue_count(reader, current) if world and not opened else ""
        verified = False
        if recover and not count and (opened or invalid >= 2 or (not world and exit_city(current))):
            # A strategic map has a town button but no march header. Never infer zero.
            current, count = recover(current)
            verified = bool(count)
            if not count:
                # Navigating out of town is not a wait for a returning march.
                # Verify the new world header twice within the same read budget.
                if defer_busy and not world and hit(current,34,384,806,52,31,22):
                    count = queue_count(reader, current) if not is_drawer_open(current) else ""
                    log(f"{label} · 已出城，复核城外行军栏")
                else:
                    waited = True
                    image = current
                invalid = 0
        if not count:
            empty = 0
            last_count = None
            invalid += 1
            if defer_busy and (waited or invalid >= 4):
                raise ReportRetry("队列尚未读清，先执行后续任务")
            if invalid == 1:
                log(f"{label} · 行军队列暂未读清，等待复核")
            if invalid >= 6 and not recover:
                raise RuntimeError("无法连续核实行军队列或城外地图，停止出征，请检查当前页面")
        else:
            invalid = 0
            used, total = map(int, count.split("/"))
            if expected_total is None:
                expected_total = total
            elif total != expected_total:
                raise ReportRetry("行军队列总数变化，重新核对游戏状态")
            if retry_after is not None and used == total and (verified or count == last_count):
                # The last free slot was taken. A return to the original number is now a change.
                retry_after = total
            if used == 0 or (free_slot and used < total and used != retry_after):
                if free_slot and count != last_count:
                    empty = 0
                empty += 1
                # The drawer scanner already verified two consistent captures.
                if empty >= 2 or verified:
                    if free_slot and retry_after is not None and retry_after != used:
                        log(f"{label} · 行军队列变化（{retry_after}/{total} → {count}），重新核对任务、体力和胜算")
                    elif free_slot:
                        log(f"{label} · 已确认空闲队列（已用 {count}）")
                    elif waited:
                        log(f"{label} · 队伍已全部返回，重新核对任务和体力后继续执行")
                    from game_packs.sgbh.tasks.daily.daily import gather_slot_available
                    gather_slot_available()
                    # A single false full reading must not turn 0 → 0 into a new attempt.
                    return current, (used != retry_after if retry_after is not None else waited), used
            else:
                empty = 0
                waited = True
                if defer_busy and (verified or count == last_count):
                    reason = "出征队列已满" if used == total else "行军队列尚未满足重试条件"
                    log(f"{label} · {reason}（已用 {count}），暂缓出征")
                    raise ReportRetry(f"{reason}，先执行后续任务")
                now = time.monotonic()
                if count != last_count or now >= next_log:
                    action = "等待全部返回，不重复派兵"
                    if free_slot:
                        action = "队列已满，等待空位" if used == total else "等待行军队列变化后再试"
                    log(f"{label} · 已有队伍出征（{count}），{action}")
                    next_log = now + 30
            last_count = count
        # Alternating readings reset both consecutive counters. Bound the whole
        # check during a handoff, after giving the final reading a chance to match.
        if reads_left is not None:
            reads_left -= 1
            if reads_left == 0:
                raise ReportRetry("队列读数不稳定，暂缓派兵，先执行后续任务")
        if on_wait and waited and not empty and on_wait(current):
            # Time can pass and troops can return during a reward sweep.
            image = last_count = None
            invalid = 0
            continue
        delay = 5 if waited or not free_slot else 1
        if verified:
            delay = 30
            invalid = 2  # Recheck the current map's drawer directly after the wait.
        if on_wait and waited and not empty:
            from game_packs.sgbh.navigation.home_actions import home_delay
            remaining = home_delay()
            if remaining:
                delay = min(delay, remaining)
        if stop.wait(.5 if empty else delay):
            raise InterruptedError


def hunt(task, phone, rules, stop, log, frame, hit, tap, require, reader, locate=None):
    policy = current_rules()
    free_slot = task.get("use_free_slot", task.get("raid3", False)) and not policy.bandit_wait_all
    started_day = date.today()
    deadline = time.monotonic() + policy.report_hours * 3600
    web = getattr(phone, "mode", None) == "background"
    continuous = web and task.get("continuous")
    state = task.get("report_turn") or ReportTurn(rotating=False)
    last_used = None
    next_rewards = 0

    def remember_completed(quest):
        if state.pending and quest.key == state.pending.key and quest.done == quest.total:
            state.completed_before_claim = quest

    def collect_while_waiting(image):
        from game_packs.sgbh.navigation.town_queue import queue_map
        # A shortcut can take several frames. Discard old queue readings even
        # when the separate report reward sweep is not due yet.
        if _report_home(image, frame, tap, stop, log) is not image:
            return True
        if time.monotonic() < next_rewards:
            return False
        # A world map without a scroll can still reach the town report.
        # read_task rechecks the town button and the scroll before clicking.
        if not report_map(image) and queue_map(image) != "城外":
            return False
        # Long waits can outlast a training batch. Never spend while an
        # earlier march is unverified or this run is restricted to rewards.
        if (not task.get("queues_in_poll") and next_rewards and main and policy.train_troops and state.pending is None
                and not task.get("rewards_only") and not rules.reason(task)):
            from game_packs.sgbh.tasks.city.construction import run_idle
            run_idle(main, phone, rules.db, False, build=False)
        log("奏报 · 等待行军期间检查并领取完成奖励，本次不前往、不出征")
        scan(verify_only=True)
        return True

    on_wait = collect_while_waiting if web and task.get("raid3") and not state.rotating else None
    recovery = town_queue_check(phone, reader, frame, tap, stop, log, on_wait=on_wait) if web else None

    def until(predicate, reason, attempts=12, error=RuntimeError):
        for _ in range(attempts):
            current = frame()
            if predicate(current):
                return current
            if stop.wait(1.5):
                raise InterruptedError
        raise error(reason)

    def check_queue(im=None, *, retry_after=None):
        nonlocal last_used
        current, waited, last_used = verified_teams(
            reader, frame, hit, stop, log, image=im, recover=recovery,
            free_slot=free_slot, retry_after=retry_after, started_day=started_day, on_wait=on_wait,
            reason=None if state.pending else lambda: rules.reason(task), defer_busy=state.rotating,
            timeout=max(0, deadline - time.monotonic()))
        return current, waited

    def ready_queue():
        closed_panel = False

        def on_map(image):
            nonlocal closed_panel
            if exit_city(image) or hit(image,34,384,806,52,31,22):
                return True
            if continuous and not closed_panel and report_title(reader,image):
                close = match_icon(image[60:120,415:475], reference("tab_close"), .9, (1,.96,1.04))
                if close:
                    log("奏报 · 收起仍打开的任务面板，重新核实队列")
                    closed_panel = True
                    tap(415+close[0], 60+close[1], 2)
            return False

        im = until(on_map,"等待地图超时", error=ReportRetry)
        if web and task.get("raid3"):
            im = _report_home(im, frame, tap, stop, log)
        if web and exit_city(im):
            # Read the current drawer first. Recovery enters the world only
            # when the city has no reliable count.
            return check_queue(im)
        # Busy rows can hide the search icon. Confirm the town button before reading queues.
        im = enter_world(im,frame,lambda a: hit(a,34,384,806,52,31,22),tap,stop,log)
        return check_queue(im)

    main = None
    if task.get("raid3") and getattr(phone, "mode", None) == "background":
        from game_packs.sgbh.tasks.report.main_task import MainTask
        def recover_map(*, wait_queue=True):
            from game_packs.sgbh.navigation.web_ready import reload_map
            if stop.is_set():
                raise InterruptedError
            from game_packs.sgbh.navigation.return_path import restore_known
            if restore_known(reader, frame, tap, stop, log):
                if wait_queue:
                    ready_queue()
                return
            log("任务面板无法关闭，刷新原游戏页并重新核对地图和队列")
            reload_map(phone, frame, lambda a: exit_city(a) or hit(a,34,384,806,52,31,22), stop, log)
            if wait_queue:
                ready_queue()

        main = MainTask(reader, frame, tap, stop, log, policy.for_task(task).build_speed_reserve_minutes,
                        lambda image: hit(image,34,384,806,52,31,22), recover_map)
        main.policy = policy.for_task(task)
        main.build_db = rules.db
        if task.get("bandit_only"):
            from dataclasses import replace
            main.policy = replace(main.policy,main_objectives=())
            main.attempted = True

    deferred = set()

    def eligible(quest):
        return quest.search_target(policy) not in deferred

    def scan(*, verify_only=False):
        nonlocal next_rewards
        only_rewards = verify_only or state.pending is not None
        report = read_task(phone, reader, frame, tap, stop, log, not only_rewards,
                           None if only_rewards else main, eligible,
                           claim_rewards=True, on_completed=remember_completed)
        next_rewards = time.monotonic() + policy.reward_recheck_seconds
        completed = state.completed_before_claim
        if completed and not any(q.key == completed.key for q in report):
            report = [*report, completed]
        return [q for q in report if eligible(q)]

    def back_to_map():
        def bandit_portrait(im):
            return match_icon(im[76:158,92:175],reference("raid9")[78:156,94:173],.90,(1,))

        for _ in range(6):
            im = frame()
            if web and exit_city(im):
                return im
            if hit(im, 34, 384, 806, 52, 31, 22):
                if not bandit_portrait(im):
                    return im
                # 城镇 is visible behind the card. A second tap could hit 迁城.
                require(hit(im,9,217,284,44,40,8), "流寇信息卡未确认攻击按钮，停止点击")
                tap_clear_snow(im, tap, 97, 422)
                return until(lambda a: hit(a,34,384,806,52,31,22) and not bandit_portrait(a),
                             "未确认流寇信息卡已关闭并返回地图，停止点击", 6)
            if search_panel(im):
                dismiss_search(im, tap)
            else:
                tap(*control(im, "返回"), 1.5)
        return frame()

    def wait_troops_return():
        im = back_to_map()
        # back_to_map 可能停在中间页，先确认真的回到城外地图，再核实行军队列，
        # 否则 queue_count 永远读不到，会误报“无法核实”。
        im = until(lambda a: hit(a,34,384,806,52,31,22) or exit_city(a),
                   "补兵后未能返回地图", 8, ReportRetry)
        if free_slot:
            # Compare with the last verified count *before* the failed formation.
            # A march may have returned while we were still on that page.
            _, changed = check_queue(im, retry_after=last_used)
            return changed
        # 刚切回地图可能是过渡帧，队列数字 OCR 偶发读不清；轮询几帧核实，
        # 避免单次读取误判为“无法核实”而停止（与 wait_for_teams 的容错阈值一致）。
        count = ""
        for _ in range(6):
            if stop.is_set():
                raise InterruptedError
            count = queue_count(reader, im) if hit(im,34,384,806,52,31,22) else ""
            if count:
                break
            if stop.wait(0.5):
                raise InterruptedError
            im = frame()
        if not count:
            _, waited = check_queue(im)
            return waited
        used = int(count.split("/")[0])
        if used == 0:
            return False
        log(f"流寇 · 等待已出征队列归队后重试（当前 {count}）")
        check_queue(im)
        return True

    directed = web and bool(task.get("raid3"))
    target_power = None

    def formation_panel(im):
        return hit(im,10,190,85,95,22,8) and hit(im,10,194,624,86,24)

    def open_formation(goal):
        """Return None if another march took the slot before formation opened."""
        nonlocal target_power
        from game_packs.sgbh.tasks.world.bandit_formation import diamond, recommended
        restored = False

        def attack_button(im):
            return hit(im,9,217,284,44,40,8)

        def target_ready(im):
            nonlocal restored
            if attack_button(im) or full_queue_on_map(reader, im):
                return True
            if directed and not restored and search_panel(im) and (point := diamond(im)):
                fresh = frame()
                if not attack_button(fresh) and diamond(fresh) == point and search_panel(fresh):
                    tap(*point,1)
                    restored = True
                    log("流寇 · 点击蓝框内目标恢复信息卡")
                    return False
            # Locked targets show a blue 前往 in place of the attack button.
            if np.count_nonzero(cv2.inRange(im[250:282,140:330], (0,0,190), (90,90,255))) > 100:
                reason = reader.read(im, (140,250,190,32))
                if re.fullmatch(r"需要先讨伐\d{1,2}级的流寇", reason):
                    raise RuntimeError(f"{goal}级流寇未解锁，{reason}，未出征")
            return False

        im = until(target_ready, "未找到攻击目标")
        if not attack_button(im):
            log("流寇 · 搜索后已回到地图且队列已满，等待空位")
            return None
        # Some OCR scales omit the first line of the two-line target label.
        for scale in (4,3,5):
            target = reader.read(im,(172,82,92,54),scale)
            if re.fullmatch(r"流寇等级\d+",target):
                break
        require(target == f"流寇等级{goal}", f"目标等级或消耗不符，预期{goal}级，识别到 " + target)
        if directed:
            target_power = recommended(reader,im)
            im = frame()
            if (not target_power or recommended(reader,im) != target_power or not attack_button(im)
                    or reader.read(im,(172,82,92,54),scale) != target):
                raise ReportRetry("流寇 · 推荐战力或目标不稳定，未攻击")
            log(f"流寇 · {goal}级，推荐战力 {target_power}")
        delay = policy.bandit_shortage_probe_ms / 1000 if directed else 6
        tap(*control(im, "攻击"),delay)
        if directed:
            # Capture the transient message before the normal six-second wait ends.
            check_troop_shortage(reader, frame())
            if stop.wait(6-delay):
                raise InterruptedError
        im = until(lambda a: formation_panel(a) or queue_offer_close(reader, a), "未确认配兵面板")
        if formation_panel(im):
            return im
        close = queue_offer_close(reader, frame())
        require(close, "出征队列弹窗已变化，停止点击")
        log("流寇 · 搜索期间队列已满，关闭扩充提示，本轮跳过")
        tap(*close, 1.5)
        return None

    def victory_shown(img):
        box = (295,734,170,50)
        if hit(img,10,190,85,95,22,8) and (hit(img,31,352,748,65,17,7) or bandit_victory_hd(img)):
            if reader.read(img,box) == "胜券在握":
                return True
        if directed and getattr(img,"source_pixels",None) is not None:
            from game_packs.sgbh.tasks.world.bandit_formation import verified_formation
            return verified_formation(reader,img) and sum(
                reader.read(img,box,s) == "胜券在握" for s in (3,4,5)) >= 2
        return False

    def boost_to_victory():
        prev = None
        no_change = 0
        previous_point = None
        for _ in range(40):
            if stop.is_set():
                raise InterruptedError
            im = frame()
            if not hit(im,10,190,85,95,22,8):
                return im, "配兵面板变化"
            if victory_shown(im):
                return im, "ok"
            point = (locate or active_plus)(im)
            if point is None:
                return im, "未识别到可用加号"
            x, y = point
            cur = im[y-55:y+18, max(0,x-250):x-24]
            if previous_point != point:
                prev = None
            previous_point = point
            if prev is not None and cv2.norm(cv2.absdiff(cur, prev)) < 8.0 * np.sqrt(cur.size):
                no_change += 1
            else:
                no_change = 0
            prev = cur.copy()
            if no_change >= 2:
                return im, "加号不可用"
            tap(point[0], point[1], .8)
        return frame(), "达到补兵上限"

    def verified_target(report):
        if state.pending is None:
            return select_task(report)
        target = select_task(report, state.pending, dispatched=True)
        rules.confirm_dispatch()
        state.pending = state.completed_before_claim = None
        return target

    def check_day():
        if date.today() != started_day:
            raise ReportRetry("已跨日，重新读取任务和出征次数")

    def run():
        pending = state.pending
        if pending is not None and not policy.bandit_confirm_progress:
            rules.confirm_dispatch()
            state.pending = state.completed_before_claim = pending = None
            log("流寇 · 按当前规则重新核对任务进度和空闲出征队列")
        reason = rules.reason(task)
        if state.rotating and pending is not None:
            # Even a full queue or the last allowed march can have a claimable result.
            log(f"奏报 · 核实上次出征前的进度 {pending.source} {pending.level}级流寇 {pending.done}/{pending.total}")
            report = scan(verify_only=True)
            verified_target(report)
            log("奏报 · 已核实上次出征进度增加，本轮不再派兵")
            return
        if (pending is None and web and task.get("raid3")
                and (reason == "已达每日上限" or (task.get("rewards_only") and not reason))):
            log("奏报 · 出征已达每日上限，只领取已完成任务的奖励")
            scan(verify_only=True)
            return
        if reason and pending is None:
            log(reason)
            return
        if (not task.get("queues_in_poll") and main and pending is None and (policy.train_troops or "建筑" in policy.main_objectives)
                and not main.construction_checked):
            from game_packs.sgbh.tasks.city.construction import run_idle
            main.construction_checked = True
            run_idle(main, phone, rules.db, policy.for_task(task).build_refill,
                     build="建筑" in policy.main_objectives)
        # Let a single report run reach gathering too. Bandit dispatch still
        # verifies a free slot below, once its target has been selected.
        direct_gather = (main and "采集" in main.policy.main_objectives
                         and main.policy.gather_limit and not main.policy.gather_queue_precheck)
        if not state.rotating and not (main and (continuous or direct_gather)
                                       and pending is None and report_map(frame())):
            ready_queue()
        check_day()
        report = scan(verify_only=pending is not None)
        if pending is None and not report and main and main.attempted:
            log("本轮主线检查结束，未识别到流寇任务")
            return
        quest = verified_target(report)
        while quest.done < quest.total:
            check_day()
            reason = rules.reason(task)
            if reason:
                log(reason)
                return
            checked, waited = ready_queue()
            if waited:
                if state.rotating:
                    raise ReportRetry("队列发生变化，暂缓出征")
                # Progress can change while waiting, and slots can fill during the scan.
                if main:
                    main.tried.discard("采集")
                report = scan()
                quest = select_task(report)
                continue
            im = frame()
            if not (hit(im,34,384,806,52,31,22) or (web and exit_city(checked) and exit_city(im))):
                raise ReportRetry("查询体力前城外地图已变化，停止点击")
            try:
                avatar = control(im, "头像")
            except RuntimeError as error:
                raise ReportRetry(str(error)) from error
            log("流寇 · 已定位左上角头像，打开个人主页查询体力")
            tap(*avatar,4)
            im = wait_profile(reader, frame, hit, tap, stop, log)
            energy = stamina(reader,im)
            require(energy is not None,"未读清体力数字")
            log(f"当前体力 {energy}/200")
            tap(*control(im, "返回"),2)
            if energy <= 0:
                log("体力已耗尽")
                return
            reason = rules.reason(task,energy,10)
            if reason:
                log(reason)
                return
            im = open_search(frame, tap, stop, 4, log, march_reader=reader if directed else None)
            if not hit(im,8,96,482,73,22):
                tap(*reveal_bandit_tab(im, phone, frame, stop, log), 2)
                im = frame()
                if not hit(im,8,96,482,73,22) or not search_panel(im):
                    raise ReportRetry("未切换到流寇搜索")
            goal = quest.search_target(policy)
            log(f"任务要求{quest.level}级{quest.comparison}，搜索目标{goal}级流寇")
            level = search_level(reader,im)
            if level != goal:
                raise ReportRetry(f"流寇 · 默认等级{level}与任务{goal}不符，不调整等级或出征")
            log(f"搜索 {level} 级流寇")
            tap(*control(im, "搜索"),4)
            im = open_formation(goal)
            if im is None:
                if directed:
                    log("流寇 · 队列已满，继续其他任务")
                    back_to_map()
                    return
                if state.rotating:
                    raise ReportRetry("配兵前队列已满")
                ready_queue()
                report = scan()
                quest = select_task(report)
                continue
            if directed and policy.bandit_keep_formation:
                from game_packs.sgbh.tasks.world.bandit_formation import reinforce
                check_troop_shortage(reader, im)
                im = reinforce(reader, phone, frame, stop, log, target_power, im, victory_shown)
            elif directed:
                from game_packs.sgbh.tasks.world.bandit_formation import minimize, reinforce, verified_formation
                try:
                    im = minimize(reader,phone,frame,tap,stop,log,target_power,im)
                except TroopShortage:
                    raise
                except ReportRetry as exc:
                    im = frame()
                    if not policy.bandit_reinforce or not (formation_panel(im) or verified_formation(reader,im)):
                        raise
                    log(f"流寇 · 精细配兵未完成（{exc}），重新核实配兵并向右补兵")
                    im = reinforce(reader,phone,frame,stop,log,target_power,im,victory_shown)
                else:
                    if not victory_shown(im):
                        if not policy.bandit_reinforce:
                            raise ReportRetry("流寇 · 补兵已关闭，未确认胜券在握，不出征")
                        log("流寇 · 已过推荐战力，尚未胜券在握，继续拖动滑块补兵")
                        im = reinforce(reader,phone,frame,stop,log,target_power,im,victory_shown)
            confirmed = directed or victory_shown(im)
            formation = "保留初始配兵" if task.get("initial_formation") else "平均分配"
            if not confirmed and not task.get("initial_formation"):
                tap(*control(im, "平均分配"),2)
                for _ in range(2):
                    im=frame()
                    if victory_shown(im):
                        confirmed = True
                        break
            if not confirmed:
                log(f"流寇 · {formation}后未显示胜券在握，尝试补兵")
                im, status = boost_to_victory()
                if status == "ok":
                    confirmed = True
                    log("流寇 · 补兵后已显示胜券在握")
                else:
                    log(f"流寇 · {goal}级补兵后未显示胜券在握（{status}），返回地图查队列")
                    if state.rotating:
                        back_to_map()
                        raise ReportRetry("未显示胜券在握，本轮暂缓出征")
                    if wait_troops_return():
                        report = scan()
                        quest = select_task(report)
                        continue
                    # Only try another pending objective. Never reduce a task's own level.
                    lower = [q for q in report if q.done < q.total and q.search_target(policy) < goal]
                    if not lower:
                        if continuous:
                            log("暂无其他胜算足够的流寇任务，等待下一轮复查")
                            return
                        raise RuntimeError("未显示胜券在握且无在征队伍，暂无其他低等级任务，停止出征")
                    deferred.add(goal)
                    quest = select_task(lower)
                    log(f"流寇 · 本轮跳过{goal}级，改查奏报中的{quest.level}级任务，重新核实体力和胜算")
                    continue
            button_ok = hit(im,31,195,809,86,22,7)
            if not button_ok or not dispatch_cost_confirmed(reader, im):
                from infrastructure.frame_diagnostics import failure
                reason = "未核实出征按钮" if not button_ok else "未核实体力费用为 10"
                failure(log, "流寇", im, reason + "，未提交出征", boxes=[(165,805,145,32)])
                require(False, "未确认出征消耗为 10，停止出征")
                return
            if reason := rules.reason(task,energy,10):
                log(f"流寇 · {reason}，本次未提交出征")
                return
            if stop.is_set():
                raise InterruptedError
            check_day()
            dispatch = control(im, "出征")
            state.pending = quest
            rules.reserve(task["name"])
            log(f"已登记 {rules.count(task['name'])}/{task['limit']} · 配兵和费用已核实，出征")
            tap(*dispatch,5)
            if not policy.bandit_confirm_progress:
                rules.confirm_dispatch()
                state.pending = state.completed_before_claim = None
                log("流寇 · 已提交出征，后续按当前任务进度和空闲队列继续")
            if state.rotating:
                if policy.bandit_confirm_progress:
                    log("流寇 · 已提交出征，下次轮到奏报时核实原任务进度，核实前不重复派兵")
                return
            log("流寇 · 已出征，等待队伍返回后核实任务进度")
            if free_slot and stop.wait(55):
                raise InterruptedError
            check_queue()
            check_day()
            report = scan()
            quest = verified_target(report)
        log("可执行的流寇任务已完成，仍有胜算不足的等级未出征" if deferred else "流寇任务已完成")

    # A pending dispatch survives every recheck. Only proof of increased progress clears it.
    recovered = False
    while True:
        try:
            return run()
        except TroopShortage as error:
            state.deferred = True
            log(str(error))
            return
        except (ReportRetry, IncompleteReport) as error:
            pending = state.pending
            if state.rotating:
                state.deferred = True
                guard = "，上次出征待核实，不重复派兵" if pending and policy.bandit_confirm_progress else ""
                log(f"奏报 · {error}{guard}，结束本轮奏报")
                return
            if not continuous or isinstance(error, IncompleteReport):
                raise
            log(f"奏报 · {error}，30 秒后复查" + ("，上次出征待核实，不重复派兵" if pending and policy.bandit_confirm_progress else ""))
            if stop.wait(30):
                raise InterruptedError
            if time.monotonic() >= deadline:
                raise InterruptedError
            if date.today() != started_day:
                if pending is None:
                    log("奏报 · 新的一天，下一轮按新日期读取任务")
                    return
                started_day = date.today()
                deferred.clear()
                log("奏报 · 已跨日，仅核实上次出征进度")
        except RuntimeError as error:
            if not web:
                raise
            from browser_connection import PageCrashed
            if recovered or not isinstance(error, PageCrashed):
                raise
            if stop.is_set():
                raise InterruptedError
            recovered = True
            log("任务执行时标签页崩溃，重建页面并核对队列和任务，不重放点击")
            phone.request("recover")
            from game_packs.sgbh.navigation.web_ready import wait_ready
            wait_ready(phone, frame, lambda a: exit_city(a) or hit(a,34,384,806,52,31,22), stop, log)
