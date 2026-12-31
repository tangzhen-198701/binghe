"""Map/drawer/report navigation with calibrated frames and no real input."""
from unittest import TestCase
from unittest.mock import Mock, patch, call

import numpy as np

from game_packs.sgbh.tasks.report.quest import (Quest, ReportRetry, read_task, reference, return_to_town,
                   town_button, town_queue_check, wait_for_teams)


class ReportRecoveryTests(TestCase):
    def setUp(self):
        from game_packs.sgbh.policies.gameplay import rule_session, load_rules
        from dataclasses import replace
        self.enterContext(rule_session(replace(load_rules(),bandit_confirm_progress=True)))
        self.phone = Mock(mode="background")
        self.reader, self.stop, self.log = Mock(), Mock(), Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.reader.read.return_value = ""
        self.city = reference("raid35")
        self.world = reference("raidqueue").copy()
        self.world[660:719, :64] = 0
        self.image = self.world
        self.open = self.city.copy()
        self.open[177:592,:278] = reference("daily/22")[177:592,:278]
        self.world_open = reference("daily/22")
        self.events = []

    def frame(self):
        return self.image

    def tap(self, x, y, delay):
        self.events.append((x,y))
        if self.image is self.world and x > 360 and y > 740:
            self.image = self.city
        elif self.image is self.world and x < 25 and 350 < y < 420:
            self.image = self.world_open
        elif self.image is self.world_open and 230 < x < 270 and 350 < y < 420:
            self.image = self.world
        elif self.image is self.city and x < 45 and 350 < y < 420:
            self.image = self.open
        elif self.image is self.open and 230 < x < 270 and 350 < y < 420:
            self.image = self.city
        elif self.image is self.city and x > 360 and y > 740:
            self.image = reference("raidqueue")
        else:
            self.fail(f"unexpected click at {(x,y)}")

    def wait(self, on_wait=None):
        recovery = town_queue_check(self.phone, self.reader, self.frame, self.tap,
                                    self.stop, self.log, on_wait=on_wait)
        return wait_for_teams(self.reader, self.frame, lambda im,*args: town_button(im),
                              self.stop, self.log, recover=recovery, free_slot=True)

    def test_guided_search_skips_obstructed_world_drawer(self):
        from game_packs.sgbh.tasks.report.quest import game_sample, guided_search_hint, search_icon
        self.assertIsNone(guided_search_hint(self.world))
        self.world[364:413,14:42] = game_sample("search_hint")
        self.world[387:443,32:71] = game_sample("guided_search_near")
        self.assertIsNotNone(guided_search_hint(self.world))
        self.assertIsNotNone(search_icon(self.world))
        with patch("game_packs.sgbh.navigation.town_queue.scan_town_queues", return_value=(0,4)) as scan:
            recover = town_queue_check(self.phone,self.reader,self.frame,self.tap,self.stop,self.log)
            current,count = recover(self.world)
        self.assertIs(current,self.city)
        self.assertEqual(count,"0/4")
        scan.assert_called_once()
        self.assertEqual(len(self.events),1)

    def test_guided_magnifier_intercepts_world_drawer_once(self):
        sheet = self.world.copy()
        def scan(*args):
            if self.image is self.world:
                self.image = sheet
                return None
            self.assertIs(self.image,self.city)
            return (1,4)
        with patch("game_packs.sgbh.navigation.town_queue.scan_town_queues",side_effect=scan), \
             patch("game_packs.sgbh.tasks.report.quest.search_panel",side_effect=lambda im: im is sheet), \
             patch("game_packs.sgbh.tasks.report.quest.dismiss_search",side_effect=lambda *a:setattr(self,"image",self.world)) as close:
            recover = town_queue_check(self.phone,self.reader,self.frame,self.tap,self.stop,self.log)
            current,count = recover(self.world)
        close.assert_called_once()
        self.assertIs(current,self.city)
        self.assertEqual(count,"1/4")

    def test_world_drawer_waits_when_full_and_stays_outside_when_slot_free(self):
        top = [("建造队列",30,20),("训兵队列",35,110)]
        full, free = [("出征队列3/3",50,185)], [("行军队列2/3",50,185)]
        self.reader.labels.side_effect = [top,full,full,top,free,free]
        result, waited = self.wait()
        self.assertTrue(waited)
        self.assertIs(result, self.world)
        self.assertEqual(self.events, [(18,382),(251,380)]*2)
        self.stop.wait.assert_any_call(30)
        self.assertEqual(self.phone.request.call_args_list, [call("scrollTown",direction="down")]*2)

    def test_open_world_drawer_is_not_read_through_and_timers_are_not_slots(self):
        self.image = self.world_open
        self.reader.labels.return_value = [("建造队列",30,20),("出征队列",45,260)]
        def read(reader, image):
            self.assertIs(image, self.world)
            return "1/3"
        with patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=read) as count:
            result, _ = self.wait()
        self.assertIs(result, self.world)
        self.assertEqual(self.events, [(251,380)])
        self.assertEqual(count.call_count, 2)

    def test_world_numbered_slots_suffice_without_city_or_march_header(self):
        rows = [("出征队列",38,204),("出征队列1",116,227),("空闲中",116,245),
                ("出征队列2",116,275),("点击解锁",116,293)]
        self.image = self.world_open
        self.reader.labels.side_effect = [[("建造队列",38,10)],rows,rows]
        with patch("game_packs.sgbh.tasks.report.quest.queue_count") as count:
            result, waited = self.wait()
        self.assertIs(result,self.world)
        self.assertFalse(waited)
        count.assert_not_called()
        self.assertEqual(self.events,[(251,380)])
        self.phone.request.assert_called_once_with("scrollTown",direction="down")

    def test_unknown_drawer_with_visible_report_does_not_shuttle_between_maps(self):
        self.image = self.world = reference("raidqueue").copy()
        self.reader.labels.return_value = [("建造队列",38,20),("出征队列",38,240)]
        recover = town_queue_check(self.phone,self.reader,self.frame,self.tap,self.stop,self.log)
        result, count = recover(self.world)
        self.assertIs(result,self.world)
        self.assertEqual(count,"")
        self.assertEqual(self.events,[(18,382),(251,380)])

    def test_no_world_count_scroll_in_town_wait_full_then_verify_slot(self):
        self.world[325:440,:37] = 0
        top = [("建造队列",30,20),("训兵队列",35,110)]
        full, free = [("出征队列3/3",50,185)], [("出征队列2/3",50,185)]
        self.reader.labels.side_effect = [top,full,full,top,free,free]
        result, waited = self.wait()
        self.assertTrue(waited)
        self.assertIs(result, self.city)
        self.assertEqual(self.events, [(410,806),(18,382),(251,380),(18,382),(251,380)])
        self.stop.wait.assert_any_call(30)
        self.assertEqual(self.phone.request.call_args_list, [call("scrollTown",direction="down")]*2)

    def test_unknown_town_count_can_collect_rewards_then_needs_two_world_readings(self):
        self.reader.labels.return_value = [("建造队列",30,20),("居民献礼",40,250)]
        counts = [""]*4 + ["2/3","2/3"]
        scan = Mock(return_value=True)
        with patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=counts) as read:
            result, waited = self.wait(on_wait=scan)
        self.assertTrue(waited)
        self.assertIs(result, reference("raidqueue"))
        self.assertEqual(read.call_count, 6)
        self.assertEqual(self.events[:3], [(18,382),(251,380),(410,806)])
        scan.assert_called_once_with(self.city)

    def test_late_welcome_during_scan_does_not_claim_or_navigate(self):
        self.image = reference("raidwelcome")
        with self.assertRaisesRegex(ReportRetry, "欢迎回家"):
            read_task(self.phone,self.reader,self.frame,self.tap,self.stop,self.log,navigate=False)
        self.assertEqual(self.events, [])

    def test_missing_scroll_enters_city_then_reads_both_tabs(self):
        panel = np.full_like(self.city, 220)
        tab = "日常任务"
        def click(x,y,delay):
            nonlocal tab
            if self.image is self.world:
                return self.tap(x,y,delay)
            self.events.append((x,y))
            self.image = panel
            if y == 743:
                tab = "主线任务"
        def read(im, box, *args):
            if im is panel and box == (172,67,136,46):
                return tab
            if tab == "主线任务" and box == (12,148,455,40):
                return "击败5次20级以上的流寇1/5"
            return ""
        from game_packs.sgbh.tasks.report.quest import task_control
        def control(im, key):
            if key == "tasks":
                return task_control(im, key)
            return {"main":(120,743), "close":(449,90)}[key]
        self.reader.read.side_effect = read
        with patch("game_packs.sgbh.tasks.report.quest.task_control",side_effect=control):
            report = read_task(self.phone,self.reader,self.frame,click,self.stop,self.log,navigate=False)
        self.assertEqual(self.events, [(410,806),(32,691),(120,743),(449,90)])
        self.assertEqual(report, [Quest(20,1,5,"主线任务")])

    def test_guided_town_retries_only_on_unchanged_world(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        self.world[387:443,32:71] = game_sample("guided_search_near")
        def tap(x, y, delay):
            self.events.append((x,y))
            if len(self.events) == 2:
                self.image = self.city
        self.assertIs(return_to_town(self.world,self.frame,tap,self.stop,self.log), self.city)
        self.assertEqual(self.events, [(410,806)]*2)
        self.events.clear()
        frames = iter([self.world, self.world, self.world//2] + [self.world]*8)
        with self.assertRaises(ReportRetry):
            return_to_town(self.world,lambda:next(frames),tap,self.stop,self.log)
        self.assertEqual(self.events, [(410,806)])

    def test_changed_map_before_return_has_no_click(self):
        self.image = self.world//2
        with self.assertRaises(ReportRetry):
            return_to_town(self.world,self.frame,self.tap,self.stop,self.log)
        self.assertFalse(self.events)

    def test_world_target_card_does_not_authorize_a_town_click_after_drawer_skip(self):
        self.image = reference("raid34")
        recover = town_queue_check(self.phone,self.reader,self.frame,self.tap,self.stop,self.log)
        with self.assertRaises(ReportRetry):
            recover(self.image)
        self.assertFalse(self.events)

    def test_stop_before_town_navigation_has_no_click(self):
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            return_to_town(self.world,self.frame,self.tap,self.stop,self.log)
        self.assertFalse(self.events)

    def test_daily_full_queue_ignores_missing_timers_and_requests_a_fresh_task_list(self):
        from game_packs.sgbh.tasks.daily.daily import Daily
        import time
        d = Daily.__new__(Daily)
        d.stop, d.browser, d.reader, d.log = self.stop, self.phone, self.reader, self.log
        d.last = reference("raid6")
        d.frame = Mock(return_value=d.last)
        d.tap = Mock()
        d.queue_deadline = time.monotonic() + 86400
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=["3/3","3/3","2/3","2/3"]):
            self.assertIsNone(d.gather_slot())
        self.stop.wait.assert_any_call(5)
        d.tap.assert_not_called()

    def test_daily_menu_tracks_vertical_hud_shift(self):
        from game_packs.sgbh.vision.map_controls import daily_point
        self.assertEqual(daily_point(np.roll(self.city, -5, axis=0)), (30,450))
        self.assertIsNone(daily_point(self.city//2))

    def test_midnight_during_outstanding_dispatch_only_rescans_until_proven(self):
        from datetime import date, timedelta
        from game_packs.sgbh.tasks.report.quest import hunt
        from itertools import repeat
        yesterday = date.today() - timedelta(days=1)
        task = dict(name="流寇", limit=20, continuous=True, use_free_slot=True)
        rules = Mock()
        rules.reason.return_value = ""
        world = reference("raidqueue")
        original = Quest(20, 0, 1, "支线任务")
        with patch("game_packs.sgbh.tasks.report.quest.date") as calendar, patch("game_packs.sgbh.tasks.report.quest.read_task") as scan, \
                patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=repeat("0/3")), \
                patch("game_packs.sgbh.tasks.report.quest.wait_profile",return_value=world), patch("game_packs.sgbh.tasks.report.quest.stamina",return_value=200), \
                patch("game_packs.sgbh.tasks.report.quest.open_search",return_value=world), patch("game_packs.sgbh.tasks.report.quest.search_level",return_value=20), \
                patch("game_packs.sgbh.tasks.report.quest.control",return_value=(15,20)):
            calendar.today.return_value = yesterday
            scan.side_effect = [[original], [original], [original._replace(done=1)]]
            def tap(*args):
                if rules.reserve.called:
                    calendar.today.return_value = date.today()
            self.reader.read.side_effect = ["流寇等级20","胜券在握","出征10"]
            hunt(task,self.phone,rules,self.stop,self.log,lambda:world,
                 lambda *args:True,tap,self.assertTrue,self.reader)
        self.assertEqual([c.args[6] for c in scan.call_args_list], [True, False, False])
        rules.reserve.assert_called_once()
        rules.confirm_dispatch.assert_called_once()

    def test_a_full_march_queue_does_not_block_other_report_goals(self):
        from game_packs.sgbh.tasks.report.quest import hunt
        task = dict(name="流寇", raid3=True, limit=20, continuous=True, use_free_slot=True)
        rules = Mock()
        rules.reason.return_value = ""
        world = reference("raid6")
        def read(*args, **kwargs):
            self.assertTrue(args[6])
            self.assertIsNotNone(args[7])
            args[7].attempted = True
            return []
        with patch("game_packs.sgbh.tasks.report.quest.read_task", side_effect=read) as scan, patch("game_packs.sgbh.tasks.report.quest.queue_count",return_value="3/3") as count:
            hunt(task,self.phone,rules,self.stop,self.log,lambda:world,
                 lambda *args:True,self.tap,self.assertTrue,self.reader)
        scan.assert_called_once()
        count.assert_not_called()
        rules.reserve.assert_not_called()

    def test_one_shot_gather_report_scans_before_any_queue_lookup(self):
        from game_packs.sgbh.tasks.report.quest import hunt
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        from dataclasses import replace
        rules = Mock()
        rules.reason.return_value = ""
        def read(*args, **kwargs):
            args[7].attempted = True
            return []
        policy = replace(current_rules(),main_objectives=("采集",),train_troops=False)
        with rule_session(policy), patch("game_packs.sgbh.tasks.report.quest.read_task",side_effect=read) as scan, patch("game_packs.sgbh.tasks.report.quest.verified_teams") as teams:
            hunt(dict(name="流寇",raid3=True,continuous=False),self.phone,rules,self.stop,self.log,
                 lambda:reference("raid6"),lambda *args:True,self.tap,self.assertTrue,self.reader)
        scan.assert_called_once()
        teams.assert_not_called()

    def test_daily_limit_allows_reward_sweep_only(self):
        from game_packs.sgbh.tasks.report.quest import hunt
        task = dict(name="流寇", raid3=True, limit=20, continuous=True)
        rules = Mock()
        rules.reason.return_value = "已达每日上限"
        with patch("game_packs.sgbh.tasks.report.quest.read_task",return_value=[]) as scan, patch("game_packs.sgbh.tasks.report.quest.verified_teams") as teams:
            hunt(task,self.phone,rules,self.stop,self.log,self.frame,
                 lambda *args:True,self.tap,self.assertTrue,self.reader)
        scan.assert_called_once()
        self.assertEqual(scan.call_args.args[6:8],(False,None))
        self.assertTrue(scan.call_args.kwargs["claim_rewards"])
        teams.assert_not_called()
        rules.reserve.assert_not_called()

    def test_full_world_without_scroll_can_seek_town_report_before_slot_frees(self):
        from game_packs.sgbh.tasks.report.quest import hunt
        task = dict(name="流寇", raid3=True, limit=20, continuous=True)
        rules = Mock()
        rules.reason.return_value = ""
        def read(*args, **kwargs):
            if scan.call_count == 1:
                self.assertEqual(args[6:8],(False,None))
                self.assertTrue(kwargs["claim_rewards"])
                return []
            return [Quest(20,1,1)]
        with patch("game_packs.sgbh.tasks.report.quest.read_task",side_effect=read) as scan, \
                patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=["3/3","3/3","3/3","2/3","2/3"]):
            hunt(task,self.phone,rules,self.stop,self.log,self.frame,
                 lambda *args:True,self.tap,self.assertTrue,self.reader)
        self.assertEqual(scan.call_count,2)
        self.assertEqual([c.args[6] for c in scan.call_args_list],[False,True])
        rules.reserve.assert_not_called()

    def test_full_queue_claim_preserves_disappearing_pending_objective(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import rule_session, load_rules
        from game_packs.sgbh.tasks.report.quest import hunt
        task = dict(name="流寇", raid3=True, limit=20, continuous=True, use_free_slot=True)
        rules = Mock()
        rules.reason.return_value = ""
        world = reference("raidqueue")
        original = Quest(20,0,1,"支线任务")
        clock = 0
        def wait(seconds):
            nonlocal clock
            clock += seconds
            self.assertLess(clock,200)
            return False
        def read(*args, **kwargs):
            self.assertTrue(kwargs["claim_rewards"])
            if scan.call_count == 1:
                self.assertTrue(args[6])
                return [original]
            self.assertEqual(args[6:8],(False,None))
            if scan.call_count == 2:
                kwargs["on_completed"](original._replace(done=1))
            return []
        self.stop.wait.side_effect = wait
        # The early shortage probe sees no toast before the victory check.
        self.reader.read.side_effect = ["流寇等级20", *(["推荐战力:2150000"]*6), "流寇等级20","","胜券在握","出征10"]
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.minimize",side_effect=ReportRetry("配兵读数变化")))
        def reinforce(*args):
            self.assertTrue(args[-1](world))
            return world
        resumed = self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.reinforce",side_effect=reinforce))
        with rule_session(replace(load_rules(),reward_recheck_seconds=30,bandit_confirm_progress=True,bandit_keep_formation=False)), \
                patch("game_packs.sgbh.tasks.report.quest.time.monotonic",side_effect=lambda:clock), patch("game_packs.sgbh.tasks.report.quest.read_task",side_effect=read) as scan, \
                patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=["1/3","1/3","3/3","2/3","2/3"]), \
                patch("game_packs.sgbh.tasks.report.quest.wait_profile",return_value=world), patch("game_packs.sgbh.tasks.report.quest.stamina",return_value=200), \
                patch("game_packs.sgbh.tasks.report.quest.open_search",return_value=world), patch("game_packs.sgbh.tasks.report.quest.search_level",return_value=20), \
                patch("game_packs.sgbh.tasks.report.quest.control",return_value=(15,20)):
            hunt(task,self.phone,rules,self.stop,self.log,lambda:world,
                 lambda *args:True,Mock(),self.assertTrue,self.reader)
        self.assertEqual(scan.call_count,3)
        resumed.assert_called_once()
        rules.reserve.assert_called_once()
        rules.confirm_dispatch.assert_called_once()
