"""One serialized visit. All ordinary tasks have yielded the game view."""
from contextlib import closing
from dataclasses import replace
import sqlite3
import time

from game_packs.sgbh.tasks.city.academy import run_research
from game_packs.sgbh.tasks.alliance.alliance_daily import run_alliance
from game_packs.sgbh.tasks.beacon.beacon import sample
from game_packs.sgbh.tasks.city.city_build import dismiss, move, run_build
from game_packs.sgbh.execution.errors import ManualDecision, Pause
from game_packs.sgbh.tasks.daily.daily import daily_actions, daily_targets
from infrastructure.frame_diagnostics import failure
from game_packs.sgbh.policies.gameplay import CAMPAIGN_POLL, MARCH_POLL, RECRUIT_POLL, MENGHUO_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, WORK_POLL, building_order, current_rules, rule_session
from game_packs.sgbh.navigation.home_actions import gift_result, on_entry
from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.city.healing import run_healing
from game_packs.sgbh.tasks.daily.mail_rewards import run_mail
from game_packs.sgbh.tasks.events.poll_campaign import run_campaign
from game_packs.sgbh.execution.poll_clock import run_check, waiting
from game_packs.sgbh.tasks.city.resident_work import run_resident_work
from game_packs.sgbh.tasks.report.quest import ReportRetry, control, enter_world, match_icon, return_to_town, town_button, welcome
from game_packs.sgbh.navigation.town_queue import _collapse, queue_map
from game_packs.sgbh.tasks.city.troop_training import collect_and_train, training_page


def home_shortcuts(d, gift, help_ally, *, existing_reward=None):
    def reward(im):
        text = d.reader.read(im, (42, 99, 393, 306), 3)
        if ("藏宝图" in text or "寻宝图" in text or
                match_icon(im[150:396, 135:341], sample("poll_treasure"), .77, (.8, .9, 1, 1.1, 1.2, 1.3))):
            d.report("居民献礼 · 已获得藏宝图，寻宝任务可以前往寻宝")
    with rule_session(replace(current_rules(), home_gift=gift, home_help=help_ally, march_gift=False)):
        if existing_reward is not None:
            # Recovery may close this reward, never open another gift.
            d.last = on_entry(existing_reward, d.frame, d.tap, d.stop, d.log, timed=False, on_reward=reward)
        else:
            d.last = on_entry(d.frame(), d.frame, d.tap, d.stop, d.log, on_reward=reward)


def march_rewards(d):
    # The march header is on the world map. Restore the original map after checking.
    inside = queue_map(d.last) == "城内"
    if inside:
        d.last = enter_world(d.last, d.frame, town_button, d.tap, d.stop, d.log)
    if queue_map(d.last) != "城外":
        raise ReportRetry("行军 · 未确认城外地图")
    d.last = on_entry(d.last, d.frame, d.tap, d.stop, d.log, timed=False)
    if inside:
        d.last = return_to_town(d.last, d.frame, d.tap, d.stop, d.log)


def run_poll(d, config, database, restore):
    items = set(config["items"])
    order = building_order(config["order"])
    policy = current_rules()
    d.reader.check_available()
    d.set_execution(True)
    d.ensure_active()
    welcome_claimed = False

    def claim_welcome(image):
        nonlocal welcome_claimed
        if image is None or not policy.poll_claim_welcome or welcome_claimed or not welcome(image):
            return False
        point = control(image, "欢迎")
        check = d.frame(.3)
        if not point or not welcome(check) or control(check, "欢迎") != point:
            return False
        d.ensure_active()
        welcome_claimed = True
        d.log("轮询任务 · 已核实欢迎回家，点击领取离线收益")
        d.tap(*point, 3)
        return True

    def prepare():
        claim_welcome(d.frame())
        if gift_result(d.last):
            home_shortcuts(d, True, False, existing_reward=d.last)
        if not queue_map(d.last):
            restore()
            d.frame()
        if not queue_map(d.last):
            raise ReportRetry("未确认地图")
        arrow = _collapse(d.last)
        if arrow and _collapse(d.frame(.2)) == arrow:
            d.tap(*arrow, 1)

    def visit(label, action):
        d.ensure_active()
        try:
            prepare()
            if label in (RECRUIT_POLL, MARCH_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, WORK_POLL):
                d.report("本轮目标 ·", label)
            action()
        except ManualDecision:
            raise
        except (ReportRetry, Pause) as error:
            if any(k in str(error) for k in ("登录", "账号", "文字识别", "OCR", "跨天", "语言包")):
                raise
            d.report("轮询任务 ·", label, error, "本次暂缓")
            restore()

    if config["alliance"]:
        visit("同盟任务", lambda: run_alliance(d, False, items))

    if RECRUIT_POLL in items and "招募" in policy.main_objectives:
        if d.recruit_complete() is True:
            d.report("免费招募 · 今日普通招募进度已满，跳过重复扫描")
        else:
            visit(RECRUIT_POLL, lambda: daily_targets(d, (), 0, policy, daily_actions(d,policy,("招募",))))

    with closing(sqlite3.connect(database)) as db:
        task = MainTask(d.reader, d.frame, d.tap, d.stop, d.log, 0, queue_map,
                        recover_map=lambda **kw: restore())
        def city(action):
            def run():
                return_to_town(d.last, d.frame, d.tap, d.stop, d.log)
                action()
                dismiss(task)
                if task.city_zoomed_out:
                    task.city_zoomed_out = False
                    move(task, d.browser, "in")
            return run

        def training():
            page = training_page(task, d.browser)
            # A delayed welcome sheet can cover the drawer after prepare().
            # Reopen only before the first camp action, never replay a batch.
            if page is None and claim_welcome(task.last_image):
                if queue_map(d.last) != "城内":
                    raise ReportRetry("领取离线收益后未确认城内，不重复领取")
                d.log("训兵 · 已核实回城，重新打开训兵队列")
                page = training_page(task, d.browser)
            if page is not None:
                collect_and_train(task, d.browser, db, page)
            else:
                failure(d.report, "训兵", task.last_image, "未确认队列栏，本次暂缓")
        if NOBILITY_POLL in items and policy.nobility_claim:
            from game_packs.sgbh.tasks.daily.nobility import due, run_nobility
            if due(d):
                visit(NOBILITY_POLL, city(lambda: run_nobility(d)))
        if "空闲建造" in items:
            visit("建造", city(lambda: run_build(task, d.browser, db, order, config["refill"])))
        if "领兵续训" in items and policy.train_troops:
            visit("训兵", city(training))
        if "空闲研究" in items:
            visit("研究", city(lambda: run_research(task, d.browser, db)))
    gift = "居民献礼" in items and config["home_gift"]
    help_ally = config["alliance"] and "支援同盟互助" in items and config["home_help"]
    if "居民献礼" in items and "居民事件" in policy.main_objectives:
        from game_packs.sgbh.tasks.city.resident import city_events
        visit("居民事件", city(lambda: city_events(task, d, gift)))
    if gift or help_ally:
        visit("居民献礼" if gift else "支援同盟互助", lambda: home_shortcuts(d, gift, help_ally))
    if MARCH_POLL in items and policy.march_gift:
        visit(MARCH_POLL, lambda: march_rewards(d))
    if (MENGHUO_POLL in items and policy.menghuo and policy.menghuo_poll
            and config.get("menghuo_card_day") == d.day):
        from game_packs.sgbh.tasks.events.menghuo_poll import run_menghuo
        visit(MENGHUO_POLL, lambda: run_menghuo(d))
    def timed_city(label, action):
        interval = dict(policy.poll_task_intervals)[label]
        reason = waiting(d.db, label, interval, time.time())
        if reason:
            d.report(reason)
            return
        visit(label, city(lambda: run_check(d, label, interval, action)))

    for label in policy.poll_finish_order:
        if label not in items:
            continue
        if label == MAIL_POLL and policy.mail_claim:
            visit(label, lambda: run_mail(d))
        elif label == CAMPAIGN_POLL:
            visit(label, lambda: run_campaign(d, database))
        elif label == WORK_POLL and policy.resident_work:
            timed_city(label, lambda checked: run_resident_work(d, checked))
        elif label == HEAL_POLL and policy.free_healing:
            timed_city(label, lambda checked: run_healing(d, task, checked))
    d.report("轮询任务 · 本次检查结束")
