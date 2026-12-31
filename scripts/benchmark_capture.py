"""Offline render/OCR benchmark. Local Chrome only, no network, input or account actions."""
from pathlib import Path
from time import perf_counter
import sys
import json
import tempfile
import subprocess
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "packages" / p) for p in ("core", "device")]
from browser_connection import BrowserConnection
from game_packs.sgbh.tasks.daily.daily import Reader
from game_packs.sgbh.policies.daily_policy import amount

FIELDS = "七擒孟获 演武场 同盟科技 他人商队 今日剩余抢夺次数4 免费刷新次数5 主线任务 任务奏报 采集木材 资源采集 269万 267.4万 276.4万 138.1万 90.8万 48.1万 217万 241.7万 176/200 250000".split()


def render(w, h):
    image = Image.new("RGB", (w, h), "#ede4d2")
    draw = ImageDraw.Draw(image)
    for i, label in enumerate(FIELDS):
        font = ImageFont.truetype("msyhbd.ttc", round((13 + i % 4) * h / 846))
        y = round((34 + i * 38) * h / 846)
        draw.text((w // 2, y), label, font=font, anchor="mm", fill="#432918")
    # Sample a fixed pattern of 240 black/white line pairs at native resolution.
    for x in range(w):
        draw.point((x, h-5), fill="black" if (480*x//w)%2 else "white")
    result = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    # Add realistic PNG encoding load outside all measured text and edge regions.
    sample = cv2.imdecode(np.fromfile(ROOT/"profiles/daily/7.png",np.uint8),1)
    background = cv2.resize(sample,(w,h))
    for band in (slice(0,w//6),slice(-w//6,None)):
        result[:-10,band] = background[:-10,band]
    return result


def bench(reader, directory, w, h):
    image = render(w, h)
    conn = BrowserConnection.__new__(BrowserConnection)
    conn.mode, conn.directory = "background", directory
    conn.quality_log = print

    def replay(command, path):
        query = dict(path=path,height=h)
        if n==0:
            query["chart"] = str(Path(directory.name)/"chart.png")
            cv2.imencode(".png", image)[1].tofile(query["chart"])
        print(json.dumps(query),file=worker.stdin,flush=True)
        result = json.loads(worker.stdout.readline())
        assert result["backing"]==[w,h], result
        return result

    conn.request = replay
    times, ocr = [], []
    for n in range(13):
        start = perf_counter()
        frame = conn.screen(game_only=True)
        if n:
            times.append((perf_counter()-start)*1000)
        if n >= 4:
            continue
        start = perf_counter()
        results = [reader.read(frame,(90, 18+i*38, 296, 32)).replace(" ","")
                   for i in range(len(FIELDS))]
        if n:
            ocr.append((perf_counter()-start)*1000)
    errors = [(a,b) for a,b in zip(FIELDS,results) if a!=b]
    transitions = np.count_nonzero(np.diff(frame.source_pixels[-5,:,0]))
    powers = [amount(a)==amount(b) for a,b in zip(FIELDS,results) if a.endswith("万")]
    print(w,h, "edges", transitions, "exact",len(FIELDS)-len(errors),"/",len(FIELDS),
          "power",sum(powers),"/",len(powers),
          "Chrome+PNG+IO+decode+frame median/p95 ms",np.percentile(times,[50,95]).round(1),
          "OCR batch median ms", round(np.median(ocr),1), errors)


if __name__ == "__main__":
    reader = Reader()
    reader.check_available()
    for name in ("7","11"):
        sample = cv2.imdecode(np.fromfile(ROOT/f"profiles/daily/{name}.png",np.uint8),1)
        print("arena fixture",name,[reader.arena_power(sample,i) for i in range(5)])
    directory = tempfile.TemporaryDirectory()
    with directory, subprocess.Popen(
            ["node",ROOT/"packages/device/tests/benchmark.mjs"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, encoding="utf-8") as worker:
        for size in [(280,496),(720,1280),(1080,1920)]:
            bench(reader,directory,*size)
    history = {}
    for path in sorted((ROOT/"debug/recognition").glob("frame-20261226-*.json")):
        data = json.loads(path.read_text(encoding="utf-8")).get("capture") or {}
        if data.get("source_size")==[280,496] and data.get("elapsed_ms"):
            history[data.get("captured_at")] = data["elapsed_ms"]
    if history:
        print("historical game frames",len(history),"median/p95 ms",
              np.percentile(list(history.values()),[50,95]))

