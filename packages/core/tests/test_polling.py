import sqlite3
import threading
import unittest
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.city import academy
from game_packs.sgbh.tasks.city import city_build
from game_packs.sgbh.execution import polling
from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, CAMPAIGN_POLL, HEAL_POLL, MAIL_POLL, MARCH_POLL, QUEUE_OPTIONS, WORK_POLL, current_rules
from game_packs.sgbh.execution.runner import PollTimer, run_task_plan


class Handoff(unittest.TestCase):
    def test_visit_never_restores_manual_decision(self):
        from game_packs.sgbh.tasks.daily.daily import ManualDecision
        d, restore = Mock(), Mock()
        cfg = dict(items=[], order=BUILDING_ORDER, alliance=True)
        with patch.object(polling, "welcome", return_value=False), \
             patch.object(polling, "gift_result", return_value=False), \
             patch.object(polling, "queue_map", return_value="城内"), \
             patch.object(polling, "_collapse", return_value=None), \
             patch.object(polling, "run_alliance", side_effect=ManualDecision("保留界面")):
            with self.assertRaises(ManualDecision):
                polling.run_poll(d, cfg, ":memory:", restore)
        restore.assert_not_called()
        d.tap.assert_not_called()

    def test_outer_poll_preserves_manual_decision(self):
        from contextlib import nullcontext
        import sys
        from game_packs.sgbh.tasks.daily.daily import ManualDecision
        from pathlib import Path
        device = Path(__file__).resolve().parents[2] / "device"
        self.enterContext(patch.object(sys, "path", [str(device), *sys.path]))
        from game_packs.sgbh.execution.plan_executor import TaskExecutor
        owner = Mock(profiles=Path("."))
        owner.daily_session.return_value = nullcontext(None)
        with patch.object(polling, "run_poll", side_effect=ManualDecision("保留界面")):
            with self.assertRaises(ManualDecision):
                TaskExecutor.polling_step(owner, None, {"items": []})
        owner.restore_map.assert_not_called()


class Timing(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.events = []
        self.stop = threading.Event()
        self.timer = PollTimer(self.stop, lambda: self.events.append(self.now), 300, clock=lambda:self.now)

    def wait(self, delay):
        self.now += delay
        return False

    def test_idle_deadline_and_long_round_coalescing(self):
        self.timer.wait(299, self.wait)
        self.assertEqual(self.events, [])
        self.timer.wait(601, self.wait)
        self.assertEqual(self.events, [300, 600, 900])
        self.now = 1900
        self.timer.wait(60, self.wait)
        self.assertEqual(self.events, [300, 600, 900, 1900])
        self.assertEqual(self.now, 1960)
        self.stop.set()
        self.now = 2900
        self.timer.check()
        self.assertEqual(len(self.events), 4)

    def test_five_groups_finish_before_due_poll(self):
        def run(number, report):
            for item in current_rules().task_order:
                self.events.append(item)
                self.now += 130
            if number == 2:
                self.stop.set()
        def wait(*args):
            self.wait(args[-1])
        with patch("game_packs.sgbh.execution.runner._wait_between_reports", side_effect=wait):
            run_task_plan({}, None, None, ":memory:", self.stop, Mock(), run, interval=60, poll=self.timer)
        groups = list(current_rules().task_order)
        self.assertEqual(self.events, [*groups, 650, *groups])

    def test_slow_poll_does_not_restart_normal_wait(self):
        self.now = 300
        self.timer.callback = lambda: self.wait(80)
        self.timer.wait(60, self.wait)
        self.assertEqual(self.now, 380)
        self.assertEqual(self.timer.due, 600)

    def test_late_wakeup_checks_before_another_round(self):
        self.timer.wait(299, lambda delay: self.wait(delay + 2))
        self.assertEqual(self.events, [301])

    def test_standalone_can_be_stopped(self):
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = True
        timer = PollTimer(stop, self.timer.callback, 300, immediate=True, clock=lambda:self.now)
        timer.standalone()
        self.assertEqual(self.events, [0])
        stop.wait.assert_called_once_with(300)


class QueueChecks(unittest.TestCase):
    def test_priority_search_recovers_once_only_after_rechecking_free_slot(self):
        from game_packs.sgbh.tasks.report.quest import ReportRetry
        task = Mock(stop=threading.Event())
        task.reader.labels.return_value = []
        phone = Mock()
        order = ("火炉","步兵营","居民房")
        with patch("game_packs.sgbh.tasks.city.city_build.idle_build",return_value=(203,221)) as slot, \
             patch("game_packs.sgbh.tasks.city.city_build._drawer_top",return_value=True) as drawer, \
             patch("game_packs.sgbh.tasks.city.city_build.build_recommendation",return_value=(("民居庚",19),(409,356))), \
             patch("game_packs.sgbh.tasks.city.city_build.queue_map",return_value="城内"), \
             patch("game_packs.sgbh.tasks.city.city_build.find_building",side_effect=city_build.CityViewChanged("地图变化")) as find, \
             patch("infrastructure.frame_diagnostics.failure"),patch("game_packs.sgbh.tasks.city.city_build._submit") as submit:
            with self.assertRaises(ReportRetry):
                city_build.run_build(task,phone,None,order,True)
            self.assertEqual(find.call_count,2)
            self.assertEqual(drawer.call_count,2)
            task.recover_map.assert_called_once()
            self.assertEqual(find.call_args.args[2],order[:2])
            slot.reset_mock()
            slot.side_effect = [(203,221)]*2 + [None]*3
            with patch("game_packs.sgbh.tasks.city.city_build.occupied_slots",return_value="00:01:02、点击解锁"):
                city_build.run_build(task,phone,None,order,True)
            self.assertEqual(find.call_count,3)
            submit.assert_not_called()

    def test_research_menu_failure_preserves_last_frame_without_resubmitting(self):
        task = Mock()
        task.stop.wait.return_value = False
        task.last_image = task.frame.return_value = "unconfirmed"
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with patch.multiple(academy, _drawer_top=lambda *_:"idle",
                            find_research_row=lambda *_:("空闲中",(202,367)),
                            academy_menu=lambda *_:None), patch("game_packs.sgbh.tasks.city.academy.failure") as failure:
            academy.run_research(task, Mock(), db)
        task.click.assert_called_once_with((202,367), 2)
        failure.assert_called_once_with(task.log, "研究", "unconfirmed", "点击队列箭头后未确认太学院研究入口")
        self.assertIsNone(db.execute("SELECT * FROM research_pending").fetchone())

    def test_research_heading_without_row_scrolls_and_rechecks(self):
        task, phone = Mock(), Mock()
        task.stop.wait.return_value = task.stop.is_set.return_value = False
        task.last_image = "heading"
        def frame():
            task.last_image = "row" if phone.request.called else "heading"
            return task.last_image
        task.frame.side_effect = frame
        task.reader.labels.return_value = [("研究队列",39,559)]
        with patch.multiple(academy, _collapse=lambda im:(251,382), queue_map=lambda im:"城内",
                            research_row=lambda r,im:("空闲中",(202,367)) if im=="row" else None):
            self.assertEqual(academy.find_research_row(task, phone, "heading"),("空闲中",(202,367)))
        phone.request.assert_called_once_with("scrollTown",direction="down")

    def test_research_row_requires_book_status_and_matching_arrow(self):
        reader = Mock()
        reader.read.side_effect = lambda im,b,*a: "研究队列" if b[1]==343 else "空闲中"
        with patch.multiple(academy, _collapse=lambda im:(251,382), queue_map=lambda im:"城内",
                            icon=lambda *a:(30,367)), patch("game_packs.sgbh.tasks.city.academy._find") as find:
            find.side_effect = lambda im,key,*a:(202,367) if key=="shortcut" else None
            self.assertEqual(academy.research_row(reader,None),("空闲中",(202,367)))
            find.side_effect = lambda *a:(202,320)
            self.assertIsNone(academy.research_row(reader,None))
            reader.read.side_effect = lambda im,b,*a: "研究队列" if b[1]==343 else "01:00:00"
            self.assertEqual(academy.research_row(reader,None),("研究中",None))
            for timer,expected in (("1天11:54:43",("研究中",None)),("1天24:54:43",None),("1天11:54",None)):
                reader.read.side_effect = lambda im,b,*a: "研究队列" if b[1]==343 else timer
                self.assertEqual(academy.research_row(reader,None),expected)

    def test_claim_intent_does_not_count_as_success(self):
        from game_packs.sgbh.execution.round_audit import verdict
        self.assertEqual(verdict(["训兵 · 优先领取弓兵营已完成的士兵",
                                  "训兵 · 弓兵营领取或定位结果不明，等待复查"])[0],"待核实")

    def test_visible_furnace_needs_no_zoom_and_hidden_one_is_verified_after_pan(self):
        task = Mock(stop=threading.Event(), city_zoomed_out=False)
        phone = Mock()
        task.reader.labels.return_value = [("火炉级", 198, 355)]
        with patch("game_packs.sgbh.tasks.city.city_build.queue_map",return_value="城内"), patch("game_packs.sgbh.tasks.city.city_build._collapse",return_value=None), \
                patch.object(task.stop, "wait", return_value=False):
            self.assertEqual(city_build.find_building(task,phone,BUILDING_ORDER), "火炉")
            phone.request.assert_not_called()
            task.click.assert_called_once_with((198,355), 1.2)
            task.reader.labels.side_effect = [[], [("厨房", 88, 263)]] + [[("火炉", 200, 320)]]*3
            self.assertEqual(city_build.find_building(task,phone,BUILDING_ORDER), "火炉")
            self.assertTrue(task.city_zoomed_out)
            self.assertEqual([c.kwargs["direction"] for c in phone.request.call_args_list], ["out","left"])
            task.click.assert_called_with((200,320), 1.2)

    def test_centered_building_can_be_selected_to_read_its_name(self):
        task = Mock(stop=threading.Event(),city_zoomed_out=False)
        task.reader.labels.return_value = []
        with patch("game_packs.sgbh.tasks.city.city_build.queue_map",return_value="城内"), patch("game_packs.sgbh.tasks.city.city_build._collapse",return_value=None), \
                patch("game_packs.sgbh.tasks.city.city_build.selected_building",return_value="铁矿"):
            self.assertEqual(city_build.find_building(task,Mock(),("铁矿",),inspect_unlabelled=True),"铁矿")
        task.click.assert_called_once_with((238,400),1.2)

    def test_map_reward_logs_hint_only_for_treasure(self):
        d = Mock()
        image = np.zeros((846,476,3), np.uint8)
        with patch("game_packs.sgbh.execution.polling.on_entry",side_effect=lambda *args,on_reward:on_reward(image)):
            d.reader.read.return_value = "1分钟"
            polling.home_shortcuts(d,True,False)
            d.report.assert_not_called()
            d.reader.read.return_value = "藏宝图"
            polling.home_shortcuts(d,True,False)
            d.report.assert_called_once()
            self.assertIn("可以前往寻宝", d.report.call_args.args[0])

    def test_reordered_buildings_and_aliases(self):
        r = Mock()
        r.labels.return_value = [("民居丁等级19", 280, 180), ("火炉20级", 90, 216),
                                 ("太学院19级", 144, 391), ("升至21级", 300, 357),
                                 ("伐木厂", 111, 169), ("火炉", 462, 70)]
        with patch("game_packs.sgbh.tasks.city.city_build.queue_map", return_value="城内"), patch("game_packs.sgbh.tasks.city.city_build._collapse", return_value=None):
            rows = city_build.visible(r, None, BUILDING_ORDER)
            self.assertEqual([x[1] for x in rows], ["火炉","太学院","伐木厂","民居丁"])
            self.assertEqual(city_build.visible(r,None,BUILDING_ORDER[::-1])[0][1], "民居丁")

    def test_busy_menu_requires_same_building_and_nearby_captions(self):
        reader = Mock()
        reader.labels.return_value = [("21太学院",240,184),("加速",280,393),("立刻完成",198,401)]
        with patch("game_packs.sgbh.tasks.city.city_build.menu",return_value=None), patch("game_packs.sgbh.tasks.city.city_build.radial",return_value=None):
            self.assertEqual(city_build.building_action(reader,None,"太学院")[0],"加速")
            self.assertIsNone(city_build.building_action(reader,None,"都督府"))
            reader.labels.return_value.pop()
            self.assertIsNone(city_build.building_action(reader,None,"太学院"))

    def test_housing_guide_needs_same_full_building_and_upper_arrow(self):
        from game_packs.sgbh.tasks.report.report_build import Progress
        reader,im = Mock(),np.zeros((846,476,3),np.uint8)
        identity = ("民居己",19)
        with patch("game_packs.sgbh.tasks.city.city_build.recommended",return_value=None), \
             patch("game_packs.sgbh.tasks.city.construction.housing_guide",return_value=(identity,345)), \
             patch("game_packs.sgbh.tasks.report.report_build.progress") as bar:
            for x in (411,412):
                bar.return_value = Progress(identity,309,True,(x,352))
                self.assertEqual(city_build.build_recommendation(reader,im),(identity,(409,352)))
            for bad in (Progress(("民居甲",19),309,True,(411,352)),
                        Progress(("民居己",20),309,True,(411,352)),
                        Progress(identity,300,False,(238,656)),
                        Progress(identity,309,True,(411,469)),None):
                bar.return_value = bad
                self.assertIsNone(city_build.build_recommendation(reader,im))

    def test_unreadable_recommendation_captured_before_map_recovery(self):
        task = Mock()
        task.reader.labels.return_value = []
        panel, city = object(), object()
        task.last_image = panel
        task.frame.side_effect = lambda: task.last_image
        with patch("game_packs.sgbh.tasks.city.city_build.idle_build",return_value=(202,264)), \
             patch("game_packs.sgbh.tasks.city.city_build._stable",side_effect=[(202,264),None]), \
             patch("game_packs.sgbh.tasks.city.city_build.queue_map",return_value=None), \
             patch("game_packs.sgbh.tasks.city.city_build._back",side_effect=lambda t:setattr(t,"last_image",city)), \
             patch("game_packs.sgbh.tasks.city.city_build.find_building",return_value=None), \
             patch("infrastructure.frame_diagnostics.failure") as failure:
            city_build.run_build(task,Mock(),None,("火炉","居民房"),False,page=True)
        self.assertIs(failure.call_args_list[0].args[2],panel)
        task.click.assert_called_once_with((202,264),2.5)

    def test_lower_recommendation_then_busy_then_normal_upgrade(self):
        from game_packs.sgbh.tasks.city.construction import Upgrade
        task = Mock()
        task.stop.wait.return_value = task.policy.remember_buildings = False
        task.reader.labels.return_value = []
        task.frame.side_effect = lambda: len(task.click.call_args_list)
        def guide(reader, frame):
            if frame == 1:
                return ("民居己",19),(409,356)
        def action(reader, frame, name):
            if frame == 2:
                return "加速",(280,363)
            if frame == 3 and name == "都督府":
                return "升级",(238,510)
        offer = Upgrade(("都督府",21),(347,788),(),())
        with patch.multiple(city_build, idle_build=Mock(return_value=(202,264)),
                            recommended=guide, building_action=action,
                            queue_map=Mock(return_value="城内"), _collapse=Mock(return_value=None),
                            upgrade_panel=Mock(return_value=offer)), \
                patch("game_packs.sgbh.tasks.city.city_build.find_building",side_effect=["太学院","都督府"]) as find, \
                patch("game_packs.sgbh.tasks.city.city_build._submit") as submit:
            city_build.run_build(task,Mock(),None,("研究所","都督府","居民房"),True,page=True)
        self.assertEqual([call.args[2] for call in find.call_args_list],[("研究所","都督府"),("都督府",)])
        self.assertEqual([call.args[0] for call in task.click.call_args_list],
                         [(202,264),(238,311),(238,477),(238,510)])
        submit.assert_called_once()
        self.assertEqual(submit.call_args.args[3],offer)

    def test_furnace_shortage_does_not_refill(self):
        from game_packs.sgbh.tasks.city.construction import Upgrade
        task = Mock()
        task.reader.labels.return_value = []
        task.stop.wait.return_value = False
        task.policy.remember_buildings = False
        guided = (("火炉", 21), (409,380))
        offer = Upgrade(guided[0], (347,788), ("wood",), ("wood",))
        with patch("game_packs.sgbh.tasks.city.city_build._drawer_top",return_value=True), patch("game_packs.sgbh.tasks.city.city_build.idle_build",return_value=(193,264)), \
                patch("game_packs.sgbh.tasks.city.city_build.recommended",return_value=guided),patch("game_packs.sgbh.tasks.city.city_build.upgrade_panel",return_value=offer):
            city_build.run_build(task, Mock(), None, BUILDING_ORDER, True)
        self.assertEqual([c.args[0] for c in task.click.call_args_list], [(193,264),(409,380)])

    def test_military_priority_and_locked_or_full(self):
        im = np.full((846,476,3), (0,110,250), np.uint8)
        circles = np.array([[(335,130,45),(116,129,45),(94,320,45)]],np.float32)
        reader = Mock()
        reader.read.return_value = "1/5"
        with patch("game_packs.sgbh.tasks.city.academy.tab",return_value=2),patch("cv2.HoughCircles",return_value=circles):
            self.assertEqual(academy.candidate(reader,im,2)[0],(116,182))
            im[130:219,61:165] = 155
            self.assertEqual(academy.candidate(reader,im,2)[0],(335,183))
            for reader.read.return_value in ("满级","5/5","未知","6/5"):
                self.assertIsNone(academy.candidate(reader,im,2))

    def research(self, end, expected):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        task = Mock()
        task.stop.wait.return_value = False
        task.stop.is_set.return_value = False
        state = "idle"
        events = []
        transitions = {"idle":"menu", "menu":"race", "race":"race_offer", "race_offer":"short",
                       "short":"race_detail", "race_detail":"race_again", "race_again":"army",
                       "army":"offer","offer":end, "short2":"detail", "detail":"done",
                       "help":"still","still":"done","auto":"done","done":"city"}
        def click(p,delay):
            nonlocal state
            events.append((state,p))
            state = transitions[state]
        def capture():
            task.last_image = state
            return state
        task.frame.side_effect = capture
        task.click.side_effect = click
        panels = {"race_offer":("研究", (439,110), (347,620)), "offer":("研究",(439,137),(347,640)),
                  "race_detail":("研究",(439,110),(347,620)), "detail":("研究",(439,137),(347,640)),
                  "short":("缺资源",(439,87),None), "short2":("缺资源",(439,82),None),
                  "help":("研究中",(439,111),(348,618)), "auto":("研究中",(439,111),(348,618)),
                  "still":("研究中",(439,111),None)}
        task.reader.read.return_value = "六韬图"
        task.reader.labels.return_value = [("加速",348,618)]
        with patch.multiple(academy, _drawer_top=lambda *_:"idle",find_research_row=lambda *_:("空闲中",(202,532)),
                            academy_menu=lambda *_:(319,399), tree=lambda s:s in ("race","race_again","army","done"),
                            dialog=panels.get, tab=lambda s:0 if s in ("army","done") else 1,
                            scroll_tree=lambda *_:False, _find=lambda *_:None,
                            read_offer=lambda r,s:academy.Offer("测试", (), (), panels[s][2]),

                            candidate=lambda *args:((99,119),(1,5)) if not args[-1] else None, locate=lambda *a:(64,807)):
            academy.run_research(task,Mock(),db)
        self.assertEqual([s for s,p in events], ["idle","menu","race","race_offer","short",
                         "race_detail","race_again","army","offer",*expected])
        self.assertEqual(events[4][1], (439,87))
        self.assertEqual(events[6][1], (82,736))
        self.assertEqual(events[-1][1], (64,807))
        self.assertEqual(bool(db.execute("SELECT * FROM research_pending").fetchone()), end=="done")

    def test_research_shortage_falls_back_and_closes_both_popups(self):
        with patch("game_packs.sgbh.tasks.city.academy.current_rules", return_value=Mock(research_order=("角逐","内政"))):
            self.research("short2", ["short2","detail","done"])

    def test_research_success_auto_and_manual_close(self):
        self.research("help", ["help","still","done"])
        self.research("auto", ["auto","done"])
        self.research("done", ["done"])

    def test_recruit_poll_respects_selection_and_uses_daily_entry(self):
        d = Mock()
        config = dict(items=["免费招募"], order=BUILDING_ORDER, alliance=False)
        with patch.multiple(polling,queue_map=lambda *_:"城内", _collapse=lambda *_:None,
                            welcome=lambda *_:False,gift_result=lambda *_:None), \
                patch.object(polling,"daily_actions",return_value="follow") as actions, \
                patch.object(polling,"daily_targets") as scan:
            polling.run_poll(d,config,":memory:",Mock())
            polling.run_poll(d,dict(config,items=[]),":memory:",Mock())
            actions.assert_called_once_with(d,current_rules(),("招募",))
            d.recruit_complete.return_value = True
            polling.run_poll(d,config,":memory:",Mock())
            scan.assert_called_once_with(d,(),0,current_rules(),"follow")

    def test_late_welcome_before_training_requires_two_frames_and_city(self):
        for check, after, clicks, visits in (
                ("welcome","city",1,1), ("changed","city",0,0),
                ("city","city",0,0), ("welcome","welcome",1,0)):
            with self.subTest(check=check, after=after):
                d = Mock()
                d.last = "city"
                d.frame.side_effect = ["city", check]
                d.tap.side_effect = lambda *_: setattr(d,"last",after)
                def drawer(task, phone):
                    task.last_image = "welcome"
                    return "rows" if d.tap.called else None
                train = Mock()
                with patch.multiple(polling, welcome=lambda im: im in ("welcome","changed"),
                        control=lambda im,_: (236,659) if im=="welcome" else (220,650),
                        queue_map=lambda im: "城内" if im=="city" else None,
                        gift_result=lambda *_:None, _collapse=lambda *_:None, dismiss=Mock(),
                        training_page=drawer, collect_and_train=train, return_to_town=Mock()):
                    polling.run_poll(d,dict(items=["领兵续训"],order=BUILDING_ORDER,alliance=False),
                                     ":memory:",Mock())
                self.assertEqual(d.tap.call_count, clicks)
                self.assertEqual(train.call_count, visits)

    def test_healing_returns_to_town_after_deferred_campaign(self):
        d, restore = Mock(), Mock()
        d.db = sqlite3.connect(":memory:")
        self.addCleanup(d.db.close)
        config = dict(items=[HEAL_POLL, CAMPAIGN_POLL, HEAL_POLL], order=BUILDING_ORDER, alliance=False)
        steps = []
        restore.side_effect = lambda: steps.append("恢复地图")
        with patch.multiple(polling, queue_map=lambda *_:"城外", _collapse=lambda *_:None,
                            welcome=lambda *_:False, gift_result=lambda *_:None, dismiss=Mock(),
                            run_campaign=Mock(side_effect=polling.Pause("讨伐 · 未确认入口")),
                            return_to_town=lambda *_:steps.append("进城"),
                            run_healing=lambda *_:steps.append("治疗")):
            polling.run_poll(d, config, ":memory:", restore)
        self.assertEqual(steps, ["恢复地图", "进城", "治疗"])

    def test_alliance_build_train_research_and_gift_in_order(self):
        d = Mock()
        d.db = sqlite3.connect(":memory:")
        self.addCleanup(d.db.close)
        order = []
        config = dict(items=[HEAL_POLL, "支援同盟互助", *QUEUE_OPTIONS, WORK_POLL, MARCH_POLL, CAMPAIGN_POLL, MAIL_POLL], order=BUILDING_ORDER, alliance=True,
                      home_help=True,home_gift=True,refill=True)
        def note(name):
            return lambda *a:order.append(name)
        with patch("game_packs.sgbh.tasks.city.resident.city_events",note("事件")), patch.multiple(polling,run_alliance=note("同盟"), run_build=note("建造"),
                collect_and_train=note("训练"),run_research=note("研究"),home_shortcuts=note("献礼"),
                run_healing=note("治疗"), run_mail=note("信函"), run_resident_work=note("补位"),
                march_rewards=note("行军"), run_campaign=note("讨伐"), training_page=lambda *_:True,queue_map=lambda *_:"城内", _collapse=lambda *_:None,
                return_to_town=Mock(), welcome=lambda *_:False,gift_result=lambda *_:None,dismiss=Mock()):
            polling.run_poll(d,config,":memory:",Mock())
            self.assertEqual(order,["同盟","建造","训练","研究","事件","献礼","行军","信函","讨伐","补位","治疗"])
            order.clear()
            polling.run_poll(d,dict(config,items=["居民献礼"],alliance=False),":memory:",Mock())
            self.assertEqual(order,["事件","献礼"])
