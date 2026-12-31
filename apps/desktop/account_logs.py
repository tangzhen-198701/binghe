from pathlib import Path
import os
import time
from contextlib import contextmanager

from scheduler.rotation import account_key


def desktop():
    if os.name == "nt":
        import ctypes
        path = ctypes.create_unicode_buffer(32768)
        # CSIDL_DESKTOPDIRECTORY follows Windows desktop folder redirection.
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, path) != 0 or not path.value:
            raise OSError("无法定位 Windows 桌面")
        return Path(path.value)
    return Path.home() / "Desktop"


def open_log(key):
    directory = desktop() / "冰河时代日志" / account_key(key)
    directory.mkdir(parents=True, exist_ok=True)
    stem = time.strftime(f"{key}_运行日志_%Y-%m-%d_%H-%M-%S")
    for index in range(100):
        suffix = f"_{index + 1}" if index else ""
        try:
            return (directory / f"{stem}{suffix}.log").open("x", encoding="utf8", buffering=1)
        except FileExistsError:
            continue
    raise FileExistsError("同秒记录过多，未覆盖已有文件")


@contextmanager
def turn_log(key, label, report):
    """Mirror public events only. Export errors must never replay a turn."""
    try:
        stream = open_log(key)
    except OSError as exc:
        report(key, f"桌面日志创建失败 · {exc}")
        yield report
        return

    failed = False
    def emit(account, message):
        nonlocal failed
        if not failed:
            try:
                print(time.strftime("%Y-%m-%d %H:%M:%S"), message, file=stream)
            except OSError as exc:
                failed = True
                report(key, f"桌面日志写入失败 · {exc}")
        report(account, message)

    try:
        emit(key, f"[{key} {label}] 本轮启动 · {stream.name}")
        yield emit
    except Exception as exc:
        emit(key, f"本轮异常 · {exc}")
        raise
    finally:
        try:
            stream.close()
        except OSError as exc:
            report(key, f"桌面日志关闭失败 · {exc}")

