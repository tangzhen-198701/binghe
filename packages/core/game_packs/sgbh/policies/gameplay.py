"""Validated, read-only gameplay settings shared by one user-initiated run."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields, replace
import json
from pathlib import Path
from game_packs.sgbh.paths import ROOT


RULES_PATH = ROOT / "config" / "gameplay.json"
MIN_INGOTS = 5_000
MIN_BUILD_MINUTES = 500
MIN_RESEARCH_MINUTES = 500
MAX_POWER_DEFICIT = 200_000
DEFAULT_CARAVAN_LEVEL_LEAD = 5
MAX_CARAVAN_LEVEL_LEAD = 490
CARAVAN_QUALITIES = ("传奇", "史诗", "精英", "优良", "普通")
LOOT_ORDER = ("传奇", "史诗", "精英", "普通")
DEFAULT_LOOT = LOOT_ORDER[:2]
MIN_ESCORTS = {"传奇": 5, "史诗": 5, "精英": 4, "优良": 4, "普通": 3}
BEACON_MISSIONS = ("特等采集", "招抚流民", "征伐流寇", "讨平山贼", "集结营寨")
MIN_ARENA_LEAD = 200_000
ALLIANCE_OPTIONS = ("自动同盟战争", "领取同盟礼物", "支援同盟互助", "捐助同盟科技")
WORK_POLL = "居民工作分配"
QUEUE_OPTIONS = ("空闲建造", "领兵续训", "空闲研究", "居民献礼")
CAMPAIGN_POLL = "讨伐宝箱奖励领取"
MARCH_POLL = "任务奖励领取"
MENGHUO_POLL = "七擒孟获"
RECRUIT_POLL = "免费招募"
HEAL_POLL = "治疗伤兵"
MAIL_POLL = "信函领取"
NOBILITY_POLL = "爵位经验领取"
POLL_FINISH_ORDER = (MAIL_POLL, CAMPAIGN_POLL, WORK_POLL, HEAL_POLL)
INTERVAL_KEYS = {"resident_work": WORK_POLL, "healing": HEAL_POLL}
RESEARCH_ORDER = ("角逐", "内政", "军事")
BUILDING_ORDER = ("火炉", "步兵营", "弓兵营", "骑兵营", "研究所", "军医所", "猎人小屋", "煤矿",
                  "铁矿", "厨房", "伐木场", "使节馆舍", "都督府", "仓库", "医馆", "居民房")
DAILY_ITEMS = ("群雄讨董", "七擒孟获", "同盟捐助", "免费招募", "资源采集", "科研加速")


def daily_selection(items):
    if "每日必做" not in items:
        return ()
    # Old plans only carried the parent. New plans omit empty parents.
    return tuple(k for k in DAILY_ITEMS if k in items) or DAILY_ITEMS


TASK_OPTIONS = {
    "每日任务": ("演武场", "每日必做"),
    "商队": ("他人商队", "我的商队", "同盟商队"),
    "寻宝": ("个人宝藏", "盟友宝藏"),
    "烽火台": (),
    "任务奏报": (),
}


def loot_qualities(value):
    if (not isinstance(value, (list, tuple)) or not value
            or any(q not in LOOT_ORDER for q in value) or len(set(value)) != len(value)):
        raise ValueError("caravan_loot_qualities 须从传奇、史诗、精英、普通中至少选一项且不重复")
    return tuple(q for q in LOOT_ORDER if q in value)


def building_order(value):
    if (not isinstance(value, (list, tuple)) or not all(isinstance(x, str) for x in value)
            or sorted(value) != sorted(BUILDING_ORDER)):
        raise ValueError("building_order 须包含所有建筑各一次")
    return tuple(value)


@dataclass(frozen=True)
class Gameplay:
    version: int
    task_order: tuple[str, ...]
    repeat_task_plan: bool
    poll_interval_seconds: int
    poll_task_intervals: tuple[tuple[str, int], ...]
    poll_finish_order: tuple[str, ...]
    rally_recheck_hours: int
    research_order: tuple[str, ...]
    building_order: tuple[str, ...]
    handoff_queue_reads: int
    ingot_reserve: int
    allow_ingot_spending: bool
    stamina_reserve: int
    build_speed_reserve_minutes: int
    research_speed_reserve_minutes: int
    build_refill: bool
    build_progress_limit: int
    build_detail_speed: bool
    train_troops: bool
    train_idle_camps: bool
    training_refill: bool
    training_speed_reserve_minutes: int
    training_exit_steps: int
    training_blank_recovery: bool
    report_scan_limit: int
    recovery_blank_attempts: int
    training_portrait_gap: int
    home_gift: bool
    poll_claim_welcome: bool
    home_help: bool
    alliance_donation_limit: int
    report_alliance_map_entry: bool
    report_retry_missed_donation: bool
    alliance_tech_pages: int
    alliance_top_chest: bool
    march_gift: bool
    march_loot_wait_seconds: int
    home_panel_return: bool
    home_recheck_seconds: int
    alliance_cart_board: bool
    alliance_gift_limit: int
    alliance_cart_scroll_limit: int
    treasure_dispatch: bool
    treasure_prefer_list: bool
    treasure_auto_recommend: bool
    treasure_help: bool
    treasure_recheck_help: bool
    equipment_furnace_level: int
    forge_stone_reserve: int
    allow_equipment_forge: bool
    dismiss_promotions: bool
    startup_prompts: bool
    return_from_mall: bool
    main_objectives: tuple[str, ...]
    campaign_deficit_limit: int
    campaign_chapter_rewards: bool
    hero_level_first: bool
    guided_star_exchange: bool
    guide_target_assist: bool
    report_campaign_chest: bool
    campaign_next_chapter: bool
    campaign_start_unrated: bool
    campaign_retry_after_growth: bool
    bandit_confirm_progress: bool
    campaign_result_seconds: int
    bandit_wait_all: bool
    bandit_shortage_probe_ms: int
    bandit_drag_probes: int
    bandit_reinforce: bool
    bandit_keep_formation: bool
    bandit_power_without_odds: bool
    report_hours: int
    claim_before_tab_switch: bool
    reward_recheck_seconds: int
    caravan_min_level_lead: int
    caravan_loot_qualities: tuple[str, ...]
    caravan_quality_order: tuple[str, ...]
    caravan_min_escorts: dict[str, int]
    beacon_max_assists: int
    beacon_quick_actions: bool
    beacon_contest_claim_today: bool
    beacon_continue_missions: bool
    beacon_queue_precheck: bool
    beacon_missions: tuple[str, ...]
    beacon_stamina_items: int
    gather_limit: int
    gather_queue_precheck: bool
    gather_defer_full: bool
    gather_continue_after_pending: bool
    gather_repeat_incomplete: bool
    daily_follow_tasks: bool
    skip_completed_recruit: bool
    daily_research: bool
    gather_order: str
    daily_gather_keep_level: bool
    report_food_wood_retry_on_miss: bool
    arena_use_all_free: bool
    arena_min_lead: int
    arena_retry_min_lead: int
    arena_exit_retries: int
    arena_free_refresh_limit: int
    remember_buildings: bool = True
    dongzhuo: bool = False
    dongzhuo_queue_retries: int = 3
    menghuo: bool = False
    menghuo_poll: bool = True
    menghuo_bandit_limit: int = 3
    allow_equipment_enhance: bool = True
    hero_auto_scan: bool = True
    hero_exchange_default: bool = True
    free_healing: bool = True
    resource_healing: bool = True
    retry_free_healing_next_poll: bool = True
    scene_free: bool = True
    healing_help_shortcut: bool = True
    mail_claim: bool = True
    nobility_claim: bool = True
    resident_work: bool = True

    def interval_text(self, label):
        seconds = dict(self.poll_task_intervals)[label]
        return f"{seconds//60} 分钟" if seconds % 60 == 0 else f"{seconds} 秒"

    def can_spend_ingots(self, balance, cost):
        """Require spending permission and an exact budget."""
        return (self.allow_ingot_spending is True and type(balance) is int and type(cost) is int and cost > 0
                and balance - cost >= self.ingot_reserve)

    def for_task(self, task):
        refill = task.get("build_refill", self.build_refill)
        if type(refill) is not bool:
            raise ValueError("建造资源补齐开关须为布尔值")
        reserve = task.get("speed_reserve", 0)
        if type(reserve) is not int or not 0 <= reserve <= 99_999_999:
            raise ValueError("建造加速保留分钟数须为非负整数且不超过 99999999")
        lead = task.get("caravan_min_level_lead", self.caravan_min_level_lead)
        if type(lead) is not int or not 1 <= lead <= MAX_CARAVAN_LEVEL_LEAD:
            raise ValueError(f"商队掠夺等级差须为 1 到 {MAX_CARAVAN_LEVEL_LEAD} 的整数")
        return replace(self,
                       caravan_min_level_lead=lead,
                       caravan_loot_qualities=loot_qualities(task.get("caravan_loot_qualities", self.caravan_loot_qualities)),
                       build_refill=refill,
                       stamina_reserve=max(self.stamina_reserve, task.get("keep", 0)),
                       build_speed_reserve_minutes=max(self.build_speed_reserve_minutes,
                                                       reserve))

    def summary(self):
        plan = "按所选顺序循环" if self.repeat_task_plan else "只执行一轮"
        order = "相对缺口" if self.gather_order == "relative_gap" else "列表顺序"
        arena = "切磋至免费次数用完" if self.arena_use_all_free else "每轮最多切磋一场"
        queue = "等全队返回" if self.bandit_wait_all else "行军栏或伸缩栏核实空位"
        forge = f"锻造石至少留 {self.forge_stone_reserve}" if self.allow_equipment_forge else "跳过装备锻造"
        if not self.allow_equipment_enhance:
            forge = "跳过装备强化，" + forge
        promotions = "推广礼包只关窗" if self.dismiss_promotions else "不自动关闭推广"
        mall = "商城只点返回" if self.return_from_mall else "不自动退出商城"
        rewards = "切页前优先领奖" if self.claim_before_tab_switch else "按扫描顺序领奖"
        refill = "建造缺资源时一键补齐" if self.build_refill else "建造缺资源时跳过"
        troops = "领兵后训练最高已解锁等级" if self.train_troops else "跳过训兵"
        if self.train_troops and self.train_idle_camps:
            troops += "，空闲兵营也开训"
        if self.train_troops and self.training_refill:
            troops += "，缺资源时一键补齐"
        if self.train_troops:
            troops += f"，开训后最多退 {self.training_exit_steps} 层，不加速"
            if "训练" in self.main_objectives:
                troops += f"，任务前往时已有队列可加速，专用及通用各留 {self.training_speed_reserve_minutes} 分钟"
        home = "、".join(name for name, enabled in (
            ("领取爱心下方礼物", self.home_gift), ("点击同盟帮助或同盟互助", self.home_help)) if enabled)
        if self.march_gift:
            home = "、".join(filter(None, (home, "行军礼盒见数字即领战利品")))
        if home:
            home += f"，每 {self.home_recheck_seconds} 秒复查，任务执行中顺延至下次主页空闲时"
        return (
            f"玩法规则 v{self.version} · config/gameplay.json · 主页优先操作 · {home or '关闭'}\n"
            f"聊天页与主页快捷操作后自动返回{'开启' if self.home_panel_return else '关闭'} · "
            "禁止使用元宝，"
            f"体力至少留 {self.stamina_reserve}，"
            f"太学院 {' → '.join(self.research_order)}，建造加速至少留 {self.build_speed_reserve_minutes} 分钟，科研加速至少留 {self.research_speed_reserve_minutes} 分钟，{refill}，{forge}，{promotions}，{mall}\n"
            f"进城记录建筑等级 {'开启' if self.remember_buildings else '关闭'} · 手势辅助定位 {'开启' if self.guide_target_assist else '关闭'} · "
            f"奏报{rewards} · {troops} · {'、'.join(self.main_objectives) or '跳过'} · 讨伐落后超过 {self.campaign_deficit_limit} 跳过 · "
            f"流寇按任务原等级，{queue}，{'先确认上次进度' if self.bandit_confirm_progress else '每次独立核对队列和进度'}，含奏报的组合任务{plan}，最长运行 {self.report_hours} 小时，"
            f"单独奏报等待期间每 {self.reward_recheck_seconds} 秒查奖励\n"
            f"轮询任务每 {self.poll_interval_seconds//60} 分钟检查，等普通任务整轮结束，"
            f"入场提示{'先领取、确定，再关窗' if self.startup_prompts else '不做通用处理'} · "
            f"居民工作分配间隔 {self.interval_text(WORK_POLL)}，治疗伤兵间隔 {self.interval_text(HEAL_POLL)}，"
            f"爵位经验{'按勾选使用已有卡并按倒计时领免费礼盒' if self.nobility_claim else '已关闭'} · "
            f"居民工作分配{'按头像红点检查并补空位' if self.resident_work else '已关闭'} · "
            f"自动集结开启后 {self.rally_recheck_hours} 小时内跳过 · "
            f"同盟礼物左上宝箱{'按数字角标领一次' if self.alliance_top_chest else '已关闭'} · "
            f"同盟科技每轮最多普通捐助 {self.alliance_donation_limit} 次，"
            f"从下往上、同排从右往左查高亮科技，最多 {self.alliance_tech_pages} 屏，不用元宝 · "
            f"同盟商队库存赠礼上限 {self.alliance_gift_limit if self.alliance_cart_board else 0} 份，不补票、不换车 · "
            f"我的商队发车顺序 {' → '.join(self.caravan_quality_order)} · "
            f"他人商队先选 {' → '.join(self.caravan_loot_qualities)}，免费刷新耗尽后补选精英、普通 · "
            f"他人商队前五名总等级至少领先 {self.caravan_min_level_lead} 级才掠夺 · 烽火台最多协助 {self.beacon_max_assists} 次 · "
            f"15 级起一键操作{'开启' if self.beacon_quick_actions else '关闭'} · "
            f"角逐前一天{'勾选今日不再提示并领取' if self.beacon_contest_claim_today else '不自动确认领奖'} · "
            f"协助后继续检查军情{'开启' if self.beacon_continue_missions else '关闭'} · "
            f"烽火台行军{'先查队列' if self.beacon_queue_precheck else '直接前往'} · "
            f"军情{'、'.join(self.beacon_missions) if self.beacon_max_assists and self.beacon_missions else '关闭'} · "
            f"七擒孟获{'优先现有目标，必要时使用头冠' if self.menghuo else '关闭'} · "
            f"群雄讨董{'有空队即按当前配兵出征' if self.dongzhuo else '关闭'} · "
            f"采集{'先查队列' if self.gather_queue_precheck else '直接出征'}，按{order}，每轮最多 {self.gather_limit} 队，"
            f"{'满队暂缓其他采集，' if self.gather_defer_full else ''}"
            f"{'未完成下轮继续' if self.gather_repeat_incomplete else '同种资源每天一次'} · "
            f"每日演武场{arena}，按列表至少领先 {self.arena_min_lead}，奏报进度不变时至少领先 "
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
    data.setdefault("allow_ingot_spending",False)
    if data["allow_ingot_spending"] is not False:
        raise ValueError("allow_ingot_spending 必须为 false，助手禁止使用元宝")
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
    data.setdefault("poll_interval_seconds", 300)
    intervals = data.get("poll_task_intervals", {})
    if (not isinstance(intervals, dict) or intervals.keys() - INTERVAL_KEYS.keys()
            or any(type(n) is not int or not 300 <= n <= 86400 for n in intervals.values())):
        raise ValueError("poll_task_intervals 仅支持 resident_work、healing，间隔须为 300 到 86400 的整数秒")
    data["poll_task_intervals"] = tuple((label, intervals.get(key, 3600)) for key, label in INTERVAL_KEYS.items())
    finish = data.get("poll_finish_order", POLL_FINISH_ORDER)
    # Keep the relative mail/campaign order of existing three-task configurations.
    if isinstance(finish, (list, tuple)) and len(finish) == 3 and finish[-1] == HEAL_POLL:
        finish = (*finish[:-1], WORK_POLL, HEAL_POLL)
    if (not isinstance(finish, (list, tuple)) or len(finish) != len(POLL_FINISH_ORDER)
            or not all(name in finish for name in POLL_FINISH_ORDER) or tuple(finish[-2:]) != (WORK_POLL, HEAL_POLL)):
        raise ValueError("poll_finish_order 须先列信函领取和讨伐宝箱奖励领取，再按顺序列居民工作分配、治疗伤兵")
    data["poll_finish_order"] = tuple(finish)
    data.setdefault("campaign_result_seconds", 120)
    data.setdefault("campaign_chapter_rewards", True)
    data.setdefault("hero_level_first", True)
    data.setdefault("hero_auto_scan", True)
    data.setdefault("hero_exchange_default", True)
    data.setdefault("guided_star_exchange", False)
    data.setdefault("guide_target_assist", True)
    data.setdefault("bandit_shortage_probe_ms", 800)
    data.setdefault("bandit_drag_probes", 3)
    data.setdefault("bandit_reinforce", True)
    data.setdefault("bandit_keep_formation", True)
    data.setdefault("bandit_power_without_odds", True)
    data.setdefault("report_campaign_chest", True)
    data.setdefault("campaign_next_chapter", True)
    data.setdefault("campaign_start_unrated", False)
    data.setdefault("campaign_retry_after_growth", True)
    data.setdefault("bandit_confirm_progress", False)
    data.setdefault("rally_recheck_hours", 8)
    order = data.get("research_order", RESEARCH_ORDER)
    if not isinstance(order, (list, tuple)) or len(order) != 3 or not all(x in order for x in RESEARCH_ORDER):
        raise ValueError("research_order 须包含角逐、内政、军事各一次")
    data["research_order"] = tuple(order)
    data["building_order"] = building_order(data.get("building_order", BUILDING_ORDER))
    data.setdefault("handoff_queue_reads", 6)
    data.setdefault("build_refill", True)
    data.setdefault("build_progress_limit", 20)
    data.setdefault("build_detail_speed", True)
    data.setdefault("research_speed_reserve_minutes", MIN_RESEARCH_MINUTES)
    # Do not add a new resource expense to an older, customized rules file.
    data.setdefault("dongzhuo", False)
    data.setdefault("dongzhuo_queue_retries", 3)
    data.setdefault("menghuo", False)
    # Legacy true also requires a verified daily card. False stays disabled.
    if data.setdefault("menghuo_poll", "daily_card") == "daily_card":
        data["menghuo_poll"] = True
    data.setdefault("menghuo_bandit_limit", 3)
    data.setdefault("train_troops", False)
    data.setdefault("train_idle_camps", False)
    data.setdefault("training_refill", False)
    data.setdefault("training_speed_reserve_minutes", 500)
    data.setdefault("training_exit_steps", 4)
    data.setdefault("training_blank_recovery", True)
    data.setdefault("report_scan_limit", 16)
    data.setdefault("recovery_blank_attempts", 2)
    data.setdefault("training_portrait_gap", 4)
    data.setdefault("home_gift", True)
    data.setdefault("poll_claim_welcome", True)
    data.setdefault("home_help", True)
    data.setdefault("healing_help_shortcut", True)
    data.setdefault("alliance_donation_limit", 20)
    data.setdefault("report_alliance_map_entry", True)
    data.setdefault("report_retry_missed_donation", True)
    if type(data.pop("alliance_donation_neighbors", True)) is not bool:
        raise ValueError("alliance_donation_neighbors 须为布尔值")
    data.setdefault("alliance_tech_pages", 8)
    data.setdefault("alliance_top_chest", True)
    data.setdefault("free_healing", True)
    data.setdefault("resource_healing", True)
    data.setdefault("retry_free_healing_next_poll", True)
    data.setdefault("scene_free", True)
    data.setdefault("mail_claim", True)
    data.setdefault("nobility_claim", True)
    data.setdefault("resident_work", True)
    data.setdefault("march_gift", True)
    data.setdefault("march_loot_wait_seconds", 8)
    data.setdefault("home_panel_return", True)
    data.setdefault("home_recheck_seconds", 300)
    data.setdefault("beacon_quick_actions", True)
    data.setdefault("beacon_continue_missions", True)
    data.setdefault("beacon_queue_precheck", False)
    data.setdefault("beacon_stamina_items", 3)
    data.setdefault("treasure_recheck_help", True)
    missions = data.setdefault("beacon_missions", list(BEACON_MISSIONS))
    if (not isinstance(missions, list) or any(m not in BEACON_MISSIONS for m in missions)
            or len(set(missions)) != len(missions)):
        raise ValueError("beacon_missions 须为不重复的数组，可选" + "、".join(BEACON_MISSIONS))
    data["beacon_missions"] = tuple(missions)
    # Legacy rule files allowed only reward collection.
    data.setdefault("alliance_cart_board", False)
    data.setdefault("alliance_gift_limit", 0)
    data.setdefault("alliance_cart_scroll_limit", 5)
    data.setdefault("treasure_dispatch", False)
    data.setdefault("treasure_prefer_list", True)
    data.setdefault("treasure_auto_recommend", True)
    data.setdefault("treasure_help", False)
    data.setdefault("remember_buildings", True)
    data.setdefault("claim_before_tab_switch", True)
    data.setdefault("reward_recheck_seconds", 300)
    data.setdefault("forge_stone_reserve", 0)
    data.setdefault("equipment_furnace_level", 15)
    data.setdefault("allow_equipment_enhance", True)
    data.setdefault("allow_equipment_forge", True)
    data.setdefault("dismiss_promotions", True)
    data.setdefault("startup_prompts", True)
    data.setdefault("return_from_mall", True)
    # Version 2 used a separate power gate and a lower threshold for navigation.
    if "caravan_min_lead" in data:
        obsolete = data.pop("caravan_min_lead")
        if type(obsolete) is not int or not 200_000 <= obsolete <= 99_999_999:
            raise ValueError("旧版 caravan_min_lead 无效")
        lead = data.get("caravan_min_level_lead")
        if type(lead) is int and 3 <= lead < DEFAULT_CARAVAN_LEVEL_LEAD:
            data["caravan_min_level_lead"] = DEFAULT_CARAVAN_LEVEL_LEAD
    data.setdefault("caravan_min_level_lead", DEFAULT_CARAVAN_LEVEL_LEAD)
    data["caravan_loot_qualities"] = loot_qualities(data.get("caravan_loot_qualities", DEFAULT_LOOT))
    qualities = data.setdefault("caravan_quality_order", list(CARAVAN_QUALITIES))
    if isinstance(qualities,list) and all(isinstance(q,str) for q in qualities):
        legacy = sorted(qualities) == sorted(("传奇","史诗","精良","普通"))
        qualities = ["精英" if q == "精良" else q for q in qualities]
        if legacy:
            qualities.insert(qualities.index("普通"),"优良")
    if (not isinstance(qualities, list) or not all(isinstance(q, str) for q in qualities)
            or sorted(qualities) != sorted(CARAVAN_QUALITIES)):
        raise ValueError("caravan_quality_order 须包含传奇、史诗、精英、优良、普通各一次")
    data["caravan_quality_order"] = tuple(qualities)
    escorts = data.setdefault("caravan_min_escorts", MIN_ESCORTS.copy())
    if isinstance(escorts,dict) and set(escorts) == {"传奇","史诗","精良","普通"}:
        escorts["精英"] = escorts.pop("精良")
        escorts["优良"] = MIN_ESCORTS["优良"]
    if (not isinstance(escorts, dict) or escorts.keys() != MIN_ESCORTS.keys()
            or any(type(escorts[k]) is not int or not minimum <= escorts[k] <= 5
                   for k, minimum in MIN_ESCORTS.items())):
        raise ValueError("caravan_min_escorts 传奇、史诗须5人，精英、优良至少4人，普通至少3人，上限5人")
    data.setdefault("arena_use_all_free", True)
    data.setdefault("daily_gather_keep_level", True)
    data.setdefault("beacon_contest_claim_today", False)
    data.setdefault("gather_queue_precheck", False)
    data.setdefault("gather_defer_full", True)
    data.setdefault("gather_continue_after_pending", True)
    data.setdefault("gather_repeat_incomplete", True)
    data.setdefault("daily_follow_tasks", True)
    data.setdefault("skip_completed_recruit", True)
    data.setdefault("daily_research", True)
    data.setdefault("report_food_wood_retry_on_miss", True)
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
        ("build_progress_limit", 1, 50),
        ("research_speed_reserve_minutes", MIN_RESEARCH_MINUTES, 99_999_999),
        ("equipment_furnace_level", 15, 99),
        ("forge_stone_reserve", 0, 99_999_999),
        ("campaign_deficit_limit", 0, MAX_POWER_DEFICIT),
        ("campaign_result_seconds", 90, 180),
        ("report_hours", 1, 24),
        ("poll_interval_seconds", 300, 300),
        ("rally_recheck_hours", 8, 8),
        ("handoff_queue_reads", 4, 12),
        ("dongzhuo_queue_retries", 0, 6),
        ("home_recheck_seconds", 30, 3600),
        ("march_loot_wait_seconds", 3, 30),
        ("alliance_cart_scroll_limit", 1, 10),
        ("alliance_gift_limit", 0, 1),
        ("reward_recheck_seconds", 30, 3600),
        ("caravan_min_level_lead", 1, MAX_CARAVAN_LEVEL_LEAD),
        ("beacon_max_assists", 0, 60),
        ("beacon_stamina_items", 0, 3),
        ("alliance_donation_limit", 0, 20),
        ("alliance_tech_pages", 1, 15),
        ("training_speed_reserve_minutes", 500, 99_999_999),
        ("training_exit_steps", 1, 6),
        ("report_scan_limit", 8, 24),
        ("recovery_blank_attempts", 1, 2),
        ("training_portrait_gap", 0, 4),
        ("gather_limit", 0, 3),
        ("arena_min_lead", MIN_ARENA_LEAD, 99_999_999),
        ("arena_retry_min_lead", 300_000, 99_999_999),
        ("arena_exit_retries", 0, 1),
        ("arena_free_refresh_limit", 0, 5),
        ("menghuo_bandit_limit", 0, 3),
        ("bandit_shortage_probe_ms", 300, 1500),
        ("bandit_drag_probes", 1, 9),
    ):
        if type(data[key]) is not int or not lower <= data[key] <= upper:
            raise ValueError(f"{key} 须为 {lower} 到 {upper} 的整数")
    for key in ("bandit_keep_formation","bandit_power_without_odds","alliance_top_chest","resident_work",
                "repeat_task_plan","remember_buildings","bandit_wait_all","allow_equipment_enhance","allow_equipment_forge","dismiss_promotions","startup_prompts",
                "return_from_mall","build_refill","build_detail_speed","train_troops","train_idle_camps","training_refill","training_blank_recovery","home_gift","home_help","healing_help_shortcut","bandit_reinforce","poll_claim_welcome",
                "report_alliance_map_entry","report_retry_missed_donation","home_panel_return","march_gift","mail_claim","nobility_claim","free_healing","resource_healing","retry_free_healing_next_poll","scene_free","dongzhuo","menghuo","menghuo_poll","campaign_chapter_rewards","hero_level_first","hero_auto_scan","hero_exchange_default","guided_star_exchange","guide_target_assist","report_campaign_chest",
                "campaign_next_chapter","campaign_start_unrated","campaign_retry_after_growth","bandit_confirm_progress","arena_use_all_free",
                "alliance_cart_board","treasure_dispatch","treasure_prefer_list","treasure_auto_recommend","treasure_help",
                "claim_before_tab_switch","beacon_quick_actions","beacon_contest_claim_today","beacon_continue_missions","beacon_queue_precheck","gather_queue_precheck","gather_defer_full","gather_continue_after_pending","gather_repeat_incomplete","daily_follow_tasks","skip_completed_recruit","daily_research","treasure_recheck_help"):
        if type(data[key]) is not bool:
            raise ValueError(f"{key} 须为 true 或 false")
    if type(data["report_food_wood_retry_on_miss"]) is not bool:
        raise ValueError("report_food_wood_retry_on_miss 须为 true 或 false")
    if type(data["daily_gather_keep_level"]) is not bool:
        raise ValueError("daily_gather_keep_level 须为 true 或 false")
    if data["gather_order"] not in ("relative_gap", "screen"):
        raise ValueError("gather_order 须为 relative_gap 或 screen")
    objectives = data["main_objectives"]
    if (not isinstance(objectives, list)
            or any(item not in ("讨伐", "武将", "建筑", "演武场", "武器", "采集", "科研", "招募", "同盟捐助", "升星", "训练", "居民事件") for item in objectives)
            or len(set(objectives)) != len(objectives)):
        raise ValueError("main_objectives 须为不重复的数组，可选讨伐、武将、建筑、演武场、武器、采集、科研、招募、同盟捐助、升星、训练、居民事件")
    data["main_objectives"] = tuple(objectives)
    return Gameplay(**data)


def save_research_order(path, original, order):
    import tempfile
    import re
    source = original.decode("utf-8-sig")
    encoded = json.dumps(order, ensure_ascii=False)
    text, count = re.subn(r'"research_order"\s*:\s*\[[^\]]*\]', '"research_order": ' + encoded, source)
    if not count:
        text = source.replace("{", '{\n  "research_order": ' + encoded + ",", 1)
    _parse(json.loads(text, object_pairs_hook=_unique))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        pending = Path(temp.name)
    try:
        pending.write_bytes(text.encode("utf-8"))
        if path.read_bytes() != original:
            raise RuntimeError("玩法规则已变化，请重新打开研究顺序")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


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


def main():
    try:
        print(load_rules().summary())
    except RuntimeError as error:
        raise SystemExit(str(error))


if __name__ == "__main__":
    main()
