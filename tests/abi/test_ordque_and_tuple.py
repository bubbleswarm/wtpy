"""to_tuple tests for the native record containers.

WTSOrdQueStruct.to_tuple used to read a non-existent bidorder attribute and
raised AttributeError; the native field is the 50-element volumes array.  These
tests pin the tuple shape and the field order declared by the header.
"""

from __future__ import annotations

import pytest

import wtpy.WtCoreDefs as core


def _filled_ordque():
    record = core.WTSOrdQueStruct()
    record.action_date = 20240102
    record.action_time = 93500000
    record.side = 1
    record.price = 12.5
    record.order_items = 7
    record.qsize = 3
    for i in range(50):
        record.volumes[i] = 100 + i
    return record


def test_ordque_has_no_bidorder_attribute():
    """The header defines volumes, never bidorder."""
    assert not hasattr(core.WTSOrdQueStruct, "bidorder")
    with pytest.raises(AttributeError):
        core.WTSOrdQueStruct().bidorder


def test_ordque_to_tuple_shape_and_prefix():
    values = _filled_ordque().to_tuple()
    assert isinstance(values, tuple)
    assert len(values) == 60  # 10 scalars + 50 queue volumes
    assert values[0] == 20240102 * 1000000000 + 93500000
    assert values[1] == b""
    assert values[2] == b""
    assert values[3] == 0  # trading_date
    assert values[4] == 20240102
    assert values[5] == 93500000
    assert values[6] == 1  # side
    assert values[7] == 12.5
    assert values[8] == 7  # order_items
    assert values[9] == 3  # qsize
    assert values[10:] == tuple(range(100, 150))


def test_ordque_to_tuple_does_not_raise_with_empty_queue():
    values = core.WTSOrdQueStruct().to_tuple()
    assert len(values) == 60
    assert values[10:] == (0,) * 50


def test_trans_to_tuple_shape():
    record = core.WTSTransStruct()
    record.trading_date = 20240102
    record.action_date = 20240102
    record.action_time = 93500000
    record.index = -7
    record.ttype = 0
    record.side = 1
    record.price = 3.25
    record.volume = 4294967295
    record.askorder = 11
    record.bidorder = 12
    values = record.to_tuple()
    assert len(values) == 13
    assert values[6] == -7
    assert values[10] == 4294967295
    assert values[11] == 11
    assert values[12] == 12


def test_orddtl_to_tuple_shape():
    record = core.WTSOrdDtlStruct()
    record.trading_date = 20240102
    record.action_date = 20240102
    record.action_time = 93500000
    record.index = 2**64 - 1
    record.price = 8.5
    record.volume = 4000
    record.side = 1
    record.otype = 2
    values = record.to_tuple()
    assert len(values) == 11
    assert values[6] == 2**64 - 1
    assert values[7] == 1
    assert values[8] == 8.5
    assert values[9] == 4000
    assert values[10] == 2
