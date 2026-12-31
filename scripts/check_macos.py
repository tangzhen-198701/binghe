"""Offline startup check. Never connect to a browser, device or existing learning DB."""
from pathlib import Path
import shutil
import sys
import tempfile
import tkinter as tk
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("apps/desktop", "packages/core", "packages/device")]


def check_windows(folder):
    from sgbh_ui import app
    from connection_modes import Target, available_targets
    from learning_center.app import Center
    from gui_agent.session import Scope, Storage

    root = tk.Tk()
    root.withdraw()
    try:
        with patch.object(app, "root", folder), patch.object(app, "file", folder / "tasks.json"):
            desktop = app.App(root)
            root.update_idletasks()
            if desktop.mode != Target.VISIBLE or desktop.running or desktop.phone is not None:
                raise RuntimeError("主助手未以空闲状态启动")
            if desktop.targets != available_targets(sys.platform):
                raise RuntimeError("连接菜单异常")
            print("通过 · 主助手空闲启动")
            for game in ("sgbh", "wjdr"):
                storage = Storage(folder / "offline", Scope(game, "demo", "role1"))
                window = tk.Toplevel(root)
                window.withdraw()
                center = Center(window, storage.learning_root(), Path(sys.executable), storage=storage)
                try:
                    window.update_idletasks()
                    if "knowledge" not in center.pages or center.queue != (game == "sgbh"):
                        raise RuntimeError("学习中心档案异常")
                    print("通过 · 学习中心", game)
                finally:
                    center.close()
    finally:
        root.destroy()


def check_vision():
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
    from infrastructure.ocr import SystemOCR

    ocr = SystemOCR()
    try:
        ocr.check_available()
        print("通过 ·", ocr.name, "简体中文识别接口")
        fonts = Path("/System/Library/Fonts")
        font = next((fonts / filename for filename in ("PingFang.ttc", "STHeiti Medium.ttc",
                     "Supplemental/Songti.ttc") if (fonts / filename).is_file()), None)
        if font is None:
            print("未找到自检字体，已跳过中文样图。请先核对只读预览。")
            return
        sample = Image.new("RGB", (480, 104), "white")
        ImageDraw.Draw(sample).text((24, 8), "出征队列 123", fill="black", font=ImageFont.truetype(str(font), 52))
        value = ocr.read(np.asarray(sample), (0, 0, *sample.size), 1)
        if "出征" not in value or "123" not in value:
            raise RuntimeError(f"中文样图读数不符，识别为 {value!r}，请勿启动自动任务")
        print("通过 · 本地生成的中文样图", value)
    finally:
        ocr.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="ice-check-") as temp:
        check_windows(Path(temp).resolve())
    if sys.platform == "darwin":
        check_vision()
        if not all((shutil.which("node"), (ROOT / "packages/device/node_modules/playwright-core").is_dir(),
                    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").is_file())):
            print("可选 · 网页依赖未齐备。若要连接网页，请查看 MACOS.md。")
    else:
        print("非 Mac 主机，仅检查窗口，跳过 Apple Vision。")
