import os
import sys
import unittest
from pathlib import Path

import coverage

root = Path(__file__).resolve().parents[1]
os.chdir(root)
dirs = [root / p for p in ("packages/core", "packages/device", "apps/desktop")]
sys.path[:0] = list(map(str, dirs))
report = coverage.Coverage(
    source=list(map(str, dirs)), omit=["*/tests/*", "*/node_modules/*"]
)
report.start()
suite = unittest.TestSuite(
    unittest.TestLoader().discover(str(d / "tests")) for d in dirs
)
result = unittest.TextTestRunner(verbosity=2).run(suite)
report.stop()
report.save()
report.html_report(directory="htmlcov")
report.report(show_missing=True)
sys.exit(not result.wasSuccessful())
