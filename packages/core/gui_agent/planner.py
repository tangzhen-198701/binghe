"""Compatibility alias for game_packs.sgbh.agent.planner."""
import sys
from game_packs.sgbh.agent import planner as _impl

sys.modules[__name__] = _impl
