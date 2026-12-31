import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon import board_level, leave_board, quick_button, run_beacon, sample, unchecked
from game_packs.sgbh.tasks.daily.daily import Daily, Pause


def canvas(*icons):
    im = np.zeros((846, 476, 3), np.uint8)
    for name, x, y in icons:
        tile = sample(name)
        h, w = tile.shape[:2]
        top, left = y - h//2, x - w//2
        im[top:top+h, left:left+w] = tile
    return im


def board(*icons):
    im = canvas(("title", 238, 17), ("back", 66, 802), *icons)
    im[13:31, 17:41] = cv2.resize(sample("aid_buttons")[21:33, 183:199], (24, 18))
    return im


def quick_board(*icons, assist=False, claim=False):
    im = board(*icons)
    im[72:87, 16:36][sample("level_15")[:, :, 0] > 0] = (20, 203, 253)
    for x, name, fill in ((188, "assist_text", (229, 156, 47) if assist else (145,)*3),
                          (326, "claim_text", (16, 185, 61) if claim else (145,)*3)):
        im[788:823, x-57:x+57] = fill
        glyphs = sample(name)[:, :, 0]
        h, w = glyphs.shape
        y = 805 - h//2
        im[y:y+h, x-w//2:x+w//2][glyphs > 0] = 255
    return im


class MarkerTests(unittest.TestCase):
    def test_level_sixteen_badge_without_ocr(self):
        im = board()
        mask = sample("level_16")[:, :, 0]
        h, w = mask.shape
        im[72:72+h,16:16+w][mask > 0] = (20, 203, 253)
        reader = Mock()
        self.assertEqual(board_level(reader, im), 16)
        reader.read.assert_not_called()

    def test_level_badge_and_quick_button_guards(self):
        reader = Mock()
        im = quick_board()
        self.assertEqual(board_level(reader, im), 15)
        reader.read.assert_not_called()
        for action in (True, False):
            self.assertIsNone(quick_button(im, assist=action))
        im[790:820, 131:245] = (229, 156, 47)
        self.assertIsNone(quick_button(im, assist=True))
        im[797:814, 156:220][sample("claim_text")[:, :, 0] > 0] = 255
        self.assertIsNone(quick_button(im, assist=True))
        im[72:87, 16:36] = (20, 203, 253)
        reader.read.side_effect = ["16", "16", "14", "15", "95/130"]
        self.assertEqual(board_level(reader, im), 16)
        self.assertIsNone(board_level(reader, im))
        self.assertIsNone(board_level(reader, im))

    def test_gold_shields_keep_existing_pins_and_skip_checked_markers(self):
        im = board(("portrait_tip", 58, 260), ("blue_tip", 128, 360), ("purple_tip", 320, 404))
        for x in (190, 260, 330):
            shield = np.array([(0,8), (19,0), (37,8), (37,33), (19,55), (0,33)])
            cv2.fillPoly(im, [shield + (x,200)], (86,205,245))
            cv2.circle(im, (x+19,221), 10, (255,255,255), -1)
        self.assertCountEqual(unchecked(im), [(58,230), (128,330), (320,374),
                                               (209,221), (279,221), (349,221)])
        im[233:256,190:228] = (86,205,245)  # Gold rectangle without the tapered base.
        im[209:233,260:298] = (86,205,245)  # Shield without a white symbol.
        self.assertCountEqual(unchecked(im, [(349,221)]), [(58,230), (128,330), (320,374)])

    def test_obscured_grey_portrait_requires_frame_and_both_gold_edges(self):
        im = board()
        im[190:238,189:235] = (253,238,187)
        im[192:236,191:233] = (83,135,210)
        im[196:232,195:229] = (140,130,120)
        cv2.circle(im, (212,212), 8, (90,80,70), -1)
        self.assertEqual(unchecked(im), [(212,212)])
        self.assertEqual(unchecked(im, [(211,219)]), [])
        for part in [(slice(190,238), slice(189,195)), (slice(190,238), slice(229,235)),
                     (slice(190,192), slice(189,235)), (slice(199,227), slice(199,225))]:
            changed = im.copy()
            changed[part] = (18,45,185)
            self.assertEqual(unchecked(changed), [])


class Replay(Daily):
    """One calibrated frame per read. A stalled game keeps its final frame."""

    def __init__(self, directory, *frames, stop_on=None):
        super().__init__(Mock(), Mock(), directory, stop=threading.Event(), log=Mock())
        self.frames = iter(frames)
        self.stop_on = stop_on
        self.reader.read.return_value = "100/200"

    def frame(self, delay=0):
        self.ensure_active()
        self.last = next(self.frames, self.last)
        if self.last is self.stop_on:
            self.stop.set()
        return self.last

    @property
    def taps(self):
        return [(x - 484, y - 182) for (x, y), _ in self.browser.click.call_args_list]


class BeaconTest(unittest.TestCase):
    def replay(self, *frames, stop_on=None):
        d = Replay(self.folder, *frames, stop_on=stop_on)
        self.addCleanup(d.db.close)
        return d

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.map = canvas(("tower", 32, 520), ("tower_name", 32, 545))
        self.reward = canvas(("rewards", 238, 160), ("continue", 238, 780))
        self.pin = ("portrait_tip", 50, 290)
        self.pending = board(self.pin)
        self.detail = board(("go", 54, 250), ("ally", 170, 620))
        self.popup = canvas(("aid_buttons", 210, 310))
        self.red = self.popup.copy()
        self.red[311:324, 261:294] = (0, 0, 245)

        def ready(browser, capture, predicate, stop, log, *, retry_network):
            image = capture()
            self.assertTrue(predicate(image))
            return image

        self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=ready))
        self.enterContext(patch("game_packs.sgbh.tasks.beacon.beacon.welcome", return_value=False))
        self.enterContext(patch("game_packs.sgbh.tasks.beacon.beacon.town_button", side_effect=lambda im: im is self.map))
        from game_packs.sgbh.policies.gameplay import BEACON_MISSIONS
        self.policy = SimpleNamespace(stamina_reserve=50, beacon_max_assists=60, beacon_quick_actions=True,
                                      beacon_queue_precheck=False, beacon_missions=BEACON_MISSIONS, beacon_continue_missions=True)
        self.enterContext(patch("game_packs.sgbh.tasks.beacon.beacon.current_rules", return_value=self.policy))

    def test_one_claim_then_two_assists_at_exact_reserve_then_new_claim(self):
        self.policy.beacon_max_assists = 2
        marked = quick_board(("check", 224, 195), assist=True, claim=True)
        allies = quick_board(self.pin, ("portrait_tip", 270, 370), assist=True)
        d = self.replay(marked, marked, self.reward, allies, allies, marked, marked, self.reward, board())
        d.reader.read.side_effect = ["60/200"] * 4 + ["50/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps, [(326,805), (238,780), (188,805), (326,805), (238,780)])
        self.assertIn("协助 2 项", str(d.log.call_args_list))

    def test_bulk_requires_all_pins_in_budget_or_falls_back_to_inspection(self):
        allies = quick_board(self.pin, ("portrait_tip", 270, 370), assist=True)
        for limit, value in ((1, "100/200"), (2, "59/200"), (2, "")):
            with self.subTest(limit=limit, value=value):
                self.policy.beacon_max_assists = limit
                d = self.replay(allies, board())
                d.reader.read.return_value = value
                run_beacon(d, False)
                self.assertEqual(d.taps, [(50,260)])

    def test_no_quick_spend_under_level_or_in_preview_or_disabled(self):
        allies = quick_board(self.pin, assist=True)
        for level in (None, 14):
            with patch("game_packs.sgbh.tasks.beacon.beacon.board_level", return_value=level):
                d = self.replay(allies, board())
                run_beacon(d, False)
                self.assertEqual(d.taps, [(50,260)])
        d = self.replay(quick_board(self.pin, assist=True, claim=True))
        run_beacon(d, True)
        self.assertEqual(d.taps, [])
        self.policy.beacon_quick_actions = False
        d = self.replay(allies, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50,260)])

    def test_quick_claim_without_visible_badges_at_zero_assist_limit(self):
        self.policy.beacon_max_assists = 0
        im = quick_board(self.pin, assist=True, claim=True)
        d = self.replay(im, im, self.reward, quick_board(self.pin, assist=True))
        run_beacon(d, False)
        self.assertEqual(d.taps, [(326,805), (238,780)])

    def test_quick_rechecks_pins_stamina_and_enabled_state(self):
        allies = quick_board(self.pin, assist=True)
        for current in (quick_board(self.pin), quick_board(self.pin, ("blue_tip", 181, 305), assist=True), allies):
            d = self.replay(allies, current, board())
            d.reader.read.side_effect = ["60/200"]*2 + ["54/200"]*2
            run_beacon(d, False)
            self.assertEqual(d.taps, [(50,260)])

    def test_stalled_quick_assist_no_repeated_or_individual_spend(self):
        d = self.replay(quick_board(self.pin, assist=True))
        run_beacon(d, False)
        self.assertEqual(d.taps, [(188,805), (50,260)])
        self.assertIn("扣费未核实", str(d.log.call_args_list))
        for image in (quick_board(self.pin, assist=True), self.pending):
            again = self.replay(board(("check", 224, 195)), self.reward, image)
            run_beacon(again, False)
            self.assertEqual(again.taps, [(208, 215), (238, 780), (50,260)])
            self.assertIn("待核实", str(again.log.call_args_list))

    def test_verified_debits_release_the_next_round_for_either_action(self):
        allies = quick_board(self.pin, ("portrait_tip", 270, 370), assist=True)
        quick = self.replay(allies, allies, board())
        quick.reader.read.side_effect = ["100/200"] * 4 + ["95/200"] * 2
        run_beacon(quick, False)
        self.assertEqual(quick.taps, [(188,805)])
        single = self.replay(self.pending, self.detail, self.popup, self.popup, board())
        single.reader.read.side_effect = ["95/200"] * 2 + ["90/200"] * 2
        run_beacon(single, False)
        self.assertEqual(single.taps.count((278,310)), 1)
        again = self.replay(allies, allies, board())
        again.reader.read.side_effect = ["90/200"] * 4 + ["80/200"] * 2
        run_beacon(again, False)
        self.assertEqual(again.taps, [(188,805)])
        self.assertEqual(again.db.execute("SELECT state FROM actions").fetchall(), [("confirmed",)] * 3)

    def test_delayed_balance_is_rechecked_without_another_assist(self):
        d = self.replay(self.pending, self.detail, self.popup, self.popup, board(), board())
        d.reader.read.side_effect = ["100/200"] * 4 + ["95/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps.count((278,310)), 1)
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(), ("confirmed",))

    def test_unverified_single_assist_blocks_quick_spending_until_next_day(self):
        d = self.replay(self.pending, self.detail, self.popup, self.popup, board())
        d.reader.read.side_effect = ["100/200"] * 2 + ["90/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps.count((278,310)), 1)
        allies = quick_board(self.pin, assist=True)
        again = self.replay(allies)
        run_beacon(again, False)
        self.assertEqual(again.taps, [(50,260)])  # inspect, never spend
        tomorrow = self.replay(allies, allies, board())
        tomorrow.day = "2099-12-31"
        tomorrow.reader.read.side_effect = ["100/200"] * 4 + ["95/200"] * 2
        run_beacon(tomorrow, False)
        self.assertEqual(tomorrow.taps, [(188,805)])

    def test_interruption_after_quick_click_keeps_pending_even_if_board_returns(self):
        allies = quick_board(self.pin, assist=True)
        last = board()
        d = self.replay(allies, allies, last, stop_on=last)
        with self.assertRaises(InterruptedError):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(188,805)])
        again = self.replay(self.pending)
        run_beacon(again, False)
        self.assertEqual(again.taps, [(50,260)])

    def test_disabled_button_retires_batch_without_asserting_debit(self):
        d = self.replay(quick_board(self.pin, assist=True), quick_board(self.pin, assist=True),
                        quick_board(),quick_board())
        run_beacon(d,False)
        self.assertEqual(d.taps,[(188,805)])
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(),("closed",))

    def test_pending_assist_does_not_prevent_an_independent_mission(self):
        card = board(("go",54,250))
        after = board(("check",66,240))
        world = self.map.copy()
        d = self.replay(self.pending,card,card,world,world,self.map,after,self.reward,board())
        d.record("烽火台协助")
        d.reader.read.side_effect = lambda im,box,*a: "招抚流民等级21" if box[0]==94 else "60/200"
        with patch("game_packs.sgbh.tasks.beacon.beacon_missions.world_action",return_value=(237,302)):
            run_beacon(d,False)
        self.assertIn((237,302),d.taps)
        self.assertTrue(d.has_pending("烽火台协助"))
        self.assertFalse(d.has_pending("烽火台军情·招抚流民·21"))

    def test_delayed_marks_bulk_claim_and_fresh_board(self):
        button = ("claim_all", 323, 805)
        marked = board(button, ("check", 224, 195), ("check", 357, 217))
        d = self.replay(board(button), marked, marked, self.reward, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(323, 805), (238, 780)])

    def test_late_reward_when_opening_a_marker(self):
        d = self.replay(self.pending, self.reward, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (238, 780)])

    def test_zero_assists_still_claims_without_opening_new_markers(self):
        self.policy.beacon_max_assists = 0
        d = self.replay(board(self.pin, ("check", 224, 195)), self.reward, self.pending)
        run_beacon(d, False)
        self.assertEqual(d.taps, [(208, 215), (238, 780)])
        d.reader.read.assert_not_called()

    def test_assist_limit_still_allows_new_reward_and_prevents_second_assist(self):
        self.policy.beacon_max_assists = 1
        other = ("portrait_tip", 270, 370)
        d = self.replay(self.pending, self.detail, self.popup, self.popup, self.map,
                   board(other, ("check", 224, 195)), self.reward, board(other))
        d.reader.read.side_effect = ["100/200"] * 2 + ["95/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310), (32, 520),
                                  (208, 215), (238, 780), (270, 340)])
        self.assertEqual(d.count("烽火台协助"),1)

    def test_assist_allows_exact_reserve_and_stamina_above_regeneration_cap(self):
        self.policy.stamina_reserve = 60
        for text in ("65/200", "240/200"):
            with self.subTest(text=text):
                d = self.replay(self.pending, self.detail, self.popup, self.popup, board())
                after = f"{int(text.split('/')[0]) - 5}/200"
                d.reader.read.side_effect = [text, text, after, after]
                run_beacon(d, False)
                self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310)])

    def test_stamina_rechecks_malformed_but_not_conflicting_digits(self):
        from game_packs.sgbh.tasks.beacon.beacon import board_stamina
        reader = Mock()
        reader.read.side_effect = ["315/200", "3巧/200", "315/200"]
        self.assertEqual(board_stamina(reader, self.pending), 315)
        reader.read.side_effect = ["315/200", "310/200"]
        self.assertIsNone(board_stamina(reader, self.pending))
        reader.read.side_effect = ["110/200", "/200", "110/200"]
        self.assertEqual(board_stamina(reader, self.pending),110)
        reader.read.side_effect = ["110/200", "/200", "10/200"]
        self.assertIsNone(board_stamina(reader, self.pending))

    def test_insufficient_or_ambiguous_stamina_skips_go_but_claims_rewards(self):
        self.policy.stamina_reserve = 60
        for readings in (("64/200",)*2, ("65/200", "66/200"), ("6/20",)*2,
                         ("",)*2, ("-66/200",)*2, ("x66/200",)*2):
            with self.subTest(readings=readings):
                d = self.replay(self.pending, self.detail, board(("check", 224, 195)),
                           self.reward, board())
                d.reader.read.side_effect = readings
                run_beacon(d, False)
                self.assertEqual(d.taps, [(50, 260), (237, 70), (208, 215), (238, 780)])
                self.assertIn("体力", str(d.log.call_args_list))

    def test_missing_stamina_icon_never_navigates_to_assist(self):
        self.detail[:46, :44] = 0
        d = self.replay(self.pending, self.detail, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (237, 70)])

    def test_stale_stamina_after_one_assist_cannot_bypass_reserve(self):
        other = board(("portrait_tip", 270, 370))
        detail = board(("go", 271, 330), ("ally", 170, 620))
        d = self.replay(self.pending, self.detail, self.popup, self.popup, other, detail, board())
        d.reader.read.return_value = "55/200"
        run_beacon(d, False)
        self.assertEqual(d.taps.count((278, 310)), 1)
        self.assertNotIn((271, 330), d.taps)

    def test_preview_never_enters_claims_or_continues(self):
        for image in (self.map, board(self.pin, ("check", 224, 195)), self.reward):
            d = self.replay(image)
            run_beacon(d, True)
            self.assertEqual(d.taps, [])

    def test_missed_initial_entry_is_retried_once_on_same_map(self):
        d = self.replay(*([self.map] * 11), board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(32, 520)] * 2)
        d = self.replay(self.map)
        with self.assertRaisesRegex(Pause, "未确认进入烽火台"):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(32, 520)] * 2)

    def test_late_board_arrival_never_receives_the_retry(self):
        d = self.replay(*([self.map] * 10), board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(32, 520)])

    def test_small_tower_rounding_drift_allows_only_one_retry(self):
        moved = canvas(("tower",33,520),("tower_name",33,545))
        self.enterContext(patch('game_packs.sgbh.tasks.beacon.beacon.town_button',side_effect=lambda im: im is self.map or im is moved))
        d = self.replay(self.map,*([moved]*10),board())
        run_beacon(d,False)
        self.assertEqual(d.taps,[(32,520),(32,520)])

    def test_changed_map_entrance_or_overlay_cancels_retry(self):
        moved = canvas(("tower", 32, 570), ("tower_name", 32, 595))
        city = self.map.copy()
        overlay = self.map.copy()
        overlay[280:480,100:380] = 255
        with patch("game_packs.sgbh.tasks.beacon.beacon.town_button", side_effect=lambda im: im is not city), \
                patch("game_packs.sgbh.tasks.beacon.beacon.exit_city", side_effect=lambda im: (400,805) if im is city else None):
            for changed in (city, moved, overlay, self.reward):
                for count in (9, 10):
                    d = self.replay(*([self.map] * count), changed, self.map)
                    with self.assertRaises(Pause):
                        run_beacon(d, False)
                    self.assertEqual(d.taps, [(32, 520)])

    def test_stop_before_retry_prevents_second_tap(self):
        last = self.map.copy()
        d = self.replay(*([self.map] * 10), last, stop_on=last)
        with self.assertRaises(InterruptedError):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(32, 520)])

    def test_handoff_verifies_the_back_button_and_the_map(self):
        d = self.replay(board(), board(), self.map)
        leave_board(d)
        self.assertEqual(d.taps, [(66, 802)])
        for image, taps in [(self.map, []), (self.reward, []), (board(), [(66, 802)])]:
            d = self.replay(image)
            if image is self.map:
                leave_board(d)
            else:
                with self.assertRaises(Pause):
                    leave_board(d)
            self.assertEqual(d.taps, taps)

    def test_refresh_timer_excludes_offer_even_if_it_looks_like_a_task(self):
        image = board(("refresh", 191, 419), ("blue_tip", 300, 735))
        for preview in (True, False):
            d = self.replay(image)
            run_beacon(d, preview)
            self.assertEqual(d.taps, [])
            self.assertIn("等待下次刷新", str(d.log.call_args_list))

    def test_claim_all_first_relocating_after_each_continue(self):
        initial = board(self.pin, ("check", 224, 195), ("blue_tip", 208, 245),
                        ("check", 357, 217), ("purple_tip", 341, 267))
        moved = board(self.pin, ("check", 310, 280), ("purple_tip", 294, 330))
        other = board(("go", 50, 260))
        d = self.replay(self.map, initial, self.reward, moved, self.reward,
                   self.pending, other, self.pending)
        run_beacon(d, False)
        self.assertEqual(d.taps, [(32, 520), (208, 215), (238, 780), (294, 300),
                                  (238, 780), (50, 260), (237, 70)])

    def test_all_mission_titles_are_read_without_using_event_level_as_target(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        reader = Mock()
        for name in ("征伐流寇", "招抚流民", "讨平山贼", "集结营寨", "特等煤矿", "特等伐木场"):
            reader.read.return_value = name + "·等级21"
            self.assertEqual(m.detail(reader, self.pending), (name,21))
        reader.read.side_effect = lambda im, box, scale: "征伐流寇等级21" if scale == 2 else "征伐流寇《等级21"
        self.assertEqual(m.detail(reader, self.pending), ("征伐流寇", 21))
        reader.read.side_effect = None
        for bad in ("流寇等级10", "讨平山贼", "购买等级21", "征伐流寇等级21免费"):
            reader.read.return_value = bad
            self.assertIsNone(m.detail(reader, self.pending))

    def test_camp_tight_title_requires_two_matching_full_readings(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        reader = Mock()
        reads = {((94,620,186,33),4): "集结营寨等级22"}
        reader.read.side_effect = lambda im,box,s: reads.get((box,s),"集结苣寨等级22")
        self.assertIsNone(m.detail(reader,self.pending))
        reads[((93,616,187,37),6)] = "集结营寨等级22"
        self.assertEqual(m.detail(reader,self.pending),("集结营寨",22))
        for wrong in ("集结寨等级22","集结营寨等级23","讨平山贼等级22"):
            reads[((93,616,187,37),6)] = wrong
            self.assertIsNone(m.detail(reader,self.pending))

    def test_mission_level_dropped_last_digit_cannot_change_pending_key(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        reader = Mock()
        reads = {((94,619,255,37),3):"讨平山贼·等级2",
                 ((94,619,255,37),4):"讨平山贼等级22"}
        reader.read.side_effect = lambda im,box,s: reads.get((box,s),"")
        self.assertIsNone(m.detail(reader,self.pending))
        reads[((94,620,220,34),5)] = "讨平山贼等级22"
        self.assertEqual(m.detail(reader,self.pending),("讨平山贼",22))
        reads[((94,619,255,37),5)] = "讨平山贼等级23"
        self.assertIsNone(m.detail(reader,self.pending))
        reader.read.side_effect = lambda *a: "讨平山贼等级2"
        self.assertEqual(m.detail(reader,self.pending),("讨平山贼",2))

    def test_portal_title_fallback_requires_full_name_and_level(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        reader = Mock()
        for name, box, noise in (
            ("集结营寨", (94,620,220,34), "集营寨等级21"),
            ("特等农舍", (95,620,177,32), "特等农舍等级21'"),
        ):
            reader.read.side_effect = lambda im,b,s: name+"等级21" if b == box and s == 4 else noise
            self.assertEqual(m.detail(reader,self.pending), (name,21))
        reader.read.side_effect = None
        for bad in ("集营寨等级21", "特等农舍等级2羊", "特等农舍等级21'", "集结营寨等级0"):
            reader.read.return_value = bad
            self.assertIsNone(m.detail(reader,self.pending))

    def test_rescue_replay_exact_reserve_and_claim(self):
        card = board(("go",54,250))
        after = board(("check",66,240))
        world = self.map.copy()
        d = self.replay(self.pending,card,card,world,world,self.map,after,self.reward,board())
        def read(im,box,*args):
            if box[0] == 94:
                return "招抚流民等级21"
            return "50/200" if im is after else "60/200"
        d.reader.read.side_effect = read
        with patch("game_packs.sgbh.tasks.beacon.beacon_missions.world_action",return_value=(237,302)):
            run_beacon(d,False)
        self.assertEqual(d.taps,[(50,260),(54,250),(237,302),(32,520),(50,260),(238,780)])
        self.assertFalse(d.has_pending("烽火台军情·招抚流民·21"))

    def test_mission_unverified_debit_and_other_guards(self):
        card = board(("go",54,250))
        key = "烽火台军情·招抚流民·21"
        def read(im, box, *args):
            return "招抚流民等级21" if box[0]==94 else "60/200"
        d = self.replay(self.pending,card,card,self.map,self.map,self.map,board())
        d.reader.read.side_effect = read
        with patch("game_packs.sgbh.tasks.beacon.beacon_missions.world_action",return_value=(237,302)):
            run_beacon(d,False)
        self.assertTrue(d.has_pending(key))
        for reserve,enabled in ((50,True),(51,True),(50,False)):
            self.policy.stamina_reserve = reserve
            if not enabled:
                self.policy.beacon_missions = ()
            again = self.replay(self.pending,card,board())
            again.reader.read.side_effect = read
            run_beacon(again,False)
            self.assertEqual(again.taps,[(50,260),(237,70)])
            again.confirm(1)

    def test_world_controls_require_real_cost_idle_mine_and_victory(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        from game_packs.sgbh.tasks.report.quest import reference
        raid = reference("raid9").copy()
        reader = Mock()
        reader.read.return_value = "流寇等级10"
        with patch.object(m,"town_button",return_value=True),patch.object(m,"entrance",return_value=True):
            self.assertEqual(m.world_action(reader,raid,"征伐流寇"),(237,302))
            raid[305:325,236:272] = 0
            self.assertIsNone(m.world_action(reader,raid,"征伐流寇"))
            mine = self.map.copy()
            mine[279:316,167:308] = (222,158,45)
            fields = {168:"特等煤矿",85:"采集倍率",338:"无",287:"180000",190:"采集"}
            reader.read.side_effect = lambda im,box,*a: fields.get(box[0],"")
            self.assertEqual(m.world_action(reader,mine,"特等煤矿"),(237,297))
            self.assertIsNone(m.world_action(reader,mine,"特等铁矿"))
            fields[338] = "有人"
            self.assertIsNone(m.world_action(reader,mine,"特等煤矿"))
        form = reference("raid31").copy()
        fields = {295:"胜券在握",165:"出征10"}
        self.assertEqual(m.formation(reader,form,"征伐流寇"),(237,815))
        fields[165] = "出征15"
        self.assertIsNone(m.formation(reader,form,"征伐流寇"))
        fields[165] = "出征10"
        form[740:776,315:461] = 0
        self.assertIsNone(m.formation(reader,form,"征伐流寇"))

    def test_bandit_duel_hd_requires_both_controls_and_no_campaign_stage(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        d = Mock()
        d.last = canvas()
        d.arena_formation.return_value = False
        d.reader.read.side_effect = lambda im,box,s: "一键上阵" if box[0]==112 else ""
        with patch("game_packs.sgbh.tasks.events.poll_campaign.page",return_value=("配阵",(335,808),(65,807))) as page:
            self.assertEqual(m.duel_start(d),(335,808))
            d.reader.read.side_effect = lambda im,box,s: "一键上阵" if box[0]==112 else "第40-2关"
            self.assertIsNone(m.duel_start(d))
            d.reader.read.side_effect = lambda *args: ""
            self.assertIsNone(m.duel_start(d))
            page.return_value = ("关卡",(244,813),(65,804))
            d.reader.read.side_effect = lambda im,box,s: "一键上阵" if box[0]==112 else ""
            self.assertIsNone(m.duel_start(d))

    def test_bandit_card_to_duel_and_claim_without_power_read(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        card = board(("go",54,250))
        world = reference("raid9").copy()
        tile = world[281:323,170:305]
        tile[(tile[:,:,2]>120)&(tile[:,:,1]<100)] = (220,150,20)
        form = reference("daily/8")
        win = canvas()
        win[672:722,206:333] = (220,150,20)
        after = board(("check",66,240))
        d = self.replay(self.pending,card,card,canvas(),world,world,canvas(),form,form,
                        win,after,self.reward,board())
        d.refs[8] = form
        fields = {94:"讨平山贼等级21",169:"讨平山贼",201:"讨伐",221:"返回",120:"点击任意位置退出"}
        d.reader.read.side_effect = lambda im,box,*a: fields.get(box[0],"60/200")
        with patch.object(m,"town_button",return_value=True),patch.object(m,"entrance",side_effect=lambda im: im is world):
            self.assertEqual(m.world_action(d.reader,world,"讨平山贼"),(237,302))
            self.assertIsNone(m.world_action(d.reader,world,"招抚流民"))
            run_beacon(d,False)
        self.assertEqual(d.taps,[(50,260),(54,250),(237,302),(335,806),(270,696),(50,260),(238,780)])
        self.assertFalse(d.has_pending("烽火台军情·讨平山贼·21"))

    def test_load_fused_digits_need_two_consistent_numeric_reads(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        for second, expected in (("600141",600141),("600140",None),("60m41",None)):
            reader = Mock()
            reader.read.side_effect = ["60m41"] * 6 + ["600141",second]
            self.assertEqual(m._amount(reader,None,m.LOAD),expected)

    def test_mine_dispatch_direct_and_optional_precheck(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        card = board(("go",54,250))
        world = self.map.copy()
        world[279:316,167:308] = (222,158,45)
        form = reference("daily/33")
        fields = {94:"特等煤矿等级21",168:"特等煤矿",85:"采集倍率",338:"无",287:"180000",
                  190:"采集",151:"特等煤矿",5:"军队容量·1691/78400",34:"180092",180:"出征"}
        d = self.replay(self.map,self.pending,card,card,world,world,form,form,self.map,board())
        d.reader.read.side_effect = lambda im,box,*a: fields.get(box[0],"")
        with patch.object(m,"slots",side_effect=AssertionError), patch.object(m,"town_button",return_value=True), \
             patch.object(m.Missions,"check_slot",side_effect=AssertionError):
            run_beacon(d,False)
        self.assertEqual(d.taps,[(32,520),(50,260),(54,250),(237,297),(237,815),(32,520)])
        self.assertTrue(d.has_pending("烽火台军情·特等煤矿·21"))
        self.assertIn("继续检查其他标记",str(d.log.call_args_list))
        d.frames = iter([board(("check",66,240))])
        m.reconcile_pins(d, [(50,260)])
        self.assertFalse(d.has_pending("烽火台军情·特等煤矿·21"))
        self.policy.beacon_queue_precheck = True
        d = self.replay(self.map,self.pending,card,card,world,world,form,form,self.map,board())
        d.reader.read.side_effect = lambda im,box,*a: fields.get(box[0],"")
        with patch.object(m,"slots",side_effect=[(1,3),(2,3)]),patch.object(m,"town_button",return_value=True):
            run_beacon(d,False)
        self.assertEqual(d.taps,[(32,520),(50,260),(54,250),(237,297),(237,815),(32,520)])
        self.assertFalse(d.has_pending("烽火台军情·特等煤矿·21"))
        full = self.replay(self.map,self.pending,card,self.pending)
        full.reader.read.side_effect = d.reader.read.side_effect
        with patch.object(m,"slots",return_value=(3,3)):
            run_beacon(full,False)
        self.assertNotIn((54,250),full.taps)

    def test_direct_rogue_closes_full_queue_after_dispatch_without_retry(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        card = board(("go",54,250))
        offer = canvas()
        d = self.replay(card,card,self.map,offer,offer,self.map)
        d.frame()
        d.set_execution(True)
        def send(driver, name, key, point):
            entry = driver.record(key)
            driver.tap(237,815,3)
            return entry
        with patch.object(m,"detail",return_value=("征伐流寇",22)), \
             patch.object(m,"board_stamina",return_value=100), \
             patch.object(m,"_world",side_effect=send), \
             patch.object(m,"queue_offer_close",return_value=(430,250)), \
             patch.object(m,"slots",side_effect=AssertionError), \
             patch.object(m.Missions,"check_slot",side_effect=AssertionError), \
             patch.object(m,"_return",return_value=None):
            missions = m.Missions(d,self.policy)
            self.assertEqual(missions.try_pin(d,(50,260),100),100)
        self.assertEqual(d.taps,[(54,250),(237,815),(430,250)])
        self.assertIn("征伐流寇 点击出征后游戏提示队列已满",str(d.log.call_args_list))
        self.assertEqual(missions.sent,0)
        self.assertFalse(d.has_pending("烽火台军情·征伐流寇·22"))

    def test_idle_glyph_does_not_accept_blank_or_another_collectors_name(self):
        from game_packs.sgbh.tasks.beacon.beacon_missions import _mine_idle
        reader = Mock()
        reader.read.side_effect = lambda im,box,*a: "采集者" if box[0]==90 else ""
        im = canvas()
        im[175:206,172:388] = 245
        im[180:202,362:383] = sample("mine_idle")
        self.assertTrue(_mine_idle(reader, im))
        im[185:197,345:359] = 80
        self.assertFalse(_mine_idle(reader, im))
        im[177:205,172:388] = 245
        self.assertFalse(_mine_idle(reader, im))

    def test_mine_load_recovers_fused_digits_but_rejects_conflicts(self):
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        reader = Mock()
        reader.read.side_effect = ["480102","48m02","480102"]
        self.assertEqual(m._amount(reader,None,m.LOAD),480102)
        reader.read.side_effect = ["480102","48m02","48012"]
        self.assertIsNone(m._amount(reader,None,m.LOAD))
        for extra, expected in (("480102",480102), ("48012",None), ("48m02",None)):
            reader.read.side_effect = lambda im,box,scale: (
                extra if box[0] == 32 else "480102" if scale == 4 else "48m02")
            self.assertEqual(m._amount(reader,None,m.LOAD),expected)

    def test_mine_cargo_separate_from_troop_count(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.beacon import beacon_missions as m
        form = reference("daily/33")
        reader = Mock()
        fields = {151:"特等煤矿",5:"军队容量:1691/78400",180:"出征"}
        reader.read.side_effect = lambda im,box,*a: fields.get(box[0],"")
        for value in ("", "0", "1691/78400", "179999", "180000", "180092"):
            fields[34] = value
            self.assertEqual(m.formation(reader,form,"特等煤矿",180000),
                             (237,815) if value in ("180000","180092") else None)
        self.assertIsNone(m.formation(reader,form,"特等煤矿",None))
        fields[5] = "军队容量:0/78400"
        self.assertIsNone(m.formation(reader,form,"特等煤矿",180000))

    def test_delayed_offline_claim_after_clicking_tower(self):
        from game_packs.sgbh.tasks.report.quest import control, reference
        offline = reference("raidwelcome")
        d = self.replay(self.map,offline,offline,self.map,self.map,board())
        with patch("game_packs.sgbh.tasks.beacon.beacon.welcome",side_effect=lambda im: im is offline):
            run_beacon(d,False)
        self.assertEqual(d.taps,[(32,520),control(offline,"欢迎"),(32,520)])

    def test_unknown_card_never_taps_go(self):
        for card in (board(("go", 54, 250)), board(("ally", 170, 620))):
            d = self.replay(self.pending, card, self.pending)
            run_beacon(d, False)
            self.assertNotIn((54, 250), d.taps)
            self.assertIn((50, 260), d.taps)

    def test_board_loads_before_markers_and_level(self):
        d = self.replay(board(), board(), board(), self.pending, board(("go",54,250)), board())
        run_beacon(d,False)
        self.assertEqual(d.taps,[(50,260),(237,70)])

    def test_reward_animation_temporarily_hides_last_ally(self):
        d = self.replay(board(("check", 224, 195)), self.reward, board(), self.pending,
                   self.detail, self.popup, self.popup, self.map, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(208, 215), (238, 780), (50, 260), (54, 250),
                                  (278, 310), (32, 520)])

    def test_open_detail_at_start_does_not_hide_pending_rewards(self):
        d = self.replay(self.detail, board(("check", 224, 195)), self.reward, board())
        run_beacon(d, False)
        self.assertEqual(d.taps, [(237, 70), (208, 215), (238, 780)])

    def test_go_button_must_be_at_selected_marker(self):
        d = self.replay(self.pending, board(("go", 245, 300), ("ally", 170, 620)))
        with self.assertRaisesRegex(Pause, "前往"):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260)])

    def test_stuck_reward_does_not_repeat_claim_or_continue(self):
        marked = board(("check", 224, 195))
        for frames, expected in (
            ((marked,), [(208, 215)]),
            ((marked, self.reward, marked), [(208, 215), (238, 780)]),
        ):
            d = self.replay(*frames)
            with self.assertRaises(Pause):
                run_beacon(d, False)
            self.assertEqual(d.taps, expected)

    def test_assist_only_green_then_reenter_and_claim_new_check(self):
        d = self.replay(self.pending, self.detail, self.popup, self.popup, self.map,
                   board(("check", 224, 195)), self.reward, board())
        d.reader.read.side_effect = ["100/200"] * 2 + ["95/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310), (32, 520),
                                  (208, 215), (238, 780)])

    def test_assist_reward_then_next_ally_without_repeating_previous_pin(self):
        following = board(self.pin, ("portrait_tip", 270, 370))
        detail = board(("go", 271, 330), ("ally", 170, 620))
        d = self.replay(self.pending, self.detail, self.popup, self.popup, self.reward, self.map,
                   following, detail, self.popup, self.popup, following)
        d.reader.read.side_effect = ["100/200"] * 2 + ["95/200"] * 4 + ["90/200"] * 2
        run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310), (238, 780), (32, 520),
                                  (270, 340), (271, 330), (278, 310)])

    def test_red_or_changed_second_frame_never_spends(self):
        shifted = canvas(("aid_buttons", 270, 350))
        for pair in ((self.red,), (self.popup, self.red), (self.popup, shifted)):
            d = self.replay(self.pending, self.detail, *pair)
            with self.assertRaisesRegex(Pause, "体力"):
                run_beacon(d, False)
            self.assertEqual(d.taps, [(50, 260), (54, 250)])

    def test_disappeared_ally_action_only_reenters_from_stable_map(self):
        mark = board(("check",224,195))
        d = self.replay(self.pending,self.detail,self.popup,self.map,self.map,
                        mark,self.reward,board())
        run_beacon(d,False)
        self.assertEqual(d.taps,[(50,260),(54,250),(32,520),(208,215),(238,780)])
        self.assertEqual(d.count("烽火台协助"),0)
        self.assertIn("本轮领取 1 项，已点击协助 0 次",str(d.log.call_args_list))
        d = self.replay(self.pending,self.detail,self.popup,self.map,self.red)
        with self.assertRaisesRegex(Pause,"体力"):
            run_beacon(d,False)
        self.assertEqual(d.taps,[(50,260),(54,250)])

    def test_stalled_assist_is_never_submitted_twice(self):
        d = self.replay(self.pending, self.detail, self.popup)
        with self.assertRaisesRegex(Pause, "不重复"):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310)])
        again = self.replay(quick_board(self.pin, assist=True))
        run_beacon(again, False)
        self.assertEqual(again.taps, [(50,260)])

    def test_post_assist_navigation_keeps_single_tap(self):
        d = self.replay(self.pending, self.detail, self.popup, self.popup, self.map)
        with self.assertRaisesRegex(Pause, "未确认进入烽火台"):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250), (278, 310), (32, 520)])

    def test_stop_between_fresh_check_and_tap(self):
        last = self.popup.copy()
        d = self.replay(self.pending, self.detail, self.popup, last, stop_on=last)
        with self.assertRaises(InterruptedError):
            run_beacon(d, False)
        self.assertEqual(d.taps, [(50, 260), (54, 250)])
        self.assertEqual(d.count("烽火台协助"), 0)
