"""T04: eltdx 客户端适配、代码转换与来源版本探测（离线）。"""

from __future__ import annotations

import sys
import types

import pytest

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxDependencyError
from wtpy.apps.eltdx_f10 import TdxF10Source, detect_source_version, open_source, wire_code


class _Recorder:
    def __init__(self, name: str) -> None:
        self.name = name
        self.calls: list[tuple[tuple, dict]] = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"method": self.name, "args": args, "kwargs": kwargs}


class _Container:
    pass


def _client_with_groups() -> tuple[object, dict[str, _Recorder]]:
    client = types.SimpleNamespace()
    client.f10 = _Container()
    client.corporate = _Container()
    recorders = {}
    for name in ("stock_info", "company_profile", "finance_report", "hot_topics", "announcements"):
        recorder = _Recorder(name)
        setattr(client.f10, name, recorder)
        recorders[name] = recorder
    for name in ("capital_changes", "adjustment_factors"):
        recorder = _Recorder(name)
        setattr(client.corporate, name, recorder)
        recorders[name] = recorder
    client.close = lambda: recorders.setdefault("close", _Recorder("close"))
    return client, recorders


def test_wire_code_converts_wt_full_code() -> None:
    assert wire_code("SSE.600000") == "sh600000"
    assert wire_code("SZSE.000001") == "sz000001"


def test_methods_use_f10_and_corporate_groups() -> None:
    client, recorders = _client_with_groups()
    source = TdxF10Source(client, version="3.3.7")

    source.stock_info("SSE.600000")
    source.company_profile("SSE.600000")
    source.company_profile("SSE.600000", section="0")
    source.finance_report("SSE.600000", report_type="lyb")
    source.hot_topics("SSE.600000")
    source.announcements("SSE.600000")
    source.capital_changes("SSE.600000")
    source.adjustment_factors("SSE.600000", start_date="2000-01-01")

    assert recorders["stock_info"].calls[0][0] == ("sh600000",)
    assert recorders["company_profile"].calls[0] == (("sh600000",), {"section": "8"})
    assert recorders["company_profile"].calls[1][1] == {"section": "0"}
    assert recorders["finance_report"].calls[0] == (("sh600000",), {"report_type": "lyb"})
    assert recorders["capital_changes"].calls[0][0] == ("sh600000",)
    assert recorders["adjustment_factors"].calls[0][1] == {"start_date": "2000-01-01"}
    assert source.source_version == "3.3.7"


def test_bad_report_type_rejected_before_call() -> None:
    client, recorders = _client_with_groups()
    source = TdxF10Source(client)
    with pytest.raises(EltdxConfigError) as info:
        source.finance_report("SSE.600000", report_type="not-a-report")
    assert "zcfzb" in info.value.detail["supported"]
    assert recorders["finance_report"].calls == []


def test_direct_client_without_corporate_is_reported() -> None:
    client = types.SimpleNamespace(
        stock_info=_Recorder("stock_info"),
        company_profile=_Recorder("company_profile"),
        finance_report=_Recorder("finance_report"),
        hot_topics=_Recorder("hot_topics"),
        announcements=_Recorder("announcements"),
    )
    source = TdxF10Source(client, version="3.3.7")
    assert source.stock_info("SSE.600000")["args"] == ("sh600000",)
    with pytest.raises(EltdxConfigError) as info:
        source.capital_changes("SSE.600000")
    assert info.value.detail["method"] == "corporate.capital_changes"


def test_close_only_when_owned() -> None:
    client, recorders = _client_with_groups()
    seen: list[bool] = []
    client.close = lambda: seen.append(True)
    TdxF10Source(client, owned=False).close()
    assert seen == []
    TdxF10Source(client, owned=True).close()
    assert seen == [True]


def test_detect_source_version_from_module_then_fallback() -> None:
    module = types.SimpleNamespace(__version__="3.3.7")
    assert detect_source_version(module) == "3.3.7"
    from wtpy.apps.EltdxCommon import ELTDX_REQUIREMENT

    assert detect_source_version(types.SimpleNamespace()) == ELTDX_REQUIREMENT


def test_open_source_without_eltdx_raises_dependency_error(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "eltdx", None)
    with pytest.raises(EltdxDependencyError) as info:
        open_source(timeout_sec=1.0)
    assert info.value.code == "eltdx.dependency"
    assert "--input" in str(info.value)


def test_open_source_builds_client_from_fake_package(monkeypatch) -> None:
    constructed: list[float] = []

    class FakeClient:
        def __init__(self, timeout: float = 0.0) -> None:
            constructed.append(timeout)
            self.f10 = _Container()
            self.f10.stock_info = _Recorder("stock_info")

        def close(self) -> None:
            constructed.append(-1.0)

    fake_module = types.SimpleNamespace(Client=FakeClient, __version__="3.3.7")
    monkeypatch.setitem(sys.modules, "eltdx", fake_module)
    source = open_source(timeout_sec=2.5)
    try:
        assert isinstance(source, TdxF10Source)
        assert constructed == [2.5]
        assert source.source_version == "3.3.7"
        assert source.stock_info("SSE.600000")["args"] == ("sh600000",)
    finally:
        source.close()
    assert constructed == [2.5, -1.0]
