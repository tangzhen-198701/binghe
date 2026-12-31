import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import ReportRetry, active_plus, control, open_search, reference, search_icon, search_panel


class IconTests(unittest.TestCase):
    def test_welcome_requires_heading_and_claim_button_together(self):
        from game_packs.sgbh.tasks.report.quest import welcome
        image = reference("raidwelcome")
        self.assertTrue(welcome(image))
        for start, end in [(120,225), (610,710)]:
            covered = image.copy()
            covered[start:end] = 0
            self.assertFalse(welcome(covered))

    def setUp(self):
        self.stop = Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False

    def test_exit_once_then_find_moved_search(self):
        city = np.zeros_like(reference("raid35"))
        icon = reference("exit_city")
        h, w = icon.shape[:2]
        city[620:620+h, 270:270+w] = icon
        self.assertIsNone(search_icon(reference("raid35")))
        world = np.zeros_like(city)
        icon = reference("search")
        h, w = icon.shape[:2]
        world[520:520+h, 55:55+w] = icon
        tap = Mock()
        open_search(Mock(side_effect=[city, city, world, reference("raid7")]), tap, self.stop, 4)
        self.assertEqual([c.args for c in tap.call_args_list], [(316, 678, 6), (87, 562, 4)])

    def test_skip_gray_and_find_shifted_blue_plus(self):
        panel = np.zeros_like(reference("raid12"))
        icon = reference("raid12")[380:420, 404:444]
        panel[380:420, 404:444] = cv2.cvtColor(icon, cv2.COLOR_BGR2GRAY)[:, :, None]
        self.assertIsNone(active_plus(panel))
        panel[495:535, 330:370] = icon
        self.assertEqual(active_plus(panel), (350, 515))

    def test_shifted_controls(self):
        from game_packs.sgbh.tasks.report.quest import task_control
        for n, name in [(34, "头像"), (7, "加级"), (7, "搜索"), (31, "出征")]:
            image = reference(f"raid{n}")
            shifted = cv2.copyMakeBorder(image, 37, 0, 66, 0, cv2.BORDER_CONSTANT)
            x, y = control(image, name)
            self.assertEqual(control(shifted, name), (x+66, y+37))
        self.assertEqual(task_control(cv2.copyMakeBorder(reference("raid35"), 37, 0, 66, 0,
                                                       cv2.BORDER_CONSTANT), "tasks"), (98, 728))

    def test_avatar_ignores_portrait_notification_and_bar_fill(self):
        world = reference("raid6").copy()
        world[19:72, 12:65] = (98, 45, 13)
        world[9:31, 55:76] = 0
        for fill in (0, 20, 53):
            world[77:88, 7:67] = 15
            world[79:86, 12:12+fill] = (6, 223, 72)
            shifted = np.roll(world, -2, axis=0)
            native = cv2.resize(shifted, (720, 1280))
            frame = cv2.resize(native, (476, 846), interpolation=cv2.INTER_LANCZOS4)
            self.assertEqual(control(frame, "头像"), (38, 43))

    def test_floral_avatar_requires_four_bright_edges_and_badge(self):
        world = reference("raid34").copy()
        world[13:76, 7:70] = (100, 145, 235)
        world[19:70, 13:64] = 20
        self.assertEqual(control(world, "头像"), (38, 44))
        for region in ((13, 19, 7, 70), (18, 77, 73, 115)):
            damaged = world.copy()
            a, b, c, d = region
            damaged[a:b, c:d] = 0
            with self.assertRaises(RuntimeError):
                control(damaged, "头像")
        with self.assertRaises(RuntimeError):
            control(world // 2, "头像")

    def test_ornate_avatar_requires_badge_and_bright_rim(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        world = reference("raid34").copy()
        world[14:77,7:70] = game_sample("avatar_ornate")
        self.assertEqual(control(world,"头像"),(38,45))
        with self.assertRaises(RuntimeError):
            control(world//2,"头像")
        world[18:77,73:115] = 0
        with self.assertRaises(RuntimeError):
            control(world,"头像")

    def test_avatar_requires_bright_frame_and_adjacent_badge_at_top_left(self):
        world = reference("raid6")
        missing_frame = world.copy()
        missing_frame[14:77, 7:70] = 0
        missing_badge = world.copy()
        missing_badge[18:77, 73:115] = 0
        missing_badge[105:164, 73:115] = world[18:77, 73:115]
        misplaced = np.zeros_like(world)
        misplaced[300:420, 230:370] = world[:120, :140]
        for image in (missing_frame, missing_badge, misplaced, reference("raidwelcome"),
                      reference("raid23"), np.zeros_like(world)):
            with self.assertRaisesRegex(RuntimeError, "头像"):
                control(image, "头像")

    def test_drawer_covers_lens_then_exposes_handle(self):
        from game_packs.sgbh.tasks.report.quest import collapse_arrow
        world = reference("raid34").copy()
        drawer = world.copy()
        arrow = reference("collapse_queue")
        h,w = arrow.shape[:2]
        drawer[216:216+h,275:275+w] = arrow
        self.assertIsNone(collapse_arrow(world))
        panel = cv2.copyMakeBorder(reference("raid7"), 26, 0, 45, 0, cv2.BORDER_CONSTANT)
        tap = Mock()
        # A dimmed lens is still visible through the drawer. The arrow takes priority.
        frames = Mock(side_effect=[drawer,drawer,world,panel])
        self.assertIs(open_search(frames,tap,self.stop,4),panel)
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(275+w//2,216+h//2),search_icon(world)])

    def test_drawer_remains_open_never_clicks_underneath(self):
        drawer = reference("raid34").copy()
        arrow = reference("collapse_queue")
        h,w = arrow.shape[:2]
        drawer[300:300+h,211:211+w] = arrow
        tap = Mock()
        with self.assertRaisesRegex(RuntimeError,"伸缩栏"):
            open_search(lambda:drawer,tap,self.stop,4)
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(211+w//2,300+h//2)]*2)

    def test_retry_finds_moved_handle_and_stops_at_panel(self):
        first = reference("raid34")
        moved = np.zeros_like(first)
        moved[722:,350:] = first[722:,350:]
        handle = reference("exposed_search")
        h,w = handle.shape[:2]
        moved[475:475+h,72:72+w] = handle
        panel = reference("raid7")
        tap = Mock()
        frames = Mock(side_effect=[first,first,moved,panel])
        self.assertIs(open_search(frames,tap,self.stop,4),panel)
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[search_icon(first),(72+w//2+7,475+h//2)])
        tap.reset_mock()
        self.assertIs(open_search(lambda:panel,tap,self.stop,4),panel)
        tap.assert_not_called()

    def test_partly_hidden_search_hits_gold_handle_below_toggle(self):
        for name in ("raid34", "raid6", "raidqueue"):
            for size in ((720, 1280), (1207, 2145)):
                native = cv2.resize(reference(name), size)
                world = cv2.resize(native, (476, 846), interpolation=cv2.INTER_LANCZOS4)
                x, y = search_icon(world)
                self.assertTrue(38 <= x <= 43 and 399 <= y <= 404, (name, size, x, y))
                b, g, r = map(int, world[y,x])
                self.assertGreater(r, g+20)
                self.assertGreater(g, b+20)

    def test_search_retry_uses_another_exposed_point_only_on_map(self):
        world, panel = reference("raidqueue"), reference("raid7")
        tap = Mock()
        frames = Mock(side_effect=[world, world, world, panel])
        self.assertIs(open_search(frames, tap, self.stop, 4), panel)
        first, second = [c.args[:2] for c in tap.call_args_list]
        self.assertNotEqual(first, second)
        self.assertTrue(all(36 <= x <= 48 and 398 <= y <= 409 for x,y in (first, second)))
        tap.reset_mock()
        hidden = world.copy()
        hidden[722:] = 0
        frames = Mock(side_effect=[world] + [hidden]*11)
        with self.assertRaisesRegex(ReportRetry, "搜索面板"):
            open_search(frames, tap, self.stop, 4)
        tap.assert_called_once()

    def test_soft_search_label_with_panel_controls_does_not_reclick_lens(self):
        panel = reference("raid7").copy()
        panel[623:658,198:276] = cv2.GaussianBlur(panel[623:658,198:276], (9,9), 2.3)
        self.assertTrue(search_panel(panel))
        x, y = control(panel, "搜索")
        self.assertTrue(228 <= x <= 246 and 633 <= y <= 646)
        tap = Mock()
        self.assertIs(open_search(lambda: panel, tap, self.stop, 4), panel)
        tap.assert_not_called()
        panel[540:587] = 0
        self.assertFalse(search_panel(panel))

    def test_resource_sheet_soft_text_needs_its_own_heading(self):
        panel = reference("daily/24").copy()
        panel[623:658,198:276] = cv2.GaussianBlur(panel[623:658,198:276],(9,9),2.3)
        panel[540:587] = 0
        self.assertTrue(search_panel(panel))
        panel[467:515] = 0
        self.assertFalse(search_panel(panel))

    def test_search_lands_right_of_toggle(self):
        frame = np.zeros((480,300,3),np.uint8)
        frame[241:281,48:68] = reference("search_right")
        x,y = search_icon(frame)
        self.assertTrue(58 <= x < 68 and 241 < y < 281)

    def test_distant_target_badge_left_of_lit_town_caption(self):
        from game_packs.sgbh.vision.map_controls import town_point
        world = np.zeros_like(reference("raid34"))
        world[802:838,384:436] = reference("raid34")[802:838,384:436]
        self.assertIsNone(town_point(world))
        cv2.circle(world,(382,780),20,(59,98,157),-1)
        cv2.rectangle(world,(375,772),(388,781),(255,255,255),-1)
        self.assertEqual(town_point(world),(410,820))
        self.assertIsNone(town_point(world // 2))
        world[802:838,384:436] = 0
        self.assertIsNone(town_point(world))

    def test_night_town_uses_tower_base_and_caption_together(self):
        from game_packs.sgbh.tasks.report.quest import town_button
        world = reference("raid34")
        night = world.copy()
        night[722:,350:] = (92, 64, 45)
        night[774:838,384:436] = world[774:838,384:436]
        for size in ((720,1280), (1207,2145)):
            native = cv2.resize(night, size)
            scaled = cv2.resize(native, (476,846), interpolation=cv2.INTER_LANCZOS4)
            self.assertTrue(town_button(np.roll(scaled, (1,1), axis=(0,1))))
            self.assertFalse(town_button(scaled // 2))
        city = reference("raid35").copy()
        self.assertFalse(town_button(city))
        city[806:837,384:436] = world[806:837,384:436]
        self.assertFalse(town_button(city))

    def test_city_retry_needs_stable_exit_caption_and_stops_on_town(self):
        from game_packs.sgbh.tasks.report.quest import enter_world, town_button
        city,world = reference("raid35"),reference("raid6")
        self.assertFalse(town_button(city))
        self.assertTrue(town_button(world))
        tap = Mock()
        result = enter_world(city,Mock(side_effect=[city,city,world]),town_button,tap,self.stop,Mock())
        self.assertIs(result,world)
        self.assertEqual(tap.call_count,2)
        self.assertGreater(tap.call_args.args[1],tap.call_args_list[0].args[1])

    def test_city_does_not_retry_through_overlay_or_forever(self):
        from game_packs.sgbh.tasks.report.quest import enter_world, town_button
        city = reference("raid35")
        for frame,clicks in [(np.zeros_like(city),1),(city,3)]:
            tap = Mock()
            with self.assertRaises(RuntimeError):
                enter_world(city,lambda:frame,town_button,tap,self.stop,Mock())
            self.assertEqual(tap.call_count,clicks)
