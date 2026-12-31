"""Bundled image templates and the original installation's data root."""
from pathlib import Path

PACK = Path(__file__).resolve().parent
ROOT = PACK.parents[3]
ASSETS = PACK / "assets"
