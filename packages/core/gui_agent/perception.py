"""Compatibility alias for game_packs.sgbh.agent.perception."""
import sys
from game_packs.sgbh.agent import perception as _impl

sys.modules[__name__] = _impl
