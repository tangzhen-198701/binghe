"""Optional local reports, available to both CLI and windowed plans."""
import json
from functools import partial
from pathlib import Path

from game_packs.sgbh.execution.plan_executor import TaskExecutor
from scheduler.rotation import account_key

BASE = Path(__file__).resolve().parents[3]


class DesktopExecutor(TaskExecutor):
    account = None
    account_label = ""

    def report_writer(self):
        # Development files are not packaged. Isolated test profiles opt out.
        expected = BASE / "profiles"
        if self.account:
            expected = expected / "accounts" / account_key(self.account)
        settings = BASE / "config" / "development.json"
        if self.profiles.resolve() != expected or not settings.is_file():
            return
        try:
            config = json.loads(settings.read_text(encoding="utf-8-sig"))
            if type(config.get("desktop_round_reports")) is not bool:
                raise ValueError("desktop_round_reports 须为布尔值")
            if config["desktop_round_reports"]:
                from devtools.round_file import write_report
                if self.account:
                    return partial(write_report, key=self.account, label=self.account_label)
                return write_report
        except Exception as exc:
            self.events.put(f"开发记录不可用，仅打印日志 · {exc}")
