"""Offline ownership, callback fencing and per-profile filesystem boundaries."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .registry import identifier
from .settings import Settings


@dataclass(frozen=True, slots=True)
class Scope:
    game_id: str
    account_id: str
    profile_id: str  # One local role on one server, not a login credential.

    def __post_init__(self):
        for key in (self.game_id, self.account_id, self.profile_id):
            identifier(key)


@dataclass(frozen=True, slots=True)
class RunContext:
    scope: Scope
    target_id: str
    generation: int
    session_id: str
    goal: str
    mode: str
    environment: str
    pack_version: str
    rules_version: str


class ScopeMismatch(ValueError):
    """An attributed input belongs to a different game, account or role."""

    def __init__(self):
        super().__init__("SCOPE_MISMATCH")


class Expired(Exception):
    """The result belongs to an ended session."""


class SessionPool:
    """One pool per offline host. No threads, timers or scheduling policy."""
    def __init__(self):
        self._lock = RLock()
        self._active: dict[str, RunContext] = {}
        self._generation = 0

    def start(self, scope: Scope, target: str, settings: Settings, goal: str, kind: str) -> RunContext:
        identifier(target)
        spec = settings.manifest
        if (not settings.enabled or scope.game_id != spec.game_id or goal not in settings.allowed_goals
                or kind not in spec.environments or settings.mode not in (kind, "shadow")):
            raise ValueError("scope_or_policy_mismatch")
        with self._lock:
            if target in self._active or any(c.scope == scope for c in self._active.values()):
                raise ValueError("busy")
            self._generation += 1
            ctx = RunContext(scope, target, self._generation, uuid4().hex, goal,
                             settings.mode, kind, spec.version, spec.rules_version)
            self._active[target] = ctx
            return ctx

    def end(self, ctx: RunContext) -> None:
        with self._lock:
            if self._active.get(ctx.target_id) is ctx:
                del self._active[ctx.target_id]

    @contextmanager
    def guard(self, ctx: RunContext):
        """Keep validation and a short final write indivisible with respect to end()."""
        with self._lock:
            if self._active.get(ctx.target_id) is not ctx:
                raise Expired()
            yield


def _check_path(path: Path):
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError("linked_storage")
    if path.is_file() and path.stat().st_nlink != 1:
        raise ValueError("linked_storage")


@dataclass(frozen=True, slots=True)
class Storage:
    root: Path
    scope: Scope

    def _directory(self, *parts: str, shared=False) -> Path:
        root = self.root.absolute()
        if root.drive.startswith("\\\\") or ".." in root.parts:
            raise ValueError("local_storage_required")
        for parent in reversed(root.parents):
            _check_path(parent)
        _check_path(root)
        root.mkdir(parents=True, exist_ok=True)
        prefix = ("shared",) if shared else ("profiles", self.scope.game_id, self.scope.account_id, self.scope.profile_id)
        for part in (*prefix, *parts):
            root /= part
            _check_path(root)
            root.mkdir(exist_ok=True)
        return root

    def _database(self, name: str, *parts: str, shared=False) -> Path:
        directory = self._directory(*parts, shared=shared)
        for suffix in ("", "-wal", "-shm", "-journal"):
            _check_path(directory / (name + suffix))
        return directory / name

    def journal_path(self) -> Path:
        return self._database("offline.db")

    def advice_path(self) -> Path:
        return self._database("advice.db", shared=True)

    def learning_root(self) -> Path:
        # Explicit opt-in only. Do not open the old global store or grant consent here.
        return self._database("learning.db", "learning").parent
