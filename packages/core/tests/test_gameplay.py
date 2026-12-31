"""Exercise the JSON consumed by real decisions, without connecting to a game."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from game_packs.sgbh.tasks.daily.daily import run
from game_packs.sgbh.policies.daily_policy import can_fight
from game_packs.sgbh.execution.engine import Rules
from game_packs.sgbh.policies.gameplay import RULES_PATH, current_rules, load_rules, rule_session
from game_packs.sgbh.tasks.report.main_task import allowed
from game_packs.sgbh.tasks.report.quest import parse_quest


class GameplayTests(unittest.TestCase):
    def test_poll_finish_order_requires_healing_last_even_for_old_configs(self):
        order = ["信函领取", "讨伐宝箱奖励领取", "居民工作分配", "治疗伤兵"]
        self.assertEqual(self.data.pop("poll_finish_order"), order)
        self.assertEqual(self.write().poll_finish_order, tuple(order))
        legacy = [order[1], order[0], order[-1]]
        self.assertEqual(self.write(poll_finish_order=legacy).poll_finish_order, (order[1],order[0],*order[2:]))
        for bad in (None, [], order[:-1], order[::-1], [order[0], order[0], order[2]], [*order, order[2]],
                    [order[2], order[0], order[1], order[3]]):
            with self.assertRaisesRegex(RuntimeError, "poll_finish_order"):
                self.write(poll_finish_order=bad)

    def test_poll_task_intervals(self):
        self.assertEqual(self.data.pop("poll_task_intervals"), {"resident_work":3600, "healing":3600})
        self.assertEqual(dict(self.write().poll_task_intervals), {"居民工作分配":3600, "治疗伤兵":3600})
        self.assertEqual(dict(self.write(poll_task_intervals={"healing":300}).poll_task_intervals),
                         {"居民工作分配":3600, "治疗伤兵":300})
        for bad in (None, [], {"typo":3600}, {"healing":True}, {"healing":299},
                    {"resident_work":86401}, {"resident_work":"3600"}):
            with self.assertRaisesRegex(RuntimeError,"poll_task_intervals"):
                self.write(poll_task_intervals=bad)

    def test_scene_free_switch(self):
        self.assertTrue(self.data.pop("scene_free"))
        self.assertTrue(self.write().scene_free)
        self.assertFalse(self.write(scene_free=False).scene_free)
        for invalid in (1, "true", None):
            with self.assertRaisesRegex(RuntimeError, "scene_free"):
                self.write(scene_free=invalid)

    def test_startup_prompts(self):
        self.assertTrue(self.data.pop("startup_prompts"))
        self.assertTrue(self.write().startup_prompts)
        self.assertFalse(self.write(startup_prompts=False).startup_prompts)
        for bad in (0, "true", None):
            with self.assertRaisesRegex(RuntimeError, "startup_prompts"):
                self.write(startup_prompts=bad)

    def test_resource_healing_switch(self):
        self.assertTrue(self.data.pop("resource_healing"))
        self.assertTrue(self.write().resource_healing)
        self.assertFalse(self.write(resource_healing=False).resource_healing)
        with self.assertRaisesRegex(RuntimeError, "resource_healing"):
            self.write(resource_healing=1)

    def test_free_healing_switch(self):
        self.assertTrue(self.data.pop("retry_free_healing_next_poll"))
        self.assertTrue(self.write().retry_free_healing_next_poll)
        self.assertFalse(self.write(retry_free_healing_next_poll=False).retry_free_healing_next_poll)
        with self.assertRaisesRegex(RuntimeError,"retry_free_healing_next_poll"):
            self.write(retry_free_healing_next_poll=1)
        self.assertTrue(self.data.pop("free_healing"))
        self.assertTrue(self.write().free_healing)
        self.assertFalse(self.write(free_healing=False).free_healing)
        for invalid in (1, "true", None):
            with self.assertRaisesRegex(RuntimeError, "free_healing"):
                self.write(free_healing=invalid)

    def test_contest_notice_requires_opt_in(self):
        self.assertTrue(self.data.pop("beacon_contest_claim_today"))
        self.assertFalse(self.write().beacon_contest_claim_today)
        with self.assertRaisesRegex(RuntimeError,"beacon_contest_claim_today"):
            self.write(beacon_contest_claim_today=1)

    def test_gift_quantity_is_zero_or_one_only(self):
        self.assertEqual(self.data.pop("alliance_gift_limit"),1)
        self.assertEqual(self.write().alliance_gift_limit,0)
        self.assertEqual(self.write(alliance_gift_limit=0).alliance_gift_limit,0)
        for value in (2, -1, True, "1"):
            with self.assertRaisesRegex(RuntimeError,"alliance_gift_limit"):
                self.write(alliance_gift_limit=value)

    def test_full_gather_deferral(self):
        self.assertTrue(self.data.pop("gather_defer_full"))
        self.assertTrue(self.write().gather_defer_full)
        self.assertFalse(self.write(gather_defer_full=False).gather_defer_full)
        for value in (1, "true", None):
            with self.assertRaisesRegex(RuntimeError,"gather_defer_full"):
                self.write(gather_defer_full=value)

    def test_ingot_spending_is_forbidden(self):
        self.assertIs(self.data.pop("allow_ingot_spending"),False)
        self.assertFalse(self.write().allow_ingot_spending)
        for value in (True,0,None,"false"):
            with self.assertRaisesRegex(RuntimeError,"allow_ingot_spending"):
                self.write(allow_ingot_spending=value)

    def test_report_scan_limit(self):
        self.assertEqual(self.data.pop("report_scan_limit"),16)
        self.assertEqual(self.write().report_scan_limit,16)
        for n in (8,24):
            self.assertEqual(self.write(report_scan_limit=n).report_scan_limit,n)
        for n in (7,25,True,"16"):
            with self.assertRaisesRegex(RuntimeError,"report_scan_limit"):
                self.write(report_scan_limit=n)

    def test_recovery_blank_attempts_default_and_validation(self):
        self.assertEqual(self.data.pop("recovery_blank_attempts"),2)
        self.assertEqual(self.write().recovery_blank_attempts,2)
        self.assertEqual(self.write(recovery_blank_attempts=1).recovery_blank_attempts,1)
        for value in (0,3,True,None):
            with self.assertRaisesRegex(RuntimeError,"recovery_blank_attempts"):
                self.write(recovery_blank_attempts=value)

    def test_gather_continues_after_pending_only_with_rule_enabled(self):
        self.assertIs(self.data.pop("gather_continue_after_pending"),True)
        self.assertTrue(self.write().gather_continue_after_pending)
        self.assertFalse(self.write(gather_continue_after_pending=False).gather_continue_after_pending)
        for value in (0,1,"true",None):
            with self.assertRaisesRegex(RuntimeError,"gather_continue_after_pending"):
                self.write(gather_continue_after_pending=value)

    def test_mail_claim_switch(self):
        self.assertIs(self.data.pop("mail_claim"), True)
        self.assertIs(self.write().mail_claim, True)
        self.assertIs(self.write(mail_claim=False).mail_claim, False)
        for invalid in (1, None, "true"):
            with self.assertRaisesRegex(RuntimeError, "mail_claim"):
                self.write(mail_claim=invalid)

    def test_first_hero_switch(self):
        self.assertTrue(self.data.pop("hero_level_first"))
        self.assertTrue(self.write().hero_level_first)
        self.assertFalse(self.write(hero_level_first=False).hero_level_first)
        with self.assertRaisesRegex(RuntimeError,"hero_level_first"):
            self.write(hero_level_first=1)

    def test_build_detail_speed_switch(self):
        self.assertIs(self.data.pop("build_detail_speed"), True)
        self.assertIs(self.write().build_detail_speed, True)
        self.assertIs(self.write(build_detail_speed=False).build_detail_speed, False)
        for invalid in (1,0,None,"true"):
            with self.assertRaisesRegex(RuntimeError,"build_detail_speed"):
                self.write(build_detail_speed=invalid)

    def test_progress_limit(self):
        self.assertEqual(self.data.pop("build_progress_limit"),20)
        self.assertEqual(self.write().build_progress_limit,20)
        for n in (1,50):
            self.assertEqual(self.write(build_progress_limit=n).build_progress_limit,n)
        for n in (0,51,True,2.5,None):
            with self.assertRaisesRegex(RuntimeError,"build_progress_limit"):
                self.write(build_progress_limit=n)

    def setUp(self):
        self.data = json.loads(RULES_PATH.read_text(encoding="utf-8-sig"))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "gameplay.json"
        self.enterContext(patch("game_packs.sgbh.policies.gameplay.RULES_PATH", self.path))

    def write(self, **changes):
        self.path.write_text(json.dumps(self.data | changes), encoding="utf-8-sig")
        return load_rules()

    def test_bandit_drag_probes(self):
        for key in ("bandit_keep_formation", "bandit_power_without_odds"):
            self.assertTrue(self.data.pop(key))
            self.assertTrue(getattr(self.write(), key))
            self.assertFalse(getattr(self.write(**{key:False}), key))
            for value in ("false", 1, None):
                with self.assertRaisesRegex(RuntimeError, key):
                    self.write(**{key:value})
            self.data.pop(key,None)
        self.assertTrue(self.data.pop("bandit_reinforce"))
        self.assertTrue(self.write().bandit_reinforce)
        self.assertFalse(self.write(bandit_reinforce=False).bandit_reinforce)
        for value in ("true",1,None):
            with self.assertRaisesRegex(RuntimeError,"bandit_reinforce"):
                self.write(bandit_reinforce=value)
        self.assertEqual(self.data.pop("bandit_drag_probes"),3)
        self.assertEqual(self.write().bandit_drag_probes,3)
        for n in (1,9):
            self.assertEqual(self.write(bandit_drag_probes=n).bandit_drag_probes,n)
        for n in (0,10,True,1.1,None):
            with self.assertRaisesRegex(RuntimeError,"bandit_drag_probes"):
                self.write(bandit_drag_probes=n)

    def test_bandit_early_shortage_probe(self):
        self.assertEqual(self.data.pop("bandit_shortage_probe_ms"),800)
        self.assertEqual(self.write().bandit_shortage_probe_ms,800)
        for ms in (300,1500):
            self.assertEqual(self.write(bandit_shortage_probe_ms=ms).bandit_shortage_probe_ms,ms)
        for ms in (299,1501,True,None,"800"):
            with self.assertRaisesRegex(RuntimeError, "bandit_shortage_probe_ms"):
                self.write(bandit_shortage_probe_ms=ms)

    def test_recruit_completion_scope_and_switch(self):
        from game_packs.sgbh.tasks.daily.daily import Daily
        from datetime import date, timedelta
        d = Daily.__new__(Daily)
        d.browser = Mock(recruit_complete_day=date.today())
        with rule_session(self.write(skip_completed_recruit=False)):
            self.assertFalse(d.recruit_complete())
        self.data.pop("skip_completed_recruit",None)
        with rule_session(self.write()):
            self.assertTrue(d.recruit_complete())
            d.browser.recruit_complete_day -= timedelta(days=1)
            self.assertFalse(d.recruit_complete())
            d.browser = object()
            self.assertFalse(d.recruit_complete())
        with self.assertRaisesRegex(RuntimeError,"skip_completed_recruit"):
            self.write(skip_completed_recruit=1)

    def test_menghuo_poll_limits(self):
        self.assertTrue(self.write().menghuo_poll)
        self.assertTrue(self.write(menghuo_poll=True).menghuo_poll)
        self.assertFalse(self.write(menghuo_poll=False).menghuo_poll)
        with self.assertRaisesRegex(RuntimeError,"menghuo_poll"):
            self.write(menghuo_poll="always")
        for n in (0,3):
            self.assertEqual(self.write(menghuo_bandit_limit=n).menghuo_bandit_limit,n)
        for n in (True,-1,4,"3"):
            with self.assertRaisesRegex(RuntimeError,"menghuo_bandit_limit"):
                self.write(menghuo_bandit_limit=n)
        with self.assertRaisesRegex(RuntimeError,"menghuo_poll"):
            self.write(menghuo_poll=1)

    def test_camp_refill_limit(self):
        self.data.pop("beacon_stamina_items")
        self.assertEqual(self.write().beacon_stamina_items, 3)
        self.assertIn("集结营寨", self.write().beacon_missions)
        self.assertEqual(self.write(beacon_stamina_items=0).beacon_stamina_items, 0)
        for bad in (-1, 4, True, "3"):
            with self.assertRaises(RuntimeError):
                self.write(beacon_stamina_items=bad)

    def test_poll_defaults_order_and_validation(self):
        from game_packs.sgbh.policies.gameplay import BUILDING_ORDER
        for k in ("poll_interval_seconds", "rally_recheck_hours", "building_order", "campaign_result_seconds"):
            self.data.pop(k)
        rules = self.write()
        self.assertEqual((rules.poll_interval_seconds, rules.rally_recheck_hours), (300, 8))
        self.assertEqual(rules.campaign_result_seconds, 120)
        self.assertEqual(self.write(campaign_result_seconds=90).campaign_result_seconds, 90)
        self.assertEqual(rules.building_order, BUILDING_ORDER)
        self.assertEqual(self.write(building_order=BUILDING_ORDER[::-1]).building_order, BUILDING_ORDER[::-1])
        for invalid in (dict(poll_interval_seconds=True), dict(rally_recheck_hours=0),
                        dict(campaign_result_seconds=89), dict(campaign_result_seconds=181),
                        dict(campaign_result_seconds=True), dict(building_order=["火炉"]*16), dict(building_order=None)):
            with self.assertRaises(RuntimeError):
                self.write(**invalid)

    def test_campaign_advance_and_unrated_options(self):
        for key, default in (("campaign_next_chapter", True), ("campaign_start_unrated", False),
                             ("campaign_retry_after_growth", True), ("bandit_confirm_progress", False), ("guide_target_assist", True)):
            self.assertIs(self.data.pop(key), default)
            self.assertIs(getattr(self.write(),key), default)
            self.assertTrue(getattr(self.write(**{key:True}),key))
            self.assertFalse(getattr(self.write(**{key:False}),key))
            for invalid in (0,1,None,"true"):
                with self.assertRaisesRegex(RuntimeError,key):
                    self.write(**{key:invalid})

    def test_campaign_chapter_rewards_default_and_override(self):
        self.assertIs(self.data.pop("campaign_chapter_rewards"), True)
        self.assertTrue(self.write().campaign_chapter_rewards)
        self.assertFalse(self.write(campaign_chapter_rewards=False).campaign_chapter_rewards)
        for invalid in (0, 1, "true", None):
            with self.assertRaisesRegex(RuntimeError, "campaign_chapter_rewards"):
                self.write(campaign_chapter_rewards=invalid)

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
            dict(alliance_donation_limit=-1), dict(alliance_donation_limit=21), dict(alliance_donation_limit=True),
            dict(menghuo=1), dict(menghuo='false'), dict(dongzhuo=1), dict(dongzhuo="false"),
            dict(beacon_quick_actions=1), dict(beacon_quick_actions="false"),
            dict(beacon_max_assists=61), dict(beacon_max_assists=-1),
            dict(report_hours=0), dict(report_hours=25), dict(report_hours=True), dict(report_hours=1.5),
            dict(ingot_reserve=4999), dict(build_speed_reserve_minutes=499),
            dict(training_speed_reserve_minutes=499), dict(training_speed_reserve_minutes=True),
            dict(research_speed_reserve_minutes=499), dict(research_speed_reserve_minutes=True),
            dict(research_speed_reserve_minutes=500.5),
            dict(campaign_deficit_limit=200001), dict(arena_deficit_limit=200001),
            dict(caravan_min_lead=199999), dict(caravan_min_lead=True),
            dict(caravan_min_lead=200000.0), dict(caravan_min_lead=100000000),
            dict(build_speed_reserve_minutes=2.5), dict(main_objectives=["建筑","建筑"]),
            dict(forge_stone_reserve=-1), dict(equipment_furnace_level=14), dict(forge_stone_reserve=True),
            dict(allow_equipment_enhance=1), dict(allow_equipment_forge=1), dict(allow_equipment_forge="true"),
            dict(dismiss_promotions=1), dict(dismiss_promotions="false"),
            dict(return_from_mall=1), dict(return_from_mall="true"),
            dict(main_objectives=["充值"]), dict(allow_purchase=True), dict(gather_order=""),
            dict(daily_follow_tasks=1), dict(daily_follow_tasks="false"), dict(gather_limit=4), dict(arena_min_lead=199999), dict(bandit_wait_all=1),
            dict(report_food_wood_retry_on_miss=1), dict(daily_gather_keep_level=1), dict(daily_gather_keep_level="false"),
            dict(arena_min_lead=True), dict(arena_min_lead=200000.0), dict(arena_min_lead=100000000),
            dict(arena_free_refresh_limit=6), dict(bandit_above_offset=-1),
            dict(bandit_above_offset=2), dict(bandit_above_offset=True),
            dict(bandit_above_offset=1.0),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(RuntimeError, next(iter(change))):
                self.write(**change)

    def test_beacon_queue_precheck_is_opt_in(self):
        self.assertFalse(self.data.pop("beacon_queue_precheck"))
        self.assertFalse(self.write().beacon_queue_precheck)
        self.assertTrue(self.write(beacon_queue_precheck=True).beacon_queue_precheck)
        for invalid in (1, "false", None):
            with self.assertRaisesRegex(RuntimeError, "beacon_queue_precheck"):
                self.write(beacon_queue_precheck=invalid)

    def test_beacon_quick_actions_default_and_opt_out(self):
        self.assertTrue(self.data.pop("beacon_quick_actions"))
        self.assertTrue(self.write().beacon_quick_actions)
        self.assertFalse(self.write(beacon_quick_actions=False).beacon_quick_actions)

    def test_follow_up_rules_are_boolean_and_compatible(self):
        for key in ("report_campaign_chest","beacon_continue_missions","treasure_recheck_help","report_alliance_map_entry","report_retry_missed_donation","daily_research"):
            self.assertTrue(self.data.pop(key))
            self.assertTrue(getattr(self.write(),key))
            self.assertFalse(getattr(self.write(**{key:False}),key))
            with self.assertRaisesRegex(RuntimeError,key):
                self.write(**{key:1})

    def test_guided_exchange_requires_explicit_boolean(self):
        self.assertTrue(self.data.pop("hero_exchange_default"))
        self.assertTrue(self.write().hero_exchange_default)
        with self.assertRaisesRegex(RuntimeError,"hero_exchange_default"):
            self.write(hero_exchange_default=1)
        self.data.pop("hero_exchange_default",None)
        self.assertTrue(self.data.pop("guided_star_exchange"))
        self.assertFalse(self.write().guided_star_exchange)
        with self.assertRaisesRegex(RuntimeError,"guided_star_exchange"):
            self.write(guided_star_exchange=1)

    def test_tech_pages(self):
        self.data.pop("alliance_tech_pages")
        self.assertEqual(self.write(alliance_donation_neighbors=False).alliance_tech_pages, 8)
        for n in (1, 15):
            self.assertEqual(self.write(alliance_tech_pages=n).alliance_tech_pages, n)
        for n in (True, 0, 16, "8"):
            with self.assertRaises(RuntimeError):
                self.write(alliance_tech_pages=n)

    def test_beacon_missions_config(self):
        missions = self.data.pop("beacon_missions")
        self.assertEqual(self.write().beacon_missions, tuple(missions))
        self.assertEqual(self.write(beacon_missions=[]).beacon_missions, ())
        for invalid in ("招抚流民", ["购买"], ["征伐流寇"] * 2, [True]):
            with self.assertRaisesRegex(RuntimeError, "beacon_missions"):
                self.write(beacon_missions=invalid)

    def test_escort_defaults_and_minimums(self):
        defaults = self.data.pop("caravan_min_escorts")
        self.assertEqual(self.write().caravan_min_escorts, defaults)
        for bad in (None, {}, defaults | {"精英":3}, defaults | {"优良":3}, defaults | {"普通":True},
                    defaults | {"传奇":4}, defaults | {"史诗":6}):
            with self.assertRaisesRegex(RuntimeError, "caravan_min_escorts"):
                self.write(caravan_min_escorts=bad)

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

    def test_loot_preferences(self):
        self.data.pop("caravan_loot_qualities")
        rules = self.write()
        self.assertEqual(rules.caravan_loot_qualities, ("传奇", "史诗"))
        self.assertEqual(rules.for_task({"caravan_loot_qualities": ["普通","传奇"]}).caravan_loot_qualities,
                         ("传奇","普通"))
        for bad in (None, [], ["传奇","传奇"], ["优良"], "普通", [True]):
            with self.assertRaises(RuntimeError):
                self.write(caravan_loot_qualities=bad)
            with self.assertRaises(ValueError):
                rules.for_task({"caravan_loot_qualities":bad})

    def test_my_caravan_order_is_a_permutation_and_defaults_for_old_profiles(self):
        order = self.data.pop("caravan_quality_order")
        self.assertEqual(order, ["传奇", "史诗", "精英", "优良", "普通"])
        old = self.write(caravan_quality_order=["传奇","史诗","精良","普通"],
                         caravan_min_escorts={"传奇":5,"史诗":5,"精良":5,"普通":3})
        self.assertEqual(old.caravan_quality_order,tuple(order))
        self.assertEqual((old.caravan_min_escorts["精英"],old.caravan_min_escorts["优良"]),(5,4))
        self.assertEqual(self.write().caravan_quality_order, tuple(order))
        self.assertIn("普通 → 优良 → 精英 → 史诗 → 传奇", self.write(caravan_quality_order=order[::-1]).summary())
        for invalid in (None, [], order[:-1], order[1:] + ["普通"], ["稀有"] + order[1:], [1]):
            with self.assertRaisesRegex(RuntimeError, "caravan_quality_order"):
                self.write(caravan_quality_order=invalid)

    def test_repeat_task_plan_defaults_and_strict_boolean(self):
        self.assertIs(self.data.pop("repeat_task_plan"), True)
        self.assertIs(self.write().repeat_task_plan, True)
        self.assertIn("按所选顺序循环", self.write(repeat_task_plan=True).summary())
        self.assertIn("只执行一轮", self.write(repeat_task_plan=False).summary())
        for invalid in (0, 1, "true", None):
            with self.assertRaisesRegex(RuntimeError, "repeat_task_plan"):
                self.write(repeat_task_plan=invalid)

    def test_dongzhuo_queue_retries(self):
        self.assertEqual(self.data.pop("dongzhuo_queue_retries"), 3)
        self.assertEqual(self.write().dongzhuo_queue_retries, 3)
        for count in (0, 6):
            self.assertEqual(self.write(dongzhuo_queue_retries=count).dongzhuo_queue_retries, count)
        for count in (-1, 7, True, "3"):
            with self.assertRaisesRegex(RuntimeError, "dongzhuo_queue_retries"):
                self.write(dongzhuo_queue_retries=count)

    def test_handoff_queue_read_limit_defaults_and_bounds(self):
        self.assertEqual(self.data.pop("handoff_queue_reads"), 6)
        self.assertEqual(self.write().handoff_queue_reads, 6)
        for count in (4, 12):
            self.assertEqual(self.write(handoff_queue_reads=count).handoff_queue_reads, count)
        for count in (3, 13, True, 6.0, "6", None):
            with self.assertRaisesRegex(RuntimeError, "handoff_queue_reads"):
                self.write(handoff_queue_reads=count)

    def test_treasure_legacy_profiles_keep_claim_only(self):
        for key in ("alliance_cart_board","treasure_dispatch","treasure_help"):
            self.assertIs(getattr(self.write(),key),True)
            self.data.pop(key)
            self.assertIs(getattr(self.write(),key),False)
            for invalid in (0,1,"true",None):
                with self.assertRaisesRegex(RuntimeError,key):
                    self.write(**{key:invalid})

    def test_alliance_cart_scroll_limits(self):
        key = "alliance_cart_scroll_limit"
        self.assertEqual(self.data.pop(key),5)
        self.assertEqual(self.write().alliance_cart_scroll_limit,5)
        for value in (1,10):
            self.assertEqual(self.write(**{key:value}).alliance_cart_scroll_limit,value)
        for value in (0,11,True,"5",None):
            with self.assertRaisesRegex(RuntimeError,key):
                self.write(**{key:value})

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
        for key in ("home_help", "healing_help_shortcut", "home_gift", "march_gift", "home_panel_return", "poll_claim_welcome", "alliance_top_chest"):
            self.data.pop(key)
            self.assertIs(getattr(self.write(),key),True)
            self.assertIs(getattr(self.write(**{key:False}),key),False)
            for invalid in (0,1,"true",None):
                with self.assertRaisesRegex(RuntimeError,key):
                    self.write(**{key:invalid})

    def test_march_loot_wait_is_bounded_and_compatible(self):
        self.data.pop("march_loot_wait_seconds")
        self.assertEqual(self.write().march_loot_wait_seconds, 8)
        for seconds in (3, 30):
            self.assertEqual(self.write(march_loot_wait_seconds=seconds).march_loot_wait_seconds, seconds)
        for invalid in (True, 2, 31, "8"):
            with self.assertRaisesRegex(RuntimeError, "march_loot_wait_seconds"):
                self.write(march_loot_wait_seconds=invalid)

    def test_home_recheck_interval_is_bounded_and_compatible(self):
        self.assertEqual(self.data.pop("home_recheck_seconds"), 300)
        self.assertEqual(self.write().home_recheck_seconds, 300)
        for seconds in (30, 3600):
            rules = self.write(home_recheck_seconds=seconds, home_gift=False)
            self.assertEqual(rules.home_recheck_seconds, seconds)
            self.assertIn(f"每 {seconds} 秒", rules.summary())
        for invalid in (29, 3601, True, 180.0, "180", None):
            with self.subTest(value=invalid), self.assertRaisesRegex(RuntimeError, "home_recheck_seconds"):
                self.write(home_recheck_seconds=invalid)
        disabled = self.write(home_help=False, home_gift=False, march_gift=False)
        self.assertIn("主页优先操作 · 关闭", disabled.summary())
        self.assertNotIn("每 180 秒", disabled.summary())

    def test_training_portrait_gap(self):
        self.assertEqual(self.data.pop("training_portrait_gap"), 4)
        self.assertEqual(self.write().training_portrait_gap, 4)
        for gap in (0,4):
            self.assertEqual(self.write(training_portrait_gap=gap).training_portrait_gap, gap)
        for gap in (-1,5,True,"4"):
            with self.assertRaisesRegex(RuntimeError,"training_portrait_gap"):
                self.write(training_portrait_gap=gap)

    def test_training_exit_steps(self):
        self.assertEqual(self.data.pop("training_exit_steps"), 4)
        self.assertEqual(self.write().training_exit_steps, 4)
        for steps in (1, 6):
            self.assertEqual(self.write(training_exit_steps=steps).training_exit_steps, steps)
        for steps in (0, 7, True, "4"):
            with self.assertRaises(RuntimeError):
                self.write(training_exit_steps=steps)

    def test_training_blank_recovery_default_and_validation(self):
        self.assertIs(self.data.pop("training_blank_recovery"),True)
        self.assertTrue(self.write().training_blank_recovery)
        self.assertFalse(self.write(training_blank_recovery=False).training_blank_recovery)
        for invalid in (0,"true",None):
            with self.assertRaisesRegex(RuntimeError,"training_blank_recovery"):
                self.write(training_blank_recovery=invalid)

    def test_training_and_backpack_refill_require_boolean_rules(self):
        for key in ("train_troops", "train_idle_camps", "training_refill"):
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

    def test_caravan_level_lead_defaults_and_range(self):
        self.assertEqual(self.data.pop("caravan_min_level_lead"), 5)
        self.assertEqual(self.write().caravan_min_level_lead, 5)
        for lead in (1, 3, 4, 5, 10, 490):
            self.assertEqual(self.write(caravan_min_level_lead=lead).caravan_min_level_lead, lead)
            self.assertEqual(self.write().for_task({"caravan_min_level_lead": lead}).caravan_min_level_lead, lead)
        for bad in (True, None, "5", 5.0, -1, 0, 491):
            with self.assertRaisesRegex(RuntimeError, "caravan_min_level_lead"):
                self.write(caravan_min_level_lead=bad)
            with self.assertRaisesRegex(ValueError, "商队"):
                self.write().for_task({"caravan_min_level_lead": bad})

    def test_old_caravan_rule_migrates_to_level_only(self):
        policy = self.write(caravan_min_lead=300000, caravan_min_level_lead=3)
        self.assertEqual(policy.caravan_min_level_lead, 5)
        self.assertFalse(hasattr(policy, "caravan_min_lead"))
        self.assertIn("前五名总等级至少领先 5 级才掠夺", policy.summary())
        self.assertEqual(self.write(caravan_min_lead=200000, caravan_min_level_lead=8).caravan_min_level_lead, 8)

    def test_report_hours_default_and_range(self):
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

    def test_daily_arena_uses_all_free_attempts_by_default(self):
        self.assertIs(self.data.pop("arena_use_all_free"), True)
        default = self.write()
        self.assertIs(default.arena_use_all_free, True)
        self.assertIn("每日演武场切磋至免费次数用完", default.summary())
        single = self.write(arena_use_all_free=False)
        self.assertIs(single.arena_use_all_free, False)
        self.assertIn("每日演武场每轮最多切磋一场", single.summary())
        for bad in (0, 1, "true", "false", None):
            with self.subTest(bad=bad), self.assertRaisesRegex(RuntimeError, "arena_use_all_free"):
                self.write(arena_use_all_free=bad)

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
        self.data.pop("allow_equipment_enhance")
        self.assertTrue(self.write().allow_equipment_enhance)
        self.assertIn("跳过装备强化", self.write(allow_equipment_enhance=False).summary())
        self.data.pop("allow_equipment_forge")
        policy = self.write(main_objectives=["武将", "建筑"])
        self.assertEqual(policy.forge_stone_reserve, 0)
        self.assertTrue(policy.allow_equipment_forge)
        self.assertIn("跳过装备锻造", self.write(allow_equipment_forge=False).summary())
        self.assertEqual(policy.main_objectives, ("武将", "建筑"))
        self.assertEqual(self.write(main_objectives=["演武场", "武器"]).main_objectives, ("演武场", "武器"))

    def test_legacy_settings_keep_the_old_lead_and_new_minimum_budgets(self):
        previous = self.data.copy()
        previous.pop("ingot_reserve")
        previous.pop("arena_use_all_free")
        previous.update(version=1, arena_min_lead=250000, build_speed_reserve_minutes=200)
        original = json.dumps(previous)
        self.path.write_text(original, encoding="utf8")
        policy = load_rules()
        self.assertEqual(self.path.read_text(encoding="utf8"), original)
        self.assertEqual(policy.build_speed_reserve_minutes, 500)
        self.assertEqual(policy.ingot_reserve, 5000)
        self.assertIs(policy.arena_use_all_free, True)
        with rule_session(policy):
            self.assertTrue(can_fight(500000, 250000))
            self.assertFalse(can_fight(500000, 250001))

    def test_ingot_floor_applies_after_deduction_and_requires_exact_inputs(self):
        rules = self.write()
        self.assertFalse(rules.can_spend_ingots(5005, 5))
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
            self.assertTrue(allowed(200000,280000))
            self.assertFalse(allowed(199999,280000))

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

    def test_gather_queue_precheck_defaults_off(self):
        self.assertIs(self.data.pop("gather_queue_precheck"),False)
        self.assertFalse(self.write().gather_queue_precheck)
        self.assertTrue(self.write(gather_queue_precheck=True).gather_queue_precheck)
        for value in (0,"false",None):
            with self.assertRaisesRegex(RuntimeError,"gather_queue_precheck"):
                self.write(gather_queue_precheck=value)

    def test_repeat_incomplete_defaults_on_and_requires_boolean(self):
        self.assertTrue(self.data.pop("gather_repeat_incomplete"))
        self.assertTrue(self.write().gather_repeat_incomplete)
        self.assertFalse(self.write(gather_repeat_incomplete=False).gather_repeat_incomplete)
        for value in (1, "false", None):
            with self.assertRaisesRegex(RuntimeError,"gather_repeat_incomplete"):
                self.write(gather_repeat_incomplete=value)

    def test_gather_respects_selection_gap_order_dispatch_budget_and_preview(self):
        # Only the desktop package depends on the browser worker.
        self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready"))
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

    def test_unavailable_wood_allows_iron_without_consuming_a_dispatch(self):
        from game_packs.sgbh.tasks.daily.daily import GatherUnavailable
        daily = Mock(stop=None)
        daily.browser.mode = "background"
        daily.home.return_value = True
        daily.in_city.return_value = False
        daily.scan.return_value = {"每日任务": (330,False)}
        daily.daily_rows.return_value = ["采集100单位的木材0/100","采集50单位的铁0/50"]
        daily.count.return_value = 0
        daily.gather.side_effect = [GatherUnavailable("目标不明"),True]
        with rule_session(self.write(gather_limit=1)), patch("game_packs.sgbh.navigation.web_ready.wait_ready"), patch("game_packs.sgbh.navigation.home_actions.daily_entry"):
            run(daily, False, ["伐木场","铁矿"])
        self.assertEqual([c.args[0] for c in daily.gather.call_args_list],["伐木场","铁矿"])

    def test_gather_rescans_after_wait_and_skips_the_now_completed_target(self):
        self.write(gather_limit=1)
        self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready"))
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
