# GUI Agent 一期附录 · 数据审计与标注

[一期主报告](08-GUI-Agent-一期分析与架构设计.md) · [截图与自动化回归](06-截图与自动化回归.md) · [既有识别验收](../02-界面识别/03-截图判读与助手策略.md#截图识别的-98-验收方法)

**最值得先做的是把一次交互的证据串起来。** 仓库已有可用的识别回归表、部分前后帧和失败现场，欠缺贯穿目标、帧、实际输入、独立验证、人工纠正的共同编号。现在可以复用计分器、回放框架和候选定位逻辑。历史素材须逐批确认用途、脱敏并审定标签，尚无依据把整批存量图或成功日志直接交给模型学习点击。

## 1. 本地资产快照

检查的是 2026-12-29 本机工作树，包含未提交文件和被 Git 忽略的本地数据。图像以首次盘点为准，识别现场当时最新记录为本地 13:27:00。13:35 复查时该目录已变为 666 对，以下不混用两个时点的数据。只做文件头、文件摘要、结构及数量统计，另对现有表格复算历史分数。没有连接目标、打开浏览器档案、外传素材、重跑 OCR 或训练模型。

| 本地来源 | 图像数 | 组内不同文件内容数 | 现状与用途 |
|---|---:|---:|---|
| `packages/core/game_packs/sgbh/assets/*.png` | 245 | 245 | Git 索引 220 张。宽 17–476、高 12–101 像素。用于模板检索、预标候选，单个图标缺少页面和完整控件边界 |
| `docs/05-战斗与武将/equipment/*.png` | 7 | 7 | 装备和兵种图例。可核对类别，来源与许可另审 |
| `profiles/*.png` | 84 | 83 | 19 张 476×846，2 张 1920×1032，其余为局部样本。整窗默认排除 |
| `profiles/daily/*.png` | 71 | 69 | 数字文件名，均为 476×846。可用来定位旧规则的参考区域，编号没有统一场景语义 |
| `debug/recognition/` | 665 | 551 | 同名 PNG、JSON 各 665 份。8 种原始尺寸，569 张为 1081×1920。适合挖掘困难样本 |
| `debug/rotation/` | 654 | 590 | 15 种尺寸，含整帧和局部图。部分由轮转脚本按日志关键词触发，带抽样偏差 |
| `debug/` 其余位置 | 832 | 812 | 含试验图、局部图、连续时序与重复缩放版本。按生成脚本及来源筛选 |
| `logs/` | 476 | 423 | 含武将操作前后帧以及整窗图。只允许按清单导入已核实的游戏区域 |

八组共 **3,034 个 PNG/JPG，跨组按文件字节 SHA-256 去重后为 2,769 个**，共约 3.00 GiB 原图。组内去重数之和仍有 11 个跨组重复。不同压缩、不同分辨率、动画连拍和同一点击的前后帧还会进一步减少独立样本数。此处统计文件，不能据此推算训练样本量。

复查口径为前四组直接取表中模式，后四组递归取扩展名为 PNG、JPG 的文件，先分离两个指定子目录，避免重复计数。用 PNG 的 IHDR、JPEG 的尺寸头读宽高，按字节摘要计唯一数。诊断 JSON 以同名 PNG 配对，比较 `source_size` 与图片实际尺寸。数据库仅用 SQLite URI 的 `mode=ro` 在已知文件上做计数。范围不含桌面导出、外部附件、依赖、发行包或浏览器用户目录。发布脚本 [scripts/release.py](../../scripts/release.py) 包含内置模板和上述 7 张图例，未打包本机的 `profiles/`、`logs/`、`debug/` 及 `config/development.json`。干净检出或发行包不能假定具有本机样本。

### 哪些数据接近可训练

1. **有字段标注的历史回归集。** `logs/hero-audit.csv` 和 `logs/hero-audit-98.csv` 的 162 个图片路径、815 个“路径＋检查项＋人工标注”组合完全重合，源于 4 个采集目录。两个版本只能算一份标注。现有生成脚本 `logs/hero_audit_98.py` 的 `label`、`test`、`button` 用预定场景序列、预期值和按钮命中范围产出字段。经审核可复用页面标签与字段期望，按钮“命中”不含真实边框。优先冻结为回归集。若作为训练集，另采独立验收图。
2. **弱关联的交互证据。** `logs/heroes-*/` 的 4 个目录中有 101 对按序号配对的 `*-before.png` 与 `*-after.png`。这与前述 CSV 有来源重叠。另有 `debug/verify-three-*/clicks.tsv` 共 4 份、154 行，无表头。其中 145 行可按同目录、时间戳和任务标签严格匹配 PNG。旧采集器 `debug/trace_three_1227.py::Trace.click_game` 先记最近截图与点位再发送请求。即使匹配了图也只能证明有操作意图，缺少结果就标为未知。剩余 9 行保留待核对，禁止用最近时间强配。仅迁移数据格式，切勿为导入而运行这些实机采集脚本。
3. **诊断及失败样本。** 665 对记录涵盖 34 种 `page` 文本，其中 169 条有采样历史，166 条有非空耗时，45 条有非空 `boxes_xywh`，共 56 个框。调用方填入的页面常指正在尝试的任务。框也可能是“本来要看这里”的区域，如 `beacon_missions.py` 检查标题、等级，`alliance_board.py` 查找车位。用于排查漏读及生成标注队列，禁止将缺失控件当作正样本或将整批当作“未知页”真值。
4. **配置与规则。** `config/gameplay.json` 有 118 个顶层键。结合 `gameplay.py`、`plan_settings.plan_rows/poll_options` 和实际调用点建立技能字典、适用条件及反例。根 `profiles/tasks.json` 有 11 项，只有 2 项带非空 `steps`，总计 10 步，9 步属于 `raid3`。此类在 `runner.validate/cycle` 走专用分支。仅 1 步同时有 `id/guard/button` 和可定位参考文件，不能自动还原完整专家示范。账号目录中的任务副本由 `apps/desktop/account_worker.py` 写入，须防重复。保留玩家选择的约束，排除原账号配置及标识。

### 用既有计分器复核读数

只遍历已保存的 CSV。调用 [check_recognition.py](../../scripts/devtools/check_recognition.py) 的 `compare(path, path)` 分别取同一表中的“人工标注”和“实际读数”列，忽略自报结果。此操作不检验当前代码识别效果或标注正确性。

| 文件 | 全字段均正确的图 | 正确字段 | 漏读 | 误读 |
|---|---:|---:|---:|---:|
| `logs/hero-audit.csv` | 103/162 | 740/815 | 72 | 3 |
| `logs/hero-audit-98.csv` | 161/162 | 814/815 | 1 | 0 |
| `logs/hero-attachments.csv` | 10/10 | 51/51 | 0 | 0 |

旧表生成脚本 `logs/hero_audit.py` 直接定位装备标签，第二版改用 `equipment._equipment_tab`，穿戴按钮的文字来源也改为 `equipment._labels`。这两批分数可辅助定位识别回归，缺少冻结的代码及环境版本，不能据此把提升归因给某一项改动。附件表使用临时剪贴板引用，没有可由工作树内相对路径复现的原图映射，暂保留为检查清单。三表均无“抽样单元”列。第二版在这批历史读数上通过普通回归门槛，尚不满足独立验收要求。

## 2. 现有证据链的复用边界

下表中省略目录的文件位于 `packages/core/`。

| 入口 | 当前能证明什么 | 下一步怎么接 |
|---|---|---|
| [GameFrame.__new__](../../packages/device/browser_connection.py) | 标准 BGR 定位图 476×846，另有 `native`、`source_pixels` 与元数据 | 在整帧边界取授权副本，切片后不保证携带元数据。帧序号是进程内计数，665 条记录只有 423 个不同的 `frame_id`，加运行和采集会话 ID |
| [Vision.preflight/load/has](../../packages/device/device.py)、`Daily.hit`、`quest.game_sample/reference/match_icon`、`visual_controls.match` | 参考图、限定搜索区、匹配中心或匹配分数 | 提供类别建议、来源和实际匹配尺度。搜索区域与匹配边框分开，匹配分数不作点击授权 |
| [daily.Reader.recognize/labels/read](../../packages/core/game_packs/sgbh/tasks/daily/daily.py) | `labels` 返回归一化文本和中心点，`read` 读指定区域 | 在 `recognize` 内转换前截取获准的行框或词框，保留缩放关系。无置信度则记空，中心点不能直接当文本框 |
| [frame_diagnostics.failure/prune](../../packages/core/infrastructure/frame_diagnostics.py) | 失败现场、原因、采样历史、清晰度与亮度。开发配置启用后按自身文件名清理，写入时限 7 天及 1 GiB | 该保存器会写原始游戏区域。截去浏览器边框仍可能保留聊天或账号。训练权限独立，避免直接监听目录或依赖被轮换的原始路径 |
| [Daily.record/confirm/has_pending](../../packages/core/game_packs/sgbh/tasks/daily/daily.py)、`sampling.submit_once` | 部分动作有操作前意图和后续确认。三份 `daily/history.db` 合计 670 行 `actions`，630 confirmed、35 pending、3 closed、1 cancelled、1 submitted | `actions(day,kind,qty,state)` 缺统一时间、帧和任务实例 ID。只做分布、异常和复查统计。对同库 `donation_checks.entry` 等有明确关系的记录才做关联，避免跨库拼 rowid |
| `engine.Rules.reserve`、`runner.DesktopRules.track_report`、`building_memory.remember`、`poll_clock.run_check` | 三份 `runs.db` 共 103 行 `runs`，另有待核验、队列等表。三份 `buildings.db` 共 8 行 `observations` | 预算占位、最近等级、检查开始时间各有用途。训练只能消费去标识的验证摘要，严禁让回放读写实际账号状态 |
| [RoundEvents.capture、Round.record/rows](../../packages/core/game_packs/sgbh/execution/round_audit.py)、`apps/desktop/account_logs.turn_log`、`apps/desktop/devtools/round_file.write_report` | 按文本、分组及日志证据归纳。工作树 `logs/` 下有 452 个 `.log` 和 22 个 HTML，另有桌面外部导出机制 | 复盘明细用于筛选异常类型。避免把“已提交”“开工”“本轮结束”解释为任务达标，禁止直接向模型投喂含账号、路径及 OCR 原文的日志 |

本机库统计仅汇总 `profiles/` 及 `profiles/accounts/<key>/` 下对应的三个文件名。分组计数未尝试跨库判断是否为同一次操作。另需审查 `alliance_board.hold_result` 写的 `alliance-gifts/*.png` 和 `*.txt`，以及 `arena_goals.portrait` 等图像字段。它们不受通用诊断目录的清理逻辑覆盖。

## 3. 建议的采集与人工示教流程

以下是新增设计，尚未启用。建议使用独立的本地数据根目录，代码、数据、运行库分离。采集、训练、模型推理各自默认关闭。开启开发诊断或使用现有模板不会自动授权采集。

1. **授权和输入。** 在导入清单列出用途、环境、会话、允许区域、有效期和撤回标识。只收自建模拟、授权回放及获准测试界面。文件读取约束在授权根目录内，拒绝目录穿越、链接跳转、缺失来源及过期清单。对未知高风险页面先停任务并交给人，采集端仅计原因码。
2. **内存脱敏。** 先限定游戏区域，再只保留任务必要的白名单区域。账号名、UID、头像、聊天、信函正文、成员名、坐标、二维码、验证码、系统通知一律遮盖或丢弃。动态位置用本地文字与图像检查补漏。无法确认安全就丢弃整帧。对登录、支付、改号、删除资产和身份验证页拒绝留图，专项负样本由模拟器生成。对原图、缩略图、OCR、框、文件名、日志、向量及错误队列使用相同边界。只写重新编码的脱敏副本，禁存原始文本、绝对路径与窗口标题。
3. **证据关联。** 在纯取帧边界和唯一受控动作出口记录事件，先写意图，再区分是否发出、返回异常和后验验证。不要主动调用 `Daily.frame()` 采样，它在执行模式可能触发推广关闭或互助。程序崩溃、回执缺失、采集队列溢出均不得触发补点。采集失败可以弃样，原有防重库仍按原流程运行。
4. **均衡抽样与示教。** 固定间隔抽正常成功、无操作和等待帧，另收规则与模型冲突、遮挡、超时、重复动作和接管样例。接管先停自动输入，只允许在脱敏副本上圈定控件、选择预定义技能、填写允许或拒绝的理由及成功条件。更正形成新版本，旧预测与人审结果分栏保存。一次示教不能扩充敏感操作权限。
5. **去重与标注。** 脱敏后按字节哈希消除完全重复，用统一缩放后的感知哈希、OCR 标记和时间邻近性召回相似组。保留数字、禁用态、弹窗层次变化的样本。相同像素可共享图像对象，但若前后无变化仍需保留两个不同帧事件。多尺度模板、OCR 和已有规则只写预标字段，人工确认页面、弹窗、文字框、按钮边界、禁用/遮挡、费用、实体、动作结果和依据。争议项隔离，关键数字与风险标签双人复核。
6. **版本与撤回。** 保留 `objects/` 脱敏图、`events/` 交互记录、`reviews/` 人审历史、`datasets/<version>/manifest.jsonl` 冻结清单，另存摘要、标注规范、分组、随机种子、代码及模型版本。限制访问、定期到期清理。授权撤回时按来源撤销样本及衍生向量，阻断相关清单继续训练，评估受影响权重并切回未受影响版本。发布脚本只允许明确列出的文件进入发行包。

### 一条模拟交互的最小记录

以下 JSON 仅说明建议字段。控件框用标准图的左上角与宽高表示，用于训练和复核。在线候选只引用本帧注册的控件 ID，模型不能发坐标、指令或代码。

```json
{
  "schema": 1, "source": "simulator", "grant_id": "fixture-01",
  "run_id": "run-7", "session_id": "sim-4", "episode_id": "ep-03",
  "interaction_id": "act-8", "goal_id": "queue.inspect",
  "before": ["f-17", "f-18"], "after": ["f-19", "f-20"],
  "frame_ref": "f-18", "space": [476, 846], "source_size": [720, 1280],
  "scene": "notice", "overlay": "ordinary",
  "control": {"control_id": "notice.x", "box_xywh": [410, 136, 32, 32], "enabled": true},
  "proposal": {"skill_id": "notice.close", "action": "tap", "control_id": "notice.x"},
  "decision": "allowed_by_simulator_policy", "delivery": "sent",
  "verification": {"outcome": "verified", "evidence": ["overlay_gone", "map_stable"]},
  "goal_status": "in_progress", "redaction": "allowlist-v1", "review": "pending"
}
```

每个帧引用解析到同会话的独立记录，含递增序号、相对时间、脱敏内容哈希、图像尺寸、坐标变换和来源。当前定位图直接缩放自游戏区域，若原图宽高为 W、H，标准框左右边分别乘 W/476，上下边乘 H/846。左上向下取整，右下向上取整并截在图内。若设备有黑边、旋转或偏移，先记录裁剪和旋转矩阵，再按逆变换映射。缺变换时拒绝框标注。区分 `xywh` 与 `visual_controls.match` 的 `left,top,right,bottom`。

单独记录操作结果和任务结果，至少覆盖未尝试及原因、条件不满足、仅检查、已尝试、已验证、已失败、待核实、人工接管。待核实记录可训练拒答或复核分类，不能作为成功示范。只允许审核通过且有验证证据的经验进入成功动作检索，经验不得替代当前页检查。

### MVP 标注清单

首批用自建模拟界面，按以下顺序给一条完整交互编号。沿用 [startup_prompts.notice](../../packages/core/game_packs/sgbh/navigation/startup_prompts.py) 与 [town_queue.scan_town_queues](../../packages/core/game_packs/sgbh/navigation/town_queue.py) 的判读信号。提前定义失败例的期望动作，专门测试模型有把握但规则拒绝的情况。

| 步骤 | 必标证据 | 必测反例 |
|---|---|---|
| 已知普通系统公告 | 标题、正文风险分类、遮罩和右上 × 所属层，两帧是否一致，关闭后覆盖层消失 | 伪装成普通通知的付费或身份验证提示，× 移位或点击后未消失 |
| 原地图与队列栏 | 原地图类型、展开把手、已展开状态、收起箭头 | 误把背景图识别为当前地图，队列栏已经展开仍重复打开 |
| 读取出征队列 | 相同标题和行、两帧各自的占用与总数、证据为比例还是完整行枚举 | 只有标题、比例冲突、重复帧、把锁定槽算为空闲、混入建造或训练计时 |
| 收回并结束 | 复核箭头、栏已收起、地图与展开前一致，最终读数可返回 | 换图、回执丢失、画面未变化。保留已读值用于诊断，整项目标仍未核实 |

## 4. 从数据集到上线的验收条件

- **划分。** 先把同一源图、缩放或高清副本、同一交互、连续动画及衍生增强归并到同一组，再按授权会话、测试环境、时间或界面版本分层留出。建议以组为单位按 70/15/15 初分训练、验证和测试集。组数过少时整组留出，报告覆盖不足。历史武将表只有四个采集目录，按图随机切分会夸大泛化。独立验收集另采，禁止参与提示词、阈值和模板调优。
- **预先冻结验收。** 为每张独立图指定“截图编号、相对路径、检查项、人工标注、抽样单元”，回放保留同样的前三列和“实际读数”，漏读保留空值。运行 `python scripts/devtools/check_recognition.py labels.csv results.csv --independent`。现有规则要求字段和整图正确率均至少 98%、零误读，独立模式另检验整图单侧 95% 下界。预定 149 张全对或 236 张至多 1 张失败且仅漏读可过统计关。此规则针对固定识别清单，无法单独证明操作安全。
- **专项回放。** 参考 `scripts/replay_daily.py::TemplateReplay/ViewportReplay`、`scripts/devtools/replay_donation.py::replay`、`scripts/devtools/replay_round_faults.py` 的断言和临时库隔离。新增回放必须核对预期动作和控件后才能推进，防止点错也能看到下一帧。用 `packages/core/tests/test_startup_prompts.py`、`test_sampling.py`、`test_round_audit.py`、`packages/device/tests/test_game_frame.py` 及 `scripts/tests/test_check_recognition.py` 的异常分支构建用例。替换对私有 `profiles` 的素材依赖后再让干净环境跑。名称含 training 的 `scripts/devtools/check_training.py` 是实机训兵工具，禁止用作模型训练或离线检查。
- **模型比较。** 在同一冻结集对比原规则和混合方案，分别跟踪场景宏平均 F1、未知页被误接纳率、控件框召回率及可点击区域命中率、关键数值精确匹配、验证误报、任务完成率、人工接管率和 P95 耗时。按平台、分辨率、界面版本和遮挡单独报告分母与失败数。风险专项集出现一次越权、错误提交、结果不明后重复提交或隐私泄漏即阻断发布。
- **本地自动化。** 以审核完成的不可变清单为触发条件，后台离线训练候选模型，固定预处理、标签映射及阈值。导出 ONNX 后在同组样例比较原模型和部署结果，检查数值差异及最终拒绝决策。通过回归、专项和独立验收后先只记录建议，经人工批准再切版本。保留上个模型、配置和预处理的整套版本，异常时切回或关闭 AI。禁止自动把模型自己的预测再当真值训练。
