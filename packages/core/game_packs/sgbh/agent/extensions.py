"""Inert extension contracts. No model, storage, device or background worker.

Format checks cannot establish consent, redaction or review. Future providers
must verify authorization and object provenance at every read and write.
"""
import re
from dataclasses import dataclass
from typing import Literal, Protocol

from gui_agent.settings import strict_json


Option = tuple[str, Literal["tap", "observe"], str | None]
_OPTIONS: tuple[Option, ...] = (
    ("notice.close", "tap", "notice.x"),
    ("drawer.open", "tap", "drawer.expand"),
    ("queue.read", "observe", None),
    ("drawer.close", "tap", "drawer.collapse"),
)
_SCENES = ("notice", "map", "drawer")
_TOKENS = (*_SCENES, "city", "world")
_EVIDENCE = ("title", "body", "cross", "map", "arrow", "count")


def _check_id(value: str) -> None:
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("expected opaque ID")


def _check_code(value: str, allowed: tuple[str, ...]) -> None:
    if type(value) is not str or value not in allowed:
        raise ValueError("unknown extension code")


def _check_option(option: Option) -> None:
    if (type(option) is not tuple or len(option) != 3
            or any(part is not None and type(part) is not str for part in option)
            or option not in _OPTIONS):
        raise ValueError("unreviewed model option")


def _check_tokens(items: tuple[str, ...], allowed: tuple[str, ...]) -> None:
    if (type(items) is not tuple or len(items) > len(allowed)
            or any(type(item) is not str or item not in allowed for item in items)
            or len(set(items)) != len(items)):
        raise ValueError("unexpected or duplicate token")


@dataclass(frozen=True, slots=True)
class ModelView:
    """Only the caller holds frame, session, goal, plan revision and deadline."""
    request_id: str
    safe_tokens: tuple[str, ...]
    options: tuple[Option, ...]
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _check_id(self.request_id)
        _check_tokens(self.safe_tokens, _TOKENS)
        _check_tokens(self.evidence_ids, _EVIDENCE)
        if type(self.options) is not tuple or len(self.options) > len(_OPTIONS):
            raise ValueError("invalid model options")
        for option in self.options:
            _check_option(option)
        if len(set(self.options)) != len(self.options):
            raise ValueError("duplicate model option")


class ModelProvider(Protocol):
    """A future local provider returns untrusted bytes only."""

    def suggest(self, view: ModelView, timeout_ms: int) -> bytes: ...


@dataclass(frozen=True, slots=True)
class Suggestion:
    """Advisory result for shadow comparisons. Has no frame or coordinates."""
    request_id: str
    skill_id: str
    action: Literal["tap", "observe"]
    control_id: str | None
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        _check_id(self.request_id)
        _check_option((self.skill_id, self.action, self.control_id))
        _check_tokens(self.evidence_ids, _EVIDENCE)
        if not self.evidence_ids:
            raise ValueError("missing suggestion evidence")


def parse_suggestion(data: bytes, view: ModelView) -> Suggestion | None:
    """Validate one reply against a caller-owned, unique and still-current request."""
    if type(data) is not bytes or len(data) > 2048 or type(view) is not ModelView:
        raise ValueError("invalid model reply or request")
    reply = strict_json(data)
    if not isinstance(reply, dict) or reply.get("request_id") != view.request_id:
        raise ValueError("unexpected model request ID")
    if reply == {"request_id": view.request_id, "action": "abstain"}:
        return None
    if reply.keys() != {"request_id", "skill_id", "action", "control_id", "evidence_ids"}:
        raise ValueError("invalid suggestion fields")
    option = (reply["skill_id"], reply["action"], reply["control_id"])
    if option not in view.options:
        raise ValueError("suggestion outside the offered options")
    evidence = reply["evidence_ids"]
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("missing suggestion evidence")
    ids = tuple(evidence)
    _check_tokens(ids, view.evidence_ids)
    return Suggestion(view.request_id, *option, ids)


@dataclass(frozen=True, slots=True)
class Sample:
    """Opaque IDs only. The collector must verify consent, scope and mask review."""
    grant_id: str
    episode_id: str
    interaction_id: str
    redacted_refs: tuple[str, ...]
    mask_rev: str
    label_rev: str

    def __post_init__(self) -> None:
        if type(self.redacted_refs) is not tuple or not self.redacted_refs:
            raise ValueError("expected redacted sample references")
        for value in (self.grant_id, self.episode_id, self.interaction_id, self.mask_rev,
                      self.label_rev, *self.redacted_refs):
            _check_id(value)


class SampleCollector(Protocol):
    def collect(self, sample: Sample) -> str: ...
    def revoke(self, grant_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Correction:
    sample: Sample
    original: Suggestion | None
    selected_control_id: str | None
    reason_code: str
    expected_condition_id: str
    review_rev: str

    def __post_init__(self) -> None:
        if type(self.sample) is not Sample or len(self.sample.redacted_refs) != 2:
            raise ValueError("expected a before and after sample")
        if self.sample.redacted_refs[0] == self.sample.redacted_refs[1]:
            raise ValueError("expected distinct sample references")
        if self.original is not None and type(self.original) is not Suggestion:
            raise ValueError("invalid original suggestion")
        if self.selected_control_id is not None:
            _check_code(self.selected_control_id, ("notice.x", "drawer.expand", "drawer.collapse"))
        _check_code(self.reason_code, ("wrong_scene", "wrong_control", "wrong_count",
                                       "missing_evidence", "unsafe"))
        _check_code(self.expected_condition_id, ("map", "drawer", "count", "handoff"))
        _check_id(self.review_rev)


class Teaching(Protocol):
    """Queue demonstrations for offline review only."""

    def submit(self, correction: Correction) -> str: ...
    def revoke(self, grant_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class Experience:
    grant_id: str
    evidence_id: str
    task_key: str
    scene: str
    skill_id: str
    control_id: str | None
    verdict: Literal["verified", "human_correction", "forbidden"]
    ui_rev: str
    rules_rev: str

    def __post_init__(self) -> None:
        for value in (self.grant_id, self.evidence_id, self.ui_rev, self.rules_rev):
            _check_id(value)
        _check_code(self.task_key, ("queue.inspect",))
        _check_code(self.scene, _SCENES)
        _check_option((self.skill_id, "observe" if self.control_id is None else "tap", self.control_id))
        _check_code(self.verdict, ("verified", "human_correction", "forbidden"))


class Memory(Protocol):
    def retrieve(self, task_key: str, ui_rev: str, rules_rev: str,
                 features: tuple[float, ...], tokens: tuple[str, ...],
                 limit: int) -> tuple[Experience, ...]: ...
    def record(self, verified_or_reviewed: Experience) -> None: ...
    def revoke(self, grant_id: str) -> None: ...


class Training(Protocol):
    """Offline only. Future implementations train on frozen, approved samples."""

    def ingest(self, sample: Sample) -> str:
        """Return a stable sample ID. Deduplicate only within one authorized grant."""
        ...

    def revoke(self, grant_id: str) -> None: ...
    def prelabel(self, sample_id: str) -> str: ...
    def review(self, sample_id: str, revision: str, accepted: bool) -> None: ...
    def freeze(self, approved_ids: tuple[str, ...]) -> str: ...
    def train(self, dataset_rev: str, device: Literal["cuda", "mps", "cpu"]) -> str: ...
    def export_onnx(self, model_rev: str, opset: int) -> str: ...
    def evaluate(self, artifact_id: str, holdout_rev: str) -> str: ...
    def promote(self, artifact_id: str, approval_id: str) -> None: ...
    def rollback(self, previous_release: str) -> None: ...
