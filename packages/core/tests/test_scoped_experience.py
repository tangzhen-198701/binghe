"""Real SQLite connections and both offline games. No desktop or gameplay worker."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from game_packs import SGBH, builtins_registry
from gui_agent.experience import ExperienceManager
from gui_agent.session import Scope, Storage, SessionPool
from gui_agent.teaching import TeachingManager


class ExperienceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.registry = builtins_registry()
        self.pool = SessionPool()
        self.owner = Scope("sgbh", "a", "role1")
        self.a = self.open(self.owner)
        self.b = self.open(replace(self.owner, account_id="b"))
        self.c = self.open(replace(self.owner, profile_id="role2"))
        self.w = self.open(replace(self.owner, game_id="wjdr"))

    def open(self, scope):
        m = TeachingManager(Storage(self.root, scope), self.pool, self.registry)
        self.addCleanup(m.close)
        m.authorize()
        return ExperienceManager(m)

    def test_private_game_and_family_with_matching_topics_only(self):
        self.a.approve(self.a.record("drawer", "private", "仅当前角色的备注"))
        g = self.a.record("drawer", "game", "verify_map")
        public = self.a.record("drawer", "slg", "compare_counts")
        with self.assertRaises(ValueError):
            self.a.approve(public)
        self.assertFalse(self.b.retrieve("drawer"))
        self.a.approve(g, share=True)
        self.a.approve(public, share=True)
        self.assertEqual([m.level for m in self.a.retrieve("drawer")], ["private", "game", "slg"])
        for target in (self.b, self.c):
            self.assertEqual([m.level for m in target.retrieve("drawer")], ["game", "slg"])
            self.assertFalse(target.entries())
        tips = self.w.retrieve("inventory")
        self.assertEqual([m.level for m in tips], ["slg"])
        self.assertIn("数量", tips[0].reason)
        self.assertFalse(self.w.retrieve("notice"))
        with self.assertRaises(ValueError):
            self.w.retrieve("drawer")
        self.assertFalse(self.a.retrieve("notice"))
        shared_data = (self.root / "shared/advice.db").read_bytes()
        for secret in ("仅当前角色的备注", "role1", self.a.manager.grant, public.id):
            self.assertNotIn(secret.encode(), shared_data)

    def test_no_sharing_of_arbitrary_payloads_or_foreign_actions(self):
        for level, text in (("slg", "notice.close"), ("game", "account=a"), ("global","compare_counts")):
            with self.assertRaises(ValueError):
                self.a.record("drawer", level, text)
        with self.assertRaises(ValueError):
            self.w.record("notice", "game", "verify_notice")
        tip = self.a.record("notice", "game", "verify_notice")
        with self.assertRaises(ValueError):
            self.b.approve(tip, share=True)
        self.a.approve(tip, share=True)
        self.assertFalse(self.w.retrieve("notice"))
        self.assertEqual(len(self.b.retrieve("notice")), 1)

    def test_correction_revision_disable_and_revoke_visible_without_restart(self):
        tip = self.a.record("drawer", "slg", "compare_counts")
        approved = self.a.approve(tip, share=True)
        self.assertTrue(self.w.retrieve("inventory"))
        with self.assertRaises(ValueError):
            self.a.correct(approved, "leak")
        self.assertTrue(self.w.retrieve("inventory"))
        change = self.a.correct(approved, "unknown_not_zero")
        self.assertFalse(self.w.retrieve("inventory"))
        with self.assertRaises(ValueError):
            self.a.disable(approved)
        value = self.a.approve(change, share=True)
        self.assertEqual(self.w.retrieve("inventory")[0].code, "unknown_not_zero")
        stopped = self.a.disable(value)
        self.assertFalse(self.w.retrieve("inventory"))
        final = self.a.revoke(stopped)
        self.assertEqual([i.status for i in self.a.history(final)],
                         ["pending", "approved", "pending", "approved", "disabled", "revoked"])
        with self.assertRaises(ValueError):
            self.a.correct(final, "compare_counts")

    def test_reopened_profile_and_stale_rules_and_grant(self):
        old = self.a.approve(self.a.record("drawer", "private", "仅离线核对"))
        self.a.approve(self.a.record("drawer", "slg", "compare_counts"), share=True)
        self.a.manager.close()
        resumed = self.open(self.owner)
        self.assertEqual(len(resumed.retrieve("drawer")), 2)
        with self.assertRaises(ValueError):
            resumed.disable(old)
        for spec in (replace(SGBH, version="2"), replace(SGBH, rules_version="later")):
            with patch.object(self.registry, "manifest", return_value=spec):
                self.assertFalse(self.w.retrieve("inventory"))
                self.assertFalse(resumed.retrieve("drawer"))
        resumed.manager.revoke()
        self.assertFalse(self.w.retrieve("inventory"))
        with self.assertRaises(ValueError):
            resumed.retrieve("drawer")

    def test_receiving_profile_cannot_remove_source_and_duplicate_tips_are_deduped(self):
        for owner in (self.a, self.b):
            owner.approve(owner.record("drawer", "slg", "compare_counts"), share=True)
        self.assertEqual(len(self.w.retrieve("inventory")), 1)
        self.a.manager.revoke()
        self.assertEqual(len(self.w.retrieve("inventory")), 1)
        self.b.manager.revoke()
        self.assertFalse(self.w.retrieve("inventory"))
