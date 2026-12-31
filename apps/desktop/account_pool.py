"""Launch independent Chrome profiles and supervise cooperative account workers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from scheduler.rotation import account_key, chrome_directory, Rotation, rotate
from account_logs import turn_log

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = ROOT / "profiles" / "rotation.json"


def recent_log(key):
    path = ROOT / "profiles" / "accounts" / account_key(key) / "rotation.log"
    try:
        with path.open("rb") as source:
            size = source.seek(0, 2)
            source.seek(max(0, size - 65536))
            if source.tell():
                source.readline()
            return source.read().decode("utf8", errors="replace").splitlines()[-500:]
    except FileNotFoundError:
        return []
    except OSError as exc:
        return [f"历史日志读取失败 · {exc}"]


def profile(key):
    if sys.platform == "darwin":
        return chrome_directory(Path.home() / "Library/Application Support", key)
    return chrome_directory(os.environ.get("LOCALAPPDATA", ""), key)


def open_account(key):
    from sgbh_adapter import GAME_URL
    directory = profile(key)
    if sys.platform == "darwin":
        candidates = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    else:
        candidates = [Path(os.environ[name]) / "Google/Chrome/Application/chrome.exe"
                      for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(name)]
    for chrome in candidates:
        if chrome.is_file():
            subprocess.Popen([str(chrome), "--user-data-dir=" + str(directory),
                              "--no-first-run", "--no-default-browser-check",
                              GAME_URL])
            return
    raise ValueError("未找到 Chrome")


def load_settings(path=SETTINGS):
    if not path.exists():
        return {"A": "账号 A", "B": "账号 B"}, Rotation()
    data = json.loads(path.read_text(encoding="utf8"))
    accounts = data["accounts"]
    if not isinstance(accounts, dict) or not accounts:
        raise ValueError("账号列表无效")
    for key, label in accounts.items():
        account_key(key)
        if not isinstance(label, str) or not label.strip():
            raise ValueError("账号名称无效")
    return accounts, Rotation(**data["settings"])


def turn(key, stop, duration, plan, report):
    account_key(key)
    directory = ROOT / "profiles" / "accounts" / key
    directory.mkdir(parents=True, exist_ok=True)
    python = Path(sys.executable).with_name("python.exe") if os.name == "nt" else sys.executable
    command = [str(python), "-u", "-X", "utf8", str(Path(__file__).with_name("account_worker.py"))]
    env = dict(os.environ, ICE_ROTATION_KEY=key)
    payload = json.dumps(dict(plan, key=key)).encode() + b"\n"
    if stop.is_set():
        return
    with (directory / "rotation.log").open("a", encoding="utf8") as log, subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        last = []
        def read():
            for raw in child.stdout:
                line = raw.decode("utf8", errors="replace").rstrip()
                if line.startswith("EVENT "):
                    line = json.loads(line[6:])
                    last[:] = [line]
                    report(key, line)
                print(time.strftime("%Y-%m-%d %H:%M:%S"), line, file=log, flush=True)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        deadline = time.monotonic() + duration
        try:
            child.stdin.write(payload)
            child.stdin.flush()
            while child.poll() is None and time.monotonic() < deadline and not stop.wait(.2):
                pass
        finally:
            timed_out = not stop.is_set() and child.poll() is None and time.monotonic() >= deadline
            try:
                if timed_out:
                    child.stdin.write(b"T")
                    child.stdin.flush()
            except BrokenPipeError:
                pass
            try:
                child.stdin.close()
            except BrokenPipeError:
                pass
            child.wait()
            reader.join()
        if not stop.is_set() and child.returncode:
            if timed_out:
                raise RuntimeError(f"单轮超时（上限 {duration} 秒），请核对进度后重启")
            if child.returncode == 2:
                raise RuntimeError("已中断，请核对进度后重启")
            raise RuntimeError(last[-1] if last else "进程异常退出，查看账号日志")


def supervise(keys, settings, stop, hours, plan, report, done):
    try:
        plan = plan.copy()
        labels = plan.pop("labels", {})
        def execute(key, stop, duration):
            if plan["preview"]:
                return turn(key, stop, duration, plan, report)
            label = labels.get(key, key)
            with turn_log(key, label, report) as emit:
                turn(key, stop, duration, dict(plan, label=label), emit)
                emit(key, "已请求停止，请核对最后操作" if stop.is_set() else "本轮执行完毕")
        rotate(keys, settings, stop, hours, execute, report)
    except Exception as error:
        report(keys[0], "调度异常 · " + str(error))
    finally:
        done()
