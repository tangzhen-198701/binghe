"""Trusted distribution metadata. Listing a game never imports its implementation."""
from gui_agent.registry import Manifest, Registry, SceneSpec

SGBH = Manifest("sgbh", "三国：冰河时代", "1", "queue-v1", ("queue.inspect",),
                ("notice.close", "drawer.open", "queue.read", "drawer.close"),
                scene=SceneSpec("queue.inspect", ("city", "world", "drawer", "notice"), (476, 846), "scene-v1"))
WJDR = Manifest("wjdr", "无尽冬日", "1", "wjdr-fixture-1", ("review_event_inventory",), ())

# Only the v1 constructor/decoder needs a default. Explicit selection never falls back.
LEGACY = SGBH


def legacy_media():
    """Lazy codec for the unscoped v1 learning database only."""
    from .sgbh.agent import learning_media
    return learning_media


def _sgbh():
    from .sgbh.pack import ThreeKingdoms
    return ThreeKingdoms()


def _wjdr():
    from .wjdr.pack import Winter
    return Winter()


def builtins_registry() -> Registry:
    registry = Registry()
    registry.register(SGBH, _sgbh)
    registry.register(WJDR, _wjdr)
    return registry
