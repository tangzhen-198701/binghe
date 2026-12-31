"""Offline academy checks. No phone, player history, or actual charges."""
from unittest import TestCase
from unittest.mock import Mock, patch, call

import numpy as np

from game_packs.sgbh.tasks.report.main_task import selected_count
from game_packs.sgbh.tasks.city.research import Panel, accelerate, charges, read_panel
from game_packs.sgbh.tasks.city.speedups import Item, usable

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
        self.task.stop.wait.return_value = False
        self.task.policy.research_speed_reserve_minutes = 500
        self.daily.record.return_value = 17
        self.image = np.zeros((846,476,3),np.uint8)
        self.task.frame.return_value = self.image
        self.task.reader.labels.return_value = [("科研加速",237,130)]
        self.enterContext(patch("game_packs.sgbh.tasks.city.research.building_icon",return_value=(445,129)))
        self.enterContext(patch("game_packs.sgbh.tasks.city.research.report_map",return_value=True))

    def test_delayed_academy_still_needs_two_consistent_observations(self):
        self.task.reader.labels.return_value = [("太学院",238,320),("加速",273,545)]
        for second in (None,(274,505),(273,505)):
            with patch("game_packs.sgbh.tasks.city.research.academy_accel",side_effect=[None]*5+[(273,505),second]):
                self.assertIsNone(read_panel(self.task,from_report=True))
            self.assertEqual(self.task.click.call_count,int(second == (273,505)))
            self.task.click.reset_mock()
        self.daily.record.assert_not_called()

    def test_idle_academy_only_dismisses_menu(self):
        self.task.reader.labels.return_value = []
        self.task.reader.read.side_effect = lambda im,b,s: {310:"太学院",496:"·详情" if s==4 else "",528:"升级"}.get(b[1],"")
        self.image[:] = (237,207,191)
        accelerate(self.task,self.daily,"test")
        self.task.click.assert_called_once_with((130,660),1)
        self.daily.record.assert_not_called()
        self.image[:] = 0
        self.task.click.reset_mock()
        accelerate(self.task,self.daily,"test")
        self.task.click.assert_not_called()

    def test_guided_academy_needs_label_and_chevrons_on_both_frames(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        self.image[489:522,255:291] = game_sample("research_accel")
        self.image[528:545,265:289] = game_sample("research_accel_label")
        self.task.reader.read.side_effect = lambda im,b,s: "太学院" if b[1]==308 else "加谏"
        self.task.reader.labels.return_value = []
        self.task.frame.side_effect = [self.image] + [np.zeros_like(self.image)] * 4
        self.assertIsNone(read_panel(self.task,from_report=True))
        self.task.click.assert_not_called()
        self.task.frame.side_effect = None
        self.assertIsNone(read_panel(self.task,from_report=True))
        self.task.click.assert_called_once_with((273,505),1.5)
        self.daily.record.assert_not_called()

    def test_hand_covering_label_needs_matching_adjacent_academy_flag(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        from game_packs.sgbh.tasks.city.research import academy_accel
        self.image[489:522,255:291] = game_sample("research_accel")
        self.task.reader.read.side_effect = lambda im,b,s: "太学院" if b[1]==308 else ""
        self.assertIsNone(academy_accel(self.task.reader,self.image))
        self.image[438:485,312:355] = game_sample("academy_research_flag")
        self.assertEqual(academy_accel(self.task.reader,self.image),(273,505))
        self.task.reader.read.side_effect = lambda *a: "火炉"
        self.assertIsNone(academy_accel(self.task.reader,self.image))

    def test_hand_over_right_chevron_requires_flag_title_and_left_chevron(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        from game_packs.sgbh.tasks.city.research import academy_accel
        self.image[489:522,255:275] = game_sample("research_accel")[:,:20]
        self.image[438:485,312:355] = game_sample("academy_research_flag")
        labels = {308:"太学院",474:"研究"}
        self.task.reader.read.side_effect = lambda im,b,s: labels.get(b[1],"")
        def read():
            return academy_accel(self.task.reader,self.image)
        with patch("game_packs.sgbh.vision.task_guides.near_target",return_value=False) as guide:
            self.assertIsNone(read())
            guide.return_value = True
            self.assertEqual(read(),(273,505))
            labels[308] = "火炉"
            self.assertIsNone(read())
            labels[308] = "太学院"
            labels[474] = "升级"
            self.assertIsNone(read())
            labels[474] = "研究"
            self.image[489:522,255:275] = 0
            self.assertIsNone(read())

    def test_accel_label_with_guide_punctuation_still_requires_academy(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        from game_packs.sgbh.tasks.city.research import academy_accel
        self.image[489:522,255:291] = game_sample("research_accel")
        for name, expected in (("太学院",(273,505)),("火炉",None)):
            self.task.reader.read.side_effect = lambda im,b,s: name if b[1]==308 else "加速`"
            self.assertEqual(academy_accel(self.task.reader,self.image), expected)

    def test_title_and_timer_must_be_unambiguous(self):
        self.task.reader.read.side_effect = ["03:49:59","03:49:59","03:40:00"]
        self.assertIsNone(read_panel(self.task))
        self.task.reader.labels.return_value = [("建造加速",237,130)]
        self.assertIsNone(accelerate(self.task,self.daily,"key"))
        self.task.click.assert_not_called()
        self.daily.record.assert_not_called()

    def test_hd_research_quote_needs_three_labels_and_two_matching_times(self):
        from game_packs.sgbh.tasks.report.main_task import safe_use
        item = stock(1736)[0]
        self.image[690:744,170:306] = (210,150,30)
        labels = [("立刻完成",89,706),("使用",238,716),("科研加速",238,326)]
        self.task.reader.read.side_effect = lambda im,b,s: "1193" if b[2]==72 else (
            "》19:53:00" if b[0]==236 else "19:53:00")
        self.enterContext(patch("game_packs.sgbh.tasks.report.main_task.building_icon",side_effect=lambda im,k: {
            "use":(238,717),"total":(201,606)}.get(k)))
        self.enterContext(patch("game_packs.sgbh.tasks.report.main_task.selected",return_value=True))
        self.enterContext(patch("game_packs.sgbh.tasks.report.main_task.match_icon",return_value=(90,705)))
        def quote(lines):
            return safe_use(self.image,item,self.task.reader,1736,category="research",labels=lines)
        self.assertEqual(quote(labels),((238,717),1193))
        self.assertIsNone(quote(labels[1:]))
        self.assertIsNone(quote([labels[0],("使用",388,716),labels[2]]))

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
        with patch("game_packs.sgbh.tasks.city.research.read_panel",side_effect=panels), \
             patch("game_packs.sgbh.tasks.city.research.selected",side_effect=lambda im,i: i.minutes == 60 or len(panels[0].items)==1), \
             patch("game_packs.sgbh.tasks.city.research.safe_use",side_effect=quotes):
            return accelerate(self.task,self.daily,"key")

    def test_short_slider_waits_for_verified_finish_before_using(self):
        first = self.panel(1742,seconds=1178*60+10)
        after = self.panel(1742,seconds=1178*60-1)
        self.assertEqual(self.run_panels([first,first,after],[((238,717),1178)]*2),17)
        self.task.stop.wait.assert_called_once_with(11)
        self.task.click.assert_any_call((238,717),1.5)

    def test_short_slider_cannot_spend_on_stale_timer(self):
        first = self.panel(1742,seconds=1178*60+10)
        self.assertIsNone(self.run_panels([first]*3,[((238,717),1178)]))
        self.daily.record.assert_not_called()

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
        with patch("game_packs.sgbh.tasks.city.research.read_panel",side_effect=[first,first,last,last]), \
             patch("game_packs.sgbh.tasks.city.research.selected",side_effect=[True,False,True,False,True,False]), \
             patch("game_packs.sgbh.tasks.city.research.safe_use",side_effect=[((237,519),3),((237,519),50)]):
            self.assertEqual(accelerate(self.task,self.daily,"key"),17)
        self.daily.record.assert_called_once()
        self.assertEqual(self.task.click.call_args_list,
                         [call((237,519),1.5),call((80,308),.7),call((237,519),1.5),call((445,129),1.5)])
