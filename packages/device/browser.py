import ctypes
from ctypes import wintypes
from types import SimpleNamespace

from maa.controller import Win32Controller

from device import Phone
from sgbh_adapter import BROWSER_TITLE
from maa.toolkit import Toolkit


class BrowserWindow(Phone):
    """Use Maa's Win32 controller with an explicitly selected game window."""

    def __init__(self):
        self.api = ctypes.WinDLL("user32", use_last_error=True)
        self.api.GetForegroundWindow.restype = wintypes.HWND
        self.api.IsWindowVisible.argtypes = [wintypes.HWND]
        self.api.IsWindow.argtypes = [wintypes.HWND]
        self.api.IsIconic.argtypes = [wintypes.HWND]
        self.api.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.api.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        found = []

        def inspect(hwnd, _):
            if self.api.IsWindowVisible(hwnd) and self.valid(hwnd):
                found.append(hwnd)
            return True

        callback = callback_type(inspect)
        self.api.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
        self.api.EnumWindows(callback, 0)
        if len(found) != 1:
            raise RuntimeError(f"请在 Chrome 或 Edge 中仅打开一个标题包含{BROWSER_TITLE}的窗口，并选中游戏标签页")
        self.hwnd = found[0]
        self.dev = SimpleNamespace(serial=f"PC browser {self.hwnd}")
        if not Toolkit.init_option("."):
            raise RuntimeError("Maa 初始化失败")
        self.ctrl = Win32Controller(self.hwnd)
        self.ctrl.set_screenshot_use_raw_size(True)
        if not self.ctrl.post_connection().wait().succeeded:
            raise RuntimeError("浏览器窗口连接失败")

    def valid(self, hwnd):
        title = ctypes.create_unicode_buffer(512)
        kind = ctypes.create_unicode_buffer(128)
        self.api.GetWindowTextW(hwnd, title, len(title))
        self.api.GetClassNameW(hwnd, kind, len(kind))
        return (BROWSER_TITLE in title.value
                and kind.value == "Chrome_WidgetWin_1")

    def check(self):
        if not self.api.IsWindow(self.hwnd) or not self.valid(self.hwnd):
            raise RuntimeError("游戏窗口已关闭或切换标签，请重新连接")
        if self.api.IsIconic(self.hwnd):
            raise RuntimeError("请恢复游戏浏览器窗口")

    def click(self, x, y):
        self.check()
        if self.api.GetForegroundWindow() != self.hwnd:
            raise RuntimeError("PC 前台模式失去焦点，已阻止点击。请在确认后 5 秒内切回游戏，或改选「可视网页」。")
        super().click(x, y)

