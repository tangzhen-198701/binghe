"""Task execution shared by UI and standalone workers. Never owns a window."""
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import date
from pathlib import Path
import threading

from browser_connection import CaptureTimeout, PageLoading
from game_packs.sgbh.execution.errors import ManualDecision
from game_packs.sgbh.tasks.daily.daily import DAILY_CHOICES, Daily, Reader, gather_round, run as execute_daily
from game_packs.sgbh.policies.gameplay import daily_selection, MARCH_POLL, MENGHUO_POLL, current_rules, rule_session
from game_packs.sgbh.execution.round_audit import RoundEvents
from scheduler.plan import plan_steps
from scheduler.timing import PollTimer
from game_packs.sgbh.execution.runner import run_report, run_task_plan


class TaskExecutor:
    def __init__(self, events, *, profiles, vision, reader_factory=None):
        self.stop = threading.Event()
        self.events = RoundEvents(events)
        self.profiles = Path(profiles)
        self.vision = vision
        self.reader_factory = reader_factory

    def report_writer(self):
        return None

    @contextmanager
    def daily_session(self, browser):
        directory = getattr(self, "templates", self.profiles) / "daily"
        directory.mkdir(parents=True, exist_ok=True)
        with closing((self.reader_factory or Reader)()) as reader:
            daily = Daily(browser, reader, directory=directory, stop=self.stop, log=self.events.put)
            with closing(daily.db):
                yield daily

    def daily_step(self,browser,preview,items,*,handoff):
        from game_packs.sgbh.execution.errors import ArenaUnavailable
        from game_packs.sgbh.tasks.daily.daily import leave_daily
        self.menghuo_card_day = None
        children = daily_selection(items)
        targets = tuple(k for k in DAILY_CHOICES
                        if ("演武场" in items if k == "演武场" else "资源采集" in children))
        with self.daily_session(browser) as d:
            d.handoff = handoff
            if not targets and not children:
                return
            try:
                execute_daily(d,preview,targets,dongzhuo="群雄讨董" in children, daily_items=children)
            except ArenaUnavailable as error:
                self.events.put(f"演武场 · {error}，跳过本次切磋")
            if not preview and MENGHUO_POLL in children:
                self.menghuo_card_day = d.menghuo_card_day
            found = getattr(d, "bandit_found", False) is True
            if (handoff or found) and not preview and not self.stop.is_set():
                leave_daily(d)
            return found

    def daily_bandit(self, browser):
        """Daily-only runs use the same persisted march journal and profile limits."""
        import json
        from game_packs.sgbh.execution.runner import DesktopRules, cycle
        path = self.profiles / "tasks.json"
        tasks = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else []
        saved = next((t for t in tasks if t.get("name") == "贼寇"), None)
        if not saved:
            self.events.put("未执行 · 流寇 · 未配置出征额度和体力预留")
            return
        rules = DesktopRules(self.profiles / "runs.db")
        with closing(rules.db):
            turn = rules.track_report(self.events.put,rotating=True)
            # saved.enabled belongs to the separate report checkbox. Here the
            # daily entry has already verified an unfinished bandit objective.
            task = dict(saved,enabled=True,raid3=True,paid=True,use_free_slot=True,queues_in_poll=True,
                        report_turn=turn,bandit_only=True)
            self.vision.preflight([task])
            cycle([task],browser,self.vision,rules,self.stop,self.events.put,False)
            if turn.deferred and not self.stop.is_set():
                self.restore_map(browser)

    def caravan_step(self,browser,preview,items):
        from game_packs.sgbh.tasks.caravan.caravan import run_caravan
        with self.daily_session(browser) as daily:
            run_caravan(daily,preview,items)

    def treasure_step(self,browser,preview,items):
        from game_packs.sgbh.tasks.treasure.extra_tasks import run_treasure
        with self.daily_session(browser) as daily:
            run_treasure(daily,preview,items)

    def restore_map(self,browser, *, capture_timeout=False):
        from game_packs.sgbh.tasks.report.quest import welcome
        from game_packs.sgbh.navigation.town_queue import queue_map
        from game_packs.sgbh.navigation.web_ready import reload_map, wait_ready
        with self.daily_session(browser) as daily:
            if not capture_timeout:
                try:
                    if queue_map(daily.frame(.5)):
                        return
                    from game_packs.sgbh.navigation.return_path import restore_known
                    if restore_known(daily.reader, daily.frame, daily.tap, self.stop, self.events.put):
                        return
                except CaptureTimeout:
                    capture_timeout = True
            daily.ensure_active()
            reason = "连续截图超时" if capture_timeout else "未能核实返回按钮"
            self.events.put(f"{reason}，刷新原游戏页，核对地图后再切换")
            def ready(im):
                return queue_map(im) or welcome(im)

            from game_packs.sgbh.navigation.startup_prompts import StartupPrompts
            capture = StartupPrompts(daily).capture
            try:
                reload_map(browser,capture,ready,self.stop,self.events.put)
            except CaptureTimeout:
                # Never reload in a loop. The run's stop event also carries the
                # configured deadline. Only a new verified map allows handoff.
                while not self.stop.wait(10):
                    self.events.put("刷新后仍然截图超时，保留任务，等待画面恢复")
                    try:
                        wait_ready(browser,capture,ready,self.stop,self.events.put)
                        return
                    except CaptureTimeout:
                        continue
                raise InterruptedError

    def beacon_step(self, browser, preview, *, return_to_map=False):
        from game_packs.sgbh.tasks.beacon.beacon import run_beacon
        self.events.put("烽火台 · 只读预览" if preview else "烽火台 · 优先领奖，按军情类型核对目标与消耗")
        with self.daily_session(browser) as daily:
            run_beacon(daily, preview)
            if return_to_map and not preview and not self.stop.is_set():
                from game_packs.sgbh.tasks.beacon.beacon import leave_board
                leave_board(daily)
                self.events.put("烽火台 · 已确认返回地图")
        self.events.put("烽火台预览结束，未领取或协助" if preview else "烽火台本轮执行结束")

    def polling_step(self, browser, config):
        from game_packs.sgbh.execution.errors import Pause
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        from game_packs.sgbh.execution.polling import run_poll
        self.events.put(("轮询任务", "执行中"))
        self.events.put("轮询任务 · " + "、".join(config["items"]))
        try:
            with self.daily_session(browser) as d:
                run_poll(d, config, self.profiles / "runs.db", lambda: self.restore_map(browser))
        except ManualDecision:
            raise
        except (Pause, ReportRetry, PageLoading, CaptureTimeout) as error:
            if any(k in str(error) for k in ("登录", "账号", "语言包", "OCR", "文字识别", "跨天")):
                raise
            self.events.put(f"轮询任务 · {error}，返回地图，等待下一次检查")
            self.restore_map(browser, capture_timeout=isinstance(error, CaptureTimeout))
        self.events.put(("轮询任务", "等待下次轮询"))

    def execute_plan(self, browser, plan, task, interval, *, dry=False, scan=False, before_step=None,
                     polling=None, single_round=False):
        policy = current_rules()
        poll = None
        self.writer = None if dry or scan else self.report_writer()
        poll_number = 0
        self.menghuo_card_day = None

        def visit_poll():
            nonlocal poll_number
            poll_number += 1
            active = dict(polling, menghuo_card_day=self.menghuo_card_day)
            if MENGHUO_POLL in polling["items"] and self.menghuo_card_day != date.today().isoformat():
                active["items"] = [k for k in polling["items"] if k != MENGHUO_POLL]
                active["menghuo_missing"] = True
            with self.events.capture(f"轮询任务第 {poll_number} 次", (), policy, self.writer, active):
                if active["items"] or active.get("alliance"):
                    self.polling_step(browser, active)
                else:
                    self.events.put(("轮询任务", "等待下次轮询"))
                    self.events.put("轮询任务 · 每日必做未确认七擒孟获卡片，等待下次检查")

        if polling and not (dry or scan):
            polling = dict(polling, home_gift=policy.home_gift, home_help=policy.home_help)
            poll = PollTimer(self.stop, visit_poll,
                             policy.poll_interval_seconds, immediate=single_round or not plan)
        if task:
            task = dict(task, queues_in_poll=True)
        # The march gift is also checked whenever a regular task reaches the map.
        march = bool(poll and policy.march_gift and MARCH_POLL in polling["items"])
        from game_packs.sgbh.navigation.home_actions import home_session
        from game_packs.sgbh.navigation.startup_prompts import startup_session
        with startup_session(), home_session(), rule_session(replace(
                policy, home_help=policy.home_help and not (dry or scan), home_gift=False, march_gift=march)):
            self._execute_plan(browser, plan, task, interval, dry=dry, scan=scan,
                               before_step=before_step, poll=poll, single_round=single_round)
            if single_round and poll:
                poll.check()

    def _execute_plan(self, browser, plan, task, interval, *, dry, scan, before_step, poll, single_round=False):
        from game_packs.sgbh.execution.errors import Pause
        from game_packs.sgbh.tasks.report.quest import IncompleteReport, ReportRetry
        names = [name for name, _ in plan]
        title = " → ".join(names)
        combined = task is not None and (single_round or len(plan) > 1 or poll is not None) and not dry and not scan
        self.events.put(("预览 · " if dry else "本次顺序 · ") + title)
        if not dry and not scan and browser.mode == "background":
            from game_packs.sgbh.tasks.treasure.extra_tasks import prepare_start
            try:
                with self.daily_session(browser) as daily:
                    prompts = prepare_start(daily)
                    from game_packs.sgbh.tasks.hero.hero_plan import active
                    if active() is not None and current_rules().hero_auto_scan:
                        from game_packs.sgbh.tasks.hero.hero_walk import scan_account
                        try:
                            scan_account(daily, prompts=prompts)
                        except ReportRetry as error:
                            active().blocked=True
                            daily.log(f"武将扫描 · {error}，保留原名单，本轮禁止培养")
                            self.restore_map(browser)
            except CaptureTimeout:
                from game_packs.sgbh.tasks.hero.hero_plan import active
                if active() is not None:
                    active().blocked=True
                self.restore_map(browser, capture_timeout=True)

        if task and (not dry or names[0] == "任务奏报"):
            self.vision.preflight([task])

        def report_cycle(number):
            return self.events.capture(f"任务奏报第 {number} 轮", plan, current_rules(), self.writer)

        def run_round(number=None, visit_report=None):
            if dry or scan or (task and not combined):
                return steps(number, visit_report)
            with gather_round(), self.events.capture(f"普通任务第 {number or 1} 轮", plan, current_rules(), self.writer):
                steps(number, visit_report)

        def steps(number, visit_report):
            if combined:
                self.events.put(f"第 {number} 轮 · {title}")
                for name in names:
                    self.events.put((name, "待执行"))
            for i, name, items, later in plan_steps(
                    plan, self.stop, self.events, dry=dry, continue_after_plan=combined or poll is not None,
                    number=number, before_step=before_step):
                status = "已检查"
                try:
                    if name == "每日任务":
                        found = self.daily_step(browser, dry, items, handoff=later)
                        if found is True and not task and not dry and not scan and not self.stop.is_set():
                            self.daily_bandit(browser)
                    elif name == "商队":
                        self.caravan_step(browser, dry, items)
                    elif name == "寻宝":
                        self.treasure_step(browser, dry, items)
                    elif name == "烽火台":
                        self.beacon_step(browser, dry, return_to_map=later)
                    elif visit_report:
                        turn = visit_report()
                        if turn.deferred or turn.pending:
                            status = "待核实" if turn.pending else "已暂缓"
                            if not self.stop.is_set():
                                self.restore_map(browser)
                    else:
                        run_report(task, browser, self.vision, self.profiles / "runs.db", self.stop, self.events.put,
                                   preview=dry, scan=scan, interval=interval, audit=report_cycle)
                except CaptureTimeout:
                    if dry or scan or browser.mode != "background" or not later:
                        raise
                    # The last action may have reached the server. Never retry
                    # the group here, or clear any pending dispatch records.
                    self.events.put(f"{name} · 截图重试未恢复，本轮暂缓，不重复提交")
                    status = "待核实"
                    self.restore_map(browser, capture_timeout=True)
                except IncompleteReport as error:
                    if dry or scan or not later or name != "每日任务" or self.stop.is_set():
                        raise
                    self.events.put(f"{name} · {error}当前组，核实地图后继续，不重复提交")
                    status = "已暂缓"
                    self.restore_map(browser)
                except ReportRetry as error:
                    if dry or scan or not later or name != "每日任务" or browser.mode != "background":
                        raise
                    if any(k in str(error) for k in ("登录", "账号", "跨日", "跨天", "暂停", "OCR", "文字识别")):
                        raise
                    self.events.put(f"{name} · {error}，本轮暂缓，核实地图后继续")
                    status = "待核实"
                    self.restore_map(browser)
                except ManualDecision:
                    raise
                except (Pause, PageLoading) as error:
                    if (isinstance(error, PageLoading) and browser.mode == "background" and later
                            and not dry and not scan and str(error) == "游戏画布未就绪或被遮挡，等待页面就绪"):
                        from game_packs.sgbh.navigation.web_ready import wait_ready
                        self.events.put(f"{name} · 画面暂时不可见，等待新画面，不重做刚才的操作")
                        with self.daily_session(browser) as daily:
                            wait_ready(browser,daily.frame,lambda im: True,self.stop,self.events.put)
                        self.restore_map(browser)
                        self.events.put((name,"待核实"))
                        continue
                    if isinstance(error, PageLoading) and name != "烽火台":
                        raise
                    if (dry or not later or name == "任务奏报"
                            or any(k in str(error) for k in ("登录", "账号", "语言包", "OCR", "文字识别", "跨天"))):
                        raise
                    self.events.put(f"{name} · {error}，本轮跳过")
                    status = "待核实"
                    self.restore_map(browser)
                self.events.put((name, status))
                if dry:
                    if i < len(plan):
                        self.events.put("预览只核对第一项所在画面，其余项目执行时依次检查")
                    return

        if combined:
            run_task_plan(task, browser, self.vision, self.profiles / "runs.db", self.stop, self.events.put,
                          run_round, interval=interval, poll=poll, single_round=single_round)
        else:
            if plan:
                run_round()
            if poll and not single_round:
                poll.standalone()
