"""Compatibility entry point for the Hotel Booking System.

The canonical launcher remains the repository-root ``run.py``. This wrapper
allows the project to be started from the requested ``src/`` directory without
duplicating or relocating the existing backend/frontend packages.
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

runpy.run_path(str(PROJECT_ROOT / "run.py"), run_name="__main__")
