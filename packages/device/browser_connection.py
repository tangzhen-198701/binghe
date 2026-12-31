"""Keep Maa native window capture outside the Tk desktop process."""
import json
from itertools import count
from numbers import Real
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np


# Only the old desktop screenshot and the worker RPC use this toolbar offset.
# Game coordinates are local to the calibrated area in both web modes.
from sgbh_adapter import GAME_LEFT, GAME_SIZE, GAME_TOP
GAME_AREA = (slice(GAME_TOP, GAME_TOP + GAME_SIZE[1]), slice(GAME_LEFT, GAME_LEFT + GAME_SIZE[0]))


class LoginRequired(RuntimeError):
    """The dedicated browser redirected away from the game."""


class PageCrashed(RuntimeError):
    """The game renderer is gone. Never replay an input RPC."""


class PageLoading(RuntimeError):
    """Transient, read-only web capture failure."""


class CaptureTimeout(PageLoading):
    """Timed out getting a fresh frame, not a login or account error."""


class GameFrame(np.ndarray):
    """One capture, with a calibrated OpenCV view and its original OCR pixels.

    Slices and transformed arrays intentionally do not inherit the full image.
    """
    _ids = count(1)

    def __new__(cls, native, *, source=None, method=None, started=None):
        # Composite captures are already cropped to the game. Never retain the full browser surface.
        source = native if source is None else source
        view = cv2.resize(source,GAME_SIZE,interpolation=cv2.INTER_LANCZOS4).view(cls)
        view.native = native
        view.source_pixels = source
        view.metadata = dict(frame_id=next(cls._ids), captured_at=time.time(),
                             source=method, source_size=source.shape[1::-1],
                             output_size=native.shape[1::-1],
                             elapsed_ms=round((time.monotonic()-started)*1000) if started else None)
        return view


class BrowserConnection:
    headless = False
    quality_log = None
    last_quality = None
    latest_frame = None
    _game_ready = False

    def report_quality(self, result):
        width,height = result["width"],result["height"]
        backing = result.get("backing")
        quality = (width,height,backing,result.get("reason"),result.get("source"))
        if quality == self.last_quality:
            return
        changed_reason = not self.last_quality or self.last_quality[3] != result.get('reason')
        self.last_quality = quality
        w,h = backing or (width,height)
        grade = ("超清" if min(w,width)>=1080 and min(h,height)>=1920 else
                 "高清" if min(w,width)>=720 and min(h,height)>=1280 else "原图不足高清")
        name = "无窗口网页" if self.headless else "可视网页"
        message = f"{name} · {grade} · 输出截图 {width}×{height}，按钮定位 {GAME_SIZE[0]}×{GAME_SIZE[1]}"
        if result.get("source"):
            message += " · " + result["source"]
        if changed_reason and result.get("reason"):
            message += f" · 因{result['reason']}自动降级"
        if backing:
            label = "原始裁剪" if "surface" in result else "游戏画布"
            message += f" · {label} {backing[0]}×{backing[1]}"
            if backing[1] < height-8:
                message += "（文字细节受原画布限制）"
        if self.quality_log:
            self.quality_log(message)
        elif hasattr(self, "log"):
            print(message,file=self.log,flush=True)

    def __init__(self, mode="desktop", *, headless=False, log_dir=None):
        if type(headless) is not bool or (headless and mode != "background"):
            raise ValueError("无窗口模式仅支持自动任务，不能打开登录页或桌面")
        self.headless = headless
        self.mode = mode
        self.directory = tempfile.TemporaryDirectory(prefix='ice-browser-')
        log_dir = Path(log_dir) if log_dir is not None else Path(__file__).resolve().parents[2] / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log = (log_dir / "browser-worker.log").open("a", encoding="utf8")
        worker = [sys.executable, "-u", str(Path(__file__).with_name("browser_worker.py"))]
        if mode in ("login", "background"):
            worker = ["node", str(Path(__file__).with_name("web_worker.mjs"))]
        self.process = subprocess.Popen(worker,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if mode in ('login','background','yingyongbao') else 0,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,encoding='utf8')
        self.messages=queue.Queue()
        self.lock=threading.Lock()
        self.closed=False
        def read():
            for line in self.process.stdout:
                if line.startswith('ICE_RPC '):
                    self.messages.put(json.loads(line[8:]))
            self.messages.put({"error": f"浏览器原生控制进程退出，主窗口已保留。详情见 {self.log.name}"})
        threading.Thread(target=read,daemon=True).start()
        try:
            self.dev=SimpleNamespace(serial=self.request('connect', mode="headless" if headless else mode))
        except Exception:
            self.close()
            raise

    def request(self,command,**params):
        if self.mode == "yingyongbao" and command not in ("connect", "screen"):
            raise RuntimeError("应用宝仅支持只读预览")
        with self.lock:
            if self.closed: raise RuntimeError('浏览器连接已关闭，请重新连接')
            try:
                self.process.stdin.write(json.dumps(dict(command=command,**params))+'\n')
                self.process.stdin.flush()
                result=self.messages.get(timeout=60 if command == "scrollQuest" else 30)
            except (OSError,queue.Empty) as error:
                self.close()
                raise RuntimeError(f"浏览器控制超时或退出，请重新连接。详情见 {self.log.name}") from error
            if 'error' in result:
                if result.get('code') == 'PAGE_CRASHED':
                    raise PageCrashed(result['error'])
                if self.mode == "background" and result.get("code") == "LOGIN_REQUIRED":
                    raise LoginRequired(result["error"])
                if command == "screen" and result.get("code") == "CAPTURE_TIMEOUT":
                    raise CaptureTimeout(result["error"])
                if command == "screen" and "frame was detached" in result["error"].lower():
                    # Navigation may replace the iframe while its canvases are
                    # enumerated. Only a fresh read is safe to retry.
                    raise PageLoading("游戏画面正在切换，等待页面就绪")
                if command == "screen" and "等待页面就绪" in result["error"]:
                    raise PageLoading(result["error"])
                raise RuntimeError(result["error"])
            return result['value']

    def set_mode(self, mode):
        if self.mode == "yingyongbao" or mode == "yingyongbao":
            raise ValueError("应用宝预览需要单独连接")
        if self.headless and mode != "background":
            raise ValueError("无窗口连接不能切换到可见网页或登录模式")
        self._game_ready = False
        try:
            self.dev.serial = self.request("mode", mode="headless" if self.headless else mode)
        except Exception:
            # A failed mode change leaves the worker's input permissions uncertain.
            self.close()
            raise
        if self.mode != mode:
            self.latest_frame = None
            self.last_quality = None
        self.mode = mode

    def initial_screen(self, stop, log):
        # Retry only before the first action. Never repeat a click or dispatch.
        for attempt in range(5):
            if stop.is_set():
                raise InterruptedError
            try:
                return self.screen()
            except PageLoading as error:
                label = "无窗口网页" if self.headless else "可视网页"
                log(f"{label}加载中（{attempt + 1}/5）· {error}")
                if attempt == 4:
                    if self.headless:
                        raise PageLoading("无窗口网页未加载出游戏，未打开登录页") from None
                    raise PageLoading("未加载出游戏，请检查专用 Chrome 窗口后再预览") from None
                if stop.wait(3):
                    raise InterruptedError

    def activate(self):
        """Request foreground once from the UI process after user confirmation."""
        if self.mode != "desktop":
            return
        import ctypes
        from ctypes import wintypes
        api = ctypes.WinDLL("user32")
        api.SetForegroundWindow.argtypes = [wintypes.HWND]
        hwnd = int(self.dev.serial.split()[-1])
        if not api.IsZoomed(hwnd):
            api.ShowWindow(hwnd, 9)
        api.SetForegroundWindow(hwnd)

    def screen(self, *, game_only=False):
        # A previous preview may still be displayed after a decode or crop
        # failure. It must not authorize an input on the new layout.
        self._game_ready = False
        started = time.monotonic()
        source = None
        path=Path(self.directory.name)/'screen.png'
        result = self.request('screen',path=str(path))
        image=cv2.imdecode(np.fromfile(path,np.uint8),1)
        if image is None: raise RuntimeError('浏览器截图无效')
        if isinstance(result,dict) and "surface" in result:
            if list(image.shape[1::-1]) != result["surface"]:
                raise PageLoading("网页截图尺寸已变化，等待页面就绪")
            if self.mode == "login":
                return image
            x,y,w,h = (result[k] for k in ("x","y","width","height"))
            target = result.get("targetHeight")
            if (min(x,y)<0 or min(w,h)<=0 or x+w>image.shape[1] or y+h>image.shape[0]
                    or h<(400 if target is not None else 1272) or abs(w/h-9/16)>.026):
                raise PageLoading("游戏区域已变化，等待页面就绪")
            area = image[y:y+h,x:x+w]
            if target is not None:
                if target not in (1280,1920) or result.get("backing") != [w,h]:
                    raise PageLoading("合成画面尺寸异常，等待页面就绪")
                if np.mean(area[::8,::8].max(axis=2) > 12) < .06:
                    raise PageLoading("游戏画面仍在加载，等待页面就绪")
                # Avoid two resamplings for small game surfaces. The preview
                # remains compatible with callers expecting a fixed HD size.
                if game_only and h < target:
                    source = area.copy()
                size = (target*9//16,target)
                image = cv2.resize(area,size,interpolation=cv2.INTER_AREA if h>target else cv2.INTER_LINEAR)
                result = dict(result,width=size[0],height=target)
            else:
                image = area.copy()
            del area
        if self.mode == "background":
            if isinstance(result, dict) and result.get("game"):
                if "height" in result:
                    h,w = image.shape[:2]
                    if ((w,h) != (result["width"],result["height"]) or
                            h<1272 or abs(w/h-9/16) > .026):
                        raise PageLoading("高清画面尺寸异常，等待页面就绪")
                    self.report_quality(result)
                elif "box" in result:
                    box = result["box"]
                    x,y,w,h = (round(box[k]) for k in ("x","y","width","height"))
                    if (image.shape[:2] != (945,1920) or min(x,y)<0 or min(w,h)<=0
                            or x+w>1920 or y+h>945):
                        raise PageLoading("游戏画面正在调整，等待页面就绪")
                    image = image[y:y+h,x:x+w]
                if np.mean(image[::8, ::8] > 245) > .97:
                    raise PageLoading("游戏画面仍在加载")
                self.latest_frame = (time.strftime("%H:%M:%S"), image)
                if game_only:
                    frame = GameFrame(image, source=source, method=result.get("source"), started=started)
                    self._game_ready = True
                    return frame
                # Compatibility canvas for existing OCR and template consumers.
                canvas = np.zeros((1032, 1920, 3), np.uint8)
                canvas[GAME_AREA] = GameFrame(image)
                return canvas
            if image.shape[:2] != (945, 1920):
                raise PageLoading(f"网页尺寸调整中 {image.shape[:2]}")
            if np.mean(image[::8, ::8] > 245) > 0.97:
                raise PageLoading("网页仍在加载")
            # Existing templates include 87 pixels of Chrome controls.
            return cv2.copyMakeBorder(image, 87, 0, 0, 0, cv2.BORDER_CONSTANT)
        return image

    def capture_game(self):
        """Return one calibrated game capture, retaining the original OCR pixels."""
        if self.mode == "background":
            frame = self.screen(game_only=True)
            if not isinstance(frame, GameFrame):
                raise PageLoading("未定位游戏区域，等待页面就绪")
            return frame
        if self.mode != "desktop":
            raise RuntimeError("登录窗口不能用于游戏任务")
        image = self.screen()
        if image.shape != (1032, 1920, 3):
            raise RuntimeError("网页截图尺寸变化")
        frame = GameFrame(image[GAME_AREA].copy(), method="PC 前台")
        self._game_ready = True
        return frame

    def click_game(self, x, y):
        """Translate once, retaining the worker's live layout and focus checks."""
        if not all(isinstance(v, Real) and not isinstance(v, bool) and 0 <= v < limit
                   for v, limit in zip((x, y), GAME_SIZE)):
            raise ValueError("点击超出游戏画面")
        if self.mode not in ("background", "desktop") or not self._game_ready:
            raise RuntimeError("尚未获取当前游戏画面，已拦截操作")
        self.click(GAME_LEFT + int(x), GAME_TOP + int(y))

    def click(self,x,y): self.request('click',x=int(x),y=int(y))

    def close(self):
        if getattr(self,'closed',False): return
        self.closed=True
        self._game_ready = False
        self.latest_frame = None
        if self.process.poll() is None:
            if self.mode in ("login", "background", "yingyongbao"):
                try:
                    self.process.stdin.close()
                    self.process.wait(timeout=7)
                except (OSError, subprocess.TimeoutExpired):
                    self.process.terminate()
            else:
                self.process.terminate()
        self.process.wait(timeout=5)
        try:
            self.process.stdin.close()
        except OSError:
            # An already disconnected worker cannot flush pending input.
            pass
        self.process.stdout.close()
        self.log.close()
        self.directory.cleanup()
