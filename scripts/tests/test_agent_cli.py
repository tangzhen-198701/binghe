import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile


SCRIPTS = Path(__file__).resolve().parents[1]
EXAMPLE = SCRIPTS / "fixtures" / "queue_notice.json"


class OfflineCliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def invoke(self, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(SCRIPTS / "agent_replay.py"),
             "--state-dir", "test-state", *map(str, args)],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def test_off_by_default_and_explicit_config_not_overridden(self):
        self.assertEqual(self.invoke()["outcome"], "disabled")
        config = SCRIPTS.parent / "config" / "agent.json"
        self.assertEqual(self.invoke("--demo", "--config", config)["outcome"], "disabled")
        self.assertFalse(list(self.root.iterdir()))

    def test_pack_selection_requires_complete_scope_and_keeps_disabled_idle(self):
        games = self.invoke("--list-games")["games"]
        self.assertEqual([game["game_id"] for game in games], ["sgbh", "wjdr"])
        self.assertEqual(games[1]["goals"], ["review_event_inventory"])
        self.assertEqual(games[1]["skills"], [])
        identity = ("--game", "sgbh", "--account", "a", "--profile", "r")
        for args in (("--game", "sgbh"), ("--profile", "r"), ("--game", "missing", *identity[2:]),
                     ("--account", "../escape", "--profile", "r", "--game", "sgbh")):
            self.assertEqual(self.invoke("--demo", *args, code=2)["outcome"], "invalid")
        config = SCRIPTS.parent / "config" / "agent.json"
        self.assertEqual(self.invoke(*identity, "--demo", "--config", config)["outcome"], "disabled")
        self.assertEqual(self.invoke(*identity, "--shadow", "--demo")["inputs"], 0)
        self.assertFalse(list(self.root.iterdir()))
        result = self.invoke(*identity, "--replay", EXAMPLE)
        self.assertEqual(result["count"], [2, 3])
        self.assertEqual([p.relative_to(self.root).as_posix() for p in self.root.rglob("*.db")],
                         ["test-state/profiles/sgbh/a/r/offline.db"])

    def test_shadow_does_not_create_state_or_send(self):
        result = self.invoke("--shadow", "--replay", EXAMPLE)
        self.assertEqual((result["outcome"], result["inputs"]), ("preview", 0))
        self.assertEqual(result["events"][-1]["skill_id"], "notice.close")
        self.assertEqual(result["events"][-1]["control_id"], "notice.x")
        self.assertFalse(list(self.root.iterdir()))

    def test_read_only_winter_example_manual_and_synthetic(self):
        fixture = EXAMPLE.with_name("wjdr_inventory.json")
        identity = ("--game", "wjdr", "--account", "a", "--profile", "role1")
        manual = self.invoke(*identity, "--replay", fixture)
        demo = self.invoke(*identity, "--demo")
        self.assertEqual(manual["details"], demo["details"])
        self.assertEqual(demo["details"]["items"][0]["remaining_seconds"], 7200)
        self.assertEqual((demo["inputs"], demo["goal_met"]), (0, True))
        self.assertEqual(self.invoke(*identity, "--shadow", "--demo")["outcome"], "preview")
        self.assertEqual(self.invoke(*identity, "--config", SCRIPTS.parent / "config" / "agent.json",
                                     "--demo")["outcome"], "disabled")
        wrong = self.invoke(*identity[:-1], "other", "--replay", fixture, code=2)
        self.assertEqual(wrong["reason"], "SCOPE_MISMATCH")
        self.assertNotIn("details", wrong)
        self.assertNotIn("details", self.invoke("--shadow", "--demo"))
        self.assertFalse(list(self.root.iterdir()))

    def test_configuration_can_select_preview_and_sample_replay(self):
        config = self.root / "config.json"
        for mode, outcome in (("shadow", "preview"), ("replay", "success"), ("simulator", "success")):
            config.write_text(json.dumps(dict(version=1, enabled=True, mode=mode)), encoding="utf-8")
            self.assertEqual(self.invoke("--config", config)["outcome"], outcome)
        result = self.invoke("--config", config, "--replay", EXAMPLE, code=1)
        self.assertEqual((result["outcome"], result["inputs"]), ("not_run", 0))

    def test_demo_and_replay_match_ten_frame_trace(self):
        demo = self.invoke("--demo")
        trace = self.invoke("--replay", EXAMPLE)
        self.assertEqual(demo["events"], trace["events"])
        self.assertTrue(trace["goal_met"])
        self.assertEqual((trace["count"], trace["inputs"]), ([2, 3], 3))
        self.assertEqual([e["frame"] for e in trace["events"] if e["status"] == "attempted"], [2, 4, 8])
        self.assertEqual(trace["events"][-1]["frame"], 10)
        self.assertEqual([p.name for p in self.root.iterdir()], ["test-state"])

    def test_failure_no_echo_or_diagnostic_files(self):
        manifest = self.root / "case.json"
        manifest.write_text('{"secret":"do-not-display"}', encoding="utf-8")
        result = self.invoke("--replay", manifest, code=2)
        self.assertEqual(result["outcome"], "invalid")
        self.assertNotIn("do-not-display", str(result))
        self.assertEqual(list(self.root.iterdir()), [manifest])

    def test_interrupted_replay_persists_pending(self):
        manifest = self.root / "case.json"
        manifest.write_text(json.dumps({"version": 1, "stages": [
            {"expect": "drawer.open"}, {"overlay": "payment"}]}), encoding="utf-8")
        first = self.invoke("--replay", manifest, code=1)
        self.assertEqual((first["pending"], first["inputs"]), (True, 1))
        retry = self.invoke("--replay", manifest, code=1)
        self.assertEqual((retry["pending"], retry["inputs"]), (True, 0))

    def test_release_is_self_contained_without_packaging_local_experiments(self):
        output = self.root / "offline.zip"
        # Redirect the release archive. Leave the developer's distribution intact.
        with patch("zipfile.ZipFile", return_value=ZipFile(output, "w")), patch.object(Path, "mkdir"):
            runpy.run_path(str(SCRIPTS / "release.py"))
        with ZipFile(output) as package:
            names = package.namelist()
            self.assertEqual(len(names), len(set(names)), "duplicate archive entry")
            for path in ("apps/desktop/sgbh_ui/app.py", "apps/desktop/sgbh_ui/worker.py",
                         "packages/core/infrastructure/ocr.py", "packages/core/scheduler/timing.py",
                         "packages/device/sgbh_adapter/__init__.py", "packages/device/sgbh_adapter/web.mjs",
                         "packages/core/game_packs/sgbh/tasks/beacon/beacon_rally.py"):
                self.assertIn(path, names)
            assets = "packages/core/game_packs/sgbh/assets/"
            self.assertEqual({n for n in names if n.startswith(assets)},
                             {assets + p.name for p in (SCRIPTS.parent / assets).glob("*.png")})
            self.assertIn("packages/core/gui_agent/runner.py", names)
            self.assertIn("packages/core/gui_agent/teaching.py", names)
            self.assertIn("packages/core/gui_agent/experience.py", names)
            self.assertIn("apps/desktop/learning_center/knowledge.py", names)
            self.assertIn("packages/core/game_packs/sgbh/queue.py", names)
            self.assertIn("packages/core/game_families/slg/__init__.py", names)
            self.assertIn("packages/core/game_packs/wjdr/pack.py", names)
            self.assertIn("config/agent.json", names)
            self.assertIn("learn.cmd", names)
            self.assertIn("apps/desktop/learning_center/app.py", names)
            self.assertIn("scripts/train_agent_scene.py", names)
            self.assertIn("scripts/scene_pipeline.py", names)
            self.assertIn("packages/core/gui_agent/training.py", names)
            self.assertIn("packages/core/gui_agent/models.py", names)
            self.assertIn("packages/core/gui_agent/scene_catalog.py", names)
            self.assertIn("apps/desktop/learning_center/scenes.py", names)
            self.assertFalse(any(p.startswith("debug/") or p.endswith((".pt", ".pth")) for p in names))
            self.assertEqual([p for p in names if p.startswith("scripts/fixtures/")],
                             ["scripts/fixtures/queue_notice.json", "scripts/fixtures/wjdr_inventory.json"])
            self.assertFalse(any(p.endswith(".db") for p in names))
            package.extractall(self.root / "release")
        desktop = subprocess.run([sys.executable, "-E", "-B", "-X", "utf8", "-c", """
import sys
from pathlib import Path
sys.path[:0] = ["packages/core", "packages/device", "apps/desktop"]
import app, account_worker, plan_executor
from sgbh_ui import worker, desktop_runtime
from game_packs.sgbh.policies.gameplay import RULES_PATH, load_rules
from game_packs.sgbh.tasks.report.quest import game_sample
assert issubclass(desktop_runtime.DesktopExecutor, plan_executor.TaskExecutor)
assert RULES_PATH == Path("config/gameplay.json").resolve()
assert load_rules() is not None
assert game_sample("aid_buttons").size > 0
"""], cwd=self.root / "release", capture_output=True, text=True, timeout=20)
        self.assertEqual(desktop.returncode, 0, desktop.stderr)
        proc = subprocess.run([sys.executable, "-B", "scripts/agent_replay.py", "--replay",
                               "scripts/fixtures/queue_notice.json"], cwd=self.root / "release",
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["goal_met"])
        winter = subprocess.run([sys.executable, "-B", "scripts/agent_replay.py", "--game", "wjdr",
                                 "--account", "a", "--profile", "role1", "--demo"],
                                cwd=self.root / "release", capture_output=True, text=True, timeout=20)
        self.assertEqual(winter.returncode, 0, winter.stderr)
        self.assertEqual(json.loads(winter.stdout)["details"]["items"][1]["status"], "CARRY_OVER")
