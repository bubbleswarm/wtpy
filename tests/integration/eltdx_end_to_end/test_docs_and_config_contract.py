"""文档/配置与代码的一致性守卫：容器内路径、开关、备份边界写错就红。"""

from __future__ import annotations

import subprocess
import sys

from e2e_support import CONTAINER_DATA_ROOT, REPO_ROOT

from wtpy.apps import EltdxParser


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text("utf-8")


def test_container_data_root_is_a_market_data_subdirectory():
    document = _read("deploy/docker/config/datakit/eltdx.yaml")
    assert "data_root: %s" % (CONTAINER_DATA_ROOT,) in document

    compose = _read("compose.eltdx.yaml")
    assert "WTPY_ELTDX_DATA_ROOT: %s" % (CONTAINER_DATA_ROOT,) in compose
    assert "market-data:/var/lib/wtpy/storage" in compose
    assert "stop_grace_period: 25s" in compose


def test_demo_document_builds_a_parser_offline():
    parser = EltdxParser.from_config(REPO_ROOT / "demos" / "datakit_eltdx" / "eltdx.yaml")
    try:
        assert parser.id() == "eltdx"
        assert parser.health()["gauges"]["subscribed_codes"] >= 1
    finally:
        parser.release()


def test_docs_cover_start_stop_backup_and_rollback():
    text = _read("docs/ELTDX.md")
    for token in (
        CONTAINER_DATA_ROOT,
        "WTPY_ELTDX_CONFIG",
        "WTPY_ELTDX_ENABLED",
        "stop_grace_period",
        "backup",
        "verify",
        "raw/",
        "回滚",
        "accept_engine_subscriptions",
        "legacy_single_factor",
        "anchor_source",
    ):
        assert token in text, "docs/ELTDX.md 缺少 %r" % (token,)


def test_package_exports_are_objects_not_shadowed_modules():
    """`from wtpy.apps import EltdxParser` 必须是类，不能被同名子模块遮蔽。"""
    import wtpy.apps as apps

    from wtpy.apps.EltdxParser import EltdxParser as direct_parser

    assert apps.EltdxParser is direct_parser
    assert isinstance(apps.EltdxParser, type)
    assert isinstance(apps.EltdxDataLoader, type)
    assert callable(apps.EltdxHistoryImporter)
    assert isinstance(apps.F10Store, type)


def test_history_module_runs_as_main_without_runpy_warning():
    """`python -m wtpy.apps.EltdxHistory` 是文档入口，不能被包导入破坏。"""
    result = subprocess.run(
        [sys.executable, "-m", "wtpy.apps.EltdxHistory", "--help"],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "RuntimeWarning" not in result.stderr
    assert "usage:" in result.stdout
