"""Trusted registration and legacy settings must both fail closed."""
from dataclasses import replace
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from gui_agent.settings import Settings, load_settings


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("gui_agent.registry"), "missing pack registry")
        from gui_agent.registry import Registry, Manifest
        self.registry = Registry()
        self.spec = Manifest("test", "Test", "1", "r1", ("inspect",), ())

    def test_unknown_duplicate_incompatible_and_broken_factory(self):
        for name in ("", "missing", "TEST", "../test", "com1", "x.y"):
            with self.assertRaises(ValueError):
                self.registry.resolve(name)
        def broken():
            raise ImportError("private details")
        self.registry.register(self.spec, broken)
        with self.assertRaises(ValueError):
            self.registry.register(self.spec, broken)
        with self.assertRaises(ValueError):
            self.registry.register(replace(self.spec, game_id="other", api_major=2), broken)
        with self.assertRaisesRegex(ValueError, "pack_unavailable"):
            self.registry.resolve("test")
        self.assertEqual(self.registry.listing()[0]["error"], "pack_unavailable")
        self.registry.register(replace(self.spec, game_id="liar"), lambda: type("Pack", (), {"manifest": self.spec})())
        with self.assertRaisesRegex(ValueError, "manifest_mismatch"):
            self.registry.resolve("liar")

    def test_listing_has_no_business_imports(self):
        script = """import sys
from game_packs import builtins_registry
from gui_agent.settings import Settings
import gui_agent.runner
registry=builtins_registry()
assert [row['game_id'] for row in registry.listing()] == ['sgbh', 'wjdr']
assert not {'daily', 'town_queue', 'gameplay', 'numpy', 'cv2', 'torch',
            'game_packs.sgbh.pack', 'game_packs.wjdr.pack'} & sys.modules.keys()
assert registry.resolve('sgbh').manifest.goals == ('queue.inspect',)
"""
        proc = subprocess.run([sys.executable, "-B", "-c", script], cwd=Path(__file__).resolve().parents[1],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_failed_dependency_is_local_and_bad_driver_fails_before_start(self):
        from game_packs import builtins_registry
        registry = builtins_registry()
        def broken():
            raise ModuleNotFoundError("private dependency")
        registry.register(self.spec, broken)
        with self.assertRaisesRegex(ValueError, "pack_unavailable"):
            registry.resolve("test")
        self.assertEqual(registry.resolve("sgbh").manifest.game_id, "sgbh")
        self.assertEqual([g["status"] for g in registry.listing()], ["available", "unchecked", "unavailable"])
        for values in (dict(environments=("live",)), dict(skills=("pay", "pay")), dict(goals=())):
            with self.assertRaises(ValueError):
                replace(self.spec, **values)
        self.registry.register(self.spec, lambda: type("Pack", (), {"manifest": self.spec})())
        with self.assertRaisesRegex(ValueError, "invalid_pack"):
            self.registry.resolve("test")

    def test_new_pack_can_have_no_actions_and_v1_keeps_its_allowlist(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = Path(root) / "agent.json"
            cfg.write_text('{"version":1,"enabled":true,"mode":"shadow","allowed_goals":["inspect"]}')
            with self.assertRaises(ValueError):
                load_settings(cfg)
            policy = load_settings(cfg, manifest=self.spec)
            self.assertEqual(policy.allowed_goals, ("inspect",))
            self.assertEqual(policy.allowed_skills, ())
            with self.assertRaises(ValueError):
                replace(policy, allowed_skills=("drawer.open",))
            self.assertFalse(Settings().enabled)
            self.assertEqual(Settings().allowed_goals, ("queue.inspect",))
