from unittest.mock import Mock, patch
import sqlite3
import unittest
import numpy as np

from game_packs.sgbh.tasks.beacon.beacon_missions import reconcile_pins
from game_packs.sgbh.tasks.events.menghuo import event, launch, seconds
from game_packs.sgbh.tasks.report.report_goals import parse_goal
from game_packs.sgbh.navigation.return_path import restore_known
from test_troop_training import panel
from test_beacon import board


class Recovery(unittest.TestCase):
    def test_list_and_detail_can_share_the_same_back_arrow(self):
        from game_packs.sgbh.navigation.return_path import escape
        im = np.zeros((846,476,3),np.uint8)
        reader = Mock()
        reader.labels.return_value = []
        reader.read.return_value = ""
        with patch("game_packs.sgbh.tasks.hero.hero_training.first_card",return_value=(64,145)), \
                patch("game_packs.sgbh.tasks.hero.hero_training.is_roster",return_value=True), \
                patch("game_packs.sgbh.tasks.report.main_task.icon",return_value=(64,806)):
            self.assertEqual(escape(reader,im),("武将列表",(64,806)))

    def test_history_close_requires_title_count_and_cross(self):
        from game_packs.sgbh.navigation.return_path import escape
        from test_troop_training import paste
        from game_packs.sgbh.tasks.beacon.beacon import sample
        im = np.zeros((846,476,3),np.uint8)
        paste(im,np.pad(sample("nobility_close"),((3,3),(3,3),(0,0)),mode="reflect"),440,118)
        reader = Mock()
        reader.labels.return_value = []
        for title,count,expected in (("切磋记录","今日剩余切磋次数:4",("切磋记录",(440,118))),
                                     ("切磋记录","",None),("购买","今日剩余切磋次数:4",None)):
            reader.read.side_effect = lambda im,box,*args: {
                (184,100,107,35):title,(142,143,159,33):count}.get(box,"")
            self.assertEqual(escape(reader,im),expected)

    def test_idle_building_detail_returns_through_verified_header(self):
        from game_packs.sgbh.navigation.return_path import escape
        image = np.zeros((846,476,3), np.uint8)
        reader = Mock()
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,*args: "当前效果" if box == (150,379,176,34) else ""
        with patch("game_packs.sgbh.tasks.report.main_task.building_icon",side_effect=lambda im,key:(411,355) if key=="arrow" else None), \
             patch("game_packs.sgbh.tasks.city.construction._identity",return_value=("火炉",22)), \
             patch("game_packs.sgbh.tasks.city.construction.recommended",return_value=(("火炉",22),(409,355))), \
             patch("game_packs.sgbh.tasks.report.report_build.running_detail",return_value=None):
            self.assertEqual(escape(reader,image),("建筑详情",(238,314)))
            reader.read.side_effect = None
            reader.read.return_value = ""
            self.assertIsNone(escape(reader,image))

    def test_menghuo_scrolls_back_and_rechecks_before_tapping(self):
        from game_packs.sgbh.tasks.events.menghuo import attempt
        for shifted in (False,True):
            d = Mock()
            d.has_pending.return_value = False
            d.last = np.zeros((846,476,3),np.uint8)
            d.frame.return_value = d.last
            card = [("七擒孟获",100,285)]
            d.reader.labels.side_effect = [[],card,[] if shifted else card,[]]
            attempt(d)
            d.browser.request.assert_called_once_with("scrollDaily",direction="down")
            if shifted:
                d.tap.assert_not_called()
                self.assertIsNone(d.menghuo_card_day)
            else:
                d.tap.assert_called_once_with(100,285,2)
                self.assertEqual(d.menghuo_card_day,d.day)

    def test_training_back_without_quantity(self):
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        home = np.zeros((846,476,3), np.uint8)
        tap = Mock()
        with patch("game_packs.sgbh.navigation.return_path.queue_map", side_effect=lambda im: im is home):
            frame = Mock(side_effect=[panel(),panel(),home])
            self.assertTrue(restore_known(Mock(),frame,tap,stop,Mock()))
            tap.assert_called_once_with(54,807,1.3)
            tap.reset_mock()
            self.assertFalse(restore_known(Mock(),lambda:home.copy(),tap,stop,Mock()))
            tap.assert_not_called()

    def test_camp_menu_recovery_taps_empty_snow_then_checks_map(self):
        from test_troop_training import paste
        from game_packs.sgbh.tasks.beacon.beacon import sample
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        reader = Mock()
        reader.labels.return_value = []
        reader.read.return_value = ""
        scene = np.full((846,476,3),(237,207,191),dtype=np.uint8)
        paste(scene,sample("research_accel"),273,505)
        paste(scene,sample("training_radial"),332,461)
        home = np.zeros_like(scene)
        tap = Mock()
        frame = Mock(side_effect=[scene,scene,home])
        with patch("game_packs.sgbh.navigation.return_path.queue_map",side_effect=lambda im:im is home):
            self.assertTrue(restore_known(reader,frame,tap,stop,Mock()))
            tap.assert_called_once_with(220,630,1.3)
            tap.reset_mock()
            # A swallowed first blank tap can be retried only after another
            # pair of observations of the same radial menu.
            frame.side_effect = [scene,scene,scene,scene,home]
            self.assertTrue(restore_known(reader,frame,tap,stop,Mock()))
            self.assertEqual([c.args for c in tap.call_args_list],[(220,630,1.3)]*2)

    def test_resident_recovery_only_continues_reward_after_verified_settlement(self):
        from game_packs.sgbh.tasks.report.quest import reference
        from test_beacon import canvas
        from game_packs.sgbh.navigation.return_path import escape
        from threading import Event
        reader = Mock()
        reader.labels.return_value = []
        reader.read.side_effect = lambda im,box,*args: "点击任意处继续" if box == (332,783,137,47) else ""
        outcome = np.zeros((846,476,3), np.uint8)
        outcome[710:790,180:355] = (222,244,255)
        outcome[735:763,385:410] = (71,38,225)
        prize = canvas(("rewards",238,160), ("continue",238,780))
        self.assertIsNone(escape(reader,prize))
        frames = iter([outcome,outcome,prize,prize,reference("raid35")])
        tap = Mock()
        self.assertTrue(restore_known(reader,lambda:next(frames),tap,Event(),Mock()))
        self.assertEqual([c.args[:2] for c in tap.call_args_list],[(390,830),(238,780)])

    def test_delayed_duel_only_original_pin(self):
        d = Mock(day="today")
        d.db = sqlite3.connect(":memory:")
        self.addCleanup(d.db.close)
        d.db.executescript("""CREATE TABLE actions(day,kind,qty,state);
          INSERT INTO actions VALUES('today','烽火台军情·讨平山贼·21',1,'pending');
          CREATE TABLE duel_pin(entry INTEGER PRIMARY KEY,x,y);
          INSERT INTO duel_pin VALUES(1,50,260);""")
        d.frame.return_value = board(("check",66,240))
        reconcile_pins(d,[(100,350)])
        d.confirm.assert_not_called()
        reconcile_pins(d,[(50,260)])
        d.confirm.assert_called_once_with(1)

    def test_coal_upgrade_direct_sheet_uses_existing_guards(self):
        from game_packs.sgbh.tasks.report.main_task import MainTask
        task = Mock(build_target="煤矿等级达到21级")
        task.reader.labels.return_value = []
        task.reader.read.return_value = "煤矿等级20"
        task.panel_frame.return_value = panel(), 1
        with patch("game_packs.sgbh.tasks.city.construction.upgrade_panel", return_value=Mock(identity=("煤矿",20))), \
                patch("game_packs.sgbh.tasks.report.report_build.upgrade") as upgrade:
            MainTask.build(task)
            upgrade.assert_called_once_with(task, "煤矿", task.build_target)
        task.click.assert_not_called()

    def test_dong_card_fallback_reads_same_row_twice(self):
        from game_packs.sgbh.tasks.events import dongzhuo
        d = Mock()
        d.reader.read.side_effect = lambda im,box,scale: (
            "群雄讨董进度:3/5" if box[2] == 187 else "")
        with patch.object(dongzhuo, "_visible_title", return_value=(97,202)):
            self.assertEqual(dongzhuo._card(d), ((97,242),3))
        d.tap.assert_not_called()

    def test_farm_rechecks_capacity_without_relaxing_load(self):
        from game_packs.sgbh.tasks.beacon.beacon_missions import formation
        from game_packs.sgbh.tasks.report.quest import reference
        r = Mock()
        r.read.side_effect = lambda im,box,s: {
            151:"特等农舍",5:("军队容量:123/200" if s!=4 else ""),
            34:"60000",180:"出征"}.get(box[0],"")
        self.assertEqual(formation(r,reference("daily/33"),"特等农舍",60000),(237,815))
        self.assertIsNone(formation(r,reference("daily/33"),"特等农舍",60001))

    def test_personal_shards_only(self):
        self.assertEqual(parse_goal("培养1个武将至4星0/1").level,4)
        self.assertIsNone(parse_goal("培养1个武将至4星1/1"))
        self.assertIsNone(parse_goal("培养1个武将至4星0/2"))

    def test_event_prefers_existing_and_requires_sufficient_tickets(self):
        lines = [("七擒孟获",237,52),("活动进行中",220,115),("发起集结并击败孟获4/7",200,264),
                 ("召唤孟获",230,640)]
        self.assertIsNone(event(lines))
        self.assertIsNone(event(lines+[("蛮族头冠0/1",220,600)]))
        self.assertEqual(event(lines+[("蛮族头冠1/1",220,600)])[2],("1","1"))
        self.assertEqual(event(lines+[("前往擒拿",140,450)]),(4,(140,450),None))
        self.assertIsNone(event(lines+[("行军中",235,190)]))
        self.assertIsNone(seconds([("行军时间00:60:01",0,0)],"行军时间"))

    def test_equal_power_and_late_arrival_block_march(self):
        for power, travel in [(5000,20),(5001,420),(5001,30)]:
            d = Mock()
            d.reader.labels.return_value = [("消失倒计时00:10:00",0,0)]
            with patch("game_packs.sgbh.tasks.events.menghuo._stable",side_effect=[(5000,(1,2),(230,350)),(235,500),
                       (power,travel,("目标:孟获",(3,4),10)),None]):
                launch(d,4)
            self.assertEqual(d.record.called, power>5000 and travel<420)

