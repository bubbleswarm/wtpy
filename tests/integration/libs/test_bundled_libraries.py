"""Inspect the bundled Linux native libraries without loading them.

These are plain cdll targets shared with the whole interpreter, so the Python
test process must never dlopen them: identity is established from the ELF header
and embedded strings only.  Loading is exercised on Linux by the deployment
smoke check (deploy/docker/verify_runtime.py), not here.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

import pytest

LINUX_LIB_DIR = Path("wtpy") / "wrapper" / "linux"

# Module set shipped with wtpy 0.9.9.3 (see wtpy commit 9fd4cd9, rebuilt against
# WonderTrader v0.9.9).  Names are what wtpy.wrapper.PlatformHelper resolves as
# "lib" + moduleName + ".so" on Linux.
EXPECTED_LIBRARIES = (
    "libCTPLoader.so",
    "libCTPOptLoader.so",
    "libTraderDumper.so",
    "libWtBtPorter.so",
    "libWtDataStorage.so",
    "libWtDataStorageAD.so",
    "libWtDtHelper.so",
    "libWtDtPorter.so",
    "libWtDtServo.so",
    "libWtExecMon.so",
    "libWtMsgQue.so",
    "libWtPorter.so",
    "libWtRiskMonFact.so",
)

ELFMAG = b"\x7fELF"
EM_X86_64 = 62
ET_DYN = 3
VERSION_MARKER = re.compile(rb"WT_v(\d+\.\d+\.\d+)")


def _lib_dir(repo_root: Path) -> Path:
    directory = repo_root / LINUX_LIB_DIR
    if not directory.is_dir():
        pytest.skip("no bundled Linux libraries in this checkout: %s" % directory)
    return directory


def _elf_header(path: Path) -> dict:
    header = path.read_bytes()[:64]
    assert header[:4] == ELFMAG, "%s is not an ELF file" % path.name
    return {
        "class": header[4],
        "encoding": header[5],
        "type": struct.unpack("<H", header[16:18])[0],
        "machine": struct.unpack("<H", header[18:20])[0],
    }


@pytest.mark.libs
def test_expected_library_set_is_present(repo_root: Path) -> None:
    present = {path.name for path in _lib_dir(repo_root).glob("*.so")}
    missing = sorted(set(EXPECTED_LIBRARIES) - present)
    assert not missing, "bundled Linux library set is missing: %s" % missing


@pytest.mark.libs
@pytest.mark.parametrize("library", EXPECTED_LIBRARIES)
def test_library_is_elf64_x86_64_shared_object(repo_root: Path, library: str) -> None:
    path = _lib_dir(repo_root) / library
    assert path.is_file(), "%s is missing" % library
    header = _elf_header(path)
    assert header["class"] == 2, "%s is not ELF64" % library
    assert header["encoding"] == 1, "%s is not little-endian" % library
    assert header["machine"] == EM_X86_64, "%s targets machine %d, not EM_X86_64" % (library, header["machine"])
    assert header["type"] == ET_DYN, "%s is not a shared object (e_type=%d)" % (library, header["type"])
    assert path.stat().st_size > 0, "%s is empty" % library


@pytest.mark.libs
def test_libraries_are_not_abi_tagged_extension_modules(repo_root: Path) -> None:
    """They are cdll targets, so a Python-version suffix would signal a wrong artifact."""
    for path in _lib_dir(repo_root).glob("*.so"):
        name = path.name
        assert "cpython-" not in name and "abi3" not in name, (
            "%s looks like a CPython extension module, not a cdll target" % name
        )


@pytest.mark.libs
def test_version_marker_matches_referenced_header_tag(repo_root: Path, golden: dict) -> None:
    expected_tag = golden["provenance"]["tag"]
    expected_marker = "WT_v" + expected_tag.lstrip("v")

    markers: dict[str, list[str]] = {}
    for path in sorted(_lib_dir(repo_root).glob("*.so")):
        for found in VERSION_MARKER.findall(path.read_bytes()):
            markers.setdefault("WT_v" + found.decode("ascii"), []).append(path.name)

    assert markers, "no WonderTrader version marker found in the bundled libraries"
    assert set(markers) == {expected_marker}, (
        "bundled libraries report %s but the reference header tag is %s; either rebuild "
        "the libraries or re-derive the golden layout" % (sorted(markers), expected_tag)
    )
    assert golden["provenance"]["native_build"]["version_marker"] == expected_marker
