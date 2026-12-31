"""Compatibility alias for game_packs.sgbh.agent.screen_adapter."""
import sys
from game_packs.sgbh.agent import screen_adapter as _impl

sys.modules[__name__] = _impl
