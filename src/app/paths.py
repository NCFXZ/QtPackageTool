# SPDX-License-Identifier: GPL-3.0-or-later
"""Resource locations usable by the standard-library-only native CLI."""
import __main__
from pathlib import Path

IS_COMPILED = bool(getattr(__main__, "__compiled__", False))
APP_DIR = Path(__file__).parents[1] if IS_COMPILED else Path(__file__).parents[2]
RESOURCE_DIR = APP_DIR / "resource"
