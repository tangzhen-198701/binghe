"""Local development evidence, limited to the game crop. Never capture again here."""
import json
import re
import time
from datetime import datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config/development.json"
DIRECTORY = ROOT / "debug/recognition"
LIMIT = 1024**3
LOCK = Lock()


def enabled():
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        return isinstance(config, dict) and config.get("recognition_diagnostics") is True
    except (OSError, ValueError):
        return False


def prune(directory, now, limit):
    # Only expire our own files, never recurse into other debug content.
    files = set()
    for path in directory.iterdir():
        if re.fullmatch(r"frame-\d{8}-\d{6}-[a-f0-9]{12}\.(png|json)", path.name) and not path.is_symlink() and path.is_file():
            files.add(path)
    total = 0
    for key in sorted({p.stem for p in files}, reverse=True):
        pair = [directory/(key+ext) for ext in (".json", ".png")]
        pair = [p for p in pair if p in files]
        stats = [p.stat() for p in pair]
        size = sum(st.st_size for st in stats)
        if now-max(st.st_mtime for st in stats) > 7*86400 or total+size > limit:
            for path in pair:
                path.unlink()
        else:
            total += size


def failure(log, page, image, reason, history=(), elapsed_ms=None, *, boxes=()):
    """Always log the reason. Only development builds opt in to saving pixels."""
    log(f"{page} · {reason}" + (f" · 采样{len(history)}次" if history else "") +
        (f" 耗时{elapsed_ms}ms" if elapsed_ms is not None else ""))
    if (not isinstance(image, np.ndarray) or image.shape != (846,476,3)
            or not getattr(image, "metadata", None) or not enabled()):
        return
    try:
        with LOCK:
            DIRECTORY.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            base = DIRECTORY / f"frame-{stamp}-{uuid4().hex[:12]}"
            raw = getattr(image, "source_pixels", getattr(image, "native", image))
            if abs(raw.shape[1]/raw.shape[0]-9/16) > .026:
                return
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            info = dict(page=page, reason=reason, history=history, elapsed_ms=elapsed_ms,
                        sharpness=round(float(cv2.Laplacian(gray, cv2.CV_32F).var()), 2),
                        brightness=round(float(gray.mean()), 2),
                        capture=getattr(image, "metadata", {}), boxes_xywh=boxes,
                        source_size=raw.shape[1::-1], coordinates=[476,846])
            ok, png = cv2.imencode(".png", raw)
            if not ok:
                return
            base.with_suffix(".png").write_bytes(png.tobytes())
            base.with_suffix(".json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf8")
            prune(DIRECTORY, time.time(), LIMIT)
            log(f"识别现场 · {base.name}")
    except (OSError, ValueError, TypeError, cv2.error) as error:
        log(f"识别现场未保存 · {type(error).__name__}")
