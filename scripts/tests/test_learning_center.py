"""The desktop coordinator must also work with no display or PyTorch installed."""
import sys
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core"))
sys.path.insert(0, str(ROOT / "apps/desktop"))
from learning_center.session import Session


class TrainingInterpreterTest(unittest.TestCase):
    def test_explicit_winter_uses_own_store_and_never_collects_queue(self):
        from scripts import learning_center
        from gui_agent.session import Scope, Storage
        with tempfile.TemporaryDirectory() as tmp, patch.object(learning_center, "ROOT", Path(tmp)):
            scope = Scope("wjdr", "a", "role1")
            storage = Storage(Path(tmp) / "debug/gui-agent", scope)
            folder = learning_center.learning_root("wjdr", "a", "role1")
            s = Session(folder, storage=storage)
            try:
                self.assertIsNone(s.grant)
                self.assertFalse((folder / "learning.db").exists())
                s.authorize()
                with self.assertRaises(ValueError):
                    s.collect_group(0)
                lesson = s.teaching.record("inventory", "field", "40", field_id="rose")
                self.assertEqual(lesson.evidence, "field/rose")
                self.assertFalse(s.ids())
                s.teaching.approve(lesson)
                self.assertTrue(s.teaching.export().exists())
                s.revoke()
                s.authorize()
                self.assertFalse(s.teaching.entries())
            finally:
                s.close()

    def test_scoped_session_rejects_old_ui_item_even_on_same_grant(self):
        from gui_agent.session import Scope, Storage
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp), Scope("sgbh", "a", "role1"))
            s = Session(storage.learning_root(), storage=storage)
            s.authorize()
            s.collect_group(0)
            old = s.items()[0]
            s.close()
            n = Session(storage.learning_root(), storage=storage)
            try:
                n.authorize()
                with self.assertRaises(ValueError):
                    n.review(old, old.scene, old.box, True)
                fresh = n.items()[0]
                n.review(fresh, fresh.scene, fresh.box, True)
                self.assertEqual(n.history(fresh.id)[-1].revision, 1)
                with self.assertRaises(ValueError):
                    s.review(old, old.scene, old.box, True)
            finally:
                n.close()

    def test_scope_is_opt_in_and_models_and_consent_are_profile_local(self):
        from scripts import learning_center
        with tempfile.TemporaryDirectory() as tmp, patch.object(learning_center, "ROOT", Path(tmp)):
            legacy = learning_center.learning_root(None, None, None)
            self.assertEqual(legacy, Path(tmp) / "debug/learning")
            for bad in ((None, "a", "r"), ("sgbh", None, "r"), ("other", "a", "r")):
                with self.assertRaises(ValueError):
                    learning_center.learning_root(*bad)
            a = Session(learning_center.learning_root("sgbh", "a", "r"))
            b = Session(learning_center.learning_root("sgbh", "b", "r"))
            try:
                a.authorize()
                a.collect_group(0)
                b.authorize()
                self.assertFalse(b.ids())
                self.assertNotEqual(a.model_dir().parents[1], b.model_dir().parents[1])
                b.revoke()
                self.assertTrue(a.ids())
                self.assertFalse(legacy.exists())
            finally:
                a.close()
                b.close()

    def test_local_interpreter_is_only_a_prefill_and_explicit_override_wins(self):
        from scripts import learning_center
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            preference = root / "debug/learning/training-python.txt"
            preference.parent.mkdir(parents=True)
            preference.write_text("../python.exe", encoding="utf8")
            with patch.object(learning_center, "ROOT", root):
                self.assertEqual(learning_center.default_python(), Path(sys.executable))
                python = root / "bin" / Path(sys.executable).name
                python.parent.mkdir()
                python.touch()
                preference.write_text(str(python), encoding="utf8")
                self.assertEqual(learning_center.default_python(), python)
                os.environ["ICE_TRAIN_PYTHON"] = sys.executable
                self.assertEqual(learning_center.default_python(), Path(sys.executable))


class SessionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = Session(self.root)
        self.addCleanup(self.session.close)

    def test_consent_before_manual_and_auto_collection(self):
        s = self.session
        for operation in (s.start, lambda: s.collect_group(0), s.freeze):
            with self.assertRaises(ValueError):
                operation()
        s.authorize()
        s.start()
        with self.assertRaises(ValueError):
            s.click(10, 10)
        self.assertFalse(s.items())
        s.click(420, 184)
        s.cancel_demo()
        self.assertEqual(s.ids(), [])
        s.start()
        for point in ((421, 185), (21, 380), (249, 383)):
            s.click(*point)
        self.assertIsNone(s.demo)
        episode = s.replay(s.ids()[0])
        self.assertEqual([e.skill for e in episode.steps],
                         ["notice.close", "drawer.open", "queue.read", "drawer.close"])
        self.assertEqual(episode.steps[0].point, (421, 185))
        self.assertEqual(len(s.items()), 3)
        self.assertEqual(set(i.status for i in s.items()), {"pending"})

    def test_batch_review_freeze_revoke(self):
        s = self.session
        s.authorize()
        for group in range(4):
            s.collect_group(group)
        self.assertEqual(len(s.ids()), 8)
        with self.assertRaises(ValueError):
            s.freeze()
        for item in s.items():
            s.review(item, item.scene, item.box, True)
        folder = s.freeze()
        self.assertTrue((folder / "manifest.json").is_file())
        self.assertEqual(s.snapshot, folder)
        item = s.items()[0]
        s.review(item, item.scene, (5, 10, 27, 28), False)
        self.assertIsNone(s.snapshot)
        self.assertEqual(s.history(item.id)[-1].status, "rejected")
        s.revoke()
        self.assertIsNone(s.grant)
        self.assertFalse((folder / "manifest.json").exists())
        s.authorize()
        self.assertEqual(s.ids(), [])

    def test_restart_requires_consent_and_new_grant_has_no_old_episode(self):
        s = self.session
        s.authorize()
        s.collect_group(0)
        grant = s.grant
        s.close()
        new = Session(self.root)
        self.addCleanup(new.close)
        self.assertIsNone(new.grant)
        self.assertEqual(new.items(), [])
        new.authorize()
        self.assertEqual(new.grant, grant)
        self.assertEqual(len(new.ids()), 2)
        new.revoke()
        new.authorize()
        self.assertNotEqual(new.grant, grant)
        self.assertFalse(new.items())
