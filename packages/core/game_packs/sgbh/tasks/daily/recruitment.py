"""Free single draws from the daily report on the 476 x 846 canvas."""
from functools import cached_property
import re

import cv2

from infrastructure.sampling import observe, task_capture, verify_once, submit_once, fresh_after
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.vision.visual_controls import stacked_buttons

from game_packs.sgbh.tasks.beacon.beacon import locate, reward_continue
from game_packs.sgbh.tasks.events.campaign_rewards import new_hero_continue
from game_packs.sgbh.tasks.report.quest import ReportRetry, exit_city

POOLS = ("普通招募", "高级招募")


def hall(reader, image):
    if not exit_city(image):
        return None
    points = [(x, y) for name, x, y in reader.labels(image)
              if name == "招贤馆" and 75 <= x <= 401 and 145 <= y <= 685]
    if len(points) == 1:
        return points[0]


GREEN = ((34, 85, 95), (96, 255, 255))
GOLD = ((5, 85, 200), (33, 255, 255))


def controls(image, head):
    return stacked_buttons(image, head, width=(142, 190), height=(42, 62), offset=(196, 322),
                           hsv=GOLD, extra_hsv=GREEN, gap=(2, 18))


def single_label(reader, image, button):
    x, y, w, h = button
    return any(reader.read(image, (x+w//2-64, y+2, 128, h//2-2), s) == "招募一次"
               for s in (3,4,5))


def panel(reader, image):
    back = locate(image, "back", (0, 755, 144, 845))
    if not back:
        return None
    lines = reader.labels(image)
    heads = []
    for title, center in zip(POOLS, (123, 353)):
        matches = [(x, y) for name, x, y in lines
                   if name == title and abs(x-center) <= 32 and 240 <= y <= 435]
        if not matches:
            # Full-frame OCR may join the two plaques into a single line.
            for text, _, y in lines:
                if title in text and 240 <= y <= 435:
                    box = (center-71, y-20, 142, 40)
                    if reader.read(image, box, 4) == title:
                        matches.append((center, y))
                        break
        if not matches:
            # Plaques often lose characters. Verify both columns independently.
            buttons = [controls(image, (cx, 320)) for cx in (123, 353)]
            if (all(buttons) and abs(buttons[0][1]-buttons[1][1]) <= 5
                    and all(single_label(reader, image, b) for b in buttons)):
                return back, [(123, 320), (353, 320)]
        if len(matches) != 1:
            return None
        heads.append(matches[0])
    if abs(heads[0][1]-heads[1][1]) > 8:
        return None
    return back, heads


def single(reader, image, head):
    """Find the two stacked controls. Read only the interior of the upper one."""
    button = controls(image, head)
    if not button:
        return
    left, top, w, h = button
    box = (left+3, top+2, w-6, h-4)
    text = reader.read(image, box, 4)
    patch = image[top:top+h, left:left+w]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    green = cv2.inRange(hsv, *GREEN)
    if cv2.countNonZero(green) > .55*w*h:
        center = left+w//2, top+h//2
        if text in ("免费", "免费招募", "招募一次免费", "免费招募一次"):
            return center
        if any(char.isdigit() for char in text) or "下次" in text or "倒计时" in text:
            return
        if single_label(reader, image, button) and any(reader.read(
                image, (center[0]-44, center[1], 88, h//2-1), s) in ("免费", "免費") for s in (3,4,5)):
            return center
    elif re.search("免[费費]|十次|下次|倒计时", text):
        return
    elif text.startswith("招募一次"):
        return "cost"
    elif (cv2.countNonZero(cv2.inRange(hsv, *GOLD)) > .55*w*h
          and all(reader.read(image, box, s) == "招募一次" for s in (2,3))):
        # The gold button can read as 招房一、 at 4x. Confirm the cooldown
        # above this column only. This fallback never returns a tap point.
        timer = reader.read(image, (left+w//2-72,top-35,144,30), 2)
        if re.fullmatch(r"下次免[费費]\d{1,2}分[0-5]?\d秒",timer):
            return "cost"


class RecruitmentPage:
    """A read-only page bound to a single frame. Never reuse after an input."""
    def __init__(self, reader, image):
        self.reader = reader
        self.image = image

    @cached_property
    def layout(self):
        return panel(self.reader, self.image)

    def single_draw(self, index):
        if self.layout:
            return single(self.reader, self.image, self.layout[1][index])

    def remaining_free(self,index):
        if not self.layout:
            return
        cx,cy = self.layout[1][index]
        hits = [int(match[1]) for text,x,y in self.reader.labels(self.image)
                if abs(x-cx) <= 75 and 185 <= y-cy <= 250
                and (match := re.fullmatch(r"今日免费次数[:：]?([0-9]{1,2})",text))]
        if len(hits) == 1:
            return hits[0]
        if getattr(self.image,"source_pixels",None) is not None:
            readings = [self.reader.read(self.image,(cx-72,cy+206,144,30),s) for s in (3,4,5)]
            counts = [int(m[1]) for text in readings
                      if (m := re.fullmatch(r"(?:今?日|[0O]日)免(?:费|費)?次数[:：]([0-9]{1,2})",text))]
            if len(counts) >= 2 and len(set(counts)) == 1:
                return counts[0]


def reward_exit(reader, image):
    # The recruitment result has a paid redraw above the exit hint.
    # Always dismiss through empty space, never the bottom control.
    if reward_continue(image):
        return (238, 530)
    gold = cv2.inRange(cv2.cvtColor(image[740:808, 125:351], cv2.COLOR_BGR2HSV),
                       (5, 85, 195), (33, 255, 255))
    if cv2.countNonZero(gold) < 6000:
        return None
    if (locate(image, "rewards", (85, 50, 392, 284), .75)
            or "获得奖励" in reader.read(image, (110, 140, 256, 80), 3)):
        return (238, 530)


def recruit(task, daily):
    image = task.frame()
    point = hall(task.reader, image)
    if point:
        fresh = task.frame()
        if not fresh_after(image, fresh) or hall(task.reader, fresh) != point:
            task.log("招募 · 招贤馆位置变化，跳过")
            return
        task.click(point, 3)
        image = task.frame()
    elif exit_city(image):
        task.log("招募 · 未确认招贤馆，留在主页")
        return

    capture = task_capture(task)
    def read_page(im):
        page = RecruitmentPage(task.reader, im)
        return page if page.layout else None

    opened = observe(capture, read_page, initial=image, matches=1,
                     attempts=4, interval=.45, stop=task.stop)
    page = opened.value or RecruitmentPage(task.reader, opened.image)
    if not opened.value:
        failure(task.log, "招贤馆", page.image, "未确认招募面板", opened.history, opened.elapsed_ms)
    paid_pools = 0
    for index, name in enumerate(POOLS):
        if not page.layout:
            break
        key = "免费单次·" + name
        if daily.has_pending(key):
            task.log(f"{name} · 上次招募结果待核实，不重复提交")
            continue
        button = page.single_draw(index)
        if button == "cost":
            paid_pools += 1
            task.log(f"{name} · 单次需要招募令，未消耗")
            continue
        if not isinstance(button, tuple):
            task.log(f"{name} · 未确认免费单次按钮，跳过")
            continue
        fresh = RecruitmentPage(task.reader, task.frame())
        if (not fresh_after(page.image, fresh.image) or fresh.layout != page.layout
                or fresh.single_draw(index) != button):
            task.log(f"{name} · 免费按钮变化，跳过")
            page = fresh
            continue
        before_count = page.remaining_free(index)
        fresh_count = fresh.remaining_free(index)
        if before_count is not None and fresh_count is not None and before_count != fresh_count:
            task.log(f"{name} · 今日免费次数变化，跳过")
            page = fresh
            continue
        if before_count != fresh_count:
            before_count = None
        task.log(f"{name} · 已核对免费，点击一次")
        entry = submit_once(daily, key, lambda: task.click(button, 3))
        if entry is None:
            continue

        def result(im):
            if name == "普通招募" and (point := new_hero_continue(task.reader, im)):
                return None if hero_dismissed else ("新武将", point)
            if point := reward_exit(task.reader, im):
                return "奖励", point
            return read_page(im)

        # The hero showcase may precede the normal reward. Neither proves a draw.
        for hero_dismissed in (False, True):
            observed = observe(capture, result, attempts=5, matches=1, interval=.45, stop=task.stop)
            image = observed.image
            if not isinstance(observed.value, tuple):
                break
            kind, point = observed.value
            if not verify_once(capture, result, observed.value, previous=image):
                break
            task.click(point)
            if kind == "奖励":
                image = observe(capture, read_page, attempts=5, matches=1, interval=.4,
                                stop=task.stop).image
                break
            task.log(f"{name} · 已核实新武将展示，点底部继续，等待招募结果")
        page = RecruitmentPage(task.reader, image)
        if page.single_draw(index) == "cost":
            daily.confirm(entry)
            task.log(f"{name} · 免费单次已招募，已核实按钮转为收费")
        elif before_count and page.remaining_free(index) == before_count-1:
            fresh = RecruitmentPage(task.reader,task.frame())
            if (fresh_after(page.image,fresh.image) and fresh.layout == page.layout
                    and fresh.remaining_free(index) == before_count-1):
                daily.confirm(entry)
                task.log(f"{name} · 免费单次已招募，已核实今日免费次数 {before_count} → {before_count-1}")
                page = fresh
            else:
                failure(task.log,name,fresh.image,"免费次数变化待核实，保留记录，不再提交")
                page = fresh
                break
        else:
            failure(task.log, name, image, "结果未确认，保留记录，不再提交")
            break

    if paid_pools == len(POOLS):
        task.log("招募 · 两个招募池均暂无免费单次")
    image = page.image
    state = page.layout
    if state and verify_once(capture, lambda im: panel(task.reader, im), state, previous=image):
        task.log("招贤馆 · 结束免费招募检查，返回主页")
        task.click(state[0])
        image = task.frame()
    returned = observe(capture, exit_city, initial=image, attempts=4, interval=.4, matches=1, stop=task.stop)
    if not returned.value:
        failure(task.log, "招贤馆", returned.image, "未确认返回主页", returned.history, returned.elapsed_ms)
        raise ReportRetry("招贤馆未确认返回主页，停止本次招募")
