"""Run one ordinary task round and one configured poll using the saved game connection."""
import argparse
from contextlib import closing
from dataclasses import replace
from datetime import datetime,date
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("packages/core","packages/device","apps/desktop")]

from browser_connection import BrowserConnection
from device import Vision
from devtools.round_file import render
from game_packs.sgbh.policies.gameplay import load_rules, rule_session, MENGHUO_POLL
from game_packs.sgbh.execution.plan_executor import TaskExecutor
from game_packs.sgbh.policies.plan_settings import plan_rows, poll_options


class Log:
    def __init__(self,path):
        self.path = path

    def put(self,message):
        text = " · ".join(map(str,message)) if isinstance(message,tuple) else str(message)
        line = f"{datetime.now():%H:%M:%S} {text}"
        print(line,flush=True)
        with self.path.open("a",encoding="utf8") as out:
            print(line,file=out)


class OneRound(TaskExecutor):
    def __init__(self,log,stamp):
        super().__init__(log,profiles=ROOT/"profiles",vision=Vision(ROOT/"profiles"))
        self.stamp = stamp

    def report_writer(self):
        def write(report,rows):
            path = ROOT/"logs"/f"live-one-round-{self.stamp}-{report.end:%H%M%S}.html"
            path.write_text(render(report,rows),encoding="utf8")
            return path
        return write


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",action="store_true",required=True,help="Execute the authorized game tasks")
    parser.add_argument("--headless",action="store_true",help="Use the same saved profile without a window")
    parser.add_argument("--resume-unfinished",action="store_true",help="Resume daily and report groups after an interrupted round")
    parser.add_argument("--resume-report",action="store_true",help="Recheck failed report objectives and then run one poll")
    parser.add_argument("--bandit-only",action="store_true",help="Recheck only the unfinished bandit objective")
    parser.add_argument("--training-only",action="store_true",help="Recheck unfinished report training objectives without repeating other tasks")
    args = parser.parse_args()
    if args.bandit_only or args.training_only:
        args.resume_report = True
    policy = replace(load_rules(),repeat_task_plan=False,bandit_reinforce=True)
    poll_policy = policy
    if args.resume_report:
        policy = replace(policy,main_objectives=tuple(name for name in policy.main_objectives
                         if name in ("武将","建筑","训练","同盟捐助","科研","升星","居民事件")))
    if args.bandit_only:
        policy = replace(policy,main_objectives=())
    if args.training_only:
        policy = replace(policy,main_objectives=("训练",))
    assert policy.allow_ingot_spending is False
    tasks = json.loads((ROOT/"profiles/tasks.json").read_text(encoding="utf-8-sig"))
    task = next(t for t in tasks if t["name"] == "贼寇")
    saved = task.get("desktop_plan")
    rows = plan_rows(saved,policy.task_order)
    plan = []
    for name,(enabled,_,items) in rows.items():
        if not enabled:
            continue
        if args.resume_unfinished and name not in ("每日任务","任务奏报"):
            continue
        if args.resume_report and name != "任务奏报":
            continue
        if name == "每日任务" and "每日必做" in items:
            items = [*items,*((saved or {}).get(name,{}).get("daily_items",[]))]
        if name in ("每日任务","商队","寻宝") and not items:
            continue
        plan.append((name,tuple(items)))
    polling = poll_options(task.get("desktop_poll"),saved,policy.building_order)
    polling["refill"] = task.get("build_refill",policy.build_refill)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log = Log(ROOT/"logs"/f"live-one-round-{stamp}.log")
    executor = OneRound(log,stamp)
    executor.menghuo_card_day = None
    log.put("单轮实测 · 使用本机已保存的任务和预算，禁止元宝消耗，禁止充值及游戏外跳转")
    try:
        with rule_session(policy), closing(BrowserConnection("background",headless=args.headless)) as browser:
            browser.quality_log = log.put
            task = dict(task,enabled=True,raid3=True,paid=True)
            if args.bandit_only:
                task["bandit_only"] = True
            if args.resume_report:
                from game_packs.sgbh.execution.runner import run_task_plan
                from game_packs.sgbh.tasks.treasure.extra_tasks import prepare_start
                with executor.daily_session(browser) as daily:
                    prepare_start(daily)
                def visit(number,run_report):
                    with executor.events.capture(f"任务奏报补测第 {number} 轮",plan,policy,executor.report_writer()) as report:
                        report.enter("任务奏报")
                        turn = run_report()
                        report.groups["任务奏报"] = "待核实" if turn.pending else "已暂缓" if turn.deferred else "已检查"
                with rule_session(replace(policy,home_help=False,home_gift=False,march_gift=False)):
                    run_task_plan(dict(task,queues_in_poll=True),browser,executor.vision,executor.profiles/"runs.db",
                                  executor.stop,executor.events.put,visit,interval=60)
            else:
                executor.execute_plan(browser,plan,task,60)
            if polling["enabled"] and not (args.bandit_only or args.training_only) and not executor.stop.is_set():
                settings = dict(polling,home_gift=policy.home_gift,home_help=policy.home_help,
                                menghuo_card_day=executor.menghuo_card_day)
                if MENGHUO_POLL in settings["items"] and executor.menghuo_card_day != date.today().isoformat():
                    settings["items"] = [k for k in settings["items"] if k != MENGHUO_POLL]
                    settings["menghuo_missing"] = True
                with rule_session(poll_policy), executor.events.capture("轮询任务第 1 次",(),poll_policy,executor.report_writer(),settings):
                    executor.polling_step(browser,settings)
            log.put("单轮实测结束")
    except (RuntimeError,InterruptedError,KeyboardInterrupt) as exc:
        log.put(f"单轮实测中止 · {exc}")
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()

