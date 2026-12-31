"""Replay treasure controls without retaining player names or portraits."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import cv2

from game_packs.sgbh.policies.gameplay import current_rules, rule_session
from test_beacon import canvas
from test_caravan import Replay
from game_packs.sgbh.tasks.treasure.treasure import ALLY, PERSONAL, _formation, buttons, panel, remaining, visit
from game_packs.sgbh.tasks.treasure.extra_tasks import prepare_start


def board(name=PERSONAL, left=1):
    im = canvas(("back", 64, 805))
    im[0, 0, 0] = left
    x = 34 if name == PERSONAL else 260
    im[287:315, x : x + 42] = 135
    return im


def add_button(im, y, text, stars=0):
    im[y - 18 : y + 18, 360:452] = (14, 196, 60) if text == "领取" else (216, 151, 40)
    im[y, 351, 0] = ["", "领取", "前往", "帮助", "后领取", "购买"].index(text)
    for i in range(stars):
        x = round(406 + (i - (stars - 1) / 2) * 13)
        im[y - 44 : y - 39, x - 3 : x + 4] = (25, 220, 240)
    return im


def text(im, box, *args):
    x, y, _w, _h = box
    if x == 352:
        return ["", "领取", "前往", "帮助", "后领取", "购买"][im[y + 24, 351, 0]]
    return (
        ("可协助盟友次数:" if x == 290 else "今日剩余探宝次数:")
        + str(im[0, 0, 0])
        + "/5"
    )


def labels(im):
    if im[0, 0, 1] == 255:  # High-contrast pass on a blank replay canvas.
        return []
    if im[0, 0, 1]:
        return [
            ("寻宝派遣", 234, 32),
            ("空闲武将", 220, 288),
            ("一键上阵", 98, 788),
            ("开始探宝", 332, 788),
            ("已上阵" + str(im[0, 0, 1] - 1), 288, 375),
        ]
    return [
        ("藏宝阁", 238, 22),
        (PERSONAL, 122, 299),
        ("友宝藏", 362, 299),
        ("可劫掠他人次数:3/3", 371, 250),
    ]


def roster(selected, *cards, total=2):
    im = canvas()
    im[0, 0, 1] = selected + 1
    return im, labels(im)[:-1] + [(f"已上阵{selected}/{total}", 288, 375), *cards]


SHEET = [("采集中", 66, 240), ("行军", 60, 211), ("2/3", 155, 212),
         ("派遣武将", 237, 350), ("寻宝奖励", 237, 392),
         ("精英武将", 62, 629), ("等级:35", 59, 659), ("可选武将", 237, 697),
         ("派遣", 237, 806), ("自动推荐", 409, 808)]


def recommended():
    im = canvas(("back",64,806))
    im[784:832,152:323] = (217,166,62)
    im[515:531,176:192] = (0,60,210)
    im[522:525,179:189] = 255
    for y in (615,645):
        im[y:y+26,16:233] = (27,61,102)
    for x,y in ((200,622),(200,652),(355,805)):
        cv2.line(im,(x,y+6),(x+6,y+12),(88,245,119),4)
        cv2.line(im,(x+6,y+12),(x+18,y),(88,245,119),4)
    return im


class TreasureTests(unittest.TestCase):
    def test_treasure_shortcut_with_red_badge_still_checks_uncovered_icon(self):
        from game_packs.sgbh.tasks.treasure.extra_tasks import treasure_entry
        from game_packs.sgbh.tasks.report.quest import reference
        city = reference("daily/15").copy()
        city[546:574,41:52] = (0,0,235)
        with patch("game_packs.sgbh.tasks.treasure.extra_tasks.queue_map",return_value="城内"):
            self.assertIsNotNone(treasure_entry(city))
            city[546:602,11:52] = 0
            self.assertIsNone(treasure_entry(city))

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            rule_session(
                replace(current_rules(), treasure_dispatch=True, treasure_help=True)
            )
        )

    def replay(self, *frames):
        d = Replay(self.folder, *frames)
        d.reader.read.side_effect = text
        d.reader.labels.side_effect = labels
        self.addCleanup(d.db.close)
        d.frame()
        return d

    def test_wait_for_moving_reward_footer_without_clicking_other_buttons(self):
        from game_packs.sgbh.tasks.treasure.treasure import _dismiss
        title = ("rewards", 238, 190)
        d = self.replay(canvas(title), canvas(title, ("continue",238,822)),
                        canvas(title, ("continue",238,824)), board(ALLY))
        _dismiss(d)
        self.assertEqual(d.taps, [(238,824)])
        d = self.replay(canvas(title), canvas(("continue",238,824)))
        _dismiss(d)
        self.assertFalse(d.taps)

    def test_direct_claim_no_status_label_even_if_no_dispatch_attempts(self):
        im = add_button(board(left=0), 408, "领取")
        done = board(left=0)
        d = self.replay(im, im, done)
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408)])
        self.assertEqual(
            d.db.execute("SELECT state FROM actions").fetchone(), ("confirmed",)
        )

    def test_countdown_costs_and_obscured_tab_are_not_actions(self):
        for name in ("后领取", "购买"):
            im = add_button(board(), 408, name)
            d = self.replay(im)
            visit(d, PERSONAL)
            self.assertFalse(d.taps)
            self.assertIsNone(panel(d.reader, im // 2))
        d.reader.labels.side_effect = None
        d.reader.labels.return_value = labels(im) + [("消耗元宝", 120, 460)]
        self.assertIsNone(panel(d.reader, im))

    def test_no_map_with_five_attempts_is_not_a_dispatch(self):
        d = self.replay(board(left=5))
        d.reader.read.side_effect = lambda im, box, *args: (
            "暂未获得藏宝图" if box[0] == 158 else text(im, box, *args)
        )
        visit(d, PERSONAL)
        self.assertFalse(d.taps)
        self.assertIn("暂未获得藏宝图", d.log.call_args.args[0])

    def test_personal_only_idle_recommended_then_start_and_confirm(self):
        im = add_button(board(), 408, "前往")
        ready, chosen = canvas(), canvas()
        ready[0, 0, 1] = 1
        chosen[0, 0, 1] = 2
        d = self.replay(im, im, ready, ready, chosen, chosen, board(left=0))
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408), (98, 788), (332, 788)])
        self.assertEqual(
            d.db.execute("SELECT kind,state FROM actions").fetchone(),
            ("个人宝藏前往", "confirmed"),
        )
        r = Mock()
        for caution in ("元宝", "使用道具", "召回", "支付", "行军中"):
            r.labels.return_value = labels(chosen) + [(caution, 82, 411)]
            self.assertIsNone(_formation(r, chosen))

    def test_go_before_claim_fill_first_idle_slots_then_recheck_rewards(self):
        im = add_button(add_button(board(), 408, "领取"), 520, "前往")
        reward = add_button(board(left=0), 408, "领取")
        first, second, third = ("空闲", 70, 455), ("空闲", 185, 452), ("空闲", 64, 590)
        ready, a = roster(0, third, second, first)
        one, b = roster(1, third, second, ("已选", 70, 455))
        full, c = roster(2, third)
        frames = {id(ready): a, id(one): b, id(full): c}
        d = self.replay(im, im, ready, ready, one, one, full, full,
                        reward, reward, reward, board(left=0))
        d.reader.labels.side_effect = lambda screen: frames.get(id(screen)) or labels(screen)
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 520), (70, 455), (185, 452), (332, 788), (405, 408)])
        self.assertEqual(d.db.execute("SELECT kind,state FROM actions ORDER BY rowid").fetchall(),
                         [("个人宝藏前往", "confirmed"), ("个人宝藏领取", "confirmed")])

    def test_first_go_row_survives_blank_four_times_ocr(self):
        im = add_button(add_button(board(),407,"前往"),506,"前往")
        reader = Mock()
        reader.read.side_effect = lambda f,b,s: "" if b[1]==383 and s==4 else text(f,b,s)
        self.assertEqual(buttons(reader,im,PERSONAL),[("前往",407,0),("前往",506,0)])

    def test_blank_small_go_needs_two_agreeing_native_reads(self):
        from browser_connection import GameFrame
        im = add_button(board(),407,"前往").view(GameFrame)
        im.native = im.copy()
        reader = Mock()
        for native,expected in ((["前往","前往"],[("前往",407,0)]),(["前往","购买"],[])):
            reader.read.side_effect = ["","","",*native]
            self.assertEqual(buttons(reader,im,PERSONAL),expected)

    def test_startup_handles_map_or_intermediate_board_without_dispatch(self):
        from game_packs.sgbh.tasks.report.quest import reference
        sheet,tab,city = recommended(),board(),reference("daily/15")
        for screens,expected in (((sheet,sheet,city),[(64,806)]),
                                 ((sheet,sheet,tab,tab,city),[(64,806),(64,805)]),
                                 ((city,),[])):
            d = self.replay(screens[0],*screens)
            d.reader.labels.side_effect = lambda f: SHEET if f is sheet else labels(f)
            prepare_start(d)
            self.assertEqual(d.taps,expected)
            self.assertIs(d.last,city)

    def test_delayed_sheet_is_not_the_world_map_and_does_not_replay_go(self):
        sheet,world = recommended(),canvas()
        first = add_button(board(),408,"前往")
        d = self.replay(first,first,world,world,sheet,sheet,board(left=0))
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet else [] if f is world else labels(f)
        visit(d,PERSONAL)
        self.assertEqual(d.taps,[(405,408),(237,808)])
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(),("confirmed",))

    def test_startup_waits_for_sheet_after_blank_capture_and_tolerates_missed_read(self):
        from game_packs.sgbh.tasks.report.quest import reference
        sheet, city, blank = recommended(),reference("daily/15"),canvas()
        d = self.replay(blank,blank,sheet,blank,sheet,sheet,city)
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet else []
        prepare_start(d)
        self.assertEqual(d.taps,[(64,806)])
        self.assertIs(d.last,city)

    def test_startup_can_also_leave_an_already_open_treasure_board(self):
        from game_packs.sgbh.tasks.report.quest import reference
        tab, city = board(),reference("daily/15")
        d = self.replay(tab,tab,tab,city)
        prepare_start(d)
        self.assertEqual(d.taps,[(64,805)])
        self.assertIs(d.last,city)

    def test_startup_leaves_interrupted_resource_search_without_replaying_search(self):
        from game_packs.sgbh.tasks.report.quest import reference
        search, world = reference("daily/30"), reference("daily/34")
        d = self.replay(search,search,search,world)
        prepare_start(d)
        self.assertEqual(d.taps,[(97,422)])
        self.assertIs(d.last,world)

    def test_loading_header_is_not_a_loaded_list(self):
        from game_packs.sgbh.tasks.treasure.extra_tasks import run_treasure, treasure_entry
        from game_packs.sgbh.tasks.report.quest import reference
        loading = canvas(("back",64,806))
        city = reference("daily/15")
        im, done = add_button(board(left=0),408,"领取"),board(left=0)
        d = self.replay(city,city,city,loading,loading,im,im,done,done,done,city)
        d.reader.labels.side_effect = lambda f: [("藏宝阁",238,22)] if f is loading else labels(f)
        run_treasure(d,False,(PERSONAL,))
        self.assertEqual(d.taps,[treasure_entry(city),(405,408),(64,805)])

    def test_checked_recommendation_dispatches_one_hero_despite_empty_optional_slots(self):
        im, sheet = add_button(board(),408,"前往"), recommended()
        d = self.replay(im,im,sheet,sheet,board(left=0))
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet else labels(f)
        visit(d,PERSONAL)
        self.assertEqual(d.taps,[(405,408),(237,808)])
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(),("confirmed",))

    def test_recommended_requires_selected_hero_all_checks_and_enabled_button(self):
        reader = Mock()
        reader.labels.return_value = SHEET
        reader.read.return_value = ""
        self.assertEqual(_formation(reader,recommended()),("自动派遣",(237,808),1,None))
        for x,y,w,h in [(170,510,30,26),(190,615,40,26),(190,645,40,26),
                        (345,790,34,40),(145,778,185,62)]:
            im = recommended()
            im[y:y+h,x:x+w] = (0,0,220)
            self.assertIsNone(_formation(reader,im))
        with rule_session(replace(current_rules(),treasure_auto_recommend=False)):
            self.assertIsNone(_formation(reader,recommended()))
        for warning in ("支付元宝","门票","召回","采集中","已上阵0/3"):
            reader.labels.return_value = SHEET + [(warning,150,650)]
            self.assertIsNone(_formation(reader,recommended()))

    def test_changed_recommendation_never_dispatches_and_map_return_rechecks_count(self):
        from game_packs.sgbh.tasks.report.quest import reference
        sheet = recommended()
        im = add_button(board(),408,"前往")
        changed = sheet.copy()
        changed[645:671,190:233] = 0
        d = self.replay(im,im,sheet,changed)
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet or f is changed else labels(f)
        visit(d,PERSONAL)
        self.assertEqual(d.taps,[(405,408)])
        world = reference("daily/15")
        d = self.replay(im,im,sheet,sheet,world,world,board(left=0))
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet else labels(f)
        visit(d,PERSONAL)
        self.assertEqual(d.taps[:2],[(405,408),(237,808)])
        self.assertEqual(len(d.taps),3)
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(),("confirmed",))

    def test_world_between_personal_and_ally_reopens_only_the_board(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.treasure.extra_tasks import treasure_entry
        world, personal, ally = reference("daily/15"), board(), board(ALLY,left=0)
        d = self.replay(world,world,personal,personal,ally)
        visit(d,ALLY)
        self.assertEqual(d.taps, [treasure_entry(world), (352,300)])
        self.assertEqual(d.db.execute("SELECT COUNT(*) FROM actions").fetchone(), (0,))
        d = self.replay(world,canvas())
        visit(d,ALLY)
        self.assertFalse(d.taps)

    def test_reopening_sheet_rechecks_remaining_instead_of_blind_dispatch(self):
        from game_packs.sgbh.tasks.treasure.extra_tasks import run_treasure
        from game_packs.sgbh.tasks.report.quest import reference
        sheet, empty = recommended(),board(left=0)
        d = self.replay(sheet,sheet,sheet,empty,empty,reference("daily/15"))
        d.reader.labels.side_effect = lambda f: SHEET if f is sheet else labels(f)
        with patch("game_packs.sgbh.tasks.treasure.extra_tasks.wait_ready",side_effect=lambda b,frame,*a,**kw:frame()):
            run_treasure(d,False,(PERSONAL,))
        self.assertEqual(d.taps,[(64,806),(64,805)])

    def test_dispatch_popup_skips_busy_first_card_and_ignores_bottom_tab(self):
        im = add_button(board(), 408, "前往")
        ready, one, full = canvas(), canvas(), canvas()
        frames = {id(ready): 0, id(one): 1, id(full): 2}
        def read(screen):
            if id(screen) not in frames:
                return labels(screen)
            return [
                ("派遣武将", 238, 126), ("可派出2名武将", 230, 185),
                (f"已选择武将:{frames[id(screen)]}", 215, 560),
                ("已出征", 55, 302), ("空闲", 155, 300), ("空闲", 255, 301),
                ("派遣", 237, 651), ("寻宝", 293, 810),
            ]
        d = self.replay(im, im, ready, ready, one, one, full, full, board(left=0))
        d.reader.labels.side_effect = read
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408), (155, 300), (255, 301), (237, 651)])
        self.assertEqual(d.db.execute("SELECT state FROM actions").fetchone(), ("confirmed",))

    def test_high_contrast_recovers_short_labels_but_preserves_warnings(self):
        reader = Mock()
        counter = [("已选择武将:0/2", 236, 237)]
        contrast = [("派遣武将", 238, 152), ("已选择武将:0/2", 235, 238),
                    ("空闲", 84, 417), ("派遣", 238, 669)]
        reader.labels.side_effect = [counter, contrast, counter + [("门票", 82, 642)], contrast,
                                     counter, contrast + [("已选择武将:1/2", 235, 240)]]
        self.assertEqual(_formation(reader, canvas()), ("选将", (84, 417), 0, 2))
        self.assertIsNone(_formation(reader, canvas()))
        self.assertIsNone(_formation(reader, canvas()))

    def test_dispatch_popup_rejects_ambiguous_or_unsafe_choices(self):
        reader = Mock()
        lines = [("派遣武将", 238, 118), ("派遣", 238, 695), ("空闲", 180, 389)]
        for other in ("已选0/0", "已选2/1", "可派出3名武将", "已选0/2", "支付", "召回"):
            reader.labels.return_value = lines + [("已选0/1", 224, 211), (other, 224, 318)]
            if other in ("已选0/0", "已选2/1"):
                reader.labels.return_value = lines + [(other, 224, 318)]
            self.assertIsNone(_formation(reader, canvas()), other)
        reader.labels.return_value = lines + [("已选0/1", 224, 211)]
        with rule_session(replace(current_rules(), treasure_prefer_list=False)):
            self.assertIsNone(_formation(reader, canvas()))

    def test_claim_still_allowed_when_go_unavailable(self):
        for left, enabled in ((0, True), (8, True), (1, False)):
            im = add_button(add_button(board(left=left), 408, "前往"), 520, "领取")
            d = self.replay(im, im, board(left=left))
            with rule_session(replace(current_rules(), treasure_dispatch=enabled)):
                visit(d, PERSONAL)
            self.assertEqual(d.taps, [(405, 520)])

    def test_late_go_overrides_claim_but_pending_dispatch_does_not(self):
        claim = add_button(board(), 408, "领取")
        both = add_button(claim.copy(), 516, "前往")
        d = self.replay(claim, both, both, canvas())
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 516)])
        d = self.replay(both, both, board())
        d.record(PERSONAL + "前往")
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408)])

    def test_no_second_selection_or_dispatch_if_first_pick_unconfirmed(self):
        im = add_button(board(), 408, "前往")
        ready, a = roster(0, ("空闲", 70, 455), ("空闲", 185, 455))
        d = self.replay(im, im, ready, ready, ready, ready)
        d.reader.labels.side_effect = lambda screen: a if screen is ready else labels(screen)
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408), (70, 455)])
        self.assertEqual(d.count("个人宝藏前往"), 0)

    def test_uncertain_submission_stays_pending(self):
        im = add_button(board(), 408, "领取")
        d = self.replay(im, im, im)
        visit(d, PERSONAL)
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408)])
        self.assertEqual(
            d.db.execute("SELECT state FROM actions").fetchone(), ("pending",)
        )

    def test_unchanged_treasure_count_blocks_second_dispatch(self):
        im = add_button(board(), 408, "前往")
        chosen = canvas()
        chosen[0, 0, 1] = 2
        d = self.replay(im, im, chosen, chosen, im)
        visit(d, PERSONAL)
        visit(d, PERSONAL)
        self.assertEqual(d.taps, [(405, 408), (332, 788)])
        self.assertEqual(
            d.db.execute("SELECT kind,state FROM actions").fetchone(),
            ("个人宝藏前往", "pending"),
        )

    def test_ally_help_closes_reward_without_sending_emotes(self):
        im = add_button(board(ALLY), 392, "帮助", 3)
        reward = canvas(("rewards", 238, 190), ("continue", 238, 803))
        d = self.replay(im, im, im, reward, reward, board(ALLY, 0))
        visit(d, ALLY)
        self.assertEqual(d.taps, [(405, 392), (238, 803)])
        self.assertEqual(
            d.db.execute("SELECT state FROM actions").fetchone(), ("confirmed",)
        )

    def test_obscured_help_text_still_needs_ally_icon_and_labeled_count(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        r = Mock()
        im = board(ALLY)
        r.read.return_value = "助盟友次数:3/3"
        self.assertIsNone(remaining(r, im, ALLY))
        im[216:234,295:319] = game_sample("ally_help")
        self.assertEqual(remaining(r, im, ALLY),3)
        r.read.return_value = "劫掠他人次数:3/3"
        self.assertIsNone(remaining(r, im, ALLY))

    def test_missing_help_count_rejects_robbery_count(self):
        r = Mock()
        for value in (
            "可劫掠他人次数:3/3",
            "3/3",
            "可协助盟友次数:4/3",
            "可协助盟友次数:0/0",
        ):
            r.read.return_value = value
            self.assertIsNone(remaining(r, board(ALLY), ALLY))
        im = add_button(board(ALLY, 0), 392, "帮助", 3)
        d = self.replay(im)
        visit(d, ALLY)
        self.assertFalse(d.taps)
        d.browser.request.assert_not_called()

    def test_help_scans_down_then_returns_to_first_equal_highest(self):
        low = add_button(board(ALLY), 392, "帮助", 2)
        high = add_button(board(ALLY), 392, "帮助", 4)
        high[380:620, 25:300] = 180
        add_button(high, 490, "帮助", 4)
        add_button(high, 589, "帮助", 3)
        d = self.replay(low, high, high, low, low, high, high, board(ALLY, 0))
        visit(d, ALLY)
        self.assertEqual(d.taps, [(405, 392)])
        self.assertEqual(
            [c.kwargs["direction"] for c in d.browser.request.call_args_list],
            ["down", "down", "up", "up", "down"],
        )
        self.assertEqual(
            d.db.execute("SELECT state FROM actions").fetchone(), ("confirmed",)
        )

    def test_treasure_header_fallback_needs_title_and_both_tabs(self):
        im = board(ALLY,1)
        reader = Mock()
        reader.labels.return_value = [(PERSONAL,122,299),(ALLY,362,299)]
        reader.read.return_value = "藏宝阁"
        self.assertEqual(panel(reader,im),ALLY)
        reader.labels.return_value.append(("消耗元宝",183,412))
        self.assertIsNone(panel(reader,im))

    def test_delayed_help_count_needs_two_new_frames(self):
        from game_packs.sgbh.tasks.treasure.treasure import recheck_help
        d = self.replay(board(ALLY,1),board(ALLY,0),board(ALLY,0))
        entry = d.record("盟友宝藏帮助")
        d.db.execute("INSERT INTO ally_help_counts VALUES(?,?,?)",(entry,d.day,1))
        recheck_help(d)
        self.assertFalse(d.has_pending("盟友宝藏帮助"))
        self.assertEqual(d.taps,[])

    def test_recheck_persists_before_click_and_requires_two_matching_frames(self):
        before = add_button(board(ALLY,3),392,"帮助",3)
        d = self.replay(before,before,before,board(ALLY,3))
        visit(d,ALLY)
        self.assertTrue(d.has_pending("盟友宝藏帮助"))
        self.assertEqual(d.db.execute("SELECT before_count FROM ally_help_counts").fetchone(),(3,))
        after = add_button(board(ALLY,2),392,"帮助",2)
        add_button(after,490,"帮助",4)
        changed = self.replay(after,board(ALLY,3))
        visit(changed,ALLY)
        self.assertTrue(changed.has_pending("盟友宝藏帮助"))
        self.assertEqual(changed.taps,[])
        again = self.replay(after,after,after,after,board(ALLY,1))
        visit(again,ALLY)
        self.assertEqual(again.taps,[(405,490)])
        self.assertFalse(again.has_pending("盟友宝藏帮助"))

    def test_disabled_help_or_changing_row_never_tapped(self):
        im = add_button(board(ALLY), 392, "帮助", 3)
        d = self.replay(im, im, board(ALLY))
        with rule_session(replace(current_rules(), treasure_help=False)):
            visit(d, ALLY)
        d.browser.request.assert_not_called()
        visit(d, ALLY)
        self.assertFalse(d.taps)
        self.assertFalse(buttons(d.reader, board(ALLY), ALLY))
