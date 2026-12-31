"""One live visit through the desktop polling path, without changing saved selections."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime
import os
from pathlib import Path
import sys
import threading
import sqlite3
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / path) for path in ("packages/core", "packages/device")]

from browser_connection import BrowserConnection
from game_packs.sgbh.tasks.daily.daily import Daily, Reader
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.navigation.home_actions import home_session
from game_packs.sgbh.execution.polling import run_poll
from game_packs.sgbh.tasks.report.quest import welcome
from game_packs.sgbh.navigation.town_queue import queue_map
from game_packs.sgbh.navigation.web_ready import wait_ready


def check_failed(message):
    return message.startswith("训兵 ·") and any(word in message for word in
        ("结果不明", "未核实最高", "资源不足", "等待复查", "未读清",
         "开训结果待核实", "未确认队列栏"))


def retry_delay():
    # Honour the same guard as collect_and_train even after a stopped test.
    path = ROOT / "profiles/runs.db"
    if not path.exists():
        return 0
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"troop_training", "troop_checked"} <= tables:
            return 0
        stamp, = db.execute("SELECT MAX(stamp) FROM troop_training JOIN troop_checked USING(camp) "
                            "WHERE state IN ('claiming','collected')").fetchone()
        return max(0, min(300, (stamp or 0) + 300 - int(time.time())))


def main():
    os.chdir(ROOT)
    stop = threading.Event()
    policy = replace(current_rules(), training_refill=False, train_idle_camps=False)
    config = dict(items=["领兵续训"], alliance=False, order=policy.building_order)
    with (ROOT / "logs/claim-live.log").open("a", encoding="utf8") as out:
        def log(message):
            line = f"{datetime.now():%F %T} {message}"
            print(line, flush=True)
            print(line, file=out, flush=True)

        def halt():
            raise RuntimeError("未确认当前地图，结束本次检查")

        log("单次轮询 · 可领取欢迎回家离线收益，领兵续训，不补资源、不加速。Ctrl+C 停止。")
        try:
            delay = retry_delay()
            if delay:
                log(f"保留上次领取记录，等待 {delay} 秒后重新核实队列")
                time.sleep(delay)
            with rule_session(policy), home_session(), closing(Reader()) as reader, \
                    closing(BrowserConnection("background")) as browser:
                def report(message):
                    log(message)
                    if message.startswith("训兵 ·") and "最高已解锁兵种" in message:
                        failure(log, "单次训兵", d.last, "核对已选兵种和普通训练数量")
                    if check_failed(message):
                        failure(log, "单次训兵", d.last, "已停止，等待核实")
                        raise RuntimeError(message)

                d = Daily(browser, reader, stop=stop, log=report)
                with closing(d.db):
                    wait_ready(browser, browser.capture_game, lambda im: queue_map(im) or welcome(im), stop, log)
                    run_poll(d, config, ROOT / "profiles/runs.db", halt)
        except Exception as error:
            traceback.print_exc(file=out)
            log(f"验证停止 · {error}，详情见 logs/claim-live.log")
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
