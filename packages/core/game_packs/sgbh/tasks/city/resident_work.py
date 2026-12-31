"""城内工作状态。仅把未分配居民填入现有空位。"""
from dataclasses import dataclass

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.caravan.caravan_levels import _digit
from game_packs.sgbh.execution.errors import check
from game_packs.sgbh.policies.gameplay import WORK_POLL
from game_packs.sgbh.navigation.town_queue import queue_map


# Relative to the 工作状态 header on the calibrated game canvas.
BUILDINGS = (("厨房", "kitchen", 171), ("猎人小屋", "hunter", 244),
             ("伐木场", "wood", 317), ("煤矿", "coal", 391), ("铁矿", "iron", 464))


@dataclass(frozen=True)
class Workplace:
    name: str
    vacancies: int
    plus: tuple | None


@dataclass(frozen=True)
class Panel:
    close: tuple
    idle: int
    rows: tuple[Workplace, ...]


def red_badge(im, x, y):
    red = cv2.inRange(im[y-6:y+7, x-6:x+7], (0, 0, 155), (85, 90, 255))
    return cv2.countNonZero(red) >= 80


def entry(im):
    # The counter can show 32/32 even when there are unassigned residents.
    point = locate(im, "work_entry", (252, 26, 317, 80))
    if point and red_badge(im, point[0]+5, point[1]-4):
        return point


def idle_count(crop, threshold):
    mask = (crop.min(axis=2) > threshold).astype("uint8") * 255
    boxes = sorted(cv2.connectedComponentsWithStats(mask)[2][1:], key=lambda b: b[0])
    if not 1 <= len(boxes) <= 2:
        return
    value = 0
    for index, (x, y, w, h, _) in enumerate(boxes):
        if not (5 <= w <= 16 and 15 <= h <= 22 and abs(y+h//2-20) <= 4):
            return
        digit = _digit(mask[y:y+h, x:x+w])
        if digit is None or (index == 0 and len(boxes) == 2 and digit == 0):
            return
        value = 10*value + digit
    return value


def panel(im):
    title = locate(im, "work_title", (175, 72, 302, 151))
    if not title:
        return
    x, y = title
    close = locate(im, "work_close", (x+187, y-18, x+228, y+18))
    if not close or not locate(im, "work_idle", (x+84, y+19, x+150, y+101)):
        return
    digits = im[y+35:y+75, x+143:x+201]
    idle = idle_count(digits, 160)
    if idle is None or idle != idle_count(digits, 190):
        return
    rows = []
    for name, key, offset in BUILDINGS:
        cy = y + offset
        label = locate(im, "work_"+key, (x-224, cy-31, x-150, cy+36), .77)
        if not label:
            return
        cy = label[1]-3
        vacancies = sum(bool(locate(im, "work_vacancy", (cx-25, cy-25, cx+25, cy+25), .77))
                        for cx in (x-130, x-87, x-44, x-1, x+41, x+84))
        plus = locate(im, "work_plus", (x+167, cy-23, x+219, cy+27))
        if plus and not red_badge(im, plus[0]+17, plus[1]-17):
            plus = None
        rows.append(Workplace(name, vacancies, plus))
    return Panel(close, idle, tuple(rows))


def stable_panel(d):
    first = panel(d.last)
    if first and first == panel(d.frame(.25)):
        return first


def filled(before, after, index):
    return (after is not None and after.idle == before.idle-1
            and all(new.vacancies == old.vacancies - (i == index)
                    for i, (old, new) in enumerate(zip(before.rows, after.rows))))


def run_resident_work(d, checked=lambda: None):
    def log(message):
        d.report(f"{WORK_POLL} · {message}")

    check(queue_map(d.last) == "城内", f"{WORK_POLL} · 未确认城内")
    point = entry(d.last)
    check(entry(d.frame(.25)) == point and queue_map(d.last) == "城内",
          f"{WORK_POLL} · 居民头像红点不稳定")
    if not point:
        checked()
        log("暂无可核实的居民头像红点")
        return
    log("点击带红点的居民头像")
    d.tap(*point, 1)
    page = stable_panel(d)
    check(page, f"{WORK_POLL} · 未确认工作状态、未分配人数或五行建筑")
    total = 0
    while True:
        index = next((i for i, row in enumerate(page.rows) if row.vacancies), None)
        if index is None or not page.idle:
            reason = "没有空位" if index is None else "未分配人数为 0"
            if total:
                log(f"已完成补位 {total} 人，{reason}，未分配剩余 {page.idle} 人")
            else:
                checked()
                log(f"条件不满足，{reason}")
            break
        row = page.rows[index]
        if not row.plus:
            log(f"{row.name} 有 {row.vacancies} 个空位，未确认同一行蓝色加号和红点，暂缓")
            break
        if not total:
            checked()
        log(f"{row.name} 空位 {row.vacancies}，未分配 {page.idle}，点击右侧加号")
        d.tap(*row.plus, .9)
        after = stable_panel(d)
        if not filled(page, after, index):
            log(f"{row.name} 补位结果不明，空位和未分配人数未能同时核实，不重复提交")
            check(after, f"{WORK_POLL} · 补位后页面待核实")
            page = after
            break
        total += 1
        log(f"{row.name} 已完成补位 1 人，空位 {row.vacancies-1}，未分配 {after.idle}")
        page = after
    d.tap(*page.close, .8)
    check(queue_map(d.last) == "城内", f"{WORK_POLL} · 关闭工作状态后未返回地图")
