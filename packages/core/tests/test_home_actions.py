"""Offline home entry, including an actual report runner with simulated screen input."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from game_packs.sgbh.navigation.home_actions import (chat_back, check_home, daily_entry, gift_point, gift_result, help_point, march_gift_point,
                          home_delay, home_session, on_entry)
from game_packs.sgbh.vision.map_controls import _icon
from game_packs.sgbh.tasks.report.quest import reference
from game_packs.sgbh.tasks.world.rogue import run_rogue
from game_packs.sgbh.execution.runner import run_report


def reward():
    im = np.zeros((846,476,3),np.uint8)
    for name, y in (("next",805),("chest",423),("timer",549)):
        a = _icon("home_"+name)
        h,w = a.shape[:2]
        im[y-h//2:y-h//2+h,238-w//2:238-w//2+w] = a
    return im


def chat():
    # Use only the title and the navigation button, never real messages.
    im = np.zeros((846,476,3),np.uint8)
    im[9:35,212:264] = _icon("home_chat")
    im[791:834,35:101] = _icon("back")
    return im


class HomeTests(unittest.TestCase):
    def setUp(self):
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys, "path", [str(device), *sys.path]))
        self.stop = Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.log = Mock()
        self.tap = Mock(return_value=None)
        self.map = reference("raidqueue").copy()
        # Keep the march badge out of the heart/handshake fixtures.
        self.map[191:207,195:211] = 0
        self.after = self.map.copy()
        self.after[65:108,209:266] = 0
        self.done = self.after.copy()
        self.done[710:774,259:320] = 0
        self.gift = call(237,86,1)
        self.help = call(288,746,1)
        self.more = call(238,805,1)
        self.enterContext(home_session())

    def replay(self, first, *frames):
        return on_entry(first,Mock(side_effect=frames),self.tap,self.stop,self.log)

    def test_march_gift_single_and_double_digit_needs_header_gift_and_number(self):
        for name in ("raidqueue", "daily/34"):
            image = reference(name).copy()
            self.assertEqual(march_gift_point(image), (189, 212))
            self.assertIsNone(march_gift_point(image//2))
            for x,y,w,h in ((10,201,70,24), (177,201,24,23), (194,190,18,18)):
                missing = image.copy()
                missing[y:y+h,x:x+w] = 0
                self.assertIsNone(march_gift_point(missing))
            cv2.circle(image, (202,200), 8, (0,0,220), -1)
            self.assertIsNone(march_gift_point(image))
            # Six-pixel-tall white "1", including its short top stroke.
            image[197:203,201:203] = 255
            image[198:200,200] = 255
            self.assertEqual(march_gift_point(image), (189,212))

    def test_march_gift_before_next_tick_does_not_repeat_or_reset_timer(self):
        badge = reference("raidqueue")
        frame = Mock(return_value=badge)
        with patch("game_packs.sgbh.navigation.home_actions.time.monotonic", return_value=0) as clock:
            check_home(self.done, frame, self.tap, self.stop, self.log)
            clock.return_value = 20
            for image in (badge, badge, self.done, badge):
                check_home(image, frame, self.tap, self.stop, self.log)
            self.assertEqual(self.tap.call_args_list, [call(189,212,1)]*2)
            self.assertEqual(home_delay(), 280)

    def test_march_independent_blocked_by_overlay_or_changed_frame(self):
        badge = reference("raidqueue")
        with rule_session(replace(current_rules(), home_gift=False, home_help=False)):
            self.replay(reference("raid8"))
            self.replay(badge, self.done)
            self.tap.assert_not_called()
            self.replay(badge, badge, self.done)
            self.tap.assert_called_once_with(189,212,1)
        with rule_session(replace(current_rules(), march_gift=False)):
            self.replay(badge, badge, reward(), reward(), self.after, self.after, self.done)
            self.assertEqual(self.tap.call_args_list, [call(189,212,1), self.gift, self.more, self.help])

    def test_five_minutes_shared_by_tasks_and_overdue_checks_coalesce(self):
        daily = Mock(last=self.done, stop=self.stop, tap=self.tap)
        daily.browser.mode = "background"
        with patch("game_packs.sgbh.navigation.home_actions.time.monotonic", return_value=0) as clock:
            daily_entry(daily)
            daily.last = self.map
            clock.return_value = 299.99
            with home_session():
                daily_entry(daily)
            daily.frame.assert_not_called()
            self.tap.assert_not_called()
            clock.return_value = 300
            for covered in (self.map//2, reference("daily/22"), reference("raid34"), reference("raid8")):
                self.assertIs(check_home(covered, daily.frame, self.tap, self.stop, self.log), covered)
                self.assertEqual(home_delay(), 0)
            clock.return_value = 601
            daily.frame.side_effect = [self.map, reward(), reward(), self.after, self.after, self.done]
            daily_entry(daily)
            self.assertIs(daily.last, self.done)
            self.assertEqual(home_delay(), 300)
            daily.last = self.map
            daily_entry(daily)
            self.assertEqual(self.tap.call_args_list, [self.gift, self.more, self.help])
            clock.return_value = 901
            daily.frame.side_effect = [self.after, self.done]
            daily.last = self.after
            daily_entry(daily)
            self.assertEqual(self.tap.call_args_list, [self.gift, self.more, self.help, self.help])

    def test_timer_switches_stop_and_unconfirmed_action(self):
        frame = Mock(return_value=self.after)
        def check():
            return check_home(self.after, frame, self.tap, self.stop, self.log)
        with rule_session(replace(current_rules(), home_gift=False, home_help=False, march_gift=False)):
            self.assertIsNone(home_delay())
            check()
            frame.assert_not_called()
        with rule_session(replace(current_rules(), home_recheck_seconds=30)), \
                patch("game_packs.sgbh.navigation.home_actions.time.monotonic", return_value=10) as clock:
            check()
            self.assertEqual(home_delay(), 30)
            clock.return_value = 40
            check()
            self.assertEqual(self.tap.call_args_list, [self.help])
            clock.return_value = 70
            self.stop.is_set.return_value = True
            with self.assertRaises(InterruptedError):
                check()
            self.assertEqual(self.tap.call_args_list, [self.help])

    def test_late_verified_gift_can_close_before_next_tick_without_new_help(self):
        frame = Mock(side_effect=[reward(), self.after])
        check_home(self.done, frame, self.tap, self.stop, self.log)
        image = check_home(reward(), frame, self.tap, self.stop, self.log, entry=True)
        self.assertIs(image, self.after)
        self.assertEqual(self.tap.call_args_list, [self.more])

    def test_report_idle_checks_do_not_move_next_round_or_replay_other_tasks(self):
        now = 0
        rounds, clicks = [], []
        def wait(seconds):
            nonlocal now
            now += seconds
            self.assertLessEqual(now, 600)
            return False
        def cycle(*args):
            rounds.append(now)
            if len(rounds) == 1:
                check_home(self.done, Mock(), self.tap, self.stop, self.log)
            else:
                self.stop.is_set.return_value = True
        phone = Mock(mode="background")
        phone.screen.side_effect = [self.after, self.after, self.done] * 3
        phone.click.side_effect = lambda x,y: clicks.append((round(now,2), x, y))
        self.stop.wait.side_effect = wait
        task = dict(raid3=True, name="流寇", enabled=True, limit=1)
        with patch("game_packs.sgbh.execution.runner.time.monotonic", side_effect=lambda: now), patch("game_packs.sgbh.execution.runner.cycle", cycle):
            run_report(task, phone, Mock(), ":memory:", self.stop, self.log,
                       preview=False, scan=False, interval=600)
        self.assertEqual(rounds, [0, 600])
        self.assertEqual(clicks, [(300.35,772,928)])

    def test_idle_stop_or_outside_time_window_never_captures_or_clicks(self):
        from game_packs.sgbh.execution.runner import _wait_between_reports
        rules, phone = Mock(), Mock(mode="background")
        rules.reason.return_value = "不在执行时段"
        _wait_between_reports({"raid3":True}, phone, rules, self.stop, self.log, 300)
        rules.reason.return_value = ""
        check_home(self.done, Mock(), self.tap, self.stop, self.log)
        self.stop.wait.return_value = True
        self.assertTrue(_wait_between_reports({"raid3":True}, phone, rules, self.stop, self.log, 300))
        phone.screen.assert_not_called()
        phone.click.assert_not_called()

    def test_full_queue_checks_before_report_rewards_and_revalidates_free_slot(self):
        from game_packs.sgbh.tasks.daily.daily import Daily
        from game_packs.sgbh.tasks.report.quest import Quest, hunt

        now = 0
        def wait(seconds):
            nonlocal now
            now += seconds
            self.assertLess(now, 640)
            return False
        def frame():
            return self.done if self.tap.called else self.after
        def count(reader, image):
            if image is self.done:
                return "2/3"
            return "3/3"

        self.stop.wait.side_effect = wait
        phone, rules, reader = Mock(mode="background"), Mock(), Mock()
        rules.reason.return_value = ""
        policy = replace(current_rules(), main_objectives=(), train_troops=False)
        with rule_session(policy), patch("game_packs.sgbh.tasks.report.quest.time.monotonic", side_effect=lambda: now), \
                patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=count) as reads:
            check_home(self.done, frame, self.tap, self.stop, self.log)
            now = 295
            task = dict(name="流寇", raid3=True, continuous=True)
            with patch("game_packs.sgbh.tasks.report.quest.read_task", side_effect=[[Quest(20,0,1)], [Quest(20,1,1)]]) as scan:
                hunt(task, phone, rules, self.stop, self.log, frame, lambda *args: True,
                     self.tap, self.assertTrue, reader)
            self.assertEqual(self.tap.call_args_list, [self.help])
            self.assertEqual(scan.call_count, 2)
            self.assertLess(now, 305)
            rules.reserve.assert_not_called()
            self.assertEqual([c.args[1] is self.done for c in reads.call_args_list],
                             [False, False, True, True])

            now = 598
            self.tap.reset_mock()
            d = Daily.__new__(Daily)
            d.stop, d.browser, d.reader, d.log = self.stop, phone, reader, self.log
            d.tap, d.frame, d.queue_deadline = self.tap, frame, 640
            self.assertIsNone(d.gather_slot())
            self.assertEqual(self.tap.call_args_list, [self.help])
            self.assertIs(d.last, self.done)
            self.assertLess(now, 602)

    def test_map_variants_and_result_require_all_markers(self):
        for name in ("raidqueue","daily/15","daily/34"):
            im = reference(name)
            self.assertIsNotNone(gift_point(im))
            self.assertIsNotNone(help_point(im))
            self.assertIsNone(gift_result(im))
        for top,bottom in ((13,28),(29,47),(70,103)):
            im = self.map.copy()
            im[top:bottom,206:270] = 0
            self.assertIsNone(gift_point(im))
        plain = self.map.copy()
        cv2.circle(plain,(306,725),10,(0,0,230),-1)
        self.assertIsNone(help_point(plain))
        self.assertIsNone(help_point(self.done))
        for top,bottom in ((360,488),(510,580),(761,841)):
            im = reward()
            im[top:bottom] = 0
            self.assertIsNone(gift_result(im))
        for im in (self.map//2,reference("daily/22"),reference("raid34"),self.done):
            self.replay(im)
        self.tap.assert_not_called()

    def test_chat_at_start_returns_to_map_without_input_in_chat(self):
        from game_packs.sgbh.tasks.treasure.extra_tasks import prepare_start
        image = chat()
        d = Mock(stop=self.stop)
        d.last = image
        d.frame.return_value = image
        d.tap.side_effect = lambda *args: setattr(d, "last", self.done)
        prepare_start(d)
        d.tap.assert_called_once_with(68,812,1)
        self.assertIs(d.last, self.done)
        self.assertIsNone(chat_back(image//2))
        self.assertIsNone(chat_back(reference("raid23")))
        image[780:] = 0
        self.assertIsNone(chat_back(image))

    def test_home_help_returns_from_chat_and_does_not_repeat_handshake(self):
        image = chat()
        end = self.replay(self.after, self.after, image, image, self.after)
        self.assertIs(end, self.after)
        self.replay(self.after)
        self.assertEqual(self.tap.call_args_list, [self.help,call(68,812,1)])

    def test_close_popup_then_return_from_underlying_page(self):
        modal, page = reference("daily/18"), reference("raid23")
        end = self.replay(self.after, self.after, modal, modal, page, page, self.done)
        self.assertIs(end, self.done)
        self.assertEqual(self.tap.call_args_list, [self.help,call(449,89,1),call(64,805,1)])

    def test_changed_or_obscured_panel_is_not_clicked(self):
        image = chat()
        self.replay(self.after, self.after, image, image//2, image, self.done)
        self.assertEqual(self.tap.call_args_list, [self.help])
        with rule_session(replace(current_rules(),home_panel_return=False)):
            self.assertIsNone(chat_back(image))
            self.replay(self.after, self.after, image, image, self.done)
        self.assertEqual(self.tap.call_args_list, [self.help,self.help])

    def test_stalled_chat_back_is_not_replayed(self):
        from browser_connection import PageLoading
        image = chat()
        with self.assertRaises(PageLoading):
            self.replay(self.after, self.after, *([image] * 12))
        self.assertEqual(self.tap.call_args_list, [self.help,call(68,812,1)])

    def test_stop_during_chat_confirmation_blocks_return(self):
        image = chat()
        self.stop.is_set.side_effect = [False, True]
        with self.assertRaises(InterruptedError):
            self.replay(self.after, self.after, image, image)
        self.assertEqual(self.tap.call_args_list, [self.help])

    def test_delayed_reward_then_help_on_new_map(self):
        end = self.replay(self.map,self.map,self.map,reward(),reward(),self.after,self.after,self.done)
        self.assertIs(end,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,self.more,self.help])

    def test_existing_prize_is_closed_before_checking_help(self):
        self.replay(reward(),reward(),self.after,self.after,self.done)
        self.assertEqual(self.tap.call_args_list,[self.more,self.help])

    def test_moving_gift_must_settle_before_tapping_latest_position(self):
        shifted = self.map.copy()
        shifted[62:112,205:270] = np.roll(shifted[62:112,205:270], -2, axis=0)
        with rule_session(replace(current_rules(), home_help=False)):
            self.replay(self.map, shifted, self.map, shifted)
        self.tap.assert_not_called()
        self.replay(self.map, shifted, shifted, reward(), reward(), self.done)
        self.assertEqual(self.tap.call_args_list, [call(237,84,1), self.more])

    def test_reward_animation_needs_two_fresh_matches_after_dropout(self):
        from game_packs.sgbh.execution.round_audit import verdict
        blank = np.zeros_like(self.map)
        hint = Mock()
        frames = Mock(side_effect=[self.map, reward(), blank, reward(), reward(), self.done])
        on_entry(self.map, frames, self.tap, self.stop, self.log, on_reward=hint)
        self.assertEqual(self.tap.call_args_list, [self.gift, self.more])
        hint.assert_called_once()
        self.assertEqual(verdict([c.args[0] for c in self.log.call_args_list])[0], "有成功记录")

    def test_intermittent_reward_never_uses_stale_continue(self):
        from game_packs.sgbh.execution.round_audit import verdict
        blank = np.zeros_like(self.map)
        self.replay(reward(), blank, reward(), blank, reward(), blank, self.done)
        self.tap.assert_not_called()
        self.assertEqual(verdict([c.args[0] for c in self.log.call_args_list])[0], "待核实")

    def test_recovery_cannot_open_fresh_gift_if_reward_is_gone(self):
        from game_packs.sgbh.execution.polling import home_shortcuts
        d = Mock(stop=self.stop, tap=self.tap)
        d.frame.return_value = self.map
        home_shortcuts(d, True, False, existing_reward=reward())
        self.tap.assert_not_called()
        self.assertIs(d.last, self.map)

    def test_welcome_may_hide_the_already_open_gift(self):
        from game_packs.sgbh.tasks.report.quest import control
        overlay=reference("raidwelcome")
        end=self.replay(self.map,self.map,*([overlay]*7),reward(),reward(),self.done)
        self.assertIs(end,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,call(*control(overlay,"欢迎"),1),self.more])

    def test_late_welcome_after_gift_is_claimed_once(self):
        from game_packs.sgbh.tasks.report.quest import control
        overlay=reference("raidwelcome")
        result=self.replay(self.map,self.map,*([overlay]*7),self.done)
        self.assertIs(result,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,call(*control(overlay,"欢迎"),1)])

    def test_login_reward_arrives_while_confirming_shortcut(self):
        from game_packs.sgbh.tasks.report.quest import control
        overlay = reference("raidwelcome")
        for initial in (self.map, self.after):
            self.tap.reset_mock()
            self.assertIs(self.replay(initial,overlay,overlay,self.done), self.done)
            self.tap.assert_called_once_with(*control(overlay,"欢迎"),1)

    def test_help_is_independent_and_not_repeated_while_badge_lingers(self):
        self.replay(self.after,self.after,self.after)
        self.replay(self.after)
        self.assertEqual(self.tap.call_args_list,[self.help])
        self.replay(self.done)
        self.replay(self.after,self.after,self.done)
        self.assertEqual(self.tap.call_args_list,[self.help,self.help])

    def test_independent_switches_and_unverified_reward(self):
        with rule_session(replace(current_rules(),home_help=False)):
            on_entry(self.map,lambda:self.map,self.tap,self.stop,self.log)
            self.replay(self.map)
            self.assertEqual(self.tap.call_args_list,[self.gift])
        with rule_session(replace(current_rules(),home_gift=False)):
            self.replay(self.map,self.map,self.done)
            self.assertEqual(self.tap.call_args_list,[self.gift,self.help])

    def test_changed_frame_and_stop(self):
        self.replay(self.map,self.done)
        self.replay(self.after,self.done)
        self.replay(reward(),self.done)
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.replay(self.map)
        self.tap.assert_not_called()

    def test_report_real_entry_order_and_read_only_paths(self):
        for dry,scan in ((True,False),(True,True),(False,False)):
            phone, vision = Mock(mode="background"), Mock()
            vision.load.side_effect = reference
            ready = reference("raidqueue")
            after_gift, after_help = ready.copy(), ready.copy()
            after_gift[65:108,209:266] = 0
            after_help[65:108,209:266] = 0
            after_help[710:774,259:320] = 0
            phone.screen.side_effect = ([ready] if dry else
                [ready]*8+[reward(),reward(),after_gift,after_gift,after_help,after_help,self.done])
            with patch("game_packs.sgbh.tasks.daily.daily.Reader"),patch("game_packs.sgbh.tasks.report.quest.read_task",return_value=[]), \
                    patch("game_packs.sgbh.tasks.report.quest.hunt") as hunt:
                run_rogue(dict(raid3=True,continuous=True,scan_only=scan),phone,vision,
                          Mock(),self.stop,self.log,dry)
            if dry:
                phone.click.assert_not_called()
                hunt.assert_not_called()
            else:
                self.assertEqual(phone.click.call_args_list,
                                 [call(721,268),call(722,987),call(772,928),call(673,394)])
                hunt.assert_called_once()
