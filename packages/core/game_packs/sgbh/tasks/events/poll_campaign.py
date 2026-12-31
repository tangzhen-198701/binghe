"""Timed visit to the campaign chest and a single player-initiated battle."""
import re
import time
import sqlite3
from contextlib import closing

import cv2

from infrastructure.sampling import observe
from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.events.campaign_rewards import chapter_prize, reward_action
from game_packs.sgbh.execution.errors import Pause
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.main_task import allowed, enabled, icon, power
from game_packs.sgbh.navigation.town_queue import queue_map


def campaign_state(db, blocked=None):
    if not isinstance(db, sqlite3.Connection):
        return False
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS campaign_retry (id INTEGER PRIMARY KEY CHECK(id=1), blocked INTEGER NOT NULL)")
        if blocked is not None:
            db.execute("INSERT OR REPLACE INTO campaign_retry VALUES (1,?)", (int(blocked),))
        row = db.execute("SELECT blocked FROM campaign_retry WHERE id=1").fetchone()
    return bool(row and row[0])


def retry_blocked(db, policy, log):
    if policy.campaign_retry_after_growth and campaign_state(db):
        log("讨伐 · 上次战败后未确认武将培养提升，本次仅检查宝箱")
        return True
    return False


def mark(im, name, box, threshold=.78):
    return locate(im, "campaign_" + name, box, threshold)


def main_icon(im, name, box):
    x, y, right, bottom = box
    point = icon(im[y:bottom, x:right], name)
    if point:
        return x + point[0], y + point[1]


def stable(d, read, tries=5):
    """Two fresh matching frames. A timeout never repeats the preceding action."""
    return observe(d.frame, read, attempts=tries, timeout=12).value


def entrance(im):
    if not queue_map(im):
        return
    if mark(im, "hosting", (0, 792, 120, 846), .73):
        return "托管中", None
    if point := mark(im, "home", (0, 790, 113, 846)):
        return "讨伐", point


def back(im):
    return locate(im, "back", (0, 757, 145, 846))


def page(im):
    arrow = back(im)
    if not arrow:
        return
    if mark(im, "overview", (56, 0, 419, 206)):
        if point := mark(im, "hub", (52, 415, 423, 772)):
            return "南征北战", point, arrow
    if point := main_icon(im, "fight", (132, 754, 342, 846)):
        return "关卡", point, arrow
    if point := mark(im, "next_chapter", (132, 754, 342, 846), .88):
        return "章节完成", point, arrow
    start = main_icon(im, "start", (245, 750, 429, 846))
    if start and enabled(im, start):
        return "配阵", start, arrow


def arrival(reader, frame, tap, log):
    """Wait for the real page, including any rewards covering the entrance."""
    previous = None
    claimed = False
    dismissed = set()
    for attempt in range(18):
        im = frame(.35 if attempt else 0)
        action = reward_action(reader, im)
        if not action:
            state = page(im)
            if not state:
                exit_point = defeat_exit(reader,im) if attempt >= 2 else None
                if exit_point and previous == ("战败",exit_point):
                    return previous
                previous = ("战败",exit_point) if exit_point else None
                continue
            point = chapter_prize(im) if state[0] in ("关卡", "章节完成") else None
            if point and claimed:
                if not dismissed:
                    previous = None
                    continue
                point = None
            action = ("领取章节奖励", point) if point else ("就绪", state)
        if action != previous:
            previous = action
            continue
        name, point = action
        if name == "就绪":
            return point
        if name == "领取章节奖励":
            claimed = True
            dismissed.clear()
            log("讨伐 · 右上角显示可领取，点击章节奖励")
        elif name not in dismissed:
            dismissed.add(name)
            log(f"讨伐 · 获得奖励，{name}")
        else:
            # A slow or unchanged prompt never authorizes another click.
            continue
        tap(*point, 1)
        previous = None


def dismiss_defeat(state, db, tap, log):
    if not state or state[0] != "战败":
        return False
    campaign_state(db,True)
    log("讨伐 · 已确认战败提示，点击底部退出，等待武将培养提升后再挑战")
    tap(*state[1],1.5)
    return True


def advance_chapter(state, reader, frame, tap, log):
    if not state or state[0] != "章节完成":
        return state if state and state[0] == "关卡" else None
    if not current_rules().campaign_next_chapter:
        log("讨伐 · 已关闭自动进入下一章节")
        return
    log("讨伐 · 点击下一章节")
    tap(*state[1], 1.5)
    state = arrival(reader, frame, tap, log)
    if state and state[0] in ("关卡", "配阵", "战败"):
        return state
    log("讨伐 · 未确认新章节，不重复点击")


def leave(d):
    for _ in range(4):
        state = stable(d, lambda im: ("主页",) if queue_map(im) else page(im))
        if not state:
            break
        if state[0] == "主页":
            return
        d.tap(*state[2], 1)
    raise Pause("讨伐 · 未确认返回地图")


def leave_after_defeat(d):
    leave(d)
    d.report("讨伐 · 结算后已核实返回地图")


def coin_chest(im):
    # An overflowing chest has a different silhouette from the closed one.
    # Require the coins, timer plate and blue auto-battle button together.
    if im.shape[:2] != (846,476):
        return
    hsv = cv2.cvtColor(im,cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv[659:739,343:460],(5,65,146),(30,255,255))
    auto = cv2.inRange(hsv[785:831,389:450],(88,90,135),(112,255,255))
    plate = hsv[742:760,354:456]
    cyan = cv2.inRange(plate,(80,65,135),(107,255,255))
    dark = cv2.inRange(plate,(0,0,0),(179,255,80))
    if gold.mean()>50 and auto.mean()>65 and cyan.mean()>12 and dark.mean()>25:
        return 402,707


def chest(im):
    state = page(im)
    if not state:
        return
    if state[0] == "南征北战":
        x, y = state[1]
        return mark(im, "hub_chest", (x+32, y-125, min(476, x+175), y+27), .73)
    if state[0] in ("关卡", "章节完成"):
        return (mark(im, "chapter_chest", (315, 449, 476, 777), .73)
                or main_icon(im, "chest", (303, 433, 476, 781)) or coin_chest(im))


def reward_panel(im):
    if not main_icon(im, "reward", (120, 20, 353, 343)):
        return
    claim = main_icon(im, "claim", (95, 301, 376, 753))
    if claim and enabled(im, claim):
        return "领取", claim
    if cross := main_icon(im, "close", (400, 25, 476, 343)):
        return "关闭", cross


def collect(d, point):
    d.tap(*point, 1)
    panel = stable(d, reward_panel)
    if not panel:
        raise Pause("讨伐 · 宝箱未出现讨伐奖励弹窗")
    if panel[0] == "关闭":
        d.report("讨伐 · 未确认可领取按钮，关闭宝箱")
        d.tap(*panel[1], 1)
        return
    d.tap(*panel[1], 1)
    def result(im):
        action = reward_action(d.reader,im)
        if action:
            return action
        # The timed reward grid may only say 点击继续 over the dimmed fight button.
        if (not reward_panel(im)
                and d.reader.read(im,(169,782,140,45),4) == "点击继续"
                and cv2.inRange(im[220:440,30:445],(0,60,0),(240,235,250)).mean()>60
                and not any(re.search("购买|消耗|支付|充值|自选|请选择|是否|取消|[￥¥]",t)
                            for t,_,_ in d.reader.labels(im))):
            return "点击继续",(238,598)
    more = stable(d, result, 8)
    if not more:
        raise Pause("讨伐 · 领取结果未核实，本轮不重复领箱")
    d.report("讨伐 · 已领取挂机宝箱")
    d.tap(*more[1], 1)


def stage(reader, im, box):
    text = reader.read(im, box, 3)
    if text.startswith("第") and text.endswith("关"):
        text = text[1:-1]
    if m := re.fullmatch(r"(\d{1,3})[-一—–](\d{1,3})", text):
        return m[1] + "-" + m[2]


def formation(reader, im):
    state = page(im)
    if not state or state[0] != "配阵":
        return
    left = main_icon(im, "left", (33, 0, 116, 70))
    right = main_icon(im, "right", (360, 0, 441, 70))
    if left and right and abs(left[1] - right[1]) < 8:
        own = power(reader, im, left, True)
        enemy = power(reader, im, right, False)
    elif reader.read(im, (112, 788, 134, 44), 3) == "一键上阵":
        own = enemy = None
    else:
        return
    return stage(reader, im, (184, 9, 108, 28)), own, enemy, state[1]


def read_formation(reader, frame, allow_unrated):
    """Wait through missing power labels, never through conflicting readings."""
    from infrastructure.sampling import fresh_after
    last = previous = candidate = None
    for attempt in range(4):
        image = frame(.35 if attempt else 0)
        if not fresh_after(last,image):
            previous = None
            continue
        last = image
        result = formation(reader,image)
        if not result or (not allow_unrated and None in result[1:3]):
            previous = None
            continue
        if candidate and result != candidate:
            return
        if previous == result:
            return result
        candidate = previous = result


def battle_start(result, expected, policy, log):
    if not result or (expected and result[0] and result[0] != expected):
        log("讨伐 · 未确认配阵或关卡不符，跳过")
        return
    number, own, enemy, start = result
    if policy.campaign_start_unrated and (own is None or enemy is None or own == enemy):
        reason = "战力无法核对" if None in (own, enemy) else f"双方战力相同（{own}）"
        log(f"讨伐 · {reason}，按设置直接开始战斗")
        return start
    log(f"讨伐 · {number or '配阵'} 我方{own}，对方{enemy}")
    if allowed(own, enemy, policy.campaign_deficit_limit):
        return start
    if own and enemy and enemy - own > policy.campaign_deficit_limit:
        log(f"讨伐 · 对方领先{enemy-own}，超过限制{policy.campaign_deficit_limit}，返回")
    else:
        log("讨伐 · 战力未核实，返回")


def controls(im):
    # The pause icon anchors the row. Only the two buttons below it may be changed.
    pause = mark(im, "pause", (398, 395, 476, 556))
    if not pause:
        return
    x, y = pause
    settings = []
    for i, name in enumerate(("skill", "double"), 1):
        v = y + i*51
        tile = im[v-19:v+20, x-19:x+20]
        if tile.shape != (39,39,3):
            return
        hsv = cv2.cvtColor(tile, cv2.COLOR_BGR2HSV)
        if (hsv[:,:,1] > 80).mean() < .4 or (hsv[:,:,2] > 165).mean() < .45:
            return
        active = mark(im, name, (x-23,v-22,x+24,v+23), .70)
        settings.append(None if active else (x, v))
    return tuple(settings)


def victory(im):
    if mark(im, "victory", (211, 44, 476, 305), .70):
        return mark(im, "auto", (41, 581, 302, 766))


def victory_exit(reader,im):
    if victory(im) and any(reader.read(im,(125,795,220,42),s) == "点击任意位置退出" for s in (3,4)):
        return 238,816


def confirm(im):
    # Require the automatic challenge message, not a generic blue 确认.
    if mark(im, "prompt", (31, 206, 412, 538), .74):
        return mark(im, "confirm", (253, 356, 461, 701))


def defeat_exit(reader, im, lines=None):
    if lines is None:
        if reader.read(im,(132,795,215,43),3) != "点击任意位置退出":
            return
        lines = reader.labels(im)
    elif not any(t == "点击任意位置退出" for t,_,_ in lines) or reader.read(im,(132,795,215,43),3) != "点击任意位置退出":
        return
    if (any(t == "小技巧" and 200<x<276 and 330<y<375 for t,x,y in lines)
            and any(t == "提升武将" and 85<x<190 and 380<y<430 for t,x,y in lines)
            and any(t == "取得更强力的武将" and 100<x<225 and 450<y<505 for t,x,y in lines)
            and any(t == "点击任意位置退出" and 200<x<276 and 790<y<838 for t,x,y in lines)):
        return 238,816


def failure(reader, im, lines=None):
    lines = reader.labels(im) if lines is None else lines
    for text, x, y in lines:
        if text == "返回" and 50 <= x <= 250 and 476 <= y <= 813:
            box = (x-44, y-20, 88, 40)
            caption = reader.read(im, box, 3)
            if caption == "返回":
                return x, y
            if (not caption and any(t == "重新开始" and 210 <= u-x <= 250 and abs(y-v) <= 5
                                    for t,u,v in lines)
                    and all(reader.read(im, box, scale) == "返回" for scale in (4,5))):
                return x, y
    if exit_point := defeat_exit(reader, im, lines):
        return exit_point
    # OCR can merge the two captions or omit the stylized defeat banner.
    # Locate both blue buttons and independently verify their labels.
    band = im[500:776]
    blue = cv2.inRange(band, (145,98,0), (255,215,128))
    boxes = [cv2.boundingRect(c) for c in cv2.findContours(
        blue, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]]
    pair = sorted((x+w//2,500+y+h//2) for x,y,w,h in boxes
                  if 175 <= w <= 225 and 40 <= h <= 70)
    if len(pair) != 2:
        return
    (x,y),(u,v) = pair
    if (abs(y-v) <= 5 and 210 <= u-x <= 250
            and reader.read(im,(x-44,y-20,88,40),3) == "返回"
            and reader.read(im,(u-72,v-20,144,40),3) == "重新开始"):
        return x,y


def battle(d, db=None):
    deadline = time.monotonic() + current_rules().campaign_result_seconds
    changed = set()
    while time.monotonic() < deadline:
        im = d.frame(.8)
        buttons = controls(im)
        if buttons:
            for i, point in enumerate(buttons):
                if point and i not in changed:
                    if controls(d.frame(.25)) == buttons:
                        changed.add(i)
                        d.tap(*point, .6)
                        d.report("讨伐 · 切换至", ("自动", "×2")[i])
                    break
            continue
        if victory(im):
            point = stable(d, victory)
            if not point:
                continue
            d.report("讨伐 · 胜利，点击自动讨伐")
            d.tap(*point, .85)
            accept = stable(d, confirm)
            if not accept:
                raise Pause("讨伐 · 未核实自动挂机提示，不点击确认")
            d.tap(*accept, 1.5)
            home = stable(d, entrance, 10)
            if home and home[0] == "托管中":
                d.report("讨伐 · 已回到主页，自动讨伐已开启")
            elif queue_map(d.last):
                d.report("讨伐 · 已返回主页，托管状态待下次检查")
            else:
                raise Pause("讨伐 · 已确认自动讨伐，等待核实地图，不重复点击")
            return
        state = page(im)
        if state and state[0] == "配阵":
            # The old formation can still be visible while the battle loads.
            continue
        if queue_map(im) or state:
            leave(d)
            return
        point = failure(d.reader, im)
        if point and failure(d.reader, d.frame(.35)) == point:
            campaign_state(db, True)
            d.report("讨伐 · 战败，等待武将培养提升后再挑战")
            d.tap(*point, 1)
            leave_after_defeat(d)
            return
    raise Pause("讨伐 · 等待战斗结果超时，不重复开战")


def timed_chest(d, state):
    """The hub and the chapter expose the same reward. Never submit twice."""
    point = stable(d, chest, 3)
    if not point:
        return state, False
    d.report(f"讨伐 · {state[0]}已确认计时宝箱，点击查看")
    collect(d, point)
    fresh = stable(d, page)
    if not fresh or fresh[0] != state[0]:
        raise Pause("讨伐 · 宝箱退出后页面发生变化")
    return fresh, True


def run_campaign(d, database=None):
    if database is not None:
        with closing(sqlite3.connect(database)) as db:
            return _run_campaign(d, db)
    return _run_campaign(d, None)


def _run_campaign(d, db):
    entry = stable(d, entrance, 3)
    if not entry or entry[0] != "讨伐":
        d.report("讨伐 · 托管中，本轮跳过" if entry else "讨伐 · 未确认空闲入口，本轮跳过")
        return
    d.tap(*entry[1], 1.5)
    visited = False
    state = arrival(d.reader, d.frame, d.tap, d.report)
    for kind in ("南征北战", "关卡"):
        if dismiss_defeat(state,db,d.tap,d.report):
            return leave_after_defeat(d)
        if not state:
            raise Pause("讨伐 · 未确认总览或章节页")
        if kind == "关卡":
            if state[0] == "章节完成" and retry_blocked(db, current_rules(), d.report):
                if not visited:
                    timed_chest(d, state)
                leave(d)
                return
            state = advance_chapter(state, d.reader, d.frame, d.tap, d.report)
            if dismiss_defeat(state,db,d.tap,d.report):
                return leave_after_defeat(d)
            if not state or state[0] == "配阵":
                break
        if state[0] != kind:
            continue
        if not visited:
            state, visited = timed_chest(d,state)
        if kind == "南征北战":
            d.tap(*state[1], 1.4)
            state = arrival(d.reader, d.frame, d.tap, d.report)
            continue
        if not visited:
            d.report("讨伐 · 未发现可确认的计时宝箱，检查关卡")
    if retry_blocked(db, current_rules(), d.report):
        leave(d)
        return
    if state:
        expected = None
        if state[0] == "关卡":
            expected = stage(d.reader, d.last, (180, 775, 124, 30))
            d.tap(*state[1], 1.5)
        result = read_formation(d.reader,d.frame,current_rules().campaign_start_unrated)
        start = battle_start(result, expected, current_rules(), d.report)
        if start:
            d.tap(*start, 1.2)
            battle(d, db)
            return
    leave(d)
