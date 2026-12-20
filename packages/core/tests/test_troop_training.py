"""Offline camp replay. Use a real tier strip but no account or balance data."""
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import Mock

import numpy as np

import construction
from beacon import sample as beacon_sample
from main_task import MainTask
from quest import reference, report_map
from test_construction import supply
import troop_training as train


def paste(im, icon, x, y):
    h,w = icon.shape[:2]
    im[y-h//2:y-h//2+h, x-w//2:x-w//2+w] = icon


def panel(missing=False, selected=True):
    im = np.zeros((846,476,3),np.uint8)
    im[364:465] = train.sample("tiers")
    if not selected:
        im[364:465,273:365] = train.sample("tiers")[:,186:278]
    im[691:750,240:465] = (211,156,42)
    im[691:750,10:235] = (34,190,250)
    paste(im, train.sample("train"), 352,709)
    paste(im, construction._sample("clock"), 315,731)
    paste(im, beacon_sample("back"), 54,807)
    for resource,x,y in (("food",86,570),("wood",86,604),("coal",310,570),("iron",310,604)):
        paste(im, train.sample(resource), x,y)
        im[y-5:y+5,x+18:x+124] = 245
    if missing:
        im[566:575,110:143] = (44,53,232)
    return im


class Training(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.reader = Mock()
        self.reader.labels.return_value = []
        self.reader.read.side_effect = self.read
        self.stop = Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.city = reference("raid35").copy()
        self.busy = self.city.copy()
        self.busy[177:592,:278] = reference("daily/22")[177:592,:278]
        self.ready = self.busy.copy()
        self.ready[325:365,180:226] = 0
        self.ready[344:363,50:177] = 0
        self.ready[349:358,85:138] = (40,220,40)
        paste(self.ready, train.sample("tick"), 202,344)
        self.bubble = self.city.copy()
        self.bubble[305:353,210:260] = 255
        paste(self.bubble, train.sample("infantry"), 235,330)
        self.menu = np.zeros_like(self.city)
        paste(self.menu, train.sample("menu"), 286,426)

    @staticmethod
    def read(im, box, *args):
        if box[2:] == (128,29):
            return "待领取"
        if box[2:] == (106,25):
            return "04:02:01"
        return {(165,258,90,36): "步兵营", (249,439,74,35): "训练",
                (197,307,139,52): "步兵百人将", (316,634,74,44): "411"}.get(box, "")

    def replay(self, *frames, **policy):
        queue = iter(frames)
        image = self.city
        taps = []
        def click(x,y,delay):
            nonlocal image
            taps.append((x,y))
            image = next(queue)
        task = MainTask(self.reader,lambda:image,click,self.stop,Mock(),500,report_map,Mock())
        task.policy = replace(task.policy, **policy)
        construction.run_idle(task,Mock(),self.db,True,build=False)
        self.assertIs(image,self.city)
        self.assertEqual(list(queue), [])
        return taps

    def state(self):
        return self.db.execute("SELECT camp,state FROM troop_training").fetchall()

    def test_three_rows_need_matching_camp_green_text_and_tick(self):
        self.assertEqual(train.queue_rows(self.reader,self.busy),
                         {camp: ("训练中",None) for camp in train.CAMPS})
        self.assertEqual(train.queue_rows(self.reader,self.ready)["步兵营"], ("待领取",(202,344)))
        for x,y in ((39,311),(29,344),(109,354),(202,344)):
            wrong = self.ready.copy()
            wrong[y-11:y+11,x-28:x+30] = 0
            self.assertNotIn("步兵营",train.queue_rows(self.reader,wrong))
        self.reader.read.side_effect = None
        self.reader.read.return_value = "已领取"
        self.assertNotIn("步兵营",train.queue_rows(self.reader,self.ready))

    def test_tier_order_locked_boundary_and_missing_information(self):
        ready = panel()
        result = train.offer(self.reader,ready,"步兵营")
        self.assertEqual(result, train.Batch("步兵百人将",411,(),(352,709)))
        self.assertIsNone(train.offer(self.reader,ready,"骑兵营"))
        self.assertEqual(train.offer(self.reader,panel(selected=False),"步兵营"), (320,414))
        self.assertEqual(train.offer(self.reader,panel(True),"步兵营").missing, ("food",))
        edge = ready.copy()
        edge[364:465,361:453] = ready[364:465,186:278]
        self.assertEqual(train.offer(self.reader,edge,"步兵营"),"left")
        for x,y in ((352,709),(315,731),(264,716),(310,604),(86,570),(232,414)):
            bad = ready.copy()
            bad[y-26:y+26,x-28:x+28] = 0
            self.assertIsNone(train.offer(self.reader,bad,"步兵营"))

    def test_tick_bubble_camp_highest_then_only_timed_training(self):
        taps = self.replay(self.ready,self.bubble,self.city,self.menu,panel(selected=False),
                           panel(),self.busy,self.city,self.busy,self.city)
        self.assertEqual(taps,[(18,382),(202,344),(235,330),(235,395),(286,426),
                               (320,414),(352,709),(251,380),(18,382),(251,380)])
        self.assertEqual(self.state(),[("步兵营","confirmed")])

    def test_refill_only_once_and_verify_same_batch(self):
        taps = self.replay(self.ready,self.menu,panel(True),supply(),panel(),self.busy,
                           self.city,self.busy,self.city)
        self.assertEqual(taps[3:6],[(352,709),(238,780),(352,709)])
        self.assertEqual(self.state(),[("步兵营","confirmed")])

    def test_claimed_directly_then_use_same_idle_row(self):
        idle = self.busy.copy()
        paste(idle,construction._sample("idle"),116,354)
        taps = self.replay(self.ready,idle,self.menu,panel(),self.busy,self.city,self.busy,self.city)
        self.assertEqual(taps[1:5],[(202,344),(202,344),(286,426),(352,709)])
        self.assertEqual(self.state(),[("步兵营","confirmed")])

    def test_multiple_finished_camps_recheck_before_each_click(self):
        both = self.ready.copy()
        both[372:412,50:226] = self.ready[325:365,50:226]
        second = self.busy.copy()
        second[372:412,50:226] = both[372:412,50:226]
        self.assertEqual(train.queue_rows(self.reader,both)["弓兵营"],("待领取",(202,391)))
        # The archer row remains ready. A changed menu must not reuse the infantry button.
        taps = self.replay(both,self.menu,panel(),second,self.city,second,
                           second,self.city,second,self.city)
        self.assertEqual(taps.count((202,344)),1)
        self.assertEqual(taps.count((202,391)),1)
        self.assertEqual(taps.count((352,709)),1)

    def test_changed_quantity_after_refill_never_submits(self):
        changed = panel()
        self.reader.read.side_effect = lambda im, box, *args: (
            "412" if im is changed and box == (316,634,74,44) else self.read(im,box,*args)
        )
        taps = self.replay(self.ready,self.menu,panel(True),supply(),changed,self.city,self.ready,self.city)
        self.assertEqual(taps.count((352,709)),1)
        self.assertEqual(self.state(),[("步兵营","pending")])

    def test_retained_shortage_blocks_second_batch_and_retry(self):
        taps = self.replay(self.ready,self.menu,panel(True),supply(),panel(True),self.city,self.ready,self.city)
        self.assertEqual(taps.count((238,780)),1)
        self.assertEqual(taps.count((352,709)),1)
        self.assertEqual(self.state(),[("步兵营","pending")])
        self.assertEqual(len(self.replay(self.ready,self.city)),2)

    def test_disabled_and_pending_protections(self):
        self.assertEqual(len(self.replay(self.ready,self.city,train_troops=False)),2)
        taps = self.replay(self.ready,self.menu,panel(True),self.city,self.ready,self.city,training_refill=False)
        self.assertNotIn((352,709),taps)
        self.assertEqual(self.state(),[("步兵营","collected")])

    def test_unconfirmed_claim_not_replayed(self):
        taps = self.replay(self.ready,self.ready,self.city,self.ready,self.city)
        self.assertEqual(taps.count((202,344)),1)
        self.assertEqual(self.state(),[("步兵营","claiming")])
        self.assertEqual(len(self.replay(self.ready,self.city)),2)
