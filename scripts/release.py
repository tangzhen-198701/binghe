import argparse
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

parser = argparse.ArgumentParser()
parser.add_argument("--macos", action="store_true", help="Build an unpack-and-start macOS folder")
mac = parser.parse_args().macos

root = Path(__file__).resolve().parents[1]
out = root / "dist"
out.mkdir(exist_ok=True)
filename = "IceAgeAutoCompanion-macOS.zip" if mac else "IceAgeAutoCompanion.zip"
with ZipFile(out / filename, "w", ZIP_DEFLATED) as archive:
    def include(path):
        relative = path.relative_to(root).as_posix()
        if mac:
            if path.suffix == ".cmd" or relative in ("requirements.txt", "AGENTS.md"):
                return
            if path.name.startswith("test_") or ("/tests/" in relative and path.name != "rotation_fixture.mjs"):
                return
            relative = "IceAgeAutoCompanion/" + relative
        if path.suffix in (".command", ".sh"):
            # Preserve POSIX executable bits and LF even when packaged on Windows.
            info = ZipInfo.from_file(path, relative)
            info.create_system = 3
            info.external_attr = 0o100755 << 16
            archive.writestr(info, path.read_bytes().replace(b"\r\n", b"\n"), ZIP_DEFLATED)
        else:
            archive.write(path, relative)

    for name in ("README.md", "requirements.txt", "package.json", "pnpm-workspace.yaml",
                 "MACOS.md", "requirements-macos.txt", "start.command", "learn.command", "scripts/macos.sh",
                 "pnpm-lock.yaml", "start.cmd", "learn.cmd", ".gitignore", "AGENTS.md",
                 "config/gameplay.json", "config/cultivation.json", "config/agent.json",
                 "scripts/fixtures/queue_notice.json", "scripts/fixtures/wjdr_inventory.json"):
        include(root / name)
    # Include the knowledge base without bundling local recordings.
    for path in sorted((root / "docs").glob("[0-9][0-9]-*/*.md")):
        include(path)
    name = "docs/09-实测记录/assets/videos/README.md"
    include(root / name)
    for icon in ("helmet", "bracers", "armor", "boots", "archers", "infantry", "cavalry"):
        name = f"docs/05-战斗与武将/equipment/{icon}.png"
        include(root / name)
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
                    include(path)
    # Only ship packages on the built-in list and their bundled templates.
    for game in ("sgbh", "wjdr"):
        base = root / "packages/core/game_packs" / game
        for package in sorted(base.rglob("__init__.py")):
            for path in sorted(package.parent.glob("*.py")):
                include(path)
        for path in sorted((base / "assets").glob("*.png")):
            include(path)

