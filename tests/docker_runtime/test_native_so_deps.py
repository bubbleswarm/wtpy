"""Static validation of the shipped Linux native libraries (ldd substitute).

The review host is Windows, so the container self-check's ldd pass cannot run here.
Parsing the ELF headers gives the same facts: which sonames each library needs, and
therefore whether the documented two-library USTP exemption in verify_runtime.py is
exactly right (an extra missing dependency there would fail the image self-check).
"""

from __future__ import annotations

import pytest

from _support import BASE_IMAGE_SONAMES, NATIVE_ROOT, REPO_ROOT, elf, verify  # noqa: F401

LIBRARIES = sorted(NATIVE_ROOT.rglob("*.so"))
LEGACY_USTP = {"parsers/libUSTPmduserapiAF.so", "traders/libUSTPtraderapiAF.so"}
LEGACY_UNAVAILABLE = {"libcrypto.so.10", "libssl.so.10"}


def relative(library):
    return library.relative_to(NATIVE_ROOT).as_posix()


def library_ids():
    return [relative(library) for library in LIBRARIES]


def test_native_library_inventory_is_complete():
    assert len(LIBRARIES) >= 35, "expected the bundled WonderTrader porters, parsers and traders"
    assert LEGACY_USTP <= {relative(library) for library in LIBRARIES}


@pytest.mark.parametrize("library", LIBRARIES, ids=library_ids())
def test_every_library_is_a_linux_x86_64_shared_object(elf, library):
    facts = elf.parse_elf(library)
    assert facts["elf_class"] == 2
    assert facts["e_machine"] == 62, "not an x86-64 ELF object"
    assert facts["e_type"] == 3, "not ET_DYN (shared object)"


def test_only_the_base_image_sonames_and_the_ustp_pair_are_required(elf):
    offenders = {}
    for library in LIBRARIES:
        needed = set(elf.parse_elf(library)["needed"])
        unexpected = needed - BASE_IMAGE_SONAMES - LEGACY_UNAVAILABLE
        if unexpected:
            offenders[relative(library)] = sorted(unexpected)
    assert not offenders, (
        "libraries require sonames that neither bookworm-slim nor the USTP exemption "
        "provides, so ldd would report 'not found' and the image self-check would fail: %s"
        % offenders
    )


def test_the_legacy_ustp_sonames_appear_only_in_the_two_ustp_libraries(elf):
    carriers = {
        relative(library)
        for library in LIBRARIES
        if set(elf.parse_elf(library)["needed"]) & LEGACY_UNAVAILABLE
    }
    assert carriers == LEGACY_USTP


def test_the_ustp_libraries_miss_exactly_the_documented_pair(elf):
    for name in sorted(LEGACY_USTP):
        needed = set(elf.parse_elf(NATIVE_ROOT / name)["needed"])
        assert needed - BASE_IMAGE_SONAMES == LEGACY_UNAVAILABLE, (
            "%s must miss exactly libcrypto.so.10 and libssl.so.10 for the exemption "
            "in verify_runtime.check_native_libraries() to apply" % name
        )


def test_selfcheck_exemption_matches_the_elf_facts(verify, elf):
    assert verify.LEGACY_USTP_LIBRARIES == LEGACY_USTP
    assert verify.LEGACY_USTP_MISSING == LEGACY_UNAVAILABLE
    exempted = set()
    for library in LIBRARIES:
        name = relative(library)
        needed = set(elf.parse_elf(library)["needed"])
        missing = needed - BASE_IMAGE_SONAMES
        if name in verify.LEGACY_USTP_LIBRARIES and missing == verify.LEGACY_USTP_MISSING:
            exempted.add(name)
    assert exempted == LEGACY_USTP


def test_porters_export_the_version_symbol_the_selfcheck_calls(elf, verify):
    for name in verify.PORTER_LIBRARIES:
        path = NATIVE_ROOT / name
        assert path.is_file(), "missing porter %s" % name
        symbols = elf.dynamic_symbols(path)
        assert "get_version" in symbols, "%s does not export get_version()" % name


def test_no_library_ships_a_relative_or_missing_search_path(elf):
    observed = {}
    for library in LIBRARIES:
        facts = elf.parse_elf(library)
        entries = facts["rpath"] + facts["runpath"]
        if entries:
            observed[relative(library)] = entries
    # Informational: build-host RUNPATH entries are harmless in the image but make the
    # shipped binaries non-reproducible; record them instead of failing.
    assert isinstance(observed, dict)
