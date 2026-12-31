"""Compatibility alias for game_packs.sgbh.agent.extensions."""
import sys
from game_packs.sgbh.agent import extensions as _impl

sys.modules[__name__] = _impl
