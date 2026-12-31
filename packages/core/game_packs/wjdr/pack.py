"""Read-only offline inventory. Manual snapshots and the pixel demo have distinct sources."""
from dataclasses import dataclass
from pathlib import Path

from game_packs import WJDR
from gui_agent.registry import TeachingPolicy
from gui_agent.contracts import Frame, FrameRef, InputRejected, Pause
from gui_agent.session import Scope, ScopeMismatch
from gui_agent.settings import strict_json
from .inventory import Inventory, parse_inventory, review


@dataclass(frozen=True, slots=True)
class ManualFrame:
    ref: FrameRef
    inventory: Inventory


def _snapshot(path: Path):
    if (path.drive.startswith("\\\\") or path.suffix.lower() != ".json"
            or not path.is_file() or path.absolute() != path.resolve()):
        raise ValueError("expected_local_inventory")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("inventory_too_large")
    data = strict_json(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid_inventory")
    try:
        scope = Scope(data.get("game_id"), data.get("account_id"), data.get("profile_id"))
    except ValueError:
        raise ScopeMismatch() from None
    if scope.game_id != WJDR.game_id:
        raise ScopeMismatch()
    return scope, parse_inventory(data)


class WinterSource:
    def __init__(self, replay: Path | None):
        self.session_id = ""
        self._seq = 0
        self.kind = "simulator" if replay is None else "replay"
        self.scope, self._manual = _snapshot(replay) if replay is not None else (None, None)

    def bind(self, session_id):
        if not session_id or self.session_id:
            raise ValueError("environment_already_used")
        self.session_id = session_id

    def capture(self):
        if not self.session_id:
            raise Pause("session_changed")
        self._seq += 1
        ref = FrameRef(self.session_id, self._seq)
        if self._manual is not None:
            return ManualFrame(ref, self._manual)
        from .synthetic import demo_board, render
        return Frame(ref, render(demo_board()), ())

    def send_once(self, action):
        raise InputRejected("read_only")

    def assert_finished(self):
        expected = 1 if self._manual is not None else 2
        if self._seq != expected:
            raise Pause("unconfirmed")


class InventoryReview:
    def execute(self, port):
        first = port.capture()
        if isinstance(first, ManualFrame):
            # One explicit statement, not two independent observations.
            result = review(first.inventory, first.inventory)
        else:
            before = Winter.observe_image(first.pixels)
            after = Winter.observe_image(port.capture().pixels)
            if len(before.items) != len(after.items):
                raise Pause("unstable_inventory")
            result = review(before, after)
        port.assert_finished()
        port.check()
        preview = port.settings.mode == "shadow"
        port.record("preview" if preview else "verified", "inventory_review")
        return port.finish("preview" if preview else "success", details=result)


class Winter:
    manifest = WJDR
    teaching = TeachingPolicy(("inventory", "notice"), "inventory", (736, 352),
                              (("inventory", "check_period", "先核对规则有效期、阶段和截止时区。"),
                               ("notice", "review_notice", "库存被公告遮挡，暂停并人工核对。")), "slg",
                              (("rose", "秘宝玫瑰"), ("trade_ticket", "贸易券"), ("unknown_ticket", "未知活动券")))

    @classmethod
    def teaching_example(cls):
        from .synthetic import demo_board, render
        first = cls.observe_image(render(demo_board()))
        second = cls.observe_image(render(demo_board()))
        return {r.item_id: r.qty for r in review(first, second).items if r.qty is not None}

    def create_task(self, goal):
        if goal not in self.manifest.goals:
            raise ValueError("unsupported_goal")
        return InventoryReview()

    def environment(self, replay=None):
        return WinterSource(replay)

    @staticmethod
    def observe_image(pixels):
        from .vision import observe_image
        return observe_image(pixels)
