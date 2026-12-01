"""eltdx 版本锁定与依赖校验契约。"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from wtpy.apps.EltdxCommon import (
    ELTDX_COMMIT_PIN,
    ELTDX_REQUIREMENT,
    ELTDX_VERSION_PIN,
    EltdxDependencyError,
    eltdx_installation,
    require_eltdx,
)


def test_pins_are_frozen():
    assert ELTDX_VERSION_PIN == "3.3.7"
    assert ELTDX_COMMIT_PIN == "b6ed3ea30f4d4cb48535672f72102bae10429931"
    assert ELTDX_REQUIREMENT == "eltdx==3.3.7"


def test_matching_fake_module_is_accepted():
    module = SimpleNamespace(__version__="3.3.7", __file__="fake/eltdx/__init__.py")
    info = eltdx_installation(module)
    assert info["installed"] is True
    assert info["ok"] is True
    assert require_eltdx(module) == "3.3.7"


def test_version_mismatch_is_rejected():
    module = SimpleNamespace(__version__="3.4.0", __file__="fake/eltdx/__init__.py")
    info = eltdx_installation(module)
    assert info["ok"] is False
    with pytest.raises(EltdxDependencyError) as excinfo:
        require_eltdx(module)
    assert excinfo.value.code == "eltdx.dependency"
    assert excinfo.value.detail["version"] == "3.4.0"


def test_missing_installation_is_reported(monkeypatch):
    monkeypatch.setitem(sys.modules, "eltdx", None)
    info = eltdx_installation()
    assert info["installed"] is False
    assert info["ok"] is False
    with pytest.raises(EltdxDependencyError):
        require_eltdx()
