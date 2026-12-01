"""CLI：契约参数、退出码、报告与 dry-run 语义。"""

from __future__ import annotations

import json
import os

import pytest

import wtpy.apps.EltdxHistory as history
from wtpy.apps.EltdxCommon import EltdxDependencyError
from wtpy.apps.EltdxHistory import run_cli

from _real_shapes import FakeClient, day_bar

pytestmark = pytest.mark.eltdx_history

_HERE = os.path.dirname(os.path.abspath(__file__))
_FACTORY = os.path.join(_HERE, "_fake_source_factory.py")
_BARS = [
    {
        "trade_date": 20261127,
        "bar_time": 0,
        "open": 10.0,
        "high": 10.5,
        "low": 9.9,
        "close": 10.2,
        "volume_hand": 100,
        "amount": 102000.0,
    }
]


def _factory(spec_suffix: str = "make_source") -> str:
    return "%s:%s" % (_FACTORY, spec_suffix)


def _prepare(monkeypatch, bars=None):
    monkeypatch.setenv("ELTDX_HISTORY_FAKE_BARS_JSON", json.dumps(bars if bars is not None else _BARS))
    monkeypatch.setenv("ELTDX_HISTORY_FAKE_VERSION", "fake-eltdx-cli")


def test_help_returns_ok(capsys):
    assert run_cli(["--help"]) == 0
    assert "eltdx" in capsys.readouterr().out


def test_missing_required_arguments_is_usage_error():
    assert run_cli(["--start", "2026-11-01", "--end", "2026-11-27", "--period", "day"]) == 2


def test_bad_date_is_usage_error(monkeypatch, tmp_path, capsys):
    _prepare(monkeypatch)
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-13-40",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(tmp_path),
            "--source-factory",
            _factory(),
        ]
    )
    assert code == 2
    assert "eltdx-history usage error" in capsys.readouterr().err


def test_bare_code_is_usage_error(monkeypatch, tmp_path, capsys):
    _prepare(monkeypatch)
    code = run_cli(
        [
            "--codes",
            "600000",
            "--start",
            "2026-11-01",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(tmp_path),
            "--source-factory",
            _factory(),
        ]
    )
    assert code == 2
    assert "eltdx-history usage error" in capsys.readouterr().err


def test_default_client_dependency_error_is_usage(monkeypatch, tmp_path, capsys):
    """生产默认走真实 client：eltdx 缺失/版本不符按依赖错误返回 2，不再要求测试工厂。"""

    def _missing(*args, **kwargs):
        raise EltdxDependencyError("未安装 eltdx，请执行 pip install --only-binary=:all: eltdx==3.3.7")

    monkeypatch.setattr(history, "build_eltdx_client", _missing)
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-27",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(tmp_path),
        ]
    )
    assert code == 2
    assert "eltdx.dependency" in capsys.readouterr().err


def test_default_client_path_builds_source_and_closes(monkeypatch, tmp_path, capsys):
    client = FakeClient([day_bar(0)])
    monkeypatch.setattr(history, "build_eltdx_client", lambda *, timeout=10.0: client)
    report_path = str(tmp_path / "report.json")
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-02",
            "--end",
            "2026-11-02",
            "--period",
            "day",
            "--root",
            str(tmp_path / "dsb"),
            "--dry-run",
            "--report",
            report_path,
        ]
    )
    assert code == 0
    assert client.closed == 1  # run_cli 的 finally 关闭真实 client
    with open(report_path, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["totals"]["added"] == 1
    assert report["source_version"] == "eltdx:unknown"  # 离线环境未安装 eltdx，如实记录


def test_unknown_period_is_usage_error(tmp_path, capsys):
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-27",
            "--end",
            "2026-11-27",
            "--period",
            "30m",
            "--root",
            str(tmp_path),
            "--source-factory",
            _factory(),
        ]
    )
    assert code == 2
    assert "usage error" in capsys.readouterr().err


def test_dry_run_writes_no_dsb(monkeypatch, tmp_path, capsys):
    _prepare(monkeypatch)
    report_path = str(tmp_path / "report.json")
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-27",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(tmp_path / "dsb"),
            "--dry-run",
            "--report",
            report_path,
            "--source-factory",
            _factory(),
        ]
    )
    assert code == 0
    with open(report_path, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["schema"] == "eltdx.history.report.v1"
    assert report["dry_run"] is True
    assert report["totals"]["added"] == 1
    assert not os.path.isdir(str(tmp_path / "dsb" / "his"))
    assert "dry-run" in capsys.readouterr().out


@pytest.mark.native_dsb
def test_full_run_writes_dsb_and_report(monkeypatch, tmp_path, native_store, capsys):
    _prepare(monkeypatch)
    root = tmp_path / "dsb"
    report_path = str(tmp_path / "report.json")
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-27",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(root),
            "--report",
            report_path,
            "--source-factory",
            _factory(),
        ]
    )
    assert code == 0
    dsb_file = root / "his" / "day" / "SSE" / "SSE.600000.dsb"
    assert dsb_file.is_file()
    rows = native_store.read(str(dsb_file))
    assert len(rows) == 1
    assert rows[0]["vol"] == 10000.0
    with open(report_path, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["totals"]["added"] == 1
    assert report["codes"][0]["status"] == "ok"
    assert report["adjustment"] == "none"


def test_source_factory_spec_errors(tmp_path):
    from wtpy.apps.EltdxConfig import EltdxConfigError
    from wtpy.apps.EltdxHistory import load_source_factory

    with pytest.raises(EltdxConfigError):
        load_source_factory("")
    with pytest.raises(EltdxConfigError):
        load_source_factory("no-colon-separator")
    with pytest.raises(EltdxConfigError):
        load_source_factory(str(tmp_path / "missing.py") + ":make_source")
    with pytest.raises(EltdxConfigError):
        load_source_factory("no_such_module_xyz:make_source")
    with pytest.raises(EltdxConfigError):
        load_source_factory("json:__doc__")  # 存在但不可调用
    factory = load_source_factory(_factory())
    assert callable(factory)


def test_upstream_failure_returns_failure_exit(monkeypatch, tmp_path, capsys):
    _prepare(monkeypatch)
    report_path = str(tmp_path / "report.json")
    code = run_cli(
        [
            "--codes",
            "SSE.600000",
            "--start",
            "2026-11-27",
            "--end",
            "2026-11-27",
            "--period",
            "day",
            "--root",
            str(tmp_path / "dsb"),
            "--dry-run",
            "--report",
            report_path,
            "--source-factory",
            _factory("make_failing_source"),
        ]
    )
    assert code == 3
    with open(report_path, "r", encoding="utf-8") as handle:
        report = json.load(handle)
    assert report["totals"]["failed_codes"] == 1
    assert report["codes"][0]["status"] == "failed"
