"""Replay isolated controls only. No browser, user profiles or account identifiers."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.caravan import caravan as cart
from game_packs.sgbh.tasks.caravan.caravan_levels import qualifies, levels
from game_packs.sgbh.tasks.daily.daily import Daily, Pause
from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from test_beacon import canvas


def road(mine=False, *icons):
    im = canvas(("cart_title", 238, 23), ("back", 65, 808),
                ("cart_mine", 233, 737), ("cart_others", 98, 737),
                ("cart_trade" if mine else "cart_loot", 76, 71),
                ("cart_filter", 96, 103), *icons)
    x = 194 if mine else 55
    im[724:751, x:x+78] = 180
    return im


def loot_card(quality):
    badge = "cart_loot_" + cart.LOOT_BADGES[quality]
    im = road(False, ("cart_go",322,670), ("cart_share",152,670), (badge,408,449))
    background = im[430:469,352:461]
    background[background.max(axis=2) == 0] = 140
    return im


def vacant(*xs):
    im = road(True, *(("cart_empty", x, 367) for x in xs))
    snow = im[340:394, 100:390]
    snow[snow.max(axis=2) == 0] = 190
    return im


def dispatch():
    dialog = canvas(("cart_close", 411, 218), ("cart_escort", 205, 533),
                    ("cart_send", 239, 674))
    for x in (62,134,205,277,348):
        dialog[558:566, x+15:x+42] = 255
    return dialog


def level_screen(own, values):
    from game_packs.sgbh.tasks.report.quest import game_sample
    im = canvas(("back",64,806)) if own else road(False, ("cart_go",322,670), ("cart_share",152,670))
    digits = np.hsplit(game_sample("cart_level_digits"), 10)
    for i, value in enumerate(values):
        x,y = ((33 + 116*(i%4),194 + 184*(i//4)) if own else (68 + round(79.3*i),563))
        tile = np.zeros((53,135,3) if own else (50,113,3),np.uint8)
        tile[11:39,8:68] = game_sample("cart_level_text")
        for j, digit in enumerate(str(value)):
            u,v,w,h = (77+25*j,11,20,30) if own else (71+19*j,14,15,22)
            tile[v:v+h,u:u+w] = cv2.resize(digits[int(digit)],(w,h))
        w,h = (54,21) if own else (45,20)
        im[y:y+h,x:x+w] = cv2.resize(tile,(w,h),interpolation=cv2.INTER_AREA)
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
        self.enterContext(patch("game_packs.sgbh.tasks.caravan.caravan.map_kind", side_effect=lambda im: im is self.world))
        self.enterContext(patch("game_packs.sgbh.tasks.caravan.caravan.welcome", return_value=False))
        self.enterContext(patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=lambda b, capture, *a, **k: capture()))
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
            d = self.replay(self.world,self.world,self.other,self.other,self.world)
            with patch("game_packs.sgbh.tasks.caravan.caravan.collect") as claim, patch("game_packs.sgbh.tasks.caravan.caravan.send_carts") as send, \
                    patch("game_packs.sgbh.tasks.caravan.caravan.loot") as loot, patch("game_packs.sgbh.tasks.treasure.extra_tasks.alliance_carts") as alliance:
                cart.run_caravan(d,False,(item,))
                self.assertEqual(claim.called,item=="我的商队")
                self.assertEqual(send.called,item=="我的商队")
                self.assertEqual(loot.called,item=="他人商队")
                self.assertEqual(alliance.called,item=="同盟商队")
                self.assertEqual(d.taps,[(32,518),(65,808)])

    def test_total_level_threshold_uses_five_heroes_instead_of_average(self):
        self.assertTrue(qualifies([46]*5, [45]*5))
        self.assertFalse(qualifies([46,46,46,45,45], [45]*5))
        self.assertFalse(qualifies([46,46,46,46,45], [45]*5))
        self.assertTrue(qualifies([50,45,45,45,45], [45]*5))
        self.assertFalse(qualifies([46,46,45,45,45], [45]*5))
        self.assertFalse(qualifies([61,59,57,57,58], [60,59,59,59,59]))
        for bad in (None, [], [45]*4, [45]*6, [True]*5, [0]*5, [100]*5, ["45"]*5):
            self.assertFalse(qualifies(bad, [45]*5))
            self.assertFalse(qualifies([46]*5, bad))
        with rule_session(replace(current_rules(), caravan_min_level_lead=6)):
            self.assertFalse(qualifies([46]*5, [45]*5))
        with rule_session(current_rules().for_task({"caravan_min_level_lead": 3})):
            self.assertTrue(qualifies([46,46,46,45,45], [45]*5))
            self.assertFalse(qualifies([46,46,45,45,45], [45]*5))

    def test_countdown_can_cover_the_name_but_not_the_cart_icon(self):
        self.world[522:540,10:55] = (20,25,200)
        self.assertEqual(cart.entrance(self.world),(32,518))
        d = self.replay(canvas(),self.world,self.world)
        d.frame()
        self.assertEqual(cart.stable_entrance(d),(32,518))
        self.world[:] //= 2
        self.assertIsNone(cart.entrance(self.world))

    def test_read_only_first_five_and_require_every_escort_label(self):
        own = (61,59,57,57,58)
        enemy = (60,59,59,59,59)
        self.assertEqual(levels(level_screen(True, own+(99,)), roster=True), own)
        self.assertEqual(levels(level_screen(False, enemy), roster=False), enemy)
        self.assertIsNone(levels(level_screen(False, enemy[:4]), roster=False))
        self.assertIsNone(levels(level_screen(True, own[:3]), roster=True))

    def test_roster_navigation_reads_two_frames_then_reopens_other_carts(self):
        team = (61,59,57,57,58)
        roster = level_screen(True,team)
        for second in (roster, level_screen(True,(45,)*5)):
            d = self.replay(self.other,self.world,self.world,roster,second,
                            self.world,self.world,self.other)
            d.last = self.other
            with patch("game_packs.sgbh.tasks.hero.hero_training.menu", return_value=(123,819)), \
                    patch("game_packs.sgbh.tasks.hero.hero_training.is_roster",return_value=True):
                actual = cart.roster_levels(d)
            self.assertEqual(actual, team if second is roster else None)
            self.assertEqual(d.taps, [(65,808),(123,819),(64,806),(32,518)])

    def test_small_counter_requires_matching_label_and_consistent_digits(self):
        class Frame(np.ndarray):
            pass
        reader = Mock()
        for mine,im in ((True,self.mine),(False,self.other)):
            f = im.view(Frame)
            f.source_pixels = cv2.resize(im,(280,496))
            reader.read.side_effect = ["囗剩余次4"]*4+["","4","4"]
            self.assertEqual(cart.remaining(reader,f,mine),4)
            reader.read.side_effect = ["囗剩余次4"]*4+[",4","4",":4"]
            self.assertEqual(cart.remaining(reader,f,mine),4)
            for bad in (":3","14","4/5"):
                reader.read.side_effect = [""]*4+[bad,"4",bad]
                self.assertIsNone(cart.remaining(reader,f,mine))
            reader.read.side_effect = ["次数:3","","","","4","4","4"]
            self.assertIsNone(cart.remaining(reader,f,mine))
            self.assertIsNone(cart.remaining(reader,f,not mine))
        reader.read.side_effect = [""]*3
        self.assertIsNone(cart.free_refreshes(reader,f))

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

    def test_world_card_consumes_first_click_before_entering_list(self):
        d = self.replay(self.world, self.world, self.other)
        cart._enter_caravan(d, (32,518), dismiss_card=True)
        self.assertEqual(d.taps, [(32,518), (32,518)])
        self.assertIs(d.last, self.other)

    def test_post_battle_retries_only_the_same_map_shortcut_once(self):
        d = self.replay(*([self.world] * 6), self.other)
        cart._enter_caravan(d, (32,518), after_battle=True)
        self.assertEqual(d.taps, [(32,518)] * 2)
        self.assertIs(d.last, self.other)
        d = self.replay(*([self.world] * 5), self.reward)
        with self.assertRaises(cart.Pause):
            cart._enter_caravan(d, (32,518), after_battle=True)
        self.assertEqual(d.taps, [(32,518)])

    def test_welcome_arrives_during_transition_to_caravan(self):
        delayed = canvas()
        d = self.replay(canvas(), delayed, delayed, delayed, self.other)
        with patch("game_packs.sgbh.tasks.caravan.caravan.welcome", side_effect=lambda im: im is delayed), \
                patch("game_packs.sgbh.tasks.caravan.caravan.control", side_effect=[(236,651), (236,658), (236,659)]):
            cart._enter_caravan(d, (32,518))
        self.assertEqual(d.taps, [(32,518), (236,659)])
        self.assertIs(d.last, self.other)

    def test_collect_and_return_to_map_no_attempts_left(self):
        full = road(True, ("cart_chest", 195, 292))
        d = self.replay(self.world, self.world, self.other, full, full, self.reward, self.mine,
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

    def test_beige_escort_dialog_still_needs_formation_and_send(self):
        close = ("cart_close_beige",410,219)
        escort = ("cart_escort",198,533)
        send = ("cart_send",238,674)
        self.assertEqual(cart.dispatch_dialog(canvas(close, escort, send)), (238,674))
        self.assertEqual(cart.dispatch_dialog(canvas(("cart_close_gold",410,219), escort, send)), (238,674))
        for tiles in ((close,escort), (escort,send), (close,send)):
            self.assertIsNone(cart.dispatch_dialog(canvas(*tiles)))

    def test_free_dispatch_must_decrement_trade_counter(self):
        empty = vacant(137)
        dialog = dispatch()
        for text, after in (("元宝", 4), ("", 3), ("", 4)):
            d = self.replay(empty, dialog, dialog, self.mine)
            d.last = empty
            d.reader.labels.return_value = [(text, 235, 657)]
            d.reader.read.return_value = "普通马车。"
            with patch("game_packs.sgbh.tasks.caravan.caravan.remaining", side_effect=[4, 4, after, 0]):
                cart.send_carts(d)
            self.assertEqual(d.taps, [(137, 367), (411, 218) if text else (239, 674)])
            self.assertEqual(d.has_pending("商队护送"), not text and after == 4)

    def test_my_carts_compare_slots_then_recompute_after_each_dispatch(self):
        available = {137:"普通", 209:"史诗", 281:"精良", 353:"传奇"}
        sent = []
        d = self.replay()
        d.last = vacant(*available)
        selected = None

        def click(x, y):
            nonlocal selected
            point = x-484, y-182
            if point[1] == 367:
                selected = point[0]
                d.last = dispatch()
            else:
                self.assertIn(point, [(239,674), (411,218)])
                if point == (239,674):
                    sent.append(available.pop(selected))
                selected = None
                d.last = vacant(*available)

        d.browser.click.side_effect = click
        d.reader.read.side_effect = lambda im,box,scale: (
            "次数:" + str(len(available)) if selected is None else available[selected]+"马车")
        cart.send_carts(d)
        self.assertEqual(sent, ["传奇", "史诗", "精良", "普通"])
        self.assertEqual(d.count("商队护送"), 4)
        self.assertFalse(d.has_pending("商队护送"))

    def test_inward_shifted_outer_lane_is_included_in_comparison(self):
        im = vacant(144, 208, 274, 331)
        self.assertEqual(cart.empty_slots(im), ((144,367),(208,367),(274,367),(331,367)))
        self.assertEqual(cart.empty_slots(vacant(144, 274, 331)), ((144,367),(274,367),(331,367)))

    def test_all_five_priorities_even_when_best_slot_is_first(self):
        from itertools import combinations
        order = ("传奇","史诗","精英","优良","普通")
        for high,low in combinations(order,2):
            for first,second in [(high,low),(low,high)]:
                empty = vacant(137,209)
                d = self.replay()
                d.frame = Mock(return_value=empty)
                d.last = empty
                names = {137:first,209:second}
                visits = []
                def inspect(bot,point):
                    visits.append(point[0])
                    return names[point[0]],(239,674)
                with patch("game_packs.sgbh.tasks.caravan.caravan.remaining",return_value=1), patch("game_packs.sgbh.tasks.caravan.caravan._close_cart"), patch("game_packs.sgbh.tasks.caravan.caravan._inspect_cart",inspect):
                    self.assertEqual(cart._choose_cart(d,1,((137,367),(209,367)))[0],high)
                self.assertEqual(visits,[137,209,137] if first==high else [137,209])

    def test_elite_title_fallback_only_inside_carriage_header(self):
        from game_packs.sgbh.tasks.beacon.beacon import sample
        im = dispatch()
        im[304:332,190:287] = sample("cart_elite_title")
        reader = Mock()
        reader.read.return_value = "糟苎马车"
        self.assertEqual(cart.cart_quality(reader, im), "精英")
        self.assertIsNone(cart.cart_quality(reader, im//2))
        self.assertIsNone(cart.cart_quality(reader, np.roll(im, 100, axis=0)))

    def test_green_quality_is_not_elite(self):
        panel = dispatch()
        d = self.replay(panel,panel)
        panel[300:337,176:300] = (45,190,70)
        d.reader.read.side_effect = lambda im,box,s: "《睐良马," if s==4 else "优良马车"
        self.assertEqual(cart._inspect_cart(d,(137,367))[0],"优良")

    def test_coloured_titles_override_misread_quality(self):
        from game_packs.sgbh.tasks.beacon.beacon import sample
        for quality, key in (("史诗", "cart_epic_title"), ("精英", "cart_elite_title"),
                             ("优良", "cart_good_title")):
            panel = dispatch()
            title = sample(key)
            h, w = title.shape[:2]
            panel[304:304+h,190:190+w] = title
            reader = Mock()
            reader.read.return_value = "普通马车"
            with self.subTest(quality=quality):
                self.assertEqual(cart.cart_quality(reader, panel), quality)

    def test_unverified_slot_blocks_lower_quality_dispatch(self):
        empty, panel = vacant(137,209), dispatch()
        for titles in (("普通马车", "普通马车", "史诗马车", "精英马车"),
                       ("史诗马车", "精英马车", "普通马车", "普通马车")):
            d = self.replay(empty, panel, panel, empty, empty, panel, panel, empty)
            d.last = empty
            d.reader.read.side_effect = titles
            with patch("game_packs.sgbh.tasks.caravan.caravan.remaining", return_value=1):
                cart.send_carts(d)
            self.assertEqual(d.taps, [(137,367),(411,218),(209,367),(411,218)])
            self.assertEqual(d.count("商队护送"), 0)
            self.assertFalse(d.has_pending("商队护送"))

    def test_confirmed_insufficient_epic_allows_lower_quality_dispatch(self):
        empty, panel = vacant(137,209), dispatch()
        short = panel.copy()
        short[550:616,348:] = 0
        d = self.replay(empty, short, short, empty, empty, panel, panel, self.mine)
        d.last = empty
        d.reader.read.side_effect = ["史诗马车"] * 2 + ["普通马车"] * 2
        with patch("game_packs.sgbh.tasks.caravan.caravan.remaining", side_effect=[1,1,1,0,0]):
            cart.send_carts(d)
        self.assertEqual(d.taps, [(137,367),(411,218),(209,367),(239,674)])
        self.assertEqual(d.count("商队护送"), 1)

    def test_minimum_escorts_by_quality(self):
        for title, minimum in (("传奇",5),("史诗",5),("精良",4),("精英",4),("优良",4),("普通",3)):
            for n in (minimum-1, minimum):
                panel = dispatch()
                panel[550:616, 62+71*n:] = 0
                d = self.replay(panel, panel)
                d.reader.read.return_value = title + "马车"
                with self.subTest(title=title, n=n):
                    self.assertEqual(bool(cart._inspect_cart(d, (137,367))), n == minimum)

    def test_one_trade_prioritizes_earliest_equal_slot_and_respects_rule(self):
        empty, dialog = vacant(137,209), dispatch()
        for first, second, recheck, expected in (
            ("史诗","史诗","史诗",True), ("史诗","普通","精良",False),
            ("精良","普通","精良",True)
        ):
            d = self.replay(empty, dialog, dialog, empty, empty, dialog, dialog, empty,
                            empty, dialog, dialog, self.mine)
            d.last = empty
            d.reader.read.side_effect = [s+"马车" for s in (first, second, recheck) for _ in range(2)]
            with patch("game_packs.sgbh.tasks.caravan.caravan.remaining",side_effect=[1,1,1,1,0,0]):
                cart.send_carts(d)
            self.assertEqual(d.taps, [(137,367),(411,218),(209,367),(411,218),(137,367),
                                      (239,674) if expected else (411,218)])
            self.assertEqual(d.has_pending("商队护送"), False)
        d = self.replay(empty,dialog,dialog,empty,empty,dialog,dialog,empty,empty,dialog,dialog,self.mine)
        d.last = empty
        d.reader.read.return_value = "普通马车"
        with rule_session(replace(current_rules(),caravan_quality_order=("普通","优良","精英","史诗","传奇"))), \
                patch("game_packs.sgbh.tasks.caravan.caravan.remaining",side_effect=[1,1,1,1,0,0]):
            cart.send_carts(d)
        self.assertEqual(d.taps,[(137,367),(411,218),(209,367),(411,218),(137,367),(239,674)])

    def test_no_slot_no_trade_or_unstable_screen_never_dispatches(self):
        empty, dialog = vacant(137), dispatch()
        for start, fresh, counts in ((self.mine, self.mine, [1]), (empty, empty, [0]),
                                      (empty, self.mine, [1]), (empty, empty, [1,0])):
            d = self.replay(fresh)
            d.last = start
            with patch("game_packs.sgbh.tasks.caravan.caravan.remaining",side_effect=counts):
                cart.send_carts(d)
            self.assertFalse(d.taps)
        for titles in (["未知马车"], ["传奇马车","普通马车"], ["传奇马车史诗马车"]):
            d = self.replay(empty, dialog, dialog, self.mine)
            d.last = empty
            d.reader.read.side_effect = titles
            with patch("game_packs.sgbh.tasks.caravan.caravan.remaining",return_value=1):
                cart.send_carts(d)
            self.assertEqual(d.taps, [(137,367), (411,218)])
            self.assertEqual(d.count("商队护送"), 0)

    def test_identical_swords_must_be_located_on_opposite_sides(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = reference("daily/8").copy()
        im[:64, 376:] = im[:64, :100]
        left, right, start, back = cart.duel(im)
        self.assertAlmostEqual(right[0], left[0]+376, delta=1)
        self.assertEqual(right[1], left[1])
        self.assertTrue(320 <= start[0] <= 350 and back[0] < 100)
        im[:64, 376:] = 0
        self.assertIsNone(cart.duel(im))

    def test_world_card_must_show_all_five_original_portraits(self):
        rng = np.random.default_rng(12)
        card, world = canvas(), canvas()
        for i in range(5):
            x = 54 + round(79.3*i)
            y = 100 + round(59.5*i)
            face = rng.integers(0, 255, (37, 51, 3), dtype=np.uint8)
            card[581:618, x:x+51] = face
            world[175:203, y:y+38] = cv2.resize(face, (38, 28), interpolation=cv2.INTER_AREA)
        self.assertTrue(cart.same_escort(card, world, (312, 374)))
        world[175:203, y:y+38] = world[175:203, 100:138]
        self.assertFalse(cart.same_escort(card, world, (312, 374)))

    def test_duel_uses_levels_and_stable_controls_only(self):
        controls = (None, None, self.fight, self.cancel)
        for lead in (4, 5):
            d = self.replay(canvas(), self.other)
            d.last = canvas()
            d.reader.read.return_value = "次数:3"
            with patch("game_packs.sgbh.tasks.caravan.caravan.duel", return_value=controls):
                cart.try_duel(d, 4, (45+lead,45,45,45,45), (45,)*5, canvas())
            self.assertEqual(d.taps, [self.fight] if lead == 5 else [])
            self.assertFalse(d.has_pending("商队掠夺"))

    def test_changed_duel_does_not_start(self):
        d = self.replay(canvas())
        d.last = canvas()
        with patch("game_packs.sgbh.tasks.caravan.caravan.duel", side_effect=[(0,0,self.fight,self.cancel), None]):
            with self.assertRaises(Pause):
                cart.try_duel(d, 4, (46,)*5, (45,)*5, canvas())
        self.assertFalse(d.taps)

    def test_badges_and_free_counter(self):
        reader = Mock()
        reader.read.return_value = ""
        for q in cart.LOOT_ORDER:
            self.assertEqual(cart.loot_quality(reader, loot_card(q)), q)
        for text, expected in (("剩余免费刷新次数:5",5), ("今日免费刷新次数：0",0),
                               ("今日剩余抢夺次数:5",None), ("刷新次数:1",None), ("免费刷新次数:?",None)):
            reader.read.return_value = text
            self.assertEqual(cart.free_refreshes(reader, self.other), expected)
        reader.read.side_effect = ["免费刷新次数:1","免费刷新次数:0","免费刷新次数:1"]
        self.assertIsNone(cart.free_refreshes(reader, self.other))

    def test_reselect_after_battle_refresh_then_fallback(self):
        d = self.replay()
        d.last = self.other
        positions = [(137,178),(204,178)]
        pages = [["史诗","传奇"], ["普通","精英"], ["普通","精英"], ["普通"]]
        chosen = []
        free = 1
        def click(x,y,*args):
            nonlocal free
            if (x,y) in positions:
                d.last = loot_card(pages[0][positions.index((x,y))])
            elif (x,y) == (412,183):
                d.last = self.other
            elif (x,y) == (83,135):
                self.assertEqual(free, 1)
                free -= 1
                pages.pop(0)
            else:
                self.assertEqual((x,y), (322,670))
        def fight(driver, before, own, enemy, card):
            chosen.append(cart.loot_quality(driver.reader,card))
            pages.pop(0)
            driver.last = self.other
            return True
        d.tap = click
        with patch("game_packs.sgbh.tasks.caravan.caravan.roster_levels", return_value=(46,)*5), patch("game_packs.sgbh.tasks.caravan.caravan.levels", return_value=(45,)*5), \
                patch("game_packs.sgbh.tasks.caravan.caravan.candidates", side_effect=lambda im: positions[:len(pages[0])]), \
                patch("game_packs.sgbh.tasks.caravan.caravan.remaining", side_effect=lambda *a: 3-len(chosen)), \
                patch("game_packs.sgbh.tasks.caravan.caravan.free_refreshes", side_effect=lambda *a: free), \
                patch("game_packs.sgbh.tasks.caravan.caravan.wait_for"), patch("game_packs.sgbh.tasks.caravan.caravan.try_duel", side_effect=fight):
            cart.loot(d)
        self.assertEqual(chosen, ["传奇","精英","普通"])
        self.assertFalse(d.has_pending(cart.REFRESH))

    def test_unverified_refresh_is_not_repeated(self):
        d = self.replay()
        d.last = self.other
        with patch("game_packs.sgbh.tasks.caravan.caravan.remaining", return_value=2), patch("game_packs.sgbh.tasks.caravan.caravan.free_refreshes", return_value=1):
            for _ in range(2):
                self.assertFalse(cart._refresh(d, 2, 1))
        self.assertEqual(d.taps, [(83,135)])
        self.assertTrue(d.has_pending(cart.REFRESH))

    def test_world_loot_direct_or_via_duel_once_and_verify_count(self):
        target = loot_card("传奇")
        world = canvas(("cart_world_label",201,103), ("cart_world_loot",312,374),
                       ("cart_entry",32,518))
        world[85:122,160:244][world[85:122,160:244].max(axis=2) == 0] = (225,220,215)
        battle = canvas()
        for via_duel, after in ((False, 0), (True, 0), (False, 1)):
            steps = [battle, battle] if via_duel else []
            d = self.replay(self.other, self.other, target, target, world, world, *steps,
                            self.other, *([self.other] if after == 0 else []), self.other, self.world)
            with patch("game_packs.sgbh.tasks.caravan.caravan.map_kind", side_effect=lambda im: "城外" if im is world or im is self.world else None), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.roster_levels", return_value=(46,)*5), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.levels", return_value=(45,)*5), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.same_escort", return_value=True), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.candidates", return_value=[(137,178)]), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.duel", side_effect=lambda im: (0,0,self.fight,self.cancel) if im is battle else None), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.remaining", side_effect=lambda reader,im,mine: after if (312,374) in d.taps else 1), \
                    patch("game_packs.sgbh.tasks.treasure.extra_tasks.alliance_carts") as alliance:
                cart.run_caravan(d, False, ("他人商队", "同盟商队"))
            alliance.assert_called_once_with(d)
            self.assertEqual(d.taps, [(137,178), (322,670), (312,374)] +
                             ([self.fight] if via_duel else []) + [(65,808)])
            self.assertEqual(self.replay().has_pending("商队掠夺"), after == 1)
            if after:
                again = self.replay()
                again.last = self.other
                cart.loot(again)
                self.assertFalse(again.taps)
                self.assertTrue(again.has_pending("商队掠夺"))
                again.reader.read.return_value = "次数:0"
                cart.loot(again)
                self.assertFalse(again.has_pending("商队掠夺"))
                self.assertFalse(again.taps)

    def test_settlement_return_then_map_reopens_road_without_replay(self):
        result = canvas()
        result[672:722, 206:333] = (200, 160, 30)
        d = self.replay(result, self.world, self.world, self.world, self.other, self.other)
        d.last = result
        d.reader.read.side_effect = lambda im, box, *args: {
            221: "返回", 120: "点击任意位首退出"
        }.get(box[0], "次数:3")
        self.assertIsNone(cart.result_back(d.reader, canvas()))
        entry = cart._record_loot(d, 4)
        cart.settle(d, entry, 4)
        self.assertEqual(d.taps, [(270,696), (32,518)])
        self.assertFalse(d.has_pending("商队掠夺"))

    def test_changed_world_escort_is_not_attacked(self):
        d = self.replay(canvas())
        d.last = canvas()
        with patch("game_packs.sgbh.tasks.caravan.caravan.world_cart", return_value=(312,374)):
            self.assertFalse(cart.try_duel(d, 1, (46,)*5, (45,)*5, canvas()))
        self.assertFalse(d.taps)
        self.assertFalse(d.has_pending("商队掠夺"))

    def test_incomplete_or_changed_escort_and_insufficient_lead_skip_go(self):
        target = loot_card("传奇")
        for readings in ([(45,45,45,45,46)]*2, [None], [(45,)*5, (44,)*5], [(46,)*5, (46,)*5]):
            d = self.replay(self.other, target, target, self.other)
            d.last = self.other
            with patch("game_packs.sgbh.tasks.caravan.caravan.roster_levels", return_value=(46,)*5), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.candidates",return_value=[(137,178)]), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.levels",side_effect=readings), \
                    patch("game_packs.sgbh.tasks.caravan.caravan.remaining",return_value=4):
                cart.loot(d)
            self.assertEqual(d.taps, [(137,178), (412,183)])
            self.assertFalse(d.has_pending("商队掠夺"))

    def test_missing_filter_or_attempts_never_opens_a_target(self):
        for text in ("次数:0", "???", "次数:3"):
            d = self.replay()
            d.last = self.other.copy()
            if text.endswith("3"):
                d.last[90:118, 10:40] = 0
            d.reader.read.return_value = text
            with patch("game_packs.sgbh.tasks.caravan.caravan.candidates") as candidates:
                cart.loot(d)
                candidates.assert_not_called()
            self.assertFalse(d.taps)
