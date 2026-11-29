"""A fresh interpreter must import the structs without the ctypes layout warning.

The 3.14 DeprecationWarning is emitted once, when a packed Structure class is
created, and it is never raised on Windows.  An in-process import therefore
cannot observe it (the warning registry and the test runner's filters hide it),
so every probe starts its own interpreter: -W error::DeprecationWarning turns
any ctypes layout warning into a hard failure instead of one stderr line.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PROBE = "import wtpy.WtCoreDefs, wtpy.WtDataDefs; print('IMPORT-OK')"


def _run_probe(flags):
    return subprocess.run(
        [sys.executable, *flags, "-c", PROBE],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=300,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )


@pytest.mark.parametrize(
    "flags",
    [
        ["-W", "error::DeprecationWarning"],
        ["-W", "always::DeprecationWarning"],
    ],
    ids=["error", "always"],
)
def test_fresh_import_does_not_warn_about_layout(flags):
    proc = _run_probe(flags)
    assert proc.returncode == 0, proc.stderr
    assert "IMPORT-OK" in proc.stdout
    layout_lines = [
        line
        for line in proc.stderr.splitlines()
        if "_pack_" in line or "_layout_" in line or "WtCoreDefs.py" in line
    ]
    assert layout_lines == [], proc.stderr
