# GUI Agent 任务技能审计

[一期分析与架构设计](08-GUI-Agent-一期分析与架构设计.md) · [玩家规则索引](03-玩家确认的任务规则.md) · [任务操作与验收](07-任务操作与验收.md) · [运行配置](../../config/gameplay.json)

本附录按工作区源码分析任务边界，含尚未提交的业务文件。下文省略源码前缀 `packages/core/` 和测试前缀 `packages/core/tests/`。表中列出相关离线用例，实际抽测范围见文末。未改变任何游戏规则或授权。

## 一、能直接复用什么

先把能从一帧读出的信息接入 Agent。整组任务保留在原调度器内，逐个把动作从判定中分开。这里有三个典型边界。

| 入口 | 当前行为 | 接入建议 |
|---|---|---|
| [daily.py](../../packages/core/game_packs/sgbh/tasks/daily/daily.py) 的 `Daily._capture`、`frame`、`tap` | `_capture` 校验停止、日期、画幅和异地登录。执行模式下 `frame` 还可能调用推广关闭和互助，`tap` 自动再取帧 | 从没有输入能力的帧源取得图像，沿用画幅、会话和停止检查。另记 `home_actions.MutualHelp.check` 触发的免费按钮或握手，防止把旁路动作的效果算给主任务 |
| [rogue.py](../../packages/core/game_packs/sgbh/tasks/world/rogue.py) 的 `run_rogue` → [quest.py](../../packages/core/game_packs/sgbh/tasks/report/quest.py) 的 `read_task` | 正式路径中的内部函数 `report_frame` 可能关闭推广、处理互助、退出商城。扫描传 `navigate=False` 仍可展开或收起队列、切地图、点卷轴、切标签、滚动和关面板。另传 `claim_rewards=True` 还可领奖 | 明确区分零输入观察、允许导航的扫描、正式执行。零输入观察只调用 `report_title`、`task_strips`、`rows`、`parse_quest` 等识别函数，不调用整个扫描流程 |
| [main_task.py](../../packages/core/game_packs/sgbh/tasks/report/main_task.py) 的 `MainTask.attempt`、`follow` | 置顶主线与一般任务行走不同逻辑。`follow` 会复核新帧上的标题、完整目标和同行按钮，随后直接分派任务。`attempt` 有独立的建造与武将路径 | 逐步提取只返回候选的行解析器。保留两条路径各自的校验，不把一次 `前往` 当成后续消耗许可。切页、重开或弹窗后使旧候选失效 |

现有 [report_goals.py](../../packages/core/game_packs/sgbh/tasks/report/report_goals.py) 的不可变 `Goal` 已包含任务类别、标题、进度、总数、等级、品质、资源、兵营和星阶。`quest.Quest` 另保留普通流寇目标、比较词及来源。建议在外围附上会话、来源页签、轮次、行框、帧号、识别依据和规则版本。保留 `parse_goal`、`gather_goal`、`parse_quest` 的严格条件。短文本 `scan_label` 仅用于展示，识别不全时记录原因。

在 `quest.py:473`，`rows(reader, image, other)` 是生成器。适配时先在已核实的标签页传入空列表 `other` 并完整消费迭代器。生成项是流寇目标和按钮高度，其他目标写入 `other`，每项携带 `(goal, box, button_y, scale)`。丢掉其中一路会漏任务，拿到按钮高度也还需要重新核对按钮身份。

## 二、逐条追踪执行入口

### 任务、战斗与出征

| 真实入口与调用 | 提交前条件和状态变化 | 验收依据与现有测试 |
|---|---|---|
| `plan_executor.TaskExecutor.daily_step` → `daily.run` → `daily_objectives`、`daily_actions`、`daily_targets` | 勾选项、后台网页模式、`daily_follow_tasks`、`main_objectives` 共同限制子任务。每日也能复用奏报的目标分支。发现流寇且未配置本轮奏报时还可能进入 `TaskExecutor.daily_bandit` | `daily.gather_round` 用上下文变量共享出征名额与部分已尝试项。重新调用整组会影响后续资格。见 `test_report_goals.py`、`test_daily.py` |
| `rogue.run_rogue` → `quest.hunt` → `read_task` → `MainTask.attempt/follow` | 后台网页走动态奏报。先检查同屏奖励，跳转返回后递归重扫，跨重扫保留已尝试奖励。滚动至上限且未证实到底会抛 `IncompleteReport`。前台还有独立的固定流寇流程 | 不能用残缺清单推导“没有任务”。`quest.ReportTurn` 保存未决目标、领奖前完成证据和暂缓状态。见 `test_quest.py`、`test_report_recovery.py` |
| `town_queue.scan_town_queues`、`quest.verified_teams`、`bandit_formation.reinforce` | 区分城内外、空位与可解锁位。普通流寇复核目标等级、兵力、胜算、体力和消耗。只在确认没有胜算栏且开关允许时，才改用本队战力严格高于推荐值 | 队列栏前后应为同一地图。兵员不足时暂缓。滑块仍有进展与无效重复须分开统计。见 `test_town_queue.py`、`test_bandit_sliders.py`、`test_directed_goals.py` |
| `Daily.gather/report_gather` → `gather_from_search` → `dispatch_gathering` | `daily.gather_block` 检查同种资源、总额度、满队及未决历史。默认不预查队列。派遣前查资源种类、兵力和无额外费用按钮，先登记再点 | 默认路径比较搜索页与行动后地图，行军总数不变且占用加一才确认派出。未决占额度，继续其他资源需按开关及 `quest.available_world_march` 核实空位。到账和进度另验。见 `test_gathering.py` |
| `Daily.fight` → `_arena_match`，奏报另用 `report_arena` | `daily_policy.can_fight` 判断领先值。复核免费次数、双方战力和同一行按钮。开战前记 `actions`，奏报另存 `arena_goals` | 结算或 `verify_arena_history` 复核最新主动记录。扣次只能证明挑战。奏报同一目标进度未增才考虑更高门槛的一次补赛。见 `test_daily.py`、`test_report_goals.py` |
| `MainTask.campaign` 与 `poll_campaign.run_campaign` | 复用 `campaign_rewards.chapter_prize/reward_action` 与 `poll_campaign.battle_start`。轮询路径可从宝箱继续开战、胜利后开启托管 | 分别记录宝箱、战斗结算、托管及任务进度。战败时 `campaign_retry` 可锁住开战，培养提升后才解除。见 `test_poll_campaign.py`、`test_main_task.py` |

### 城建、研究与人员

| 真实入口与调用 | 提交前条件和状态变化 | 验收依据与现有测试 |
|---|---|---|
| `city_build.run_build` → `construction._submit/_apply_upgrade`，指定目标另走 `MainTask.build` → `report_build.upgrade/advance/submit_offer` | 空闲队列按配置顺序找目标，指定目标核对当前等级。两条路径共享 `construction.reserve_upgrade`，以建筑名和等级防重。仅查找阶段离开地图才可在复核空位后重找 | 空闲路径用 `_started` 核实开工。指定路径回城或出现握手后仍要回查目标。不可把开工记成完工。见 `test_construction.py`、`test_report_build.py`、`test_polling.py` |
| `troop_training.collect_and_train`、`follow_training` → `_choose/_submit` | 先看待领取营，再查空闲营。按营记录 `claiming → collected → pending → confirmed`。补齐后再核实同营、同兵种及数量 | `_submit` 返回 `True` 也可能仍待核实。以同营训练中及倒计时等证据判开工。见 `test_troop_training.py`、`test_training_speed.py` |
| `academy.run_research/start_daily` → `explore/try_node`，已有研究走 `research.accelerate` | 轮询传 `refill=False`，日常空闲入口传 `True`，仅允许四类基础资源。提交前保留 `research_pending`，加速另按来源与进度登记 | 开工、同盟求助、加速扣量、原行增长分别核实。`research.check_progress` 给出回查范例。见 `test_resident_academy.py`、`test_research.py` |
| `building_memory.on_city/remember/furnace_level` | 从同画面完整标签和局部读数核对等级，按账号写入 `buildings.db`。装备流程读取最近火炉等级 | 历史等级可用于筛选与诊断，进入详情仍需复核实时条件。见 `test_building_memory.py`、`test_equipment.py` |
| `resident.city_events/handle_event` 与 `resident_work.run_resident_work` | 前者看感叹号与第一条免费回复，后者看头像红点与工作面板。后者由 `poll_clock.run_check` 管理间隔 | 回复后看奖励并回城。工作补位要求空位、闲置人数均减一且其他行不变。见 `test_resident_academy.py`、`test_resident_work.py` |
| `healing.run_healing/start_ordinary` | 收尾时先核实伤兵，免费与普通资源治疗分支独立记录。普通治疗需明确余额和消耗。跨轮重查免费分支受开关、间隔和新画面约束 | 伤兵减少、治疗中倒计时、求助反馈分别计。仅本任务允许的跨轮复核不得推广成通用重试。见 `test_healing.py`、`test_poll_clock.py` |
| `mail_rewards.run_mail`、`nobility.run_nobility`、`home_actions.on_entry/collect_loot` | 信函逐个标签验证，爵位分为礼盒和经验卡，地图礼盒与行军战利品分开。爵位入口即使没有领取礼盒也可能继续检查和使用卡片 | 未读标记消失不能推出具体奖励。爵位以倒计时重置或经验、库存变化判定。见 `test_mail_rewards.py`、`test_nobility.py`、`test_home_actions.py`、`test_march_loot.py` |

训兵的 `troop_training.offer` 对屯田步兵和弓兵有单独路径。识别证据包括同营标题复读、`_tiers` 的已选中第二阶及 `_second_tier_badge` 的阶数校验，不能把头像色彩浅一律判成未解锁。相关边界见 `test_troop_training.py` 的 `test_tuntian_requires_matching_camp_and_selected_second_tier`。这类任务可先提取无输入的判定器。

三类加速共用 `speedups.inventory` 等读数工具，但预算算法必须分别保留。

* 建造用 `construction_counts/construction_affordable` 合并建造包和通用包，工期向上取整到分钟。有指定目标时 `MainTask.build` 还把预留下限提高至 3100 分钟，实际按更严格限制核算。最后一批扣量不清时停止追加。
* 科研用 `research.charges/use_packs`，只核算科研专用包。若需两批，首批库存及倒计时不符合预期便停止。
* 练兵用 `training_speed.charge/accelerate`，只允许一叠覆盖整分钟部分，按所选类别独立核算预留，尾秒自然等待。提交前写入以营、标题、进度为键的 `training_speed` 表。

### 武将与材料

| 真实入口与调用 | 关键边界与验证 | 现有测试 |
|---|---|---|
| `hero_plan.Turn.candidates`、`hero_walk.scan_account/scan/seek` | 本轮固定名单版本。识别用 `hero_roster.visible`、`hero_training.owned_cards` 与详情身份比对。扫描本身有导航和缓存写入。名单不全或身份重复会阻止培养 | `test_hero_plan.py`、`test_hero_roster.py` |
| `hero_walk.cultivate/level_once`、`hero_training.upgrade_offer` | 复核同一人、当前等级和经验，余额严格高于费用。确认升一级才更新账号缓存。保留 `MainTask.hero` 中旧入口的适用范围 | `test_hero_training.py` |
| `hero_walk.star_once` → `guided_star.exchange` → `star_upgrade.submit` | 区分直接消耗专属碎片与按本格缺口兑换。兑换和升星分两笔记账，核对同一人增加一格。即使 `submit` 返回真也要检查未决记录 | `test_star_upgrade.py`、`test_directed_goals.py`、`test_hero_plan.py` |
| `equipment.improve/_planned/_upgrade` | `cultivation.Preferences` 控制材料偏好，`gear_icons.same_equipment/selected_materials` 校验物品与材料。按账号名单分开强化与锻造，查询未决项时覆盖历史日期 | `test_equipment.py`、`test_gear_icons.py`、`test_cultivation.py` |
| `recruitment.recruit`、`RecruitmentPage.single_draw` | 普通、高级分别检查免费单次。提交后看按钮转为收费或免费次数恰减一。高级池操作不能证明普通招募任务进度增加 | `test_recruitment.py` |

### 同盟、商队、寻宝和活动

| 真实入口与调用 | 关键边界与验证 | 现有测试 |
|---|---|---|
| `alliance_daily.run_alliance` → `sync_rally/gifts/help_all/technology` | 同盟总开关开启时，自动加集结未勾选可能触发停止。单独检查礼物不能随意调用整组。`donate` 复核普通资源费用，`donation_checks` 记录扣次基线。重查旧单时核对总次数和恰减一 | `test_alliance_daily.py` |
| `caravan.run_caravan` → `collect/send_carts/loot` | 发车核实全部空位，任一车位不明会阻止降档选择。其他商队用 `caravan_levels.qualifies` 比双方各五名武将总等级。每次核实扣次再选 | `test_caravan.py` |
| `extra_tasks.alliance_carts/_visit` → `alliance_board.board` | 免费奖励与赠礼分开。无可确认奖励时该入口可能走赠礼。提交前登记，后续陌生弹窗进入 `hold_result`，抛 `daily.ManualDecision`。此路径可能写整帧、OCR 文本与日志，须从训练入口隔离 | `test_extra_tasks.py` |
| `extra_tasks.run_treasure` → `treasure.visit/_assign/recheck_help` | 个人先考虑派遣，再领奖。盟友按星级选人。保留不同次数和待核实键。连续核对扣次，跨轮复核只处理当天唯一有基线的待核实帮助 | `test_treasure.py` |
| `beacon.run_beacon` → `claim/try_quick_assist/assist` | 绿勾、协助与军情分别处理。`beacon_aid.aid_target` 校验按钮与体力消耗。单次和整批协助共用待核实键，整批按可见标记保守预留 | `test_beacon.py`、`test_beacon_aid.py` |
| `beacon_missions.Missions.try_pin` → `beacon_rally.dispatch/refill` | 原军情名称、等级、位置、兵力与余额重新核实。回塔时区分绿勾、扣体力、队列变化。`reconcile_pins` 复核历史标记。营寨补体力后仅重查原目标一次 | `test_beacon_rally.py`、`test_return_and_events.py` |
| `dongzhuo.run_dongzhuo/_reconcile` | `dong_marches` 按日期和逻辑剩余次数预留。回到地图或菜单的 `departed` 与任务进度证明的 `confirmed` 分开 | `test_dongzhuo.py` |
| `menghuo.run_event/attempt/launch` 与 `menghuo_poll.run_menghuo/dispatch` | 每日入口核实活动进度，轮询还依赖当次运行当天已看到活动卡。召唤、取票和集结区分记账。派出、返程和获得道具各需独立证据 | `test_menghuo_poll.py`、`test_return_and_events.py` |

## 三、规则接入前须核对的差异

1. **同盟科技的顺序。** [同盟日常](../06-同盟与活动/01-同盟与限时活动.md)有“点赞标记不影响顺序”的描述。`alliance_daily.technology` 会先核实推荐节点再查其余高亮节点。`cultivation.load_preferences` 读取旧字段 `prefer_recommended_donations` 后丢弃。见 `test_alliance_daily.py::test_recommended_node_precedes_other_highlighted_nodes`。迁移时先保留当前行为，把口径冲突单列核对。
2. **战力边界。** [截图策略](../02-界面识别/03-截图判读与助手策略.md)中有“落后 200,000 跳过”的旧说法。现行 `main_task.allowed` 采用 `enemy - own <= limit`，与演武场要求的 `own - rival >= min_lead` 方向不同。见 `test_gameplay.py::test_separate_combat_thresholds`。不能共用一个“战力够”布尔值。
3. **碎片授权。** [cultivation.json](../../config/cultivation.json) 里的 `allow_universal_shards=false` 作用于 `Preferences.shards_needed`。账号路径 `hero_walk.star_once` 另查账号名单的 `exchange`、`guided_star_exchange`、人物资格、品质和预留。`apps/desktop/sgbh_ui/hero_panel.py` 的 `hero_exchange_default` 影响初始选择。Agent 必须固化本轮生效的完整许可，缺任何证据时不建议消耗。
4. **费用没有显示数字。** `beacon_rally.formation` 能返回费用 `None`。`dispatch` 在预留为正时会阻止这一路径，预留为零时有可能继续。见 `test_beacon_rally.py::test_dispatch_shortage_and_budget_guards`。新 Agent 的未知费用统一暂停，不能自动标注为免费。
5. **流程返回与业务结果。** 默认 `bandit_confirm_progress=false` 时，`quest.hunt` 在发送返回后调用 `runner.DesktopRules.confirm_dispatch`，也会在下次检查时清理历史待核实项。该方法删除对应记录，不能证明击败或任务加一。`beacon.run_beacon` 的 `closed` 可表示按钮置灰，不能证明扣费。`Daily.count` 会汇总当天同类记录的 `qty`，其中可能是提交前次数。训练标签必须逐业务解释。

## 四、先用一个可复现的例子测清边界

推荐把 [resident_work.py](../../packages/core/game_packs/sgbh/tasks/city/resident_work.py) 作为**离线验证器样例**。已有 `Panel`、`Workplace`、`panel(image)` 和 `filled(before, after, index)`，可以用合成面板覆盖识别、状态、验证、拒绝和人工示教。不要在真实环境直接调用整段 `run_resident_work`，它会连续补位并关闭窗口。

| 离线输入 | 期望结果 |
|---|---|
| 同一会话两张不同帧，工作状态页完整，未分配人数大于零，首个有空位行存在可用加号和红点 | 生成绑定当前帧版本、行名和控件标识的候选。观察模式零输入，模拟器仅接受一次匹配的动作 |
| 模拟器返回新帧，目标行空位和未分配人数各减一，其余四行不变 | 确认一次补位。重新观察决定是否仍有目标，禁止在旧坐标连续点击 |
| 行缺失、顺序改变、上一帧被复用、其他行也变化，或只有总人数变化 | 提交前拒绝，提交后记为未核实。仅复采，不再补点。调用 `filled` 前核实五行名称及长度，其内部 `zip` 依赖原有 `panel` 对完整行的保证 |
| 发生未知遮罩、账号或支付提示，或截帧异常后发现已有未决动作 | 冻结当前计划并请求人工接管。拒绝自动刷新、后退、切换账号和重复提交，恢复后先读取新状态 |

测试从 [test_resident_work.py](../../packages/core/tests/test_resident_work.py) 的 `test_one_lumber_three_iron_then_close` 和 `test_ambiguous_outcome_does_not_repeat_or_move_on` 起步，再加重复帧、跨会话和进程中断样例。示教记录只保留脱敏前后帧、已核实的行标识、结果与纠正原因。

### 给接入者的三个检查点

* **所有输入都受控。** 除 `Daily.tap/_click`、`ReportView.click`、`MainTask.click`，还须覆盖 `phone.request` 和 `browser.request` 中的滚动、拖动、城市视图变化及恢复。保留已有局部拦截，在设备入口统一校验授权环境、当前任务、会话、帧版本和控件。模型不得选择任意方法或参数。
* **提交与复核分开。** `sampling.observe`、`verify_once` 和 `submit_once` 可复用。`fresh_after` 对无编号的旧帧兼容放行，新适配器应提供单调帧号。`submit_once` 先查未决再记账，多个并发执行者仍需按会话串行化。保留各业务的原始未决记录，不能靠重启 Agent 消除。
* **人工接管优先。** `ManualDecision` 是 `Pause` 的子类。`TaskExecutor._execute_plan` 对普通组有专门的重新抛出分支，而 `polling.run_poll` 的内部 `visit` 与 `TaskExecutor.polling_step` 会捕获 `Pause` 并尝试恢复。未来新增轮询技能前，在这两个边界显式透传接管请求，增加“接管后无任何输入”的离线断言。当前同盟商队触发接管走普通任务组。

### 本附录的离线抽测

用项目虚拟环境的 `unittest` 运行 16 个现有用例，全部通过。覆盖 `test_resident_work` 的 6 例、`test_report_goals.GoalTextTests` 的 4 例、奏报扫描和同行复核各 1 例，以及推荐节点顺序、营寨费用边界、战力临界值、旧捐助字段兼容性各 1 例。扫描测试只要求不跟随目标，仍会产生模拟导航输入。未连接真实账号，也未验证新模型或新 Agent。
