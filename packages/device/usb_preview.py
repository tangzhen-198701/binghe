"""Single read-only screenshot from one local, USB-connected Android device.

Verifying a WeChat or Alipay window cannot identify the mini-game inside it.
The caller must request confirmation before each screen capture.
"""
import re
from types import SimpleNamespace

import cv2
import numpy as np


_HOSTS = {"alipay": "com.eg.android.AlipayGphone", "wechat": "com.tencent.mm"}
_LABELS = {"alipay": "支付宝", "wechat": "微信", "app": "独立 App"}
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")


class _Unavailable(RuntimeError):
    """Only local, non-identifying messages may reach the preview UI."""


def _package(channel, package):
    if channel in _HOSTS:
        if package not in (None, "", _HOSTS[channel]):
            raise ValueError("微信和支付宝渠道不能更换宿主包名")
        return _HOSTS[channel]
    if channel != "app":
        raise ValueError("未知安卓预览渠道")
    if not isinstance(package, str) or len(package) > 255 or not _PACKAGE.fullmatch(package):
        raise ValueError("请填写独立游戏 App 的完整安卓包名")
    if (package in _HOSTS.values()
            or package.startswith(("android.", "com.android.", "com.google.android."))):
        raise ValueError("独立游戏 App 不能选择系统应用、微信或支付宝")
    return package


def _only_usb(client):
    devices = client.list(extended=True)
    if len(devices) != 1 or devices[0].state != "device":
        raise _Unavailable("请只连接一台已授权 USB 调试的安卓真机")
    info = devices[0]
    if (not info.transport_id or info.transport_id < 1 or not info.serial
            or ":" in info.serial or info.serial.startswith("emulator-")):
        raise _Unavailable("无法核验 USB 真机，请使用 USB 数据线直连")
    # Windows adb devices -l may omit the usb: tag. Ask the local server to
    # select its USB transport explicitly, never falling back to TCP or Wi-Fi.
    with client.make_connection() as connection:
        connection.send_command("host-usb:get-serialno")
        connection.check_okay()
        if connection.read_string_block() != info.serial:
            raise _Unavailable("USB 设备已变化，请重新预览")
    return info.serial, info.transport_id


def _foreground(device, package):
    power = device.shell("dumpsys power | grep 'mWakefulness='", timeout=4)
    policy = device.shell(["dumpsys", "window", "policy"], timeout=4)
    locked = re.findall(
        r"\b(?:showing|mShowingLockscreen|mKeyguardShowing|isStatusBarKeyguard)=(true|false)\b",
        policy,
    )
    if not re.search(r"\bmWakefulness=Awake\b", power) or not locked or "true" in locked:
        raise _Unavailable("无法确认手机已亮屏解锁，请先解锁并保持游戏在前台")
    # app_current() can fall back to a resumed app behind a dialog. Require
    # the actual focused window, including its token, user and activity.
    focus = device.shell("dumpsys window | grep 'mCurrentFocus='", timeout=4).strip()
    match = re.fullmatch(r"mCurrentFocus=Window\{\S+ u\d+ ([\w.]+)/[^\s}]+\}", focus)
    if not match or match[1] != package:
        raise _Unavailable("无法确认所选应用在前台，请关闭遮挡并打开游戏后重试")
    return focus


class UsbPreview:
    def __init__(self, channel, package=None):
        self._package = _package(channel, package)
        self._app = channel == "app"
        self.dev = SimpleNamespace(serial=f"安卓 USB · {_LABELS[channel]}（只读）")
        self._closed = False

    @property
    def closed(self):
        return self._closed

    def screen(self):
        if self._closed:
            raise _Unavailable("本次安卓只读预览已结束，请重新发起预览")
        self._closed = True
        try:
            from adbutils import AdbClient
        except ImportError:
            import sys
            setup = "bash start.command --usb-setup" if sys.platform == "darwin" else "pnpm run setup"
            raise _Unavailable(f"缺少 USB 预览依赖，请运行 {setup}") from None
        try:
            client = AdbClient(host="127.0.0.1", port=5037, socket_timeout=5)
            identity = _only_usb(client)
            device = client.device(transport_id=identity[1])
            if self._app:
                packages = device.shell(["pm", "list", "packages", "-3", self._package], timeout=4)
                if f"package:{self._package}" not in packages.splitlines():
                    raise _Unavailable("无法确认该包名是已安装的第三方 App")
            before = _foreground(device, self._package)
            # Same in-memory command as adbutils.screenshot(), with an explicit
            # short timeout and no black-frame fallback on a decoding error.
            raw = device.shell(["screencap", "-p"], encoding=None, timeout=8)
            if _foreground(device, self._package) != before or _only_usb(client) != identity:
                raise _Unavailable("截图期间设备或前台窗口变化，已丢弃画面")
            image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        except _Unavailable:
            raise
        except Exception:
            # Native ADB failures can contain device IDs or focused app details.
            raise _Unavailable("安卓 USB 读取失败，请检查真机连接、授权及截图权限") from None
        if image is None or min(image.shape[:2]) < 64:
            raise _Unavailable("未取得有效安卓截图")
        h, w = image.shape[:2]
        sample = image[h//5:h*4//5:8, w//10:w*9//10:8]
        if (sample.max(axis=2) > 12).mean() < .06 or sample.std(axis=(0, 1)).max() < 2:
            raise _Unavailable("安卓游戏画面黑屏或空白，应用可能不允许截图")
        return image

    def close(self):
        self._closed = True
