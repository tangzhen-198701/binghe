"""Opt-in live check of one saved five-group plan. No Tk window or login fallback."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import threading
import time


BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE / p) for p in ("apps/desktop", "packages/core", "packages/device")]


class RotationComplete(Exception):
    """The scheduler reached daily tasks again, before any second-round action."""


class Trace:
    def __init__(self, expected, log):
        self.expected = [(1, name) for name in expected] + [(2, expected[0])]
        self.entered = []
        self.log = log

    def put(self, event):
        if isinstance(event, str):
            self.log(event)
            return
        name, status = event
        if status not in ("待执行", "执行中"):
            self.log(f"{name} · {status}")

    def before_step(self, number, name):
        self.entered.append((number, name))
        if self.entered != self.expected[:len(self.entered)]:
            raise RuntimeError("任务顺序不符，停止实测")
        if self.entered == self.expected:
            raise RotationComplete


def saved_plan():
    import app
    from task_board import plan_rows

    policy = app.load_rules()
    tasks = json.loads(app.file.read_text(encoding="utf-8-sig"))
    task, = [item for item in tasks if item.get("name") == "贼寇"]
    rows = plan_rows(task["desktop_plan"], policy.task_order)
    plan = [(name, tuple(items)) for name, (enabled, _, items) in rows.items()
            if enabled and (not app.TASK_OPTIONS[name] or items)]
    if [name for name, _ in plan] != list(app.TASK_OPTIONS) or not policy.repeat_task_plan:
        raise ValueError("仅实测按默认顺序勾选全部五组的循环计划")
    if not all(task.get(k) is True for k in ("enabled", "raid3", "continuous", "use_free_slot")):
        raise ValueError("当前奏报设置不适合组合实测")
    if type(task["interval"]) is not int or not 1 <= task["interval"] <= 60:
        raise ValueError("空闲复查间隔无效")
    if (app.root / "dispatch.pending").exists():
        raise RuntimeError("另一个出征流程有待确认记录，暂不启动")
    app.validate(task)
    app.vision.preflight([task])
    with closing(app.Reader()) as reader:
        reader.check_available()
    return policy.for_task(task), task, plan


def run(*, execute):
    import app
    from browser_connection import BrowserConnection
    from home_actions import home_session
    from quest import welcome
    from town_queue import queue_map
    from web_ready import wait_ready

    policy, task, plan = saved_plan()
    profile = Path(os.environ["LOCALAPPDATA"]) / "IceAgeAutoCompanion" / "Chrome"
    if not (profile / "Default").is_dir():
        raise RuntimeError("当前运行环境没有原专用 Chrome 配置，不新建窗口或登录")

    def log(message):
        print(time.strftime("%H:%M:%S"), message, flush=True)
        if execute:
            app.logger.info("%s", message)

    trace = Trace([name for name, _ in plan], log)
    executor = app.PlanExecutor(trace)
    timer = threading.Timer(min(1200, policy.report_hours * 3600), executor.stop.set)
    timer.daemon = True
    timer.start()
    try:
        with app.rule_session(policy), home_session(), closing(
                BrowserConnection("background", headless=True)) as browser:
            browser.quality_log = log
            wait_ready(browser, lambda: browser.screen(game_only=True),
                       lambda im: queue_map(im) or welcome(im), executor.stop, log)
            log("已核实地图或离线收益画面")
            if not execute:
                return
            try:
                executor.execute_plan(browser, plan, task, task["interval"] * 60,
                                      before_step=trace.before_step)
            except RotationComplete:
                log("实测结束 · 已回到每日任务，第二轮尚未操作")
                return
            raise RuntimeError("实测已停止，尚未确认回到第二轮")
    finally:
        timer.cancel()
        executor.stop.set()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read-only", action="store_true", help="仅连接并检查地图，不做游戏操作")
    mode.add_argument("--execute-one-round", action="store_true",
                      help="正式执行保存的五组任务，可能消耗游戏体力、道具和资源，到第二轮首项前停止")
    args = parser.parse_args()
    run(execute=args.execute_one_round)
