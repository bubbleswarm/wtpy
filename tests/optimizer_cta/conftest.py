"""pytest bootstrap for the offline CTA optimizer regression suite.

Run it with the project virtualenv interpreter::

    D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/optimizer_cta -q

spawn workers re-import the fixtures module by name in a fresh interpreter, so
the fixtures directory and the demo strategies directory are added to sys.path
here (children inherit sys.path through the spawn preparation data).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parents[1]
_DEMO_STRATEGIES = _REPO_ROOT / "demos" / "Strategies"

for _path in (_HERE, _REPO_ROOT, _DEMO_STRATEGIES):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import cta_opt_fixtures as fixtures


@pytest.fixture()
def native_cta_backtest():
    """Gate the tests that genuinely need the native backtest engine."""
    available, reason = fixtures.native_backtest_available()
    if not available:
        pytest.skip(f"native backtest library unavailable: {reason}")


@pytest.fixture()
def notifier():
    return fixtures.RecordingNotifier()
