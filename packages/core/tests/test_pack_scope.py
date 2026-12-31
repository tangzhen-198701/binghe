"""Scope collisions, consent and concurrency on disposable local stores only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import UUID

from game_packs import SGBH
from gui_agent.journal import Journal
from gui_agent.session import Scope, SessionPool, Storage, Expired
from gui_agent.settings import Settings


A = Scope("sgbh", "account-a", "role1")
B = replace(A, account_id="account-b")
C = replace(A, game_id="test")
D = replace(A, profile_id="role2")
ON = Settings(enabled=True, mode="simulator")


class ScopeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "state"
        self.pool = SessionPool()

    def test_reject_path_alias_and_db_hardlink(self):
        for value in ("A", "role1.", "c:x", "con", "com9", ".", "..", "a/b", "a\\b", "", "a "):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Scope("sgbh", value, "role")
        self.assertFalse(self.root.exists())
        target = Storage(self.root, B).journal_path()
        source = Storage(self.root, A).journal_path()
        source.touch()
        target.hardlink_to(source)
        with self.assertRaises(ValueError):
            Storage(self.root, B).journal_path()

    def test_pending_persists_only_in_same_profile(self):
        for scope in (A, B, C, D):
            with Journal(Storage(self.root, scope).journal_path()) as journal:
                self.assertIsNone(journal.pending("simulator/queue.inspect"))
                ticket = journal.reserve("simulator/queue.inspect", "drawer.open")
                if scope != A:
                    journal.resolve("simulator/queue.inspect", ticket)
        with Journal(Storage(self.root, A).journal_path()) as journal:
            self.assertEqual(journal.pending("simulator/queue.inspect"), ("drawer.open", "unresolved_input"))

    def test_generation_and_final_gate(self):
        pool = self.pool
        old = pool.start(A, "window", ON, "queue.inspect", "simulator")
        for scope, target in ((B, "window"), (A, "other")):
            with self.assertRaisesRegex(ValueError, "busy"):
                pool.start(scope, target, ON, "queue.inspect", "simulator")
        with self.assertRaises(ValueError):
            pool.start(C, "other", ON, "queue.inspect", "simulator")
        entered, release = Event(), Event()
        def dispatch():
            with pool.guard(old):
                entered.set()
                release.wait(2)
        with ThreadPoolExecutor(2) as workers:
            send = workers.submit(dispatch)
            self.assertTrue(entered.wait(2))
            revoke = workers.submit(pool.end, old)
            self.assertFalse(revoke.done())
            release.set()
            send.result()
            revoke.result()
        new = pool.start(B, "window", ON, "queue.inspect", "simulator")
        self.assertGreater(new.generation, old.generation)
        self.assertNotEqual(old.session_id, new.session_id)
        pool.end(old)
        for stale in (old, replace(new, scope=A), replace(new, generation=old.generation)):
            with self.assertRaises(Expired), pool.guard(stale):
                self.fail("stale callback")
        with pool.guard(new):
            self.assertEqual(new.rules_version, SGBH.rules_version)

    def test_same_grant_episode_digest_and_export_ids_do_not_cross(self):
        from gui_agent.demonstration import automate
        from gui_agent.learning_store import Store
        episodes = [automate(variant=v) for v in (0, 1)]
        stores, exports, ids = [], [], []
        for scope in (A, B, C, D):
            store = Store(Storage(self.root, scope).learning_root())
            stores.append(store)
            self.addCleanup(store.close)
            # Force the exact same local keys and simulator bytes in all four databases.
            seq = count(1)
            with patch("gui_agent.learning_store.uuid4", side_effect=lambda: UUID(int=next(seq))):
                grant = store.grant()
                first = store.collect(grant, episodes[0])
                n = len(store.samples(grant))
                store.collect(grant, episodes[0])
                self.assertEqual(n, len(store.samples(grant)))
                store.collect(grant, episodes[1])
                for s in store.samples(grant):
                    store.review(grant, s.id, scene=s.scene, control=s.control, box=s.box,
                                 status="approved", revision=s.revision)
                ids.append((grant, first, s.id))
                exports.append(store.freeze(grant))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(set(exports)), 4)
        stores[0].revoke(grant)
        self.assertIsNone(stores[0].active())
        self.assertFalse((exports[0] / "manifest.json").exists())
        for store, path in zip(stores[1:], exports[1:]):
            self.assertEqual(len(store.episodes(grant)), 3)
            self.assertEqual(store.latest_snapshot(grant), path)
            self.assertEqual(len(store.history(grant, s.id)), 2)
