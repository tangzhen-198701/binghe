"""Resident dialogue reached from a verified city marker or task row."""
import re

import cv2
import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.quest import ReportRetry
from infrastructure.sampling import stable_task
from game_packs.sgbh.navigation.town_queue import queue_map


def event_point(im):
    if queue_map(im) != "城内":
        return
    # The red notification is above the yellow exclamation mark. Avoid the
    # overlapping drawer handle on the left and the daily shortcut below.
    hsv = cv2.cvtColor(im[325:424, :67], cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, (0, 160, 155), (9, 255, 255))
    for x, y, w, h, area in cv2.connectedComponentsWithStats(red)[2][1:]:
        if not (10 <= w <= 21 and 10 <= h <= 21 and area >= 75 and 20 <= x <= 33):
            continue
        cx, cy = int(x+w//2+9), int(y+h//2+32)
        disk = hsv[cy-22:cy+23, cx-17:cx+17]
        if disk.shape[:2] != (45, 34):
            continue
        gold = cv2.inRange(disk, (10, 115, 155), (34, 255, 255))
        shine = cv2.inRange(disk, (0, 0, 216), (179, 120, 255))
        if (np.count_nonzero(gold) > 315 and np.count_nonzero(shine[8:25, 9:26]) >= 22
                and np.count_nonzero(shine[25:36, 9:26]) >= 5):
            return cx, cy+325


def first_reply(reader, im):
    # Find the separate beige rows on the white dialogue sheet. A reward
    # strip has no pair of reply rows. Don't mistake a wrapped line for a row.
    image = im[485:830]
    cream = cv2.inRange(image, (195, 219, 229), (233, 248, 255))
    rows = []
    for x, y, w, h, area in cv2.connectedComponentsWithStats(cream)[2][1:]:
        if 10 <= x <= 32 and 404 <= w <= 450 and 34 <= h <= 95 and area > w*h*.36:
            rows.append((int(y)+485, int(h)))
    rows.sort()
    if len(rows) < 2:
        # The speech icon has a different tint and the second row can join
        # the page decoration. Inspect the interior of the actual reply rows.
        band = cv2.inRange(im[620:820,65:435],(207,230,237),(222,241,251))
        coverage = (band > 0).mean(axis=1)
        # Dense text can interrupt the cream interior. Bridge only partially
        # covered lines, never the white gap separating two actual choices.
        lines = np.flatnonzero(coverage > .20)
        rows = [(int(group[0])+620,len(group)) for group in
                np.split(lines,np.flatnonzero(np.diff(lines)>1)+1)
                if 32 <= len(group) <= 65 and (coverage[group] > .35).mean() >= .60]
    if len(rows) < 2 or not 1 <= rows[1][0]-sum(rows[0]) <= 15:
        return
    y, h = rows[0]
    if not any(reader.read(im, (19, y-68, 64, 60), scale).strip("·.一_") == "我"
               for scale in (3, 4, 5)):
        from game_packs.sgbh.tasks.beacon.beacon import locate
        if not locate(im,"resident_self_label",(15,y-85,95,y-15),.88):
            return
    text = reader.read(im, (68, y, 355, h), 3)
    if len(re.findall("[一-龥]", text)) >= 2 and not re.search("购买|充值|支付|消耗|元宝", text):
        return (230, y+h//2), text


def settlement_footer(reader, im):
    """The reward strip and red heart distinguish the resident outcome from reply rows."""
    if not isinstance(im, np.ndarray) or im.shape != (846,476,3):
        return
    strip = cv2.inRange(im[710:790,180:355], (205,230,240), (230,250,255))
    heart = cv2.inRange(im[731:768,377:417], (0,0,130), (160,109,255))
    # Four item icons can cover most of the strip but leave its margins visible.
    margins = (np.mean(strip[:5] > 0) >= .9 and np.mean(strip[-5:] > 0) >= .9
               and np.mean(strip[:,154:] > 0) >= .9)
    if ((np.mean(strip > 0) >= .85 or margins) and cv2.countNonZero(heart) >= 400
            and all(reader.read(im,(332,783,137,47),s) == "点击任意处继续" for s in (3,4))):
        return (390,830)


def continuation(reader, im):
    lines = reader.labels(im)
    for text, x, y in lines:
        if "点击任意处继续" in text and y > 740 and x > 290:
            return "结算", (390, 830)
        if ("点击继续" in text and y > 710 and abs(x-238) < 65
                and any("获得奖励" in t and cy < 290 for t, _, cy in lines)):
            return "奖励", (238, 804)
    if not isinstance(im,np.ndarray) or im.shape != (846,476,3):
        return
    from game_packs.sgbh.tasks.beacon.beacon import reward_continue
    if point := reward_continue(im):
        return "奖励",point
    if point := settlement_footer(reader,im):
        return "结算",point
    if sum(reader.read(im,(270,760,206,85),s) == "点击任意处继续" for s in (3,4,5)) >= 2:
        return "结算",(390,830)


def city_events(task, daily, gift=None):
    """Drain all visible events even after the daily count reaches its limit."""
    im = task.frame()
    if not event_point(im):
        task.log("居民事件 · 已检查城内，暂无可核实的黄色感叹号" if queue_map(im) == "城内"
                 else "居民事件 · 未确认城内，暂缓检查")
        return False
    handle_event(task, daily, gift=gift)
    return True


def handle_event(task, daily, point=None, *, gift=None):
    from game_packs.sgbh.execution.polling import home_shortcuts
    if gift is None:
        gift = current_rules().home_gift
    if point:
        task.log("居民事件 · 点击同行前往")
        task.click(point, 2)
    while True:
        if task.stop.is_set():
            raise InterruptedError
        reply = lambda im: first_reply(task.reader, im)
        choice = stable_task(task, reply, 3) if point else None
        point = None
        if not choice:
            target = stable_task(task, event_point, 4)
            if not target:
                if queue_map(task.last_image) == "城内":
                    task.log("居民事件 · 已检查城内，暂无可核实的黄色感叹号")
                    return
                raise ReportRetry("居民事件 · 未确认入口或对话")
            task.log("居民事件 · 点击城内黄色感叹号")
            task.click(target, 1.4)
            choice = stable_task(task, reply, 5)
        if not choice:
            raise ReportRetry("居民事件 · 未确认第一条回复，未点击")
        key = "居民事件·" + choice[1]
        if daily.has_pending(key):
            raise ReportRetry("居民事件 · 已有待核实回复，不重复提交")
        finish_event(task, daily, key, choice)
        if gift:
            home_shortcuts(daily, True, False)


def finish_event(task, daily, key, choice):
    entry = daily.record(key)
    task.log(f"居民事件 · 点击第一条回复「{choice[1]}」")
    task.click(choice[0], 1.3)
    for stage in ("结算", "奖励"):
        result = stable_task(task, lambda im: continuation(task.reader, im))
        if not result or (stage == "奖励" and result[0] != stage):
            raise ReportRetry(f"居民事件 · {stage}结果不明，不重复回复")
        task.click(result[1], 1.2)
        if result[0] == "奖励":
            break
    if not stable_task(task, lambda im: queue_map(im) == "城内" or None):
        raise ReportRetry("居民事件 · 已获得奖励，未确认回城")
    daily.confirm(entry)
    task.log("居民事件 · 已领取奖励并回城")
