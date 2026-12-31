"""Shared audit vocabulary. Textual summaries alone cannot approve training data."""
_CODES = {"有成功记录":"verified", "已尝试，未确认":"attempted", "待核实":"pending",
          "有成功也有异常":"pending", "未尝试":"not_run", "跳过":"not_run",
          "无尝试记录":"not_run", "条件不满足":"blocked", "手动接管":"handoff",
          "尝试失败":"failed", "仅检查":"observed", "跨天中断":"handoff",
          "preview":"observed", "success":"verified", "disabled":"not_run",
          "replanned":"replanned"}


def outcome_code(status: str) -> str:
    if status in _CODES.values():
        return status
    return _CODES.get(status, "pending")
