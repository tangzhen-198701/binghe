"""Per-round evidence from the executing worker. No file output in this module."""
from contextlib import contextmanager
from datetime import datetime
import re

from game_packs.sgbh.policies.gameplay import daily_selection, ALLIANCE_OPTIONS, QUEUE_OPTIONS, MARCH_POLL, CAMPAIGN_POLL, RECRUIT_POLL, MENGHUO_POLL, HEAL_POLL, MAIL_POLL, NOBILITY_POLL, WORK_POLL, TASK_OPTIONS, BEACON_MISSIONS
from game_packs.sgbh.execution.errors import NewDay
from scheduler.task_result import outcome_code


def inventory(plan, policy, poll=None):
    """Include disabled options so missing evidence isn't confused with a disabled rule."""
    if poll is not None:
        items = poll["items"]
        switches = {"领兵续训": policy.train_troops, "捐助同盟科技": policy.alliance_donation_limit,
                    WORK_POLL: policy.resident_work,
                    "居民献礼": policy.home_gift, "支援同盟互助": policy.home_help,
                    HEAL_POLL: policy.free_healing, MAIL_POLL: policy.mail_claim, NOBILITY_POLL: policy.nobility_claim, MENGHUO_POLL: policy.menghuo_poll, MARCH_POLL: policy.march_gift, RECRUIT_POLL: "招募" in policy.main_objectives}
        if "居民献礼" in items:
            yield "轮询任务", "居民事件", "" if "居民事件" in policy.main_objectives else "玩法规则未启用"
        for name in (*ALLIANCE_OPTIONS, *QUEUE_OPTIONS, MARCH_POLL, RECRUIT_POLL, MENGHUO_POLL, NOBILITY_POLL, *policy.poll_finish_order):
            reason = ""
            if name in ALLIANCE_OPTIONS and not poll.get("alliance"):
                reason = "同盟任务未勾选"
            elif name == "自动同盟战争" and name not in items:
                name = "停止自动集结"
            elif name == MENGHUO_POLL and poll.get("menghuo_missing"):
                reason = "每日必做未确认当天活动卡片，未加入轮询"
            elif name not in items:
                reason = "未勾选"
            elif not switches.get(name, True):
                reason = "玩法开关关闭或上限为零"
            yield "轮询任务", name, reason
        return
    selected = dict(plan)
    for group, items in plan:
        if group == "任务奏报":
            for name in ("领奖", "流寇", "讨伐", "武将", "建筑", "演武场", "武器", "采集", "科研", "招募", "同盟捐助", "升星", "训练", "居民事件"):
                reason = "" if name in ("领奖", "流寇", *policy.main_objectives) else "奏报规则未启用"
                if name == "同盟捐助" and not policy.alliance_donation_limit:
                    reason = "捐助上限为零"
                if name == "训练" and not policy.train_troops:
                    reason = "训兵已关闭"
                yield group, name, reason
        elif group == "烽火台":
            for name in ("领奖", "协助", *BEACON_MISSIONS):
                yield group, name, "" if name in ("领奖", "协助", *policy.beacon_missions) else "军情规则未启用"
        elif group == "每日任务":
            if daily_selection(items) and policy.daily_follow_tasks:
                for name in ("武将","升星","讨伐","流寇","训练","建筑","居民事件"):
                    reason = "" if name == "流寇" or name in policy.main_objectives else "任务规则未启用"
                    if name == "训练" and not policy.train_troops:
                        reason = "训兵已关闭"
                    yield group, name, reason
            for name, enabled in (("演武场", True), ("群雄讨董", policy.dongzhuo),
                                  ("七擒孟获", policy.menghuo), ("采集", policy.gather_limit),
                                  ("同盟捐助",policy.daily_follow_tasks and policy.alliance_donation_limit and "同盟捐助" in policy.main_objectives),
                                  ("招募",policy.daily_follow_tasks and "招募" in policy.main_objectives),
                                  ("科研",policy.daily_follow_tasks and policy.daily_research and "科研" in policy.main_objectives)):
                key = {"招募":"免费招募", "采集":"资源采集", "科研":"科研加速"}.get(name, name)
                active = items if name == "演武场" else daily_selection(items)
                yield group, name, (key+"未勾选" if key not in active else
                                    "" if enabled else "玩法开关关闭或上限为零")
        else:
            for name in TASK_OPTIONS[group]:
                yield group, name, "" if name in items else "未勾选"
    for group in TASK_OPTIONS:
        if group not in selected:
            yield group, "整组", "未勾选"


ALIASES = {
    RECRUIT_POLL: "招募|招贤馆",
    "七擒孟获": "孟获",
    "我的商队": "贸易|发车|到站|免费出发", "他人商队": "抢夺|掠夺", "特等采集": "特等(?:农舍|铁矿|煤矿|伐木场)",
    "招抚流民": "流民", "征伐流寇": "流寇", "讨平山贼": "山贼", "集结营寨": "营寨",
    "训练": "^训兵 ·", "建筑": "建造|建筑详情|主线首项.*等级达到", "招募": "招贤馆", "武器": "装备|锻造", "科研": "个人研究|^研究 ·",
    "同盟捐助": "同盟科技", "升星": "星级", "领奖": "领取.*奖励|领取.*宝箱|绿勾|任务奖励",
    "自动同盟战争": "自动加集结|同盟战争", "停止自动集结": "自动加集结|同盟战争",
    "领取同盟礼物": "同盟礼物|同盟送礼", "捐助同盟科技": "同盟科技", "支援同盟互助": "同盟帮助|同盟互助|握手",
    "空闲建造": "建造|建筑", "领兵续训": "训兵|兵营", "空闲研究": "研究|科研",
    "居民献礼": "黄色礼物|爱心下方", MARCH_POLL: "行军|战利品", CAMPAIGN_POLL: "讨伐",
}
FAIL = re.compile("未返回地图|未读到|无法识别|未通过|未匹配|未检测到|无法定位|失败|未成功|未找到|未定位|未能|未识别|未读清|未确认|无法核|未核实|未连续核实|无法确认|超时|不稳定|未恢复|遮挡|未看清|战败|不匹配|入口不可用|未就绪")
WAIT = re.compile("待确认|待核实|结果不明|未确认减少|不重复提交|等待复查|等待任务更新")
SKIP = re.compile(r"队列不足|行军已满|兵力不足|兵员不足|材料不足|经验不足|余额不足|已用完|次数不足|无可操作|暂无|已满|已显示完成|已达.*上限|资源不足|体力不足|没有空闲|未发现空闲|今日已?有派遣|无合适|本轮待派遣 \[\]|剩余\s*0\s*[/次]|按钮置灰|已置灰|小时内跳过|已在训练|条件不满足")
SUCCESS = re.compile("已核实增加一格|已升至[0-9]+级|已核实上车|已核实全部帮助|已派出|已核实派遣|已领取|已捐助|领取后列表已更新|已完成|已确认开启|已确认停止|已核实.*(?:训练倒计时|正在训练)|已派遣|已出征|已发车|已开工|升级成功|确认扣次|已招募|已升星|已获得")
ACTION = re.compile("点击|前往|提交|派遣|开战|开始战斗|尝试|进入|领取|切磋|训练|捐助|升级|出征|派兵|执行")
IGNORE = re.compile(r"^(?:\[\d+/\d+\]|Windows |macOS Vision |复用游戏网页|重新读取画面|已返回地图|地图 ·|城内地图|每日任务 →|日常任务 · 已检查第|流寇 · (?:正在获取游戏首帧|已获取画面)|烽火台 · 优先领奖|轮询任务 · 本次检查结束)")


def campaign_policy_stop(line):
    return (line.startswith("讨伐 · 对方领先") and any(word in line for word in ("达到限制","超过限制"))
            or line.startswith("讨伐 · 上次战败后未确认武将培养提升"))


def verdict(lines):
    # Keep the decisive line even when later cleanup says “已返回地图”.
    events = []
    count = spent = 0
    for line in lines:
        if line.startswith("跨天中断 · "):
            state = "跨天中断"
        elif debit := re.fullmatch(r"烽火台 · 体力 (\d{1,3}) → (\d{1,3})，按扣费核对协助 ([1-9]\d{0,2}) 项",line):
            from game_packs.sgbh.tasks.beacon.beacon import ASSIST_COST
            before, after, amount = map(int, debit.groups())
            if before - after == ASSIST_COST * amount:
                count += amount
                spent += before - after
                state = "有成功记录"
            else:
                state = "待核实"
        elif line.startswith("本轮目标 · ") and line.count(" · ") == 1:
            state = "仅检查"
        elif line.startswith(("训兵 · 点击", "每日任务 · 已发现流寇目标")) and (
                "等待核实头像或空闲行" in line or "出征前重新核对进度和队列" in line):
            state = "仅检查"
        elif line.startswith(("讨伐 · 已核实胜利结算","同盟科技 · 已核实上次捐助次数","盟友宝藏 · 两次核实帮助次数")):
            state = "有成功记录"
        elif line == "烽火台 · 已复核原位置军情绿勾，解除待确认记录":
            state = "有成功记录"
        elif line == "日常任务 · 未发现其他可核实的已选任务前往行":
            state = "条件不满足"
        elif line.startswith("训练 · 条件不满足，未核实单叠足量"):
            state = "条件不满足"
        elif line.startswith("日常任务 · 逐页检查"):
            state = "仅检查"
        elif "无法核对，按设置直接开始战斗" in line:
            state = "已尝试，未确认"
        elif line.startswith("未执行 · ") or line in ("升级 · 培养顺序 未启用，保留资源","升星 · 培养顺序 未启用，保留资源"):
            state = "未尝试"
        elif re.fullmatch("建造 · 已确认[一-龥]{2,8}升级中",line):
            state = "有成功记录"
        elif line == "本轮主线检查结束，未识别到流寇任务":
            state = "仅检查"
        elif line.startswith("训兵 · 优先领取") or "未显示已完成" in line or "点击领取已完成" in line or ("未完成" in line and "进入" in line):
            state = "已尝试，未确认"
        elif "未确认获得奖励和点击继续，未重复领取" in line:
            state = "待核实"
        elif line.endswith("未确认能完工，跳过加速") or campaign_policy_stop(line):
            state = "条件不满足"
        elif WAIT.search(line):
            state = "待核实"
        elif line.startswith(("流寇 · 已出征，等待队伍返回后核实任务进度", "流寇 · 已提交出征")):
            state = "已尝试，未确认"
        elif FAIL.search(line):
            state = "尝试失败"
        elif (line.startswith(("演武场 · 已确认本场结算", "个人宝藏 · 派遣已确认，剩余探宝次数"))
              or line in ("个人宝藏领取 · 已核实","盟友宝藏帮助 · 已核实")):
            state = "有成功记录"
        elif line in ("主页 · 已确认宝箱奖励，点击继续", "居民献礼 · 已确认宝箱奖励，点击继续",
                      "行军 · 已确认获得奖励，点击继续"):
            state = "有成功记录"
        elif "已捐助" in line or "已核实掠夺次数" in line or "已核实战斗胜利结算" in line:
            state = "有成功记录"
        elif SKIP.search(line):
            state = "条件不满足"
        elif SUCCESS.search(line):
            state = "有成功记录"
        elif "跳过" in line or "暂缓" in line:
            state = "跳过"
        elif ACTION.search(line):
            state = "已尝试，未确认"
        else:
            state = "仅检查"
        events.append((state, line))
    if count:
        events.append(("有成功记录", f"按扣费核实协助 {count} 项，共消耗体力 {spent} 点"))
    for state in ("跨天中断", "待核实", "尝试失败", "有成功记录", "条件不满足", "未尝试", "跳过", "已尝试，未确认", "仅检查"):
        matches = list(dict.fromkeys(line for label, line in events if label == state))
        if matches:
            # One task can have several attempts. A later success or cleanup
            # must not hide a rejection, failed check or uncertain submission.
            reasons = dict.fromkeys(line for label, line in events
                                    if label in ("跨天中断", "待核实", "尝试失败", "条件不满足", "跳过"))
            if reasons:
                success = next((line for k, line in reversed(events) if k == "有成功记录"), None)
                if success:
                    reasons[success] = None
                    if state != "跨天中断" and not all(
                            campaign_policy_stop(m)
                            or m.endswith("本轮已尝试，跳过重复前往")
                            or m == "演武场 · 剩余 0 次，今日免费切磋已用完"
                            or m == "商队 · 今日贸易次数已用完"
                            or m == "个人宝藏 · 次数已用完"
                            or m == "居民献礼 · 暂无可核实的新礼盒"
                            or m == "居民事件 · 已检查城内，暂无可核实的黄色感叹号"
                            or (m.startswith("信函领取 · ") and m.endswith("按钮置灰，暂无可确认奖励"))
                            or m == NOBILITY_POLL + " · 暂无可核实的绿色使用行，跳过购买和前往"
                            or re.fullmatch(r"他人商队 · (?:史诗|传奇)马车，护卫合计 \d+，我方领先 [+-]?\d+ 级 跳过",m)
                            or (m.startswith("我的商队 · ") and "人数不足，条件不满足" in m)
                            or (m.startswith("盟友宝藏 · 剩余") and "本轮无可操作条目" in m)
                            for m in reasons if m != success):
                        state = "有成功也有异常"
                return state, "；".join(reasons)
            return state, "；".join(matches[-2:])


class Round:
    def __init__(self, title, plan, policy, poll=None):
        self.title, self.start = title, datetime.now()
        self.options = list(inventory(plan, policy, poll))
        self.groups = {}
        self.timeline = []
        self.raw = []
        self.group = self.focus = ""
        self.problem = ""

    def enter(self, group):
        self.group, self.focus = group, ""
        self.groups[group] = "执行中"

    def record(self, message):
        if isinstance(message, tuple):
            name, state = message
            if state == "执行中":
                self.enter(name)
            elif name in self.groups:
                self.groups[name] = state
            return
        if not isinstance(message, str) or not self.group:
            return
        group = self.group
        stamp = datetime.now().strftime("%H:%M:%S")
        self.raw.append((stamp, group, message))
        # Capture retries describe the browser, not the last game action.
        if message.startswith(("重新读取画面 ", "复用游戏网页 · ")) and "等待页面就绪" in message:
            return
        # Observations are part of the exported timeline, never proof of execution.
        if message.startswith("扫描明细 · "):
            return
        if message.startswith("同盟互助 · 点击一次"):
            # The HUD shortcut can fire during an unrelated objective.
            self.timeline.append((stamp, group, "支援同盟互助", message))
            return
        if message == "已请求停止桌面任务和流寇自动模式":
            return
        if group == "任务奏报" and message == "未匹配可执行的首项，继续扫描任务":
            self.focus = ""
            return
        # The recruitment scanner reads the whole daily list, including gathering rows.
        if group == "轮询任务" and message.startswith(("采集 ·", "本轮待派遣 ")):
            return
        if (group == "轮询任务" and self.focus == RECRUIT_POLL
                and message == "日常任务 · 未发现其他可核实的已选任务前往行"):
            self.timeline.append((stamp, group, self.focus, message))
            self.focus = ""
            return
        problem = (FAIL.search(message) or WAIT.search(message) or SKIP.search(message)
                   or "暂缓" in message or "跳过" in message)
        if not problem and (IGNORE.search(message) or
                            (group == "轮询任务" and message.startswith("轮询任务 · ") and "等待" not in message)):
            self.timeline.append((stamp, group, "", message))
            return
        if group == "烽火台" and "本轮领取" in message:
            self.focus = ""
            for name, pattern in (("领奖", r"本轮领取 (\d+) 项"), ("协助", r"已点击协助 (\d+) 次")):
                match = re.search(pattern, message)
                if match:
                    zero = ("未记录绿勾领奖或批量领取成功" if name == "领奖"
                            else "未记录单项协助点击或一键协助提交")
                    text = (f"未执行 · 本轮统计为 0，{zero}" if match[1] == "0" else
                            f"已领取 {match[1]} 项" if name == "领奖" else match[0])
                    self.timeline.append((stamp, group, name, text))
            if "已提交一键协助" in message:
                self.timeline.append((stamp, group, "协助", "已提交一键协助"))
            self.timeline.append((stamp,group,"",message))
            return
        if message.startswith(("建筑待核实 ·", "建筑记录 ·")):
            # Passive city observations stay in the raw log, outside task outcomes.
            return
        if message.startswith(("烽火台 · 点击地图", "烽火台 · 查看未勾选", "寻宝 · 点击藏宝阁",
                               "主页 · 定时检查", "商队 · 本轮结束", "寻宝 · 已返回地图")):
            self.focus = ""
            return
        if message.startswith("未执行 · "):
            self.timeline.append((stamp, group, message.split(" · ")[1], message))
            return
        if message.startswith("本轮目标 · "):
            self.focus = message.split(" · ")[1]
            if group == "轮询任务" and self.focus == "招募":
                self.focus = RECRUIT_POLL
        else:
            names = [name for g, name, reason in self.options if g == group and not reason]
            # Explicit task prefix wins over incidental words in its explanation.
            subject = message.partition(" · ")[0]
            matches = [subject] if subject in names else [n for n in names if n in message]
            if not matches:
                matches = [n for n in names if n in ALIASES and re.search(ALIASES[n], message)]
            if group == "烽火台" and message.startswith("烽火台 · "):
                # The named mission takes priority over words like 绿勾 in its result.
                subject = message.removeprefix("烽火台 · ").split(" ", 1)[0]
                if re.fullmatch(ALIASES["特等采集"], subject):
                    matches = ["特等采集"]
                elif subject in BEACON_MISSIONS:
                    matches = [subject]
            if group in ("任务奏报","每日任务") and "点击领取已完成任务奖励" in message:
                matches = ["领奖"]
            if (group in ("任务奏报","每日任务") and message.startswith(("主线首项 · ", "支线首项 · ", "日常任务 · ", "主线任务 · ", "支线任务 · "))
                    and self.timeline and self.timeline[-1][3].startswith("本轮目标 · ")):
                matches = [self.focus]
            if matches:
                self.focus = max(matches, key=len)
            elif not problem and message.startswith(("奏报 ·", "流寇 ·", "已检查日常", "轮询任务 ·")):
                self.focus = ""
        self.timeline.append((stamp, group, self.focus, message))

    def outcomes(self):
        """Expose normalized results without changing the original user-facing rows."""
        for group, name, state, reason in self.rows():
            yield group, name, outcome_code(state), reason

    def rows(self):
        empty = next((msg for _,g,_,msg in self.timeline
                      if g == "烽火台" and msg.startswith("烽火台 · 当前任务已清空")), None)
        for group, name, disabled in self.options:
            lines = [msg for _, g, n, msg in self.timeline if g == group and n == name]
            if disabled:
                state, reason = "未尝试", disabled
            elif group not in self.groups:
                state, reason = "未尝试", self.problem or "本轮未调度到该组"
            elif (group == "烽火台" and empty
                  and all(m.startswith("未执行 · 本轮统计为 0") for m in lines)):
                state, reason = "条件不满足", empty
            elif lines:
                state, reason = verdict(lines)
                if (group == "轮询任务" and name == RECRUIT_POLL and self.problem
                        and state == "仅检查" and lines[-1].startswith("日常任务 · 逐页检查")):
                    state, reason = "未尝试", self.problem + "，检查中断，尚未执行招募"
                if group == "任务奏报":
                    goal = next((m for m in lines if m.startswith(("主线首项 ·", "支线首项 ·", "日常任务 ·"))), "")
                    if goal and goal not in reason:
                        reason = goal + "；" + reason
            else:
                status = self.groups[group]
                reason = ("组内中断或暂缓，未记录该项动作" if status in ("待核实","已暂缓","执行中")
                          else "未记录匹配的任务行或动作，具体原因未记录" if group == "任务奏报"
                          else "组内没有该项动作日志，原因未记录")
                if self.problem:
                    reason = self.problem + "，未记录该项动作"
                elif status in ("待核实", "已暂缓"):
                    cause = next((m for _, g, _, m in reversed(self.timeline) if g == group
                                  and ("结束本轮" in m or "本轮暂缓" in m)), "")
                    if cause:
                        reason += "。组内日志为“" + cause + "”"
                state = "无尝试记录"
            yield group, name, state, reason
        for group, status in self.groups.items():
            lines = [m for _, g, n, m in self.timeline if g == group and not n and "本轮领取" not in m and
                     (FAIL.search(m) or WAIT.search(m) or SKIP.search(m) or "暂缓" in m or "跳过" in m)]
            if lines:
                yield group, "组内异常", *verdict(lines)
            elif status in ("待核实", "已暂缓"):
                yield group, "组内状态", status, "执行器返回" + status


class RoundEvents:
    """Forward UI messages unchanged while observing only the active round."""
    def __init__(self, events):
        self.events = events
        self.interrupt_reason = "用户停止"
        self.active = None

    def __getattr__(self, name):
        return getattr(self.events, name)

    def put(self, message):
        self.events.put(message)
        if self.active:
            try:
                self.active.record(message)
            except Exception as exc:
                self.events.put(f"复盘 · 无法解析该条日志 · {exc}")

    @contextmanager
    def capture(self, title, plan, policy, writer=None, poll=None):
        report = Round(title, plan, policy, poll)
        self.active = report
        try:
            yield report
        except BaseException as exc:
            report.problem = self.interrupt_reason if isinstance(exc, InterruptedError) else str(exc) or type(exc).__name__
            if report.group and not isinstance(exc, InterruptedError):
                message = ("跨天中断 · " if isinstance(exc, NewDay) else "本组执行失败 · ") + report.problem
                stamp = datetime.now().strftime("%H:%M:%S")
                report.raw.append((stamp, report.group, message))
                report.timeline.append((stamp, report.group, report.focus, message))
            raise
        finally:
            self.active = None
            try:
                report.end = datetime.now()
                rows = list(report.rows())
                self.events.put(f"本轮复盘 · {title} · {report.problem or '执行结束'}")
                for group, name, state, reason in rows:
                    self.events.put(f"复盘 · {group} / {name} · {state} · {reason}")
                if writer:
                    path = writer(report, rows)
                    self.events.put(f"本轮记录已保存 · {path}")
            except Exception as exc:
                self.events.put(f"本轮记录生成失败，继续执行 · {exc}")
