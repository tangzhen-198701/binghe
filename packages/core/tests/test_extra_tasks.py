from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from game_packs.sgbh.tasks.treasure.extra_tasks import _claim, alliance_carts, run_treasure, treasure_entry
from game_packs.sgbh.tasks.report.quest import reference
from test_beacon import canvas
from test_caravan import Replay, road


class ExtraTasks(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.city = reference("daily/15")
        self.tab = canvas(("back",65,808))
        self.tab[400:430,325:423] = (10,190,70)
        self.lines = [("寻宝",230,28),("个人宝藏",130,92),("盟友宝藏",340,92),
                      ("个人宝藏已完成",120,415),("领取",374,415)]
        self.enterContext(patch("game_packs.sgbh.tasks.treasure.extra_tasks.wait_ready",side_effect=lambda b,frame,*a,**kw:frame()))

    def replay(self,*frames):
        d = Replay(self.folder,*frames)
        self.addCleanup(d.db.close)
        d.reader.labels.return_value = self.lines
        return d

    def test_preview_and_wrong_map_never_tap(self):
        self.assertIsNotNone(treasure_entry(self.city))
        self.assertIsNone(treasure_entry(self.city//2))
        d = self.replay(self.city)
        run_treasure(d,True,("个人宝藏","盟友宝藏"))
        self.assertEqual(d.taps,[])

    def test_treasure_entry_may_reappear_after_rewards(self):
        hidden = self.city.copy()
        hidden[290:687,:72] = 0
        d = self.replay(hidden,self.city,self.city,self.tab,self.tab,self.tab,self.tab,self.city)
        run_treasure(d,False,("盟友宝藏",))
        self.assertEqual(d.taps[0],treasure_entry(self.city))

    def test_selected_tab_and_claim_then_verified_return(self):
        reward = canvas(("rewards",238,190),("continue",238,803))
        d = self.replay(self.city,self.city,self.tab,self.tab,self.tab,self.tab,
                        reward,reward,self.tab,self.tab,self.city)
        run_treasure(d,False,("个人宝藏",))
        self.assertEqual(d.taps,[treasure_entry(self.city),(130,92),(374,415),(238,803),(65,808)])

    def test_unselected_rewards_costs_and_wrong_colour_are_rejected(self):
        self.assertIsNone(_claim(self.tab,self.lines,"盟友宝藏"))
        self.assertIsNone(_claim(self.tab,self.lines+[("购买",33,20)],"个人宝藏"))
        self.assertIsNone(_claim(np.zeros_like(self.tab),self.lines,"个人宝藏"))
        self.assertIsNone(_claim(self.tab,self.lines[:3]+[("领取",374,415)],"个人宝藏"))

    def test_ally_selection_only(self):
        d = self.replay(self.tab,self.tab,self.tab,self.tab,self.city)
        run_treasure(d,False,("盟友宝藏",))
        self.assertEqual(d.taps,[(340,92),(65,808)])

    def test_alliance_tab_cropped_text_overrides_merged_labels(self):
        d = self.replay(road())
        d.frame()
        d.reader.labels.side_effect = [[("同盟商队",340,751)],[("我的商和C同盟商队",306,740)]] + [[]]*6
        d.reader.read.side_effect = lambda im,b,s:"同盟商队" if b[0]==307 else ""
        alliance_carts(d)
        self.assertEqual(d.taps,[(375,738)])

    def test_cart_without_verified_wagon_reports_only_visible_status(self):
        from game_packs.sgbh.tasks.alliance import alliance_board
        im = road()
        im[724:751,330:408] = 240
        for status in ("已报名","车位已满","未知"):
            d = self.replay(im)
            d.frame()
            lines = [("同盟商队",375,738),(status,235,344)]
            d.reader.labels.return_value = lines
            alliance_board.board(d,lines)
            self.assertEqual(d.taps,[])
            self.assertIn(status if status != "未知" else "未核实可报名",str(d.log.call_args_list))

    def test_alliance_refresh_screen_is_not_a_signup_or_claim(self):
        from game_packs.sgbh.tasks.alliance import alliance_board
        im = road()
        im[724:751,330:408] = 240
        lines = [("同盟商队",375,738),("同盟商队",238,23),("后刷新商队",138,620)]
        for second in (lines,lines[:2],lines+[("购买",180,210)]):
            d = self.replay(im,im.copy())
            d.frame()
            d.reader.labels.return_value = second
            with patch.object(alliance_board,"choose_wagon") as choose:
                alliance_board.board(d,lines)
                choose.assert_not_called()
            self.assertEqual(d.taps,[])
            self.assertIn("暂无报名" if second == lines else "变化",str(d.log.call_args_list))

    def test_alliance_tab_tolerates_only_small_ocr_drift(self):
        for dx in (3,4):
            d = self.replay(road())
            d.frame()
            labels = [("同盟商队",373,737)]
            d.reader.labels.side_effect = [labels,[("同盟商队",373+dx,737)]] + [labels]*4
            alliance_carts(d)
            self.assertEqual(d.taps,[(373,737)] if dx == 3 else [])

    def test_waiting_for_cart_leader_prevents_signup_even_with_pluses(self):
        im = road()
        im[724:751,330:408] = 240
        lines = [("同盟商队",375,738),("等待盟主或四阶分配队长",374,68),("暫未配首",238,116)]
        for changed in (False,True):
            last = im.copy()
            d = self.replay(im,im,im,im,im,last)
            d.frame()
            d.reader.labels.return_value = lines
            def read(frame,box,scale):
                if box[0] == 190 and not (changed and frame is last):
                    return "乺禾配0" if scale == 3 else "暂未配置"
                return ""
            d.reader.read.side_effect = read
            with patch("game_packs.sgbh.tasks.alliance.alliance_board.board") as board:
                alliance_carts(d)
                board.assert_not_called()
            self.assertEqual(d.taps,[(375,738)])
            self.assertIn("变化" if changed else "等待盟主",str(d.log.call_args_list))

    def test_unassigned_alliance_cart_is_not_a_failed_claim(self):
        d = self.replay(road())
        d.frame()
        d.reader.labels.return_value = [("同盟商队",373,737)]
        d.reader.read.return_value = "暂未配置"
        alliance_carts(d)
        self.assertEqual(d.taps,[(373,737)])
        self.assertIn("暂无免费奖励",str(d.log.call_args_list))

    def test_alliance_avoids_signup_and_other_tab_claims(self):
        im = road()
        im[400:430,325:423] = (10,190,70)
        lines = [("同盟商队",373,737),("同盟商队可领取",113,415),("领取",374,415)]
        for extra,expected in [([("确认报名",260,520)],[]),([],[(373,737),(374,415)]),([],[])]:
            d = self.replay(im)
            d.frame()
            d.reader.labels.return_value = lines+extra
            alliance_carts(d)
            self.assertEqual(d.taps,expected)
        self.assertTrue(d.has_pending("同盟商队领取"))

    def test_gift_inventory_only_magnifies_blank_reads(self):
        from game_packs.sgbh.tasks.alliance.alliance_board import single_gift
        from unittest.mock import Mock
        gift = np.zeros_like(road())
        gift[445:459,403:406] = 255
        gift[445:449,401:404] = 255
        reader = Mock()
        for reads,valid in [
                (["","","","41","41"],True),
                (["","","","41","4"],False),
                (["","","","0","0"],False),
                (["","0",""],False),
                (["41","4",""],False)]:
            reader.read.side_effect = reads
            self.assertEqual(single_gift(reader,gift,[],655),valid)

    def test_alliance_cargo_scroll_gift_and_manual_followup(self):
        from game_packs.sgbh.tasks.alliance.alliance_board import board, dialog, KIND
        from game_packs.sgbh.tasks.daily.daily import ManualDecision
        im = road()
        im[724:751,330:408] = 240
        for y in (390,522):
            im[y-20:y+20,234:242] = 255
            im[y-4:y+4,218:258] = 255
            for i in (y-30,y+22):
                for j in (208,260):
                    im[i:i+8,j:j+8] = (0,240,255)
        im[195:596,30:184] = 90
        lower = im.copy()
        lower[469:571,30:184] = 190
        lines = [("同盟商队",375,738),("15/5",445,480)]
        tip,fragment,gift,follow = [np.zeros_like(im) for _ in range(4)]
        for x in (132,344):
            gift[630:684,x-80:x+80] = (220,160,40)
        labels = [("商队赠礼",238,164),("是否加入商车并赠送礼物",238,308),
                  ("送出礼物",344,656),("1",404,452)]
        gift[445:459,403:406] = 255
        gift[445:449,401:404] = 255
        texts = {id(tip):[("木材",80,262),("已拥有:2",60,284)],
                 id(fragment):[("传奇武将通用碎片",101,260),("已拥有:5",60,284)],
                 id(gift):labels,id(follow):[("是否切换车辆",238,375),("取消",110,490)]}
        d = Replay(self.folder,im,im,tip,im,lower,fragment,lower,lower,gift,gift,follow)
        self.addCleanup(d.db.close)
        d.queue_database = self.folder / "runs.db"
        d.reader.labels.side_effect = lambda f: texts.get(id(f),lines)
        d.reader.read.return_value = "3"
        d.frame()
        with self.assertRaises(ManualDecision):
            board(d,lines)
        self.assertEqual(d.taps,[(54,362),(277,570),(54,494),(277,570),(238,522),(344,656)])
        self.assertTrue(d.has_pending(KIND))
        path = next((self.folder / "alliance-gifts").glob("*.txt"))
        self.assertIn("是否切换车辆",path.read_text(encoding="utf8"))
        self.assertTrue(path.with_suffix(".png").exists())
        board(d,lines)
        self.assertEqual(len(d.taps),6)
        for bad in (labels[:-2],labels[:-1]+[("2",404,452)],labels+[("购买",130,233)]):
            texts[id(gift)] = bad
            self.assertIsNone(dialog(d.reader,gift))

    def test_alliance_first_after_full_scan_and_success(self):
        from game_packs.sgbh.tasks.alliance.alliance_board import board, KIND
        im = road()
        im[724:751,330:408] = 240
        lines = [("同盟商队",375,738)]
        d = Replay(self.folder,im)
        self.addCleanup(d.db.close)
        d.frame()
        d.reader.labels.return_value = lines+[("报名成功",238,340)]
        with patch("game_packs.sgbh.tasks.alliance.alliance_board.wagons",return_value=[(238,390),(238,522)]), \
                patch("game_packs.sgbh.tasks.alliance.alliance_board.inspect_row",return_value=False) as inspect, \
                patch("game_packs.sgbh.tasks.alliance.alliance_board.dialog",return_value=("送出礼物",(344,656))):
            board(d,lines)
        self.assertEqual(inspect.call_count,2)
        self.assertEqual(d.taps,[(238,390),(344,656)])
        self.assertEqual(d.count(KIND),1)
        self.assertFalse(d.has_pending(KIND))

    def test_alliance_boarding(self):
        from game_packs.sgbh.tasks.alliance.alliance_board import KIND, wagon
        from game_packs.sgbh.tasks.caravan.caravan import back
        from dataclasses import replace
        from game_packs.sgbh.policies.gameplay import current_rules, rule_session
        im = road()
        im[:50,:238] = 0  # Only the common 商队 suffix remains.
        im[724:751,330:408] = 240
        self.assertTrue(back(im))
        for y in (390,522):
            im[y-20:y+20,234:242] = 255
            im[y-4:y+4,218:258] = 255
            self.assertNotEqual(wagon(im),(238,y))
            for i in (y-30,y+22):
                for j in (208,260):
                    im[i:i+8,j:j+8] = (0,240,255)
        self.assertEqual(wagon(im),(238,390))
        popup = np.zeros_like(im)
        popup[470:520,66:202] = (30,50,220)
        popup[470:520,274:410] = (220,160,40)
        lines = [("同盟商队",238,24),("同盟商队",75,74),("同盟商队",373,737),("7/5",445,345)]
        from game_packs.sgbh.tasks.alliance.alliance_board import dialog
        from unittest.mock import Mock
        switch = np.zeros_like(im)
        switch[470:520,24:160] = (30,50,220)
        switch[470:520,170:306] = switch[470:520,316:452] = (220,160,40)
        reader = Mock()
        reader.read.return_value = "取消"
        reader.labels.return_value = [("直接切换",238,495),("补票切换",384,495)]
        self.assertEqual(dialog(reader,switch),("switch",(92,495)))
        for enabled,body,label,result,target in (
                (False,"赠礼上车","赠礼上车","",None),
                (True,"主公是否切换至其他车辆","赠礼上车","",134),
                (True,"消耗元宝","赠礼","",134),
                (True,"上车","确定","",134),
                (True,"赠礼上车","赠礼上车","上车成功",134),
                (True,"赠礼上车","赠礼乘车","",134)):
            with self.subTest(body=body,label=label), TemporaryDirectory() as folder, \
                    patch("game_packs.sgbh.tasks.alliance.alliance_board.choose_wagon", return_value=(238,390)), \
                    rule_session(replace(current_rules(),alliance_cart_board=enabled)):
                done = im.copy()
                d = Replay(Path(folder), *([im]*6),popup,popup,done)
                try:
                    d.reader.labels.side_effect = lambda frame: (
                        [("提示",238,230),(body,238,345)] if frame is popup else
                        lines+[(result,238,345)] if frame is done else lines)
                    d.reader.read.side_effect = lambda f,b,s: "取消" if b[0]<100 else label
                    d.frame()
                    alliance_carts(d)
                    expected = [(373,737)]
                    if target:
                        expected += [(238,390),(target,495)]
                    self.assertEqual(d.taps,expected)
                    self.assertEqual(d.count(KIND),0)
                finally:
                    d.db.close()
