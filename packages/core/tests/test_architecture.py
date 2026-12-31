"""Package boundaries, compatibility and operation with a missing game."""
import ast
import importlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


CORE = Path(__file__).resolve().parents[1]
ROOT_ALIASES = {"daily", "gameplay", "plan_executor", "runner", "rotation", "task_result"}
AGENT_ALIASES = {
    "demonstration", "environment", "extensions", "migration", "observation", "perception",
    "planner", "runner", "screen_adapter", "shadow", "synthetic", "validation",
}


class ArchitectureTests(unittest.TestCase):
    def test_no_implementations_at_old_paths(self):
        self.assertEqual({p.stem for p in CORE.glob("*.py")}, ROOT_ALIASES)
        for base, names in ((CORE, ROOT_ALIASES), (CORE / "gui_agent", AGENT_ALIASES)):
            for name in names:
                path = base / f"{name}.py"
                tree = ast.parse(path.read_text(encoding="utf-8"))
                if name == "gameplay":
                    self.assertIsInstance(tree.body[-1], ast.If)
                    self.assertEqual(ast.unparse(tree.body[-1].body[0]), "_impl.main()")
                    tree.body[-1:] = tree.body[-1].orelse
                self.assertEqual([type(n) for n in tree.body],
                                 [ast.Expr, ast.Import, ast.ImportFrom, ast.Assign], path)
                self.assertEqual(ast.unparse(tree.body[-1]), "sys.modules[__name__] = _impl", path)

    def test_original_gameplay_command_still_validates_the_file(self):
        from game_packs.sgbh.policies.gameplay import load_rules
        result = subprocess.run([sys.executable, "-E", "-B", "-X", "utf8", "packages/core/gameplay.py"],
                                cwd=CORE.parents[1], capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), load_rules().summary().strip())

    def test_common_layers_do_not_import_game_implementations(self):
        # Also check imports inside functions, especially late imports on error paths.
        games = {p.name for p in (CORE / "game_packs").iterdir() if (p / "__init__.py").is_file()}
        blocked = {f"game_packs.{game}" for game in games}
        blocked.update(f"gui_agent.{name}" for name in AGENT_ALIASES)
        blocked.update(ROOT_ALIASES)
        for folder in ("infrastructure", "scheduler", "game_families", "gui_agent"):
            self.assertTrue((CORE / folder / "__init__.py").is_file(), folder)
            for path in (CORE / folder).rglob("*.py"):
                code = ast.parse(path.read_text(encoding="utf-8-sig"))
                if path.parent == CORE / "gui_agent" and path.stem in AGENT_ALIASES:
                    continue
                for node in ast.walk(code):
                    if isinstance(node, ast.ImportFrom):
                        module = node.module or ""
                        if node.level and folder == "gui_agent":
                            module = f"gui_agent.{module}".rstrip(".")
                        names = [module] + [f"{module}.{alias.name}" for alias in node.names]
                    elif isinstance(node, ast.Import):
                        names = [alias.name for alias in node.names]
                    else:
                        continue
                    for name in names:
                        self.assertFalse(any(name == key or name.startswith(key + ".") for key in blocked),
                                         f"{path.name}:{node.lineno} imports {name}")

    def test_legacy_entries_share_state_with_their_new_location(self):
        for name, target in (
            ("daily", "game_packs.sgbh.tasks.daily.daily"),
            ("gameplay", "game_packs.sgbh.policies.gameplay"),
            ("runner", "game_packs.sgbh.execution.runner"),
            ("rotation", "scheduler.rotation"),
            ("task_result", "scheduler.task_result"),
            ("gui_agent.planner", "game_packs.sgbh.agent.planner"),
            ("gui_agent.observation", "game_packs.sgbh.agent.observation"),
        ):
            with self.subTest(name=name):
                self.assertIs(importlib.import_module(name), importlib.import_module(target))

    def test_winter_runs_with_no_sgbh_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("gui_agent", "scheduler", "infrastructure", "game_families", "game_packs"):
                shutil.copytree(CORE / folder, root / folder,
                                ignore=shutil.ignore_patterns("sgbh", "__pycache__"))
            probe = """
from pathlib import Path
import sys
from game_packs import WJDR, builtins_registry
from gui_agent.host import OfflineHost
from gui_agent.session import Scope
from gui_agent.settings import Settings
registry = builtins_registry()
try:
    registry.resolve("sgbh")
except ValueError as exc:
    assert str(exc) == "pack_unavailable", exc
else:
    raise AssertionError("missing game resolved")
host = OfflineHost(registry, Path("state"))
settings = Settings.for_pack(WJDR, enabled=True, mode="simulator")
with host.open(Scope("wjdr", "a", "role1"), "target", settings, WJDR.goals[0]) as session:
    report = session.run()
    assert report.goal_met and report.inputs == 0 and report.details.items[0].qty == 40
assert not any(name.startswith("game_packs.sgbh") for name in sys.modules)
assert not Path("state").exists()
from gui_agent.teaching import TeachingManager
from gui_agent.session import SessionPool, Storage
learning = TeachingManager(Storage(Path("learning").resolve(), Scope("wjdr", "a", "role1")),
                           SessionPool(), registry)
try:
    learning.authorize()
    label = learning.record("inventory", "field", "40", field_id="rose")
    assert learning.approve(label).status == "approved"
    assert learning.store.regions(learning.grant) == {}
    learning.revoke()
finally:
    learning.close()
assert not any(name.startswith("game_packs.sgbh") for name in sys.modules)
"""
            result = subprocess.run([sys.executable, "-E", "-B", "-c", probe], cwd=root,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
