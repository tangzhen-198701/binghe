"""Exercise process boundaries without importing torch, starting Tk or using a device."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "desktop"))
from learning_center import job


STUB = """
import hashlib, json, os, sys, time
from pathlib import Path
assert sys.flags.isolated and sys.dont_write_bytecode and sys.flags.utf8_mode
def arg(name):
    return sys.argv[sys.argv.index(name) + 1]
assert arg('--device') == 'cpu' and arg('--epochs') == '1' and arg('--init') == 'scratch'
manifest = Path(arg('--dataset')) / 'manifest.json'
out = Path(arg('--output'))
out.mkdir()
(out / 'model.pt').write_bytes(b'model')
print('{"event":"start","init":"scratch","device":"cpu","epochs":1,"train_size":4,"val_size":2}',flush=True)
"""
SUCCESS = """
stats = dict(val_accuracy=.5, loss=.1, val_loss=.2, macro_f1=.33)
print(json.dumps(dict(event="epoch", epoch=1, epochs=1, **stats)), flush=True)
metrics = dict(classes=['city','drawer'], device='cpu', best_epoch=1,
               dataset_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(), **stats)
(out / 'metrics.json').write_text(json.dumps(metrics), encoding="utf-8")
print(json.dumps(dict(event="done", best_epoch=1, **stats)), flush=True)
"""


class LearningJobTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "models" / ("a" * 32) / ("b" * 32)
        self.data = self.root / "data"
        self.data.mkdir()
        (self.data / "manifest.json").write_text("{}", encoding="utf-8")
        self.worker = self.root / "fake worker.py"
        self.enterContext(patch.object(job, "WORKER", self.worker))

    def launch(self, script):
        self.worker.write_text(STUB + script, encoding="utf-8")
        task = job.Job(Path(sys.executable), self.data, self.out, epochs=1, device="cpu", init="scratch")
        self.addCleanup(task.cancel)
        self.assertFalse(task.done)
        return task

    def events(self, task, first=False):
        deadline = time.monotonic() + 10
        events = []
        while not task.done and (not first or not events):
            self.assertLess(time.monotonic(), deadline)
            events.extend(task.poll())
            time.sleep(.01)
        return events

    def test_atomic_publish_when_events_and_artifacts_are_complete(self):
        with patch.dict(os.environ, {"TORCH_HOME": str(self.root)}):
            task = self.launch("assert os.environ['TORCH_HOME'] == " + repr(str(self.root)) + "\n" + SUCCESS)
            events = self.events(task)
        self.assertTrue(task.success, events)
        self.assertEqual(task.output, self.out)
        self.assertEqual([e["event"] for e in events], ["start", "epoch", "done"])
        self.assertEqual(task.poll(), [])
        self.assertEqual((self.out / "model.pt").read_bytes(), b"model")
        self.assertEqual(json.loads((self.out / "metrics.json").read_text())["val_accuracy"], .5)
        task.cancel()
        self.assertTrue(self.out.is_dir())

    def test_crash_invalid_output_missing_files_or_revoked_set_never_publish(self):
        for script in ("raise RuntimeError('private detail')", "print('private detail')",
                       SUCCESS + "raise SystemExit(1)", SUCCESS + "(out / 'model.pt').unlink()",
                       SUCCESS + "manifest.write_text('changed')", SUCCESS.split("print(json.dumps(dict(event=\"done\"")[0]):
            with self.subTest(script=script):
                (self.data / "manifest.json").write_text("{}", encoding="utf-8")
                task = self.launch(script)
                events = self.events(task)
                self.assertEqual(events[-1]["event"], "error")
                self.assertNotIn("private detail", repr(events))
                self.assertFalse(task.success)
                self.assertFalse(list(self.out.parent.iterdir()))

    def test_cancel_terminates_process_and_removes_partial_training(self):
        task = self.launch("time.sleep(60)")
        self.assertEqual(self.events(task, first=True)[0]["event"], "start")
        self.assertFalse(task.done)
        self.assertFalse(self.out.exists())
        task.cancel()
        self.assertTrue(task.done)
        self.assertFalse(task.success)
        self.assertFalse(list(self.out.parent.iterdir()))

    def test_reject_non_python_executable_and_existing_output(self):
        with self.assertRaises(ValueError):
            job.Job(Path(__file__), self.data, self.out, epochs=1, device="cpu", init="scratch")
        self.out.mkdir(parents=True)
        with self.assertRaises(ValueError):
            self.launch(SUCCESS)

    def test_only_expected_staging_artifacts_are_removed(self):
        folder = self.out.parent
        other = folder.parent / ("c" * 32)
        stage = ".scene-job-" + "d" * 32
        paths = [folder / stage / "ready", folder / stage / ".scene-abcdefgh" / "candidate",
                 folder / ".scene-job-other" / "ready", other / stage / "ready"]
        for path in paths:
            path.mkdir(parents=True)
            (path / "model.pt").write_bytes(b"weights")
        extra = paths[0] / "readme"
        extra.write_text("preserve")
        job.cleanup_staging(folder)
        self.assertTrue(extra.exists())
        self.assertEqual([(p / "model.pt").exists() for p in paths], [False, False, True, True])
