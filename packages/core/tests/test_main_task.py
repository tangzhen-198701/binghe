import unittest
from threading import Event
from dataclasses import replace
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.report.main_task import MainTask, allowed, enabled, objective
from game_packs.sgbh.tasks.city.speedups import Item, inventory, plan, usable, remaining_seconds
from game_packs.sgbh.tasks.report.quest import reference


class MainTests(unittest.TestCase):
    def setUp(self):
        # Keep old sample inventories under a custom 500-minute policy.
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        self.enterContext(rule_session(replace(current_rules(),build_speed_reserve_minutes=500)))

    def test_objectives(self):
        self.assertEqual(objective("讨伐通过35一10关349/350"), "讨伐")
        self.assertEqual(objective("将5名武将提升至60级"), "武将")
        self.assertEqual(objective("仓库等级达到19级18/19"), "建筑")
        self.assertEqual(objective("使节馆舍等级达到19级18/19"), "建筑")
        self.assertEqual(objective("军医所等级达到19级18/19"), "建筑")
        self.assertIsNone(objective("击败40次17级以上的流寇"))

    def test_stock(self):
        from game_packs.sgbh.tasks.city.speedups import SAMPLES
        image = np.zeros((700,476,3),np.uint8)
        for i,kind in enumerate(SAMPLES):
            for j,m in enumerate((1,60)):
                y,x = 70+i*137, 37+j*173
                image[y:y+82,x:x+82] = reference(f"main_{kind}{m}")
        items = inventory(image)
        self.assertEqual(len(items),8)
        counts = usable(items)
        self.assertEqual(counts,{("build",1):1320,("build",60):1})
        self.assertEqual(sum(m*n for (_,m),n in counts.items()),1380)

    def test_finish_or_skip(self):
        items = [Item("build",1,200,None),Item("build",60,5,None)]
        self.assertEqual(plan(items,301,200),[])
        self.assertEqual(plan(items,300,200),[("build",60,5)])
        self.assertEqual(plan(items,1,500),[])
        self.assertEqual(plan(items,None,0),[])
        self.assertEqual(plan(items[1:],61,200),[])
        self.assertEqual(plan(items[1:],61,180),[("build",60,2)])
        self.assertEqual(remaining_seconds([("05:00:01",0,0)]),18001)
        self.assertIsNone(remaining_seconds([("05:00:01",0,0),("01:00:00",0,0)]))

    def test_disabled_button(self):
        self.assertFalse(enabled(reference("main_disabled"),(20,20)))

    def test_power_integer_requires_compact_glyphs_and_unit(self):
        from game_packs.sgbh.tasks.report.main_task import power
        im = np.zeros((50,180,3),np.uint8)
        read = Mock()
        read.read.return_value = "249万"
        for x in (20,30,41):
            im[23:36,x:x+8] = 255
        im[22:38,53:69] = 255
        self.assertEqual(power(read,im,(83,30),False),2490000)
        im[23:36,20:28] = 0
        im[23:36,13:21] = 255
        self.assertIsNone(power(read,im,(83,30),False))

    def test_power(self):
        self.assertTrue(allowed(2274000,2392000))
        self.assertTrue(allowed(2192000,2392000))
        self.assertFalse(allowed(2191999,2392000))
        self.assertFalse(allowed(None,2392000))

    def test_campaign_guard(self):
        for readings,starts in [([(2274000,2392000)]*2,True),
                                ([(2100000,2392000)]*2,False),
                                ([(2274000,2392000),(2274000,2592000)],False)]:
            frames = iter(["chest fight"]*4+["reward claim"]*2+["next"]*2+["fight"]*3+["start","start","next"])
            tap = Mock()
            task = MainTask(Mock(),lambda: next(frames),tap,Event(),Mock(),300,Mock())
            def find(im,key):
                return (key,0) if key in im.split() else None
            with patch("game_packs.sgbh.tasks.report.main_task.icon",side_effect=find), patch("game_packs.sgbh.tasks.events.poll_campaign.formation",side_effect=[(None,*p,("start",0)) for p in readings]), \
                    patch("game_packs.sgbh.tasks.events.poll_campaign.stage",return_value=None), patch("game_packs.sgbh.tasks.events.poll_campaign.page", return_value=("关卡",(243,811),(65,803))), \
                    patch("game_packs.sgbh.tasks.events.poll_campaign.reward_action",side_effect=lambda reader,im: ("继续",("next",0)) if im=="next" else None), \
                    patch("game_packs.sgbh.tasks.events.poll_campaign.chest",side_effect=lambda im:find(im,"chest")), \
                    patch("game_packs.sgbh.tasks.events.poll_campaign.reward_panel",return_value=("领取",("claim",0))), \
                    patch("game_packs.sgbh.tasks.events.poll_campaign.chapter_prize",return_value=None):
                task.campaign()
            self.assertEqual([c.args[0] for c in tap.call_args_list],
                             ["chest","claim","next","fight"] + (["start","next"] if starts else []))

    def test_report_hub_claim_before_entering_chapter_once(self):
        hub = ("南征北战",(230,706),(66,809))
        chapter = ("关卡",(238,810),(66,809))
        task = MainTask(Mock(),lambda:"hub",Mock(),Event(),Mock(),300,Mock())
        with patch("game_packs.sgbh.tasks.events.poll_campaign.arrival",side_effect=[hub,chapter]), \
                patch("game_packs.sgbh.tasks.events.poll_campaign.chest",return_value=(332,671)) as chest, \
                patch("game_packs.sgbh.tasks.events.poll_campaign.page",return_value=hub), \
                patch("game_packs.sgbh.tasks.events.poll_campaign.reward_panel",return_value=("领取",(237,593))), \
                patch("game_packs.sgbh.tasks.events.poll_campaign.reward_action",return_value=("继续",(237,786))), \
                patch("game_packs.sgbh.tasks.report.main_task.icon",return_value=None):
            task.campaign()
        self.assertEqual([c.args[:2] for c in task.tap.call_args_list],[(332,671),(237,593),(237,786),(230,706)])
        self.assertEqual(chest.call_count,2)

    def test_chapter_to_unrated_formation(self):
        tap = Mock()
        task = MainTask(Mock(),lambda: "next",tap,Event(),Mock(),300,Mock())
        task.policy = replace(task.policy, campaign_start_unrated=True)
        with patch("game_packs.sgbh.tasks.events.poll_campaign.chest",return_value=None), patch("game_packs.sgbh.tasks.events.poll_campaign.arrival",side_effect=[("章节完成",(240,800)),("配阵",(335,810))]), \
                patch("game_packs.sgbh.tasks.events.poll_campaign.formation",return_value=(None,None,None,(335,810))), \
                patch("game_packs.sgbh.tasks.report.main_task.icon",return_value=(239,799)):
            task.campaign()
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(240,800),(335,810),(239,799)])

    def campaign_result(self, labels, clock, *, linger=True):
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader = Mock()
        reader.labels.return_value = labels
        reader.read.side_effect = lambda im, box, scale: (
            "返回" if box[0] < 180 and any("返回" in t for t,_,_ in labels) else "重新开始")
        image = np.zeros((846,476,3),np.uint8)
        image[618:672,16:226] = image[618:672,249:459] = (216,156,45)
        task = MainTask(reader,lambda:image,Mock(),stop,Mock(),300,lambda im:False,Mock())
        if not linger:
            task.tap.side_effect = lambda x,y,delay: labels.clear() if x == 121 else None
        with patch("game_packs.sgbh.tasks.events.poll_campaign.arrival",return_value=("关卡",(238,810))), patch("game_packs.sgbh.tasks.events.poll_campaign.stage",return_value=None), \
                patch("game_packs.sgbh.tasks.report.main_task.icon",side_effect=lambda im,key:(238,810) if key=="fight" and not task.tap.called else None), \
                patch("game_packs.sgbh.tasks.events.poll_campaign.formation",return_value=(None,2625000,2625000,(335,810))), \
                patch("game_packs.sgbh.tasks.report.main_task.time.monotonic",side_effect=clock):
            task.campaign()
        return task

    def test_report_loss_returns_once_even_if_screen_lingers(self):
        for labels in ([("返回",121,645),("重新开始",354,645)],
                       [("返回重新开始",238,645),("点击任意位置退出",238,816)]):
            task = self.campaign_result(labels,[0,1,121])
            self.assertEqual([c.args[:2] for c in task.tap.call_args_list],[(238,810),(335,810),(121,645)])
            task.recover_map.assert_called_once_with(wait_queue=False)

    def test_report_loss_exits_normally_without_refresh(self):
        task = self.campaign_result([("返回",121,645),("重新开始",354,645)],[0,1],linger=False)
        self.assertEqual([c.args[:2] for c in task.tap.call_args_list],[(238,810),(335,810),(121,645)])
        task.recover_map.assert_not_called()

    def test_unknown_campaign_result_recovers_without_restart(self):
        task = self.campaign_result([("重新开始",354,645)],[0,1,120])
        self.assertEqual([c.args[:2] for c in task.tap.call_args_list],[(238,810),(335,810)])
        task.recover_map.assert_called_once_with(wait_queue=False)

    def build_frame(self, *keys):
        image = np.zeros((846,476,3),np.uint8)
        centers = {"arrow":(382,123), "building":(160,175), "speed":(216,610),
                   "progress":(85,292), "title":(230,206), "corner":(121,310),
                   "use":(241,624), "gold":(93,624), "one":(387,552), "total":(204,503)}
        for key in keys:
            if key == "corner":
                sample = reference("build_selection")
                for x,y in [(0,0),(76,0),(0,75),(76,75)]:
                    image[299+y:317+y,111+x:129+x] = sample[y:y+18,x:x+18]
                continue
            x,y = centers[key]
            sample = reference("build_"+key)
            h,w = sample.shape[:2]
            x,y = x-w//2,y-h//2
            image[y:y+h,x:x+w] = sample
        return image

    def test_build_skips_without_spending(self):
        reader,tap = Mock(),Mock()
        reader.labels.return_value = []
        reader.read.return_value = "05:01:01"
        image = self.build_frame("title","use","gold")
        task = MainTask(reader,lambda:image,tap,Event(),Mock(),200,Mock())
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",1,500,(120,320))]):
            task.build()
        tap.assert_not_called()

    def test_current_countdown_must_be_readable_before_spending(self):
        reader, tap = Mock(), Mock()
        reader.labels.return_value = []
        reader.read.return_value = "01:00:00"
        panel = self.build_frame("title","use","gold","one","total","corner")
        task = MainTask(reader, lambda:panel, tap, Event(), Mock(), 500, Mock())
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",60,20,(158,346))]), \
                patch("game_packs.sgbh.tasks.report.main_task.build_timer",side_effect=[8000,None,None,None]):
            task.build()
        tap.assert_not_called()

    def test_retry_and_single_use(self):
        reader,tap = Mock(),Mock()
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,s: "01:00:00" if box[2]==74 else "04:13:26"
        first = self.build_frame("arrow","building")
        second = self.build_frame("progress","speed")
        panel = self.build_frame("title","use","gold","one","total","corner")
        frames = iter([first,first,first,second,panel,panel]+[panel]*5)
        task = MainTask(reader,lambda:next(frames),tap,Event(),Mock(),300,Mock())
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",60,20,(158,346))]):
            task.build()
        expected = [(382,123),(382,123),(216,610),(241,624)]
        self.assertEqual(len(tap.call_args_list),len(expected))
        for call,(x,y) in zip(tap.call_args_list,expected):
            self.assertAlmostEqual(call.args[0],x,delta=2)
            self.assertAlmostEqual(call.args[1],y,delta=2)

    def test_gold_never_substitutes_for_use(self):
        from game_packs.sgbh.tasks.report.main_task import safe_use
        image = self.build_frame("title","gold","one","total","corner")
        self.assertIsNone(safe_use(image,Item("build",60,20,(158,346)),Mock(),20))

    def test_block_gold_even_if_another_detector_requests_it(self):
        panel = self.build_frame("gold","use")
        tap = Mock()
        task = MainTask(Mock(),lambda:panel,tap,Event(),Mock(),300,Mock())
        task.frame()
        with self.assertRaisesRegex(RuntimeError,"立刻完成"):
            task.click((93,624))
        tap.assert_not_called()

    def test_animation_obscures_speed_but_not_character_and_edges(self):
        from game_packs.sgbh.tasks.report.main_task import building_icon
        button = reference("build_speed_plain").copy()
        button[:,122:154] = 220
        button[:,45:58] = 255
        screen = np.zeros((480,390,3),np.uint8)
        screen[300:356,34:247] = button
        self.assertEqual(building_icon(screen,"speed"),(140,328))
        screen[300:356,34:85] = 0
        self.assertIsNone(building_icon(screen,"speed"))

    def test_same_build_once_per_round(self):
        from game_packs.sgbh.tasks.daily.daily import gather_round
        image = np.full((846,476,3),220,np.uint8)
        image[184:219,310:406] = reference("main_go")
        reader,stop,tap = Mock(),Mock(),Mock()
        stop.is_set.return_value = False
        reader.labels.return_value = [("主线任务",200,120),("支线任务",210,260)]
        reader.read.return_value = "仓库等级达到22级21/22"
        def attempt():
            task = MainTask(reader,lambda:image,tap,stop,Mock(),300,Mock())
            task.build,task.leave = Mock(return_value=None),Mock()
            return task.attempt(image)
        with gather_round():
            self.assertTrue(attempt())
            self.assertFalse(attempt())
            reader.read.return_value = "仓库等级达到23级22/23"
            self.assertTrue(attempt())
        with gather_round():
            self.assertTrue(attempt())
        self.assertEqual(tap.call_count,3)

    def test_reopen_report_once_then_scan_other_tasks(self):
        from game_packs.sgbh.tasks.report.quest import read_task
        reader, tap, phone = Mock(), Mock(), Mock()
        image = np.full((846,476,3),220,np.uint8)
        image[184:219,310:406] = reference("main_go")
        tab = ["主线任务"]
        reader.labels.return_value = [("主线任务",200,120),("支线任务",210,260)]
        def read(im,box,*args):
            if box==(172,67,136,46):
                return tab[0]
            if box==(0,120,476,70):
                return "伐木场等级达到19级18/19"
            return ""
        reader.read.side_effect = read
        def click(x,y,delay):
            if y==743:
                tab[0] = "主线任务" if x==120 else "日常任务"
        tap.side_effect = click
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        task = MainTask(reader,lambda:image,tap,stop,Mock(),300,Mock())
        task.build = Mock(return_value="missed")
        task.leave = Mock()
        controls = {"tasks":(35,690),"daily":(365,743),"main":(120,743),"close":(449,90)}
        with patch("game_packs.sgbh.tasks.report.quest.task_control",side_effect=lambda im,key:controls[key]), patch("game_packs.sgbh.tasks.report.quest.rows",return_value=[]):
            read_task(phone,reader,lambda:image,tap,stop,Mock(),True,task)
        clicks = [c.args[:2] for c in tap.call_args_list]
        self.assertEqual(clicks.count((358,201)),2)
        self.assertEqual(clicks.count((35,690)),3)
        self.assertIn((365,743),clicks)
        self.assertEqual(task.leave.call_count,2)

    def test_stuck_building_sheet_recovers_without_repeated_clicks(self):
        image = self.build_frame("arrow","building")
        stop, tap, recover = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader = Mock()
        reader.labels.return_value = []
        task = MainTask(reader,lambda:image,tap,stop,Mock(),300,lambda im:False,recover)
        task.leave(building=True)
        self.assertEqual(tap.call_count,1)
        recover.assert_called_once_with()

    def test_build_excludes_universal_even_if_short_one_minute(self):
        stock = [Item("build",1,300,None),Item("all",60,82,None),Item("all",1,134,None)]
        self.assertEqual(plan(stock,100,200),[("build",1,100)])
        self.assertEqual(plan(stock,101,200),[])
        self.assertEqual(plan(stock[1:],1,0),[])
        stock[0] = Item("build",1,1320,None)
        stock.append(Item("build",60,1,None))
        self.assertEqual(plan(stock,233,200),[("build",60,1),("build",1,173)])

    def test_recheck_rejects_universal_inventory_change(self):
        reader,tap = Mock(),Mock()
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,s: "01:00:00" if box[2]==74 else "01:00:28"
        panel = self.build_frame("title","use","gold","one","total","corner")
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        task = MainTask(reader,lambda:panel,tap,stop,Mock(),200,Mock())
        special = [Item("build",60,10,(158,346))]
        both = special + [Item("all",60,80,(363,346))]
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",side_effect=[both,both,[]]+[special]*6):
            task.build()
        tap.assert_not_called()

    def test_hour_then_minute_selection_stops_below_one_minute(self):
        panel = self.build_frame("title","use","gold","one","total","corner")
        minute = panel.copy()
        minute[299:392,111:205] = 0
        minute[299:392,9:103] = panel[299:392,111:205]
        frames = iter([panel,panel,panel,minute,minute,minute,minute])
        reader, tap = Mock(),Mock()
        task = MainTask(reader,lambda:next(frames),tap,Event(),Mock(),200,Mock())
        def stock(n):
            return [Item("build",1,n,(56,346)),Item("all",60,82,(320,346))]
        both = stock(1320)+[Item("build",60,1,(158,346))]
        inventories = [both,both,both,stock(1320),stock(1320),stock(1319),stock(1319),stock(1318)]
        reader.labels.return_value = []
        times = ["01:02:19","01:02:18","00:02:17","00:02:16",
                 "00:01:15","00:01:14","00:00:13"]
        timers = iter([t for t in times for _ in range(3)])
        durations = iter(["01:00:00"]*2+["00:01:00"]*4)
        reader.read.side_effect = lambda im,box,s: next(durations) if box[2]==74 else next(timers)
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",side_effect=inventories):
            task.build()
        self.assertEqual([c.args[:2] for c in tap.call_args_list],
                         [(241,624),(56,346),(241,624),(241,624)])

    def test_partial_selection_and_subminute_do_not_spend(self):
        from game_packs.sgbh.tasks.report.main_task import safe_use
        panel = self.build_frame("title","use","gold","one","total","corner")
        panel[299:317,187:205] = 0
        item = Item("build",60,1,(158,346))
        self.assertIsNone(safe_use(panel,item,Mock(),1))
        reader,tap = Mock(),Mock()
        reader.labels.return_value = []
        reader.read.return_value = "00:00:59"
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[item]):
            MainTask(reader,lambda:panel,tap,Event(),Mock(),0,Mock()).build()
        tap.assert_not_called()
        self.assertEqual(remaining_seconds([("03.31.29",0,0)]),12689)

    def test_hour_then_delayed_batch_rechecks_stock_and_timer(self):
        panel = self.build_frame("title","use","gold","one","total","corner")
        batch = self.build_frame("title","use","gold","total","corner")
        closed = np.zeros_like(panel)
        frames = iter([panel]*2+[batch]*4+[closed]*3)
        hour = Item("build",60,1,(158,346))
        minute = Item("build",1,633,(158,346))
        stock = [minute._replace(point=(56,346)),hour]
        reader,tap,stop = Mock(),Mock(),Mock()
        reader.labels.return_value = []
        reader.read.side_effect = ["01:00:00"]*2+["132","02:12:00"]*2
        stop.wait.return_value = stop.is_set.return_value = False
        task = MainTask(reader,lambda:next(frames),tap,stop,Mock(),200,Mock())
        with patch("infrastructure.frame_diagnostics.failure") as diagnostic, patch("game_packs.sgbh.tasks.city.speedups.inventory",side_effect=[stock]*4+[[minute]]*3), patch(
                "game_packs.sgbh.tasks.report.main_task.build_timer",side_effect=[11535,11534,None,11534,7932,7931]):
            task.build()
        self.assertEqual([c.args for c in tap.call_args_list],[(241,624,1)]*2)
        diagnostic.assert_called_once()
        self.assertIs(diagnostic.call_args.args[2],closed)
        self.assertIn("132分钟",diagnostic.call_args.args[3])
        self.assertIn("待核实",diagnostic.call_args.args[3])

    def test_slider_single_digit_still_requires_matching_duration(self):
        from game_packs.sgbh.tasks.report.main_task import selected_count
        from game_packs.sgbh.tasks.city.speedups import examples
        image = np.zeros((846,476,3),np.uint8)
        three = next(mask for digit,mask in examples() if digit == "3")
        image[547:563,378:390] = (three[:,:,None]>.5)*255
        reader = Mock()
        for duration,limit,result in [("03:00:00",3,3),("02:00:00",3,None),("03:00:00",2,None)]:
            for labels in ((), (("建造加速",230,206),)):
                reader.read.side_effect = ["",duration]*2
                self.assertEqual(selected_count(reader,image,(241,624),60,limit,labels=labels),result)
        image[550:560,366:371] = 255
        reader.read.side_effect = [""]
        self.assertIsNone(selected_count(reader,image,(241,624),60,3))

    def test_two_digit_slider_requires_exact_inventory_and_duration(self):
        from game_packs.sgbh.tasks.report.main_task import selected_count
        from game_packs.sgbh.tasks.city.speedups import examples, slider_pair
        image = self.build_frame("title","use","gold","total","corner")
        crop = image[537:574,348:420]
        for x, digit in ((23,"4"),(37,"1")):
            mask = next(mask for label,mask in examples() if label == digit)
            crop[10:26,x:x+12] = (mask[:,:,None]>.5)*255
        self.assertEqual(slider_pair(crop),41)
        for limit, duration, expected in ((59,"00:41:00",41),(40,"00:41:00",None),(59,"00:42:00",None)):
            reader=Mock()
            reader.read.side_effect = ["",duration]*2
            self.assertEqual(selected_count(reader,image,(241,624),1,limit),expected)
        crop[1,1] = 255
        self.assertIsNone(slider_pair(crop))

    def test_batch_rejects_excess_or_inconsistent_duration(self):
        from game_packs.sgbh.tasks.report.main_task import selected_count
        reader = Mock()
        image = self.build_frame("title","use","gold","total","corner")
        for reads in (["133"], ["132","02:13:00"], ["132","02:12:00","131","02:11:00"]):
            reader.read.side_effect = reads
            self.assertIsNone(selected_count(reader,image,(241,624),1,132))

    def test_small_clock_recovers_from_missing_digits_and_punctuation(self):
        from game_packs.sgbh.tasks.report.main_task import build_timer
        image = self.build_frame("title")
        reader = Mock()
        # 01:54:12 on the green timer. Original color OCR lost the last digit.
        reader.read.side_effect = ["01:54:1","01:,54:","01,54:12","01,54:12","01:,54:",
                                   "01:54:12","01:54:12","01:54:襝","01:541"]
        self.assertEqual(build_timer(reader,image,(230,206)),6852)
        reader.read.side_effect = ["01:53:42","01,53:42","01,53:42","01:53:42","0V53:42",
                                   "O):53:42","0:53:42","01:5342","01:5342"]
        self.assertEqual(build_timer(reader,image,(230,206)),6822)

    def test_small_clock_blocks_conflicts_and_incomplete_digits(self):
        from game_packs.sgbh.tasks.report.main_task import build_timer
        image = self.build_frame("title")
        reader = Mock()
        for masked in (["01:53:42","01:53:42","01:53:12",""], ["01:54:1"]*8):
            reader.read.side_effect = [""]*5 + masked
            self.assertIsNone(build_timer(reader,image,(230,206)))
        reader.read.side_effect = ["01:53:12"]+[""]*4+["01:53:42"]*4
        self.assertIsNone(build_timer(reader,image,(230,206)))

    def test_budget_includes_free_tail_before_any_charge(self):
        panel = self.build_frame("title","use","gold","total","corner")
        panel[538:573,305:340] = 160  # disabled plus, maximum selected
        free = self.build_frame("progress")
        free[585:635,145:275] = (40,190,240)
        # Even a personal reserve of 200 cannot lower the 500-minute floor.
        for stock,expected in ((606,[(241,624,1),(210,610,2)]),(605,[])):
            with self.subTest(stock=stock):
                reader,tap,stop = Mock(),Mock(),Mock()
                stop.wait.return_value = stop.is_set.return_value = False
                reader.labels.side_effect = lambda im: [("免费",210,610)] if im is free else []
                reader.read.side_effect = lambda im,box,s: {
                    72:"93",74:"OI:33:00" if s==3 else "01:33:00",130:"免费"
                }[box[2]]
                frames = iter([panel,panel,free])
                task = MainTask(reader,lambda:next(frames),tap,stop,Mock(),200,Mock())
                with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("build",1,stock,(158,346))]), patch(
                        "game_packs.sgbh.tasks.report.main_task.build_timer",side_effect=[6333,6332]):
                    task.build()
                self.assertEqual([c.args for c in tap.call_args_list],expected)

    def test_free_first_without_inventory_and_never_with_price(self):
        free = self.build_frame("title")
        free[575:630,153:323] = (25,185,52)
        reader,tap = Mock(),Mock()
        reader.labels.return_value = [("免費",238,602)]
        reader.read.return_value = "免费"
        task = MainTask(reader,lambda:free,tap,Event(),Mock(),3100,Mock())
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",side_effect=AssertionError):
            task.build()
        tap.assert_called_once_with(238,602,2)
        panel = self.build_frame("title","use","gold","total","corner")
        from game_packs.sgbh.tasks.report.main_task import building_icon
        x,y = building_icon(panel,"gold")
        for detail in ("立刻完成免费","立刻完成1675","免费礼包"):
            with self.subTest(detail=detail):
                reader,tap = Mock(),Mock()
                reader.labels.return_value = [("免费",x,y+20)]
                reader.read.return_value = detail
                task = MainTask(reader,lambda:panel,tap,Event(),Mock(),200,Mock())
                with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=[Item("all",1,999,(158,346))]):
                    task.build()
                tap.assert_not_called()

    def test_no_extra_batch_after_maximum_even_if_unchanged_panel(self):
        panel = self.build_frame("title","use","gold","total","corner")
        panel[538:573,305:340] = 160
        reader,tap,stop = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,s: {72:"93",74:"01:33:00"}[box[2]]
        task = MainTask(reader,lambda:panel,tap,stop,Mock(),200,Mock())
        def stock(n):
            return [Item("build",1,n,(158,346))]
        with patch("game_packs.sgbh.tasks.city.speedups.inventory",side_effect=[stock(1320)]*3+[stock(1227)]*5), patch(
                "game_packs.sgbh.tasks.report.main_task.build_timer",side_effect=[6303,6302]+[721]*5):
            task.build()
        tap.assert_called_once_with(241,624,1)

    def test_tight_hour_budget_skips_before_selection(self):
        panel = self.build_frame("title","use","gold","one","total","corner")
        minute = self.build_frame("title","use","gold","total","corner")
        minute[299:392,9:103] = panel[299:392,111:205]
        minute[299:392,111:205] = 0
        minute[538:573,305:340] = 160
        for n,expected in ((533,[]),(532,[])):
            with self.subTest(inventory=n):
                items = [Item("build",60,1,(158,346)),Item("build",1,n,(56,346))]
                reader,tap,stop = Mock(),Mock(),Mock()
                stop.wait.return_value = stop.is_set.return_value = False
                reader.labels.return_value = []
                reader.read.side_effect = lambda im,box,s: {72:"93",74:"01:33:00"}[box[2]]
                frames = iter([panel]+[minute]*6)
                task = MainTask(reader,lambda:next(frames),tap,stop,Mock(),200,Mock())
                with patch("game_packs.sgbh.tasks.city.speedups.inventory",return_value=items), patch(
                        "game_packs.sgbh.tasks.report.main_task.build_timer",side_effect=[6303,6302]):
                    task.build()
                self.assertEqual([c.args for c in tap.call_args_list],expected)

    def test_free_label_next_to_price_is_not_a_free_action(self):
        from game_packs.sgbh.tasks.report.main_task import free_button
        panel = self.build_frame("title","use","gold","total","corner")
        reader = Mock()
        reader.labels.return_value = [("免费",93,624),("1675",105,635)]
        reader.read.return_value = "免费"
        self.assertIsNone(free_button(reader,panel))
