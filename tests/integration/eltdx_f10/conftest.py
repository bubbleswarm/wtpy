"""eltdx F10 集成测试的 pytest 夹具（辅助代码见 _f10_support.py）。"""

from __future__ import annotations

import pytest

from _f10_support import make_storage


@pytest.fixture()
def data_root(tmp_path) -> str:
    return str(tmp_path / "eltdx-data")


@pytest.fixture()
def storage(data_root: str):
    return make_storage(data_root)


@pytest.fixture()
def store(storage):
    from wtpy.apps.eltdx_f10 import F10Store

    handle = F10Store.open(storage.root)
    try:
        yield handle
    finally:
        handle.close()
