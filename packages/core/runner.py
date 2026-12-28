from contextlib import closing, nullcontext
import time

from engine import Rules
from home_actions import check_home, home_delay, home_session


class DesktopRules(Rules):
    """Commit the dispatch count and the exact progress to verify in one transaction."""

    def track_report(self, log, *, rotating):
        from quest import Quest, ReportTurn
        self.db.execute("""CREATE TABLE IF NOT EXISTS report_pending(
            id INTEGER PRIMARY KEY CHECK(id=1), level INTEGER, done INTEGER,
            total INTEGER, source TEXT, comparison TEXT)""")
        row = self.db.execute("SELECT level,done,total,source,comparison FROM report_pending").fetchone()
        self.turn = ReportTurn(rotating=rotating)
        if row:
            self.turn.pending = goal = Quest(*row)
            if self.gameplay.bandit_confirm_progress:
                log(f"奏报 · 恢复待核实出征：{goal.source} {goal.level}级流寇 {goal.done}/{goal.total}，核实前不重复派兵")
            else:
                log(f"奏报 · 发现上次出征记录 {goal.source} {goal.level}级流寇 {goal.done}/{goal.total}，本轮重新核对当前队列和任务")
        return self.turn

    def reserve(self, name):
        if self.turn.pending is None:
            raise RuntimeError("未记录出征前进度，停止派兵")
        with self.db:
            self.db.execute("INSERT INTO report_pending VALUES (1,?,?,?,?,?)", self.turn.pending)
            super().reserve(name)

    def confirm_dispatch(self):
        with self.db:
            result = self.db.execute("""DELETE FROM report_pending
                WHERE id=1 AND level=? AND done=? AND total=? AND source=? AND comparison=?""",
                self.turn.pending)
            if result.rowcount != 1:
                raise RuntimeError("待核实的出征记录已变化，停止派兵")


def validate(task):
    if task.get("raid3"):
        if not task["paid"] or task["name"] not in ("贼寇","流寇"):
            raise ValueError("流寇任务配置无效")
        return
    kinds = [s["type"] for s in task["steps"]]
    if (
        len(kinds) < 2
        or kinds[-1] != "完成"
        or any(k not in ("出征", "点击") for k in kinds[:-1])
        or kinds.count("出征") != int(task["paid"])
    ):
        raise ValueError(task["name"] + " 请检查出征步骤及末尾完成凭据")


def _wait_between_reports(task, phone, rules, stop, log, interval):
    """Wake for home shortcuts without starting another report or shifting its deadline."""
    if (interval <= 0 or not task.get("raid3") or getattr(phone, "mode", None) != "background"
            or home_delay() is None):
        return stop.wait(interval)

    deadline = time.monotonic() + interval
    view = None
    while not stop.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        delay = home_delay()
        if delay >= remaining:
            return stop.wait(remaining)
        if delay and stop.wait(delay):
            return True
        if stop.is_set() or time.monotonic() >= deadline:
            break
        if rules.reason(task) not in ("", "已达每日上限"):
            return stop.wait(max(0, deadline - time.monotonic()))
        if view is None:
            from rogue import ReportView
            from browser_connection import PageLoading
            view = ReportView(phone, stop, log)
        try:
            check_home(view.frame(), view.frame, view.tap, stop, log)
        except PageLoading as error:
            log(f"主页 · {error}，稍后复查")
        if home_delay() == 0:
            # An unrelated panel or a loading page does not consume the check.
            if stop.wait(min(30, max(0, deadline - time.monotonic()))):
                return True
    return stop.is_set()


class PollTimer:
    """Only run at round boundaries or during idle waits, on the game worker itself."""
    def __init__(self, stop, callback, seconds, *, immediate=False, clock=time.monotonic):
        self.stop, self.callback, self.seconds, self.clock = stop, callback, seconds, clock
        self.due = clock() + (0 if immediate else seconds)

    def check(self):
        if self.stop.is_set() or self.clock() < self.due:
            return
        self.due = self.clock() + self.seconds
        self.callback()
        # Merge missed ticks. Never queue a second visit behind a slow visit.
        if self.clock() >= self.due:
            self.due = self.clock() + self.seconds

    def wait(self, interval, wait):
        deadline = self.clock() + interval
        if self.due > deadline:
            if wait(interval):
                return True
            # Waking a little late must not push a due visit past the next round.
            self.check()
            return self.stop.is_set()
        self.check()
        while not self.stop.is_set():
            now = self.clock()
            if now >= deadline:
                return False
            if wait(max(0, min(self.due, deadline)-now)):
                return True
            self.check()
        return True

    def standalone(self):
        while not self.stop.is_set():
            self.check()
            if self.stop.wait(max(0, self.due-self.clock())):
                return


def run_task_plan(task, phone, vision, database, stop, log, run_round, *, interval, poll=None, single_round=False):
    """Keep one budget and pending march across ordered rounds on the same connection."""
    rules = DesktopRules(database)
    with closing(rules.db), home_session():
        turn = rules.track_report(log, rotating=True)
        report = dict(task, report_turn=turn)

        def visit_report():
            turn.deferred = False
            cycle([report], phone, vision, rules, stop, log, False)
            return turn

        number = 1
        while not stop.is_set():
            run_round(number, visit_report)
            if stop.is_set():
                return
            if single_round:
                return
            if not rules.gameplay.repeat_task_plan:
                if poll:
                    poll.standalone()
                return
            log(f"第 {number} 轮结束，{interval // 60} 分钟后从首项重新执行")
            def wait(seconds):
                return _wait_between_reports(task, phone, rules, stop, log, seconds)
            if (poll.wait(interval, wait) if poll else wait(interval)):
                return
            number += 1


def run_report(task, phone, vision, database, stop, log, *, preview, scan, interval, audit=None):
    """Standalone continuous report, preview or a single read-only scan."""
    track = not (preview or scan) and task.get("raid3") and getattr(phone, "mode", None) == "background"
    rules = DesktopRules(database) if track else Rules(database)
    with closing(rules.db), home_session():
        if scan:
            from rogue import run_rogue
            run_rogue(dict(task, scan_only=True), phone, vision, rules, stop, log, True)
            return
        if track:
            task = dict(task, report_turn=rules.track_report(log, rotating=False))
        number = 0
        while not stop.is_set():
            number += 1
            with (audit(number) if audit and not preview else nullcontext()) as report:
                if report:
                    report.enter("任务奏报")
                cycle([task], phone, vision, rules, stop, log, preview)
                if report:
                    report.groups["任务奏报"] = "已检查"
            if preview or stop.is_set():
                return
            log(f"奏报 · 本轮结束，{interval // 60} 分钟后重新核对任务和队列")
            if _wait_between_reports(task, phone, rules, stop, log, interval):
                return


def cycle(tasks, phone, vision, rules, stop, log, dry=True, delay=2):
    for item in tasks:
        if item["enabled"]:
            validate(item)

    def frame():
        if stop.is_set():
            raise InterruptedError
        return phone.screen()

    def verify(im, s):
        if not vision.has(im, s, "guard"):
            raise RuntimeError("页面不匹配 " + s["id"])
        return vision.has(im, s, "button")

    def tap(s, key="button", count=False):
        x, y, w, h = s[key]
        if stop.is_set():
            raise InterruptedError
        if count:
            reason = rules.reason(t)
            if reason:
                raise RuntimeError(reason)
            rules.reserve(t["name"])
        phone.click(x + w // 2, y + h // 2)
        if stop.wait(delay):
            raise InterruptedError

    def go_back(task):
        for back in task.get("return", []):
            if not verify(frame(), back):
                raise RuntimeError("返回路径不匹配")
            tap(back)

    for t in sorted(tasks, key=lambda a: a["priority"]):
        name = t["name"]
        reason = rules.reason(t)
        if (reason == "已达每日上限" and t.get("raid3") and not dry
                and getattr(phone, "mode", None) == "background"):
            # Only the dispatch budget was exhausted. The report can still claim rewards.
            t = dict(t, rewards_only=True)
        elif reason:
            log(name + " " + reason)
            continue
        if t.get("raid3"):
            from rogue import run_rogue
            return run_rogue(t, phone, vision, rules, stop, log, dry)
        path = t["steps"]

        for i, s in enumerate(path):
            kind = s["type"]
            im = frame()
            busy = t.get("busy")
            if kind == "出征" and busy and vision.has(im, busy, "guard"):
                if not verify(im, busy) or not verify(frame(), busy):
                    raise RuntimeError("忙碌页面不稳定")
                log(name + " 队伍忙碌，跳过")
                if not dry:
                    tap(busy)
                    go_back(t)
                break
            if not verify(im, s):
                if i == 0:
                    log(name + " 入口不可用")
                    break
                raise RuntimeError("按钮不匹配 " + s["id"])
            if dry:
                log(name + " 入口匹配，仅预览")
                break
            if kind == "完成":
                if i != len(path) - 1:
                    raise ValueError("完成必须在末尾")
                log(name + " 完成")
                return True
            second = frame()
            if not verify(second, s):
                raise RuntimeError("画面变化")
            if kind == "出征":
                for key in ("level", "team", "back"):
                    if not all(vision.has(f, s, key) for f in (im, second)):
                        raise RuntimeError("等级、队伍或取消按钮不匹配")

                def read(f):
                    return tuple(vision.number(f, s[k]) for k in ("energy", "cost"))

                energy, cost = read(im)
                if (energy, cost) != read(second) or cost <= 0:
                    raise ValueError("体力或消耗无法核实")
                reason = rules.reason(t, energy, cost)
                log(f"{name} 体力 {energy} 消耗 {cost} " + reason)
                if reason:
                    tap(s, "back")
                    go_back(t)
                    break
            elif kind != "点击":
                raise ValueError(kind)
            count = kind == "出征" or (not t["paid"] and i == len(path) - 2)
            tap(s, count=count)
    return False
