"""Replay isolated controls only. No browser, user profiles or account identifiers."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

import caravan as cart
from daily import Daily, Pause
from gameplay import current_rules, rule_session
from test_beacon import canvas


def road(mine=False, *icons):
    im = canvas(("cart_title", 238, 23), ("back", 65, 808),
                ("cart_mine", 233, 737), ("cart_others", 98, 737),
                ("cart_trade" if mine else "cart_loot", 76, 71),
                ("cart_filter", 96, 103), *icons)
    x = 194 if mine else 55
    im[724:751, x:x+78] = 180
    return im


class Replay(Daily):
    def __init__(self, folder, *frames):
        reader = Mock()
        reader.read.return_value = "今日剩余次数:4"
        reader.labels.return_value = []
        super().__init__(Mock(), reader, folder, stop=threading.Event(), log=Mock())
        self.frames = iter(frames)

    def frame(self, delay=0):
        self.ensure_active()
        self.last = next(self.frames, self.last)
        return self.last

    @property
    def taps(self):
        return [(x-484, y-182) for (x, y), _ in self.browser.click.call_args_list]


class Caravan(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.world = canvas(("cart_entry", 32, 518))
        self.enterContext(patch("caravan.map_kind", side_effect=lambda im: im is self.world))
        self.enterContext(patch("caravan.welcome", return_value=False))
        self.enterContext(patch("web_ready.wait_ready", side_effect=lambda b, capture, *a, **k: capture()))
        self.mine = road(True)
        self.other = road()
        self.reward = canvas(("rewards", 238, 190), ("continue", 238, 803))
        self.fight = (325, 805)
        self.cancel = (65, 805)

    def replay(self, *frames):
        d = Replay(self.folder, *frames)
        self.addCleanup(d.db.close)
        return d

    def test_subtasks_are_independent(self):
        for item in ("同盟商队","我的商队","他人商队"):
            d = self.replay(self.world,self.other,self.other,self.world)
            with patch("caravan.collect") as claim, patch("caravan.send_carts") as send, \
                    patch("caravan.loot") as loot, patch("extra_tasks.alliance_carts") as alliance:
                cart.run_caravan(d,False,(item,))
                self.assertEqual(claim.called,item=="我的商队")
                self.assertEqual(send.called,item=="我的商队")
                self.assertEqual(loot.called,item=="他人商队")
                self.assertEqual(alliance.called,item=="同盟商队")
                self.assertEqual(d.taps,[(32,518),(65,808)])

    def test_power_is_strict_and_independent_of_arena(self):
        for invalid in (None, False, -1, 0, "1000000", 1000000., 10**12):
            self.assertFalse(cart.can_loot(2000000, invalid))
            self.assertFalse(cart.can_loot(invalid, 1000000))
        for lead in (-1, 0, 199999, 200000, 200001):
            self.assertEqual(cart.can_loot(1000000 + lead, 1000000), lead > 200000)
        with rule_session(replace(current_rules(), caravan_min_lead=350000)):
            self.assertFalse(cart.can_loot(1350000, 1000000))
            self.assertTrue(cart.can_loot(1350001, 1000000))

    def test_tabs_and_counters_do_not_substitute_for_each_other(self):
        d = self.replay()
        self.assertEqual(cart.remaining(d.reader, self.mine, True), 4)
        self.assertIsNone(cart.remaining(d.reader, self.mine, False))
        self.assertIsNone(cart.remaining(d.reader, self.other, True))
        d.reader.read.side_effect = ["次数:4", "次数:4", "次数:1", ""]
        self.assertIsNone(cart.remaining(d.reader, self.other, False))
        self.assertTrue(cart.filtered(self.other))
        self.other[92:115, 10:40] = 0
        self.assertFalse(cart.filtered(self.other))

    def test_preview_does_not_enter_or_claim(self):
        for im in (self.world, self.other, self.mine, self.reward):
            d = self.replay(im)
            cart.run_caravan(d, True)
            self.assertFalse(d.taps)

    def test_collect_and_return_to_map_no_attempts_left(self):
        full = road(True, ("cart_chest", 195, 292))
        d = self.replay(self.world, self.other, full, full, self.reward, self.mine,
                        self.other, self.other, self.world)
        d.reader.read.return_value = "次数:0"
        cart.run_caravan(d, False)
        self.assertEqual(d.taps, [(32, 518), (233, 737), (195, 292), (238, 803),
                                  (98, 737), (65, 808)])
        self.assertIs(d.last, self.world)
        self.assertFalse(d.has_pending("商队到站奖励"))

    def test_stuck_reward_does_not_repeat(self):
        full = road(True, ("cart_chest", 195, 292))
        d = self.replay(full)
        with self.assertRaisesRegex(Pause, "不重复"):
            cart.run_caravan(d, False)
        self.assertEqual(d.taps, [(195, 292)])
        again = self.replay(full)
        cart.collect(again)
        self.assertTrue(again.has_pending("商队到站奖励"))
        self.assertEqual(again.taps, [])

    def test_free_dispatch_must_decrement_trade_counter(self):
        empty = road(True, ("cart_empty", 137, 367))
        snow = empty[340:394, 114:161]
        snow[snow.max(axis=2) == 0] = 190
        dialog = canvas(("cart_close", 411, 218), ("cart_escort", 205, 533),
                        ("cart_send", 239, 674))
        dialog[558:566, 77:104] = 255
        for text, after in (("元宝", 4), ("", 3), ("", 4)):
            d = self.replay(dialog, dialog, self.mine)
            d.last = empty
            d.reader.labels.return_value = [(text, 235, 657)]
            with patch("caravan.remaining", side_effect=[4, after, 0]):
                cart.send_carts(d)
            self.assertEqual(d.taps, [(137, 367), (411, 218) if text else (239, 674)])
            self.assertEqual(d.has_pending("商队护送"), not text and after == 4)

    def test_power_ocr_rejects_lost_decimal_or_conflicting_number(self):
        im = canvas()
        for x in (83, 94, 105, 121):
            cv2.rectangle(im, (x, 25), (x+5, 37), (255, 255, 255), -1)
        reader = Mock()
        reader.read.return_value = "214.6万"
        self.assertIsNone(cart.strength(reader, im, (69, 32), True))
        im[36:38, 114:117] = 255
        self.assertEqual(cart.strength(reader, im, (69, 32), True), 2146000)
        reader.read.side_effect = ["214.6万", "214.6万", "214.8万", "2146万"]
        self.assertIsNone(cart.strength(reader, im, (69, 32), True))

    def test_decline_weak_unknown_rounded_and_changed_matchups(self):
        for first, second in ((1200000, 1200000), (1201000, 1201000), (None, None),
                              (1300000, 1400000), (999000, 999000)):
            readings = [(v, 1000000, self.fight, self.cancel) for v in (first, second)]
            d = self.replay(canvas(), self.other)
            with patch("caravan.matchup", side_effect=readings):
                self.assertFalse(cart.try_duel(d, 4))
            self.assertEqual(d.taps, [self.cancel])
            self.assertEqual(d.count("商队掠夺"), 0)

    def test_confirm_once_and_block_ambiguous_submission_across_restart(self):
        for count in (3, 4):
            d = self.replay(canvas(), self.other)
            d.reader.read.return_value = f"次数:{count}"
            with patch("caravan.matchup", return_value=(1400000, 1000000, self.fight, self.cancel)):
                self.assertTrue(cart.try_duel(d, 4))
            self.assertEqual(d.taps, [self.fight])
            new = self.replay()
            self.assertEqual(new.has_pending("商队掠夺"), count == 4)
            if count == 4:
                cart.loot(new)
                self.assertFalse(new.taps)

    def test_scan_declines_first_then_submits_once_and_leaves_share_untouched(self):
        card = road(False, ("cart_go", 322, 670), ("cart_share", 152, 670))
        first, second = (137, 178), (204, 178)
        duel = canvas()
        d = self.replay(self.other, card, card, duel, duel, card, self.other,
                        self.other, card, card, duel, duel, self.reward, self.other)
        d.last = self.other
        weak = (1200000, 1000000, self.fight, self.cancel)
        strong = (1500000, 1000000, self.fight, self.cancel)
        with patch("caravan.candidates", return_value=[first, second]), \
                patch("caravan.duel", side_effect=lambda im: im is duel), \
                patch("caravan.matchup", side_effect=[weak, weak, strong, strong]), \
                patch("caravan.remaining", side_effect=[1, 1, 1, 0]):
            cart.loot(d)
        self.assertEqual(d.taps, [first, (322, 670), self.cancel, (412, 183),
                                  second, (322, 670), self.fight, (238, 803)])
        self.assertEqual(d.count("商队掠夺"), 1)
        self.assertFalse(d.has_pending("商队掠夺"))

    def test_missing_filter_or_attempts_never_opens_a_target(self):
        for text in ("次数:0", "???", "次数:3"):
            d = self.replay()
            d.last = self.other.copy()
            if text.endswith("3"):
                d.last[90:118, 10:40] = 0
            d.reader.read.return_value = text
            with patch("caravan.candidates") as candidates:
                cart.loot(d)
                candidates.assert_not_called()
            self.assertFalse(d.taps)
