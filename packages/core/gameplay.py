"""Compatibility alias for game_packs.sgbh.policies.gameplay."""
import sys
from game_packs.sgbh.policies import gameplay as _impl

if __name__ == "__main__":
    _impl.main()
else:
    sys.modules[__name__] = _impl
