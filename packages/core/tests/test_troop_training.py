"""Offline camp replay. Use a real tier strip but no account or balance data."""
import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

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

    def test_close_camp_menu_without_readable_camp_name(self):
        from gameplay import current_rules, rule_session
        first = np.full((846,476,3),(237,207,191),dtype=np.uint8)
        second = first.copy()
        for image,x in ((first,332),(second,330)):
            paste(image,beacon_sample("research_accel"),273,505)
            paste(image,beacon_sample("training_radial"),x,461)
        self.reader.read.side_effect = None
        self.reader.read.return_value = ""
        self.assertEqual(train.camp_menu_close(self.reader,first),(220,630))
        self.assertEqual(train.camp_menu_close(self.reader,second),(220,630))
        blocked = first.copy()
        blocked[570:] = (55,84,124)
        self.assertIsNone(train.camp_menu_close(self.reader,blocked))
        no_menu = np.full_like(first,(237,207,191))
        self.assertIsNone(train.camp_menu_close(self.reader,no_menu))
        with rule_session(replace(current_rules(),training_blank_recovery=False)):
            self.assertIsNone(train.camp_menu_close(self.reader,first))
        task = Mock(reader=self.reader,stop=self.stop,policy=current_rules())
        task.frame.side_effect = [first,second,self.city,self.city]
        with patch("troop_training.queue_map",side_effect=lambda im:"城内" if im is self.city else None):
            self.assertFalse(train._leave_training(task,None))
        task.click.assert_called_once_with((220,630),1)

    def test_direct_location_handles_busy_arrow_and_journals_green_claim(self):
        self.db.execute("CREATE TABLE troop_training(camp TEXT PRIMARY KEY,state TEXT)")
        task = Mock(reader=self.reader,stop=self.stop)
        task.frame.return_value = self.city
        with patch("troop_training.training_page",return_value=self.ready), \
                patch("troop_training._stable",return_value=("待领取",(202,344))):
            self.assertTrue(train.locate_camp(task,Mock(),self.db,"步兵营"))
        self.assertEqual(self.state(),[("步兵营","claiming")])
        task.click.assert_called_once_with((202,344),2)

    def test_complete_training_rows_do_not_depend_on_building_heading(self):
        page = self.ready.copy()
        page[178:248,:105] = 0
        task = Mock(reader=self.reader, stop=self.stop)
        task.frame.return_value = page
        phone = Mock()
        self.assertFalse(construction.construction_heading(page))
        self.assertIs(train.training_page(task,phone),page)
        phone.request.assert_not_called()
        page[420:457,:54] = 0
        self.assertIsNone(train.training_page(task,phone))
        task.click.assert_not_called()

    def test_three_rows_need_matching_camp_green_text_and_tick(self):
        self.assertEqual(train.queue_rows(self.reader,self.busy),
                         {camp: ("训练中",None) for camp in train.CAMPS})
        self.assertEqual(train.queue_rows(self.reader,self.ready)["步兵营"], ("待领取",(202,344)))
        directed = train.queue_rows(self.reader,self.busy,busy_shortcuts=True)
        self.assertTrue(all(state == "训练中" and point for state,point in directed.values()))
        for x,y in ((39,311),(29,344),(109,354),(202,344)):
            wrong = self.ready.copy()
            wrong[y-11:y+11,x-28:x+30] = 0
            self.assertNotIn("步兵营",train.queue_rows(self.reader,wrong))
        self.reader.read.side_effect = None
        self.reader.read.return_value = "已领取"
        self.assertNotIn("步兵营",train.queue_rows(self.reader,self.ready))

    def test_native_status_reads_recover_archer_and_idle_cavalry(self):
        image = self.busy.copy()
        image[372:412,50:226] = self.ready[325:365,50:226]
        def read(im, box, scale, threshold=None):
            if im is image and box[0] == 90:
                if box[1] == 389:
                    return "待领取" if scale != 5 else "领取"
                if box[1] in (436,438) and scale == 3:
                    return "空闲中"
            return "徜领取" if box[2] == 128 else ""
        self.reader.read.side_effect = read
        rows = train.queue_rows(self.reader,image)
        self.assertEqual(rows["弓兵营"], ("待领取",(202,391)))
        self.assertEqual(rows["骑兵营"][0], "空闲中")
        self.reader.read.side_effect = lambda im,box,scale,*args: (
            "待领取" if box == (90,389,54,23) and scale == 3 else "领取")
        self.assertNotIn("弓兵营",train.queue_rows(self.reader,image))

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

    def test_wait_for_archer_portrait_before_reopening_drawer(self):
        paste(self.bubble, train.sample("archer"), 235,330)
        frames = iter([self.city, self.city, self.bubble, self.bubble])
        task = Mock(reader=self.reader, stop=self.stop)
        def capture():
            task.last_image = next(frames, self.city)
            return task.last_image
        task.frame.side_effect = capture
        task.click.side_effect = InterruptedError
        with patch.object(train,"training_page",return_value=None) as drawer, self.assertRaises(InterruptedError):
            train._open_camp(task,Mock(),self.db,"弓兵营")
        self.assertEqual(task.click.call_args_list[0].args[0], (235,330))
        drawer.assert_not_called()

    def test_guided_portrait_needs_persistent_bubble_and_same_camp(self):
        hidden = self.bubble.copy()
        hidden[315:347,222:250] = 50
        moved = hidden.copy()
        moved[370:429,195:229] = 255 - moved[370:429,195:229]
        for middle, gap, expected in ((hidden,4,(235,330)),(hidden,3,None),
                                      (self.city,4,None),(moved,4,None)):
            task = Mock(stop=self.stop)
            task.policy.training_portrait_gap = gap
            task.frame.side_effect = [self.bubble,hidden,middle,hidden,hidden,self.bubble]
            self.assertEqual(train._guided_portrait(task,"步兵营"),expected)

    def test_poll_tracks_floating_portrait_without_reopening_drawer(self):
        shifted = np.roll(self.bubble, 4, axis=0)
        task = Mock(reader=self.reader, stop=self.stop)
        frames = iter([self.bubble, shifted])
        def capture():
            task.last_image = next(frames)
            return task.last_image
        task.frame.side_effect = capture
        task.click.side_effect = InterruptedError
        with self.assertRaises(InterruptedError):
            train._open_camp(task,Mock(),self.db,"步兵营")
        task.click.assert_called_once_with((235,334),1.5)
        self.assertFalse(train._same_destination(("领兵",(235,330)),("领兵",(235,335))))
        self.assertTrue(train._same_destination(("训练",(330,461)),("训练",(332,461))))
        self.assertFalse(train._same_destination(("训练",(330,461)),("训练",(336,461))))
        self.assertFalse(train._same_destination(("训练",(330,461)),("训练中",(330,461))))

    def test_scaled_portrait_still_requires_same_camp_and_white_bubble(self):
        import cv2
        image = cv2.GaussianBlur(self.bubble,(5,5),1.2)
        self.assertIsNotNone(train.bubble(image,"步兵营"))
        self.assertIsNone(train.bubble(image,"骑兵营"))
        image[303:313,210:260] = 0
        self.assertIsNone(train.bubble(image,"步兵营"))

    def test_archer_claim_hand_overlay_and_running_page_back(self):
        ready = self.busy.copy()
        ready[372:412,50:226] = self.ready[325:365,50:226]
        paste(self.bubble, train.sample("archer"), 235,330)
        self.bubble[370:429,235:267] = 0
        running = np.zeros_like(self.city)
        paste(running, beacon_sample("back"), 54,807)
        words = {(165,258,90,36): "弓兵营", (197,307,139,52): "弓兵牙门将",
                 (325,642,56,29): "397", (316,634,74,44): "+397",
                 (286,690,130,58): "加速", (110,593,270,60): "训练中03:09:41正在训练397个弓兵牙门将"}
        self.reader.read.side_effect = lambda im, box, *args: words.get(box, self.read(im,box,*args))
        taps = self.replay(ready,self.bubble,self.city,self.menu,panel(),running,self.city,
                           self.busy,self.city)
        self.assertEqual(taps, [(18,382),(202,391),(235,330),(235,395),(286,426),
                                (352,709),(54,807),(18,382),(251,380)])
        self.assertEqual(self.state(), [("弓兵营","confirmed")])
        self.assertFalse(train._running(self.reader,running,train.Batch("弓兵牙门将",398,(),())))

    def test_hand_masked_running_batch_allows_exit_but_does_not_confirm(self):
        running = np.zeros_like(self.city)
        paste(running, beacon_sample("back"), 54,807)
        self.reader.read.side_effect = lambda im,box,*_: "正在训练471个步兵校尉" if box == (151,623,205,27) else ""
        self.assertEqual(train.training_back_point(self.reader,running),(54,807))
        self.assertFalse(train._running(self.reader,running))
        running[:] = 0
        self.assertIsNone(train.training_back_point(self.reader,running))

    def test_speed_popup_then_secondary_popup_and_city(self):
        speed, more = np.zeros_like(self.city), np.zeros_like(self.city)
        speed[:] = more[:] = (60,95,152)
        paste(speed,beacon_sample("allytask_cross"),440,120)
        paste(more,beacon_sample("allytask_cross"),440,198)
        def read(im,box,*args):
            if box == (120,99,236,44):
                return "训练加速"
            if box == (120,177,236,44):
                return "步兵百人将"
            return self.read(im,box,*args)
        self.reader.read.side_effect = read
        taps = self.replay(self.ready,self.menu,panel(),speed,more,self.city,self.busy,
                           self.city,self.busy,self.city)
        self.assertEqual(taps[3:7], [(352,709),(440,120),(440,198),(18,382)])
        self.assertEqual(self.state(), [("步兵营","confirmed")])
        self.reader.read.side_effect = self.read
        self.assertIsNone(train.training_back_point(self.reader, speed))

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

    def test_fresh_idle_skips_claim_and_does_not_reselect_highest(self):
        idle = self.busy.copy()
        paste(idle,construction._sample("idle"),116,354)
        self.assertEqual(len(self.replay(idle,self.city,train_idle_camps=False)),2)
        taps = self.replay(idle,self.menu,panel(),self.busy,self.city,self.busy,self.city)
        self.assertEqual(taps[1:4],[(202,344),(286,426),(352,709)])
        self.assertEqual(self.state(),[("步兵营","confirmed")])
        self.db.execute("UPDATE troop_training SET state='pending'")
        self.assertEqual(len(self.replay(idle,self.city)),2)

    def test_idle_shortcut_centered_on_same_camp(self):
        idle = self.busy.copy()
        paste(idle,construction._sample("idle"),116,354)
        self.reader.labels.return_value = [("骑兵营",180,297),("步兵营22级",232,356)]
        taps = self.replay(idle,self.city,self.menu,panel(),self.busy,self.city,self.busy,self.city)
        self.assertEqual(taps[1:5],[(202,344),(232,356),(286,426),(352,709)])

    def test_promotion_layout_only_selects_a_higher_tier(self):
        low = panel(selected=False)
        low[680:752] = 0
        low[691:750,163:312] = (211,156,42)
        paste(low,train.sample("train"),238,709)
        paste(low,construction._sample("clock"),198,731)
        self.assertEqual(train.offer(self.reader,low,"步兵营"), (320,414))
        taps = self.replay(self.ready,self.menu,low,panel(),self.busy,self.city,self.busy,self.city)
        self.assertEqual(taps[3:5],[(320,414),(352,709)])
        low[364:465] = train.sample("tiers")
        self.assertIsNone(train.offer(self.reader,low,"步兵营"))

    def test_fifth_tier_selected_or_unselected_with_clipped_locked_rim(self):
        high = panel()
        high[364:465,175:] = train.sample("tiers")[:,88:389]
        self.assertIsInstance(train.offer(self.reader,high,"步兵营"),train.Batch)
        low = panel()
        low[364:465,365:450] = train.sample("tiers")[:,190:275]
        low[364:465,450:] = high[364:465,450:]
        self.assertAlmostEqual(train.offer(self.reader,low,"步兵营")[0],407,delta=3)

    def test_partial_portrait_still_needs_white_bubble_and_matching_camp(self):
        self.bubble[315:348,236:250] = 45
        self.assertEqual(train.bubble(self.bubble,"步兵营"),(235,330))
        self.assertIsNone(train.bubble(self.bubble,"骑兵营"))
        self.bubble[305:312,210:260] = 0
        self.assertIsNone(train.bubble(self.bubble,"步兵营"))

    def test_guided_portrait_fallback_requires_white_left_edge(self):
        # Only the smoothed helmet is visible below the guide.
        def recognize():
            with patch.object(train,"match_icon",side_effect=[None,None,None,(184,205)]):
                return train.bubble(self.bubble,"步兵营")
        self.assertEqual(recognize(),(235,330))
        self.bubble[320:340,212:217] = 0
        self.assertIsNone(recognize())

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

    def test_timer_uses_original_frame_for_high_resolution_ocr(self):
        self.reader.read.side_effect = lambda im,box,*args: (
            "02·51.47" if im is self.busy and box[1] > 300 and box[2:] == (106,25) else "")
        self.assertEqual(train.queue_rows(self.reader,self.busy),
                         {camp: ("训练中",None) for camp in train.CAMPS})

    def test_timer_rechecks_white_digits_and_rejects_incomplete_times(self):
        self.reader.read.side_effect = lambda im,box,scale,threshold=None: (
            "03:35:25" if threshold == 165 else "3:35:25")
        self.assertTrue(train._training_timer(self.reader,self.busy,343))
        self.reader.read.side_effect = None
        for invalid in ("3:35:25", "03:65:25", "033525"):
            self.reader.read.return_value = invalid
            self.assertFalse(train._training_timer(self.reader,self.busy,343))

    def test_timer_with_misread_colon_is_busy(self):
        self.reader.read.side_effect = lambda im, box, *args: (
            "04,43:02" if box[2:] == (106,25) else self.read(im,box,*args))
        self.assertEqual(train.queue_rows(self.reader, self.busy)["弓兵营"], ("训练中", None))

    def test_hand_over_caption_still_requires_matching_camp(self):
        self.menu.fill(0)
        paste(self.menu, train.sample("upgrade"), 238,513)
        words = {(197,311,90,36): "骑兵苣", (135,495,47,34): "》详情", (194,505,88,66): "升级"}
        self.reader.read.side_effect = lambda im, box, *args: words.get(box,"")
        self.assertEqual(train.training_menu(self.reader,self.menu,"骑兵营"), (322,481))
        self.assertIsNone(train.training_menu(self.reader,self.menu,"步兵营"))
        words.clear()
        self.assertIsNone(train.training_menu(self.reader,self.menu,"骑兵营"))

    def test_unconfirmed_claim_not_replayed(self):
        taps = self.replay(self.ready,self.ready,self.city,self.ready,self.city)
        self.assertEqual(taps.count((202,344)),1)
        self.assertEqual(self.state(),[("步兵营","claiming")])
        self.assertEqual(len(self.replay(self.ready,self.city)),2)
        self.db.execute("UPDATE troop_checked SET stamp=0")
        taps = self.replay(self.ready,self.ready,self.city,self.ready,self.city)
        self.assertEqual(taps.count((202,344)),1)
