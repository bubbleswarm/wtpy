"""真实 eltdx 3.3.7 返回值形状的替身（不联网、不依赖 eltdx）。

依据 outputs/eltdx/data/probe_bars_api.json：
- bars.get(code, *, period, start, count, adjust, all_pages, ...) 是 keyword-only；
- 返回 KlineSeries，.bars 是 KlineBar 列表；
- KlineBar 字段：time（tz-aware datetime）/open/high/low/close/volume_lots/amount；
- start 从最新向历史偏移，count 上限 800，空页即历史末尾，没有 has_more。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))


class KlineBar:
    """真实 KlineBar 的替身：__slots__ 与真实字段一致（不能动态加属性）。"""

    __slots__ = ("time", "open", "high", "low", "close", "volume_lots", "amount")

    def __init__(self, time, open, high, low, close, volume_lots, amount):
        self.time = time
        self.open = open
        self.high = high
        self.low = low
        self.close = close
        self.volume_lots = volume_lots
        self.amount = amount


class KlineSeries:
    __slots__ = ("bars", "adjust_mode", "code", "period_name", "start", "count")

    def __init__(self, bars, *, adjust_mode="none", code="sh600000", period_name="day", start=0):
        self.bars = list(bars)
        self.adjust_mode = adjust_mode
        self.code = code
        self.period_name = period_name
        self.start = start
        self.count = len(self.bars)


class FakeBarsAPI:
    """按真实语义分页：start 从最新向历史偏移，页内按时间升序。"""

    def __init__(self, bars, *, adjust_mode="none"):
        self._bars = list(bars)
        self._adjust_mode = adjust_mode
        self.calls = []

    def get(self, code, *, period="day", start=0, count=800, adjust=None, all_pages=False):
        self.calls.append(
            {
                "code": code,
                "period": period,
                "start": int(start),
                "count": int(count),
                "adjust": adjust,
                "all_pages": all_pages,
            }
        )
        end = len(self._bars) - int(start)
        begin = max(0, end - int(count))
        window = self._bars[begin:end] if end > 0 else []
        return KlineSeries(
            window,
            adjust_mode=self._adjust_mode,
            code=code,
            period_name=period,
            start=int(start),
        )


class FakeClient:
    """真实 client 的替身：bars.get + 可观测 close。"""

    def __init__(self, bars=(), *, adjust_mode="none"):
        self.bars = FakeBarsAPI(bars, adjust_mode=adjust_mode)
        self.closed = 0

    def close(self):
        self.closed += 1


def day_bar(index: int, *, close=10.0) -> KlineBar:
    """2026-11-02 起第 index 个交易日（跳过周末不做日历展开，仅用于顺序断言）。"""
    stamp = datetime(2026, 11, 2, 15, 0, tzinfo=CST) + timedelta(days=index)
    return KlineBar(stamp, 10.0, 10.5, 9.9, close, 100.0 + index, 100000.0 + index)


def minute_bar(hour: int, minute: int, second: int = 0) -> KlineBar:
    stamp = datetime(2026, 11, 30, hour, minute, second, tzinfo=CST)
    return KlineBar(stamp, 10.0, 10.1, 9.9, 10.05, 12.0, 12000.0)
