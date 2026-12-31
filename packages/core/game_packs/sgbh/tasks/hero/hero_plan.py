"""Per-account roster cache and versioned user choices. A worker pins a plan for one turn."""
import json
import time
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

MODE_LABELS = {"level": "升级", "star": "升星", "enhance": "装备强化", "forge": "装备锻造"}
MODES = tuple(MODE_LABELS)


def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write(path, data, *, expected_version=None):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False)
    source = Path(tmp.name)
    try:
        with tmp:
            json.dump(data, tmp, ensure_ascii=False, indent=2)
        # Windows readers can briefly block replacement. Never replay a game action.
        for attempt in range(6):
            if expected_version is not None and read_plan(path.parent)["version"] != expected_version:
                raise ValueError("方案已变化，请重新打开")
            try:
                source.replace(path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.05 * (attempt + 1))
    except Exception:
        with suppress(OSError):
            source.unlink(missing_ok=True)
        raise


def exchange_eligible(name):
    return bool(name) and name not in ("赵云","吕布") and not name.startswith("待核对")


def empty():
    return dict(version=0, level=[], star=[], enhance=[], forge=[], exchange=[],
                wait_enhance=False, wait_forge=False, wait_level=False,
                wait_star=False, reserve={"传奇":0, "史诗":0, "精英":0}, levels={}, stars={})


def validate(plan):
    if (not isinstance(plan,dict) or set(plan)!=set(empty())
            or type(plan["version"]) is not int or plan["version"] < 0):
        raise ValueError("武将方案版本或字段无效")
    for key in (*MODES, "exchange"):
        ids = plan[key]
        if (not isinstance(ids,list) or any(not isinstance(i,str) or not i for i in ids)
                or len(set(ids))!=len(ids)):
            raise ValueError("培养名单无效或武将重复")
    if not set(plan["exchange"]) <= set(plan["star"]):
        raise ValueError("仅可为参与升星的武将授权兑换")
    if any(type(plan["wait_"+k]) is not bool for k in MODES):
        raise ValueError("培养等待策略无效")
    for key, allowed, maximum in (("levels",plan["level"],99),("stars",plan["star"],5),
                                  ("reserve",empty()["reserve"],99999)):
        values=plan[key]
        if (not isinstance(values,dict) or not set(values)<=set(allowed)
                or key=="reserve" and set(values)!=set(allowed)
                or any(type(v) is not int or not (0 if key=="reserve" else 1)<=v<=maximum
                       for v in values.values())):
            raise ValueError("培养目标或碎片保留数量无效")
    return plan


def read_plan(folder):
    plan = load(folder/"hero-plan.json", empty())
    # Old plans carry no equipment authorization. Reject partially written new plans.
    if isinstance(plan, dict) and not {"enhance", "forge", "wait_enhance", "wait_forge"}.intersection(plan):
        plan.update(enhance=[], forge=[], wait_enhance=False, wait_forge=False)
    return validate(plan)


def save_plan(folder, plan):
    validate(plan)
    updated=dict(plan,version=plan["version"]+1)
    write(folder/"hero-plan.json",updated,expected_version=plan["version"])
    return updated


class Turn:
    def __init__(self, folder, log):
        self.folder = folder
        self.log = log
        self.path = folder/"heroes.json"
        self.blocked = False
        self.used = set()
        self.roster = {"heroes":[]}
        try:
            self.plan=read_plan(folder)
            cached=load(self.path,self.roster)
            if not isinstance(cached,dict) or not isinstance(cached.get("heroes"),list):
                raise ValueError("武将名单损坏")
            self.roster=cached
        except (ValueError,OSError) as err:
            self.plan=empty()
            self.blocked=True
            log(f"武将培养 · 方案读取失败，禁止培养 · {err}")
        log(f"武将培养 · {folder.name} · 方案 V{self.plan['version']}" if self.plan["version"]
            else "武将培养 · 未配置，仅扫描，不消耗培养资源")

    def candidates(self, mode):
        if self.blocked or mode in self.used:
            return []
        self.used.add(mode)
        index={h["id"]:h for h in self.roster["heroes"]}
        ids=self.plan[mode]
        if len(index)!=len(self.roster["heroes"]) or any(i not in index for i in ids):
            self.blocked=True
            self.log("武将培养 · 配置武将缺失或身份重复，暂停培养，请重新扫描")
            return []
        result=[index[i] for i in ids] if self.plan["version"] else []
        self.log(MODE_LABELS[mode]+" · 培养顺序 "+
                 (" → ".join(h["name"] for h in result) or "未启用，保留资源"))
        return result

    def update(self, hero, **changes):
        hero.update(changes)
        write(self.path,self.roster)


def active():
    from scheduler import rotation
    return getattr(rotation,"hero_turn",None)
