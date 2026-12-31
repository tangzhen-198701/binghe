"""Decode and migrate task selections without importing Tk."""
from game_packs.sgbh.policies.gameplay import (ALLIANCE_OPTIONS, CAMPAIGN_POLL, MARCH_POLL, RECRUIT_POLL, MENGHUO_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, POLL_FINISH_ORDER,
                      QUEUE_OPTIONS, WORK_POLL, TASK_OPTIONS, DAILY_ITEMS, building_order)


def plan_rows(saved, default_order):
    if saved is None:
        return {name: (True, True, TASK_OPTIONS[name]) for name in default_order}
    if not isinstance(saved, dict) or set(saved) != set(TASK_OPTIONS):
        raise ValueError("保存的任务列表不完整，请核对 profiles/tasks.json")
    rows = {}
    for name, row in saved.items():
        if (not isinstance(row,dict) or type(row.get("enabled")) is not bool
                or type(row.get("expanded")) is not bool or not isinstance(row.get("items"),list)
                or any(key not in TASK_OPTIONS[name] and not (name == "每日任务" and key in ALLIANCE_OPTIONS)
                       for key in row["items"])):
            raise ValueError(f"{name} 配置有误，请检查勾选项")
        if name == "每日任务" and "daily_items" in row:
            children = row["daily_items"]
            if not isinstance(children, list) or any(k not in DAILY_ITEMS for k in children):
                raise ValueError("每日必做子项配置有误")
        items = [key for key in row["items"] if key in TASK_OPTIONS[name]]
        rows[name] = row["enabled"],row["expanded"],items
    return rows


MAP_OPTIONS = (*QUEUE_OPTIONS, MARCH_POLL, RECRUIT_POLL, MENGHUO_POLL, NOBILITY_POLL, *POLL_FINISH_ORDER)


def poll_options(saved, legacy, order):
    if saved is None:
        daily = (legacy or {}).get("每日任务", {})
        items = daily.get("items", [])
        old = daily.get("alliance_configured") or set(items).intersection(ALLIANCE_OPTIONS)
        selected = [k for k in ALLIANCE_OPTIONS if not old or k in items]
        return dict(enabled=True, expanded=True, alliance=daily.get("enabled", True),
                    alliance_open=True, items=[*selected, *(k for k in MAP_OPTIONS if k != MAIL_POLL)], order=list(order))
    if (not isinstance(saved, dict) or not isinstance(saved.get("items"), list)
            or any(type(saved.get(k)) is not bool for k in ("enabled","expanded","alliance","alliance_open"))
            or any(x not in ALLIANCE_OPTIONS + MAP_OPTIONS for x in saved["items"])):
        raise ValueError("轮询任务配置有误，请检查 profiles/tasks.json")
    items = list(saved["items"])
    if "work_configured" not in saved and WORK_POLL not in items:
        items.append(WORK_POLL)
    if "nobility_configured" not in saved and NOBILITY_POLL not in items:
        items.append(NOBILITY_POLL)
    if "healing_configured" not in saved and HEAL_POLL not in items:
        items.append(HEAL_POLL)
    if "menghuo_configured" not in saved and MENGHUO_POLL not in items:
        items.append(MENGHUO_POLL)
    if "recruit_configured" not in saved and RECRUIT_POLL not in items:
        items.append(RECRUIT_POLL)
    if "campaign_configured" not in saved and CAMPAIGN_POLL not in items:
        items.append(CAMPAIGN_POLL)
    if "march_configured" not in saved and MARCH_POLL not in items:
        items.append(MARCH_POLL)
    return dict(saved, items=items, order=list(building_order(saved.get("order"))))
