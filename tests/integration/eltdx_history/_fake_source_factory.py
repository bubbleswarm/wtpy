"""CLI 测试用的数据源工厂（离线；只读环境变量里给出的原始 K 线 JSON）。"""

from __future__ import annotations

import json
import os

from wtpy.apps.EltdxHistory import BarPage


class _EnvBarSource:
    def __init__(self, rows, version):
        self.rows = rows
        self.source_version = version

    def fetch(self, full_code, period, start_date, end_date, page, page_size):
        rows = [
            row
            for row in self.rows
            if start_date <= int(row["trade_date"]) <= end_date
        ]
        chunk = rows[page * page_size : (page + 1) * page_size]
        return BarPage(bars=chunk, has_more=(page + 1) * page_size < len(rows))


class _FailingBarSource:
    source_version = "fake-eltdx-cli"

    def fetch(self, full_code, period, start_date, end_date, page, page_size):
        raise RuntimeError("injected upstream failure")


def make_source():
    rows = json.loads(os.environ.get("ELTDX_HISTORY_FAKE_BARS_JSON", "[]"))
    version = os.environ.get("ELTDX_HISTORY_FAKE_VERSION", "fake-eltdx-cli")
    return _EnvBarSource(rows, version)


def make_failing_source():
    return _FailingBarSource()
