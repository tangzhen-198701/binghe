"""One browser turn. The parent sends the confirmed plan once, then EOF to stop."""
import json
import os
from pathlib import Path
import sys
import traceback

BASE = Path(__file__).resolve().parents[2]


class Events:
    def put(self, message):
        if isinstance(message, tuple):
            message = " · ".join(map(str, message))
        print("EVENT " + json.dumps(str(message), ensure_ascii=False), flush=True)


def run(job):
    from sgbh_ui.worker import run_turn
    return run_turn(job, BASE, Events())


if __name__ == "__main__":
    os.chdir(BASE)
    sys.path[:0] = [str(BASE / p) for p in ("packages/core", "packages/device")]
    try:
        run(json.loads(sys.stdin.buffer.readline()))
    except InterruptedError:
        sys.exit(2)
    except Exception as error:
        traceback.print_exc()
        Events().put(str(error))
        sys.exit(1)
