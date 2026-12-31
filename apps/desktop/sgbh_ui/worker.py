"""Execute one confirmed SGBH plan in the isolated account worker."""
from contextlib import closing
import json
import os
import sys
import threading
import time


def run_turn(job, base, events):
    from scheduler import rotation
    from browser_connection import BrowserConnection
    from device import Vision
    from infrastructure.diagnostics import configure
    from game_packs.sgbh.policies.gameplay import load_rules, rule_session
    from game_packs.sgbh.navigation.home_actions import home_session
    from game_packs.sgbh.execution.poll_clock import skip_browser
    from sgbh_ui.desktop_runtime import DesktopExecutor
    from game_packs.sgbh.navigation.web_ready import wait_ready

    key = rotation.account_key(job["key"])
    if os.environ.get("ICE_ROTATION_KEY") != key:
        raise ValueError("浏览器账号编号不一致")
    policy = load_rules().for_task(job["overrides"])
    if repr(policy) != job["policy"]:
        raise ValueError("玩法设置已变化，请重新确认")
    state = base / "profiles" / "accounts" / key
    rotation.account_state = state
    state.mkdir(parents=True, exist_ok=True)
    log_dir = state / "logs"
    configure(log_dir)
    if skip_browser(job, state, policy, events.put):
        return
    templates = base / "profiles"
    executor = DesktopExecutor(events, profiles=state, vision=Vision(templates))
    executor.account = key
    executor.account_label = job.get("label", "")
    executor.templates = templates
    if not job["preview"]:
        from game_packs.sgbh.tasks.hero.hero_plan import Turn
        rotation.hero_turn = Turn(state, events.put)

    def listen():
        try:
            if os.read(sys.stdin.fileno(), 1) == b"T":
                executor.events.interrupt_reason = "单轮超时"
        finally:
            executor.stop.set()

    threading.Thread(target=listen, daemon=True).start()
    with rule_session(policy), home_session(), closing(
        BrowserConnection("background", headless=job["headless"], log_dir=log_dir)
    ) as browser:
        browser.quality_log = events.put
        events.put("等待游戏就绪")
        wait_ready(browser, browser.capture_game, lambda frame: True, executor.stop, events.put)
        if executor.stop.is_set():
            raise InterruptedError
        if job["preview"]:
            events.put("只读连接成功 · 已取得游戏画面，未核对角色")
            return
        if job.get("hero_scan"):
            from game_packs.sgbh.tasks.hero.hero_walk import scan_account
            with executor.daily_session(browser) as daily:
                scan_account(daily, force=True)
            return
        # Acquire the Chrome profile lock before writing any account state.
        (state / "tasks.json").write_text(json.dumps([job["report"]], ensure_ascii=False), encoding="utf8")
        poll = job["polling"]
        last = state / "last_poll"
        if poll and last.exists() and time.time() - last.stat().st_mtime < policy.poll_interval_seconds:
            events.put("轮询间隔未到，本轮跳过轮询")
            poll = None
        if job["plan"] or poll:
            plan = [(name, tuple(items)) for name, items in job["plan"]]
            executor.execute_plan(browser, plan, job["task"], job["interval"],
                                  polling=poll, single_round=True)
        if executor.stop.is_set():
            raise InterruptedError
        if poll:
            last.touch()
