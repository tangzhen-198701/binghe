"""Offline home entry, including an actual report runner with simulated screen input."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from gameplay import current_rules, rule_session
from home_actions import (check_home, daily_entry, gift_point, gift_result, help_point,
                          home_delay, home_session, on_entry)
from map_controls import _icon
from quest import reference
from rogue import run_rogue
from runner import run_report


def reward():
    im = np.zeros((846,476,3),np.uint8)
    for name, y in (("next",805),("chest",423),("timer",549)):
        a = _icon("home_"+name)
        h,w = a.shape[:2]
        im[y-h//2:y-h//2+h,238-w//2:238-w//2+w] = a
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

    def test_three_minutes_shared_by_tasks_and_overdue_checks_coalesce(self):
        daily = Mock(last=self.done, stop=self.stop, tap=self.tap)
        daily.browser.mode = "background"
        with patch("home_actions.time.monotonic", return_value=0) as clock:
            daily_entry(daily)
            daily.last = self.map
            clock.return_value = 179.99
            with home_session():
                daily_entry(daily)
            daily.frame.assert_not_called()
            self.tap.assert_not_called()
            clock.return_value = 180
            for covered in (self.map//2, reference("daily/22"), reference("raid34"), reference("raid8")):
                self.assertIs(check_home(covered, daily.frame, self.tap, self.stop, self.log), covered)
                self.assertEqual(home_delay(), 0)
            clock.return_value = 601
            daily.frame.side_effect = [self.map, reward(), reward(), self.after, self.after, self.done]
            daily_entry(daily)
            self.assertIs(daily.last, self.done)
            self.assertEqual(home_delay(), 180)
            daily.last = self.map
            daily_entry(daily)
            self.assertEqual(self.tap.call_args_list, [self.gift, self.more, self.help])
            clock.return_value = 781
            daily.frame.side_effect = [self.after, self.done]
            daily.last = self.after
            daily_entry(daily)
            self.assertEqual(self.tap.call_args_list, [self.gift, self.more, self.help, self.help])

    def test_timer_switches_stop_and_unconfirmed_action(self):
        frame = Mock(return_value=self.after)
        def check():
            return check_home(self.after, frame, self.tap, self.stop, self.log)
        with rule_session(replace(current_rules(), home_gift=False, home_help=False)):
            self.assertIsNone(home_delay())
            check()
            frame.assert_not_called()
        with rule_session(replace(current_rules(), home_recheck_seconds=30)), \
                patch("home_actions.time.monotonic", return_value=10) as clock:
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
        with patch("runner.time.monotonic", side_effect=lambda: now), patch("runner.cycle", cycle):
            run_report(task, phone, Mock(), ":memory:", self.stop, self.log,
                       preview=False, scan=False, interval=600)
        self.assertEqual(rounds, [0, 600])
        self.assertEqual(clicks, [(180.35,772,928), (360.35,772,928), (540.35,772,928)])

    def test_idle_stop_or_outside_time_window_never_captures_or_clicks(self):
        from runner import _wait_between_reports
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
        from daily import Daily
        from quest import Quest, hunt

        now = 0
        def wait(seconds):
            nonlocal now
            now += seconds
            self.assertLess(now, 400)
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
        with rule_session(policy), patch("quest.time.monotonic", side_effect=lambda: now), \
                patch("quest.queue_count", side_effect=count) as reads:
            check_home(self.done, frame, self.tap, self.stop, self.log)
            now = 175
            task = dict(name="流寇", raid3=True, continuous=True)
            with patch("quest.read_task", side_effect=[[Quest(20,0,1)], [Quest(20,1,1)]]) as scan:
                hunt(task, phone, rules, self.stop, self.log, frame, lambda *args: True,
                     self.tap, self.assertTrue, reader)
            self.assertEqual(self.tap.call_args_list, [self.help])
            self.assertEqual(scan.call_count, 2)
            self.assertLess(now, 185)
            rules.reserve.assert_not_called()
            self.assertEqual([c.args[1] is self.done for c in reads.call_args_list],
                             [False, False, True, True])

            now = 358
            self.tap.reset_mock()
            d = Daily.__new__(Daily)
            d.stop, d.browser, d.reader, d.log = self.stop, phone, reader, self.log
            d.tap, d.frame, d.queue_deadline = self.tap, frame, 400
            self.assertIsNone(d.gather_slot())
            self.assertEqual(self.tap.call_args_list, [self.help])
            self.assertIs(d.last, self.done)
            self.assertLess(now, 362)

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

    def test_delayed_reward_then_help_on_new_map(self):
        end = self.replay(self.map,self.map,self.map,reward(),reward(),self.after,self.after,self.done)
        self.assertIs(end,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,self.more,self.help])

    def test_existing_prize_is_closed_before_checking_help(self):
        self.replay(reward(),reward(),self.after,self.after,self.done)
        self.assertEqual(self.tap.call_args_list,[self.more,self.help])

    def test_welcome_may_hide_the_already_open_gift(self):
        from quest import control
        overlay=reference("raidwelcome")
        end=self.replay(self.map,self.map,*([overlay]*7),reward(),reward(),self.done)
        self.assertIs(end,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,call(*control(overlay,"欢迎"),1),self.more])

    def test_late_welcome_after_gift_is_claimed_once(self):
        from quest import control
        overlay=reference("raidwelcome")
        result=self.replay(self.map,self.map,*([overlay]*7),self.done)
        self.assertIs(result,self.done)
        self.assertEqual(self.tap.call_args_list,[self.gift,call(*control(overlay,"欢迎"),1)])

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
            phone.screen.side_effect = ([self.map] if dry else
                [self.map]*8+[reward(),reward(),self.after,self.after,self.done])
            with patch("daily.Reader"),patch("quest.read_task",return_value=[]), \
                    patch("quest.hunt") as hunt:
                run_rogue(dict(raid3=True,continuous=True,scan_only=scan),phone,vision,
                          Mock(),self.stop,self.log,dry)
            if dry:
                phone.click.assert_not_called()
                hunt.assert_not_called()
            else:
                self.assertEqual(phone.click.call_args_list,
                                 [call(721,268),call(722,987),call(772,928)])
                hunt.assert_called_once()
