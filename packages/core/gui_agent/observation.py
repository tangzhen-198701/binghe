"""Compatibility alias for game_packs.sgbh.agent.observation."""
import sys
from game_packs.sgbh.agent import observation as _impl

sys.modules[__name__] = _impl
