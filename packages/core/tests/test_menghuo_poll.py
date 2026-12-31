import unittest
from dataclasses import replace
from unittest.mock import Mock, patch, call
import numpy as np

from game_packs.sgbh.policies.gameplay import BUILDING_ORDER, MENGHUO_POLL, current_rules, rule_session
from game_packs.sgbh.policies.plan_settings import poll_options
from game_packs.sgbh.tasks.report.quest import ReportRetry, game_sample
from game_packs.sgbh.execution.round_audit import inventory, verdict
from game_packs.sgbh.tasks.events import menghuo_poll as m


class PollTests(unittest.TestCase):
    def setUp(self):
        self.d = Mock()
        self.d.has_pending.return_value = False
        self.d.reader.read.return_value = ""
        self.d.reader.labels.return_value = []
        self.d.last = np.zeros((846,476,3),np.uint8)
        self.enterContext(rule_session(replace(current_rules(),menghuo_poll=True,menghuo_bandit_limit=3)))

    def test_selection_migration_and_audit(self):
        old = poll_options(None,None,BUILDING_ORDER)
        self.assertIn(MENGHUO_POLL,old["items"])
        old["items"].remove(MENGHUO_POLL)
        self.assertIn(MENGHUO_POLL,poll_options(old,None,BUILDING_ORDER)["items"])
        saved = poll_options(dict(old,menghuo_configured=True),None,BUILDING_ORDER)
        self.assertNotIn(MENGHUO_POLL,saved["items"])
        self.assertIn(("轮询任务",MENGHUO_POLL,"未勾选"),list(inventory([],current_rules(),saved)))

    def test_search_card_requires_event_and_affordable_price(self):
        im = self.d.last
        im[604:666,150:328]=(240,140,35)
        reader = self.d.reader
        reader.labels.return_value = [("活动剩余01:20:01",77,456),("召唤孟获",238,620)]
        reader.read.return_value = "134/1"
        self.assertEqual(m.sheet(reader,im),("summon",(238,635),134))
        for text in ("0/1","135/2","135/10","135",""):
            reader.read.return_value=text
            self.assertIsNone(m.sheet(reader,im))
        reader.labels.return_value = [("活动剩余01:20:01",77,456),("讨伐流寇有机会获得召唤道具",238,487)]
        reader.read.side_effect = lambda im,box,s:{171:"搜索等级:1级",185:"搜索"}.get(box[0],"")
        self.assertEqual(m.sheet(reader,im)[0],"hunt")
        reader.labels.return_value = []
        self.assertIsNone(m.sheet(reader,im))

    def test_small_search_labels_require_timer_and_single_ticket_cost(self):
        im = self.d.last
        im[604:666,150:328]=(240,140,35)
        im[767:789,10:97] = game_sample("menghuo_tab")
        im[610:631,201:275] = game_sample("menghuo_summon")
        im[445:473,27:171] = (0,145,218)
        im[449:469,31:98] = game_sample("menghuo_timer")
        reader = self.d.reader
        self.assertEqual(m.tab(reader,im),(54,744))
        for timer, cost, expected in (("00:25:00","133/1",("summon",(238,635),133)),
                                      ("00:00:00","133/1",None),("00:25:00","133/2",None)):
            reader.read.side_effect = lambda im,b,s: {
                (12,4):"活动剩亲:"+timer,(95,2):":"+timer,(95,4):":"+timer,
                (198,3):cost}.get((b[0],s),"")
            self.assertEqual(m.sheet(reader,im), expected)
        clocks = {2:":00:128",3:":00:12:48",4:":00:12:48",5:":00:12:々8"}
        reader.read.side_effect = lambda im,b,s: clocks[s] if b[0]==95 else "133/1"
        self.assertEqual(m.sheet(reader,im),("summon",(238,635),133))
        clocks[2] = ":00:00:00"
        self.assertIsNone(m.sheet(reader,im))

    def test_map_coordinates_and_power(self):
        reader = self.d.reader
        reader.labels.return_value = [("孟获",200,70),("陈仓(440,788)",215,115),
                                      ("推荐战力:10000",235,266),("集结攻击",238,303)]
        self.d.last[280:330,163:315]=(0,40,209)
        self.assertEqual(m.target(reader,self.d.last),(10000,(238,303),("440","788")))
        reader.labels.return_value.append(("集结中",182,225))
        self.assertIsNone(m.target(reader,self.d.last))

    def test_full_rewards_one_rally_and_no_duplicate(self):
        with patch.object(m,"search",return_value=("summon",(238,635),134)), \
             patch.object(m,"queue_count",return_value="1/4"), patch.object(m,"dispatch") as send:
            self.d.reader.labels.return_value = [("发起集结并击败孟获7/7",260,261)]
            m.run_menghuo(self.d)
            send.assert_called_once()
            self.d.reader.labels.return_value = [("集结中",70,292)]
            with self.assertRaisesRegex(ReportRetry,"已有集结"):
                m.run_menghuo(self.d)
            self.d.has_pending.return_value = True
            m.run_menghuo(self.d)
            send.assert_called_once()

    def test_hunt_cap_and_recheck_after_each(self):
        for sequence in ("hhhh","hs","hhhs"):
            states = [("hunt" if k=="h" else "summon",(238,635),int(k=="s")) for k in sequence]
            with patch.object(m,"search",side_effect=states) as scan, \
                 patch.object(m,"queue_count",return_value="0/4"), patch.object(m,"stable"), \
                 patch.object(m,"dispatch",return_value=18) as send:
                if sequence.endswith("s"):
                    m.run_menghuo(self.d)
                    self.assertEqual(send.call_args.args[1][0],"summon")
                else:
                    with self.assertRaisesRegex(ReportRetry,"取票上限"):
                        m.run_menghuo(self.d)
                self.assertEqual(scan.call_count,len(sequence))
                self.assertEqual(sum(c.args[1][0]=="hunt" for c in send.call_args_list),len(sequence)-1)

    def test_five_troops_uncertain_six_win(self):
        with patch.object(m,"stable",side_effect=[(5145832,18,72730,10)]*2+[(180,18,6,10)]), \
             patch.object(m,"control",return_value=(225,634)),patch.object(m,"lowest_plus",return_value=(424,584)), \
             patch.object(m,"troops",side_effect=range(7)), \
             patch.object(m,"victory",side_effect=[True]+[False]*5+[True]):
            self.assertEqual(m.minimize(self.d,102)[2],6)
            self.assertEqual(self.d.tap.call_count,8)

    def test_summon_rally_and_dispatch_in_order(self):
        self.d.reader.labels.return_value = [("距离孟获消失:00:09:56",210,150)]
        self.d.record.side_effect = [1,2]
        with patch.object(m,"stable",side_effect=[(10000,(238,303),("440","788")),
                (238,530),(10338082,18,83710,25)]), patch.object(m,"rejection",return_value=None), \
             patch.object(m,"verify_once",return_value=True), patch.object(m,"post_march",return_value=None):
            self.assertEqual(m.dispatch(self.d,("summon",(238,635),134),"1/4"),18)
        self.assertEqual(self.d.tap.call_args_list,[call(238,635,3),call(238,303,2),
                                                  call(238,530,2),call(237,815,2)])
        self.assertEqual(self.d.confirm.call_args_list,[call(1),call(2)])
        self.assertEqual(verdict([c.args[0] for c in self.d.report.call_args_list])[0],"有成功记录")

    def test_existing_target_while_gathering_requires_known_marches(self):
        with patch.object(m,"search",return_value=("existing",(238,635),0)), \
             patch.object(m,"queue_count",return_value="1/4"), patch.object(m,"dispatch") as send:
            with self.assertRaisesRegex(ReportRetry,"行军状态不明"):
                m.run_menghuo(self.d)
            self.d.reader.labels.return_value = [("采集中",75,240)]
            m.run_menghuo(self.d)
            send.assert_called_once()

    def test_poll_scheduler_selection(self):
        from game_packs.sgbh.execution import polling
        self.d.day = "2026-12-26"
        config = dict(items=[MENGHUO_POLL], order=BUILDING_ORDER, alliance=False)
        with patch.multiple(polling,queue_map=lambda *_:"城内", _collapse=lambda *_:None,
                            welcome=lambda *_:False,gift_result=lambda *_:None), \
             patch.object(m,"run_menghuo") as visit:
            polling.run_poll(self.d,config,":memory:",Mock())
            polling.run_poll(self.d,dict(config,menghuo_card_day="2026-12-25"),":memory:",Mock())
            visit.assert_not_called()
            config["menghuo_card_day"] = self.d.day
            polling.run_poll(self.d,config,":memory:",Mock())
            polling.run_poll(self.d,dict(config,items=[]),":memory:",Mock())
            visit.assert_called_once_with(self.d)

    def test_expired_and_unknown_countdown(self):
        self.d.last[604:666,150:328]=(240,140,35)
        reader = self.d.reader
        reader.read.return_value = "134/1"
        for t in ("活动剩余00:00:00","活动剩余","活动剩余00:66:20"):
            reader.labels.return_value = [(t,77,456),("召唤孟获",238,620)]
            self.assertIsNone(m.sheet(reader,self.d.last))

    def test_queue_and_stamina_rejections(self):
        for source,reason in (("queue_offer_close","队列不足"),("_shortage","体力不足")):
            with patch.object(m,"queue_offer_close",return_value=None), \
                 patch.object(m,source,return_value=(422,256)):
                self.assertIn(reason,m.rejection(self.d.reader,self.d.last)[0])

    def test_no_action_when_disabled(self):
        with rule_session(replace(current_rules(),menghuo_poll=False)), patch.object(m,"search") as scan:
            m.run_menghuo(self.d)
            scan.assert_not_called()

