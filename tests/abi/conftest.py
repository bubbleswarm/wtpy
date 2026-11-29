"""pytest bootstrap for the offline ABI regression suite.

Run it with the project virtualenv interpreter, without any native library
being loaded::

    D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/abi -q

Importing wtpy needs the repository root on sys.path even when pytest is
started from another working directory, so it is added here explicitly.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]

if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
