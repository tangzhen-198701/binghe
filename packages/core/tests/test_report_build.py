import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.report import report_build as flow
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.report.main_task import MainTask
from game_packs.sgbh.tasks.report.quest import game_sample
from game_packs.sgbh.tasks.city.speedups import Item, construction_counts
from test_construction import panel, paste, supply
import test_main_task


class ReportBuild(unittest.TestCase):
    def test_build_reserve_uses_combined_minutes_and_rounds_up(self):
        from game_packs.sgbh.tasks.city.speedups import construction_affordable, inventory
        im = np.zeros((846,476,3),np.uint8)
        im[465:547,128:210] = game_sample("build_stack_6")
        im[465:547,336:418] = game_sample("build_stack_53")
        counts = construction_counts(inventory(im))
        self.assertEqual(counts,{("build",60):6,("all",60):53})
        counts.update({("build",1):24,("all",1):32})
        self.assertFalse(construction_affordable(counts,18*3600+39*60+42,3100))
        self.assertTrue(construction_affordable(counts,496*60,3100))
        for seconds in (496*60+1,0,None):
            self.assertFalse(construction_affordable(counts,seconds,3100))
        self.assertFalse(construction_affordable(counts,496*60,3101))

    def test_guided_warehouse_and_post_upgrade_handshake(self):
        def put(im, key, x, y):
            tile = game_sample("build_"+key)
            h,w = tile.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = tile
        im = self.city.copy()
        put(im,"guide_up",284,521)
        put(im,"details",190,525)
        put(im,"warehouse",244,344)
        self.reader.read.side_effect = lambda *args: ""
        target = "仓库等级达到22级"
        self.assertEqual(flow.menu(self.reader,im,target),("升级","仓库",(284,521)))
        self.assertIsNone(flow.menu(self.reader,im,"铁矿等级达到22级"))
        put(self.city,"help",209,438)
        task = MainTask(self.reader,lambda:self.city,Mock(),self.stop,Mock(),3100,lambda im:im is self.city)
        task.build_db = self.db
        flow.submit_offer(task,flow.Upgrade(("仓库",21),(347,805),("building",),()),target,False)
        self.assertEqual([c.args[:2] for c in task.tap.call_args_list],[(347,805),(209,438)])

    def test_overflow_requires_return_to_bag_and_no_payment(self):
        self.prompt[530:570,300:450] = (215,165,55)
        for body,expected in [("溢出的加速时间将返回行囊",(348,545)),
                              ("溢出的加速时间将返还到行囊，支付元宝",None),("使用加速道具",None)]:
            self.labels = [("提示",238,290),(body,238,395),("取消",128,545),("确定",348,545)]
            self.assertEqual(flow.confirmation(self.reader,self.prompt,overflow=True),expected)

    def setUp(self):
        self.reader = Mock()
        self.reader.labels.return_value = []
        self.reader.read.return_value = "都督府等级20"
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.stop = Mock()
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.city = np.zeros((846,476,3),np.uint8)
        self.offer = panel(["wood"])
        self.queue = self.city.copy()
        paste(self.queue,"x",441,260)
        self.prompt = self.city.copy()
        self.prompt[710:745,300:450] = (215,165,55)
        self.labels = [("一键补齐资源",238,228),("将使用下列道具补齐缺少的资源",238,280),
                       ("1000",80,320),("取消",128,728),("确定",348,728)]
        self.reader.labels.side_effect = lambda im: self.labels if im is self.prompt else []
        self.reader.read.side_effect = lambda im,box,s: (
            "建造队列" if im is self.queue else "都督府等级20")

    def staged(self,n,blue=False):
        from game_packs.sgbh.tasks.report.quest import reference
        im = self.city.copy()
        im[310:380] = (70,123,184)
        im[360:370,15:334] = (28,29,68)
        im[360:370,20:20+n] = (225,200,68)
        for key,x,y in (("up",410,353),("building",122,408)):
            icon = reference("build_"+key).copy()
            if key=="up" and not blue:
                icon[icon.min(axis=2)<204] = 112
            h,w = icon.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = icon
        im[633:680,134:342] = (210,160,44)
        return im

    def staged_task(self,*frames,limit=20,running=None):
        self.reader.read.side_effect = lambda im,b,s: (
            "12时41分51秒" if im is running and b[2:] == (116,27) else
            "建造队列" if im is self.queue else "升" if b[2]==94 else "铁矿等级20")
        clicks = []
        task = MainTask(self.reader,lambda:frames[len(clicks)],lambda x,y,d:clicks.append((x,y)),
                        self.stop,Mock(),3100,lambda im: im is self.city)
        task.build_target = "铁矿等级达到21级"
        task.build_db = self.db
        task.policy = replace(task.policy,build_progress_limit=limit)
        task.build()
        return task,clicks

    def test_warehouse_title_needs_consensus_and_prerequisites(self):
        from game_packs.sgbh.tasks.city import construction
        self.reader.read.side_effect = lambda im,b,s:"仓库等级21" if b[2]==240 else ""
        self.assertEqual(construction.upgrade_panel(self.reader,panel()).identity,("仓库",21))
        self.assertIsNone(construction.upgrade_panel(self.reader,panel(["building"])))
        self.reader.read.side_effect = lambda im,b,s:"仓库等级21" if s == 4 and b[2]==240 else ""
        self.assertIsNone(construction.upgrade_panel(self.reader,panel()))

    def test_running_detail_opens_speed_once_without_reserving_another_upgrade(self):
        full = self.staged(309,True)
        full[633:680,134:342] = 126
        speed = test_main_task.MainTests().build_frame("title","use","gold")
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",1,10,(78,346))]), \
                patch("game_packs.sgbh.tasks.report.main_task.build_timer",return_value=3600) as timer, \
                patch.object(flow,"advance",side_effect=AssertionError):
            task, clicks = self.staged_task(full,speed,running=full)
            self.assertEqual(clicks,[(410,353)])
            self.assertFalse(task.build_close_only)
            timer.assert_called_once()
            self.assertEqual(self.staged_task(full,full,running=full)[1],clicks)
            timer.assert_called_once()
            intermediate = test_main_task.MainTests().build_frame("progress","speed")
            via_speed = self.staged_task(full,intermediate,speed,running=full)[1]
            self.assertEqual(via_speed[:1], clicks)
            self.assertEqual(len(via_speed),2)
            self.assertAlmostEqual(via_speed[1][0],216,delta=2)
            self.assertAlmostEqual(via_speed[1][1],610,delta=2)
            self.assertEqual(timer.call_count,2)
        self.reader.read.side_effect = lambda im,b,s: "12时41分51秒" if b[2:] == (116,27) else "铁矿等级20"
        self.assertIsNone(flow.running_detail(self.reader,full,"煤矿等级达到21级"))
        self.assertIsNone(flow.running_detail(self.reader,full,"铁矿等级达到20级"))
        self.assertIsNone(flow.running_detail(self.reader,self.staged(100,True),task.build_target))
        self.assertIsNone(flow.running_detail(self.reader,self.staged(309),task.build_target))
        self.reader.read.side_effect = lambda im,b,s: "2.1秒" if b[2:] == (116,27) else "铁矿等级20"
        self.assertIsNone(flow.running_detail(self.reader,full,task.build_target))

    def test_direct_running_detail_bottom_speed_button_with_obscured_caption(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = self.city.copy()
        sample = reference("build_progress")
        im[484:484+sample.shape[0],36:36+sample.shape[1]] = sample
        im[767:823,132:345] = (30,190,250)
        im[782:823,220:270] = (165,200,245)
        self.reader.read.side_effect = lambda im,box,s: (
            "铁矿等级20" if box == (135,335,206,48) else "10:1446")
        target = "铁矿等级达到21级"
        self.assertEqual(flow.running_speed_button(self.reader,im,target),(238,795))
        self.assertIsNone(flow.running_speed_button(self.reader,im,"煤矿等级达到21级"))
        self.assertIsNone(flow.running_speed_button(self.reader,im,"铁矿等级达到20级"))
        speed = test_main_task.MainTests().build_frame("title","use","gold")
        for after in (im,speed):
            clicks = []
            task = MainTask(self.reader,lambda: after if clicks else im,
                            lambda x,y,d: clicks.append((x,y)),self.stop,Mock(),3100,Mock())
            task.build_target = target
            with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",1,10,(78,346))]), \
                 patch("game_packs.sgbh.tasks.report.main_task.build_timer",return_value=600):
                task.build()
            self.assertEqual(clicks,[(238,795)])
        self.reader.read.side_effect = lambda im,box,s: (
            "铁矿等级20" if box == (135,335,206,48) else "10:1466")
        self.assertIsNone(flow.running_speed_button(self.reader,im,target))

    def test_free_construction_detail_requires_exact_label_and_two_frames(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = self.city.copy()
        sample = reference("build_progress")
        im[484:484+sample.shape[0],36:36+sample.shape[1]] = sample
        im[749:801,152:324] = (10,180,40)
        target = "伐木场等级达到22级"
        self.reader.read.side_effect = lambda im,box,s: (
            "免费" if box[2]==174 else "00:03:10" if box[2]==108 else "伐木场等级21")
        self.reader.labels.side_effect = None
        self.reader.labels.return_value = [("免费",238,775),("2天02:27:56",238,820)]
        self.assertIsNone(flow.running_free_button(self.reader,im,"铁矿等级达到22级"))
        self.assertEqual(flow.running_free_button(self.reader,im,target),(238,777))
        tap = Mock()
        task = MainTask(self.reader,lambda:im,tap,self.stop,Mock(),3100,Mock())
        task.build_target = target
        task.build()
        tap.assert_called_once_with(238,777,2)
        self.reader.labels.return_value.append(("元宝",300,775))
        self.assertIsNone(flow.running_free_button(self.reader,im,target))

    def test_progress_label_straddling_fill_requires_full_glyphs_and_clock(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = np.zeros_like(self.city)
        bar = reference("build_progress").copy()
        tail = bar[:,36:]
        tail[tail[:,:,1] > 211] = (25,31,46)
        im[480:501,35:89] = bar
        target = "铁矿等级达到22级"
        self.reader.read.side_effect = lambda im,b,s: "19:16:16" if b[2]==108 else "铁矿等级21"
        self.assertTrue(flow.running_state(self.reader,im,target))
        self.assertFalse(flow.running_state(self.reader,im,"煤矿等级达到22级"))
        self.assertFalse(flow.running_state(self.reader,im,"铁矿等级达到21级"))
        with patch("game_packs.sgbh.tasks.report.main_task.clock_digits",return_value=None):
            self.reader.read.side_effect = lambda im,b,s: "19:76:16" if b[2]==108 else "铁矿等级21"
            self.assertFalse(flow.running_state(self.reader,im,target))
        self.reader.read.side_effect = lambda im,b,s: "19:16:16" if b[2]==108 else "铁矿等级21"
        im[480:501,71:89] = (25,31,46)
        self.assertFalse(flow.running_state(self.reader,im,target))

    def test_furnace_low_bar_keeps_hundreds_of_hours_and_checks_panel(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = self.city.copy()
        im[559:580,35:89] = reference("build_progress")
        im[767:823,132:345] = (30,190,250)
        target = "火炉等级达到23级"
        clocks = ["165:08:55","165·08:55","165:08:55",""]
        self.reader.read.side_effect = lambda im,box,s: (
            clocks[s-2] if box[2]==108 else "属性提升" if box[1]==390 else "火炉等级22")
        self.assertEqual(flow.furnace_seconds(self.reader,im,target),594535)
        self.assertEqual(flow.running_speed_button(self.reader,im,target),(238,795))
        class HDFrame(np.ndarray):
            pass
        blurred = im.copy().view(HDFrame)
        blurred[559:580,35:89] = 0
        self.assertFalse(flow.furnace_seconds(self.reader,blurred,target))
        blurred.source_pixels = im.repeat(2,0).repeat(2,1)
        self.assertEqual(flow.furnace_seconds(self.reader,blurred,target),594535)
        self.assertFalse(flow.furnace_seconds(self.reader,blurred,"铁矿等级达到23级"))
        self.assertFalse(flow.running_state(self.reader,im,"铁矿等级达到23级"))
        self.assertFalse(flow.running_state(self.reader,im,"火炉等级达到22级"))
        speed = test_main_task.MainTests().build_frame("title","use","gold")
        clicks = []
        task = MainTask(self.reader,lambda: speed if clicks else im,
                        lambda x,y,d: clicks.append((x,y)),self.stop,Mock(),3100,Mock())
        task.build_target = target
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",60,130,(78,346))]), \
             patch("game_packs.sgbh.tasks.report.main_task.build_timer",return_value=234535), \
             patch("infrastructure.frame_diagnostics.failure") as failure:
            task.build()
        self.assertEqual(clicks,[(238,795)])
        self.assertIn("工期594535秒",failure.call_args.args[3])
        clocks[-1] = "65:08:55"
        self.assertFalse(flow.running_state(self.reader,im,target))
        clocks[:] = ["165:60:00"]*4
        self.assertFalse(flow.running_state(self.reader,im,target))
        clocks[:] = ["165:08:55"]*4
        im[559:580,71:89] = 0
        self.assertFalse(flow.running_state(self.reader,im,target))

    def test_full_green_bar_uses_complete_white_clock_only(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = self.city.copy()
        sample = reference("build_progress")
        im[484:484+sample.shape[0],36:36+sample.shape[1]] = sample
        self.reader.read.side_effect = lambda im,box,s: "001:39" if box[2]==108 else "伐木场等级21"
        with patch("game_packs.sgbh.tasks.report.main_task.clock_digits",return_value="002139") as clock:
            self.assertTrue(flow.running_state(self.reader,im,"伐木场等级达到22级"))
            clock.return_value = None
            self.assertFalse(flow.running_state(self.reader,im,"伐木场等级达到22级"))

    def test_furnace_effect_sheet_with_hand_has_no_production_clock(self):
        from game_packs.sgbh.tasks.city.city_build import build_recommendation
        from game_packs.sgbh.navigation.return_path import escape
        im = self.staged(309,True)
        im[383:440] = 0
        im[335:381,427:470] = 0
        target = "火炉等级达到23级"
        self.reader.labels.return_value = []
        effect = "当前效果"
        self.reader.read.side_effect = lambda im,box,*args: {219:"火炉等级22",176:effect}.get(box[2],"")
        with patch("game_packs.sgbh.vision.task_guides.near_target",return_value=True):
            step = flow.progress(self.reader,im,target)
            self.assertTrue(step and step.ready)
            self.assertEqual(build_recommendation(self.reader,im)[0],("火炉",22))
            self.assertEqual(escape(self.reader,im)[0],"建筑详情")
            self.assertIsNone(flow.progress(self.reader,im,"铁矿等级达到23级"))
            effect = "升级中"
            self.assertIsNone(flow.progress(self.reader,im,target))
            effect = "当前效果"
            im[360:370,200:330] = (28,29,68)
            self.assertIsNone(flow.progress(self.reader,im,target))

    def test_furnace_missing_materials_does_not_spend_or_hold_reservation(self):
        task = Mock(build_db=self.db)
        identity = ("火炉",22)
        self.assertTrue(flow.reserve_upgrade(self.db,identity))
        offer = flow.Upgrade(identity,(347,805),("wood",),("wood",))
        flow.submit_offer(task,offer,"火炉等级达到23级",False)
        task.click.assert_not_called()
        self.assertTrue(flow.reserve_upgrade(self.db,identity))

    def test_full_iron_bar_needs_matching_wide_name_read(self):
        im = self.staged(309,True)
        self.reader.read.side_effect = lambda im,box,s: "铁矿等级21" if box[0]==0 and box[2]==176 else "等级21"
        self.assertTrue(flow.progress(self.reader,im,"铁矿等级达到22级").ready)
        self.assertIsNone(flow.progress(self.reader,im,"煤矿等级达到22级"))

    def test_guided_covered_arrow_requires_full_progress_and_next_level_lock(self):
        target = "铁矿等级达到22级"
        def read(im,box,s):
            return {176:"铁矿等级21",220:lock,94:"升级",90:"耗时" if box[0]==80 else "产出》"}.get(box[2],"")
        self.reader.read.side_effect = read
        lock = "需要建筑等级达到:22级"
        im = self.staged(309,True)
        im[325:385,395:470] = 0
        im[633:680,134:342] = 98
        im[388:430,60:200] = 0
        self.assertIsNone(flow.progress(self.reader,im,target))
        with patch("game_packs.sgbh.vision.task_guides.near_target",return_value=True):
            step = flow.progress(self.reader,im,target)
            self.assertTrue(step.ready)
            self.assertEqual(step.identity,("铁矿",21))
            self.assertIsNone(flow.progress(self.reader,im,"煤矿等级达到22级"))
            lock = "需要建筑等级达到:23级"
            self.assertIsNone(flow.progress(self.reader,im,target))
            lock = "需要建筑等级达到:22级"
            im[360:370,200:330] = (28,29,68)
            self.assertIsNone(flow.progress(self.reader,im,target))

    def test_guided_speed_with_split_yellow_fill_requires_matching_target_and_glyph(self):
        from game_packs.sgbh.tasks.report.quest import reference
        im = np.zeros_like(self.city)
        sample = reference("build_progress")
        im[479:479+sample.shape[0],35:35+sample.shape[1]] = sample
        im[480:500,95:220] = (122,235,122)
        im[760:815,132:344] = (30,190,250)
        im[760:815,215:261] = 0
        target = "伐木场等级达到22级"
        self.reader.read.side_effect = lambda im,box,s: ("升级中" if box[2] == 51 else
            "10:24:38" if box[2] == 108 else "伐木场等级21")
        with patch.object(flow, "building_icon", side_effect=lambda im,key:(238,788) if key=="speed" else None):
            self.assertEqual(flow.running_speed_button(self.reader,im,target), (238,788))
            self.assertIsNone(flow.running_speed_button(self.reader,im,"铁矿等级达到22级"))
            im[760:815,132:180] = 0
            self.assertIsNone(flow.running_speed_button(self.reader,im,target))

    def test_wall_only_uses_small_unobstructed_upper_snow_patch(self):
        from game_packs.sgbh.tasks.city.troop_training import blank_snow_below
        im = np.zeros_like(self.city)
        im[209:242,369:402] = (212,186,166)
        self.assertIsNone(blank_snow_below(im,(237,513),allow_above=True))
        self.assertEqual(blank_snow_below(im,(237,513),allow_above=True,wall=True),(385,225))
        im[220,380] = 0
        self.assertIsNone(blank_snow_below(im,(237,513),allow_above=True,wall=True))

    def test_full_bar_opens_normal_timed_confirmation(self):
        ready = panel()
        ready[770:806,405:437] = (184,210,244)
        task,clicks = self.staged_task(self.staged(309,True),ready,self.city)
        self.assertEqual(len(clicks),2)
        self.assertEqual(clicks[-1],(347,788))
        self.assertTrue(task.build_close_only)

    def test_unmet_requirement_does_not_lock_full_bar(self):
        task,clicks = self.staged_task(self.staged(309,True),panel(["building"]))
        self.assertEqual(len(clicks),1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM construction").fetchone()[0],0)

    def test_staged_start_and_close_without_acceleration(self):
        speed = test_main_task.MainTests().build_frame("title")
        paste(speed,"x",441,206)
        task,clicks = self.staged_task(self.staged(0),self.staged(125),self.staged(309,True),
                                       speed,self.city)
        self.assertEqual(len(clicks),3)
        self.assertEqual(clicks[0],clicks[1])
        self.assertAlmostEqual(clicks[2][0],410,delta=2)
        with patch.object(task,"finish_free",side_effect=AssertionError):
            task.leave(building=True)
        self.assertEqual(clicks[-1],(441,206))

    def test_staged_refill_and_stop_when_unchanged(self):
        first = self.staged(0)
        task,clicks = self.staged_task(first,supply(),self.prompt,first,first)
        self.assertEqual(len(clicks),4)
        self.assertEqual(clicks[1:3],[(238,780),(348,728)])
        self.assertEqual(clicks[0],clicks[-1])
        self.assertEqual(self.staged_task(first)[1],[])
        self.assertIsNone(flow.progress(self.reader,first,"煤矿升级到21级"))
        self.assertIsNone(flow.progress(self.reader,self.staged(125,True),task.build_target))
        self.assertIsNone(flow.progress(self.reader,self.staged(309),task.build_target))

    def test_staged_limit_and_busy(self):
        task,clicks = self.staged_task(self.staged(0),self.staged(120),limit=1)
        self.assertEqual(len(clicks),1)
        task,clicks = self.staged_task(self.staged(309,True),self.queue,self.city)
        task.leave(building=True)
        self.assertEqual(len(clicks),2)
        self.assertEqual(clicks[-1],(441,260))
        task,clicks = self.staged_task(self.queue,self.city)
        task.leave(building=True)
        self.assertEqual(clicks,[(441,260)])

    def test_centered_target_opens_speed_and_checks_stock(self):
        from game_packs.sgbh.tasks.city.speedups import Item
        radial = self.city.copy()
        speed = test_main_task.MainTests().build_frame("title","use","gold")
        self.reader.labels.side_effect = lambda im: [("20铁矿",230,310)] if im is self.city else []
        with patch.object(flow,"menu",side_effect=lambda r,im,t:
                          ("加速","铁矿",(282,490)) if im is radial else None), patch(
                "game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",1,10,(78,346))]), patch(
                "game_packs.sgbh.tasks.report.main_task.build_timer",return_value=3600) as timer:
            task,clicks = self.staged_task(self.city,radial,speed)
            self.assertEqual(clicks,[(230,310),(282,490)])
            timer.assert_called_once()
            self.assertEqual(self.staged_task(speed)[1],[])
            self.assertEqual(timer.call_count,2)
        self.reader.labels.side_effect = None
        self.reader.labels.return_value = [("当前建造队列不足",238,375)]
        self.assertTrue(flow.queue_message(self.reader,self.city))

    def test_hand_covers_second_glyph(self):
        frame = self.staged(120)
        paste(frame,"timed",238,654)
        frame[637:678,241:280] = 222
        self.reader.read.side_effect = lambda im,b,s: "铁矿等级20" if b[2]==219 else ""
        self.assertEqual(flow.progress(self.reader,frame,"铁矿升级到21级").pixels,120)

    def replay(self,*frames,refill=True):
        state = iter(frames)
        frame = next(state)
        clicks = []
        def tap(x,y,delay):
            nonlocal frame
            clicks.append((x,y))
            frame = next(state)
        task = MainTask(self.reader,lambda:frame,tap,self.stop,Mock(),3100,lambda im: im is self.city)
        task.build_target = "都督府等级达到21级"
        task.policy = replace(task.policy,build_refill=refill)
        task.build_db = self.db
        flow.upgrade(task,"都督府",task.build_target)
        task.leave(building=True)
        return clicks

    def test_queue_closes_both_without_locking_next_round(self):
        ready = panel()
        self.assertEqual(self.replay(ready,self.queue,ready,self.city),
                         [(347,788),(441,260),(452,356)])
        self.assertEqual(self.replay(ready,self.city),[(347,788)])
        self.assertEqual(self.replay(ready,self.city),[(452,356)])

    def test_disabled_closes_both(self):
        self.assertEqual(self.replay(self.offer,supply(),self.offer,self.city,refill=False),
                         [(347,788),(440,155),(452,356)])

    def test_refill_confirm_and_recheck(self):
        self.assertEqual(self.replay(self.offer,supply(),self.prompt,panel(),self.city),
                         [(347,788),(238,780),(348,728),(347,788)])
        self.labels[1] = ("购买元宝",238,280)
        self.assertIsNone(flow.confirmation(self.reader,self.prompt))

    def test_guided_menu_to_two_resource_sheet(self):
        from game_packs.sgbh.tasks.city.construction import refill_button
        guide = self.city.copy()
        arrow = game_sample("poll_upgrade")
        h,w = arrow.shape[:2]
        guide[490:490+h,219:219+w] = arrow
        guide[490:490+h,241:219+w] = 225  # hand covering the right edge
        ready = self.city.copy()
        paste(ready,"conditions",238,555)
        paste(ready,"x",452,355)
        for i,key in enumerate((None,None,"wood","coal")):
            y = 587+round(i*39.5)
            ready[y-19:y+19,10:464] = (94,66,44)
            if key:
                paste(ready,key,65,y)
            paste(ready,"check",311,y)
        ready[765:820,242:455] = (215,165,55)
        paste(ready,"timed",343,778)
        paste(ready,"clock",306,798)
        def read(im,box,s):
            if im is guide:
                return {175:"20都督府",66:"详情"}.get(box[2],"")
            return "都督府等级20"
        self.reader.read.side_effect = read
        clicks = []
        images = [guide,ready,self.city]
        task = MainTask(self.reader,lambda:images[len(clicks)],lambda x,y,d:clicks.append((x,y)),
                        self.stop,Mock(),3100,lambda im:im is self.city)
        task.build_db = self.db
        task.build_target = "都督府等级达到21级"
        task.build()
        self.assertEqual(len(clicks),2)
        self.assertAlmostEqual(clicks[0][0],238,delta=3)
        self.assertEqual(clicks[1],(347,788))
        short = supply()
        short[700:730,300:] = 0
        self.assertEqual(refill_button(short,2),(238,780))
        self.assertIsNone(refill_button(short,4))

    def test_menu_identity(self):
        for key,action,x in (("poll_upgrade","升级",238),("research_accel","加速",278)):
            frame = self.city.copy()
            icon = game_sample(key)
            h,w = icon.shape[:2]
            frame[490:490+h,x:x+w] = icon
            self.reader.read.side_effect = lambda im,b,s: "都督府" if b[2]==175 else action
            self.assertEqual(flow.menu(self.reader,frame,"都督府等级达到21级")[:2],(action,"都督府"))
            self.assertIsNone(flow.menu(self.reader,frame,"太学院等级达到21级"))

    def test_reserves_and_overflow_prompt(self):
        policy = current_rules()
        self.assertEqual(policy.build_speed_reserve_minutes,3100)
        self.assertTrue(policy.build_refill)
        for invalid in (True,-1,1.5,"4000"):
            with self.assertRaises(ValueError):
                policy.for_task({"speed_reserve":invalid})
        items = [Item("all",1,40,(56,346)),Item("all",60,79,(158,346))]
        self.assertFalse(construction_counts(items+items))
        frame = test_main_task.MainTests().build_frame("title","use","gold","one","total","corner")
        for reserve,seconds,expected in [(4000,60188,0),(3777,60188,0),(3776,60188,1),
                                         (3100,60188,1),(3100,3540,2)]:
            tap = Mock()
            self.prompt[530:570,300:450] = (215,165,55)
            self.labels = [("提示",238,290),("溢出的加速时间将返还到行囊。",238,395),
                           ("取消",128,545),("确定",348,545)]
            self.reader.read.side_effect = None
            self.reader.read.return_value = "01:00:00"
            # For the overflow case only the hour tile is available.
            stock = items[1:] if expected == 2 else items
            task = MainTask(self.reader,lambda:(self.prompt if expected==2 else self.city) if tap.called else frame,
                            tap,self.stop,Mock(),reserve,Mock())
            with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=stock), patch("game_packs.sgbh.tasks.report.main_task.build_timer",return_value=seconds):
                task.build()
            self.assertEqual(tap.call_count,expected,(reserve,seconds,tap.call_args_list))
            if expected == 2:
                tap.assert_called_with(348,545,1)

