"""Offline smoke: wtpy must import and resolve platform paths without a network.

The suite runs with socket creation disabled, so any import-time download or
remote probe fails loudly instead of silently depending on connectivity.
"""
from __future__ import annotations

import socket
import sys

import pytest


@pytest.fixture()
def blocked_network(monkeypatch: pytest.MonkeyPatch):
    attempts = []

    def _refuse(*args, **kwargs):
        attempts.append((args, kwargs))
        raise AssertionError("offline suite attempted to open a socket")

    monkeypatch.setattr(socket, "socket", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    yield attempts
    assert not attempts, "network access attempted during an offline test: %r" % (attempts,)


@pytest.mark.offline
def test_package_and_wrappers_import_offline(blocked_network) -> None:
    import importlib

    for module in (
        "wtpy",
        "wtpy.WtCoreDefs",
        "wtpy.WtDataDefs",
        "wtpy.wrapper.PlatformHelper",
        "wtpy.wrapper.WtWrapper",
        "wtpy.wrapper.WtBtWrapper",
        "wtpy.wrapper.WtDtWrapper",
    ):
        assert importlib.import_module(module) is not None, "%s failed to import offline" % module


@pytest.mark.offline
def test_golden_struct_types_are_exported(blocked_network) -> None:
    import wtpy

    for name in ("WTSTickStruct", "WTSBarStruct"):
        assert hasattr(wtpy, name), "wtpy.%s missing from the public surface" % name


@pytest.mark.offline
def test_platform_helper_resolves_bundled_library_name(blocked_network) -> None:
    from wtpy.wrapper.PlatformHelper import PlatformHelper

    resolved = PlatformHelper.getModule("WtPorter")
    if sys.platform.startswith("win"):
        expected_arch = "x64/" if PlatformHelper.isPythonX64() else "x86/"
        assert resolved == expected_arch + "WtPorter.dll", resolved
    else:
        assert resolved == "linux/libWtPorter.so", resolved


@pytest.mark.offline
def test_no_network_imports_in_integration_tree(repo_root) -> None:
    """Structural guard: the offline suite must stay offline as it grows."""
    forbidden = {
        "requests",
        "urllib",
        "urllib3",
        "httpx",
        "aiohttp",
        "websocket",
        "websockets",
        "socket",
        "ftplib",
        "smtplib",
    }
    offenders = []
    for path in (repo_root / "tests" / "integration").rglob("*.py"):
        if path.name == path.name and path.name in {"test_offline_smoke.py"}:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if not (stripped.startswith("import ") or stripped.startswith("from ")):
                continue
            module = stripped.split()[1].split(".")[0].rstrip(",")
            if module in forbidden:
                offenders.append("%s:%d imports %s" % (path.name, lineno, module))
    assert not offenders, "offline integration tests must not import network modules: %s" % offenders
