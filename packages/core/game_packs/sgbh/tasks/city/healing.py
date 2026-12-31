"""Free and timed hospital treatment on the calibrated town canvas."""
import re

import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.city.city_build import move, visible
from game_packs.sgbh.execution.errors import Pause
from game_packs.sgbh.policies.daily_policy import amount
from game_packs.sgbh.policies.gameplay import HEAL_POLL, current_rules
from game_packs.sgbh.tasks.report.quest import game_sample
from infrastructure.sampling import fresh_after, observe
from game_packs.sgbh.navigation.town_queue import _collapse, queue_map
from game_packs.sgbh.vision.visual_controls import match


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


def treatment_menu(im, reader=None):
    title = locate(im, "heal_plaque", (62, 58, 414, 580), .82)
    if title:
        x, y = title
        point = locate(im, "heal_menu", (x-15, y+135, min(476,x+105), y+238), .82)
        if point or reader is None:
            return point
    if reader is None:
        return
    # The radial menu may shift with its number of actions. Keep the full
    # treatment icon and verify the caption independently of the plaque.
    point = locate(im, "heal_menu", (44,193,432,818), .82)
    if not point:
        return
    x,y = point
    if not title:
        # A cross bubble behind the title changes its colour and can hide
        # it from full-screen OCR. Anchor a local reread to the complete
        # treatment icon and caption in the standard four-action menu.
        plaque = match(im, game_sample("heal_plaque"),
                       (max(0,x-85),max(0,y-210),x+12,y-158), .80, grayscale=True)
        names = None
        if plaque:
            u,v = plaque.center
            if (62 <= u <= 414 and 58 <= v <= 580 and 25 <= x-u <= 50
                    and 175 <= y-v <= 195 and
                    all(reader.read(im,(u-56,v-16,112,32),s) == "军医所" for s in (4,5))):
                bounds = (x-35,y-40,x+35,y+40)
                if locate(im,"heal_menu",bounds,.92) == point:
                    return point
                # At night the menu overlaps a training timer. Require a
                # third matching title at the plaque and the full menu icon.
                names = _hospital_names(reader, im)
                if (len(names) == 1 and abs(names[0][0]-u) <= 4 and abs(names[0][1]-v) <= 4
                        and locate(im,"heal_menu",bounds,.87) == point):
                    return point
        if names is None:
            names = _hospital_names(reader, im)
        # The green cross can add noise beside the plaque. Confirm the
        # exact narrow title twice as well as one independent wide read.
        if (plaque and 62 <= u <= 414 and 58 <= v <= 580 and 25 <= x-u <= 50
                and 175 <= y-v <= 195 and (not names or
                    (len(names)==1 and abs(names[0][0]-u)<=9 and abs(names[0][1]-v)<=4))
                and locate(im,"heal_menu",(x-35,y-40,x+35,y+40),.87) == point
                and reader.read(im,(u-56,v-16,112,32),5) == "军医所"
                and all(reader.read(im,(u-27,v-10,56,20),s) == "军医所" for s in (3,4))):
            return point
        if len(names) != 1:
            return
        title = names[0]
        if not all(reader.read(im,(title[0]-55,title[1]-16,110,32),s).lstrip("0123456789")
                   == "军医所" for s in (3,4)):
            return
    if (abs(x-title[0]) <= 100 and 160 <= y-title[1] <= 210
            and all(reader.read(im,(x-32,y+14,64,30),s) == "治疗" for s in (3,4))):
        return point


def _hospital_names(reader, im):
    return [(u,v) for word,u,v in reader.labels(im)
            if word.lstrip("0123456789") == "军医所" and 62 <= u <= 414 and 58 <= v <= 580]


def healing_back(im):
    if locate(im, "heal_title", (145, 0, 331, 155), .8):
        return locate(im, "heal_back", (0, 740, 143, 846), .82)


RESOURCE_ACTION = "军医所普通治疗"
RESOURCE_BOXES = ((118, 713, 158, 27), (312, 713, 161, 27),
                  (118, 752, 158, 27), (312, 752, 161, 27))


def timer(text):
    return bool(re.fullmatch(r"\d{1,2}:[0-5]\d:[0-5]\d", text) and text.strip("0:"))


def resources(reader, im):
    costs = []
    for box in RESOURCE_BOXES:
        pair = reader.read(im, box, 4).split("/")
        if len(pair) != 2:
            return
        stock, cost = map(amount, pair)
        if stock is None or cost is None:
            return
        # A 万 display loses precision. Require enough even at the adverse ends.
        lower = stock - (1000 if pair[0].endswith("万") else 0)
        upper = cost + (1000 if pair[1].endswith("万") else 0)
        if lower < upper:
            return ()  # Verified budget limit, unlike unreadable amounts (None).
        costs.append(cost)
    if any(costs):
        return tuple(costs)


def ordinary(reader, im, count):
    # Only the far-right timed blue button. The adjacent yellow control spends ingots.
    blue, green, red = np.median(im[790:831, 319:440], axis=(0, 1))
    if not (blue > 155 and blue > green > red + 45):
        return ("blocked",)
    b, g, r = np.median(im[790:831, 175:298], axis=(0, 1))
    if not (r > 180 and g > 125 and r > b + 65):
        return ("blocked",)
    if reader.read(im, (315, 786, 127, 25), 4) != "治疗":
        return ("blocked",)
    duration = reader.read(im, (346, 813, 94, 21), 4)
    if not timer(duration):
        return ("blocked",)
    return "ordinary", count, (378, 801), duration, resources(reader, im)


def running(reader, im):
    return (reader.read(im, (108, 730, 70, 28), 4) == "治疗中"
            and timer(reader.read(im, (326, 730, 79, 28), 4)))


def treatment_state(reader, im):
    if not healing_back(im):
        return
    if locate(im, "heal_empty", (90, 290, 386, 550), .8):
        return ("empty",)
    free = locate(im, "heal_free", (130, 745, 346, 846), .87)
    if not free and running(reader, im):
        return ("running",)
    if not locate(im, "heal_slider", (100, 145, 386, 715), .8):
        return ("blocked",)
    title = locate(im, "heal_title", (145, 0, 331, 155), .8)
    text = reader.read(im, (128, title[1]+71, 193, 29), 4)
    count = re.fullmatch(r"([1-9]\d{0,7})/([0-9]{1,8})", text)
    if not count or int(count[1]) > int(count[2]):
        return ("blocked",)
    if not free:
        return ordinary(reader, im, int(count[1]))
    x, y = free
    if np.median(im[y-16:y+16, x-60:x+60, 1]) < 145:
        return ("blocked",)
    return "ready", int(count[1]), free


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
            button = stable(d, lambda im: treatment_menu(im,d.reader))
            if not button:
                from infrastructure.frame_diagnostics import failure
                failure(d.report, HEAL_POLL, d.last, "未核实军医所和治疗菜单，不点击其他建筑操作")
                raise Pause("治疗伤兵 · 建筑标题或治疗按钮不匹配，跳过")
            d.tap(*button, 1)
        return True
    d.report("治疗伤兵 · 未见稳定的快捷入口或军医所，跳过")
    return False


def start_ordinary(d, task, state):
    _, wounded, button, duration, costs = state
    if not current_rules().resource_healing:
        d.report("治疗伤兵 · 普通资源治疗已关闭，跳过")
    elif costs is None:
        d.report("治疗伤兵 · 普通治疗费用未读清，未提交")
    elif not costs:
        d.report("治疗伤兵 · 普通资源不足，未提交")
    elif d.has_pending(RESOURCE_ACTION) or d.has_pending(HEAL_POLL):
        d.report("治疗伤兵 · 上次结果待核实，不重复提交普通治疗")
    else:
        task.healing_submitted = True
        entry = d.record(RESOURCE_ACTION)
        d.report("治疗伤兵 · 点击普通治疗，伤兵总数", wounded, "默认选量，预计", duration,
                 "肉、木、煤、铁显示用量", costs)
        d.tap(*button, 1)
        if stable(d, lambda im: healing_back(im) and running(d.reader, im), 6):
            d.confirm(entry)
            d.report("治疗伤兵 · 普通治疗已开工，已核实治疗中和倒计时")
        else:
            from infrastructure.frame_diagnostics import failure
            failure(d.report, HEAL_POLL, d.last, "普通治疗结果不明，未核实治疗中和倒计时，不重复提交")


def run_healing(d, task, checked=lambda: None):
    if getattr(task, "healing_submitted", False) is True:
        d.report("治疗伤兵 · 本轮已提交，跳过重复治疗")
        return
    if not open_hospital(d, task):
        return
    read = lambda im: treatment_state(d.reader, im)
    state = stable(d, read, 6)
    if not state:
        raise Pause("治疗伤兵 · 治疗页不稳定，跳过")
    # Record once, including free treatment followed by ordinary treatment.
    # An unreadable page or cost must not block the next inspection.
    if state[0] in ("empty", "running", "ready") or (
            state[0] == "ordinary" and (not current_rules().resource_healing or state[4] is not None)):
        checked()
    if state[0] == "empty":
        d.db.execute("UPDATE actions SET state='cleared' WHERE day=? AND kind IN (?,?) AND state='pending'",
                     (d.day, HEAL_POLL, RESOURCE_ACTION))
        d.report("治疗伤兵 · 暂无伤兵")
    elif state[0] == "running":
        d.db.execute("UPDATE actions SET state='cleared' WHERE day=? AND kind=? AND state='pending'",
                     (d.day, RESOURCE_ACTION))
        d.report("治疗伤兵 · 条件不满足，已经在治疗中，不加速")
    elif state[0] == "ordinary":
        start_ordinary(d, task, state)
    elif state[0] != "ready":
        d.report("治疗伤兵 · 条件不满足，缺少伤兵人数、兵种行或可核实的治疗按钮")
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

        last_empty = None

        def result(im):
            nonlocal last_empty
            now = read(im)
            last_empty = im if now == ("empty",) else None
            if now and (now[0] == "empty" or now[0] in ("ready", "ordinary") and now[1] < state[1]):
                return now

        after = stable(d, result, 6)
        if not after and last_empty is not None:
            # The animation can hide the empty ward until the last sample.
            # Extra frames can only confirm zero, never enable timed treatment.
            def empty_count(im):
                if fresh_after(last_empty, im) and read(im) == ("empty",):
                    title = locate(im, "heal_title", (145, 0, 331, 155), .8)
                    text = d.reader.read(im, (128, title[1]+71, 193, 29), 4)
                    if re.fullmatch(r"0/[1-9]\d{0,7}", text):
                        return text
            if stable(d, empty_count, 3):
                after = ("empty",)
        if after:
            d.confirm(entry)
            d.report("治疗伤兵 · 已完成免费治疗，核实伤兵减少")
            if after[0] == "ordinary":
                start_ordinary(d, task, after)
        else:
            from infrastructure.frame_diagnostics import failure
            failure(d.report, HEAL_POLL, d.last, f"治疗前伤兵 {state[1]}，结果不明，本轮不重复提交")
    if queue_map(d.last) != "城内":
        back = stable(d, healing_back)
        if not back:
            raise Pause("治疗伤兵 · 返回按钮不可辨，暂缓")
        d.tap(*back, 1)
