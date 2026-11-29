"""Compile the ABI assertions against the real headers, from pytest.

This is the only test in the tree that proves the golden offsets are what a C++
compiler produces for the WonderTrader records; every Python-side check can agree
with itself and still be wrong.  It skips (rather than fails) when no C++ toolchain
is reachable, so a Windows-only developer machine stays green while CI records the
missing evidence explicitly.
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).with_name("run_abi_static_assert.sh")


def _bash() -> str:
    """A POSIX bash that can run the script.

    `bash` on PATH of a Windows Python process is usually System32\bash.exe, the
    WSL launcher, which refuses to start from this environment; Git's bash is a
    real POSIX shell and finds wsl.exe as well.
    """
    candidates = [
        os.environ.get("BASH", ""),
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files\Git\usr\bin\bash.exe",
        shutil.which("bash") or "",
    ]
    for candidate in candidates:
        if candidate and pathlib.Path(candidate).is_file() and "System32" not in candidate:
            return candidate
    return ""

SIZE_LINES = {
    "WTSTickStruct": 512,
    "WTSBarStruct": 88,
    "WTSOrdQueStruct": 280,
    "WTSOrdDtlStruct": 96,
    "WTSTransStruct": 112,
}

OFFSET_FRAGMENTS = (
    "WTSBarStruct    size=88 money@56 hold@72 add@80",
    "WTSOrdQueStruct size=280 volumes@80 qsize@76",
    "WTSOrdDtlStruct size=96 index@64 price@72",
    "WTSTransStruct  size=112 index@64 price@80 askorder@96 bidorder@104",
)


@pytest.mark.native
def test_headers_compile_to_golden_layout() -> None:
    bash = _bash()
    if not bash:
        pytest.skip("no POSIX bash available to run the ABI assertions")

    completed = subprocess.run(
        [bash, str(SCRIPT)],
        capture_output=True,
        text=True,
        timeout=900,
        cwd=str(SCRIPT.parent),
    )
    output = (completed.stdout or "") + (completed.stderr or "")

    if completed.returncode == 3:
        pytest.skip("no C++ compiler available: %s" % output.strip().splitlines()[-1:])

    assert completed.returncode == 0, (
        "ABI static_assert did not pass (exit %d):\n%s" % (completed.returncode, output)
    )
    assert "ABI static_assert suite: OK" in output, output

    observed = {
        name: int(size) for name, size in re.findall(r"(\w+)\s+size=(\d+)", output)
    }
    for struct_name, expected_size in SIZE_LINES.items():
        assert observed.get(struct_name) == expected_size, (
            "compiler reported %s size=%r, golden says %d:\n%s"
            % (struct_name, observed.get(struct_name), expected_size, output)
        )
    for fragment in OFFSET_FRAGMENTS:
        assert fragment in output, "missing observed layout line: %r\n%s" % (fragment, output)
