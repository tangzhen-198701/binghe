import sys, json, threading
from contextlib import closing
from pathlib import Path
from uuid import uuid4
sys.path[:0] = ['packages/core','packages/device']
from browser_connection import BrowserConnection, PageCrashed, PageLoading
from device import Vision
from game_packs.sgbh.execution.runner import Rules, cycle
from game_packs.sgbh.policies.gameplay import load_rules, rule_session

import queue
from types import SimpleNamespace


class GuardedRules(Rules):
    """One persistent marker per unconfirmed dispatch, including across a crash."""
    def __init__(self, path):
        super().__init__(path)
        self.marker = Path(path).with_name("dispatch.pending")
        self.reservation = None

    def reserve(self, name):
        if self.reservation is not None:
            raise RuntimeError("上一笔出征尚未核实，停止派兵")
        token = uuid4().hex
        with self.marker.open("x", encoding="ascii") as marker:
            marker.write(token)
        self.reservation = token
        super().reserve(name)

    def confirm_dispatch(self):
        if not self.reservation or self.marker.read_text(encoding="ascii") != self.reservation:
            raise RuntimeError("出征待确认标记已变化，请人工核对")
        self.marker.unlink()
        self.reservation = None


class WebRound(BrowserConnection):
    mode = "background"
    directory = SimpleNamespace(name="logs")
    closed = True

    def __init__(self, stop):
        self.stop = stop
        self.quality_log = print
        self.answers = queue.Queue()

    def request(self, command, **params):
        if self.stop.is_set():
            raise InterruptedError
        print("WEB " + json.dumps(dict(command=command, **params)), flush=True)
        reply = self.answers.get(timeout=60 if command == "scrollQuest" else 30)
        if not reply.startswith("ICE_RPC "):
            raise InterruptedError
        result = json.loads(reply[8:])
        if "error" in result:
            if result.get("code") == "PAGE_CRASHED":
                raise PageCrashed(result["error"])
            if command == "screen" and "等待页面就绪" in result["error"]:
                raise PageLoading(result["error"])
            raise RuntimeError(result["error"])
        return result["value"]


def main():
    tasks = json.loads(Path('profiles/tasks.json').read_text(encoding='utf8'))
    active = [t for t in tasks if t['enabled']]
    if len(active) != 1 or not active[0].get('raid3'):
        raise ValueError("仅允许启用流寇")
    rules = GuardedRules('profiles/runs.db')
    with closing(rules.db):
        return run_round(active, rules, "--web" in sys.argv)


def run_round(active, rules, web):
    task = active[0]
    task['continuous'] = True
    if rules.marker.exists():
        print("出征状态待人工核对，不再点击")
        return 2
    reason = rules.reason(task)
    if reason and not (web and task.get("raid3") and reason == "已达每日上限"):
        print(reason)
        # Leave the web scheduler running, without activating or clicking the page.
        return 0 if web and reason in ("已达每日上限", "不在执行时段") else 2
    vision = Vision('profiles')
    vision.preflight(active)
    stop = threading.Event()
    p = WebRound(stop) if web else BrowserConnection()
    def listen():
        for line in sys.stdin:
            if line.strip() == "stop":
                break
            if web:
                p.answers.put(line)
        stop.set()
        if web:
            p.answers.put("stop")
    threading.Thread(target=listen, daemon=True).start()
    try:
        p.activate()
        if stop.wait(1):
            return 2
        completed = cycle(active,p,vision,rules,stop,print,False)
        # The web hunt confirms each dispatch when that quest's counter increases.
        # The fixed foreground route returns success after its single march returns.
        if completed and not web:
            rules.confirm_dispatch()
        if rules.reservation is not None:
            print("出征结果未核实，保留待确认标记")
            return 2
        return 2 if stop.is_set() else 0
    except InterruptedError:
        if not stop.is_set():
            raise
        return 2
    finally:
        p.close()

if __name__ == '__main__':
    try:
        policy = load_rules()
    except RuntimeError as error:
        print(error, file=sys.stderr)
        sys.exit(2)
    if "--print-report-hours" in sys.argv:
        print(policy.report_hours)
        sys.exit(0)
    print(policy.summary())
    with rule_session(policy):
        sys.exit(main())

