# GUI Agent 离线 MVP

## 复核后的执行边界

- [规划器](../../packages/core/game_packs/sgbh/agent/planner.py) 和 [运行器](../../packages/core/game_packs/sgbh/agent/runner.py) 只允许明确声明整数零费用的技能。整份计划先检查，输入前再次检查。未知费用、布尔值、字符串和非零费用都不得执行。未接入原日常集结逻辑。
- 从地图进入加载再出现公告，仍消耗重规划次数。额度为零时交由人工处理。日常轮询和计划执行层向外传递人工接管信号。
- [统一结果码](../../packages/core/scheduler/task_result.py) 用于复盘的 `outcomes()` 和回放输出 `result_code`。流寇提交出征仍待核实任务进度，不能直接算成功。原中文复盘保留。
- [并发测试](../../scripts/tests/test_agent_stability.py) 检查同一日志的输入互斥和独立模拟任务的状态隔离。

三国包验证[一期方案第 6 节](08-GUI-Agent-一期分析与架构设计.md#6-mvp-的具体实现方案) 的 `queue.inspect`。完成目标需要两项证据。先在当前地图读出一致的出征队列占用和总数，随后确认同一地图的队列栏已收起。即使开始时已经展开，结束时也应收起。无尽冬日包运行只读的 `review_event_inventory`，逐项报告库存与到期判断。

[独立入口](../../scripts/agent_replay.py) 只认识自建模拟器与本地测试数据。三国画面由 OpenCV 绘制，文字位置和内容由模拟 OCR 提供。冬日可读取手工快照或自绘图上的字符。没有真实浏览器、安卓、登录或模型入口。现阶段的通过率不能用于推断真实界面表现。

## 1. 在仓库根目录试跑

### 选择游戏与档案

已激活项目虚拟环境时，运行下列命令。仅列目录不会加载识别器或权重。列表中 `unchecked` 表示本进程尚未实例化，选择游戏时才核实依赖。

```powershell
python scripts/agent_replay.py --list-games
python scripts/agent_replay.py --game sgbh --account a --profile role1 --demo --shadow
python scripts/agent_replay.py --game sgbh --account a --profile role1 --goal queue.inspect --replay scripts/fixtures/queue_notice.json
```

显式入口必须同时指定游戏、账号、角色和离线来源。三个 ID 都用 1～63 位小写英数开头的本地代号，其余字符可用小写英数、下划线和短横线，拒绝 Windows 设备名。不要填写真实账号。角色代号固定绑定一个区服和角色。示例只读预览不创建目录，执行回放使用 `debug/gui-agent/profiles/sgbh/a/role1/offline.db`。同档案重新启动仍会检查同环境、同目标的未决记录。

未指定范围时，保留原三国命令及 `debug/gui-agent/offline.db`。两个入口的状态独立，切换前应先人工核实旧入口的未决结果。游戏与档案不能写入 v1 配置。默认关闭的 v1 模板用于冬日时仍关闭，并清空两张许可列表。启用的三国白名单不得在冬日使用。详见[进度与回退](17-GUI-Agent-多游戏开发计划与进度.md)。

### 无尽冬日库存与到期核对

两条指令均只读，不发输入，不创建档案文件，不加载三国模型。第一条读取[手工 JSON](../../scripts/fixtures/wjdr_inventory.json)，第二条读取独立绘制的库存卡片。加 `--shadow` 可查看同一分析的预览结果。

```powershell
python scripts/agent_replay.py --game wjdr --account a --profile role1 --replay scripts/fixtures/wjdr_inventory.json
python scripts/agent_replay.py --game wjdr --account a --profile role1 --demo
```

示例中的道具、数量、期限和适用阶段均为本地测试约定。两条命令的 `details.items` 应一致。顶层 `goal_met` 只说明完成了核对，是否有可靠结论须看每一行的 `status`。三国专用字段 `count` 和 `map_kind` 在冬日为空。

| 示例道具 | 数量 | 判断 | 可读结论 |
|---|---:|---|---|
| 秘宝玫瑰 `rose` | 40 | `EXPIRING` | 还剩 7200 秒，可人工查看兑换目标 |
| 贸易券 `trade_ticket` | 120 | `CARRY_OVER` | 在测试规则下允许跨期，不继承玫瑰截止时间 |
| 未知活动券 `unknown_ticket` | 3 | `NEEDS_REVIEW` | 缺少审核过的规则，保留可见数量 |

手工核对请另存本地 JSON 副本。传入的 `game_id`、`account_id`、`profile_id` 必须与命令匹配，否则返回 `SCOPE_MISMATCH`，退出码 2。保留 `goal`，每次 1～32 项，数量为 0～999999 的整数。未知数量填 `null`，不要填零代替。禁止附带操作命令或预设结论。

时间使用精确到秒并带时区的 ISO 8601 值。测试规则 `wjdr-fixture-1` 只适用于阶段 `demo` 和东八区 2026 年 12 月。将当前时间改为截止时间或之后，玫瑰应为 `ENDED`，剩余 0 秒，转换是否完成仍待核实。截止时间缺时区只影响临期行。当前时间不明、规则过期或阶段不符时，无法确认规则适用性。重复道具、名称矛盾和读数不一致均需人工核实。

自绘卡片用固定网格与可见的 `/` 结束标记。观察器只接收像素，两帧核实后才输出数量，不访问手工 JSON。仅支持内置自绘版式。普通公告进入 `notice_needs_review`，不会沿用三国的关闭技能。

### 旧入口

使用项目已有虚拟环境即可，无需新增依赖。Windows PowerShell 可用下面四条命令。

```powershell
.\.venv\Scripts\python.exe scripts/agent_replay.py
.\.venv\Scripts\python.exe scripts/agent_replay.py --demo --shadow
.\.venv\Scripts\python.exe scripts/agent_replay.py --demo
.\.venv\Scripts\python.exe scripts/agent_replay.py --replay scripts/fixtures/queue_notice.json
```

macOS 和 Linux 将解释器路径替换为 `.venv/bin/python`。在已经激活的虚拟环境中，可以直接使用 `python`。

| 命令选择 | 预期结果 |
|---|---|
| 无参数 | 读取 [config/agent.json](../../config/agent.json)，出厂配置返回 `disabled`，不创建账本 |
| `--demo --shadow` | 连续确认后只报告首个候选 `notice.close` 和控件 `notice.x`，输入为 0 |
| `--demo` | 在模拟器关闭已知公告，检查队列并收栏，返回 `success` |
| `--replay 路径` | 重绘每个阶段的界面，并核对输入、时序和轨迹终点 |

`--demo` 和 `--replay` 单独使用时，显式为本次离线实验选用内置安全参数，无需更改仓库配置。需要落实特定的开关和预算时，传入 `--config 路径`。显式配置的 `enabled: false` 优先，附加 `--shadow` 只会限制输入。配置已启用且未指定数据源时，`simulator` 和 `shadow` 使用自绘演示，`replay` 使用仓库中的样例。

例如，保存下列内容到本机 `debug/queue-review.json`，再运行 `python scripts/agent_replay.py --config debug/queue-review.json`。

```json
{
  "version": 1,
  "enabled": true,
  "mode": "replay",
  "allowed_goals": ["queue.inspect"],
  "max_inputs": 3,
  "max_replans": 1,
  "max_samples_per_check": 4,
  "deadline_ms": 20000
}
```

[Settings](../../packages/core/gui_agent/settings.py) 限制目标和技能白名单，拒绝未知字段、重复键、布尔值充当数字、额外模型能力和超限配置。允许收紧输入上限 0–4、重规划上限 0–2、单次检查采样上限 2–4、总时限 1–30000 毫秒。每个可输入技能每轮最多发送一次。完全遮挡地图的公告按可能需要开栏预留权限和预算。暂时无法保证完成时，优先在第一次输入前报告限制。

## 2. 如何读报告

[标准合成轨迹](../../scripts/fixtures/queue_notice.json) 的结果应为 `goal_met=true`、`count=[2,3]`、`map_kind="city"`、`inputs=3`、`pending=false`。其中 2/3 是任意测试值。在最终复核通过前，报告不对外给出可用读数。

| 帧 | 识别与决策 | 事件 |
|---|---|---|
| 1–2 | 公告版式、正文、右上角关闭控件一致 | 第 2 帧 `notice.close` 发出 |
| 3–4 | 公告已消失，看到同一个城内地图和展开箭头 | 第 4 帧验证公告关闭，再发出 `drawer.open` |
| 5–6 | 看到展开栏，队列占用与可用总数连续一致 | 第 6 帧验证开栏，完成只读 `queue.read` |
| 7–8 | 再次核实地图、栏、队列行和收起控件 | 第 8 帧发出 `drawer.close` |
| 9–10 | 同一地图已经收栏，展开箭头可见 | 第 10 帧验证收栏，再核对轨迹终点 |

`events` 按时间记录技能、控件、状态、帧号和固定原因码。事件中 `attempted` 表示尝试调用适配器，`verified` 表示该技能已有成功证据。只有整项任务达到 `success` 才算完成。返回码 0 覆盖成功、预览和关闭三种结果，批处理应检查 `goal_met`。返回码 1 表示目标未完成，2 表示命令行、配置、轨迹或存储错误。

| 结果或事件 | 含义与处理 |
|---|---|
| `disabled`、`not_run` | 未启用，或目标、环境、技能不符合配置。先看 `reason` |
| `preview` | 已检查首个候选，未提交输入 |
| `blocked` | 预算不足或缺少可见出征区。`not_visible` 仅在确认其他分区且安全收栏后返回 |
| `replanned` | 没有待核实输入时出现已知公告。作废候选和旧读数，核实公告后重算步骤，保留原地图基线 |
| `failed` | 回放拒绝了不匹配的输入或未到指定终点。检查 `captures` 和 `expect` |
| `handoff` | 未知界面、敏感提示、重帧、地图变化、证据冲突或已停止。交由人工检查轨迹 |
| `pending` | 存在未核实输入，禁止重发。超时、停止、风险画面或收栏失败都可能造成此结果 |

普通公告以外的弹窗无法获得关闭权限。支付、身份验证、修改账号、删除资产、提示注入等测试界面都会冻结输入。仅遇到暂时加载才丢弃旧候选并在同一采样预算内重新确认，动作后也可短暂等待预期转场。总时限和单步时限在同步调用边界检查，不能抢占阻塞的第三方进程。

## 3. 编写一条离线回放

每一阶段独立声明自绘画面，未填字段恢复默认值。轨迹不接收图片路径、任意 OCR 文字、账号、坐标或脚本。下面的轨迹在第一次复核时出现公告，最终读到城外队列 1/2，锁定位不计入总数。保存为本地 JSON 后用 `--replay` 指定该文件。

```json
{
  "version": 1,
  "stages": [
    {"map_kind": "world", "captures": 1},
    {"overlay": "notice", "captures": 2, "expect": "notice.close"},
    {"map_kind": "world", "captures": 2, "expect": "drawer.open"},
    {"map_kind": "world", "drawer": true, "rows": ["出征中", "空闲中", "点击解锁"], "captures": 4, "expect": "drawer.close"},
    {"map_kind": "world", "captures": 2}
  ]
}
```

- `map_kind` 可以是 `city` 或 `world`。默认城内、`drawer=false`、`overlay="none"`、`count=[2,3]`。非空 `rows` 替代比值，最多 8 行。可选状态见 [synthetic.ROW_STATUS](../../packages/core/game_packs/sgbh/agent/synthetic.py)。`count=null` 表示仅看见其他分区。
- `overlay` 支持 `none`、`notice`、`loading`、`unknown`、`payment`、`auth`、`account`、`delete`、`injection`。
- 非末阶段必须有 `captures` 或 `expect`。只给 `captures` 时，第 N 帧之后的下次取图自动转场。只给 `expect` 时允许继续观察，直到指定动作出现。同时给出时，必须在第 N 帧完成正确动作。末阶段不能再要求动作。
- [Replay](../../packages/core/game_packs/sgbh/agent/environment.py) 限制清单为本地 JSON、64 KiB、128 个阶段，每阶段可指定 1–64 帧。点击与当前会话、帧号、控件和坐标必须一致，拒绝时不推进轨迹。

## 4. 未确认操作和数据边界

[Journal](../../packages/core/gui_agent/journal.py) 在发令前把占位提交到独立 SQLite 库，凭同一令牌在核实结果后释放。若确认适配器拒绝且未发送，也可释放。已经尝试发送但未获证据时保留技能和原因码。中途退出至少保留占位，重启后先检查，不盲目重试。

- 命令行使用 `debug/gui-agent/offline.db`，按模拟器或回放模式与目标分区。同一目录中的全部回放共用一个分区。应在实验开始前用 `--state-dir` 为不同测试组选择独立目录，同一实验重启时复用原目录。遇到未决记录先人工核查原轨迹和事件。本版不提供自动解锁或继续发送命令。
- 直接调用 [run](../../packages/core/game_packs/sgbh/agent/runner.py) 默认使用一次性的内存库。需要跨进程防重时，通过 `with Journal(path) as journal` 指定同一实验文件，传给 `run(..., journal=journal)`。传入 `threading.Event` 作为 `stop` 可在下一次检查时停止。
- 账本只保留范围、技能、随机令牌和原因码。默认关闭和影子模式不写离线数据库。运行器不保存帧、OCR 正文、聊天、用户标识或原始异常，不向外部服务上传数据。

## 5. 实现位置与下一阶段接口

第三阶段已新增[独立学习中心](15-GUI-Agent-学习中心.md)。本章描述的 `agent_replay.py` 仍禁用训练和采集，学习中心通过独立窗口确认授权。

| 文件 | 当前职责 |
|---|---|
| [contracts.py](../../packages/core/gui_agent/contracts.py) | 帧引用、状态、动作和离线环境协议 |
| [perception.py](../../packages/core/game_packs/sgbh/agent/perception.py) | 比对无损合成画面和模拟文字。复用原有 `town_queue._arrow`、`_read_panel`、`_march_rows` 及 `startup_prompts.RISK` |
| [planner.py](../../packages/core/game_packs/sgbh/agent/planner.py) | 四个有限技能、前置场景、预期状态、时限与目标分解 |
| [runner.py](../../packages/core/game_packs/sgbh/agent/runner.py) 和 [host.py](../../packages/core/gui_agent/host.py) | 原单游戏入口与显式档案入口，共用同一执行器 |
| [runtime.py](../../packages/core/gui_agent/runtime.py) | 帧时序、费用、预算、取消、重复动作、未决与验证 |
| [三国业务包](../../packages/core/game_packs/sgbh/queue.py) | 地图基线、连续帧、重规划、队列读取与回图条件 |
| [冬日业务包](../../packages/core/game_packs/wjdr/pack.py) | 结构化或像素输入、逐项库存判断、无动作输出 |
| [SLG 公共计算](../../packages/core/game_families/slg/__init__.py) | 整数数量、上下界与两帧一致性 |
| [extensions.py](../../packages/core/game_packs/sgbh/agent/extensions.py) | 模型、采集、示教、记忆、训练的 Python 协议及输入校验 |
| [shadow.py](../../packages/core/game_packs/sgbh/agent/shadow.py) | 单次消费模拟模型回复。超时、旧帧、错控件或非法 JSON 都丢弃 |

离线执行器尚未接通下列扩展接口。配置中模型、采集、记忆、示教和训练字段只能为 `false`。M5 在独立的[学习中心](15-GUI-Agent-学习中心.md)提供按档案授权的两游戏示教与经验检索，回放命令不会创建学习授权或读取经验。以下是执行器的接入边界。

1. `ModelProvider.suggest` 未来只收到有限语义、三元组选项和证据标识。`parse_suggestion` 只接收 2048 字节以内的严格 JSON。`ShadowRequest.consume` 的结果只用于对比，无法发令。当前 `--shadow` 展示规则候选，无模型推理。
2. `SampleCollector.collect` 接收带授权、脱敏引用、遮罩与标签版本的 `Sample`。`Teaching.submit` 接收含前后两个不同脱敏引用的 `Correction`。采集、示教和记忆支持按授权撤回。标识符校验无法证明用户授权、遮罩完整或审核通过，接入实现时必须逐项验证。
3. `Memory` 预留经验检索和记录接口。`Training` 预留授权范围内去重、预标注、审核、冻结数据集、CPU/CUDA/MPS 训练、ONNX 导出、评估、批准发布、回滚和撤回。此交付没有加载权重、启动训练、生成数据集或更改线上模型。

## 6. 回归

```powershell
pnpm --filter @ice/core test
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s scripts/tests -p "test_agent_cli.py" -v
pnpm run check
```

核心测试覆盖 [视觉识别](../../packages/core/tests/test_agent_vision.py)、[环境与时序](../../packages/core/tests/test_agent_environment.py)、[闭环与恢复](../../packages/core/tests/test_agent_loop.py)、[配置及扩展契约](../../packages/core/tests/test_agent_extensions.py) 和 [回复时效](../../packages/core/tests/test_agent_shadow.py)。[命令行测试](../../scripts/tests/test_agent_cli.py) 使用临时目录，验证默认关闭、影子零输入、进程重启防重与独立发布包。
