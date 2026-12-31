"""Fail-closed configuration for the standalone offline runner."""
import json
import math
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Literal

from game_packs import LEGACY
from .registry import Manifest


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _check_value(value: object, depth: int = 0) -> None:
    if depth > 16:
        raise ValueError("JSON nesting limit exceeded")
    if isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")  # Reject escaped lone surrogates, including in keys.
            _check_value(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_value(item, depth + 1)
    elif isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite JSON number")


def strict_json(data: bytes) -> object:
    """Decode UTF-8 after the caller applies its own byte limit."""
    if type(data) is not bytes:
        raise ValueError("expected JSON bytes")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
        _check_value(value)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("invalid UTF-8 JSON") from None
    return value


_RESERVED = {"collection", "teaching", "memory", "training"}
_LIMITS = {
    "max_inputs": (0, 4), "max_samples_per_check": (2, 4),
    "max_replans": (0, 2), "deadline_ms": (1, 30_000),
}


@dataclass(frozen=True, slots=True)
class Settings:
    enabled: bool = False
    mode: Literal["shadow", "simulator", "replay"] = "shadow"
    allowed_skills: tuple[str, ...] = LEGACY.skills
    allowed_goals: tuple[str, ...] = LEGACY.goals
    manifest: Manifest = field(default=LEGACY, kw_only=True, repr=False)
    max_inputs: int = 4
    max_samples_per_check: int = 4
    max_replans: int = 2
    deadline_ms: int = 30_000

    @classmethod
    def for_pack(cls, manifest: Manifest, **values):
        values.setdefault("allowed_goals", manifest.goals)
        values.setdefault("allowed_skills", manifest.skills)
        return cls(manifest=manifest, **values)

    def __post_init__(self) -> None:
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be boolean")
        if type(self.mode) is not str or self.mode not in ("shadow", "simulator", "replay"):
            raise ValueError("unsupported offline mode")
        for key, choices in (("allowed_skills", self.manifest.skills), ("allowed_goals", self.manifest.goals)):
            items = getattr(self, key)
            if (type(items) is not tuple or len(items) > len(choices)
                    or any(type(item) is not str or item not in choices for item in items)
                    or len(set(items)) != len(items)):
                raise ValueError(f"invalid {key}")
        for key, (minimum, maximum) in _LIMITS.items():
            value = getattr(self, key)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"invalid {key}")


def load_settings(path: Path, *, manifest: Manifest = LEGACY) -> Settings:
    """Only a missing file is equivalent to defaults. Reject partial opt-ins."""
    limit = 16 * 1024
    try:
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    except FileNotFoundError:
        return Settings.for_pack(manifest)
    if len(raw) > limit:
        raise ValueError("agent configuration too large")
    doc = strict_json(raw)
    if not isinstance(doc, dict) or not {"version", "enabled", "mode"} <= doc.keys():
        raise ValueError("expected agent version, enabled and mode")
    version = doc.pop("version")
    if type(version) is not int or version != 1:
        raise ValueError("unsupported agent configuration version")
    models = doc.pop("models", {})
    if not isinstance(models, dict) or models.keys() - {"scene", "detector", "vlm"}:
        raise ValueError("unknown model configuration")
    if any(value is not False for value in models.values()):
        raise ValueError("models are unavailable in the offline MVP")
    for flag in _RESERVED:
        if doc.pop(flag, False) is not False:
            raise ValueError(f"{flag} is unavailable in the offline MVP")
    if "manifest" in doc or doc.keys() - {f.name for f in fields(Settings)}:
        raise ValueError("unknown agent setting")
    for key in ("allowed_goals", "allowed_skills"):
        if key in doc:
            if not isinstance(doc[key], list):
                raise ValueError(f"expected array for {key}")
            doc[key] = tuple(doc[key])
    # Only the exact, disabled v1 default can stop another pack. Never translate
    # legacy permissions into capabilities, even if this object is later enabled.
    if (manifest != LEGACY and doc["enabled"] is False
            and doc.get("allowed_goals") == LEGACY.goals and doc.get("allowed_skills") == LEGACY.skills):
        doc.update(allowed_goals=(), allowed_skills=())
    return Settings.for_pack(manifest, **doc)
