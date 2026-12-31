import unittest
import numpy as np

from game_packs.sgbh.tasks.report import quest
from game_packs.sgbh.execution.round_audit import verdict


class Evening(unittest.TestCase):
    def test_bottom_needs_stable_text_positions_and_visual_agreement(self):
        a = np.zeros((65,55,3), np.uint8)
        b = a + 3
        lines = [('完成1次寻宝派遣',370),('进行2次跑商发车',460)]
        self.assertTrue(quest.same_report_page(a,b,lines,lines))
        for other in ([],lines[:1],lines[::-1],[(t,y+18) for t,y in lines]):
            self.assertFalse(quest.same_report_page(a,b,lines,other))
        self.assertFalse(quest.same_report_page(a,b+30,lines,lines))

    def test_audit_final_evidence(self):
        for lines,state in [
            (["训兵 · 点击弓兵营待领取绿勾，等待核实头像或空闲行","训兵 · 已核实弓兵营正在训练471个弓兵校尉"],"有成功记录"),
            (["烽火台 · 已复核原位置军情绿勾，解除待确认记录","已领取 1 项"],"有成功记录"),
            (["训练 · 条件不满足，未核实单叠足量且各留 500 分钟，不加速"],"条件不满足"),
            (["每日任务 · 已发现流寇目标，出征前重新核对进度和队列"],"仅检查")]:
            with self.subTest(lines=lines):
                self.assertEqual(verdict(lines)[0],state)

    def test_merged_troop_digits_need_two_clean_readings(self):
        from unittest.mock import Mock
        from game_packs.sgbh.tasks.events.menghuo_poll import troops
        reader = Mock()
        def read(im, box, scale):
            if box[1] == 73:
                return "目标:流寇"
            return values.get(scale,"军队容量:1m96/83860")
        reader.read.side_effect = read
        values = {6:"军队容量10196/83860",7:"军队容量:10196/83860"}
        self.assertEqual(troops(reader,None),10196)
        values[7] = "军队容量:10198/83860"
        self.assertIsNone(troops(reader,None))
        values[7] = values[6] = "军队容量:83861/83860"
        self.assertIsNone(troops(reader,None))

    def test_guided_busy_training_still_requires_timer_and_correct_camp(self):
        from unittest.mock import Mock,patch
        from game_packs.sgbh.tasks.city.troop_training import busy_button
        im = np.zeros((846,476,3),np.uint8)
        im[698:741,248:287] = (200,130,50)
        reader = Mock()
        labels = {151:"正在训练471个步兵校尉",197:"步兵什长",110:"》川练中",282:"06:12:53"}
        reader.read.side_effect = lambda im,box,s:labels.get(box[0],"")
        with patch("game_packs.sgbh.vision.task_guides.near_target",return_value=True):
            self.assertEqual(busy_button(reader,im,"步兵营"),(350,718))
            self.assertIsNone(busy_button(reader,im,"弓兵营"))
            labels[282] = "00:00:00"
            self.assertIsNone(busy_button(reader,im,"步兵营"))

    def test_dusk_card_closes_only_on_clear_snow(self):
        from unittest.mock import patch, Mock
        im = quest.reference("raid9").copy()
        im[410:434,85:109] = (206,143,130)
        tap = Mock()
        with patch("game_packs.sgbh.tasks.report.quest.town_button",return_value=True):
            quest.tap_clear_snow(im,tap,97,422)
            self.assertEqual(tap.call_args.args[:2],(97,422))
            im[410:434:2,85:109] = 0
            with self.assertRaises(quest.ReportRetry):
                quest.tap_clear_snow(im,tap,97,422)

    def test_research_backs_up_after_scrolling_past_the_row(self):
        from unittest.mock import Mock,patch
        from game_packs.sgbh.tasks.city import academy
        task,phone = Mock(),Mock()
        task.stop.is_set.return_value = task.stop.wait.return_value = False
        task.reader.labels.return_value = [("出征队列",38,337),("同盟捐助",38,263)]
        row = ("研究中",None)
        with patch("game_packs.sgbh.tasks.city.academy.queue_map",return_value="城内"), patch("game_packs.sgbh.tasks.city.academy._collapse",return_value=(252,380)), \
                patch("game_packs.sgbh.tasks.city.academy._stable",side_effect=[None,row]):
            self.assertEqual(academy.find_research_row(task,phone,task.last_image),row)
        phone.request.assert_called_once_with("scrollTown",direction="up")

    def test_guided_inventory_zero_is_a_condition_not_an_exchange(self):
        from unittest.mock import Mock,patch
        from game_packs.sgbh.tasks.hero import guided_star
        task,daily,state = Mock(),Mock(),Mock()
        daily.has_pending.return_value = False
        task.reader.read.return_value = "0"
        state.close = (435,100)
        state.shards = (1,120)
        with patch("game_packs.sgbh.tasks.hero.guided_star.dialog",return_value=state),patch("game_packs.sgbh.tasks.hero.guided_star.blue",return_value=True):
            guided_star.exchange(task,daily,"张飞",state)
        task.click.assert_not_called()
        self.assertEqual(verdict([task.log.call_args.args[0]])[0],"条件不满足")

    def test_campaign_exit_requires_both_signals(self):
        from unittest.mock import Mock,patch
        from game_packs.sgbh.tasks.events.poll_campaign import victory_exit
        reader = Mock()
        image = np.zeros((846,476,3),np.uint8)
        reader.read.return_value = "点击任意位置退出"
        self.assertIsNone(victory_exit(reader,image))
        with patch("game_packs.sgbh.tasks.events.poll_campaign.victory",return_value=(171,697)):
            self.assertEqual(victory_exit(reader,image),(238,816))
            reader.read.return_value = "下一关"
            self.assertIsNone(victory_exit(reader,image))
