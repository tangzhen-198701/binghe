"""The standard app venv tests the offline boundary. A torch venv also trains."""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import train_agent_scene as trainer


class TrainingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "model"
        self.dataset = self.root / "data"
        self.dataset.mkdir()
        self.manifest = self.dataset / "manifest.json"
        self.samples = []
        for group, split in enumerate(("train", "val")):
            for scene in ("city", "drawer"):
                rgb = (group * 10, 60, 210 if scene == "city" else 110)
                filename = self.image_file(Image.new("RGB", (476, 846), rgb))
                self.samples.append(dict(scene=scene, split=split, group=group, file=filename))
        self.write()

    def image_file(self, image, level=1):
        path = self.dataset / "test.png"
        image.save(path, compress_level=level)
        name = hashlib.sha256(path.read_bytes()).hexdigest() + ".png"
        path.replace(self.dataset / name)
        return name

    def write(self):
        data = dict(version=1, grant_id="approved_01", samples=self.samples)
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def invoke(self, *args, output=None):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", trainer.__file__, "--dataset", str(self.dataset),
             "--output", str(output or self.out), "--device", "cpu", "--epochs", "1", *args],
            cwd=self.root, env={**os.environ, "TORCH_HOME": str(self.root / "torch")},
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertNotIn(str(self.root), result.stdout + result.stderr)
        return result.returncode, [json.loads(line) for line in result.stdout.splitlines()]

    def test_reject_malformed_manifests_and_group_leakage(self):
        original = self.samples[0]
        for change in ({"file": "../x.png"}, {"file": self.samples[-1]["file"]},
                       {"split": "holdout"}, {"group": 1}, {"group": True}, {"group": 16},
                       {"scene": "private"}, {"scene": "drawer"}, {"unexpected": "opaque"}):
            with self.subTest(change=change):
                self.samples[0] = {**original, **change}
                self.write()
                with self.assertRaises(trainer.TrainingError):
                    trainer.read_dataset(self.dataset)
        self.samples[0] = original
        self.write()
        raw = self.manifest.read_text(encoding="utf-8")
        for malformed in ('{', '{"version":1,' + raw[1:], raw.replace('"version": 1', '"version": true')):
            self.manifest.write_text(malformed, encoding="utf-8")
            with self.assertRaises(trainer.TrainingError):
                trainer.read_dataset(self.dataset)

    def test_hash_dimensions_mode_and_reencoded_duplicates(self):
        for mode, size in (("RGB", (3, 3)), ("L", (476, 846)), ("RGB", (476, 846))):
            # The last case reproduces a training frame in validation with new PNG bytes.
            image = Image.new(mode, size, 0 if mode == "L" else (0, 60, 210))
            self.samples[-1]["file"] = self.image_file(image, level=9)
            self.write()
            with self.assertRaises(trainer.TrainingError):
                trainer.read_dataset(self.dataset)
        (self.dataset / self.samples[0]["file"]).write_bytes(b"tampered")
        with self.assertRaises(trainer.TrainingError):
            trainer.read_dataset(self.dataset)

    def test_revoked_manifest_or_output_collision_never_publishes(self):
        self.out.mkdir()
        code, events = self.invoke("--init", "scratch")
        self.assertNotEqual(code, 0)
        self.assertEqual(events[-1]["code"], "output_exists")
        self.assertFalse(list(self.out.iterdir()))
        self.manifest.unlink()
        code, events = self.invoke("--init", "scratch", output=self.root / "revoked")
        self.assertNotEqual(code, 0)
        self.assertEqual(events[-1]["event"], "error")
        self.assertFalse((self.root / "revoked").exists())

    def test_cache_only_verified_weights(self):
        with self.assertRaisesRegex(trainer.TrainingError, "missing_weights"):
            trainer.cached_weights(self.root)
        (self.root / trainer.WEIGHTS_FILE).write_bytes(b"invalid")
        with self.assertRaisesRegex(trainer.TrainingError, "invalid_weights"):
            trainer.cached_weights(self.root)

    def test_cpu_training_or_explicit_optional_dependency_result(self):
        code, events = self.invoke("--init", "scratch")
        if any(importlib.util.find_spec(name) is None for name in ("torch", "torchvision")):
            self.assertNotEqual(code, 0)
            self.assertEqual(events[-1]["code"], "missing_dependencies")
            self.assertFalse(self.out.exists())
            return
        self.assertEqual(code, 0, events)
        self.assertEqual([e["event"] for e in events], ["start", "epoch", "done"])
        self.assertGreater(events[1]["loss"], 0)
        self.assertEqual(events[-1]["best_epoch"], 1)
        metrics = json.loads((self.out / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(metrics["classes"], ["city", "drawer"])
        self.assertEqual(metrics["device"], "cpu")
        self.assertEqual(metrics["init"], "scratch")
        self.assertTrue(0 <= metrics["val_accuracy"] <= 1)
        self.assertEqual(sum(map(sum, metrics["confusion_matrix"])), 2)
        import torch
        from torchvision.models import mobilenet_v3_small
        model = mobilenet_v3_small(weights=None, num_classes=2)
        model.load_state_dict(torch.load(self.out / "model.pt", map_location="cpu", weights_only=True))
        code, events = self.invoke("--init", "pretrained", output=self.root / "no_cache")
        self.assertNotEqual(code, 0)
        self.assertEqual(events[-1]["code"], "missing_weights")

    @unittest.skipUnless(importlib.util.find_spec("torch") and importlib.util.find_spec("torchvision"),
                         "requires separate training interpreter")
    def test_resume_matches_uninterrupted_and_blocks_changed_snapshot(self):
        code, events = self.invoke("--init", "scratch", "--checkpoint", "--eco", "--augment")
        self.assertEqual(code, 0, events)
        self.assertTrue((self.dataset / "checkpoint.pt").exists())
        opts = ("--init", "scratch", "--epochs", "2", "--eco", "--augment")
        resumed = self.root / "resumed"
        code, events = self.invoke(*opts, "--checkpoint", "--resume", output=resumed)
        self.assertEqual(code, 0, events)
        self.assertEqual([e["epoch"] for e in events if e["event"]=="epoch"], [1,2])
        code, direct = self.invoke(*opts, output=self.root / "direct")
        self.assertEqual(code, 0, direct)
        self.assertEqual(events, direct)
        self.manifest.write_bytes(self.manifest.read_bytes()+b" ")
        code, events = self.invoke(*opts, "--checkpoint", "--resume", output=self.root / "bad")
        self.assertNotEqual(code, 0)
        self.assertEqual(events[-1]["code"], "invalid_checkpoint")
        self.assertFalse((self.root / "no_cache").exists())
