"""Validated, read-only gameplay settings shared by one user-initiated run."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, replace
import json
from pathlib import Path


RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "gameplay.json"
MIN_INGOTS = 5_000
MIN_BUILD_MINUTES = 500
MIN_RESEARCH_MINUTES = 500
MAX_POWER_DEFICIT = 200_000
MIN_CARAVAN_LEAD = 200_000
MIN_ARENA_LEAD = 200_000
TASK_OPTIONS = {
    "每日任务": ("演武场", "每日必做"),
    "商队": ("他人商队", "我的商队", "同盟商队"),
    "寻宝": ("个人宝藏", "盟友宝藏"),
    "烽火台": (),
    "任务奏报": (),
}


@dataclass(frozen=True)
class Gameplay:
    version: int
    task_order: tuple[str, ...]
    repeat_task_plan: bool
    handoff_queue_reads: int
    ingot_reserve: int
    stamina_reserve: int
    build_speed_reserve_minutes: int
    research_speed_reserve_minutes: int
    build_refill: bool
    train_troops: bool
    training_refill: bool
    home_gift: bool
    home_help: bool
    home_recheck_seconds: int
    treasure_dispatch: bool
    treasure_prefer_list: bool
    treasure_auto_recommend: bool
    treasure_help: bool
    forge_stone_reserve: int
    allow_equipment_forge: bool
    dismiss_promotions: bool
    return_from_mall: bool
    main_objectives: tuple[str, ...]
    campaign_deficit_limit: int
    bandit_wait_all: bool
    report_hours: int
    claim_before_tab_switch: bool
    reward_recheck_seconds: int
    caravan_min_lead: int
    beacon_max_assists: int
    beacon_quick_actions: bool
    gather_limit: int
    gather_order: str
    arena_min_lead: int
    arena_retry_min_lead: int
    arena_exit_retries: int
    arena_free_refresh_limit: int
    remember_buildings: bool = True

    def can_spend_ingots(self, balance, cost):
        """Check an exact budget only. This does not authorize a purchase."""
        return (type(balance) is int and type(cost) is int and cost > 0
                and balance - cost >= self.ingot_reserve)

    def for_task(self, task):
        refill = task.get("build_refill", self.build_refill)
        if type(refill) is not bool:
            raise ValueError("建造资源补齐开关须为布尔值")
        return replace(self,
                       build_refill=refill,
                       stamina_reserve=max(self.stamina_reserve, task.get("keep", 0)),
                       build_speed_reserve_minutes=max(self.build_speed_reserve_minutes,
                                                       task.get("speed_reserve", 0)))

    def summary(self):
        plan = "按所选顺序循环" if self.repeat_task_plan else "只执行一轮"
        order = "相对缺口" if self.gather_order == "relative_gap" else "列表顺序"
        queue = "等全队返回" if self.bandit_wait_all else "行军栏或伸缩栏核实空位"
        forge = f"锻造石至少留 {self.forge_stone_reserve}" if self.allow_equipment_forge else "跳过装备锻造"
        promotions = "推广礼包只关窗" if self.dismiss_promotions else "不自动关闭推广"
        mall = "商城只点返回" if self.return_from_mall else "不自动退出商城"
        rewards = "切页前优先领奖" if self.claim_before_tab_switch else "按扫描顺序领奖"
        refill = "建造缺资源时一键补齐" if self.build_refill else "建造缺资源时跳过"
        troops = "领兵后训练最高已解锁等级" if self.train_troops else "跳过训兵"
        if self.train_troops and self.training_refill:
            troops += "，缺资源时一键补齐"
        home = "、".join(name for name, enabled in (
            ("领取爱心下方礼物", self.home_gift), ("点击同盟互助", self.home_help)) if enabled)
        if home:
            home += f"，每 {self.home_recheck_seconds} 秒复查，任务执行中顺延至下次主页空闲时"
        return (
            f"玩法规则 v{self.version} · config/gameplay.json · 主页优先操作 · {home or '关闭'}\n"
            f"元宝至少留 {self.ingot_reserve}，"
            f"体力至少留 {self.stamina_reserve}，"
            f"建造加速至少留 {self.build_speed_reserve_minutes} 分钟，科研加速至少留 {self.research_speed_reserve_minutes} 分钟，{refill}，{forge}，{promotions}，{mall}\n"
            f"进城记录建筑等级 {'开启' if self.remember_buildings else '关闭'} · "
            f"奏报{rewards} · {troops} · {'、'.join(self.main_objectives) or '跳过'} · 讨伐落后 {self.campaign_deficit_limit} 起跳过 · "
            f"流寇按任务原等级，{queue}，含奏报的组合任务{plan}，最长运行 {self.report_hours} 小时，"
            f"单独奏报等待期间每 {self.reward_recheck_seconds} 秒查奖励\n"
            f"商队掠夺须领先超过 {self.caravan_min_lead} · 烽火台最多协助 {self.beacon_max_assists} 次 · "
            f"15 级起一键操作{'开启' if self.beacon_quick_actions else '关闭'} · "
            f"采集按{order}，最多 {self.gather_limit} 队 · "
            f"演武场按列表至少领先 {self.arena_min_lead}，奏报进度不变时至少领先 "
            f"{max(self.arena_min_lead, self.arena_retry_min_lead)}，每日最多免费刷新 {self.arena_free_refresh_limit} 次"
        )


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复字段 {key}")
        result[key] = value
    return result


def _parse(data):
    if not isinstance(data, dict):
        raise ValueError("顶层须为对象")
    if type(data.get("version")) is int and data["version"] == 1:
        # Preserve a user's previous minimum lead without rewriting their file.
        lead = data.pop("arena_min_lead", None)
        if type(lead) is not int or not 250_000 <= lead <= 99_999_999:
            raise ValueError("旧版 arena_min_lead 无效")
        if "ingot_reserve" in data or "arena_deficit_limit" in data:
            raise ValueError("不可混用版本 1 和 2 的规则")
        reserve = data.get("build_speed_reserve_minutes")
        if type(reserve) is int and 0 <= reserve < MIN_BUILD_MINUTES:
            data["build_speed_reserve_minutes"] = MIN_BUILD_MINUTES
        data.update(version=2, ingot_reserve=MIN_INGOTS, arena_min_lead=lead)
    if "arena_deficit_limit" in data:
        # Earlier v2 used rival - own < limit. Keep stricter player settings.
        limit = data.pop("arena_deficit_limit")
        if "arena_min_lead" in data or type(limit) is not int or not -99_999_998 <= limit <= MAX_POWER_DEFICIT:
            raise ValueError("旧版 arena_deficit_limit 无效或与 arena_min_lead 重复")
        data["arena_min_lead"] = max(MIN_ARENA_LEAD, 1-limit)
    # Old files can retain the retired offset. Never increase a requested level.
    offset = data.pop("bandit_above_offset", 0)
    if type(offset) is not int or offset not in (0, 1):
        raise ValueError("旧版 bandit_above_offset 须为 0 或 1")
    # Earlier v2 files did not expose the report session duration.
    data.setdefault("report_hours", 24)
    order = data.setdefault("task_order", list(TASK_OPTIONS))
    if (not isinstance(order, list) or not all(isinstance(s,str) for s in order)
            or sorted(order) != sorted(TASK_OPTIONS)):
        raise ValueError("task_order 须包含全部五个任务且不得重复")
    data["task_order"] = tuple(order)
    data.setdefault("repeat_task_plan", True)
    data.setdefault("handoff_queue_reads", 6)
    data.setdefault("build_refill", True)
    data.setdefault("research_speed_reserve_minutes", MIN_RESEARCH_MINUTES)
    # Do not add a new resource expense to an older, customized rules file.
    data.setdefault("train_troops", False)
    data.setdefault("training_refill", False)
    data.setdefault("home_gift", True)
    data.setdefault("home_help", True)
    data.setdefault("home_recheck_seconds", 180)
    data.setdefault("beacon_quick_actions", True)
    # Legacy rule files allowed only reward collection.
    data.setdefault("treasure_dispatch", False)
    data.setdefault("treasure_prefer_list", True)
    data.setdefault("treasure_auto_recommend", True)
    data.setdefault("treasure_help", False)
    data.setdefault("remember_buildings", True)
    data.setdefault("claim_before_tab_switch", True)
    data.setdefault("reward_recheck_seconds", 300)
    data.setdefault("forge_stone_reserve", 100)
    data.setdefault("allow_equipment_forge", True)
    data.setdefault("dismiss_promotions", True)
    data.setdefault("return_from_mall", True)
    data.setdefault("caravan_min_lead", MIN_CARAVAN_LEAD)
    data.setdefault("arena_exit_retries", 1)
    data.setdefault("arena_retry_min_lead", 300_000)
    expected = {field.name for field in fields(Gameplay)}
    if missing := expected - data.keys():
        raise ValueError("缺少字段 " + ", ".join(sorted(missing)))
    if extra := data.keys() - expected:
        raise ValueError("未知字段 " + ", ".join(sorted(extra)))
    for key, lower, upper in (
        ("version", 2, 2),
        ("ingot_reserve", MIN_INGOTS, 99_999_999),
        ("stamina_reserve", 0, 999),
        ("build_speed_reserve_minutes", MIN_BUILD_MINUTES, 99_999_999),
        ("research_speed_reserve_minutes", MIN_RESEARCH_MINUTES, 99_999_999),
        ("forge_stone_reserve", 100, 99_999_999),
        ("campaign_deficit_limit", 0, MAX_POWER_DEFICIT),
        ("report_hours", 1, 24),
        ("handoff_queue_reads", 4, 12),
        ("home_recheck_seconds", 30, 3600),
        ("reward_recheck_seconds", 30, 3600),
        ("caravan_min_lead", MIN_CARAVAN_LEAD, 99_999_999),
        ("beacon_max_assists", 0, 60),
        ("gather_limit", 0, 3),
        ("arena_min_lead", MIN_ARENA_LEAD, 99_999_999),
        ("arena_retry_min_lead", 300_000, 99_999_999),
        ("arena_exit_retries", 0, 1),
        ("arena_free_refresh_limit", 0, 5),
    ):
        if type(data[key]) is not int or not lower <= data[key] <= upper:
            raise ValueError(f"{key} 须为 {lower} 到 {upper} 的整数")
    for key in ("repeat_task_plan","remember_buildings","bandit_wait_all","allow_equipment_forge","dismiss_promotions",
                "return_from_mall","build_refill","train_troops","training_refill","home_gift","home_help",
                "treasure_dispatch","treasure_prefer_list","treasure_auto_recommend","treasure_help",
                "claim_before_tab_switch","beacon_quick_actions"):
        if type(data[key]) is not bool:
            raise ValueError(f"{key} 须为 true 或 false")
    if data["gather_order"] not in ("relative_gap", "screen"):
        raise ValueError("gather_order 须为 relative_gap 或 screen")
    objectives = data["main_objectives"]
    if (not isinstance(objectives, list)
            or any(item not in ("讨伐", "武将", "建筑", "演武场", "武器", "采集", "科研") for item in objectives)
            or len(set(objectives)) != len(objectives)):
        raise ValueError("main_objectives 须为不重复的数组，可选讨伐、武将、建筑、演武场、武器、采集、科研")
    data["main_objectives"] = tuple(objectives)
    return Gameplay(**data)


def load_rules(path=None):
    path = RULES_PATH if path is None else Path(path)
    try:
        return _parse(json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique))
    except (OSError, ValueError, RecursionError) as error:
        raise RuntimeError(f"玩法规则读取失败，请检查 {path} · {error}") from error


_active = ContextVar("gameplay", default=None)


def current_rules():
    return _active.get() or load_rules()


@contextmanager
def rule_session(policy):
    """Pin the snapshot across combined tasks, idle polling and page recovery."""
    token = _active.set(policy)
    try:
        yield
    finally:
        _active.reset(token)


if __name__ == "__main__":
    try:
        print(load_rules().summary())
    except RuntimeError as error:
        raise SystemExit(str(error))
