import sqlite3
import threading
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.city import healing
from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, HEAL_POLL, current_rules, rule_session
from game_packs.sgbh.navigation.home_actions import MutualHelp
from game_packs.sgbh.policies.plan_settings import poll_options
from game_packs.sgbh.execution.polling import run_poll
from game_packs.sgbh.tasks.report.quest import game_sample, reference
from game_packs.sgbh.execution.round_audit import inventory, verdict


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
        self.d.db = sqlite3.connect(":memory:")
        self.addCleanup(self.d.db.close)
        cfg = poll_options(None, None, BUILDING_ORDER)
        self.assertIn(HEAL_POLL, cfg["items"])
        cfg.update(alliance=False, items=[], healing_configured=True)
        self.assertNotIn(HEAL_POLL, poll_options(cfg, None, BUILDING_ORDER)["items"])
        cfg["items"].append(HEAL_POLL)
        self.assertEqual(list(inventory([], current_rules(), cfg))[-1], ("轮询任务", HEAL_POLL, ""))
        with patch("game_packs.sgbh.execution.polling.run_healing") as run, patch.multiple("game_packs.sgbh.execution.polling", queue_map=lambda _: "城内",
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

    def test_shifted_hospital_action_requires_caption_and_title(self):
        reader = self.d.reader
        im = np.zeros_like(self.page)
        put(im,"menu",164,523)
        reader.labels.return_value = [("21军医所",242,338)]
        reader.read.side_effect = lambda im,box,scale: "军医所" if box[2]==110 else "治疗"
        self.assertEqual(healing.treatment_menu(im,reader),(164,523))
        reader.labels.return_value = [("医馆",242,338)]
        self.assertIsNone(healing.treatment_menu(im,reader))
        put(im,"plaque",242,338)
        self.assertEqual(healing.treatment_menu(im,reader),(164,523))
        for text in ("升级","后备营","立即治疗","治疗中",""):
            reader.read.side_effect = None
            reader.read.return_value = text
            self.assertIsNone(healing.treatment_menu(im,reader))

    def test_cross_behind_hospital_plaque_needs_local_name_and_full_menu(self):
        im = np.zeros_like(self.page)
        put(im,"menu",280,512)
        put(im,"plaque",244,328)
        # The white cross bubble changes the brightness behind the title.
        title = im[319:338,217:272]
        title[:] = title.astype(float)*.6 + 100
        reader = self.d.reader
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,s: "军医所" if box == (188,312,112,32) else ""
        self.assertIsNone(healing.treatment_menu(im))
        self.assertEqual(healing.treatment_menu(im,reader),(280,512))
        reader.read.side_effect = lambda im,box,s: "军医所" if s==4 else "后备营"
        self.assertIsNone(healing.treatment_menu(im,reader))
        reader.read.side_effect = None
        reader.read.return_value = "军医所"
        im[478:547] = 0
        put(im,"menu",160,512)
        self.assertIsNone(healing.treatment_menu(im,reader))

    def test_night_hospital_requires_matching_full_screen_and_local_title(self):
        im = np.zeros_like(self.page)
        put(im,"menu",280,512)
        put(im,"plaque",244,328)
        im[319:338,217:272] //= 2
        reader = self.d.reader
        reader.labels.return_value = [("军医所",245,328),("氵台疗",279,537)]
        reader.read.side_effect = lambda im,b,s: "军医所" if b[2] in (110,112) else "氵台疗"
        with patch.object(healing,"locate",side_effect=lambda im,k,box,score:
                          (280,512) if k=="heal_menu" and score<=.88 else None):
            self.assertEqual(healing.treatment_menu(im,reader),(280,512))
            reader.labels.return_value = [("军医所",150,328)]
            self.assertIsNone(healing.treatment_menu(im,reader))
            reader.labels.return_value = [("军医所",245,328),("军医所",150,328)]
            self.assertIsNone(healing.treatment_menu(im,reader))

    def test_cross_behind_title_requires_exact_narrow_reads_and_full_icon(self):
        im = np.zeros_like(self.page)
        put(im,"menu",280,513)
        put(im,"plaque",244,328)
        im[319:338,217:272] //= 2
        reader = self.d.reader
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,b,s: "军医所" if b==(217,318,56,20) or (b[2]==112 and s==5) else ""
        self.assertEqual(healing.treatment_menu(im,reader),(280,513))
        reader.labels.return_value = [("军医所",150,328)]
        self.assertIsNone(healing.treatment_menu(im,reader))
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,b,s: "军医所" if s==5 else "后备营"
        self.assertIsNone(healing.treatment_menu(im,reader))

    def test_missing_hospital_action_captures_diagnostic_without_submit(self):
        d = self.d
        d.last = np.zeros_like(self.page)
        with patch("game_packs.sgbh.tasks.city.healing.stable",side_effect=[("军医所",(186,373)),None]), \
                patch("infrastructure.frame_diagnostics.failure") as failure, self.assertRaises(healing.Pause):
            healing.open_hospital(d,Mock())
        d.tap.assert_called_once_with(186,373,1)
        failure.assert_called_once()
        self.assertIs(failure.call_args.args[2],d.last)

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
        with patch("game_packs.sgbh.tasks.city.healing.move") as drag:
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
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital",return_value=True):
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

    def late_empty(self, tail):
        # The animation clears on the last frame of the usual six reads.
        d = self.d
        frames = iter([self.page]*2 + [np.zeros_like(self.page)]*5 + [self.empty] + list(tail))
        def frame(delay=0):
            d.last = next(frames, d.last)
            return d.last
        d.frame.side_effect = frame
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital", return_value=True), patch("infrastructure.frame_diagnostics.failure"):
            healing.run_healing(d, Mock())
        self.assertEqual([c.args for c in d.tap.call_args_list], [(238,818,1),(62,818,1)])
        d.record.assert_called_once_with(HEAL_POLL)

    def test_late_empty_after_free_requires_two_further_zero_readings(self):
        self.d.reader.read.side_effect = lambda im,*_: "0/500" if im is self.empty else "20/500"
        self.late_empty([self.empty, self.empty])
        self.d.confirm.assert_called_once_with(self.d.record.return_value)

    def test_late_empty_conflicting_count_stays_pending(self):
        self.d.reader.read.side_effect = lambda im,*_: "1/500" if im is self.empty else "20/500"
        self.late_empty([self.empty]*3)
        self.d.confirm.assert_not_called()

    def test_late_empty_does_not_authorize_ordinary_treatment(self):
        self.ordinary_page()
        read = self.d.reader.read.side_effect
        self.d.reader.read.side_effect = lambda im,*args: "0/86020" if im is self.empty else read(im,*args)
        self.assertEqual(healing.treatment_state(self.d.reader, self.normal)[0], "ordinary")
        self.late_empty([self.empty, self.normal, self.normal])
        self.d.confirm.assert_not_called()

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
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital",return_value=True):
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
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital",return_value=True), self.assertRaises(healing.Pause):
            healing.run_healing(self.d,Mock())
        self.d.record.assert_not_called()
        self.d.tap.assert_not_called()

    def test_pending_respects_disabled_retry(self):
        self.d.has_pending.return_value = True
        with rule_session(replace(current_rules(),retry_free_healing_next_poll=False)):
            self.replay(self.page,self.page)
        self.d.record.assert_not_called()

    def ordinary_page(self):
        self.normal = self.page.copy()
        self.normal[780:] = 0
        put(self.normal, "back", 62, 818)
        self.normal[790:831, 175:298] = (35, 190, 241)
        self.normal[790:831, 319:440] = (212, 158, 42)
        self.running = self.normal.copy()
        self.labels = dict(zip(healing.RESOURCE_BOXES, ("5563.2万/14.3万", "3675.6万/12.6万",
                                                      "1646.5万/2.3万", "1390.8万/4964")))
        self.labels.update({(315,786,127,25): "治疗", (346,813,94,21): "04:28:26",
                            (128,181,193,29): "7924/86020"})

        def read(im, box, scale):
            if im is self.page:
                return "13016/86020"
            if im is self.running:
                return {(108,730,70,28): "治疗中", (326,730,79,28): "04:28:25"}.get(box, "")
            return self.labels.get(box, "")
        self.d.reader.read.side_effect = read
        self.d.frame.side_effect = lambda delay=0: self.d.last

    def test_free_then_timed_treatment_and_no_replay(self):
        self.ordinary_page()
        d, task = self.d, Mock()
        def tap(x, y, delay):
            if x == 238:
                d.last = self.normal
            elif x == 378:
                d.last = self.running
        d.tap.side_effect = tap
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital", return_value=True):
            healing.run_healing(d, task)
            healing.run_healing(d, task)
        self.assertEqual([c.args for c in d.tap.call_args_list], [(238,818,1),(378,801,1),(62,818,1)])
        self.assertEqual([c.args[0] for c in d.record.call_args_list], [HEAL_POLL, healing.RESOURCE_ACTION])
        self.assertEqual(d.confirm.call_count, 2)
        self.assertEqual(healing.resources(d.reader, self.normal), (143000,126000,23000,4964))

    def test_ordinary_unconfirmed_no_repeat_or_speedup(self):
        self.ordinary_page()
        self.assertEqual(self.replay(self.normal, None), "待核实")
        self.d.has_pending.side_effect = lambda key: key == healing.RESOURCE_ACTION
        self.replay(self.normal, None)
        self.replay(self.running, None)
        self.d.record.assert_called_once_with(healing.RESOURCE_ACTION)
        self.d.confirm.assert_not_called()
        self.assertEqual([c.args[0] for c in self.d.tap.call_args_list], [378,62,62,62])

    def test_resource_switch_and_unsafe_controls(self):
        self.ordinary_page()
        with rule_session(replace(current_rules(), resource_healing=False)):
            self.replay(self.normal, None)
        for box, bad in (((315,786,127,25), "立即治疗"), ((315,786,127,25), "加速"),
                         ((346,813,94,21), "00:00:00"), ((346,813,94,21), "04:60:00"),
                         (healing.RESOURCE_BOXES[1], "0/20"), (healing.RESOURCE_BOXES[0], "1万/1万"),
                         (healing.RESOURCE_BOXES[2], "8/"), (healing.RESOURCE_BOXES[3], "4963/4964")):
            with self.subTest(box=box, bad=bad), patch.dict(self.labels, {box: bad}):
                self.replay(self.normal, None)
        self.normal[790:831, 319:440] = (35,190,241)
        self.replay(self.normal, None)
        self.d.record.assert_not_called()
        self.assertTrue(all(c.args[0] == 62 for c in self.d.tap.call_args_list))

    def test_resource_exact_balance_and_unstable_cost(self):
        self.ordinary_page()
        self.labels[healing.RESOURCE_BOXES[3]] = "4964/4964"
        self.assertEqual(healing.resources(self.d.reader, self.normal)[3], 4964)
        def frame(delay=0):
            self.labels[healing.RESOURCE_BOXES[3]] = "4964/" + str(4964 - self.d.frame.call_count % 2)
            return self.normal
        self.d.frame.side_effect = frame
        with patch("game_packs.sgbh.tasks.city.healing.open_hospital", return_value=True), self.assertRaises(healing.Pause):
            healing.run_healing(self.d, Mock())
        self.d.record.assert_not_called()
        self.d.tap.assert_not_called()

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

    def test_alliance_help_exact_text_recheck_and_rearm(self):
        from game_packs.sgbh.navigation.home_actions import home_session, claim_research_help
        im = np.zeros_like(self.page)
        im[350:403,141:321] = (220,140,30)
        reader, click, stop = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        with home_session():
            guard = MutualHelp()
            for text in ("同盟帮助队列", "申请同盟帮助", "同盟帮助100", "加速", "立刻完成", "求助"):
                reader.read.return_value = text
                guard.check(im,reader,lambda:im,click,stop,Mock())
            reader.read.return_value = "同盟帮助"
            with rule_session(replace(current_rules(),home_help=False)):
                guard.check(im,reader,lambda:im,click,stop,Mock())
            guard.check(im,reader,lambda:np.zeros_like(im),click,stop,Mock())
            click.assert_not_called()
            guard.check(im,reader,lambda:im,click,stop,Mock())
            MutualHelp().check(im,reader,lambda:im,click,stop,Mock())
            click.assert_called_once_with(231,376)
            self.assertFalse(claim_research_help((230,377)))
            with patch("game_packs.sgbh.navigation.home_actions._map",return_value="城内"):
                guard.check(np.zeros_like(im),reader,lambda:im,click,stop,Mock())
            guard.check(im,reader,lambda:im,click,stop,Mock())
            self.assertEqual(click.call_count,2)

    def test_hospital_help_not_heading_or_instant_finish(self):
        im = self.page.copy()
        im[780:] = 0
        put(im,"back",62,818)
        im[625:677,130:300] = (220,140,30)
        im[790:831,175:298] = (35,190,241)
        click, log, stop = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader = self.d.reader
        reader.read.return_value = "同盟帮助"
        guard = MutualHelp()
        guard.check(im,reader,lambda:im,click,stop,log)
        click.assert_not_called()
        im[790:831,319:440] = (212,158,42)
        speed = im.copy()
        reader.read.side_effect = lambda frame, box, scale: "加速" if frame is speed else "同盟帮助"
        guard.check(im,reader,lambda:speed,click,stop,log)
        click.assert_not_called()
        frames = iter((im,speed))
        guard.check(im,reader,lambda:next(frames),click,stop,log)
        guard.check(im,reader,lambda:im,click,stop,log)
        click.assert_called_once_with(378,811)
        log.assert_any_call("治疗伤兵 · 已核实同盟帮助切换为加速，不点加速")

    def test_medical_shortcut_above_mail_only(self):
        from game_packs.sgbh.tasks.beacon.beacon import sample
        im = np.zeros_like(self.page)
        im[606:648,420:465] = (38,160,45)
        im[618:642,429:457] = (38,94,172)
        click, log, stop = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader = self.d.reader
        reader.read.side_effect = lambda im,box,s: ("请求帮助" if box==(410,640,66,25)
                                                    else "已为您提供医疗帮助，当前进度1/38")
        guard = MutualHelp()
        with patch("game_packs.sgbh.navigation.home_actions._map",return_value="城内") as scene:
            guard.check(im,reader,lambda:im,click,stop,log)
            im[664:720,419:467] = sample("mail_entry")
            with rule_session(replace(current_rules(),healing_help_shortcut=False)):
                guard.check(im,reader,lambda:im,click,stop,log)
            scene.return_value="城外"
            guard.check(im,reader,lambda:im,click,stop,log)
            click.assert_not_called()
            scene.return_value="城内"
            guard.check(im,reader,lambda:im,click,stop,log)
            guard.check(im,reader,lambda:im,click,stop,log)
            click.assert_called_once_with(443,630)
            log.assert_any_call("治疗伤兵 · 已核实收到医疗帮助或请求发送提示")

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
