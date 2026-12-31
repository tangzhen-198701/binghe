import unittest
from unittest.mock import Mock
from game_packs.sgbh.navigation.web_ready import reload_map, wait_ready
from browser_connection import PageLoading


class LoadingTest(unittest.TestCase):
    def setUp(self):
        self.elapsed = 0
        self.stop = Mock()
        self.stop.is_set.return_value = False
        self.stop.wait.side_effect = self.sleep
        self.browser = Mock()

    def sleep(self, seconds):
        self.elapsed += seconds
        return False

    def wait(self, capture):
        return wait_ready(self.browser, capture, lambda frame: frame == "map",
                          self.stop, Mock(), clock=lambda: self.elapsed)

    def test_animation_is_not_a_map(self):
        self.assertEqual(self.wait(Mock(side_effect=[PageLoading(), "animation", "map"])), "map")
        self.browser.request.assert_not_called()

    def test_reload_timeout_rechecks_map_without_a_second_refresh(self):
        self.browser.request.side_effect=RuntimeError("page.reload: Timeout 12000ms exceeded.")
        capture=Mock(side_effect=["loading","map"])
        self.assertEqual(reload_map(self.browser,capture,lambda im:im=="map",self.stop,Mock()),"map")
        self.browser.request.assert_called_once_with("reloadMap")
        self.browser.request.side_effect=RuntimeError("登录失效")
        with self.assertRaisesRegex(RuntimeError,"登录失效"):
            reload_map(self.browser,capture,bool,self.stop,Mock())

    def test_network_overlay_retry_is_explicit_and_never_replayed(self):
        blocked = PageLoading("游戏画布未就绪或被遮挡，等待页面就绪")
        self.assertEqual(self.wait(Mock(side_effect=[blocked, "map"])), "map")
        self.browser.request.assert_not_called()
        capture = Mock(side_effect=[blocked, blocked, "map"])
        self.browser.request.return_value = True
        result = wait_ready(self.browser, capture, lambda frame: frame == "map",
                            self.stop, Mock(), retry_network=True, clock=lambda: self.elapsed)
        self.assertEqual(result, "map")
        self.browser.request.assert_called_once_with("retryNetwork")

    def test_initial_crash_rechecks_map_and_only_recovers_once(self):
        from browser_connection import PageCrashed
        self.browser.mode = "background"
        capture = Mock(side_effect=[PageCrashed(),"loading","map"])
        self.assertEqual(self.wait(capture),"map")
        self.browser.request.assert_called_once_with("recover")
        self.browser.request.reset_mock()
        with self.assertRaises(PageCrashed):
            self.wait(Mock(side_effect=PageCrashed()))
        self.browser.request.assert_called_once_with("recover")

    def test_timeout_preserves_the_visible_page(self):
        with self.assertRaisesRegex(PageLoading, "保留原网页"):
            self.wait(lambda: "animation")
        self.browser.request.assert_not_called()
        self.assertEqual(self.elapsed, 120)

    def test_stop(self):
        self.stop.is_set.return_value = True
        with self.assertRaises(InterruptedError):
            self.wait(Mock())
        self.browser.request.assert_not_called()


class ScanRecoveryTest(unittest.TestCase):
    def test_combined_loading_timeout_yields_instead_of_repeating_report(self):
        from unittest.mock import patch
        from game_packs.sgbh.tasks.report.quest import ReportTurn
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, stop = Mock(mode="background"), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        turn = ReportTurn()
        with patch("game_packs.sgbh.tasks.daily.daily.Reader"), patch("game_packs.sgbh.navigation.web_ready.wait_ready", side_effect=PageLoading("未显示地图")) as ready:
            run_rogue({"continuous": True, "report_turn": turn}, phone, Mock(), Mock(), stop, Mock(), False)
        self.assertTrue(turn.deferred)
        ready.assert_called_once()
        stop.wait.assert_not_called()
        phone.click.assert_not_called()

    def test_loading_timeout_waits_again_without_repeating_network_tap(self):
        from unittest.mock import patch
        from game_packs.sgbh.tasks.world.rogue import run_rogue
        phone, stop = Mock(mode="background"), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        with patch("game_packs.sgbh.tasks.daily.daily.Reader"), patch("game_packs.sgbh.navigation.web_ready.wait_ready",
                side_effect=[PageLoading("未显示地图"), InterruptedError]) as ready:
            with self.assertRaises(InterruptedError):
                run_rogue({"continuous": True}, phone, Mock(), Mock(), stop, Mock(), False)
        self.assertEqual([c.kwargs["retry_network"] for c in ready.call_args_list], [True, False])
        stop.wait.assert_called_once_with(30)
        phone.click.assert_not_called()

    def test_third_scroll_crash_rechecks_queue_without_dispatch(self):
        from unittest.mock import patch
        from browser_connection import PageCrashed
        from game_packs.sgbh.tasks.report.quest import hunt, Quest
        import numpy as np

        phone, rules, stop, tap = Mock(mode="background"), Mock(), Mock(), Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        rules.reason.return_value = ""
        frame = np.full((846, 476, 3), 225, np.uint8)
        reader = Mock()
        reader.read.return_value = "日常任务"
        phone.request.side_effect = [True, True, PageCrashed("Target crashed"), True]
        def require(ok, message):
            self.assertTrue(ok, message)
        from game_packs.sgbh.tasks.report import quest
        original = quest.read_task
        def scan(*args, **kwargs):
            if phone.request.call_count:
                return [Quest(17, 1, 1)]
            return original(*args, **kwargs)
        frames = iter([frame, frame, frame, frame, frame, frame-10, frame-20, frame-30])
        with patch("game_packs.sgbh.tasks.report.quest.queue_count", return_value="0/3") as queue, patch(
                "game_packs.sgbh.tasks.report.quest.task_control", return_value=(30, 600)), patch(
                "game_packs.sgbh.tasks.report.quest.read_task", side_effect=scan) as read:
            hunt({"name":"流寇"}, phone, rules, stop, Mock(), lambda: next(frames,frame),
                 lambda im,n,*args: n == 34, tap, require, reader)
        self.assertEqual([c.args[0] for c in phone.request.call_args_list],
                         ["scrollQuest"]*3 + ["recover"])
        self.assertEqual(queue.call_count, 4)
        self.assertEqual(read.call_count, 2)
        rules.reserve.assert_not_called()
        tap.assert_called_once()
