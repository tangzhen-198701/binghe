"""Compatibility alias for game_packs.sgbh.agent.validation."""
import sys
from game_packs.sgbh.agent import validation as _impl

sys.modules[__name__] = _impl
