"""Cross-check the ryzen probe (real CPython 3.14.10) against the WSL probe.

The ryzen PASS only says something about *these* libraries if the files probed
there are the same bytes shipped in this repository.  Size plus sha256 prefix --
recorded independently on two hosts, at two different interpreter versions -- is
what makes that comparison meaningful.  Evidence is peer-reported; this test keeps
the record internally consistent and bound to the bundled files.
"""
from __future__ import annotations

import pathlib
import re

import pytest

EVIDENCE_DIR = pathlib.Path(__file__).resolve().parents[1] / "evidence"
WSL = EVIDENCE_DIR / "linux_native_probe_wsl2.txt"
RYZEN = EVIDENCE_DIR / "linux_native_probe_ryzen_py314.txt"
CONTENT_ROOT = pathlib.Path(__file__).resolve().parents[3] / "wtpy" / "wrapper" / "linux"

KEYS = ("size", "sha256", "ldd_missing", "glibc_needed_max", "exported_symbols", "dlopen", "get_version")


def _blocks(path: pathlib.Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    records = {}
    for chunk in text.split("== ")[1:]:
        head, _, body = chunk.partition("\n")
        name = head.strip()
        if not name.endswith(".so"):
            continue
        record = {}
        for key in KEYS:
            match = re.search(r"^\s*%s: (.*)$" % re.escape(key), body, re.MULTILINE)
            if match:
                record[key] = match.group(1).strip()
        records[name] = record
    return records


@pytest.fixture(scope="module")
def wsl_blocks() -> dict:
    assert WSL.is_file(), "missing WSL probe evidence"
    return _blocks(WSL)


@pytest.fixture(scope="module")
def ryzen_blocks() -> dict:
    assert RYZEN.is_file(), "missing ryzen probe evidence"
    return _blocks(RYZEN)


@pytest.mark.libs
@pytest.mark.provenance
def test_ryzen_evidence_covers_every_library(ryzen_blocks: dict) -> None:
    expected = sorted(path.name for path in CONTENT_ROOT.glob("*.so"))
    assert sorted(ryzen_blocks) == expected, (
        "ryzen evidence covers %s, bundled libraries are %s" % (sorted(ryzen_blocks), expected)
    )


@pytest.mark.provenance
def test_ryzen_evidence_records_python_314() -> None:
    text = RYZEN.read_text(encoding="utf-8", errors="replace")
    assert "python: 3.14" in text, "ryzen evidence must name the real interpreter version"


@pytest.mark.libs
@pytest.mark.provenance
def test_same_bytes_as_wsl_evidence(ryzen_blocks: dict, wsl_blocks: dict) -> None:
    problems = []
    for name, record in ryzen_blocks.items():
        other = wsl_blocks.get(name)
        if other is None:
            problems.append("%s missing from WSL evidence" % name)
            continue
        if record.get("size") != other.get("size"):
            problems.append("%s size %s (ryzen) != %s (wsl)" % (name, record.get("size"), other.get("size")))
        ryzen_hash = record.get("sha256", "")
        wsl_hash = other.get("sha256", "")
        if not ryzen_hash or not wsl_hash.startswith(ryzen_hash):
            problems.append("%s sha256 %s (ryzen) is not a prefix of %s (wsl)" % (name, ryzen_hash, wsl_hash[:16]))
    assert not problems, "; ".join(problems)


@pytest.mark.libs
def test_ryzen_probe_reports_success(ryzen_blocks: dict) -> None:
    for name, record in ryzen_blocks.items():
        assert record.get("ldd_missing") == "none", "%s has unresolved dependencies" % name
        assert record.get("dlopen", "").startswith("ok"), "%s did not dlopen on 3.14" % name
        assert int(record.get("exported_symbols", "0")) > 0, "%s exports nothing" % name

    versioned = {name: rec.get("get_version", "") for name, rec in ryzen_blocks.items() if rec.get("get_version")}
    assert len(versioned) == 5, "expected 5 porter-family libraries to report a version, got %d" % len(versioned)
    for name, version in versioned.items():
        assert "v0.9.9" in version, "%s reports %r" % (name, version)
