"""Standalone synthetic GUI Agent. Profile IDs only select local offline storage."""
import argparse
import json
import sqlite3
import sys
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "core"))

from game_packs import SGBH, builtins_registry
from gui_agent.journal import Journal
from gui_agent.runtime import Report
from gui_agent.session import Scope, ScopeMismatch
from gui_agent.settings import Settings, load_settings
from scheduler.task_result import outcome_code


def execute(args: argparse.Namespace) -> Report:
    identity = (args.game, args.account, args.profile)
    scoped = any(item is not None for item in (*identity, args.goal))
    registry = builtins_registry()
    if scoped:
        scope = Scope(*identity)
        spec = registry.manifest(scope.game_id)
        if not (args.demo or args.replay):
            raise ValueError("select an offline source")
    else:
        spec = SGBH
    if args.config:
        if args.config.drive.startswith("\\\\") or not args.config.is_file():
            raise ValueError("expected a local agent configuration")
        settings = load_settings(args.config, manifest=spec)
    elif args.demo or args.replay:
        # Explicit standalone experiments. No implied opt-in for other commands.
        settings = Settings.for_pack(spec, enabled=True, mode="simulator" if args.demo else "replay")
    else:
        settings = load_settings(ROOT / "config" / "agent.json")
    if not settings.enabled:
        return Report("disabled", "disabled")
    if args.shadow:
        settings = replace(settings, mode="shadow")
    if scoped:
        from gui_agent.host import OfflineHost
        host = OfflineHost(registry, args.state_dir)
        goal = args.goal if args.goal is not None else spec.goals[0]
        with host.open(scope, "offline", settings, goal, replay=args.replay) as session:
            return session.run()
    from game_packs.sgbh.agent.runner import run
    from game_packs.sgbh.agent.environment import Replay, Simulator
    if args.replay:
        env = Replay.from_file(args.replay)
    elif not args.demo and settings.mode == "replay":
        env = Replay.from_file(ROOT / "scripts" / "fixtures" / "queue_notice.json")
    else:
        env = Simulator(overlay="notice")
    if settings.mode == "shadow":
        return run(env, settings)
    if settings.mode != env.kind:
        return Report("not_run", "environment_denied")
    if args.state_dir.drive.startswith("\\\\"):
        raise ValueError("local state only")
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with Journal(args.state_dir / "offline.db") as journal:
        return run(env, settings, journal=journal)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--list-games", action="store_true", help="list built-in games without loading them")
    parser.add_argument("--game", help="registered game ID, requires account and profile")
    parser.add_argument("--account", help="opaque local account ID")
    parser.add_argument("--profile", help="opaque local role/server ID")
    parser.add_argument("--goal", help="registered goal within the selected game")
    source.add_argument("--demo", action="store_true", help="run the selected game's self-drawn fixture")
    source.add_argument("--replay", type=Path, help="read a local JSON fixture for the selected game")
    parser.add_argument("--shadow", action="store_true", help="only propose the first skill, no input")
    parser.add_argument("--config", type=Path, help="enforce an explicit offline settings file")
    parser.add_argument("--state-dir", type=Path, default=ROOT / "debug" / "gui-agent",
                        help="isolated local directory for pending inputs")
    try:
        args = parser.parse_args()
        if args.list_games:
            print(json.dumps({"games": builtins_registry().listing()}, indent=2))
            return 0
        report = execute(args)
    except ScopeMismatch:
        report = Report("invalid", "SCOPE_MISMATCH")
    except (OSError, ValueError, sqlite3.Error):
        report = Report("invalid", "check_local_config_replay_or_storage")
    data = asdict(report)
    if report.details is None:
        del data["details"]  # Preserve the original queue CLI schema.
    print(json.dumps({**data, "goal_met": report.goal_met,
                      "result_code": outcome_code(report.outcome)}, indent=2))
    if report.outcome == "invalid":
        return 2
    return 0 if report.outcome in ("success", "preview", "disabled") else 1


if __name__ == "__main__":
    raise SystemExit(main())
