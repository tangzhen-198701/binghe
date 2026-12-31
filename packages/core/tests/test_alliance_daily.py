"""Offline replay of the daily alliance pages. Never connect to an account."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.alliance import alliance_daily as a
from game_packs.sgbh.tasks.daily.daily import Daily
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from test_beacon import canvas
from game_packs.sgbh.tasks.report.quest import reference


def screen(*icons):
    im = canvas(*[("allytask_" + name, x, y) for name, x, y in icons], ("back", 64, 809))
    im[(im == 0).all(axis=2)] = (60, 95, 152)
    return im


class AllianceGuideTests(unittest.TestCase):
    def test_guide_ring_requires_globe_and_caption(self):
        im = menu()
        im[492:533,285:307] = 255
        im[492:533,342:399] = 255
        self.assertEqual(a.menu_button(im,"tech"),(326,512))
        im[492:533,307:342] = 255
        self.assertIsNone(a.menu_button(im,"tech"))


def mark(im, x, y):
    cv2.circle(im, (x, y), 8, (0, 0, 224), -1)
    im[y-4:y+4, x:x+2] = 255


def menu(badges=True):
    im = screen(("home", 236, 24), ("war", 105, 376), ("gift", 106, 444),
                ("help", 327, 374), ("tech", 326, 512))
    if badges:
        mark(im, 227, 418)
        mark(im, 443, 348)
    return im


def rally_panel(on):
    im = screen(("auto_title", 237, 113), ("cross", 439, 112),
                ("start", 321, 691), ("stop", 131, 693))
    im[675:709, 226:274] = (220, 149, 14)
    im[677:707, 74:101] = (10, 31, 193) if on else (95, 95, 95)
    return im


def disk(im, x, y, gray=False):
    cv2.circle(im, (x, y), 46, (180, 180, 180) if gray else (30, 135, 233), -1)
    cv2.circle(im, (x, y), 46, (5, 50, 75), 2)


def tech_panel(n=2, blue=True, offset=0):
    im = screen(("cross", 439, 33+offset), ("bonus", 239, 410+offset), ("like", 48, 79+offset),
                ("count", 320, 559+offset), ("donate", 349, 592+offset), ("wood", 322, 614+offset))
    im[581+offset:620+offset, 253:297] = (221, 150, 16) if blue else (97, 97, 97)
    im[575+offset:630+offset, 20:230] = (0, 195, 255)
    im[0, 0, 0] = n
    return im


def neighbor_panel(n, blue=True):
    im = tech_panel(n, blue)
    im[45:116, 10:105] = 0
    return im


def presents(active, marks, buttons=True):
    im = screen(("gift_page", 237, 24), ("key", 136, 101))
    x = (26, 244)[active]
    im[202:225, x:x+27] = 150
    for i in marks:
        mark(im, (227, 445)[i], 195)
    if buttons:
        im[348:385, 349:445] = (20, 195, 60)
        im[696:744, 136:340] = (212, 153, 20)
    return im


def read(im, box, scale):
    x, y, w, h = box
    if x == 340:
        return f"{im[0,0,0]}/20"
    return {18: "持续时间:未开启", 328: "1300", 348: "领取", 135: "一键领取"}.get(x, "")


class Alliance(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        reader = Mock()
        reader.read.side_effect = read
        self.d = Daily(Mock(mode="background"), reader, Path(td.name), log=Mock())
        self.addCleanup(self.d.db.close)
        self.d.frame = lambda delay=0: self.d.last
        self.clicks = []
        self.war = screen(("war_page", 237, 24), ("auto", 395, 671))
        self.tech = screen(("tech_page", 237, 24), ("book", 59, 82))
        disk(self.tech, 386, 381)
        self.center, = a.highlighted_nodes(self.tech)
        self.assertLessEqual(max(abs(self.center[0]-386), abs(self.center[1]-381)), 4)

    def replay(self, first, *after):
        self.d.last = first
        frames = iter(after)
        def tap(x, y, *args):
            self.clicks.append((x, y))
            self.d.last = next(frames)
            return self.d.last
        self.d.tap = tap

    def top_gift(self, numbered=True):
        im = presents(0, [], buttons=False)
        im[84:99, 29:95] = (40, 192, 250)
        im[103:131, 30:95] = (10, 30, 200)
        if numbered:
            mark(im, 102, 81)
        return im

    def test_top_gift_is_independent_of_daily_limit_and_tab_counts(self):
        reward = canvas(("rewards", 238, 170), ("continue", 238, 803))
        self.replay(self.top_gift(), reward, self.top_gift(False))
        a.gifts(self.d)
        self.assertEqual(self.clicks, [(64, 110), (238, 803)])

    def test_top_gift_requires_number_chest_and_stable_page(self):
        dot = self.top_gift(False)
        cv2.circle(dot, (102, 81), 8, (0, 0, 224), -1)
        missing = self.top_gift()
        missing[103:131, 30:95] = 0
        for first in (dot, missing, self.top_gift(False), menu()):
            self.replay(first)
            a.gifts(self.d)
        self.replay(self.top_gift())
        self.d.frame = lambda delay=0: self.top_gift(False)
        a.gifts(self.d)
        self.assertEqual(self.clicks, [])

    def test_top_gift_disabled_or_unverified_does_not_repeat(self):
        self.replay(self.top_gift())
        with rule_session(replace(current_rules(), alliance_top_chest=False)):
            a.gifts(self.d)
        self.assertEqual(self.clicks, [])
        for after in (self.top_gift(), screen(("cross", 440, 210))):
            self.clicks.clear()
            self.replay(self.top_gift(), after)
            a.gifts(self.d)
            self.assertEqual(self.clicks, [(64, 110)])

    def test_gift_page_without_static_key_prioritizes_green_batch(self):
        im = screen(("gift_page",238,24),("gift_tab",121,215))
        self.assertTrue(a.page(im,"gift"))
        im[724:754,190:286] = a.game_sample("allytask_gift_batch")
        reader = Mock()
        reader.read.return_value = ""
        self.assertIsNone(a.claim_point(reader,im))
        im[724:754,144:177] = (13,190,60)
        self.assertEqual(a.claim_point(reader,im),(238,739))

    def test_delayed_gift_overlay_before_return_to_menu(self):
        result = canvas(("rewards",238,130),("continue",238,803))
        self.replay(result,presents(0,[],False),menu())
        a.return_to_menu(self.d,"gift")
        self.assertEqual(self.clicks,[(238,803),(64,809)])

    def test_retry_only_if_alliance_entry_still_visible(self):
        home = canvas()
        self.replay(home, home, menu(False), home)
        self.enterContext(patch.object(a, "rally_due", return_value=False))
        with patch.object(a, "queue_map", side_effect=lambda im: im is home), \
                patch.object(a, "_find", return_value=(288, 825)), patch.object(a, "daily_entry"):
            a.run_alliance(self.d, False, ["支援同盟互助"])
        self.assertEqual(self.clicks, [(288,825), (288,825), (64,809)])

    def test_guide_can_shift_bottom_entry_a_few_pixels(self):
        self.replay(canvas())
        with patch.object(a, "alliance_entrance", side_effect=[
                (288,827),(291,824), (288,827),(292,827), (288,827),None]):
            self.assertEqual(a.stable_entrance(self.d), (291,824))
            self.assertIsNone(a.stable_entrance(self.d))
            self.assertIsNone(a.stable_entrance(self.d))

    def test_report_map_opens_bottom_alliance_then_tech_only(self):
        home = reference("daily/21").copy()
        hand = a.sample("home_hand")
        h, w = hand.shape[:2]
        home[735:735+h, 270:270+w] = hand
        self.replay(home, menu(), self.tech, tech_panel(0), self.tech, menu(), home)
        a.report_donation(self.d)
        self.assertEqual(self.clicks, [(288, 827), (326, 512), self.center,
                                       (439, 33), (64, 809), (64, 809)])

    def test_tree_not_ready_is_a_missed_visit(self):
        home = reference("daily/21")
        self.replay(self.tech,menu(),home)
        with patch.object(a,"settled_tree",return_value=None):
            self.assertFalse(a.report_donation(self.d))
        self.assertTrue(self.d.donation_not_started)
        self.assertEqual(self.clicks,[(64,809),(64,809)])

    def test_guide_covers_right_half_of_alliance_and_tech_labels(self):
        home = reference("daily/21").copy()
        home[789:845, 289:327] = (130, 205, 255)
        guided = menu()
        guided[492:533, 325:397] = (130, 205, 255)
        self.assertEqual(a.alliance_entrance(home), (288,827))
        self.assertEqual(a.menu(guided), (326,512))
        guided[492:533, 253:320] = 0
        self.assertFalse(a.menu(guided))

    def test_report_map_requires_stable_entry_and_never_repeats(self):
        home = reference("daily/21")
        drawer = reference("daily/22")
        self.replay(drawer)
        a.report_donation(self.d)
        self.replay(home)
        with rule_session(replace(current_rules(), report_alliance_map_entry=False)):
            a.report_donation(self.d)
        def frame(delay=0):
            if delay == .25:
                self.d.last = drawer
            return self.d.last
        with patch.object(self.d, "frame", frame):
            a.report_donation(self.d)
        self.assertEqual(self.clicks, [])
        self.replay(home, home)
        self.assertFalse(a.report_donation(self.d))
        self.assertEqual(self.clicks, [(288, 827)])

    def test_report_auto_transition_donates_to_zero_and_returns(self):
        home = canvas()
        self.replay(menu(), tech_panel(2), tech_panel(1), tech_panel(0, False),
                    self.tech, menu(), home)
        def frame(delay=0):
            if delay == .55 and not self.clicks:
                self.d.last = self.tech
            return self.d.last
        self.d.frame = frame
        with patch.object(a, "queue_map", side_effect=lambda im: im is home):
            a.report_donation(self.d)
        self.assertIs(self.d.last, home)
        self.assertEqual(self.clicks, [self.center, (349, 601), (349, 601),
                                      (439, 33), (64, 809), (64, 809)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_report_stalled_at_menu_and_blank_cost_first_read(self):
        home = canvas()
        self.replay(menu(), self.tech, tech_panel(1), tech_panel(0, False), self.tech, menu(), home)
        self.d.reader.read.side_effect = lambda im, box, s: (
            "" if box[0] == 328 and s == 3 else read(im, box, s))
        with patch.object(a, "queue_map", side_effect=lambda im: im is home):
            a.report_donation(self.d)
        self.assertEqual(self.clicks, [(326, 512), self.center, (349, 601),
                                      (439, 33), (64, 809), (64, 809)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_report_zero_skips_both_currency_and_resource_buttons(self):
        home = canvas()
        self.replay(self.tech, tech_panel(0), self.tech, menu(), home)
        with patch.object(a, "queue_map", side_effect=lambda im: im is home):
            a.report_donation(self.d)
        self.assertEqual(self.clicks, [self.center, (439, 33), (64, 809), (64, 809)])

    def test_full_round_with_two_tabs_and_zero_remaining(self):
        help_page = screen(("help_page", 237, 24), ("help_all", 238, 729))
        help_page[713:745, 151:179] = (13, 190, 60)
        home = canvas()
        self.replay(home, menu(), self.war, rally_panel(False), rally_panel(True), self.war, menu(),
                    presents(1, [0, 1]), presents(0, [0, 1]), presents(0, [1]), presents(1, [1]),
                    presents(1, []), menu(), help_page, help_page, menu(), self.tech,
                    tech_panel(2), tech_panel(1), tech_panel(0, False), self.tech, menu(), home)
        with patch.object(a, "queue_map", side_effect=lambda im: im is home), \
                patch.object(a, "_find", return_value=(288, 825)), patch.object(a, "daily_entry"):
            a.run_alliance(self.d, False, a.ALLIANCE_OPTIONS)
        self.assertIs(self.d.last, home)
        self.assertEqual(self.clicks, [(288, 825), (105, 376), (395, 671), (320, 692), (439, 112),
                         (64, 809), (106, 444), (126, 215), (238, 720), (347, 215), (238, 720),
                         (64, 809), (327, 374), (238, 729), (64, 809), (326, 512), self.center,
                         (349, 601), (349, 601), (439, 33), (64, 809), (64, 809)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_red_stop_even_if_start_is_blue_no_badge_no_gift_or_help(self):
        home = canvas()
        self.replay(menu(False), self.war, rally_panel(True), rally_panel(False), self.war, menu(False), home)
        with patch.object(a, "queue_map", return_value=True), patch.object(a, "daily_entry"):
            a.run_alliance(self.d, False, ("领取同盟礼物", "支援同盟互助"))
        self.assertEqual(self.clicks, [(105, 376), (395, 671), (130, 692), (439, 112), (64, 809), (64, 809)])

    def test_no_repeat_when_already_in_requested_state_or_unclear(self):
        for state in (True, False):
            self.replay(self.war, rally_panel(state))
            a.rally(self.d, state)
        im = rally_panel(False)
        im[677:707, 74:101] = 0
        self.replay(self.war, im)
        a.rally(self.d, True)
        self.assertEqual(self.clicks, [(395, 671)]*3)

    def test_rally_skip_is_eight_hours_and_stop_overrides(self):
        with patch("game_packs.sgbh.tasks.alliance.alliance_daily.time.time",return_value=1000) as clock:
            self.assertTrue(a.rally_due(self.d, True))
            with patch("game_packs.sgbh.tasks.alliance.alliance_daily.rally",return_value=None):
                a.sync_rally(self.d, True)
            self.assertTrue(a.rally_due(self.d, True))
            with patch("game_packs.sgbh.tasks.alliance.alliance_daily.rally",return_value=True):
                a.sync_rally(self.d, True)
            clock.return_value = 1000+8*3600-1
            a.run_alliance(self.d, False, ["自动同盟战争"])
            self.d.reader.check_available.assert_not_called()
            clock.return_value += 1
            self.assertTrue(a.rally_due(self.d, True))
            clock.return_value -= 10
            self.assertTrue(a.rally_due(self.d, False))
            self.assertTrue(a.rally_due(self.d, True))

    def test_preview_does_not_touch_game(self):
        self.replay(None)
        a.run_alliance(self.d, True, ())
        self.assertFalse(self.clicks)
        self.d.browser.request.assert_not_called()

    def test_scroll_single_claim_and_stale_page_does_not_replay(self):
        im = presents(1, [1])
        im[696:744] = 0
        self.replay(presents(1, [1], False), im)
        self.d.browser.request.side_effect = lambda cmd: setattr(self.d, "last", im)
        a.gifts(self.d)
        self.d.browser.request.assert_called_once_with("scrollQuest")
        self.assertEqual(self.clicks, [(397, 366)])
        self.d.reader.read.side_effect = None
        for label in ("前往", "已领取", "获取", "购买"):
            self.d.reader.read.return_value = label
            self.assertIsNone(a.claim_point(self.d.reader, presents(1, [1])))

    def test_donation_never_taps_unknown_gray_or_zero(self):
        no_resource = tech_panel()
        no_resource[600:629, 288:347] = 0
        for im in (no_resource, tech_panel(0), tech_panel(3, False), tech_panel(21)):
            self.replay(im)
            a.donate(self.d, 20)
        self.assertFalse(self.clicks)

    def test_rescan_misread_counter_above_blue_button(self):
        self.d.reader.read.side_effect = lambda im, box, s: (
            "19/20" if box[0] == 334 else "四/20")
        self.assertEqual(a.donation_counts(self.d.reader, tech_panel(19)), (19,20))

    def test_pending_donation_total_change_must_not_unlock_next_click(self):
        self.replay(tech_panel(3),tech_panel(3))
        a.donate(self.d,1)
        self.assertTrue(self.d.has_pending("同盟科技捐助"))
        self.d.reader.read.side_effect = lambda im, box, s: (
            "2/8" if box[0] == 340 else read(im,box,s))
        self.replay(tech_panel(2),tech_panel(2))
        a.donate(self.d,1)
        self.assertEqual(len(self.clicks),1)
        self.assertIn("2/8",str(self.d.log.call_args_list))

    def test_shifted_dialog_limit_and_pending_guard(self):
        self.replay(tech_panel(5, offset=85), tech_panel(4, offset=85))
        a.donate(self.d, 1)
        self.assertEqual(self.clicks, [(349, 686)])
        self.replay(tech_panel(4), tech_panel(4))
        a.donate(self.d, 20)
        a.donate(self.d, 20)
        self.assertTrue(self.d.has_pending("同盟科技捐助"))
        self.assertEqual(len(self.clicks), 2)
        self.replay(tech_panel(3), tech_panel(2))
        a.donate(self.d, 1)
        self.assertFalse(self.d.has_pending("同盟科技捐助"))
        self.assertEqual(len(self.clicks), 3)

    def test_rejected_donation_and_recovery_from_popup(self):
        self.replay(tech_panel(), tech_panel(), self.tech, menu(), canvas())
        self.d.reader.read.side_effect = lambda im, box, s: (
            "捐助次数不足" if box[0] == 30 else read(im, box, s))
        a.donate(self.d, 20)
        self.assertFalse(self.d.has_pending("同盟科技捐助"))
        with patch.object(a, "queue_map", return_value=True):
            self.assertTrue(a.leave_alliance(self.d))
        self.assertEqual(self.clicks, [(349, 601), (439, 33), (64, 809), (64, 809)])

    def test_drag_reveals_earlier_row_without_reopening_overlap(self):
        first = screen(("tech_page", 237, 24), ("book", 59, 82))
        disk(first, 83, 209)
        second = first.copy()
        second[416:708] = first[116:408]
        second[116:416] = (60, 95, 152)
        disk(second, 392, 313)
        self.replay(first, screen(("cross", 439, 214)), first, tech_panel(0))
        def drag(*args, **kwargs):
            self.d.last = second
        self.d.browser.request.side_effect = drag
        a.technology(self.d)
        self.d.browser.request.assert_called_once_with("scrollDaily", direction="down")
        self.assertEqual(self.clicks, [a.highlighted_nodes(first)[0], (439,214),
                                       a.highlighted_nodes(second)[1]])

    def test_help_requires_same_page_and_inactive_button_after_tap(self):
        active = screen(("help_page",237,24),("help_all",238,729))
        active[713:745,151:179] = (13,190,60)
        for after,verified in [(active,False),(canvas(),False),(screen(("help_page",237,24)),True)]:
            self.replay(active,after)
            self.d.report = Mock()
            a.help_all(self.d)
            self.assertEqual("已核实全部帮助" in str(self.d.report.call_args_list),verified)

    def test_tree_animation_cannot_move_or_cover_target(self):
        first = np.zeros_like(self.tech)
        second = first.copy()
        second[200:250,50:100] = 255
        with patch.object(a,"highlighted_nodes",return_value=[(250,400)]):
            self.assertTrue(a.same_tree(first,second))
            second[390:410,240:260] = 255
            self.assertFalse(a.same_tree(first,second))

    def test_unchanged_scroll_stops_and_unstable_tree_never_taps(self):
        blank = screen(("tech_page", 237, 24), ("book", 59, 82))
        self.replay(blank)
        a.technology(self.d)
        self.d.browser.request.assert_called_once()
        def moving(delay):
            self.d.last = self.tech if self.d.last is blank else blank
            return self.d.last
        self.d.frame = moving
        a.technology(self.d)
        self.assertFalse(self.clicks)
        self.d.browser.request.assert_called_once()

    def test_tree_order_ignores_like_and_gray(self):
        for x, y in [(391,197), (83,385), (82,197)]:
            disk(self.tech, x, y)
        disk(self.tech, 237, 593, gray=True)
        self.tech[332:368, 42:78] = screen(("like", 60, 350))[332:368, 42:78]
        points = a.highlighted_nodes(self.tech)
        self.assertEqual(len(points), 4)
        for point, expected in zip(points, [(386,381), (83,385), (391,197), (82,197)]):
            self.assertLessEqual(max(abs(x-y) for x, y in zip(point, expected)), 4)

    def test_recommended_node_precedes_other_highlighted_nodes(self):
        disk(self.tech,83,385)
        self.tech[332:368,42:78] = screen(("like",60,350))[332:368,42:78]
        self.replay(self.tech)
        point = a.recommended_node(self.tech)
        self.assertIsNotNone(point)
        self.assertLessEqual(max(abs(x-y) for x,y in zip(point,(83,385))),4)
        with patch.object(a,"inspect_node",return_value=False) as inspect:
            a.technology(self.d)
        inspect.assert_called_once_with(self.d,point)

    def test_buttonless_then_donate_on_right_and_leave(self):
        empty = screen(("cross", 439, 214))
        self.d.reader.read.side_effect = lambda im, box, scale: (
            "捐助奖励增加20%前往" if box[0] == 15 else read(im, box, scale))
        self.replay(self.tech, empty, self.tech, empty, self.tech, neighbor_panel(3),
                    neighbor_panel(2), neighbor_panel(1), neighbor_panel(0, False), self.tech, menu())
        with patch.object(a, "highlighted_nodes", return_value=[(386,381), (83,381), (392,197)]):
            a.technology(self.d)
            a.return_to_menu(self.d, "tech")
        self.assertEqual(self.clicks, [(386,381), (439,214), (83,381), (439,214), (392,197),
                                      (349,601), (349,601), (349,601), (439,33), (64,809)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_no_search_when_disabled_or_tech_unavailable(self):
        with rule_session(replace(current_rules(), alliance_donation_limit=0)):
            self.replay(self.tech)
            a.technology(self.d)
        for panel in (tech_panel(0), tech_panel(2, False), tech_panel(21)):
            self.replay(self.tech, panel, self.tech, menu())
            a.technology(self.d)
            a.return_to_menu(self.d, "tech")
        self.d.browser.request.assert_not_called()
        self.assertEqual(self.clicks, [self.center, (439,33), (64,809)]*3)

    def test_shortage_on_neighbor_closes_both_layers_then_leaves(self):
        more = canvas(("poll_more", 238, 92), ("allytask_cross", 438, 92))
        self.replay(self.tech, screen(("cross", 439, 121)), self.tech, neighbor_panel(3),
                    more, neighbor_panel(3), self.tech, menu())
        with patch.object(a, "highlighted_nodes", return_value=[(386,381), (392,197)]):
            a.technology(self.d)
            a.return_to_menu(self.d, "tech")
        self.assertEqual(self.clicks, [(386,381), (439,121), (392,197), (349,601),
                                      (438,92), (439,33), (64,809)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_dynamic_total_and_inconsistent_counter_protection(self):
        self.d.reader.read.side_effect = lambda im, box, s: (
            f"{im[0,0,0]}/8" if box[0] == 340 else read(im, box, s))
        self.replay(tech_panel(2), tech_panel(1), tech_panel(0, False))
        a.donate(self.d, 20)
        self.assertEqual(self.clicks, [(349,601)]*2)
        for bad in ("0/0", "9/8", "1/8次", "1/", "无限", "1/100"):
            self.d.reader.read.return_value = bad
            self.d.reader.read.side_effect = None
            self.assertIsNone(a.donation_counts(self.d.reader, tech_panel()))

    def test_small_counter_recovery_never_overrides_a_conflicting_read(self):
        import numpy as np
        class SmallFrame(np.ndarray):
            pass
        im = tech_panel(offset=79).view(SmallFrame)
        im.source_pixels = cv2.resize(im, (280,496))
        reader = Mock()
        for first, expected in (("8/20",(8,20)), ("9/20",None), ("80",(8,20))):
            reader.read.side_effect = [first,"80","80","80","80","80","8/20","8/20","20"]
            self.assertEqual(a.donation_counts(reader,im), expected)
            self.assertEqual(reader.read.call_args.args[-1],205)

    def test_price_requires_two_clean_readings_without_conflict(self):
        panel = neighbor_panel(3)
        for readings, expected in [(("1200》", "1200", "1200"), ("木材", 1200, 349, 601)),
                                   (("120", "1200", "1200"), None),
                                   (("1200》", "", "1200"), None)]:
            self.d.reader.read.side_effect = lambda im, box, scale: readings[scale-3]
            self.assertEqual(a.normal_offer(self.d.reader, panel), expected)

    def test_neighbor_rejects_unverified_resource_and_left_button(self):
        no_cost = neighbor_panel(3)
        no_cost[600:629, 288:347] = 0
        left_only = neighbor_panel(3)
        left_only[570:634, 245:462] = 0
        for panel in (no_cost, left_only, neighbor_panel(1, False)):
            self.replay(panel)
            a.donate(self.d, 20)
        self.assertFalse(self.clicks)

    def test_neighbor_without_bonus_and_shifted_counter(self):
        panels = [neighbor_panel(n) for n in (1, 0)]
        for im in panels:
            im[385:450] = 0
            im[505:610] = im[540:645].copy()
            im[610:645] = 0
        self.replay(*panels)
        a.donate(self.d, 20)
        self.assertEqual(self.clicks, [(349,566)])
        self.assertFalse(self.d.has_pending("同盟科技捐助"))

    def test_missing_count_label_uses_right_button_and_still_checks_digits(self):
        panels = [tech_panel(n, n != 0, 77) for n in (1, 0)]
        for im in panels:
            im[454:520] = 0
            im[612:653, 270:340] = 0
            self.assertIsNone(a.icon(im, "count", (264, 430, 353, 691)))
        gray = cv2.cvtColor(panels[1][647:688, 307:394], cv2.COLOR_BGR2GRAY)
        panels[1][647:688, 307:394] = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        self.assertEqual(a.donation_counts(self.d.reader, panels[1]), (0, 20))
        self.assertIsNone(a.normal_offer(self.d.reader, panels[1]))
        self.replay(self.tech, *panels, self.tech, menu())
        a.technology(self.d)
        a.return_to_menu(self.d, "tech")
        self.assertEqual(self.clicks, [self.center, (349,678), (439,110), (64,809)])
        self.clicks.clear()
        self.d.reader.read.side_effect = lambda *args: "?"
        self.replay(panels[0])
        a.donate(self.d, 20)
        self.assertFalse(self.clicks)

    def test_late_button_after_stable_title(self):
        opening = screen(("cross", 439, 33))
        self.replay(self.tech, opening, tech_panel(0, False))
        frames = iter([opening, opening, tech_panel(1)])
        def frame(delay=0):
            self.d.last = next(frames, self.d.last)
            return self.d.last
        self.d.frame = frame
        self.assertFalse(a.inspect_node(self.d, self.center))
        self.assertEqual(self.clicks, [self.center, (349,601)])
