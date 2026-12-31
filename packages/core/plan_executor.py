"""Compatibility alias for game_packs.sgbh.execution.plan_executor."""
import sys
from game_packs.sgbh.execution import plan_executor as _impl

sys.modules[__name__] = _impl
