"""Compatibility alias for scheduler.rotation."""
import sys
from scheduler import rotation as _impl

sys.modules[__name__] = _impl
