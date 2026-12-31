"""Daily alliance tasks on the normalized 476 x 846 web canvas."""
from functools import cached_property
import re
import time

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate, reward_continue, sample, wait_for
from game_packs.sgbh.execution.errors import check
from infrastructure.sampling import observe, submit_once, fresh_after, verify_once
from game_packs.sgbh.vision.visual_controls import match, counter, consensus
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import ALLIANCE_OPTIONS, current_rules
from game_packs.sgbh.navigation.home_actions import _find, _numbered_badge, daily_entry, gift_result
from game_packs.sgbh.tasks.report.quest import control, game_sample, match_icon, reference, welcome
from game_packs.sgbh.navigation.town_queue import _collapse, is_drawer_open, queue_map


def icon(im, name, box, minimum=.81):
    return locate(im, "allytask_" + name, box, minimum)


def back(im):
    return locate(im, "back", (0, 755, 144, 845))


def menu_button(im, name):
    box = (10, 175, 233, 774) if name in ("war", "gift") else (233, 175, 466, 774)
    point = icon(im, name, box)
    if point or name != "tech":
        return point
    # A tutorial hand covers the right side of the title. Match the globe
    # and first character in the same column. The caller also checks the menu.
    tile = sample("allytask_tech")
    start = match(im, tile[:, :68], box, .89)
    if start:
        return start.center[0] + tile.shape[1]//2 - 34, start.center[1]
    # The animated guide ring can obscure the gap between globe and text.
    globe = match(im, tile[:, :32], box, .92)
    if globe:
        x, y = globe.center
        title = match(im, tile[:, 54:89], (x+36,y-22,x+76,y+23), .92)
        if title:
            return title.center[0] + tile.shape[1]//2 - 71, title.center[1]
        # The moving halo can wash out both the title and the intervening gap.
        # Require a sharp globe, a partial caption and a single nearby guide.
        from game_packs.sgbh.vision.task_guides import near_target
        if (globe.score >= .96 and near_target(im,(x+91,y),26)
                and match(im,tile[:,54:89],(x+36,y-22,x+76,y+23),.82)):
            return x + tile.shape[1]//2 - 16, y


def menu(im):
    return (icon(im, "home", (200, 0, 275, 49)) and back(im)
            and menu_button(im, "war") and menu_button(im, "tech"))


def page(im, name):
    if not icon(im, name + "_page", (135, 0, 343, 50)) or not back(im):
        return False
    if name == "gift":
        return bool(icon(im, "key", (78, 65, 188, 149))
                    or icon(im, "gift_tab", (19, 185, 213, 242), .88))
    if name == "tech":
        return bool(icon(im, "book", (3, 48, 139, 135)))
    return True


def popup(im, name):
    cross = icon(im, "cross", (396, 0, 468, 330))
    if not cross:
        return
    y = cross[1]
    if name == "war":
        if icon(im, "auto_title", (140, y-22, 325, y+24)):
            return cross
    elif name == "tech" and y <= 215:
        if icon(im, "bonus", (151, y+351, 330, y+404)) or donation_offset(im, y) is not None:
            return cross


def leave_alliance(d):
    """Unwind known screens only, including an interrupted run."""
    for name in ("war", "tech", "gift", "help"):
        if (name in ("war", "tech") and popup(d.last, name)) or page(d.last, name):
            return_to_menu(d, name)
            break
    if menu(d.last) and menu(d.frame(.2)):
        d.tap(*back(d.last), .9)
        wait_for(d, queue_map, "同盟 · 返回后等待地图")
        return True
    return bool(queue_map(d.last))


def return_to_menu(d, name):
    if name in ("war", "tech") and (cross := popup(d.last, name)):
        check(popup(d.frame(.2), name) == cross, "同盟弹窗变化，未点击关闭")
        d.tap(*cross, .7)
    # The gift list may change before the reward animation appears.
    wait_for(d, lambda im: page(im, name) or menu(im) or (name == "gift" and reward_continue(im)),
             "同盟 · 未确认返回入口")
    if name == "gift" and (button := reward_continue(d.last)):
        if reward_continue(d.frame(.25)) == button:
            d.tap(*button, .9)
        wait_for(d, lambda im: page(im, name) or menu(im), "同盟 · 领奖后未确认返回入口")
    if not menu(d.last):
        check(page(d.frame(.2), name), "同盟 · 返回前页面变化")
        d.tap(*back(d.last), .8)
        wait_for(d, lambda im: menu(im) or queue_map(im), "同盟 · 等待返回同盟首页")


def color(im, x, y, w, h, kind):
    region = cv2.cvtColor(im[y:y+h, x:x+w], cv2.COLOR_BGR2HSV)
    if kind == "red":
        mask = cv2.inRange(region, (0, 110, 118), (12, 255, 255)) | cv2.inRange(
            region, (168, 110, 118), (179, 255, 255))
    else:
        bounds = {"gray": ((0, 0, 50), (179, 43, 185)),
                  "blue": ((90, 95, 130), (115, 255, 255)),
                  "green": ((30, 94, 105), (85, 255, 255))}
        mask = cv2.inRange(region, *bounds[kind])
    return cv2.countNonZero(mask) > w*h*.55


def rally_state(reader, im):
    cross = popup(im, "war")
    if not cross or not 85 <= cross[1] <= 155:
        return
    y = cross[1] + 580
    if not (icon(im, "start", (243, y-28, 426, y+28))
            and color(im, 226, y-17, 48, 34, "blue")):
        return
    if (color(im, 74, y-15, 27, 30, "red") and
            re.fullmatch(r"持续时间[:：]0?\d:[0-5]\d:[0-5]\d",
                         reader.read(im, (18, y-534, 210, 37), 3))):
        return True
    if not (icon(im, "stop", (67, y-26, 195, y+26), .74)
            or reader.read(im, (76, y-23, 106, 46), 3) == "停止"):
        return
    # 开启 stays blue in both states. Only the left button changes.
    if color(im, 74, y-15, 27, 30, "red"):
        return True
    if color(im, 74, y-15, 27, 30, "gray") and "未开启" in reader.read(im, (18, y-534, 210, 34), 3):
        return False


def rally(d, enable):
    def entry(im):
        return page(im, "war") and icon(im, "auto", (300, 600, 472, 754))

    point = entry(d.last)
    if not point or entry(d.frame(.2)) != point:
        d.report("同盟战争 · 没有确认自动加集结入口")
        return
    d.tap(*point, .7)
    if wait_for(d, lambda im: popup(im, "war"), attempts=4) is None:
        d.report("同盟战争 · 未确认设置弹窗")
        return
    state = rally_state(d.reader, d.last)
    action = "开启" if enable else "停止"
    if state is None or rally_state(d.reader, d.frame(.25)) != state:
        failure(d.report, "自动加集结", d.last, "停止按钮状态不明，未修改")
    elif state == enable:
        d.report("自动加集结 · 已" + action + "，无需修改")
        return True
    else:
        y = popup(d.last, "war")[1] + 580
        d.tap(320 if enable else 130, y, .35)
        toast = d.reader.read(d.last, (30, 275, 416, 245), 2)
        changed = wait_for(d, lambda im: rally_state(d.reader, im) is enable, attempts=4)
        success = changed is not None or (action in toast and "成功" in toast and "失败" not in toast)
        d.report("自动加集结 ·", action + ("成功" if success else "结果未确认，本轮不重复点击"))
        return success


def rally_due(d, enable):
    d.db.execute("CREATE TABLE IF NOT EXISTS rally_check(id INTEGER PRIMARY KEY, enabled_at REAL)")
    if not enable:
        # An explicit stop always takes precedence over a previous activation.
        d.db.execute("DELETE FROM rally_check WHERE id=1")
        return True
    row = d.db.execute("SELECT enabled_at FROM rally_check WHERE id=1").fetchone()
    return not row or not 0 <= time.time()-row[0] < current_rules().rally_recheck_hours*3600


def sync_rally(d, enable):
    if rally(d, enable) and enable:
        d.db.execute("INSERT OR REPLACE INTO rally_check VALUES(1,?)", (time.time(),))


def badge(im, x, y):
    return _numbered_badge(im[y-13:y+13, x-15:x+15])


def tab_badge(im, index):
    return badge(im, (227, 445)[index], 195)


def active_tab(im):
    diff = im[202:225, 26:53].mean() - im[202:225, 244:271].mean()
    if abs(diff) > 18:
        return int(diff < 0)


def claim_point(reader, im):
    # The key and progress animation can shift the bottom button slightly.
    # Require its text and green fill, and prefer it over each single claim.
    batch = icon(im, "gift_batch", (145, 673, 333, 778), .91)
    if batch and color(im, batch[0]-94, batch[1]-15, 33, 30, "green"):
        return batch
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV)
    single = None
    for low, high in [((30, 94, 105), (85, 255, 255)), ((90, 95, 130), (115, 255, 255))]:
        mask = cv2.inRange(hsv, low, high)
        for x, y, w, h, area in cv2.connectedComponentsWithStats(mask)[2].tolist()[1:]:
            if not (259 <= y and y+h < 779 and 68 <= w <= 310 and 29 <= h <= 63 and area > w*h*.5):
                continue
            point = x+w//2, y+h//2
            box = (max(0, x-1), point[1]-16, min(w+2, 475-x), 32)
            for scale in (3, 4, 5):
                label = reader.read(im, box, scale)
                if label == "一键领取":
                    return point
                if label == "领取" and x > 300 and low[0] == 30:
                    single = single or point
                    break
    return single


def scroll(d):
    d.ensure_active()
    d.browser.request("scrollQuest")
    d.frame(.9)


def top_chest(im):
    """Red and gold chest beside the key meter on the normalized gift page."""
    if not page(im, "gift") or not icon(im, "key", (110, 69, 167, 142)):
        return False
    hsv = cv2.cvtColor(im[81:100, 28:94], cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv, (12, 95, 160), (35, 255, 255))
    return (cv2.countNonZero(gold) > 180
            and color(im, 50, 108, 23, 17, "red"))


def claim_top_chest(d):
    # A single tap collects the entire numbered stack, even at the daily tab cap.
    if not top_chest(d.last) or not badge(d.last, 102, 81):
        return True
    fresh = d.frame(.25)
    if not top_chest(fresh) or not badge(fresh, 102, 81):
        d.report("同盟礼物 · 左上宝箱角标变化，本轮未点")
        return False
    d.tap(64, 110, .75)
    if wait_for(d, reward_continue, attempts=5) is not None:
        button = reward_continue(d.last)
        if reward_continue(d.frame(.2)) == button:
            d.tap(*button, .85)
            def cleared(im):
                return top_chest(im) and not badge(im, 102, 81)
            if wait_for(d, cleared, attempts=5) is not None and cleared(d.frame(.25)):
                d.report("同盟礼物 · 左上宝箱已领取，奖励页已关闭，数字角标消失")
                return True
    d.report("同盟礼物 · 左上宝箱领取结果未确认，本轮不重复点击")
    return False


def gifts(d):
    if current_rules().alliance_top_chest and not claim_top_chest(d):
        return
    for i, title in enumerate(("同盟礼物宝箱", "同盟送礼")):
        if not page(d.last, "gift"):
            continue
        if active_tab(d.last) != i:
            if not tab_badge(d.last, i):
                continue
            d.tap((126, 347)[i], 215, .65)
        for _ in range(60):
            if not page(d.last, "gift") or active_tab(d.last) != i:
                break
            old = d.last
            point = claim_point(d.reader, old)
            if not point:
                if not tab_badge(old, i):
                    break
                scroll(d)
                if cv2.absdiff(old[315:674], d.last[315:674]).mean() < 1:
                    failure(d.report, title, d.last, "未找到更多可领取按钮，角标仍在且列表未移动")
                    break
                continue
            if (not page(d.frame(.2), "gift") or active_tab(d.last) != i
                    or claim_point(d.reader, d.last) != point):
                break
            d.tap(*point, .75)
            x = (227, 445)[i]
            def changed(im):
                return (page(im, "gift") and ((tab_badge(old, i) and not tab_badge(im, i))
                        or cv2.absdiff(old[185:206, x-10:x+10], im[185:206, x-10:x+10]).mean() > 2
                        or cv2.absdiff(old[310:760, 330:451], im[310:760, 330:451]).mean() > 3))
            wait_for(d, lambda im: reward_continue(im) or changed(im), attempts=5)
            if button := reward_continue(d.last):
                d.tap(*button, .7)
            if wait_for(d, changed, attempts=4) is None:
                d.report(title, "· 领取后列表未变化，不重复点击")
                break
            d.report(title, "· 领取后列表已更新")
            if not tab_badge(d.last, i):
                break


def help_all(d):
    def button(im):
        point = page(im, "help") and icon(im, "help_all", (110, 632, 367, 794))
        if point and color(im, point[0]-87, point[1]-16, 28, 32, "green"):
            return point
    point = button(d.last)
    if point and button(d.frame(.2)) == point:
        d.tap(*point, 1)
        d.report("同盟帮助 · 已点击全部帮助")
        if page(d.last, "help") and not button(d.last):
            fresh = d.frame(.35)
            if page(fresh, "help") and not button(fresh):
                d.report("同盟帮助 · 已核实全部帮助按钮连续两帧不可用")
    else:
        d.report("同盟帮助 · 暂无可点击的全部帮助")


def donation_offset(im, top):
    # The recommendation bonus may be omitted. Align to the right-hand
    # counter instead of assuming a fixed distance from the title.
    count = icon(im, "count", (264, top+320, 353, min(784, top+581)))
    if count and 380 <= count[1] <= 765:
        return count[1]-559
    # The tan 次数 label can disappear while the white digits remain legible.
    # The button only locates the crops. Counts, cost and colour still gate input.
    button = icon(im, "donate", (270, top+350, 435, min(819, top+620)))
    if not button:
        # A disabled button loses its blue background. Match its lettering
        # in grayscale only for reading the counter, never for a click.
        disabled = match(im, sample("allytask_donate"), (270,top+350,435,min(819,top+620)),
                         .87, grayscale=True)
        if disabled and 330 <= disabled.center[0] <= 370:
            dy = disabled.center[1]-592
            if -179 <= dy <= 206 and color(im, 253, 581+dy, 44, 39, "gray"):
                return dy
    if button and 330 <= button[0] <= 370 and 413 <= button[1] <= 798:
        dy = button[1]-592
        if any(color(im, 253, 581+dy, 44, 39, c) for c in ("blue", "gray")):
            return dy


class DonationDialog:
    """Compute the layout once per frame. No click or database access here."""
    def __init__(self, reader, image):
        self.reader = reader
        self.image = image

    @cached_property
    def offset(self):
        cross = icon(self.image, "cross", (396, 0, 468, 330))
        if cross and cross[1] <= 215:
            return donation_offset(self.image, cross[1])

    @cached_property
    def counts(self):
        dy = self.offset
        if dy is not None:
            source = getattr(self.image, "source_pixels", self.image)
            # Small composite captures lose the slash against the brown panel.
            return counter(self.reader, self.image, [((340,543+dy,64,30), (3,4,5)),
                                                     ((334,543+dy,74,31), (2,3,4))],
                           fallback_threshold=205 if source.shape[1] < 476 else None)

    @cached_property
    def offer(self):
        if self.offset is not None:
            return _resource_offer(self.reader, self.image, self.offset)


def donation_counts(reader, im):
    return DonationDialog(reader, im).counts


def normal_offer(reader, im):
    return DonationDialog(reader, im).offer


def _resource_offer(reader, im, dy):
    if not (icon(im, "donate", (270, 568+dy, 435, 611+dy))
            and color(im, 253, 581+dy, 44, 39, "blue")):
        return
    area = im[600+dy:629+dy, 288:347]
    resource = None
    if icon(im, "wood", (288, 600+dy, 347, 629+dy)):
        resource = "木材"
    elif icon(im, "food", (288, 600+dy, 347, 629+dy), .89):
        resource = "食物"
    else:
        scales = tuple(n/100 for n in range(48, 101, 3))
        for name, label in (("food", "食物"), ("wood", "木材"), ("coal", "煤"), ("iron", "铁")):
            if match_icon(area, game_sample("training_" + name), .72, scales):
                resource = label
                break
    if not resource:
        return
    # Leave a margin around the final digit on resampled canvases.
    box = (328, 601+dy, 65, 28)
    # The resource icon can introduce punctuation at a single OCR scale.
    # Require two clean, equal readings and reject conflicting numeric prices.
    price = consensus(reader, im, [(box, (3,4,5))], r"[1-9][0-9]{0,5}")
    if price:
        return resource, int(price), 349, 601+dy


def shortage_cross(reader, im):
    cross = icon(im, "cross", (396, 0, 468, 425), .76)
    if not cross:
        return
    y = cross[1]
    if locate(im, "poll_more", (140, max(0, y-23), 325, y+24), .78):
        return cross
    if not popup(im, "tech"):
        text = reader.read(im, (20, max(0, y-20), 436, 241), 2)
        if any(word in text for word in ("获取更多", "资源不足", "资源不够", "缺少资源")):
            return cross


def donation_result(d, entry, expected):
    for attempt in range(4):
        if attempt:
            d.frame(.55)
        d.ensure_active()
        close = shortage_cross(d.reader, d.last)
        toast = d.reader.read(d.last, (30, 275, 416, 245), 2)
        exhausted = "捐助次数不足" in toast
        if close or exhausted or any(word in toast for word in ("资源不足", "资源不够", "缺少资源")):
            d.db.execute("UPDATE actions SET state='rejected' WHERE rowid=?", (entry,))
            d.report("同盟科技 · " + ("捐助次数不足" if exhausted else "资源不足，不补充资源"))
            if close and shortage_cross(d.reader, d.frame(.2)) == close:
                d.tap(*close, .7)
                wait_for(d, lambda im: popup(im, "tech") or page(im, "tech"), attempts=4)
            return False
        counts = donation_counts(d.reader, d.last)
        if counts == expected:
            d.confirm(entry)
            return True
    now = f"{counts[0]}/{counts[1]}" if counts else "未读清"
    failure(d.report, "同盟科技", d.last,
            f"次数未确认减少，提交前 {expected[0]+1}/{expected[1]}，当前 {now}，不重复提交")
    return False


def donate(d, limit, node=None):
    kind = "同盟科技捐助"
    for _ in range(limit):
        dialog = DonationDialog(d.reader, d.last)
        counts = dialog.counts
        if counts is None:
            failure(d.report, "同盟科技", d.last, "次数未读清，未捐助")
            break
        before, total = counts
        pending = d.db.execute("""SELECT a.rowid,a.qty,c.total,c.resource,c.cost,c.node,c.submitted_at
            FROM actions a LEFT JOIN donation_checks c ON c.entry=a.rowid AND c.day=a.day
            WHERE a.day=? AND a.kind=? AND a.state='pending'""",(d.day,kind)).fetchall()
        if pending:
            if len(pending) != 1:
                d.report("同盟科技 · 多笔捐助待核实，不重复提交")
                break
            entry, old, capacity, resource, price, origin, stamp = pending[0]
            expected = (old-1, capacity if capacity is not None else total)
            if counts == (old,expected[1]):
                # The panel can initially show the cached pre-click counter.
                dialog = DonationDialog(d.reader,d.frame(.55))
                counts = dialog.counts
            if counts != expected or not verify_once(
                    d.frame, lambda image: donation_counts(d.reader, image), expected, .3, previous=dialog.image):
                current = donation_counts(d.reader,d.last)
                now = f"{current[0]}/{current[1]}" if current else "未读清"
                detail = f"{stamp} UTC 节点{origin} {resource}{price}" if stamp else "旧记录"
                d.report(f"同盟科技 · 上次捐助待核实（{detail}），提交前 {old}/{capacity or '?'}，当前 {now}，不重复提交")
                break
            before,total = counts
            d.confirm(entry)
            d.report(f"同盟科技 · 已核实上次捐助次数 {old} → {before}，总次数 {total}")
            dialog = DonationDialog(d.reader, d.last)
        if not before:
            d.report(f"同盟科技 · 剩余 0/{total}")
            break
        offer = dialog.offer
        fresh = DonationDialog(d.reader, d.frame(.25)) if offer else None
        if (not offer or offer[0] not in ("木材", "食物", "煤", "铁")
                or not fresh_after(dialog.image, fresh.image) or fresh.counts != counts or fresh.offer != offer):
            dy = donation_offset(d.last, cross[1]) if (cross := popup(d.last, "tech")) else None
            disabled = dy is not None and color(d.last, 253, 581+dy, 44, 39, "gray")
            if disabled:
                d.report("同盟科技 ·", f"剩余 {before}/{total}", "按钮置灰")
            else:
                boxes = [(340,543+dy,64,30), (328,601+dy,65,28)] if dy is not None else []
                failure(d.report, "同盟科技", d.last, f"剩余 {before}/{total} 未核实资源费用或按钮状态，不提交",
                        boxes=boxes)
            break
        resource, cost, x, y = offer
        d.ensure_active()
        def send():
            d.db.execute("""INSERT INTO donation_checks(entry,day,total,resource,cost,node)
                VALUES(last_insert_rowid(),?,?,?,?,?)""",(d.day,total,resource,cost,str(node)))
            d.ensure_active()
            d.tap(x, y, .55)
        entry = submit_once(d, kind, send, quantity=before)
        if entry is None:
            d.report("同盟科技 · 上次捐助尚未确认，不重复提交")
            break
        if not donation_result(d, entry, (before-1, total)):
            break
        d.report("同盟科技 · 已捐助", resource, cost, f"剩余 {before-1}/{total}")
        if before == 1:
            break


def highlighted_nodes(im):
    """Only inspect the portrait interior. Locked disks also have a gold rim."""
    gray = cv2.cvtColor(im[116:708], cv2.COLOR_BGR2GRAY)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, 75, param1=66, param2=26,
                               minRadius=39, maxRadius=52)
    if circles is None:
        return []
    nodes = []
    for u, v, radius in circles[0]:
        x, y = round(float(u)), round(float(v))+116
        if not (48 <= x <= 428 and 116+radius <= y <= 708-radius):
            continue
        hsv = cv2.cvtColor(im[y-26:y+26, x-26:x+26], cv2.COLOR_BGR2HSV)
        if cv2.countNonZero(cv2.inRange(hsv, (4, 70, 170), (36, 255, 255))) >= 270:
            nodes.append((x, y))
    ordered = []
    while nodes:
        bottom = max(y for x, y in nodes)
        ordered.extend(sorted((p for p in nodes if bottom-p[1] <= 12), reverse=True))
        nodes = [p for p in nodes if bottom-p[1] > 12]
    return ordered


def recommended_node(im):
    if not page(im,"tech"):
        return
    like = icon(im,"like",(0,116,476,708),.78)
    nodes = highlighted_nodes(im)
    matches = [(x,y) for x,y in nodes if like
               and 7 <= x-like[0] <= 39 and 15 <= y-like[1] <= 52]
    if len(matches) == 1:
        return matches[0]
    # The glowing guide ring can alter the green thumb's background. Search
    # only beside each verified circular node and require both green pixels
    # and the pointing hand before accepting this alternate match.
    from game_packs.sgbh.vision.task_guides import near_target
    guided = []
    for x,y in nodes:
        if not near_target(im,(x,y),40):
            continue
        region = im[y-62:y-12,max(0,x-49):x+4]
        point = match_icon(region,sample("allytask_like"),.80,(1,))
        if point:
            green = cv2.inRange(cv2.cvtColor(region,cv2.COLOR_BGR2HSV),(35,130,150),(90,255,255))
            if cv2.countNonZero(green) >= 200:
                guided.append((x,y))
    if len(guided) == 1:
        return guided[0]


def node_dialog(reader, im):
    # Only used immediately after opening a verified technology node. Finished
    # nodes may omit the entire donation section, including the bonus heading.
    cross = icon(im, "cross", (396, 0, 468, 330))
    if not cross or page(im, "tech") or shortage_cross(reader, im):
        return
    y = cross[1]
    if (donation_offset(im, y) is not None or icon(im, "donate", (270, y+350, 435, 835), .76)
            or icon(im, "count", (256, y+320, 420, 818), .76)):
        return cross, True
    # Ignore the recommendation sentence and the prerequisite's 前往 button.
    text = reader.read(im, (255, y+320, 197, 510-y), 2)
    # A disabled or unreadable donation control is not a reason to try another node.
    return cross, bool("次数" in text or "捐助" in text.replace("捐助奖励", ""))


def inspect_node(d, point):
    """Return True only after closing a confirmed buttonless node back to the tree."""
    d.tap(*point, .75)
    if wait_for(d, lambda im: icon(im, "cross", (396, 0, 468, 330)), attempts=4) is None:
        d.report("同盟科技 · 未确认科技详情")
        return False
    def read(image):
        dialog = node_dialog(d.reader, image)
        if dialog:
            cross, controls = dialog
            return cross, controls, donation_offset(image, cross[1]) if controls else None

    def describe(value):
        if value is None:
            return "变化"
        return str(value[2]) if value[2] is not None else ("待定位" if value[1] else "无按钮")

    result = observe(d.frame, read, initial=d.last, attempts=6, interval=.3, timeout=12,
                     defer=lambda state: state[2] is None, describe=describe, stop=d.stop)
    im = result.image
    if result.value is None:
        failure(d.report, "同盟科技", im, "详情变化，不继续操作", result.history, result.elapsed_ms)
        return False
    cross, controls, dy = result.value
    h, w = getattr(im, "source_pixels", getattr(im, "native", im)).shape[:2]
    d.report("同盟科技 · 详情采样", f"{w}×{h}", "右侧偏移", "/".join(result.history), f"{result.elapsed_ms}ms")
    if controls and dy is not None and popup(im, "tech"):
        donate(d, current_rules().alliance_donation_limit, point)
        return False
    if controls:
        failure(d.report, "同盟科技", im, "未读清右侧捐助区域，结束捐助", result.history, result.elapsed_ms)
    else:
        d.report("同盟科技 · 当前节点没有捐助按钮，关闭详情")
    d.tap(*cross, .7)
    return wait_for(d, lambda im: page(im, "tech"), attempts=4) is not None and not controls


def same_tree(first, second):
    diff = cv2.absdiff(first,second)
    # Ignore localized animation only if the background and every highlighted
    # node remain fixed. Each portrait is checked again immediately before tap.
    if diff[116:708].mean() < 1:
        return True
    if (diff[116:708].max(axis=2) > 16).mean() > .045:
        return False
    nodes = highlighted_nodes(first)
    return bool(nodes and nodes == highlighted_nodes(second) and
                all(diff[y-36:y+36,x-36:x+36].mean() <= 4 for x,y in nodes))


def settled_tree(d):
    # Only compare the tree itself. A moving resource bar is not a moving target.
    def read(image):
        if page(image, "tech"):
            return image

    result = observe(d.frame, read, initial=d.last, attempts=7, interval=.35,
                     ready=lambda region: region is not None,
                     same=same_tree, stop=d.stop, timeout=12)
    if result.value is not None:
        return result.image


def technology(d):
    rules = current_rules()
    if not rules.alliance_donation_limit:
        return
    # The tutorial hand animates over the recommended portrait. Its green
    # thumb and the circular node give independent positioning evidence.
    recommended_checked = None
    first = recommended_node(d.last)
    if first or getattr(d.last,"source_pixels",None) is not None:
        for _ in range(4):
            fresh = recommended_node(d.frame(.25))
            if not (first and fresh and max(abs(a-b) for a,b in zip(first,fresh)) <= 6):
                first = fresh
                continue
            d.report("同盟科技 · 优先检查点赞指引科技",*fresh)
            if not inspect_node(d,fresh):
                return
            recommended_checked = fresh
            break
    previous = None
    points = []
    for index in range(rules.alliance_tech_pages):
        tree = settled_tree(d)
        if tree is None:
            failure(d.report,"同盟科技",d.last,"科技树未稳定，停止查找")
            return False if index == 0 else None
        # The downward drag exposes earlier rows. Only skip nodes actually
        # inspected in the overlap, not previously clipped or missed disks.
        overlap = []
        if previous is not None:
            if cv2.absdiff(previous[116:708], tree[116:708]).mean() < 1:
                d.report("同盟科技 · 画面未移动，停止查找")
                return
            scores = cv2.matchTemplate(tree[116:708], previous[116:335], cv2.TM_SQDIFF_NORMED)
            score, _, (_, shift), _ = cv2.minMaxLoc(scores)
            if score < .015:
                overlap = [(x, y+shift) for x, y in points]
        points = highlighted_nodes(tree)
        for x, y in points:
            if index == 0 and recommended_checked and max(abs(a-b) for a,b in zip((x,y),recommended_checked)) <= 4:
                continue
            if any(abs(x-u) < 12 and abs(y-v) < 12 for u, v in overlap):
                continue
            fresh = d.frame(.25)
            if not page(fresh, "tech") or cv2.absdiff(
                    tree[y-36:y+36, x-36:x+36], fresh[y-36:y+36, x-36:x+36]).mean() > 4:
                d.report("同盟科技 · 科技树位置变化，停止查找")
                return
            d.report("同盟科技 · 检查高亮科技", x, y)
            if not inspect_node(d, (x, y)):
                return
        if index+1 < rules.alliance_tech_pages:
            if not page(d.frame(.25), "tech"):
                return
            previous = tree
            d.ensure_active()
            d.browser.request("scrollDaily", direction="down")
            d.frame(.85)
    d.report("同盟科技 · 达到查找页数上限，未找到可捐助科技")


def alliance_entrance(im):
    if queue_map(im) and not is_drawer_open(im):
        point = _find(im, "alliance", (245, 785, 342, 846))
        if point:
            return point
        # The guide can cover 盟. Require the left edge of the shield and 同.
        shield = reference("daily/21")[789:839, 255:288]
        left = match(im, shield, (245, 777, 308, 846), .86)
        if left:
            x, y = left.center
            return x+17, y+13
        from game_packs.sgbh.vision.task_guides import near_target
        # The glowing ring changes the shield pixels. The unobscured left
        # caption and guide still identify the fixed bottom-bar tile.
        if near_target(im,(289,810),45):
            caption = game_sample("home_alliance")[:,:28]
            partial = match_icon(im[770:846,245:330],caption,.81,(1,))
            if partial and 32 <= partial[0] <= 46 and 50 <= partial[1] <= 65:
                return 289,810


def stable_entrance(d):
    # The shield and text templates may alternate under the moving guide.
    first = alliance_entrance(d.last)
    second = alliance_entrance(d.frame(.25))
    if first and second and max(abs(a-b) for a,b in zip(first,second)) <= 3:
        return second


def report_donation(d):
    """Prefer automatic navigation, then recover from a confirmed map or menu."""
    from game_packs.sgbh.tasks.report.quest import ReportRetry
    from game_packs.sgbh.execution.errors import Pause
    d.frame()
    opened = wait_for(d, lambda im: page(im, "tech") or join_dismiss(d.reader,im), attempts=10)
    if opened is not None and join_dismiss(d.reader,opened):
        cancel = observe(d.frame, lambda im: join_dismiss(d.reader,im), initial=opened, attempts=2)
        if not cancel.value:
            raise ReportRetry("同盟捐助 · 加入同盟提示发生变化，停止操作")
        d.unjoined = True
        d.report("同盟捐助 · 条件不满足，尚未加入同盟，本轮跳过捐助")
        d.tap(*cancel.value,1)
        if wait_for(d,queue_map,attempts=4) is None:
            raise ReportRetry("同盟捐助 · 关闭加入提示后未核实地图")
        return False
    reason = "未开启底栏同盟入口"
    if opened is None and current_rules().report_alliance_map_entry and not menu(d.last):
        reason = "未核实地图底栏同盟入口"
        point = None
        for _ in range(3):
            if menu(d.last) or page(d.last, "tech") or is_drawer_open(d.last):
                break
            point = stable_entrance(d)
            if point:
                break
        if is_drawer_open(d.last):
            reason = "侧栏展开，未点底栏"
        if point:
            reason = "已点底栏同盟，未确认同盟首页或科技页"
            d.report("同盟捐助 · 仍在地图，打开底栏同盟")
            d.tap(*point, .9)
            wait_for(d, lambda im: menu(im) or page(im, "tech"), attempts=5)
        if page(d.last, "tech"):
            opened = d.last
    if opened is None and menu(d.last):
        reason = "同盟首页科技入口不稳定"
        point = menu_button(d.last, "tech")
        fresh = d.frame(.4)
        if point and menu(fresh) and menu_button(fresh, "tech") == point:
            reason = "已点同盟科技，未核实标题、返回键和科技树图标"
            d.report("同盟捐助 · 停留在同盟首页，核实后打开科技")
            d.tap(*point, 1)
        opened = wait_for(d, lambda im: page(im, "tech"), attempts=5)
    if opened is not None:
        if technology(d) is False:
            d.donation_not_started = True
    else:
        d.donation_not_started = True
        failure(d.report, "同盟捐助", d.last, "未确认进入同盟科技，" + reason)
    if not queue_map(d.last):
        try:
            left = leave_alliance(d)
        except Pause as error:
            if not str(error).startswith("同盟 ·"):
                raise
            raise ReportRetry(f"同盟捐助 · {error}，重新核对页面") from error
        if not left:
            raise ReportRetry("同盟捐助 · 未确认返回地图，重新核对页面")
    return opened is not None and getattr(d,"donation_not_started",False) is not True


def join_dismiss(reader, im):
    """Only the dim backdrop is safe on the unjoined alliance prompt."""
    if getattr(im, "shape", None) != (846,476,3):
        return
    b,g,r = im[633,65]
    blue,green,red = im[633,270]
    if not (r > g > 140 > b and blue > green > 100 > red and im[140,238].max() < 145):
        return
    if (reader.read(im,(171,201,135,34),3) == "加入同盟"
            and reader.read(im,(69,610,135,45),3) == "创建同盟"
            and reader.read(im,(270,610,135,45),3) == "加入同盟"):
        return 238,140


def run_alliance(d, preview, selected):
    enable = ALLIANCE_OPTIONS[0] in selected
    if preview:
        d.report("同盟 · 只读预览，自动加集结计划" + ("开启" if enable else "停止"),
                 *(label for label in ALLIANCE_OPTIONS[1:] if label in selected))
        return
    check_war = rally_due(d, enable)
    if not check_war:
        d.report("自动加集结 · 已确认开启，8 小时内跳过战争页")
        if not any(label in selected for label in ALLIANCE_OPTIONS[1:]):
            return
    d.reader.check_available()
    d.set_execution(True)
    d.frame()
    if welcome(d.last) and welcome(d.frame(.3)):
        d.tap(*control(d.last, "欢迎"), 3)
    if gift_result(d.last):
        daily_entry(d)
    if not menu(d.last):
        if queue_map(d.last) and (arrow := _collapse(d.last)) and _collapse(d.frame(.2)) == arrow:
            d.tap(*arrow, .9)
        point = alliance_entrance(d.last)
        if not point or alliance_entrance(d.frame(.25)) != point:
            d.report("同盟 · 本轮未确认地图底栏入口，继续其余轮询任务")
            return
        d.tap(*point, .9)
        opened = wait_for(d, menu, attempts=5)
        if opened is None and alliance_entrance(d.last) == point and alliance_entrance(d.frame(.4)) == point:
            d.report("同盟 · 仍在地图，复核底栏后重试一次")
            d.tap(*point, .9)
            opened = wait_for(d, menu, attempts=5)
        if opened is None:
            if join_dismiss(d.reader,d.last):
                d.report("同盟 · 条件不满足，尚未加入同盟，不创建、不加入")
                return
            d.report("同盟 · 未确认已加入同盟的首页，不操作其他按钮")
            return
    for label, name, action in zip(ALLIANCE_OPTIONS, ("war", "gift", "help", "tech"),
                                   (lambda session: sync_rally(session, enable), gifts, help_all, technology)):
        if name == "war" and not check_war:
            continue
        if name != "war" and label not in selected:
            continue
        if name == "tech" and not current_rules().alliance_donation_limit:
            d.report("同盟科技 · 捐助上限为零")
            continue
        def settled(im):
            return menu(im) and menu_button(im, name)
        point = settled(d.last)
        for _ in range(4):
            current = settled(d.frame(.25))
            if current and current == point:
                break
            point = current
        else:
            d.report(label, "· 未确认入口")
            continue
        if name in ("gift", "help"):
            x, y = point
            if not badge(d.last, x+(121 if name == "gift" else 116), y-26):
                d.report(label, "· 暂无数字角标")
                continue
        d.report("同盟 ·", label)
        d.tap(*point, .85)
        if wait_for(d, lambda im: page(im, name), attempts=5) is not None:
            action(d)
        else:
            d.report(label, "· 未确认页面")
        return_to_menu(d, name)
    check(leave_alliance(d), "同盟 · 未确认返回地图入口")
    daily_entry(d)
