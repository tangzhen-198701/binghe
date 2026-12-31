"""Compatibility alias for game_packs.sgbh.execution.runner."""
import sys
from game_packs.sgbh.execution import runner as _impl

sys.modules[__name__] = _impl
