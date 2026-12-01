"""T04/T10 复审 D10：复权事件锚点默认持久化、显式覆盖与 null 语义。"""

from __future__ import annotations

import json

import pytest

from wtpy.apps.eltdx_f10 import (
    CollectConfig,
    F10Collector,
    affine_factor_records,
)

from _f10_fakes import FakeAdjustmentResponse, FakeFactorItem

ITEMS = [FakeFactorItem(20000706, 1.0, 0.0, 1.0, 0.15)]


def test_mapping_prefers_upstream_anchor_when_no_override() -> None:
    response = FakeAdjustmentResponse(list(ITEMS), anchor_date="2020-01-02", start_date=None)
    record = affine_factor_records("SSE.600000", response)[0]
    assert record["anchor_date"] == "2020-01-02"
    assert record["anchor_source"] == "upstream"
    assert record["start_date"] is None
    assert record["start_source"] == "none"


def test_mapping_explicit_anchor_overrides_upstream() -> None:
    response = FakeAdjustmentResponse(list(ITEMS), anchor_date="2020-01-02", start_date="2005-06-01")
    record = affine_factor_records(
        "SSE.600000",
        response,
        anchor_date="2026-11-30",
        start_date="1999-11-10",
    )[0]
    assert record["anchor_date"] == "2026-11-30"
    assert record["anchor_source"] == "explicit"
    assert record["start_date"] == "1999-11-10"
    assert record["start_source"] == "explicit"


def test_mapping_records_null_without_fabricating_dates() -> None:
    response = FakeAdjustmentResponse(list(ITEMS))
    record = affine_factor_records("SSE.600000", response)[0]
    assert record["anchor_date"] is None and record["start_date"] is None
    assert record["anchor_source"] == "none" and record["start_source"] == "none"


def _events_raw(store, storage) -> list[dict]:
    rows = store.adj_factor_events("SSE.600000")
    payloads = []
    for row in rows:
        path = storage.raw_json_path("adj_factor_event", "SSE.600000", row["content_hash"])
        with open(path, "r", encoding="utf-8") as handle:
            payloads.append(json.load(handle))
    return payloads


def _source(response) -> object:
    from test_f10_collector import make_source

    return make_source(adjustment_factors=response)


def test_default_collect_persists_upstream_anchor(store, storage) -> None:
    response = FakeAdjustmentResponse(list(ITEMS), anchor_date="2021-05-06", start_date=None)
    F10Collector(_source(response), store).collect(["SSE.600000"])
    payload = _events_raw(store, storage)[0]
    assert payload["anchor_date"] == 20210506
    assert payload["anchor_source"] == "upstream"
    assert payload["start_date"] is None
    assert payload["start_source"] == "none"
    assert "explicit CLI" in payload["anchor_rule"]


def test_collect_without_upstream_anchor_stores_null_and_rule(store, storage) -> None:
    F10Collector(_source(FakeAdjustmentResponse(list(ITEMS))), store).collect(["SSE.600000"])
    payload = _events_raw(store, storage)[0]
    assert payload["anchor_date"] is None and payload["anchor_source"] == "none"
    assert payload["start_date"] is None and payload["start_source"] == "none"
    assert "null" in payload["anchor_rule"]


def test_explicit_anchor_overrides_upstream_in_raw(store, storage) -> None:
    response = FakeAdjustmentResponse(list(ITEMS), anchor_date="2021-05-06", start_date=None)
    config = CollectConfig(anchor_date="2026-11-30", start_date="1999-11-10")
    F10Collector(_source(response), store, config=config).collect(["SSE.600000"])
    payload = _events_raw(store, storage)[0]
    assert payload["anchor_date"] == 20261130
    assert payload["anchor_source"] == "explicit"
    assert payload["start_date"] == 19991110
    assert payload["start_source"] == "explicit"


def test_cli_help_explains_multi_input_single_dataset(capsys) -> None:
    from wtpy.apps.eltdx_f10.cli import build_parser

    with pytest.raises(SystemExit) as info:
        build_parser().parse_args(["sync", "--help"])
    assert info.value.code == 0
    help_text = capsys.readouterr().out
    # argparse 会按终端宽度折行，因此只断言不会被折断的 ASCII 标记。
    assert "[dataset-scope]" in help_text
