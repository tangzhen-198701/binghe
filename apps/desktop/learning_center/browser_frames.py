"""Opt-in, window-only capture of a visible game in a Windows browser."""
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import sys
from tempfile import TemporaryDirectory

import numpy as np

from game_packs.sgbh.agent.screen_adapter import ScreenAdapter


class WindowChanged(RuntimeError):
    pass


def identify(hwnd):
    if sys.platform != "win32" or not hwnd:
        return None
    api = ctypes.windll.user32
    handle = wintypes.HWND(hwnd)
    if not api.IsWindowVisible(handle) or api.IsIconic(handle):
        return None
    name = ctypes.create_unicode_buffer(128)
    api.GetClassNameW(handle, name, len(name))
    if name.value != "Chrome_WidgetWin_1":
        return None
    title = ctypes.create_unicode_buffer(512)
    api.GetWindowTextW(handle, title, len(title))
    if not title.value.startswith("三国冰河时代") or not title.value.endswith(("Google Chrome", "Microsoft Edge")):
        return None
    pid = wintypes.DWORD()
    api.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    if pid.value:
        return BrowserWindow(hwnd, pid.value, title.value)


def windows():
    if sys.platform != "win32":
        return []
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum(hwnd, ctx):
        window = identify(hwnd)
        if window:
            found.append(window)
        return True

    ctypes.windll.user32.EnumWindows(enum, 0)
    return found


def _grab(hwnd):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum as Input, MaaWin32ScreencapMethodEnum as Capture
    from maa.toolkit import Toolkit
    with TemporaryDirectory() as tmp:
        if not Toolkit.init_option(tmp, {"logging": False}):
            raise WindowChanged()
        controller = Win32Controller(hwnd, screencap_method=Capture.FramePool,
                                     mouse_method=Input.Null, keyboard_method=Input.Null)
        try:
            if not controller.set_screenshot_use_raw_size(True) or not controller.post_connection().wait().succeeded:
                raise WindowChanged()
            job = controller.post_screencap().wait()
            if not job.succeeded:
                raise WindowChanged()
            return job.get().copy()
        finally:
            del controller


@dataclass(frozen=True)
class BrowserWindow:
    hwnd: int
    pid: int
    title: str

    def capture(self, profile=None):
        if not self.hwnd or identify(self.hwnd) != self:
            raise WindowChanged()
        try:
            pixels = _grab(self.hwnd)
            if (identify(self.hwnd) != self or pixels.ndim != 3 or pixels.shape[2] != 3
                    or pixels.dtype != np.uint8 or pixels.size > 48_000_000):
                raise WindowChanged()
        except (OSError, TypeError, RuntimeError) as error:
            raise WindowChanged() from error
        if not np.any(pixels[::8, ::8] > 30):
            raise WindowChanged()
        return ScreenAdapter(profile).adapt(pixels)
