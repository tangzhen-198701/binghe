"""Read-only preview of the standalone Windows 应用宝 WeChat game window."""
import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import PureWindowsPath
from types import SimpleNamespace
import sys

import numpy as np


def _game_title(title):
    return "".join(title.split()).replace("：", ":") in {"三国:冰河时代", "三国冰河时代"}


def _runtime_root():
    import winreg

    key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Androws"
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as reg:
                value = winreg.QueryValueEx(reg, "DisplayIcon")[0]
        except OSError:
            continue
        if not isinstance(value, str):
            continue
        icon = PureWindowsPath(value.removesuffix(",0").strip('"'))
        if icon.is_absolute() and icon.parent.name.casefold() == "application":
            return icon.parent.parent / "WmpfRuntime"
    raise RuntimeError("未识别应用宝安装目录，无法核验小游戏窗口")


def _trusted_host(path, root):
    # Exclude ordinary WeChat, the store itself, and browser tabs with a matching title.
    return (path.parent.parent.parent == root
            and path.parent.parent.name.replace(".", "").isdigit()
            and path.parent.name.casefold() == "runtime"
            and path.name.casefold() == "wechatappex.exe")


@dataclass(frozen=True)
class _Window:
    hwnd: int
    pid: int
    host: PureWindowsPath
    kind: str
    title: str
    width: int
    height: int
    minimized: bool


class _Windows:
    def __init__(self):
        self.root = _runtime_root()
        u = self.user = ctypes.WinDLL("user32", use_last_error=True)
        k = self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        u.EnumWindows.argtypes = [self.callback, wt.LPARAM]
        u.IsWindowVisible.argtypes = u.IsIconic.argtypes = [wt.HWND]
        u.GetWindowTextW.argtypes = u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]

    def _host(self, pid):
        handle = self.kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            name = ctypes.create_unicode_buffer(32768)
            length = wt.DWORD(len(name))
            if self.kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
                return PureWindowsPath(name.value)
        finally:
            self.kernel.CloseHandle(handle)

    def find(self):
        u = self.user
        handles = []

        @self.callback
        def collect(hwnd, _):
            handles.append(hwnd)
            return True

        if not u.EnumWindows(collect, 0):
            raise RuntimeError("读取应用宝窗口列表失败")
        matches = []
        for hwnd in handles:
            title = ctypes.create_unicode_buffer(256)
            if not u.IsWindowVisible(hwnd) or not u.GetWindowTextW(hwnd, title, len(title)):
                continue
            if not _game_title(title.value):
                continue
            pid = wt.DWORD()
            kind = ctypes.create_unicode_buffer(256)
            rect = wt.RECT()
            if not (u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    and u.GetClassNameW(hwnd, kind, len(kind))
                    and u.GetClientRect(hwnd, ctypes.byref(rect))):
                continue
            host = self._host(pid.value)
            if host and _trusted_host(host, self.root):
                matches.append(_Window(hwnd, pid.value, host, kind.value, title.value,
                                       rect.right, rect.bottom, bool(u.IsIconic(hwnd))))
        if not matches:
            raise RuntimeError("未找到可核验的应用宝微信小游戏，请打开独立的「三国：冰河时代」窗口")
        if len(matches) != 1:
            raise RuntimeError("发现多个应用宝游戏窗口，请只保留一个")
        window = matches[0]
        if window.minimized:
            raise RuntimeError("请先还原已最小化的应用宝游戏窗口")
        if window.height < 400 or not 0.42 <= window.width / window.height <= 0.68:
            raise RuntimeError("应用宝游戏窗口尺寸异常，请恢复正常竖屏大小")
        return window


def _connect(hwnd):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum
    from maa.toolkit import Toolkit

    if not Toolkit.init_option("."):
        raise RuntimeError("应用宝窗口采集组件初始化失败")
    # Never fall back to a capture of the desktop, even if FramePool is unsupported.
    try:
        ctrl = Win32Controller(hwnd, screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
                               mouse_method=MaaWin32InputMethodEnum.Null,
                               keyboard_method=MaaWin32InputMethodEnum.Null)
        if not ctrl.set_screenshot_use_raw_size(True) or not ctrl.post_connection().wait().succeeded:
            raise RuntimeError("窗口控制器连接失败")
    except (OSError, RuntimeError) as exc:
        raise RuntimeError("无法连接应用宝游戏窗口，当前系统或渲染方式可能不支持窗口采集") from exc
    return ctrl


class YingYongBaoWindow:
    """Capture the raw client image. No user input, window activation or game launch."""

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("应用宝窗口预览仅支持 Windows")
        self._windows = _Windows()
        self._target = self._windows.find()
        self.dev = SimpleNamespace(serial=f"应用宝 · {self._target.title}（只读）")
        self._ctrl = _connect(self._target.hwnd)

    def screen(self):
        if self._ctrl is None:
            raise RuntimeError("应用宝预览已关闭")
        if self._windows.find() != self._target:
            raise RuntimeError("应用宝窗口身份或尺寸已改变，请重新预览")
        try:
            job = self._ctrl.post_screencap().wait()
            if not job.succeeded:
                raise RuntimeError("截图作业未完成")
            image = job.get()
        except (OSError, RuntimeError) as exc:
            raise RuntimeError("应用宝窗口采集失败，当前渲染方式可能不支持窗口采集") from exc
        if self._windows.find() != self._target:
            raise RuntimeError("采集期间应用宝窗口发生变化，已丢弃截图")
        if (not isinstance(image, np.ndarray) or image.dtype != np.uint8 or image.ndim != 3
                or image.shape[2] != 3 or image.shape[0] < 400
                or abs(image.shape[1] / image.shape[0] - self._target.width / self._target.height) > .03):
            raise RuntimeError("应用宝窗口画面格式或尺寸异常")
        # Ignore the title bar and bottom controls when checking for black game surfaces.
        h, w = image.shape[:2]
        sample = image[h//5:h*4//5:8, w//10:w*9//10:8]
        if (sample.max(axis=2) > 12).mean() < .06 or sample.std(axis=(0, 1)).max() < 2:
            raise RuntimeError("应用宝游戏画面黑屏或空白，当前渲染方式可能不支持窗口采集")
        return image.copy()

    def close(self):
        # Maa's controller owns its native handle and destroys it on release.
        self._ctrl = None
