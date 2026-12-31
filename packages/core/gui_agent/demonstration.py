"""Compatibility alias for game_packs.sgbh.agent.demonstration."""
import sys
from game_packs.sgbh.agent import demonstration as _impl

sys.modules[__name__] = _impl
