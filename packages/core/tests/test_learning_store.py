"""Consent, demonstration provenance and local dataset isolation."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from gui_agent.learning_store import Store


class LearningStoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "learning"
        self.store = Store(self.root)
        self.addCleanup(self.store.close)

    def test_no_default_consent_and_revocation_survives_restart(self):
        self.assertIsNone(self.store.active())
        with self.assertRaises(ValueError):
            self.store.samples("missing")
        grant = self.store.grant()
        self.assertEqual(self.store.grant(), grant)
        other = Store(self.root)
        self.addCleanup(other.close)
        self.assertEqual(other.active(), grant)
        other.revoke(grant)
        self.assertIsNone(self.store.active())
        new = self.store.grant()
        self.assertNotEqual(grant, new)
        for read in (self.store.samples, self.store.episodes, self.store.freeze):
            with self.assertRaises(ValueError):
                read(grant)
        self.assertEqual(self.store.samples(new), [])

    def test_deduplicate_images_keep_every_episode_and_prelabel(self):
        from gui_agent.demonstration import automate
        grant = self.store.grant()
        episode = automate()
        first = self.store.collect(grant, episode)
        second = self.store.collect(grant, episode, source="auto")
        self.assertNotEqual(first, second)
        self.assertCountEqual(self.store.episodes(grant), [first, second])
        samples = self.store.samples(grant)
        self.assertEqual(len(samples), 3)
        self.assertEqual({s.scene for s in samples}, {"city", "drawer", "notice"})
        for item in samples:
            self.assertEqual((item.status, item.revision), ("pending", 0))
            expected = next(step.before for step in episode.steps if step.before.scene == item.scene)
            self.assertEqual((item.control, item.box), (expected.control, expected.box))
            self.assertEqual(self.store.image(grant, item.id), expected.png)
        self.assertEqual(self.store.episode(grant, first), episode)

    def test_validate_complete_trajectory_before_any_storage(self):
        from gui_agent.demonstration import automate
        item = automate()
        grant = self.store.grant()
        step = item.steps[-1]
        fake = replace(step, after=replace(step.after, png=step.after.png + b"hidden sample"))
        for episode, source in ((item, "unknown"), (replace(item, steps=item.steps[:-1]), "manual"),
                                (replace(item, steps=(*item.steps[:-1], fake)), "auto")):
            with self.assertRaises(ValueError):
                self.store.collect(grant, episode, source=source)
        self.assertEqual(self.store.samples(grant), [])
        self.assertEqual(self.store.episodes(grant), [])
        self.store.revoke(grant)
        with self.assertRaises(ValueError):
            self.store.collect(grant, item)

    def review(self, grant, item, **changes):
        fields = dict(scene=item.scene, control=item.control, box=item.box, revision=item.revision,
                      status="approved")
        return self.store.review(grant, item.id, **(fields | changes))

    def test_review_history_and_stale_editor_do_not_change_original_episode(self):
        from gui_agent.demonstration import automate
        grant = self.store.grant()
        episode = automate()
        episode_id = self.store.collect(grant, episode)
        sample = next(s for s in self.store.samples(grant) if s.scene == "city")
        fixed = self.review(grant, sample, scene="world", box=(10, 370, 18, 30))
        self.assertEqual((fixed.scene, fixed.revision), ("world", 1))
        with self.assertRaises(ValueError):
            self.review(grant, sample)
        rejected = self.review(grant, fixed, status="rejected")
        self.assertEqual(self.store.history(grant, sample.id), [sample, fixed, rejected])
        self.assertIn(rejected, self.store.samples(grant))
        self.assertEqual(self.store.episode(grant, episode_id), episode)

    def test_closed_label_vocabulary_box_bounds_and_integer_versions(self):
        from gui_agent.demonstration import automate
        grant = self.store.grant()
        self.store.collect(grant, automate())
        sample = next(s for s in self.store.samples(grant) if s.scene == "city")
        for fields in (dict(scene="private"), dict(control="notice.x"), dict(box=(0, 0, 477, 846)),
                       dict(box=(0, 0, 1, 847)), dict(box=(2, 3, 0, 12)), dict(box=(-1, 2, 3, 4)),
                       dict(box=(False, 0, 20, 1)), dict(revision=False), dict(status="applied")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.review(grant, sample, **fields)
        self.assertEqual(self.store.history(grant, sample.id), [sample])

    def approve_variant(self, grant, variant):
        from gui_agent.demonstration import automate
        self.store.collect(grant, automate(variant=variant), source="auto")
        for item in self.store.samples(grant):
            if item.status == "pending" and item.scene != "notice":
                self.review(grant, item)

    def test_freeze_only_reviewed_distinct_samples_and_never_split_one_variant(self):
        grant = self.store.grant()
        self.approve_variant(grant, 0)
        with self.assertRaises(ValueError):
            self.store.freeze(grant)
        self.approve_variant(grant, 1)
        directory = self.store.freeze(grant)
        self.assertEqual(self.store.latest_snapshot(grant), directory)
        self.assertEqual(directory.parent, self.root / "datasets")
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["version"], manifest["grant_id"]), (1, grant))
        data = manifest["samples"]
        self.assertEqual(len({row["file"] for row in data}), 4)
        for row in data:
            content = (directory / row["file"]).read_bytes()
            self.assertEqual(row["file"], hashlib.sha256(content).hexdigest() + ".png")
        for split in ("train", "val"):
            part = [row for row in data if row["split"] == split]
            self.assertEqual({row["scene"] for row in part}, {"city", "drawer"})
            self.assertEqual(len({row["group"] for row in part}), 1)
        self.assertEqual({row["group"] for row in data}, {0, 1})

    def test_correction_invalidates_only_dependent_exports_and_revoke_removes_data(self):
        grant = self.store.grant()
        self.approve_variant(grant, 0)
        self.approve_variant(grant, 1)
        first = self.store.freeze(grant)
        (first / "checkpoint.pt").write_bytes(b"simulated")
        notices = [s for s in self.store.samples(grant) if s.scene == "notice"]
        updated = [self.review(grant, item) for item in notices]
        second = self.store.freeze(grant)
        self.review(grant, updated[0], status="rejected")
        self.assertTrue((first / "manifest.json").is_file())
        self.assertFalse((second / "manifest.json").exists())
        self.assertFalse(list(second.glob("*.png")))
        self.store.revoke(grant)
        self.assertFalse((first / "manifest.json").exists())
        self.assertFalse((first / "checkpoint.pt").exists())
        self.assertFalse(list(first.glob("*.png")))
        new = self.store.grant()
        with self.assertRaises(ValueError):
            self.store.image(new, updated[0].id)
        self.assertFalse(self.store.samples(new))

    def test_duplicate_observations_keep_previous_human_decision(self):
        from gui_agent.demonstration import automate
        grant = self.store.grant()
        episode = automate("world", notice=False, variant=5)
        self.store.collect(grant, episode)
        item = self.store.samples(grant)[0]
        rejected = self.review(grant, item, status="rejected")
        trace = self.store.collect(grant, episode, source="auto")
        self.assertIn(rejected, self.store.samples(grant))
        self.assertEqual(self.store.episode(grant, trace), episode)
        self.assertEqual(len(self.store.episodes(grant)), 2)

    def test_corrupt_pixels_fail_closed_for_replay_and_export(self):
        grant = self.store.grant()
        self.approve_variant(grant, 0)
        self.approve_variant(grant, 1)
        conn = sqlite3.connect(self.root / "learning.db")
        self.addCleanup(conn.close)
        with conn:
            conn.execute("UPDATE samples SET png=? WHERE variant=1", (b"invalid",))
        with self.assertRaises(ValueError):
            self.store.episode(grant, self.store.episodes(grant)[0])
        with self.assertRaises(ValueError):
            self.store.freeze(grant)
        self.assertFalse(list((self.root / "datasets").glob("*/*")))

    def test_revocation_does_not_follow_manifest_paths_or_remove_other_files(self):
        grant = self.store.grant()
        for variant in (2, 3):
            self.approve_variant(grant, variant)
        directory = self.store.freeze(grant)
        protected = directory / "unrelated.png"
        protected.write_bytes(b"test")
        (directory / "manifest.json").write_text('{"samples":[{"file":"unrelated.png"}]}')
        self.store.revoke(grant)
        self.assertEqual(protected.read_bytes(), b"test")
        self.assertFalse((directory / "manifest.json").exists())
