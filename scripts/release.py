from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
out = root / "dist"
out.mkdir(exist_ok=True)
with ZipFile(out / "IceAgeAutoCompanion.zip", "w", ZIP_DEFLATED) as archive:
    for name in ("README.md", "requirements.txt", "package.json", "pnpm-workspace.yaml",
                 "pnpm-lock.yaml", "start.cmd", ".gitignore", "AGENTS.md",
                 "config/gameplay.json", "config/cultivation.json"):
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
    for folder in ("apps/desktop", "packages/core", "packages/device", "scripts"):
        base = root / folder
        for pattern in ("*.py", "*.mjs", "package.json", "tests/*.py", "tests/*.mjs", "beacon_assets/*.png"):
            for path in base.glob(pattern):
                if path.name != "test_round_files.py":
                    archive.write(path, path.relative_to(root))

