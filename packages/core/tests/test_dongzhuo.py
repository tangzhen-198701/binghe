from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from game_packs.sgbh.tasks.daily.daily import Daily, run
from game_packs.sgbh.tasks.events.dongzhuo import run_dongzhuo
from game_packs.sgbh.policies.gameplay import load_rules, rule_session
from test_beacon import canvas


class DongTests(unittest.TestCase):
    def setUp(self):
        self.screens = {
            "menu": canvas(("dong_title", 97, 202)),
            "event": canvas(("dong_event", 234, 155), ("dong_go", 237, 694)),
            "target": canvas(("dong_attack", 239, 302), ("dong_target", 202, 99)),
            "team": canvas(),
        }
        self.left = 5
        self.done = 0
        self.delay = 0
        self.sent = []
        self.clicks = []
        self.troops = "军队容量:81300/81300"
        self.time = ".00:00:30"
        self.d = d = Daily(Mock(), Mock(), Path(self.enterContext(TemporaryDirectory())), log=Mock())
        self.addCleanup(d.db.close)
        self.show("menu")
        d.hit = lambda n, *args: self.page == "team" and n == 33
        d.home = lambda: self.page == "target"
        d.menu = lambda: self.page == "menu"
        d.frame = lambda delay=0: d.last
        d.tap = self.tap
        d.reader.read.side_effect = self.read
        self.enterContext(patch("game_packs.sgbh.tasks.events.dongzhuo.daily_point", return_value=(30, 455)))
        self.enterContext(patch("game_packs.sgbh.tasks.events.dongzhuo.queue_offer_close", return_value=None))
        self.full = self.enterContext(patch("game_packs.sgbh.tasks.events.dongzhuo.full_queue_on_map", return_value=False))

    def show(self, page):
        self.page = page
        self.d.last = self.screens[page]
        return self.d.last

    def read(self, im, box, scale):
        return {
            (9, 215): f"讨伐董卓进度:{self.done}/5",
            (152, 252): f"剩余讨伐次数:{self.left}/5",
            (162, 75): "目标:董卓", (5, 708): self.troops,
            (181, 778): self.time, (180, 806): "出征",
        }[box[:2]]

    def tap(self, x, y, *args):
        self.clicks.append((x, y))
        if (x, y) == (237, 814):
            self.assertEqual(self.page, "team")
            self.sent.append(self.left)
            if not self.delay:
                self.left -= 1
                self.done += 1
            return self.show("menu")
        if (x, y) == (30, 455) and self.delay:
            self.delay -= 1
            if not self.delay:
                self.left -= 1
                self.done += 1
        return self.show({(97, 242): "event", (237, 694): "target", (239, 302): "team",
                          (30, 455): "menu", (64, 805): "target"}[(x, y)])

    def test_damage_notice_during_return_does_not_replay_dispatch(self):
        self.left, self.done = 1, 4
        self.screens["notice"] = canvas()
        def tap(x,y,*args):
            if (x,y) == (441,286):
                return self.show("menu")
            self.tap(x,y,*args)
            if (x,y) == (237,814):
                self.show("notice")
        self.d.tap = tap
        with patch("game_packs.sgbh.tasks.events.dongzhuo.record_close",side_effect=lambda r,im:(441,286) if self.page=="notice" else None):
            run_dongzhuo(self.d)
        self.assertEqual(self.sent,[1])
        self.assertEqual(self.d.db.execute("SELECT departed,confirmed FROM dong_marches").fetchone(),(1,1))

    def test_lagging_counter_reserves_slots_and_reconciles_together(self):
        self.delay = 99
        self.left, self.done = 3, 2
        self.d.frame = Mock(side_effect=lambda delay=0: self.d.last)
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [3, 3, 3])
        self.assertFalse(any(c.args == (10,) for c in self.d.frame.call_args_list))
        run_dongzhuo(self.d)
        self.assertEqual(len(self.sent), 3)
        self.done = 5
        run_dongzhuo(self.d)
        self.assertEqual(self.d.db.execute("SELECT SUM(confirmed) FROM dong_marches").fetchone(), (3,))

    def test_full_then_free_before_previous_march_scores(self):
        self.delay = 99
        self.left, self.done = 2, 3
        self.full.side_effect = [False, True, False]
        self.d.frame = Mock(side_effect=lambda delay=0: self.d.last)
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [2, 2])
        self.assertEqual(sum(c.args == (10,) for c in self.d.frame.call_args_list), 1)

    def test_queue_offer_on_attack_closes_without_reserving_slot(self):
        self.left, self.done = 1, 4
        def tap(x, y, *args):
            if (x, y) == (239, 302) and (440, 250) not in self.clicks:
                self.clicks.append((x, y))
                return self.show("offer")
            if (x, y) == (440, 250):
                self.clicks.append((x, y))
                return self.show("target")
            return self.tap(x, y, *args)
        self.screens["offer"] = canvas()
        self.d.tap = tap
        with patch("game_packs.sgbh.tasks.events.dongzhuo.queue_offer_close", side_effect=lambda r, im:
                   (440, 250) if self.page == "offer" else None):
            run_dongzhuo(self.d)
        self.assertEqual(self.clicks.count((440, 250)), 1)
        self.assertEqual(self.clicks.count((239, 302)), 2)
        self.assertEqual(self.sent, [1])

    def test_legacy_pending_requires_progress(self):
        self.d.db.execute("CREATE TABLE dong_marches(day TEXT, before_count INTEGER, "
                          "confirmed INTEGER DEFAULT 0, PRIMARY KEY(day,before_count))")
        self.d.db.execute("INSERT INTO dong_marches VALUES(?,5,0)", (self.d.day,))
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [])
        self.left, self.done = 4, 1
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [4, 3, 2, 1])

    def test_no_queue_retries_when_disabled(self):
        self.full.return_value = True
        with rule_session(replace(load_rules(), dongzhuo_queue_retries=0)):
            run_dongzhuo(self.d)
        self.full.assert_called_once()
        self.assertEqual(self.sent, [])

    def test_no_card_full_queue_exhausted_or_unexpected_counter(self):
        for self.left in (0, 6, "2/3", "?", -1):
            run_dongzhuo(self.d)
        self.left = 2
        self.full.return_value = True
        run_dongzhuo(self.d)
        self.assertNotIn((239, 302), self.clicks)
        self.d.reader.labels.return_value = []
        self.d.last = canvas()
        self.clicks.clear()
        run_dongzhuo(self.d)
        self.assertEqual(self.clicks, [])

    def test_return_to_top_when_menu_was_scrolled(self):
        from game_packs.sgbh.tasks.events.dongzhuo import _card
        self.d.last = canvas()
        self.d.reader.labels.return_value = []
        self.d.browser.request.side_effect = lambda *args, **kw: self.show("menu")
        self.assertEqual(_card(self.d), ((97,242),0))
        self.d.browser.request.assert_called_once_with("scrollDaily", direction="down")

    def test_retry_if_card_finishes_moving_after_queue_check(self):
        from game_packs.sgbh.tasks.events.dongzhuo import _card
        self.d.reader.read.side_effect = lambda *args:"讨伐董卓进度:2/5"
        with patch("game_packs.sgbh.tasks.events.dongzhuo._visible_title",side_effect=[(97,202),(97,240),(97,241)]):
            self.assertEqual(_card(self.d),((97,280),2))
        self.assertFalse(self.clicks)

    def test_changed_art_requires_stable_title_and_progress(self):
        from game_packs.sgbh.tasks.events.dongzhuo import _card
        self.d.last = canvas()
        self.done = 4
        self.d.reader.labels.return_value = [("群雄讨董",97,202)]
        self.assertEqual(_card(self.d), ((97,242),4))
        self.d.reader.labels.side_effect = [[("群雄讨董",97,202)],[("每日任务",97,202)]]
        self.assertIsNone(_card(self.d))
        self.d.reader.labels.side_effect = None
        self.d.reader.read.side_effect = None
        self.d.reader.read.return_value = "切磋次数:4/5"
        self.assertIsNone(_card(self.d))
        self.assertEqual(self.clicks, [])

    def test_changed_reading_no_dispatch(self):
        def conflict(im, box, scale):
            if box[:2] == (152, 252) and scale == 5:
                return "剩余讨伐次数:3/5"
            return self.read(im, box, scale)
        self.d.reader.read.side_effect = conflict
        run_dongzhuo(self.d)
        self.assertNotIn((239, 302), self.clicks)

    def test_no_empty_or_paid_march(self):
        self.troops = "军队容量:0/81300"
        run_dongzhuo(self.d)
        self.troops, self.time = "军队容量:3200/48000", "消耗5"
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.clicks.count((64, 805)), 2)

    def test_history_record_is_specific_to_dong(self):
        from game_packs.sgbh.tasks.events.dongzhuo import _damage_record
        d = Mock(last=canvas(("allytask_cross",440,275)))
        d.reader.read.side_effect = ["历史新纪录","对董卓造成10万伤害","确定"]
        self.assertTrue(_damage_record(d))
        d.reader.read.side_effect = ["历史新纪录","其他活动"]
        self.assertFalse(_damage_record(d))

    def test_returning_troops_change_capacity_separator(self):
        self.troops = "军队容量·20563/80970"
        run_dongzhuo(self.d)
        self.assertEqual(self.sent, [5,4,3,2,1])

    def test_submission_timeout_protected_before_click(self):
        def timeout(x, y, *args):
            if (x, y) == (237, 814):
                raise TimeoutError
            self.tap(x, y)
        self.d.tap = timeout
        with self.assertRaises(TimeoutError):
            run_dongzhuo(self.d)
        self.show("menu")
        run_dongzhuo(self.d)
        self.assertEqual(self.clicks.count((239, 302)), 1)

    def test_daily_selection_and_preview(self):
        policy = load_rules()
        self.assertTrue(policy.dongzhuo)
        d = Mock()
        d.home.return_value = d.in_city.return_value = False
        d.menu.return_value = True
        d.scan.return_value = {}
        with patch("game_packs.sgbh.navigation.web_ready.wait_ready"), patch("game_packs.sgbh.navigation.home_actions.daily_entry"), \
                patch("game_packs.sgbh.tasks.daily.daily.daily_targets", return_value=({}, [])), patch("game_packs.sgbh.tasks.events.dongzhuo.run_dongzhuo") as event:
            run(d, True, ("农舍",), dongzhuo=True)
            run(d, False, ("农舍",))
            run(d, False, ("演武场",), dongzhuo=True)
            with rule_session(replace(policy, dongzhuo=False)):
                run(d, False, ("农舍",), dongzhuo=True)
            event.assert_not_called()
            run(d, False, ("农舍",), dongzhuo=True)
            event.assert_called_once_with(d)
