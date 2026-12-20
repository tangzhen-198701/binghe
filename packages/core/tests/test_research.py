"""Offline academy checks. No phone, player history, or actual charges."""
from unittest import TestCase
from unittest.mock import Mock, patch, call

import numpy as np

from main_task import selected_count
from research import Panel, accelerate, charges, read_panel
from speedups import Item, usable

SECONDS = 3*3600 + 49*60 + 59


def stock(minutes, hours=0):
    return [Item("research",m,n,(x,308)) for m,n,x in ((1,minutes,80),(60,hours,186)) if n]


class PlanningTests(TestCase):
    def test_full_job_or_nothing(self):
        for n in (500,700,729):
            self.assertEqual(charges(stock(n),SECONDS,500),[])
        self.assertEqual(charges(stock(730),SECONDS,500),[("research",1,230)])
        self.assertEqual(charges(stock(730),SECONDS+1,500),[("research",1,230)])
        self.assertEqual(charges(stock(730),SECONDS+2,500),[])
        self.assertEqual(charges(stock(730),SECONDS,501),[])
        self.assertEqual(charges(stock(501),1,500),[("research",1,1)])

    def test_research_inventory_only_and_no_double_count(self):
        other = [Item(k,60,100,None) for k in ("all","build","troop")]
        self.assertEqual(charges(stock(700)+other,SECONDS,500),[])
        self.assertEqual(charges(stock(700)+stock(700),SECONDS,500),[])
        self.assertEqual(charges(stock(621,4)+other,SECONDS,500),[("research",1,230)])
        for t in (0,-1,False,None,60.5):
            self.assertEqual(charges(stock(730),t,500),[])
        self.assertEqual(charges(stock(730),SECONDS,499),[])

    def test_actual_denominations_must_fit(self):
        self.assertEqual(charges(stock(10,12),SECONDS,500),[])
        self.assertEqual(charges(stock(10,12),SECONDS-600,500),[])
        self.assertEqual(charges(stock(50,12),SECONDS,500),
                         [("research",60,3),("research",1,50)])
        self.assertEqual(charges(stock(0,13),SECONDS,500),[("research",60,4)])


class PanelTests(TestCase):
    def setUp(self):
        self.task, self.daily = Mock(), Mock()
        self.task.policy.research_speed_reserve_minutes = 500
        self.daily.record.return_value = 17
        self.image = np.zeros((846,476,3),np.uint8)
        self.task.frame.return_value = self.image
        self.task.reader.labels.return_value = [("科研加速",237,130)]
        self.enterContext(patch("research.building_icon",return_value=(445,129)))
        self.enterContext(patch("research.report_map",return_value=True))

    def test_title_and_timer_must_be_unambiguous(self):
        self.task.reader.read.side_effect = ["03:49:59","03:49:59","03:40:00"]
        self.assertIsNone(read_panel(self.task))
        self.task.reader.labels.return_value = [("建造加速",237,130)]
        self.assertIsNone(accelerate(self.task,self.daily,"key"))
        self.task.click.assert_not_called()
        self.daily.record.assert_not_called()

    def test_single_digit_needs_matching_total_time(self):
        def quote(duration, count):
            self.task.reader.read.side_effect = lambda im,b,s: "" if b[2]==72 else duration
            return selected_count(self.task.reader,self.image,(237,519),60,4,
                                  labels=[(count,380,451),("4",216,335)])
        self.assertEqual(quote("03:00:00","3"),3)
        self.assertIsNone(quote("02:00:00","3"))
        self.assertIsNone(quote("03:00:00","4"))

    def panel(self, mins, hours=0, seconds=SECONDS):
        items = stock(mins,hours)
        return Panel(self.image,[],seconds,items,usable(items,"research"))

    def run_panels(self, panels, quotes):
        with patch("research.read_panel",side_effect=panels), \
             patch("research.selected",side_effect=lambda im,i: i.minutes == 60 or len(panels)==2), \
             patch("research.safe_use",side_effect=quotes):
            return accelerate(self.task,self.daily,"key")

    def test_insufficient_closes_without_charging(self):
        self.run_panels([self.panel(700)],[])
        self.task.click.assert_called_once_with((445,129),1.5)
        self.daily.record.assert_not_called()

    def test_changed_stock_or_wrong_quote_never_charged(self):
        start = self.panel(730)
        for fresh,quote in ((self.panel(729),230),(start,229),(start,231),(self.panel(730,0,900),230)):
            self.run_panels([start,fresh],[((237,519),quote)])
        self.daily.record.assert_not_called()
        self.assertNotIn(call((237,519),1.5),self.task.click.call_args_list)

    def test_exact_cost_and_verified_close(self):
        start = self.panel(730)
        self.assertEqual(self.run_panels([start,start],[((237,519),230)]),17)
        self.daily.record.assert_called_once_with("key")
        self.daily.confirm.assert_not_called()
        self.assertEqual(self.task.click.call_args_list,[call((237,519),1.5),call((445,129),1.5)])

    def test_missing_first_batch_receipt_prevents_second_charge(self):
        start = self.panel(50,12)
        self.assertIsNone(self.run_panels([start,start,start],[((237,519),3)]))
        self.daily.record.assert_called_once()
        self.assertEqual(self.task.click.call_args_list.count(call((237,519),1.5)),1)

    def test_both_batches_rechecked(self):
        first, last = self.panel(50,12), self.panel(50,9,2997)
        with patch("research.read_panel",side_effect=[first,first,last,last]), \
             patch("research.selected",side_effect=[True,False,True,False,True,False]), \
             patch("research.safe_use",side_effect=[((237,519),3),((237,519),50)]):
            self.assertEqual(accelerate(self.task,self.daily,"key"),17)
        self.daily.record.assert_called_once()
        self.assertEqual(self.task.click.call_args_list,
                         [call((237,519),1.5),call((80,308),.7),call((237,519),1.5),call((445,129),1.5)])
