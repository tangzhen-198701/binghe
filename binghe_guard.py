"""Offline, side-effect-free cost check. No OCR, device access or persistent ledger."""
import json
import re
import sys
from pathlib import Path

POLICY = Path(__file__).with_name("binghe-agent.json")
BASE = ("food", "wood", "coal", "iron")
KINDS = {"free", "furnace", "prerequisite", "other"}
FLAGS = ("fresh", "target_verified", "costs_complete", "non_transaction", "no_auto_debit",
         "no_payment_risk", "ledger_clear", "in_scope")


def amount(n):
    if type(n) is not int or n < 0:
        raise ValueError("amount")
    return n


def deny(reason):
    return {"allow": False, "reason": reason}


def check(a):
    try:
        return _check(a)
    except Exception:
        return deny("信息不全或配置无效")


def mission_check(a, policy):
    """Validate a single, observed, unfinished quest step. Never initiate taps."""
    q = a.get("quest")
    if q is None:
        return
    if (a["kind"] not in ("free", "other") or type(q) is not dict
            or q["tab"] not in ("daily", "main", "side")
            or q["verified"] is not True or amount(q["remaining"]) == 0
            or not isinstance(q["title"], str) or not q["title"].strip()):
        raise ValueError("quest")
    keys = set(a["costs"])
    action = q["action"]
    if action == "bandit":
        target, actual = amount(q["level"]), amount(q["actual_level"])
        if (not target or not actual or q["npc_verified"] is not True
                or not keys <= {"stamina"} or q["comparison"] not in ("eq", "ge")
                or actual < target or (q["comparison"] == "eq" and actual != target)):
            raise ValueError("NPC or level")
    elif action == "donate":
        if not keys <= set(BASE) or q["ordinary"] is not True or amount(q["count"]) != 1:
            raise ValueError("donation")
    elif action == "speed":
        queue = q["queue"]
        if queue not in ("build", "research", "train", "heal") or q["queue_verified"] is not True:
            raise ValueError("queue")
        if len(keys) != 1 or not keys <= {"speed_any", "speed_" + queue}:
            raise ValueError("speed pool")
        key = next(iter(keys))
        if amount(policy["items"][key]["minimum"]) < 500:
            raise ValueError("floor")
        stock = charge = pieces = 0
        seen = set()
        for pack in q["packs"]:
            minutes = amount(pack["minutes"])
            have, use = amount(pack["have"]), amount(pack["use"])
            if minutes == 0 or use > have or minutes in seen:
                raise ValueError("pack")
            seen.add(minutes)
            stock += minutes * have
            charge += minutes * use
            pieces += use
        cost = a["costs"][key]
        if stock != cost["balance"] or charge != cost["total"] or charge * 60 > amount(q["seconds_left"]):
            raise ValueError("total")
        if (q["unit"] not in ("minutes", "times", "completion")
                or (q["unit"] == "minutes" and charge > q["remaining"])
                or (q["unit"] == "times" and pieces != 1)):
            raise ValueError("overrun")
    else:
        raise ValueError("unknown quest")


def _check(a):
    p = json.loads(POLICY.read_text(encoding="utf-8"))["spending_policy"]
    if (p["payments"] != "never" or p["unknown_item"] != "lock"
            or p["purchases"] != "never" or p["floor_percent"] != 10):
        return deny("配置无效")
    permitted_keys = set(FLAGS) | {"kind", "mode", "text", "costs", "level", "next_cost",
                                     "furnace_paid", "prerequisite_verified", "quest"}
    if type(a) is not dict or set(a) - permitted_keys:
        return deny("输入字段异常")
    text = a["text"]
    if type(text) is not str or not text.strip():
        return deny("操作文案未知")
    import unicodedata
    normalized = re.sub(r"[\s\u200b-\u200f\ufeff]+", "", unicodedata.normalize("NFKC", text))
    if re.search(p["transaction_pattern"], normalized, re.I):
        return deny("支付或交易风险")
    if any(a.get(k) is not True for k in FLAGS):
        return deny("安全条件未全部核实")
    kind = a["kind"]
    if kind not in KINDS or a["mode"] not in ("daily", "target"):
        return deny("动作或模式不允许")
    if kind == "prerequisite" and a.get("prerequisite_verified") is not True:
        return deny("前置未核实")
    costs = a["costs"]
    if type(costs) is not dict or (kind == "free") != (len(costs) == 0):
        return deny("扣减明细不匹配")
    try:
        mission_check(a, p)
    except (ValueError, KeyError, TypeError):
        return deny("任务未核实、目标不匹配或道具明细异常")
    if kind == "free":
        if re.search(r"消耗|扣除|扣减|花费|需用|使用道具|使用元宝|补足|补充体力|支付|价格|原价|折扣|限购", normalized):
            return deny("免费标识与扣减线索冲突")
        return {"allow": True, "reason": "已核实零消耗"}
    checks = {}
    for key, item in costs.items():
        rule = p["items"].get(key)
        if not rule or rule["scope"] == "locked":
            return deny("资源锁定或未知：" + key)
        if type(item) is not dict or set(item) - {"balance", "total", "user_min", "limit", "spent"}:
            return deny("资源输入字段异常")
        balance, total = amount(item["balance"]), amount(item["total"])
        if not total:
            return deny("整批消耗未核实")
        floor = max(amount(rule["minimum"]), amount(item.get("user_min", 0)))
        reserve = 0
        reasons = []
        if key in BASE and rule["scope"] == "basic":
            level = amount(a["level"])
            if not level:
                return deny("当前火炉等级未知")
            band = next(t for t in reversed(p["tiers"]) if level >= t["from_level"])
            need = amount(a["next_cost"][key])
            floor = max(amount(band["minimum"][key]), (need + 9) // 10, amount(item.get("user_min", 0)))
            if kind == "other":
                if type(a.get("furnace_paid")) is not bool:
                    return deny("火炉扣减状态不明")
                reserve = 0 if a["furnace_paid"] else need
        elif key not in BASE and rule["scope"] == "target_only":
            if key.startswith("speed_"):
                floor = max(floor, 500)
            if a.get("quest") is not None:
                pass  # mission_check restricts task, resource, level, queue and amount
            elif a["mode"] != "target" or "limit" not in item or "spent" not in item:
                reasons.append("无专项额度")
        else:
            return deny("资源配置异常")
        if "limit" in item or "spent" in item:
            if amount(item["spent"]) + total > amount(item["limit"]):
                reasons.append("超过累计额度")
        remaining = balance - total
        required = floor + reserve
        if remaining < required:
            reasons.append("低于保留量")
        checks[key] = dict(balance=balance, total=total, after=remaining, floor=floor,
                           extra=reserve, required=required, shortfall=max(0, required-remaining),
                           reasons=reasons)
    ok = not any(x["reasons"] for x in checks.values())
    return dict(allow=ok, reason="仅通过本次费用检查" if ok else "整笔拦截", checks=checks)


def unique_fields(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate field")
        out[k] = v
    return out


if __name__ == "__main__":
    try:
        result = check(json.load(sys.stdin, object_pairs_hook=unique_fields))
    except Exception:
        result = deny("输入无效")
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result["allow"] else 1)
