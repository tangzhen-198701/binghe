"""Compatibility alias for game_packs.sgbh.agent.shadow."""
import sys
from game_packs.sgbh.agent import shadow as _impl

sys.modules[__name__] = _impl
