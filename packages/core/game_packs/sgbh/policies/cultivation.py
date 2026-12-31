"""武将培养顺序和材料使用条件。"""
from dataclasses import dataclass, fields
import json
from pathlib import Path
from game_packs.sgbh.paths import ROOT
import re


PREFERENCES_PATH = ROOT / "config" / "cultivation.json"


@dataclass(frozen=True)
class Preferences:
    priority: tuple[str, ...]
    allow_equipment_fodder: bool
    allow_universal_shards: bool

    def summary(self):
        gear = "仅闲置未强化的灰绿装备" if self.allow_equipment_fodder else "不用装备作材料"
        shards = "同品质通用碎片仅补一阶缺口，赵云、吕布除外" if self.allow_universal_shards else "不用通用碎片"
        return f"培养顺序 {' → '.join(self.priority)} · 强化材料{gear}。普通培养仅用专属碎片，指引任务按 guided_star_exchange 补一格。普通培养偏好 · {shards}"

    def can_feed_equipment(self, quality, *, equipped, level):
        return (self.allow_equipment_fodder and quality in ("灰", "绿")
                and equipped is False and type(level) is int and level == 0)

    def shards_needed(self, hero, *, owned, required, available, same_quality):
        """按当前一阶的专属碎片需求计算要补的通用碎片，0 表示不兑换。"""
        if (not self.allow_universal_shards or hero not in self.priority
                or hero in ("赵云", "吕布") or same_quality is not True
                or not all(type(n) is int and n >= 0 for n in (owned, required, available))):
            return 0
        missing = required - owned
        return missing if 0 < missing <= available else 0

def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("配置字段重复")
    return data


def load_preferences(path=None):
    path = PREFERENCES_PATH if path is None else Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_fields)
        if isinstance(data, dict) and type(data.pop("prefer_recommended_donations", False)) is not bool:
            raise ValueError("旧捐助开关须为布尔值")
        if not isinstance(data, dict) or set(data) != {f.name for f in fields(Preferences)}:
            raise ValueError("配置字段缺失或多余")
        names = data.pop("priority")
        if (not isinstance(names, list) or not names
                or not all(isinstance(s, str) and re.fullmatch(r"[\u4e00-\u9fff]{2,6}", s) for s in names)
                or len(set(names)) != len(names)):
            raise ValueError("priority 须为非空、不重复的中文武将姓名列表")
        if any(type(value) is not bool for value in data.values()):
            raise ValueError("培养开关须为 true 或 false")
        return Preferences(tuple(names), **data)
    except (OSError, ValueError, RecursionError) as error:
        raise RuntimeError(f"培养偏好读取失败，请检查 {path.name} · {error}") from error
