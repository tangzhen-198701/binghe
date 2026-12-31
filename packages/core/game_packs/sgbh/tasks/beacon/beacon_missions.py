"""Verified world actions reached through the selected beacon pin."""
import re
import cv2
import numpy as np

from game_packs.sgbh.execution.errors import check
from game_packs.sgbh.tasks.daily.daily import wait_faction_banner
from game_packs.sgbh.tasks.report.quest import (bandit_victory_hd, dispatch_cost_confirmed, enter_world, match_icon, queue_count,
                   queue_offer_close, reference, town_button)
from game_packs.sgbh.tasks.beacon.beacon import (board, board_stamina, close_detail, completed, enter_board,
                    entrance, finish_reward, go_button, leave_board, locate, near,
                    reward_continue, unchecked, wait_for)

MINES = ("特等煤矿", "特等铁矿", "特等伐木场", "特等农舍")
COST = {"招抚流民": 10, "征伐流寇": 10, "讨平山贼": 10}


def detail(reader, im):
    # The 474×843 portal canvas can bleed the description into the title.
    # Re-read the same pixels with tighter margins, never guess missing glyphs.
    wide = (94, 619, 255, 37)
    readings = {}
    for box, scale in ((wide, 3), (wide, 4), (wide, 5), (wide, 2),
                       ((94, 619, 173, 37), 4), ((94, 620, 220, 34), 4),
                       ((95, 620, 177, 32), 4), ((94, 620, 220, 34), 3),
                       ((94, 620, 220, 34), 5)):
        text = reader.read(im, box, scale)
        match = re.fullmatch(r"([\u4e00-\u9fff]{4,5})[.·、。:,：]?等级([1-9]\d?)[.]?", text)
        if match and match[1] in (*MINES, *COST, "集结营寨"):
            if box[2] == 177 and len(match[1]) > 4:
                continue
            readings.setdefault((match[1], match[2]), set()).add(scale)
    if not readings:
        # The description can bleed into 营. Never accept a similar character
        # as a substitute. Require the whole title and level in both crops.
        narrow = reader.read(im,(94,620,186,33),4)
        camp = re.fullmatch(r"集结营寨[.·、。:,：]?等级([1-9]\d?)[.]?",narrow)
        if camp and reader.read(im,(93,616,187,37),6) == narrow:
            return "集结营寨", int(camp[1])
        return
    # One 22 was read as 2. The level is part of the duplicate guard, so
    # never pick a different name or choose between two complete levels.
    (name, level) = max(readings, key=lambda pair: len(pair[1]))
    if any(n != name or not level.startswith(v) for n, v in readings):
        return
    if (len(readings) > 1 or len(level) == 1) and len(readings[name, level]) < 2:
        return
    return name, int(level)


def slots(d):
    # World target cards hide the queue count. Read it before entering the tower.
    if not town_button(d.last) or not entrance(d.last):
        return None
    count = queue_count(d.reader, d.last)
    if count and town_button(d.frame(.3)) and queue_count(d.reader, d.last) == count:
        return tuple(map(int, count.split("/")))


def _text(reader, im, box, pattern):
    return any(re.fullmatch(pattern, reader.read(im, box, s)) for s in (4, 3, 5))


def _amount(reader, im, box):
    # Adjacent digits can fuse into letters. Ignore non-numeric reads but
    # never choose between conflicting numeric values.
    value = None
    reads = [(box, scale) for scale in (4, 3, 2, 5)]
    if box == LOAD:
        # Slightly wider crop separates adjacent 0 and 1 on the HD canvas.
        reads.extend(((32, 742, 135, 30), scale) for scale in (5, 2))
        # Try different margins when the middle digits merge (e.g. 60m41).
        # Require two complete numeric reads, never replace letters with digits.
        reads.extend([((33, 745, 84, 24), 2), ((30, 739, 85, 34), 3)])
    for region, scale in reads:
        raw = reader.read(im, region, scale)
        if not re.fullmatch(r"\d+",raw):
            continue
        if not re.fullmatch(r"[1-9]\d{0,8}",raw):
            return None
        if value is not None:
            return int(raw) if raw == value else None
        value = raw


STOCK = (287, 148, 98, 30)
LOAD = (34, 743, 127, 29)


def _ten(im):
    # The same wheat and white 10 are used for rescue and attack.
    tile = im[303:325, 214:263]
    gold = cv2.inRange(tile[:, :25], (0, 105, 185), (155, 245, 255))
    # The background is red on attacks, green on rescues. Compare only the
    # two white glyphs, rejecting an extra digit or a red insufficient balance.
    def digits(patch):
        return cv2.inRange(patch, (175, 175, 175), (255, 255, 255))
    actual = digits(im[304:324, 236:273])
    ten = digits(reference("raid9")[306:321, 241:259])
    x, _, w, _ = cv2.boundingRect(actual)
    return (cv2.countNonZero(gold) >= 40 and 3 <= x <= 12 and 11 <= w <= 18
            and match_icon(actual, ten, .72, (1, .95, 1.05)) is not None)


def _mine_idle(reader, im):
    # Windows OCR often returns an empty string for the single 无 character.
    # Require the actual glyph, a blank name area and the 采集者 label then.
    for scale in (4, 3, 5):
        text = reader.read(im, (338, 172, 49, 36), scale)
        if text:
            return text == "无"
    return (locate(im, "mine_idle", (357, 176, 387, 206), .91)
            and im[182:201, 172:361].min() > 190
            and _text(reader, im, (90, 176, 89, 30), "采集者"))


def world_action(reader, im, name):
    if not town_button(im) or not entrance(im):
        return None
    if name in MINES:
        if (not _text(reader, im, (168, 56, 146, 45), name)
                or not _text(reader, im, (85, 203, 127, 38), "采集倍率")
                or not _mine_idle(reader, im)
                or not _amount(reader, im, STOCK)):
            return None
        tile = im[279:316, 167:308]
        if (cv2.countNonZero(cv2.inRange(tile, (150, 100, 0), (255, 219, 119))) > 2100
                and _text(reader, im, (190, 275, 96, 43), "采集")):
            return (237, 297)
    elif name in ("招抚流民", "讨平山贼"):
        tile = im[285:320, 174:300]
        action, low, high = (("营救", (0, 110, 0), (98, 245, 125)) if name == "招抚流民"
                             else ("讨伐", (150, 100, 0), (255, 219, 119)))
        if (cv2.countNonZero(cv2.inRange(tile, low, high)) > 1800
                and _text(reader, im, (169, 88, 139, 47), name)
                and _text(reader, im, (201, 279, 74, 29), action)
                and _ten(im)):
            return (237, 302)
    elif name == "征伐流寇":
        if (_text(reader, im, (172, 82, 108, 54), r"征伐流寇|流寇等级[1-9]\d?")
                and match_icon(im[277:331, 199:276], reference("raid9")[284:324, 217:261], .83)
                and _ten(im)):
            return (237, 302)


def formation(reader, im, name, stock=None):
    if not locate(im, "back", (8, 750, 140, 846)):
        return None
    if name == "征伐流寇":
        title = match_icon(im[70:119, 161:315], reference("raid10")[85:107, 190:285], .83)
        if not title:
            title = all(reader.read(im,(184,75,108,40),s) == "流寇" for s in (3,5))
        if (title and reader.read(im, (295, 734, 170, 50)) == "胜券在握"
                and (match_icon(im[730:774, 308:461], reference("raid31")[748:765, 352:417], .91)
                     or bandit_victory_hd(im))
                and cv2.countNonZero(cv2.inRange(im[744:770,345:430], (0,150,0), (120,255,130))) > 65
                and dispatch_cost_confirmed(reader, im)
                and match_icon(im[788:844, 163:316], reference("raid31")[803:827, 191:281], .84)):
            return (237, 815)
    elif name in MINES and _text(reader, im, (151, 74, 174, 43), name):
        amount = reader.read(im, (5, 708, 240, 37), 4)
        pattern = r"军队容量[:：·.,]?(\d+)/(\d+)"
        capacity = re.fullmatch(pattern, amount)
        if not capacity:
            pair = [reader.read(im, (5, 708, 240, 37), s) for s in (3, 5)]
            if pair[0] == pair[1]:
                capacity = re.fullmatch(pattern, pair[0])
        # The fraction is troop count. Cargo is the resource row below it.
        load = _amount(reader, im, LOAD)
        if (capacity and 0 < int(capacity[1]) <= int(capacity[2])
                and stock and load and load >= stock
                and _text(reader, im, (180, 806, 118, 34), "出征")
                and match_icon(im[792:846, 163:316], reference("daily/33")[806:840, 180:298], .81)):
            return (237, 815)


def _remember_pin(d, entry, pin):
    # Retain the original table name for pending duels from previous versions.
    d.db.execute("CREATE TABLE IF NOT EXISTS duel_pin(entry INTEGER PRIMARY KEY,x INTEGER,y INTEGER)")
    d.db.execute("INSERT OR REPLACE INTO duel_pin VALUES(?,?,?)", (entry, int(pin[0]), int(pin[1])))


def reconcile_pins(d, marks):
    """Only a stable completion at the recorded pin can confirm a delayed mission."""
    if not marks:
        return
    d.db.execute("CREATE TABLE IF NOT EXISTS duel_pin(entry INTEGER PRIMARY KEY,x INTEGER,y INTEGER)")
    pending = d.db.execute("""SELECT a.rowid,p.x,p.y FROM actions a JOIN duel_pin p ON p.entry=a.rowid
        WHERE a.day=? AND a.kind LIKE '烽火台军情·%' AND a.state='pending'""", (d.day,)).fetchall()
    for entry, x, y in pending:
        if sum(near((x,y), (px,py), 24) for _,px,py in pending) != 1:
            continue
        if sum(near(mark, (x,y), 12) for mark in marks) != 1:
            continue
        fresh = d.frame(.4)
        if board(fresh) and sum(near(mark, (x,y), 12) for mark in completed(fresh)) == 1:
            d.confirm(entry)
            d.report("烽火台 · 已复核原位置军情绿勾，解除待确认记录")
        return True


def duel_start(d):
    # Only used after verifying the mountain bandit card. Exclude numbered
    # campaign formations, even if their bottom controls are identical.
    from game_packs.sgbh.tasks.events.poll_campaign import page, stage
    if stage(d.reader, d.last, (184,9,108,28)):
        return
    if d.arena_formation():
        return 335,806
    # HD rendering changes the green button's shading. Require its lit
    # caption, the back control and the neighbouring auto-lineup caption.
    layout = page(d.last)
    if (layout and layout[0] == "配阵" and near(layout[1],(335,806),6)
            and _text(d.reader,d.last,(112,788,134,44),"一键上阵")):
        return layout[1]


def _duel(d, key, pin=None):
    ready = wait_for(d, lambda im: duel_start(d))
    start = duel_start(d) if ready is not None else None
    if start:
        d.frame(.5)
    if not start or duel_start(d) != start:
        d.report("烽火台 · 未核实山贼配阵及开始战斗按钮，未开战")
        return None
    d.ensure_active()
    entry = d.record(key)
    if pin:
        _remember_pin(d, entry, pin)
    d.report("烽火台 · 讨平山贼，按当前配阵直接开始战斗")
    d.tap(*start, 4)
    for _ in range(55):
        if board(d.last) or entrance(d.last) or reward_continue(d.last):
            break
        # The settlement has a blue 返回 button above 点击任意位置退出.
        tile = d.last[672:722, 206:333]
        if (cv2.countNonZero(cv2.inRange(tile, (150, 100, 0), (255, 219, 119))) > 2400
                and _text(d.reader, d.last, (221, 674, 98, 48), "返回")
                and _text(d.reader, d.last, (120, 792, 236, 54), "点击任意位置退出")):
            d.tap(270, 696, 2)
            break
        d.frame(2)
    return entry


def _world(d, name, key, pin=None):
    for attempt in range(5):
        button = world_action(d.reader, d.frame(.55) if attempt else d.last, name)
        if button or board(d.last):
            break
    stock = _amount(d.reader, d.last, STOCK) if button and name in MINES else None
    if (not button or button != world_action(d.reader, d.frame(.4), name)
            or (name in MINES and (not stock or _amount(d.reader, d.last, STOCK) != stock))):
        d.report("烽火台 ·", name, "未核实目标、按钮、费用或无人采集状态")
        return None
    if name != "招抚流民":
        d.tap(*button, 3)
        if name == "讨平山贼":
            return _duel(d, key, pin)
        wait_for(d, lambda im: (locate(im, "back", (8, 750, 140, 846))
                                or queue_offer_close(d.reader, im)), attempts=5)
        if close := queue_offer_close(d.reader, d.last):
            if queue_offer_close(d.reader, d.frame(.4)) == close:
                d.report("烽火台 ·", name, "配兵前出征队列已满，无法出征，关闭扩充提示，等待下轮")
                d.tap(*close)
            else:
                d.report("烽火台 ·", name, "队列提示不稳定，未确认满队，未出征")
            return None
        wait_faction_banner(d)
        wait_for(d, lambda im: formation(d.reader, im, name, stock), attempts=5)
        button = formation(d.reader, d.last, name, stock)
        if not button or button != formation(d.reader, d.frame(.4), name, stock):
            if name in MINES:
                amount = _amount(d.reader, d.last, LOAD)
                d.report("烽火台 ·", name, f"储量 {stock}，负重 {amount or '未读清'}，"
                         "未同时核实名称、兵力、负重和出征按钮，暂不派兵")
            else:
                d.report("烽火台 ·", name, "配兵、胜算或出征消耗未核实，暂不派兵")
            return None
    d.ensure_active()
    entry = d.record(key)
    if name in MINES and pin:
        _remember_pin(d, entry, pin)
    d.report("烽火台 ·", name, "点击营救" if name == "招抚流民" else "点击出征")
    d.tap(*button, 3)
    return entry


def _return(d, read_queue):
    if reward_continue(d.last):
        finish_reward(d)
    if board(d.last):
        return None
    if back := locate(d.last, "back", (8, 750, 140, 846)):
        if locate(d.frame(.4), "back", (8, 750, 140, 846)) == back:
            d.tap(*back, 1.5)
    wait_for(d, lambda im: board(im) or entrance(im), "军情结束后未核实地图或烽火台，未重复提交")
    if board(d.last):
        return None
    count = slots(d) if read_queue else None
    enter_board(d, retry=True)
    return count


class Missions:
    def __init__(self, d, policy):
        self.policy = policy
        self.enabled = policy.beacon_missions if policy.beacon_max_assists else ()
        self.queue = slots(d) if policy.beacon_queue_precheck and self.enabled and not board(d.last) else None
        self.sent = 0
        self.uncertain = False
        self.refill_attempted = False

    def check_slot(self, d, point, name):
        """The city or an already-open board may lack an initial march count."""
        close_detail(d)
        leave_board(d)
        enter_world(d.last, d.frame, town_button, d.tap, d.stop, d.log)
        self.queue = slots(d)
        if not self.queue:
            from game_packs.sgbh.navigation.town_queue import scan_town_queues
            self.queue = scan_town_queues(d.browser, d.reader, d.frame, d.tap, d.stop, d.log)
            d.frame(.5)
        enter_board(d, retry=True)
        if not self.queue or self.queue[0] >= self.queue[1]:
            reason = "行军队列已满" if self.queue else "行军队列未读清"
            d.report("烽火台 ·", name, reason, "暂缓行军，继续检查其他军情")
            return False
        wait_for(d, lambda im: board(im) and (completed(im) or unchecked(im)), attempts=6)
        pins = [p for p in unchecked(d.last) if near(p, point, 8)]
        if len(pins) != 1 or completed(d.last):
            d.report("烽火台 ·", name, "回塔后出现绿勾或未定位唯一原标记，暂缓出征")
            return False
        d.tap(*pins[0], 1.2)
        return True

    def try_pin(self, d, point, remaining):
        go = go_button(d.last)
        if not go:
            d.report("烽火台 · 此标记暂无前往按钮，稍后复查")
            return remaining
        if not near(go, point, 32):
            d.report("烽火台 · 前往按钮与原标记位置不符，跳过", go, point)
            close_detail(d)
            return remaining
        info = detail(d.reader, d.last)
        if not info:
            from infrastructure.frame_diagnostics import failure
            failure(d.report, "烽火台", d.last, f"未识别完整军情名称和等级，跳过 {point}",
                    boxes=((94,619,255,37),))
            close_detail(d)
            return remaining
        name, level = info
        kind = "特等采集" if name in MINES else name
        key = f"烽火台军情·{name}·{level}"
        cost = COST.get(name, 0)
        camp = name == "集结营寨"
        march = name in MINES or name == "征伐流寇" or camp
        before = board_stamina(d.reader, d.last) if cost or camp else None
        budget = min(before, remaining) if before is not None and remaining is not None else before
        old = self.queue
        reason = None
        if kind not in self.enabled:
            reason = "此类军情未启用"
        elif d.has_pending(key):
            reason = "上次提交未核实，避免重复"
        elif cost and (budget is None or budget - cost < self.policy.stamina_reserve):
            reason = ("体力未读清" if budget is None else
                      f"体力不足，当前可用 {budget}，消耗 {cost} 后低于预留 {self.policy.stamina_reserve}")
        elif camp and (before is None or before != budget):
            from infrastructure.frame_diagnostics import failure
            reason = ("体力未读清" if before is None else
                      f"上次扣费尚未同步，面板体力 {before}，本轮可用 {budget}")
            failure(d.report, "烽火台", d.last, f"{name} {reason}，未前往",
                    boxes=((0,0,120,46),(94,619,255,37)))
            close_detail(d)
            return remaining
        elif march and old and old[0] >= old[1]:
            reason = f"出征队列已满（{old[0]}/{old[1]}），无法出征，等下轮复查"
        if reason:
            d.report("烽火台 ·", name, reason)
            close_detail(d)
            return remaining
        if self.policy.beacon_queue_precheck and old is None and march:
            if not self.check_slot(d, point, name):
                return remaining
            old = self.queue
            if not board(d.last) or detail(d.reader, d.last) != info:
                d.report("烽火台 ·", name, "回塔后未核实原军情名称与等级，未前往")
                if board(d.last) and go_button(d.last):
                    close_detail(d)
                return remaining
        fresh = d.frame(.4)
        check(board(fresh), "军情面板已变化，未点击前往")
        current = go_button(fresh)
        if not current or not near(current, go, 4):
            reason = "未定位原前往按钮"
        elif detail(d.reader, fresh) != info:
            reason = "军情名称或等级不匹配"
        elif (cost or camp) and board_stamina(d.reader, fresh) != before:
            reason = "体力读数不稳定"
        if reason:
            d.report("烽火台 ·", name, reason, "未点击前往")
            if current:
                close_detail(d)
            return remaining
        d.report("烽火台 ·", name, f"军情等级 {level}，从原标记前往")
        d.tap(*current, 3)
        if board(d.last):
            if go_button(d.last):
                close_detail(d)
            d.report("烽火台 ·", name, "前往失败，仍在原面板，未重复点击")
            return remaining
        if camp:
            from game_packs.sgbh.tasks.beacon.beacon_rally import dispatch, refill
            entry, cost, short = dispatch(d, key, budget, self.policy.stamina_reserve)
            if short:
                self.queue = _return(d, self.policy.beacon_queue_precheck)
                if self.refill_attempted or board_stamina(d.reader, d.last) != before:
                    d.report("集结营寨 · 仍缺体力或余额变化，暂停本次集结")
                    return remaining
                self.refill_attempted = True
                after = refill(d, self.policy.beacon_stamina_items, before)
                if not after:
                    return remaining
                if cost and after-cost < self.policy.stamina_reserve:
                    d.report("集结营寨 · 兑换后仍不足，继续其他军情")
                    return after
                # Returning from inventory may change pin locations or fill the queue.
                self.queue = None
                if self.reopen_pin(d, point, info):
                    return self.try_pin(d, point, after)
                d.report("烽火台 ·", name, "补充体力后未核实原军情，未重试")
                return after
        else:
            entry = _world(d, name, key, point)
        if entry is not None and march and (close := queue_offer_close(d.reader, d.last)):
            if queue_offer_close(d.reader, d.frame(.4)) == close:
                d.report("烽火台 ·", name, "点击出征后游戏提示队列已满，无法出征，关闭扩充提示，未购买")
                d.tap(*close, 1)
                d.db.execute("UPDATE actions SET state='rejected' WHERE rowid=?", (entry,))
                entry = None
            else:
                d.report("烽火台 ·", name, "出征后队列提示不稳定，结果待核实")
        self.queue = _return(d, self.policy.beacon_queue_precheck)
        if entry is None:
            return remaining
        self.sent += 1
        # Rescue uses the separate exploration queue. Never count it as a march.
        for attempt in range(3):
            if attempt:
                check(board(d.frame(1)), "等待军情结果时已离开烽火台")
            done = any(near(p, point, 27) for p in completed(d.last))
            debit = cost and board_stamina(d.reader, d.last) == before - cost
            moved = ((name in MINES or camp) and old and self.queue == (old[0] + 1, old[1]))
            if done or debit or moved:
                d.confirm(entry)
                d.report("烽火台 ·", name, "已完成" if done else "已核实派遣，后续复查绿勾")
                break
        else:
            if name in MINES and not self.policy.beacon_queue_precheck:
                # Gathering spends no stamina. Keep the pending key and let the
                # board visit other pins without inferring success from a timer.
                d.report("烽火台 ·", name, "采集结果待核实，跳过同名同等级军情，继续检查其他标记")
            else:
                self.uncertain = True
                d.report("烽火台 ·", name, "结果待核实，本轮仅复查奖励，不重复提交")
        return budget - cost if cost else remaining

    def reopen_pin(self, d, point, info):
        wait_for(d, lambda im: board(im) and (completed(im) or unchecked(im)), attempts=6)
        pins = [p for p in unchecked(d.last) if near(p, point, 8)]
        if len(pins) != 1 or completed(d.last):
            return False
        d.tap(*pins[0], 1.2)
        if board(d.last) and go_button(d.last):
            if detail(d.reader, d.last) == info:
                return True
            close_detail(d)
        return False
