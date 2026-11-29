"""End-to-end production path: native C arrays are read through the dtypes.

WtDataDefs containers do np.frombuffer(<ctypes array>, <dtype>, count), so these
tests exercise exactly that hand-off.  They fail if either the ctypes offsets or
the dtype offsets drift, even when the pure layout assertions are satisfied by
accident on the other side.
"""

from __future__ import annotations

import numpy as np

import wtpy  # noqa: F401  (package import smoke: no native library is loaded)
from wtpy.WtCoreDefs import (
    WTSBarStruct,
    WTSOrdDtlStruct,
    WTSOrdQueStruct,
    WTSTickStruct,
    WTSTransStruct,
)
from wtpy.WtDataDefs import (
    NpTypeBar,
    NpTypeOrdDtl,
    NpTypeOrdQue,
    NpTypeTick,
    NpTypeTrans,
)


def test_bars_from_ctypes_array():
    bars = (WTSBarStruct * 2)()
    bars[0].date = 20240102
    bars[0].time = 930
    bars[0].close = 12.5
    bars[1].date = 20240103
    bars[1].close = 13.5
    array = np.frombuffer(bars, dtype=NpTypeBar, count=2)
    assert array["date"][0] == 20240102
    assert array["close"][0] == 12.5
    assert array["close"][1] == 13.5


def test_tick_from_ctypes_record():
    tick = WTSTickStruct()
    tick.price = 99.5
    tick.code = b"IF2401"
    tick.action_time = 93500000
    array = np.frombuffer(tick, dtype=NpTypeTick, count=1)
    assert array["price"][0] == 99.5
    assert array["code"][0] == b"IF2401"
    assert array["action_time"][0] == 93500000


def test_transaction_from_ctypes_array():
    trans = (WTSTransStruct * 1)()
    trans[0].index = -5
    trans[0].ttype = 0
    trans[0].volume = 7
    array = np.frombuffer(trans, dtype=NpTypeTrans, count=1)
    assert array["index"][0] == -5
    assert array["ttype"][0] == 0
    assert array["volume"][0] == 7


def test_order_queue_from_ctypes_record():
    queue = WTSOrdQueStruct()
    queue.side = 2
    queue.qsize = 9
    queue.volumes[3] = 42
    array = np.frombuffer(queue, dtype=NpTypeOrdQue, count=1)
    assert array["side"][0] == 2
    assert array["qsize"][0] == 9
    assert array["volumes"][0][3] == 42
    # to_tuple must append the native volumes array, not a non-existent field
    values = queue.to_tuple()
    assert len(values) == 60
    assert values[10 + 3] == 42


def test_order_detail_from_ctypes_record():
    detail = WTSOrdDtlStruct()
    detail.index = 2**64 - 1
    detail.otype = 1
    detail.volume = 500
    array = np.frombuffer(detail, dtype=NpTypeOrdDtl, count=1)
    assert array["index"][0] == 2**64 - 1
    assert array["otype"][0] == 1
    assert array["volume"][0] == 500
