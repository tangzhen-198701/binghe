from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
out = root / "dist"
out.mkdir(exist_ok=True)
with ZipFile(out / "IceAgeAutoCompanion.zip", "w", ZIP_DEFLATED) as archive:
    for name in ("README.md", "requirements.txt", "package.json", "pnpm-workspace.yaml",
                 "pnpm-lock.yaml", "start.cmd", "learn.cmd", ".gitignore", "AGENTS.md",
                 "config/gameplay.json", "config/cultivation.json", "config/agent.json",
                 "scripts/fixtures/queue_notice.json", "scripts/fixtures/wjdr_inventory.json"):
        archive.write(root / name, name)
    # Include the knowledge base without bundling local recordings.
    for path in sorted((root / "docs").glob("[0-9][0-9]-*/*.md")):
        archive.write(path, path.relative_to(root))
    name = "docs/09-实测记录/assets/videos/README.md"
    archive.write(root / name, name)
    for icon in ("helmet", "bracers", "armor", "boots", "archers", "infantry", "cavalry"):
        name = f"docs/05-战斗与武将/equipment/{icon}.png"
        archive.write(root / name, name)
    # Development desktop exports (apps/desktop/devtools and config/development.json) stay local.
    for folder in ("apps/desktop", "apps/desktop/learning_center", "packages/core", "packages/device",
                   "apps/desktop/sgbh_ui", "packages/device/sgbh_adapter",
                   "packages/core/scheduler", "packages/core/infrastructure",
                   "scripts", "packages/core/gui_agent", "packages/core/game_packs",
                   "packages/core/game_families", "packages/core/game_families/slg"):
        base = root / folder
        for pattern in ("*.py", "*.mjs", "package.json", "tests/*.py", "tests/*.mjs"):
            for path in base.glob(pattern):
                if path.name != "test_round_files.py":
                    archive.write(path, path.relative_to(root))
    # Only ship packages on the built-in list and their bundled templates.
    for game in ("sgbh", "wjdr"):
        base = root / "packages/core/game_packs" / game
        for package in sorted(base.rglob("__init__.py")):
            for path in sorted(package.parent.glob("*.py")):
                archive.write(path, path.relative_to(root))
        for path in sorted((base / "assets").glob("*.png")):
            archive.write(path, path.relative_to(root))

