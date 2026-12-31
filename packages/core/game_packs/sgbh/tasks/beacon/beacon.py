"""烽火台 on the calibrated game canvas. All clicks use the current frame."""
import re

import cv2
import numpy as np

from game_packs.sgbh.execution.errors import Pause, check
from infrastructure.sampling import observe
from game_packs.sgbh.vision.visual_controls import match
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.navigation.home_actions import daily_entry, gift_result
from game_packs.sgbh.tasks.report.quest import control, exit_city, game_sample as sample, match_icon, town_button, welcome


ASSIST_COST = 5  # beacon_aid.aid_target also verifies this exact cost before use.
ASSIST_ACTION = "烽火台协助"
QUICK_LEVEL = 15


def locate(im, name, box, minimum=.81):
    found = match(im, sample(name), box, minimum)
    return found.center if found else None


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
    def check_frame(image):
        d.ensure_active()
        return bool(predicate(image))
    result = observe(d.frame, check_frame, initial=d.last, attempts=attempts, interval=.55, matches=1)
    if result.value:
        return result.image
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
        if welcome(d.last) and welcome(d.frame(.4)):
            d.report("烽火台 · 领取延迟出现的离线收益，重新核对地图入口")
            d.tap(*control(d.last, "欢迎"), 2)
            wait_for(d, lambda f: board(f) or on_map(f), "领取离线收益后未确认地图")
            if board(d.last):
                return
            check(map_kind(d.last) == kind and entrance(d.last) == point
                  and entrance(d.frame(.4)) == point and map_kind(d.last) == kind,
                  "离线收益关闭后入口变化，暂不重试")
            d.tap(*point)
            wait_for(d, board, "重新进入后未确认烽火台")
            return
        if wait_for(d, board) is not None:
            return
        # A new overlay can leave both HUD buttons visible. Compare the map too.
        def unchanged(im):
            target = entrance(im)
            return (target and max(abs(a-b) for a,b in zip(target,point)) <= 2 and map_kind(im) == kind and
                    cv2.absdiff(im[120:710,80:396], original[120:710,80:396]).mean() < 12)

        if not unchanged(d.last):
            # A late board transition must not lead to a second entry tap.
            if getattr(d.last, "metadata", None):
                if wait_for(d, board, attempts=5) is not None:
                    return
                from game_packs.sgbh.navigation.town_queue import queue_map
                from game_packs.sgbh.tasks.report.quest import report_map
                current = d.last
                target = entrance(current)
                if target and queue_map(current) == kind and report_map(current):
                    fresh = d.frame(.55)
                    if board(fresh):
                        return
                    if (queue_map(fresh) == kind and report_map(fresh) and entrance(fresh) == target
                            and cv2.absdiff(current[120:710,80:396],fresh[120:710,80:396]).mean() < 12):
                        d.ensure_active()
                        d.report("烽火台 · 地图移动后已重新核实两帧入口，重试导航一次")
                        d.tap(*target)
                        wait_for(d,board,"重新进入后未确认烽火台")
                        return
                from infrastructure.frame_diagnostics import failure
                failure(d.report, "烽火台", d.last, "未确认军情页，地图已变化")
            raise Pause("烽火台入口或地图变化，未重试")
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
    for level in (15, 16):
        score = cv2.matchTemplate(gold, sample(f"level_{level}")[:, :, 0], cv2.TM_CCOEFF_NORMED)
        if score.max() >= .81:
            return level
    box = (6, 62, 41, 31)
    raw = reader.read(im, box, 4)
    if re.fullmatch(r"[1-9][0-9]?", raw) and raw == reader.read(im, box, 5):
        return int(raw)


def quick_button(im, *, assist, disabled=False):
    # Grey buttons retain identical lettering. Check the fill independently
    # from the white glyphs, in the two distinct slots on a 476x846 board.
    x = 188 if assist else 326
    strip = im[780:831, x-58:x+58]
    hsv = cv2.cvtColor(strip[11:39], cv2.COLOR_BGR2HSV)
    bounds = ((88, 105, 140), (115, 255, 255)) if assist else ((32, 105, 125), (86, 255, 255))
    if disabled:
        bounds = ((0, 0, 85), (179, 30, 190))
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


def contest_notice(reader, im):
    # Only the specific tomorrow-scoring notice shown after a claim.
    for x in (247,360):
        if cv2.inRange(im[430:458,x-42:x+42],(145,98,0),(255,215,128)).mean() < 145:
            return
    body = reader.read(im,(158,344,266,74),3)
    if not re.fullmatch(r"明日同盟角逐开启[,，]领取军情可获得积分或奖励[。.]今日领取无法计入[,，]是否领取[?？]",body):
        return
    if (reader.read(im,(200,424,94,40),3) != "确定"
            or reader.read(im,(310,423,99,41),3) != "取消"
            or reader.read(im,(192,492,124,30),3).rstrip("!！") not in ("今日不再提示","今再提示")):
        return
    box = im[501:512,175:186]
    if cv2.inRange(box,(0,0,0),(46,50,62)).mean() > 235:
        return "未勾选"
    if cv2.inRange(box,(0,140,0),(255,255,255)).mean() > 42:
        return "已勾选"


def accept_contest(d):
    from infrastructure.frame_diagnostics import failure
    read = lambda im: contest_notice(d.reader,im)
    result = observe(d.frame,read,attempts=2,initial=d.last)
    if result.value == "未勾选":
        d.report("烽火台 · 明日同盟角逐，勾选今日不再提示")
        d.tap(180,506,.6)
        result = observe(d.frame,read,attempts=3,initial=d.last)
    if result.value != "已勾选":
        failure(d.report,"烽火台",d.last,"角逐提醒或勾选状态未核实，停止确认")
        raise Pause("角逐提醒未核实，不重复点击")
    d.report("烽火台 · 已核实今日不再提示，确定今日领取")
    d.tap(247,443,1)


def level_exit(reader, im):
    """The beacon level summary can cover the board after a successful claim."""
    if getattr(im,"shape",None) != (846,476,3):
        return
    b,g,r = im[350,90]
    if not (b > 100 and b > g > r and r < 80):
        return
    if (reader.read(im,(167,331,148,47),3) == "军情品质"
            and str(reader.read(im,(60,299,245,36),3)).startswith("最大刷新数量")
            and reader.read(im,(135,785,209,47),3) == "点击任意位置退出"):
        return 238,810


def finish_reward(d, *, cleared=None):
    from infrastructure.frame_diagnostics import failure

    def prompt(im):
        point = reward_continue(im)
        if not point and locate(im,"rewards",(64,28,416,325),.74):
            from game_packs.sgbh.tasks.events.campaign_rewards import reward_action
            action = reward_action(d.reader,im)
            if action and action[0] == "点击继续":
                point = action[1]
        return point

    if cleared and getattr(current_rules(),"beacon_contest_claim_today",False):
        im = wait_for(d, lambda image: prompt(image) or contest_notice(d.reader,image))
        if im is not None and not prompt(im):
            accept_contest(d)
            im = wait_for(d,prompt)
    else:
        im = wait_for(d,prompt)
    if im is None:
        # Some claims return directly to the board. Give delayed overlays
        # the full wait, then require two new consistent board observations.
        def gone(image):
            return (board(image) and not go_button(image) and not prompt(image)
                    and cleared(image))
        if cleared and observe(d.frame, gone, attempts=2, interval=.55).value:
            d.report("烽火台 · 已核实领奖标记消失，未见奖励弹窗")
            return
        reason = "未确认获得奖励和点击继续，未重复领取"
        failure(d.report,"烽火台",d.last,reason)
        raise Pause(reason)
    # Flying reward icons cover the tails of nearby markers for over a second.
    d.tap(*prompt(im), 2.3)
    result = wait_for(d, lambda image: board(image) or level_exit(d.reader,image), "领奖后未确认烽火台")
    if not board(result):
        exit_point = observe(d.frame,lambda im: level_exit(d.reader,im),initial=result,attempts=2)
        if exit_point.value:
            d.report("烽火台 · 领奖后出现升级结算，点击退出并复核军情")
            d.tap(*exit_point.value,1)
        wait_for(d,board,"升级结算后未确认烽火台")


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
        finish_reward(d,cleared=lambda im: bool(count) and not claim_all_button(im) and not completed(im))
        wait_for(d, lambda im: board(im) and not claim_all_button(im) and not completed(im),
                 "批量领奖后仍有绿勾，未重复领取")
        return max(1, count)
    point = marks[0]
    d.report("烽火台 · 领取绿勾任务", point)
    d.tap(*point, 1)
    finish_reward(d,cleared=lambda im: not any(near(point,p,17) for p in completed(im)))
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
    pattern = r"(?:0|[1-9][0-9]{0,2})/200"
    other = reader.read(image, box, 5, 175)
    if not re.fullmatch(pattern, raw):
        return None
    # 315 can become 3巧 after thresholding. Never overrule conflicting numbers.
    if other == "/200" or re.fullmatch(r"[0-9]*[\u4e00-\u9fff]+[0-9]*/200", other):
        other = reader.read(image, box, 5)
    if raw != other:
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
    d.report("烽火台 · 协助扣费未核实，不重复协助")
    return False


def try_quick_assist(d, policy, pins, button):
    """Return the remaining budget after submission, or None if not submitted."""
    # Reserve for *all* visible pins, including non-allies. Never run this
    # after a single assist, whose debit might still be missing from the HUD.
    cost = len(pins) * ASSIST_COST
    if not pins or len(pins) > policy.beacon_max_assists:
        d.report("烽火台 · 无法在协助上限内核实整批目标，改为逐项检查")
        return None
    level = board_level(d.reader, d.last)
    if not level or level < QUICK_LEVEL:
        return None
    before = board_stamina(d.reader, d.last)
    if before is None or before - cost < policy.stamina_reserve:
        d.report("烽火台 · 体力不明或整批扣除后不足预留，改为逐项检查")
        return None
    im = d.frame(.8)
    d.ensure_active()
    if (not board(im) or waiting_for_refresh(im) or go_button(im) or completed(im)
            or claim_all_button(im) or board_level(d.reader, im) != level):
        return None
    current = quick_button(im, assist=True)
    fresh = unchecked(im, [])
    if (not current or not near(button, current, 4) or len(fresh) != len(pins)
            or not all(any(near(p, q, 5) for q in fresh) for p in pins)
            or board_stamina(d.reader, im) != before):
        d.report("烽火台 · 一键协助按钮、标记或体力变化，重新检查")
        return None
    d.report(f"烽火台 · {level} 级，一键协助，按 {len(pins)} 个标记预留 {cost} 体力")
    entry = _submit_assist(d, current)
    wait_for(d, lambda f: reward_continue(f) or
             (board(f) and (completed(f) or claim_all_button(f) or not quick_button(f, assist=True))),
             attempts=5)
    if reward_continue(d.last):
        finish_reward(d)
    if not board(d.last) and on_map(d.last):
        enter_board(d, retry=True)
    wait_for(d, board, "一键协助后页面不明，未重复提交")
    if policy.beacon_continue_missions:
        # Debit is informative. A disabled button can independently establish
        # that the batch has closed, even if stamina has already regenerated.
        after = board_stamina(d.reader, d.last)
        if after is not None and 0 < before-after <= cost and (before-after) % ASSIST_COST == 0:
            d.confirm(entry)
            d.report(f"烽火台 · 体力 {before} → {after}，按扣费核对协助 {(before-after)//ASSIST_COST} 项")
        else:
            d.report("烽火台 · 一键协助已点击，扣费未核实，继续检查独立军情")
    else:
        _verify_assist(d, entry, before, cost)
    return before - cost


def assist(d, point, before):
    from game_packs.sgbh.tasks.beacon.beacon_aid import aid_buttons, aid_target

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
    if not current or not near(current, target, 4):
        # An ally can finish while the popup is open. Never look for a
        # replacement spend button. Only resume from a verified bare map.
        from infrastructure.frame_diagnostics import failure
        reason = "协助按钮或体力状态变化，未协助"
        failure(d.report,"烽火台",d.last,reason)
        def map_entry(im):
            if on_map(im) and not aid_buttons(im):
                return map_kind(im), entrance(im)
        if current_rules().beacon_continue_missions and map_entry(d.last) and observe(
                d.frame,map_entry,initial=d.last,attempts=2).value:
            d.report("烽火台 · 已回到地图，本轮不再协助，回塔检查其他军情")
            enter_board(d)
            return None
        raise Pause(reason)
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
    from game_packs.sgbh.tasks.beacon.beacon_missions import Missions
    from game_packs.sgbh.navigation.web_ready import wait_ready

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
    missions = Missions(d, policy)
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
        d.report("烽火台 · 协助待核实，不重复协助")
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
        if marks:
            from game_packs.sgbh.tasks.beacon.beacon_missions import reconcile_pins
            if reconcile_pins(d, marks):
                im = d.last
                check(board(im), "烽火台 · 复核军情时页面变化")
                marks = completed(im)
        button = batch_claim(d, marks) if policy.beacon_quick_actions else None
        if marks or button:
            rechecked = False
            count = claim(d, marks, button)
            claimed += count
            if count:
                d.report(f"烽火台 · 已领取绿勾奖励，本轮累计 {claimed} 项")
            continue
        pending = []
        if ((blocked or quick_sent) and policy.beacon_continue_missions and d.has_pending(ASSIST_ACTION)
                and quick_button(im, assist=True, disabled=True)):
            fresh = d.frame(.6)
            if (board(fresh) and not go_button(fresh) and quick_button(fresh, assist=True, disabled=True)):
                # Retire the duplicate guard without asserting a successful debit.
                d.db.execute("UPDATE actions SET state='closed' WHERE day=? AND kind=? AND state='pending'",
                             (d.day, ASSIST_ACTION))
                d.report("烽火台 · 两次确认一键协助已灰，本批结束，下轮复查新协助")
            im = fresh
            check(board(im), "复核一键协助时离开烽火台")
            if completed(im) or waiting_for_refresh(im) or claim_all_button(im):
                continue
        allow_assist = not blocked and not quick_sent and helped < policy.beacon_max_assists
        if not missions.uncertain and (allow_assist or (policy.beacon_continue_missions and missions.enabled)):
            pending = [p for p in unchecked(im, marks) if not any(near(p, q, 26) for q in visited)]
            if allow_assist and policy.beacon_quick_actions and not quick_checked and not visited and not claim_all_button(im):
                if button := quick_button(im, assist=True):
                    quick_checked = True
                    budget = try_quick_assist(d, policy, pending, button)
                    quick_sent = budget is not None
                    if quick_sent and policy.beacon_continue_missions:
                        # A delayed debit must not release the reserved batch budget.
                        remaining = budget
                    rechecked = False
                    continue  # Re-read even if the confirmation frame changed.
        if not pending:
            if not rechecked:
                # Title and controls can load seconds before the pins. Stop
                # waiting immediately on any actionable mark or refresh timer.
                rechecked = True
                d.frame(1.3)
                if board(d.last) and not visited:
                    wait_for(d, lambda f: (not board(f) or waiting_for_refresh(f) or
                             claim_all_button(f) or completed(f) or unchecked(f)), attempts=6)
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
            if not allow_assist:
                d.report("烽火台 · 跳过重复协助，继续检查其他军情")
                close_detail(d)
                continue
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
            outcome = assist(d, point, value)
            blocked = not outcome
            if outcome is None:
                continue
            helped += 1
            remaining -= ASSIST_COST
        else:
            remaining = missions.try_pin(d, point, remaining)
    else:
        raise Pause("烽火台画面反复变化，已停止本轮检查")
    summary = "已提交一键协助" if quick_sent else f"已点击协助 {helped} 次"
    d.report(f"烽火台 · 本轮领取 {claimed} 项，{summary}，"
             f"军情提交 {missions.sent} 项，跳过 {len(visited)-helped-missions.sent} 项")
