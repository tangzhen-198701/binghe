"""Compatibility alias for game_packs.sgbh.agent.migration."""
import sys
from game_packs.sgbh.agent import migration as _impl

sys.modules[__name__] = _impl
