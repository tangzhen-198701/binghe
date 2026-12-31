"""七擒孟获. Recheck an active event before one summon or march."""
import re
import time

from game_packs.sgbh.tasks.beacon.beacon import enter_board, leave_board, board_stamina, on_map
from game_packs.sgbh.tasks.beacon.beacon_rally import PAID, _point, _button, _stable, _opening, _shortage, formation, refill
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.daily.daily import find_event_card, event_missing
from infrastructure.frame_diagnostics import failure
from infrastructure.sampling import verify_once
from game_packs.sgbh.tasks.report.quest import full_queue_on_map

POLL_MARCH = "孟获轮询集结"
SUMMON, MARCH = "孟获召唤", "孟获集结"


def unique(lines, pattern):
    matches = [m.groups() for t, _, _ in lines if (m := re.fullmatch(pattern, t))]
    if len(matches) == 1:
        return matches[0]


def event(lines):
    if (not any("七擒孟获" in t for t, _, _ in lines)
            or not any("活动进行中" in t for t, _, _ in lines)
            or any(re.search(PAID+"|集结中|行军中|已发起|已结束", t) for t, _, _ in lines)):
        return
    progress = unique(lines, r"发起集结并击败孟获[:(（]?([0-7])/7[)）]?")
    if not progress:
        return
    done = int(progress[0])
    go = _point(lines, "前往擒拿", 200, 810)
    if go or done == 7:
        return done, go, None
    summon = _point(lines, "召唤孟获", 200, 810)
    cost = unique(lines, r"蛮族头冠:?(\d{1,5})/([1-9]\d{0,3})")
    if summon and cost and int(cost[0]) >= int(cost[1]):
        return done, summon, cost


def seconds(lines, label):
    v = unique(lines, label+r":?(\d{1,2}):([0-5]\d):([0-5]\d)")
    if v:
        return int(v[0])*3600 + int(v[1])*60 + int(v[2])


def target(d, im):
    lines = d.reader.labels(im)
    if (not on_map(im) or not _point(lines, "孟获", 35, 370)
            or any(re.search(PAID+"|集结中|行军中|已发起", t) for t, _, _ in lines)
            or full_queue_on_map(d.reader, im)):
        return
    power = unique(lines, r"推荐战力:?([1-9]\d{2,11})")
    coords = unique(lines, r"X:?(\d{1,4})[,，]?Y:?(\d{1,4})")
    point = _point(lines, "集结攻击", 145, 640)
    if power and coords and _button(im, point):
        return int(power[0]), coords, point


def team(d, im):
    info = formation(d.reader, im, r"目标[:：]?孟获")
    lines = d.reader.labels(im)
    power = unique([(t,x,y) for t,x,y in lines if x < 240 and y > 550],
                   r"(?:本队)?战力:?([1-9]\d{2,11})")
    travel = seconds(lines, "行军时间")
    if info and info[2] and power and travel and not any(re.search(PAID,t) for t,_,_ in lines):
        return int(power[0]), travel, info


def launch(d, done, previous=None):
    selected = _stable(d, lambda im: target(d, im))
    if not selected or (previous and selected[:2] != previous[:2]):
        d.report("孟获 · 未核实目标坐标、推荐战力或集结状态")
        return
    expiry = seconds(d.reader.labels(d.last), "消失倒计时")
    if not expiry:
        return
    deadline = time.monotonic()+expiry
    d.tap(*selected[2], 2)
    start = _stable(d, lambda im: _opening(d.reader, im, False))
    if not start:
        return
    d.tap(*start, 2)
    offer = _stable(d, lambda im: team(d, im))
    if not offer or offer[0] <= selected[0] or time.monotonic()+180+offer[1] >= deadline:
        d.report("孟获 · 未满足战力、行军时间或配兵条件，不出征")
        return
    reserve = current_rules().stamina_reserve
    if reserve:
        balance = unique(d.reader.labels(d.last), r"体力:?(\d+)/200")
        if not balance or int(balance[0])-offer[2][2] < reserve:
            return
    d.ensure_active()
    entry = d.record(MARCH, done+1)
    d.tap(237, 815, 2)
    close = _stable(d, lambda im: _shortage(d.reader, im))
    if not close:
        d.report("孟获 · 已提交，等待活动进度增加，不重复出征")
        return
    d.tap(*close, 1)
    if _stable(d, lambda im: team(d, im)) != offer:
        return
    d.db.execute("UPDATE actions SET state='rejected' WHERE rowid=?", (entry,))
    if not previous:
        return selected


def attempt(d, previous=None):
    d.menghuo_card_day = None
    if d.has_pending(POLL_MARCH):
        d.report("孟获 · 轮询集结结果待核实，不重复提交")
        return
    def card(im):
        if d.menu():
            return _point(d.reader.labels(im), "七擒孟获", 155, 680)
    point = find_event_card(d, "七擒孟获", lambda session: card(session.last))
    if not point:
        event_missing(d,"七擒孟获")
        return
    if not verify_once(d.frame, card, point, .4, previous=d.last):
        failure(d.report, "孟获", d.last, "活动入口位置变化，未点击")
        return
    d.menghuo_card_day = d.day
    d.report("孟获 · 每日必做已确认七擒孟获卡片")
    d.tap(*point, 2)
    read = lambda im: event(d.reader.labels(im))
    state = _stable(d, read)
    if not state:
        d.report("孟获 · 未核实活动状态、进度或入口")
        return
    done, point, cost = state
    pending = d.db.execute("SELECT rowid,qty FROM actions WHERE day=? AND kind=? AND state='pending'",
                           (d.day, MARCH)).fetchall()
    for entry, expected in pending:
        if done < expected:
            d.report("孟获 · 上次集结尚未确认，不再召唤或出征")
            return
        d.confirm(entry)
    if done >= 7 or not _button(d.last, point):
        return
    if cost:
        if previous or d.has_pending(SUMMON):
            return
        d.ensure_active()
        entry = d.record(SUMMON)
        d.tap(*point, 2)
        after = _stable(d, read)
        if not after or after[0] != done or after[2] or not _button(d.last, after[1]):
            d.report("孟获 · 召唤待确认，不再用头冠")
            return
        d.confirm(entry)
        point = after[1]
    d.tap(*point, 3)
    if d.has_pending(SUMMON) and _stable(d, lambda im: target(d, im)):
        d.db.execute("UPDATE actions SET state='confirmed' WHERE day=? AND kind=? AND state='pending'",
                     (d.day, SUMMON))
    return launch(d, done, previous)


def run_event(d):
    from game_packs.sgbh.navigation.return_path import restore_known
    from game_packs.sgbh.execution.errors import check
    def restore():
        if not d.menu():
            check(restore_known(d.reader, d.frame, d.tap, d.stop, d.log),
                  "孟获 · 未确认返回地图")
            d.frame()
    retry = attempt(d)
    restore()
    limit = min(3, current_rules().beacon_stamina_items)
    if retry and limit and on_map(d.last):
        enter_board(d, retry=True)
        before = board_stamina(d.reader, d.last)
        after = refill(d, limit, before) if before is not None else None
        leave_board(d)
        if after:
            attempt(d, retry)
            restore()
