"""Selected caravan tabs on the visible web canvas. No shop or share actions."""
import re

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import locate, map_kind, reward_continue, wait_for
from game_packs.sgbh.tasks.caravan.caravan_levels import levels, qualifies
from game_packs.sgbh.execution.errors import Pause, check
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import CARAVAN_QUALITIES, LOOT_ORDER, current_rules
from game_packs.sgbh.navigation.home_actions import daily_entry, gift_result
from game_packs.sgbh.tasks.report.quest import control, welcome


def entrance(im):
    from game_packs.sgbh.tasks.report.quest import game_sample
    if not map_kind(im):
        return None
    if point := locate(im, "cart_entry", (0, 160, 79, 740), .78):
        return point
    # The countdown replaces 商队. Match the exposed cart and wheel.
    tile = game_sample("cart_entry")[:24]
    area = im[160:720,:74]
    _,score,_,(x,y) = cv2.minMaxLoc(cv2.matchTemplate(area,tile,cv2.TM_CCOEFF_NORMED))
    if score >= .89 and cv2.absdiff(area[y:y+24,x:x+tile.shape[1]],tile).mean() < 27:
        return x+tile.shape[1]//2, y+180


def stable_entrance(d):
    for _ in range(5):
        point = entrance(d.last)
        current = entrance(d.frame(.4))
        if point and current and max(abs(a-b) for a,b in zip(point,current)) <= 3:
            return current
    raise Pause("商队入口未稳定，未点击")


def back(im):
    # 同盟商队 replaces 护送商队 in the header. Check the shared suffix
    # together with the selected right tab and the bottom back arrow.
    if (locate(im, "cart_title", (160, 0, 320, 56), .76)
            or alliance_selected(im)):
        return locate(im, "back", (8, 750, 140, 846))


def alliance_selected(im):
    from game_packs.sgbh.tasks.report.quest import game_sample
    left, middle, right = [im[724:751,x:x+78].mean() for x in (55,194,330)]
    if right > max(left, middle) + 10:
        suffix = game_sample("cart_title")[:,46:]
        return cv2.matchTemplate(im[:56,225:310],suffix,cv2.TM_CCOEFF_NORMED).max() >= .72
    return False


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


def _counter_votes(reader, im, votes, box, scales):
    # Only called after the tab and the fixed counter label have been matched.
    if len(votes) < 2 and getattr(im, "source_pixels", im).shape[1] < 476:
        for scale in scales:
            raw = reader.read(im, box, scale)
            # The narrow crop can retain the separator immediately before the count.
            match = re.fullmatch(r"[:：,，]?([0-9])", raw)
            if match:
                votes.append(int(match[1]))
    if len(votes) >= 2 and len(set(votes)) == 1:
        return votes[0]


def remaining(reader, im, mine):
    if not active(im, mine):
        return None
    votes = []
    for box, scale in (((9, 54, 155, 32), 4), ((9, 54, 155, 32), 5),
                       ((101, 55, 59, 30), 3), ((9, 54, 155, 32), 3)):
        match = re.search(r"次数[:,，]?([0-9])$", reader.read(im, box, scale))
        if match:
            votes.append(int(match[1]))
    return _counter_votes(reader, im, votes, (123,52,36,34), (3,4,5))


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
                # A named player has an avatar just above the horse. Other
                # carts can be inspected through the carriage itself.
                found.append((not named, x, y-20 if named else y))
    return [(x, y) for _, x, y in sorted(found)]


def dispatch_close(im):
    box = (378, 185, 444, 250)
    for key, minimum in (("cart_close", .76), ("cart_close_beige", .86), ("cart_close_gold", .86)):
        if point := locate(im, key, box, minimum):
            return point
    # New quality colours can change the background without changing the X.
    from game_packs.sgbh.tasks.report.quest import game_sample, match_icon
    x, y, right, bottom = box
    area = cv2.cvtColor(im[y:bottom,x:right], cv2.COLOR_BGR2GRAY)
    shape = cv2.cvtColor(game_sample("cart_close_beige"), cv2.COLOR_BGR2GRAY)
    if point := match_icon(area, shape, .92, (1,)):
        return x + point[0], y + point[1]


def dispatch_dialog(im):
    if (dispatch_close(im)
            and locate(im, "cart_escort", (146, 500, 275, 560), .74)):
        return locate(im, "cart_send", (115, 621, 365, 717), .83)


def empty_slots(im):
    """Each unlocked, unused lane has its own plus. Ignore locks and moving horses."""
    if not active(im, True):
        return ()
    # The outer lanes can be shifted inward by the road layout. Keep the
    # entire plus template inside the search area, including its background.
    from game_packs.sgbh.tasks.report.quest import game_sample
    from game_packs.sgbh.vision.visual_controls import match
    template = game_sample("cart_empty")
    slots = []
    for x in (137, 209, 281, 353):
        box = (x-48, 315, x+48, 416)
        found = match(im, template, box, .83) or match(im, template, box, .92, grayscale=True)
        if found:
            slots.append(found.center)
    return tuple(slots)


def cart_quality(reader, im):
    # Only the title next to the refresh arrow identifies this carriage.
    # Decorations around the title sometimes become punctuation in OCR.
    # Prefer the distinctive colour and lettering together, even when OCR
    # misreads a title as another valid quality.
    for quality, key, minimum in (("史诗", "cart_epic_title", .9),
                                  ("精英", "cart_elite_title", .91),
                                  ("优良", "cart_good_title", .91)):
        if locate(im, key, (170, 289, 312, 348), minimum):
            return quality
    text = reader.read(im, (176, 300, 124, 37), 4)
    names = re.findall(r"(..)马车", text.replace("精良马车", "精英马车"))
    if len(names) == 1 and names[0] in CARAVAN_QUALITIES:
        return names[0]
    hsv = cv2.cvtColor(im[300:337,176:300],cv2.COLOR_BGR2HSV)
    if len(names) <= 1 and cv2.countNonZero(cv2.inRange(hsv,(35,70,80),(88,255,255))) > 1200:
        if re.findall(r"(..)马车",reader.read(im,(176,300,124,37),5)) == ["优良"]:
            return "优良"


def escort_slots(im):
    # Each occupied slot contains a portrait with a dark outline and white level text.
    result = []
    for x in (62, 134, 205, 277, 348):
        tile = im[550:616, x:x+65].min(axis=2)
        if np.mean(tile < 70) >= .08 and np.mean(tile > 200) >= .005:
            result.append(x)
    return tuple(result)


UNVERIFIED_CART = object()


def _inspect_cart(d, point):
    d.tap(*point)
    wait_for(d, dispatch_dialog, "商队 · 未核实护送阵容和出发按钮")
    button = dispatch_dialog(d.last)
    quality = cart_quality(d.reader, d.last)
    slots = escort_slots(d.last)
    current = d.frame(.45)
    if not quality or dispatch_dialog(current) != button or cart_quality(d.reader, current) != quality:
        failure(d.report, "我的商队", current, "未确认两帧马车品质与出发按钮一致")
        return UNVERIFIED_CART
    minimum = current_rules().caravan_min_escorts[quality]
    if slots != escort_slots(current) or len(slots) < minimum:
        if slots == escort_slots(current):
            d.report(f"我的商队 · {quality}马车护送阵容 {len(slots)}/{minimum}，人数不足，条件不满足")
        else:
            d.report("我的商队 · 护送阵容不稳定，待核实")
            return UNVERIFIED_CART
        return None
    labels = "".join(t for t, x, y in d.reader.labels(current) if y > 615)
    if re.search("元宝|购买|充值|消耗|不足|支付|[¥￥]", labels):
        d.report("我的商队 · 检测到付费或不足提示，跳过此车")
        return None
    return quality, button


def _close_cart(d):
    close = dispatch_close(d.last)
    check(close and dispatch_dialog(d.last), "商队 · 发车页变化，停止点击")
    d.tap(*close)
    wait_for(d, lambda im: active(im, True), "商队 · 未确认退出发车页")


def _choose_cart(d, before, slots):
    """Leave only the best verified carriage open. Ties follow lane order."""
    order = current_rules().caravan_quality_order
    best = None
    unverified = []
    for index,point in enumerate(slots,1):
        if empty_slots(d.frame(.35)) != slots or remaining(d.reader, d.last, True) != before:
            d.report("商队 · 空位或贸易次数变化，下轮重查")
            return None
        d.report(f"我的商队 · 检查空位 {index}/{len(slots)}")
        candidate = _inspect_cart(d, point)
        if candidate is UNVERIFIED_CART:
            unverified.append(index)
        elif candidate:
            quality, button = candidate
            d.report("我的商队 · 可发车", quality + "马车")
            if best is None or order.index(quality) < order.index(best[1]):
                best = point, quality
                if point == slots[-1] and not unverified:
                    d.report(f"我的商队 · 全部空位已检查，选择第{index}个空位的{quality}马车")
                    return quality, button

        _close_cart(d)

    if unverified:
        d.report(f"我的商队 · 空位 {', '.join(map(str, unverified))} 尚未核实，无法确认最高品质，本轮暂不发车，下轮重查")
        return None

    if best:
        point, quality = best
        if empty_slots(d.frame(.35)) == slots and remaining(d.reader, d.last, True) == before:
            candidate = _inspect_cart(d, point)
            if candidate and candidate is not UNVERIFIED_CART and candidate[0] == quality:
                d.report(f"我的商队 · 全部空位已检查，复核第{slots.index(point)+1}个空位的{quality}马车通过")
                return candidate
            _close_cart(d)
        d.report("我的商队 · 复核时车位、次数或品质变化，下轮重查")
    return None


def send_carts(d):
    kind = "商队护送"
    if d.has_pending(kind):
        d.report("商队 · 上次发车结果待核实，跳过护送")
        return
    for _ in range(4):
        before = remaining(d.reader, d.last, True)
        if not before:
            if before == 0:
                d.report("商队 · 今日贸易次数已用完")
            else:
                failure(d.report, "我的商队", d.last, "未读清剩余贸易次数")
            break
        slots = empty_slots(d.last)
        if not slots:
            d.report(f"我的商队 · 剩余贸易次数 {before}，未发现可发车空位，下轮复查")
            break
        chosen = _choose_cart(d, before, slots)
        if not chosen:
            break
        quality, button = chosen
        d.ensure_active()
        entry = d.record(kind)
        d.tap(*button, 2)
        wait_for(d, lambda im: active(im, True), "商队 · 未确认发车结果，保留记录不重发")
        if remaining(d.reader, d.last, True) != before-1:
            d.report("商队 · 贸易次数变化不明，保留记录不重发")
            break
        d.confirm(entry)
        d.report(f"我的商队 · {quality}马车已发车，剩余贸易次数", before-1)


def duel(im):
    from game_packs.sgbh.tasks.report.main_task import icon
    # Identical swords can both match the left side on the same frame.
    left, right = icon(im[:64, :100], "left"), icon(im[:64, 376:], "right")
    if not (left and right and left[0] < 90 and right[0] > 10
            and max(left[1], right[1]) < 50 and abs(left[1]-right[1]) < 6):
        return None
    start = icon(im[755:, 260:425], "start")
    cancel = icon(im[755:, :120], "back")
    if start and cancel:
        return left, (376+right[0], right[1]), (260+start[0], 755+start[1]), (cancel[0], 755+cancel[1])


def same_escort(card, world, button):
    """The same five portraits are smaller on the floating world card."""
    x, y = button
    for i in range(5):
        left = 44 + round(79.3 * i)
        face = card[581:618, left+10:left+61]
        if face.std() < 10:
            return False
        # Compare the interior of each portrait, excluding badges and stars.
        tile = cv2.resize(face, (38, 28), interpolation=cv2.INTER_AREA)
        u = x - 212 + round(59.5 * i)
        area = world[y-203:y-162, u-5:u+44]
        if area.shape[:2] != (41, 49) or cv2.matchTemplate(
                area, tile, cv2.TM_CCOEFF_NORMED).max() < .72:
            return False
    return True


def _record_loot(d, before):
    entry = d.record("商队掠夺")
    d.db.execute("INSERT INTO caravan_loot_counts VALUES(?,?,?)", (entry, d.day, before))
    return entry


def _verify_loot(d, entry, before):
    if (remaining(d.reader, d.last, False) == before - 1
            and remaining(d.reader, d.frame(.5), False) == before - 1):
        d.confirm(entry)
        d.report(f"商队 · 已核实掠夺次数 {before} → {before-1}")
    else:
        d.report("商队 · 次数变化未确认，保留记录不重复掠夺")


def result_back(reader, im):
    # Some fonts turn 位置 into 位首. Require both the blue control and its text.
    blue = cv2.inRange(im[672:722, 206:333], (150, 100, 0), (255, 219, 119))
    if (cv2.countNonZero(blue) > 2400
            and sum(reader.read(im, (221,674,98,48),s) == "返回" for s in (3,4,5)) >= 2
            and sum(bool(re.fullmatch("点击任意位[置首]退出", reader.read(im,(120,792,236,54),s)))
                    for s in (3,4,5)) >= 2):
        return 270, 696


def settle(d, entry, before):
    for _ in range(55):
        im = d.last
        if active(im, False):
            break
        if point := result_back(d.reader, im):
            if result_back(d.reader, d.frame(.4)) == point:
                victory = all(locate(frame,"campaign_victory",(230,60,476,260),.78)
                              for frame in (im,d.last))
                d.report("商队 · 已核实战斗胜利结算，点击返回" if victory else "商队 · 已核实战斗结算，点击返回")
                d.tap(*point, 2)
                break
            continue
        if map_kind(im) and not world_cart(im) and entrance(im):
            if map_kind(d.frame(.6)) and entrance(d.last) and not world_cart(d.last):
                break
            continue
        if prompt := reward_continue(im):
            d.tap(*prompt, 2)
            break
        if (d.reader.read(im, (128, 770, 225, 65)) == "点击任意位置退出"
                and re.search("掠夺|抢夺|对决|战斗胜利|战斗失败", d.reader.read(im, (0, 200, 476, 480)))):
            d.tap(238, 803, 2)
            break
        d.frame(1.5)
    wait_for(d, lambda im: back(im) or (map_kind(im) and entrance(im)))
    if not back(d.last) and map_kind(d.last) and entrance(d.last):
        _enter_caravan(d, stable_entrance(d), after_battle=True)
    if back(d.last):
        select_tab(d, False)
    wait_for(d, lambda im: active(im, False), "商队 · 掠夺结果不明，保留记录不重复提交")
    _verify_loot(d, entry, before)


def try_duel(d, before, own, enemy, card):
    if not qualifies(own, enemy) or not before or d.has_pending("商队掠夺"):
        return False
    entry = None
    point = world_cart(d.last)
    if point:
        if (not same_escort(card, d.last, point) or world_cart(d.frame(.55)) != point
                or not same_escort(card, d.last, point)):
            d.report("他人商队 · 城外护卫或掠夺按钮变化，未点击")
            return False
        # The red button may itself submit. Keep a single record through
        # the optional formation screen, including on interrupted transitions.
        d.ensure_active()
        entry = _record_loot(d, before)
        d.report("他人商队 · 已复核城外五名护卫，点击掠夺")
        d.tap(*point, 2)
        wait_for(d, lambda im: duel(im) or active(im, False) or reward_continue(im), attempts=6)
    controls = duel(d.last)
    if controls:
        check(duel(d.frame(.55)) == controls, "商队 · 布阵页变化，未点击开战")
        d.ensure_active()
        if entry is None:
            entry = _record_loot(d, before)
        d.report("他人商队 · 总等级符合条件，按当前阵容开始战斗")
        d.tap(*controls[2], 3)
    if entry is None:
        return False
    settle(d, entry, before)
    return True


def world_cart(im):
    # Some versions of 前往掠夺 only show the enemy's power on the world map.
    label = locate(im, "cart_world_label", (90, 30, 318, 510))
    if label and map_kind(im) == "城外":
        x, y = label
        return locate(im, "cart_world_loot", (x+35, y+220, x+190, y+317))


def _enter_caravan(d, point, *, dismiss_card=False, after_battle=False):
    d.tap(*point, 2)
    if after_battle:
        # The burning cart animation can absorb the first tap even when the
        # target card is gone. Retry navigation only, never the loot action.
        if wait_for(d, lambda im: back(im) or welcome(im), attempts=5) is None:
            def same_map(im):
                return not world_cart(im) and not reward_continue(im) and entrance(im) == point
            if same_map(d.last) and same_map(d.frame(.5)):
                d.report("商队 · 结算后仍在原地图，重新进入商队核对剩余次数")
                d.tap(*point, 2)
    # On some maps the first click outside the carriage only dismisses it.
    elif (dismiss_card and not world_cart(d.last) and entrance(d.last) == point
            and entrance(d.frame(.5)) == point and not world_cart(d.last)):
        d.tap(*point, 2)
    wait_for(d, lambda im: back(im) or welcome(im), "商队 · 未核实护送商队页面")
    if welcome(d.last):
        reward = control(d.last, "欢迎")
        for _ in range(4):
            im = d.frame(.4)
            if back(im):
                return
            fresh = control(im, "欢迎") if welcome(im) else None
            if fresh and reward and max(abs(a-b) for a,b in zip(fresh, reward)) <= 3:
                reward = fresh
                break
            reward = fresh
        else:
            check(False, "商队 · 离线收益弹窗已变化")
        d.report("商队 · 关闭延迟出现的离线收益，再核对入口")
        d.tap(*reward, 2)
        wait_for(d, lambda im: back(im) or map_kind(im), "商队 · 等待离线收益关闭超时")
        if map_kind(d.last) and entrance(d.last) == point and entrance(d.frame(.4)) == point:
            d.tap(*point, 2)
        wait_for(d, back, "商队 · 未核实护送商队页面")


def roster_levels(d):
    """Read the current top five once per visit, never reuse a previous run."""
    from game_packs.sgbh.tasks.hero.hero_training import is_roster, menu
    from game_packs.sgbh.tasks.report.main_task import icon

    def hero_button(im):
        if map_kind(im):
            point = menu(im) or icon(im, "hero")
            if point and 90 <= point[0] <= 170 and point[1] > 760:
                return point

    def roster_back(im):
        point = locate(im, "back", (8, 750, 140, 846))
        if point and is_roster(d.reader, im):
            return point

    point = back(d.last)
    if not point or back(d.frame(.35)) != point:
        return None
    d.tap(*point)
    wait_for(d, map_kind, "商队 · 尚未返回地图，无法核对武将")
    team = None
    if wait_for(d, hero_button, attempts=4) is not None:
        point = hero_button(d.last)
        if point and hero_button(d.frame(.35)) == point:
            d.tap(*point)
            wait_for(d, roster_back, "商队 · 未核实武将列表与返回按钮")
            first = levels(d.last, roster=True)
            close = roster_back(d.last)
            check(close and roster_back(d.frame(.45)) == close, "商队 · 武将列表发生变化")
            if first and first == levels(d.last, roster=True):
                team = first
                d.report("他人商队 · 我方前五名等级", team, "合计", sum(team))
            d.tap(*close)
            wait_for(d, map_kind, "商队 · 武将列表返回后未核实地图")
    _enter_caravan(d, stable_entrance(d))
    select_tab(d, False)
    hide_target(d)
    return team


LOOT_BADGES = dict(zip(LOOT_ORDER, ("legend", "epic", "elite", "normal")))
REFRESH = "商队免费刷新"


def loot_quality(reader, im):
    # Match only the badge under the horse, never the road, rewards or player name.
    matches = [q for q, key in LOOT_BADGES.items()
               if locate(im, "cart_loot_" + key, (352, 430, 461, 469), .90)]
    if matches:
        return matches[0] if len(matches) == 1 else None
    text = reader.read(im, (362, 436, 94, 27), 3)
    names = re.findall("(..)马车", text)
    if len(names) == 1 and names[0] in LOOT_ORDER:
        return names[0]


def free_refreshes(reader, im):
    votes = []
    for scale, threshold in ((3, 175), (4, 175), (4, None)):
        text = reader.read(im, (32, 121, 155, 29), scale, threshold)
        match = re.fullmatch(r"[!,，.、《]?(?:剩余|今日)?免费刷新次数[:：,，]?([0-9])", text)
        if match:
            votes.append(int(match[1]))
    if len(votes) >= 2:
        return votes[0] if len(set(votes)) == 1 else None
    if (getattr(im, "source_pixels", im).shape[1] < 476 and active(im, False)
            and locate(im, "cart_free_label", (28,118,172,153), .92)):
        return _counter_votes(reader, im, votes, (138,121,42,28), (2,4))


def _road_ready(d, before):
    return (filtered(d.last) and not target_card(d.last)
            and not d.has_pending("商队掠夺")
            and remaining(d.reader, d.last, False) == before)


def _refresh(d, before, free):
    if not free or d.has_pending(REFRESH):
        return False
    d.frame(.4)
    if not _road_ready(d, before) or free_refreshes(d.reader, d.last) != free:
        d.report("他人商队 · 刷新前读数变化，未刷新")
        return False
    d.ensure_active()
    entry = d.record(REFRESH)
    d.tap(83, 135, 1.2)
    for _ in range(4):
        if _road_ready(d, before) and free_refreshes(d.reader, d.last) == free - 1:
            d.frame(.5)
            if _road_ready(d, before) and free_refreshes(d.reader, d.last) == free - 1:
                d.confirm(entry)
                d.report(f"他人商队 · 免费刷新 {free} → {free-1}，重新选车")
                return True
            break
        d.frame(.5)
    d.report("他人商队 · 免费刷新未核实，今天不重复刷新")
    return False


def _inspect_target(d, pos, before, own, allowed):
    d.frame(.35)
    check(_road_ready(d, before), "他人商队 · 列表、过滤或次数变化，停止选车")
    if pos not in candidates(d.last):
        return
    d.tap(*pos, .9)
    card = d.last
    point = prepare_button(card)
    if not point or not filtered(card):
        return
    quality = loot_quality(d.reader, card)
    if quality not in allowed:
        return
    enemy = levels(card, roster=False)
    im = d.frame(.35)
    if (not filtered(im) or prepare_button(im) != point or remaining(d.reader, im, False) != before
            or loot_quality(d.reader, im) != quality or not enemy or levels(im, roster=False) != enemy
            or cv2.absdiff(card[397:460,30:93], im[397:460,30:93]).mean() > 6):
        d.report("他人商队 · 品质、目标或护卫等级未核实，跳过")
        return
    eligible = qualifies(own, enemy)
    d.report(f"他人商队 · {quality}马车，护卫合计 {sum(enemy)}，我方领先 {sum(own)-sum(enemy):+d} 级",
             "符合条件" if eligible else "跳过")
    if eligible:
        return quality, enemy, im, point


def _choose_target(d, before, own, allowed):
    targets = candidates(d.last)
    if not targets:
        wait_for(d, lambda im: filtered(im) and candidates(im), attempts=4)
        targets = candidates(d.last)
    check(targets, "他人商队 · 列表未加载，暂不刷新")
    d.report(f"他人商队 · 剩余抢夺 {before} 次，检查 {len(targets)} 辆，按 {' → '.join(allowed)} 选车")
    best = None
    for pos in targets:
        result = _inspect_target(d, pos, before, own, allowed)
        if result:
            quality, enemy, card, _ = result
            if quality == allowed[0]:
                return result
            if best is None or allowed.index(quality) < allowed.index(best[1]):
                best = pos, quality, enemy, card[397:460,30:93].copy()
        hide_target(d)
    if best:
        pos, quality, enemy, portrait = best
        result = _inspect_target(d, pos, before, own, allowed)
        if (result and result[0] == quality and result[1] == enemy
                and cv2.absdiff(portrait, result[2][397:460,30:93]).mean() <= 6):
            return result
        hide_target(d)
        raise Pause("他人商队 · 重新打开后目标变化，停止掠夺")


def loot(d):
    if d.has_pending("商队掠夺"):
        pending = d.db.execute("""SELECT a.rowid,c.before_count FROM actions a
            LEFT JOIN caravan_loot_counts c ON c.entry=a.rowid AND c.day=a.day
            WHERE a.day=? AND a.kind='商队掠夺' AND a.state='pending'""", (d.day,)).fetchall()
        if len(pending) == 1 and pending[0][1] and back(d.last):
            select_tab(d, False)
            _verify_loot(d, *pending[0])
        else:
            d.report("商队 · 今日有掠夺结果待核实，不重复提交")
        return
    select_tab(d, False)
    hide_target(d)
    if not filtered(d.last):
        d.report("商队 · 未核实已勾选不显示本盟成员，跳过掠夺")
        return
    before = remaining(d.reader, d.last, False)
    if not before:
        if before == 0:
            d.report("商队 · 今日抢夺次数已用完")
        else:
            failure(d.report, "他人商队", d.last, "未读清剩余掠夺次数")
        return
    own = roster_levels(d)
    if not own:
        d.report("他人商队 · 未核实我方前五名武将等级，跳过掠夺")
        return
    if not filtered(d.last) or remaining(d.reader, d.last, False) != before:
        d.report("他人商队 · 重进后过滤条件或剩余次数变化，暂不掠夺")
        return
    selected = current_rules().caravan_loot_qualities
    expected_free = None
    while before > 0 and _road_ready(d, before):
        free = free_refreshes(d.reader, d.last)
        if expected_free is not None and free != expected_free:
            d.report("他人商队 · 免费刷新次数变化，停止选车")
            return
        if free == 0:
            d.frame(.35)
            if not _road_ready(d, before) or free_refreshes(d.reader, d.last) != 0:
                d.report("他人商队 · 未确认免费刷新已用完，暂停")
                return
        allowed = tuple(q for q in LOOT_ORDER if q in selected or (free == 0 and q in LOOT_ORDER[2:]))
        choice = _choose_target(d, before, own, allowed)
        if not choice:
            if free is None:
                d.report("他人商队 · 免费刷新次数不明，不刷新或扩大范围")
            elif not free:
                d.report("他人商队 · 免费刷新已用完，当前无合适马车")
            elif _refresh(d, before, free):
                expected_free = free - 1
                continue
            return
        quality, enemy, card, point = choice
        if quality not in selected and free_refreshes(d.reader, card) != 0:
            hide_target(d)
            return
        d.report(f"他人商队 · 前往掠夺{quality}马车")
        d.tap(*point, 2)
        wait_for(d, lambda im: duel(im) or world_cart(im), "商队 · 未确认城外马车或布阵页，未提交")
        if not try_duel(d, before, own, enemy, card) or d.has_pending("商队掠夺"):
            return
        before -= 1
        hide_target(d)


def run_caravan(d, preview, selected=("我的商队","他人商队")):
    from game_packs.sgbh.navigation.web_ready import wait_ready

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
        _enter_caravan(d, stable_entrance(d))
    if "我的商队" in selected:
        collect(d)
        send_carts(d)
    if "他人商队" in selected:
        loot(d)
        if world_cart(d.last):
            point = entrance(d.last)
            check(point and world_cart(d.frame(.4)) and entrance(d.last) == point,
                  "商队 · 城外入口不稳定，暂不切换")
            _enter_caravan(d, point, dismiss_card=True)
    if "同盟商队" in selected:
        from game_packs.sgbh.tasks.treasure.extra_tasks import alliance_carts
        alliance_carts(d)
    im = d.frame(.4)
    if not map_kind(im):
        point = back(im)
        check(point, "商队 · 未确认返回按钮，停止切换")
        d.tap(*point)
        wait_for(d, map_kind, "商队 · 未确认返回地图")
    d.report("商队 · 本轮结束，已返回地图")
