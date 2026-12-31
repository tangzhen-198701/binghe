"""Fixed test-period policies. Stock observations are never evidence of conversion."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import re

from game_families.slg import confirmed_quantity, quantity
from game_packs import WJDR


# Local fictional rules reviewed for the M4 exercise only, 2026-12-30.
VALID_FROM = datetime.fromisoformat("2026-12-01T00:00:00+08:00")
VALID_UNTIL = datetime.fromisoformat("2027-01-01T00:00:00+08:00")
NAMES = {"rose": "秘宝玫瑰", "trade_ticket": "贸易券"}
MAX_QTY = 999999


@dataclass(frozen=True, slots=True)
class Item:
    item_id: str | None
    qty: int | None
    name: str | None = None


@dataclass(frozen=True, slots=True)
class Inventory:
    ruleset_version: str | None
    stage: str | None
    now: str | None
    event_ends_at: str | None
    items: tuple[Item, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    item_id: str | None
    qty: int | None
    status: str = "NEEDS_REVIEW"
    reason: str = ""
    remaining_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class Review:
    items: tuple[Finding, ...]


def parse_inventory(data: dict) -> Inventory:
    allowed = {"game_id", "account_id", "profile_id", "goal", "ruleset_version", "stage",
               "now", "event_ends_at", "items"}
    if (type(data) is not dict or data.keys() - allowed or data.get("goal") not in WJDR.goals
            or type(data.get("items")) is not list or not 1 <= len(data["items"]) <= 32):
        raise ValueError("invalid_inventory")
    items = []
    for raw in data["items"]:
        if type(raw) is not dict or raw.keys() - {"item_id", "name", "qty"}:
            raise ValueError("invalid_item")
        key = raw.get("item_id")
        if type(key) is not str or not re.fullmatch("[a-z][a-z0-9_]{0,31}", key):
            key = None
        name = raw.get("name")
        if name is not None and (type(name) is not str or len(name) > 32):
            raise ValueError("invalid_item_name")
        items.append(Item(key, quantity(raw.get("qty"), ceiling=MAX_QTY), name))
    def field(key):
        value = data.get(key)
        return value if type(value) is str and len(value) <= 40 else None
    return Inventory(field("ruleset_version"), field("stage"), field("now"),
                     field("event_ends_at"), tuple(items))


def _instant(text):
    if type(text) is not str or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
            text):
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if VALID_FROM <= value < VALID_UNTIL else None


def review(first: Inventory, second: Inventory) -> Review:
    """Disagreements invalidate their own field. An uncertain global rule affects all rows."""
    if len(first.items) != len(second.items):
        raise ValueError("unstable_inventory")
    now = _instant(first.now) if first.now == second.now else None
    end = _instant(first.event_ends_at) if first.event_ends_at == second.event_ends_at else None
    applicable = (now is not None and first.stage == second.stage == "demo"
                  and first.ruleset_version == second.ruleset_version == WJDR.rules_version)
    counts = [Counter(item.item_id for item in b.items) for b in (first, second)]

    def classify(a, b):
        key = a.item_id if a.item_id == b.item_id else None
        if key is None or any(c[key] != 1 for c in counts):
            return Finding(key, None, reason="ambiguous_item")
        qty = quantity(confirmed_quantity(a.qty, b.qty), ceiling=MAX_QTY)
        if qty is None:
            return Finding(key, None, reason="uncertain_quantity")
        if key not in NAMES:
            return Finding(key, qty, reason="unknown_item")
        if any(i.name is not None and i.name != NAMES[key] for i in (a, b)):
            return Finding(key, qty, reason="name_mismatch")
        if not applicable:
            return Finding(key, qty, reason="rule_not_applicable")
        if key == "trade_ticket":
            return Finding(key, qty, "CARRY_OVER", "retained_next_period")
        if end is None:
            return Finding(key, qty, reason="uncertain_deadline")
        if now >= end:
            return Finding(key, qty, "ENDED", "conversion_unverified", 0)
        return Finding(key, qty, "EXPIRING", "check_exchange_before_end", int((end - now).total_seconds()))

    return Review(tuple(classify(a, b) for a, b in zip(first.items, second.items, strict=True)))
