"""Per-account rolling intervals in daily/history.db, independent of daily quotas."""
from contextlib import closing
from datetime import datetime
import math
import sqlite3
import time

from game_packs.sgbh.policies.gameplay import HEAL_POLL, WORK_POLL


def duration(seconds):
    return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"


def waiting(db, label, interval, now):
    # Read-only even before the first check, also used before launching Chrome.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='poll_checks'").fetchone():
        return
    row = db.execute("SELECT started FROM poll_checks WHERE task=?", (label,)).fetchone()
    if row is None:
        return
    started = row[0]
    if not isinstance(started, (float, int)) or not math.isfinite(started) or not 0 <= started <= now:
        return f"{label} · 上次检查时间异常，请核实系统时间，暂缓"
    elapsed = now - started
    if elapsed < interval:
        return (f"{label} · 距上次检查 {duration(int(elapsed))}，"
                f"剩余 {duration(math.ceil(interval-elapsed))}，跳过本轮")


def run_check(d, label, interval, action):
    """Start at the city check. Commit once on a verified result or before the first submission."""
    started = time.time()
    saved = False

    def checked():
        nonlocal saved
        if saved:
            return
        d.ensure_active()
        d.db.execute("CREATE TABLE IF NOT EXISTS poll_checks(task TEXT PRIMARY KEY, started REAL NOT NULL)")
        d.db.execute("INSERT OR REPLACE INTO poll_checks(task, started) VALUES(?,?)", (label, started))
        saved = True
        due = datetime.fromtimestamp(math.ceil(started + interval))
        d.report(f"{label} · 下次检查时间 {due:%Y-%m-%d %H:%M:%S}")

    d.report(f"{label} · 首次检查或间隔已到，开始城内检查")
    try:
        action(checked)
    finally:
        if not saved:
            d.report(f"{label} · 本次未确认检查结果，未开始计时，下轮可重试")


def skip_browser(job, state, policy, log):
    """Only a poll-only turn with no other work can be skipped before taking the profile lock."""
    if job["preview"] or job.get("hero_scan") or job["plan"] or job["task"]:
        return False
    poll = job["polling"]
    if not poll or poll["alliance"] or not poll["items"]:
        return False
    intervals = dict(policy.poll_task_intervals)
    items = set(poll["items"])
    if (not items <= intervals.keys() or (HEAL_POLL in items and not policy.free_healing)
            or (WORK_POLL in items and not policy.resident_work)):
        return False
    path = state / "daily" / "history.db"
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.2)) as db:
            now = time.time()
            messages = [waiting(db, label, seconds, now)
                        for label, seconds in intervals.items() if label in poll["items"]]
    except sqlite3.Error:
        # The normal worker will check again under the browser profile lock.
        return False
    if not all(messages):
        return False
    for message in messages:
        log(message)
    log("轮询任务 · 本轮没有到期项目，未启动浏览器")
    return True
