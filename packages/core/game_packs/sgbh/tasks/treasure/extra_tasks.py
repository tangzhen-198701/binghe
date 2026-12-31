"""Enter treasure and alliance tabs from the map, verify the return path."""
import re

import cv2

from game_packs.sgbh.tasks.beacon.beacon import locate, map_kind, reward_continue, wait_for
from game_packs.sgbh.execution.errors import check
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.navigation.home_actions import chat_back, daily_entry, gift_result
from game_packs.sgbh.tasks.report.quest import control, match_icon, reference, welcome
from game_packs.sgbh.navigation.town_queue import queue_map
from game_packs.sgbh.navigation.web_ready import wait_ready


def treasure_entry(im):
    if not queue_map(im):
        return
    point = match_icon(im[290:687,:72],reference("daily/15")[546:602,11:52],.83,(1,.97,1.03))
    if point:
        return point[0],point[1]+290
    # A red notification badge hides the top right of the icon. Require
    # the uncovered lens, map and caption together on an undimmed HUD.
    tile = reference("daily/15")[546:601,11:41]
    area = im[290:687,:72]
    _,score,_,(x,y) = cv2.minMaxLoc(cv2.matchTemplate(area,tile,cv2.TM_CCOEFF_NORMED))
    if score >= .89 and cv2.absdiff(area[y:y+55,x:x+30],tile).mean() < 28:
        return x+20,y+317
    return locate(im, "home_treasure", (0, 290, 72, 687), .89)


def _tab(lines, name):
    points = [(x,y) for text,x,y in lines if text == name and 28 <= x <= 448
              and (680 <= y <= 793 or (name != "同盟商队" and 60 <= y <= 185))]
    if len(points) == 1:
        return points[0]


def _title(lines):
    return any((text in ("寻宝","宝藏寻宝","宝藏","藏宝阁") and 100 <= x <= 376 and 0 < y < 95)
               or (text=="寻珍搜奇" and 30 <= x <= 180 and 60 <= y <= 115)
               for text,x,y in lines)


def _danger(lines):
    return any(re.search("购买|消耗|支付|元宝|充值|自选|使用道具|确认报名|确定报名",t)
               for t,_,_ in lines)


def _claim(im,lines,name):
    if _danger(lines):
        return
    for text,x,y in lines:
        if text not in ("领取","领取奖励","免费领取") or not (45 <= x <= 431 and 160 <= y <= 788):
            continue
        # Only accept the action in a row explicitly associated with this objective.
        if not any(name in t and abs(ty-y) <= 38 and tx < x-45 for t,tx,ty in lines):
            continue
        if not any(re.search("已完成|可领取|待领取|已到站",t) and abs(ty-y) <= 38 for t,_,ty in lines):
            continue
        patch = im[y-14:y+14,x-44:x+44]
        green = cv2.inRange(patch,(0,117,0),(128,255,165))
        if cv2.countNonZero(green) > 1060:
            return x,y


def _awaiting_captain(reader, im, lines):
    # Empty seats can have visible plus signs before a captain is assigned.
    if not _tab(lines,"同盟商队"):
        return False
    def unassigned(scale):
        return reader.read(im,(190,98,95,37),scale) in ("暂未配置","暫未配置")
    if not unassigned(4):
        return False
    if unassigned(3):
        return True
    return (any(t == "等待盟主或四阶分配队长" and 300<=x<=445 and 50<=y<=85 for t,x,y in lines)
            and unassigned(5))


def _visit(d, name, valid):
    kind = name + "领取"
    if d.has_pending(kind):
        d.report(name, "· 今日有奖励待核实，不重复领取")
        return

    def read(im):
        lines = d.reader.labels(im)
        if (name == "同盟商队"
                and sum(d.reader.read(im,(307,710,138,57),s) == name for s in (4,3,5)) >= 2):
            # A full-frame OCR box may span two adjacent tabs. Use the
            # same independently read right-tab centre on both frames.
            lines = [(t,x,y) for t,x,y in lines if t != name or y < 680]
            lines.append((name,375,738))
        if valid(im,lines) and not _danger(lines):
            return lines
        return []
    first = _tab(read(d.last),name)
    if not first:
        first = _tab(read(d.frame(.45)),name)
    second = _tab(read(d.frame(.4)),name) if first else None
    if not first or not second or max(abs(a-b) for a,b in zip(first,second)) > 3:
        failure(d.report,name,d.last,"未核实标签，跳过")
        return
    d.tap(*first,1.5)
    lines = read(d.last)
    point = _claim(d.last,lines,name)
    if not point and name == "同盟商队":
        for _ in range(2):
            lines = read(d.frame(.45))
            point = _claim(d.last,lines,name)
            if point:
                break
    if not point:
        if name == "同盟商队" and _awaiting_captain(d.reader,d.last,lines):
            fresh = d.frame(.4)
            if _awaiting_captain(d.reader,fresh,read(fresh)):
                d.report("同盟商队 · 暂未配置，等待盟主或四阶分配队长，暂无免费奖励，不赠礼")
            else:
                d.report("同盟商队 · 队长配置变化，跳过本次报名")
            return
        if name == "同盟商队" and lines and current_rules().alliance_cart_board:
            from game_packs.sgbh.tasks.alliance.alliance_board import board
            board(d, lines)
            return
        failure(d.report, name, d.last, "已检查，未核实同一行的免费奖励")
        return
    current = d.frame(.4)
    if _claim(current,read(current),name) != point:
        d.report(name,"· 奖励行已变化，跳过")
        return
    d.ensure_active()
    entry = d.record(kind)
    d.tap(*point)
    if prompt := reward_continue(d.last):
        if reward_continue(d.frame(.4)) == prompt:
            d.tap(*prompt)
            d.confirm(entry)
            d.report(name,"· 已核实奖励提示")
            return
    d.report(name,"· 已点领取，结果待核实，不重复提交")


def alliance_carts(d):
    from game_packs.sgbh.tasks.caravan.caravan import back
    _visit(d,"同盟商队",lambda im,lines: back(im) and _tab(lines,"同盟商队"))


def leave_dispatch_sheet(d):
    from game_packs.sgbh.tasks.treasure.treasure import sheet_back
    point = sheet_back(d.reader, d.last)
    if not point:
        return False
    for _ in range(4):
        fresh = sheet_back(d.reader, d.frame(.4))
        if fresh and point and max(abs(a-b) for a,b in zip(fresh,point)) <= 3:
            point = fresh
            break
        if not fresh and queue_map(d.last):
            return True
        point = fresh
    else:
        check(False, "寻宝 · 派遣页变化，暂不点击")
    d.report("寻宝 · 识别到派遣武将页，点击左下角返回")
    d.tap(*point)
    wait_for(d, lambda im: not sheet_back(d.reader, im), "寻宝 · 派遣页仍未关闭")
    return True


def leave_treasure_board(d):
    from game_packs.sgbh.tasks.treasure.treasure import panel
    def back(im):
        if _title(d.reader.labels(im)) or panel(d.reader,im):
            return locate(im,"back",(8,750,140,846))
    point = back(d.last)
    check(point and back(d.frame(.4)) == point,"寻宝 · 未确认左下返回，暂不点击")
    d.report("寻宝 · 点击藏宝阁左下角返回")
    d.tap(*point)
    wait_for(d,queue_map,"寻宝 · 尚未回到地图")


def prepare_start(d):
    """Leave known panels before the first task, including an interrupted search."""
    from game_packs.sgbh.navigation.startup_prompts import StartupPrompts
    prompts = StartupPrompts(d)
    _prepare_start(d, prompts)
    return prompts


def _prepare_start(d, prompts):
    from game_packs.sgbh.tasks.alliance.alliance_daily import leave_alliance
    from game_packs.sgbh.tasks.report.quest import ReportRetry, dismiss_search, search_button
    from game_packs.sgbh.tasks.treasure.treasure import panel
    wait_ready(d.browser, prompts.capture, lambda im: True, d.stop, d.log)
    # The first capture may be a transition. Never make a single missed OCR
    # result hand an open dispatch sheet over to the daily map-only wait.
    for attempt in range(12 if prompts.policy.startup_prompts else 5):
        if attempt:
            prompts.capture(.6)
        if (point := search_button(d.last)) and 610 <= point[1] <= 668 and 218 <= point[0] <= 256:
            current = search_button(d.frame(.35))
            if not current or max(abs(a-b) for a,b in zip(point,current)) > 3:
                continue
            try:
                dismiss_search(d.last, d.tap)
            except ReportRetry:
                from game_packs.sgbh.navigation.web_ready import reload_map
                d.report("主页 · 搜索面板没有可核实的空白处，刷新原页返回地图")
                reload_map(d.browser, d.frame, lambda im: queue_map(im) or welcome(im), d.stop, d.log)
                return
            wait_for(d, queue_map, "搜索面板尚未关闭，不重复点击")
            d.report("主页 · 已收起上次的搜索面板，按执行顺序开始")
            return
        if point := chat_back(d.last):
            current = chat_back(d.frame(.35))
            if not current or max(abs(a-b) for a,b in zip(point,current)) > 3:
                continue
            d.report("主页 · 已确认聊天页，点击左下角返回")
            d.tap(*current, 1)
            wait_for(d, lambda im: queue_map(im) or welcome(im) or gift_result(im),
                     "聊天页返回后尚未确认地图，未重复点击")
            return
        if leave_dispatch_sheet(d):
            wait_for(d, lambda im: queue_map(im) or panel(d.reader, im),
                     "寻宝 · 等待派将页返回地图或藏宝阁")
            break
        if queue_map(d.last):
            # The first map can precede the sign-in notice. Recheck before
            # the optional hero scan gets ownership of the game.
            if not prompts.policy.startup_prompts or queue_map(prompts.capture(.45)):
                return
            continue
        if welcome(d.last) or gift_result(d.last):
            return
        if leave_alliance(d):
            d.report("同盟 · 已退出上次的同盟页面，按执行顺序开始")
            return
        if panel(d.reader, d.last):
            break
    else:
        # Let the first task handle its own special screens, e.g. arena results.
        if prompts.policy.startup_prompts:
            failure(d.report, "入场提示", d.last, "未确认启动地图或已知面板，保留画面交给首项核实")
        return
    if not queue_map(d.last):
        leave_treasure_board(d)
    d.report("寻宝 · 已返回地图，按执行顺序开始")


def run_treasure(d, preview, selected):
    from game_packs.sgbh.tasks.treasure.treasure import panel, sheet_back, visit
    d.reader.check_available()
    d.set_execution(not preview)
    def opened(im):
        if panel(d.reader,im):
            return True
        # Legacy screens have the tab names below the header. A header alone
        # is drawn before the current list is available and cannot be acted on.
        lines = d.reader.labels(im)
        return _title(lines) and any(_tab(lines,name) for name in selected)

    def ready(im):
        return (map_kind(im) or welcome(im) or gift_result(im)
                or opened(im) or sheet_back(d.reader, im))
    wait_ready(d.browser,d.frame,ready,d.stop,d.log,retry_network=not preview)
    if preview:
        d.report("寻宝 · 只读预览", "已看到入口" if treasure_entry(d.last) else "未见地图入口")
        return
    if welcome(d.last):
        d.tap(*control(d.last,"欢迎"),2)
        wait_for(d,lambda im: not welcome(im) and ready(im),"寻宝 · 等待地图超时")
    # A sheet left open by an earlier run has no verified free-attempt count.
    leave_dispatch_sheet(d)
    daily_entry(d)
    if map_kind(d.last):
        from infrastructure.sampling import observe
        location = map_kind(d.last)
        result = observe(d.frame,lambda im: treasure_entry(im) if map_kind(im) == location else None,
                         initial=d.last, attempts=5, interval=.45, stop=d.stop,
                         same=lambda a,b: max(abs(x-y) for x,y in zip(a,b)) <= 2)
        entry = result.value
        if not entry:
            failure(d.report,"寻宝",d.last,"未核实地图左侧寻宝入口，跳过",result.history,result.elapsed_ms)
            return
        d.tap(*entry,2)
        if welcome(d.last) and welcome(d.frame(.35)):
            d.tap(*control(d.last,"欢迎"),2)
            wait_for(d,lambda im: not welcome(im) and ready(im),"寻宝 · 等待离线收益关闭超时")
            if treasure_entry(d.last)==entry and treasure_entry(d.frame(.4))==entry:
                d.tap(*entry,2)
        if wait_for(d,opened,attempts=5) is None:
            # At cold start the city may draw its icons before accepting input.
            # Retry only the map shortcut, never a dispatch or reward.
            if treasure_entry(d.last) == entry and treasure_entry(d.frame(.6)) == entry:
                d.report("寻宝 · 仍在原地图，重试一次寻宝入口")
                d.tap(*entry,2)
            if wait_for(d,opened,attempts=9) is None:
                from game_packs.sgbh.execution.errors import Pause
                failure(d.report,"寻宝",d.last,"打开后未确认藏宝阁标题、双标签及返回按钮")
                raise Pause("未确认藏宝阁，恢复地图")
    if panel(d.reader,d.last):
        for name in selected:
            visit(d,name)
            leave_dispatch_sheet(d)
    else:
        for name in selected:
            _visit(d,name,lambda im,lines: _title(lines))
    if queue_map(d.last):
        d.report("寻宝 · 已返回地图")
        return
    leave_treasure_board(d)
    d.report("寻宝 · 已返回地图")
