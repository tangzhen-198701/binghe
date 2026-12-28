import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

import healing
from gameplay import BUILDING_ORDER, HEAL_POLL, current_rules, rule_session
from home_actions import MutualHelp
from plan_settings import poll_options
from polling import run_poll
from quest import game_sample, reference
from round_audit import inventory, verdict


def put(im, name, x, y):
    icon = game_sample("heal_"+name)
    h, w = icon.shape[:2]
    im[y-h//2:y-h//2+h, x-w//2:x-w//2+w] = icon


class HospitalTests(unittest.TestCase):
    def setUp(self):
        self.page = np.zeros((846,476,3), np.uint8)
        for name, x, y in (("title",238,110), ("back",62,818), ("slider",340,300), ("free",238,818)):
            put(self.page, name, x, y)
        self.empty = self.page.copy()
        self.empty[200:700] = 0
        put(self.empty, "empty", 238, 410)
        self.d = Mock(stop=threading.Event())
        self.d.reader.read.return_value = "1/100"
        self.d.has_pending.return_value = False
        self.d.last = self.page

    def test_choices_and_polling(self):
        cfg = poll_options(None, None, BUILDING_ORDER)
        self.assertIn(HEAL_POLL, cfg["items"])
        cfg.update(alliance=False, items=[], healing_configured=True)
        self.assertNotIn(HEAL_POLL, poll_options(cfg, None, BUILDING_ORDER)["items"])
        cfg["items"].append(HEAL_POLL)
        self.assertIn(("轮询任务", HEAL_POLL, ""), inventory([], current_rules(), cfg))
        with patch("polling.run_healing") as run, patch.multiple("polling", queue_map=lambda _: "城内",
                _collapse=lambda _: None, welcome=lambda _: False, gift_result=lambda _: None,
                return_to_town=Mock(), dismiss=Mock()):
            with rule_session(replace(current_rules(), free_healing=False)):
                run_poll(self.d, cfg, ":memory:", Mock())
                run.assert_not_called()
            run_poll(self.d, cfg, ":memory:", Mock())
            run.assert_called_once()

    def test_entrances_and_menu(self):
        for x in (34,445):
            im = np.zeros_like(self.page)
            put(im,"entry",x,645)
            self.assertEqual(healing.shortcut(im), (x,645))
        im = np.zeros_like(self.page)
        put(im,"bubble",185,296)
        self.assertEqual(healing.building(self.d.reader,im),(185,364))
        put(im,"menu",278,523)
        self.assertIsNone(healing.treatment_menu(im))
        put(im,"plaque",242,338)
        self.assertEqual(healing.treatment_menu(im),(278,523))

    def test_town_drag_then_verify_building_before_treatment(self):
        city = reference("raid35").copy()
        hospital = city.copy()
        put(hospital, "bubble", 186, 305)
        menu = np.zeros_like(city)
        put(menu, "plaque", 242, 338)
        put(menu, "menu", 278, 523)
        d = self.d
        d.reader.labels.return_value = []
        d.frame.side_effect = [city, city, hospital, hospital, menu, menu]
        with patch("healing.move") as drag:
            self.assertTrue(healing.open_hospital(d, Mock()))
        drag.assert_called_once()
        self.assertEqual([c.args for c in d.tap.call_args_list], [(186,373,1),(278,523,1)])

    def test_mutual_help_disappearing_before_tap_and_disabled_rule(self):
        im = reference("raidqueue")
        gone = im.copy()
        gone[710:774,259:320] = 0
        click, stop = Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        guard = MutualHelp()
        guard.check(im,self.d.reader,lambda:gone,click,stop,Mock())
        with rule_session(replace(current_rules(),home_help=False)):
            guard.check(im,self.d.reader,lambda:im,click,stop,Mock())
        click.assert_not_called()

    def test_zero_over_capacity_disabled_or_missing_row(self):
        for value in ("0/100", "12/10", "1", "3/0", "B/9", ""):
            self.d.reader.read.return_value = value
            self.assertEqual(healing.treatment_state(self.d.reader, self.page), ("blocked",))
        self.d.reader.read.return_value = "1/1"
        self.assertEqual(healing.treatment_state(self.d.reader,self.page), ("ready",1,(238,818)))
        dim = self.page.copy()
        dim[780:,150:] = dim[780:,150:] * .7
        self.assertEqual(healing.treatment_state(self.d.reader,dim), ("blocked",))
        for region in (slice(250,350),slice(780,846)):
            im = self.page.copy()
            im[region,150:] = 0
            self.assertEqual(healing.treatment_state(self.d.reader,im), ("blocked",))

    def replay(self, start, after):
        d = self.d
        d.last = start
        d.frame.side_effect = lambda delay=0: d.last
        def tap(x,y,delay):
            if x == 238:
                d.last = after
        d.tap.side_effect = tap
        with patch("healing.open_hospital",return_value=True):
            healing.run_healing(d,Mock())
        return verdict([" ".join(map(str,c.args)) for c in d.report.call_args_list])[0]

    def test_no_wounded_back_only(self):
        self.assertEqual(self.replay(self.empty,None),"条件不满足")
        self.d.tap.assert_called_once_with(62,818,1)
        self.d.record.assert_not_called()

    def test_free_once_and_verify(self):
        self.assertEqual(self.replay(self.page,self.empty),"有成功记录")
        self.d.confirm.assert_called_once()
        self.assertEqual(self.d.tap.call_count,2)

    def test_unchanged_and_next_poll(self):
        self.assertEqual(self.replay(self.page,self.page),"待核实")
        self.d.has_pending.return_value = True
        self.assertEqual(self.replay(self.page,self.page),"待核实")
        self.assertEqual(self.d.record.call_count,2)
        self.d.confirm.assert_not_called()
        self.assertEqual(self.d.tap.call_count,4)

    def test_pending_retry_once_per_poll_and_only_on_stable_free_button(self):
        d,task = self.d,Mock()
        d.has_pending.return_value = True
        d.frame.return_value = self.page
        with patch("healing.open_hospital",return_value=True):
            healing.run_healing(d,task)
            healing.run_healing(d,task)
        self.assertEqual(sum(c.args[0]==238 for c in d.tap.call_args_list),1)
        d.record.assert_called_once()
        d.reader.read.return_value = "0/100"
        self.replay(self.page,self.page)
        d.record.assert_called_once()

    def test_pending_does_not_retry_fluctuating_wounded_count(self):
        self.d.has_pending.return_value = True
        self.d.frame.return_value = self.page
        self.d.reader.read.side_effect = ["1/100","2/100"] * 3
        with patch("healing.open_hospital",return_value=True), self.assertRaises(healing.Pause):
            healing.run_healing(self.d,Mock())
        self.d.record.assert_not_called()
        self.d.tap.assert_not_called()

    def test_pending_respects_disabled_retry(self):
        self.d.has_pending.return_value = True
        with rule_session(replace(current_rules(),retry_free_healing_next_poll=False)):
            self.replay(self.page,self.page)
        self.d.record.assert_not_called()

    def test_any_scene_mutual_help(self):
        im = np.zeros_like(self.page)
        im[353:406,141:320] = (220,140,30)
        reader, click, stop = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        guard = MutualHelp()
        for label in ("同盟互助队列","加速","同盟互助","同盟互助"):
            reader.read.return_value = label
            guard.check(im,reader,lambda:im,click,stop,Mock())
        click.assert_called_once_with(230,379)
        town = reference("raidqueue")
        guard.check(town,reader,lambda:town,click,stop,Mock())
        guard.check(town,reader,lambda:town,click,stop,Mock())
        self.assertEqual(click.call_count,2)

    def test_any_scene_free_requires_whole_button_and_no_price(self):
        im = np.zeros_like(self.page)
        im[350:406,145:315] = (25,185,52)
        reader, click, stop = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        guard = MutualHelp()
        for text in ("免费礼包","免费立即治疗","免费","免費","免費"):
            reader.read.return_value = text
            reader.labels.return_value = [(text,230,375)]
            if text == "免费":
                reader.labels.return_value.append(("100",250,395))
            guard.check(im,reader,lambda:im,click,stop,Mock())
        click.assert_called_once_with(230,378)
