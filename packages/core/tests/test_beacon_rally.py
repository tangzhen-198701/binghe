import unittest
from unittest.mock import Mock, patch, call

import numpy as np

import beacon_rally as r
import beacon_missions as m
from gameplay import load_rules


class Rally(unittest.TestCase):
    def test_mission_punctuation_and_narrow_crop(self):
        reader = Mock()
        for sep in ("。", ":", "、"):
            reader.read.return_value = f"招抚流民{sep}等级21"
            self.assertEqual(m.detail(reader, None), ("招抚流民", 21))
        reader.read.side_effect = lambda im, box, s: "集结营寨等级21" if box[2] == 173 else ""
        self.assertEqual(m.detail(reader, None), ("集结营寨", 21))

    def test_wheat_first_row_and_quantity_limits(self):
        from beacon import sample
        im = np.zeros((846,476,3), np.uint8)
        im[90:128,158:209] = sample("rally_wheat")
        self.assertEqual(r._icons(im, None)[0][:2], (183,109))
        self.assertIsNone(r._quantity(im))
        im[455:489,366:402] = (173,170,172)
        for i in (1,2,3):
            im[461:482,375:392] = sample(f"rally_qty{i}")
            self.assertEqual(r._quantity(im), i)

    def setUp(self):
        self.d = Mock()
        self.d.last = self.d.frame.return_value = np.zeros((846,476,3), np.uint8)
        self.d.has_pending.return_value = False

    def test_quantity_and_inventory_limits(self):
        for stock in (1, 2, 3, 15):
            with self.subTest(stock=stock):
                d = self.d
                d.reset_mock()
                def read(*args):
                    qty = 1+d.tap.call_count
                    return qty, stock, (320,404) if qty < stock else None, (233,480)
                with patch.object(r, "item_controls", side_effect=read):
                    self.assertEqual(r._use(d, 3), d.record.return_value)
                target = min(stock,3)
                d.record.assert_called_once_with(r.ITEM,target)
                self.assertEqual(d.tap.call_args_list, [call(320,404,.5)]*(target-1)+[call(233,480,2)])

    def test_no_use_on_ambiguous_or_changed_quantity(self):
        for control in [None, (4,5,None,(210,505)), (1,None,None,(210,505)),
                        (1,3,(320,404),(210,505))]:
            with patch.object(r,"item_controls",return_value=control):
                self.assertIsNone(r._use(self.d,3))
                self.d.record.assert_not_called()
        self.d.tap.assert_called_once_with(320,404,.5)

    def test_only_exact_title_and_free_use(self):
        d = self.d
        d.last[460:510,120:330] = (215,154,38)
        with patch.object(r,"_cross",return_value=(433,200)), patch.object(r,"active_plus",return_value=(310,415)):
            lines = [("拥有:2",112,315),("1",375,415),("使用",230,485)]
            for title, extra in [("体力药",[]), ("体力",[("购买",300,450)]), ("木材",[]), ("体力",[])]:
                d.reader.read.return_value = title
                d.reader.labels.return_value = lines+extra
                self.assertEqual(bool(r.item_controls(d.reader,d.last)), title=="体力" and not extra)

    def test_target_and_default_troops(self):
        d = self.d
        d.last[782:842,156:320] = (215,154,38)
        with patch.object(r,"_back",return_value=(66,810)):
            for title, capacity, button, expected in [
                ("目标:山贼营寨","军队容量:30/50","出征",True),
                ("烽火苣寨","军队容量80416/81300","出征、10",False),
                ("目标:流寇","军队容量:30/50","出征",False),
                ("目标:山贼营寨","军队容量:0/50","出征",False),
                ("集结营寨","军队容量:30/50","出征元宝",False),
                ("集结营寨","军队容量:30/50","出征20",False),
            ]:
                d.reader.read.side_effect=[title,capacity,button]
                self.assertEqual(bool(r.formation(d.reader,d.last)),expected)

    def test_dispatch_shortage_and_budget_guards(self):
        for budget,reserve,cost,alert,expected,taps in [
                (10,0,20,False,True,2), (25,6,20,False,False,2),
                (25,5,20,False,False,3), (15,0,None,True,True,4),
                (15,1,None,False,False,2)]:
            d = self.d
            d.reset_mock()
            with patch.object(r,"_opening",return_value=(210,311)), \
                 patch.object(r,"queue_offer_close",return_value=None), \
                 patch.object(r,"formation",return_value=("营寨",("30","50"),cost)), \
                 patch.object(r,"_shortage",return_value=(430,211) if alert else None):
                entry, _, need = r.dispatch(d,"军情",budget,reserve)
                self.assertEqual(need, expected)
                self.assertEqual(bool(entry), taps==3)
                self.assertEqual(d.tap.call_count,taps)
                self.assertEqual(d.db.execute.called,alert)

    def test_retry_same_camp_only_once_after_increase(self):
        for after, second_short, attempts in [(None,False,1),(9,False,1),(45,False,2),(45,True,2)]:
            d = self.d
            d.reset_mock()
            with patch.object(m,"board",return_value=True):
                missions = m.Missions(d,load_rules())
            def tap(*args):
                d.last = "world"
            def returned(*args):
                d.last = "board"
            d.tap.side_effect = tap
            d.last = "board"
            d.frame.side_effect = lambda *a: d.last
            dispatches = [(None,10,True),(None,10,True) if second_short else (42,10,False)]
            with patch.object(m,"detail",return_value=("集结营寨",21)), \
                 patch.object(m,"go_button",return_value=(210,310)), \
                 patch.object(m,"board",side_effect=lambda im: im=="board"), \
                 patch.object(m,"board_stamina",side_effect=lambda *a: after if refill.called else 5), \
                 patch.object(m,"completed",return_value=[]), \
                 patch.object(m,"_return",side_effect=returned), \
                 patch.object(m.Missions,"reopen_pin",return_value=True), \
                 patch.object(m,"queue_offer_close",return_value=None), \
                 patch.object(r,"dispatch",side_effect=dispatches) as dispatch, \
                 patch.object(r,"refill",return_value=after) as refill:
                missions.try_pin(d,(210,310),5)
                self.assertEqual(dispatch.call_count,attempts)
                refill.assert_called_once_with(d,3,5)
                self.assertEqual(missions.sent,int(attempts==2 and not second_short))
