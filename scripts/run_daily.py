"""Launch the daily routine using the assistant's dedicated web profile."""
from pathlib import Path
import sys
from contextlib import closing

sys.path[:0] = ["packages/core", "packages/device"]
from browser_connection import BrowserConnection
from game_packs.sgbh.tasks.daily.daily import Daily, Reader, Pause, run
from game_packs.sgbh.policies.gameplay import load_rules, rule_session


if __name__ == "__main__":
    Path("logs").mkdir(exist_ok=True)
    try:
        policy = load_rules()
        print(policy.summary())
        with rule_session(policy), closing(Reader()) as reader, closing(BrowserConnection("background")) as browser:
            daily = Daily(browser,reader)
            with closing(daily.db):
                run(daily,"--preview" in sys.argv)
    except (RuntimeError,KeyboardInterrupt) as exc:
        print("已暂停",exc)
        sys.exit(2)

