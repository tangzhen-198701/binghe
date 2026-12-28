"""集结营寨. Only an explicit rejection permits a second dispatch."""
import re

import cv2
import numpy as np

from sampling import verify_once
from beacon import (board_stamina, enter_board, leave_board, locate, on_map,
                    reward_continue, wait_for)
from main_task import building_icon
from quest import active_plus, match_icon, queue_offer_close, reference

ITEM = "集结营寨·补充体力"
CAMP = r"(?:目标:?)?(?:集结|山贼|烽火)?[营苣]寨(?:等级\d+)?"
PAID = r"元宝|充值|购买|付费|支付|[¥￥]"


def _point(lines, pattern, low=0, high=846):
    hits = [(x, y) for t, x, y in lines if low <= y <= high and re.fullmatch(pattern, t)]
    return hits[0] if len(hits) == 1 else None


def _stable(d, read):
    value = read(d.last)
    if value and verify_once(d.frame, read, value, .4, previous=d.last):
        return value


def _cross(im):
    return (locate(im, "allytask_cross", (370, 42, 475, 540), .78)
            or building_icon(im, "cross") or building_icon(im, "x"))


def _back(im):
    return locate(im, "back", (0, 750, 140, 846))


def _button(im, p):
    if not p:
        return False
    x, y = p
    tile = im[y-13:y+14, x-46:x+47]
    return tile.size and (np.ptp(tile.astype("int16"), axis=2) > 80).mean() > .32


def _opening(reader, im, attack):
    lines = reader.labels(im)
    if attack:
        if not on_map(im) or not _point(lines, CAMP, 35, 370):
            return
        action = _point(lines, "集结攻击", 145, 640)
    else:
        # The title and the submit button can both read 发起集结.
        if not _point(lines, r".*(?:3分钟|00:03:00).*", 150, 600):
            return
        action = _point(lines, "发起集结", 405, 780)
    if (action and _button(im, action)
            and not any(re.search(PAID, t) for t, _, y in lines if abs(y-action[1]) < 38)):
        return action


def formation(reader, im, target=CAMP, *, retry_title=False):
    if not _back(im):
        return
    title = reader.read(im, (108, 73, 260, 46), 4)
    if retry_title and not re.fullmatch(target,title):
        title = reader.read(im, (108,73,260,46), 3)
    capacity = reader.read(im, (5, 708, 240, 37), 4)
    troops = re.fullmatch(r"军队容量[:·.,]?([1-9]\d*)/([1-9]\d*)", capacity)
    if not re.fullmatch(target, title) or not troops or int(troops[1]) > int(troops[2]):
        return
    tile = im[782:842, 156:320]
    blue = cv2.inRange(tile, (140, 85, 0), (255, 225, 122))
    if cv2.countNonZero(blue) < 2400:
        return
    action = reader.read(im, (165, 805, 145, 32), 4)
    token = re.fullmatch(r"出征[、·]?([1-9]\d{0,2})?", action)
    if token:
        # A number is a stamina cost only in the presence of the wheat icon.
        wheat = reference("raid9")[305:323, 218:238]
        if token[1] and not (match_icon(tile, wheat, .72, (.8, .9, 1, 1.1, 1.2))
                             or locate(im, "rally_cost", (196,803,301,836), .85)):
            return
        return title, troops.groups(), int(token[1]) if token[1] else None


def _shortage(reader, im):
    cross = _cross(im)
    if cross and cross[0] >= 365:
        lines = reader.labels(im)
        if _point(lines, r".*体力(?:值)?(?:不足|不够).*", cross[1]-20, 720):
            return cross


def dispatch(d, key, budget, reserve):
    """Return entry, cost and whether the game explicitly declined the march."""
    for attack in (True, False):
        point = _stable(d, lambda im: _opening(d.reader, im, attack))
        if not point:
            d.report("集结营寨 · 未核实", "集结攻击" if attack else "默认时间与发起集结")
            if not attack and (close := _stable(d, _cross)):
                d.tap(*close, 1)
            return None, None, False
        d.tap(*point, 2)
    if close := _stable(d, lambda im: queue_offer_close(d.reader, im)):
        d.report("集结营寨 · 配兵前出征队列已满，无法出征，关闭扩充提示")
        d.tap(*close, 1)
        return None, None, False
    # The faction bonus briefly covers the target name.
    wait_for(d, lambda im: formation(d.reader, im), attempts=5)
    selection = _stable(d, lambda im: formation(d.reader, im))
    if not selection:
        d.report("集结营寨 · 未核实营寨目标、默认兵力或出征按钮")
        return None, None, False
    cost = selection[2]
    if (cost is None and reserve) or (cost and budget >= cost and budget-cost < reserve):
        d.report("集结营寨 · 无法保证体力预留，暂缓")
        return None, None, False
    if cost and budget < cost:
        return None, cost, True
    d.ensure_active()
    entry = d.record(key)
    d.report("集结营寨 · 保留默认时间与配兵，点击出征")
    d.tap(237, 815, 2)
    if close := _stable(d, lambda im: _shortage(d.reader, im)):
        d.tap(*close, 1)
        if _stable(d, lambda im: formation(d.reader, im)) == selection:
            d.db.execute("UPDATE actions SET state='rejected' WHERE rowid=?", (entry,))
            return None, cost, True
    return entry, cost, False


def _bag(reader, im):
    return _back(im) and reader.read(im, (140, 0, 196, 65), 3) == "行囊"


def _icons(im, remembered):
    # Probe only square slots on the resource grid. Cache the inner art, never a
    # coordinate. A match only changes inspection order, not permission to use.
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 38, 96)
    tiles = []
    # The wheat can touch the top of the grid and merge with its border.
    wheat = locate(im, "rally_wheat", (0, 58, 476, 701), .89)
    if wheat:
        x, y = wheat
        tiles.append((x, y, gray[y-21:y+15, x-18:x+18].copy()))
    for contour in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if 50 <= w <= 96 and abs(w-h) <= 5 and 55 <= y <= 704-h and cv2.contourArea(contour) > .78*w*h:
            cx, cy = x+w//2, y+h//2
            if any(abs(cx-a)+abs(cy-b) < 30 for a, b, _ in tiles):
                continue
            art = gray[cy-21:cy+15, cx-18:cx+18].copy()
            tiles.append((cx, cy, art))
    def order(tile):
        x, y, art = tile
        known = remembered is not None and cv2.absdiff(art, remembered).mean() < 15
        return (x, y) != wheat, not known, y//18, x
    return sorted(tiles, key=order)


def _dialog(reader, im):
    # The inventory's white item sheet has no X. A tap outside closes it.
    if (_bag(reader, im) and _quantity(im)
            and reader.read(im, (160,264,156,34), 3) == "体力"
            and reader.read(im, (185,511,100,44), 4) == "使用"):
        return "体力", (65, 808)
    cross = _cross(im)
    if not cross or cross[0] < 370 or cross[1] < 40:
        return
    title = reader.read(im, (124, cross[1]-18, 228, 37), 4)
    if title:
        return title, cross


def _quantity(im):
    matches = [i for i in (1, 2, 3)
               if locate(im, f"rally_qty{i}", (366,455,402,489), .89)]
    return matches[0] if len(matches) == 1 else None


def item_controls(reader, im):
    dialog = _dialog(reader, im)
    if not dialog or dialog[0] != "体力":
        return
    lines = reader.labels(im)
    if dialog[1] == (65, 808):
        if any(re.search(PAID, t) for t, _, y in lines if 267 <= y <= 572):
            return
        use = (238, 532)
        if not _button(im, use):
            return
        plus = active_plus(im)
        if plus and not (313 <= plus[0] <= 340 and 460 <= plus[1] <= 485):
            return
        stocks = [reader.read(im, (227,355,48,26), s) for s in (3, 4)]
        qty = _quantity(im)
        if (qty and stocks[0] == stocks[1] and re.fullmatch(r"[1-9]\d*", stocks[0])
                and qty <= int(stocks[0])):
            return qty, int(stocks[0]), plus, use
        return
    top = dialog[1][1]
    if any(re.search(PAID, t) for t, _, y in lines if top < y < 760):
        return
    use = _point(lines, "使用", top+80, 760)
    if not use or not _button(im, use):
        return
    quantities = [int(t) for t, x, y in lines if re.fullmatch(r"[1-9]\d*", t)
                  and 295 <= x <= 440 and 35 <= use[1]-y <= 115]
    stocks = [int(m[1]) for t, _, y in lines if top < y < use[1]-30
              and (m := re.fullmatch(r"(?:拥有|持有|数量|拥有数量)[:x×]?(\d+)", t))]
    if len(quantities) != 1 or len(stocks) > 1:
        return
    plus = active_plus(im)
    if plus and not 35 <= use[1]-plus[1] <= 115:
        return
    return quantities[0], stocks[0] if stocks else None, plus, use


def _use(d, limit):
    expected = None
    for _ in range(limit):
        controls = _stable(d, lambda im: item_controls(d.reader, im))
        if not controls:
            return
        qty, stock, plus, use = controls
        if expected is not None and qty != expected:
            return
        target = min(limit, stock) if stock is not None else limit
        if qty == target:
            d.ensure_active()
            entry = d.record(ITEM, qty)
            d.report(f"集结营寨 · 使用行囊体力 {qty} 个，返回核对余额")
            d.tap(*use, 2)
            return entry
        if qty > target or not plus:
            return
        expected = qty+1
        d.tap(*plus, .5)


def _inspect(d, limit):
    db = d.db
    db.execute("CREATE TABLE IF NOT EXISTS rally_icon(id INTEGER PRIMARY KEY, art BLOB)")
    row = db.execute("SELECT art FROM rally_icon WHERE id=1").fetchone()
    saved = np.frombuffer(row[0], np.uint8).reshape(36,36) if row and len(row[0]) == 1296 else None
    for x, y, art in _icons(d.last, saved):
        if not _bag(d.reader, d.last):
            break
        current = cv2.cvtColor(d.last[y-21:y+15, x-18:x+18], cv2.COLOR_BGR2GRAY)
        if cv2.absdiff(art, current).mean() > 10:
            break
        d.tap(x, y, .8)
        dialog = _stable(d, lambda im: _dialog(d.reader, im))
        if not dialog:
            break
        title, close = dialog
        if title == "体力":
            db.execute("INSERT OR REPLACE INTO rally_icon VALUES(1,?)", (art.tobytes(),))
            return _use(d, limit)
        d.tap(*close, .8)


def refill(d, limit, before):
    if not limit or d.has_pending(ITEM):
        return
    leave_board(d)
    entry = None
    if _stable(d, on_map):
        d.tap(202, 810, 1.5)
        if _stable(d, lambda im: _bag(d.reader, im)):
            tab = _stable(d, lambda im: _point(d.reader.labels(im), "资源", 702, 785))
            if tab:
                d.tap(*tab, 1)
                if _stable(d, lambda im: _bag(d.reader, im)):
                    entry = _inspect(d, limit)
    if reward_continue(d.last):
        d.tap(238, 779, 1)
    if dialog := _stable(d, lambda im: _dialog(d.reader, im)):
        d.tap(*dialog[1], 1)
    if _bag(d.reader, d.last) and (back := _stable(d, _back)):
        d.tap(*back, 1.5)
    wait_for(d, on_map, "集结营寨 · 行囊退出后未核实地图")
    enter_board(d, retry=True)
    if entry:
        after = _stable(d, lambda im: board_stamina(d.reader, im))
        if after and after > before:
            d.confirm(entry)
            d.report(f"集结营寨 · 体力 {before} → {after}")
            return after
    d.report("集结营寨 · 无可用体力或未确认兑换，暂停该集结")
