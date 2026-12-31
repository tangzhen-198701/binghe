# 在 Mac 上打开冰河助手

当前交付的是带启动脚本的源码包，适配目标为 macOS 14 或更高版本、Apple 芯片或 Intel。尚待 Mac 实机验证。解压到本机可写目录，保留整个文件夹，尽量不要放在云盘同步目录。第一次启动需要联网安装 Python 依赖，后续可离线使用模拟学习功能。

## 首次启动

1. 从 [Python 官网](https://www.python.org/downloads/macos/) 安装带 Tk 的标准 Python 3.13 或 3.12 macOS 版。已装其中一个且包含 Tk 8.6 即可。
2. 双击 `learn.command` 打开学习中心，或双击 `start.command` 打开主助手。等终端准备好项目自己的 `.venv`，窗口使用时保留终端。这里只安装客户端依赖，不安装训练模型。
3. 如果 Finder 未关联脚本或 Git 检出后缺少执行权限，在终端输入 `cd `（含末尾空格），把解压的项目文件夹拖进去，回车，然后按需运行下面的命令。仅运行来自可信来源的代码。

```bash
bash start.command --check
bash learn.command
bash start.command
```

自检会创建空闲主窗口、两款游戏的临时档案并调用系统中文 OCR。找到系统字体时还会生成中文数字样图核对读数。它不连接真实账号，不读取已有学习库，也不采集屏幕。自检失败时保留终端报错，先不要执行游戏任务。

## 离线学习

在学习中心点「切换档案」，选游戏后填写本地账号和角色代号，按需授权。三国可用模拟示教、样本审核和本地 PNG 回放。无尽冬日保留库存离线用例。学习中心的实时「选择浏览器窗口」、主助手的 PC 前台和应用宝画面采集仍限 Windows。

训练是可选功能，继续使用单独配置的 `.venv-training/bin/python` 或指定的训练解释器。启动包没有附带 PyTorch、用户训练快照或模型。

## 可选网页模式

安装 Node.js 24、pnpm 11 和 Google Chrome，把 Chrome 放在系统「应用程序」目录。在项目目录执行一次以下命令安装锁文件指定的网页依赖。

```bash
bash start.command --web-setup
```

重新打开主助手，在运行设置中选择网页模式。通过「多账号轮转」逐个手动登录并核对角色，关闭对应登录窗口后先做「只读检查连接」。可视网页和无窗口网页沿用专用 Chrome 目录。

仅使用安卓 USB 只读预览时，先运行 `bash start.command --usb-setup`。还需要已授权的安卓设备和可用的本机 ADB 服务。打开学习中心和网页模式均无需安装 USB 组件。

Mac 的中文识别接入 [Apple Vision](https://developer.apple.com/documentation/vision/recognizing-text-in-images)，与 Windows 使用的 WinRT 可能出现分行、坐标和数值差异。自检不能验证每个游戏场景。请先核对截图、队列、资源数和角色，未经验证不要在真实账号上自动操作。

## 账号与数据

- Mac 的浏览器目录位于 `~/Library/Application Support/IceAgeAutoCompanion/`。单账号使用 `Chrome`，轮转账号分别使用 `DualLoginTest/A`、`DualLoginTest/B` 等子目录。
- 安装包不含本机账号、登录态、运行日志、私有采集模板、防重状态或训练数据。部分旧任务需要自行采集的 `profiles` 模板。新安装不会继承旧电脑的未决记录，切勿在两台电脑上同时运行同一账号。跨机继续运行前先核对旧电脑待确认的操作。
- 不要复制 Windows 的 `.venv`、`node_modules` 或 Chrome 登录目录。保留原电脑上的 `profiles`、`debug` 等本地数据，不要覆盖或清空。移动项目后如虚拟环境失效，请用新目录重新解压启动。
- 开发者可用 `python scripts/release.py --macos` 生成 `dist/IceAgeAutoCompanion-macOS.zip`。从完整仓库运行 `pnpm run setup` 时也会使用 Mac 依赖清单。
