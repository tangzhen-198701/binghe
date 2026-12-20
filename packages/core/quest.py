"""Read quest counters and current stamina from the calibrated web view."""
from functools import lru_cache
from pathlib import Path
import re
import time
from datetime import date
from collections import Counter
from dataclasses import dataclass
from typing import NamedTuple

import cv2
import numpy as np
from gameplay import current_rules
from map_controls import exit_point, report_point, town_point


class ReportRetry(RuntimeError):
    """Recheck the map or objective without replaying any previous action."""


class IncompleteReport(RuntimeError):
    """The page limit was reached without enough evidence to act on a partial list."""


@lru_cache(None)
def reference(name):
    return cv2.imdecode(np.fromfile(Path(__file__).resolve().parents[2] / "profiles" / f"{name}.png", np.uint8), 1)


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
    for _ in range(10):
        current = frame()
        if exit_city(current) and not town_button(current):
            return current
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
    if not button:
        return None
    x, y = button
    for left in (52, 385):
        cx, cy = x + left + 19 - 237, y - 77
        region = im[max(0,cy-30):cy+30, max(0,cx-30):cx+30]
        if not match_icon(region, panel[544:582,left:left+38], .8, scales):
            return None
    return button


def search_panel(im):
    # The magnifier remains visible behind the open sheet.
    return search_button(im) is not None


def bandit_tab(image):
    # Resource collection can leave this carousel scrolled several cards to the right.
    label = reference("raid7")[764:788,17:63]
    point = match_icon(image[753:798, :125], label, .85, (1,.97,1.03))
    if point:
        return point[0], point[1]+753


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
    raise RuntimeError("未确认搜索面板中的流寇分类，停止点击")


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
    return None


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


def open_search(frame, tap, stop, delay, log=None):
    exited = False
    collapses = searches = 0
    waiting = 0
    for _ in range(12):
        if stop.is_set():
            raise InterruptedError
        im = frame()
        if search_panel(im):
            return im
        if waiting:
            waiting -= 1
        elif arrow := collapse_arrow(im):
            if collapses >= 2:
                raise RuntimeError("队列伸缩栏仍展开，未点击被遮挡的搜索入口")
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
        raise RuntimeError("点击放大镜后未确认搜索面板")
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
    from daily import text_pixels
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


def rows(reader, image, other=None):
    for box, button_y, scales in task_strips(image):
        for scale in scales:
            text = reader.read(image, box, scale)
            quest = parse_quest(text)
            if quest:
                yield quest, button_y
                break
            if other is not None and text and button_y <= 690:
                from report_goals import parse_goal
                goal = parse_goal(text)
                if goal:
                    other.append((goal, box, button_y, scale))
                    break
            if (button_y != 216 and text and '击败' not in text and '流寇' not in text
                    and not (other is not None and re.search("武场|切磋|装备|武器|讨伐|采集|研究|科技", text))):
                break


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
    area = image[:155, :195]
    rim = reference("raid34")[14:77, 7:70]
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


def task_page(reader, frame, tap, stop, title, after_claim=False):
    for _ in range(12):
        if stop.is_set():
            raise InterruptedError
        image = frame()
        if after_claim:
            more = match_icon(image[400:], reference("main_next"), .88, (1,.96,1.04))
            if more:
                tap(more[0],more[1]+400,1.5)
                after_claim = False
                continue
        if (reader.read(image,(172,67,136,46)) == title
                and np.mean(image[310:690,:,1] > 180) > .2):
            return image
        if stop.wait(2):
            raise InterruptedError
    raise ReportRetry("任务面板未就绪")


def task_list_view(image):
    # Average subpixel differences between canvas PNGs and browser crops.
    # Only the end-of-list comparison uses this thumbnail, never OCR or input.
    return cv2.resize(image[310:699,15:345], (55,65), interpolation=cv2.INTER_AREA)


def _report_home(image, frame, tap, stop, log):
    from home_actions import check_home
    try:
        return check_home(image, frame, tap, stop, log)
    except RuntimeError as error:
        from browser_connection import PageLoading
        if not isinstance(error, PageLoading):
            raise
        # Stay inside hunt's retry loop, including its outstanding dispatch.
        raise ReportRetry(str(error)) from error


def read_task(phone, reader, frame, tap, stop, log, navigate=True, main=None, eligible=None,
              *, claim_rewards=False, on_completed=None, _reward_attempts=None):
    """A running report may claim green rewards without following any 前往."""
    from town_queue import is_drawer_open, scan_town_queues
    if not navigate:
        main = None
    found = {}
    # Switching tabs or reopening after a task may show the same unconfirmed reward.
    attempts = {} if _reward_attempts is None else _reward_attempts
    can_claim = navigate or claim_rewards
    claim_before_switch = can_claim and current_rules().claim_before_tab_switch

    def record_rows(image, title, *, completed_only=False, other=None):
        visible = {}
        for quest, button_y in rows(reader,image,other):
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

    def claim_visible(image, title):
        if main and isinstance(getattr(main, "research_check", None), tuple):
            from research import check_progress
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
            log(f"{title} · 点击领取已完成任务奖励" + (f" · {name}" if name else ""))
            tap(x,y,1.5)
            image = task_page(reader, frame, tap, stop, title, after_claim=True)
        return image, len(attempted_rewards) != before

    # The game draws the HUD before the map and the offline-reward overlay.
    if stop.wait(3):
        raise InterruptedError
    image = frame()
    if is_drawer_open(image):
        scan_town_queues(phone, reader, frame, tap, stop, log)
        image = frame()
        if is_drawer_open(image):
            raise ReportRetry("等待队列栏收起后再打开奏报")
    if claim_rewards and getattr(phone, "mode", None) == "background":
        # This is also the boundary between consecutive main objectives.
        image = _report_home(image, frame, tap, stop, log)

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
        if reader.read(image,(172,67,136,46)) in ("日常任务","主线任务"):
            break
        if stop.wait(3):
            raise InterruptedError
        image = frame()
        if reader.read(image,(172,67,136,46)) in ("日常任务","主线任务"):
            break
        if attempt == 1 and getattr(phone, "mode", None) == "background" and town_button(image):
            point = city_report(image)
            continue
        if attempt or not report_map(image):
            raise ReportRetry("任务面板未打开，请确认地图状态")
        point = task_control(image, "tasks")
        log("奏报 · 首次点击后仍在地图，已核实卷轴，重新打开一次")
    for tab in ((1,0) if main and not main.attempted else (0,1)):
        first = frame()
        title = reader.read(first,(172,67,136,46))
        if title not in ("日常任务","主线任务"):
            if stop.wait(3):
                raise InterruptedError
            title = reader.read(frame(),(172,67,136,46))
        if title != ("主线任务" if tab else "日常任务"):
            if title not in ("日常任务","主线任务"):
                raise ReportRetry("任务标签无法确认")
            if claim_before_switch:
                image = task_page(reader, frame, tap, stop, title)
                image, _ = claim_visible(image, title)
            else:
                image = frame()
            tap(*task_control(image, "main" if tab else "daily"), 4)
        previous = None
        stationary = 0
        title = "主线任务" if tab else "日常任务"
        for page in range(16):
            image = task_page(reader, frame, tap, stop, title)
            image, claimed = claim_visible(image, title)
            if claimed:
                previous = None
                stationary = 0
            acted = tab and page == 0 and main and not main.attempted and main.attempt(image)
            if not acted:
                other = [] if main else None
                visible = record_rows(image, title, other=other)
                acted = other and main.follow(phone, image, title, other)
            if acted:
                log("已返回地图，重新扫描任务奏报")
                updated = read_task(phone, reader, frame, tap, stop, log, navigate, main, eligible,
                                    claim_rewards=claim_rewards, on_completed=on_completed,
                                    _reward_attempts=attempts)
                completed = {k:q for k,q in found.items() if q.done == q.total}
                completed.update((q.key,q) for q in updated)
                return sorted(completed.values(), key=priority)
            region = task_list_view(image)
            if previous is not None and cv2.absdiff(previous,region).mean() < 2:
                stationary += 1
                if stationary >= 2:
                    break
            else:
                stationary = 0
            previous = region
            if stop.is_set():
                raise InterruptedError
            if page == 15:
                raise IncompleteReport(f"{title}已扫描16屏，仍未确认到底，暂停")
            log(f"奏报 · {title} · 已检查第{page+1}屏，继续下滑")
            phone.request("scrollQuest")
            if stop.wait(3.5):
                raise InterruptedError
    report = sorted(found.values(), key=priority)
    # Keep all progress evidence, but never follow 前往 for a deferred target.
    pending = [q for q in report if q.done < q.total and (eligible is None or eligible(q))]
    for index, q in enumerate(pending, 1):
        log(f"优先级 {index} · {q.source} · {q.level}级流寇 {q.done}/{q.total}，剩余{q.total-q.done}次")
    y = visible.get(pending[0]) if pending and navigate and tab else None
    if y and y < 690 and (reader.read(image,(349,y-23,107,46)) == "前往" or
                          reader.read(image,(348,y-23,104,39),4) == "前往"):
        tap(*task_control(image, "go", y), 3)
    else:
        tap(*task_control(image, "close"), 2)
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


def queue_offer_close(reader, image):
    """Only the X on the extra march queue offer, never its action buttons."""
    point = match_icon(image[226:285,400:470], reference("tab_close"), .92, (1,))
    if (point and reader.read(image, (176,238,124,36), 3) == "出征队列"
            and reader.read(image, (99,289,270,35), 3) == "您可以通过以下途径获得行军队列"):
        return point[0] + 400, point[1] + 226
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
    from town_queue import drawer_handle, is_drawer_open, queue_map, scan_town_queues
    revisit_after = 0

    def drawer(location):
        count = scan_town_queues(phone, reader, frame, tap, stop, log)
        current = frame()
        if queue_map(current) != location or is_drawer_open(current):
            raise ReportRetry("未确认原地图和队列栏已收起")
        if count is not None:
            used, total = count
            if 0 <= used <= total and 1 <= total <= 9:
                return current, f"{used}/{total}"
        return current, ""

    def recover(image):
        nonlocal revisit_after
        if town_button(image):
            image, count = drawer("城外")
            if count:
                return image, count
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
    from town_queue import is_drawer_open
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
                waited = True
                invalid = 0
                # Try the ordinary world HUD before another round trip to town.
                image = current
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
                    # A single false full reading must not turn 0 → 0 into a new attempt.
                    return current, (used != retry_after if retry_after is not None else waited), used
            else:
                empty = 0
                waited = True
                if defer_busy and (verified or count == last_count):
                    raise ReportRetry("队列已满，先执行后续任务")
                now = time.monotonic()
                if count != last_count or now >= next_log:
                    action = "等待全部返回，不重复派兵"
                    if free_slot:
                        action = "等待空位" if used == total else "等待行军队列变化后再试"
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
            from home_actions import home_delay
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
        from town_queue import queue_map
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
        if (next_rewards and main and policy.train_troops and state.pending is None
                and not task.get("rewards_only") and not rules.reason(task)):
            from construction import run_idle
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
            if continuous and not closed_panel and reader.read(image,(172,67,136,46)) in ("日常任务","主线任务"):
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
        from main_task import MainTask
        def recover_map(*, wait_queue=True):
            from web_ready import reload_map
            if stop.is_set():
                raise InterruptedError
            log("任务面板无法关闭，刷新原游戏页并重新核对地图和队列")
            reload_map(phone, frame, lambda a: exit_city(a) or hit(a,34,384,806,52,31,22), stop, log)
            if wait_queue:
                ready_queue()

        main = MainTask(reader, frame, tap, stop, log, policy.for_task(task).build_speed_reserve_minutes,
                        lambda image: hit(image,34,384,806,52,31,22), recover_map)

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

    def open_formation(goal):
        """Return None if another march took the slot before formation opened."""
        def attack_button(im):
            return hit(im,9,217,284,44,40,8)

        def formation_panel(im):
            return hit(im,10,190,85,95,22,8) and hit(im,10,194,624,86,24)

        def target_ready(im):
            if attack_button(im) or full_queue_on_map(reader, im):
                return True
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
        tap(*control(im, "攻击"),6)
        im = until(lambda a: formation_panel(a) or queue_offer_close(reader, a), "未确认配兵面板")
        if formation_panel(im):
            return im
        close = queue_offer_close(reader, frame())
        require(close, "出征队列弹窗已变化，停止点击")
        log("流寇 · 搜索期间队列已满，关闭扩充提示，返回地图等待空位")
        tap(*close, 1.5)
        return None

    def victory_shown(img):
        return (hit(img,10,190,85,95,22,8) and hit(img,31,352,748,65,17,7)
                and reader.read(img,(295,734,170,50))=="胜券在握")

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
        if (main and pending is None and (policy.train_troops or "建筑" in policy.main_objectives)
                and not main.construction_checked):
            from construction import run_idle
            main.construction_checked = True
            run_idle(main, phone, rules.db, policy.for_task(task).build_refill,
                     build="建筑" in policy.main_objectives)
        # A full march queue need not block tasks that use no marching troops.
        # Before any dispatch the queue is checked again and a wait forces a rescan.
        if not state.rotating and not (main and continuous and pending is None and report_map(frame())):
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
            im = open_search(frame, tap, stop, 4, log)
            if not hit(im,8,96,482,73,22):
                tap(*reveal_bandit_tab(im, phone, frame, stop, log), 2)
                im = frame()
                require(hit(im,8,96,482,73,22) and search_panel(im),"未切换到流寇搜索")
            goal = quest.search_target(policy)
            log(f"任务要求{quest.level}级{quest.comparison}，搜索目标{goal}级流寇")
            level = search_level(reader,im)
            for _ in range(32):
                require(hit(im,8,96,482,73,22),"不是流寇搜索")
                if level == goal:
                    break
                step = 1 if level < goal else -1
                tap(*control(im, "加级" if step > 0 else "减级"), .6)
                im = frame()
                require(hit(im,8,96,482,73,22),"流寇搜索面板已变化")
                changed = search_level(reader,im)
                require(changed == level + step, f"无法调至{goal}级，请检查已解锁等级或搜索上限")
                level = changed
            require(level == goal,"未能设置目标等级")
            log(f"搜索 {level} 级流寇")
            tap(*control(im, "搜索"),4)
            im = open_formation(goal)
            if im is None:
                if state.rotating:
                    raise ReportRetry("配兵前队列已满")
                ready_queue()
                report = scan()
                quest = select_task(report)
                continue
            confirmed = victory_shown(im)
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
            require(hit(im,31,195,809,86,22,7) and dispatch_cost_confirmed(reader, im),
                    "未确认出征消耗为 10，停止出征")
            if reason := rules.reason(task,energy,10):
                log(f"流寇 · {reason}，本次未提交出征")
                return
            if stop.is_set():
                raise InterruptedError
            check_day()
            dispatch = control(im, "出征")
            state.pending = quest
            rules.reserve(task["name"])
            log(f"已登记 {rules.count(task['name'])}/{task['limit']} · 胜券在握，出征")
            tap(*dispatch,5)
            if state.rotating:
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
        except (ReportRetry, IncompleteReport) as error:
            pending = state.pending
            if state.rotating:
                state.deferred = True
                guard = "，上次出征待核实，不重复派兵" if pending else ""
                log(f"奏报 · {error}{guard}，结束本轮奏报")
                return
            if not continuous or isinstance(error, IncompleteReport):
                raise
            log(f"奏报 · {error}，30 秒后复查" + ("，上次出征待核实，不重复派兵" if pending else ""))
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
            from web_ready import wait_ready
            wait_ready(phone, frame, lambda a: exit_city(a) or hit(a,34,384,806,52,31,22), stop, log)
