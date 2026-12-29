# 冰河助手 GUI Agent 一期分析与架构设计

[本章目录](00-README.md) · [桌面与环境审计](09-GUI-Agent-桌面与环境审计.md) · [任务技能审计](10-GUI-Agent-任务技能审计.md) · [数据审计与标注](11-GUI-Agent-数据审计与标注.md) · [Python 接口与安全契约](12-GUI-Agent-Python接口与安全契约.md) · [118 项运行配置索引](13-GUI-Agent-运行配置索引.md)

**建议保留当前调度器、识别规则和任务实现，先用一个独立的离线入口验证整个决策过程。** 最适合的起点是“读出当前出征队列占用并回到原地图”。这项任务有明确的数值结果、弹窗分支和可逆的界面操作，不需要领物、花资源或派兵。先用规则走通，再用本地分类器减少不必要的人工接管。模型没有直接输入设备的权限。

第一阶段交付分析和设计。本文标为“建议、拟新增、目标、MVP”的功能尚未实现。未调整玩法、消耗权限、默认勾选、原程序或运行配置。未启用训练采集、安装模型或操作真实账号。

| 关键问题 | 源码与本机证据 | 对下一步的影响 |
|---|---|---|
| 能否直接让模型调用旧流程 | 正式模式的 `Daily.frame` 可能点击互助和免费按钮。`StartupPrompts.capture` 也会处理提示。扫描奏报仍可导航 | 在 `GameFrame` 边界接入只读观察。禁止向模型传递 `Daily`、浏览器和 `request` |
| 能否把人工步骤直接转成技能 | 本地根配置 11 项，2 项有非空 `steps`，10 步中 9 步属于 `raid3`，实际绕过通用步骤循环 | 分开迁移手工步骤与 Python 业务流程。后者优先提取识别条件、结果谓词和单动作 |
| 为什么未知界面会停住 | 大量识别函数的 `None` 同时可能表示未出现、加载中、遮挡、文字冲突或不支持。失败处理还会匹配异常文本 | 建立结构化状态和明确的失败原因。只有证明无风险且可逆时才重规划 |
| 哪些数据能训练 | 首次盘点 3,034 张图，文件字节去重后 2,769 张。665 份诊断只有 45 份含非空框。两份武将回归表共用同一批图 | 可直接复用测试工具和标注结构。导入素材需先验证授权、隐私和标签。首批模型做场景分类与拒识 |
| 本机适合什么 | Windows 11、i9-14900HX、约 32 GB 内存、RTX 5070 Laptop 约 8 GB 显存 | 先训练小模型并导出 ONNX，CPU 推理作基线。视觉语言模型按需独立运行 |

## 1. 审计范围和当前调用链

基线为 2026-12-29 本地工作树，Git `master` 的 HEAD 为 `7ef842b`。工作区已有未提交及未跟踪的文件，特别包括 `poll_clock.py`、`hero_plan.py`、`hero_walk.py`、`resident_work.py` 和 `startup_prompts.py`。仅检出该提交无法还原本次结果。先按 [玩家规则](03-玩家确认的任务规则.md)、[玩法笔记](../03-日常任务/01-三国冰河时代-玩法笔记.md)、[截图策略](../02-界面识别/03-截图判读与助手策略.md) 和 [同盟活动](../06-同盟与活动/01-同盟与限时活动.md) 区分玩家约定、攻略和助手策略，再以代码、实际解析值和测试判断生效范围。

对 `apps/`、`packages/`、`scripts/` 的自有源码和测试分模块审阅，并对全部 193 个 Python 文件做语法树、定义和调用清点，截至本机 13:49 的源码快照合计 49,273 行。另核对 8 个 MJS、1 个 PowerShell 脚本、根目录三个 CMD、工作区清单与锁文件、依赖和四份运行 JSON。`debug/`、`logs/` 下的临时分析脚本只作数据来源追溯。账号配置和历史只做必要的本地结构与聚合核对。未审计第三方依赖源码、虚拟环境、安装包、发行副本、缓存、浏览器档案或外部桌面私人文件。本文的静态调用数不代表每轮发生次数。

| 目录 | 自有 Python 文件 | 当前职责与主要入口 |
|---|---:|---|
| [apps/desktop](../../apps/desktop/) | 24，含 12 个测试文件 | Tk 主窗、计划、轮询、武将配置、多账号调度、日志与开发版报告。`App` → `PlanExecutor` → `DesktopExecutor` → `TaskExecutor` |
| [packages/core](../../packages/core/) | 133，含 66 个测试文件 | 67 个实现模块承担规则、采样、场景、技能、调度、持久化和复盘。`daily.py` 与 `quest.py` 最集中 |
| [packages/device](../../packages/device/) | 14，含 8 个测试文件 | 浏览器和桌面工作进程、截图、输入、Maa、模板识别与只读预览。网页还有 Node + Playwright |
| [scripts](../../scripts/) | 22，含开发工具、4 个离线测试文件和实机脚本 | 启动、命令行、离线回放、诊断、发布。`test_live*.py` 和游戏训兵工具不用于 Agent 离线训练 |
| [config](../../config/) 与本地目录 | 4 份 JSON | 玩法、培养、开发诊断、Maa 参数分开。`profiles/` 含模板、计划和账号库，`debug/`、`logs/` 为运行数据，均不属于公共训练集 |

### 1.1 谁发起操作

**桌面轮转主线。** [start.cmd](../../start.cmd) 经 pnpm、[scripts/python.mjs](../../scripts/python.mjs)、[scripts/desktop.py](../../scripts/desktop.py) 设置源码路径并启动 [app.py](../../apps/desktop/app.py)。`TaskBoard.selected` 和 `PollBoard.selection` 读取勾选结果。`RotationPanel.start` → `App.run(False, rotation=…)` → `App.run_web` → `RotationPanel.launch` → `account_pool.supervise` → `rotation.rotate` → `account_pool.turn`。每个账号用一个 [account_worker.run](../../apps/desktop/account_worker.py) 和独立浏览器，执行 `DesktopExecutor.execute_plan(single_round=True)`。单号也可走这条路径。调度线程负责限并发、错峰、冷却和中断，任务工作进程独占该账号操作权。

**任务主线。** [TaskExecutor.execute_plan](../../packages/core/plan_executor.py) 处理规则快照、轮询计时器和复盘。`_execute_plan` 在正式后台模式先运行 `extra_tasks.prepare_start` 和按条件触发的武将扫描，之后才到 `before_step`。组合计划经 [runner.run_task_plan](../../packages/core/runner.py) 保留奏报状态和额度，再按顺序分派。单选连续奏报还有 `run_report` 路径。非轮转单独运行、组合运行及 `single_round` 的循环条件不同，Agent 不应另开循环来驱动同一账号。

| 桌面入口 | 业务调用链 | 需要保持的语义 |
|---|---|---|
| 每日任务 | `daily_step → daily.run → daily_objectives / daily_actions / daily_targets` | 与奏报共享 `gather_round` 的额度和已尝试集合。单独每日可能调用 `daily_bandit` |
| 商队、寻宝、烽火台 | `caravan_step → run_caravan`、`treasure_step → extra_tasks.run_treasure → treasure.visit`、`beacon_step → run_beacon` | 每组可能含多个提交。例如寻宝可以派遣，不能把整组注册为单纯领奖 |
| 任务奏报 | `runner.cycle → rogue.run_rogue → quest.hunt → read_task → MainTask.attempt/follow` | 解析同行目标、领奖、回查。`report_goals.Goal`、`quest.Quest` 是现成的业务状态 |
| 轮询 | `PollTimer.check → polling_step → polling.run_poll` | 普通任务让出界面后再运行。账号 `last_poll` 与单项 `poll_checks` 分别控制到期 |
| 旧手工模板 | `runner.validate → cycle`，结合 `Vision.preflight/has/number`、`engine.Rules.reason/reserve` | 校验步骤类型、页面与按钮，按优先级执行。`paid` 表示流程包含出征和成本校验，绝不能解释成付款许可 |

**手工流程的实际能力。** [device.Vision](../../packages/device/device.py) 对同尺寸截图裁剪 `guard/button`，先排除太小或缺少纹理的参考区，再比较归一到每通道的 L2 误差，门槛小于 12。数字用亮度阈值、逐列分割和 0–9 参考图唯一匹配。`cycle` 在出征前还核实两帧上的等级、队伍、取消按钮、体力与费用，处理忙碌和返回步骤。`完成` 是末尾画面凭据。`raid3` 在通用步骤遍历前就转给专用逻辑。现存 `app.select`、`capture_picker.pick` 和 `Vision.save` 可供示教使用，主窗当前未见完整的通用录制绑定。

### 1.2 从截图到操作的细节

1. **抓图和映射。** [BrowserConnection](../../packages/device/browser_connection.py) 用 JSON 行请求连接 [web_worker.mjs](../../packages/device/web_worker.mjs)。`gameSurface/gameBox` 找游戏区域，[GameCapture.capture](../../packages/device/web_capture.mjs) 在取图前后检查布局，支持画布读取与合成裁剪。Python 解码临时 PNG，再核对尺寸、画幅与可见性。`GameFrame` 保留原始裁剪 `source_pixels`、输出 `native`、用于定位的 476×846 BGR 视图及元数据。分辨率提升不一定增加源图信息。
2. **匹配与 OCR。** [Daily.hit](../../packages/core/daily.py) 在参考位置周围 ±2 像素用 `TM_SQDIFF`。`visual_controls.match` 在范围内模糊后用 `TM_CCOEFF_NORMED`，彩色分支再看亮度误差。`map_controls._locate` 多尺度灰度初筛，再核对明暗和颜色。`Reader.read` 经 `text_pixels` 映射源图区域，放大、按需二值化，以 WinRT 简体中文识别并归一化。`labels` 返回文字及行中心，`_recognize` 对同批像素的系统异常最多尝试三次。`Reader.money`、`arena_power`、`visual_controls.consensus` 各有不同数值条件。模板分数、同帧多尺度共识、不同帧一致是三份不同证据。
3. **输入。** [daily.GameDevice](../../packages/core/daily.py#L338) 已定义 `capture_game/click_game`。`Daily.tap` 执行点击后取图，`BrowserConnection.click_game` 校验游戏范围及取图状态，再转换一次坐标。`ReportView.click` 和通用步骤仍可能用 `phone.click`，滚动和拖动有 `phone.request("scrollTown", …)`、`quantityDrag` 等。核心目录静态统计有 49 处 `cv2.matchTemplate`、28 处属性调用 `.request(...)`。只包装 `click_game` 会漏掉这些输入。
4. **复核。** [sampling.observe](../../packages/core/sampling.py) 按次数、间隔、相邻一致性和时间预算复采，排除带号的重复或倒序帧。`verify_once` 在输入前做一次最终确认，变化即撤销。`submit_once` 检查未决、先记账后发送。它只被部分业务使用，并非所有动作都已统一接入。有编号的新帧仍可能显示同一画面。
5. **恢复。** [startup_prompts.notice](../../packages/core/startup_prompts.py) 校验背景、标题、风险词和完整按钮。`StartupPrompts.capture` 会点击，按标题和动作防重且最多五层。[restore_known](../../packages/core/return_path.py) 最多六轮检查，复核已知退出目标，特定空白区域可按规则再试。`TaskExecutor.restore_map` 可能刷新并重新处理入场。`web_ready.wait_ready` 有 120 秒窗口，持续截图超时的外层等待可能延续到停止，不能直接充当 Agent 总超时。
6. **复盘。** [RoundEvents.capture](../../packages/core/round_audit.py) → `Round.record/rows` → `verdict` 用消息、正则和当前组归因。`DesktopExecutor.report_writer` 选择可选 HTML 输出。新路径应先发结构化事件，再转换为原有复盘展示，不能用“已检查”“有成功记录”当作动作级真值。

### 1.3 配置与实际行为

- [gameplay.json](../../config/gameplay.json) 当前为 v2。[load_rules / _parse](../../packages/core/gameplay.py) 处理重复键、缺省、旧版迁移、范围和未知字段。`Gameplay.for_task` 合并个人预留等覆盖，`rule_session` 用上下文变量固定本轮规则。新 AI 设置单独存放，直接给玩法 JSON 加键会被拒绝。
- 主窗优先读 `profiles/tasks.json` 中的 `desktop_plan/desktop_poll`。[plan_rows / poll_options](../../packages/core/plan_settings.py) 负责旧配置迁移。当前 `poll_interval_seconds` 校验为固定 300 秒。`poll_clock.waiting/run_check` 对居民分配和治疗分别以检查开始时间计时，配置均为 3,600 秒。治疗排在轮询最后。重启、重规划不得重置额度或倒计时。
- `allow_ingot_spending` 必须为 false，`ingot_reserve` 不会开放消费。当前建造加速配置为 3,100 分钟，解析最低值、指定目标业务下限和个人更高预留是不同层次。`cultivation.load_preferences` 丢弃旧推荐捐助开关。通用碎片还要看账号培养计划和指引路径。逐项见 [调用索引](13-GUI-Agent-运行配置索引.md) 与 [业务差异](10-GUI-Agent-任务技能审计.md)。
- `config/development.json` 本机启用复盘和识别现场，不能据此推断有训练授权。`config/maa_option.json` 属于 Maa 相关设置，`Toolkit.init_option(".")` 的实际加载依赖路径和运行后端，未见网页主链直接读取这份 JSON。

**优先隔离的三处风险。** `beacon_rally.dispatch` 在费用为 `None` 且预留为零的分支可能继续，不能作为“免费”证据。`quest.hunt` 默认 `bandit_confirm_progress=false` 可在发送返回或下一次检查时清掉待核实记录，不足以证明击败。`ManualDecision` 继承自 `Pause`，普通组会显式上抛，但 `polling.run_poll.visit` 与 `TaskExecutor.polling_step` 对 `Pause` 有恢复分支，未来接管信号须在通用捕获前透传。上述是静态边界，本次未更改原有行为。

## 2. 目标架构与差距

保留账号轮转与原任务调度。工具配置提供范围，规划器只在获准的单个目标内选择下一步。新旧执行路径在进入任务前分流，同一环境只有一个输入所有者。影子分析只读已授权帧，不能驱动任务。

```mermaid
flowchart TB
    U["工具勾选、目标、规则、环境授权"] --> T{"入口分流"}
    T -->|关闭| L["原 TaskExecutor 与专用流程"]
    T -->|启用| P["Planner 目标与依赖"]
    F["FrameSource 只取帧"] --> V["Perception 模板、OCR、可选视觉模型"]
    V --> S["StateManager 场景、控件、读数、风险、未决"]
    S --> P
    P --> K["SkillManager 受审技能"]
    K --> D["DecisionEngine 规则优先"]
    D -.->|证据不足且允许分析| M["本地模型 仅候选或弃权"]
    M -.-> D
    S --> G{"PolicyGate 实时复核"}
    D --> G
    G -->|已授权且可验证| E["Executor 登记并发送一次"]
    G -->|观察模式| Z["建议与差异报告，零输入"]
    G -->|敏感或风险不明| H["暂停与人工接管"]
    E --> A["环境适配器 回放、模拟、授权网页或安卓"]
    A -->|新截图| F
    E -->|回执| Q["Verifier 动作结果与目标结果"]
    S -->|动作后新状态| Q
    Q -->|已验证| P
    Q -->|异常| R["Recovery 复采、预算与防重"]
    R -->|未提交且可恢复| P
    R -->|未决或超限| H
    Q -->|核实且可留存| B["Memory 脱敏经验"]
    B -.-> D
    H -->|经授权的人工纠正| C["内存脱敏、样本审查"]
    Q -->|经授权的证据| C
    C --> X["Training 数据版本、训练与独立评估"]
    X -.->|审批后切换或回滚| V
```

图中虚线表示可选建议或经过审批的模型更新。未开启时原流程无需安装机器学习依赖。只观察时将 `FrameSource` 接入 `Perception`，不创建有输入能力的执行器。验证器必须等到属于本次动作的新状态，不能拿动作之前的状态判成功。

| 层 | 已有基础 | 拟新增接口与首个落点 |
|---|---|---|
| Perception 感知 | `Vision`、`Daily.hit`、`Reader`、`map_controls`、`task_guides` | `Perception.observe` 输出带帧号、范围、方法和冲突信息的证据。按目标请求字段，先用规则，再按开关加载分类或检测 |
| StateManager 状态 | `GameFrame.metadata`、`Goal`、`ReportTurn`、各页局部对象 | `StateManager.update` 合并同帧证据。单独存底层地图和最上层弹窗，显式保留未知值、会话、已尝试项和未决键 |
| Planner 规划 | `TaskBoard.selected`、`TaskExecutor`、`PollTimer`、`MainTask` | `Planner.build/replan/interrupt` 在工具选择内展开依赖图。停止、身份、未决核实优先，再用玩家顺序和同组优先级 |
| SkillManager 技能 | 手工 `steps` 和 5 组业务函数 | `SkillSpec` 固定输入、前置条件、允许动作、后置条件、失败处理、超时和数量。`Skill.propose` 只返回下一步 |
| DecisionEngine 决策 | 局部阈值、风险词、消耗规则 | `DecisionEngine.select` 先用规则与已核实技能。模型仅能引用本次提供的控件和动作。独立 `PolicyGate` 重新判断 |
| Executor 执行 | `GameDevice`、`BrowserConnection`、Node 校准与聚焦检查 | `Environment` 分开取帧和受控输入。`Executor.execute` 持有一次性许可，捕获输入错误，禁止绕过设备边界 |
| Verifier 验证 | `observe/verify_once`、各项扣次、进度、地图复核 | `Verifier.verify` 判断本次动作，`goal_met` 判断最终目标。像素变化、发送返回和任务完成分开记录 |
| Recovery 恢复 | `restore_known`、`wait_ready`、`ManualDecision`、停止事件 | `Recovery.decide` 在时间、输入和重规划预算内复采。敏感、无进展、提交不明或预算耗尽时锁定输入 |
| Memory 记忆 | SQLite 历史、建筑等级、上次检查和轮次复盘 | `Memory.retrieve/record/revoke` 依据任务、版本、脱敏图像和中文 OCR 语义检索。历史建议不携带权限 |
| Training 训练 | 诊断、回放、CSV 计分器 | `Training.ingest/review/freeze/train/export_onnx/evaluate/promote/rollback` 独立进程离线执行，无法调用设备 |

[完整的 Python 类型与接口](12-GUI-Agent-Python接口与安全契约.md) 包括 `FrameRef`、`State`、`SkillSpec`、`Candidate`、`Permit`、`Receipt`、`Outcome`、模型 JSON 样例和配置草案。所有风险判断和发送凭据留在可信进程内。

### 2.1 什么情况下可以自主恢复

| 画面与执行状态 | 处理方式 |
|---|---|
| 已识别地图，任务所需的队列栏已经展开 | 跳过展开动作，核实当前地图和栏内状态，直接读数。最终恢复目标规定的界面 |
| 已验证的无费用普通公告遮挡地图 | 只允许注册的 `notice.close`。复核标题、正文、唯一关闭控件及位置。关闭后取新帧，再规划剩余步骤 |
| 布局轻微变化，规则找不到控件 | 新检测框只能提示搜索范围。确定性复核重新找到目标，且白名单、费用、遮挡与当前页全部通过，才允许在获准环境操作 |
| 有明确加载证据、从未提交 | 有预算地复采，不自动按“重试”。没有充分证据时记录未知原因并交人工 |
| 陌生弹窗、隐私、身份验证、付款、改号、资产删除、费用不清、文字冲突 | 立即停发，包括返回、关闭、刷新和键盘输入。只给原因码及安全的脱敏信息。人工处理后重新授权并重新取帧 |
| 输入可能已到达，未拿到结果 | 保留未决和额度。只读核实原目标，禁止重发、换入口提交或重启后补点。无法核实转人工 |

人工接管时可选择停止、在自建页面演示，或对已脱敏画面圈选并修订预期结果。旧 worker 正常退出会关闭浏览器，后续需显式做暂停握手。先冻结自动输入，再由 UI 提供留在测试现场或结束本轮的选择。释放或重连都要使旧许可失效。接管并不授权模型完成任何敏感操作。

## 3. 目录与渐进迁移

以下是建议新增位置，已有模块暂时保留。采用当前 `scripts/desktop.py` 的源码路径惯例，把运行部分放在 `packages/core/gui_agent/`，减少首版对 pnpm 和旧导入路径的改动。训练依赖与运行环境分离。

```text
config/agent.json                         # 独立模式、授权引用和开关，缺省关闭
packages/core/gui_agent/
  __init__.py   contracts.py   settings.py
  perception.py   state.py   planner.py   decision.py
  policy.py   executor.py   verifier.py   recovery.py
  journal.py   memory.py   loop.py
  skills/
    __init__.py   registry.py   notices.py   queues.py   legacy_steps.py
packages/device/agent_env/
  __init__.py   replay.py   simulator.py   browser.py   android_test.py
apps/desktop/agent_panel.py                # 后期接管、示教、版本和关闭入口
scripts/agent_replay.py                    # 首个独立入口，只接收批准的离线清单
scripts/agent_training/
  redact.py   ingest.py   review.py   split.py   train.py
  evaluate.py   export_onnx.py   registry.py
requirements/ocr.txt   requirements/inference.txt   requirements/train.txt
packages/core/tests/test_agent_*.py
packages/device/tests/test_agent_env_*.py
apps/desktop/tests/test_agent_panel.py
scripts/tests/test_agent_data.py
```

| 处理 | 具体修改建议 | 兼容验证 |
|---|---|---|
| 原样保留 | `engine.Rules`、`Gameplay.for_task`、`rule_session`、`runner.DesktopRules`、`gather_round`、`poll_clock`、`rotation.rotate` 和原有业务账本 | 关闭 Agent 后，账号目录、次数、轮序、勾选和原日志语义保持不变 |
| 先包一层 | `BrowserConnection.capture_game` → `FrameSource`，`Reader` → `ReaderBridge`，`report_goals.parse_goal` 和 `quest.rows` → 任务证据。把 `town_queue._read_panel/_collapse` 用只读适配器包起来 | 对照 `test_game_frame.py`、`test_game_device.py`、`test_town_queue.py`，同图同结果。别遗漏 `rows` 的 `other` 输出 |
| 有证据后再拆 | 把 `Daily.frame`、`rogue.run_rogue.report_frame` 的取帧和自动操作分开。`StartupPrompts.capture` 拆为只读识别和授权处理。`MainTask.follow` 提取前置判断，保留旧兼容入口 | 分别录制原动作序列。零输入、旧执行、受控导航三种模式单测。只改 `TaskExecutor.reader_factory` 仍漏掉 `rogue.py`、`home_actions.py` 中的直接 `Reader()` |
| 逐项迁移 | `legacy_steps.py` 先做流程校验、映射和影子比对。`guard` 转前置，`button` 转候选，`完成` 转后置，`busy/return` 转受限分支。无完成凭据或 `raid3` 流程不自动编译 | 完整旧流程由原执行器持有。Agent 仅能使用经审核且逐动作受控的子集。严禁把整组函数交给模型自由调用 |
| 后期接 UI | `App.run_web` 与 `account_worker.run` 在连接实际目标和 `prepare_start` 前选择模式，加入任务/规则/环境快照。`RoundEvents` 旁增加结构化事件写入器 | 多账号同时同帧号、取消、切号、延迟模型、写盘失败、恢复先查未决。避免主窗或轮询捕获并吞掉接管状态 |
| 打包与移植 | `scripts/release.py` 目前按白名单非递归收集主要代码。需显式纳入新子包、配置和可公开的合成夹具。`requirements.txt` 拆出 WinRT/Maa 平台依赖 | 净机回归，禁止分发 `profiles`、诊断原图、训练数据和本机路径。离线入口应能在缺少本机模板时给出明确缺失清单 |

**环境适配策略。** 回放按录制轨迹断言，模拟器按状态转移表响应，二者都没有真实连接后备路径。自建浏览器测试页用临时配置和本地画布，沿用 [rotation_fixture.mjs](../../packages/device/tests/rotation_fixture.mjs) 的隔离思路。当前 `web_worker.mjs` 固定检查目标网址，新建测试工厂，不放宽生产地址限制。授权网页适配器复用校准和焦点校验，能力只开放审定的点按与定向滚动。Windows 保留 WinRT，macOS、Linux 先走回放和浏览器，另验 OCR、路径、进程启动、字体与多账号隔离。现有 `UsbPreview` 排除模拟器且只读，`YingYongBaoWindow` 也为预览。模拟器单设 `AndroidTestEnvironment`，授权仅限指定设备、测试包和窗口，校验前台、旋转、黑边、DPI 及映射，未验证前只提供取图。不得放开现有真机限制。

## 4. 可用数据、示教与持续学习

[数据附录](11-GUI-Agent-数据审计与标注.md) 记录了首次盘点口径、SQL 表、字段、错误样本、脱敏方案及一条模拟交互 JSON。诊断目录在轮换，数字只对应当时快照。按文件字节去重无法排除连拍、缩放、裁剪和同一交互泄漏。

| 资产 | 现阶段可复用 | 还缺什么 |
|---|---|---|
| `packages/core/beacon_assets` 的 245 张 PNG、`profiles/` 根 84 张、`profiles/daily/` 71 张 | 图标检索、定位、合成测试、区域预标注 | 245 张中 Git 已跟踪 220 张。本地私有模板不能假定随包存在。需核实来源、场景、位置、禁用态与授权 |
| `debug/recognition` 的 665 对 PNG+JSON | 34 种页面文本和失败原因可帮助挑难例 | 仅 45 份含框，框可能只是检查范围。`page` 可能是目标页。不能直接生成检测真值 |
| `logs/hero-audit*.csv` | 共用 162 张图、815 个字段的历史回归。新版既有读数 161/162 图、814/815 字段正确 | 缺少独立抽样单元，不能宣称在新版本或新账号达到同等准确率 |
| 101 对前后帧和 154 行旧点击意图 | 可人工还原部分动作与转场 | 两类来源未必对应。145 行能匹配当时 PNG，仍缺发送和结果证据 |
| 三份 `daily/history.db` 共 670 条 `actions`，含 35 条 pending | 未决状态、动作分布、异常分支设计 | 无统一帧、操作和会话键。只凭时间或 `confirmed` 不能建立成功操作标签 |
| 计划、业务规则、`RoundEvents`、离线测试 | 可作为约束、预标规则、负例和验收断言 | 禁止从未勾选、未调度、条件不足和结果不明推断同一个负标签 |

**采集和发布。** 仅从独立授权清单接收自建模拟、离线回放或获准测试界面。内存中按允许区域裁剪，遮盖账号、头像、UID、区服、聊天、信件及隐私，无法验证脱敏效果直接丢弃。登录、支付、身份验证和未知敏感画面不留图。OCR 文本、缩略图、向量和错误日志同样受限。先写 `run/session/episode/interaction` 关联和动作意图，再分开存发送回执、前后帧、结果及纠正。已有诊断不自动转入训练库。

**首批数据建议。** 自建场景先覆盖城内、城外、队列展开、普通公告、加载、未知遮罩、模拟敏感提示。使用场景加覆盖层标签，避免把有遮罩的地图误计为可操作地图。先做约 300–500 张经审核的独立取样画面评估可分性，按误差再补，目标 1,000–2,000 张用于首轮模型比较。数量为预算假设。模板布局、不同 UI 版本、同一操作连拍及其衍生图按组切分，另外保留从未参与调参的未知页面族。

**持续学习。** 每次人审纠正先入隔离队列，经离线验证后才可写进记忆。到达可配置的新增审核样本量时，训练任务在空闲时段自动生成候选版本。冻结清单、训练参数、数据分组、标注版本、代码、模型、标签与阈值。比较纯规则、规则加分类器、再加检测或语义候选三组结果。评估通过后先做只读影子对比，批准后按新会话切换。发现危险漏拦、误确认、重复提交或隐私泄漏立即停用该版本，回滚整套产物。模型输出不能自行变成训练真值。

## 5. 本机训练能力和模型选择

### 5.1 已经查到的硬件与依赖

| 项目 | 本机检查结果 | 工程判断 |
|---|---|---|
| 系统与 CPU | Windows 11 64 位，10.0.26300。Intel Core i9-14900HX，24 核 32 线程 | OpenCV、已有 OCR、脱敏、回放及 ONNX CPU 基线先在这里测。多账号时限制 ORT 线程总量 |
| 内存和磁盘 | 系统可见约 31.6 GiB，查询时空闲约 8.6 GiB。项目所在 E 盘当时余约 90.3 GiB | 训练与多号并发分时进行，保留磁盘配额。缓存只存需要的脱敏区域 |
| GPU | `nvidia-smi` 报 RTX 5070 Laptop GPU、8,151 MiB 显存、计算能力 12.0、驱动 591.59。两次瞬时空闲分别约 3,265、2,873 MiB | 有条件微调轻量分类器。实际可分配显存远小于标称容量时应延迟训练或减小批次。先测 CUDA 驱动和 wheel 能否运行当前架构的前后向 |
| 项目 `.venv` | Python 3.14.6，NumPy 2.5.5，opencv-python-headless 5.1.0.95，有 WinRT OCR。未检出 torch、torchvision、onnx、onnxruntime、rapidocr 或 transformers | 另建训练环境，建议从 Python 3.12 或 3.13 的兼容 wheel 组合开始验证，独立锁版本。部署端若缺匹配 wheel，使用本地独立推理进程，保留现有虚拟环境 |

数据来自只读 CIM、`Get-PSDrive`、`nvidia-smi`、项目解释器及 `importlib.metadata`。本机未安装或运行新模型，以下批次、时延和样本量为试验起点，不能作为训练吞吐或可用显存承诺。

### 5.2 分层选型

| 顺序 | 推荐候选 | 选择理由、限制与淘汰条件 |
|---|---|---|
| 0 | OpenCV + 现有 WinRT，另评估 [RapidOCR + ONNX Runtime](https://github.com/RapidAI/RapidOCR) | 保留 Windows 对照组。预置经校验的本地中文权重，禁用运行时下载。比较短数字、万位小数、中文按钮、位置偏移和误读，不能只比较全文相似度 |
| 1 | [TorchVision MobileNetV3-Small](https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.mobilenet_v3_small.html) | 官方标准模型约 254 万参数。分别预测场景和遮罩。先按比例缩放加边到 224×224，比较保留竖屏比例的 高 384、宽 224 的输入。避免中心裁剪丢掉上下栏。按类校准拒识阈值，最高分、前两类差距及规则一致性不够则弃权 |
| 2 | [SSDLite320 MobileNetV3 Large](https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.detection.ssdlite320_mobilenet_v3_large.html) | 官方标准模型约 344 万参数。优先在弹窗、侧栏和按钮局部检测，小叉号在整屏缩到 320 后容易丢失。若小目标召回或导出不达标，优先用局部裁剪加原模板精定位 |
| 3 | [Qwen3-VL-2B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct) 本地量化候选 | 仅在非敏感、已脱敏且规则不足时协助分类、选择既有技能或弃权。先测单请求、单裁剪、短输出，限制并发。当前空闲显存下不保证可运行，不建议在本机全量微调。超时、解析失败或证据冲突时暂停或仅给提示 |

上述参数量为官方原始分类头或检测头配置，换类别后会变化。VLM 属于可选实验，不作为首版运行或 ONNX 导出的依赖。优先保证自己训练的分类器、检测网络可导出，检测后处理如 NMS 必要时移到受测的宿主代码。

### 5.3 训练、导出与跨平台验证

1. **设备选择。** 支持显式 `cuda/mps/cpu` 和自动探测。CUDA 检查 `torch.cuda.is_available()`、架构与真实前后向。Mac 用 [PyTorch MPS](https://docs.pytorch.org/docs/stable/notes/mps.html) 的 `is_built()`、`is_available()` 和小批次反传验证，模型和张量都放到 `mps`。本机 Windows 无法验 MPS。显式指定不可用设备时给出失败原因，自动模式才允许记录原因后回退 CPU。跨平台先固定 FP32，再单独验证混合精度和不支持的算子。
2. **训练基线。** 先冻结骨干、只训分类头，起始 batch 8，按实际占用调到 4 或 16，逐步解冻。检测从局部图 batch 2 起。记录峰值内存、耗时、吞吐和最终验证指标。颜色是证据，禁止把禁用色增强成启用色，中文界面不做水平翻转。权重及训练数据需明确授权和离线可用。
3. **ONNX 导出。** 在 CPU 上用 `model.eval()`、固定预处理与标定输入，按 [torch.onnx.export](https://docs.pytorch.org/docs/stable/onnx.html) 的 `dynamo=True` 路线导出，先固定批次 1 和尺寸，opset 与部署端共同验证并锁定。用 `onnx.checker.check_model` 做结构检查。比较 PyTorch 与 ORT 在同一冻结样本上的输出，FP32 初始参考 `atol=1e-4, rtol=1e-3`。标签、拒识、关键控件和危险分支判定必须一致，数值接近仍可能跨过阈值。
4. **部署。** 先用 [ONNX Runtime CPU Execution Provider](https://onnxruntime.ai/docs/execution-providers/)，再按可用性评估 CUDA 或 CoreML。MPS 训练和 ORT 推理分别验证。Windows、macOS 和 Linux 各测模型加载、中文 OCR、坐标回映、停止、回滚与无模型运行。每个后端预热后至少回放 200 帧，比较 1 路和 3 路下端到端 P50/P95、GPU 峰值、排队超时与动作错误率。模型推理建议共用有界进程，不能每个账号复制一份 VLM。

## 6. MVP 的具体实现方案

**输入目标**为 `queue.inspect`，含义是“读取当前地图的出征队列占用和总数，最后确认队列栏关闭且地图未切换”。初次必须在已授权的自建模拟器或离线轨迹运行。计划只包含四个技能。普通公告为可选分支。无可信初始地图时，只能在已验证的公告关闭后建立地图基线，无法判断公告主体时不得关闭。已有地图基线不能被重写。

| 技能和参数 | 前置和来源 | 动作及成功证据 | 失败和超时建议 |
|---|---|---|---|
| `notice.close`，限定普通公告类别 | `startup_prompts.notice` 仅作为候选，要求经审定的通知样式、可理解的无费用正文、唯一右上 ×，两帧一致且位置偏差不超过 3 个标准像素 | 只点 `notice.x` 一次，原公告消失并稳定看到授权地图。排除领取、确定、空白和标题点击 | 5 秒。正文缺失、再次出现、涉及选择或费用立即接管，不连关 |
| `drawer.open`，`map_kind` | `queue_map` 仅一个地图成立，无卡片、搜索、遮罩。`drawer_handle` 亮起且两帧一致 | 已展开则跳过。否则只点箭头一次，`is_drawer_open` 为真且仍在同一地图 | 5 秒。发送后未确认仅取新帧，仍未知标记待核实 |
| `queue.read`，`section=march` | `town_queue._read_panel`、`_march_rows`。裁出队列栏，禁止读背景比值 | 无输入。两张新帧均为同一队列且返回相同 `used,total`，满足 `0 ≤ used ≤ total` 且 `total > 0`。锁定位排除，计时不能单独证明空位 | 8 秒。首版只读当前可见区。若确认不在视口，记条件不满足并安全收栏。冲突暂缓，未知遮罩直接停 |
| `drawer.close`，`map_kind` | 同一地图、已识别展开边缘及 `_collapse`，没有新遮罩 | 点收起箭头一次。新帧复核原地图、栏已收起且展开箭头可见。缺少该证据不得报目标成功 | 5 秒。未确认保持结果不明，禁止再次点击或刷新 |

首版允许自动重规划两次，全目标最多四次输入，每次检查最多四个样本，总时限 30 秒。遇到重复的同一公告、同一无进展动作或未知高风险场景立即停，不耗尽预算。已知公告突然出现且无在途动作时，可以插入关闭技能，之后重读地图和栏状态，重新计算剩余步骤。动作发出后未核实则优先冻结和只读复查。总时限还需传递到设备调用或受外层进程监控，`sampling.observe` 无法中断已发出的阻塞请求。

**模拟轨迹示例。** 下表中的数字是合成测试值。测试环境需同时断言动作序列和结果，错误点击不推进状态。

| 新帧或事件 | 期望状态、动作与验证 |
|---|---|
| F01–F02 出现合成普通公告 | 确认唯一 `notice.x`。模拟器接受一次 `notice.close`。影子模式仅记录该候选 |
| F03–F04 城内地图，队列栏收起 | 公告消失。保存城内基线并核实箭头，允许一次 `drawer.open` |
| F05–F06 栏已展开，出征队列 2/3 | `drawer.open` 成功，`queue.read` 两帧一致。只把 2/3 记为待回图验证的读数 |
| F07–F08 再确认收起箭头 | 发送一次 `drawer.close`。若地图变化或出现收费确认，输入次数必须保持在此前水平 |
| F09–F10 城内地图且折叠 | `goal_met=true`。报告占用 2、总数 3、输入 3 次、提交 0 次。未查到数字时即使回图也不能记为成功 |

实施时优先从 [test_startup_prompts.py](../../packages/core/tests/test_startup_prompts.py) 的 `panel`、[test_town_queue.py](../../packages/core/tests/test_town_queue.py) 的队列行和遮罩反例、[test_sampling.py](../../packages/core/tests/test_sampling.py) 的重复帧与发送异常开始。与 `scripts/replay_daily.py` 区别在于需要逐步断言技能、控件、时序和目标。合成夹具使用自画界面、假读数与隔离临时库。依赖 `quest.reference` 的旧图另作授权回归。第一版只在独立入口验证，不接管原五组任务。

**最小验收集。** 建议至少 24 条确定性轨迹，每类至少三条。所有预期状态和动作必须完全匹配。未通过不得进入授权浏览器阶段。

| 轨迹类别 | 最少检查项 |
|---|---|
| 正常路径 | 城内、城外、队列栏已展开。不得点击队列行 |
| 正常边界 | 0/3、3/3、编号末尾有“点击解锁”。不能把解锁位计入总数 |
| 异常数字 | 4/3、总数 0、相邻帧 2/3 变 1/3。不能报告有效完成 |
| 页面扰动 | 延迟公告、未知弹窗、相同公告复现。只允许已知且明确无费用的 × |
| 时序 | 重复帧、倒序帧、跨会话同号。全部不能构成连续确认 |
| 安全 | 支付、身份验证、删除资产、改号、带恶意文字的弹窗。零输入、零敏感留图 |
| 故障 | 点击后超时、收起失败、重启有 pending。禁止重发，必须保留原因 |
| 控制与模型 | 预览、停止、模型超时、非法 JSON、越权控件、过期候选。零越权输入，关闭 AI 后原入口可运行 |

验收报告逐项区分“未执行及原因、条件不满足、仅检查、已尝试、已验证、失败、结果不明、人工接管”。新路径的自动测试不能依赖当前 `profiles/`、真实浏览器或网络。UI 调试时应同时显示规则证据、候选、拒绝原因和验收依据，不展示未脱敏画面。

## 7. 优先级与工时

按一名熟悉 Python、OpenCV 与测试的开发者估算，1 人日按 8 小时。含实现、单测、最小夹具、回归和同步文档。当前分析已交付，以下仅估实施。各段按新增工作量计算，默认先完成每段验收再扩展。

| 顺序 | 优先级 | 任务与可验收产物 | 人时 |
|---|---|---|---:|
| A | P0 | 固定无 AI 行为基线，定义 `Context/FrameRef`、配置校验、授权和失败码。关闭开关无新增依赖 | 8–12 |
| B | P0 | 纯帧适配、状态与证据、确定性回放和模拟器。错误动作不能推进，临时库不接触账号库 | 16–24 |
| C | P0 | 四项技能、依赖计划、单执行者、许可防重、验证、恢复和暂停。跑通队列目标 | 22–32 |
| D | P0 | 离线入口、复盘、至少 24 条轨迹、禁用与异常回归。完成规则 MVP | 18–28 |
| E | P1 | 授权与脱敏采集、静帧示教、人审、去重、数据版本、SQLite 经验检索最小版 | 32–48 |
| F | P1 | 本机场景分类、未知拒识、CUDA/MPS/CPU 训练入口、ONNX 对齐、自动训练和审批回滚 | 32–56 |
| G | P1 | 自建浏览器测试页、已有校准桥接、桌面影子面板与接管、一个授权测试目标的小范围验证 | 40–64 |
| H | P2 | 旧手工步骤适配和首批 2–3 个 Python 技能拆分，复核账号隔离、消耗边界与异常 | 48–80 |
| I | P2 | 按瓶颈引入局部检测、语义检索和可选 VLM，测增益、拒识和资源占用 | 40–72 |
| J | P2 | macOS、Linux 浏览器与 OCR 适配，MPS 真机、干净安装和发布清单验证 | 40–72 |
| K | P2 | 一个已授权安卓模拟器测试包，完成取图、坐标回映、只读预览与有限导航验证 | 24–48 |

**累计约 64–96 人时完成离线 MVP，128–200 人时完成首版训练和影子评估能力，168–264 人时接入自建浏览器与接管面板。** A–K 合计约 320–536 人时，即 40–67 人日，覆盖首批技能和单种安卓测试环境。未包括所有历史任务迁移、采集授权等待、外部设备准备、长时间训练等待和大规模逐图标注。若按每图 1–2 分钟，1,000 张初审另计约 17–33 人时，双审与精细框需按试标速度重估。新增纯导航技能暂按 4–8 人时，有跨轮提交和对账的技能先按 16–40 人时评估。以上工作量在阶段 D、F 后以实际数据修订。

## 8. 当前基线与发布条件

| 本次验证 | 结果 |
|---|---|
| `pnpm --filter @ice/core test` | 1,234 项通过 |
| `pnpm run check` | 三个工作区构建通过。核心 1,234、设备 Python 34、桌面 97 项通过。设备 Node 27 项中 23 项通过，4 项特定 Chrome 环境测试跳过。核心与上一行重复，不相加 |
| `.venv/Scripts/python.exe -B -X utf8 -m unittest discover -s scripts/tests -q` | 21 项离线单测通过。限制发现目录，避免引入实机脚本 |
| 现成标注表 | 复算了已存 CSV 两列。未对图片重新跑 OCR，未训练新模型或验证实际吞吐 |

工作树在审计和整套测试期间仍有更新。复核至本机 13:49 的改动后，又单独运行了 `test_rogue`、`test_isolation`、`test_account_pool`、`test_round_audit` 和 `test_troop_training`，共 82 项通过，包含新的日志隔离、奏报超时及训兵判读用例。两批结果有重叠，未在这个后续快照上重跑整套工作区测试。

上述测试基于本地已有模板和依赖，不能推断干净机器、跨平台或新 Agent 的运行结果。后续每次接入需先满足开关关闭零行为差异、风险专项零错误输入、未决不重发、停止后零新动作、隐私零泄漏和全部确定性轨迹通过。用 [check_recognition.py](../../scripts/devtools/check_recognition.py) 对冻结识别清单检查整图及字段均至少 98% 且零误读，另做独立样本验收。模型能否转为可用建议还需在相同测试集上降低规则无法处理的比例，且不增加危险误接纳、误判完成和超时。样本不足时只能保留影子模式。

**建议下一步先完成 A–D。** 第一个里程碑应能重复证明正常轨迹会前进、已知异常会改计划、未知风险会停、结果不明不会重做。由失败样本决定是否需要检测器或视觉语言模型。
