"""Explicit Tk tests with isolated data. No browser or model workers."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "packages/core"), str(ROOT / "apps/desktop")]


@unittest.skipUnless(os.getenv("ICE_LEARNING_TK") == "1", "opt in to Tk window tests")
class ScopedCenterTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("ICE_LEARNING_TRAIN_PYTHON"), "opt in to the isolated CPU trainer")
    def test_scoped_cpu_candidate_and_shadow_controls(self):
        import time
        import tkinter as tk
        from gui_agent.session import Scope, Storage
        from learning_center.app import Center
        temp = self.enterContext(TemporaryDirectory())
        storage = Storage(Path(temp), Scope("sgbh", "lab", "fixture"))
        window = tk.Tk()
        app = Center(window, storage.learning_root(), Path(os.environ["ICE_LEARNING_TRAIN_PYTHON"]),
                     storage=storage)
        self.addCleanup(app.close)
        errors = []
        window.report_callback_exception = lambda _, err, tb: errors.append(err)

        def wait(page):
            deadline = time.monotonic()+150
            while page.busy:
                window.update()
                if errors:
                    raise errors[0]
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)
            window.update()
            self.assertFalse(errors)

        with patch("tkinter.messagebox.askyesno", return_value=True):
            app.consent.invoke()
            s = app.session
            for v in range(8):
                s.collect_group(v)
            for item in s.items():
                s.review(item,item.scene,item.box,True)
            app.show("training")
            app.training.freeze()
            app.training.device.set("cpu")
            app.training.epochs.set("3")
            app.training.train()
            wait(app.training)
            self.assertIsNotNone(app.training.output)
            self.assertIsNone(s.models.active())
            app.show("lab")
            self.assertEqual(app.lab.models,[app.training.output])
            app.lab.manage("activate")
            self.assertIsNone(s.models.active())
            app.lab.start()
            wait(app.lab)
            self.assertEqual(len(app.lab.results),37)
            self.assertEqual(sum(r["decision"]=="blocked" for r in app.lab.results),9)
            app.lab.manage("activate")
            self.assertEqual(s.models.active(),app.training.output)
            app.show("shadow")
            self.assertEqual(app.shadow.models,[app.training.output])
            self.assertEqual(app.shadow.model.current(),0)
            app.show("lab")
            app.lab.manage("disable")
            self.assertIsNone(s.models.active())
            app.lab.manage("rollback")
            self.assertEqual(s.models.active(),app.training.output)
            app.consent.invoke()
            self.assertFalse(list(storage.learning_root().glob("models/*/*/scene.json")))

    def test_two_windows_share_only_approved_count_guidance(self):
        import tkinter as tk
        from gui_agent.session import Scope, Storage
        from learning_center.app import Center
        temp = self.enterContext(TemporaryDirectory())
        with patch("tkinter.messagebox.askyesno", return_value=True):
            errors = []
            next_scope = Scope("wjdr", "a", "r")
            storage = Storage(Path(temp), Scope("sgbh", "a", "r"))
            window = tk.Tk()
            app = Center(window, storage.learning_root(), Path(sys.executable), storage=storage)
            self.addCleanup(lambda: None if app.session.closed else app.close())
            window.report_callback_exception = lambda _, e, tb: errors.append(str(e))
            app.consent.invoke()
            app.show("knowledge")
            page = app.knowledge
            page.set_scene("drawer")
            page.set_kind("slg")
            page.create.invoke()
            window.update()
            self.assertEqual(len(app.session.experience.entries()), 1)
            page.approve.invoke()
            window.update()
            self.assertEqual(len(app.session.experience.retrieve("drawer")), 1)
            app.session.collect_group(0)
            page.set_kind("skill")
            page.show_evidence()
            self.assertTrue(page.evidence_window.winfo_exists())
            page.create.invoke()
            self.assertEqual(app.session.teaching.entries()[0].kind, "skill")
            old = app.session.teaching
            app.switch_to(next_scope)
            self.assertTrue(app.session.closed)
            self.assertEqual(app.next_scope, next_scope)
            with self.assertRaises(ValueError):
                old.record("drawer", "field", "2")
            storage = Storage(Path(temp), next_scope)
            window = tk.Tk()
            winter = Center(window, storage.learning_root(), Path(sys.executable), storage=storage)
            window.report_callback_exception = lambda _, e, tb: errors.append(str(e))
            try:
                self.assertEqual(set(winter.pages), {"knowledge"})
                self.assertIsNone(winter.session.grant)
                winter.consent.invoke()
                page = winter.knowledge
                page.set_scene("inventory")
                page.set_kind("field")
                page.prefill.invoke()
                window.update()
                self.assertEqual(page.value.get(), "40")
                page.show_evidence()
                self.assertTrue(page.evidence_window.winfo_exists())
                page.create.invoke()
                page.approve.invoke()
                page.export.invoke()
                window.update()
                self.assertEqual(len(winter.session.experience.retrieve("inventory")), 1)
                self.assertTrue(list(storage.learning_root().glob("labels/*.json")))
                self.assertIn("两帧", page.matches.get("1.0", "end"))
                from gui_agent.teaching import TeachingManager
                from gui_agent.session import SessionPool
                source = TeachingManager(Storage(Path(temp), Scope("sgbh", "a", "r")),
                                         SessionPool(), winter.session.registry)
                source.authorize()
                source.revoke()
                page.update_matches()
                self.assertNotIn("两帧", page.matches.get("1.0", "end"))
                winter.consent.invoke()
                self.assertFalse(list(storage.learning_root().glob("labels/*.json")))
                self.assertIsNone(page.evidence_window)
                self.assertFalse(page.items)
                self.assertEqual(errors, [])
            finally:
                winter.close()
