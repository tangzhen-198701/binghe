# GUI Agent 附录 · Python 接口与安全契约

[一期分析与架构设计](08-GUI-Agent-一期分析与架构设计.md) · [桌面与环境](09-GUI-Agent-桌面与环境审计.md) · [任务技能](10-GUI-Agent-任务技能审计.md) · [数据审计](11-GUI-Agent-数据审计与标注.md)

这里是待实现的接口草案。下列 Python 片段按顺序组成一个可检查类型注解的模块。省略号表示尚无实现，代码不连接设备。建议先放入 `packages/core/gui_agent/contracts.py`，依赖限标准库。具体实现依赖这些协议。接口中的只读属性和类型提示还需运行时校验。

## 1. 单帧证据、任务上下文与状态

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

Box = tuple[int, int, int, int]  # 标准图 xywh，右下开区间
Args = tuple[tuple[str, str | int | bool], ...]
Risk = Literal["allowed", "unknown", "sensitive"]
Mode = Literal["shadow", "replay", "simulator", "authorized_test"]
Op = Literal["tap", "scroll", "observe", "abstain"]
Status = Literal["verified", "blocked", "not_run", "failed", "pending", "handoff"]

@dataclass(frozen=True)
class FrameRef:
    session_id: str
    seq: int
    viewport_rev: int

@dataclass(frozen=True)
class Frame:
    ref: FrameRef
    monotonic_ns: int
    source_wh: tuple[int, int]
    bgr: bytes                # 内存标准图，476×846×3
    source_bgr: bytes         # 仅裁剪后的游戏区域
    native_wh: tuple[int, int]
    native_bgr: bytes         # 与既有 labels 的输入保持一致

@dataclass(frozen=True)
class Context:
    run_id: str
    session_id: str
    scope_id: str             # 内部环境与账号分区，不对模型公开
    grant_id: str
    rules_rev: str
    mode: Mode
    allowed_skills: frozenset[str]
    deadline_ns: int
    interrupted: bool

@dataclass(frozen=True)
class Evidence:
    ref: FrameRef
    source: str               # 规则名或模型及版本
    box: Box | None
    value: str | int | None
    score: float | None       # 不同识别器不可直接比较分数

@dataclass(frozen=True)
class Control:
    control_id: str
    box: Box
    enabled: bool | None
    obscured: bool | None
    evidence: tuple[Evidence, ...]

@dataclass(frozen=True)
class Observation:
    ref: FrameRef
    signals: tuple[Evidence, ...]
    controls: tuple[Control, ...]

@dataclass(frozen=True)
class State:
    ctx: Context
    ref: FrameRef
    scene: str
    overlays: tuple[str, ...]  # 最上层在前
    risk: Risk
    controls: tuple[Control, ...]
    numbers: tuple[tuple[str, int | None], ...]
    proof: tuple[Evidence, ...]
    fingerprint: str
    pending_keys: frozenset[str]

class FrameSource(Protocol):
    def capture(self, deadline_ns: int) -> Frame: ...

class OCR(Protocol):
    def read(self, frame: Frame, box: Box) -> Evidence: ...
    def lines(self, frame: Frame) -> tuple[Evidence, ...]: ...

class Perception(Protocol):
    def observe(self, frame: Frame, fields: frozenset[str]) -> Observation: ...

class StateManager(Protocol):
    def update(self, ctx: Context, obs: Observation, previous: State | None) -> State: ...
    def invalidate(self, session_id: str) -> None: ...
```

- `GameFrame` 的 `frame_id` 由进程内计数器产生。每次连接、页面重建和人工交还生成新会话。只允许同会话且序号递增的输入参与连续确认。切图、缩放、旋转、跨日、账号变更或策略变更使旧候选失效。单调时钟用于本进程超时，落库的到期时间沿用现有墙钟检查。
- `Frame` 用不可变字节展示所有权。实际适配可以持有短生命周期的只读数组，共享相同像素，避免一号复制三张高清图。封装 `GameFrame` 时保留 `native` 和 `source_pixels`，不能只用缩放视图重建 OCR。不要对原帧做无条件序列化。`FrameSource` 的实现只封装取图，外界拿不到底层连接。
- `Perception` 对一帧按需执行规则、OCR、分类或检测。`StateManager` 只合并相同帧的观测，把前帧用于稳定性判断。`numbers` 中缺失为 `None`，零是实测值。多读数冲突、窗口异常、未知遮罩、标题或按钮不完整，状态为未知。`allowed` 只能由已验证规则和当前目标共同授予。
- `ReaderBridge` 先适配 `daily.Reader.read/labels`，旧代码需要的 `money`、`arena_power`、`check_available`、`close` 保持原门面。`labels` 只有中心点，缺框时保留空值。未来在 `recognize` 聚合 `word.bounding_rect` 时保留真实框。对原始数组切片及二维数字补读仍走原有校验。不同后端必须对齐简体中文、NFKC、单位、精确数值与坐标语义。

## 2. 目标、技能与候选

```python
@dataclass(frozen=True)
class GoalSpec:
    goal_id: str
    task_key: str
    params: Args
    success_predicate: str    # 固定注册的判定器 ID

@dataclass(frozen=True)
class Step:
    step_id: str
    skill_id: str
    params: Args
    depends_on: tuple[str, ...]
    priority: int

@dataclass(frozen=True)
class Plan:
    goal: GoalSpec
    revision: int
    steps: tuple[Step, ...]
    completed: frozenset[str]
    replans_left: int

@dataclass(frozen=True)
class SkillSpec:
    skill_id: str
    input_schema_id: str
    preconditions: tuple[str, ...]
    allowed_ops: frozenset[Op]
    expected: tuple[str, ...]
    failure_policy: str
    timeout_ms: int
    max_inputs: int
    effect: Literal["read", "navigation", "submission"]

@dataclass(frozen=True)
class Candidate:
    ref: FrameRef
    skill_id: str
    action: Op
    control_id: str | None
    evidence_ids: tuple[str, ...]

@dataclass(frozen=True)
class ModelView:
    request_id: str
    redacted_crop: bytes | None
    safe_tokens: tuple[str, ...]
    options: tuple[tuple[str, Op, str | None], ...]
    evidence_ids: tuple[str, ...]

class ModelProvider(Protocol):
    def suggest(self, view: ModelView, timeout_ms: int) -> bytes: ...

class Skill(Protocol):
    @property
    def spec(self) -> SkillSpec: ...
    def eligible(self, state: State, params: Args) -> bool: ...
    def propose(self, state: State, params: Args) -> tuple[Candidate, ...]: ...
    def expected(self, before: State, after: State, step: Step) -> bool: ...

class SkillManager(Protocol):
    def resolve(self, skill_id: str, params: Args) -> Skill: ...
    def available(self, state: State, plan: Plan) -> tuple[Step, ...]: ...

class Planner(Protocol):
    def build(self, goal: GoalSpec, state: State) -> Plan: ...
    def replan(self, plan: Plan, state: State, result: Outcome) -> Plan: ...
    def interrupt(self, plan: Plan, reason: str) -> None: ...

class DecisionEngine(Protocol):
    def select(self, state: State, plan: Plan, ready: tuple[Step, ...],
               hints: tuple[Experience, ...]) -> Candidate | None: ...
```

`GoalSpec` 与 [report_goals.Goal](../../packages/core/game_packs/sgbh/tasks/report/report_goals.py) 分开。前者是工具允许的目标，后者是从页面读到的任务。只有匹配已勾选目标的页面任务可进入计划。首版用本地映射表把配置转成目标。可选自然语言解析也只能映射到同一字典，缺参数、歧义或额外消耗需人工处理，屏幕文字永远无权下发指令。

`Planner` 生成无环图，拒绝缺依赖、重复节点和循环。先服从停止、授权、未决核验与依赖，再按桌面保存顺序、同组优先级和稳定序号选取。插入恢复步骤仅限白名单可逆导航，不能改变任务选择、队列预算、时间窗或原始成功条件。重规划增加版本号、消耗预算、重新核实已完成节点是否仍有效。新目标不得继承旧候选。

`SkillManager` 使用静态注册表。`input_schema_id`、预期条件及失败策略对应受信实现，禁止执行字符串表达式、动态导入或从模型接收新函数。技能只声明下一项动作或观察，`Executor` 独占发送权。模型降级时保留无需模型即可独立验证的规则，未判明风险或模型和规则发生实质冲突时不执行。

### 模型输出只允许有限候选

举例，模型收到脱敏画面和本次给出的选项后，可返回以下 JSON。

```json
{
  "request_id": "req-18",
  "skill_id": "notice.close",
  "action": "tap",
  "control_id": "notice.x",
  "evidence_ids": ["title", "cross"]
}
```

模型也可返回 `{"request_id":"req-18","action":"abstain"}`。两个结构严格互斥。处理流程如下。

1. 本地驱动为请求绑定 `session_id + seq + viewport_rev + goal_id + plan.revision + rules_rev`、允许的选项、证据集合和截止时间。模型只接收 `ModelView`，不提供运行库、账号、输入设备、浏览器或工具访问。
2. 限制输出字节数和嵌套深度。严格 JSON 解码，拒绝重复键、额外字段、错类型、非有限数字、多条结果与代码块。请求只能响应一次，超时或旧请求直接丢弃。按完整三元组校验技能、动作、控件必须是本次同一选项，证据 ID 必须真实可查。仅驱动能给 `Candidate` 填充 `ref`。
3. 不接受坐标、脚本、URL、自由文本输入、函数名、原始 RPC、费用或权限变更。检测器的新框可以作为待人审的定位建议，不能自动成为可点击控件。无足够证据时只提示或弃权。风险规则在模型调用之前和执行之前各检查一次。

## 3. 执行、授权与验证

```python
@dataclass(frozen=True)
class Permit:
    token: str               # 在可信执行器内部查表，一次性
    ref: FrameRef
    step_id: str
    plan_rev: int
    expires_ns: int

@dataclass(frozen=True)
class Receipt:
    interaction_id: str
    sent: Literal["no", "yes", "unknown"]
    reason_code: str

@dataclass(frozen=True)
class Outcome:
    status: Status
    reason_code: str
    receipt: Receipt | None
    evidence: tuple[Evidence, ...]
    goal_met: bool = False

class PolicyGate(Protocol):
    def authorize(self, plan: Plan, step: Step, proposal: Candidate,
                  original: State, fresh: State) -> Permit | None: ...

class ActionJournal(Protocol):
    def reserve(self, scope_id: str, effect_key: str, permit: Permit) -> str: ...
    def record(self, interaction_id: str, result: Outcome) -> None: ...
    def unresolved(self, scope_id: str) -> frozenset[str]: ...

class Environment(FrameSource, Protocol):
    def capabilities(self) -> frozenset[Op]: ...
    def send_once(self, interaction_id: str, permit: Permit) -> Receipt: ...
    def close(self) -> None: ...

class Executor(Protocol):
    def execute(self, permit: Permit, state: State) -> Receipt: ...
    def stop(self, session_id: str) -> None: ...

class Verifier(Protocol):
    def verify(self, step: Step, before: State, receipt: Receipt,
               after: tuple[State, ...]) -> Outcome: ...
    def goal_met(self, goal: GoalSpec, state: State, history: tuple[Outcome, ...]) -> bool: ...

class Recovery(Protocol):
    def decide(self, plan: Plan, state: State, result: Outcome) -> Literal[
        "observe", "replan", "skip", "handoff", "stop"
    ]: ...
```

**执行器内部约束。** `Permit` 不能由外部自行构造后直接使用。凭据表还绑定真实环境、账号分区、会话、规则版本、目标、计划、前后帧、当前控件与截止时间。坐标只在设备适配器内从新帧核实的控件得出。主循环与输入使用同一个串行执行者。停止信号在发送前直接读实时 `threading.Event`，不只看 `Context` 快照。耗时推理不能持有设备授权。

| 阶段 | 必须执行的检查 | 不通过时 |
|---|---|---|
| 观察 | 环境和授权有效、身份已人工核实或为模拟实例、画面尺寸及顶层遮挡明确 | 停止发令。敏感界面禁止进一步交给模型 |
| 计划与候选 | 目标在白名单，条件、任务开关与预算有效，无同业务键未决记录，选项与当前帧同源 | 记录未尝试或条件不满足，风险不明转人工 |
| 临发复核 | 对 `proposal.ref` 的原帧和更新的复核帧核对页面、意图、控件边界、费用、遮挡和上下文。只复核一次 | 一处变化立即废弃。禁止反复等到旧按钮重现后补点 |
| 占位与发送 | 本地事务按业务唯一键占位并提交，发送前再次检查停止、时效及授权，令牌仅消费一次。占位失败零输入 | 可证明未发出才记 `no`。写入后中断、RPC 超时或进程死亡均保留未决，禁止重发 |
| 验证与恢复 | 取动作之后的新帧，按业务条件和原目标分别核验。回放时也要通过检测器 | 暂时加载仅复采。证据矛盾、未决或高风险则冻结输入，交给人复核 |

业务唯一键按 `环境分区 + 角色分区 + 动作语义 + 目标实体 + 原业务基线` 确定。不能只用帧号、计划版本或本轮编号，否则重启和重新规划会绕过防重。对新技能，在独立测试库用唯一约束保护活动记录。对已有扣量流程保留原业务账本为唯一授权来源，接入既有 `record/reserve` 事件，避免双重扣次或用第二个库清除原有标记。证据库只追加关联事件。原业务不能保障结果不明时停止的分支暂不开放。网络交互无法仅靠本地 SQLite 保障端到端恰好一次，按最多发送一次并允许待核实设计。

**恢复策略。** 指纹由顶层页面、弹窗、稳定控件、规范化关键读数、目标实体与可见行组成。去除无关动画和装饰倒计时。计时本身是目标时保留其业务意义。在相同指纹上重复相同动作或出现 A→B→A 的无进展循环即停止输入。页面有实质变化才允许继续。显式身份验证、支付、账号变更、删除资产及未知高风险界面直接人工接管，禁止自动关闭、刷新、回退或让模型代答。人工恢复需重读未决项、重新识别会话与当前页、核实目标及权限，重新规划。不得执行接管前缓存的动作。

## 4. 记忆、人工纠正与本地训练

```python
@dataclass(frozen=True)
class Experience:
    evidence_id: str
    task_key: str
    scene: str
    skill_id: str
    control_id: str | None
    verdict: Literal["verified", "human_correction", "forbidden"]
    ui_rev: str
    rules_rev: str

@dataclass(frozen=True)
class Sample:
    grant_id: str
    episode_id: str
    interaction_id: str
    redacted_refs: tuple[str, ...]
    mask_rev: str
    label_rev: str

class Memory(Protocol):
    def retrieve(self, task_key: str, ui_rev: str, rules_rev: str,
                 features: tuple[float, ...], tokens: tuple[str, ...],
                 limit: int) -> tuple[Experience, ...]: ...
    def record(self, verified_or_reviewed: Experience) -> None: ...
    def revoke(self, grant_id: str) -> None: ...

class Training(Protocol):
    def ingest(self, sample: Sample) -> str: ...
    def prelabel(self, sample_id: str) -> str: ...
    def review(self, sample_id: str, revision: str, accepted: bool) -> None: ...
    def freeze(self, approved_ids: tuple[str, ...]) -> str: ...
    def train(self, dataset_rev: str, device: Literal["cuda", "mps", "cpu"]) -> str: ...
    def export_onnx(self, model_rev: str, opset: int) -> str: ...
    def evaluate(self, artifact_id: str, holdout_rev: str) -> str: ...
    def promote(self, artifact_id: str, approval_id: str) -> None: ...
    def rollback(self, previous_release: str) -> None: ...
```

- 记忆库实例绑定授权范围及账号分区。首版用 SQLite 存脱敏记录，按任务、版本和场景过滤后用图像感知哈希距离与中文 OCR 二元词组重合度排序，最多返回三条。后续用分类器倒数第二层向量与本地中文语义向量重排。可用余弦相似度按小规模精确检索，先测召回再引入向量索引。历史坐标、余额、价格和账号状态永不复用。冲突、已撤销或版本不符时返回空。禁止样例优先，人工更正经验证前只能提示。
- 示教事件记录原候选、选定控件、纠正原因、预期条件和人审版本，关联脱敏前后帧。先进入离线验证队列。新页面缺少已审定的策略时保持暂停，禁止一次框选后立即放权。
- `Training.ingest` 仅接收经过授权和遮罩审查的对象引用，不能读取原账号目录。独立进程消费冻结的数据版本，只生成候选产物。隔离评估集，验证通过且人工批准后原子切换本地清单。按运行固定模型版本，回滚同时恢复前处理、标签、阈值、规则兼容信息和检索索引。紧急停用立即取消尚未发出的候选。

## 5. 建议的独立配置

拟新增 `config/agent.json`。下列值表示交付时的默认关闭状态。缺文件或 `enabled=false` 沿用原入口，不初始化模型、训练库或额外线程。用户明确选择 Agent 时，配置损坏、授权缺失、非法模式、能力不匹配要阻止该次运行，不能自动改走正式执行。

```json
{
  "version": 1,
  "enabled": false,
  "mode": "shadow",
  "environment": "replay",
  "allowed_goals": ["queue.inspect"],
  "allowed_skills": ["notice.close", "drawer.open", "queue.read", "drawer.close"],
  "grant_id": null,
  "models": {"scene": false, "detector": false, "vlm": false},
  "memory": false,
  "collection": false,
  "training": false,
  "max_replans": 2,
  "max_inputs": 4,
  "max_samples_per_check": 4,
  "deadline_ms": 30000
}
```

`mode` 是权限等级，`environment` 是目标类型。`shadow` 只观察，不能调用 `send_once`。`replay` 只比对离线轨迹。`simulator` 仅向隔离的模拟状态机或本地测试页发送动作。`authorized_test` 以后单独开放已授权测试端。运行时取模式、环境能力、授权清单、技能及当前任务权限的交集。配置值不能扩展硬编码的敏感操作禁区。`grant_id` 只引用独立的本地授权记录，至少含适用环境、目的、范围和有效期。正式助手设置、训练许可和模型开关相互独立。采集与训练同时开启也不能使用未审定样本。
