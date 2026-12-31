"""Offline screen features and transaction boundaries for the two city tasks."""
from dataclasses import replace
import sqlite3
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from game_packs.sgbh.tasks.city import academy
from game_packs.sgbh.tasks.city import resident
from game_packs.sgbh.policies.gameplay import load_rules, RULES_PATH, save_research_order, rule_session
from game_packs.sgbh.tasks.report.report_goals import parse_goal
from game_packs.sgbh.tasks.report.quest import ReportRetry


class CityTasks(unittest.TestCase):
    def setUp(self):
        self.im = np.zeros((846,476,3), np.uint8)
        self.task = Mock()
        self.task.stop.wait.return_value = self.task.stop.is_set.return_value = False

    def test_order_validated_saved_and_pinned(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"gameplay.json"
            original = RULES_PATH.read_bytes()
            path.write_bytes(original)
            for bad in (None, ["角逐"]*3, ["内政","军事"], [1,2,3]):
                with self.assertRaises(ValueError):
                    save_research_order(path, original, bad)
            order = ("军事","内政","角逐")
            save_research_order(path, original, order)
            with self.assertRaises(RuntimeError):
                save_research_order(path, original, order)
            rules = load_rules(path)
            self.assertEqual(rules.research_order, order)
            with rule_session(rules), patch("game_packs.sgbh.tasks.city.academy.examine_tab") as examine, patch("game_packs.sgbh.tasks.city.academy._stable",return_value=None):
                academy.explore(self.task, None, None, refill=True)
                self.assertEqual([a.args[3] for a in examine.call_args_list],list(order))

    def test_incomplete_event_row_only(self):
        self.assertEqual(parse_goal("完成2件居民事件1/2").kind, "居民事件")
        for text in ("完成2件居民事件2/2","完成2件居民事件1/3","完成2件居民事件","领取居民献礼3次0/3"):
            self.assertIsNone(parse_goal(text))

    @patch("game_packs.sgbh.tasks.city.resident.queue_map",return_value="城内")
    def test_notification_alone_is_not_an_event(self, city):
        cv2.circle(self.im,(31,357),8,(0,0,240),-1)
        self.assertIsNone(resident.event_point(self.im))
        cv2.circle(self.im,(39,389),23,(12,164,252),-1)
        self.assertIsNone(resident.event_point(self.im))
        cv2.rectangle(self.im,(37,378),(42,391),(176,255,255),-1)
        cv2.circle(self.im,(39,396),3,(176,255,255),-1)
        self.assertEqual(resident.event_point(self.im),(40,389))
        city.return_value = "城外"
        self.assertIsNone(resident.event_point(self.im))

    def test_reply_needs_two_rows_and_free_first_text(self):
        read = self.task.reader
        read.read.side_effect = lambda im,box,s: "我" if box[0]==19 else "邀请他们来参加集市"
        self.im[640:] = (245,255,255)
        self.im[714:758,20:455] = (218,235,243)
        self.assertIsNone(resident.first_reply(read, self.im))
        self.im[762:806,20:455] = (218,235,243)
        self.assertEqual(resident.first_reply(read,self.im)[0],(230,736))
        read.read.side_effect = lambda im,box,s: "我" if box[0]==19 else "支付元宝"
        self.assertIsNone(resident.first_reply(read,self.im))

    def test_reply_rows_with_different_icon_colour_and_self_label(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        self.im[640:] = (247,255,255)
        self.im[713:757,60:456] = (214,235,244)
        self.im[763:808,60:456] = (214,235,244)
        self.im[660:690,30:65] = game_sample("resident_self_label")
        self.task.reader.read.side_effect = lambda im,box,s: "" if box[0] == 19 else "第一条回复"
        self.assertEqual(resident.first_reply(self.task.reader,self.im),((230,735),"第一条回复"))
        self.im[763:808,60:456] = (247,255,255)
        self.assertIsNone(resident.first_reply(self.task.reader,self.im))

    def test_events_continue_until_marker_disappears_with_one_gift_check_each(self):
        daily = Mock()
        daily.has_pending.return_value = False
        task = self.task
        states = iter(["city","reply","end","reward","city","reply","end","reward","empty"])
        def click(*args):
            task.last_image = next(states)
        click()
        task.frame.side_effect = lambda:task.last_image
        task.click.side_effect = click
        task.reader.labels.side_effect = lambda im: ([("点击任意处继续",390,810)] if im=="end" else
                                                      [("获得奖励",238,170),("点击继续",238,804)])
        with patch("game_packs.sgbh.tasks.city.resident.event_point", lambda im:(39,390) if im=="city" else None), \
                patch("game_packs.sgbh.tasks.city.resident.first_reply",lambda r,im:((230,737),"第一项") if im=="reply" else None), \
                patch("game_packs.sgbh.tasks.city.resident.queue_map",return_value="城内"), patch("game_packs.sgbh.execution.polling.home_shortcuts") as gift:
            resident.city_events(task,daily)
            self.assertEqual(gift.call_count,2)
            self.assertEqual(daily.confirm.call_count,2)
            self.assertEqual([a.args[0] for a in task.click.call_args_list],[(39,390),(230,737),(390,830),(238,804)]*2)

    def test_event_respects_disabled_gift_and_explicit_poll_selection(self):
        daily = Mock()
        daily.has_pending.return_value = False
        with rule_session(replace(load_rules(RULES_PATH), home_gift=False)), \
                patch("game_packs.sgbh.tasks.city.resident.finish_event"), patch("game_packs.sgbh.tasks.city.resident.queue_map", return_value="城内"), \
                patch("game_packs.sgbh.execution.polling.home_shortcuts") as gift:
            for enabled in (None, False, True):
                with patch("game_packs.sgbh.tasks.city.resident.stable_task", side_effect=[(39,390), ((230,737),"第一项"), None]):
                    resident.handle_event(self.task, daily, gift=enabled)
                self.assertEqual(gift.call_count, int(bool(enabled)))

    def test_resident_footer_crop_needs_settlement_strip_and_two_exact_reads(self):
        reader = self.task.reader
        reader.labels.return_value = [("村民露出遗憾的神色",134,691)]
        def read(im, box, s):
            if box == (332,783,137,47):
                return "点击任意处继续" if s in scales else "点击任窳处继续"
            return "点齑任意处继续"
        reader.read.side_effect = read
        scales = {3,4}
        self.assertIsNone(resident.continuation(reader,self.im))
        self.im[710:790,180:355] = (222,244,255)
        self.im[735:763,385:410] = (71,38,225)
        self.assertEqual(resident.continuation(reader,self.im),("结算",(390,830)))
        scales.remove(4)
        self.assertIsNone(resident.continuation(reader,self.im))
        scales.add(4)
        self.im[735:763,385:410] = 0
        self.assertIsNone(resident.continuation(reader,self.im))

    def test_empty_city_check_is_visible_in_audit(self):
        from game_packs.sgbh.execution.round_audit import verdict
        self.task.frame.return_value = self.im
        with patch("game_packs.sgbh.tasks.city.resident.queue_map", return_value="城内"):
            self.assertFalse(resident.city_events(self.task, Mock()))
        line = self.task.log.call_args.args[0]
        self.assertEqual(verdict([line])[0], "条件不满足")
        self.assertEqual(verdict(["居民事件 · 已领取奖励并回城", line])[0], "有成功记录")

    def test_four_reward_icons_leave_only_strip_edges_visible(self):
        reader = self.task.reader
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,b,s: "点击任意处继续" if b==(332,783,137,47) else ""
        self.im[710:790,20:450] = (222,244,255)
        for x in (30,108,186,264):
            self.im[716:783,x:x+66] = (165,68,214)
        self.im[735:763,385:410] = (71,38,225)
        self.assertEqual(resident.continuation(reader,self.im),("结算",(390,830)))
        self.im[710:790,334:375] = 0
        self.assertIsNone(resident.continuation(reader,self.im))

    def test_uncertain_result_blocks_second_reply(self):
        daily = Mock()
        self.task.reader.labels.return_value = []
        with self.assertRaises(ReportRetry):
            resident.finish_event(self.task,daily,"事件",((230,735),"第一项"))
        daily.confirm.assert_not_called()
        daily.record.assert_called_once()
        self.task.click.assert_called_once()

    def test_cost_decimals_are_only_repaired_in_unambiguous_wan_amounts(self):
        self.assertEqual(academy.cost_pair("3743,7万/20·61万").groups(), ("3743.7万","20.61万"))
        self.assertEqual(academy.cost_pair("64·64万/2800").groups(), ("64.64万","2800"))
        for raw in ("1,050/1050", "1,050万/2万", "/1050", "861,96万/1L77万", "3/"):
            self.assertIsNone(academy.cost_pair(raw))

    def test_stock_required_and_special_materials_never_refilled(self):
        self.im[487:513,281:320] = 255
        values = {(59,418):"3万/2万",(281,418):"1万/1万",(59,451):"2/1",(281,451):"2/1",
                  (59,484):"3000/2800",(281,484):"3/1050"}
        def read(im,box,s):
            if box[:2] == (59,451):
                return "861,96万/1L77万" if s != 6 else "861,96万/11·77万"
            return values.get(box[:2],"烽火厚赏1")
        self.task.reader.read.side_effect = read
        self.task.frame.return_value = self.im
        with patch("game_packs.sgbh.tasks.city.academy.dialog",return_value=("研究",(440,180),(348,636))), \
                patch("game_packs.sgbh.tasks.city.academy.icon",return_value=(238,400)):
            offer = academy.read_offer(self.task.reader,self.im)
            self.assertEqual(offer.costs[2], ("煤","861.96万","11.77万"))
            self.assertEqual(offer.missing,("六韬图",))
            self.assertEqual(academy.try_node(self.task,None,"角逐",True),"tab")
            self.task.click.assert_called_once_with((440,180),.85)
            values[59,484]="100/2800"
            self.assertIn("铜钱",academy.read_offer(self.task.reader,self.im).missing)
            values[59,484]="?"
            self.assertIsNone(academy.read_offer(self.task.reader,self.im))
        for name in ("六韬图","铜钱","未知"):
            self.assertIsNone(academy.replenish(self.task,replace(offer,missing=(name,))))

    def test_refill_rechecks_costs_before_second_click(self):
        offer = academy.Offer("青囊之术4",(("木材","4","5"),),("木材",),(348,620))
        ready = replace(offer,costs=(("木材","5","5"),),missing=())
        for outcome in (ready,replace(ready,title="其他科技"),replace(ready,costs=(("木材","8","6"),)),offer):
            with patch("game_packs.sgbh.tasks.city.academy._stable",side_effect=[(238,700),outcome]):
                self.assertEqual(academy.replenish(self.task,offer),ready if outcome==ready else None)

    def test_unknown_research_outcome_keeps_journal(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE research_pending(id INTEGER PRIMARY KEY, node TEXT)")
        offer = academy.Offer("青囊之术4",(("铁","4","4"),),(),(348,620))
        with patch("game_packs.sgbh.tasks.city.academy._stable",side_effect=[("研究",None,offer.point),offer,None]):
            self.assertEqual(academy.try_node(self.task,db,"内政",True),"stop")
        self.assertIsNotNone(db.execute("SELECT node FROM research_pending").fetchone())
        self.task.click.assert_called_once_with(offer.point,1.25)
