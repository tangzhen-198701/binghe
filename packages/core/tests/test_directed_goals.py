from unittest import TestCase
from unittest.mock import Mock, patch
import numpy as np

from game_packs.sgbh.tasks.world import bandit_formation as fight
from game_packs.sgbh.tasks.hero import guided_star as star
from game_packs.sgbh.tasks.report.quest import ReportRetry, reference
from game_packs.sgbh.tasks.hero.star_upgrade import Dialog


class GuidedStarTests(TestCase):
    def test_detail_waits_for_two_stable_frames_without_reclicking(self):
        task = Mock(priority=["蔡文姬"])
        task.stop.wait.return_value = False
        info = (19,(383,522))
        with patch.object(star.heroes,"same_detail",return_value=True), \
             patch.object(star,"detail",side_effect=[None,info,None,info,info]):
            self.assertEqual(star.stable_detail(task,4), (task.frame.return_value,info))
        self.assertEqual(task.frame.call_count,5)
        task.click.assert_not_called()

    def test_full_target_and_changed_hero_do_not_open_dialog(self):
        task = Mock(priority=["蔡文姬","郭嘉"])
        task.stop.wait.return_value = False
        with patch.object(star.heroes,"same_detail",side_effect=[True,False]), \
             patch.object(star,"detail",return_value=(20,(383,522))):
            self.assertIsNone(star.stable_detail(task,4))
            self.assertIn("已达4星", task.log.call_args.args[0])
            self.assertIsNone(star.stable_detail(task,4))
            self.assertIn("详情变化", task.log.call_args.args[0])
        task.click.assert_not_called()

    def test_shard_exclusions_only_apply_at_exchange(self):
        reader = Mock()
        for item, expected in [("赵云",None),("吕布",None),("通用",None),("祝融","祝融")]:
            reader.labels.return_value = [("获取更多",240,100),(item+"碎片",220,150)]
            self.assertEqual(star.shard_label(reader,None),expected)

    def test_full_hand_over_changing_background_and_gap(self):
        mask = star.game_sample("guide_palm")[:,:,0] > 0
        image = np.zeros((846,476,3), np.uint8)
        for x, expected in [(48,(1,0)), (106,None), (280,(1,2))]:
            image[:] = (70,90,110)
            image[310:310+mask.shape[0],x:x+mask.shape[1]][mask] = (177,207,248)
            self.assertEqual(star.guided_slot(image), expected)
        image[310:310+mask.shape[0],48:48+mask.shape[1]][mask] = (177,207,248)
        self.assertIsNone(star.guided_slot(image))

    def test_non_roster_frame_breaks_consensus(self):
        task = Mock()
        task.stop.wait.return_value = False
        with patch.object(star.heroes, "is_roster", side_effect=[True,False,True,True]), \
             patch.object(star, "guided_slot", return_value=(1,2)):
            self.assertEqual(star.guided_card(task), (296,329))
        self.assertEqual(task.frame.call_count, 4)
        task.click.assert_not_called()

    def test_exact_gap(self):
        for stock, expected in [(19,0),(78,0),(79,79),(80,79),(None,0),(-1,0)]:
            self.assertEqual(star.gap(41,120,stock),expected)
        self.assertEqual(star.gap(120,120,80),0)
        self.assertEqual(star.gap(False,120,120),0)

    def test_selected_card_tracks_the_finger(self):
        image = np.zeros((846,476,3),np.uint8)
        hand = star.game_sample("search_hand")
        h,w = hand.shape[:2]
        image[312:312+h,60:60+w] = hand
        self.assertEqual(star.guided_slot(image),(1,0))
        image[120:120+h,200:200+w] = hand
        self.assertIsNone(star.guided_slot(image))

    def test_use_only_after_two_exact_reads_and_recheck_result(self):
        state = Dialog((441,170),19,(41,120),None)
        full = Dialog(state.close,19,(120,120),(238,692))
        for selected, ok in [([78,79,79],True),([79,80],False),([79,79],False)]:
            task,daily = Mock(),Mock()
            daily.has_pending.return_value = False
            route = ((440,100),(390,460))
            with patch.object(star,"number",return_value=(80,)), patch.object(star,"blue",return_value=True), \
                 patch.object(star,"dialog",side_effect=[state,state,full]), \
                 patch.object(star,"quantity",side_effect=[(0,280)]+[(n,280) for n in selected]), \
                 patch.object(star,"more",side_effect=[route,route,route if ok else None,route]):
                if ok:
                    self.assertEqual(star.exchange(task,daily,"蔡文姬",state),full)
                    daily.confirm.assert_called_once()
                else:
                    with self.assertRaises(ReportRetry):
                        star.exchange(task,daily,"蔡文姬",state)
                    daily.confirm.assert_not_called()
                uses = [c for c in task.click.call_args_list if c.args[0]==(238,614)]
                self.assertEqual(len(uses),int(selected[-2:]==[79,79]))

    def test_short_inventory_does_not_open_sources(self):
        state = Dialog((441,170),19,(41,120),None)
        task,daily = Mock(),Mock()
        daily.has_pending.return_value = False
        with patch.object(star,"number",return_value=(19,)), patch.object(star,"blue",return_value=True), \
             patch.object(star,"dialog",return_value=state):
            self.assertEqual(star.exchange(task,daily,"蔡文姬",state),state)
        task.click.assert_not_called()
        daily.record.assert_not_called()


class BanditTests(TestCase):
    def test_unstable_slider_reports_each_observed_value(self):
        from threading import Event
        values = iter([None,(200,2),(201,3),None,(205,4)])
        logs = []
        with self.assertRaises(ReportRetry):
            fight.stable_read(lambda:next(values),lambda x:x,Event(),log=logs.append)
        for value in ("200","201","205","未读清"):
            self.assertIn(value," ".join(logs))

    def test_slider_read_waits_for_two_matching_frames(self):
        stop = Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        values = [None,(200,2),(201,3),(201,3)]
        self.assertEqual(fight.stable_read(lambda:values.pop(0),lambda value:value,stop),((201,3),(201,3)))

    def test_reinforce_from_zero_until_verified_victory(self):
        image = np.zeros((846,476,3),np.uint8)
        phone, stop = Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        count = 0
        def drag(command, **params):
            nonlocal count
            self.assertEqual(command,"quantityDrag")
            self.assertGreater(params["direction"],params["x"])
            count += 60
        phone.request.side_effect = drag
        with patch.object(fight,"knobs",return_value=[(162,399),(162,496)]), \
             patch("game_packs.sgbh.tasks.events.menghuo_poll.troops",side_effect=lambda *_:count), \
             patch("game_packs.sgbh.tasks.events.menghuo_poll.match_text",side_effect=lambda *_:("",str(count*100))):
            self.assertIs(fight.reinforce(Mock(),phone,lambda:image,stop,Mock(),10000,image,
                                          lambda _:count>=120),image)
        self.assertEqual(count,120)

    def test_reinforce_until_victory_or_exhaustion(self):
        image = np.zeros((846,476,3),np.uint8)
        stop,phone = Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        for win in (True,False):
            count = 100
            def drag(command,**params):
                nonlocal count
                if command=="quantityDrag":
                    count += 10
            phone.request.side_effect = drag
            with patch.object(fight,"knobs",return_value=[(310,399),(162,496)]), \
                 patch("game_packs.sgbh.tasks.events.menghuo_poll.troops",side_effect=lambda *_:count), \
                 patch("game_packs.sgbh.tasks.events.menghuo_poll.match_text",side_effect=lambda *_:("",str(count*100))):
                def run():
                    return fight.reinforce(Mock(),phone,lambda:image,stop,Mock(),9999,image,
                                           lambda _: win and count>=110)
                if win:
                    self.assertIs(run(),image)
                    self.assertEqual(count,110)
                else:
                    with self.assertRaisesRegex(ReportRetry,"未找到可继续增加"):
                        run()
                    self.assertEqual(count,120)

    def test_empty_knob_rounding_keeps_safe_drag_origin(self):
        for shift in (1,2,3):
            image = np.roll(reference("raid12"), -shift, axis=1)
            expected = [(162,399),(162,496),(162,593)] if shift <= 2 else []
            self.assertEqual(fight.knobs(image), expected)

    def test_missing_sliders_not_reported_as_insufficient_soldiers(self):
        stop, phone, tap = Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        image = np.zeros((846,476,3), np.uint8)
        with patch("game_packs.sgbh.tasks.events.menghuo_poll.troops",return_value=0), \
             patch("game_packs.sgbh.tasks.events.menghuo_poll.match_text",return_value=("", "0")), \
             self.assertRaisesRegex(ReportRetry, "无法判断可用兵力"):
            fight.minimize(Mock(),phone,lambda:image,tap,stop,Mock(),2150000,image)
        phone.request.assert_called_once_with("scrollFormation")
        tap.assert_not_called()

    def test_real_controls(self):
        self.assertEqual(fight.knobs(reference("raid12")),[(162,399),(162,496),(162,593)])
        self.assertEqual(fight.knobs(reference("raid10"))[0],(389,399))
        self.assertEqual(fight.diamond(reference("raid9")),(237,417))
        reader = Mock()
        reader.read.return_value = "行军"
        self.assertIsNotNone(fight.march_header(reader,reference("raid9")))
        self.assertIsNone(fight.march_header(reader,reference("raid12")))

    def test_recommendation_requires_consensus(self):
        reader = Mock()
        reader.read.side_effect = ["推荐战力:2150000","", "推荐战力2150000"]
        self.assertEqual(fight.recommended(reader,None),2150000)
        reader.read.side_effect = ["推荐战力:2150000"]*2+["推荐战力:215000"]
        self.assertIsNone(fight.recommended(reader,None))

    def test_threshold_and_single_soldier_verification(self):
        phone,reader,stop = Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        for target, result in [(90,1),(100,2),(299,3),(300,4),(2150000,21501),(2150001,21501)]:
            count = 0
            taps,drags = [],[]
            def drag(command,x,y,direction):
                nonlocal count
                self.assertEqual(command,"quantityDrag")
                drags.append(direction)
                if target == 2150001:
                    direction = round(direction)
                count = round((direction-162)*25000/228)
            def frame():
                image = reference("raid12").copy()
                image[380:420,108:148] = reference("raid10")[380:420,108:148]
                return image
            def tap(x,y,delay):
                nonlocal count
                taps.append(x)
                count += 1 if x>200 else -1
            phone.request.side_effect = drag
            with patch("game_packs.sgbh.tasks.events.menghuo_poll.troops",side_effect=lambda *_:count), \
                 patch("game_packs.sgbh.tasks.events.menghuo_poll.match_text",side_effect=lambda *_: ("",str(count*100))), \
                 patch.object(fight,"knobs",side_effect=lambda _: [(162+round(count*228/25000),399)]):
                fight.minimize(reader,phone,frame,tap,stop,Mock(),target,frame())
                self.assertEqual(count,result)
                self.assertEqual(drags[0],390)
                self.assertLessEqual(len(drags),5)
                if target == 2150000:
                    self.assertNotEqual(drags[1],round(drags[1]))
                self.assertLessEqual(len(taps),60 if target == 2150001 else 2)

    def test_quantized_return_to_measured_low_still_verifies_single_soldier_boundary(self):
        phone,reader,stop,log = Mock(),Mock(),Mock(),Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        count = 0
        target = 2150000
        counts = iter((25000,21539,21427,21427,21427))
        def drag(*args,**kwargs):
            nonlocal count
            count = next(counts)
        def frame():
            image = reference("raid12").copy()
            image[380:420,108:148] = reference("raid10")[380:420,108:148]
            return image
        def tap(x,y,delay):
            nonlocal count
            count += 1 if x>200 else -1
        phone.request.side_effect = drag
        with patch("game_packs.sgbh.tasks.events.menghuo_poll.troops",side_effect=lambda *_:count), \
             patch("game_packs.sgbh.tasks.events.menghuo_poll.match_text",side_effect=lambda *_:("",str(count*100))), \
             patch.object(fight,"knobs",side_effect=lambda _:[(162+round(count*228/25000),399)]):
            fight.minimize(reader,phone,frame,tap,stop,log,target,frame())
        self.assertEqual(count,21501)
        self.assertTrue(any("滑块取整后实测" in c.args[0] for c in log.call_args_list))
