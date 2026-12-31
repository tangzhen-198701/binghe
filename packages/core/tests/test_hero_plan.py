import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from game_packs.sgbh.tasks.hero import hero_walk as walk
from game_packs.sgbh.tasks.hero.hero_plan import Turn, empty, read_plan, save_plan, validate, write
from game_packs.sgbh.tasks.report.quest import ReportRetry
from game_packs.sgbh.tasks.hero.star_upgrade import Dialog


class HeroPlanTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)/"A"
        self.rows=[dict(id="q",name="小乔",tier="史诗"),dict(id="d",name="貂蝉",tier="传奇")]
        write(self.folder/"heroes.json",dict(heroes=self.rows))
        self.plan=dict(empty(),star=["d","q"],level=["q"],exchange=["q"])
        self.log=Mock()
        self.task=Mock()
        self.task.policy.guided_star_exchange=True
        self.daily=Mock()
        self.daily.has_pending.return_value=False
        self.frame=np.zeros((846,476,3),np.uint8)
        self.current=(self.frame,(55,(17,(383,522)),None))

    def test_transient_windows_lock_retries_only_atomic_replace(self):
        original = Path.replace
        attempts = []
        def locked_once(src,dest):
            attempts.append(src)
            if len(attempts)==1:
                raise PermissionError("locked")
            return original(src,dest)
        with patch.object(Path,"replace",locked_once):
            saved = save_plan(self.folder,self.plan)
        self.assertEqual(attempts,[attempts[0]]*2)
        self.assertEqual(read_plan(self.folder),saved)
        self.assertEqual(saved["version"],1)
        with patch.object(Path,"replace",side_effect=PermissionError("locked")), \
             patch("time.sleep"), self.assertRaises(PermissionError):
            save_plan(self.folder,saved)
        self.assertEqual(read_plan(self.folder),saved)
        self.assertEqual({p.name for p in self.folder.iterdir()},{"heroes.json","hero-plan.json"})

    def test_retry_respects_newer_plan(self):
        newer = dict(empty(),version=1)
        path = self.folder/"hero-plan.json"
        def other_save(_):
            path.write_text(json.dumps(newer),encoding="utf-8")
        with patch.object(Path,"replace",side_effect=PermissionError("locked")) as replace, \
             patch("game_packs.sgbh.tasks.hero.hero_plan.time.sleep",side_effect=other_save), self.assertRaisesRegex(ValueError,"方案已变化"):
            save_plan(self.folder,self.plan)
        replace.assert_called_once()
        self.assertEqual(read_plan(self.folder),newer)

    def test_old_account_upgrade_and_equipment_validation(self):
        old = dict(self.plan, version=3)
        for key in ("enhance","forge","wait_enhance","wait_forge"):
            del old[key]
        write(self.folder/"hero-plan.json",old)
        loaded = read_plan(self.folder)
        self.assertEqual(loaded,dict(self.plan,version=3))
        for bad in (dict(enhance=["q","q"]), dict(forge="q"), dict(wait_enhance=1), dict(wait_forge=None)):
            with self.assertRaises(ValueError):
                validate(dict(loaded,**bad))
        saved = save_plan(self.folder,dict(loaded,enhance=["q","d"],forge=["d","q"]))
        turn = Turn(self.folder,self.log)
        save_plan(self.folder,dict(saved,forge=["q"]))
        self.assertEqual(turn.candidates("enhance"),self.rows)
        self.assertEqual(turn.candidates("forge"),self.rows[::-1])
        self.assertEqual(Turn(self.folder,self.log).candidates("forge"),self.rows[:1])

    def test_turn_snapshot_isolated_and_single_use(self):
        self.assertFalse(Turn(self.folder,self.log).candidates("level"))
        first=save_plan(self.folder,self.plan)
        turn=Turn(self.folder,self.log)
        save_plan(self.folder,dict(first,star=["q","d"]))
        self.assertEqual(turn.candidates("star"),self.rows[::-1])
        self.assertEqual(turn.candidates("star"),[])
        self.assertEqual(turn.candidates("level"),self.rows[:1])
        self.assertEqual(Turn(self.folder,self.log).candidates("star"),self.rows)
        self.assertEqual(read_plan(self.folder.parent/"B"),empty())
        with self.assertRaises(ValueError):
            save_plan(self.folder,first)

    def test_invalid_plan_and_lost_identity_block_spending(self):
        for bad in (dict(level=["q","q"]),dict(levels={"q":True}),dict(stars={"q":6}),
                    dict(exchange=["x"]),dict(wait_star=1),dict(reserve={"传奇":0})):
            with self.assertRaises(ValueError):
                validate(dict(self.plan,**bad))
        save_plan(self.folder,dict(self.plan,star=["missing","q"]))
        turn=Turn(self.folder,self.log)
        self.assertFalse(turn.candidates("star"))
        self.assertTrue(turn.blocked)
        self.assertFalse(turn.candidates("level"))

    def test_wait_skip_and_one_success_do_not_reorder(self):
        for wait,reason,count in [(True,"不足",1),(False,"不足",2),(True,None,2)]:
            turn=Turn(self.folder,self.log)
            turn.plan=dict(self.plan,version=1,wait_star=wait)
            with patch.object(walk,"active",return_value=turn), patch.object(walk,"roster"), \
                    patch.object(walk,"first",return_value=self.current), \
                    patch.object(walk,"seek",return_value=self.current),patch.object(walk,"power_of"), \
                    patch.object(turn,"update"),patch.object(walk,"star_once",return_value=(self.current,reason)) as attempt:
                walk.cultivate(self.task,self.daily,"star",4)
                self.assertEqual([c.args[3]["name"] for c in attempt.call_args_list],["貂蝉","小乔"][:count])

    def test_stage_goal_honors_whole_star_cap_and_partial_progress(self):
        for cells,cap,expected in [(20,4,0),(20,5,1),(21,None,1),(22,None,0)]:
            turn=Turn(self.folder,self.log)
            turn.plan=dict(self.plan,version=1,star=["d"],stars={"d":cap} if cap else {})
            current=(self.frame,(55,(cells,(383,522)),None))
            with patch.object(walk,"active",return_value=turn),patch.object(walk,"roster"), \
                 patch.object(walk,"first"),patch.object(walk,"seek",return_value=current), \
                 patch.object(walk,"power_of"),patch.object(turn,"update"), \
                 patch.object(walk,"star_once",return_value=(current,None)) as attempt:
                walk.cultivate(self.task,self.daily,"star",4,stage=2)
                self.assertEqual(attempt.call_count,expected)

    def test_badges_ignore_position_and_reject_ambiguity(self):
        rng=np.random.default_rng(10)
        for row in self.rows:
            self.frame[139:231,37:70]=rng.integers(0,256,(92,33,3),dtype=np.uint8)
            row["badge"]=walk.encode(self.frame[139:231,37:70])
        self.assertIs(walk.identify(self.frame,self.rows),self.rows[1])
        with self.assertRaises(ReportRetry):
            walk.identify(self.frame,[self.rows[1]]*2)

    def test_exact_personal_and_unapproved_shortage_never_spend(self):
        turn=Turn(self.folder,self.log)
        turn.plan=self.plan
        for pair in ((7,120),(45,45)):
            state=Dialog((441,184),17,pair,(236,685))
            with patch.object(walk,"open_star",return_value=state),patch.object(walk,"inventory",return_value=7), \
                    patch.object(walk.star,"close_dialog"),patch.object(walk,"detail"), \
                    patch.object(walk.guide,"exchange") as exchange,patch.object(walk.star,"submit") as submit:
                _,reason=walk.star_once(self.task,self.daily,turn,self.rows[1],self.current)
                self.assertTrue(reason)
                exchange.assert_not_called()
                submit.assert_not_called()

    def test_xiaoqiao_reserve_and_unknown_result(self):
        turn=Turn(self.folder,self.log)
        turn.plan=self.plan
        state=Dialog((441,184),17,(16,45),None)
        fresh=Dialog((441,184),17,(45,45),(236,685))
        with patch.object(walk,"open_star",return_value=state),patch.object(walk,"inventory",return_value=29), \
                patch.object(walk,"rarity",return_value="史诗"),patch.object(walk,"modal_matches",return_value=True), \
                patch.object(walk.star,"dialog",return_value=state),patch.object(walk.star,"close_dialog"), \
                patch.object(walk,"detail"),patch.object(walk.guide,"exchange",return_value=fresh) as exchange, \
                patch.object(walk.star,"submit",return_value=False) as submit:
            turn.plan["reserve"]["史诗"]=1
            self.assertTrue(walk.star_once(self.task,self.daily,turn,self.rows[0],self.current)[1])
            exchange.assert_not_called()
            turn.plan["reserve"]["史诗"]=0
            with self.assertRaises(ReportRetry):
                walk.star_once(self.task,self.daily,turn,self.rows[0],self.current)
            exchange.assert_called_once()
            self.assertEqual(submit.call_args.args[-1],fresh)
            submit.assert_called_once()

    def test_xiaoqiao_shortcut_must_still_confirm_quantity(self):
        task=self.task
        task.use_exchange_choice=True
        task.star_tier="史诗"
        task.reader.labels.return_value=[("兑换29个，提升1阶",234,523)]
        state=Dialog((441,170),17,(16,45),None)
        full=Dialog(state.close,17,(45,45),(238,692))
        route=((440,100),(390,460))
        guide=walk.guide
        with patch.object(guide,"number",return_value=(29,)),patch.object(guide,"blue",return_value=True), \
                patch.object(guide,"universal_type",return_value="史诗"),patch.object(guide,"more",return_value=route), \
                patch.object(guide,"dialog",side_effect=[state,state,full]), \
                patch.object(guide,"quantity",side_effect=[(0,280),(29,280),(29,280)]) as selected:
            self.assertEqual(guide.exchange(task,self.daily,"小乔",state),full)
            self.assertEqual(selected.call_count,3)
            self.assertEqual([call.args[0] for call in task.click.call_args_list],
                             [(396,600),route[1],(162,523),(238,614),route[0]])
            self.daily.browser.request.assert_not_called()
            self.daily.confirm.assert_called_once()

    def test_red_fraction_recovery_is_shortage_only_and_requires_full_page_vote(self):
        self.frame[600:611,210:215]=(0,0,255)
        reader=self.task.reader
        with patch.object(walk.star,"header",return_value=(441,180)):
            for crop,label,expected in [("7/120","7/120",(7,120)),("7/120","7/20",None),
                                        ("7/120","",None),("121/120","121/120",None)]:
                reader.read.side_effect=lambda image,box,*args:crop if box==(203,597,70,29) else "7n20"
                reader.labels.return_value=[(label,238,611)]
                state=walk.star.dialog(reader,self.frame)
                self.assertEqual(state.shards,expected)
                self.assertIsNone(state.button)

    def test_scan_stops_before_two_dim_cards_only_after_verifying_grid(self):
        from game_packs.sgbh.tasks.hero.hero_roster import Card
        cards = [Card((64,147),"史诗","吴","弓兵"),Card((180,147),"传奇","群","骑兵")]
        self.frame[70:200,:230] = 230
        self.frame[70:200,242:465:2] = 145
        self.assertTrue(walk.visible_end(self.frame,cards))
        self.assertFalse(walk.visible_end(self.frame,cards[1:]))
        turn = Mock(roster={"heroes":[]})
        task = self.task
        task.frame.return_value = task.last_image = self.frame
        right = (455,431)
        current = (self.frame,(59,(17,None),right))
        with patch.object(walk,"roster",return_value=cards), patch.object(walk.heroes,"is_roster",return_value=True), \
                patch.object(walk.heroes,"owned_cards",return_value=cards),patch.object(walk,"first",return_value=current), \
                patch.object(walk,"identify",return_value=None),patch.object(walk,"detail",return_value=current), \
                patch.object(walk,"info_row",side_effect=self.rows),patch.object(walk,"icon",return_value=(64,805)), \
                patch.object(walk,"leave_roster"),patch.object(walk,"write") as save:
            walk.scan(task,turn)
            self.assertEqual([call.args[0] for call in task.click.call_args_list],[right,(64,805)])
            save.assert_called_once()
        self.frame[70:200,255:340] = 225
        self.assertFalse(walk.visible_end(self.frame,cards))
        self.frame[70:200,242:] = 0
        self.assertFalse(walk.visible_end(self.frame,cards))

    def test_recruit_preview_is_never_a_cultivation_target(self):
        reader=self.task.reader
        with patch.object(walk,"icon",return_value=(65,804)),patch.object(walk.guide,"blue",return_value=True):
            reader.labels.return_value=[("招募",238,710),("0/10",239,642)]
            self.assertTrue(walk.recruit_preview(reader,self.frame))
            reader.labels.return_value=[("招募",238,710)]
            self.assertFalse(walk.recruit_preview(reader,self.frame))

    def test_whole_star_requires_both_labels_and_verifies_actual_progress(self):
        reader=self.task.reader
        labels=[("升星成功",238,209),("点击继续",238,803)]
        for invalid in (labels[:1],labels[1:],labels+[("购买",120,500)]):
            reader.labels.return_value=invalid
            self.assertIsNone(walk.star.success_continue(reader,self.frame))
        state=Dialog((441,184),19,(120,120),(238,705))
        reader.labels.return_value=labels
        self.task.stop.is_set.return_value=self.task.stop.wait.return_value=False
        self.task.frame.return_value=self.frame
        with patch.object(walk.star,"dialog",side_effect=[state,state]), \
                patch.object(walk.star,"header",return_value=state.close), \
                patch.object(walk.star,"same_detail",return_value=True), \
                patch.object(walk.star,"detail",side_effect=[None,(20,(383,522)),(20,(383,522))]), \
                patch.object(walk,"modal_matches",return_value=True),patch("game_packs.sgbh.tasks.events.poll_campaign.campaign_state"):
            self.assertTrue(walk.star.submit(self.task,self.daily,"潘凤",state,original=self.frame))
        self.assertEqual([c.args[0] for c in self.task.click.call_args_list],
                         [state.button,(238,803),state.close])
        self.daily.confirm.assert_called_once()

    def test_known_hero_templates_do_not_alias(self):
        for name in "貂蝉 赵云 郭嘉 孙尚香 蔡文姬 关银屏 程普 祝融 小乔 华雄 潘凤 诸葛瑾 马谡 杨修".split():
            self.frame[145:231,37:70]=walk.game_sample("hero_badge_"+name)
            self.assertEqual(walk.name_from(self.task.reader,self.frame),name)

    def test_managed_task_entry_never_falls_back_to_first_card(self):
        turn=Turn(self.folder,self.log)
        with patch("game_packs.sgbh.tasks.hero.hero_plan.active",return_value=turn),patch.object(walk,"active",return_value=turn):
            walk.MainTask.hero(self.task,1,70)
            walk.guide.promote(self.task,self.daily,4)
            self.task.click.assert_not_called()
            self.task.select_card.assert_not_called()
            self.daily.record.assert_not_called()

    def test_unknown_identity_blocks_later_candidates(self):
        turn=Turn(self.folder,self.log)
        turn.plan=dict(self.plan,version=1,wait_star=False)
        with patch.object(walk,"active",return_value=turn),patch.object(walk,"roster"), \
                patch.object(walk,"first",return_value=self.current), \
                patch.object(walk,"seek",side_effect=ReportRetry("未识别")) as locate:
            with self.assertRaises(ReportRetry):
                walk.cultivate(self.task,self.daily,"star",4)
            locate.assert_called_once()
            self.assertTrue(turn.blocked)
            self.assertFalse(turn.candidates("level"))
            self.task.click.assert_not_called()

