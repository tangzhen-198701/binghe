"""Unwind recognized screens only. Do not authorize a transaction during recovery."""
import numpy as np

from game_packs.sgbh.navigation.town_queue import queue_map
from infrastructure.sampling import observe
from infrastructure.frame_diagnostics import failure


def match_bandit_card(image):
    from game_packs.sgbh.tasks.report.quest import match_icon, reference, town_button
    return (town_button(image)
            and match_icon(image[76:158,92:175],reference("raid9")[78:156,94:173],.90,(1,))
            and match_icon(image[277:331,199:276],reference("raid9")[284:324,217:261],.88,(1,)))


def control_on_card(reader,image):
    from game_packs.sgbh.tasks.world.bandit_formation import diamond, recommended
    return diamond(image) and recommended(reader,image)


def escape(reader, image):
    from game_packs.sgbh.tasks.alliance.alliance_daily import back, menu, page, popup, join_dismiss
    from game_packs.sgbh.tasks.daily.recruitment import panel
    from game_packs.sgbh.tasks.city.healing import healing_back
    from game_packs.sgbh.tasks.daily.mail_rewards import back_point
    from game_packs.sgbh.tasks.hero.star_upgrade import header
    from game_packs.sgbh.tasks.city.troop_training import camp_menu_close, training_back_point, unlock_continue
    from game_packs.sgbh.tasks.report.quest import control, report_close, dismiss_search, ReportRetry, search_panel, queue_offer_close
    from game_packs.sgbh.tasks.city.research import academy_menu_close, panel_close
    from game_packs.sgbh.tasks.caravan.caravan import result_back
    from game_packs.sgbh.tasks.events.dongzhuo import record_close
    from game_packs.sgbh.tasks.city.resident import settlement_footer
    from game_packs.sgbh.tasks.beacon.beacon import level_exit
    from game_packs.sgbh.tasks.events.campaign_rewards import new_hero_continue
    if point := new_hero_continue(reader,image):
        return "新武将展示",point
    # A hero detail and its parent list share the same back arrow. Keep
    # independent one-tap limits so a stuck detail cannot be dismissed twice.
    from game_packs.sgbh.tasks.hero.hero_training import first_card, is_roster
    if first_card(image) and is_roster(reader,image):
        from game_packs.sgbh.tasks.report.main_task import icon
        if point := icon(image,"return"):
            return "武将列表",point
    from game_packs.sgbh.tasks.beacon.beacon import locate
    if (point := locate(image,"nobility_close",(421,98,461,139),.85)):
        if (reader.read(image,(184,100,107,35),4) == "切磋记录"
                and "切磋次数" in reader.read(image,(142,143,159,33),4)):
            return "切磋记录",point
    if point := level_exit(reader,image):
        return "烽火台升级结算",point
    if point := join_dismiss(reader,image):
        return "未加入同盟提示",point
    if point := unlock_continue(reader,image):
        return "新士兵解锁",point
    if point := settlement_footer(reader,image):
        return "居民事件结算", point
    if point := record_close(reader,image):
        return "董卓伤害新纪录",point
    if point := healing_back(image):
        return "伤兵治疗", point
    if point := back_point(image):
        return "信函", point
    if close := report_close(reader, image):
        return "任务奏报", close
    if close := queue_offer_close(reader,image):
        return "出征队列提示",close
    cross = popup(image, "tech")
    if cross:
        return "科技详情", cross
    if close := header(reader, image):
        return "升星弹窗", close
    if menu(image):
        return "同盟", back(image)
    if page(image, "tech"):
        return "同盟科技", back(image)
    point = training_back_point(reader, image)
    if point:
        return "训练", point
    if point := camp_menu_close(reader, image):
        return "城内兵营菜单", point
    if point := academy_menu_close(reader,image):
        return "城内太学院菜单", point
    from game_packs.sgbh.tasks.report.report_build import menu as building_menu
    from game_packs.sgbh.tasks.city.troop_training import blank_snow_below
    if building := building_menu(reader,image,None,recovery=True):
        if point := blank_snow_below(image,building[2],allow_above=True,wall=building[1]=="城墙"):
            return "城内建筑菜单", point
    if point := panel_close(reader.labels(image),image):
        return "科研加速", point
    from game_packs.sgbh.tasks.events.poll_campaign import defeat_exit, victory_exit
    if point := victory_exit(reader,image):
        return "讨伐胜利结算", point
    if point := defeat_exit(reader,image):
        return "战败提示", point
    if point := result_back(reader,image):
        return "战斗结算", point
    if search_panel(image):
        points = []
        try:
            dismiss_search(image,lambda x,y,*_: points.append((x,y)))
        except ReportRetry:
            pass
        if len(points) == 1:
            return "搜索面板",points[0]
    elif (match_bandit_card(image) and control_on_card(reader,image)):
        from game_packs.sgbh.tasks.report.quest import tap_clear_snow
        points = []
        try:
            tap_clear_snow(image,lambda x,y,*_: points.append((x,y)),97,422)
        except ReportRetry:
            return
        if len(points) == 1:
            return "流寇信息卡", points[0]
    # A verified construction detail can be dismissed on its backdrop,
    # including the older full progress bar without a close cross.
    from game_packs.sgbh.tasks.report.main_task import building_icon
    from game_packs.sgbh.tasks.city.construction import _identity, recommended, housing_backdrop
    from game_packs.sgbh.tasks.report.report_build import furnace_detail, running_detail
    if point := housing_backdrop(reader,image):
        return "民居家具详情", point
    if furnace := furnace_detail(reader,image):
        return "建筑详情",(238,furnace.button[1]-41)
    arrow = building_icon(image,"arrow")
    if not arrow:
        # The pointing hand hides the outer edge of the full-bar arrow.
        from game_packs.sgbh.vision.task_guides import fingertips, near_target
        from game_packs.sgbh.tasks.report.report_build import progress
        for x,y in fingertips(image):
            if 385 <= x <= 450 and 250 <= y <= 510:
                identity = _identity(reader,image,(0,y-14,176,38))
                if identity:
                    step = progress(reader,image,f"{identity[0]}等级达到{identity[1]+1}级")
                    if step and step.ready and step.identity == identity and near_target(image,step.button,32):
                        arrow = (step.button[0],step.button[1]+3)
    if arrow:
        y = arrow[1]
        if 185 <= y <= 545:
            identity = _identity(reader,image,(10,y-22,166,32))
            if identity:
                target = f"{identity[0]}等级达到{identity[1]+1}级"
                if running_detail(reader,image,target):
                    return "施工详情",(238,y-41)
            # Both grey and blue arrows occur on production sheets. This
            # close-only path never selects the arrow or the furniture action.
            if (390 <= arrow[0] <= 430 and 260 <= y <= 510
                    and _identity(reader,image,(0,y-25,176,38))
                    and reader.read(image,(80,y+26,90,31),3) == "耗时"
                    and any(reader.read(image,(309,y+26,90,31),s).rstrip("》、`") == "产出" for s in (3,4))
                    and reader.read(image,(192,y+277,94,48),3) == "升级"):
                return "建筑进度详情",(238,y-41)
            # The idle furnace and other building details use the same
            # header arrow but show the current effect rather than a timer.
            # Never tap the arrow itself while recovering.
            if recommended(reader,image) and any(
                    reader.read(image,(150,y+24,176,34),s) == "当前效果" for s in (3,4,5)):
                return "建筑详情",(238,y-41)
    state = panel(reader, image)
    if state:
        return "招贤馆", state[0]
    # A missing title must never turn a guessed position into a tap.
    point = back(image)
    if not point:
        try:
            point = control(image, "返回")
        except RuntimeError:
            return
    if 18 <= point[0] <= 110 and 770 <= point[1] <= 832:
        return "左下返回", point


def restore_known(reader, frame, tap, stop, log):
    from collections import Counter
    from game_packs.sgbh.policies.gameplay import current_rules
    used = Counter()
    last_exit = None

    def capture(delay):
        if delay and stop.wait(delay):
            raise InterruptedError
        return frame()

    def destination(image):
        if not isinstance(image, np.ndarray) or image.shape[:2] != (846,476):
            return
        if queue_map(image):
            return ("地图", None)
        if last_exit == "居民事件结算":
            from game_packs.sgbh.tasks.beacon.beacon import reward_continue
            if point := reward_continue(image):
                return "居民事件奖励", point
        return escape(reader, image)

    for _ in range(6):
        if stop.is_set():
            raise InterruptedError
        image = frame()
        if not isinstance(image, np.ndarray) or image.shape[:2] != (846, 476):
            return False
        if queue_map(image):
            return True
        result = observe(capture, destination, attempts=2, initial=image, stop=stop)
        fresh = result.image
        if not isinstance(fresh, np.ndarray) or fresh.shape[:2] != (846,476):
            return False
        if queue_map(fresh):
            return True
        target = result.value
        if not target or not target[1]:
            continue
        label, point = target
        # Only empty-snow dismissals may be repeated once. The same menu
        # and empty region must still be visible in two new frames.
        blank = label in ("城内兵营菜单","城内太学院菜单","城内建筑菜单","搜索面板")
        key = label if blank else target
        limit = current_rules().recovery_blank_attempts if blank else 1
        if used[key] >= limit:
            continue
        used[key] += 1
        last_exit = label
        if label in ("城内兵营菜单", "城内太学院菜单", "城内建筑菜单"):
            log(f"恢复 · 点击城内空白雪地，收起{label[2:]}")
        else:
            log(f"恢复 · 已核实{label}，返回上一层")
        tap(*point, 1.3)
    if result.value and (result.value in used or result.value[0] in used):
        fresh = frame()
        if isinstance(fresh, np.ndarray) and fresh.shape[:2] == (846,476) and queue_map(fresh):
            return True
    failure(log, "页面恢复", fresh, "未确认返回地图", result.history, result.elapsed_ms)
    return False
