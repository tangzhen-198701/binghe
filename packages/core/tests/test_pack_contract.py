"""One host and audit contract across both built-in offline packs."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from game_packs import SGBH, WJDR, builtins_registry
from gui_agent.host import OfflineHost
from gui_agent.journal import Journal
from gui_agent.session import Scope, Storage
from gui_agent.settings import Settings, load_settings

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "scripts/fixtures"
INVENTORY = FIXTURES / "wjdr_inventory.json"


class ContractTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.registry = builtins_registry()
        self.host = OfflineHost(self.registry, self.path / "state")

    def open(self, spec=WJDR, replay=None, *, account="a", profile="role1", shadow=False):
        mode = "shadow" if shadow else "replay" if replay else "simulator"
        settings = Settings.for_pack(spec, enabled=True, mode=mode)
        return self.host.open(Scope(spec.game_id, account, profile), "shared", settings,
                              spec.goals[0], replay=replay)

    def test_manifest_context_and_result_contract(self):
        for spec, fixture in ((SGBH, "queue_notice.json"), (WJDR, "wjdr_inventory.json")):
            for source in (None, FIXTURES / fixture):
                for shadow in (True, False):
                    with self.subTest(game=spec.game_id, source=source, shadow=shadow):
                        with self.open(spec, source, shadow=shadow) as session:
                            ctx = session.context
                            self.assertEqual(self.registry.manifest(ctx.scope.game_id), spec)
                            self.assertEqual((ctx.goal, ctx.pack_version, ctx.rules_version),
                                             (spec.goals[0], spec.version, spec.rules_version))
                            result = session.run()
                            self.assertEqual(result.outcome, "preview" if shadow else "success")
                            self.assertFalse(result.pending)
                            self.assertEqual(result.inputs, 0 if shadow or spec == WJDR else 3)
                            if spec == WJDR:
                                self.assertIsNone(result.count)
                                self.assertEqual([i.status for i in result.details.items],
                                                 ["EXPIRING", "CARRY_OVER", "NEEDS_REVIEW"])
                            if shadow or spec == WJDR:
                                self.assertFalse(any(e.status == "attempted" for e in result.events))
                            else:
                                self.assertEqual(result.count, (2, 3))

    def test_disabled_v1_preserves_stop_without_inheriting_any_permission(self):
        legacy = ROOT / "config/agent.json"
        policy = load_settings(legacy, manifest=WJDR)
        self.assertFalse(policy.enabled)
        self.assertEqual((policy.allowed_goals, policy.allowed_skills), ((), ()))
        config = self.path / "config.json"
        for patch_data in ({"enabled": True}, {"allowed_skills": ["attack"]}, {"training": True},
                           {"max_inputs": 100}, {"allowed_goals": ["queue.inspect", "other"]}):
            config.write_text(json.dumps(json.loads(legacy.read_text()) | patch_data))
            with self.assertRaises(ValueError):
                load_settings(config, manifest=WJDR)

    def test_two_accounts_and_one_role_cannot_share_input_or_delivery(self):
        data = json.loads(INVENTORY.read_text(encoding="utf-8"))
        path = self.path / "b.json"
        data["account_id"] = "b"
        data["items"][0]["qty"] = 91
        path.write_text(json.dumps(data), encoding="utf-8")
        settings = Settings.for_pack(WJDR, enabled=True, mode="replay")
        with self.open(replay=INVENTORY) as a, self.host.open(
                Scope("wjdr", "b", "role1"), "second", settings, WJDR.goals[0], replay=path) as b:
            report_b = b.run()
            report_a = a.run()
            self.assertEqual((report_a.details.items[0].qty, report_b.details.items[0].qty), (40, 91))
            self.assertFalse(a.deliver(lambda *_: self.fail("foreign"), report_b))
            self.assertFalse(b.deliver(lambda *_: self.fail("foreign"), report_a))
        self.assertFalse(self.host.root.exists())

    def test_return_to_first_game_ignores_other_reports_and_scope(self):
        with self.open(SGBH) as first:
            old = first.run()
        with self.open() as winter:
            image = winter.run()
            self.assertFalse(winter.deliver(lambda *_: self.fail("stale"), old))
        with self.open(replay=INVENTORY) as manual:
            self.assertEqual(manual.run().details, image.details)
            self.assertGreater(manual.context.generation, winter.context.generation)
        with self.open(SGBH) as again:
            self.assertFalse(again.deliver(lambda *_: self.fail("stale"), image))
            self.assertEqual(again.run(), old)
        self.assertFalse((self.host.root / "profiles/wjdr").exists())
        self.assertEqual([x["status"] for x in self.registry.listing()], ["available", "available"])

    def test_duplicate_pending_scope_cannot_block_winter_and_is_untouched(self):
        path = Storage(self.host.root, Scope("sgbh", "a", "role1")).journal_path()
        with Journal(path) as journal:
            journal.reserve("simulator/queue.inspect", "notice.close")
            journal.reserve("simulator/review_event_inventory", "notice.close")
        original = path.read_bytes()
        with self.open() as s:
            self.assertTrue(s.run().goal_met)
        with self.open(SGBH) as s:
            self.assertTrue(s.run().pending)
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse((self.host.root / "profiles/wjdr").exists())

    def test_wrong_game_account_profile_or_file_never_touches_target(self):
        f = self.path / "input.json"
        data = json.loads(INVENTORY.read_text(encoding="utf-8"))
        for change in ({"game_id": "sgbh"}, {"account_id": "b"}, {"profile_id": "role2"}):
            f.write_text(json.dumps(data | change), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SCOPE_MISMATCH"):
                self.open(replay=f)
        for raw in (b"{}", b'{"a":0,"a":1}', b"x" * 65537, (FIXTURES / "queue_notice.json").read_bytes()):
            f.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.open(replay=f)
        with self.assertRaises(ValueError):
            self.open(SGBH, INVENTORY)
        self.assertFalse(self.host.root.exists())
        with self.open(SGBH) as fresh:
            self.assertTrue(fresh.run().goal_met)

    def test_notice_denied_and_zero_dispatch_even_if_game_is_changed(self):
        from game_packs.wjdr.synthetic import render
        with self.open(SGBH, shadow=True) as s:
            self.assertEqual(s.run().events[0].skill_id, "notice.close")
        with patch("game_packs.wjdr.pack.WinterSource.send_once", side_effect=AssertionError) as send:
            with patch("game_packs.wjdr.synthetic.render", return_value=render(None)), self.open() as s:
                answer = s.run()
                self.assertEqual((answer.reason, answer.inputs), ("notice_needs_review", 0))
            with self.open() as s:
                self.assertTrue(s.run().goal_met)
            send.assert_not_called()
        self.assertFalse(self.host.root.exists())

    def test_broken_winter_pack_does_not_disable_sgbh(self):
        with patch("game_packs.wjdr.pack.Winter", side_effect=ImportError):
            with self.assertRaisesRegex(ValueError, "pack_unavailable"):
                self.open()
        with self.open(SGBH) as s:
            self.assertTrue(s.run().goal_met)
        self.assertEqual(self.registry.listing()[1]["error"], "pack_unavailable")
        with self.open() as winter:
            self.assertTrue(winter.run().goal_met)

    def test_winter_never_imports_sgbh_models_memory_or_opens_disk(self):
        probe = """import sys
from game_packs import WJDR, builtins_registry
from gui_agent.host import OfflineHost
from gui_agent.session import Scope
from gui_agent.settings import Settings
from pathlib import Path
scope = Scope('wjdr','a','role1')
host = OfflineHost(builtins_registry(), Path(sys.argv[1]))
with host.open(scope, 'target', Settings.for_pack(WJDR, enabled=True, mode='simulator'),
               WJDR.goals[0]) as s:
    assert s.run().goal_met
assert not {'torch','torchvision','daily','town_queue','game_packs.sgbh.pack','gui_agent.learning_store',
            'gui_agent.perception', 'gui_agent.planner', 'gui_agent.environment'} & sys.modules.keys()
"""
        proc = subprocess.run([sys.executable, "-B", "-c", probe, str(self.host.root)],
                              cwd=ROOT / "packages/core", capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(self.host.root.exists())
