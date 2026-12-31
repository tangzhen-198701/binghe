"""Replay a local donation sequence with real OCR. No browser, profile, network or clicks."""
import argparse
from contextlib import closing
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "packages" / name) for name in ("core", "device")]
from game_packs.sgbh.tasks.alliance import alliance_daily as alliance
from browser_connection import GameFrame
from game_packs.sgbh.tasks.daily.daily import Daily, Reader

# These are local fixture names, never data for a live account.
SEQUENCE = """231937 000254 000256 000257 000258 000259 000301 000302 000303 000305
000308 001153 001155 001156 001157 001159 001200 001201 001202 001204 001205""".split()


def replay(directory, reader, width):
    def read(name):
        source = cv2.imdecode(np.fromfile(directory/(name+".png"), np.uint8), 1)
        if source is None:
            raise ValueError(name)
        return cv2.resize(source, (width,round(width*16/9)), interpolation=cv2.INTER_AREA)

    home = read("poll231922")
    menu = read("poll231933")
    tree = read("20261223-223153-179877445798200")
    def screens():
        yield menu
        yield tree
        for stamp in SEQUENCE:
            yield read("poll"+stamp)
        yield tree
        yield menu
        yield home

    frames = screens()
    clicks = []
    source = home
    with TemporaryDirectory() as directory_name:
        run = Daily(Mock(mode="background"), reader, Path(directory_name), log=lambda *_: None)

        def capture(delay=0):
            run.last = GameFrame(source)
            return run.last

        def tap(x,y,*args):
            nonlocal source
            clicks.append((x,y))
            source = next(frames)
            return capture()

        run.frame = capture
        run.tap = tap
        with (closing(run.db), patch.object(alliance, "rally_due", return_value=False),
              patch.object(alliance, "daily_entry"), patch("infrastructure.frame_diagnostics.enabled",return_value=False)):
            alliance.run_alliance(run, False, ["捐助同盟科技"])
            paid = clicks[3:23]
            if (len(clicks) != 26 or not all(340<=x<=355 and 675<=y<=684 for x,y in paid)
                    or run.has_pending("同盟科技捐助") or not alliance.queue_map(run.last)
                    or source is not home):
                raise AssertionError((width, clicks))
            print(f"{width}px · 20 次右侧模拟捐助，已回城，无待确认记录")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT/"debug/rotation")
    parser.add_argument("--rounds", type=int, choices=range(1,11), default=1)
    args = parser.parse_args()
    with closing(Reader()) as reader:
        for _ in range(args.rounds):
            for width in (474,540,720,900,1080):
                replay(args.directory, reader, width)
