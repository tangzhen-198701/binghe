"""Exercise the JSON consumed by real decisions, without connecting to a game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from daily import run
from daily_policy import can_fight
from engine import Rules
from gameplay import RULES_PATH, current_rules, load_rules, rule_session
from main_task import allowed
from quest import parse_quest


class GameplayTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(RULES_PATH.read_text(encoding="utf-8-sig"))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "gameplay.json"
        self.enterContext(patch("gameplay.RULES_PATH", self.path))

    def write(self, **changes):
        self.path.write_text(json.dumps(self.data | changes), encoding="utf-8-sig")
        return load_rules()

    def test_invalid_file_never_starts_daily_navigation(self):
        for text in (None, "", "[]", '{"version":1, "version":1}', '{"version":1}'):
            with self.subTest(text=text):
                if text is not None:
                    self.path.write_text(text, encoding="utf8")
                with self.assertRaisesRegex(RuntimeError, "gameplay.json"):
                    run(None, False)

    def test_config_rejects_unrecognized_or_unsafe_values(self):
        for change in [
            dict(version=3), dict(stamina_reserve=True), dict(stamina_reserve=-1),
            dict(beacon_quick_actions=1), dict(beacon_quick_actions="false"),
            dict(beacon_max_assists=61), dict(beacon_max_assists=-1),
            dict(report_hours=0), dict(report_hours=25), dict(report_hours=True), dict(report_hours=1.5),
            dict(ingot_reserve=4999), dict(build_speed_reserve_minutes=499),
            dict(research_speed_reserve_minutes=499), dict(research_speed_reserve_minutes=True),
            dict(research_speed_reserve_minutes=500.5),
            dict(campaign_deficit_limit=200001), dict(arena_deficit_limit=200001),
            dict(caravan_min_lead=199999), dict(caravan_min_lead=True),
            dict(caravan_min_lead=200000.0), dict(caravan_min_lead=100000000),
            dict(build_speed_reserve_minutes=2.5), dict(main_objectives=["建筑","建筑"]),
            dict(forge_stone_reserve=99), dict(forge_stone_reserve=True),
            dict(allow_equipment_forge=1), dict(allow_equipment_forge="true"),
            dict(dismiss_promotions=1), dict(dismiss_promotions="false"),
            dict(return_from_mall=1), dict(return_from_mall="true"),
            dict(main_objectives=["充值"]), dict(allow_purchase=True), dict(gather_order=""),
            dict(gather_limit=4), dict(arena_min_lead=199999), dict(bandit_wait_all=1),
            dict(arena_min_lead=True), dict(arena_min_lead=200000.0), dict(arena_min_lead=100000000),
            dict(arena_free_refresh_limit=6), dict(bandit_above_offset=-1),
            dict(bandit_above_offset=2), dict(bandit_above_offset=True),
            dict(bandit_above_offset=1.0),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, next(iter(change))):
                self.write(**change)

    def test_beacon_quick_actions_default_and_opt_out(self):
        self.assertTrue(self.data.pop("beacon_quick_actions"))
        self.assertTrue(self.write().beacon_quick_actions)
        self.assertFalse(self.write(beacon_quick_actions=False).beacon_quick_actions)

    def test_research_reserve_independent_of_building_and_opt_in_for_old_profiles(self):
        self.data.pop("research_speed_reserve_minutes")
        rule = self.write(main_objectives=["建筑"],build_speed_reserve_minutes=900)
        self.assertNotIn("科研",rule.main_objectives)
        self.assertEqual(rule.research_speed_reserve_minutes,500)
        self.assertEqual(self.write(main_objectives=["科研"],research_speed_reserve_minutes=650)
                         .research_speed_reserve_minutes,650)

    def test_task_order_is_a_permutation_and_legacy_profiles_get_all_five(self):
        order = self.data.pop("task_order")
        self.assertEqual(self.write().task_order,tuple(order))
        self.assertEqual(self.write(task_order=order[::-1]).task_order,tuple(order[::-1]))
        for invalid in (None, [], order[1:], order + [order[0]], ["未知"] + order[1:], [1]):
            with self.assertRaisesRegex(RuntimeError,"task_order"):
                self.write(task_order=invalid)

    def test_repeat_task_plan_defaults_and_strict_boolean(self):
        self.assertIs(self.data.pop("repeat_task_plan"), True)
        self.assertIs(self.write().repeat_task_plan, True)
        self.assertIn("按所选顺序循环", self.write(repeat_task_plan=True).summary())
        self.assertIn("只执行一轮", self.write(repeat_task_plan=False).summary())
        for invalid in (0, 1, "true", None):
            with self.assertRaisesRegex(RuntimeError, "repeat_task_plan"):
                self.write(repeat_task_plan=invalid)

    def test_handoff_queue_read_limit_defaults_and_bounds(self):
        self.assertEqual(self.data.pop("handoff_queue_reads"), 6)
        self.assertEqual(self.write().handoff_queue_reads, 6)
        for count in (4, 12):
            self.assertEqual(self.write(handoff_queue_reads=count).handoff_queue_reads, count)
        for count in (3, 13, True, 6.0, "6", None):
            with self.assertRaisesRegex(RuntimeError, "handoff_queue_reads"):
                self.write(handoff_queue_reads=count)

    def test_treasure_legacy_profiles_keep_claim_only(self):
        for key in ("treasure_dispatch","treasure_help"):
            self.assertIs(getattr(self.write(),key),True)
            self.data.pop(key)
            self.assertIs(getattr(self.write(),key),False)
            for invalid in (0,1,"true",None):
                with self.assertRaisesRegex(RuntimeError,key):
                    self.write(**{key:invalid})

    def test_treasure_prefer_list_is_a_boolean_and_does_not_enable_dispatch(self):
        self.assertIs(self.data.pop("treasure_prefer_list"), True)
        self.data.pop("treasure_dispatch")
        self.assertIs(self.write().treasure_prefer_list, True)
        self.assertIs(self.write().treasure_dispatch, False)
        self.assertIs(self.write(treasure_prefer_list=False).treasure_prefer_list, False)
        for value in (1, None, "true"):
            with self.assertRaisesRegex(RuntimeError, "treasure_prefer_list"):
                self.write(treasure_prefer_list=value)

    def test_treasure_auto_recommend_still_requires_dispatch(self):
        self.assertTrue(self.data.pop("treasure_auto_recommend"))
        self.data.pop("treasure_dispatch")
        self.assertTrue(self.write().treasure_auto_recommend)
        self.assertFalse(self.write(treasure_auto_recommend=True).treasure_dispatch)
        self.assertFalse(self.write(treasure_auto_recommend=False).treasure_auto_recommend)
        for value in (1, None, "true"):
            with self.assertRaisesRegex(RuntimeError, "treasure_auto_recommend"):
                self.write(treasure_auto_recommend=value)

    def test_home_shortcuts_are_independent_opt_outs(self):
        for key in ("home_help", "home_gift"):
            self.data.pop(key)
            self.assertIs(getattr(self.write(),key),True)
            self.assertIs(getattr(self.write(**{key:False}),key),False)
            for invalid in (0,1,"true",None):
                with self.assertRaisesRegex(RuntimeError,key):
                    self.write(**{key:invalid})

    def test_home_recheck_interval_is_bounded_and_compatible(self):
        self.assertEqual(self.data.pop("home_recheck_seconds"), 180)
        self.assertEqual(self.write().home_recheck_seconds, 180)
        for seconds in (30, 3600):
            rules = self.write(home_recheck_seconds=seconds, home_gift=False)
            self.assertEqual(rules.home_recheck_seconds, seconds)
            self.assertIn(f"每 {seconds} 秒", rules.summary())
        for invalid in (29, 3601, True, 180.0, "180", None):
            with self.subTest(value=invalid), self.assertRaisesRegex(RuntimeError, "home_recheck_seconds"):
                self.write(home_recheck_seconds=invalid)
        disabled = self.write(home_help=False, home_gift=False)
        self.assertIn("主页优先操作 · 关闭", disabled.summary())
        self.assertNotIn("每 180 秒", disabled.summary())

    def test_training_and_backpack_refill_require_boolean_rules(self):
        for key in ("train_troops", "training_refill"):
            self.assertIs(self.data.pop(key), True)
            self.assertIs(getattr(self.write(), key), False)
            for value in (0, "true", None):
                with self.assertRaisesRegex(RuntimeError, key):
                    self.write(**{key: value})

    def test_refill_defaults_on_but_respects_explicit_booleans_only(self):
        self.data.pop("build_refill")
        rules = self.write()
        self.assertTrue(rules.for_task({}).build_refill)
        self.assertFalse(rules.for_task({"build_refill": False}).build_refill)
        self.assertFalse(self.write(build_refill=False).build_refill)
        for invalid in (0, 1, "false", None):
            with self.assertRaisesRegex(RuntimeError, "build_refill"):
                self.write(build_refill=invalid)
            with self.assertRaises(ValueError):
                rules.for_task({"build_refill": invalid})

    def test_claim_before_tab_switch_defaults_on_for_existing_rules(self):
        self.assertIs(self.data.pop("claim_before_tab_switch"),True)
        self.assertIs(self.write().claim_before_tab_switch,True)
        self.assertIs(self.write(claim_before_tab_switch=False).claim_before_tab_switch,False)
        for value in (0,1,"false",None):
            with self.assertRaisesRegex(RuntimeError,"claim_before_tab_switch"):
                self.write(claim_before_tab_switch=value)

    def test_report_hours_default_and_range(self):
        self.data.pop("caravan_min_lead")
        self.assertEqual(self.write().caravan_min_lead, 200000)
        self.assertIn("超过 300000", self.write(caravan_min_lead=300000).summary())
        self.data.pop("dismiss_promotions")
        self.assertTrue(self.write().dismiss_promotions)
        self.assertFalse(self.write(dismiss_promotions=False).dismiss_promotions)
        self.data.pop("report_hours")
        self.assertEqual(self.write().report_hours, 24)
        for hours in (1, 24):
            self.assertEqual(self.write(report_hours=hours).report_hours, hours)

    def test_mall_return_is_independent_of_offer_dismissal(self):
        self.data.pop("return_from_mall")
        self.assertTrue(self.write(dismiss_promotions=False).return_from_mall)
        self.assertFalse(self.write(return_from_mall=False).return_from_mall)

    def test_arena_retry_lead_is_bounded_and_compatible(self):
        self.data.pop("arena_retry_min_lead")
        self.assertEqual(self.write().arena_retry_min_lead, 300000)
        self.assertEqual(self.write(arena_retry_min_lead=350000).arena_retry_min_lead, 350000)
        for invalid in (299999, True, 300000.0, 100000000):
            with self.assertRaisesRegex(RuntimeError, "arena_retry_min_lead"):
                self.write(arena_retry_min_lead=invalid)

    def test_arena_result_exit_retry_is_bounded_and_compatible(self):
        self.data.pop("arena_exit_retries")
        self.assertEqual(self.write().arena_exit_retries, 1)
        self.assertEqual(self.write(arena_exit_retries=0).arena_exit_retries, 0)
        for invalid in (-1, 2, True, 1.0):
            with self.assertRaisesRegex(RuntimeError, "arena_exit_retries"):
                self.write(arena_exit_retries=invalid)

    def test_waiting_reward_interval(self):
        self.data.pop("reward_recheck_seconds")
        self.assertEqual(self.write().reward_recheck_seconds, 300)
        for seconds in (30, 3600):
            self.assertEqual(self.write(reward_recheck_seconds=seconds).reward_recheck_seconds, seconds)
        for invalid in (29,3601,True,30.0):
            with self.assertRaisesRegex(RuntimeError, "reward_recheck_seconds"):
                self.write(reward_recheck_seconds=invalid)

    def test_legacy_objectives_keep_their_scope(self):
        self.data.pop("forge_stone_reserve")
        self.data.pop("allow_equipment_forge")
        policy = self.write(main_objectives=["武将", "建筑"])
        self.assertEqual(policy.forge_stone_reserve, 100)
        self.assertTrue(policy.allow_equipment_forge)
        self.assertIn("跳过装备锻造", self.write(allow_equipment_forge=False).summary())
        self.assertEqual(policy.main_objectives, ("武将", "建筑"))
        self.assertEqual(self.write(main_objectives=["演武场", "武器"]).main_objectives, ("演武场", "武器"))

    def test_legacy_settings_keep_the_old_lead_and_new_minimum_budgets(self):
        previous = self.data.copy()
        previous.pop("ingot_reserve")
        previous.update(version=1, arena_min_lead=250000, build_speed_reserve_minutes=200)
        original = json.dumps(previous)
        self.path.write_text(original, encoding="utf8")
        policy = load_rules()
        self.assertEqual(self.path.read_text(encoding="utf8"), original)
        self.assertEqual(policy.build_speed_reserve_minutes, 500)
        self.assertEqual(policy.ingot_reserve, 5000)
        with rule_session(policy):
            self.assertTrue(can_fight(500000, 250000))
            self.assertFalse(can_fight(500000, 250001))

    def test_ingot_floor_applies_after_deduction_and_requires_exact_inputs(self):
        rules = self.write()
        self.assertTrue(rules.can_spend_ingots(5005, 5))
        self.assertFalse(rules.can_spend_ingots(5004, 5))
        self.assertFalse(rules.can_spend_ingots(5000, 1))
        for invalid in (None, "5", 5.0, True, -1, 0):
            self.assertFalse(rules.can_spend_ingots(99999, invalid))
            self.assertFalse(rules.can_spend_ingots(invalid, 1))
        self.assertFalse(self.write(ingot_reserve=6000).can_spend_ingots(6000, 1))

    def test_zero_stamina_floor_keeps_personal_start_condition(self):
        self.write(stamina_reserve=0)
        task = dict(name="流寇", enabled=True, raid3=True, limit=3, keep=0, start=80)
        rules = Rules(":memory:")
        self.addCleanup(rules.db.close)
        self.assertEqual(rules.reason(task, 10, 10), "未达到开始体力")
        self.assertFalse(rules.reason(task, 80, 10))
        self.assertFalse(rules.reason(task, 10, 10))
        self.assertTrue(rules.reason(task, 9, 10))

    def test_stamina_and_speed_use_stricter_limits_and_refresh_between_runs(self):
        task = dict(name="流寇", enabled=True, raid3=True, limit=3, keep=60, speed_reserve=900)
        with rule_session(self.write(stamina_reserve=80, build_speed_reserve_minutes=500)):
            self.write(stamina_reserve=50, build_speed_reserve_minutes=1200)
            first = Rules(":memory:")
            self.addCleanup(first.db.close)
            self.assertTrue(first.reason(task,89,10))
            self.assertFalse(first.reason(task,90,10))
            self.assertEqual(current_rules().for_task(task).build_speed_reserve_minutes,900)
        second = Rules(":memory:")
        self.addCleanup(second.db.close)
        self.assertTrue(second.reason(task,69,10))
        self.assertFalse(second.reason(task,70,10))
        self.assertEqual(current_rules().for_task(task).build_speed_reserve_minutes,1200)

    def test_bandit_qualifier_and_progress_identity(self):
        exact = parse_quest("击败3次8级的流寇1/3")
        inclusive = parse_quest("击败8级及以上流寇3次(1/3)")
        above = parse_quest("击败3次8级以上的流寇1/3")
        self.assertIsNotNone(inclusive)
        policy = self.write()
        for quest in (above, inclusive, exact):
            self.assertEqual(quest.search_target(policy), 8)
        self.assertNotEqual(inclusive.key, exact.key)
        self.assertIsNone(parse_quest("击败8级及以上流寇3次(1/5)"))
        self.assertIsNone(parse_quest("烽火台击败3次8级的流寇1/3"))

    def test_legacy_offset_does_not_raise_the_search_level(self):
        quest = parse_quest("击败5次20级以上的流寇1/5")
        current = self.write()
        for offset in (0, 1):
            with self.subTest(offset=offset):
                legacy = self.write(bandit_above_offset=offset)
                self.assertEqual(legacy, current)
                self.assertEqual(quest.search_target(legacy), 20)

    def test_separate_combat_thresholds(self):
        with rule_session(self.write(arena_min_lead=300000, campaign_deficit_limit=80000)):
            self.assertFalse(can_fight(500000,200001))
            self.assertTrue(can_fight(500000,200000))
            self.assertTrue(allowed(200001,280000))
            self.assertFalse(allowed(200000,280000))

    def test_previous_v2_arena_settings_preserve_only_stricter_limits(self):
        with self.assertRaisesRegex(RuntimeError, "重复"):
            self.write(arena_deficit_limit=200000)
        self.data.pop("arena_min_lead")
        for old, lead in [(200000,200000), (0,200000), (-299999,300000)]:
            policy = self.write(arena_deficit_limit=old)
            self.assertEqual(policy.arena_min_lead, lead)
            self.assertIn(f"至少领先 {lead}", policy.summary())
        for invalid in (False, 200001, -99999999):
            with self.assertRaisesRegex(RuntimeError, "arena_deficit_limit"):
                self.write(arena_deficit_limit=invalid)

    def test_gather_respects_selection_gap_order_dispatch_budget_and_preview(self):
        # Only the desktop package depends on the browser worker.
        self.enterContext(patch("web_ready.wait_ready"))
        daily = Mock(stop=None)
        daily.home.return_value = True
        daily.scan.return_value = {"每日任务": (330,False)}
        daily.daily_rows.return_value = ["采集100单位的食物70/100","采集50单位的煤1/50",
                                         "采集50单位的煤1/50","采集100单位的木材0/100"]
        daily.count.return_value = 0
        for order, limit, preview, expected in [
            ("screen", 1, False, ["农舍"]), ("relative_gap", 1, False, ["煤矿"]),
            ("relative_gap", 3, False, ["煤矿","农舍"]), ("screen", 3, True, []),
            ("relative_gap", 0, False, []),
        ]:
            with self.subTest(order=order, limit=limit, preview=preview):
                daily.gather.reset_mock()
                with rule_session(self.write(gather_limit=limit, gather_order=order)):
                    run(daily, preview, ["煤矿","农舍"])
                self.assertEqual([c.args[0] for c in daily.gather.call_args_list], expected)

    def test_gather_rescans_after_wait_and_skips_the_now_completed_target(self):
        self.write(gather_limit=1)
        self.enterContext(patch("web_ready.wait_ready"))
        daily = Mock(stop=None)
        daily.home.return_value = True
        daily.scan.return_value = {"每日任务": (330,False)}
        daily.daily_rows.side_effect = [["采集100单位的食物0/100","采集50单位的煤1/50"],
                                        ["采集100单位的食物100/100","采集50单位的煤1/50"]]
        daily.count.return_value = 0
        daily.gather.side_effect = [False,True]
        run(daily, False, ["农舍","煤矿"])
        self.assertEqual(daily.scan.call_count, 2)
        self.assertEqual([c.args[0] for c in daily.gather.call_args_list], ["农舍","煤矿"])
