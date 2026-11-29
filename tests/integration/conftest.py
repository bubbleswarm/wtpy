"""Shared pytest configuration for the offline wtpy integration suite.

Scope: struct-layout (ABI) verification, bundled native library provenance and
offline smoke checks.  Nothing in this subtree may touch the network, a trading
counter or a user data directory; see offline/test_offline_structure.py, which
enforces that rule mechanically.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

INTEGRATION_ROOT = Path(__file__).resolve().parent
REPO_ROOT = INTEGRATION_ROOT.parents[1]
GOLDEN_ABI = INTEGRATION_ROOT / "abi" / "golden_abi_wondertrader_v0_9_9.json"

# Running plain "pytest tests/integration" does not put the repository root on
# sys.path (the test modules are not in a package), so make "import wtpy" work
# for both "python -m pytest" and the pytest console script.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def pytest_configure(config: pytest.Config) -> None:
    for marker, description in (
        ("abi", "ctypes/NumPy struct layout asserted against WonderTrader headers"),
        ("native", "requires a C++ toolchain; skipped when none is available"),
        ("libs", "inspects the bundled native libraries without loading them"),
        ("provenance", "git/header provenance of the bundled native libraries"),
        ("offline", "offline smoke checks; network access is blocked"),
    ):
        config.addinivalue_line("markers", "%s: %s" % (marker, description))


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def golden() -> dict:
    with GOLDEN_ABI.open("r", encoding="utf-8") as fp:
        return json.load(fp)


@pytest.fixture(scope="session")
def wondertrader_src() -> Path:
    """Read-only WonderTrader checkout used as the ABI reference."""
    configured = os.environ.get("WONDERTRADER_SRC")
    candidates = []
    if configured:
        candidates.append(Path(configured))
    candidates.append(Path("D:/code/wondertrader"))
    for candidate in candidates:
        if (candidate / "src" / "Includes" / "WTSStruct.h").is_file():
            return candidate
    pytest.skip("WonderTrader source not available; set WONDERTRADER_SRC to a checkout")
