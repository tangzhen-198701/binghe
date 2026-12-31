import unittest
from itertools import repeat
from dataclasses import replace
from game_packs.sgbh.policies.gameplay import load_rules, rule_session
from datetime import date, timedelta
from unittest.mock import Mock, patch

import numpy as np
from game_packs.sgbh.navigation import town_queue  # Bind the real quest.search_panel before HuntWaitTests patches it.
from game_packs.sgbh.tasks.report.quest import Quest, ReportTurn, ReportRetry, parse_quest, stamina, search_level, queue_count, wait_for_teams, wait_profile, hunt


class QuestTest(unittest.TestCase):
    def test_report_title_on_small_capture_and_verified_close(self):
        from game_packs.sgbh.tasks.report.quest import reference, report_title, report_close
        class Frame(np.ndarray):
            pass
        im = np.zeros((846,476,3),np.uint8).view(Frame)
        im.source_pixels = np.zeros((496,280,3),np.uint8)
        reader = Mock()
        reader.read.side_effect = ["王线任务","主线任务","日常任务"]
        self.assertIsNone(report_title(reader,im))
        reader.read.side_effect = lambda image,b,*s: "王线任务" if b[0]==172 else "主线任务"
        self.assertEqual(report_title(reader,im),"主线任务")
        for name,x,y in (("close",449,88),("main",124,744),("daily",347,744)):
            self.assertIsNone(report_close(reader,im))
            icon = reference("tab_"+name)
            h,w = icon.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = icon
        self.assertEqual(report_close(reader,im),(449,88))
        reader.read.side_effect = None
        reader.read.return_value = "王线任务"
        self.assertIsNone(report_close(reader,im))

    def test_report_reopens_when_first_tap_only_dismisses_guide(self):
        from game_packs.sgbh.tasks.report.quest import read_task, reference
        stop, reader = Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        for origin in ("raid34", "raid35"):
            with self.subTest(origin=origin):
                image = reference(origin)
                panel = np.full_like(image, 220)
                actions = []
                def tap(x, y, delay):
                    nonlocal image
                    actions.append((x,y))
                    if len(actions) == 2:
                        image = panel
                def read(im, box, *args):
                    if im is panel:
                        if box == (172,67,136,46):
                            return "日常任务" if len(actions)==2 else "主线任务"
                        if box == (12,148,455,40):
                            return "击败5次20级以上的流寇0/5"
                    return ""
                reader.read.side_effect = read
                from game_packs.sgbh.tasks.report.quest import task_control
                def control(im, key):
                    if im is panel:
                        return {"main":(120,743), "close":(449,90)}[key]
                    return task_control(im, key)
                with patch("game_packs.sgbh.tasks.report.quest.task_control", side_effect=control):
                    result = read_task(Mock(),reader,lambda:image,tap,stop,Mock(),navigate=False)
                self.assertEqual(actions, [(32,691),(32,691),(120,743),(449,90)])
                self.assertIn(Quest(20,0,5,"主线任务"),result)

    def test_report_never_retries_on_overlay_or_changed_map_or_a_third_time(self):
        from game_packs.sgbh.tasks.report.quest import read_task, reference
        stop, reader = Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader.read.side_effect = lambda im,box,*args: "杂字" if box[0]==137 else ""
        world = reference("raid34")
        other = np.zeros_like(world)
        other[673:709,14:50] = world[673:709,14:50]
        for image, total in ((world,2), (other,1), (world//2,1), (np.roll(world,20,axis=0),1)):
            tap = Mock()
            with self.assertRaises(RuntimeError):
                read_task(Mock(),reader,lambda:image if tap.called else world,tap,stop,Mock())
            self.assertEqual(tap.call_count,total)

    def test_dismiss_search_avoids_the_target_and_rejects_obstructed_ground(self):
        from game_packs.sgbh.tasks.report.quest import dismiss_search, reference
        image = reference("raid9").copy()
        tap = Mock()
        dismiss_search(image, tap)
        x, y = tap.call_args.args[:2]
        self.assertTrue(80 <= x <= 112 and 405 <= y <= 440)
        image[y-12:y+13,x-12:x+13] = (10,140,250)
        with self.assertRaisesRegex(RuntimeError, "空白"):
            dismiss_search(image, tap)
        tap.assert_called_once()

    def test_search_can_close_on_clear_night_snow_but_not_trees(self):
        from game_packs.sgbh.tasks.report.quest import dismiss_search, reference
        image = reference("raid9").copy()
        tap = Mock()
        image[413:432,88:107] = (194,130,108)
        dismiss_search(image, tap)
        tap.assert_called_once_with(97,422,1.5)
        image[415:430,96:100] = (110,60,50)
        with self.assertRaisesRegex(RuntimeError,"空白"):
            dismiss_search(image, tap)
        tap.assert_called_once()

    def test_yellow_boundary_needs_bandit_and_clear_right_snow(self):
        from game_packs.sgbh.tasks.report.quest import dismiss_search, reference
        im = reference("raid9").copy()
        im[410:435,86:109] = (15,211,237)
        im[419:448,365:394] = (254,222,212)
        tap = Mock()
        dismiss_search(im,tap)
        tap.assert_called_once_with(379,433,1.5)
        with patch("game_packs.sgbh.tasks.report.quest.search_panel",return_value=False), patch("game_packs.sgbh.tasks.report.quest.town_button",return_value=True):
            from game_packs.sgbh.tasks.report.quest import tap_clear_snow
            tap_clear_snow(im,tap,97,422)
            self.assertEqual(tap.call_count,2)
        tap.reset_mock()
        im[430:438,375:383] = 10
        with self.assertRaisesRegex(RuntimeError,"空白"):
            dismiss_search(im,tap)
        tap.assert_not_called()

    def test_drawer_intercepted_by_search_requires_clear_opposite_snow(self):
        from game_packs.sgbh.tasks.report.quest import dismiss_search, reference
        im = reference("raid9").copy()
        im[76:158,92:175] = 0
        im[410:435,86:109] = 0
        im[419:448,365:394] = (195,134,112)
        tap = Mock()
        with patch("game_packs.sgbh.navigation.town_queue.drawer_handle",return_value=(18,381)), patch("game_packs.sgbh.tasks.report.quest.search_icon",return_value=(41,403)):
            dismiss_search(im,tap)
            im[419:448,365:394] = (205,146,126)
            dismiss_search(im,tap)
            im[427:438,375:385] = 0
            with self.assertRaisesRegex(RuntimeError,"空白"):
                dismiss_search(im,tap)
        self.assertEqual([c.args for c in tap.call_args_list],[(379,433,1.5)]*2)

    def test_hd_victory_label_rejects_shadow_and_changed_text(self):
        from game_packs.sgbh.tasks.report.quest import bandit_victory_hd, game_sample
        im = np.zeros((846,476,3),np.uint8)
        im[748:768,352:420] = game_sample("bandit_victory_hd")
        self.assertTrue(bandit_victory_hd(im))
        self.assertFalse(bandit_victory_hd(im//2))
        im[748:768,365:390] = 0
        self.assertFalse(bandit_victory_hd(im))

    def test_dispatch_cost_needs_exact_label_and_price(self):
        from game_packs.sgbh.tasks.report.quest import dispatch_cost_confirmed
        reader = Mock()
        for label, accepted in (("出征、10", True), ("出征10", True), ("出征、15", False),
                                ("出征、1", False), ("10", False), ("出征", False), ("", False)):
            reader.read.return_value = label
            self.assertEqual(dispatch_cost_confirmed(reader, None), accepted, label)

    def test_queue_offer_needs_both_labels_and_the_close_icon(self):
        from game_packs.sgbh.tasks.report.quest import queue_offer_close, reference
        image = np.zeros((846,476,3), np.uint8)
        reader = Mock()
        self.assertIsNone(queue_offer_close(reader, image))
        reader.read.assert_not_called()
        icon = reference("tab_close")
        h, w = icon.shape[:2]
        image[241:241+h,426:426+w] = icon
        reader.read.side_effect = ["出征队列", "其他内容", "出征队列", "您可以通过以下途径获得行军队列"]
        self.assertIsNone(queue_offer_close(reader, image))
        self.assertEqual(queue_offer_close(reader, image), (426+w//2, 241+h//2))

    def test_lower_queue_offer_follows_close_icon(self):
        from game_packs.sgbh.tasks.report.quest import queue_offer_close, reference
        image = np.zeros((846,476,3), np.uint8)
        icon = reference("tab_close")
        h, w = icon.shape[:2]
        x, y = 440-w//2, 298-h//2
        image[y:y+h,x:x+w] = icon
        reader = Mock()
        reader.read.side_effect = lambda im,box,s: {280:"出征队列",331:"您可以通过以下途径获得行军队列"}.get(box[1])
        self.assertEqual(queue_offer_close(reader, image), (440,298))
        reader.read.side_effect = lambda *args: "前往购买"
        self.assertIsNone(queue_offer_close(reader, image))

    def test_scroll_detection_ignores_resampling_but_not_row_changes(self):
        import cv2
        from game_packs.sgbh.tasks.report.quest import task_list_view
        image = np.full((846,476,3),232,np.uint8)
        for y in (320,428,536,644):
            image[y:y+30,20:330] = (200,206,225)
            image[y+40:y+85,30:85] = (35,165,206)
            cv2.putText(image,"Tasks 19/40",(30,y+21),cv2.FONT_HERSHEY_SIMPLEX,.6,(25,25,25),2)
        other = cv2.GaussianBlur(image,(5,5),1)
        self.assertGreater(cv2.absdiff(image,other)[310:699,15:345].mean(),2)
        self.assertLess(cv2.absdiff(task_list_view(image),task_list_view(other)).mean(),2)
        shifted = np.roll(other, 35, axis=0)
        self.assertGreater(cv2.absdiff(task_list_view(image),task_list_view(shifted)).mean(),2)

    def test_hd_go_matches_only_the_requested_quest_row(self):
        from game_packs.sgbh.tasks.report.quest import reference, task_control
        image = np.zeros((846,476,3),np.uint8)
        template = reference("main_go")
        h,w = template.shape[:2]
        image[448:448+h,352:352+w] = template
        self.assertEqual(task_control(image,"go",465),(352+w//2,448+h//2))
        with self.assertRaises(RuntimeError):
            task_control(image,"go",356)

    def test_resampled_go_requires_an_active_blue_button(self):
        import cv2
        from game_packs.sgbh.tasks.report.quest import task_control, reference
        image = np.zeros((846,476,3),np.uint8)
        image[402:437,352:448] = cv2.GaussianBlur(reference("main_go"),(7,7),0)
        x,y = task_control(image,"go",419)
        self.assertEqual(x,400)
        self.assertAlmostEqual(y,419,delta=1)
        with self.assertRaises(RuntimeError):
            task_control(image//2,"go",419)

    def test_reward_button_requires_green_and_exact_claim_label(self):
        from game_packs.sgbh.tasks.report.quest import reward_buttons
        image = np.full((846,476,3),220,np.uint8)
        image[312:351,348:451] = (15,174,65)
        image[420:459,348:451] = (210,153,37)  # 前往
        image[528:543,395:415] = (15,174,65)   # 已领取的对勾
        image[150:189,348:451] = (15,174,65)   # 日常任务的宝箱
        reader = Mock()
        for text in ("领取","领取·","已领取","一键领取","领取100","前往",""):
            reader.read.return_value = text
            self.assertEqual(list(reward_buttons(reader,image,"日常任务")),
                             [(399,331)] if text in ("领取","领取·") else [])

    def test_visible_rewards_precede_tab_switch_and_main_action(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import load_rules, rule_session
        from game_packs.sgbh.tasks.report.quest import read_task
        controls = {"tasks":(32,690), "main":(120,743), "daily":(365,743), "close":(449,90)}
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.task_control",side_effect=lambda im,name:controls[name]))
        daily = np.full((846,476,3),220,np.uint8)
        daily[312:351,348:451] = (15,174,65)
        initial = np.full_like(daily,220)
        initial[192:231,348:451] = (15,174,65)
        refreshed = np.full_like(daily,220)
        stop, reader = Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        def read(im,box,*args):
            if box == (172,67,136,46):
                return "日常任务" if im is daily else "主线任务"
            if box[0] == 17:
                return "日常完成" if im is daily else "主线完成"
            return "领取" if box[0] == 348 else ""
        reader.read.side_effect = read
        for enabled in (True,False):
            image = daily
            actions = []
            def tap(x,y,delay):
                nonlocal image
                actions.append((x,y))
                if (x,y) == controls["main"]:
                    image = initial
                elif (x,y) == (399,211):
                    image = refreshed
                elif (x,y) == controls["daily"]:
                    image = daily  # An unconfirmed claim remains visible on return.
            def attempt(im):
                self.assertIs(im,refreshed)
                actions.append("前往")
                return False
            main = Mock(attempted=False,arena_check=None)
            main.attempt.side_effect = attempt
            with rule_session(replace(load_rules(),claim_before_tab_switch=enabled)):
                read_task(Mock(),reader,lambda:image,tap,stop,Mock(),main=main)
            expected = [controls["tasks"],controls["main"],(399,211),"前往",
                        controls["daily"],controls["close"]]
            expected.insert(1 if enabled else -1,(399,331))
            self.assertEqual(actions,expected)

    def test_claim_refreshes_list_and_retains_completed_progress(self):
        from game_packs.sgbh.tasks.report.quest import read_task, reference, select_task
        controls = {"tasks":(32,690),"daily":(365,743),"main":(120,743),"close":(449,90)}
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.task_control",side_effect=lambda im,name:controls[name]))
        for execute,claims in ((False,False),(True,False),(False,True)):
            stop, reader, tap, phone = Mock(), Mock(), Mock(), Mock()
            stop.wait.return_value = stop.is_set.return_value = False
            tab = "日常任务"
            daily = np.full((846,476,3),220,np.uint8)
            daily[312:351,348:451] = (15,174,65)
            second = daily.copy()
            # Near-identical reward art and a different title at the same position.
            second[270:285,27:39] = 90
            popup = np.zeros_like(daily)
            more = reference("main_next")
            h,w = more.shape[:2]
            popup[605:605+h,210:210+w] = more
            next_point = (210+w//2,605+h//2)
            main = np.full_like(daily,220)
            main[192:231,348:451] = (15,174,65)
            side = np.full_like(main,220)
            side[396:428,26:451] = (200,206,225)
            side[445:484,348:451] = (15,174,65)
            # Both rows vanish when the first reward is claimed.
            side[504:536,26:451] = (200,206,225)
            side[553:592,348:451] = (15,174,65)
            finished = np.full_like(daily,220)
            image = daily
            def click(x,y,delay):
                nonlocal image, tab
                if y == 743:
                    tab, image = "主线任务", main
                elif (x,y) == (399,331) and image is daily:
                    image = popup
                elif (x,y) == next_point:
                    image = second
                elif (x,y) == (399,211):
                    image = side
                elif (x,y) == (399,464):
                    image = finished
                # The second daily claim deliberately stays visible after tapping.
            def read(im,box,*args):
                if box == (172,67,136,46):
                    return tab if im is not popup else ""
                if box == (17,263,315,38):
                    return "升级煤矿" if im is daily else "升级铁矿"
                if box == (12,148,455,40) and im is main:
                    return "击败40次17级以上的流寇40/40"
                if box == (15,394,440,36) and im is side:
                    return "击败10次18级以上的流寇10/10"
                if box == (15,502,440,36) and im is side:
                    return "击败30次16级以上的流寇30/30"
                return "领取" if box[0]==348 else ""
            tap.side_effect = click
            reader.read.side_effect = read
            evidence = []
            report = read_task(phone,reader,lambda:image,tap,stop,Mock(),navigate=execute,
                               claim_rewards=claims,on_completed=evidence.append)
            clicks = [c.args[:2] for c in tap.call_args_list if c.args[:2] not in controls.values()]
            self.assertEqual(clicks,[(399,331),next_point,(399,331),(399,211),(399,464)] if execute or claims else [])
            previous = Quest(17,39,40,"主线任务")
            self.assertIn(previous._replace(done=40),report)
            if execute or claims:
                self.assertIn(previous._replace(done=40),evidence)
                self.assertIn(Quest(16,30,30,"支线任务"),report)
            else:
                self.assertFalse(evidence)
            self.assertEqual(select_task(report,previous,dispatched=True),
                             Quest(18,10,10,"支线任务") if execute or claims else previous._replace(done=40))

    def test_gold_main_quest_go_or_close(self):
        from game_packs.sgbh.tasks.report.quest import read_task
        controls = {"tasks": (32,690), "main": (120,743), "daily": (365,743),
                    "close": (449,90), "go": (401,216)}
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.task_control", side_effect=lambda im,name,*args: controls[name]))
        image = np.full((846,476,3), 220, np.uint8)
        for done, allowed in ((1, True), (5, True), (1, False)):
            reader, tap, stop = Mock(), Mock(), Mock()
            stop.wait.return_value = False
            stop.is_set.return_value = False
            tab = ["主线任务"]
            def click(x,y,delay):
                if y == 743:
                    tab[0] = "主线任务" if x == 120 else "日常任务"
            tap.side_effect = click
            reader.read.side_effect = lambda im, box, *args: {
                (172,67,136,46): tab[0],
                (12,148,455,40): f"击败5次19级以上的流寇{done}/5" if tab[0]=="主线任务" else "",
                (349,193,107,46): "前往",
            }.get(box, "")
            result = read_task(Mock(), reader, lambda: image, tap, stop, Mock(),
                               eligible=lambda q: allowed or q.level != 19)
            self.assertEqual(result, [Quest(19, done, 5, "主线任务")])
            tap.assert_called_with(*((401,216,3) if allowed and done < 5 else (449,90,2)))

    def test_progress(self):
        self.assertEqual(parse_quest("击败40次17级以上的流寇1/40"), Quest(17,1,40))
        self.assertIsNone(parse_quest("击败40次17级以上的流寇0/4"))
        self.assertIsNone(parse_quest("击败40次17级以上的山贼0/40"))

    def test_stamina(self):
        frame = np.zeros((846,476,3),np.uint8)
        for value in (0,1,9,10,190,200,251,545):
            reader = Mock()
            reader.read.return_value = f"{value}/200"
            self.assertEqual(stamina(reader,frame),value)

    def test_profile_dismisses_likes_once_and_waits_for_stamina_icon(self):
        reader, tap, stop = Mock(), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        reader.read.side_effect = lambda im, box, scale: (
            "点击继续" if box == (182,766,110,33) else "3人觉得你很赞!")
        frame = Mock(side_effect=["likes", "likes", "profile"])
        image = wait_profile(reader, frame, lambda im, *args: im == "profile", tap, stop, Mock())
        self.assertEqual(image, "profile")
        tap.assert_called_once_with(237, 782, 1.5)

    def test_profile_uses_a_tighter_crop_but_requires_the_complete_prompt(self):
        reader, tap, stop = Mock(), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        for tight in ("击继续", "点击继续"):
            reader.read.side_effect = lambda im, box, scale: {
                (182, 766, 110, 33): "击继续", (191, 766, 95, 30): tight,
                (133, 517, 210, 56): "1人觉得你很赞!",
            }[box]
            frames = Mock(side_effect=["likes", "profile"])
            wait_profile(reader, frames, lambda im, *args: im == "profile", tap, stop, Mock())
            self.assertEqual(tap.call_count, int(tight == "点击继续"))

    def test_avatar_retries_only_once_on_a_stable_map(self):
        from game_packs.sgbh.tasks.report.quest import reference
        world, profile = reference("raid34"), reference("raid23")
        reader, tap, stop = Mock(), Mock(), Mock()
        reader.read.return_value = ""
        stop.is_set.return_value = stop.wait.return_value = False
        def hit(image, n, *args):
            return image is (world if n == 34 else profile)
        result = wait_profile(reader, Mock(side_effect=[world,world,world,world,profile]),
                              hit, tap, stop, Mock())
        self.assertIs(result, profile)
        tap.assert_called_once_with(38, 45, 4)
        tap.reset_mock()
        wait_profile(reader, Mock(side_effect=[world, "unknown", world, profile]),
                     hit, tap, stop, Mock())
        tap.assert_not_called()

    def test_unknown_prompt_never_advances_to_stamina(self):
        reader, tap, stop = Mock(), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        for text in ("点击继续", "3人觉得你很赞!", ""):
            reader.read.return_value = text
            with self.assertRaisesRegex(RuntimeError, "体力图标"):
                wait_profile(reader, Mock(), Mock(return_value=False), tap, stop, Mock())
        tap.assert_not_called()

    def test_unreadable(self):
        reader = Mock()
        reader.read.return_value = "25、/200"
        self.assertIsNone(stamina(reader,np.zeros((846,476,3),np.uint8)))

    def test_level(self):
        reader = Mock()
        reader.read.return_value = "搜索等级:17级"
        self.assertEqual(search_level(reader,None),17)

    def test_queue_count_rejects_invalid_counts(self):
        for value in ("0/3", "1/3", "3/3", "9/9"):
            reader = Mock()
            reader.read.return_value = value
            self.assertEqual(queue_count(reader, None), value)
        for value in ("4/3", "0/0", "1/", "?", "13/3"):
            reader = Mock()
            reader.read.return_value = value
            self.assertEqual(queue_count(reader, None), "")


class TeamWaitTests(unittest.TestCase):
    def test_handoff_reads_new_world_hud_twice_after_empty_city_drawer(self):
        from game_packs.sgbh.tasks.report.quest import verified_teams
        city, world = object(), object()
        self.hit.side_effect = lambda im,*args: im is world
        self.frame.return_value = world
        recover = Mock(return_value=(world, ""))
        with patch("game_packs.sgbh.tasks.report.quest.exit_city",return_value=True), patch("game_packs.sgbh.navigation.town_queue.is_drawer_open",return_value=False), \
                patch("game_packs.sgbh.tasks.report.quest.queue_count",side_effect=["1/3","1/3"]) as read:
            result = verified_teams(self.reader,self.frame,self.hit,self.stop,self.log,
                                    image=city,free_slot=True,recover=recover,defer_busy=True)
        self.assertEqual(result,(world,False,1))
        self.assertEqual(read.call_count,2)
        recover.assert_called_once_with(city)

    def test_handoff_limits_total_queue_reads_even_when_counts_keep_changing(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        for alternating in (["0/3", "1/3"], ["0/3", ""], ["3/3", "1/3"]):
            with self.subTest(alternating=alternating):
                self.frame.reset_mock()
                with rule_session(replace(current_rules(), handoff_queue_reads=4)):
                    with self.assertRaisesRegex(ReportRetry, "队列读数不稳定"):
                        self.wait(alternating * 3, free_slot=True, defer_busy=True)
                self.assertEqual(self.frame.call_count, 4)

    def test_handoff_can_verify_on_last_read_and_does_not_limit_standalone_wait(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        with rule_session(replace(current_rules(), handoff_queue_reads=4)):
            self.wait(["1/3", "0/3", "1/3", "1/3"], free_slot=True, defer_busy=True)
            self.wait(["1/3", "0/3", "1/3", "0/3", "0/3"], free_slot=True)
        self.assertEqual(self.frame.call_count, 9)

    def test_daily_handoff_does_not_hold_later_groups_until_all_marches_return(self):
        from game_packs.sgbh.tasks.report.quest import verified_teams, ReportRetry
        with patch("game_packs.sgbh.tasks.report.quest.queue_count",return_value="3/3"):
            with self.assertRaisesRegex(ReportRetry,"先执行后续任务"):
                verified_teams(self.reader,self.frame,self.hit,self.stop,self.log,
                               free_slot=True,defer_busy=True)
        self.assertEqual(self.frame.call_count,2)

    def setUp(self):
        self.reader, self.frame, self.hit, self.stop, self.log = [Mock() for _ in range(5)]
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.hit.return_value = True

    def wait(self, counts, **kwargs):
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=counts):
            return wait_for_teams(self.reader, self.frame, self.hit, self.stop, self.log, **kwargs)

    def test_free_slot_needs_two_matching_counts(self):
        _, waited = self.wait(["3/3", "1/3", "2/3", "2/3"], free_slot=True)
        self.assertTrue(waited)
        self.assertEqual(self.frame.call_count, 4)

    def test_waits_even_when_other_slots_are_free(self):
        _, waited = self.wait(["1/3", "1/3", "0/3", "0/3"])
        self.assertTrue(waited)
        self.assertEqual(self.frame.call_count, 4)
        self.assertEqual([c.args[0] for c in self.stop.wait.call_args_list], [5, 5, .5])
        self.log.assert_any_call("流寇 · 队伍已全部返回，重新核对任务和体力后继续执行")

    def test_waits_until_all_teams_return(self):
        _, waited = self.wait(["3/3", "2/3", "1/3", "0/3", "0/3"])
        self.assertTrue(waited)
        self.assertEqual(self.frame.call_count, 5)

    def test_empty_queue_requires_two_consecutive_readings(self):
        _, waited = self.wait(["0/3", "1/3", "0/3", "0/3"])
        self.assertTrue(waited)
        self.assertEqual(self.frame.call_count, 4)

    def test_empty_queue_does_not_wait_five_seconds(self):
        _, waited = self.wait(["0/3", "0/3"])
        self.assertFalse(waited)
        self.stop.wait.assert_called_once_with(.5)

    def test_busy_team_can_take_longer_than_three_minutes(self):
        clock = [0]
        def advance(seconds):
            clock[0] += seconds
            return False
        self.stop.wait.side_effect = advance
        with patch("game_packs.sgbh.tasks.report.quest.time.monotonic", side_effect=lambda: clock[0]):
            _, waited = self.wait(["1/3"] * 50 + ["0/3", "0/3"])
        self.assertTrue(waited)
        self.assertGreater(clock[0], 180)

    def test_default_session_allows_a_march_past_one_hour(self):
        with patch("game_packs.sgbh.tasks.report.quest.time.monotonic", side_effect=[0, 0, 0, 3601, 3602]):
            _, waited = self.wait(["3/3", "2/3", "2/3"], free_slot=True)
        self.assertTrue(waited)

    def test_unreadable_even_after_returning_to_town_keeps_waiting(self):
        from game_packs.sgbh.tasks.report.quest import reference
        self.frame.return_value = reference("raid6")
        recover = Mock(return_value=(self.frame.return_value, ""))
        _, waited = self.wait([""] * 10 + ["1/3", "1/3"], free_slot=True, recover=recover)
        self.assertTrue(waited)
        self.assertGreaterEqual(recover.call_count, 2)

    def test_unreadable_queue_never_counts_as_empty(self):
        _, waited = self.wait(["", "1/3", "0/3", "", "0/3", "0/3"])
        self.assertTrue(waited)
        self.assertEqual(self.frame.call_count, 6)

    def test_persistent_unreadable_queue_stops_safely(self):
        with self.assertRaisesRegex(RuntimeError, "无法连续核实"):
            self.wait([""] * 6)
        self.assertEqual(self.frame.call_count, 6)

    def test_page_change_does_not_run_ocr_or_resume(self):
        self.hit.return_value = False
        with patch("game_packs.sgbh.tasks.report.quest.queue_count") as read, self.assertRaisesRegex(RuntimeError, "城外地图"):
            wait_for_teams(self.reader, self.frame, self.hit, self.stop, self.log)
        read.assert_not_called()

    def test_total_queue_change_stops(self):
        with self.assertRaisesRegex(RuntimeError, "总数变化"):
            self.wait(["1/3", "0/4"])

    def test_stop_interrupts_wait_immediately(self):
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.wait(["1/3"])
        self.assertEqual(self.frame.call_count, 1)
        self.stop.is_set.return_value = True
        self.frame.reset_mock()
        with self.assertRaises(InterruptedError):
            self.wait([])
        self.frame.assert_not_called()

    def test_cross_day_stops_without_reading(self):
        with self.assertRaisesRegex(RuntimeError, "跨日"):
            self.wait([], started_day=date.today() - timedelta(days=1))
        self.frame.assert_not_called()

    def test_session_timeout_stops_without_reading(self):
        with patch("game_packs.sgbh.tasks.report.quest.time.monotonic", side_effect=[0, 86400]):
            with self.assertRaisesRegex(RuntimeError, "本次运行时限"):
                self.wait([])
        self.frame.assert_not_called()

    def test_run_window_or_limit_change_stops_wait(self):
        reason = Mock(side_effect=["", "不在执行时段"])
        with self.assertRaisesRegex(RuntimeError, "不在执行时段"):
            self.wait(["1/3"], reason=reason)
        self.assertEqual(self.frame.call_count, 1)


class HuntWaitTests(unittest.TestCase):
    def test_independent_dispatch_releases_previous_progress_on_new_turn(self):
        self.phone.mode = "background"
        goal = Quest(17,17,40,"支线任务")
        turn = ReportTurn(pending=goal)
        self.task.update(raid3=True, continuous=True, report_turn=turn)
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.recommended",return_value=123))
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.reinforce",return_value=self.frame.return_value))
        with rule_session(replace(load_rules(), bandit_confirm_progress=False)), patch("game_packs.sgbh.tasks.city.construction.run_idle"):
            self.run_hunt(["0/3"]*2,[goal])
        self.assertIsNone(turn.pending)
        self.rules.reserve.assert_called_once()
        self.assertEqual(self.rules.confirm_dispatch.call_count,2)
        self.assertEqual(self.events.count(("tap",236,815)),1)

    def test_unfinished_scan_yields_only_in_plan_and_keeps_pending_march(self):
        from game_packs.sgbh.tasks.report.quest import read_task
        self.phone.mode = "background"
        pending = Quest(18, 17, 40, "支线任务")
        turn = ReportTurn(pending=pending)
        self.task.update(raid3=True, continuous=True, report_turn=turn)
        self.reader.read.side_effect = None
        self.reader.read.return_value = "日常任务"
        self.frame.return_value.fill(220)
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.task_control", return_value=(32,690)))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest._report_home", side_effect=lambda image,*args: image))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.rows", return_value=[]))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.reward_buttons", return_value=[]))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.task_list_view", side_effect=[
            np.full((8,8),i*5,np.uint8) for i in range(16)] * 2))
        hunt(self.task, self.phone, self.rules, self.stop, self.log,
             self.frame, self.hit, self.tap, self.require, self.reader)
        self.assertTrue(turn.deferred)
        self.assertEqual(turn.pending, pending)
        self.assertEqual(self.phone.request.call_count, 15)
        self.rules.reserve.assert_not_called()
        self.rules.confirm_dispatch.assert_not_called()
        self.assertNotIn(unittest.mock.call(30), self.stop.wait.call_args_list)
        with self.assertRaisesRegex(RuntimeError, "16屏"):
            read_task(self.phone, self.reader, self.frame, self.tap, self.stop, self.log, navigate=False)

    def test_plan_never_ignores_unrelated_scan_errors(self):
        self.crash_type()
        self.phone.mode = "background"
        turn = ReportTurn(pending=Quest(18,17,40,"支线任务"))
        self.task.update(raid3=True, continuous=True, report_turn=turn)
        with patch("game_packs.sgbh.tasks.report.quest.read_task", side_effect=RuntimeError("费用不符")):
            with self.assertRaisesRegex(RuntimeError, "费用不符"):
                hunt(self.task, self.phone, self.rules, self.stop, self.log,
                     self.frame, self.hit, self.tap, self.require, self.reader)
        self.assertFalse(turn.deferred)
        self.rules.reserve.assert_not_called()

    def test_side_resume_keeps_final_daily_scan(self):
        from game_packs.sgbh.tasks.report.quest import read_task
        main = Mock(attempted=True,arena_check=None)
        stop,reader = Mock(),Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        daily = np.full((846,476,3),220,np.uint8)
        side = daily.copy()
        current = [side]
        actions = []
        def tap(x,y,delay):
            actions.append(x)
            if x==365:
                current[0] = daily
        reader.read.side_effect = lambda im,box,*a: ("日常任务" if im is daily else "主线任务") if box[0]==172 else ""
        with patch("game_packs.sgbh.tasks.report.quest.task_control",side_effect=lambda im,k:{"tasks":(32,690),"daily":(365,743),"close":(449,90)}[k]):
            read_task(Mock(),reader,lambda:current[0],tap,stop,Mock(),main=main,_resume_main=True)
        self.assertEqual(actions,[32,365,449])
        main.attempt.assert_not_called()

    def test_plan_full_queue_checks_goals_then_yields_without_waiting_or_rescanning(self):
        self.phone.mode="background"
        turn = ReportTurn()
        self.task.update(raid3=True,continuous=True,report_turn=turn)
        with patch("game_packs.sgbh.tasks.city.construction.run_idle"), patch("game_packs.sgbh.tasks.report.quest.queue_count",return_value="3/3"), \
                patch("game_packs.sgbh.tasks.report.quest.read_task",return_value=[Quest(17,0,1)]) as read:
            hunt(self.task,self.phone,self.rules,self.stop,self.log,self.frame,self.hit,
                 self.tap,self.require,self.reader)
        read.assert_called_once()
        self.assertTrue(read.call_args.kwargs["claim_rewards"])
        self.assertIsNotNone(read.call_args.args[7])
        self.assertTrue(turn.deferred)
        self.assertNotIn(unittest.mock.call(30), self.stop.wait.call_args_list)
        self.tap.assert_not_called()
        self.rules.reserve.assert_not_called()

    def test_plan_one_march_then_pending_verification_never_replays_on_unchanged_or_missing_progress(self):
        self.phone.mode = "background"
        turn = ReportTurn()
        self.task.update(raid3=True, continuous=True, report_turn=turn)
        goal = Quest(17,17,40,"支线任务")
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.recommended",return_value=123))
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.reinforce",return_value=self.frame.return_value))
        with patch("game_packs.sgbh.tasks.city.construction.run_idle") as idle:
            self.run_hunt(["0/3"]*2,[goal])
            self.assertEqual(turn.pending, goal)
            self.assertNotIn(unittest.mock.call(55), self.stop.wait.call_args_list)
            for result in (goal, [], goal._replace(source="日常任务",done=18), goal._replace(done=16)):
                self.run_hunt([], [result])
                self.assertTrue(turn.deferred)
                self.assertEqual(turn.pending, goal)
                self.rules.confirm_dispatch.assert_not_called()
            self.rules.reason.return_value = "已达每日上限"
            self.run_hunt([], [goal._replace(done=18)])
        self.assertIsNone(turn.pending)
        idle.assert_called_once()
        self.rules.confirm_dispatch.assert_called_once()
        self.rules.reserve.assert_called_once()
        self.assertEqual(self.events.count(("tap",236,815)), 1)
        self.assertNotIn(unittest.mock.call(30), self.stop.wait.call_args_list)

    def test_plan_retains_completion_seen_before_claim_even_if_scan_was_interrupted(self):
        self.phone.mode = "background"
        goal = Quest(18,39,40,"支线任务")
        turn = ReportTurn(pending=goal)
        self.task.update(raid3=True, continuous=True, report_turn=turn)
        def claim(*args, **kwargs):
            self.assertEqual(args[6:8],(False,None))
            self.assertTrue(kwargs["claim_rewards"])
            kwargs["on_completed"](goal._replace(done=40))
            raise ReportRetry("奖励后画面变化")
        with patch("game_packs.sgbh.tasks.report.quest.read_task", side_effect=claim):
            hunt(self.task,self.phone,self.rules,self.stop,self.log,self.frame,self.hit,
                 self.tap,self.require,self.reader)
        self.assertEqual(turn.pending, goal)
        self.run_hunt([], [[]])
        self.assertIsNone(turn.pending)
        self.assertIsNone(turn.completed_before_claim)
        self.rules.confirm_dispatch.assert_called_once()
        self.rules.reserve.assert_not_called()

    def setUp(self):
        self.enterContext(rule_session(replace(load_rules(), bandit_confirm_progress=True)))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.control", side_effect=lambda im, name: {
            "加级": (404,564), "减级": (71,564), "搜索": (237,641),
            "出征": (236,815), "平均分配": (86,638)}.get(name, (100,400))))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.search_icon", return_value=(45, 490)))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.search_panel", side_effect=iter([False,True]*20)))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.active_plus", return_value=(412, 401)))
        self.task = dict(name="流寇", limit=20)
        self.phone, self.rules, self.stop, self.log = [Mock() for _ in range(4)]
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.rules.reason.return_value = ""
        self.rules.count.return_value = 1
        self.frame, self.tap, self.reader = Mock(), Mock(), Mock()
        # 默认返回固定画面：boost_to_victory 会判定“点击后兵力区域无变化”（加不动）。
        # 需要模拟补兵生效的测试用 side_effect 覆盖为逐帧变化的数组。
        self.frame.return_value = np.full((846, 476, 3), 128, np.uint8)
        self.hit = Mock(side_effect=lambda image, n, *args: n != 35)
        self.targets = repeat(17)
        self.predictions = repeat("胜券在握")
        self.reader.read.side_effect = self.read_label
        def require(ok, message):
            if not ok:
                raise RuntimeError(message)
        self.require = require
        self.events = []
        self.tap.side_effect = lambda x, y, *args: self.events.append(("tap", x, y))
        self.rules.reserve.side_effect = lambda name: self.events.append(("reserve", name))

    def read_label(self, image, box, *args):
        if box == (172,82,92,54):
            return f"流寇等级{next(self.targets)}"
        if box == (295,734,170,50):
            return next(self.predictions)
        if box == (165,805,145,32):
            return "出征、10"
        return ""

    def run_hunt(self, counts, quests, levels=None, locate=None, panel=None):
        if levels:
            self.targets = iter(levels)
        def read_queue(*args):
            count = next(counts_iter)
            self.events.append(("queue", count))
            return count
        def read_task(*args, **kwargs):
            self.events.append(("task",))
            value = next(quests_iter)
            return value if isinstance(value,list) else [value]
        counts_iter, quests_iter = iter(counts), iter(quests)
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=read_queue), patch(
                "game_packs.sgbh.tasks.report.quest.read_task", side_effect=read_task), patch(
                "game_packs.sgbh.tasks.report.quest.stamina", return_value=200), patch("game_packs.sgbh.tasks.report.quest.search_level", return_value=17, side_effect=panel if panel is not None else levels):
            hunt(self.task, self.phone, self.rules, self.stop, self.log,
                 self.frame, self.hit, self.tap, self.require, self.reader,
                 locate=locate)

    def crash_type(self):
        import sys
        from pathlib import Path
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys,"path",[str(device),*sys.path]))
        from browser_connection import PageCrashed
        return PageCrashed

    def test_crash_after_stamina_restarts_from_map(self):
        PageCrashed = self.crash_type()
        self.phone.mode = "background"
        quest = Quest(17,19,40)
        with patch("game_packs.sgbh.tasks.report.quest.open_search",side_effect=PageCrashed("Target crashed")):
            self.run_hunt(["0/3"]*10,[quest,quest._replace(done=40)])
        self.phone.request.assert_called_once_with("recover")
        self.assertEqual(self.events.count(("task",)),2)
        self.rules.reserve.assert_not_called()

    def test_continuous_waiting_rechecks_pending_instead_of_dispatching_twice(self):
        self.task.update(continuous=True, use_free_slot=True)
        self.phone.mode = "background"
        quest = Quest(17,0,1)
        self.run_hunt(["0/3"]*4 + ["3/3","2/3","2/3"] + ["0/3"]*4,
                      [quest, quest, [], quest._replace(done=1)])
        self.assertEqual(self.events.count(("task",)), 4)
        self.assertEqual(self.events.count(("tap",236,815)), 1)
        self.rules.reserve.assert_called_once()
        self.rules.confirm_dispatch.assert_called_once()
        self.assertEqual(self.stop.wait.call_args_list.count(unittest.mock.call(30)), 2)

    def test_missing_report_retries_without_clicking_through_an_unknown_screen(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        self.task.update(continuous=True)
        self.phone.mode = "background"
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", return_value="0/3"), patch(
                "game_packs.sgbh.tasks.report.quest.read_task", side_effect=[ReportRetry("未识别卷轴"),[Quest(17,1,1)]]) as read:
            hunt(self.task, self.phone, self.rules, self.stop, self.log,
                 self.frame, self.hit, self.tap, self.require, self.reader)
        self.assertEqual(read.call_count, 2)
        self.stop.wait.assert_any_call(30)
        self.rules.reserve.assert_not_called()
        self.tap.assert_not_called()

    def test_slot_frees_after_other_march_clears_previous_quest(self):
        self.task.update(continuous=True, use_free_slot=True)
        self.phone.mode = "background"
        self.run_hunt(["2/3"]*2 + ["3/3","2/3","2/3"] + ["2/3"]*4,
                      [Quest(19,0,1), Quest(17,0,1), Quest(17,1,1)])
        self.assertEqual(self.events.count(("task",)), 3)
        self.rules.reserve.assert_called_once()
        self.rules.confirm_dispatch.assert_called_once()

    def test_recheck_slot_after_every_rescan_before_opening_profile(self):
        self.task["use_free_slot"] = True
        quest = Quest(17,0,1)
        self.run_hunt(["2/3"]*2 + ["3/3", "2/3", "2/3"]*2,
                      [quest, quest, quest._replace(done=1)])
        self.assertEqual(self.events.count(("task",)), 3)
        self.tap.assert_not_called()
        self.rules.reserve.assert_not_called()

    def replay_formation_wait(self, before, readings, *, completed=False):
        """A failed formation should not trigger a second search on the old count."""
        self.task.update(use_free_slot=True, initial_formation=True)
        self.predictions = iter(["胜负难料", "胜负难料", "胜券在握"])
        quest = Quest(17, 0, 1)
        reports = [quest] * (1 if completed else 2) + [quest._replace(done=1)]
        self.run_hunt([before]*4 + readings + [readings[-1]]*4, reports, locate=lambda im: None)
        # After the first search, no new search or dispatch before a full rescan.
        search = ("tap", 237, 641)
        first = self.events.index(search)
        rescan = self.events.index(("task",), first)
        self.assertEqual([event[1] for event in self.events[first:rescan] if event[0] == "queue"],
                         readings)
        self.assertNotIn(search, self.events[first+1:rescan])
        self.assertNotIn(("tap", 236, 815), self.events[:rescan])
        if completed:
            self.assertEqual(self.events.count(search), 1)
            self.rules.reserve.assert_not_called()
            self.assertNotIn(("tap", 236, 815), self.events)
        else:
            self.assertEqual(self.events[rescan+1:rescan+3], [("queue", readings[-1])]*2)
            self.assertEqual(self.events.count(search), 2)
            self.assertEqual(self.events.count(("tap", 236, 815)), 1)
            self.rules.reserve.assert_called_once()
            self.rules.confirm_dispatch.assert_called_once()

    def test_retry_when_a_march_returns_during_formation(self):
        self.replay_formation_wait("2/3", ["1/3", "1/3"])

    def test_retry_when_another_march_leaves_with_a_slot_still_free(self):
        self.replay_formation_wait("1/3", ["2/3", "2/3"])

    def test_no_retry_on_unchanged_march_count(self):
        self.task.update(use_free_slot=True, initial_formation=True)
        self.predictions = repeat("胜负难料")
        self.stop.wait.side_effect = lambda delay: self.events.count(("queue", "2/3")) >= 10
        with self.assertRaises(InterruptedError):
            self.run_hunt(["2/3"]*10, [Quest(17,0,1)], locate=lambda im: None)
        self.assertEqual(self.events.count(("task",)), 1)
        self.assertEqual(self.events.count(("tap",237,641)), 1)
        self.rules.reserve.assert_not_called()

    def test_confirmed_full_queue_then_same_number_of_marches_allows_retry(self):
        self.replay_formation_wait("2/3", ["3/3", "3/3", "2/3", "2/3"])

    def test_only_confirmed_full_queue_can_trigger_retry_from_zero_back_to_zero(self):
        self.replay_formation_wait("0/3", ["3/3", "3/3", "0/3", "0/3"])

    def test_one_full_reading_between_idle_counts_does_not_trigger_retry(self):
        self.task.update(use_free_slot=True, initial_formation=True, continuous=True)
        self.phone.mode = "background"
        self.predictions = iter(["胜负难料", "胜负难料", "胜券在握"])
        quest = Quest(17,0,1)
        self.run_hunt(["0/3"]*4 + ["3/3"] + ["0/3"]*6,
                      [quest, quest, quest._replace(done=1)], locate=lambda im: None)
        self.assertEqual(self.events.count(("tap",237,641)), 1)
        self.rules.reserve.assert_not_called()

    def test_transient_changes_do_not_trigger_a_retry(self):
        self.replay_formation_wait("2/3", ["1/3", "2/3", "2/3", "3/3", "2/3", "2/3",
                                           "1/3", "", "1/3", "1/3"])

    def test_interrupted_full_readings_do_not_reset_original_count(self):
        self.replay_formation_wait("2/3", ["3/3", "", "3/3", "2/3", "2/3", "1/3", "1/3"])

    def test_changed_march_count_rescans_before_retrying_a_completed_task(self):
        self.replay_formation_wait("2/3", ["1/3", "1/3"], completed=True)

    def test_changed_march_count_cannot_clear_a_pending_dispatch(self):
        self.task.update(continuous=True, use_free_slot=True, initial_formation=True)
        self.phone.mode = "background"
        quest = Quest(17,0,1)
        self.run_hunt(["1/3"]*4 + ["2/3"]*2 + ["1/3"]*2 + ["2/3"]*2,
                      [quest, quest, quest, quest._replace(done=1)])
        self.assertEqual(self.events.count(("task",)), 4)
        self.assertEqual(self.events.count(("tap",237,641)), 1)
        self.assertEqual(self.events.count(("tap",236,815)), 1)
        self.rules.reserve.assert_called_once()
        self.rules.confirm_dispatch.assert_called_once()

    def test_wait_all_policy_ignores_partial_march_changes_after_formation(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import load_rules, rule_session
        with rule_session(replace(load_rules(), bandit_wait_all=True)):
            self.replay_formation_wait("0/3", ["2/3", "1/3", "1/3", "2/3", "2/3", "0/3", "0/3"])

    def test_search_returns_to_world_with_full_queue_and_no_target_button(self):
        self.task["use_free_slot"] = True
        self.hit.side_effect = lambda image, n, *args: n not in (9, 35)
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.town_button", return_value=True))
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.search_panel", side_effect=[False, True, False]))
        self.run_hunt(["2/3"]*4 + ["3/3", "3/3", "2/3", "2/3"], [Quest(17,0,1), Quest(17,1,1)])
        self.assertEqual(self.events[-2:], [("queue","2/3"), ("task",)])
        self.rules.reserve.assert_not_called()

    def test_rally_takes_last_slot_while_searching(self):
        self.task["use_free_slot"] = True
        self.hit.side_effect = lambda image, n, *args: n not in (10, 35)
        self.enterContext(patch("game_packs.sgbh.tasks.report.quest.queue_offer_close", return_value=(440,255)))
        self.run_hunt(["2/3"]*4 + ["3/3", "2/3", "2/3"], [Quest(17,0,1), Quest(17,1,1)])
        self.assertEqual(self.events.count(("tap",440,255)), 1)
        self.assertEqual(self.events[-2:], [("queue","2/3"), ("task",)])
        self.rules.reserve.assert_not_called()

    def test_changed_queue_offer_stops_without_clicking(self):
        self.hit.side_effect = lambda image, n, *args: n not in (10, 35)
        with patch("game_packs.sgbh.tasks.report.quest.queue_offer_close", side_effect=[(440,255), None]):
            with self.assertRaisesRegex(RuntimeError, "队列弹窗已变化"):
                self.run_hunt(["0/3"]*4, [Quest(17,0,1)])
        self.assertNotIn(("tap",440,255), self.events)
        self.rules.reserve.assert_not_called()

    def test_map_change_before_avatar_prevents_click(self):
        world = self.frame.return_value
        changed = np.zeros_like(world)
        self.frame.side_effect = [world] * 4 + [changed]
        self.hit.side_effect = lambda image, *args: image is world
        with self.assertRaisesRegex(RuntimeError, "查询体力前城外地图已变化"):
            self.run_hunt(["0/3"] * 4, [Quest(17, 26, 40)])
        self.tap.assert_not_called()
        self.rules.reserve.assert_not_called()

    def test_shortage_toast_ends_turn_before_adjustment_or_dispatch(self):
        from game_packs.sgbh.execution.round_audit import verdict
        self.task.update(raid3=True, continuous=True, use_free_slot=True)
        self.phone.mode = "background"
        self.reader.read.side_effect = lambda im, box, *a: (
            "当前兵员 不足" if box == (0,100,476,660) else self.read_label(im,box,*a))
        with patch("game_packs.sgbh.tasks.world.bandit_formation.recommended",return_value=2150000), \
             patch("game_packs.sgbh.tasks.world.bandit_formation.reinforce") as adjust:
            self.run_hunt(["0/3"]*4, [Quest(17,19,40)])
        adjust.assert_not_called()
        self.rules.reserve.assert_not_called()
        self.assertNotIn(("tap",236,815), self.events)
        message = self.log.call_args.args[0]
        self.assertIn("当前兵员不足",message)
        self.assertEqual(verdict([message])[0],"条件不满足")

    def test_crash_on_dispatch_does_not_replay(self):
        self.assert_uncertain_dispatch_stops([Quest(17,19,40)])

    def test_crash_on_dispatch_requires_progress_even_after_main_check(self):
        self.task["raid3"] = True
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.recommended",return_value=123))
        self.enterContext(patch("game_packs.sgbh.tasks.world.bandit_formation.reinforce",return_value=self.frame.return_value))
        with patch("game_packs.sgbh.tasks.report.main_task.MainTask") as main:
            main.return_value.attempted = True
            self.assert_uncertain_dispatch_stops([])

    def assert_uncertain_dispatch_stops(self, recovered):
        PageCrashed = self.crash_type()
        self.phone.mode = "background"
        quest = Quest(17,19,40)
        def click(x,y,*args):
            if (x,y)==(236,815):
                raise PageCrashed("Target crashed")
        self.tap.side_effect = click
        with self.assertRaisesRegex(RuntimeError,"任务进度未增加"):
            self.run_hunt(["0/3"]*10,[quest,recovered])
        self.phone.request.assert_called_once_with("recover")
        self.rules.reserve.assert_called_once()

    def test_default_level_mismatch_never_changes_search_or_dispatches(self):
        for level in (16,18):
            with self.assertRaisesRegex(ReportRetry,"不调整等级"):
                self.run_hunt(["0/3"]*8,[Quest(17,19,40)],panel=[level])
        for point in [(404,564),(71,564),(237,641)]:
            self.assertNotIn(("tap",*point),self.events)
        self.rules.reserve.assert_not_called()

    def test_changed_or_missing_cost_blocks_registration_and_dispatch(self):
        for label in ("出征、15", "出征"):
            self.reader.read.side_effect = ["流寇等级17", "胜券在握", label, "", ""]
            with self.assertRaisesRegex(RuntimeError, "未确认出征消耗"):
                self.run_hunt(["0/3"]*4, [Quest(17, 0, 1)])
        self.rules.reserve.assert_not_called()
        self.assertNotIn(("tap",236,815), self.events)

    def test_covered_cost_does_not_trigger_reinforcements(self):
        self.hit.side_effect = lambda im, n, x, *args: (n,x) != (31,195)
        with patch("infrastructure.frame_diagnostics.failure") as failure, self.assertRaisesRegex(RuntimeError, "未确认出征消耗"):
            self.run_hunt(["0/3"]*4, [Quest(17, 0, 1)])
        failure.assert_called_once()
        self.assertIs(failure.call_args.args[2], self.frame.return_value)
        self.assertIn("按钮", failure.call_args.args[3])
        self.assertNotIn(("tap",86,638), self.events)
        self.assertNotIn(("tap",412,401), self.events)
        self.rules.reserve.assert_not_called()

    def test_policy_can_wait_for_all_marches_and_select_minimum_level(self):
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import load_rules, rule_session
        self.task["use_free_slot"] = True
        policy = replace(load_rules(), bandit_wait_all=True)
        with rule_session(policy):
            self.run_hunt(["1/3"] + ["0/3"]*6, [Quest(17,0,1), Quest(17,1,1)], levels=[17])
        self.assertEqual(self.events[:4], [("queue","1/3"), ("queue","0/3"),
                                          ("queue","0/3"), ("task",)])
        self.assertNotIn(("tap",404,564), self.events)
        self.assertEqual(self.events.count(("tap",236,815)), 1)

    def test_locked_level_does_not_search_lower(self):
        with self.assertRaisesRegex(ReportRetry,"不调整等级"):
            self.run_hunt(["0/3"]*6,[Quest(17,19,40)],panel=[16,16])
        self.assertNotIn(("tap",237,641),self.events)
        self.rules.reserve.assert_not_called()

    def test_locked_target_explains_prerequisite_without_clicking_go(self):
        self.hit.side_effect = lambda im, n, *args: n not in (9, 35)
        self.frame.return_value[260:270,160:300] = (0,0,255)
        self.reader.read.side_effect = None
        self.reader.read.return_value = "需要先讨伐20级的流寇"
        with patch("game_packs.sgbh.tasks.report.quest.full_queue_on_map", return_value=False), self.assertRaisesRegex(
                RuntimeError, "21级流寇未解锁，需.*20级"):
            self.run_hunt(["0/3"]*4,[Quest(21,0,5)], levels=[21])
        self.assertEqual(self.events[-1], ("tap",237,641))
        self.rules.reserve.assert_not_called()

    def test_wrong_search_result_blocks_dispatch(self):
        self.reader.read.return_value = "流寇等级18"
        self.reader.read.side_effect = None
        with self.assertRaisesRegex(RuntimeError,"预期17级"):
            self.run_hunt(["0/3"]*6,[Quest(17,19,40)])
        self.rules.reserve.assert_not_called()

    def test_existing_team_returns_before_reading_task_or_dispatching(self):
        self.run_hunt(["1/3", "0/3", "0/3"], [Quest(17, 1, 1)])
        self.assertEqual(self.events, [("queue", "1/3"), ("queue", "0/3"),
                                       ("queue", "0/3"), ("task",)])
        self.tap.assert_not_called()
        self.rules.reserve.assert_not_called()
        self.log.assert_any_call("流寇任务已完成")

    def test_completed_main_does_not_block_lower_level_or_overlapping_progress(self):
        low = Quest(16, 1, 3, "日常任务")
        high = Quest(17, 39, 40, "支线任务")
        done = Quest(19, 5, 5, "主线任务")
        self.run_hunt(["0/3"] * 6, [[done, low, high],
                      [done, low._replace(done=3), high._replace(done=40)]])
        self.rules.reserve.assert_called_once()

    def test_switch_only_after_confirming_target(self):
        from game_packs.sgbh.tasks.report.quest import select_task
        high = Quest(19, 4, 5, "主线任务")
        low = Quest(17, 13, 40, "支线任务")
        self.assertEqual(select_task([low, high._replace(done=5)], high, True), low)
        with self.assertRaises(RuntimeError):
            select_task([low], high, True)

    def test_dispatch_high_then_low_after_shared_progress(self):
        high = Quest(19, 4, 5, "主线任务")
        low = Quest(17, 38, 40, "支线任务")
        finished = high._replace(done=5)
        self.run_hunt(["0/3"] * 10, [
            [low, high], [finished, low._replace(done=39)],
            [finished, low._replace(done=40)]], levels=[19, 17])
        self.assertEqual(self.rules.reserve.call_count, 2)

    def test_initial_formation_keeps_victory_check(self):
        self.task.update(initial_formation=True)
        self.run_hunt(
            ["1/3", "0/3", "0/3", "0/3", "0/3", "1/3", "0/3", "0/3"],
            [Quest(17, 0, 1), Quest(17, 1, 1)],
        )
        self.assertNotIn(("tap", 86, 638), self.events)
        self.rules.reserve.assert_called_once()

    def test_uncertain_outcome_never_dispatches(self):
        # 平均分配 + 补兵都无法胜券在握，且无在征队伍（兵力池空）→ 停止
        self.hit.side_effect = lambda image, n, *args: n not in (35, 12)
        self.predictions = repeat("胜负难料")
        with self.assertRaisesRegex(RuntimeError, "胜券在握"):
            self.run_hunt(["0/3"] * 5, [Quest(17, 0, 1)])
        self.rules.reserve.assert_not_called()

    def test_reveal_hidden_bandit_tab_then_verify_title_before_searching(self):
        from game_packs.sgbh.tasks.report.quest import reference
        shifted = reference("raid7").copy()
        shifted[697:795] = np.roll(shifted[697:795], -90, axis=1)
        shifted[697:795,-90:] = 0
        seen = []
        def hit(im, n, x, *args):
            if n == 8 and x == 96:
                return "流寇" in seen
            return n != 35
        self.hit.side_effect = hit
        self.phone.mode = "background"
        self.phone.request.side_effect = lambda command:seen.append(command)
        self.frame.side_effect = lambda: reference("raid7") if seen else self.frame.return_value
        def tap(x,y,*args):
            if 5 < x < 80 and 710 < y < 795:
                seen.append("流寇")
            if (x,y) == (237,641):
                seen.append("搜索")
        self.tap.side_effect = tap
        with patch("game_packs.sgbh.tasks.report.quest.open_search",return_value=shifted), patch("game_packs.sgbh.tasks.report.quest.search_panel",return_value=True):
            self.run_hunt(["0/3"]*6,[Quest(17,0,1),Quest(17,1,1)])
        self.assertEqual(seen, ["scrollSearch","流寇","搜索"])
        self.rules.reserve.assert_called_once()

    def test_event_in_first_slot_does_not_hide_second_bandit_tab(self):
        from game_packs.sgbh.tasks.report.quest import game_sample, reference, reveal_bandit_tab
        image = reference("raid7").copy()
        image[690:799] = 0
        image[701:789,112:199] = game_sample("bandit_tab")
        with patch("game_packs.sgbh.tasks.report.quest.search_panel",return_value=True):
            self.assertEqual(reveal_bandit_tab(image,self.phone,self.frame,self.stop,self.log),(155,745))
        self.phone.request.assert_not_called()

    def test_search_carousel_stops_on_panel_change_cancel_or_two_swipes(self):
        from game_packs.sgbh.tasks.report.quest import reveal_bandit_tab
        for panels, cancelled, moves in (([True, False], False, 1),
                                        ([True], True, 1), ([True]*3, False, 2)):
            with self.subTest(cancelled=cancelled, panels=panels):
                phone, stop = Mock(), Mock()
                stop.is_set.return_value = False
                stop.wait.return_value = cancelled
                with patch("game_packs.sgbh.tasks.report.quest.search_panel", side_effect=panels), \
                     patch("game_packs.sgbh.tasks.report.quest.bandit_tab", return_value=None), \
                     self.assertRaises(InterruptedError if cancelled else ReportRetry):
                    reveal_bandit_tab(None, phone, self.frame, stop, self.log)
                self.assertEqual(phone.request.call_args_list, [unittest.mock.call("scrollSearch")] * moves)

    def test_impossible_high_target_yields_to_lower_report_with_independent_victory_check(self):
        high, low = Quest(20,0,5,"主线任务"), Quest(17,39,40,"支线任务")
        self.hit.side_effect = lambda image, n, *args: n not in (35, 12)
        self.task["initial_formation"] = True
        self.predictions = iter(["胜负难料","胜负难料","胜券在握"])
        self.run_hunt(["0/3"]*9, [[high,low],[high,low._replace(done=40)]],
                      levels=[20,17],locate=lambda im:None)
        self.assertEqual(self.events.count(("tap",236,815)),1)
        self.assertEqual(self.rules.reserve.call_count,1)
        self.assertEqual(self.events[-1], ("task",))
        self.assertNotIn(unittest.mock.call("流寇任务已完成"), self.log.call_args_list)

    def test_no_victory_boosts_then_dispatches(self):
        # 平均分配后无胜券在握，点加号补兵后出现 → 出征
        self.predictions = iter(["胜负难料"] * 4 + ["胜券在握"])
        # 逐帧变化的画面 → boost_to_victory 不会误判“加不动”，循环点加号直到胜券在握
        self.frame.side_effect = lambda: np.random.randint(0, 256, (846, 476, 3), dtype=np.uint8)
        self.run_hunt(["0/3"] * 6, [Quest(17, 0, 1), Quest(17, 1, 1)])
        self.rules.reserve.assert_called_once()
        self.assertIn(("tap", 412, 401), self.events)

    def test_locate_plus_overrides_fallback_coordinate(self):
        # locate 动态定位到加号时，点击使用定位坐标而非兜底坐标 (424,399)
        self.predictions = iter(["胜负难料"] * 4 + ["胜券在握"])
        self.frame.side_effect = lambda: np.random.randint(0, 256, (846, 476, 3), dtype=np.uint8)
        locate = Mock(return_value=(400, 380))
        self.run_hunt(["0/3"] * 6, [Quest(17, 0, 1), Quest(17, 1, 1)], locate=locate)
        self.rules.reserve.assert_called_once()
        self.assertIn(("tap", 400, 380), self.events)
        self.assertNotIn(("tap", 424, 399), self.events)

    def test_no_victory_exits_formation_then_dismisses_soft_search_panel(self):
        from game_packs.sgbh.tasks.report.quest import reference
        world = self.frame.return_value
        formation, target = reference("raid10"), reference("raid9")
        self.predictions = repeat("胜负难料")
        self.hit.side_effect = lambda im, n, *args: im is world if n == 34 else n not in (7,35)
        def exhausted(im):
            self.frame.side_effect = [formation, target, world, world]
            return None
        with patch("game_packs.sgbh.tasks.report.quest.open_search", return_value=world), \
                patch("game_packs.sgbh.tasks.report.quest.search_panel", side_effect=lambda im: im is target):
            with self.assertRaisesRegex(RuntimeError, "无在征队伍"):
                self.run_hunt(["0/3"]*5, [Quest(17,0,1)], locate=exhausted)
        x, y = self.tap.call_args.args[:2]
        self.assertTrue(80 <= x <= 112 and 405 <= y <= 440)
        self.rules.reserve.assert_not_called()

    def replay_map_after_formation(self, frames, error):
        self.predictions = repeat("胜负难料")
        def exhausted(im):
            self.tap.reset_mock()
            self.frame.side_effect = frames
            return None
        with self.assertRaisesRegex(RuntimeError, error):
            self.run_hunt(["0/3"]*5, [Quest(17,0,1)], locate=exhausted)
        self.rules.reserve.assert_not_called()

    def test_town_visible_behind_bandit_card_dismisses_once_before_reading_queue(self):
        from game_packs.sgbh.tasks.report.quest import reference
        card, world = reference("raid34"), reference("raid6")
        self.replay_map_after_formation([card, card, world, world], "无在征队伍")
        self.tap.assert_called_once_with(97, 422, 1.5)
        self.assertEqual(self.events[-1], ("queue", "0/3"))

    def test_town_without_bandit_portrait_never_taps_ground(self):
        from game_packs.sgbh.tasks.report.quest import reference
        self.replay_map_after_formation([reference("raid6")]*2, "无在征队伍")
        self.tap.assert_not_called()

    def test_persistent_bandit_card_never_repeats_ground_tap(self):
        from game_packs.sgbh.tasks.report.quest import reference
        self.replay_map_after_formation(repeat(reference("raid34")), "流寇信息卡")
        self.tap.assert_called_once()

    def test_bandit_portrait_without_attack_button_stops_without_a_tap(self):
        from game_packs.sgbh.tasks.report.quest import reference
        card = reference("raid34")
        self.hit.side_effect = lambda im, n, *args: n != 35 and not (im is card and n == 9)
        self.replay_map_after_formation([card], "攻击按钮")
        self.tap.assert_not_called()

    def test_bandit_card_with_obstructed_ground_stops_without_a_tap(self):
        from game_packs.sgbh.tasks.report.quest import reference
        card = reference("raid34").copy()
        card[412:432,87:107] = (10,140,250)
        self.replay_map_after_formation([card], "空白")
        self.tap.assert_not_called()

    def test_returning_march_completed_task_while_waiting_for_victory(self):
        self.hit.side_effect = lambda image, n, *args: n not in (35, 12)
        self.predictions = iter(["胜负难料"] * 6 + ["胜券在握"] * 5)
        self.run_hunt(["0/3"] * 4 + ["1/3", "1/3"] + ["0/3"] * 6,
                      [Quest(17, 0, 1), Quest(17, 1, 1)])
        self.rules.reserve.assert_not_called()
        self.assertNotIn(("tap",236,815), self.events)

    def test_no_victory_waits_for_marching_then_retries(self):
        # 补兵时点加号后兵力区域无变化（加不动），但有在征队伍 → 等归队后重试成功
        self.hit.side_effect = lambda image, n, *args: n not in (35, 12)
        # 首次配兵 + 平均分配 + 补兵3次（判定加不动）消耗前6个，重试时第10个为胜券在握
        self.predictions = iter(["胜负难料"] * 9 + ["胜券在握"])
        self.run_hunt(
            ["0/3"] * 4 + ["1/3", "1/3", "0/3", "0/3"] + ["0/3"] * 4,
            [Quest(17, 0, 1), Quest(17, 0, 1), Quest(17, 1, 1)],
        )
        self.rules.reserve.assert_called_once()

    def test_queue_count_transient_empty_does_not_stop(self):
        # 回地图后前几帧队列 OCR 读空（过渡帧），后续读到有效值 → 不应误报“无法核实”而停止
        self.hit.side_effect = lambda image, n, *args: n not in (35, 12)
        self.predictions = iter(["胜负难料"] * 9 + ["胜券在握"])
        self.run_hunt(
            ["0/3"] * 4 + ["", "1/3", "1/3", "0/3", "0/3"] + ["0/3"] * 4,
            [Quest(17, 0, 1), Quest(17, 0, 1), Quest(17, 1, 1)],
        )
        self.rules.reserve.assert_called_once()

    def test_busy_rows_can_cover_search_icon_while_waiting(self):
        self.hit.side_effect = lambda image, n, *args: n not in (35, 6)
        self.run_hunt(["1/3", "0/3", "0/3"], [Quest(17, 1, 1)])
        self.rules.reserve.assert_not_called()
        self.tap.assert_not_called()

    def test_wait_then_dispatch_and_automatically_continue_next_task(self):
        self.run_hunt(["1/3", "0/3", "0/3"] + ["0/3", "0/3"] +
                      ["1/3"] * 40 + ["0/3", "0/3"] + ["0/3", "0/3"] +
                      ["1/3", "0/3", "0/3"],
                      [Quest(17, 0, 2), Quest(17, 1, 2), Quest(17, 2, 2)])
        self.assertEqual(self.rules.reserve.call_count, 2)
        dispatches = [event for event in self.events if event == ("tap", 236, 815)]
        self.assertEqual(len(dispatches), 2)
        tasks = [i for i, event in enumerate(self.events) if event == ("task",)]
        for index in tasks:
            self.assertEqual(self.events[index - 2:index], [("queue", "0/3"), ("queue", "0/3")])
        self.assertEqual(self.events[0], ("queue", "1/3"))
        self.log.assert_any_call("流寇任务已完成")

    def test_manual_march_updates_task_while_waiting_no_duplicate_dispatch(self):
        self.run_hunt(["0/3", "0/3", "1/3", "0/3", "0/3"],
                      [Quest(17, 0, 1), Quest(17, 1, 1)])
        self.rules.reserve.assert_not_called()
        self.tap.assert_not_called()

    def test_waiting_does_not_register_dispatch_or_click_when_stopped(self):
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.run_hunt(["1/3"], [])
        self.rules.reserve.assert_not_called()
        self.tap.assert_not_called()
        self.phone.click.assert_not_called()

    def test_no_task_progress_after_return_keeps_failure_guard(self):
        with self.assertRaisesRegex(RuntimeError, "任务进度未增加"):
            self.run_hunt(["0/3"] * 4 + ["1/3", "0/3", "0/3"],
                          [Quest(17, 0, 1), Quest(17, 0, 1)])
        self.rules.reserve.assert_called_once_with("流寇")
