"""Nonblocking training-process bridge. Only the child imports torch."""
import hashlib
import json
import math
import os
import queue
import re
import subprocess
import threading
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[3]
WORKER = ROOT / "scripts" / "train_agent_scene.py"
WEIGHT = "mobilenet_v3_small-047dcff4.pth"
ERRORS = {"invalid_arguments", "output_exists", "missing_weights", "invalid_weights",
          "invalid_dataset", "dataset_changed", "unavailable_device", "nonfinite_loss",
          "missing_dependencies", "training_failed", "low_memory", "invalid_checkpoint", "checkpoint_busy"}


def _local(path):
    return not str(path).startswith(("\\\\", "//")) and not path.drive.startswith("\\\\")


def _plain(path):
    return _local(path) and path.resolve() == path.absolute()


def _remove_empty(path):
    if path.is_dir() and not any(path.iterdir()):
        path.rmdir()


def _clean_job(stage):
    # Only remove the two artifacts in the known layouts. Do not follow links.
    if not _plain(stage) or not stage.is_dir():
        return
    for path in stage.iterdir():
        if not _plain(path) or not path.is_dir():
            continue
        if path.name == "ready":
            model = path
        elif re.fullmatch(r"\.scene-[a-z0-9_]{8}", path.name):
            model = path / "candidate"
        else:
            continue
        if _plain(model) and model.is_dir():
            for artifact in ("model.pt", "metrics.json", "scene.json", "checkpoint.tmp"):
                (model / artifact).unlink(missing_ok=True)
            _remove_empty(model)
        _remove_empty(path)
    _remove_empty(stage)


def cleanup_staging(folder: Path) -> None:
    """Call during revocation after terminating this grant's training job."""
    if _plain(folder) and folder.is_dir() and re.fullmatch("[a-f0-9]{32}", folder.name):
        for stage in folder.iterdir():
            if re.fullmatch(r"\.scene-job-[a-f0-9]{32}", stage.name):
                _clean_job(stage)


def _score(event):
    values = {}
    for name in ("loss", "val_loss", "val_accuracy", "macro_f1"):
        n = event[name]
        if type(n) not in (int, float) or not math.isfinite(n) or n < 0:
            raise ValueError
        if name in ("val_accuracy", "macro_f1") and n > 1:
            raise ValueError
        values[name] = n
    return values


class Job:
    """poll() delivers only parsed status values. A child exit alone cannot publish a model."""

    def __init__(self, python: Path, dataset: Path, output: Path, *, epochs: int,
                 device: str, init: str, resume=False, eco=False, augment=False, plan=None):
        if (not _local(python) or not re.fullmatch(r"python(?:3(?:\.\d+)?)?t?(?:\.exe)?", python.name, re.I)
                or not python.is_file() or not _local(python.resolve())):
            raise ValueError("请选择本地 Python 解释器。")
        if (not _plain(dataset) or not _plain(output) or output.exists()
                or not (dataset / "manifest.json").is_file()):
            raise ValueError("请选择有效的冻结数据集和新的模型目录。")
        if (type(epochs) is not int or not 1 <= epochs <= 100 or device not in ("auto", "cpu", "cuda", "mps")
                or init not in ("pretrained", "scratch")):
            raise ValueError("训练参数无效。")
        if plan and (plan.output != output or plan.directory != dataset):
            raise ValueError("训练计划与所选档案不符。")
        self.plan = plan
        self.output = output
        self.done = self.success = False
        self._epochs = epochs
        self._events = queue.SimpleQueue()
        self._stop = threading.Event()
        self._manifest = dataset / "manifest.json"
        self._stage = output.parent / (".scene-job-" + uuid4().hex)
        self._ready = self._stage / "ready"
        self._stage.mkdir(parents=True)
        self._flags = ["--checkpoint"]
        if plan:
            self._flags.extend(plan.flags())
        for flag, enabled in (("--resume", resume), ("--eco", eco), ("--augment", augment)):
            if enabled:
                self._flags.append(flag)
        env = os.environ.copy()
        cache = ROOT / "debug" / "learning" / "torch"
        if (cache / "hub" / "checkpoints" / WEIGHT).is_file():
            env.setdefault("TORCH_HOME", str(cache))
        try:
            self._process = subprocess.Popen(
                [str(python.absolute()), "-I", "-B", "-X", "utf8", str(WORKER),
                 "--dataset", str(dataset.absolute()), "--output", str(self._ready.absolute()),
                 "--epochs", str(epochs), "--device", device, "--init", init, *self._flags],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env=env, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            _clean_job(self._stage)
            raise ValueError("无法启动所选的 Python 解释器。") from None
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _stream(self):
        started = False
        epoch = 0
        final = None
        with self._process.stdout as stream:
            while raw := stream.readline(4096):
                event = json.loads(raw)
                kind = event["event"]
                if final is not None:
                    raise ValueError
                if kind == "error":
                    code = event.get("code")
                    final = dict(event="error", code=code if code in ERRORS else "training_failed")
                elif kind == "start" and not started:
                    if event["device"] not in ("cpu", "cuda", "mps") or event["init"] not in ("scratch", "pretrained"):
                        raise ValueError
                    started = True
                    self._events.put(dict(event=kind, epochs=self._epochs, device=event["device"], init=event["init"],
                                          train_size=int(event["train_size"]), val_size=int(event["val_size"])))
                elif kind == "epoch" and started and epoch < self._epochs and event["epoch"] == epoch + 1:
                    epoch += 1
                    self._events.put(dict(event=kind, epoch=epoch, epochs=self._epochs, **_score(event)))
                elif kind == "done" and epoch == self._epochs and 1 <= event["best_epoch"] <= epoch:
                    final = dict(event=kind, best_epoch=int(event["best_epoch"]), **_score(event))
                else:
                    raise ValueError
        return final

    def _result(self):
        final = self._stream()
        code = self._process.wait()
        if final and final["event"] == "error":
            return final
        if code != 0 or not final or self._stop.is_set():
            raise ValueError
        model, report = self._ready / "model.pt", self._ready / "metrics.json"
        if not _plain(model) or not _plain(report) or not model.is_file() or not model.stat().st_size:
            raise ValueError
        metrics = json.loads(report.read_text(encoding="utf-8"))
        if metrics["best_epoch"] != final["best_epoch"] or _score(metrics) != _score(final):
            raise ValueError
        if (not self._manifest.is_file() or not _plain(self._manifest)
                or hashlib.sha256(self._manifest.read_bytes()).hexdigest() != metrics["dataset_sha256"]):
            return dict(event="error", code="dataset_changed")
        if self.plan:
            self.plan.check()
        if self.output.exists() or self._stop.is_set():
            raise ValueError
        self._ready.rename(self.output)
        return final

    def _watch(self):
        result = dict(event="error", code="training_failed")
        try:
            result = self._result()
        except (ValueError, TypeError, KeyError, OSError, OverflowError, RecursionError):
            if self._process.poll() is None:
                self._process.kill()
            self._process.wait()
        finally:
            try:
                _clean_job(self._stage)
            finally:
                if self._stop.is_set() and result["event"] == "error":
                    result = dict(event="error", code="cancelled")
                self._events.put(result)

    def poll(self) -> list[dict]:
        events = []
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return events
            events.append(event)
            if event["event"] in ("done", "error"):
                self.done = True
                self.success = event["event"] == "done"

    def cancel(self):
        if self.done:
            return
        self._stop.set()
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._thread.join()
        # The UI may close without doing another poll. Keep terminal events readable.
        for event in self.poll():
            self._events.put(event)
