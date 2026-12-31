"""藏宝阁 · 寻珍搜奇 on the 476x846 game canvas."""

import itertools
import re

import cv2
import numpy as np
from game_packs.sgbh.tasks.beacon.beacon import locate, reward_continue, wait_for
from game_packs.sgbh.execution.errors import check
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.vision.visual_controls import green_tick as _green_tick
from game_packs.sgbh.policies.gameplay import current_rules

PERSONAL, ALLY = "个人宝藏", "盟友宝藏"
UNSAFE = re.compile("支付|购买|元宝|充值|消耗|使用道具|门票|确认劫掠|次数不足|[¥￥]")


def panel(reader, im):
    """Both tab positions and the back arrow must agree with the treasure header."""
    if not locate(im, "back", (8, 750, 140, 846)):
        return
    # Keep OCR scale stable when the browser switches between HD and native.
    original = im
    im = np.asarray(im)
    lines = list(reader.labels(im))
    if getattr(original, "native", None) is not None and not any(
            t == ALLY and 305 < x < 395 and 282 < y < 316 for t,x,y in lines):
        lines.extend(reader.labels(original))
    if not any(
        (t == "藏宝阁" and 180 < x < 290 and y < 48)
        or (t.startswith("寻珍搜") and 40 < x < 165 and 65 < y < 120)
        for t, x, y in lines
    ) and sum(reader.read(original,(140,0,196,50),s) == "藏宝阁" for s in (3,4,5)) < 2:
        return
    if (
        not any(t == PERSONAL and 75 < x < 165 and 282 < y < 316 for t, x, y in lines)
        and reader.read(im, (14, 275, 218, 50), 3) != PERSONAL
    ):
        return
    if (
        not any(
            t in (ALLY, "友宝藏") and 305 < x < 395 and 282 < y < 316
            for t, x, y in lines
        )
        and not any(reader.read(im, (244, 275, 216, 50), s) == ALLY for s in (4, 5))
    ):
        return
    if any(UNSAFE.search(t) for t, _, y in lines if 265 < y < 780):
        return
    left, right = (im[287:315, x : x + 42].mean() for x in (34, 260))
    if max(left, right) > 113 and abs(left - right) > 22:
        return PERSONAL if left > right else ALLY


def remaining(reader, im, name):
    # The adjacent 3/3 counter is for robbery. Never use an unlabeled fraction.
    if name == ALLY:
        box, label = (290, 212, 170, 26), "协助盟友次数"
    else:
        box, label = (265, 327, 198, 33), "剩余探宝次数"
    for scale in (3, 4, 5):
        text = reader.read(np.asarray(im), box, scale)
        if name == ALLY and "协助盟友次数" not in text and "助盟友次数" in text:
            from game_packs.sgbh.tasks.beacon.beacon import locate
            if locate(im, "ally_help", (289, 211, 326, 238), .86):
                text = text.replace("助盟友次数", "协助盟友次数")
        m = re.search(label + r"[:·,]?(\d)/(\d)$", text)
        if m and 0 < int(m[2]) and int(m[1]) <= int(m[2]):
            return int(m[1])


def stars(im, y):
    strip = im[y - 51 : y - 32, 360:453]
    gold = cv2.inRange(strip, (0, 200, 215), (120, 255, 255))
    centers = sorted(
        x + w / 2
        for x, _, w, h, size in cv2.connectedComponentsWithStats(gold)[2][1:]
        if 4 <= w <= 12 and 3 <= h <= 10 and 10 <= size <= 68
    )
    if (
        centers
        and abs(sum(centers) / len(centers) - 46) < 4
        and all(10 <= b - a <= 17 for a, b in itertools.pairwise(centers))
    ):
        return len(centers)
    return 0


def buttons(reader, im, name):
    """Read individual coloured buttons, even when full-frame OCR omits the text."""
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (33, 104, 105), (113, 255, 255))
    found = []
    for x, y, w, h, size in cv2.connectedComponentsWithStats(mask)[2].tolist()[1:]:
        if not (348 <= x <= 370 and 79 <= w <= 105 and 27 <= h <= 48 and size >= 1450):
            continue
        cy = y + h // 2
        if not ((383 if name == ALLY else 390) <= cy <= 750):
            continue
        # A one-pixel vertical shift in the first row can blank the 4x read.
        for scale in (4,5,3):
            text = reader.read(np.asarray(im), (352, cy - 24, 104, 48), scale)
            if text:
                break
        # Small fonts on the first row can disappear on the calibrated view.
        # Retry only a blank read. Never override a different action.
        if not text and name == PERSONAL and getattr(im, "native", None) is not None:
            reads = [reader.read(im, (352, cy - 24, 104, 48), s) for s in (4,5)]
            if reads[0] == reads[1]:
                text = reads[0]
        if (
            text == "领取"
            and cv2.countNonZero(
                cv2.inRange(hsv[y : y + h, x : x + w], (33, 104, 105), (85, 255, 255))
            )
            > 1400
        ):
            found.append(("领取", cy, 0))
        elif name == PERSONAL and text == "前往":
            found.append((text, cy, 0))
        elif name == ALLY and text == "帮助" and (level := stars(im, cy)):
            found.append((text, cy, level))
    first = "前往" if name == PERSONAL else "领取"
    return sorted(found, key=lambda row: (row[0] != first, -row[2], row[1]))


def _select(d, name):
    active = panel(d.reader, d.last)
    if not active:
        return False
    if active != name:
        if panel(d.reader, d.frame(0.35)) != active:
            return False
        d.tap(122 if name == PERSONAL else 352, 300)
    for attempt in range(5):
        if panel(d.reader, d.frame(.45) if attempt else d.last) == name:
            return True
    return False


def _dismiss(d):
    # The title can appear before 点击继续 and the footer moves during fade-in.
    previous = None
    for attempt in range(5):
        im = d.frame(.35) if attempt else d.last
        if not locate(im, "rewards", (85, 50, 392, 284), .75):
            return
        prompt = reward_continue(im)
        if prompt and previous and all(abs(a-b) <= 3 for a,b in zip(previous, prompt)):
            d.tap(*prompt)
            return
        previous = prompt


def _scroll(d, direction):
    d.ensure_active()
    old = d.last
    d.browser.request("scrollTreasure", direction=direction)
    im = d.frame(0.85)
    check(panel(d.reader, im) == ALLY, "盟友宝藏 · 滚动后页面变化")
    return cv2.absdiff(old[335:769, 16:348], im[335:769, 16:348]).mean() > 3


def _top(d):
    for _ in range(12):
        if not _scroll(d, "up"):
            return True
    return False


def _best_ally(d):
    # Look across pages before committing. Re-find from the top so ties
    # respect list order even when adjacent pages have overlapping rows.
    best = 0
    for page in range(12):
        rows = buttons(d.reader, d.last, ALLY)
        if rows and rows[0][0] == "领取":
            return rows[0]
        if rows:
            best = max(best, rows[0][2])
        if not _scroll(d, "down"):
            break
    else:
        return
    if not best or (page and not _top(d)):
        return
    for i in range(page + 1):
        for row in buttons(d.reader, d.last, ALLY):
            if row[0] == "领取" or row[2] >= best:
                return row
        if i == page or not _scroll(d, "down"):
            break


SLOTS = re.compile(
    r"(?:(?:已上阵|已选择?)(?:武将)?|上阵武将|选择武将|派遣武将|派遣人数)"
    r"[:：]?[（(]?([0-9])(?:/([1-9]))?[）)]?(?:人|名(?:武将)?)?"
)
CAPACITY = re.compile(r"(?:最多)?可派[出遣]([1-9])名武将")
BUSY = re.compile("忙碌|已出征|行军中|采集中|探宝中|驻守中|已派出|不可派遣")


def _first_idle(lines, top, bottom, idle_list, picked):
    # Only an explicitly available roster can use level captions as card anchors.
    blocked = [(x, y) for t, x, y in lines if BUSY.search(t) or t in ("已选", "已上阵", "已选择")]
    blocked.extend(picked)
    cards = []
    for text, x, y in lines:
        if not (24 <= x <= 452 and top + 15 < y < bottom - 26):
            continue
        if text not in ("空闲", "空闲中", "可上阵", "可派遣", "可派出") and not (
            idle_list and re.fullmatch(r"上阵|选择|(?:等级|Lv\.?)[1-9]\d{0,2}", text, re.I)
        ):
            continue
        if not any(abs(bx - x) < 42 and abs(by - y) < 58 for bx, by in blocked):
            cards.append((x, y))
    # OCR centres on the same row can differ by a few pixels.
    if cards:
        first_y = min(y for _, y in cards)
        return min((x, y) for x, y in cards if y <= first_y + 12)


def _formation_labels(reader, im):
    # Windows OCR can keep the long counter but lose short white labels on
    # coloured cards. Keep the original warnings and reject conflicting counts.
    lines = list(reader.labels(im))
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    ink = cv2.threshold(gray, 205, 255, cv2.THRESH_BINARY_INV)[1]
    for text, x, y in reader.labels(cv2.cvtColor(ink, cv2.COLOR_GRAY2BGR)):
        if not any(t == text and abs(x - ox) <= 8 and abs(y - oy) <= 8 for t, ox, oy in lines):
            lines.append((text, x, y))
    if locate(im, "back", (8,750,140,846)):
        # Resizing an HD canvas can merge the short captions with their icons.
        # Re-read only missing anchors, preserving any fee warnings from above.
        for caption, box, x, y in (
            ("派遣武将",(128,327,220,46),237,350),
            ("寻宝所需时间",(120,454,238,38),237,472),
            ("自动推荐",(340,785,130,42),405,808),
            ("派遣",(159,784,158,50),237,808),
        ):
            if any(t == caption and abs(cy-y)<12 for t,_,cy in lines):
                continue
            for scale in (3,4,5):
                text = reader.read(np.asarray(im),box,scale)
                if text == caption or (caption == "寻宝所需时间" and "宝所需时间" in text):
                    lines.append((caption,x,y))
                    break
    return lines


def _sheet_title(lines):
    # The dispatch sheet covers the lower part of a still active world map.
    for text, x, y in lines:
        if (text == "派遣武将" and 175 < x < 300 and 140 < y < 480
                and any(t.startswith(("寻宝奖励","寻宝所需时间")) and 0 < cy-y < 150
                        for t, _, cy in lines)):
            return y


def sheet_back(reader, im):
    point = locate(im, "back", (8,750,140,846))
    if point and _sheet_title(_formation_labels(reader, im)):
        return point


def _recommended(im, lines, title):
    # No numeric capacity is shown here. Plus signs are optional positions.
    if not current_rules().treasure_auto_recommend or any(
            BUSY.search(t) or SLOTS.fullmatch(t) or CAPACITY.fullmatch(t)
            for t,_,y in lines if y >= title):
        return
    if not any("自动推荐" in t and x > 355 and y > 780 for t,x,y in lines):
        return
    hsv = cv2.cvtColor(im,cv2.COLOR_BGR2HSV)
    if not _green_tick(hsv[790:830,345:379]):
        return
    if not any(t == "派遣" and 200 < x < 275 and 785 < y < 827 for t,x,y in lines):
        return
    blue = cv2.inRange(hsv[778:840,145:330], (90,110,125), (112,255,255))
    buttons = [(int(145+x+w//2),int(778+y+h//2))
               for x,y,w,h,area in cv2.connectedComponentsWithStats(blue)[2][1:]
               if 150 <= w <= 180 and 38 <= h <= 56 and area > 4900]
    if len(buttons) != 1:
        return
    # Each selected portrait has a red remove badge with a short white minus.
    heroes = 0
    for x in (184,267,350):
        badge = hsv[title+161:title+185,x-12:x+12]
        red = cv2.inRange(badge,(0,150,120),(16,255,255))
        white = cv2.inRange(badge,(0,0,180),(179,75,255))
        if (cv2.countNonZero(red) >= 80 and any(
                7 <= w <= 14 and 1 <= h <= 5 and area >= 12
                for _,_,w,h,area in cv2.connectedComponentsWithStats(white)[2][1:])):
            heroes += 1
    if not heroes:
        return
    # Look for all condition rows, including rows with a missing or red mark.
    brown = cv2.inRange(hsv,(6,95,55),(24,239,140))
    rows = [(x,y,w,h) for x,y,w,h,_ in cv2.connectedComponentsWithStats(brown)[2][1:]
            if title+245 <= y < 730 and 185 <= w <= 228 and 20 <= h <= 32]
    if len(rows) < 2 or not all(_green_tick(hsv[y:y+h,x+w-45:x+w]) for x,y,w,h in rows):
        return
    return "自动派遣", buttons[0], heroes, None


def _formation(reader, im, picked=()):
    lines = _formation_labels(reader, im)
    # Called only after a verified personal treasure 前往. The popup itself
    # can be headed 派遣武将 without repeating the name of the activity.
    popup = [y for t, x, y in lines if t.startswith("派遣武将") and 100 < x < 376 and y < 380]
    sheet = _sheet_title(lines)
    if not sheet and not popup and not any(re.search("寻宝|探宝|挖宝|宝藏", t) and y < 330 for t, x, y in lines):
        return
    if any(
        UNSAFE.search(t) or re.search("召回|替换|卸下|解锁|确认派遣", t)
        for t, x, y in lines
    ):
        return
    if sheet and not picked and not any(SLOTS.fullmatch(t) for t, _, _ in lines):
        return _recommended(im, lines, sheet)
    choices = [
        (x, y)
        for t, x, y in lines
        if t in ("推荐阵容", "一键上阵", "自动上阵") and 50 < x < 425 and 300 < y < 827
    ]
    # A dimmed 寻宝 navigation tab can remain visible below a 派遣武将 popup.
    actions = ("派遣",) if popup else ("开始寻宝", "开始探宝", "寻宝", "探宝", "出征", "派遣")
    submit = [
        (x, y)
        for t, x, y in lines
        if t in actions
        and 65 < x < 425
        and 470 < y < 827
    ]
    if len(submit) != 1:
        return
    headings = [
        y for t, x, y in lines
        if re.fullmatch("空闲武将|仅空闲(武将)?|武将空闲|仅显示空闲武将|可派[遣出]武将", t)
    ]
    if not headings and not popup:
        return
    top, bottom = min(headings or popup), submit[0][1]
    busy = any(BUSY.search(t) for t, _, _ in lines)
    counts = [m for t, _, _ in lines if (m := SLOTS.fullmatch(t))]
    if not counts and not popup and headings and not busy and len(choices) == 1 and not picked:
        return "推荐", choices[0], 0, None
    if len(counts) != 1:
        return
    selected = int(counts[0][1])
    total = int(counts[0][2]) if counts[0][2] else None
    limits = {int(m[1]) for t, _, _ in lines if (m := CAPACITY.fullmatch(t))}
    if limits:
        if len(limits) != 1 or (total and total not in limits):
            return
        total = limits.pop()
    if (total and selected > total) or (popup and total is None):
        return
    if total and selected < total and current_rules().treasure_prefer_list:
        point = _first_idle(lines, top, bottom, bool(headings), picked)
        if point and (not selected or (headings and not busy) or picked):
            return "选将", point, selected, total
    if (busy or not headings) and not (picked and len(picked) == selected == total):
        return
    if selected and (total is None or selected == total):
        return "出征", submit[0], selected, total
    if not selected and len(choices) == 1:
        return "推荐", choices[0], selected, total


def _assign(d, kind):
    previous = None
    picked = []
    # One confirmed selection per slot, then exactly one submission.
    for _ in range(10):
        # After 前往 the world map can be visible for several seconds. Wait
        # for two matching decisions, without replaying 前往 or any selection.
        action = None
        for attempt in range(8 if previous is None else 2):
            if attempt:
                d.frame(.55)
            candidate = _formation(d.reader, d.last, picked)
            if candidate and action == candidate:
                break
            action = candidate
        else:
            return
        step, point, selected, total = action
        if previous:
            last_step, _, before, capacity = previous
            if last_step == "推荐" and (step != "出征" or (capacity and total != capacity)):
                return
            if last_step == "选将" and (selected != before + 1 or total != capacity):
                d.report("个人宝藏 · 未核实本次选将结果，停止派遣")
                return
        if step in ("出征", "自动派遣"):
            if step == "自动派遣":
                d.report(f"个人宝藏 · 自动推荐已选 {selected} 名武将，派遣条件全部通过，派遣一次")
            else:
                d.report("个人宝藏 · 已核实空闲武将和寻宝按钮，提交一次")
            entry = d.record(kind)
            d.tap(*point, 2)
            return entry
        if step == "选将":
            picked.append(point)
            d.report(f"个人宝藏 · 按列表顺序选空闲武将，填第 {selected + 1}/{total} 个名额")
        else:
            d.report("个人宝藏 · 使用游戏推荐的空闲武将")
        previous = action
        d.tap(*point)


def _reopen(d, name):
    # The world can remain visible after 前往, even without a dispatch.
    from game_packs.sgbh.tasks.treasure.extra_tasks import treasure_entry
    from game_packs.sgbh.navigation.town_queue import queue_map
    location = queue_map(d.last)
    point = treasure_entry(d.last)
    if not location or not point or sheet_back(d.reader, d.last):
        return False
    fresh = d.frame(.45)
    if queue_map(fresh) != location or sheet_back(d.reader, fresh) or treasure_entry(fresh) != point:
        return False
    d.report(f"{name} · 已回到地图，重新打开藏宝阁核对标签，不重复前往")
    d.tap(*point, 2)
    if wait_for(d,lambda im: panel(d.reader, im)) is None:
        return False
    return _select(d, name)


def recheck_help(d):
    """Only reconcile a single same-day submission against its saved counter."""
    kind = ALLY + "帮助"
    pending = d.db.execute("""SELECT a.rowid, h.before_count FROM actions a
        LEFT JOIN ally_help_counts h ON h.entry=a.rowid AND h.day=a.day
        WHERE a.day=? AND a.kind=? AND a.state='pending'""", (d.day, kind)).fetchall()
    if len(pending) != 1 or not pending[0][1]:
        d.report("盟友宝藏 · 上次帮助缺少唯一的扣次基线，结果待核实")
        return
    from infrastructure.sampling import fresh_after
    entry, before = pending[0]
    previous = None
    hits = 0
    for attempt in range(3):
        im = d.frame(.55) if attempt else d.last
        if panel(d.reader, im) != ALLY or not fresh_after(previous,im):
            d.report("盟友宝藏 · 标签或新画面未核实，不重复提交")
            return
        previous = im
        left = remaining(d.reader, im, ALLY)
        if left != before-1:
            if attempt == 0 and left in (None,before):
                continue
            d.report(f"盟友宝藏 · 上次帮助待核实，提交前 {before}，当前 {left if left is not None else '未读清'}，不重复提交")
            return
        hits += 1
        if hits == 2:
            break
    if hits != 2:
        return
    d.confirm(entry)
    d.report(f"盟友宝藏 · 两次核实帮助次数 {before} → {before-1}，重新按星级选择")


def visit(d, name):
    if not _select(d, name) and not (name == ALLY and _reopen(d, name)):
        failure(d.report, name, d.last, "未核实选中标签，跳过")
        return
    policy = current_rules()
    enabled = policy.treasure_dispatch if name == PERSONAL else policy.treasure_help
    if name == ALLY and enabled and policy.treasure_recheck_help and d.has_pending(ALLY + "帮助"):
        recheck_help(d)
        if d.has_pending(ALLY + "帮助"):
            return
        if panel(d.reader,d.last) != ALLY:
            d.report("盟友宝藏 · 核实次数时标签变化，未提交")
            return
    for _ in range(16):
        left = remaining(d.reader, d.last, name)
        rows = buttons(d.reader, d.last, name)
        if name == PERSONAL and (not enabled or not left or d.has_pending(PERSONAL + "前往")):
            if enabled and left and any(r[0] == "前往" for r in rows):
                d.report("个人宝藏前往 · 上次结果待核实，不重复提交")
            rows = [r for r in rows if r[0] == "领取"]
        row = rows[0] if rows else None
        if name == PERSONAL and not row:
            notice = d.reader.read(np.asarray(d.last), (158, 465, 162, 37), 3)
            if re.fullmatch("[暂暫]未获得[藏撼]?宝图", notice):
                d.report("个人宝藏 · 暂未获得藏宝图，可通过居民事件或居民赠礼获得")
                return
        if not row or row[0] != "领取":
            if not enabled or not left:
                if enabled and left is None:
                    failure(d.report, name, d.last, "次数未读清")
                else:
                    d.report(name, "·", "仅领奖" if not enabled else "次数已用完")
                return
            if name == ALLY:
                row = _best_ally(d)
        if not row:
            timed = name == PERSONAL and any(
                "后领取" in t for t, _, _ in d.reader.labels(d.last)
            )
            status = "正在探宝，等待倒计时结束" if timed else "本轮无可操作条目"
            d.report(f"{name} · 剩余 {left} 次，{status}")
            return
        action, y, level = row
        kind = name + action
        if d.has_pending(kind):
            d.report(kind, "· 上次结果待核实，不重复提交")
            return
        before = d.last
        im = d.frame(0.4)
        if panel(d.reader, im) != name:
            d.report(kind, "· 标签变化，跳过")
            return
        fresh = buttons(d.reader, im, name)
        if (name == PERSONAL and action == "领取" and enabled and fresh
                and fresh[0][0] == "前往" and remaining(d.reader, im, name)
                and not d.has_pending(PERSONAL + "前往")):
            # A delayed 前往 appeared while verifying a claim. Re-plan on this frame.
            continue
        if (
            row not in fresh
            or cv2.absdiff(
                before[y - 32 : y + 22, 20:342], im[y - 32 : y + 22, 20:342]
            ).mean()
            > 6
            or (action != "领取" and remaining(d.reader, im, name) != left)
        ):
            d.report(kind, "· 行或次数变化，跳过")
            return
        detail = f"{level} 星 · " if level else ""
        d.report(f"{kind} · {detail}剩余次数 {left if left is not None else '未读清'}")
        if action == "前往":
            d.tap(405, y, 2)
            entry = _assign(d, kind)
            if not entry:
                d.report("个人宝藏 · 未核实推荐阵容、派遣条件或可用按钮，未提交")
                return
        else:
            entry = d.record(kind)
            if name == ALLY and action == "帮助":
                d.db.execute("INSERT INTO ally_help_counts VALUES(?,?,?)", (entry, d.day, left))
            d.tap(405, y, 2)
        if action == "前往":
            from game_packs.sgbh.tasks.treasure.extra_tasks import treasure_entry
            wait_for(d,lambda im: panel(d.reader,im) or treasure_entry(im) or reward_continue(im))
        _dismiss(d)
        if panel(d.reader, d.last) != name and not (action == "前往" and _reopen(d, PERSONAL)):
            d.report(kind, "· 等待核对结果，不重复提交")
            return
        for attempt in range(2):
            if attempt and panel(d.reader, d.frame(0.4)) != name:
                d.report(kind, "· 页面变化，保留待核实记录")
                return
            if action == "领取":
                if row in buttons(d.reader, d.last, name):
                    d.report(kind, "· 奖励行未消失，保留待核实记录")
                    return
            elif remaining(d.reader, d.last, name) != left - 1:
                d.report(kind, "· 未确认次数减少，不重复提交")
                return
        d.confirm(entry)
        if action == "前往":
            d.report(f"个人宝藏 · 派遣已确认，剩余探宝次数 {left} → {left-1}")
        else:
            d.report(kind, "· 已核实")
        if name == ALLY and left and left > 1 and not _top(d):
            return
