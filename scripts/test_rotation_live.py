"""Opt-in live check of one saved five-group plan. No Tk window or login fallback."""
import argparse
from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading
import time


BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE / p) for p in ("apps/desktop", "packages/core", "packages/device")]


from game_packs.sgbh.tasks.daily.daily import Reader
from sgbh_ui.desktop_runtime import DesktopExecutor
from device import Vision
from infrastructure.diagnostics import configure
from game_packs.sgbh.policies.gameplay import TASK_OPTIONS, load_rules, rule_session
from game_packs.sgbh.policies.plan_settings import MAP_OPTIONS, plan_rows, poll_options
from game_packs.sgbh.execution.runner import validate

root = BASE / "profiles"
vision = Vision(root)
logger = configure(BASE / "logs")


def chrome_profile():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        if not local or not Path(local).is_absolute():
            raise RuntimeError("无法定位专用 Chrome 配置")
        directory = Path(local)
    elif sys.platform == "darwin":
        directory = Path.home() / "Library" / "Application Support"
    else:
        xdg = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        directory = xdg if xdg.is_absolute() else Path.home() / ".config"
    return directory / "IceAgeAutoCompanion" / "Chrome"


class RotationComplete(Exception):
    """The scheduler reached the first group again, before any second-round action."""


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


def saved_plan(*, daily_report=False):

    policy = load_rules()
    tasks = json.loads((root / "tasks.json").read_text(encoding="utf-8-sig"))
    task, = [item for item in tasks if item.get("name") == "贼寇"]
    rows = plan_rows(task["desktop_plan"], policy.task_order)
    plan = [(name, tuple(items)) for name, (enabled, _, items) in rows.items()
            if enabled and (not TASK_OPTIONS[name] or items)]
    if daily_report:
        if "每日必做" not in dict(plan).get("每日任务", ()) or "任务奏报" not in dict(plan):
            raise ValueError("需启用每日必做和任务奏报")
        children = task["desktop_plan"]["每日任务"].get("daily_items")
        if children == []:
            raise ValueError("每日必做未选子项")
        plan = [("每日任务", ("每日必做", *(children or ()))), ("任务奏报", ())]
        policy = replace(policy, repeat_task_plan=False)
    elif {name for name, _ in plan} != set(TASK_OPTIONS) or not policy.repeat_task_plan:
        raise ValueError("仅实测已勾选全部五组的循环计划")
    if not all(task.get(k) is True for k in ("enabled", "raid3", "continuous", "use_free_slot")):
        raise ValueError("当前奏报设置不适合组合实测")
    if type(task["interval"]) is not int or not 1 <= task["interval"] <= 60:
        raise ValueError("空闲复查间隔无效")
    if (root / "dispatch.pending").exists():
        raise RuntimeError("另一个出征流程有待确认记录，暂不启动")
    validate(task)
    vision.preflight([task])
    with closing(Reader()) as reader:
        reader.check_available()
    return policy.for_task(task), task, plan


def run(*, execute, beacon_first=False, capture_issues=False, include_poll=False, saved_order=False, daily_report=False):
    from browser_connection import BrowserConnection, PageLoading
    from game_packs.sgbh.navigation.home_actions import home_session
    from game_packs.sgbh.tasks.report.quest import welcome
    from game_packs.sgbh.navigation.town_queue import queue_map
    from game_packs.sgbh.navigation.web_ready import reload_map, wait_ready

    if daily_report and (include_poll or beacon_first or saved_order):
        raise ValueError("两组单轮实测不能和其他顺序或轮询选项混用")
    policy, task, plan = saved_plan(daily_report=True) if daily_report else saved_plan()
    poll = None
    if include_poll:
        order = ("每日任务", "商队", "烽火台", "寻宝", "任务奏报")
        if not saved_order:
            plan = sorted(plan, key=lambda row: order.index(row[0]))
        poll = poll_options(task.get("desktop_poll"), task.get("desktop_plan"), policy.building_order)
        if not poll["enabled"]:
            raise ValueError("轮询任务已关闭")
        if not poll["alliance"]:
            poll["items"] = [k for k in poll["items"] if k in MAP_OPTIONS]
        poll["refill"] = policy.build_refill
        policy = replace(policy, repeat_task_plan=False)
    if beacon_first and not saved_order:
        plan = sorted(plan, key=lambda row: row[0] != "烽火台")
    profile = chrome_profile()
    if not (profile / "Default").is_dir():
        raise RuntimeError("当前运行环境没有原专用 Chrome 配置，不新建窗口或登录")

    browser = None
    def log(message):
        print(time.strftime("%H:%M:%S"), message, flush=True)
        if execute:
            logger.info("%s", message)
        if (capture_issues and browser and browser.latest_frame and
                any(word in message for word in ("升星", "推荐战力", "调兵", "已提交出征", "不明", "跳过", "未核实", "未确认", "暂缓", "暂不", "未读清", "未能", "未找到", "未识别", "未发现", "没有", "等待地图", "异常", "不足", "无可操作条目"))):
            import cv2
            directory = BASE / "debug" / "rotation"
            try:
                directory.mkdir(parents=True, exist_ok=True)
                path = directory / (time.strftime("%Y%m%d-%H%M%S") + f"-{time.monotonic_ns()}.png")
                cv2.imencode(".png", browser.latest_frame[1])[1].tofile(path)
            except (OSError, cv2.error) as exc:
                print("诊断截图保存失败", exc, flush=True)

    trace = Trace([name for name, _ in plan], log)
    class SinglePollExecutor(DesktopExecutor):
        def polling_step(self, browser, config):
            super().polling_step(browser, config)
            raise RotationComplete

    executor = (SinglePollExecutor if poll else DesktopExecutor)(trace, profiles=root, vision=vision)
    timer = threading.Timer(min(3600 if poll else 1200, policy.report_hours * 3600), executor.stop.set)
    timer.daemon = True
    timer.start()
    try:
        with rule_session(policy), home_session(), closing(
                BrowserConnection("background", headless=True)) as browser:
            browser.quality_log = log
            def capture():
                return browser.screen(game_only=True)
            def ready(im):
                return queue_map(im) or welcome(im)
            try:
                wait_ready(browser, capture, ready, executor.stop, log, retry_network=execute)
            except PageLoading:
                if not execute or executor.stop.is_set() or browser.latest_frame:
                    raise
                log("首帧未就绪 · " + browser.request("surfaceStatus") + "，仅刷新一次")
                reload_map(browser, capture, ready, executor.stop, log)
            log("已核实地图或离线收益画面")
            if not execute:
                return
            try:
                executor.execute_plan(browser, plan, task, task["interval"] * 60,
                                      before_step=trace.before_step, **({"polling": poll} if poll else {}))
            except RotationComplete:
                log("实测结束 · 已执行五组和一次轮询" if poll else f"实测结束 · 已回到{plan[0][0]}，第二轮尚未操作")
                return
            except Exception:
                log("实测异常，保留最后画面")
                raise
            if daily_report and not executor.stop.is_set() and trace.entered == trace.expected[:-1]:
                log("实测结束 · 每日必做、任务奏报均已检查，未启动第二轮")
                return
            raise RuntimeError("实测已停止，尚未确认回到第二轮")
    finally:
        timer.cancel()
        executor.stop.set()


if __name__ == "__main__":
    os.chdir(BASE)
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--read-only", action="store_true", help="仅连接并检查地图，不做游戏操作")
    mode.add_argument("--execute-one-round", action="store_true",
                      help="正式执行保存的五组任务，可能消耗游戏体力、道具和资源，到第二轮首项前停止")
    parser.add_argument("--beacon-first", action="store_true", help="仅本次实测先运行烽火台，不改桌面排序")
    parser.add_argument("--include-poll", action="store_true", help="仅本次按每日、商队、烽火台、寻宝、奏报顺序执行，再等一次轮询后退出")
    parser.add_argument("--capture-issues", action="store_true", help="在本地 debug/rotation 记录异常时的游戏画面")
    parser.add_argument("--saved-order", action="store_true", help="按桌面保存的顺序执行，覆盖实测顺序")
    parser.add_argument("--daily-report", action="store_true", help="只运行每日必做及任务奏报一次，不轮询")
    args = parser.parse_args()
    run(execute=args.execute_one_round, beacon_first=args.beacon_first, capture_issues=args.capture_issues,
        include_poll=args.include_poll, saved_order=args.saved_order, daily_report=args.daily_report)
