"""Original production entry point for the SGBH desktop application."""
import sys
from sgbh_ui import app as _app

if __name__ == "__main__":
    _app.main()
else:
    sys.modules[__name__] = _app
