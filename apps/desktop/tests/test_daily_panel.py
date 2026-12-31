import unittest
from unittest.mock import MagicMock, patch, call
import threading

import app
from game_packs.sgbh.tasks.daily.daily import Daily, run


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.d = MagicMock()
        self.d.stop = threading.Event()
        self.d.arena_page.return_value = "演武场"
        self.d.scan.return_value = {"每日任务": (350, True), "演武场": (559, False)}
        self.d.daily_rows.return_value = [
            "采集250000单位的食物0/250000", "采集125000单位的煤0/125000",
            "采集100单位的木材0/100"]
        self.d.count.return_value = 0

    def test_coal_only(self):
        run(self.d, False, ["煤矿"])
        self.d.gather.assert_called_once_with("煤矿")
        self.d.fight.assert_not_called()

    def test_iron_only(self):
        self.d.daily_rows.return_value.append("采集75000单位的铁0/75000")
        run(self.d, False, ["铁矿"])
        self.d.gather.assert_called_once_with("铁矿")
        self.d.fight.assert_not_called()

    def test_arena_only(self):
        run(self.d, False, ["演武场"])
        self.d.daily_rows.assert_not_called()
        self.d.gather.assert_not_called()
        self.d.fight.assert_called_once()

    def test_arena_changed_before_sparring(self):
        from game_packs.sgbh.tasks.daily.daily import Pause
        # Only the first capture shows the lobby. It never stabilizes during retries.
        self.d.arena_page.side_effect = ["演武场"] + [None] * 7
        with self.assertRaises(Pause):
            run(self.d, False, ["演武场"])
        self.d.fight.assert_not_called()
        self.assertNotIn(call(350,805,3), self.d.tap.call_args_list)

    def test_multiple(self):
        run(self.d, False, ["农舍","伐木场"])
        self.assertEqual(self.d.gather.call_args_list, [call("农舍"),call("伐木场")])

    def test_preview(self):
        run(self.d, True, ["煤矿","演武场"])
        self.d.gather.assert_not_called()
        self.d.fight.assert_not_called()
        self.d.tap.assert_not_called()
        self.d.scan.assert_not_called()

    def test_busy_marches_do_not_prevent_free_arena(self):
        from game_packs.sgbh.tasks.daily.daily import GatherUnavailable
        from game_packs.sgbh.tasks.report.quest import reference
        self.d.last = reference("daily/15")
        self.d.gather.side_effect = GatherUnavailable("队列已满")
        run(self.d, False, ["煤矿","演武场"])
        self.d.gather.assert_called_once()
        self.d.fight.assert_called_once()
        self.assertLess(self.d.method_calls.index(call.fight()),
                        self.d.method_calls.index(call.daily_rows(None, {"煤矿"})))

    def test_stop(self):
        d = Daily.__new__(Daily)
        d.stop = threading.Event()
        d.browser = MagicMock()
        d.stop.set()
        with self.assertRaises(InterruptedError):
            d.tap(1,2)
        d.browser.click.assert_not_called()
        with self.assertRaises(InterruptedError):
            d.frame(60)

    def test_ocr_failure_prevents_daily_actions(self):
        from game_packs.sgbh.tasks.daily.daily import Pause
        self.d.reader.check_available.side_effect = Pause("中文 OCR 语言包缺失")
        with self.assertRaisesRegex(Pause, "语言包"):
            run(self.d, False, ["煤矿"])
        self.d.frame.assert_not_called()
        self.d.tap.assert_not_called()
        self.d.gather.assert_not_called()
        self.d.fight.assert_not_called()

    def test_controls(self):
        window = app.Tk()
        window.withdraw()
        self.addCleanup(window.destroy)
        ui = app.App(window)
        ui.target.current(3)
        ui.phone = MagicMock()
        ui.connected_target = 3
        with patch("game_packs.sgbh.execution.plan_executor.Reader"), patch("game_packs.sgbh.execution.plan_executor.Daily"), patch("game_packs.sgbh.execution.plan_executor.execute_daily") as execute:
            ui.daily_step(ui.phone,False,("演武场",),handoff=False)
            self.assertEqual(execute.call_args.args[1:],(False,("演武场",)))
            self.assertFalse(execute.call_args.kwargs["dongzhuo"])
            ui.daily_step(ui.phone,False,("每日必做",),handoff=False)
            self.assertTrue(execute.call_args.kwargs["dongzhuo"])
            self.assertEqual(set(execute.call_args.args[2]),{"农舍","伐木场","煤矿","铁矿"})
            ui.daily_step(ui.phone,False,("每日必做","七擒孟获","科研加速"),handoff=False)
            self.assertEqual(execute.call_args.args[2], ())
            self.assertFalse(execute.call_args.kwargs["dongzhuo"])
            self.assertEqual(execute.call_args.kwargs["daily_items"], ("七擒孟获","科研加速"))
