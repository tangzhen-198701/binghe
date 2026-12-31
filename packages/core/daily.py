"""Compatibility alias for game_packs.sgbh.tasks.daily.daily."""
import sys
from game_packs.sgbh.tasks.daily import daily as _impl

sys.modules[__name__] = _impl
