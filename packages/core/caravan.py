"""Selected caravan tabs on the visible web canvas. No signup, shop or share actions."""
import re

import cv2
import numpy as np

from beacon import locate, map_kind, reward_continue, wait_for
from daily import check
from gameplay import MIN_CARAVAN_LEAD, current_rules
from home_actions import daily_entry, gift_result
from quest import control, welcome


def can_loot(own, enemy):
    return (all(type(v) is int and 0 < v <= 999_999_999 for v in (own, enemy))
            and own - enemy > max(MIN_CARAVAN_LEAD, current_rules().caravan_min_lead))


def entrance(im):
    return locate(im, "cart_entry", (0, 160, 79, 740), .78) if map_kind(im) else None


def back(im):
    if locate(im, "cart_title", (160, 0, 320, 56), .76):
        return locate(im, "back", (8, 750, 140, 846))


def tab(im, mine):
    if mine:
        return locate(im, "cart_mine", (155, 704, 311, 770), .71)
    return locate(im, "cart_others", (20, 704, 175, 770), .71)


def active(im, mine):
    if not back(im):
        return False
    # Both names stay visible. The selected tab has brighter lettering and a
    # distinct counter above the road. Never treat the alliance tab as personal.
    light = [im[724:751, x:x+78].mean() for x in (55, 194, 330)]
    name = "cart_trade" if mine else "cart_loot"
    return (light[int(mine)] > max(light[int(not mine)], light[2]) + 13
            and locate(im, name, (0, 48, 165, 94), .73) is not None)


def select_tab(d, mine):
    if active(d.last, mine):
        return
    point = tab(d.last, mine)
    check(back(d.last) and point, "商队 · 未确认个人商队标签")
    d.tap(*point)
    wait_for(d, lambda im: active(im, mine), "商队 · 切换后未确认选中标签和次数栏")


def remaining(reader, im, mine):
    if not active(im, mine):
        return None
    votes = []
    for box, scale in (((9, 54, 155, 32), 4), ((9, 54, 155, 32), 5),
                       ((101, 55, 59, 30), 3), ((9, 54, 155, 32), 3)):
        match = re.search(r"次数[:,，]?([0-9])$", reader.read(im, box, scale))
        if match:
            votes.append(int(match[1]))
    if len(votes) >= 2 and len(set(votes)) == 1:
        return votes[0]


def chest(im):
    return locate(im, "cart_chest", (78, 218, 399, 347), .75)


def collect(d):
    if d.has_pending("商队到站奖励"):
        d.report("商队 · 今日有到站奖励待核实，不重复领取")
        return
    select_tab(d, True)
    for _ in range(4):
        point = chest(d.last)
        if not point:
            return
        x, y = point
        current = d.frame(.35)
        box = (x-35, y-36, x+35, y+36)
        target = locate(current, "cart_chest", box, .75)
        if not active(current, True) or not target:
            d.report("商队 · 宝箱位置变化，重新检查")
            continue
        d.ensure_active()
        entry = d.record("商队到站奖励")
        d.tap(*target)
        im = wait_for(d, reward_continue, "商队 · 未核实到站奖励，不重复领取")
        d.tap(*reward_continue(im), 2)
        wait_for(d, lambda im: active(im, True) and not locate(im, "cart_chest", box, .75),
                 "商队 · 到站宝箱未消失，不重复领取")
        d.confirm(entry)
        d.report("商队 · 已领取一份到站奖励")


def filtered(im):
    if not active(im, False):
        return False
    point = locate(im, "cart_filter", (0, 80, 205, 127), .69)
    if not point:
        return False
    x, y = point
    tick = im[y-11:y+11, x-83:x-55]
    return cv2.countNonZero(cv2.inRange(tick, (0, 128, 0), (130, 255, 160))) >= 24


def target_card(im):
    # The share button is only an anchor. It stays visible when looting is disabled.
    return locate(im, "cart_share", (42, 618, 240, 715), .76)


def prepare_button(im):
    if target_card(im):
        return locate(im, "cart_go", (230, 618, 423, 715), .78)


def hide_target(d):
    if back(d.last) and target_card(d.last):
        # The snow strip to the right of the road is clear of carts and buttons.
        d.tap(412, 183, .65)
        wait_for(d, lambda im: active(im, False) and not target_card(im),
                 "商队 · 未确认收起目标详情")


def candidates(im):
    # Rows on the road move slightly. Look for a horse or a portrait over a
    # coloured carriage, not an empty slot. Prefer the named carts.
    found = []
    for y in (178, 276, 374):
        for x in (137, 204, 272, 339):
            body = im[y-12:y+23, x-18:x+18]
            if np.mean(body.min(axis=2) < 120) < .35:
                continue
            horse = locate(im, "cart_horse", (x-29, y-48, x+29, y+15), .63)
            name = im[y+30:y+53, x-30:x+30]
            named = name.min(axis=2).mean() < 120
            if horse or named:
                found.append((not named, x, y))
    return [(x, y) for _, x, y in sorted(found)]


def dispatch_dialog(im):
    if (locate(im, "cart_close", (378, 185, 444, 250), .76)
            and locate(im, "cart_escort", (146, 500, 275, 560), .74)):
        return locate(im, "cart_send", (115, 621, 365, 717), .83)


def send_carts(d):
    kind = "商队护送"
    if d.has_pending(kind):
        d.report("商队 · 上次发车结果待核实，跳过护送")
        return
    for _ in range(4):
        before = remaining(d.reader, d.last, True)
        point = locate(d.last, "cart_empty", (85, 315, 393, 416), .83)
        if not before or not point:
            d.report("商队 · 今日贸易次数已用完" if before==0 else "商队 · 无可核实的贸易次数或空车位")
            break
        d.tap(*point)
        wait_for(d, dispatch_dialog, "商队 · 未核实护送阵容和出发按钮")
        button = dispatch_dialog(d.last)
        # Only the unchanged, plain blue 出发 button with at least one equipped
        # portrait. Never touch refresh, quick management or formation controls.
        current = d.frame(.45)
        portraits = current[550:613, 65:415]
        labels = "".join(t for t, x, y in d.reader.labels(current) if y > 615)
        if (dispatch_dialog(current) != button or np.mean(portraits.min(axis=2) < 70) < .04
                or np.mean(portraits.min(axis=2) > 200) < .005
                or re.search("元宝|购买|充值|消耗|不足|支付|[¥￥]", labels)):
            close = locate(current, "cart_close", (378, 185, 444, 250), .76)
            check(close and dispatch_dialog(current), "商队 · 发车页变化，停止点击")
            d.tap(*close)
            wait_for(d, lambda im: active(im, True), "商队 · 未确认退出发车页")
            d.report("商队 · 未确认免费发车和现有阵容，跳过护送")
            break
        d.ensure_active()
        entry = d.record(kind)
        d.tap(*button, 2)
        wait_for(d, lambda im: active(im, True), "商队 · 未确认发车结果，保留记录不重发")
        if remaining(d.reader, d.last, True) != before-1:
            d.report("商队 · 贸易次数变化不明，保留记录不重发")
            break
        d.confirm(entry)
        d.report("商队 · 已发车，剩余贸易次数", before-1)


def duel(im):
    from main_task import icon
    left, right = icon(im, "left"), icon(im, "right")
    if not (left and right and left[0] < 90 and right[0] > 386
            and max(left[1], right[1]) < 50 and abs(left[1]-right[1]) < 6):
        return None
    start = icon(im, "start")
    cancel = icon(im, "back")
    if start and cancel and start[1] > 755 and cancel[1] > 755:
        return left, right, start, cancel


def strength(reader, im, point, left):
    # A missing decimal point could inflate power tenfold. Check the white
    # glyphs independently and require agreement across different OCR passes.
    x, y = point
    x += 11 if left else -83
    if x < 0 or x+74 > im.shape[1] or y < 15:
        return None
    box = (x, y-15, 74, 30)
    mask = (im[y-13:y+13, x:x+74].min(axis=2) > 155).astype(np.uint8)
    parts = cv2.connectedComponentsWithStats(mask)[2][1:]
    digits = sorted(a for a,b,w,h,_ in parts if 9 <= h <= 17 and 2 <= w <= 12)
    dots = [a for a,b,w,h,_ in parts if w <= 4 and h <= 4 and 14 <= b <= 20]
    if len(digits) < 2 or len(dots) != 1 or not digits[-2] < dots[0] < digits[-1]:
        return None
    votes = []
    for scale, level in ((2, None), (3, 150), (4, 155), (4, None)):
        raw = reader.read(im, box, scale, level)
        if re.fullmatch(r"[1-9][0-9]{0,3}[.·][0-9]万", raw):
            number = re.sub(r"\D", "", raw)
            if len(number) != len(digits):
                return None
            votes.append(int(number)*1000)
    if len(votes) >= 2 and len(set(votes)) == 1:
        return votes[0]


def matchup(d):
    controls = duel(d.last)
    if not controls:
        return None
    left, right, start, cancel = controls
    own = strength(d.reader, d.last, left, True)
    enemy = strength(d.reader, d.last, right, False)
    return own, enemy, start, cancel


def settle(d, entry, before):
    for _ in range(55):
        im = d.last
        if active(im, False):
            break
        if prompt := reward_continue(im):
            d.tap(*prompt, 2)
            break
        if (d.reader.read(im, (128, 770, 225, 65)) == "点击任意位置退出"
                and re.search("掠夺|抢夺|对决|战斗胜利|战斗失败", d.reader.read(im, (0, 200, 476, 480)))):
            d.tap(238, 803, 2)
            break
        d.frame(1.5)
    wait_for(d, lambda im: active(im, False), "商队 · 掠夺结果不明，保留记录不重复提交")
    if remaining(d.reader, d.last, False) == before-1:
        d.confirm(entry)
        d.report("商队 · 已核实掠夺次数扣减，剩余", before-1)
    else:
        d.report("商队 · 次数变化未确认，保留记录不重复掠夺")


def try_duel(d, before):
    first = matchup(d)
    d.frame(.55)
    second = matchup(d)
    check(second, "商队 · 布阵页变化，未点击开战")
    own, enemy, start, cancel = second
    # The duel rounds powers to 0.1万. Even the worst rounding of the two
    # displays must leave the configured margin intact.
    if (first != second or not can_loot(own, enemy)
            or not can_loot(own-999, enemy+999)):
        d.report("商队 · 战力不明、变化或优势不足，放弃该车", own, enemy)
        d.tap(*cancel)
        wait_for(d, lambda im: active(im, False), "商队 · 放弃后未确认返回他人商队")
        return False
    d.report("商队 · 战力复核通过，我方", own, "对方", enemy)
    d.ensure_active()
    entry = d.record("商队掠夺")
    d.tap(*start, 3)
    settle(d, entry, before)
    return True


def loot(d):
    if d.has_pending("商队掠夺"):
        d.report("商队 · 今日有掠夺结果待核实，不重复提交")
        return
    select_tab(d, False)
    hide_target(d)
    if not filtered(d.last):
        d.report("商队 · 未核实已勾选不显示本盟成员，跳过掠夺")
        return
    before = remaining(d.reader, d.last, False)
    if not before:
        d.report("商队 · 今日抢夺次数已用完" if before==0 else "商队 · 无可核实的剩余掠夺次数")
        return
    for x, y in candidates(d.last):
        im = d.frame(.35)
        if (not filtered(im) or target_card(im) or (x, y) not in candidates(im)
                or d.has_pending("商队掠夺")):
            break
        d.tap(x, y, .9)
        point = prepare_button(d.last)
        if not point:
            d.report("商队 · 未看到前往掠夺，跳过该车")
            hide_target(d)
            continue
        im = d.frame(.35)
        if not filtered(im) or prepare_button(im) != point or remaining(d.reader, im, False) != before:
            break
        d.tap(*point, 2)
        wait_for(d, duel, "商队 · 未确认对决布阵页，不开战")
        submitted = try_duel(d, before)
        hide_target(d)
        if submitted:
            before -= 1
            if before <= 0:
                break
    hide_target(d)


def run_caravan(d, preview, selected=("我的商队","他人商队")):
    from web_ready import wait_ready

    d.set_execution(not preview)

    def ready(im):
        return back(im) or map_kind(im) or welcome(im) or reward_continue(im) or gift_result(im)

    wait_ready(d.browser, d.frame, ready, d.stop, d.log, retry_network=not preview)
    if preview:
        status = "护送商队" if back(d.last) else "已定位入口" if entrance(d.last) else "当前页未见入口"
        d.report("商队 · 只读预览", status, "不进入、不领奖、不掠夺")
        return
    if welcome(d.last):
        d.tap(*control(d.last, "欢迎"), 2)
        wait_for(d, lambda im: not welcome(im) and ready(im), "商队 · 等待地图超时")
    if prompt := reward_continue(d.last):
        d.tap(*prompt)
        wait_for(d, lambda im: back(im) or map_kind(im), "商队 · 未确认奖励弹窗已关闭")
    daily_entry(d)
    if not back(d.last):
        point = entrance(d.last)
        if not point:
            d.report("商队 · 地图未见商队入口，跳过本轮")
            return
        d.tap(*point, 2)
        if welcome(d.last) and welcome(d.frame(.4)):
            d.report("商队 · 关闭延迟出现的离线收益，再核对入口")
            d.tap(*control(d.last,"欢迎"),2)
            wait_for(d, lambda im: back(im) or map_kind(im), "商队 · 等待离线收益关闭超时")
            if map_kind(d.last) and entrance(d.last)==point and entrance(d.frame(.4))==point:
                d.tap(*point,2)
        wait_for(d, back, "商队 · 未核实护送商队页面")
    if "我的商队" in selected:
        collect(d)
        send_carts(d)
    if "他人商队" in selected:
        loot(d)
    if "同盟商队" in selected:
        from extra_tasks import alliance_carts
        alliance_carts(d)
    im = d.frame(.4)
    if not map_kind(im):
        point = back(im)
        check(point, "商队 · 未确认返回按钮，停止切换")
        d.tap(*point)
        wait_for(d, map_kind, "商队 · 未确认返回地图")
    d.report("商队 · 本轮结束，已返回地图")
