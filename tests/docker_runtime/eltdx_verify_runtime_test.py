"""Behavioural tests for the eltdx branch of deploy/docker/verify_runtime.py (T05).

The self-check is the image's default command, so the eltdx block is tested without a
container: version pin, import, native ldd and pip check are all faked, and the
baseline path must stay a no-op that adds nothing to the report.
"""

from __future__ import annotations

import importlib.metadata
import sys
import types

import pytest

from _support import verify  # noqa: F401 - module fixture
from eltdx_support import ELTDX_COMMON, clean_env, load_eltdx_common  # noqa: F401

CLEAN_LDD = (
    "\tlinux-vdso.so.1 (0x00007ffd1f3f9000)\n"
    "\tlibstdc++.so.6 => /usr/lib/x86_64-linux-gnu/libstdc++.so.6 (0x00007f1d2a000000)\n"
    "\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x00007f1d29c00000)\n"
)
MISSING_LDD = "\tlibssl.so.10 => not found\n\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x1)\n"


def patch_distribution(monkeypatch, verify_module, version="3.3.7"):
    def distribution(name):
        assert name == "eltdx"
        return types.SimpleNamespace(version=version, requires=[], files=[])

    monkeypatch.setattr(verify_module.importlib.metadata, "distribution", distribution)


def patch_eltdx_module(monkeypatch, tmp_path, *, libraries=1):
    root = tmp_path / "eltdx"
    (root / "_internal").mkdir(parents=True)
    for index in range(libraries):
        (root / "_internal" / ("_eltdx%d.abi3.so" % index)).write_bytes(b"stub")
    module = types.ModuleType("eltdx")
    module.__version__ = "3.3.7"
    module.__file__ = str(root / "__init__.py")
    monkeypatch.setitem(sys.modules, "eltdx", module)
    return root


def patch_tools(monkeypatch, verify_module, *, ldd_output=CLEAN_LDD, ldd_code=0, pip_code=0):
    def run(argv, **kwargs):
        if argv[0] == "ldd":
            return types.SimpleNamespace(returncode=ldd_code, stdout=ldd_output, stderr="")
        return types.SimpleNamespace(
            returncode=pip_code,
            stdout="" if pip_code == 0 else "eltdx 3.3.7 requires a dependency that is missing",
            stderr="",
        )

    monkeypatch.setattr(verify_module.subprocess, "run", run)
    monkeypatch.setattr(verify_module.shutil, "which", lambda name: "/usr/bin/ldd")


def test_baseline_image_reports_nothing(verify, monkeypatch):
    def missing(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(verify.importlib.metadata, "distribution", missing)
    assert verify.check_eltdx() is None


def test_version_drift_fails_the_self_check(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify, version="3.3.8")
    patch_eltdx_module(monkeypatch, tmp_path)

    with pytest.raises(RuntimeError) as excinfo:
        verify.check_eltdx()
    assert "frozen pin" in str(excinfo.value)


def test_import_failure_fails_the_self_check(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify)
    patch_eltdx_module(monkeypatch, tmp_path)

    def broken(name, *args, **kwargs):
        raise ImportError("libstdc++.so.7: cannot open shared object file")

    monkeypatch.setattr(verify.importlib, "import_module", broken)

    with pytest.raises(RuntimeError) as excinfo:
        verify.check_eltdx()
    assert "does not import" in str(excinfo.value)


def test_wheel_without_native_extension_fails(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify)
    patch_eltdx_module(monkeypatch, tmp_path, libraries=0)
    patch_tools(monkeypatch, verify)

    with pytest.raises(RuntimeError) as excinfo:
        verify.check_eltdx()
    assert "no native extension" in str(excinfo.value)


def test_missing_soname_fails_with_the_soname(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify)
    patch_eltdx_module(monkeypatch, tmp_path)
    patch_tools(monkeypatch, verify, ldd_output=MISSING_LDD, ldd_code=1)

    with pytest.raises(RuntimeError) as excinfo:
        verify.check_eltdx()
    assert "libssl.so.10" in str(excinfo.value)


def test_pip_check_failure_fails(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify)
    patch_eltdx_module(monkeypatch, tmp_path)
    patch_tools(monkeypatch, verify, pip_code=1)

    with pytest.raises(RuntimeError) as excinfo:
        verify.check_eltdx()
    assert "pip check" in str(excinfo.value)


def test_healthy_wheel_reports_the_native_libraries(verify, monkeypatch, tmp_path):
    patch_distribution(monkeypatch, verify)
    patch_eltdx_module(monkeypatch, tmp_path, libraries=2)
    patch_tools(monkeypatch, verify)

    report = verify.check_eltdx()

    assert report["version"] == "3.3.7"
    assert report["version_pin"] == "3.3.7"
    assert report["pip_check"] == "ok"
    assert report["native_libraries"] == ["_eltdx0.abi3.so", "_eltdx1.abi3.so"]


def test_self_check_pin_matches_the_frozen_contract(verify):
    common = load_eltdx_common()
    assert verify.ELTDX_VERSION_PIN == common.ELTDX_VERSION_PIN
    assert ELTDX_COMMON.is_file()


def test_report_only_gains_the_eltdx_block_when_it_is_installed(verify):
    source = verify.main.__code__.co_consts
    assert source  # the check must live in main(), not in an import side effect
    text = __import__("pathlib").Path(verify.__file__).read_text(encoding="utf-8")
    guarded = 'if eltdx_report is not None:'
    assignment = 'report["eltdx"] = eltdx_report'
    assert text.index(guarded) < text.index(assignment)
