"""Keep Maa native window capture outside the Tk desktop process."""
import json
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


class LoginRequired(RuntimeError):
    """The dedicated browser redirected away from the game."""


class PageCrashed(RuntimeError):
    """The game renderer is gone. Never replay an input RPC."""


class PageLoading(RuntimeError):
    """Transient, read-only web capture failure."""


class GameFrame(np.ndarray):
    """One capture, with a calibrated OpenCV view and its original OCR pixels.

    Slices and transformed arrays intentionally do not inherit the full image.
    """
    def __new__(cls, native):
        view = cv2.resize(native,(476,846),interpolation=cv2.INTER_LANCZOS4).view(cls)
        view.native = native
        return view


class BrowserConnection:
    headless = False
    quality_log = None
    last_quality = None
    latest_frame = None

    def report_quality(self, result):
        width,height = result["width"],result["height"]
        backing = result.get("backing")
        quality = (width,height,backing,result.get("reason"),result.get("source"))
        if quality == self.last_quality:
            return
        self.last_quality = quality
        grade = "超清" if height > 1600 else "高清"
        name = "无窗口网页" if self.headless else "可视网页"
        message = f"{name} · {grade} · 文字截图 {width}×{height}，按钮定位 476×846"
        if result.get("source"):
            message += " · " + result["source"]
        if result.get("reason"):
            message += f" · 因{result['reason']}自动降级"
        if backing:
            message += f" · 游戏画布 {backing[0]}×{backing[1]}"
            if backing[1] < height-8:
                message += "（文字细节受原画布限制）"
        if self.quality_log:
            self.quality_log(message)
        elif hasattr(self, "log"):
            print(message,file=self.log,flush=True)

    def __init__(self, mode="desktop", *, headless=False):
        if type(headless) is not bool or (headless and mode != "background"):
            raise ValueError("无窗口模式仅支持自动任务，不能打开登录页或桌面")
        self.headless = headless
        self.mode = mode
        self.directory = tempfile.TemporaryDirectory(prefix='ice-browser-')
        self.log = (Path(__file__).resolve().parents[2] / 'logs' / 'browser-worker.log').open('a',encoding='utf8')
        worker = [sys.executable, "-u", str(Path(__file__).with_name("browser_worker.py"))]
        if mode in ("login", "background"):
            worker = ["node", str(Path(__file__).with_name("web_worker.mjs"))]
        self.process = subprocess.Popen(worker,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0) if mode in ('login','background') else 0,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.log,text=True,encoding='utf8')
        self.messages=queue.Queue()
        self.lock=threading.Lock()
        self.closed=False
        def read():
            for line in self.process.stdout:
                if line.startswith('ICE_RPC '):
                    self.messages.put(json.loads(line[8:]))
            self.messages.put({'error':'浏览器原生控制进程退出，主窗口已保留；详情见 logs/browser-worker.log'})
        threading.Thread(target=read,daemon=True).start()
        try:
            self.dev=SimpleNamespace(serial=self.request('connect', mode="headless" if headless else mode))
        except Exception:
            self.close()
            raise

    def request(self,command,**params):
        with self.lock:
            if self.closed: raise RuntimeError('浏览器连接已关闭，请重新连接')
            try:
                self.process.stdin.write(json.dumps(dict(command=command,**params))+'\n')
                self.process.stdin.flush()
                result=self.messages.get(timeout=60 if command == "scrollQuest" else 30)
            except (OSError,queue.Empty) as error:
                self.close()
                raise RuntimeError('浏览器控制超时或退出，请重新连接') from error
            if 'error' in result:
                if result.get('code') == 'PAGE_CRASHED':
                    raise PageCrashed(result['error'])
                if self.mode == "background" and result.get("code") == "LOGIN_REQUIRED":
                    raise LoginRequired(result["error"])
                if command == "screen" and "等待页面就绪" in result["error"]:
                    raise PageLoading(result["error"])
                raise RuntimeError(result["error"])
            return result['value']

    def set_mode(self, mode):
        if self.headless and mode != "background":
            raise ValueError("无窗口连接不能切换到可见网页或登录模式")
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
                log(f"可视网页加载中（{attempt + 1}/5）· {error}")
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
            if (min(x,y)<0 or min(w,h)<=0 or x+w>image.shape[1] or y+h>image.shape[0]
                    or h<1272 or abs(w/h-9/16)>.026):
                raise PageLoading("游戏区域已变化，等待页面就绪")
            # Copy just the original game pixels. A view would retain the whole tab.
            image = image[y:y+h,x:x+w].copy()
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
                    return GameFrame(image)
                # Compatibility canvas for existing OCR and template consumers.
                canvas = np.zeros((1032, 1920, 3), np.uint8)
                canvas[182:1028, 484:960] = GameFrame(image)
                return canvas
            if image.shape[:2] != (945, 1920):
                raise PageLoading(f"网页尺寸调整中 {image.shape[:2]}")
            if np.mean(image[::8, ::8] > 245) > 0.97:
                raise PageLoading("网页仍在加载")
            # Existing templates include 87 pixels of Chrome controls.
            return cv2.copyMakeBorder(image, 87, 0, 0, 0, cv2.BORDER_CONSTANT)
        return image

    def click(self,x,y): self.request('click',x=int(x),y=int(y))

    def close(self):
        if getattr(self,'closed',False): return
        self.closed=True
        self.latest_frame = None
        if self.process.poll() is None:
            if self.mode in ("login", "background"):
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
