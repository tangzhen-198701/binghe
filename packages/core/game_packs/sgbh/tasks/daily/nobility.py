"""Account-local nobility chest and owned XP cards on the normalized canvas."""
from dataclasses import dataclass
import math
import re
import time

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate, reward_continue
from game_packs.sgbh.tasks.caravan.caravan_levels import _digit
from game_packs.sgbh.execution.errors import Pause, check
from infrastructure.ocr import text_pixels
from game_packs.sgbh.policies.gameplay import NOBILITY_POLL
from game_packs.sgbh.tasks.report.main_task import clock_digits
from game_packs.sgbh.navigation.town_queue import queue_map

GIFT = "爵位免费经验礼盒"
CARD = "爵位经验卡"


def log(d, message):
    d.report(f"{NOBILITY_POLL} · {message}")


def duration(seconds):
    return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"


def clock_db(d):
    d.db.execute("CREATE TABLE IF NOT EXISTS nobility_clock(id INTEGER PRIMARY KEY, due REAL)")
    return d.db


def deadline(d):
    row = clock_db(d).execute("SELECT due FROM nobility_clock WHERE id=1").fetchone()
    return row[0] if row and isinstance(row[0], (float, int)) and math.isfinite(row[0]) else 0


def due(d):
    left = math.ceil(deadline(d) - time.time())
    if 0 < left <= 86400:
        log(d, f"条件不满足，免费礼盒还剩 {duration(left)}，跳过本次检查")
        return False
    return True


def save_clock(d, seconds):
    clock_db(d).execute("INSERT OR REPLACE INTO nobility_clock VALUES(1,?)", (time.time() + seconds,))
    log(d, f"免费礼盒还剩 {duration(seconds)}，到期后再进入")


def icon(im, name, box, minimum=.81):
    return locate(im, "nobility_" + name, box, minimum)


def entry(im):
    if queue_map(im) == "城内":
        return icon(im, "entry", (48, 0, 136, 105), .84)


@dataclass(frozen=True)
class Detail:
    plus: tuple
    chest: tuple
    back: tuple


def badged_chest(im, plus):
    # The chest with a hanging gold lock has a shorter front panel. Require
    # its lid and the red badge at the same position relative to the body.
    from game_packs.sgbh.tasks.report.quest import game_sample
    from game_packs.sgbh.vision.visual_controls import match
    px,py = plus
    tile = cv2.resize(game_sample("nobility_chest"), (51,29))
    body = match(im, tile, (px+54,py-22,px+119,py+22), .75)
    if not body:
        return
    x,y = body.center
    lid = match(im, tile[:10,4:-4], (x-25,y-18,x+26,y), .90)
    if not lid or abs(lid.center[0]-x) > 2 or abs(lid.center[1]-(y-9)) > 2:
        return
    red = cv2.inRange(im[y-29:y-7,x+17:x+39], (0,0,160), (85,85,255))
    for _,_,w,h,area in cv2.connectedComponentsWithStats(red)[2][1:]:
        if 12 <= w <= 17 and 12 <= h <= 17 and 100 <= area <= 210:
            return body.center


def detail(im):
    if not icon(im, "title", (170, 0, 305, 110)):
        return
    level = icon(im, "level", (85, 42, 260, 200))
    plus = icon(im, "plus", (285, 110, 375, 270))
    if level and not plus:
        # The red inventory dot is optional. Match the white cross and its
        # blue background without the outer border that contains the dot.
        from game_packs.sgbh.tasks.report.quest import game_sample
        from game_packs.sgbh.vision.visual_controls import match
        core = game_sample("nobility_plus")[4:-4,4:-4]
        found = match(im, core, (306, level[1]+55, 362, level[1]+99), .94)
        if found:
            plus = found.center
    back = locate(im, "back", (0, len(im)-90, 142, len(im)))
    if not (level and plus and back and 55 < plus[1]-level[1] < 99):
        return
    y = plus[1]
    chest = icon(im, "chest", (373, y-34, 470, y+32), .74)
    if not chest:
        chest = badged_chest(im, plus)
    if chest and abs(chest[1]-y) < 10:
        return Detail(plus, chest, back)


def glyphs(mask, height, scale=1):
    parts = sorted(cv2.connectedComponentsWithStats(mask.astype(np.uint8))[2][1:].tolist())
    return [(x, _digit(mask[y:y+h,x:x+w].astype(np.uint8)*255))
            for x,y,w,h,_ in parts if height*scale <= h <= 18*scale and 2*scale <= w <= 15*scale]


def number(parts):
    if parts and all(n is not None for _,n in parts):
        return int("".join(str(n) for _,n in parts))


def progress(im, y, upgrade=False):
    # Use the original strokes for the detail log. Keep the card submission
    # checks on the calibrated red/white upgrade panel.
    band = im[y-10:y+11,128:350] if upgrade else text_pixels(im,(128,y-10,172,21))
    mask = band.min(2) > 155
    if upgrade:
        mask |= (band[:,:,2] > 155) & (band[:,:,:2].max(2) < 120)
    parts = glyphs(mask, 8, len(band)/21)
    # A single non-digit separates the current and target XP fields.
    for i, (_, n) in enumerate(parts):
        if n is None and 0 < i < len(parts)-1:
            now, target = number(parts[:i]), number(parts[i+1:])
            if target and now is not None and now <= target:
                return now, target


def timer(reader, im, page):
    x,y = page.chest
    box = (x-38, y+19, 82, 18)
    band = text_pixels(im, box)
    raw = clock_digits(reader, band)
    if raw and re.fullmatch(r"(?:[01]\d|2[0-3])[0-5]\d[0-5]\d|240000", raw):
        return int(raw[:2])*3600 + int(raw[2:4])*60 + int(raw[4:])
    return None


def upgrade_close(im):
    title = icon(im, "upgrade", (147, 30, 330, 310))
    if title:
        y = title[1]
        return icon(im, "close", (386, y-24, 475, y+24))


@dataclass(frozen=True)
class Card:
    point: tuple
    value: int
    count: int | None
    stock: int | None = None


def card(im):
    close = upgrade_close(im)
    if not close:
        return
    top = close[1]+110
    # Search each green control independently. A purchase row may sit above it.
    while top < len(im)-55:
        point = icon(im, "use", (310, top, 470, len(im)-32), .88)
        if not point:
            break
        x,y = point
        top = y+24
        green = cv2.inRange(cv2.cvtColor(im[y-21:y+21,x-55:x+55], cv2.COLOR_BGR2HSV),
                            (34,100,90), (85,255,255))
        if np.mean(green > 0) < .65:
            continue
        xp = icon(im, "xp", (110,y-47,285,y-15), .79)
        if not xp:
            continue
        left,cy = xp
        digits = im[cy-11:cy+10,109:left-35]
        value = number(glyphs(digits.max(2) < 145, 10))
        if not value:
            continue
        # A green quantity overlay is optional. Never press a number or a gold offer.
        middle = im[y-18:y+18,x-182:x-89]
        hsv = cv2.cvtColor(middle, cv2.COLOR_BGR2HSV)
        if np.mean(cv2.inRange(hsv, (10,100,130), (33,255,255)) > 0) > .35:
            continue
        count = None
        if np.mean(cv2.inRange(hsv, (34,100,90), (85,255,255)) > 0) > .55:
            count = number(glyphs(middle.min(2) > 155, 9))
            if not count:
                continue
        stock = number(glyphs(im[y+8:y+31, 50:101].min(2) > 155, 8))
        if stock == 0 or (count and stock and count != stock):
            continue
        return Card(point, value, count, stock)


def stable(d, detect):
    first = detect(d.last)
    if first and first == detect(d.frame(.25)):
        return first


def use_cards(d):
    used = 0
    while True:
        close = stable(d, upgrade_close)
        check(close, "爵位经验领取 · 未确认提升等级弹窗")
        item = stable(d, card)
        if not item:
            if not used:
                log(d, "暂无可核实的绿色使用行，跳过购买和前往")
            break
        before = progress(d.last, close[1]+79, True)
        record = d.record(CARD)
        log(d, f"点击绿色使用 · {item.value}爵位经验")
        d.tap(*item.point, .7)
        for _ in range(5):
            if upgrade_close(d.last) == close:
                after = progress(d.last, close[1]+79, True)
                next_item = card(d.last)
                if ((before and after and (after[1] > before[1] or
                     (after[1] == before[1] and after[0] == before[0]+item.value)))
                        or (next_item and next_item.value == item.value and (
                            (item.count and next_item.count == item.count-1)
                            or (item.stock and next_item.stock == item.stock-1)))):
                    d.confirm(record)
                    used += 1
                    log(d, f"已完成用卡 {used} 次，核实经验或库存变化")
                    break
            d.frame(.35)
        else:
            log(d, "用卡结果不明，不重复提交")
            break
    close = stable(d, upgrade_close)
    check(close, "爵位经验领取 · 未确认提升等级关闭按钮")
    d.tap(*close, .8)


def gift_prompt(reader, im):
    """Only an XP reward sheet opened by this turn's chest tap."""
    close = icon(im, "close", (360, 75, 474, 490))
    if not close or upgrade_close(im):
        return
    labels = [(s,x,y) for s,x,y in reader.labels(im)
              if close[1]-18 <= y < len(im)-80 and 15 < x < close[0]+12]
    words = "".join(s for s,_,_ in labels)
    if not re.search("爵位经验|登录奖励|登录礼包|连续登录|免费经验", words):
        return
    if re.search("元宝|充值|购买|消耗|支付|花费|前往|￥|¥|限购|兑换|剩余次数", words):
        return
    buttons = [(x,y) for s,x,y in labels if s in ("确认", "领取", "免费")
               and close[1]+55 < y and 70 < x < 410]
    if len(buttons) == 1:
        return close, buttons[0]
    if not buttons and re.search("已领取|已获得|明日可领|领取成功", words):
        return close, None


def read_clock(d, page):
    start = time.monotonic()
    first = timer(d.reader, d.last, page)
    fresh = d.frame(.35)
    if detail(fresh) != page:
        from infrastructure.frame_diagnostics import failure
        failure(d.report, NOBILITY_POLL, fresh, "详情页不稳定，停止核对礼盒")
        raise Pause("爵位经验领取 · 详情页不稳定")
    second = timer(d.reader, d.last, page)
    if first is not None and second is not None and 0 <= first-second <= math.ceil(time.monotonic()-start):
        return second


def ready(d, page):
    x,y = page.chest
    band = d.last[y+19:y+37,x-38:x+44]
    # Unreadable clock strokes cannot authorize a claim.
    if len(glyphs(band.min(2) > 155, 7)) >= 4:
        return False
    label = d.reader.read(d.last, (x-38,y+17,82,23), 4)
    if label in ("领取", "免费", "可领取", "免费领取"):
        return True
    dot = d.last[y-36:y-9,x+13:x+42]
    red = cv2.inRange(dot, (0,0,160), (85,85,255))
    return np.count_nonzero(red) > 85 or 0 < deadline(d) <= time.time()


def chest(d, page):
    seconds = read_clock(d, page)
    if seconds:
        save_clock(d, seconds)
        return
    if d.count(GIFT):
        log(d, "礼盒已有提交记录，待核实" if d.has_pending(GIFT) else "条件不满足，今日已有免费礼盒领取记录")
        return
    if seconds is None and not ready(d, page):
        log(d, "礼盒倒计时未读清，未核实可领，下次轮询再查")
        return
    check(stable(d, detail) == page, "爵位经验领取 · 礼盒位置不稳定")
    record = d.record(GIFT)
    log(d, "点击免费经验礼盒")
    d.tap(*page.chest, 1)
    prompt = stable(d, lambda im: gift_prompt(d.reader, im))
    if prompt:
        close, button = prompt
        if button:
            log(d, "点击免费领奖弹窗按钮")
            d.tap(*button, 1)
        if stable(d, lambda im: icon(im, "close", (360,75,474,490))) == close:
            d.tap(*close, .8)
    cont = stable(d, reward_continue)
    if cont:
        d.tap(*cont, .8)
    page = stable(d, detail)
    remaining = read_clock(d, page) if page else None
    if remaining:
        save_clock(d, remaining)
        d.confirm(record)
        log(d, "已领取免费经验礼盒，倒计时已重置")
    else:
        log(d, "免费礼盒结果不明，不重复提交")


def run_nobility(d):
    point = stable(d, entry)
    check(point, "爵位经验领取 · 未确认城内权字入口")
    log(d, "点击权字入口")
    d.tap(*point, 1)
    page = stable(d, detail)
    for _ in range(4):
        if page:
            break
        d.frame(.5)
        page = stable(d, detail)
    if not page:
        from infrastructure.frame_diagnostics import failure
        failure(d.report, NOBILITY_POLL, d.last, "未确认爵位详情页，保留现场，不重复点击入口")
        raise Pause("爵位经验领取 · 未确认爵位详情页")
    y = page.plus[1]
    level = d.reader.read(d.last, (123,y-94,119,31), 3)
    value = progress(d.last, y)
    if re.fullmatch(r"爵位等级:?\d+", level) and value:
        log(d, f"{level} · 经验 {value[0]}/{value[1]}")
    chest(d, page)
    page = stable(d, detail)
    check(page, "爵位经验领取 · 未返回爵位详情，暂缓用卡")
    if d.has_pending(CARD):
        log(d, "上次用卡结果待核实，不重复提交")
    else:
        log(d, "点击经验进度旁加号")
        d.tap(*page.plus, .9)
        use_cards(d)
        page = stable(d, detail)
    check(page, "爵位经验领取 · 未确认详情页返回按钮")
    d.tap(*page.back, 1)
    check(queue_map(d.last) == "城内", "爵位经验领取 · 未返回地图")

