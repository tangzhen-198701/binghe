"""Offline packages. Dummy bytes exercise ownership, not neural inference."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from game_packs import builtins_registry
from gui_agent.session import Scope, SessionPool, Storage
from gui_agent.teaching import TeachingManager
from gui_agent.training import TrainingPipeline, write_package
from gui_agent.models import ModelManager
from game_packs.sgbh.agent.demonstration import automate


class Models(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.root = Path(self.tmp)
        self.scope = Scope("sgbh", "a", "r")
        self.registry = builtins_registry()
        self.t = self.open(self.scope)
        self.manager = ModelManager(self.t)

    def open(self, scope):
        t = TeachingManager(Storage(self.root, scope), SessionPool(), self.registry)
        t.authorize()
        self.addCleanup(t.close)
        return t

    def freeze(self, separate=True):
        for v in (0, 1):
            if v and separate:
                self.t.close()
                self.t.authorize()
                self.manager = ModelManager(self.t)
            self.t.store.collect(self.t.grant, automate(variant=v))
        for item in self.t.store.samples(self.t.grant):
            self.t.store.review(self.t.grant, item.id, scene=item.scene, control=item.control,
                                status="approved", box=item.box, revision=item.revision)
        self.data = self.t.store.freeze(self.t.grant)

    def prepare(self, run, scope=None, goal=None, version=None):
        return TrainingPipeline.inspect(self.data, scope or self.scope, goal or self.t.context.goal,
                                        version or self.data.name, run)

    def package(self, run, register=True):
        self.t.link_candidate(self.data, run)
        plan = self.prepare(run)
        folder = self.t.store.root / "models" / self.t.grant / run
        folder.mkdir(parents=True)
        (folder / "model.pt").write_bytes(run.encode())
        (folder / "metrics.json").write_text(json.dumps(dict(classes=plan.labels, init="scratch",
            dataset_sha256=plan.manifest_sha256, architecture="mobilenet_v3_small")))
        write_package(folder, plan)
        if register:
            self.manager.register(folder)
        return folder

    def test_reject_foreign_or_unapproved_dataset(self):
        self.freeze()
        run = "a"*32
        with self.assertRaises(ValueError):
            self.prepare(run)
        self.t.link_candidate(self.data, run)
        p = self.prepare(run)
        self.assertEqual(p.labels, ["city", "drawer", "notice"])
        for scope in (replace(self.scope, game_id="wjdr"), replace(self.scope, account_id="b"),
                      replace(self.scope, profile_id="other")):
            with self.assertRaises(ValueError):
                self.prepare(run, scope)
        for kwargs in ({"goal":"another"}, {"version":"b"*32}):
            with self.assertRaises(ValueError):
                self.prepare(run, **kwargs)
        (self.data / "scope.json").write_bytes(b"{}")
        with self.assertRaises(ValueError):
            p.check()

    def test_same_session_leak_rejected(self):
        self.freeze(separate=False)
        self.t.link_candidate(self.data, "a"*32)
        with self.assertRaisesRegex(ValueError, "split"):
            self.prepare("a"*32)

    def test_manifests_and_model_identity(self):
        self.freeze()
        run = "a"*32
        folder = self.package(run, False)
        path = folder / "scene.json"
        raw = path.read_bytes()
        for changes in (dict(labels=["notice","drawer","city"]), dict(game_id="wjdr"),
                        dict(preprocess="other"), dict(task="bad"), dict(rules="unknown"),
                        dict(labels=["inventory","winter","notice"]), dict(runtime="other")):
            path.write_text(json.dumps({**json.loads(raw), **changes}))
            with self.assertRaises(ValueError):
                self.manager.register(folder)
        path.write_bytes(raw)
        self.manager.register(folder)
        self.assertIsNone(self.manager.active())
        self.assertTrue(self.manager.valid(folder))
        for other in (replace(self.scope, account_id="b"), replace(self.scope, profile_id="r2"),
                      replace(self.scope, game_id="wjdr")):
            other_manager = ModelManager(self.open(other))
            self.assertFalse(other_manager.valid(folder))
            self.assertIsNone(other_manager.active())
        (folder / "model.pt").write_bytes(b"altered")
        self.assertFalse(self.manager.valid(folder))

    def test_shadow_switch_rollback_disabled_and_late_result(self):
        self.freeze()
        a, b = (self.package(k*32) for k in ("a","b"))
        with self.assertRaises(ValueError):
            self.manager.activate(a)
        self.manager.activate(a, reviewed=True)
        ticket = self.manager.ticket(1)
        self.assertTrue(self.manager.current(ticket, 1))
        self.assertFalse(self.manager.current(ticket, 2))
        self.manager.activate(b, reviewed=True)
        self.assertEqual(self.manager.active(), b)
        self.manager.rollback()
        self.assertEqual(self.manager.active(), a)
        self.assertFalse(self.manager.current(ticket, 1))
        other = ModelManager(self.open(replace(self.scope, account_id="b")))
        self.assertFalse(other.current(self.manager.ticket(2), 2))
        self.manager.disable()
        self.assertIsNone(self.manager.active())
        self.manager.activate(a, reviewed=True)
        with self.t.transaction(write=True) as db:
            db.execute("UPDATE model_selection SET active='../../bad'")
        self.assertIsNone(self.manager.active())

    def test_changed_or_revoked_source_no_longer_loads(self):
        self.freeze()
        a = self.package("a"*32)
        self.manager.activate(a, reviewed=True)
        ticket = self.manager.ticket(3)
        t = self.t
        item = t.store.samples(t.grant)[0]
        t.store.review(t.grant, item.id, scene=item.scene, control=item.control, status="rejected",
                       box=item.box, revision=item.revision)
        self.assertFalse(self.manager.valid(a))
        self.assertIsNone(self.manager.active())
        t.revoke()
        self.assertFalse(self.manager.current(ticket, 3))

    def test_missing_runtime_and_timeout_fall_back(self):
        self.freeze()
        a = self.package("a"*32)
        self.manager.activate(a, reviewed=True)
        for error in (TimeoutError(), ImportError(), OSError()):
            with self.subTest(error=error):
                def fail(*_):
                    raise error
                self.assertIsNone(self.manager.predict(4, fail))
        self.assertEqual(self.manager.predict(5, lambda _: ("city", .91)), ("city", .91))
        self.assertIsNone(self.manager.predict(6, lambda _: ("inventory", .99)))
        self.assertIsNone(self.manager.predict(7, lambda _: ("city", float("nan"))))
        with patch("gui_agent.models.monotonic", side_effect=[1., 12.]):
            self.assertIsNone(self.manager.predict(8, lambda _: ("city", .99), timeout=2))

    def test_transfer_needs_two_eligible_games_and_learned_backbone(self):
        from gui_agent.training import transfer_policy, feature_weights
        from game_packs import SGBH, WJDR
        from gui_agent.registry import SceneSpec
        # A test-only second contract. Never register this as a real winter model.
        other = replace(WJDR, scene=SceneSpec(WJDR.goals[0], ("inventory","notice"), (736,352), "test"))
        self.assertEqual(transfer_policy(SGBH, WJDR, "scratch", approved=True), "missing_target_data")
        self.assertEqual(transfer_policy(SGBH, other, "scratch"), "no_permission")
        self.assertEqual(transfer_policy(SGBH, other, "pretrained", approved=True), "unchanged_backbone")
        self.assertEqual(transfer_policy(SGBH, other, "scratch", approved=True), "experiment_only")
        raw = {"features.0.weight": 11, "classifier.3.weight": 22, "optimizer": 33}
        self.assertEqual(feature_weights(raw, SGBH, other, "scratch", approved=True), {"0.weight": 11})
        with self.assertRaises(ValueError):
            feature_weights(raw, SGBH, WJDR, "scratch", approved=True)

    def test_reject_late_selection_from_previous_window(self):
        self.freeze()
        a = self.package("a"*32)
        self.manager.activate(a,reviewed=True)
        ticket = self.manager.ticket(1)
        self.t.close()
        self.t.authorize()
        self.assertIsNone(self.manager.active())
        reopened = ModelManager(self.t)
        self.assertEqual(reopened.active(), a)
        self.assertFalse(reopened.current(ticket,1))
        with self.assertRaises(ValueError):
            self.manager.disable()
        (a / "metrics.json").write_bytes(b"{}")
        self.assertIsNone(reopened.active())
