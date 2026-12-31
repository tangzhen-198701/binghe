"""Board one alliance wagon from a verified caravan page."""
import re
from datetime import datetime

import cv2

from game_packs.sgbh.execution.errors import ManualDecision, Pause
from game_packs.sgbh.policies.gameplay import current_rules

from game_packs.sgbh.tasks.caravan.caravan import alliance_selected, back
from game_packs.sgbh.tasks.treasure.extra_tasks import _danger, _tab
from infrastructure.frame_diagnostics import failure

KIND = "同盟商队上车"


def wagons(im):
    # Full white cross and four yellow brackets, above the countdown overlay.
    white = cv2.inRange(im[185:650,190:286], (220,220,220), (255,255,255))
    candidates = []
    for contour in cv2.findContours(white,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if not (31 <= w <= 46 and 31 <= h <= 46 and abs(w-h) <= 5):
            continue
        cross = white[y:y+h,x:x+w]
        if not (.21 < cross.mean()/255 < .55 and
                cross[h//2].mean() > 220 and cross[:,w//2].mean() > 220):
            continue
        cx,cy = 190+x+w//2,185+y+h//2
        yellow = cv2.inRange(im[cy-34:cy+34,cx-34:cx+34],(0,165,184),(125,255,255))
        if abs(cx-238) <= 12 and cy < 616 and all(
                cv2.countNonZero(yellow[i:i+20,j:j+20]) >= 28
                for i in (0,48) for j in (0,48)):
            candidates.append((cx,cy))
    return sorted(candidates, key=lambda p: p[1])


def wagon(im):
    return next(iter(wagons(im)), None)


def single_gift(reader, im, lines, y):
    if current_rules().alliance_gift_limit != 1:
        return False
    if any(t != "1" for t,x,v in lines if 380<=x<=425 and 185<=y-v<=230):
        return False
    # A lone 1 is frequently dropped by OCR. Require a single narrow
    # stroke with a wider top serif and no neighboring digits.
    mask = cv2.inRange(im[y-224:y-182,374:432],(191,191,191),(255,255,255))
    glyphs = cv2.connectedComponentsWithStats(mask)[2][1:]
    if len(glyphs) != 1:
        return False
    x,top,w,h,area = map(int,glyphs[0])
    if not (25<=x<=30 and 4<=w<=7 and 12<=h<=16 and 30<=area<=65):
        return False
    glyph = mask[top:top+h,x:x+w]
    if not (glyph[:5,0].any() and not glyph[6:,0].any() and glyph[:, -2].all()):
        return False
    # Inventory on the gift icon, separate from the quantity field.
    reads = [reader.read(im,(228,y-275,50,35),s) for s in (3,4,5)]
    if not any(reads):
        # The small white inventory digits can disappear against a gold icon.
        # Only retry blank reads, never replace a conflicting or zero count.
        reads = [reader.read(im,(228,y-275,50,35),s) for s in (6,7)]
    values = [v for v in reads if re.fullmatch(r"[0-9]{1,5}",v)]
    return len(values)>=2 and len(set(values))==1 and bool(re.fullmatch(r"[1-9][0-9]{0,4}",values[0]))


def gift_close(reader, im):
    from game_packs.sgbh.tasks.report.quest import match_icon, reference
    cross = match_icon(im[130:192,411:472],reference("tab_close"),.80)
    if cross and any(t in ("商队赠礼","商队贈礼") and abs(x-238)<35 and abs(y-130-cross[1])<8
                     for t,x,y in reader.labels(im)):
        return 411+cross[0],130+cross[1]


def dialog(reader, im):
    lines = reader.labels(im)
    text = "".join(t for t,_,_ in lines)
    if any(t in ("商队赠礼", "商队贈礼") and abs(x-238)<35 and 145<=y<=190 for t,x,y in lines):
        if (_danger(lines) or re.search(r"切换|补票|花费|扣除|付费|钻石|不足|\d+元",text)
                or "加入商车" not in text or "礼物" not in text):
            return
        for label,x,y in lines:
            if label != "送出礼物" or not (325 <= x <= 365 and 630 <= y <= 720):
                continue
            if not single_gift(reader,im,lines,y):
                continue
            if all(cv2.countNonZero(cv2.inRange(im[y-20:y+20,c-75:c+75],
                    (150,110,0),(255,220,125))) > 3000 for c in (132,344)):
                return label,(x,y)
        return
    # Locate the red cancel button first. Read each button separately because
    # full-screen OCR can merge all three labels into a single line.
    red = cv2.inRange(im,(0,0,155),(105,124,255))
    for contour in cv2.findContours(red,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
        x,y,w,h = cv2.boundingRect(contour)
        if not (15 <= x <= 145 and 390 <= y <= 635 and 105 <= w <= 205 and 35 <= h <= 66):
            continue
        if reader.read(im,(x,y,w,h),3) != "取消":
            if not ("主公是否切换至其他车厢" in text and "直接切换" in text and "补票切换" in text
                    and all(reader.read(im,(x,y,w,h),s) == "取消" for s in (2,4))):
                continue
        cancel = (x+w//2,y+h//2)
        if "切换" in text or "补票" in text:
            return "switch",cancel
        # Legacy generic prompts do not establish a one-item gift.
        return "skip",cancel


def list_ready(d, lines):
    im = d.last
    return (alliance_selected(im) and back(im) and not _danger(lines)
            and (_tab(lines,"同盟商队") or
                 d.reader.read(im,(307,710,138,57),4) == "同盟商队"))


def similar(a, b):
    return cv2.absdiff(a,b).mean() < 6


def cargo(im, point):
    x,y = point
    return im[y-53:y+49,x-208:x-55]


def scroll(d, direction):
    # The town list gesture stays inside the cargo column (235 game pixels).
    before = d.last[195:596,30:184]
    d.ensure_active()
    d.browser.request("scrollTown", direction=direction)
    after = d.frame(.7)
    if not list_ready(d,d.reader.labels(after)):
        raise ManualDecision("同盟商队滑动后页面不明，暂停")
    return not similar(before,after[195:596,30:184])


def tooltip(lines, point):
    _,y = point
    for t,cx,cy in lines:
        if "已拥有" in t and cx < 245 and abs(cy-y)<215:
            titles = [name for name,u,v in lines if max(20,cx-22)<=u<=min(260,cx+91) and 12<=cy-v<=36]
            if len(titles)==1:
                return titles[0]


def inspect_row(d, point, seen):
    row = cargo(d.last,point).copy()
    for dy in (-28,24):
        for dx in (-184,-132,-80):
            x,y = point[0]+dx,point[1]+dy
            icon = d.last[y-20:y+20,x-20:x+20].copy()
            if any(similar(icon,old) for old in seen):
                continue
            d.tap(x,y,.35)
            lines = d.reader.labels(d.last)
            name = tooltip(lines,(x,y))
            if not name or _danger(lines):
                failure(d.report,KIND,d.last,"物资提示未核实，不赠礼")
                return None
            # Empty strip between the wagons and passenger list.
            d.tap(277,570,.35)
            closed = d.reader.labels(d.last)
            if (tooltip(closed,(x,y)) or not list_ready(d,closed) or point not in wagons(d.last)
                    or not similar(row,cargo(d.last,point))):
                d.report(KIND,"· 物资提示未收起或车位变化，跳过")
                return None
            if re.search("武将.{0,4}碎片",name):
                d.report(KIND,"· 优先选择",name)
                return True
            seen.append(icon)
    return False


def choose_wagon(d):
    limit = current_rules().alliance_cart_scroll_limit
    for _ in range(limit):
        if not scroll(d,"down"):
            break
    else:
        d.report(KIND,"· 未确认列表顶部，不赠礼")
        return
    seen = []
    first = None
    for page in range(limit):
        for point in wagons(d.last):
            if not 235 <= point[1] <= 561:
                continue  # partial cargo or countdown overlay
            if first is None:
                first = point,cargo(d.last,point).copy(),page
            found = inspect_row(d,point,seen)
            if found is None:
                return
            if found:
                return point
        if not scroll(d,"up"):
            break
    else:
        d.report(KIND,"· 达到滑动上限，未查完物资，不赠礼")
        return
    if first:
        point,row,start = first
        for _ in range(page-start):
            if not scroll(d,"down"):
                break
        if point in wagons(d.last) and similar(row,cargo(d.last,point)):
            d.report(KIND,"· 未见武将碎片，按原顺序选首辆")
            return point


def hold_result(d, lines):
    text = " | ".join(t for t,_,_ in sorted(lines,key=lambda line:(line[2],line[1])))
    reason = "送礼后结果待核实，今日不重复提交，等待玩家决定"
    d.report(KIND,reason,text or "未识别出文字")
    try:
        folder = d.queue_database.parent / "alliance-gifts"
        folder.mkdir(parents=True,exist_ok=True)
        path = folder / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        ok,png = cv2.imencode(".png",d.last)
        if ok:
            path.with_suffix(".png").write_bytes(png.tobytes())
        path.with_suffix(".txt").write_text(text,encoding="utf8")
        d.report(KIND,"· 现场记录",path)
    except (OSError,cv2.error) as error:
        d.report(KIND,"· 保存现场失败",error)
    raise ManualDecision(reason)


def _refresh_screen(im, lines):
    # The two columns of carts between signups have no cargo rows to scroll.
    return (any(t == "同盟商队" and abs(x-238)<45 and y<48 for t,x,y in lines)
            and any(t == "后刷新商队" and 90<=x<=185 and 603<=y<=637 for t,x,y in lines)
            and not wagons(im))


def board(d, lines):
    if d.count(KIND):
        d.report(KIND, "· 上次结果待核实，不重复赠礼" if d.has_pending(KIND) else "· 今日已上车")
        return
    if not list_ready(d,lines):
        d.report(KIND,"· 未确认同盟页，跳过")
        return
    if _refresh_screen(d.last, lines):
        fresh = d.frame(.4)
        labels = d.reader.labels(fresh)
        if list_ready(d,labels) and _refresh_screen(fresh,labels):
            d.report(KIND,"· 商队等待刷新，暂无报名加号，不赠礼")
        else:
            d.report(KIND,"· 商队刷新页面变化，跳过")
        return
    point = choose_wagon(d)
    if not point:
        labels = d.reader.labels(d.last)
        status = {t for t,x,y in labels if t in ("已报名","已上车","车位已满","暂无车位")
                  and 20 <= x <= 455 and 100 <= y <= 650}
        if len(status) == 1 and list_ready(d,labels):
            d.report(KIND,"· 列表显示",next(iter(status)),"，暂无可核实的报名入口")
        else:
            failure(d.report,KIND,d.last,"未核实可报名的车位，跳过",boxes=[(190,185,96,465)])
        return
    row = cargo(d.last,point).copy()
    fresh = d.frame(.4)
    if (not list_ready(d,d.reader.labels(fresh)) or point not in wagons(fresh)
            or not similar(row,cargo(fresh,point))):
        d.report(KIND,"· 车位变化，跳过")
        return
    d.tap(*point)
    choice = dialog(d.reader,d.last)
    if not choice or dialog(d.reader,d.frame(.4)) != choice:
        failure(d.report,KIND,d.last,"未核实上车弹窗、库存或单份数量，不赠礼")
        close = gift_close(d.reader,d.last)
        if close and gift_close(d.reader,d.frame(.4)) == close:
            d.tap(*close)
        return
    action,target = choice
    if action in ("switch","skip"):
        d.tap(*target)
        d.report(KIND,"· 已在车上，取消换车" if action == "switch" else "· 赠礼条件未核实，取消")
        return
    d.ensure_active()
    d.report(KIND,"· 已核实库存和数量，送出 1 份礼物")
    entry = d.record(KIND)
    # Never let automatic promotion dismissal act on a follow-up dialog.
    guard = d.promotions
    d.promotions = None
    try:
        d.tap(*target,.6)
        for attempt in range(3):
            try:
                labels = d.reader.labels(d.last)
                ready = list_ready(d,labels)
            except Pause:
                hold_result(d,[])
            if not ready or any(re.search("切换|补票|取消|确定|确认|提示|赠礼",t)
                                               for t,_,_ in labels):
                hold_result(d,labels)
            if any(t in ("上车成功","报名成功","已上车","乘车成功") for t,_,_ in labels):
                d.confirm(entry)
                d.report(KIND,"· 已核实上车")
                return
            if attempt < 2:
                d.frame(.45)
        d.report(KIND,"· 已点赠礼，结果待核实，今日不重复提交")
    finally:
        d.promotions = guard
