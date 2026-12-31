import unittest
from queue import Queue
from unittest.mock import Mock

from game_packs.sgbh.policies.gameplay import current_rules
from game_packs.sgbh.execution.round_audit import RoundEvents, verdict


class AuditTests(unittest.TestCase):
    def test_submission_does_not_prove_bandit_victory(self):
        for line in ("流寇 · 已出征，等待队伍返回后核实任务进度",
                     "流寇 · 已提交出征，后续按当前任务进度和空闲队列继续"):
            self.assertEqual(verdict([line])[0], "已尝试，未确认")
        self.assertEqual(verdict(["流寇 · 已出征，结果不明"])[0], "待核实")

    def test_incidental_handshake_is_not_a_hero_action(self):
        sink = RoundEvents(Queue())
        with sink.capture("普通",[("每日任务",("每日必做",))],current_rules()) as report:
            sink.put(("每日任务","执行中"))
            sink.put("本轮目标 · 武将 · 核对任务行")
            sink.put("支线任务 · 将1名武将提升至70级 0/1")
            sink.put("同盟互助 · 点击一次绿色握手")
            sink.put("升级 · 培养顺序 未启用，保留资源")
        state,reason = next((s,r) for g,n,s,r in report.rows() if n=="武将")
        self.assertEqual(state,"未尝试")
        self.assertIn(("每日任务", "武将", "not_run", reason), list(report.outcomes()))
        self.assertNotIn("握手",reason)
        self.assertIn("保留资源",reason)

    def test_construction_start_needs_confirmation(self):
        self.assertEqual(verdict(["建造 · 已确认民居己升级中"])[0],"有成功记录")
        self.assertNotEqual(verdict(["建造 · 未确认开工，保留待核实记录，不重复提交"])[0],"有成功记录")

    def test_daily_guided_tasks_have_separate_outcomes(self):
        sink = RoundEvents(Queue())
        with sink.capture("普通",[("每日任务",("每日必做",))],current_rules()) as report:
            sink.put(("每日任务","执行中"))
            sink.put("本轮目标 · 升星 · 核对任务行")
            sink.put("支线任务 · 培养1个武将至4星 0/1")
            sink.put("升星 · 可兑19，材料不足以补齐本格，关闭")
            sink.put("未执行 · 武将 · 未找到同行前往按钮")
            sink.put("流寇 · 已提交出征，待核实")
        rows = {n:s for g,n,s,_ in report.rows() if g=="每日任务"}
        self.assertEqual(rows["升星"],"条件不满足")
        self.assertEqual(rows["武将"],"未尝试")
        self.assertEqual(rows["流寇"],"待核实")

    def test_alliance_boarding_evidence(self):
        for reason,state in [("已核实上车","有成功记录"),("已在车上，取消换车","仅检查"),
                             ("暂无完整可见的马车加号，跳过","条件不满足"),
                             ("已点赠礼，结果待核实","待核实")]:
            self.assertEqual(verdict(["同盟商队上车 · "+reason])[0],state)


    def test_exhausted_attempts_do_not_hide_confirmed_results(self):
        end = "演武场 · 剩余 0 次，今日免费切磋已用完"
        win = "演武场 · 已确认本场结算（胜利），点击空白处退出"
        self.assertEqual(verdict([end])[0],"条件不满足")
        self.assertEqual(verdict([win,end])[0],"有成功记录")
        for result in ("失败","胜负未读清"):
            self.assertEqual(verdict([win.replace("胜利",result),end])[0],"尝试失败")
        self.assertEqual(verdict([win,"演武场 · 未确认结果",end])[0],"有成功也有异常")
        self.assertEqual(verdict(["盟友宝藏帮助 · 已核实","盟友宝藏 · 剩余 2 次，本轮无可操作条目"])[0],"有成功记录")
        self.assertEqual(verdict(["个人宝藏领取 · 已核实"])[0],"有成功记录")
        end = ["个人宝藏领取 · 已核实","个人宝藏 · 次数已用完"]
        self.assertEqual(verdict(end)[0],"有成功记录")
        self.assertEqual(verdict(end+["个人宝藏 · 未确认派遣"])[0],"有成功也有异常")
    def test_report_scan_without_matching_first_goal_is_not_a_failure(self):
        sink = RoundEvents(Queue())
        with sink.capture("普通",[("任务奏报",())],current_rules()) as report:
            sink.put(("任务奏报","执行中"))
            sink.put("未匹配可执行的首项，继续扫描任务")
            sink.put("演武场 · 对手战力未读全，不刷新")
            sink.put("本轮主线检查结束，未识别到流寇任务")
        rows = {n:s for g,n,s,_ in report.rows() if g=="任务奏报"}
        self.assertNotIn("组内异常",rows)
        self.assertEqual(rows["流寇"],"仅检查")
        self.assertEqual(len(report.raw),3)

    def test_new_day_interrupts_poll_without_hiding_pending_results(self):
        from game_packs.sgbh.tasks.daily.daily import NewDay
        sink = RoundEvents(Queue())
        with self.assertRaises(NewDay), sink.capture("轮询",(),current_rules(),
                poll={"items":["七擒孟获"],"alliance":False}) as report:
            sink.put(("轮询任务","执行中"))
            sink.put("本轮目标 · 七擒孟获 · 检查世界搜索活动")
            sink.put("孟获 · 召唤待核实")
            raise NewDay("已跨天，需要重新核对每日任务")
        rows = {n:(s,m) for _,n,s,m in report.rows()}
        self.assertEqual(rows["七擒孟获"][0],"跨天中断")
        self.assertIn("召唤待核实",rows["七擒孟获"][1])

    def test_beacon_verified_debits_survive_later_mission_failure(self):
        from game_packs.sgbh.execution.round_audit import Round
        report = Round("普通",[("烽火台",())],current_rules())
        report.enter("烽火台")
        for before in range(222,177,-5):
            report.record("烽火台 · 体力图标和白色数字已确认，点击绿色协助盟友")
            report.record("烽火台 · 点击地图左侧入口")
            report.record(f"烽火台 · 体力 {before} → {before-5}，按扣费核对协助 1 项")
            report.record("烽火台 · 已领取绿勾奖励，本轮累计 1 项")
        report.record("烽火台 · 讨平山贼 未核实目标")
        results = {n:(s,m) for _,n,s,m in report.rows()}
        self.assertEqual(results["协助"][0],"有成功记录")
        self.assertIn("9 项",results["协助"][1])
        self.assertIn("45 点",results["协助"][1])
        self.assertEqual(results["讨平山贼"][0],"尝试失败")
        self.assertEqual(results["领奖"][0],"有成功记录")

    def test_assist_clicks_alone_and_inconsistent_debits_are_not_success(self):
        ok = "烽火台 · 体力 30 → 20，按扣费核对协助 2 项"
        self.assertEqual(verdict([ok])[0],"有成功记录")
        for line in ("已点击协助 2 次","已提交一键协助",ok.replace("2 项","1 项"),
                     ok.replace("30","10"),ok.replace("2 项","0 项")):
            self.assertNotEqual(verdict([line])[0],"有成功记录")
        unclear = "烽火台 · 协助扣费未核实，不重复协助"
        self.assertEqual(verdict([ok,unclear])[0],"有成功也有异常")

    def test_zero_without_claim_or_assist_is_explained(self):
        sink = RoundEvents(Queue())
        with sink.capture("普通",[("烽火台",())],current_rules()) as report:
            sink.put(("烽火台","执行中"))
            sink.put("烽火台 · 本轮领取 0 项，已点击协助 0 次，军情提交 0 项，跳过 2 项")
        reasons = {n:m for _,n,_,m in report.rows()}
        self.assertIn("绿勾",reasons["领奖"])
        self.assertIn("协助",reasons["协助"])

    def test_empty_beacon_and_passive_observation(self):
        sink = RoundEvents(Queue())
        with sink.capture("普通",[("烽火台",())],current_rules()) as report:
            sink.put(("烽火台","执行中"))
            sink.put("建筑待核实 · 厨房")
            sink.put("烽火台 · 当前任务已清空，等待下次刷新")
            sink.put("烽火台 · 本轮领取 0 项，已点击协助 0 次，军情提交 0 项，跳过 0 项")
        rows = {n:s for g,n,s,_ in report.rows() if g=="烽火台"}
        self.assertNotIn("组内异常",rows)
        self.assertEqual(rows["领奖"],"条件不满足")
        self.assertEqual(rows["特等采集"],"条件不满足")

    def test_scan_interrupted_before_recruitment(self):
        sink = RoundEvents(Queue())
        poll = {"items":["免费招募"],"alliance":False}
        with self.assertRaises(InterruptedError), sink.capture("轮询",(),current_rules(),poll=poll) as report:
            sink.put(("轮询任务","执行中"))
            sink.put("本轮目标 · 免费招募")
            sink.put("日常任务 · 逐页检查已启用的任务，核实同行前往后执行")
            note = "扫描明细 · 日常任务第4屏 · 完成3次普通招募 1/3 · 待核对同行前往"
            sink.put(note)
            self.assertEqual(report.raw[-1][-1], note)
            sink.put("日常任务 · 已检查第4屏，继续下滑")
            raise InterruptedError
        self.assertIn(("轮询任务","免费招募","未尝试","用户停止，检查中断，尚未执行招募"),list(report.rows()))

    def test_poll_scan_does_not_leak_gathering_into_donation(self):
        sink = RoundEvents(Queue())
        poll = {"items":["捐助同盟科技","免费招募"],"alliance":True}
        with sink.capture("轮询",(),current_rules(),poll=poll) as report:
            sink.put(("轮询任务","执行中"))
            sink.put("同盟科技 · 次数未读清，未捐助")
            sink.put("本轮目标 · 免费招募")
            sink.put("采集 · 采集铁 已显示完成，跳过")
            sink.put("日常任务 · 未发现其他可核实的已选任务前往行")
            sink.put("本轮待派遣 [] 采集上限 0")
        rows = {n:(s,m) for _,n,s,m in report.rows()}
        self.assertEqual(rows["捐助同盟科技"],("尝试失败","同盟科技 · 次数未读清，未捐助"))
        self.assertIn("前往行",rows["免费招募"][1])
        self.assertNotIn("组内异常",rows)

    def test_successful_trade_exhaustion_is_not_an_anomaly(self):
        sent = "我的商队 · 精英马车已发车，剩余贸易次数 0"
        end = "商队 · 今日贸易次数已用完"
        self.assertEqual(verdict([sent,end])[0],"有成功记录")
        self.assertEqual(verdict([sent,"我的商队 · 未确认品质",end])[0],"有成功也有异常")

    def test_campaign_policy_stop_is_not_a_failed_claim(self):
        from game_packs.sgbh.tasks.events.poll_campaign import battle_start
        for gap in (199999,200000,239000):
            lines = ["讨伐 · 已领取挂机宝箱"]
            start = battle_start(("40-1",2625000,2625000+gap,(334,806)),None,current_rules(),lines.append)
            self.assertEqual(bool(start),gap<=200000)
            state, reason = verdict(lines)
            self.assertEqual(state,"有成功记录")
            if not start:
                self.assertIn(str(gap),reason)

    def test_campaign_after_loss_chest_is_success_and_block_is_condition(self):
        stop = "讨伐 · 上次战败后未确认武将培养提升，本次仅检查宝箱"
        self.assertEqual(verdict([stop])[0],"条件不满足")
        self.assertEqual(verdict(["讨伐 · 已领取挂机宝箱",stop])[0],"有成功记录")

    def test_two_independent_rounds_and_interruption(self):
        sink = RoundEvents(Queue())
        save = Mock()
        plan = [("商队", ("他人商队","我的商队")), ("寻宝", ("个人宝藏",))]
        with sink.capture("第一轮",plan,current_rules(),save):
            sink.put(("商队","执行中"))
            sink.put("商队 · 今日抢夺次数已用完")
            sink.put("商队 · 发车结果未确认，保留记录不重复提交")
            sink.put(("商队","已检查"))
            sink.put(("寻宝","执行中"))
            sink.put("个人宝藏 · 剩余 5 次，本轮无可操作条目")
        first = {n:s for _,n,s,_ in save.call_args.args[1]}
        self.assertEqual(first["他人商队"],"条件不满足")
        self.assertEqual(first["我的商队"],"待核实")
        self.assertEqual(first["同盟商队"],"未尝试")
        self.assertEqual(first["个人宝藏"],"条件不满足")
        with self.assertRaises(InterruptedError), sink.capture("第二轮",plan,current_rules(),save):
            sink.put(("商队","执行中"))
            raise InterruptedError()
        self.assertEqual(save.call_count,2)
        self.assertIn(("寻宝","个人宝藏","未尝试","用户停止"),save.call_args.args[1])
        self.assertNotIn("已用完",str(save.call_args.args[1]))
        self.assertIsNone(sink.active)

    def test_failure_attribution_and_zero_assists(self):
        events = RoundEvents(Queue())
        plan = [("任务奏报",()),("烽火台",())]
        with events.capture("普通",plan,current_rules()) as r:
            events.put(("任务奏报","执行中"))
            events.put("本轮目标 · 建筑 · 主线前往")
            events.put("主线首项 · 煤矿等级达到21级20/21")
            events.put("重新前往仍未成功，跳过本项，继续其他任务")
            events.put("建筑待核实 · 厨房")
            events.put("日常任务 · 点击领取已完成任务奖励 · 武将升级")
            events.put("未执行 · 武器 · 培养偏好已禁用装备材料")
            events.put(("烽火台","执行中"))
            events.put("烽火台 · 特等农舍 配兵未核实，暂不派兵")
            events.put("烽火台 · 本轮领取 2 项，已点击协助 0 次，军情提交 0 项，跳过 2 项")
        rows = {(g,n):(s,m) for g,n,s,m in r.rows()}
        state, msg = rows["任务奏报","建筑"]
        self.assertEqual(state,"尝试失败")
        self.assertIn("煤矿",msg)
        self.assertEqual(rows["任务奏报","领奖"][0],"已尝试，未确认")
        self.assertEqual(rows["任务奏报","武器"][0],"未尝试")
        self.assertEqual(rows["烽火台","领奖"][0],"有成功记录")
        self.assertEqual(rows["烽火台","协助"][0],"未尝试")
        self.assertEqual(rows["烽火台","特等采集"][0],"尝试失败")

    def test_all_reasons_survive_mixed_results_and_cleanup(self):
        sink = RoundEvents(Queue())
        with sink.capture("记录", [("烽火台",()),("商队",("我的商队",))],current_rules()) as report:
            sink.put(("烽火台","执行中"))
            sink.put("烽火台 · 特等煤矿 已完成")
            sink.put("烽火台 · 特等铁矿 配兵前出征队列已满，无法出征")
            sink.put("烽火台 · 特等农舍 未核实负重")
            sink.put("烽火台 · 特等伐木场 采集结果待核实，复查绿勾")
            sink.put("烽火台 · 点击地图左侧入口")
            sink.put(("商队","执行中"))
            sink.put("我的商队 · 发车未确认")
            sink.put("我的商队 · 次数不足")
        rows = {(g,n):(s,m) for g,n,s,m in report.rows()}
        state,reason = rows["烽火台","特等采集"]
        self.assertEqual(state,"有成功也有异常")
        for word in ("已完成","队列已满","未核实负重","待核实"):
            self.assertIn(word,reason)
        self.assertIn("次数不足",rows["商队","我的商队"][1])
        self.assertIn("发车未确认",rows["商队","我的商队"][1])

    def test_unreadable_queue_is_not_full_and_poll_reasons_are_kept(self):
        self.assertEqual(verdict(["采集 · 队列未读清"])[0],"尝试失败")
        self.assertEqual(verdict(["采集 · 出征队列不足"])[0],"条件不满足")
        sink = RoundEvents(Queue())
        with sink.capture("轮询",(),current_rules(),poll={"items":["空闲建造"],"alliance":False}) as report:
            sink.put(("轮询任务","执行中"))
            sink.put("轮询任务 · 空闲建造 · 材料不足")
        self.assertIn(("轮询任务","空闲建造","条件不满足","轮询任务 · 空闲建造 · 材料不足"),list(report.rows()))

    def test_log_only_and_unwritable_desktop(self):
        sink = RoundEvents(Queue())
        with sink.capture("轮询",(),current_rules(),Mock(side_effect=PermissionError("拒绝")),
                          {"items":["领兵续训"],"alliance":False}):
            sink.put(("轮询任务","执行中"))
            sink.put("训兵 · 弓兵营未核实最高可训等级")
        self.assertIn("拒绝",sink.events.queue[-1])
        self.assertTrue(any("领兵续训 · 尝试失败" in str(line) for line in sink.events.queue))
        self.assertEqual(verdict(["演武场 · 未显示已完成，进入核实免费次数"])[0],"已尝试，未确认")
        self.assertEqual(verdict(["同盟科技 · 已捐助 木材 1150 剩余 0/20"])[0],"有成功记录")
