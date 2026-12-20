"""Enter treasure and alliance tabs from the map, verify the return path."""
import re

import cv2

from beacon import locate, map_kind, reward_continue, wait_for
from daily import check
from home_actions import daily_entry, gift_result
from quest import control, match_icon, reference, welcome
from town_queue import queue_map
from web_ready import wait_ready


def treasure_entry(im):
    if not queue_map(im):
        return
    point = match_icon(im[290:687,:72],reference("daily/15")[546:602,11:52],.83,(1,.97,1.03))
    if point:
        return point[0],point[1]+290


def _tab(lines, name):
    points = [(x,y) for text,x,y in lines if text == name and 28 <= x <= 448
              and (60 <= y <= 185 or 680 <= y <= 793)]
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


def _visit(d, name, valid):
    kind = name + "领取"
    if d.has_pending(kind):
        d.report(name, "· 今日有奖励待核实，不重复领取")
        return

    def read(im):
        lines = d.reader.labels(im)
        if (name == "同盟商队" and not _tab(lines,name)
                and d.reader.read(im,(307,710,138,57),4) == name):
            lines = [*lines,(name,375,738)]
        if valid(im,lines) and not _danger(lines):
            return lines
        return []
    first = _tab(read(d.last),name)
    if not first or _tab(read(d.frame(.4)),name) != first:
        d.report(name,"· 未核实标签，跳过")
        return
    d.tap(*first,1.5)
    lines = read(d.last)
    point = _claim(d.last,lines,name)
    if not point:
        d.report(name,"· 已检查，未核实同一行的免费奖励")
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
    from caravan import back
    _visit(d,"同盟商队",lambda im,lines: back(im) and _tab(lines,"同盟商队"))


def leave_dispatch_sheet(d):
    from treasure import sheet_back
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
    from treasure import panel
    def back(im):
        if _title(d.reader.labels(im)) or panel(d.reader,im):
            return locate(im,"back",(8,750,140,846))
    point = back(d.last)
    check(point and back(d.frame(.4)) == point,"寻宝 · 未确认左下返回，暂不点击")
    d.report("寻宝 · 点击藏宝阁左下角返回")
    d.tap(*point)
    wait_for(d,queue_map,"寻宝 · 尚未回到地图")


def prepare_start(d):
    """An earlier dispatch sheet can obstruct any first task, including daily."""
    from treasure import panel
    wait_ready(d.browser, d.frame, lambda im: True, d.stop, d.log)
    # The first capture may be a transition. Never make a single missed OCR
    # result hand an open dispatch sheet over to the daily map-only wait.
    for attempt in range(5):
        if attempt:
            d.frame(.45)
        if leave_dispatch_sheet(d):
            wait_for(d, lambda im: queue_map(im) or panel(d.reader, im),
                     "寻宝 · 等待派将页返回地图或藏宝阁")
            break
        if queue_map(d.last) or welcome(d.last) or gift_result(d.last):
            return
        if panel(d.reader, d.last):
            break
    else:
        # Let the first task handle its own special screens, e.g. arena results.
        return
    if not queue_map(d.last):
        leave_treasure_board(d)
    d.report("寻宝 · 已返回地图，按执行顺序开始")


def run_treasure(d, preview, selected):
    from treasure import panel, sheet_back, visit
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
        entry = treasure_entry(d.last)
        if not entry or treasure_entry(d.frame(.45)) != entry:
            d.report("寻宝 · 未核实地图左侧寻宝入口，跳过")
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
            wait_for(d,opened,"寻宝 · 打开后未确认藏宝阁，跳过本轮")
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
