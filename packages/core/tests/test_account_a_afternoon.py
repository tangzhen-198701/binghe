import unittest
from unittest.mock import Mock, patch
import numpy as np

from game_packs.sgbh.tasks.city import academy
from game_packs.sgbh.tasks.beacon import beacon
from game_packs.sgbh.tasks.hero import hero_training
from game_packs.sgbh.tasks.report import quest
from test_beacon import board, canvas


class NumberedFrame(np.ndarray):
    """Minimal capture metadata for the device-independent core tests."""
    def __new__(cls, value, serial):
        frame = np.full((846,476,3),value,np.uint8).view(cls)
        frame.metadata = {"frame_id":serial}
        return frame


class AfternoonReplay(unittest.TestCase):
    def test_level_label_can_confirm_one_unclipped_read_but_not_overrule_it(self):
        reader = Mock()
        for other, expected in [("级6、",61),("等级67",None)]:
            reader.read.side_effect = ["等级6、","等级61",other]
            reader.labels.return_value = [("等级61",83,574),("等级2",77,659)]
            self.assertEqual(hero_training.detail_level(reader,None,hero_training.FIRST),expected)

    def test_drawer_ocr_excludes_the_city_background(self):
        page = NumberedFrame(0,1)
        task,phone = Mock(last_image=page),Mock()
        task.stop.wait.return_value = task.stop.is_set.return_value = False
        task.reader.labels.side_effect = lambda im: [("出征队列",38,337)] if im.shape[1]<=240 else []
        with patch("game_packs.sgbh.tasks.city.academy._collapse",return_value=(252,379)),patch("game_packs.sgbh.tasks.city.academy.queue_map",return_value="城内"), patch(
                "game_packs.sgbh.tasks.city.academy._stable",side_effect=[None,("研究中",None)]):
            academy.find_research_row(task,phone,page)
        phone.request.assert_called_once_with("scrollTown",direction="up")

    def test_upgrade_overlay_after_reward_is_dismissed_once(self):
        reward = canvas(("rewards",238,155),("continue",238,740))
        panel = canvas()
        panel[350,90] = (135,66,27)
        d = Mock(last=reward)
        frames = iter([panel,panel,board()])
        def capture(delay):
            d.last = next(frames)
            return d.last
        d.frame.side_effect = capture
        words = {299:"最大刷新数量8畛8",331:"军情品质",785:"点击任意位置退出"}
        d.reader.read.side_effect = lambda im,box,*args: words.get(box[1],"")
        beacon.finish_reward(d)
        self.assertEqual(d.tap.call_count,2)
        self.assertEqual(d.tap.call_args.args[:2],(238,810))
        words[785] = "购买"
        self.assertIsNone(beacon.level_exit(d.reader,panel))

    def test_scroll_only_shortens_wait_on_changed_stable_fresh_frames(self):
        for values,early in [([80,80],True),([0,0],False),([40,80],False)]:
            stop = Mock()
            stop.wait.return_value = False
            before,first,second = [NumberedFrame(v,i) for i,v in enumerate([0]+values,1)]
            frame = Mock(side_effect=[first,second])
            quest.wait_report_scroll(before,frame,stop)
            self.assertEqual(sum(c.args[0] for c in stop.wait.call_args_list)<2,early)
