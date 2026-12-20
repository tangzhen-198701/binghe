"""Recognize complete task titles and their own progress in the report."""
from dataclasses import dataclass
import re


GATHER_ROW = re.compile(r"采集([1-9]\d{0,8})单位的(食物|煤|木材|铁)(\d{1,9})/([1-9]\d{0,8})")
RESOURCES = {"食物":"农舍", "木材":"伐木场", "煤":"煤矿", "铁":"铁矿"}


@dataclass(frozen=True)
class Goal:
    kind: str
    title: str
    done: int
    total: int
    level: int | None = None
    quality: str = ""
    resource: str = ""


def gather_goal(text):
    row = GATHER_ROW.fullmatch(text)
    if row and row[1] == row[4] and int(row[3]) < int(row[4]):
        return Goal("采集", text[:row.start(3)], int(row[3]), int(row[4]),
                    resource=RESOURCES[row[2]])


def parse_goal(text, *, completed_arena=False):
    """Only navigate incomplete rows. A victory count is not a challenge count."""
    if text.startswith("采集"):
        return gather_goal(text)
    text = re.sub(r"\((\d{1,5}/\d{1,5})\)$", r"\1", text)
    match = re.fullmatch(r"(.+?[场次级关备器技])(\d{1,5})/([1-9]\d{0,4})", text)
    if not match:
        return
    title, done, total = match[1], int(match[2]), int(match[3])
    arena = re.fullmatch(
        r"(?:在?演武场中?(?:挑战|胜利|获胜|切磋|战斗)|(?:参与|参加|挑战)演武场)([1-9]\d{0,4})[场次]", title)
    if arena and int(arena[1]) == total and (done < total or completed_arena and done == total):
        return Goal("演武场", title, done, total)
    if done >= total:
        return
    if title == f"研究{total}次科技":
        return Goal("科研", title, done, total)
    if re.fullmatch(r"讨伐通过[1-9]\d{0,2}[-一—–－][1-9]\d?关", title):
        return Goal("讨伐", title, done, total)
    own = re.fullmatch(r"拥有([1-9]\d?)件([1-9]\d?)级(传奇|普通)?(?:武将)?(?:装备|武器)", title)
    if own and int(own[1]) == total:
        return Goal("武器", title, done, total, int(own[2]), own[3] or "")
    item = r"(?:武将)?(?:普通)?(?:武器|装备)"
    count = re.fullmatch(rf"(?:(?:强化|升级){item}|{item}(?:强化|升级)|进行(?:武将)?装备强化)([1-9]\d{{0,3}})次", title)
    if count and int(count[1]) == total:
        return Goal("武器", title, done, total)
    count = re.fullmatch(rf"(?:强化|升级)([1-9]\d{{0,3}})次{item}", title)
    if count and int(count[1]) == total:
        return Goal("武器", title, done, total)
    pieces = re.fullmatch(rf"将([1-9]\d?)件{item}(?:强化|升级|提升)至([1-9]\d?)级", title)
    if pieces and int(pieces[1]) == total:
        return Goal("武器", title, done, total, int(pieces[2]))
    level = re.fullmatch(rf"将?{item}(?:等级达到|强化至|升级至|提升至)([1-9]\d?)级", title)
    if level and total in (1, int(level[1])):
        return Goal("武器", title, done, total, int(level[1]))
