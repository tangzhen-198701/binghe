"""Finish an active academy research only for a verified report task."""
from contextlib import closing
from dataclasses import dataclass
import re
import time

from daily import Daily
from gameplay import MIN_RESEARCH_MINUTES
from main_task import building_icon, label, safe_use, selected, task_source
from quest import ReportRetry, report_map, task_strips
from speedups import inventory, plan, remaining_seconds, usable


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


def panel_close(lines, image):
    title = label(lines, "科研加速")
    if not title or abs(title[0] - image.shape[1] // 2) > 20:
        return
    point = building_icon(image, "cross") or building_icon(image, "x")
    if point and 188 <= point[0]-title[0] <= 225 and abs(point[1]-title[1]) < 14:
        return point


def read_panel(task):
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
    panel = read_panel(task)
    if not panel:
        task.log("科研 · 未确认科研加速面板、剩余时间或科研专用包，跳过")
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
    close = panel_close(task.reader.labels(image), image)
    if close:
        task.click(close, 1.5)
        image = task.frame()
    if not report_map(image):
        if not task.recover_map:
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
