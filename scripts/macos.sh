#!/bin/bash
# Shared bootstrap for Finder, Terminal and pnpm. Supports macOS's Bash 3.2.
set -eu
cd "$(dirname "$0")/.."

fail() {
    printf '冰河助手 · %s\n' "$1" >&2
    exit 1
}

[ "$(uname -s)" = Darwin ] || fail "这是 macOS 启动入口。Windows 请使用 start.cmd 或 learn.cmd。"
export PATH="/Library/Frameworks/Python.framework/Versions/3.13/bin:/Library/Frameworks/Python.framework/Versions/3.12/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONUTF8=1
unset PYTHONHOME PYTHONPATH
action="$1"
shift
python=.venv/bin/python
requirements=requirements-macos.txt
stamp=.venv/ice-macos-requirements.txt

has_tk() {
    "$1" -c 'import sys, tkinter as tk; sys.exit(sys.version_info[:2] not in ((3, 12), (3, 13)) or tk.TkVersion < 8.6)' >/dev/null 2>&1
}

if [ ! -x "$python" ]; then
    [ ! -e .venv ] || fail "已有 .venv 不适用于 macOS。请在新目录解压或先移走旧虚拟环境。"
    for candidate in python3.13 python3.12 python3; do
        path="$(command -v "$candidate" || true)"
        if [ -n "$path" ] && [ "$path" != /usr/bin/python3 ] && has_tk "$path"; then
            "$path" -m venv .venv
            break
        fi
    done
    [ -x "$python" ] || fail "请从 python.org 安装带 Tk 的 Python 3.13 或 3.12 macOS 版，再重新打开。"
fi
has_tk "$python" || fail "当前 .venv 缺少 Tk 8.6 或 Python 版本不匹配。请用 Python 3.13 或 3.12 在新目录启动。"

if [ "$action" = setup ] || ! cmp -s "$requirements" "$stamp" ||
   ! "$python" -c 'import cv2, numpy, PIL.ImageTk, Vision' >/dev/null 2>&1; then
    echo '正在为当前目录准备 Mac 依赖，首次需要联网。不会安装训练模型。'
    "$python" -m pip install --disable-pip-version-check --only-binary=numpy,opencv-python-headless,Pillow,pyobjc-core -r "$requirements"
    "$python" -c 'import cv2, numpy, PIL.ImageTk, Vision'
    cp "$requirements" "$stamp"
fi

case "$action" in
    setup) exit 0 ;;
    learn) exec "$python" scripts/learning_center.py "$@" ;;
    start)
        case "${1:-}" in
            --check) exec "$python" scripts/check_macos.py ;;
            --usb-setup)
                "$python" -m pip install --disable-pip-version-check 'adbutils==2.12.0'
                "$python" -c 'from adbutils import AdbClient'
                echo "USB 预览依赖准备完成。请另行确认本机 ADB 服务和手机授权。"
                exit 0 ;;
            --web-setup)
                command -v node >/dev/null && command -v pnpm >/dev/null ||
                    fail "网页模式需要 Node.js 24 和 pnpm 11，请安装后重试。"
                pnpm install --frozen-lockfile
                [ -x '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' ] ||
                    fail "请把 Google Chrome 安装到「应用程序」文件夹。"
                echo "网页依赖准备完成。"
                exit 0 ;;
        esac
        exec "$python" -u -X faulthandler scripts/desktop.py "$@" ;;
    *) fail "未知启动方式" ;;
esac
