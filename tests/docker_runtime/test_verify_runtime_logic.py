"""Behavioural tests for deploy/docker/verify_runtime.py with every native call faked.

The production self-check is the image's default command, so its decision logic is
worth testing without a container: ldd output parsing, the legacy USTP exemption,
pin verification, the missing-ABI-spec branch, and which checks are Linux-only.
"""

from __future__ import annotations

import ast
import os
import sys
import types
from pathlib import Path

import pytest

from _support import NATIVE_ROOT, REPO_ROOT, VERIFY_RUNTIME, verify  # noqa: F401

CLEAN_LDD = (
    "\tlinux-vdso.so.1 (0x00007ffd1f3f9000)\n"
    "\tlibstdc++.so.6 => /usr/lib/x86_64-linux-gnu/libstdc++.so.6 (0x00007f1d2a000000)\n"
    "\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x00007f1d29c00000)\n"
    "\t/lib64/ld-linux-x86-64.so.2 (0x00007f1d2a500000)\n"
)
USTP_LDD = (
    "\tlibssl.so.10 => not found\n"
    "\tlibcrypto.so.10 => not found\n"
    "\tlibstdc++.so.6 => /usr/lib/x86_64-linux-gnu/libstdc++.so.6 (0x00007f1d2a000000)\n"
    "\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x00007f1d29c00000)\n"
)


def make_native_tree(root: Path) -> Path:
    native = root / "wrapper" / "linux"
    for relative in ("libWtPorter.so", "parsers/libUSTPmduserapiAF.so", "traders/libUSTPtraderapiAF.so"):
        target = native / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"not a real library")
    return native


def patch_ldd(monkeypatch, verify, native, outputs):
    """Route subprocess.run(['ldd', path]) to a per-library fake result."""
    monkeypatch.setattr(verify, "NATIVE_ROOT", native)
    monkeypatch.setattr(verify, "shutil", types.SimpleNamespace(which=lambda name: "/usr/bin/ldd"))

    def run(argv, **kwargs):
        library = Path(argv[1])
        key = library.relative_to(native).as_posix()
        returncode, output = outputs.get(key, (0, CLEAN_LDD))
        return types.SimpleNamespace(returncode=returncode, stdout=output, stderr="")

    monkeypatch.setattr(verify, "subprocess", types.SimpleNamespace(run=run))


@pytest.fixture()
def native(verify, monkeypatch, tmp_path):
    root = make_native_tree(tmp_path)
    patch_ldd(monkeypatch, verify, root, {})
    return root


def test_healthy_libraries_pass_and_are_counted(verify, native):
    count, legacy = verify.check_native_libraries()
    assert count == 3
    assert legacy == {}


def test_exact_legacy_ustp_exemption_is_accepted(verify, native, monkeypatch):
    patch_ldd(
        monkeypatch,
        verify,
        native,
        {
            "parsers/libUSTPmduserapiAF.so": (0, USTP_LDD),
            "traders/libUSTPtraderapiAF.so": (0, USTP_LDD),
        },
    )
    count, legacy = verify.check_native_libraries()
    assert count == 3
    assert legacy == {
        "parsers/libUSTPmduserapiAF.so": ["libcrypto.so.10", "libssl.so.10"],
        "traders/libUSTPtraderapiAF.so": ["libcrypto.so.10", "libssl.so.10"],
    }


def test_an_extra_missing_dependency_breaks_the_exemption(verify, native, monkeypatch):
    output = "\tlibssl.so.1.1 => not found\n" + USTP_LDD
    patch_ldd(monkeypatch, verify, native, {"parsers/libUSTPmduserapiAF.so": (0, output)})
    with pytest.raises(RuntimeError, match="native library dependency failures"):
        verify.check_native_libraries()


def test_a_nonzero_ldd_exit_breaks_the_exemption(verify, native, monkeypatch):
    patch_ldd(monkeypatch, verify, native, {"parsers/libUSTPmduserapiAF.so": (1, USTP_LDD)})
    with pytest.raises(RuntimeError, match="native library dependency failures"):
        verify.check_native_libraries()


def test_a_missing_dependency_in_any_other_library_fails(verify, native, monkeypatch):
    patch_ldd(monkeypatch, verify, native, {"libWtPorter.so": (0, "\tlibfoo.so.1 => not found\n")})
    with pytest.raises(RuntimeError, match="native library dependency failures"):
        verify.check_native_libraries()


def test_unparsable_link_errors_still_fail(verify, native, monkeypatch):
    patch_ldd(
        monkeypatch,
        verify,
        native,
        {"libWtPorter.so": (0, "error: symbol lookup problem, not found\n")},
    )
    with pytest.raises(RuntimeError, match="native library dependency failures"):
        verify.check_native_libraries()


def test_missing_ldd_is_a_hard_failure(verify, monkeypatch):
    monkeypatch.setattr(verify, "NATIVE_ROOT", NATIVE_ROOT)
    monkeypatch.setattr(verify, "shutil", types.SimpleNamespace(which=lambda name: None))
    with pytest.raises(RuntimeError, match="ldd is not available"):
        verify.check_native_libraries()


def test_no_native_libraries_is_a_hard_failure(verify, tmp_path, monkeypatch):
    empty = tmp_path / "native"
    empty.mkdir()
    monkeypatch.setattr(verify, "NATIVE_ROOT", empty)
    patch_ldd(monkeypatch, verify, empty, {})
    with pytest.raises(RuntimeError, match="no Linux native libraries"):
        verify.check_native_libraries()


def test_missing_abi_spec_reports_unavailable_without_failing(verify, monkeypatch):
    monkeypatch.setattr(verify, "_find_abi_spec", lambda: None)
    report = verify.check_struct_layouts()
    assert report["status"] == "unavailable"
    assert "abi_spec.py" in report["detail"]


def test_abi_spec_candidate_resolves_into_the_shipped_checkout(verify):
    assert verify.ABI_SPEC_CANDIDATES[0] == REPO_ROOT / "tests" / "abi" / "abi_spec.py"
    assert verify.ABI_SPEC_CANDIDATES[0].is_file()
    assert set(verify.ABI_SPEC_STRUCTS) == {
        "WTSTickStruct",
        "WTSBarStruct",
        "WTSTransStruct",
        "WTSOrdQueStruct",
        "WTSOrdDtlStruct",
    }


def test_constraints_fallback_path_is_reachable(verify, tmp_path, monkeypatch):
    fallback = tmp_path / "wtpy-constraints.txt"
    fallback.write_text("numpy==2.5.5\n", encoding="utf-8")
    monkeypatch.setattr(verify, "CONSTRAINTS_CANDIDATES", (tmp_path / "missing.txt", fallback))
    selected, pins = verify._read_constraint_pins()
    assert selected == fallback
    assert pins == {"numpy": "2.5.5"}


def test_missing_constraints_file_is_reported(verify, tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "CONSTRAINTS_CANDIDATES", (tmp_path / "missing.txt",))
    with pytest.raises(RuntimeError, match="constraints file not found"):
        verify._read_constraint_pins()


def test_require_pins_flags_missing_and_mismatched(verify, monkeypatch):
    monkeypatch.setattr(verify, "_installed_version", lambda name: {"numpy": "2.5.4"}.get(name))
    with pytest.raises(RuntimeError, match="not satisfied"):
        verify._require_pins("test", {"numpy": "2.5.5", "pandas": "3.1.1"})
    monkeypatch.setattr(verify, "_installed_version", lambda name: {"numpy": "2.5.5"}.get(name))
    assert verify._require_pins("test", {"numpy": "2.5.5"}) == 1


def test_build_toolchain_mismatch_fails_the_check(verify, monkeypatch):
    monkeypatch.setattr(
        verify,
        "_installed_version",
        lambda name: {"pip": "26.2", "setuptools": "84.2.1", "wheel": "0.48.0"}.get(name),
    )
    with pytest.raises(RuntimeError, match="build toolchain"):
        verify.check_build_tools()


def test_shipped_package_assets_and_porters_exist(verify):
    package_dir = REPO_ROOT / "wtpy"
    for relative in verify.REQUIRED_ASSETS:
        assert (package_dir / relative).is_file(), "missing packaged asset %s" % relative
    for name in verify.PORTER_LIBRARIES:
        assert (NATIVE_ROOT / name).is_file(), "missing porter %s" % name


def test_check_assets_fails_when_the_package_is_empty(verify, tmp_path, monkeypatch):
    monkeypatch.setattr(verify, "PACKAGE_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="missing packaged runtime assets"):
        verify.check_assets()


@pytest.mark.skipif(os.name != "nt", reason="documents the Windows review-host boundary")
def test_linux_only_checks_fail_loudly_on_a_windows_host(verify, monkeypatch):
    monkeypatch.setattr(verify, "NATIVE_ROOT", NATIVE_ROOT)
    with pytest.raises(RuntimeError, match="ldd is not available"):
        verify.check_native_libraries()


@pytest.mark.skipif(os.name != "posix", reason="LP64 assertions are posix-only")
def test_ctypes_layout_asserts_lp64_on_posix(verify):
    layout = verify.check_ctypes_layout()
    assert layout["pointer_bits"] == 64
    assert layout["long_bytes"] == 8


@pytest.mark.skipif(sys.version_info[:2] != (3, 14), reason="requires the 3.14 review interpreter")
def test_check_python_accepts_cpython_314(verify):
    report = verify.check_python()
    assert report["python_required"] == "3.14"
    assert report["python_implementation"] == "CPython"


def test_engine_selfcheck_log_configs_exist_in_the_image():
    """check_engines passes relative log profiles that must exist at WORKDIR."""
    tree = ast.parse(VERIFY_RUNTIME.read_text(encoding="utf-8"))
    profiles = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "check_engines":
            for inner in ast.walk(node):
                if isinstance(inner, ast.keyword) and inner.arg == "logCfg":
                    profiles.append(ast.literal_eval(inner.value))
    assert profiles, "check_engines no longer passes an explicit logCfg"
    missing = [profile for profile in profiles if not (REPO_ROOT / profile).is_file()]
    assert not missing, (
        "check_engines configures logging with %s, which the image does not contain at "
        "WORKDIR /opt/wtpy/src; point them at deploy/docker/config/*/logcfg*.yaml instead"
        % missing
    )
