"""Synthetic regression cases from the two A turns, without account snapshots."""
import unittest
from unittest.mock import Mock, patch

import numpy as np
from game_packs.sgbh.tasks.city import construction
from game_packs.sgbh.tasks.hero import guided_star
from game_packs.sgbh.tasks.hero import hero_training
from game_packs.sgbh.tasks.city import resident
from game_packs.sgbh.vision import task_guides
from game_packs.sgbh.tasks.hero.hero_roster import Card
from game_packs.sgbh.tasks.report.quest import game_sample
from game_packs.sgbh.tasks.report.main_task import MainTask


class December28(unittest.TestCase):
    def test_wrapped_reply_text_breaks_interior_but_not_the_row(self):
        im = np.zeros((846,476,3),np.uint8)
        im[640:] = (247,255,255)
        for y in (713,762):
            im[y:y+44,60:456] = (214,235,244)
        im[770:783,70:328] = 55
        reader = Mock()
        reader.read.side_effect = lambda im,box,s: "我" if box[0]==19 else "任命狸奴大将军"
        self.assertEqual(resident.first_reply(reader,im), ((230,735),"任命狸奴大将军"))
        im[762:806] = (247,255,255)
        self.assertIsNone(resident.first_reply(reader,im))

    def test_title_votes_on_name_and_level_together(self):
        reader = Mock()
        reader.read.side_effect = ["嘟督府等级21","都督府等级21","都督府等级21"]
        self.assertEqual(construction._identity(reader,None,()),("都督府",21))
        reader.read.side_effect = ["嘟督府等级21","都督府等级20","都督府等级21"]
        self.assertIsNone(construction._identity(reader,None,()))

    def test_long_bottom_clipped_palm(self):
        im = np.zeros((846,476,3),np.uint8)
        palm = game_sample("guide_palm")[:,:,0][:71] > 127
        im[-71:,348:348+palm.shape[1]][palm] = (177,207,248)
        self.assertTrue(task_guides.near_target(im,(347,788),40))

    def test_priority_card_offset_retries_navigation_once(self):
        roster = np.zeros((846,476,3),np.uint8)
        detail = roster.copy()
        reader,stop,tap = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader.read.side_effect = lambda im,*_: "武将列表" if im is roster else "等级64"
        reader.labels.return_value = []
        chosen = Card((64,147),"传奇","群","骑兵")
        task = MainTask(reader,Mock(side_effect=[roster,roster,roster,detail]),tap,stop,Mock(),300,Mock())
        with patch("game_packs.sgbh.tasks.hero.hero_roster.visible",return_value=[chosen]), patch.object(hero_training,"first_card",return_value=(64,145)), \
                patch.object(hero_training,"guided_upgrade",return_value=False), patch.object(task,"upgrade_once") as upgrade:
            task.hero(1,65)
            self.assertEqual(tap.call_count,2)
            upgrade.assert_called_once_with(detail,hero_training.FIRST,64)

    def test_star_retries_only_unchanged_roster_never_detail(self):
        task = Mock()
        task.stop.wait.return_value = False
        task.frame.return_value = np.zeros((846,476,3),np.uint8)
        chosen = Card((64,147),"传奇","群","骑兵")
        with patch("game_packs.sgbh.tasks.hero.hero_roster.visible",return_value=[chosen]), patch.object(hero_training,"first_card",return_value=(64,145)), \
                patch.object(hero_training,"is_roster",return_value=True),patch.object(guided_star,"detail",return_value=None):
            guided_star.promote(task,Mock(),4)
            self.assertEqual([c.args[0] for c in task.click.call_args_list], [chosen.point]*2)


    def test_green_tick_finishes_recruit_only_without_more_scrolling(self):
        from game_packs.sgbh.tasks.daily.daily import Daily, daily_actions
        from game_packs.sgbh.policies.gameplay import current_rules
        from datetime import date
        d = Daily.__new__(Daily)
        d.browser = Mock(mode="background",recruit_complete_day=None)
        d.reader, d.stop, d.log = Mock(), Mock(), Mock()
        d.stop.is_set.return_value = d.stop.wait.return_value = False
        d.reader.read.return_value = "完成3次普通招募"
        im = np.zeros((846,476,3),np.uint8)
        def visible(image,candidates,observe):
            observe("完成3次普通招募",350,True)
            return []
        d.visible_daily_rows = visible
        follow = daily_actions(d,current_rules(),("招募",))
        with patch("game_packs.sgbh.tasks.report.quest.task_page",return_value=im):
            d.daily_rows(follow, ())
        d.browser.request.assert_not_called()
        self.assertEqual(d.browser.recruit_complete_day,date.today())

    def test_finished_recruit_scan_not_interrupted_by_later_timeout(self):
        from game_packs.sgbh.policies.gameplay import current_rules
        from game_packs.sgbh.execution.round_audit import RoundEvents
        sink = RoundEvents(Mock())
        sink.interrupt_reason = "单轮超时"
        with self.assertRaises(InterruptedError), sink.capture("轮询",(),current_rules(),
                poll={"items":["免费招募","信函领取"]}) as report:
            sink.put(("轮询任务","执行中"))
            sink.put("本轮目标 · 免费招募")
            sink.put("日常任务 · 逐页检查已启用的任务，核实同行前往后执行")
            sink.put("日常任务 · 未发现其他可核实的已选任务前往行")
            sink.put("本轮目标 · 信函领取")
            raise InterruptedError
        self.assertEqual(report.problem,"单轮超时")
        self.assertIn(("轮询任务","免费招募","条件不满足","日常任务 · 未发现其他可核实的已选任务前往行"),list(report.rows()))

    def test_queue_open_waits_for_animation_without_another_tap(self):
        task,phone = Mock(),Mock()
        task.stop.wait.return_value = False
        task.stop.is_set.return_value = False
        task.frame.side_effect = ["town","town","town","open"]
        with patch.object(construction,"queue_map",return_value="城内"), \
                patch.object(construction,"drawer_handle",return_value=(18,382)), \
                patch.object(construction,"_collapse",side_effect=lambda im: im=="open"), \
                patch.object(construction,"construction_heading",return_value=True):
            self.assertEqual(construction._drawer_top(task,phone),"open")
            task.click.assert_called_once()


    def test_residential_furniture_recovery_only_taps_backdrop(self):
        im = np.zeros((846,476,3),np.uint8)
        im[334:371,360:458] = (215,165,55)
        reader = Mock()
        reader.read.side_effect = lambda im,box,s: {4:"民居己等级19",153:"当前选择",109:"需要建筑等级达到:20级"}.get(box[0],"")
        with patch("game_packs.sgbh.vision.task_guides.fingertips",return_value=iter([(431,344)])):
            point = construction.housing_backdrop(reader,im)
            self.assertTrue(point and point[0] == 238 and point[1] < 330)
        reader.read.side_effect = lambda *_: "民居己等级19"
        with patch("game_packs.sgbh.vision.task_guides.fingertips",return_value=iter([(431,344)])):
            self.assertIsNone(construction.housing_backdrop(reader,im))


    def test_unknown_mission_and_treatment_keep_evidence_without_resubmission(self):
        from game_packs.sgbh.tasks.beacon.beacon_missions import Missions
        from game_packs.sgbh.tasks.city import healing
        d = Mock()
        d.last = np.zeros((846,476,3),np.uint8)
        d.reader.read.return_value = ""
        d.has_pending.return_value = False
        with patch("infrastructure.frame_diagnostics.failure") as evidence, patch("game_packs.sgbh.tasks.beacon.beacon_missions.go_button",return_value=(218,229)), \
                patch("game_packs.sgbh.tasks.beacon.beacon_missions.close_detail") as close:
            self.assertEqual(Missions.__new__(Missions).try_pin(d,(218,229),5),5)
            close.assert_called_once()
            evidence.assert_called_once()
            d.tap.assert_not_called()
        with patch("infrastructure.frame_diagnostics.failure") as evidence, patch("game_packs.sgbh.tasks.city.healing.open_hospital",return_value=True), \
                patch("game_packs.sgbh.tasks.city.healing.stable",side_effect=[("ready",2165,(238,818)),None]),patch("game_packs.sgbh.tasks.city.healing.queue_map",return_value="城内"):
            healing.run_healing(d,Mock())
            d.tap.assert_called_once()
            d.confirm.assert_not_called()
            evidence.assert_called_once()


    def test_transient_capture_wait_not_attributed_to_alliance_help(self):
        from game_packs.sgbh.policies.gameplay import current_rules
        from game_packs.sgbh.execution.round_audit import Round
        report = Round("轮询",(),current_rules(),{"items":["支援同盟互助"],"alliance":True})
        report.enter("轮询任务")
        report.record("同盟帮助 · 已核实全部帮助按钮连续两帧不可用")
        wait = "重新读取画面 游戏画布未就绪或被遮挡，等待页面就绪"
        report.record(wait)
        self.assertEqual(report.raw[-1][-1],wait)
        self.assertEqual(next(row[2] for row in report.rows() if row[1]=="支援同盟互助"),"有成功记录")


    def test_report_green_tick_requires_execution_and_two_consistent_reads(self):
        from datetime import date
        from game_packs.sgbh.tasks.report import quest
        im = np.zeros((846,476,3),np.uint8)
        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        label = "完成3次普通招募"
        def rows(reader,image,other,observe):
            if observe:
                observe(label,350)
            return []
        for execute,agree,done in ((True,True,True),(False,True,False),(True,False,False)):
            phone = Mock(recruit_complete_day=None)
            reader = Mock()
            reader.read.side_effect = lambda im,box,s: label if agree or s==3 else "完成其他任务"
            with patch.multiple(quest,report_title=lambda *_:"日常任务",task_page=lambda *_args,**kw:im,
                                reward_buttons=lambda *_:[],rows=rows,task_control=lambda *_:(100,200),
                                same_report_page=lambda *_:True),patch("game_packs.sgbh.vision.visual_controls.green_tick",return_value=True):
                quest.read_task(phone,reader,lambda:im,Mock(),stop,Mock(),navigate=execute,opened=True)
            self.assertEqual(phone.recruit_complete_day,date.today() if done else None)

