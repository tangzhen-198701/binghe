"""Finish an active academy research only for a verified report task."""
from contextlib import closing
from dataclasses import dataclass
import re
import time

from game_packs.sgbh.tasks.daily.daily import Daily
from game_packs.sgbh.policies.gameplay import MIN_RESEARCH_MINUTES
from game_packs.sgbh.tasks.report.main_task import building_icon, label, safe_use, selected, task_source
from game_packs.sgbh.tasks.report.quest import ReportRetry, report_map, task_strips
from game_packs.sgbh.tasks.city.speedups import inventory, plan, remaining_seconds, usable


def history_key(source, goal):
    return f"科研加速·{source}·{goal.title}·{goal.done}/{goal.total}"


def charges(items, seconds, reserve):
    if (type(seconds) is not int or seconds <= 0 or type(reserve) is not int
            or reserve < MIN_RESEARCH_MINUTES):
        return []
    return plan(items, (seconds + 59) // 60, reserve, "research")


@dataclass
class Panel:
    image: object
    labels: list
    seconds: int
    items: list
    counts: dict


def panel_close(lines, image, heading="科研加速"):
    if not isinstance(lines,(list,tuple)):
        return
    title = label(lines, heading)
    if not title or abs(title[0] - image.shape[1] // 2) > 20:
        return
    point = building_icon(image, "cross") or building_icon(image, "x")
    if point and 188 <= point[0]-title[0] <= 225 and abs(point[1]-title[1]) < 14:
        return point


def academy_accel(reader, image):
    from game_packs.sgbh.tasks.beacon.beacon import locate
    from game_packs.sgbh.vision.task_guides import near_target
    # The pulsing guide covers the right chevron and part of the label.
    # Require the academy title and either the label or the adjacent
    # research flag in the same four-button menu. Never tap the flag.
    point = locate(image, "research_accel", (200, 315, 413, 707), .74)
    if point:
        x, y = point
        if (reader.read(image, (x-81, y-197, 105, 40), 3) == "太学院"
                and (locate(image, "academy_research_flag", (x+32, y-73, x+87, y-14), .87)
                     or reader.read(image, (x-34, y+17, 68, 35), 3).strip("`.,") == "加速"
                     or locate(image, "research_accel_label", (x-13, y+18, x+21, y+45), .85)
                     or near_target(image,point,32))):
            return point
    else:
        # When the guide hides the right chevron, anchor on the neighbouring
        # research flag and verify the visible left chevron at its exact offset.
        from game_packs.sgbh.tasks.report.quest import game_sample, match_icon
        flag = locate(image, "academy_research_flag", (295,420,371,500), .90)
        if not flag:
            return
        x,y = flag[0]-60, flag[1]+44
        if not near_target(image,(x,y),22):
            return
        left = game_sample("research_accel")[:,:20]
        hit = match_icon(image[y-20:y+21,x-21:x+6],left,.65,(1,))
        if (hit and abs(hit[0]-13)<=1 and abs(hit[1]-20)<=1
                and all(reader.read(image,(x-81,y-197,105,40),s) == "太学院" and
                        reader.read(image,(x+29,y-31,71,31),s) == "研究" for s in (3,4))):
            return x,y


def idle_academy(reader, image):
    # Only the three-button menu has 升级 directly beneath the academy.
    return (reader.read(image,(206,310,75,34),3) == "太学院"
            and any(reader.read(image,(123,496,66,30),s).strip("·.-") == "详情" for s in (3,4,5))
            and reader.read(image,(205,528,65,28),3) == "升级"
            and not academy_accel(reader,image))


def academy_menu_close(reader, image):
    from game_packs.sgbh.tasks.city.troop_training import blank_snow_below
    point = academy_accel(reader,image)
    if not point and idle_academy(reader,image):
        point = (238,505)
    if point:
        return blank_snow_below(image,point)


def read_panel(task, *, from_report=False):
    image = task.frame()
    if from_report:
        previous = None
        for attempt in range(7):
            point = academy_accel(task.reader, image)
            if point and point == previous:
                task.log("科研 · 已定位太学院，打开加速面板")
                task.click(point, 1.5)
                image = task.frame()
                break
            if not point:
                labels = task.reader.labels(image)
                if panel_close(labels, image):
                    break
                # Give a delayed radial menu two more frames, never another tap.
                if attempt == 4 and not any(t == "太学院" or t == "加速" for t,_,_ in labels):
                    break
            previous = point
            if attempt < 6:
                if task.stop.wait(.25):
                    raise InterruptedError
                image = task.frame()
    lines = task.reader.labels(image)
    if not panel_close(lines, image):
        return
    x, y = label(lines, "科研加速")
    # Include the day prefix on long jobs. Never read the slider's 总时间 here.
    timers = [remaining_seconds([(task.reader.read(image,(x-123,y+43,246,36),s),0,0)])
              for s in (3,4,5)]
    valid = [t for t in timers if t is not None]
    if len(valid) < 2 or len(set(valid)) != 1 or not valid[0]:
        return
    items = inventory(image, research_reader=task.reader)
    counts = usable(items, "research")
    if counts and all(y+110 < i.point[1] < y+230 for i in items if i.kind == "research"):
        return Panel(image, lines, valid[0], items, counts)


def use_packs(task, daily, key):
    reserve = task.policy.research_speed_reserve_minutes
    panel = read_panel(task, from_report=True)
    if not panel:
        return
    total = sum(m*n for (_,m),n in panel.counts.items())
    task.log(f"科研 · 专用包共 {total} 分钟，保留 {reserve} 分钟，完成需 {(panel.seconds+59)//60} 分钟")
    entry = None
    for _ in range(2):  # at most one charge per denomination
        batches = charges(panel.items, panel.seconds, reserve)
        if not batches:
            task.log("科研 · 保留后无法凑齐本次所需时长，不使用加速包")
            return
        kind, minutes, count = batches[0]
        item = next(i for i in panel.items if (i.kind,i.minutes) == (kind,minutes))
        if not selected(panel.image, item):
            task.click(item.point, .7)
        fresh = read_panel(task)
        if (not fresh or fresh.counts != panel.counts
                or not panel.seconds-15 <= fresh.seconds <= panel.seconds):
            task.log("科研 · 库存或倒计时复核未通过，停止加速")
            return
        # A minute can tick over while selecting the stack. Reprice the whole job.
        batches = charges(fresh.items, fresh.seconds, reserve)
        if not batches or batches[0][:2] != (kind,minutes):
            task.log("科研 · 所需道具已变化，等待下次检查")
            return
        count = batches[0][2]
        active = [i for i in fresh.items if selected(fresh.image, i)]
        if len(active) != 1 or active[0] != item:
            task.log("科研 · 未确认选中指定科研专用包，跳过")
            return
        choice = safe_use(fresh.image, item, task.reader, item.count,
                          category="research", labels=fresh.labels)
        # The max slider sometimes rounds down. Wait for the actual timer
        # to cross the minute, then reprice and recheck before any submission.
        seconds = fresh.seconds % 60
        if (choice and minutes == 1 and len(batches) == 1 and count > 1
                and choice[1] == count-1 and 0 < seconds <= 30):
            task.log(f"科研 · 滑块少 1 分钟，等待 {seconds+1} 秒后重新核对")
            if task.stop.wait(seconds+1):
                raise InterruptedError
            updated = read_panel(task)
            if (not updated or updated.counts != fresh.counts
                    or not fresh.seconds-seconds-15 <= updated.seconds <= fresh.seconds-seconds
                    or charges(updated.items,updated.seconds,reserve) != [(kind,minutes,count-1)]
                    or [i for i in updated.items if selected(updated.image,i)] != [item]):
                task.log("科研 · 等待后库存、倒计时或选择变化，不使用加速包")
                return
            count -= 1
            choice = safe_use(updated.image, item, task.reader, item.count,
                              category="research", labels=updated.labels)
        if not choice or choice[1] != count:
            task.log(f"科研 · 未确认蓝色使用按钮、{count} 件道具及对应总时间，跳过")
            return
        if entry is None:
            entry = daily.record(key)
        task.log(f"科研 · 使用 {count} 个 {minutes} 分钟专用包")
        sent = time.monotonic()
        task.click(choice[0], 1.5)
        if len(batches) == 1:
            task.log("科研 · 已提交，返回奏报核对进度")
            return entry
        expected = fresh.counts.copy()
        expected[kind,minutes] -= count
        if not expected[kind,minutes]:
            del expected[kind,minutes]
        left = fresh.seconds - minutes*count*60
        panel = read_panel(task)
        if (not panel or panel.counts != expected
                or not left-(time.monotonic()-sent)-10 <= panel.seconds <= left):
            task.log("科研 · 未核实首批扣量和倒计时变化，不追加、不重试")
            return


def accelerate(task, daily, key):
    entry = use_packs(task, daily, key)
    image = task.frame()
    lines = task.reader.labels(image)
    close = panel_close(lines, image)
    if not entry and not close and not any(t in ("科研加速","建造加速","练兵加速") for t,_,_ in lines):
        point = academy_menu_close(task.reader,image)
        if point and not task.stop.wait(.35):
            image = task.frame()
            if academy_menu_close(task.reader,image) == point:
                task.log("科研 · 核实太学院环形菜单和空白雪地，收起菜单")
                task.click(point,1)
                image = task.frame()
        elif not any("加速" in t for t,_,_ in lines):
            task.log("科研 · 未确认科研加速面板，跳过")
    if close:
        task.click(close, 1.5)
        image = task.frame()
    if not report_map(image):
        if not task.recover_map:
            if entry is None and not close:
                from infrastructure.frame_diagnostics import failure
                failure(task.log, "科研", image, "未核实加速面板或返回地图，不追加操作")
            raise ReportRetry("科研 · 等待返回地图后核对任务")
        task.recover_map(wait_queue=False)
    return entry


def check_progress(task, phone, image, title):
    """Observe the original row before reward collection can remove it."""
    source, before, entry = task.research_check
    for box, y, scales in task_strips(image):
        if task_source(title, y) != source:
            continue
        for scale in scales:
            text = task.reader.read(image, box, scale)
            match = re.fullmatch(rf"{before.title}(\d+)/{before.total}", text)
            if match and before.done < int(match[1]) <= before.total:
                daily = Daily(phone, task.reader, stop=task.stop, log=task.log)
                with closing(daily.db):
                    daily.confirm(entry)
                task.log(f"科研 · {before.title} 进度 {before.done} → {match[1]}/{before.total}")
                task.research_check = None
                return
            if text and "研究" not in text:
                break
