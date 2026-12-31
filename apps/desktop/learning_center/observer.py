"""Bounded file or window observation with an optional isolated CPU classifier."""
import base64
from dataclasses import dataclass, field, replace
import hashlib
import json
import queue
import re
import subprocess
import threading
import time

from game_packs.sgbh.agent.observation import Observation, compare, observe, read_png
from game_packs.sgbh.agent.screen_adapter import LayoutError
from .job import ROOT, _local, _plain
from .style import SCENES
from .browser_frames import WindowChanged


@dataclass(frozen=True)
class Result:
    state: Observation
    status: str
    prediction: str | None = None
    score: float | None = None
    version: str | None = None
    # UI only. Never place the original on Observation, which can reach storage.
    original: bytes | None = field(default=None, repr=False, compare=False)


class Observer:
    def __init__(self, paths, watch, python, model, profile=None, *, browser=None, discover=False,
                 allow_original=False, fingerprint=None):
        self.fingerprint = fingerprint
        self.labels = tuple(SCENES)
        self.allow_original = allow_original is True
        self.browser = browser
        self.discover = discover
        if browser is not None:
            if paths or not watch:
                raise ValueError("浏览器与文件来源不能混用。")
        elif not 1 <= len(paths) <= 30 or watch and len(paths) != 1:
            raise ValueError("单次请选择 1 至 30 张图片，持续观察只能选一个文件。")
        self.paths, self.watch = paths, watch
        self.profile = profile
        self.python, self.model = python, model
        if model is not None and (
                not _local(python) or not python.is_absolute() or not python.is_file()
                or not re.fullmatch(r"python(?:3(?:\.\d+)?)?t?(?:\.exe)?", python.name, re.I)
                or not _plain(model) or not re.fullmatch("[a-f0-9]{32}", model.name)):
            raise ValueError("请在本地训练页核对解释器和模型。")
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.proc = None

    def cancel(self):
        self.stop.set()
        with self.lock:
            if self.proc and self.proc.poll() is None:
                self.proc.kill()

    def classify(self, state):
        if state.reason == "paid":
            return Result(state, "paid")
        if state.reason == "discovery":
            return Result(state, "discovery")
        if not state.png:
            return Result(state, "blocked")
        if not self.model:
            return Result(state, "rules")
        payload = [[base64.b64encode(state.png).decode("ascii"), [0, 0, 476, 846]]]
        with self.lock:
            if self.stop.is_set():
                return
            try:
                self.proc = subprocess.Popen(
                    [str(self.python), "-I", "-B", "-X", "utf8",
                     str(ROOT / "scripts/evaluate_agent_scene.py"), str(self.model),
                     *([self.fingerprint] if self.fingerprint else [])],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError:
                return Result(state, "rules")
        try:
            output = self.proc.communicate(input=json.dumps(payload).encode(), timeout=60)[0]
            if self.proc.returncode or len(output) > 4096:
                raise ValueError
            (label, score, _, _), = json.loads(output)
            if label not in self.labels or type(score) not in (int, float) or not 0 <= score <= 1:
                raise ValueError
            return Result(state, compare(state, label, score), label, score, self.model.name[:8])
        except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
            return Result(state, "rules")
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.communicate()

    def run(self):
        reader = None
        end = "done"
        try:
            from game_packs.sgbh.vision.reader import Reader
            reader = Reader()
            deadline = time.monotonic() + 300
            seen = set()
            for i in range(150 if self.watch else len(self.paths)):
                if self.stop.is_set() or time.monotonic() >= deadline or len(seen) >= 30:
                    break
                if self.watch and i and (self.stop.wait(2) or time.monotonic() >= deadline):
                    break
                end = "source"
                if self.browser is not None:
                    end = "window"
                    image = self.browser.capture(self.profile)
                else:
                    path = self.paths[0 if self.watch else i]
                    image = read_png(path, self.profile) if self.profile else read_png(path)
                if self.stop.is_set():
                    return
                pixels = getattr(image, "source_pixels", image)
                digest = (getattr(image, "region", None), hashlib.sha256(pixels).digest())
                del pixels
                if digest in seen:
                    del image
                    end = "done"
                    continue
                seen.add(digest)
                end = "ocr"
                state = observe(image, reader, discover=self.discover)
                original = None
                if self.allow_original and state.png:
                    import cv2
                    original = cv2.imencode(".png", image)[1].tobytes()
                del image
                if self.stop.is_set():
                    return
                end = "model"
                result = self.classify(state)
                if self.stop.is_set():
                    return
                self.events.put(replace(result, original=original))
                del original
                if result.status in ("blocked", "conflict", "abstain", "discovery", "paid"):
                    end = "paused"
                    break
                end = "done"
        except WindowChanged:
            end = "window"
        except LayoutError as error:
            end = str(error) if str(error) in ("ambiguous", "stale") else "layout"
        except Exception:
            pass  # Only fixed reason codes may leave this worker.
        finally:
            if reader:
                reader.close()
            self.events.put(end)
