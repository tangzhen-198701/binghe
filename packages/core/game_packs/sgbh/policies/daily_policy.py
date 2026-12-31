"""Pure daily-task decisions. A missing reading never authorizes a spend."""
import re
import unicodedata
from decimal import Decimal
from game_packs.sgbh.policies.gameplay import current_rules


def amount(text):
    text = unicodedata.normalize("NFKC", text).strip()
    text = re.sub(r"(?<=\d)[·、,](?=\d万$)", ".", text)
    if not re.fullmatch(r"(?:\d{1,8}|\d{1,4}(?:\.\d)?万)", text):
        return None
    return int(Decimal(text[:-1]) * 10000) if text.endswith("万") else int(text)


def can_fight(own, rival, min_lead=None):
    if min_lead is None:
        min_lead = current_rules().arena_min_lead
    return (type(own) is int and own > 0 and type(rival) is int and rival > 0
            and own - rival >= min_lead)


def can_buy(balance, left, cost, purchases, spent, remaining, approved):
    return (approved is True and left == 0 and cost == 200 and 0 <= purchases < 4
            and 0 <= spent <= 800 - cost and remaining in range(1, 5)
            and current_rules().can_spend_ingots(balance, cost))


def next_troops(previous, available, retryable, failed):
    if not retryable or not available or (previous and not failed):
        return None
    count = min(available, max(16, 2 * previous))
    return count if count > previous else None


def queue_delay(used, total, timers, troops):
    if not 0 <= used <= total or total == 0:
        return None
    if used < total and troops:
        return 0
    return min(timers) if timers and len(timers) == used else None


def search_levels(maximum):
    if not 1 <= maximum <= 100:
        raise ValueError("资源等级不可信")
    return range(maximum, 0, -1)

