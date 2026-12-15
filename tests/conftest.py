"""Test setup.

- The pure core is importable as ``core`` without Home Assistant.
- ``custom_components`` is imported here, from this repository, before the Home
  Assistant test plugin can put its own ``testing_config/custom_components``
  first (that one is a regular package and would hide this integration).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "custom_components" / "mementomori"))

import custom_components  # noqa: E402,F401
