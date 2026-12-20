import sqlite3
from datetime import datetime
from gameplay import current_rules


def in_window(window, minute=None):
    if not window:
        return True
    left, right = window.split("-")

    def parse(value):
        dt = datetime.strptime(value, "%H:%M")
        return dt.hour * 60 + dt.minute

    start, end = parse(left), parse(right)
    if minute is None:
        now = datetime.now()
        minute = now.hour * 60 + now.minute
    return start <= minute < end if start < end else minute >= start or minute < end


from datetime import date


class Rules:
    def __init__(self, path, today=date.today):
        self.gameplay = current_rules()
        self.db = sqlite3.connect(path)
        self.today = today
        self.active = set()
        self.active_day = today()
        self.db.execute("CREATE TABLE IF NOT EXISTS runs(day TEXT,name TEXT)")

    def count(self, name):
        return self.db.execute(
            "SELECT count(*) FROM runs WHERE day=? AND name=?",
            (str(self.today()), name),
        ).fetchone()[0]

    def reserve(self, name):
        with self.db:
            self.db.execute("INSERT INTO runs VALUES (?,?)", (str(self.today()), name))

    def confirm_dispatch(self):
        """The command-line runner also releases its pending marker here."""

    def reason(self, task, energy=None, cost=None):
        today = self.today()
        if today != self.active_day:
            self.active.clear()
            self.active_day = today
        if not task["enabled"]:
            return "未启用"
        if not in_window(task.get("window")):
            self.active.discard(task["name"])
            return "不在执行时段"
        if self.count(task["name"]) >= task["limit"]:
            return "已达每日上限"
        if energy is not None:
            keep = task["keep"]
            if task.get("raid3"):
                keep = max(self.gameplay.stamina_reserve, keep)
            if energy - cost < keep:
                self.active.discard(task["name"])
                return "体力不足，保留%d" % keep
            if task["name"] not in self.active and energy < task.get("start", 0):
                return "未达到开始体力"
            self.active.add(task["name"])
        return ""
