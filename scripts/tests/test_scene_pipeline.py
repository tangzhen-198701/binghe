"""Exercise the real opt-in learning coordinator without launching a device."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "packages/core"), str(ROOT / "apps/desktop")]
from gui_agent.session import Scope, Storage
from learning_center.session import Session
from scripts.train_agent_scene import read_dataset, TrainingError


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.storage = Storage(self.root, Scope("sgbh", "local", "role"))
        self.folder = self.storage.learning_root()

    def run_cli(self, *args, game="sgbh", task="queue.inspect", success=True):
        r = subprocess.run([sys.executable,"-I","-B", str(ROOT / "scripts/scene_pipeline.py"),
            *args, "--state-root",str(self.root),"--game",game,"--task",task,
            "--account","local","--profile","role"], capture_output=True, text=True, timeout=45)
        self.assertEqual(r.returncode, 0 if success else 1, r.stderr)
        self.assertNotIn(str(self.root),r.stdout)
        return json.loads(r.stdout)

    def test_no_implicit_consent_and_no_model_winter(self):
        self.run_cli("freeze", success=False)
        self.assertFalse((self.folder / "learning.db").exists())
        self.assertEqual(self.run_cli("status",game="wjdr",task="review_event_inventory")["mode"],"rules")
        self.run_cli("train",game="wjdr",task="review_event_inventory",success=False)
        self.run_cli("status",game="sgbh",task="review_event_inventory",success=False)

    def test_scoped_batch_cannot_fall_back_to_legacy_or_change_owner(self):
        with closing(Session(self.folder,storage=self.storage)) as s:
            s.authorize()
            for v in (0,1):
                s.collect_group(v)
            for item in s.items():
                s.review(item,item.scene,item.box,True)
        result = self.run_cli("freeze")
        dataset = self.folder / "datasets" / result["dataset_version"]
        self.assertEqual(result["train"]+result["val"], 10)
        with self.assertRaises(TrainingError):
            read_dataset(dataset)
        self.run_cli("train", "--dataset-version","0"*32, success=False)
        with closing(Session(self.folder,storage=self.storage)) as s:
            s.authorize(existing_only=True)
            out = s.new_output()
            plan = s.training_plan(out)
            self.assertEqual(len(read_dataset(dataset,plan).classes),4)
            code = subprocess.run([sys.executable,"-I","-B",str(ROOT/"scripts/train_agent_scene.py"),
                "--dataset",str(dataset),"--output",str(out),*plan.flags(),"--game","wjdr"],
                capture_output=True,timeout=30)
            self.assertEqual(code.returncode,1)
            self.assertFalse(out.exists())
            s.revoke()
        self.run_cli("freeze",success=False)
        self.assertFalse(dataset.exists())
