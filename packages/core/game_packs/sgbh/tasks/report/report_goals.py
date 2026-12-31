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
    camp: str = ""
    star_stage: int = 0

    @property
    def equipment_mode(self):
        return "forge" if "锻造" in self.title else "enhance"


def scan_label(reader, image, text, top):
    """Display only. A short crop cannot prove progress or authorize navigation."""
    if text:
        return text
    box = (20, top+1, 170, 35)
    label = reader.read(image, box, 4)
    if label and label == reader.read(image, box, 5):
        return label
    return ""


def scan_note(log, seen, source, page, text, reason, y):
    """Keep changed progress, suppress overlapping rows only within this pass."""
    label = text or f"第{page}屏位置{y}文字未读清"
    key = (source, label, reason)
    if key in seen:
        return
    seen.add(key)
    goal = parse_goal(text) if text else None
    if goal:
        label = f"{goal.title} {goal.done}/{goal.total}"
    log(f"扫描明细 · {source}第{page}屏 · {label} · {reason}")


def unmatched_scan_reason(text):
    independent = (
        (r"同盟帮助\d+次", "由轮询同盟互助和主页握手检查"),
        (r"完成\d+次烽火台军情", "由独立烽火台任务组推进"),
        (r"领取居民献礼\d+次", "由城内居民献礼轮询推进"),
        (r"进行\d+次跑商(?:发车|掠夺)", "由独立商队任务组推进"),
        (r"完成\d+次寻宝派遣", "由独立寻宝任务组推进"),
        (r"采集\d+次", "由各资源采集任务推进，当前没有独立次数前往分支"),
        (r"升级\d+次建筑", "由指定建筑和空闲建造任务推进，当前没有独立次数前往分支"),
        (r"治疗\d+个伤兵", "当前没有伤兵治疗前往规则"),
        (r"击败\d+次任意等级的山贼寨", "当前没有此奏报山贼寨前往规则"),
    )
    for pattern, reason in independent:
        if re.match(pattern,text):
            return f"未执行，{reason}"
    if not text:
        return "未执行，任务文字或进度未读清"
    return "未执行，未匹配任务规则或进度不完整"


def visible_progress(text):
    match = re.search(r"(?<!\d)(\d{1,9})/([1-9]\d{0,8})\)?$",text)
    if match:
        return tuple(map(int,match.groups()))


def gather_goal(text):
    row = GATHER_ROW.fullmatch(text)
    if row and row[1] == row[4] and int(row[3]) < int(row[4]):
        return Goal("采集", text[:row.start(3)], int(row[3]), int(row[4]),
                    resource=RESOURCES[row[2]])


def parse_goal(text, *, completed_arena=False):
    """Only navigate incomplete rows. A victory count is not a challenge count."""
    if text.startswith("训练"):
        daily = re.fullmatch(r"(训练([1-9]\d{0,8})个([步弓骑]兵))(\d{1,9})/([1-9]\d{0,8})",
                             re.sub(r"\((\d+/\d+)\)$", r"\1", text))
        if daily and daily[2] == daily[5] and int(daily[4]) < int(daily[5]):
            return Goal("训练",daily[1],int(daily[4]),int(daily[5]),camp=daily[3]+"营")
        row = re.fullmatch(r"(训练([1-9]\d{0,8})位([1-9]\d?)级以上的?([步弓骑]兵))"
                           r"(\d{1,9})/([1-9]\d{0,8})", re.sub(r"\((\d+/\d+)\)$", r"\1", text))
        if row and row[2] == row[6] and int(row[5]) < int(row[6]):
            return Goal("训练", row[1], int(row[5]), int(row[6]), int(row[3]), camp=row[4]+"营")
        return
    if text.startswith("采集"):
        return gather_goal(text)
    text = re.sub(r"\((\d{1,5}/\d{1,5})\)$", r"\1", text)
    if re.fullmatch(r"完成3次普通招募[012]/3", text):
        return Goal("招募", "完成3次普通招募", int(text[-3]), 3)
    match = re.fullmatch(r"(.+?[场次级关备器技星阶件])(\d{1,5})/([1-9]\d{0,4})", text)
    if not match:
        return
    title, done, total = match[1], int(match[2]), int(match[3])
    arena = re.fullmatch(
        r"(?:在?演武场中?(?:挑战|胜利|获胜|切磋|战斗)|(?:参与|参加|挑战)演武场)([1-9]\d{0,4})[场次]", title)
    if arena and int(arena[1]) == total and (done < total or completed_arena and done == total):
        return Goal("演武场", title, done, total)
    if done >= total:
        return
    hero = re.fullmatch(r"将([1-5])名武将(?:提升至|升级到|升级至|提升到)([1-9]\d?)级", title)
    if hero and int(hero[1]) == total:
        return Goal("武将", title, done, total, int(hero[2]))
    star = re.fullmatch(r"培养([1-9]\d?)[个名]武将至([1-5])星(?:([1-4])阶)?", title)
    if star and int(star[1]) == total and not (star[2] == "5" and star[3]):
        return Goal("升星", title, done, total, int(star[2]), star_stage=int(star[3] or 0))
    if title == f"同盟捐助{total}次":
        return Goal("同盟捐助", title, done, total)
    if title == f"完成{total}件居民事件":
        return Goal("居民事件", title, done, total)
    if title == f"研究{total}次科技":
        return Goal("科研", title, done, total)
    if re.fullmatch(r"讨伐通过[1-9]\d{0,2}[-一—–－][1-9]\d?关", title):
        return Goal("讨伐", title, done, total)
    forge = re.fullmatch(r"(?:进行)?(?:锻造(?:武将)?装备|(?:武将)?装备锻造)([1-9]\d{0,3})次", title)
    if forge and int(forge[1]) == total:
        return Goal("武器", title, done, total, quality="传奇")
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
