"""Building actions reached from the pinned report row, in 476 x 846 coordinates."""
import re
from dataclasses import dataclass

import cv2
import numpy as np
from game_packs.sgbh.tasks.report.quest import reference

from game_packs.sgbh.tasks.beacon.beacon import locate
from game_packs.sgbh.tasks.report.quest import game_sample, match_icon
from game_packs.sgbh.tasks.city.construction import (Upgrade, _blue, _close_sheet, _identity, _find, _sample, _stable, refill_button,
                          reserve_upgrade, upgrade_panel)
from game_packs.sgbh.tasks.report.main_task import building_icon, label


def matches(name, target):
    return bool(target and re.match(rf"^将?{re.escape(name)}(?:等级|达到|提升|升级|升至)", target))


def centered(task, im):
    from game_packs.sgbh.navigation.town_queue import queue_map
    if not task.is_map(im) and queue_map(im) != "城内":
        return
    hits = []
    lines = task.reader.labels(im)
    for text, x, y in lines:
        m = re.fullmatch(r"(?:[0-9]+)?([一-龥]{2,8}?)(?:等级)?(?:[0-9]+级?)?", text.replace(" ", ""))
        if m and matches(m[1], task.build_target) and 145 <= x <= 331 and 170 <= y <= 495:
            hits.append((x, y))
    if len(hits) == 1:
        return hits[0]
    # An active construction may show only a countdown at the landing
    # point. This opens the menu only. The menu must verify the name again.
    timer = r"(?<![0-9])[0-5]?[0-9]分[0-5]?[0-9]秒"
    if (not hits and queue_map(im) == "城内" and task.build_target
            and any(75<x<210 and 675<y<710 and task.build_target in text for text,x,y in lines)
            and any(205<x<271 and 404<y<439 and re.search(timer,text) for text,x,y in lines)
            and re.search(timer,task.reader.read(im,(145,408,187,30),3))):
        return 238,400


@dataclass(frozen=True)
class Progress:
    identity: tuple
    pixels: int
    ready: bool
    button: tuple


def running_detail(reader, im, target):
    """The full bar also remains on screen while the building is under construction."""
    if im.shape[:2] != (846,476):
        return
    arrow = building_icon(im, "arrow")
    if not arrow:
        return
    x, y = arrow
    if not (390 <= x <= 430 and 185 <= y <= 545
            and _blue(im[y-9:y+11,x-42:x-22]) and _blue(im[y-9:y+11,x+22:x+42])):
        return
    bar = cv2.inRange(im[y+5:y+24,20:329],(145,115,0),(255,255,150))
    if ((bar > 0).mean(axis=1) > .98).sum() < 4:
        return
    identity = (_identity(reader,im,(10,y-22,166,32))
                or _identity(reader,im,(8,y-21,219,30)))
    goal = re.search(r"(\d+)级",target or "")
    if not identity or not matches(identity[0],target) or not goal or identity[1] >= int(goal[1]):
        return
    # Ignore the production time below the bar and the permanent HUD clock.
    # Only compare the building and arrow between frames, not ticking seconds.
    for box in ((184,y-158,116,27),(175,y-165,130,39),(200,y-156,96,25)):
        for scale in (3,4,5):
            text = reader.read(im,box,scale)
            if re.fullmatch(r"(?:\d{1,2}天)?(?:\d{1,3}时)?[0-5]?\d分[0-5]?\d秒",text):
                return identity, arrow


def _split_progress_label(im, start=460, threshold=.75):
    # The dark green strokes of 升级中 stay the same colour across the
    # moving boundary between bright green fill and the dark empty track.
    def strokes(pixels):
        return cv2.inRange(pixels, (30,100,30), (126,211,126))

    glyph = strokes(reference("build_progress"))
    region = strokes(im[start:start+60,20:145])
    point = match_icon(region,glyph,threshold,(1,))
    if not point:
        return
    x,y = point
    left,top = x-glyph.shape[1]//2,y-glyph.shape[0]//2
    # Do not accept just 升级 on a different control.
    last = region[top:top+glyph.shape[0],left+35:left+glyph.shape[1]]
    if match_icon(last,glyph[:,35:],.58,(1,)):
        return x+20,y+start


def furnace_seconds(reader, im, target):
    """The extra attribute rows put the furnace clock below the usual bar."""
    if not matches("火炉",target) or im.shape[:2] != (846,476):
        return
    point = _split_progress_label(im,535,.71)
    # As the fill moves through 升级中, Lanczos ringing can break the stroke mask.
    # Re-sample the same HD capture, without changing the glyph threshold.
    source = getattr(im,"source_pixels",None)
    if not point and source is not None and source.shape[1] > 476:
        area = cv2.resize(source,(476,846),interpolation=cv2.INTER_AREA)
        point = _split_progress_label(area,535,.71)
    if not point or abs(point[0]-62)>5 or abs(point[1]-569)>5:
        return
    identity = _identity(reader,im,(150,342,180,35))
    goal = re.search(r"(\d+)级",target)
    if not identity or identity[0] != "火炉" or not goal or identity[1] >= int(goal[1]):
        return
    if not all(reader.read(im,(155,390,165,32),s) == "属性提升" for s in (3,4)):
        return
    # Never use the six-digit fallback here: the hours can exceed 99.
    readings = []
    for scale in (2,3,4,5):
        raw = reader.read(im,(300,point[1]-16,108,35),scale)
        timer = re.fullmatch(r"(\d{1,3})[:.·]([0-5]\d)[:.·]([0-5]\d)",raw)
        if timer:
            h,m,s = map(int,timer.groups())
            readings.append(h*3600+m*60+s)
    if len(readings)>=2 and len(set(readings)) == 1 and readings[0]:
        return readings[0]


def running_state(reader, im, target):
    """Verify the named building, level, active progress bar and its countdown."""
    if im.shape[:2] != (846,476) or not target:
        return
    progress_point = building_icon(im, "progress")
    native = getattr(im,"source_pixels",None)
    if not progress_point and native is not None and native.shape[1] < 476:
        progress_point = building_icon(cv2.resize(native,(476,846)), "progress")
    if not progress_point:
        # A bright green progress bar can wash out the dark 升级中 glyph.
        # Only accept the weaker local match with two agreeing text reads.
        match = match_icon(im[460:520,20:145], reference("build_progress"), .81, (1,))
        if match:
            x, y = match[0]+20, match[1]+460
            green = cv2.inRange(im[y-6:y+7,x+35:x+62], (65,184,65), (159,255,159))
            if (green.mean() > 210 and all(reader.read(im,(x-22,y-11,51,25),s) == "升级中"
                                           for s in (3,5))):
                progress_point = x,y
    if not progress_point:
        progress_point = _split_progress_label(im)
    if not progress_point or not (40 <= progress_point[0] <= 125 and 460 <= progress_point[1] <= 535):
        if furnace_seconds(reader,im,target):
            return True
        return
    identity = _identity(reader, im, (150,342,180,35)) or _identity(reader, im, (135,335,206,48))
    goal = re.search(r"(\d+)级", target)
    if not identity or not matches(identity[0],target) or not goal or identity[1] >= int(goal[1]):
        return
    y = progress_point[1]
    readings = []
    for scale in (3,4,5):
        raw = reader.read(im, (300,y-16,108,35), scale)
        timer = re.fullmatch(r"(\d{1,2})[:.]([0-5]\d)[:.]?([0-5]\d)",raw)
        if timer and any(int(value) for value in timer.groups()):
            readings.append(timer.groups())
    if len(set(readings)) > 1:
        return
    if len(readings) >= 2:
        return True
    # White digits over a nearly full green bar can merge with the colons.
    from infrastructure.ocr import text_pixels
    from game_packs.sgbh.tasks.report.main_task import clock_digits
    digits = clock_digits(reader, text_pixels(im,(300,y-16,108,35)))
    return bool(digits and int(digits) and (not readings or "".join(readings[0]) == digits))


def running_free_button(reader, im, target):
    """A portrait overlaps the top edge of the green free completion button."""
    green = cv2.inRange(cv2.cvtColor(im[744:811,140:335],cv2.COLOR_BGR2HSV),
                        (35,125,140),(85,255,255))
    for x,y,w,h,area in cv2.connectedComponentsWithStats(green)[2][1:].tolist():
        if not (160 <= w <= 180 and 48 <= h <= 62 and area > w*h*.75
                and abs(x+w//2-98) <= 4 and abs(y+h//2-32) <= 5):
            continue
        box = (151,748,174,58)
        if not all(reader.read(im,box,s) in ("免费","免費") for s in (3,4)):
            return
        labels = [t for t,u,v in reader.labels(im) if 151 <= u < 325 and 748 <= v < 806]
        if labels in (["免费"],["免費"]) and running_state(reader,im,target):
            return (238,777)


def running_speed_button(reader, im, target):
    """Direct construction detail with a bottom yellow button partly covered by a hand."""
    if not running_state(reader,im,target):
        return
    # The hand covers the caption, but both edges of this fixed button remain yellow.
    band = cv2.cvtColor(im[758:830,120:356],cv2.COLOR_BGR2HSV)
    yellow = cv2.inRange(band,(12,90,150),(37,255,255))
    for x, top, w, h, area in cv2.connectedComponentsWithStats(yellow)[2][1:]:
        if (190 <= w <= 225 and 45 <= h <= 65 and abs(x+w/2-118) <= 8
                and area >= .63*w*h):
            return (238,int(758+top+h//2))
    # A pointing hand and its halo split the same yellow control into islands.
    # Verify the speed glyph, both end caps and the combined yellow area.
    speed = building_icon(im, "speed")
    if speed and abs(speed[0]-238) <= 6 and 783 <= speed[1] <= 801:
        strip = yellow[speed[1]-758-19:speed[1]-758+20,12:224]
        if strip.mean() > 150 and min(strip[:,:36].mean(), strip[:,-36:].mean()) > 200:
            return speed


def guided_progress_arrow(im):
    """Only use a partly hidden control when the guide and blue left edge agree."""
    from game_packs.sgbh.vision.task_guides import near_target
    edge = reference("build_up")[:,:30]
    hit = match_icon(im[230:535,345:400],edge,.85,(1,))
    if hit:
        # Convert the blue edge center to the white arrow's usual anchor.
        point = (345+hit[0]+36,230+hit[1]-3)
        if 404 <= point[0] <= 418 and near_target(im,point,26):
            return point


def furnace_detail(reader, im):
    """The furnace has a current-effect card instead of a production clock."""
    if not isinstance(im,np.ndarray) or im.shape[:2] != (846,476):
        return
    # The guide's halo alternately hides both edges. Anchor the button to
    # the full cyan track so that successive frames yield the same point.
    band = cv2.inRange(im[260:535,20:329],(145,115,0),(255,255,150))
    rows = np.flatnonzero((band > 0).mean(axis=1) > .98)
    if not 4 <= rows.size <= 13 or rows[-1]-rows[0]+1 != rows.size:
        return
    x,y = 411,260+int(rows[rows.size//2])-18
    if not _blue(im[y-9:y+11,x-42:x-22]):
        return
    from game_packs.sgbh.vision.task_guides import near_target
    arrow = building_icon(im,"arrow")
    if not (arrow and abs(arrow[0]-x) <= 6 and abs(arrow[1]-y) <= 8):
        if not near_target(im,(x,y),26):
            return
    identity = _identity(reader,im,(8,y-18,219,30))
    if not identity or identity[0] != "火炉":
        return
    if any(reader.read(im,(150,y+27,176,34),s) == "当前效果" for s in (3,4,5)):
        return Progress(identity,band.shape[1],True,(x,y))


def progress(reader, im, target):
    # Anchor on the white glyph shared by the grey and blue variants.
    if im.shape[:2] != (846,476):
        return
    if matches("火炉",target) and (step := furnace_detail(reader,im)):
        return step
    mask = lambda a: cv2.inRange(a,(204,204,204),(255,255,255))
    glyph = mask(reference("build_up")[:32,32:70])
    point = match_icon(mask(im[40:550,350:470]),glyph,.74,(1,.94,1.06))
    clock = building_icon(im,"building")
    guided = False
    if point:
        x,y = point[0]+350, point[1]+40
    elif hidden := guided_progress_arrow(im):
        x,y = hidden
        guided = True
    elif clock and 80 <= clock[0] <= 154:
        # The guide can cover the right half of the arrow on a full bar.
        x,y = 411,clock[1]-47
        if y < 40 or not match_icon(mask(im[y-20:y+20,385:420]),glyph[:,:19],.76):
            return
    else:
        return
    if not (390 <= x <= 430 and 40 <= y <= 545):
        return
    if not (clock and 34 <= clock[1]-y <= 65) and not any(
            "耗时" in reader.read(im,(80,y+29,90,31),s) and
            "产出" in reader.read(im,(309,y+29,90,31),s) for s in (3,4)):
        return
    identity = (_identity(reader,im,(8,y-18,219,30)) or _identity(reader,im,(10,y-20,166,32))
                or _identity(reader,im,(0,y-22,176,38)))
    if not identity or not matches(identity[0],target):
        return
    # Cyan fill starts at the left edge of the dark track below the name.
    band = im[y+8:y+29,20:329]
    cyan = cv2.inRange(band,(145,115,0),(255,255,150)) > 0
    dark = (band.max(axis=2) < 116)
    rows = (cyan | dark).mean(axis=1) > .95
    if rows.sum() < 4:
        return
    filled = cyan[rows].mean(axis=0) > .45
    n = int(filled.sum())
    if filled[n:].sum() > 4:
        return
    if guided:
        # A hand on an arbitrary blue button must never authorize furniture
        # upgrades. Require the complete bar and the next-level lock below.
        if n < len(filled)-5 or _blue(im[y+287:y+317,145:182]):
            return
        if not any(re.fullmatch(rf"需要建筑等级达到[:：]?{identity[1]+1}级",
                                reader.read(im,(130,y+248,220,37),s)) for s in (3,4)):
            return
    ready = _blue(im[y-9:y+11,x-42:x-22]) and (
        _blue(im[y-9:y+11,x+22:x+42]) or
        (not _blue(im[y+287:y+317,145:182]) and any(
            "需要建筑等级达到" in reader.read(im,(130,y+248,220,37),s) for s in (3,4))))
    if ready:
        if n >= len(filled)-5:
            return Progress(identity,n,True,(x,y))
        return
    if n >= len(filled)-5:
        return
    # The tutorial hand can cover the right part of 升级.
    by = y+304
    if by+24 > 846 or not _blue(im[by-15:by+15,145:182]):
        return
    left = match_icon(im[by-24:by+24,194:243],_sample("timed")[:,:26],.82)
    if left or any(reader.read(im,(192,by-24,94,48),scale) in ("升","升级") for scale in (3,4,5)):
        return Progress(identity,n,False,(238,by))


def same_progress(a,b):
    if a == b:
        return True
    return (isinstance(a,Progress) and isinstance(b,Progress) and a.ready and b.ready
            and a.identity == b.identity and a.pixels == b.pixels
            and max(abs(x-y) for x,y in zip(a.button,b.button)) <= 2)


def advance(task, target):
    read = lambda im: progress(task.reader,im,target)
    step = _stable(task,read,same=same_progress)
    goal = re.search(r"(\d+)级",target)
    db = task.build_db
    if not step or not goal or step.identity[1] >= int(goal[1]) or db is None:
        from infrastructure.frame_diagnostics import failure
        failure(task.log,"建造",task.last_image,f"分步升级目标或等级未核实，目标 {target}，当前 {step.identity if step else '未稳定'}")
        return
    identity = step.identity
    if not reserve_upgrade(db,identity):
        task.log("建造 · 此等级有待核实操作，不重复升级")
        return

    def result(im):
        if _find(im,"refill_title",(160,42,318,335),.8):
            return "short"
        if building_icon(im,"title"):
            return "exit"
        if busy_close(task.reader,im):
            return "busy"
        if step.ready and (offer := upgrade_panel(task.reader,im)):
            return offer
        if step.ready and _find(im,"conditions",(144,170,335,610),.79) and _close_sheet(im):
            return "blocked"
        current = read(im)
        if current:
            return current
        if queue_message(task.reader,im):
            return "busy"
        if task.is_map(im):
            return "exit"

    filled = False
    count = 0
    while True:
        if not step.ready and count >= task.policy.build_progress_limit:
            release_pending(db,identity)
            task.log("建造 · 本轮进度次数到限，下轮继续")
            return
        task.log(f"建造 · {identity[0]} {identity[1]}级，" +
                 ("进度已满，点击右侧箭头核实建造条件" if step.ready else "点击下方升级增加进度"))
        task.click(step.button,1.5)
        state = _stable(task,result,same=same_progress)
        if isinstance(state,Upgrade):
            if state.identity != identity:
                release_pending(db,identity)
                task.log("建造 · 前置条件页建筑或等级变化，不提交")
                return
            return submit_offer(task,state,target,filled)
        if state == "blocked":
            release_pending(db,identity)
            task.log("建造 · 已打开前置条件页，条件未满足或按钮未核实，本轮跳过")
            return
        if state == "busy":
            release_pending(db,identity)
            task.log("建造 · 队列不足，关闭后继续其他任务")
            return
        if state == "exit":
            task.log("建造 · 已离开升级页，关闭可能出现的加速窗，回查任务")
            return
        if state == "short":
            if filled or not task.policy.build_refill:
                release_pending(db,identity)
                task.log("建造 · 缺资源，不再补齐")
                return
            filled = True
            state = refill(task,1,read,identity)
            if state != step:
                task.log("建造 · 补齐后未核实原建筑及进度，停止")
                return
            continue
        if (step.ready or not isinstance(state,Progress) or state.identity != identity
                or state.pixels <= step.pixels + 2):
            task.log("建造 · 升级结果待核实，不重复提交")
            return
        count += 1
        step = state


def release_pending(db,identity):
    with db:
        db.execute("DELETE FROM construction WHERE name=? AND level=? AND state='pending'",identity)


def refill(task,tabs,read,identity):
    button = _stable(task,lambda im: refill_button(im,tabs))
    if not button:
        release_pending(task.build_db,identity)
        task.log("建造 · 未核实资源标签或一键补齐按钮，跳过")
        return
    task.log("建造 · 一键补齐所有资源")
    task.click(button,1)
    updated = _stable(task,lambda im: confirmation(task.reader,im) or read(im))
    if isinstance(updated,tuple):
        task.click(updated,1)
        updated = _stable(task,read)
    return updated


def menu(reader, im, target, *, recovery=False):
    if not target and not recovery:
        return
    # The hand covers the right side of the up arrow. The left half still
    # identifies the arrow when the name and adjacent details label agree.
    from game_packs.sgbh.policies.gameplay import current_rules
    from game_packs.sgbh.vision.task_guides import near_target
    guided = None
    if current_rules().guide_target_assist:
        guided = locate(im, "build_guide_up", (105, 290, 400, 686), .85)
        if guided:
            x,y = guided
            if not locate(im, "build_details", (max(0,x-138),y-45,x-52,y+53), .8):
                guided = None
    up = guided or locate(im, "poll_upgrade", (85, 290, 400, 686), .69)
    # With three buttons the animated hand can leave a stronger full-icon
    # match on 详情. Prefer the exposed arrow only with two independent anchors.
    if not up or (not guided and current_rules().guide_target_assist):
        left = match_icon(im[290:686,85:400], game_sample("poll_upgrade")[:, :20], .82)
        if left:
            x,y = left[0]+94, left[1]+290
            if not up or (x >= 117 and near_target(im,(x,y),32)
                          and reader.read(im,(x-116,y-22,66,40),3) == "详情"):
                up = x,y
    fast = locate(im, "research_accel", (160, 290, 410, 686), .74)
    for action, point in (("加速", fast), ("升级", up)):
        if not point:
            continue
        x, y = point
        box = (min(301,max(0,x-90)),y-204,175,43)
        known = (*current_rules().building_order,"太学院","伐木厂","城墙")
        # The three-button menu pushes the speed control further right.
        cx, cy = (x-71,y-151) if action == "加速" else (x-40,y-177)
        plaque = (max(0,cx-42),cy-22,cx+42,cy+22)
        warehouse = locate(im, "build_warehouse", plaque, .77)
        if warehouse and target and not matches("仓库", target):
            continue
        name = "仓库" if warehouse else next((t for s in (3,4,5)
                     if (t := re.sub(r"^[^一-龥]+|[^一-龥]+$", "", reader.read(im,box,s)))
                     and (matches(t,target) if target else t in known) and len(t) >= 2), None)
        if not name and target:
            tight = (max(0,cx-60), cy-16, 120, 32)
            votes = [reader.read(im,tight,s).lstrip("0123456789") for s in (3,4,5)]
            name = next((v for v in votes if len(v)>=2 and votes.count(v)>=2 and matches(v,target)),None)
        if not name and action == "加速" and target and 230<=x<=320 and near_target(im,point,32):
            # The wider crop also includes the level badge. Isolate the
            # name above the running timer when a hand obscures the caption.
            tight = (x-78,y-195,93,33)
            names = [reader.read(im,tight,s) for s in (4,5)]
            timer = reader.read(im,(x-127,y-97,187,30),3)
            if (names[0] == names[1] and len(names[0])>=2 and matches(names[0],target)
                    and re.search(r"\d{1,2}分\d{1,2}秒",timer)):
                name = names[0]
        if not name:
            continue
        caption = (any(reader.read(im,(x-32,y+14,64,36),s).strip(".,") == action for s in (3,4))
                   or near_target(im,point,32))
        if action == "加速":
            if caption or locate(im,"research_accel_label",(x-17,y+16,x+23,y+47),.83):
                return action, name, point
        elif guided or caption or (x >= 117 and reader.read(im,(x-116,y-22,66,40),3) == "详情"):
            return action, name, point


def confirmation(reader, im, *, overflow=False):
    # The blue confirmation button is well above the use row on overflow.
    if overflow and not _blue(im[540:563,380:440]):
        return
    lines = reader.labels(im)
    heading = label(lines, "提示" if overflow else "一键补齐资源")
    ok = label(lines, "确定|确认")
    cancel = label(lines, "取消")
    if not (heading and ok and cancel):
        return
    x,y = heading
    distance = 256 if overflow else 500
    if not (abs(x-238)<16 and abs(ok[1]-y-distance)<26 and abs(ok[0]-348)<20
            and abs(cancel[0]-128)<20 and abs(ok[1]-cancel[1])<10
            and _blue(im[ok[1]-12:ok[1]+12,380:440])):
        return
    words = "".join(t for t,_,cy in lines if y < cy < ok[1])
    if re.search("购买|元宝|充值|支付",words):
        return
    if overflow:
        if re.search("溢出的?加速时间将返[还回]到?行[囊襄]",words):
            return ok
    elif "使用下列道具补齐缺少的资源" in words and re.search(r"\d", words):
        return ok


def busy_close(reader, im):
    cross = building_icon(im,"x") or building_icon(im,"cross")
    if not cross or not 425 <= cross[0] <= 456:
        return
    y = cross[1]
    if 150 <= y <= 355 and reader.read(im,(160,y-19,156,39),4) in ("建造队列","队列不足","建造队列不足"):
        return cross


def queue_message(reader,im):
    return any(100 < x < 376 and 150 <= y <= 550
               and re.search(r"(?:建造)?队列不足|没有空闲的?建造队列",text)
               for text,x,y in reader.labels(im))


def upgrade(task, name, target):
    reader, db = task.reader, task.build_db
    from infrastructure.frame_diagnostics import failure
    reasons = []
    def read(im):
        return upgrade_panel(reader,im,diagnostics=reasons) or progress(reader,im,target)
    offer = _stable(task,read)
    if isinstance(offer,Progress) and offer.identity[0] == name:
        return advance(task,target)
    goal = re.search(r"(\d+)级",target)
    if not offer:
        reason = reasons[-1] if reasons else "普通升级按钮或前置条件未连续核实"
        failure(task.log,"建造",task.last_image,f"{name} · {reason}，跳过",reasons)
        return
    if not goal or db is None or offer.identity[0] != name or not isinstance(offer,Upgrade):
        reason = ("目标等级未读清" if not goal else "缺少建造记录库" if db is None
                  else f"建筑不匹配，读到{offer.identity[0]}")
        failure(task.log,"建造",task.last_image,f"{name} · {reason}，跳过")
        return
    if offer.identity[1] >= int(goal[1]):
        task.log(f"建造 · {name}已达到{offer.identity[1]}级，跳过")
        return
    if not reserve_upgrade(db,offer.identity):
        task.log("建造 · 此等级已提交，等待核实，不重复升级")
        return

    return submit_offer(task,offer,target,False)


def submit_offer(task,offer,target,already_filled):
    from game_packs.sgbh.navigation.home_actions import construction_hand, request_construction_help
    reader,db = task.reader,task.build_db
    if offer.identity[0] == "火炉" and offer.missing:
        release_pending(db,offer.identity)
        task.log("建造 · 火炉资源不足，跳过升级，不补齐")
        return
    tabs = sum(k != "building" for k in offer.requirements)

    def outcome(im):
        busy = busy_close(reader,im)
        if busy or queue_message(reader,im):
            return "busy", busy
        if _find(im,"refill_title",(160,42,318,335),.8):
            return "short", _close_sheet(im)
        if task.is_map(im) and (hand := construction_hand(im)):
            return "help", hand
        if building_icon(im,"title") or task.is_map(im) or menu(reader,im,target):
            return "city", None

    for filled in ((True,) if already_filled else (False, True)):
        task.log(f"建造 · {offer.identity[0]} {offer.identity[1]}级，点击普通升级")
        task.click(offer.button,2)
        result = _stable(task,outcome)
        if not result:
            task.log("建造 · 开工结果待核实，不重复提交")
            return
        state, cross = result
        if state in ("city","help"):
            if state == "help":
                request_construction_help(task,cross)
            task.log("建造 · 已返回城内，等待核对任务进度")
            return
        if state == "busy" or not task.policy.build_refill or filled or offer.identity[0] == "火炉":
            release_pending(db,offer.identity)
            task.log("建造 · 队列忙，本轮跳过" if state=="busy" else "建造 · 资源不足，不再补齐")
            if cross:
                task.click(cross,1)
            return
        updated = refill(task,tabs,lambda im: upgrade_panel(reader,im),offer.identity)
        if (not updated or updated.identity != offer.identity or updated.missing
                or updated.requirements != offer.requirements):
            task.log("建造 · 未确认原建筑资源全部满足，不重试")
            return
        offer = updated

