"""烽火台 on the calibrated game canvas. All clicks use the current frame."""
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from daily import Pause, check
from gameplay import current_rules
from home_actions import daily_entry, gift_result
from quest import control, exit_city, match_icon, town_button, welcome


ASSIST_COST = 5  # beacon_aid.aid_target also verifies this exact cost before use.
ASSIST_ACTION = "烽火台协助"
QUICK_LEVEL = 15


@lru_cache(None)
def sample(name):
    data = Path(__file__).with_name("beacon_assets") / (name + ".png")
    return cv2.imdecode(np.fromfile(data, np.uint8), cv2.IMREAD_COLOR)


def locate(im, name, box, minimum=.81):
    x, y, right, bottom = box
    region = im[y:bottom, x:right]
    icon = sample(name)
    h, w = icon.shape[:2]
    if region.shape[0] < h or region.shape[1] < w:
        return None
    # Font edges vary with the backing canvas. Check brightness as well as
    # correlation, since a modal can leave the entire board visible underneath.
    def soften(pixels):
        return cv2.GaussianBlur(pixels, (5, 5), 1)

    scores = cv2.matchTemplate(soften(region), soften(icon), cv2.TM_CCOEFF_NORMED)
    _, score, _, (a, b) = cv2.minMaxLoc(scores)
    if score >= minimum and cv2.absdiff(region[b:b+h, a:a+w], icon).mean() < 38:
        return x + a + w//2, y + b + h//2
    return None


def entrance(im):
    point = locate(im, "tower", (0, 160, 95, 759))
    if point:
        x, y = point
        if locate(im, "tower_name", (max(0, x-26), y+10, x+34, y+39), .76):
            return point
    return None


def board_back(im):
    if locate(im, "title", (155, 0, 322, 55)):
        return locate(im, "back", (8, 750, 140, 846))


def board(im):
    return board_back(im) is not None


def map_kind(im):
    if town_button(im):
        return "城外"
    if exit_city(im):
        return "城内"


def on_map(im):
    return bool(entrance(im) and map_kind(im))


def waiting_for_refresh(im):
    # A cleared board shows a refresh timer above a paid offer.
    return locate(im, "refresh", (85, 343, 300, 495), .85) is not None


def reward_continue(im):
    if locate(im, "rewards", (85, 50, 392, 284), .75):
        return locate(im, "continue", (145, 685, 333, 846), .77)
    return None


def peaks(im, name, minimum):
    icon = sample(name)
    h, w = icon.shape[:2]
    top = 120
    scores = cv2.matchTemplate(im[top:757], icon, cv2.TM_CCOEFF_NORMED)
    maxima = cv2.dilate(scores, np.ones((19, 19), np.uint8))
    for y, x in zip(*np.where((scores >= minimum) & (scores == maxima))):
        yield int(x) + w//2, top + int(y) + h//2


def completed(im):
    """Click the marker body down and left of the check, never the badge."""
    found = []
    for x, y in peaks(im, "check", .79):
        if x < 31 or y > 724:
            continue
        badge = im[y-8:y+9, x-8:x+9]
        green = cv2.inRange(badge, (0, 112, 0), (110, 255, 110))
        if cv2.countNonZero(green) >= 32 and (badge.min(axis=2) > 213).sum() >= 42:
            found.append((x-16, y+20))
    return found


def near(a, b, radius=17):
    return abs(a[0]-b[0]) <= radius and abs(a[1]-b[1]) <= radius


def _marker_centers(im):
    """Locate pins on the calibrated canvas, without inferring a task type."""
    for name, threshold, color in (
            ("portrait_tip", .65, (255, 247, 219)),
            ("blue_tip", .77, (240, 183, 112)),
            ("purple_tip", .77, (242, 116, 192))):
        for x, y in peaks(im, name, threshold):
            if not 20 <= x <= 456 or y < 162:
                continue
            tip = im[y-3:y+1, x-2:x+3].mean(axis=(0, 1))
            if np.max(np.abs(tip-color)) > 20:
                continue
            yield x, y-30

    # The three gold shields share a white symbol and a tapered gold base.
    gold = cv2.inRange(im, (0,100,150), (140,238,255))
    for x,y,w,h,_ in cv2.connectedComponentsWithStats(gold)[2][1:]:
        if not (35 <= w <= 40 and 52 <= h <= 59 and 120 <= y <= 698):
            continue
        face = im[y+8:y+34, x+4:x+w-4]
        tail = gold[y+h-15:y+h, x:x+w]
        if (np.count_nonzero(face.min(axis=2) > 220) >= 150
                and 19 <= np.count_nonzero(tail[0]) <= 28
                and 2 <= np.count_nonzero(tail[-3]) <= 8
                and cv2.countNonZero(tail[:,w//2-1:w//2+2]) >= 35):
            yield int(x+w//2), int(y+21)

    # Another ally's name can obscure a grey portrait's tail. Require its
    # pale-blue square frame, both gold side rails and a shaded grey interior.
    blue = cv2.inRange(im, (204,181,153), (255,252,230))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(blue)[2][1:]:
        if not (43 <= w <= 49 and 43 <= h <= 53 and 120 <= y <= 698 and 260 <= area <= 590):
            continue
        frame = blue[y:y+h, x+6:x+w-6]
        rim = gold[y+7:y+38, x:x+w]
        face = im[y+10:y+36, x+10:x+w-10]
        if (min(cv2.countNonZero(frame[:4]), cv2.countNonZero(frame[41:48])) >= 40
                and min(cv2.countNonZero(rim[:,:6]), cv2.countNonZero(rim[:,-6:])) >= 36
                and np.mean(np.ptp(face, axis=2) < 32) > .95 and face.std() > 12):
            yield int(x+w//2), int(y+22)


def unchecked(im, taken=None):
    if taken is None:
        taken = completed(im)
    pending = []
    for point in _marker_centers(im):
        if not any(near(point, p) for p in taken + pending):
            pending.append(point)
    return pending


def go_button(im):
    return locate(im, "go", (0, 103, 476, 743), .83)


def ally_detail(im):
    return locate(im, "ally", (65, 560, 269, 699), .82) is not None


def wait_for(d, predicate, message=None, attempts=9):
    for attempt in range(attempts):
        if attempt:
            d.frame(.55)
        d.ensure_active()
        if predicate(d.last):
            return d.last
    if message is not None:
        raise Pause(message)


def enter_board(d, *, retry=False):
    if board(d.last):
        return
    original = d.last
    point = entrance(original)
    kind = map_kind(original) if retry else None
    check(point and (not retry or kind), "未确认烽火台入口，停止点击")
    d.report("烽火台 · 点击地图左侧入口")
    d.tap(*point)
    if retry:
        if wait_for(d, board) is not None:
            return
        # A new overlay can leave both HUD buttons visible. Compare the map too.
        def unchanged(im):
            return (entrance(im) == point and map_kind(im) == kind and
                    cv2.absdiff(im[120:710,80:396], original[120:710,80:396]).mean() < 12)

        check(unchanged(d.last), "烽火台入口或地图变化，未重试")
        current = d.frame(.55)
        d.ensure_active()
        if board(current):
            return
        check(unchanged(current), "烽火台入口或地图变化，未重试")
        d.report("烽火台 · 连续两帧仍在原地图，重试入口一次")
        d.tap(*point)
    wait_for(d, board, "未确认进入烽火台")


def leave_board(d):
    """Hand off only after the map is visible again. Never retry a back click."""
    im = d.frame()
    if on_map(im):
        return
    back = board_back(im)
    check(back, "未确认烽火台返回按钮，停止切换")
    d.tap(*back)
    wait_for(d, on_map, "离开烽火台后未确认地图，停止切换")


def board_level(reader, im):
    # The gold digits are only 11 pixels high. Native OCR sometimes drops
    # both digits of 15. Keep this crop clear of the progress fraction.
    gold = cv2.inRange(im[69:90, 12:41], (0, 155, 190), (150, 255, 255))
    if cv2.countNonZero(gold) < 30:
        return None
    score = cv2.matchTemplate(gold, sample("level_15")[:, :, 0], cv2.TM_CCOEFF_NORMED)
    if score.max() >= .81:
        return 15
    box = (6, 62, 41, 31)
    raw = reader.read(im, box, 4)
    if re.fullmatch(r"[1-9][0-9]?", raw) and raw == reader.read(im, box, 5):
        return int(raw)


def quick_button(im, *, assist):
    # Grey buttons retain identical lettering. Check the fill independently
    # from the white glyphs, in the two distinct slots on a 476x846 board.
    x = 188 if assist else 326
    strip = im[780:831, x-58:x+58]
    hsv = cv2.cvtColor(strip[11:39], cv2.COLOR_BGR2HSV)
    bounds = ((88, 105, 140), (115, 255, 255)) if assist else ((32, 105, 125), (86, 255, 255))
    if cv2.countNonZero(cv2.inRange(hsv, *bounds)) < 1450:
        return None
    white = cv2.inRange(strip, (205, 205, 205), (255, 255, 255))
    white = cv2.GaussianBlur(white, (3, 3), .8)

    def match(name):
        label = sample(name)[:, :, 0]
        matches = []
        for scale in (1., .95, 1.05):
            glyphs = cv2.resize(label, None, fx=scale, fy=scale)
            glyphs = cv2.GaussianBlur(glyphs, (3, 3), .8)
            scores = cv2.matchTemplate(white, glyphs, cv2.TM_CCOEFF_NORMED)
            _, score, _, (a, b) = cv2.minMaxLoc(scores)
            matches.append((score, (x-58+a+glyphs.shape[1]//2, 780+b+glyphs.shape[0]//2)))
        return max(matches)

    # Both start with 一键. Require a clear win over the other label.
    expected, other = ("assist_text", "claim_text") if assist else ("claim_text", "assist_text")
    score, point = match(expected)
    if score >= .78 and score > match(other)[0] + .05:
        return point


def claim_all_button(im):
    if point := quick_button(im, assist=False):
        return point
    # Same label appears on the disabled grey button. Require its green fill too.
    point = locate(im, "claim_all", (250, 767, 410, 845), .78)
    if point:
        x, y = point
        if cv2.countNonZero(cv2.inRange(im[y-14:y+14, x-50:x+50],
                                        (0, 120, 0), (110, 255, 156))) > 900:
            return point


def finish_reward(d):
    im = wait_for(d, reward_continue, "未确认获得奖励和点击继续，未重复领取")
    # Flying reward icons cover the tails of nearby markers for over a second.
    d.tap(*reward_continue(im), 2.3)
    wait_for(d, board, "领奖后未确认烽火台")


def batch_claim(d, marks):
    button = claim_all_button(d.last)
    if not button:
        return None
    level = board_level(d.reader, d.last)
    if level is not None:
        return button if level >= QUICK_LEVEL else None
    # Older green button artwork was already usable with multiple checks.
    if len(marks) > 1 and not quick_button(d.last, assist=False):
        return button


def claim(d, marks, button):
    if button:
        im = d.frame(.5)
        if not board(im) or go_button(im) or waiting_for_refresh(im):
            return 0
        fresh = completed(im)
        current = batch_claim(d, fresh)
        if not current or not near(current, button, 4):
            return 0
        count = len(fresh)
        d.report("烽火台 · 一键领取，当前识别到绿勾", count, "项")
        d.tap(*current, 1)
        finish_reward(d)
        wait_for(d, lambda im: board(im) and not claim_all_button(im) and not completed(im),
                 "批量领奖后仍有绿勾，未重复领取")
        return max(1, count)
    point = marks[0]
    d.report("烽火台 · 领取绿勾任务", point)
    d.tap(*point, 1)
    finish_reward(d)
    wait_for(d, lambda im: board(im) and not any(near(point, p, 8) for p in completed(im)),
             "领取后未确认绿勾消失，停止重复点击")
    return 1


def close_detail(d):
    # Empty strip below the title, above all pins and outside the counters.
    d.tap(237, 70, 1)
    check(board(d.last) and not go_button(d.last), "未能收起任务详情")


def board_stamina(reader, image):
    """Check the wheat counter on a confirmed board. Stored stamina may exceed 200."""
    wheat = sample("aid_buttons")[21:33, 183:199]
    if not match_icon(image[:46, :44], wheat, .70, (1.4, 1.5, 1.6)):
        return None
    # Leave a thin margin around the digits so "510" survives both OCR passes.
    box = (41, 10, 68, 27)
    raw = reader.read(image, box, 4)
    if (not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})/200", raw)
            or raw != reader.read(image, box, 5, 175)):
        return None
    return int(raw.split("/")[0])


def _submit_assist(d, button):
    # Single and bulk assists can spend on the same target. Record either
    # before clicking so an interruption cannot switch to the other route.
    d.ensure_active()
    entry = d.record(ASSIST_ACTION)
    d.tap(*button, 2)
    return entry


def _verify_assist(d, entry, before, max_cost):
    after = board_stamina(d.reader, d.last)
    if after is None or after == before:
        # The board can reappear before the stamina balance updates.
        check(board(d.frame(1.3)), "协助后未确认烽火台，扣费待核实")
        after = board_stamina(d.reader, d.last)
    if after is not None and 0 < before - after <= max_cost and (before - after) % ASSIST_COST == 0:
        d.confirm(entry)
        d.report(f"烽火台 · 体力 {before} → {after}，按扣费核对协助 {(before-after)//ASSIST_COST} 项")
        return True
    d.report("烽火台 · 协助扣费未核实，今日只复查奖励，不重复协助")
    return False


def try_quick_assist(d, policy, pins, button):
    """One irreversible click at most. The handshake counter is incoming aid."""
    # Reserve for *all* visible pins, including non-allies. Never run this
    # after a single assist, whose debit might still be missing from the HUD.
    cost = len(pins) * ASSIST_COST
    if not pins or len(pins) > policy.beacon_max_assists:
        d.report("烽火台 · 无法在协助上限内核实整批目标，改为逐项检查")
        return False
    level = board_level(d.reader, d.last)
    if not level or level < QUICK_LEVEL:
        return False
    before = board_stamina(d.reader, d.last)
    if before is None or before - cost < policy.stamina_reserve:
        d.report("烽火台 · 体力不明或整批扣除后不足预留，改为逐项检查")
        return False
    im = d.frame(.8)
    d.ensure_active()
    if (not board(im) or waiting_for_refresh(im) or go_button(im) or completed(im)
            or claim_all_button(im) or board_level(d.reader, im) != level):
        return False
    current = quick_button(im, assist=True)
    fresh = unchecked(im, [])
    if (not current or not near(button, current, 4) or len(fresh) != len(pins)
            or not all(any(near(p, q, 5) for q in fresh) for p in pins)
            or board_stamina(d.reader, im) != before):
        d.report("烽火台 · 一键协助按钮、标记或体力变化，重新检查")
        return False
    d.report(f"烽火台 · {level} 级，一键协助，按 {len(pins)} 个标记预留 {cost} 体力")
    entry = _submit_assist(d, current)
    wait_for(d, lambda f: reward_continue(f) or
             (board(f) and (completed(f) or claim_all_button(f) or not quick_button(f, assist=True))),
             attempts=5)
    if reward_continue(d.last):
        finish_reward(d)
    wait_for(d, board, "一键协助后页面不明，未重复提交")
    _verify_assist(d, entry, before, cost)
    return True


def assist(d, point, before):
    from beacon_aid import aid_buttons, aid_target

    action = go_button(d.last)
    check(action and near(point, action, 32) and ally_detail(d.last),
          "未确认所选任务的前往按钮或协助盟友说明")
    d.report("烽火台 · 已确认协助盟友，点击前往")
    d.tap(*action, 2)
    wait_for(d, aid_buttons, "未确认军队援助和协助盟友两个按钮")
    target = aid_target(d.last)
    check(target, "体力不足或未确认金色体力图标和白色消耗数字，未协助")
    # Confirm on a fresh frame. Never retry this stamina-consuming input.
    current = aid_target(d.frame(.4))
    check(current and near(current, target, 4), "协助按钮或体力状态变化，未协助")
    d.report("烽火台 · 体力图标和白色数字已确认，点击绿色协助盟友")
    entry = _submit_assist(d, current)
    wait_for(d, lambda im: reward_continue(im) or board(im) or
             (not aid_buttons(im) and entrance(im)), "已点击协助，结果无法确认，不重复提交")
    if prompt := reward_continue(d.last):
        d.tap(*prompt)
        wait_for(d, lambda im: board(im) or entrance(im), "协助领奖后未确认返回")
    enter_board(d)
    return _verify_assist(d, entry, before, ASSIST_COST)


def run_beacon(d, preview):
    """Run one board, prioritizing completed tasks after every transition."""
    from web_ready import wait_ready

    policy = current_rules()

    def ready(im):
        return board(im) or on_map(im) or welcome(im) or reward_continue(im) or gift_result(im)

    d.set_execution(not preview)
    wait_ready(d.browser, d.frame, ready, d.stop, d.log, retry_network=not preview)
    if preview:
        if board(d.last) and waiting_for_refresh(d.last):
            d.report("烽火台 · 当前任务已清空，等待下次刷新")
        elif board(d.last):
            d.report("烽火台 · 只读预览，绿勾", len(completed(d.last)),
                     "个，待查看", len(unchecked(d.last)), "个")
        elif welcome(d.last) or reward_continue(d.last) or gift_result(d.last):
            d.report("烽火台 · 预览发现奖励弹窗，未点击")
        else:
            d.report("烽火台 · 已定位入口，预览不进入、不领取、不消耗体力")
        return
    if welcome(d.last):
        d.report("烽火台 · 领取欢迎回家的离线收益")
        d.tap(*control(d.last, "欢迎"), 2)
        wait_for(d, lambda im: not welcome(im) and ready(im), "领取后未看到地图")
    if prompt := reward_continue(d.last):
        d.tap(*prompt)
        wait_for(d, lambda im: board(im) or entrance(im), "未确认奖励弹窗关闭")
    daily_entry(d)
    enter_board(d, retry=True)
    # On entry the pins and the enabled claim button can precede the badges.
    if (policy.beacon_quick_actions and not completed(d.last) and claim_all_button(d.last)
            and not quick_button(d.last, assist=False)):
        wait_for(d, lambda im: board(im) and completed(im), attempts=5)
    if go_button(d.last):
        close_detail(d)
    claimed = helped = 0
    blocked = d.has_pending(ASSIST_ACTION)
    if blocked:
        d.report("烽火台 · 今日有协助扣费待核实，只复查奖励，不重复协助")
    quick_sent = quick_checked = False
    remaining = None
    rechecked = False
    visited = []
    for _ in range(60):
        d.ensure_active()
        im = d.last
        check(board(im), "烽火台画面已变化，停止点击")
        if waiting_for_refresh(im):
            d.report("烽火台 · 当前任务已清空，等待下次刷新")
            break
        marks = completed(im)
        button = batch_claim(d, marks) if policy.beacon_quick_actions else None
        if marks or button:
            rechecked = False
            claimed += claim(d, marks, button)
            continue
        pending = []
        if not blocked and not quick_sent and helped < policy.beacon_max_assists:
            pending = [p for p in unchecked(im, marks) if not any(near(p, q, 26) for q in visited)]
            if policy.beacon_quick_actions and not quick_checked and not visited and not claim_all_button(im):
                if button := quick_button(im, assist=True):
                    quick_checked = True
                    quick_sent = try_quick_assist(d, policy, pending, button)
                    rechecked = False
                    continue  # Re-read even if the confirmation frame changed.
        if not pending:
            if not rechecked:
                # Do not conclude the board is clear on a single animation frame.
                rechecked = True
                d.frame(1.3)
                continue
            if helped >= policy.beacon_max_assists:
                d.report("烽火台 · 已达本轮协助上限", policy.beacon_max_assists)
            break
        rechecked = False
        point = pending[0]
        d.report("烽火台 · 查看未勾选任务", point)
        d.tap(*point, 1.2)
        if reward_continue(d.last):
            finish_reward(d)
            claimed += 1
            continue
        check(board(d.last), "查看任务后离开烽火台，停止点击")
        visited.append(point)
        if ally_detail(d.last) and go_button(d.last):
            value = board_stamina(d.reader, d.last)
            if value is None:
                d.report("烽火台 · 无法核实体力余额，跳过协助")
                close_detail(d)
                continue
            # A just-completed assist may not yet be reflected in the board counter.
            remaining = value if remaining is None else min(remaining, value)
            if remaining - ASSIST_COST < policy.stamina_reserve:
                d.report(f"烽火台 · 体力按 {remaining} 计算，扣 {ASSIST_COST} 后不足"
                         f"保留量 {policy.stamina_reserve}，跳过协助")
                close_detail(d)
                continue
            blocked = not assist(d, point, value)
            helped += 1
            remaining -= ASSIST_COST
        else:
            d.report("烽火台 · 未同时出现前往和协助盟友，跳过此项")
            if go_button(d.last):
                close_detail(d)
    else:
        raise Pause("烽火台画面反复变化，已停止本轮检查")
    summary = "已提交一键协助" if quick_sent else f"已点击协助 {helped} 次"
    d.report(f"烽火台 · 本轮领取 {claimed} 项，{summary}，"
             f"跳过 {len(visited)-helped} 项")
