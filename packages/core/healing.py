"""Free hospital treatment on the calibrated town canvas."""
import re

import numpy as np

from beacon import locate
from city_build import move, visible
from daily import Pause
from gameplay import HEAL_POLL, current_rules
from sampling import observe
from town_queue import _collapse, queue_map


def shortcut(im):
    for left in (380, 0):
        if point := locate(im, "heal_entry", (left, 485, left+96, 753), .81):
            return point


def building(reader, im):
    # The cross bubble can identify a candidate even if OCR loses the name.
    area = (40, 105, 416, 650)
    if bubble := locate(im, "heal_bubble", area, .84):
        x, y = bubble
        if y < 570:
            return x, y+68
    if name := locate(im, "heal_name", area, .86):
        return name[0]+18, name[1]
    rows = visible(reader, im, ("军医所",))
    if rows:
        return rows[0][2:]


def treatment_menu(im):
    title = locate(im, "heal_plaque", (62, 58, 414, 580), .82)
    if title:
        x, y = title
        return locate(im, "heal_menu", (x-15, y+135, min(476,x+105), y+238), .82)


def healing_back(im):
    if locate(im, "heal_title", (145, 0, 331, 155), .8):
        return locate(im, "heal_back", (0, 740, 143, 846), .82)


def treatment_state(reader, im):
    if not healing_back(im):
        return
    if locate(im, "heal_empty", (90, 290, 386, 550), .8):
        return ("empty",)
    free = locate(im, "heal_free", (130, 745, 346, 846), .87)
    title = locate(im, "heal_title", (145, 0, 331, 155), .8)
    if not free or not locate(im, "heal_slider", (150, 145, 386, 715), .8):
        return ("blocked",)
    x, y = free
    if np.median(im[y-16:y+16, x-60:x+60, 1]) < 145:
        return ("blocked",)
    # Read the numerator only. Never treat capacity or free quota as wounded.
    text = reader.read(im, (128, title[1]+71, 193, 29), 4)
    count = re.fullmatch(r"([1-9]\d{0,7})/[0-9]{1,8}", text)
    if count and int(count[1]) <= int(text.split("/")[1]):
        return "ready", int(count[1]), free
    return ("blocked",)


def stable(d, read, attempts=4):
    return observe(d.frame, read, attempts=attempts, timeout=12, stop=d.stop).value


def open_hospital(d, task):
    def target(im):
        if queue_map(im) != "城内" or _collapse(im):
            return
        if point := shortcut(im):
            return "快捷入口", point
        if point := building(d.reader, im):
            return "军医所", point
        return ("无入口", None)

    for direction in (None, "left", "down", "right", "right", "up", "up", "left", "left"):
        if direction:
            if not callable(getattr(d.browser, "request", None)):
                break
            move(task, d.browser, direction)
        found = stable(d, target)
        if not found:
            break
        kind, point = found
        if not point:
            continue
        d.report(HEAL_POLL, "· 点击", kind)
        d.tap(*point, 1)
        if kind == "军医所":
            button = stable(d, treatment_menu)
            if not button:
                raise Pause("治疗伤兵 · 建筑标题或治疗按钮不匹配，跳过")
            d.tap(*button, 1)
        return True
    d.report("治疗伤兵 · 未见稳定的快捷入口或军医所，跳过")
    return False


def run_healing(d, task):
    if getattr(task, "healing_submitted", False) is True:
        d.report("治疗伤兵 · 本轮已提交，跳过重复治疗")
        return
    if not open_hospital(d, task):
        return
    read = lambda im: treatment_state(d.reader, im)
    state = stable(d, read, 6)
    if not state:
        raise Pause("治疗伤兵 · 治疗页不稳定，跳过")
    if state[0] == "empty":
        d.db.execute("UPDATE actions SET state='cleared' WHERE day=? AND kind=? AND state='pending'",
                     (d.day, HEAL_POLL))
        d.report("治疗伤兵 · 暂无伤兵")
    elif state[0] != "ready":
        d.report("治疗伤兵 · 条件不满足，缺少伤兵人数、兵种行或免费立即治疗按钮")
    elif (pending := d.has_pending(HEAL_POLL)) and not current_rules().retry_free_healing_next_poll:
        d.report("治疗伤兵 · 上次结果待核实，不重复提交")
    else:
        task.healing_submitted = True
        entry = d.record(HEAL_POLL)
        if pending:
            d.db.execute("UPDATE actions SET state='superseded' WHERE day=? AND kind=? "
                         "AND state='pending' AND rowid<>?", (d.day, HEAL_POLL, entry))
            d.report("治疗伤兵 · 跨轮复核，两帧确认仍有伤兵且可免费治疗")
        d.report("治疗伤兵 · 点击免费立即治疗，伤兵人数", state[1])
        d.tap(*state[2], 1)

        def result(im):
            now = read(im)
            if now and (now[0] == "empty" or now[0] == "ready" and now[1] < state[1]):
                return now

        if stable(d, result, 6):
            d.confirm(entry)
            d.report("治疗伤兵 · 已完成免费治疗，核实伤兵减少")
        else:
            from frame_diagnostics import failure
            failure(d.report, HEAL_POLL, d.last, f"治疗前伤兵 {state[1]}，结果不明，本轮不重复提交")
    if queue_map(d.last) != "城内":
        back = stable(d, healing_back)
        if not back:
            raise Pause("治疗伤兵 · 返回按钮不可辨，暂缓")
        d.tap(*back, 1)
