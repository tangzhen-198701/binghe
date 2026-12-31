import sqlite3
import unittest
from unittest.mock import Mock, patch
from threading import Event

import numpy as np

from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.report.report_goals import parse_goal
from game_packs.sgbh.tasks.city.speedups import Item
from test_troop_training import panel, paste
from game_packs.sgbh.tasks.beacon.beacon import sample
from game_packs.sgbh.tasks.report.quest import reference
from game_packs.sgbh.tasks.city import training_speed as speed
from game_packs.sgbh.tasks.city import troop_training as train


class ReportTraining(unittest.TestCase):
    def test_daily_claim_portrait_then_same_camp(self):
        city = reference("raid35")
        bubble = city.copy()
        bubble[305:353,210:260] = 255
        paste(bubble,train.sample("archer"),235,330)
        reader = Mock()
        reader.labels.return_value = []
        reader.read.return_value = ""
        clicks = []
        frames = [bubble,city,city,city,city]
        task = MainTask(reader,lambda:frames[len(clicks)],lambda x,y,d:clicks.append((x,y)),
                        Event(),Mock(),0,Mock())
        with patch.object(train,"training_menu",side_effect=lambda *a:(316,485) if len(clicks)==2 else None), \
             patch.object(train,"offer",side_effect=lambda *a: len(clicks)==3), \
             patch.object(train,"_choose",return_value="highest"),patch.object(train,"_submit") as submit:
            train.follow_training(task,Mock(),self.db,parse_goal("训练30个弓兵0/30"))
            self.assertEqual(clicks,[(235,330),(235,404),(316,485)])
            submit.assert_called_once()

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.goal = parse_goal("训练100000位5级以上的步兵68177/100000")
        self.items = [Item("troop",1,2825,(80,440)),Item("all",1,119,(186,440)),Item("all",60,70,(292,440))]

    def test_unreadable_stock_is_not_an_insufficient_reserve(self):
        from game_packs.sgbh.execution.round_audit import verdict
        task = Mock()
        task.policy.training_speed_reserve_minutes = 500
        for offer,state in ((None,"尝试失败"),((None,[],16186,self.items[1:2]),"条件不满足")):
            with patch.object(speed,"panel",return_value=offer):
                self.assertFalse(speed.accelerate(task,self.db,self.goal))
            self.assertEqual(verdict([task.log.call_args.args[0]])[0],state)
            task.click.assert_not_called()

    def test_reserve_and_minute_boundary(self):
        self.assertEqual(speed.charge(self.items,16186,500),(self.items[0],269))
        self.assertEqual(speed.charge(self.items,16139,500),(self.items[0],268))
        self.assertEqual(speed.charge(self.items,16186,2556),(self.items[0],269))
        self.assertIsNone(speed.charge(self.items[:1],16186,2557))
        self.assertIsNone(speed.charge(self.items*2,16186,500))
        self.assertIsNone(speed.charge(self.items,59,500))
        self.assertIsNone(speed.charge(self.items,60,499))
        self.assertEqual(speed.charge(self.items[1:],3600,500),(self.items[2],1))
        self.assertIsNone(speed.charge([Item("troop",1,510,()),Item("all",1,510,())],1200,500))

    def test_reduce_then_use_once(self):
        im = np.zeros((846,476,3),np.uint8)
        im[560:600,57:97] = (220,160,30)
        im[577:581,68:87] = 255
        use = (238,648)
        task = Mock()
        task.stop.wait.return_value = False
        task.policy.training_speed_reserve_minutes = 500
        with patch.object(speed,"panel",return_value=(im,[],16186,self.items)), \
             patch.object(speed,"selected",side_effect=lambda im,i:i.kind=="troop"), \
             patch.object(speed,"safe_use",side_effect=[(use,270),(use,269),(use,269)]):
            self.assertTrue(speed.accelerate(task,self.db,self.goal))
            self.assertFalse(speed.accelerate(task,self.db,self.goal))
            self.assertEqual([c.args[0] for c in task.click.call_args_list],[(77,579),use])

    def test_idle_and_busy_return_without_reaccelerating(self):
        city = reference("raid35")
        running = np.zeros_like(city)
        running[697:744,240:460] = (211,156,42)
        paste(running,sample("back"),54,807)
        def read(im,box,*args):
            if im is running:
                return {(286,690,130,58):"加速",(110,593,270,60):"训练中06:37:15正在训练471个步兵校尉"}.get(box,"")
            if box[2:] == (28,25):
                return "8"
            return {(197,307,139,52):"步兵校尉",(316,634,74,44):"471"}.get(box,"")
        reader = Mock()
        reader.read.side_effect = read
        for busy,goal in ((False,self.goal),(True,self.goal),(True,parse_goal("训练30个步兵0/30"))):
            taps = []
            frames = ([running, panel()] if busy else [panel()])+[running,city]
            def tap(x,y,delay):
                taps.append((x,y))
                frames.pop(0)
            task = MainTask(reader,lambda:frames[0],tap,Event(),Mock(),0,Mock())
            with patch.object(speed,"accelerate",return_value=True) as use:
                train.follow_training(task,Mock(),self.db,goal)
                self.assertEqual(use.call_count,int(busy))
            self.assertEqual(taps, ([(350,718)] if busy else [])+[(352,709),(54,807)])
            self.assertIs(frames[0],city)
            self.assertEqual(self.db.execute("SELECT state FROM troop_training").fetchone(),("confirmed",))

    def test_insufficient_or_ambiguous_level_never_submits(self):
        im = panel()
        for value in ("4", "", "8级"):
            reader = Mock()
            reader.read.side_effect = lambda image,box,*args: {
                (197,307,139,52):"步兵校尉",(316,634,74,44):"471"
            }.get(box,value if box[2:] == (28,25) else "")
            tap = Mock()
            task = MainTask(reader,lambda:im,tap,Event(),Mock(),0,Mock())
            self.assertIsNone(train._choose(task,Mock(),"步兵营",5))
            tap.assert_not_called()

    def test_changed_inventory_or_unverified_minus_blocks_use(self):
        im = np.zeros((846,476,3),np.uint8)
        task = Mock()
        task.policy.training_speed_reserve_minutes = 500
        first = im,[],16186,self.items
        changed = im,[],16185,self.items[:1]
        for other in (first,changed):
            with patch.object(speed,"panel",side_effect=[first,other]), \
                 patch.object(speed,"selected",side_effect=lambda im,i:i.kind=="troop"), \
                 patch.object(speed,"safe_use",return_value=((238,648),270)):
                self.assertFalse(speed.accelerate(task,self.db,self.goal))
                task.click.assert_not_called()

    def test_hand_menu_needs_same_camp_and_points_to_training(self):
        im = np.zeros((846,476,3),np.uint8)
        reader = Mock()
        reader.read.side_effect = lambda image,box,*args: {
            (203,308,98,43):"步兵营",(113,470,72,42):"详情",(248,512,72,43):"加速"
        }.get(box,"")
        with patch.object(train,"locate",return_value=(340,460)):
            self.assertEqual(train.training_menu(reader,im,"步兵营"),(340,460))
            self.assertIsNone(train.training_menu(reader,im,"弓兵营"))

    def test_real_tile_brackets_and_middle_use_require_the_matching_total(self):
        from game_packs.sgbh.tasks.report.main_task import safe_use
        im = np.zeros((846,476,3),np.uint8)
        for key,x,y in (("use",238,624),("gold",90,624),("total",201,513),("cross",445,232)):
            paste(im,reference("build_"+key),x,y)
        paste(im,reference("main_troop1"),80,410)
        sample = reference("build_selection")
        for x,y in ((0,0),(76,0),(0,75),(76,75)):
            im[363+y:381+y,33+x:51+x] = sample[y:y+18,x:x+18]
        task = Mock()
        task.frame.return_value = im
        task.reader.labels.return_value = [("练兵加速",238,232)]
        values = {246:"04:29:46",72:"269",74:"04:29:00",46:"2234"}
        task.reader.read.side_effect = lambda im,b,s: values.get(b[2],"")
        _,lines,seconds,items = speed.panel(task)
        item,n = speed.charge(items,seconds,500)
        self.assertEqual((item.kind,n),("troop",269))
        def choice():
            return safe_use(im,item,task.reader,item.count,category=item.kind,labels=lines)
        self.assertEqual(choice(),((238,624),269))
        values[74] = "04:30:00"
        self.assertIsNone(choice())
        task.reader.labels.return_value = [("科研加速",238,232)]
        self.assertIsNone(speed.panel(task))
