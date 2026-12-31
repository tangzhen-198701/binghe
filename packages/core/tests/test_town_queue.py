import unittest
from unittest.mock import Mock, call

import cv2
import numpy as np

from game_packs.sgbh.tasks.report.quest import reference
from game_packs.sgbh.navigation.town_queue import _read_panel, drawer_handle, is_drawer_open, scan_town_queues


class TownQueueTests(unittest.TestCase):
    def setUp(self):
        self.city = reference("raid35")
        self.drawer = self.city.copy()
        self.drawer[177:592,:278] = reference("daily/22")[177:592,:278]
        self.phone, self.reader, self.tap, self.stop, self.log = (Mock() for _ in range(5))
        self.stop.wait.return_value = self.stop.is_set.return_value = False
        self.reader.read.return_value = ""

    def scan(self, frames, labels):
        self.reader.labels.side_effect = labels
        return scan_town_queues(self.phone,self.reader,Mock(side_effect=frames),
                                self.tap,self.stop,self.log)

    def test_handles_must_be_lit_and_have_the_correct_direction(self):
        for image in (self.city,self.drawer):
            resized = cv2.resize(cv2.resize(image,(720,1280)),(476,846))
            self.assertEqual(bool(drawer_handle(resized)),image is self.city)
            self.assertEqual(is_drawer_open(resized),image is self.drawer)
            self.assertIsNone(drawer_handle(image//2))
            self.assertFalse(is_drawer_open(image//2))
        bare = self.city.copy()
        bare[366:394,241:262] = reference("collapse_queue")
        self.assertFalse(is_drawer_open(bare))

    def test_translucent_handle_needs_matching_lit_inner_chevron(self):
        image = self.city.copy()
        image[367:397,7:9] = image[367:397,27:29] = 60
        self.assertIsNone(drawer_handle(image))  # inner and outer centres differ
        image[367:397,7:10] = image[367:397,26:29] = 90
        self.assertEqual(drawer_handle(image),(18,382))
        self.assertIsNone(drawer_handle(image//2))
        image[371:393,11:25] = image[371:393,11:25][:,::-1].copy()
        self.assertIsNone(drawer_handle(image))

    def test_overlay_and_target_card_never_tapped(self):
        search = reference("raid7").copy()
        search[722:] = reference("raidqueue")[722:]
        for image in (reference("raid34"), search, reference("daily/22")//2, self.drawer//2):
            self.assertIsNone(self.scan([image],[]))
        self.tap.assert_not_called()
        self.phone.request.assert_not_called()

    def test_world_uses_arrow_over_magnifier_and_returns_to_world(self):
        world, drawer = reference("daily/21"), reference("daily/22")
        first = [("建造队列",38,10), ("训兵队列",38,131)]
        last = [("行军队列2/3",52,210)]
        self.assertEqual(self.scan([world]+[drawer]*4+[world],[first,last,last]),(2,3))
        self.phone.request.assert_called_once_with("scrollTown",direction="down")
        self.assertEqual(self.tap.call_args_list,[call(18,382,1),call(251,380,1)])
        self.assertIn("城外 · 出征队列已用 2/3", str(self.log.call_args_list))

    def test_exposed_lens_or_dimmed_arrow_is_not_an_open_button(self):
        for name in ("raid6", "raidqueue", "daily/21"):
            self.assertEqual(drawer_handle(reference(name)),(18,382))
        lens = reference("raidqueue").copy()
        icon = reference("search")
        h,w = icon.shape[:2]
        lens[350:350+h,:w] = icon
        hidden = reference("raidqueue").copy()
        hidden[365:400,:33] //= 2
        for image in (lens,hidden):
            self.assertIsNone(drawer_handle(image))
            self.assertIsNone(self.scan([image],[]))
        self.tap.assert_not_called()

    def test_map_change_invalidates_scan_at_every_stage(self):
        outside, opened = reference("daily/21"), reference("daily/22")
        slot = [("出征队列1/3",48,123)]
        for frames,expected in [
            ([outside,self.drawer], [call(18,382,1)]),
            ([opened,self.drawer], []),
            ([opened,opened,self.drawer], []),
            ([opened,opened,opened,self.city], [call(251,380,1)]),
            ([self.drawer,opened], []),
        ]:
            self.tap.reset_mock()
            self.assertIsNone(self.scan(frames,[slot,slot]))
            self.assertEqual(self.tap.call_args_list,expected)
        self.phone.request.assert_not_called()

    def test_only_occupied_over_total_on_same_march_heading_is_accepted(self):
        for text,result in [
            ("出征队列(0/3)", (0,3)), ("出征队列已用3/3", (3,3)),
            ("行军队列2/3", (2,3)), ("出征队列可用1/3", None),
            ("行军队列4/3", None), ("出征队列0/0", None), ("出征队列1/30", None),
            ("出征队列(2/3", None), ("出征队列", None), ("研究队列0/2", None),
            ("建造队列", None), ("增加行军队列", None),
        ]:
            with self.subTest(text=text):
                self.reader.labels.return_value = [(text,45,115), ("0/3",112,139)]
                self.assertEqual(_read_panel(self.reader,self.drawer[180:590,:233])[1], result)
        self.reader.labels.return_value = [("出征队列1/3",45,80), ("行军队列2/3",45,178)]
        self.assertIsNone(_read_panel(self.reader,self.drawer[180:590,:233])[1])

    def test_reprocess_narrow_count_without_guessing_an_ocr_digit(self):
        self.reader.labels.return_value = [("出征队列2卩",45,80)]
        self.reader.read.return_value = "出征队列2/3"
        self.assertEqual(_read_panel(self.reader,self.drawer[180:590,:233])[1],(2,3))
        self.reader.read.return_value = "出征队列2卩"
        self.assertIsNone(_read_panel(self.reader,self.drawer[180:590,:233])[1])

    @staticmethod
    def numbered(*statuses):
        lines = [("同盟捐助",38,130),("16/20",116,173),("出征队列",38,204)]
        for i,status in enumerate(statuses):
            y = (227,275,322,370)[i]
            lines.extend([(f"出征队列{i+1}",116,y),(status,116,y+18)])
        return lines

    def test_numbered_rows_stop_at_locked_slot_without_counting_unrelated_rows(self):
        for states, expected in [
            (("空闲中","空闲中","空闲中","点击解锁"),(0,3)),
            (("返回中","空闲中","00:00:03","点击解锁"),(2,3)),
            (("行军中","采集中","未解锁"),(2,2)),
            (("点击解锁",),None), (("空闲中","未知","点击解锁"),None),
            (("空闲中","空闲中"),None), (("空闲中","00:61:20","点击解锁"),None),
        ]:
            with self.subTest(states=states):
                self.reader.labels.return_value = self.numbered(*states)
                self.assertEqual(_read_panel(self.reader,self.drawer[180:590,:233])[1], expected)

    def test_white_timer_only_counts_a_numbered_busy_row(self):
        panel = self.drawer[180:590,:233]
        self.reader.labels.return_value = self.numbered("乱码","空闲中","点击解锁")
        for value,result in [("00:40:28",(1,2)),("00:60:00",None),("空闲中",None)]:
            self.reader.read.side_effect = lambda im,box,*args: value if im.ndim == 2 else ""
            self.assertEqual(_read_panel(self.reader,panel)[1],result)

    def test_merged_march_title_and_status(self):
        rows = self.numbered("采集中","点击解锁")
        for title, result in [("出征队列1采集中",(1,1)),("出征队列2采集中",None),("出征队列1未知",None)]:
            self.reader.labels.return_value = rows[:3]+[(title,116,236)]+rows[5:]
            self.assertEqual(_read_panel(self.reader,self.drawer[180:590,:233])[1],result)

    def test_numbered_rows_require_unbroken_sequence_and_a_single_section(self):
        panel = self.drawer[180:590,:233]
        rows = self.numbered("空闲中","空闲中","点击解锁")
        for labels in (rows[:5]+rows[7:], rows+[("研究队列",38,260)], rows[3:],
                       rows[:5]+[("出征队列1",116,275)]+rows[6:]):
            self.reader.labels.return_value = labels
            self.assertIsNone(_read_panel(self.reader,panel)[1])

    def test_numbered_row_ocr_reads_cropped_field_and_requires_consistent_frames(self):
        rows = self.numbered("空闲中","点击解锁")
        self.reader.labels.return_value = rows[:4]+rows[5:]
        self.reader.read.side_effect = lambda im,box,*args: "空闲中" if box==(58,235,118,20) else ""
        self.assertEqual(_read_panel(self.reader,self.drawer[180:590,:233])[1],(0,1))
        busy = self.numbered("返回中","点击解锁")
        self.assertIsNone(self.scan([self.drawer]*3+[self.city],[rows,busy]))
        self.tap.assert_called_once_with(251,380,1)

    def test_scan_down_recheck_full_queue_and_close(self):
        first = [("建造队列",38,10), ("训兵队列",38,131),
                 ("研究队列",38,300), ("居民献礼",38,374)]
        last = [("3/3",171,223), ("出征队列",38,221)]
        frames = [self.city,self.drawer,self.drawer,self.drawer,self.drawer,self.city]
        self.reader.read.return_value = "01:23:45"
        self.assertEqual(self.scan(frames,[first,last,last]), (3,3))
        self.phone.request.assert_called_once_with("scrollTown",direction="down")
        self.assertEqual(self.tap.call_args_list,[call(18,382,1),call(251,380,1)])
        report = str(self.log.call_args_list)
        for text in ("建造队列", "训兵队列", "研究队列", "居民献礼", "01:23:45", "3/3"):
            self.assertIn(text,report)

    def test_reopened_at_bottom_scan_up_and_ignore_unrelated_ratio(self):
        blank = [("居民献礼",38,15),("1/2",130,45)]
        free = [("出征队列1/2",50,110)]
        frames = [self.drawer]*5 + [self.city]
        self.assertEqual(self.scan(frames,[blank,blank,free,free]), (1,2))
        self.assertEqual(self.phone.request.call_args_list,
                         [call("scrollTown",direction=d) for d in ("down","up")])
        self.tap.assert_called_once_with(251,380,1)

    def test_no_count_at_bottom_closes_without_guessing_free(self):
        labels = [("建造队列",38,10),("出征队列",38,250), ("空闲",116,273)]
        self.assertIsNone(self.scan([self.drawer]*3+[self.city], [labels,labels]))
        self.phone.request.assert_called_once_with("scrollTown",direction="down")
        self.tap.assert_called_once_with(251,380,1)

    def test_disagreement_or_failed_close_invalidates_count(self):
        free = [("出征队列0/3",50,120)]
        full = [("出征队列3/3",50,120)]
        self.assertIsNone(self.scan([self.drawer]*3+[self.city],[free,full]))
        self.assertIsNone(self.scan([self.drawer]*4,[free,free]))
        self.assertIsNone(self.scan([self.drawer]*2+[self.drawer//2],[free,free]))
        self.assertEqual(self.tap.call_count,2)

    def test_stop_during_verification_no_more_clicks(self):
        self.stop.wait.return_value = True
        with self.assertRaises(InterruptedError):
            self.scan([self.drawer],[[("出征队列0/3",50,120)]])
        self.tap.assert_not_called()
        self.phone.request.assert_not_called()
