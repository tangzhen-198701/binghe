"""Start an idle academy queue, with no fast completion or store actions."""
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass

from game_packs.sgbh.policies.gameplay import current_rules
from infrastructure.frame_diagnostics import failure

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.city.construction import refill_button, _close_sheet, _blue, _drawer_top, _find, _stable
from game_packs.sgbh.tasks.report.quest import ReportRetry
from game_packs.sgbh.navigation.town_queue import _collapse, queue_map


def icon(im, name, box):
    return locate(im, "poll_" + name, box, .78)


def research_row(reader, im):
    from game_packs.sgbh.tasks.city.troop_training import _status_matches, _training_timer
    arrow = _collapse(im)
    if not arrow or queue_map(im) != "城内":
        return
    top = arrow[1]-200
    book = icon(im, "book", (4, top, 57, top+404))
    if not book or not top+23 <= book[1] <= top+382:
        return
    y = book[1]
    if not any("研究队列" in reader.read(im, box, scale)
               for box in ((56, y-24, 118, 26), (82, y-19, 72, 21))
               for scale in (3, 4, 5)):
        return
    # Long-running research adds a day prefix over the green progress bar.
    if _training_timer(reader, im, y) or re.fullmatch(
            r"[1-9]\d?天(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d",
            reader.read(im, (62,y-3,106,25),4,210)):
        return "研究中", None
    point = _find(im, "shortcut", (173, y-23, 229, y+22), .73)
    if point and abs(point[1]-y) <= 5 and (
            _find(im, "idle", (60, y-5, 176, y+25)) or _status_matches(reader, im, y, "空闲中")):
        return "空闲中", point


def find_research_row(task, phone, page):
    for attempt in range(4):
        if not _collapse(page) or queue_map(page) != "城内":
            return
        # A visible section title does not prove the row underneath is visible.
        row = _stable(task, lambda im: research_row(task.reader, im), 3)
        if row:
            return row
        if attempt == 3 or not _collapse(task.last_image) or queue_map(task.last_image) != "城内":
            return
        if task.stop.is_set():
            raise InterruptedError
        # The march rows are below research. A long swipe can jump past
        # the complete research row, so do not keep swiping toward the end.
        # Strip GameFrame's native full-screen reference so OCR sees only the drawer.
        image = task.last_image
        if isinstance(image,np.ndarray):
            image = np.asarray(image)[:580,:230]
        labels = task.reader.labels(image)
        past = any(x < 170 and 175 <= y <= 425 and t in ("同盟捐助","出征队列","出征队列1")
                   for t,x,y in labels)
        phone.request("scrollTown", direction="up" if past else "down")
        if task.stop.wait(.85):
            raise InterruptedError
        page = task.frame()


def academy_menu(reader, im):
    book = icon(im, "menu", (130, 158, 457, 722))
    if not book:
        return
    x, y = book
    if x < 205 or y < 167:
        return
    if ((icon(im, "research", (x-25, y+14, x+40, y+51))
         or reader.read(im, (x-205, y-4, 98, 65), 3) == "详情")
            and any("太学院" in reader.read(im, (x-112, y-167, 97, 39), s) for s in (3, 4))):
        return x+6, y+4


def tree(im):
    return (icon(im, "title", (159, 0, 316, 55))
            and locate(im, "back", (0, 778, 136, 845))
            and icon(im, "race", (168, 705, 311, 776))
            and icon(im, "army", (329, 705, 463, 776)))


def tab(im):
    if tree(im):
        brightness = [im[717:745, x:x+16].mean() for x in (26, 179, 337)]
        high, second, _ = sorted(brightness, reverse=True)
        if high-second > 10:
            return brightness.index(high)


def progress(reader, im, x, y):
    # A gray locked node can also show 0/N. Check the inner disk first.
    sat = cv2.cvtColor(im[y-29:y+28, x-29:x+29], cv2.COLOR_BGR2HSV)[:, :, 1]
    if (sat > 75).mean() < .36:
        return
    for w, scale in ((62, 2), (56, 4), (60, 3), (64, 5)):
        text = reader.read(im, (x-w//2, y+29, w, 28), scale)
        if "满级" in text:
            return
        if m := re.fullmatch(r"(\d{1,2})/([1-9]\d?)", text):
            level, maximum = map(int, m.groups())
            if level < maximum:
                return level, maximum
            return


def candidate(reader, im, index, excluded=()):
    if tab(im) != index:
        return
    gray = cv2.cvtColor(im[53:704], cv2.COLOR_BGR2GRAY)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, 75, param1=66, param2=30,
                               minRadius=40, maxRadius=52)
    if circles is None:
        return
    nodes = []
    for u, v, _ in circles[0]:
        x, y = int(u+.5), int(v+.5)+53
        if not (52 <= x <= 424 and 96 <= y <= 648):
            continue
        level = progress(reader, im, x, y)
        if level:
            if not any(abs(x-a) < 25 and abs(y-b) < 25 for a,b in excluded):
                nodes.append((x, y, level))
    if nodes:
        top = min(n[1] for n in nodes)
        x, y, level = min(n for n in nodes if n[1] <= top+14)
        return (x, y), level


def dialog(im):
    cross = locate(im, "allytask_cross", (415, 8, 468, 361), .76)
    if not cross:
        return
    y = cross[1]
    if icon(im, "more", (163, max(0,y-22), 322, y+23)):
        return "缺资源", cross, None
    if icon(im, "running", (49, y+125, 235, 719)):
        help_button = icon(im, "help", (240, y+195, 464, 805))
        if help_button and not _blue(im[help_button[1]-11:help_button[1]+12, 263:291]):
            help_button = None
        return "研究中", cross, help_button
    if not icon(im, "cost", (156, y+115, 321, 678)):
        return
    point = icon(im, "start", (286, y+232, 417, 802))
    if point:
        x, v = point
        if (_blue(im[v-6:v+23, 253:300]) and _blue(im[v-6:v+23, 400:441])
                and _find(im, "clock", (262, v+1, 369, v+40), .74)):
            return "研究", cross, (x, v+10)
    return "无法研究", cross, None


def close_dialog(task, kind):
    panel = _stable(task, dialog, 4)
    if not panel or panel[0] != kind:
        raise ReportRetry("太学院 · 弹窗已变化，未点击关闭")
    task.click(panel[1], .85)


def run_research(task, phone, db):
    page = _drawer_top(task, phone)
    if page is None:
        current = task.frame()
        if _collapse(current) and queue_map(current) == "城内":
            page = current
    if page is None:
        failure(task.log, "研究", current, "未确认队列栏")
        return
    row = find_research_row(task, phone, page)
    if not row:
        failure(task.log, "研究", task.last_image, "未读清研究队列完整状态和同行箭头，暂缓")
        return
    status, point = row
    db.execute("CREATE TABLE IF NOT EXISTS research_pending(id INTEGER PRIMARY KEY, node TEXT)")
    if status == "研究中":
        with db:
            db.execute("DELETE FROM research_pending")
        task.log("研究 · 已核实研究倒计时，暂无空闲队列")
        return
    if db.execute("SELECT node FROM research_pending").fetchone():
        task.log("研究 · 上次提交尚未核实，不重复提交")
        return
    task.log("研究 · 已核实空闲中，点击同行箭头定位太学院")
    task.click(point, 2)
    # The animated hand partially covers the book. Verify the same menu twice
    # even when the icon shifts by one pixel between frames.
    entry = None
    for _ in range(7):
        if task.stop.wait(.35):
            raise InterruptedError
        point = academy_menu(task.reader, task.frame())
        if point and entry and max(abs(x-y) for x,y in zip(entry, point)) <= 3:
            entry = point
            break
        entry = point
    else:
        entry = None
    if not entry:
        failure(task.log, "研究", task.last_image, "点击队列箭头后未确认太学院研究入口")
        return
    task.click(entry, 1.5)
    explore(task, phone, db, refill=False)


def start_daily(task, daily):
    """Only the three-button building menu starts a research. Busy queues keep their own path."""
    from game_packs.sgbh.tasks.city.research import idle_academy, academy_menu_close

    def menu(im):
        if idle_academy(task.reader, im):
            # The guiding hand may hide the right half of the book.
            return academy_menu(task.reader, im) or (319, 480)

    point = _stable(task, menu, 4, same=lambda a,b: max(abs(x-y) for x,y in zip(a,b)) <= 3)
    if not point:
        return False
    with closing(sqlite3.connect(daily.queue_database)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS research_pending(id INTEGER PRIMARY KEY, node TEXT)")
        if db.execute("SELECT node FROM research_pending").fetchone():
            task.log("科研 · 上次研究待核实，不重复提交")
            close = _stable(task,lambda im: academy_menu_close(task.reader,im),4)
            if not close:
                raise ReportRetry("科研 · 上次研究待核实，未确认太学院空白退出位置")
            task.click(close,1)
            if not _stable(task,queue_map,4):
                raise ReportRetry("科研 · 上次研究待核实，未确认返回地图")
            return True
        task.log("科研 · 太学院空闲，进入研究")
        task.click(point, 1.5)
        explore(task, daily.browser, db, refill=True)
    if not _stable(task, queue_map, 4):
        raise ReportRetry("科研 · 未确认返回地图")
    return True


@dataclass(frozen=True)
class Offer:
    title: str
    costs: tuple
    missing: tuple
    point: tuple


MATERIALS = ("食物", "木材", "煤", "铁", "铜钱", "六韬图")


def cost_pair(text):
    # WinRT may read the decimal in a 万 amount as a middle dot or comma.
    # Never infer missing digits or reinterpret thousands separators.
    normalized = re.sub(r"(?<=\d)[·,](?=\d{1,2}万)", ".", text)
    return re.fullmatch(r"(\d+(?:\.\d+)?万?)/(\d+(?:\.\d+)?万?)", normalized)


def read_offer(reader, im):
    panel = dialog(im)
    if not panel or panel[0] != "研究":
        return
    y = panel[1][1]
    if y < 17:
        return
    title = reader.read(im, (96, y-17, 285, 35), 4)
    if not re.search("[一-龥]{2}", title):
        return
    header = icon(im, "cost", (156, y+115, 321, 678))
    if not header:
        return
    if header[1] + 112 >= panel[2][1]:
        return
    costs, missing = [], []
    for i, material in enumerate(MATERIALS):
        cy = header[1]+32+33*(i//2)
        x = 59 if i%2 == 0 else 281
        crop = im[cy-13:cy+14, x:x+167]
        if i == 5 and crop.std(axis=(0,1)).max() < 8:
            break
        for scale in (4, 3, 5, 2, 6):
            text = reader.read(im, (x, cy-14, 167, 28), scale)
            m = cost_pair(text)
            if m:
                break
        if not m:
            return
        def amount(value):
            return float(value.rstrip("万")) * (10000 if value.endswith("万") else 1)
        if amount(m[2]) <= 0:
            return
        costs.append((material, m[1], m[2]))
        if amount(m[1]) < amount(m[2]) or cv2.countNonZero(cv2.inRange(crop,(0,0,190),(152,146,255))) >= 6:
            missing.append(material)
    return Offer(title, tuple(costs), tuple(missing), panel[2])


def sheet(reader, im, count):
    if not 1 <= count <= 4:
        return
    button = refill_button(im, count)
    if button and not any(re.search("购买|支付|元宝|六韬图|铜钱|充值", t) for t,_,_ in reader.labels(im)):
        return button


def replenish(task, offer):
    from game_packs.sgbh.tasks.report.report_build import confirmation
    if not offer.missing or any(m not in MATERIALS[:4] for m in offer.missing):
        return
    read = lambda im: sheet(task.reader, im, len(offer.missing))
    if not (point := _stable(task, read, 3)):
        return
    task.log("科研 · 使用背包道具一键补齐" + "、".join(offer.missing))
    task.click(point, 1)
    def after(im):
        return read_offer(task.reader, im) or confirmation(task.reader, im) or (
            "关闭" if _close_sheet(im) and _find(im,"refill_title",(160,42,318,335),.8) else None)
    updated = _stable(task, after)
    if isinstance(updated, tuple):
        task.click(updated, 1)
        updated = _stable(task, after)
    if updated == "关闭":
        task.click(_close_sheet(task.last_image), 1)
        updated = _stable(task, after)
    if (isinstance(updated, Offer) and not updated.missing and offer.title == updated.title
            and [(k,v) for k,_,v in offer.costs] == [(k,v) for k,_,v in updated.costs]):
        return updated


def outcome(im):
    if _find(im, "refill_title", (160,42,318,335), .8):
        return "补齐", _close_sheet(im), None
    state = dialog(im)
    if state and state[0] in ("缺资源", "研究中"):
        return state
    if tree(im):
        return "科技树", None, None
    if queue_map(im):
        return "地图", None, None


def request_help(task, state):
    from game_packs.sgbh.navigation.home_actions import claim_research_help
    if state[2] and claim_research_help(state[2]):
        task.click(state[2], 1)
    def sent(im):
        if tree(im):
            return "科技树"
        panel = dialog(im)
        if panel and panel[0] == "研究中" and not panel[2]:
            if any("加速" == t and x > 245 or "发送了帮助请求" in t for t,x,_ in task.reader.labels(im)):
                return "加速"
    result = _stable(task, sent, 5)
    if result == "加速":
        task.log("研究 · 已开工，已核实同盟帮助后显示加速")
    else:
        task.log("研究 · 已开工，同盟帮助结果待核实，不点加速")
    if result != "科技树":
        close_dialog(task, "研究中")


def try_node(task, db, label, refill):
    panel = _stable(task, dialog)
    if not panel:
        raise ReportRetry("研究 · 未确认节点详情")
    if panel[0] == "无法研究":
        close_dialog(task, panel[0])
        return "next"
    if panel[0] == "研究中":
        request_help(task, panel)
        return "stop"
    if panel[0] != "研究":
        raise ReportRetry("研究 · 未确认普通研究按钮")
    offer = _stable(task, lambda im: read_offer(task.reader, im), 4)
    if not offer:
        failure(task.log, "研究", task.last_image, f"{label}未读清研究消耗，跳过节点")
        close_dialog(task, "研究")
        return "next"
    task.log(f"研究 · {label} {offer.title} 库存/消耗 " + "，".join(
        f"{name} {have}/{need}" for name,have,need in offer.costs))
    if offer.missing and (not refill or any(k not in MATERIALS[:4] for k in offer.missing)):
        task.log("研究 · 资源不足 " + "、".join(offer.missing) + "，不补齐")
        close_dialog(task, "研究")
        return "tab" if label == "角逐" and "六韬图" in offer.missing else "next"
    with db:
        db.execute("INSERT INTO research_pending VALUES(1,?)", (label+offer.title,))
    task.click(offer.point, 1.25)
    state = _stable(task, outcome)
    if state and state[0] == "补齐" and refill:
        updated = replenish(task, offer)
        if not updated:
            task.log("研究 · 补齐结果待核实，不重复提交")
            return "stop"
        task.click(updated.point, 1.25)
        state = _stable(task, outcome)
    if not state or state[0] not in ("缺资源", "研究中"):
        task.log("研究 · 提交结果不明，保留记录，不重复提交")
        return "stop"
    with db:
        db.execute("DELETE FROM research_pending")
    if state[0] == "缺资源":
        y = state[1][1]
        name = task.reader.read(task.last_image, (103, y+26, 269, 40), 4)
        task.log(f"研究 · {label}资源不足 {name or '未知材料'}，关闭获取更多")
        close_dialog(task, "缺资源")
        if not tree(task.frame()):
            close_dialog(task, "研究")
        return "tab" if label == "角逐" and "六韬图" in name else "next"
    request_help(task, state)
    return "stop"

def scroll_tree(task, phone, index, direction):
    if not _stable(task, lambda im: tab(im) == index or None, 3):
        raise ReportRetry("研究 · 翻页前未确认科技分类")
    before = task.last_image[65:685, 45:430].copy()
    phone.request("scrollDaily", direction=direction)
    if task.stop.wait(.9):
        raise InterruptedError
    if not _stable(task, lambda im: tab(im) == index or None, 3):
        raise ReportRetry("研究 · 翻页后未确认科技分类")
    return cv2.absdiff(before, task.last_image[65:685, 45:430]).mean() > 2


def examine_tab(task, phone, db, label, refill):
    index = ("内政", "角逐", "军事").index(label)
    if not _stable(task, tree):
        raise ReportRetry("研究 · 未确认太学院科技树")
    if tab(task.last_image) != index:
        task.click(((82, 237, 392)[index], 736), 1.5)
    if not _stable(task, lambda im: tab(im) == index or None, 4):
        task.log(f"研究 · 未确认{label}分类，跳过")
        return
    for _ in range(10):
        if not scroll_tree(task, phone, index, "down"):
            break
    else:
        task.log(f"研究 · 未确认{label}顶部，跳过")
        return
    for page in range(12):
        excluded = []
        for _ in range(12):
            choice = _stable(task, lambda im: candidate(task.reader, im, index, excluded), 3)
            if not choice:
                break
            pos, (done, total) = choice
            excluded.append(pos)
            task.log(f"研究 · {label}第{page+1}屏 {done}/{total}，查看研究详情")
            task.click(pos, 1)
            action = try_node(task, db, label, refill)
            if action != "next":
                return action
        if not scroll_tree(task, phone, index, "up"):
            break
    task.log(f"研究 · {label}暂无可研究节点")


def explore(task, phone, db, *, refill):
    for label in current_rules().research_order:
        if examine_tab(task, phone, db, label, refill) == "stop":
            break
    if _stable(task, tree, 3):
        task.click(locate(task.last_image, "back", (0,778,136,845)), 1)

