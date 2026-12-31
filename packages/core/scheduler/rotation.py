"""Fair, work-conserving account rotation. One worker owns one whole turn."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import re
import time


def account_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"A|B|slot-[1-9][0-9]*", key):
        raise ValueError("账号目录编号无效")
    return key


def chrome_directory(local, key):
    if not Path(local).is_absolute():
        raise ValueError("无法定位 Chrome 数据目录")
    return Path(local) / "IceAgeAutoCompanion" / "DualLoginTest" / account_key(key)


@dataclass(frozen=True)
class Rotation:
    concurrency: int = 3
    minutes: int = 20
    cooldown: int = 5
    stagger: int = 3
    repeat: bool = True

    def __post_init__(self):
        for value, low, high, label in (
            (self.concurrency, 1, 30, "并发数"),
            (self.minutes, 1, 1440, "单轮分钟"),
            (self.cooldown, 0, 1440, "复查分钟"),
            (self.stagger, 0, 300, "启动间隔秒"),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{label}须在 {low}～{high} 之间")
        if type(self.repeat) is not bool:
            raise ValueError("循环开关无效")


def rotate(keys, settings, stop, hours, execute, report, clock=time.monotonic):
    keys = tuple(keys)
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("请选择账号且不要重复")
    waiting = deque((account_key(k), 0) for k in keys)
    active = {}
    deadline = clock() + hours * 3600
    next_launch = 0
    with ThreadPoolExecutor(max_workers=settings.concurrency) as pool:
        try:
            while (waiting or active) and not stop.is_set() and clock() < deadline:
                for key, future in list(active.items()):
                    if not future.done():
                        continue
                    del active[key]
                    try:
                        future.result()
                    except Exception as error:
                        report(key, "暂停 · " + str(error))
                        continue
                    if settings.repeat:
                        waiting.append((key, clock() + settings.cooldown * 60))
                        report(key, "本轮结束 · 等待复查")
                    else:
                        report(key, "本轮结束")
                now = clock()
                if (waiting and len(active) < settings.concurrency
                        and now >= max(next_launch, waiting[0][1]) and not stop.is_set()):
                    key, _ = waiting.popleft()
                    report(key, "启动中")
                    active[key] = pool.submit(execute, key, stop, settings.minutes * 60)
                    next_launch = now + settings.stagger
                    continue
                stop.wait(0.2)
        finally:
            stop.set()
    for key in active:
        report(key, "已停止 · 请核对最后操作")
    for key, _ in waiting:
        report(key, "已停止")


# Only the isolated account worker sets this before creating any game sessions.
# Nested tasks can construct their own Daily instances with shared PNG paths.
account_state = None
