"""Compatibility alias for scheduler.task_result."""
import sys
from scheduler import task_result as _impl

sys.modules[__name__] = _impl
