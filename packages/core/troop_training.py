"""Collect finished troops and start one normal batch at the same camp."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from beacon import locate
from construction import _back, _close_sheet, _drawer_top, _find, _stable, refill_button
from quest import match_icon, reference, return_to_town
from town_queue import _collapse, queue_map

CAMPS = {"步兵营": "infantry", "弓兵营": "archer", "骑兵营": "cavalry"}


@lru_cache(None)
def sample(name):
    path = Path(__file__).with_name("beacon_assets") / f"training_{name}.png"
    return cv2.imdecode(np.fromfile(path, np.uint8), 1)


def _words(reader, im, box):
    for scale in (4, 3, 5):
        yield reader.read(im, box, scale)


def queue_rows(reader, im):
    """Only the three camp icons between the training and research headings."""
    arrow = _collapse(im)
    if not arrow:
        return {}
    top = arrow[1] - 200
    panel = np.asarray(im[top:top+410, :233])
    template = reference("daily/22")
    heading = match_icon(panel[:, :90], template[303:320, 9:67], .79, (1,))
    if not heading:
        headings = [y for t,x,y in reader.labels(panel)
                    if x < 90 and t in ("训兵队列", "训练队列")]
        if len(headings) != 1:
            return {}
        heading = (0, headings[0])
    rows = {}
    for index, camp in enumerate(CAMPS):
        anchor = 344 + 47 * index
        expected = heading[1] + 33 + 47 * index
        if expected < 22 or expected + 22 > len(panel):
            continue
        icon = template[anchor-11:anchor+11, 17:42]
        pos = match_icon(panel[expected-18:expected+18, :54], icon, .78, (1,))
        if not pos:
            continue
        y = expected - 18 + pos[1]
        right = panel[y-19:y+19, 178:226]
        tick = match_icon(right, sample("tick"), .74, (1, .94, 1.06))
        text = panel[y-4:y+22, 51:177]
        green = cv2.inRange(text, (0, 130, 0), (172, 255, 157))
        if tick and cv2.countNonZero(green) > 18:
            status = (50, y-6, 128, 29)
            if any("待领取" in t for t in _words(reader, panel, status)) or (
                reader.read(255-green, (0, 0, green.shape[1], green.shape[0]), 5) == "待领取"
            ):
                rows[camp] = ("待领取", (178 + tick[0], top + y - 19 + tick[1]))
            continue
        shortcut = _find(panel, "shortcut", (176, y-20, 225, y+20), .76)
        if not shortcut:
            continue
        if _find(panel, "idle", (54, y-6, 178, y+22)) or any(
            t in ("空闲", "空闲中") for t in _words(reader, panel, (60, y-5, 110, 26))
        ):
            rows[camp] = ("空闲中", (shortcut[0], top + shortcut[1]))
        elif any(re.fullmatch(r"\d{2}:[0-5]\d:[0-5]\d", t) for t in
                 _words(reader, panel, (62, y-3, 106, 25))):
            rows[camp] = ("训练中", None)
    return rows


def bubble(im, camp):
    if _collapse(im) or queue_map(im) != "城内":
        return
    point = match_icon(im[120:624, 44:430], sample(CAMPS[camp]), .80, (1, .96, 1.04))
    if point:
        x, y = point[0]+44, point[1]+120
        # A soldier portrait must sit inside the white map speech bubble.
        if (im[y-25:y-19, x-12:x+12].min(axis=2) > 220).mean() > .50:
            return x, y


def training_menu(reader, im, camp):
    point = match_icon(im[175:737], sample("menu"), .83, (1, .96, 1.04))
    if not point:
        return
    x, y = point[0], point[1]+175
    # The radial menu places the camp plaque above and left of the training icon.
    if x < 125 or x > 437 or y < 177:
        return
    if (camp in _words(reader, im, (x-121, y-168, 90, 36))
            and "训练" in _words(reader, im, (x-37, y+13, 74, 35))):
        return x, y


def _tiers(im, at_end=False):
    """Left to right, coloured tiers precede grey locked tiers."""
    strip = cv2.cvtColor(im[364:465], cv2.COLOR_BGR2GRAY)
    disks = cv2.HoughCircles(strip, cv2.HOUGH_GRADIENT, 1, 55, param1=65, param2=19,
                             minRadius=36, maxRadius=43)
    if disks is None:
        return
    centers = sorted(round(float(x)) for x,y,_ in disks[0] if abs(y-50) <= 4 and 39 <= x <= 437)
    if (len(centers) < 4 or any(not 82 <= b-a <= 92 for a,b in zip(centers, centers[1:]))):
        return
    active, selected = [], []
    locked = False
    for x in centers:
        saturation = cv2.cvtColor(im[392:435, x-27:x+27], cv2.COLOR_BGR2HSV)[:, :, 1]
        fraction = (saturation > 60).mean()
        if fraction < .12:
            locked = True
        elif fraction > .45 and not locked:
            active.append(x)
        else:
            return
        if all((im[y-6:y+7, u-6:u+7].min(axis=2) > 128).sum() > 12
               for u in (x-41, x+41) for y in (373,455) if 6 <= u <= 469) and 47 <= x <= 428:
            selected.append(x)
    if not active:
        return "right"
    if not locked and not at_end:
        return "left"
    if len(selected) > 1 or (selected and selected[0] not in active):
        return
    return active[-1], selected == [active[-1]]


@dataclass(frozen=True)
class Batch:
    title: str
    count: int
    missing: tuple
    button: tuple


def offer(reader, im, camp, at_end=False):
    if im.shape[:2] != (846,476):
        return
    button = match_icon(im[680:742, 280:442], sample("train"), .82, (1, .96, 1.04))
    if not button or not _find(im, "clock", (278, 712, 354, 757), .77):
        return
    blue = cv2.inRange(im[697:744, 250:295], (145,98,0), (255,215,128))
    if blue.mean() < 145:
        return
    title = next((m[0] for t in _words(reader, im, (197,307,139,52))
                  if (m := re.search(camp[:2]+r"[一-龥]{1,6}$", t))), None)
    if not title:
        return
    tiers = _tiers(im, at_end)
    if not tiers or isinstance(tiers, str):
        return tiers
    x, highest = tiers
    if not highest:
        return (x, 414)
    quantity = next((int(t) for t in _words(reader, im, (316,634,74,44))
                     if re.fullmatch(r"[1-9]\d{0,4}", t)), None)
    if not quantity:
        return
    missing = []
    for resource, x, y in (("food",86,570), ("wood",86,604), ("coal",310,570), ("iron",310,604)):
        if not match_icon(im[y-16:y+16, x-17:x+17], sample(resource), .78, (1, .96, 1.04)):
            return
        cost = im[y-12:y+12, x+14:x+147]
        if cv2.countNonZero(cv2.inRange(cost,(0,0,157),(135,145,255))) > 12:
            missing.append(resource)
        if (cost.min(axis=2) > 165).sum() < 45:
            return
    return Batch(title, quantity, tuple(missing), (280+button[0],680+button[1]))


def _choose(task, phone, camp):
    at_end = False
    changed = False
    for _ in range(7):
        result = _stable(task, lambda im: offer(task.reader, im, camp, at_end), 3)
        if isinstance(result, Batch) or result is None:
            return result
        if isinstance(result, tuple):
            if changed:
                return
            task.click(result, 1)
            changed = True
            continue
        if changed or task.stop.is_set():
            return
        old = task.last_image[380:464].copy()
        phone.request("scrollTraining", direction=result)
        if task.stop.wait(1):
            raise InterruptedError
        if cv2.absdiff(old, task.frame()[380:464]).mean() < 3:
            if result != "left":
                return
            at_end = True


def _state(db, camp, state):
    with db:
        db.execute("INSERT OR REPLACE INTO troop_training VALUES (?,?)", (camp, state))


def _submit(task, phone, db, camp, batch):
    if batch.missing and not task.policy.training_refill:
        task.log(f"训兵 · {camp}资源不足，已关闭补齐")
        return
    # Register before either a paid-in-resources batch or a resource sheet
    # can open. No timeout or process restart may replay this submission.
    with db:
        if not db.execute("UPDATE troop_training SET state='pending' WHERE camp=? AND state='collected'",
                          (camp,)).rowcount:
            return
    task.log(f"训兵 · {camp}最高已解锁兵种 {batch.title}，按当前数量 {batch.count} 训练")
    task.click(batch.button, 2)
    if task.policy.training_refill and (batch.missing or refill_button(task.frame())):
        point = _stable(task, refill_button, 3)
        if not point:
            task.log("训兵 · 未看到已核实的补齐弹窗，保留待核实记录")
            return
        task.log("训兵 · 使用背包资源，一键补齐所有")
        task.click(point, 2)
        close = _stable(task, lambda im: _close_sheet(im) if refill_button(im) else None, 2)
        if close:
            task.click(close, 1)
        updated = _stable(task, lambda im: offer(task.reader, im, camp, True))
        if (not isinstance(updated, Batch) or updated.missing
                or (updated.title, updated.count) != (batch.title, batch.count)):
            task.log("训兵 · 未确认同一批次资源充足，未再次训练")
            return
        task.click(updated.button, 2)
    page = _drawer_top(task, phone)
    if page is not None and _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) == ("训练中", None):
        _state(db, camp, "confirmed")
        task.log(f"训兵 · 已核实{camp}出现训练倒计时")
    else:
        task.log(f"训兵 · {camp}开训结果待核实，不重复提交")


def _open_camp(task, phone, db, camp):
    def destination(im):
        if _collapse(im):
            row = queue_rows(task.reader, im).get(camp)
            if row and row[0] == "空闲中":
                return "空闲中", row[1]
            return
        if point := training_menu(task.reader, im, camp):
            return "训练", point
        if offer(task.reader, im, camp):
            return "训练页", None
        if point := bubble(im, camp):
            return "领兵", point
        if location := queue_map(im):
            return location, None

    seen = set()
    for _ in range(5):
        found = _stable(task, destination, 4)
        if not found or found[0] in seen:
            return False
        stage, point = found
        seen.add(stage)
        if stage == "训练页":
            return True
        if stage == "训练":
            task.click(point, 2)
            return True
        if stage == "城外":
            return_to_town(task.last_image, task.frame, task.tap, task.stop, task.log)
        elif stage == "城内":
            # The green check may have collected troops directly. Only use
            # the shortcut belonging to the same, now idle, camp.
            if _drawer_top(task, phone) is None:
                return False
        elif stage == "空闲中":
            _state(db, camp, "collected")
            task.click(point, 2)
        elif stage == "领兵":
            x, y = point
            patch = task.last_image[y+40:y+99, x-32:x+32].copy()
            task.click(point, 1.5)
            def building(im):
                if (queue_map(im) == "城内" and not _collapse(im) and not bubble(im, camp)
                        and not training_menu(task.reader, im, camp)
                        and cv2.absdiff(patch, im[y+40:y+99, x-32:x+32]).mean() < 18):
                    return x, y+65
            target = _stable(task, building, 3)
            if target:
                _state(db, camp, "collected")
                task.click(target, 2)
    return False


def collect_and_train(task, phone, db, page):
    """Visit each completed camp once, refreshing the drawer after every trip."""
    if not task.policy.train_troops:
        return page
    visited = set()
    while page is not None and len(visited) < len(CAMPS):
        rows = queue_rows(task.reader, page)
        if not rows:
            break
        db.execute("CREATE TABLE IF NOT EXISTS troop_training(camp TEXT PRIMARY KEY, state TEXT)")
        states = dict(db.execute("SELECT camp,state FROM troop_training"))
        for camp, (status, point) in sorted(rows.items(), key=lambda row: row[1][0] != "待领取"):
            if camp in visited:
                continue
            state = states.get(camp)
            if status == "训练中" and state == "pending":
                if _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) == rows[camp]:
                    _state(db, camp, "confirmed")
            elif status == "待领取" and state in (None, "confirmed"):
                break
            elif status == "空闲中" and state in ("claiming", "collected"):
                break
        else:
            break
        visited.add(camp)
        if _stable(task, lambda im: queue_rows(task.reader, im).get(camp), 3) != (status, point):
            return task.last_image
        if status == "待领取":
            _state(db, camp, "claiming")
            task.log(f"训兵 · 优先领取{camp}已完成的士兵")
            task.click(point, 2)
        if _open_camp(task, phone, db, camp):
            _state(db, camp, "collected")
            batch = _choose(task, phone, camp)
            if batch:
                _submit(task, phone, db, camp, batch)
            else:
                task.log(f"训兵 · {camp}未核实最高可训等级、数量或蓝色训练按钮")
        else:
            task.log(f"训兵 · {camp}领取或定位结果不明，等待复查")
        # If the training form remained open (e.g. disabled refill), use
        # its own back arrow. Never use a stale training or offer location.
        def back_button(im):
            point = locate(im, "back", (8,750,140,846))
            if point and offer(task.reader, im, camp, True):
                return point
        back = _stable(task, back_button, 2)
        if back:
            task.click(back, 1)
        _back(task)
        page = _drawer_top(task, phone)
    return page
