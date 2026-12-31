"""Compatibility alias for game_packs.sgbh.agent.synthetic."""
import sys
from game_packs.sgbh.agent import synthetic as _impl

sys.modules[__name__] = _impl
