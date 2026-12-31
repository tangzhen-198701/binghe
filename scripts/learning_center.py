"""Launch the local simulator and opt-in read-only test frame viewer."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]


def default_python():
    if os.environ.get("ICE_TRAIN_PYTHON"):
        return Path(os.environ["ICE_TRAIN_PYTHON"])
    venv = ROOT / ".venv-training"
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if python.is_file():
        return python
    # Optional, machine-local prefill. Starting the window never executes it.
    preference = ROOT / "debug/learning/training-python.txt"
    try:
        with preference.open("r", encoding="utf-8-sig") as stream:
            local = Path(stream.read(1024).strip())
        if local.is_absolute() and not str(local).startswith(("\\\\", "//")) and local.is_file():
            return local
    except (OSError, ValueError):
        pass
    return Path(sys.executable)


def learning_root(game, account, profile):
    if (game, account, profile) == (None, None, None):
        return ROOT / "debug" / "learning"
    from game_packs import builtins_registry
    from gui_agent.session import Scope, Storage
    scope = Scope(game, account, profile)
    builtins_registry().manifest(scope.game_id)
    return Storage(ROOT / "debug" / "gui-agent", scope).learning_root()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--game", help="built-in simulator ID")
    parser.add_argument("--account", help="opaque local account ID")
    parser.add_argument("--profile", help="local role/server ID")
    parser.add_argument("--training-python", type=Path, default=default_python(),
                        help="separate Python environment with torch and torchvision")
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT / "apps/desktop"), str(ROOT / "packages/core")]
    from gui_agent.session import Scope, Storage, SessionPool
    import tkinter as tk
    from learning_center.app import Center

    pool = SessionPool()
    identity = (args.game, args.account, args.profile)
    while True:
        try:
            folder = learning_root(*identity)
            storage = Storage(ROOT / "debug/gui-agent", Scope(*identity)) if identity[0] else None
        except (ValueError, OSError):
            parser.error("请同时提供有效的游戏、账号、角色档案标识，并检查本地目录")
        window = tk.Tk()
        app = Center(window, folder, args.training_python, storage=storage, pool=pool)
        window.mainloop()
        if not app.switching:
            break
        selected = app.next_scope
        identity = (selected.game_id, selected.account_id, selected.profile_id) if selected else (None, None, None)


if __name__ == "__main__":
    main()
