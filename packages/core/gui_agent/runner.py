"""Compatibility alias for game_packs.sgbh.agent.runner."""
import sys
from game_packs.sgbh.agent import runner as _impl

sys.modules[__name__] = _impl
