"""Daily 群雄讨董. Reserve each attempt while earlier armies are still marching."""
import re

from game_packs.sgbh.tasks.beacon.beacon import locate, wait_for
from game_packs.sgbh.execution.errors import check
from game_packs.sgbh.tasks.daily.daily import find_event_card, event_missing
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.vision.map_controls import daily_point
from game_packs.sgbh.tasks.report.quest import full_queue_on_map, queue_offer_close


def _counter(d, box, label):
    readings = []
    for scale in (4, 3, 5):
        raw = d.reader.read(d.last, box, scale)
        match = re.fullmatch(label + r"[:：]?([0-5])/5", raw)
        if match:
            readings.append(int(match[1]))
    if len(readings) >= 2 and len(set(readings)) == 1:
        return readings[0]


def _title(im):
    return locate(im, "dong_title", (0, 148, 205, 730))


def _visible_title(d):
    point = _title(d.last)
    if point and 173 <= point[1] <= 677:
        return point
    # Other event artwork can change the banner behind the same lettering.
    for text, x, y in d.reader.labels(d.last):
        if text in ("群雄讨董", "群雄讨董卓") and 65 <= x <= 142 and 173 <= y <= 677:
            return x, y


def _card(d):
    point = find_event_card(d, "群雄讨董", _visible_title)
    if not point:
        event_missing(d,"群雄讨董")
        return
    x, y = point
    box = (9, y+13, 162, 43)
    pattern = r"(?:讨伐董?卓|群雄讨董卓?)进度"
    done = _counter(d, box, pattern)
    if done is None:
        box = (max(0, x-90), y+10, 187, 48)
        done = _counter(d, box, pattern)
    d.frame(.35)
    fresh = _visible_title(d) if d.menu() else None
    if fresh and (abs(fresh[0]-x) > 3 or abs(fresh[1]-y) > 3):
        # A returning menu may still be sliding. Read two complete samples
        # at the new position without tapping or replaying the search.
        x,y = fresh
        box = (9,y+13,162,43)
        done = _counter(d,box,pattern)
        d.frame(.45)
        fresh = _visible_title(d) if d.menu() else None
    if (done is not None and fresh and abs(fresh[0]-x) <= 3 and abs(fresh[1]-y) <= 3
            and _counter(d, box, pattern) == done):
        d.report(f"群雄讨董 · 已核实菜单进度 {done}/5")
        return (x, y+40), done
    failure(d.report,"群雄讨董",d.last,"活动卡片位置或进度未核实",boxes=[box])


def _event(im):
    return locate(im, "dong_event", (95, 95, 374, 210))


def _go(im):
    return _event(im) and locate(im, "dong_go", (155, 643, 319, 746))


def _attack(im):
    point = locate(im, "dong_attack", (135, 235, 345, 650))
    if point:
        x, y = point
        if locate(im, "dong_target", (x-80, y-235, x+5, y-168)):
            return point


def _remaining(d, point):
    x, y = point
    box = (x-87, y-50, 173, 27)
    left = _counter(d, box, "剩余讨伐次数")
    d.frame(.4)
    if left is not None and _attack(d.last) == point and _counter(d, box, "剩余讨伐次数") == left:
        return left


def _formation(d):
    im = d.last
    read = d.reader.read
    if (not d.hit(33, 180, 806, 118, 34, 21)
            or read(im, (162, 75, 151, 40), 4) != "目标:董卓"
            or read(im, (180, 806, 118, 34), 4) != "出征"
            or not re.fullmatch(r"[.·]?\d{2}:[0-5]\d:[0-5]\d", read(im, (181, 778, 120, 30), 4))):
        return
    troops = re.fullmatch(r"军队容量[:·]?([1-9]\d*)/([1-9]\d*)", read(im, (5, 708, 240, 37), 4))
    if troops and int(troops[1]) <= int(troops[2]):
        return troops.groups()


def record_close(reader, im):
    """A result can arrive minutes after leaving the event, over another task."""
    cross = locate(im,"allytask_cross",(411,244,467,306),.76)
    if not cross or reader.read(im,(145,251,180,45),3) not in ("新纪录","新记录"):
        return
    body = reader.read(im,(32,451,416,55),3)
    if (re.search(r"对董卓大军造成了[0-9]+的伤害",body) and "刷新了今天的伤害记录" in body
            and reader.read(im,(151,512,174,58),3) == "确定"):
        return cross


def _damage_record(d):
    im = d.last
    if not locate(im, "allytask_cross", (411, 244, 467, 306), .76):
        return False
    read = d.reader.read
    return (read(im, (145, 251, 180, 45), 3) in ("历史新纪录", "历史新记录")
            and "对董卓造成" in read(im, (15, 470, 449, 52), 3)
            and read(im, (160, 525, 159, 54), 3) == "确定")


def _record_button(d):
    return record_close(d.reader,d.last) or ((238,552) if _damage_record(d) else None)


def _dismiss_record(d, point):
    d.frame(.3)
    if _record_button(d) == point:
        d.report("群雄讨董 · 关闭董卓伤害新纪录")
        d.tap(*point)


def _leave(d):
    """The world map remains visible under the target card."""
    for _ in range(4):
        d.frame(.4)
        if d.menu():
            return
        if point := _record_button(d):
            _dismiss_record(d,point)
        elif close := queue_offer_close(d.reader, d.last):
            d.tap(*close)
        elif _event(d.last) and (back := locate(d.last, "dong_back", (0, 730, 85, 839))):
            d.tap(*back)
        elif d.hit(33, 30, 789, 68, 36, 23) and d.reader.read(d.last, (162, 75, 151, 40), 4) == "目标:董卓":
            d.tap(64, 805)
        elif d.home():
            if not _attack(d.last):
                return
            # Tapping the daily icon can either dismiss the card or open the menu.
            if point := daily_point(d.last):
                d.tap(*point)
    check(d.menu() or (d.home() and not _attack(d.last)), "群雄讨董 · 未确认返回地图")


def _reconcile(d, left):
    # before_count is the logical slot (5..1), even when the UI lags.
    updated = d.db.execute("UPDATE dong_marches SET confirmed=1 "
                           "WHERE day=? AND before_count>? AND confirmed=0", (d.day, left))
    if updated.rowcount:
        d.report(f"群雄讨董 · 核实扣次 {updated.rowcount} 次，剩余 {left}/5")
    if not left:
        d.report("群雄讨董 · 今日次数已用完")
        return 0
    before, unknown = d.db.execute(
        "SELECT MIN(before_count), MAX(confirmed=0 AND departed=0) FROM dong_marches WHERE day=?",
        (d.day,)).fetchone()
    if unknown:
        d.report("群雄讨董 · 上次出征结果不明，保留记录，暂不重复提交")
        return 0
    available = min(left, before - 1) if before else left
    if not available:
        d.report("群雄讨董 · 剩余次数已全部安排出征，下轮核对进度")
    return available


def run_dongzhuo(d):
    d.db.execute("CREATE TABLE IF NOT EXISTS dong_marches(day TEXT, before_count INTEGER, "
                 "confirmed INTEGER DEFAULT 0, PRIMARY KEY(day, before_count))")
    # Old unconfirmed records have no evidence that the formation closed.
    if not any(row[1] == "departed" for row in d.db.execute("PRAGMA table_info(dong_marches)")):
        d.db.execute("ALTER TABLE dong_marches ADD COLUMN departed INTEGER DEFAULT 0")
    limit = current_rules().dongzhuo_queue_retries
    retries = 0
    for _ in range(6 + limit):
        card = _card(d)
        if not card:
            return
        point, done = card
        if done == 5:
            _reconcile(d, 0)
            return
        d.tap(*point)
        wait_for(d, _go)
        go = _go(d.last)
        if not go or go != _go(d.frame(.35)):
            d.report("群雄讨董 · 未确认活动前往按钮")
            break
        d.tap(*go, 2)
        if wait_for(d, _attack) is None:
            d.report("群雄讨董 · 未找到董卓攻击卡")
            break
        attack = _attack(d.last)
        left = _remaining(d, attack)
        if left is None:
            d.report("群雄讨董 · 剩余次数读数不一致")
            break
        slot = _reconcile(d, min(left, 5 - done))
        if not slot:
            break
        full = full_queue_on_map(d.reader, d.last)
        if not full:
            d.report(f"群雄讨董 · 显示剩余 {left}/5，还可派 {slot} 队，进入配兵")
            d.tap(*attack)
            wait_for(d, lambda im: d.hit(33, 180, 806, 118, 34, 21) or queue_offer_close(d.reader, im))
            full = bool(queue_offer_close(d.reader, d.last))
        if full:
            if retries >= limit:
                d.report("群雄讨董 · 行军队列已满，下一轮复查")
                break
            retries += 1
            d.report(f"群雄讨董 · 队列已满，10 秒后复查（{retries}/{limit}）")
            _leave(d)
            d.frame(10)
            continue
        troops = _formation(d)
        d.frame(.4)
        if not troops or _formation(d) != troops:
            d.report("群雄讨董 · 未核实董卓、当前兵力或无额外费用的出征按钮，暂缓")
            break
        d.ensure_active()
        # Persist before sending. A timeout or restart must not replay this count.
        inserted = d.db.execute("INSERT OR IGNORE INTO dong_marches(day,before_count) VALUES(?,?)",
                                (d.day, slot))
        if not inserted.rowcount:
            d.report("群雄讨董 · 此次出征已有记录，避免重复提交，等待复查")
            break
        d.report(f"群雄讨董 · 沿用当前 {troops[0]} 名士兵出征")
        d.tap(237, 814, 3)
        def destination(im):
            return d.menu() or d.home() or queue_offer_close(d.reader, im)
        returned = wait_for(d, lambda im: destination(im) or _record_button(d))
        # The record may belong to a previous army. It is never proof of departure.
        if notice := _record_button(d):
            _dismiss_record(d,notice)
            returned = wait_for(d,destination)
        if queue_offer_close(d.reader, d.last):
            d.report("群雄讨董 · 点击出征后提示队列已满，保留记录，等待复查")
            break
        if returned is None:
            d.report("群雄讨董 · 未确认出征后返回地图或菜单，保留记录")
            break
        d.frame(.4)
        if queue_offer_close(d.reader, d.last):
            d.report("群雄讨董 · 复查出征结果时提示队列已满，保留记录，等待复查")
            break
        if not (d.menu() or d.home()):
            d.report("群雄讨董 · 出征后页面不稳定，保留记录")
            break
        d.db.execute("UPDATE dong_marches SET departed=1 WHERE day=? AND before_count=?",
                     (d.day, slot))
        _leave(d)
    else:
        return
    _leave(d)
