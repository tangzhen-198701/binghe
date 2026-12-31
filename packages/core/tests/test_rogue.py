import sys
import unittest
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, patch

import cv2
import numpy as np
from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.tasks.world.rogue import ReportView
from game_packs.sgbh.execution.round_audit import RoundEvents
from game_packs.sgbh.execution.runner import Rules, cycle


def setUpModule():
    device = Path(__file__).resolve().parents[2] / "device"
    unittest.enterModuleContext(patch.object(sys, "path", [str(device), *sys.path]))


class RogueTest(unittest.TestCase):
    def setUp(self):
        self.task = dict(name="流寇", enabled=True, paid=True, raid3=True,
                         priority=1, limit=1, keep=0, start=80)
        self.rules = Rules(":memory:")
        self.addCleanup(self.rules.db.close)
        self.stop = Mock()
        self.stop.is_set.return_value = self.stop.wait.return_value = False
        self.phone = Mock()
        self.vision = Mock()
        self.refs = {}

    def ref(self, n):
        if n not in self.refs:
            path = Path(__file__).resolve().parents[3] / "profiles" / f"raid{n}.png"
            if not path.exists():
                self.skipTest("需要本地流寇模板")
            self.refs[n] = cv2.imdecode(np.fromfile(path, np.uint8), 1)
        return self.refs[n].copy()

    def replay(self, final=31, dry=False):
        self.vision.load.side_effect = lambda key: self.ref(int(key[4:]))
        world = self.ref(6)
        world[203:221,141:167] = 0
        initial = [0, 0, 0] if getattr(self, "busy", False) else [0, 0]
        frames = iter([35] + initial + [23,0,7,8,8,9,10,12] + [12]*16 + [final,final,0,0,0])
        def screen():
            n = next(frames)
            im = np.zeros((1032,1920,3), np.uint8)
            im[182:1028,484:960] = self.ref(n) if n else world
            if n == 23 and hasattr(self, "profile"):
                im[182:1028,484:960] = self.profile
            return im
        self.phone.screen.side_effect = screen
        counts = ["1/3", "0/3", "0/3"] if getattr(self, "busy", False) else ["0/3", "0/3"]
        counts += ["1/3", "0/3", "0/3"]
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", side_effect=counts):
            return cycle([self.task], self.phone, self.vision, self.rules,
                         self.stop, print, dry)

    def test_preview(self):
        self.assertFalse(self.replay(dry=True))
        self.phone.click.assert_not_called()

    def test_recovered_capture_timeout_does_not_mark_dispatch_as_failed(self):
        from browser_connection import CaptureTimeout
        events = RoundEvents(Queue())
        self.phone.mode = "background"
        wait = "网页截图超时，等待页面就绪"
        self.phone.screen.side_effect = [CaptureTimeout(wait), np.zeros((846, 476, 3), np.uint8)]
        with events.capture("普通", [("任务奏报", ())], current_rules()) as report:
            events.put(("任务奏报", "执行中"))
            events.put("流寇 · 已确认空闲队列（已用 2/4）")
            ReportView(self.phone, self.stop, events.put).frame()
            events.put("流寇 · 已提交出征，后续按当前任务进度和空闲队列继续")
        self.assertTrue(any(wait in message for _, _, message in report.raw))
        state, reason = next((s, r) for _, name, s, r in report.rows() if name == "流寇")
        self.assertEqual(state, "已尝试，未确认")
        self.assertIn("已提交出征", reason)

    def test_unrecovered_capture_timeout_still_fails_report(self):
        from browser_connection import CaptureTimeout
        events = RoundEvents(Queue())
        self.phone.mode = "background"
        self.phone.screen.side_effect = CaptureTimeout("网页截图超时，等待页面就绪")
        with self.assertRaises(CaptureTimeout), events.capture("普通", [("任务奏报", ())], current_rules()) as report:
            events.put(("任务奏报", "执行中"))
            events.put("流寇 · 已确认空闲队列（已用 2/4）")
            ReportView(self.phone, self.stop, events.put).frame()
        state, reason = next((s, r) for _, name, s, r in report.rows() if name == "流寇")
        self.assertEqual(state, "尝试失败")
        self.assertIn("本组执行失败", reason)

    def test_soft_formation_labels_reject_occlusion_and_dimmed_panels(self):
        from game_packs.sgbh.tasks.world.rogue import resampled_formation_label
        panel = self.ref(10)
        title = panel[85:107,190:285]
        softened = cv2.GaussianBlur(panel[83:109,188:287], (5,5), 1)
        self.assertTrue(resampled_formation_label(softened, title))
        self.assertFalse(resampled_formation_label(softened // 2, title))
        button = self.ref(31)[807:833,193:283]
        covered = button.copy()
        covered[:,70:86] = 0
        self.assertFalse(resampled_formation_label(covered, button[2:-2,2:-2]))

    def test_reserve_energy(self):
        self.task["keep"] = 191
        with self.assertRaisesRegex(RuntimeError, "体力"):
            self.replay()
        self.assertEqual(self.rules.count("流寇"), 0)

    def test_no_win(self):
        with self.assertRaisesRegex(RuntimeError, "胜券在握"):
            self.replay(12)
        self.assertEqual(self.rules.count("流寇"), 0)

    def test_190(self):
        profile = self.ref(23)
        profile[490:530,:140] = self.ref(190)[490:530,:140]
        # Replace only the simulated input, keeping references independent.
        self.task["keep"] = 181
        self.profile = profile
        with self.assertRaisesRegex(RuntimeError, "体力或配置"):
            self.replay()
        self.assertEqual(self.rules.count("流寇"), 0)

    def test_once(self):
        self.assertTrue(self.replay())
        self.assertEqual(self.rules.count("流寇"), 1)
        self.stop.set.assert_called_once()
        self.phone.click.assert_called_with(720,997)

    def test_existing_team_waits_and_continues_frontend(self):
        self.busy = True
        self.assertTrue(self.replay())
        self.stop.wait.assert_any_call(5)
        self.assertEqual(self.rules.count("流寇"), 1)
        self.phone.click.assert_called_with(720,997)

    def test_continuous_limit(self):
        self.task.update(continuous=True, limit=2)
        self.assertTrue(self.replay())
        self.stop.set.assert_not_called()
        self.assertTrue(self.replay())
        self.stop.set.assert_called_once()
        self.assertEqual(self.rules.count("流寇"), 2)

    def test_bar_only_when_visible(self):
        from game_packs.sgbh.tasks.world.rogue import energy_floor
        self.assertEqual(energy_floor(np.zeros((846,476,3), np.uint8)), 0)
        for n, value in ((23,200),(190,190)):
            estimate = energy_floor(self.ref(n))
            self.assertTrue(80 <= estimate <= value)


class BackgroundOcrTests(unittest.TestCase):
    def test_report_resumes_scoreboard_before_map_without_starting_another_duel(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, stop, vision = Mock(mode="background"), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        vision.load.side_effect = reference
        result, world = reference("daily/10"), reference("raidqueue").copy()
        # No available gift or alliance help after returning from the arena.
        world[191:207,195:211] = 0
        world[65:108,209:266] = 0
        world[710:774,259:320] = 0
        phone.screen.return_value = world

        def capture(phone, frame, ready, *args, **kwargs):
            self.assertTrue(ready(result))
            self.assertFalse(ready(reference("daily/12")))
            return result

        with patch("game_packs.sgbh.tasks.daily.daily.Reader"), patch("game_packs.sgbh.tasks.daily.daily.Daily") as factory, \
                patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=capture), patch("game_packs.sgbh.tasks.report.quest.hunt") as hunt:
            factory.return_value.last = world
            run_rogue({"raid3":True, "continuous":True},phone,vision,Mock(),stop,Mock(),False)
            factory.return_value.report_arena.assert_called_once_with(resume_result=True)
            factory.return_value.db.close.assert_called_once()
            hunt.assert_called_once()
            phone.click.assert_not_called()

    def test_dimmed_town_button_is_not_a_ready_map(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, stop, vision = Mock(mode="background"), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        vision.load.side_effect = reference
        def capture(phone, frame, ready, *args, **kwargs):
            self.assertTrue(ready(reference("raidqueue")))
            self.assertFalse(ready(reference("raidqueue")//5))
            raise InterruptedError
        with patch("game_packs.sgbh.tasks.daily.daily.Reader"), patch("game_packs.sgbh.navigation.web_ready.wait_ready",side_effect=capture):
            with self.assertRaises(InterruptedError):
                run_rogue({"raid3":True},phone,vision,Mock(),stop,Mock(),False)
        phone.click.assert_not_called()

    def test_soft_rogue_search_sheet_is_recognized_before_resuming(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        panel = reference("raid8").copy()
        for top, bottom in ((468, 516), (621, 659)):
            panel[top:bottom] = cv2.GaussianBlur(panel[top:bottom], (7, 7), 1.35)
        other = panel.copy()
        other[468:516] = 0
        phone, vision, stop = Mock(mode="background"), Mock(), Mock()
        stop.is_set.return_value = stop.wait.return_value = False
        vision.load.side_effect = reference

        def check_ready(phone, frame, ready, stop, log, *, retry_network):
            self.assertTrue(retry_network)
            self.assertTrue(ready(panel))
            self.assertFalse(ready(other))
            raise InterruptedError

        with patch("game_packs.sgbh.tasks.daily.daily.Reader"), patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=check_ready):
            with self.assertRaises(InterruptedError):
                run_rogue({"continuous": True}, phone, vision, Mock(), stop, Mock(), False)
        phone.click.assert_not_called()

    def test_failed_health_check_never_clicks_or_registers_dispatch(self):
        from game_packs.sgbh.tasks.daily.daily import Pause
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, rules, vision = Mock(mode="background"), Mock(), Mock()
        stop = Mock()
        stop.is_set.return_value = False
        with patch("game_packs.sgbh.tasks.daily.daily.Reader") as reader, patch("game_packs.sgbh.navigation.web_ready.wait_ready") as ready:
            reader.return_value.check_available.side_effect = Pause("中文 OCR 语言包缺失")
            with self.assertRaisesRegex(Pause, "语言包"):
                run_rogue({}, phone, vision, rules, stop, Mock(), False)
        ready.assert_not_called()
        phone.click.assert_not_called()
        rules.reserve.assert_not_called()

    def test_read_only_preview_checks_ocr_without_clicking(self):
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, rules, vision, log = Mock(mode="background"), Mock(), Mock(), Mock()
        stop = Mock()
        stop.is_set.return_value = False
        image = np.zeros((846, 476, 3), np.uint8)
        vision.load.return_value = image
        with patch("game_packs.sgbh.tasks.daily.daily.Reader") as reader, patch("game_packs.sgbh.navigation.web_ready.wait_ready", return_value=image):
            self.assertFalse(run_rogue({}, phone, vision, rules, stop, log, True))
            reader.return_value.check_available.assert_called_once()
            reader.return_value.close.assert_called_once()
        from infrastructure.ocr import SystemOCR
        log.assert_any_call(f"{SystemOCR.name} 本机简体中文文字识别自检通过")
        phone.click.assert_not_called()
        rules.reserve.assert_not_called()
