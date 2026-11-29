"""pytest bootstrap for the independent CTA-optimizer review suite.

Run it with the project virtualenv interpreter:

    D:/code/wtpy/.venv/Scripts/python.exe -m pytest tests/optimizer_cta_review -q -p no:cacheprovider

This suite is read-only with respect to production code: it observes and
characterizes behaviour, it never patches the working tree.  spawn workers
re-import their target module by name in a fresh interpreter, so the review
package directory and the demo strategy directory are put on sys.path here
(children inherit sys.path through the spawn preparation data).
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

import review_support as support


@pytest.fixture()
def native_cta_backtest():
    """Gate the tests that genuinely need the native backtest engine."""
    available, reason = support.native_backtest_available()
    if not available:
        pytest.skip("native backtest library unavailable: " + reason)


@pytest.fixture()
def notifier():
    return support.RecordingNotifier()
