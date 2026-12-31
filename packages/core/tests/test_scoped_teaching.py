"""M5 scoped consent, revisions, teaching and recovery. Synthetic copies only."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from game_packs import builtins_registry
from gui_agent.learning_store import Store
from gui_agent.session import Expired, Scope, SessionPool, Storage
from gui_agent.teaching import TeachingManager

A = Scope("sgbh", "a", "role1")
B = replace(A, account_id="b")
W = replace(A, game_id="wjdr")


class TeachingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.pool = SessionPool()
        self.registry = builtins_registry()

    def open(self, scope=A):
        manager = TeachingManager(Storage(self.root, scope), self.pool, self.registry)
        self.addCleanup(manager.close)
        return manager

    def test_authorize_only_on_request_and_reject_late_write(self):
        m = self.open()
        self.assertFalse(any(self.root.iterdir()))
        with self.assertRaises(ValueError):
            m.record("notice", "scene", "notice")
        m.authorize()
        entry = m.record("notice", "scene", "notice")
        self.pool.end(m.context)
        with self.assertRaises(Expired):
            m.approve(entry)
        n = self.open()
        n.authorize()
        with self.assertRaises(ValueError):
            n.approve(entry)
        fresh, = n.entries()
        self.assertEqual(fresh.revision, 1)
        self.assertEqual(n.approve(fresh).status, "approved")

    def test_scoped_copy_upgrade_idempotent_and_rollback(self):
        from gui_agent.demonstration import automate
        source = self.root / "legacy"
        store = Store(source)
        grant = store.grant()
        store.collect(grant, automate())
        store.close()
        original = source / "learning.db"
        digest = sha256(original.read_bytes()).digest()
        target = Storage(self.root, A).learning_root() / "learning.db"
        # SQLite backup, never raw copy of open databases.
        with sqlite3.connect(original.as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect(target) as dst:
            src.backup(dst)
        src.close()
        dst.close()
        for _ in range(2):
            m = self.open()
            m.authorize()
            self.assertEqual(m.grant, grant)
            self.assertEqual(len(m.store.episodes(grant)), 1)
            self.assertEqual(m.entries(), [])
            m.close()
        old = Store(source)
        self.assertEqual(len(old.episodes(grant)), 1)
        old.close()
        self.assertEqual(sha256(original.read_bytes()).digest(), digest)

    def test_separate_fields_revision_conflicts_export_and_revoke(self):
        m = self.open(W)
        m.authorize()
        value = m.record("inventory", "field", "40")
        category = m.record("inventory", "scene", "inventory")
        with self.assertRaises(ValueError):
            m.export()
        ok = m.approve(value)
        with self.assertRaises(ValueError):
            m.approve(value)
        self.assertEqual(m.history(category)[0].status, "pending")
        snapshot = m.export()
        content = json.loads(snapshot.read_text(encoding="utf-8"))
        self.assertEqual(content["scope"]["game_id"], "wjdr")
        self.assertEqual(content["goal"], "review_event_inventory")
        self.assertEqual(len(content["labels"]), 1)
        self.assertEqual(content["labels"][0]["revision"], 2)
        corrected = m.correct(ok, "41")
        self.assertFalse(snapshot.exists())
        self.assertEqual(corrected.status, "pending")
        self.assertEqual(len(m.history(corrected)), 3)
        m.approve(corrected)
        output = m.export()
        m.revoke()
        self.assertFalse(output.exists())
        with self.assertRaises(ValueError):
            m.export()
        m.authorize()
        self.assertFalse(m.entries())

    def test_no_success_label_from_report_or_read_only_or_same_frame(self):
        from gui_agent.demonstration import automate
        m = self.open()
        m.authorize()
        with self.assertRaises(ValueError):
            m.record("notice", "skill", "notice.close")
        episode = m.store.collect(m.grant, automate())
        for i in (2, -1, 50):
            with self.assertRaises(ValueError):
                m.from_step(episode, i)
        action = m.from_step(episode, 0)
        self.assertEqual(action.value, "notice.close")
        self.assertEqual(action.status, "pending")
        self.assertEqual(m.approve(action).status, "approved")
        with self.assertRaises(ValueError):
            m.correct(m.entries()[0], "drawer.close")
        w = self.open(W)
        w.authorize()
        with self.assertRaises(ValueError):
            w.record("notice", "skill", "notice.close")
        with self.assertRaises(ValueError):
            w.approve(action)

    def test_scene_box_and_quantity_do_not_grant_each_other(self):
        m = self.open()
        m.authorize()
        label = m.record("drawer", "box", "1,2,3,4")
        m.approve(label)
        count = m.record("drawer", "field", "0")
        self.assertEqual(count.status, "pending")
        for kind, value in (("box", "-1,0,4,4"), ("field","-1"), ("scene","invented")):
            with self.assertRaises(ValueError):
                m.record("drawer", kind, value)

    def test_scoped_snapshot_and_candidates_require_live_revisions(self):
        from gui_agent.demonstration import automate
        m = self.open()
        m.authorize()
        for variant in (0, 1):
            m.store.collect(m.grant, automate(variant=variant))
        for item in m.store.samples(m.grant):
            m.store.review(m.grant, item.id, scene=item.scene, control=item.control, box=item.box,
                           status="approved", revision=item.revision)
        folder = m.store.freeze(m.grant)
        origin = json.loads((folder / "scope.json").read_text())
        self.assertEqual(origin["scope"]["profile_id"], "role1")
        self.assertEqual(origin["session_id"], m.context.session_id)
        self.assertEqual(origin["revisions"][item.id], 1)
        model = "e" * 32
        m.link_candidate(folder, model)
        self.assertTrue(m.candidate_valid(model))
        other = self.open(B)
        other.authorize()
        with self.assertRaises(ValueError):
            other.link_candidate(folder, model)
        self.assertFalse(other.candidate_valid(model))
        m.store.review(m.grant, item.id, scene=item.scene, control=item.control, box=item.box,
                       status="rejected", revision=1)
        self.assertFalse(m.candidate_valid(model))
        self.assertFalse((folder / "scope.json").exists())

    def test_wrong_owner_and_migration_failure_rollback(self):
        from shutil import copyfile
        m = self.open()
        m.authorize()
        m.record("notice", "scene", "notice")
        m.close()
        copy = Storage(self.root, B).learning_root() / "learning.db"
        copyfile(Storage(self.root, A).learning_root() / "learning.db", copy)
        before = sha256(copy.read_bytes()).digest()
        n = self.open(B)
        with self.assertRaises(ValueError):
            n.authorize()
        self.assertEqual(before, sha256(copy.read_bytes()).digest())
        # On an interrupted upgrade no owner table or sample conversion is committed.
        wrong = Storage(self.root, W).learning_root()
        fixture = Store(wrong)
        fixture.grant()
        fixture.close()
        with self.assertRaises(ValueError):
            self.open(W).authorize()
        db = sqlite3.connect(wrong / "learning.db")
        self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_owner'").fetchone())
        db.close()

    def test_changed_sample_disables_dependent_advice_and_invalidates_label_snapshot(self):
        from gui_agent.demonstration import automate
        from gui_agent.experience import ExperienceManager
        m = self.open()
        m.authorize()
        key = m.store.collect(m.grant, automate())
        old = m.approve(m.from_step(key, 0))
        snapshot = m.export()
        e = ExperienceManager(m)
        self.assertTrue(e.retrieve("notice"))
        item = next(i for i in m.store.samples(m.grant) if i.scene == "notice")
        m.store.review(m.grant, item.id, scene=item.scene, control=item.control, box=item.box,
                       status="rejected", revision=item.revision)
        self.assertFalse(snapshot.exists())
        self.assertFalse(e.retrieve("notice"))
        self.assertEqual(m.entries()[0].status, "disabled")
        with self.assertRaises(ValueError):
            m.from_step(key, 0)
        with self.assertRaises(ValueError):
            m.withdraw(old)

    def test_invalid_correction_keeps_existing_export_and_current_review(self):
        m = self.open(W)
        m.authorize()
        label = m.approve(m.record("inventory", "field", "40", field_id="rose"))
        snapshot = m.export()
        with self.assertRaises(ValueError):
            m.correct(label, "-5")
        self.assertTrue(snapshot.is_file())
        self.assertEqual(m.entries(), [label])
        with self.assertRaises(ValueError):
            m.store.set_region(m.grant, 1, None)
