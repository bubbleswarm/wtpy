"""Guard the recorded Linux probe of the bundled libraries.

The probe (`libs/probe_linux_native.sh`) cannot run here: the host is Windows and
the libraries are Linux ELF.  Its output is therefore committed as
`evidence/linux_native_probe_wsl2.txt` and this test keeps that record honest --
if the evidence file is edited by hand, or goes stale against the library list,
the assertions below fail.

Supplementary evidence only: the mandatory Linux gate is the ryzen host, where
ldd, symbol exports, dlopen and an engine smoke test run against the same files.
"""
from __future__ import annotations

import pathlib
import re

import pytest

EVIDENCE = pathlib.Path(__file__).resolve().parents[1] / "evidence" / "linux_native_probe_wsl2.txt"

CONTENT_ROOT = pathlib.Path(__file__).resolve().parents[3] / "wtpy" / "wrapper" / "linux"

# The porter-family libraries report their build identity through get_version().
VERSIONED = (
    "libWtBtPorter.so",
    "libWtDtPorter.so",
    "libWtDtServo.so",
    "libWtExecMon.so",
    "libWtPorter.so",
)


@pytest.fixture(scope="module")
def probe_text() -> str:
    assert EVIDENCE.is_file(), "missing recorded probe %s" % EVIDENCE
    return EVIDENCE.read_text(encoding="utf-8", errors="replace")


@pytest.mark.libs
@pytest.mark.provenance
def test_probe_covers_every_bundled_library(probe_text: str) -> None:
    expected = sorted(path.name for path in CONTENT_ROOT.glob("*.so"))
    reported = sorted(set(re.findall(r"^== (lib\w+\.so)$", probe_text, re.MULTILINE)))
    assert expected, "no bundled libraries found to compare against"
    missing = [name for name in expected if name not in reported]
    assert not missing, "probe evidence does not cover: %s" % missing


@pytest.mark.libs
def test_probe_found_no_missing_dependencies(probe_text: str) -> None:
    bad = re.findall(r"ldd_missing: (?!none)\S+", probe_text)
    assert not bad, "unresolved shared-library dependencies recorded: %s" % bad


@pytest.mark.libs
def test_probe_glibc_requirement_is_within_debian_bookworm(probe_text: str) -> None:
    """Debian bookworm (the Docker base) ships glibc 2.36; the libraries must not need newer."""
    required = [tuple(int(part) for part in version.split(".")) for version in
                re.findall(r"glibc_needed_max: ([0-9.]+)", probe_text)]
    assert required, "no glibc requirement recorded"
    newest = max(required)
    assert newest <= (2, 36), (
        "a bundled library requires GLIBC_%s, newer than bookworm's 2.36" % ".".join(map(str, newest))
    )


@pytest.mark.libs
def test_probe_dlopen_succeeded_for_every_library(probe_text: str) -> None:
    failures = re.findall(r"dlopen: (?!ok)\S.*", probe_text)
    assert not failures, "a Linux process could not dlopen: %s" % failures


@pytest.mark.provenance
def test_probe_recorded_build_version(probe_text: str) -> None:
    section = probe_text.split("== get_version()", 1)
    assert len(section) == 2, "probe did not record get_version() output"
    body = section[1].split("== C entry points", 1)[0]
    reported = dict(re.findall(r"^\s+(lib\w+\.so): (.*)$", body, re.MULTILINE))
    for name in VERSIONED:
        assert name in reported, "no get_version() line for %s" % name
        assert "v0.9.9" in reported[name], (
            "%s reports %r, expected the v0.9.9 build string" % (name, reported[name])
        )
