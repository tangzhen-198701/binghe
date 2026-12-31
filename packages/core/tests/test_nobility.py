import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.policies import gameplay
from game_packs.sgbh.tasks.daily import nobility as n
from game_packs.sgbh.execution import polling
from game_packs.sgbh.tasks.daily.daily import Daily
from game_packs.sgbh.policies.plan_settings import poll_options
from game_packs.sgbh.execution.round_audit import Round, inventory, verdict


class NobilityTests(unittest.TestCase):
    def fake(self):
        d = Mock()
        d.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(d.db.close)
        d.last = np.zeros((846,476,3), np.uint8)
        d.frame.return_value = d.last
        d.has_pending.return_value = False
        d.count.return_value = 0
        return d

    def test_permission_and_selection(self):
        data = json.loads(gameplay.RULES_PATH.read_text(encoding="utf-8-sig"))
        self.assertTrue(gameplay.load_rules().nobility_claim)
        for bad in ("true", 1, None):
            with self.assertRaises(ValueError):
                gameplay._parse(dict(data, nobility_claim=bad))
        config = poll_options(None, None, gameplay.BUILDING_ORDER)
        self.assertIn(n.NOBILITY_POLL, config["items"])
        legacy = dict(config, items=[], alliance=False, enabled=False)
        migrated = poll_options(legacy, None, gameplay.BUILDING_ORDER)
        self.assertIn(n.NOBILITY_POLL, migrated["items"])
        self.assertFalse(migrated["enabled"])
        opted_out = poll_options(dict(legacy, nobility_configured=True), None, gameplay.BUILDING_ORDER)
        self.assertNotIn(n.NOBILITY_POLL, opted_out["items"])
        config.update(items=[n.NOBILITY_POLL], alliance=False)
        saved = poll_options(config, None, gameplay.BUILDING_ORDER)
        self.assertEqual(saved["items"].count(n.NOBILITY_POLL), 1)
        self.assertIn(("轮询任务", n.NOBILITY_POLL, ""), inventory([], gameplay.current_rules(), config))
        d = self.fake()
        with patch.object(n,"run_nobility") as run, patch.multiple(polling,
                return_to_town=Mock(), queue_map=lambda *_:"城内", dismiss=Mock(),
                welcome=lambda *_:False, gift_result=lambda *_:False, _collapse=lambda *_:None):
            with gameplay.rule_session(replace(gameplay.current_rules(), nobility_claim=False)):
                polling.run_poll(d, config, ":memory:", Mock())
            polling.run_poll(d, dict(config,items=[]), ":memory:", Mock())
            run.assert_not_called()
            polling.run_poll(d, config, ":memory:", Mock())
            run.assert_called_once_with(d)
            n.save_clock(d, 60)
            d.frame.reset_mock()
            polling.run_poll(d, config, ":memory:", Mock())
            d.frame.assert_not_called()

    def test_account_clock_survives_restart_and_expires_exactly(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        with patch.object(n.time,"time",return_value=1000) as now:
            messages = []
            def account(name):
                folder = Path(root)/name
                folder.mkdir(exist_ok=True)
                d = Daily(Mock(), Mock(), folder, log=messages.append)
                self.addCleanup(d.db.close)
                return d
            a = account("A")
            self.assertTrue(n.due(a))
            n.save_clock(a, 50043)
            a.db.close()
            self.assertTrue(n.due(account("B")))
            a = account("A")
            self.assertFalse(n.due(a))
            self.assertIn("13:54:03", messages[-1])
            self.assertEqual(verdict(messages[-1:])[0], "条件不满足")
            now.return_value = 51042
            self.assertFalse(n.due(a))
            self.assertIn("00:00:01", messages[-1])
            now.return_value = 51043
            self.assertTrue(n.due(a))

    def test_account_audit_distinguishes_outcomes(self):
        success = "已领取免费经验礼盒，倒计时已重置"
        for enabled, events, expected in (
            (False, [], "未尝试"),
            (True, ["点击绿色使用 · 100爵位经验"], "已尝试，未确认"),
            (True, ["条件不满足，免费礼盒还剩 00:00:01，跳过本次检查"], "条件不满足"),
            (True, ["用卡结果不明，不重复提交"], "待核实"),
            (True, [success, "暂无可核实的绿色使用行，跳过购买和前往"], "有成功记录"),
        ):
            audit = Round("测试", (), gameplay.current_rules(), {"items":[n.NOBILITY_POLL] if enabled else []})
            audit.enter("轮询任务")
            for message in events:
                audit.record(n.NOBILITY_POLL + " · " + message)
            row = next(row for row in audit.rows() if row[1] == n.NOBILITY_POLL)
            self.assertEqual(row[2], expected, row)

    def test_chest_position_change_keeps_new_frame_and_stops_before_claim(self):
        d = self.fake()
        page = n.Detail((333,168),(420,168),(65,805))
        d.frame.return_value = d.last.copy()
        with patch.object(n, "timer", return_value=None), patch.object(n, "detail", return_value=None), \
                patch("infrastructure.frame_diagnostics.failure") as failure, self.assertRaisesRegex(n.Pause, "详情页不稳定"):
            n.chest(d, page)
        failure.assert_called_once()
        self.assertIs(failure.call_args.args[2], d.frame.return_value)
        d.tap.assert_not_called()
        d.record.assert_not_called()

    def test_timer_conflicts_and_unknown_never_tap(self):
        d = self.fake()
        page = n.Detail((333,168),(420,168),(65,805))
        with patch.object(n,"detail",return_value=page), patch.object(n,"clock_digits",
                side_effect=["135403","035403","245959",None,"000000","000000"]):
            n.chest(d,page)
            n.chest(d,page)
            d.tap.assert_not_called()
            self.assertEqual(n.read_clock(d,page),0)

    def test_gift_modal_exact_text_and_no_purchase(self):
        d = self.fake()
        with patch.object(n, "icon", return_value=(440,200)), patch.object(n,"upgrade_close",return_value=None):
            for label in ("免费","确认","领取","购买并使用","前往","免费领取"):
                d.reader.labels.return_value = [("爵位经验",240,230),(label,237,520)]
                result = n.gift_prompt(d.reader,d.last)
                self.assertEqual(bool(result), label in ("免费","确认","领取"))
            d.reader.labels.return_value = [("爵位经验",240,230),("消耗元宝",175,310),("确认",237,520)]
            self.assertIsNone(n.gift_prompt(d.reader,d.last))
            d.reader.labels.return_value = [("今日获得爵位经验500",237,390),
                                            ("当前连续登录天数30",237,422),
                                            ("明日可领取爵位经验500",237,456)]
            self.assertEqual(n.gift_prompt(d.reader,d.last), ((440,200), None))

    def test_gift_once_confirm_exit_and_recheck(self):
        d = self.fake()
        page = n.Detail((333,168),(420,168),(65,805))
        with patch.object(n, "read_clock", side_effect=[0,50043]), patch.object(n, "stable",
                side_effect=[page,((440,200),(237,520)),(440,200),None,page]):
            n.chest(d,page)
            self.assertEqual([call.args[:2] for call in d.tap.call_args_list],
                             [page.chest,(237,520),(440,200)])
            d.confirm.assert_called_once()
            self.assertFalse(n.due(d))

    def test_owned_cards_until_row_disappears(self):
        d = self.fake()
        close = (441,194)
        first, second = n.Card((390,367),100,None), n.Card((390,367),100,5)
        with patch.object(n,"upgrade_close",return_value=close), patch.object(n,"card",
                side_effect=[first,first,second,second,second,None,None]), patch.object(n,"progress",
                side_effect=[(5310,7500),(5410,7500),(5410,7500),(5510,7500)]):
            n.use_cards(d)
            self.assertEqual([call.args[:2] for call in d.tap.call_args_list],[first.point,second.point,close])
            self.assertEqual(d.confirm.call_count,2)

    def test_no_retry_on_unchanged_card(self):
        d = self.fake()
        with patch.object(n,"upgrade_close",return_value=(441,194)), patch.object(n,"card",
                return_value=n.Card((390,367),100,5)), patch.object(n,"progress",return_value=(5310,7500)):
            n.use_cards(d)
            self.assertEqual(d.tap.call_count,2)
            d.confirm.assert_not_called()
            self.assertEqual(verdict([d.report.call_args.args[0]])[0],"待核实")

    def test_chest_timer_without_red_dot_needs_cross_and_other_anchors(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        im = self.fake().last
        def place(name,x,y):
            tile = np.pad(game_sample(name),((3,3),(3,3),(0,0)),mode="reflect")
            h,w = tile.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = tile
        for key,x,y in (("title",238,24),("level",166,89),("chest",420,167)):
            place("nobility_"+key,x,y)
        self.assertIsNone(n.detail(im))
        place("back",64,811)
        self.assertIsNone(n.detail(im))
        plus = game_sample("nobility_plus")[4:-4,4:-4]
        im[153:182,317:350] = np.pad(plus,((3,3),(3,3),(0,0)),mode="reflect")
        self.assertIsNone(n.icon(im,"plus",(285,110,375,270)))
        self.assertEqual(n.detail(im),n.Detail((333,167),(420,167),(64,811)))
        im[140:199,380:455] = 0
        self.assertIsNone(n.detail(im))

    def test_badged_chest_requires_lid_body_dot_and_stable_detail(self):
        import cv2
        from game_packs.sgbh.tasks.report.quest import game_sample
        d = self.fake()
        im = d.last
        for name,x,y in (("nobility_title",238,24),("nobility_level",166,89),
                         ("nobility_plus",333,167),("back",64,811)):
            tile = np.pad(game_sample(name),((3,3),(3,3),(0,0)),mode="reflect")
            h,w = tile.shape[:2]
            im[y-h//2:y-h//2+h,x-w//2:x-w//2+w] = tile
        body = cv2.resize(game_sample("nobility_chest"),(51,29))
        im[151:186,392:449] = np.pad(body,((3,3),(3,3),(0,0)),mode="reflect")
        im[167:181,408:420] = (10,170,230)  # gold lock plate
        self.assertIsNone(n.detail(im))
        cv2.circle(im,(448,150),7,(20,20,235),-1)
        self.assertIsNone(n.icon(im,"chest",(373,133,470,199),.74))
        self.assertEqual(n.detail(im),n.Detail((333,167),(420,168),(64,811)))
        for x,y,w,h in ((390,153,49,11),(390,165,52,24),(310,140,48,52),
                        (118,65,100,40),(200,5,75,38),(10,770,110,75)):
            missing = im.copy()
            missing[y:y+h,x:x+w] = 0
            self.assertIsNone(n.detail(missing))
            d.frame.return_value = missing
            self.assertIsNone(n.stable(d,n.detail))
        d.tap.assert_not_called()

    def test_delayed_entry_only_resamples_and_never_reopens(self):
        page = n.Detail((333,168),(420,168),(65,805))
        for frames in ([None,page,None,page,page], [None]*5):
            d = self.fake()
            d.reader.read.return_value = ""
            d.has_pending.return_value = True
            with patch.object(n,"entry",return_value=(93,48)), patch.object(n,"detail",
                    side_effect=frames+([page,page] if frames[-1] else [])), \
                    patch.object(n,"chest") as chest, patch.object(n,"queue_map",return_value="城内"), \
                    patch("infrastructure.frame_diagnostics.failure") as failure:
                if frames[-1]:
                    n.run_nobility(d)
                    chest.assert_called_once_with(d,page)
                    failure.assert_not_called()
                else:
                    with self.assertRaises(n.Pause):
                        n.run_nobility(d)
                    failure.assert_called_once()
                    chest.assert_not_called()
                self.assertEqual(sum(c.args[:2]==(93,48) for c in d.tap.call_args_list),1)

    def test_pending_card_stays_out_of_modal_and_returns_to_town(self):
        d = self.fake()
        d.has_pending.return_value = True
        page = n.Detail((333,168),(420,168),(65,805))
        d.reader.read.return_value = "爵位等级:2"
        with patch.object(n,"entry",return_value=(93,48)), patch.object(n,"detail",return_value=page), \
                patch.object(n,"chest"), patch.object(n,"queue_map",return_value="城内"):
            n.run_nobility(d)
            self.assertEqual([call.args[:2] for call in d.tap.call_args_list], [(93,48),page.back])

    def test_paid_button_unrelated_row_and_zero_overlay_rejected(self):
        from game_packs.sgbh.tasks.report.quest import game_sample
        im = self.fake().last
        def put(name,x,y):
            sample = game_sample("nobility_"+name)
            h,w = sample.shape[:2]
            im[y-h//2-3:y-h//2+h+3,x-w//2-3:x-w//2+w+3] = np.pad(
                sample, ((3,3),(3,3),(0,0)), mode="reflect")
        put("upgrade",238,91)
        put("close",441,90)
        im[241:285,332:448] = (10,190,30)
        put("use",390,263)
        with patch.object(n,"glyphs",return_value=[(0,1)]):
            self.assertIsNone(n.card(im))
            put("xp",177,232)
            self.assertEqual(n.card(im).point,(390,263))
            im[245:281,208:301] = (10,190,30)
            with patch.object(n,"glyphs",side_effect=[[(0,1)],[(0,0)]]):
                self.assertIsNone(n.card(im))
            im[241:285,332:448] = (10,185,255)
            self.assertIsNone(n.card(im))

