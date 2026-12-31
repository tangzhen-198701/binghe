"""Rank roster heroes and allow at most one verified shard conversion per goal."""
import re

import cv2
import numpy as np

from game_packs.sgbh.tasks.hero import hero_training as heroes
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.tasks.report.quest import ReportRetry, game_sample, match_icon, reference, report_map
from game_packs.sgbh.tasks.hero.star_upgrade import close_dialog, detail, dialog, submit


from game_packs.sgbh.vision.task_guides import fingertips


def guided_slot(image):
    # Match the palm and slanted finger, then project back to the fingertip.
    slots = {heroes.card_slot(point) for point in fingertips(image) if 55 <= point[1] < 766}
    for key in ("search_hand", "search_hand_mid", "guided_search_near", "guided_search_finger"):
        tile = game_sample(key)
        scores = cv2.matchTemplate(image[55:766], tile, cv2.TM_CCOEFF_NORMED)
        for y, x in zip(*np.where(scores >= .74)):
            slot = heroes.card_slot((int(x)+5, int(y)+55))
            if slot is not None:
                slots.add(slot)
    if len(slots) == 1:
        return slots.pop()


def guided_card(task, rank=0):
    from game_packs.sgbh.tasks.report.main_task import icon
    from game_packs.sgbh.navigation.town_queue import queue_map
    task.star_tier = None
    task.star_selected = None
    opened = False
    previous = None
    roster = None
    for _ in range(7):
        im = task.frame()
        if heroes.is_roster(task.reader, im):
            roster = im
            opened = True
            cards = heroes.owned_cards(task.reader,im)
            if cards:
                if rank >= len(cards):
                    return
                chosen = cards[rank]
                if chosen == previous:
                    task.star_tier = chosen.tier
                    task.star_selected = chosen
                    task.log(f"升星 · 两帧确认优先武将 {chosen.tier}{chosen.nation}{chosen.troop}")
                    return chosen.point
                previous = chosen
                continue
            if rank:
                return
            slot = guided_slot(im)
            if slot and slot == previous:
                task.log(f"升星 · 两帧指引一致，第{slot[0]+1}行第{slot[1]+1}列")
                point = 64+116*slot[1], 145+184*slot[0]
                if not heroes.recruitable(task.reader,im,point):
                    return point
            previous = slot
        else:
            previous = None
        if not opened and (report_map(im) or queue_map(im)):
            point = heroes.home_menu(task.reader, im) or icon(im, "hero")
            if point:
                opened = True
                task.click(point)
                continue
        if task.stop.wait(.35):
            raise InterruptedError
    failure(task.log, "升星", roster if roster is not None else im,
            "列表指引未连续两帧指向唯一卡片" if roster is not None else "未识别到武将列表")


def number(reader, im, box, pattern):
    values = [reader.read(im, box, s) for s in (3, 4, 5)]
    valid = [v for v in values if re.fullmatch(pattern, v)]
    if len(valid) >= 2 and len(set(valid)) == 1:
        return tuple(map(int, valid[0].split("/")))


def gap(owned, cost, stock):
    if all(type(v) is int and 0 <= v <= 99999 for v in (owned, cost, stock)):
        return cost-owned if 0 < cost-owned <= stock else 0
    return 0


def blue(im, x, y):
    region = im[y-16:y+16, x-16:x+16]
    return region.shape[:2] == (32,32) and cv2.inRange(region,(140,85,0),(255,225,135)).mean() > 75


def shard_label(reader, im):
    # Item restriction applies only to universal-shard conversion.
    lines = reader.labels(im)
    titles = [y for t,x,y in lines if t == "获取更多" and 180<x<300 and 40<y<190]
    if len(titles) == 1:
        labels = [t[:-2] for t,_,y in lines if titles[0]+28<y<titles[0]+74
                  and re.fullmatch(r"[一-龥]{2,5}碎片", t)]
        if len(labels) == 1 and labels[0] not in ("通用", "专属", "赵云", "吕布"):
            return labels[0]


def more(reader, im, name, shards):
    lines = reader.labels(im)
    title = [y for t,x,y in lines if t == "获取更多" and 180<x<300 and 40<y<190]
    if len(title) != 1:
        return
    y = title[0]
    cross = match_icon(im[y-22:y+23,415:469],reference("tab_close"),.82)
    if not cross or not any(t == name+"碎片" and y+28<by<y+74 for t,_,by in lines):
        return
    if number(reader,im,(178,y+62,130,34),r"\d{1,5}/[1-9]\d{0,4}") != shards:
        return
    rows = [by for t,x,by in lines if t == "通用碎片兑换" and 90<x<300 and y+100<by<690]
    if len(rows) != 1:
        return
    go = [(x,by) for t,x,by in lines if t == "前往" and 330<x<440
          and 0<by-rows[0]<44 and blue(im,x,by)]
    if len(go) == 1:
        return (415+cross[0],y-22+cross[1]), go[0]


def quantity(reader, im, stock):
    lines = reader.labels(im)
    titles = [y for t,x,y in lines if t == "兑换" and 194<x<282 and 160<y<465]
    if len(titles) != 1 or any(re.search("元宝|支付|购买|充值",t) for t,_,_ in lines):
        return
    y = titles[0]
    if not any(t in (f"已拥有:{stock}", f"已拥有：{stock}") and y+95<by<y+141 for t,_,by in lines):
        return
    pair = number(reader,im,(316,y+159,101,35),r"(?:0|[1-9]\d{0,4})/[1-9]\d{0,4}")
    if not pair or pair[1] != stock or pair[0] > stock:
        return
    if reader.read(im,(162,y+311,153,46),4) == "使用" and blue(im,193,y+334):
        return pair[0], y


def single_stock(reader, im, y):
    # Chinese OCR often returns an empty string for a single white numeral.
    # Require one isolated glyph at the count's right edge before repeating it.
    if not isinstance(im,np.ndarray) or im.shape != (846,476,3):
        return
    mask = cv2.inRange(im[y+513:y+534,65:129],(180,180,180),(255,255,255))
    glyphs = [box for box in cv2.connectedComponentsWithStats(mask)[2][1:] if box[4] >= 6]
    if len(glyphs) != 1:
        return
    x,top,w,h,_ = glyphs[0]
    if not (15 <= x <= 20 and 3 <= top <= 7 and 4 <= w <= 11 and 10 <= h <= 15):
        return
    strip = 255-np.hstack([mask[:,14:29]]*3)
    values = [reader.read(strip,(0,0,45,21),s) for s in (3,4,5)]
    if len(set(values)) == 1 and re.fullmatch(r"([0-9])\1\1",values[0]):
        return (int(values[0][0]),)


def universal_type(im, y):
    tile = im[y+481:y+518,38:73]
    if tile.shape != (37,35,3):
        return None
    h,s,v = cv2.split(cv2.cvtColor(tile,cv2.COLOR_BGR2HSV))
    kinds = [kind for kind,lo,hi in (("传奇",7,27),("史诗",125,157),("稀有",93,115))
             if np.mean((h>=lo)&(h<=hi)&(s>145)&(v>160)) > .22]
    return kinds[0] if len(kinds)==1 else None


def exchange(task, daily, name, state, *, reserve=0):
    reader = task.reader
    key = "指引兑换·"+name
    if (not task.policy.guided_star_exchange or name in ("赵云","吕布")
            or daily.has_pending(key) or daily.has_pending("专属碎片升星·"+name)):
        task.log("升星 · 通用兑换未授权或上次结果待核实")
        return state
    y = state.close[1]
    for attempt in range(2):
        im = task.frame()
        if dialog(reader,im) != state:
            failure(task.log,"升星",im,"升星弹窗已变化，不兑换")
            return state
        stock_read = number(reader,im,(68,y+498,58,41),r"0|[1-9]\d{0,4}")
        if not stock_read:
            stock_read = number(reader,im,(61,y+501,40,40),r"0|[1-9]\d{0,4}")
        if not stock_read:
            stock_read = single_stock(reader,im,y)
        if not stock_read or (attempt and stock_read[0] != stock):
            failure(task.log,"升星",im,"通用碎片库存未连续核实，不兑换",boxes=[(68,y+498,58,41)])
            return state
        if stock_read[0] and not blue(im,396,y+430):
            failure(task.log,"升星",im,"碎片加号未核实，不兑换",boxes=[(380,y+414,32,32)])
            return state
        stock = stock_read[0]
        tier = getattr(task,"star_tier",None)
        if stock and tier in ("传奇","史诗","精英"):
            required = "稀有" if tier == "精英" else tier
            if universal_type(im,y) != required:
                task.log(f"升星 · 未核实{required}通用碎片，不兑换")
                return state
    needed = gap(*state.shards, max(0, stock-reserve))
    task.log(f"升星 · {name}专属 {state.shards[0]}/{state.shards[1]}，可兑 {stock}，本格计划兑换 {needed}")
    if not needed:
        task.log(f"升星 · 可兑{stock}，材料不足以补齐本格，关闭")
        return state
    task.click((396,y+430),1)
    source = task.frame()
    if name == heroes.GUIDED:
        name = shard_label(reader, source)
        if not name or daily.has_pending("指引兑换·"+name) or daily.has_pending("专属碎片升星·"+name):
            raise ReportRetry("升星 · 兑换物品受限、未识别或待核实，不兑换")
    route = more(reader,source,name,state.shards)
    if not route or more(reader,task.frame(),name,state.shards) != route:
        raise ReportRetry("升星 · 未确认本人碎片和通用碎片兑换行")
    task.click(route[1],1)
    selected = quantity(reader,task.frame(),stock)
    if not selected or selected[0] != 0:
        raise ReportRetry("升星 · 未核实初始数量和库存")
    _, top = selected
    shortcut = [(x,y) for text,x,y in reader.labels(task.last_image)
                if re.sub(r"[，,\s]","",text) == f"兑换{needed}个提升1阶" and top+221 <= y <= top+269
                and 165 <= x <= 300] if reserve or getattr(task,"use_exchange_choice",False) is True else []
    if len(shortcut)==1:
        task.click((162,shortcut[0][1]),.6)
    elif needed > 4:
        daily.ensure_active()
        daily.browser.request("quantityDrag", x=117, y=top+176, direction=117+round(144*needed/stock))
        daily.frame(.6)
    for _ in range(10):
        im = task.frame()
        selected = quantity(reader,im,stock)
        if not selected or selected[1] != top:
            break
        if selected[0] == needed:
            if quantity(reader,task.frame(),stock) != selected:
                break
            task.log(f"升星 · {name}两次核实已选 {needed}/{stock}，准备使用")
            entry = daily.record(key)
            task.click((238,top+334),1.5)
            expected = (state.shards[1],)*2
            updated = more(reader,task.frame(),name,expected)
            if not updated or more(reader,task.frame(),name,expected) != updated:
                raise ReportRetry("升星 · 兑换待核实，不重复使用")
            task.click(updated[0],1)
            fresh = dialog(reader,task.frame())
            if not fresh or fresh.progress != state.progress or fresh.shards != expected:
                raise ReportRetry("升星 · 兑换后进度待核实，不重复提交")
            daily.confirm(entry)
            task.log(f"升星 · {name}已核实兑换{needed}片")
            return fresh
        x = 295 if selected[0] < needed else 84
        if not blue(im,x,top+176):
            break
        task.click((x,top+176),.4)
    raise ReportRetry("升星 · 兑换数量未稳定匹配缺口，未使用")


def stable_detail(task, target):
    from game_packs.sgbh.tasks.hero.hero_roster import Card
    from infrastructure.sampling import fresh_after
    task.star_target_reached = False
    previous = original = None
    selected = getattr(task,"star_selected",None)
    roster = None
    attempt = 0
    while attempt < 5:
        if attempt and task.stop.wait(.35):
            raise InterruptedError
        attempt += 1
        im = task.frame()
        info = detail(im, heroes.GUIDED, guided=True)
        if info is None:
            if (original is None and isinstance(selected, Card)
                    and heroes.still_first(task.reader,im,selected.point,selected)):
                if roster is not None and fresh_after(roster,im):
                    task.log("升星 · 两帧仍在同一武将列表，重开首张一次")
                    task.click(selected.point,2)
                    selected = None
                    attempt = 0
                roster = im
            else:
                roster = None
            previous = None
            continue
        if original is None:
            original = im
        elif not heroes.same_detail(original, im):
            failure(task.log, "升星", im, "指引武将详情变化，不操作")
            return
        if previous == info:
            if info[0] >= target*5:
                task.log(f"升星 · 已填{info[0]}格，已达{target}星目标")
                task.star_target_reached = True
                return
            task.log(f"升星 · 目标武将已填{info[0]}格，核对升星弹窗")
            return im, info
        previous = info
    failure(task.log, "升星", im, "星级或蓝箭头未连续核实")


def promote(task, daily, target, *, stage=0):
    from game_packs.sgbh.tasks.hero.hero_plan import active
    if active() is not None:
        from game_packs.sgbh.tasks.hero.hero_walk import cultivate
        return cultivate(task, daily, "star", target, stage=stage)
    if stage:
        return
    from game_packs.sgbh.tasks.report.main_task import icon
    for rank in range(16):
        card = guided_card(task, rank)
        if not card:
            task.log("未执行 · 升星 · 未找到其他可核实的优先武将")
            return
        task.click(card)
        confirmed = stable_detail(task, target)
        if confirmed:
            break
        if not task.star_target_reached:
            return
        back = icon(task.last_image,"return")
        if not back or not task.star_tier:
            return
        task.click(back)
    else:
        return
    original, info = confirmed
    name = heroes.GUIDED
    task.click(info[1],1.5)
    im = task.frame()
    state = dialog(task.reader,im)
    for _ in range(4):
        if state and state.progress == info[0] and state.shards:
            break
        if task.stop.wait(.4):
            raise InterruptedError
        state = dialog(task.reader,task.frame())
    if not state:
        failure(task.log, "升星", im, "未核实弹窗")
        raise ReportRetry("升星 · 未核实弹窗")
    task.log(f"升星 · {name}详情 {info[0]} 格，弹窗 {state.progress} 格，专属碎片 {state.shards}")
    if state.progress == info[0] and state.shards:
        converted = False
        if state.shards[0] < state.shards[1]:
            before = state
            state = exchange(task,daily,name,state)
            converted = state.shards == (before.shards[1],)*2
        elif state.shards[0] == state.shards[1]:
            task.log("升星 · 专属刚好相等，未超过费用且无缺口，不兑换")
        if (converted or state.shards[0] > state.shards[1]) and state.button and submit(task,daily,name,state,original=original):
            return
    if state.progress is None or state.shards is None:
        failure(task.log, "升星", task.last_image, "升星弹窗星格或专属碎片未核实，请确认弹窗识别")
    else:
        task.log("升星 · 本格材料或按钮条件不满足，关闭")
    close_dialog(task,state)
