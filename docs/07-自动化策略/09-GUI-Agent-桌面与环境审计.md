# GUI Agent 附录 · 桌面、设备与环境边界

[一期分析与架构设计](08-GUI-Agent-一期分析与架构设计.md) · [本章目录](00-README.md) · [跨平台与多渠道适配方案](05-跨平台与多渠道适配方案.md)

**优先复用现有浏览器取图和坐标校准。** 新增只读观察器时，直接接收设备层已经取到的同一帧。计划执行、奏报扫描和入场处理都有可能发送输入。只有测试环境的受限执行器可以把已审核的候选动作转成设备命令。

本文依据当前工作树静态核对。下文按目录简写文件名。未启动游戏、登录账号、连接设备或实测并发。

## 1. 谁启动了这一轮

| 边界 | 现有调用和数据 | 接入建议 |
|---|---|---|
| 启动 | 根目录 `start.cmd` 检查工作区依赖和虚拟环境。经 `pnpm start`、`apps/desktop/package.json`、`scripts/python.mjs start` 到 `scripts/desktop.py`，设置三个源码搜索路径和崩溃日志，再用 `runpy` 进入 [app.py](../../apps/desktop/sgbh_ui/app.py) 的 Tk 主循环。 | 保持入口不变。离线 Agent 另设 CLI，避免导入 `app.py` 时初始化日志、切换工作目录和创建 `profiles/`。 |
| 配置 | `App.__init__` 从 `profiles/tasks.json` 的“贼寇”条目恢复 `desktop_plan` 和 `desktop_poll`。核对 `packages/core/game_packs/sgbh/policies/plan_settings.py` 的 `plan_rows`、`poll_options` 和桌面 `task_board.py` 的 `TaskBoard.selected`、`poll_board.py` 的 `PollBoard.selection`。 | 复用排序、子项展开和旧配置迁移。保存时不要把折叠误作停用。轮询启用同盟但取消自动同盟战争可触发停止集结，不能简单按未勾选跳过。 |
| 确认 | 主窗 `App.open_rotation` → [RotationPanel.start](../../apps/desktop/rotation_panel.py) → `App.run(False, rotation=…)` → `App.run_web` → `RotationPanel.launch`。即使只选一个账号也走这条路径。面板核对本地目录、询问执行确认并深拷贝任务。 | 以后另传独立的 Agent 设置快照、获准的测试环境标识和技能范围。保留 `Gameplay.for_task` 计算的实际限制，避免按提示文字重建权限。 |
| 调度 | [account_pool.py](../../apps/desktop/account_pool.py) 的 `supervise` → [rotation.rotate](../../packages/core/scheduler/rotation.py) → `account_pool.turn`。线程池按并发限额错峰拉起每号独立的 Python 子进程。正常结束可冷却后回到队尾，抛错的账号本批暂停。 | 复用这一个调度器。推理用有界队列，结果必须匹配工作进程的会话和帧。切号、超时或停止后丢掉迟到结果，严禁另一线程同时操作游戏。 |
| 账号执行 | [account_worker.run](../../apps/desktop/account_worker.py) 核对 `ICE_ROTATION_KEY` 和重载规则的 `repr(policy)`，设置 `rotation.account_state`。随后检查 `poll_clock.skip_browser`，进入 `rule_session`、`home_session` 和 `BrowserConnection("background", headless=…, log_dir=log_dir)`，调用 `wait_ready`。常规任务再走 `DesktopExecutor.execute_plan(single_round=True)`，继承自 [TaskExecutor](../../packages/core/game_packs/sgbh/execution/plan_executor.py)。 | 只读分支在正式任务准备之前分流。目录存在及取图成功只证明可取帧，角色仍需人工核验。角色、环境、授权范围未确认时不能进入 Agent 执行分支。 |

模板根目录依旧是 `profiles/`。轮转账号使用 `profiles/accounts/<key>/` 下的 `tasks.json`、`runs.db`、`daily/history.db`、`last_poll` 和日志。Chrome 另用系统本地应用数据目录。账号备注可修改或重复，不能用作状态主键。旧目录的额度和待核实记录不会自动带入轮转账号，切换入口前须人工核对未决操作。Agent 的训练库和回放库应独立放置，不能直接打开生产数据库写入。

轮询有三个时间尺度。调度器控制账号冷却，worker 依据 `last_poll` 与 `poll_interval_seconds` 决定本轮是否传入轮询，`poll_clock.waiting/run_check` 另查单项时间。只有满足条件的纯轮询计划才可能在连接前跳过。不能把“本轮进程正常退出”解释成“所有任务都已完成”。

命令行还保留两条独立路径。`scripts/run_daily.py` 直接创建 `Daily` 和浏览器，预览也会连接网页。`scripts/auto.mjs` 调度 `scripts/raid_round.py`，`GuardedRules` 以 `dispatch.pending` 文件保护出征。桌面走 [runner.DesktopRules](../../packages/core/game_packs/sgbh/execution/runner.py) 的 SQLite 表 `report_pending`。两类记录各有归属，Agent 不应代为清除或在失败后改走另一入口重试。

## 2. 从实际画布到一次点击

1. **连接。** [browser_connection.py](../../packages/device/browser_connection.py) 的 `BrowserConnection.request` 以锁串行发送 JSON 行并读取 `ICE_RPC`。网页后端是 [web_worker.mjs](../../packages/device/web_worker.mjs) 的 `handle`，由 [web_launch.mjs](../../packages/device/web_launch.mjs) 的 `launchDedicated` 启动 Playwright 持久化 Chrome。可视与无窗口都由 Python 的 `background` 分支管理，登录模式禁止游戏点击。工作进程固定检查游戏地址，不能把任意 URL 交给模型切换。
2. **定位与取图。** `gameSurface` 遍历框架内接近 9∶16 的可见范围候选画布，按高度选取。 [web_capture.mjs](../../packages/device/web_capture.mjs) 的 `GameCapture.capture` 前后测量位置，`canvasPixels` 检查遮挡并优先直读画布。特定脚本求值器不可用时才走 CDP 路径，可回退到合成截图后本地裁剪。连续慢帧、超时、内存不足可使目标高度从 1920 降至 1280。目标高度不能代表真实原图细节。
3. **像素。** Node 写临时 PNG，Python `screen(game_only=True)` 解码、检查尺寸及有效区域。`capture_game` 返回 [GameFrame](../../packages/device/browser_connection.py)，标准视图为 BGR 的 476×846，`native` 是输出画面，合成小图放大时 `source_pixels` 保留原始裁剪。`daily.Reader.labels` 优先用 `native`，`read` 经 `text_pixels` 将区域的两端映射至源像素。数组切片可能丢失元数据。多次缩放同一帧不能算多帧核验。
4. **输入。** `Daily._click` → `BrowserConnection.click_game` 校验局部坐标和就绪状态，转换到兼容坐标 → `click` → Node `handle` → `GameCapture.inputPoint` 检查画布是否移动，换算成网页坐标，再交给鼠标。偏移只应由适配器处理。旧的 `runner.cycle`、`rogue.ReportView.click` 还直接调用 `phone.click`。滚动、城内移动及滑块走 `request`，如 `scrollQuest`、`cityView`、`quantityDrag`。
5. **缺口。** 现有就绪标记允许同一布局上连续输入。即使布局未变，游戏内弹窗也可能改变点击含义。仅代理 `click_game` 无法约束全部路径。新执行器只向技能提供白名单操作，按“会话、帧序号、控件、动作”核验并一次性使用。执行前重读顶层界面，执行后必须取新帧。不同进程的 `frame.metadata["frame_id"]` 可能重号。

合成路径的临时 PNG 可能含完整标签页。训练采集只能从裁剪后的内存帧开始，先检查授权和隐私遮罩，再持久化。禁收登录、身份验证、聊天、支付和来源无法核实的画面。临时目录、缓存截图和浏览器用户数据目录都不作为语料源。

## 3. 哪些接口不能当作纯观察

| 现有入口 | 实际行为 | 设计约束 |
|---|---|---|
| `RotationPanel.preview`、主窗 `App.run(True)` | 前者连接、取图后退出，后者对普通计划只预览首组。主窗会先 `commit` 保存设置。网页取图本身可能调整显示密度、滚动条或门户浮件样式。 | 区分“不发游戏输入”和“完全离线”。严格离线只接收样例。观察器不要复用 GUI 的保存或连接动作。 |
| `App.run(True, scan=True)`、`HeroPanel.scan` | 前者经 `runner.run_report`、`rogue.run_rogue` 调用 [quest.read_task](../../packages/core/game_packs/sgbh/tasks/report/quest.py) 的 `navigate=False` 分支，仍可开关面板、切页和滚动。后者启动独立 worker，经 `hero_walk.scan_account(force=True)` 进入列表和详情。 | “不领奖、不消耗”仍可能有界面输入。两者都不能直接作为零输入观察器。 |
| `TaskExecutor._execute_plan` 的 `before_step` | 调用前可能已运行 `extra_tasks.prepare_start` 和自动武将扫描。[StartupPrompts.capture](../../packages/core/game_packs/sgbh/navigation/startup_prompts.py) 会对已知提示双帧核实后操作。 | 回调适合记录分组，不能充当全程总开关。独立观察模式应在调用执行器前分流。 |
| [Daily.frame](../../packages/core/game_packs/sgbh/tasks/daily/daily.py)、`rogue.run_rogue` 内的 `report_frame` | 正式模式下可由 `PromotionGuard.clear`、`MutualHelp.check` 处理推广、互助或免费按钮，奏报还可能退商城。 | 从设备层单独提供只有取图方法的对象。保留原 `GameDevice` 与老调用者，不向模型传递有 `request`、`click` 或 `tap` 的对象。 |

**恢复边界。** [web_ready.wait_ready](../../packages/core/game_packs/sgbh/navigation/web_ready.py) 使用 120 秒等待窗口，后台页崩溃可重建一次并重置窗口。显式允许时仅处理经核对的网络重试提示。`TaskExecutor.restore_map` 可尝试已知返回路径、刷新及入场提示，刷新后持续截图超时会等到停止或恢复。`account_pool.turn` 超时时发送 `T` 并关闭输入，随后等待子进程退出，属于协作中断。新路径需设置跨重建的总截止时间和重规划上限。未知高风险场景应直接上报、暂停并保留未决记录，禁止自动刷新、关闭或重新提交。轮转 worker 退出会关闭浏览器，应给人工接管另设暂停和恢复交互，明确重新打开后先核对现场。

## 4. 后续改动和验证落点

| 范围 | 保留和增量变更 | 可复用的测试或样例 |
|---|---|---|
| 人工模板、示教 | `packages/device/device.py` 的 `Vision.preflight/has/number` 和 `runner.cycle` 可复用。当前 `app.select`、`capture_picker.pick` 有框选代码，未见主窗绑定。后续独立示教入口在已脱敏的静帧上框选，记录前置页面、目标与预期结果，审核后再加入技能。 | `apps/desktop/tests/test_flow.py`、`test_picker.py`，`packages/device/tests/test_device.py` |
| 账号与中断 | 复用 `RotationPanel.launch` 的快照和 `account_worker.run` 的再核验。新增测试覆盖两个 worker 同帧号、停止时推理未返回、提交后连接断开、人工接管后重启。 | `apps/desktop/tests/test_account_pool.py`、`test_workflow.py`、`test_web_ready.py` |
| 网页与模拟 | 保留生产地址检查。自建测试页单独注入临时浏览器上下文，先拦截网络，再返回本地画布。复用 `scripts/replay_daily.py` 的视口变化思路，改为只有匹配预期动作才推进帧，轨迹外动作直接拒绝。 | `packages/device/tests/test_game_frame.py`、`capture.test.mjs`、`rotation_fixture.mjs`，`scripts/check_rotation_offline.py` |
| Windows、macOS、Linux | `web_launch.profileDirectory` 有非 Windows 单目录分支，多账号仍限 Windows。`account_pool.open_account/profile`、`scripts/auto.mjs`、WinRT 依赖需按平台拆分。先沿用 `TaskExecutor.reader_factory`，再覆盖 `rogue.py`、`home_actions.py` 中直接创建的 `Reader()`。 | `packages/device/tests/test_web.py`、`capture.test.mjs`，`packages/core/tests/test_daily.py` |
| 安卓与应用宝 | `connection_modes.Target.runs_tasks` 仅允许两种网页模式。`usb_preview.UsbPreview` 只允许单台已授权 USB 真机单次取图，排除模拟器及网络设备。`yingyongbao.YingYongBaoWindow` 使用 FramePool 且禁用键鼠。旧 `device.Phone` 有 ADB 点击能力，不能直接视为已获授权。为模拟器另建测试适配器，校验设备、包、窗口、方向、安全区域和前台状态。 | `packages/device/tests/test_usb_preview.py`、`test_yingyongbao.py`，`apps/desktop/tests/test_connection_modes.py` |

**日志与发布。** `account_worker.run` 把 `state/logs` 传给 `diagnostics.configure` 和 `BrowserConnection`，轮转账号的 `browser-worker.log` 独立存放。未传 `log_dir` 时浏览器仍用项目 `logs/`。`account_logs.turn_log` 负责桌面日志，`DesktopExecutor.report_writer` 受 `config/development.json` 与目录校验控制，`devtools/round_file.py` 输出 HTML。日志中的路径、备注和原始 OCR 文本需另行脱敏。沿用导出失败不重跑任务的行为。新增目录、可选依赖及模型清单需同步检查 `scripts/release.py` 的打包白名单，该脚本未收录本地 `profiles/` 和开发工具目录。

**测试入口。** `pnpm run check` 执行工作区构建和测试，不包含根目录 `scripts/tests` 的全部检查，后者应单独发现。切勿对整个仓库无差别发现测试，`scripts/test_live.py` 和 `test_live_integration.py` 在模块顶层连接真实窗口。`check-training.cmd` 调用的 `scripts/devtools/check_training.py` 会执行游戏领兵续训。模型评估应复用离线的 `scripts/devtools/check_recognition.py`。本次离线回归和跳过项见[主报告](08-GUI-Agent-一期分析与架构设计.md)。
