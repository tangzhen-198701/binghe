"""In-process allowlist. No discovery on disk or imports from user settings."""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .contracts import OfflineEnvironment


def identifier(value: str) -> str:
    # Enforce one spelling on case-insensitive filesystems, including DOS devices.
    if (type(value) is not str or not re.fullmatch("[a-z0-9][a-z0-9_-]{0,62}", value)
            or re.fullmatch("con|prn|aux|nul|(?:com|lpt)[0-9]", value)):
        raise ValueError("invalid_identifier")
    return value


@dataclass(frozen=True, slots=True)
class SceneSpec:
    task: str
    labels: tuple[str, ...]
    size: tuple[int, int]
    version: str


@dataclass(frozen=True, slots=True)
class Manifest:
    game_id: str
    title: str
    version: str
    rules_version: str
    goals: tuple[str, ...]
    skills: tuple[str, ...]
    environments: tuple[str, ...] = ("simulator", "replay")
    api_major: int = 1
    scene: SceneSpec | None = None

    def __post_init__(self):
        identifier(self.game_id)
        for value in (self.title, self.version, self.rules_version):
            if type(value) is not str or not value.strip():
                raise ValueError("invalid_manifest")
        for names in (self.goals, self.skills, self.environments):
            if (type(names) is not tuple
                    or any(type(k) is not str or not re.fullmatch("[a-z][a-z0-9_.-]{0,63}", k) for k in names)
                    or len(set(names)) != len(names)):
                raise ValueError("invalid_manifest")
        if (not self.goals or not self.environments
                or set(self.environments) - {"simulator", "replay"}):
            raise ValueError("unsupported_capability")
        s = self.scene
        if s is not None and (type(s) is not SceneSpec or s.task not in self.goals
                or type(s.labels) is not tuple or not 2 <= len(s.labels) == len(set(s.labels)) <= 64
                or not all(type(label) is str and label for label in s.labels)
                or type(s.size) is not tuple or len(s.size) != 2
                or not all(type(n) is int and 0 < n <= 4096 for n in s.size)
                or not isinstance(s.version, str) or not s.version):
            raise ValueError("invalid_scene_spec")


@dataclass(frozen=True, slots=True)
class TeachingPolicy:
    scenes: tuple[str, ...]
    quantity_scene: str
    size: tuple[int, int]
    # Fixed advice text is supplied by trusted packages. No private annotation is shared.
    advice: tuple[tuple[str, str, str], ...]
    family: str = ""
    fields: tuple[tuple[str, str], ...] = ()


class OfflineSource(OfflineEnvironment, Protocol):
    def bind(self, session_id: str) -> None: ...


class Task(Protocol):
    def execute(self, port): ...


class GamePack(Protocol):
    manifest: Manifest

    def create_task(self, goal: str) -> Task: ...
    def environment(self, replay: Path | None = None) -> OfflineSource: ...


class Registry:
    def __init__(self):
        self._entries: dict[str, tuple[Manifest, Callable[[], GamePack]]] = {}
        self._status: dict[str, str] = {}

    def register(self, spec: Manifest, factory: Callable[[], GamePack]) -> None:
        if (type(spec) is not Manifest or type(spec.api_major) is not int
                or spec.api_major != 1 or not callable(factory)):
            raise ValueError("incompatible_pack")
        if spec.game_id in self._entries:
            raise ValueError("duplicate_game")
        self._entries[spec.game_id] = spec, factory

    def listing(self):
        return [{"game_id": key, "title": spec.title, "version": spec.version,
                 "rules_version": spec.rules_version, "goals": spec.goals,
                 "skills": spec.skills, "environments": spec.environments,
                 "status": ("unchecked" if key not in self._status else
                            "unavailable" if self._status[key] else "available"),
                 "error": self._status.get(key, "")} for key, (spec, _) in self._entries.items()]

    def manifest(self, game_id: str) -> Manifest:
        if identifier(game_id) not in self._entries:
            raise ValueError("unknown_game")
        return self._entries[game_id][0]

    def resolve(self, game_id: str) -> GamePack:
        spec = self.manifest(game_id)
        try:
            pack = self._entries[game_id][1]()
            actual = pack.manifest
        except Exception:
            self._status[game_id] = "pack_unavailable"
            raise ValueError("pack_unavailable") from None
        if type(actual) is not Manifest or actual != spec:
            self._status[game_id] = "manifest_mismatch"
            raise ValueError("manifest_mismatch")
        if not callable(getattr(pack, "create_task", None)) or not callable(getattr(pack, "environment", None)):
            self._status[game_id] = "invalid_pack"
            raise ValueError("invalid_pack")
        self._status[game_id] = ""
        return pack
