"""Compatibility alias for game_packs.sgbh.agent.environment."""
import sys
from game_packs.sgbh.agent import environment as _impl

sys.modules[__name__] = _impl
