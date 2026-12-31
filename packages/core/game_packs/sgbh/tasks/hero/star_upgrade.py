"""Read five segments per star. Only a verified personal-shard modal can spend."""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from game_packs.sgbh.tasks.hero.hero_training import GUIDED, is_hero, is_roster, portrait, same_detail
from game_packs.sgbh.tasks.report.quest import ReportRetry, match_icon, reference


def steps(im, centers, y):
    """Read the five rays independently. A partially filled star isn't a full star."""
    total = 0
    for i, x in enumerate(centers):
        filled = 0
        flash = blue = 0
        highlighted = None
        for dx, dy in ((0,-10),(-10,-3),(10,-3),(-6,9),(6,9)):
            patch = im[y+dy-2:y+dy+3, x+dx-2:x+dx+3]
            b,g,r = np.median(patch.reshape(-1,3), axis=0)
            # A cyan pulse can also have a high green-minus-blue value.
            if r > 200 and r >= g and g > 145 and g-b > 45:
                filled += 1
            elif b > 90 and b > r+15 and g > r+5:
                blue += 1
            elif b >= 195 and g > 245 and r > 220:
                flash += 1
                highlighted = (dx,dy)
            elif not (max(b,g,r) < 160 and min(b,g,r) >= 18):
                return None
        # Both screens pulse the next ray. Only accept a single highlight
        # in the expected position of a partially filled blue star.
        next_ray = {1:(-10,-3),2:(-6,9),3:(6,9)}
        if flash and (flash != 1 or not blue or filled+blue != 4 or next_ray.get(filled) != highlighted):
            return None
        if filled and total != 5*i:
            return None
        total += filled
    return total


def detail(im, name, *, guided=False):
    if name != GUIDED and not is_hero(im, name):
        return
    tile = im[504:540,364:402]
    blue = cv2.inRange(tile, (145,90,0), (255,220,135))
    white = tile.min(axis=2) > 210
    strokes = white[10:15,12:25].mean() >= .65 and white[18:27,16:22].mean() >= .7
    if not guided and (blue.mean() < 80 or not strokes or white[22:29,:10].mean() > .2):
        return
    if guided and blue.mean() < 55:
        from game_packs.sgbh.vision.task_guides import near_target
        if blue.mean() < 35 or not strokes or not near_target(im,(383,522),26):
            return
    count = steps(im, (151,195,239,283,327), 522)
    if count is not None:
        return count, (383,522)


def header(reader, im):
    area = im[75:286,419:466]
    for key in ("tab_close", "build_x", "build_cross"):
        cross = match_icon(area, reference(key), .80, (1,.95,1.05,.9,1.1))
        if not cross:
            continue
        x, y = 419+cross[0], 75+cross[1]
        if not 97 <= y <= 270:
            continue
        if any(reader.read(im,(195,y-18,86,37),s) == "升星" for s in (4,3,5)):
            return x, y


@dataclass(frozen=True)
class Dialog:
    close: tuple
    progress: int | None
    shards: tuple | None
    button: tuple | None


def separated_shards(reader, im, y):
    """Isolate white glyphs on the green bar so 1 and / do not merge."""
    bar = im[y+414:y+448,178:302]
    if cv2.inRange(bar,(0,160,0),(170,255,160)).mean() < 50:
        return
    mask = cv2.inRange(bar,(190,190,190),(255,255,255))
    spans = sorted((int(x),int(w)) for x,_,w,h,_ in cv2.connectedComponentsWithStats(mask)[2][1:]
                   if 10 <= h <= 16 and 3 <= w <= 12)
    if not 3 <= len(spans) <= 11 or any(x+w >= next_x for (x,w),(next_x,_) in zip(spans,spans[1:])):
        return
    parts = [cv2.copyMakeBorder(mask[:,x:x+w],0,0,2,2,cv2.BORDER_CONSTANT) for x,w in spans]
    line = 255 - cv2.copyMakeBorder(np.hstack(parts),0,0,12,12,cv2.BORDER_CONSTANT)
    box = (0,0,line.shape[1],line.shape[0])
    return len(spans), [reader.read(line,box,s) for s in (3,4)]


def dialog(reader, im):
    close = header(reader, im)
    if not close:
        return
    y = close[1]
    progress = steps(im, (142,189,237,284,331), y+57)
    # Only the central progress bar. The left exchange inventory and right +
    # are distinct controls and never contribute to the available balance.
    boxes = ((185,y+414,111,35), (155,y+420,170,42), (175,y+432,126,32))
    reads = [reader.read(im, box, scale) for box in boxes for scale in (3,4,5)]
    if not any(re.fullmatch(r"(?:0|[1-9]\d{0,4})/[1-9]\d{0,4}", t) for t in reads):
        # White shard digits on a saturated green bar otherwise merge into its background.
        reads.extend(reader.read(im, box, scale, 190) for box in boxes[:2] for scale in (4,5))
    isolated = separated_shards(reader,im,y)
    if isolated:
        length, digits = isolated
        # Reject OCR that inserted or lost a glyph. A same-length conflict
        # must still block a submission, even on a completely filled bar.
        reads = [t for t in reads if len(t)==length]
        if len(set(digits)) != 1 or len(digits[0]) != length or not re.fullmatch(r"[1-9]\d{0,4}/[1-9]\d{0,4}",digits[0]):
            reads = []
        else:
            reads.extend(digits)
    pairs = [tuple(map(int,t.split("/"))) for t in reads
             if re.fullmatch(r"(?:0|[1-9]\d{0,4})/[1-9]\d{0,4}",t)]
    shards = pairs[0] if len(pairs) >= 2 and len(set(pairs)) == 1 else None
    # A red numerator disappears when isolating only white glyphs.
    bar = im[y+417:y+442,202:272]
    red_digits = cv2.inRange(bar,(0,0,160),(115,115,255))
    if cv2.countNonZero(red_digits) >= 15:
        binary = 255 - (red_digits | cv2.inRange(bar,(180,180,180),(255,255,255)))
        values = [reader.read(binary,(0,0,70,25),s) for s in (3,4,5)]
        shards = None
        if len(set(values)) == 1 and re.fullmatch(r"(?:0|[1-9]\d{0,4})/[1-9]\d{0,4}",values[0]):
            have,need = map(int,values[0].split("/"))
            if have < need:
                shards = have,need
        elif (len(pairs) >= 2 and len(set(pairs)) == 1 and pairs[0][0] < pairs[0][1]
              and not any(re.fullmatch(r"\d+/\d+",v) for v in values)):
            # Masking can join the slash to a white 1. Require the original
            # bar and its full-page label to agree on a shortage only.
            labels = [t for t,x,cy in reader.labels(im)
                      if 210 <= x <= 265 and abs(cy-y-431) <= 8 and "/" in t]
            if labels == [f"{pairs[0][0]}/{pairs[0][1]}"]:
                shards = pairs[0]
        if not shards:
            # On the 7/120 bar Windows OCR often joins the slash and 1 as n.
            # Only recover a shortage, with a separate full-frame text vote.
            votes = [reader.read(im,(203,y+417,70,29),s) for s in (2,3)]
            if votes[0] == votes[1] and re.fullmatch(r"(?:0|[1-9]\d{0,3})/[1-9]\d{0,3}",votes[0]):
                candidate = tuple(map(int,votes[0].split("/")))
                labels = [t for t,x,cy in reader.labels(im)
                          if 210 <= x <= 265 and abs(cy-y-431) <= 8 and "/" in t]
                if (labels == votes[:1] and candidate[0] < candidate[1]
                        and all(p == candidate for p in pairs)
                        and not any(re.fullmatch(r"\d+/\d+",v) and v!=votes[0] for v in values)):
                    shards = candidate
    button = None
    if shards and shards[0] >= shards[1] and progress is not None and progress < 25:
        price = im[y+417:y+445,190:285]
        red = cv2.inRange(price,(0,0,155),(150,147,255))
        if isolated:
            # Dim brown outlines around white digits are not a red balance.
            b,g,r = cv2.split(price.astype(np.int16))
            red[r - np.maximum(b,g) < 35] = 0
        patch = im[y+500:y+544,140:336]
        hsv = cv2.cvtColor(patch,cv2.COLOR_BGR2HSV)
        enabled = cv2.inRange(hsv,(90,90,110),(115,255,255))
        if (cv2.countNonZero(red) < 8 and enabled.mean() > 105
                and (reader.read(im,(137,y+497,202,49),4) == "升星"
                     or all(reader.read(im,(137,y+500,202,60),scale,190) == "升星" for scale in (4,5)))
                and not any(re.search("购买|元宝|补齐|支付|使用通用", t) for t,_,_ in reader.labels(im))):
            button = (238,y+522)
    return Dialog(close, progress, shards, button)


def close_dialog(task, state):
    if header(task.reader, task.frame()) != state.close:
        raise ReportRetry("升星 · 弹窗变化，未点击关闭")
    task.click(state.close, 1)
    return task.frame()


def success_continue(reader, image):
    lines=reader.labels(image)
    if not isinstance(lines,(tuple,list)):
        return
    if (any(re.search("购买|支付|元宝|充值|兑换",t) for t,_,_ in lines)
            or not any(t=="升星成功" and 178<x<298 and 181<y<234 for t,x,y in lines)):
        return
    points=[(x,y) for t,x,y in lines if t=="点击继续" and 184<x<292 and 766<y<837]
    if len(points)==1:
        return points[0]


def submit(task, daily, name, state, *, original=None):
    key = "专属碎片升星·" + name
    if not state.button or state.progress is None or not state.shards:
        return False
    if daily.has_pending(key):
        task.log(f"升星 · {name}上次结果待核实，未重复提交")
        return False
    current = task.frame()
    if original is not None and name != GUIDED:
        from game_packs.sgbh.tasks.hero.hero_walk import modal_matches
        if not modal_matches(original,current):
            raise ReportRetry("升星 · 弹窗武将身份已变化，不提交")
    if dialog(task.reader, current) != state:
        raise ReportRetry("升星 · 专属碎片、按钮或星级变化，不提交")
    entry = daily.record(key)
    task.click(state.button, 2)
    after = task.frame()
    # Some versions return straight to attributes. Keep that frame as the
    # first observation of the new segment instead of consuming it twice.
    if (state.progress+1)%5==0 and not detail(after,GUIDED,guided=True):
        from infrastructure.sampling import observe, task_capture
        def result_screen(image):
            point=success_continue(task.reader,image)
            if point:
                return "成功",point
            if header(task.reader,image) or detail(image,GUIDED,guided=True):
                return "武将",None
        result_page=observe(task_capture(task),result_screen,initial=after,attempts=6,
                            interval=.4,stop=task.stop)
        if not result_page.value:
            raise ReportRetry("升星 · 整星结算页待核实，不重复提交")
        after=result_page.image
        kind,point=result_page.value
        if kind=="成功":
            task.log(f"升星 · {name}整星结算，点击继续并核对星格")
            task.click(point,1)
            after=task.frame()
    popup = dialog(task.reader, after)
    if popup:
        after = close_dialog(task, popup)
    expected = state.progress + 1
    def result(image):
        if original is not None and name != GUIDED:
            if same_detail(original,image):
                return detail(image, GUIDED, guided=True)
            return
        if name == GUIDED and (original is None or not same_detail(original, image)):
            return
        return detail(image, name, guided=name == GUIDED)

    # The animation can leave the previous progress visible after closing.
    # Only re-read the original detail, never re-submit or change cards.
    from infrastructure.sampling import observe, task_capture
    check = observe(task_capture(task), result, initial=after, attempts=6, interval=.45,
                    ready=lambda value: bool(value) and value[0] == expected)
    if check.value:
        daily.confirm(entry)
        from game_packs.sgbh.tasks.events.poll_campaign import campaign_state
        campaign_state(getattr(task, "build_db", None), False)
        task.log(f"升星 · {name}已核实增加一格，{expected//5}星{expected%5}格")
    else:
        from infrastructure.frame_diagnostics import failure
        failure(task.log, "升星", check.image, f"{name}未确认增加一格，保留记录，不重复提交",
                check.history, check.elapsed_ms)
    return True


def promote(task, daily, target):
    from game_packs.sgbh.tasks.hero.hero_plan import active
    if active() is not None:
        from game_packs.sgbh.tasks.hero.hero_walk import cultivate
        return cultivate(task,daily,"star",target)
    from game_packs.sgbh.tasks.report.main_task import icon
    for i, name in enumerate(task.priority):
        card = task.hero_card(name, allow_menu=i == 0)
        roster = task.frame()
        if not is_roster(task.reader, roster):
            raise ReportRetry("升星 · 未确认武将列表")
        if not card or portrait(roster, name) != card:
            task.log(f"升星 · 列表未稳定显示{name}，检查下一位")
            continue
        task.click(card)
        image = task.frame()
        if not is_hero(image, name):
            raise ReportRetry(f"升星 · 未确认{name}详情")
        info = detail(image, name)
        if info and info[0] < target*5 and detail(task.frame(), name) == info:
            task.click(info[1], 1)
            state = dialog(task.reader, task.frame())
            for _ in range(3):
                if state:
                    break
                if task.stop.wait(.4):
                    raise InterruptedError
                state = dialog(task.reader, task.frame())
            if not state:
                raise ReportRetry("升星 · 未核实弹窗和关闭按钮")
            if state.shards:
                owned, cost = state.shards
                task.log(f"升星 · {name} {info[0]//5}星{info[0]%5}格，专属碎片 {owned}/{cost}，"
                         f"缺 {max(0,cost-owned)}，不兑换")
            else:
                task.log(f"升星 · {name}碎片进度未读清，跳过")
            if state.progress != info[0]:
                task.log(f"升星 · {name}弹窗和详情星级未核实一致，不提交")
            elif state.button and state.shards and state.shards[0] > state.shards[1] and submit(task, daily, name, state):
                return
            image = close_dialog(task, state)
        else:
            task.log(f"升星 · {name}已达目标或未核实星级入口")
        back = icon(image, "return")
        if (not back or not is_hero(image,name) or not is_hero(task.frame(),name)
                or icon(task.last_image,"return") != back):
            raise ReportRetry("升星 · 未核实武将详情返回按钮")
        task.click(back, 1)
        if not is_roster(task.reader, task.frame()):
            raise ReportRetry("升星 · 未返回武将列表")
