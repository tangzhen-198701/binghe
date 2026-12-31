"""Windows/macOS integration check: real worker/Chrome, no accounts or network pages."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import threading

BASE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BASE / path) for path in ("packages/core", "packages/device", "apps/desktop")]
from game_packs.sgbh.policies.gameplay import load_rules
import account_pool


def check():
    fixture = BASE / "packages/device/tests/rotation_fixture.mjs"
    with tempfile.TemporaryDirectory(prefix="ice-offline-") as temp:
        root = Path(temp)
        # Copy only the worker entry point so even account logs go to the temporary root.
        entry = root / "apps/desktop/account_worker.py"
        entry.parent.mkdir(parents=True)
        entry.write_bytes((BASE / "apps/desktop/account_worker.py").read_bytes())
        (root / "logs").mkdir()
        account_pool.ROOT = root
        account_pool.__file__ = str(entry)
        os.environ.update(LOCALAPPDATA=temp, ICE_FAKE_ROOT=temp, NODE_OPTIONS="--import=" + fixture.as_uri(),
                          PYTHONPATH=os.pathsep.join(sys.path[:3]))
        if sys.platform == "darwin":
            os.environ["HOME"] = temp
        for key in "AB":
            (account_pool.profile(key) / "Default").mkdir(parents=True)
        job = dict(preview=True, overrides={}, policy=repr(load_rules().for_task({})))
        def run(key):
            messages = []
            account_pool.turn(key, threading.Event(), 45, job, lambda k, text: messages.append(text))
            assert any("只读连接成功" in text for text in messages), messages
            return (root / (key + ".state")).read_text(encoding="utf8")
        with ThreadPoolExecutor(max_workers=2) as pool:
            for headless, expected in ((True, ["fresh", "fresh"]), (False, ["A", "B"])):
                job["headless"] = headless
                os.environ["ICE_EXPECT_HEADLESS"] = str(int(headless))
                result = list(pool.map(run, "AB"))
                print(result, flush=True)
                assert result == expected


if __name__ == "__main__":
    check()
