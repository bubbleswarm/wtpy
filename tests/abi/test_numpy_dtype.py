"""numpy dtype ABI tests for wtpy.WtDataDefs.

The record dtypes are what production code applies directly to native memory
through np.frombuffer, so names/formats/offsets/itemsize must match the C++
layout exactly and must agree with the ctypes declarations.
"""

from __future__ import annotations

import ctypes

import numpy as np
import pytest

import wtpy.WtCoreDefs as core
import wtpy.WtDataDefs as data

from abi_spec import STRUCTS, np_kind_of, width_of

STRUCT_NAMES = sorted(STRUCTS)


def _dtype(name):
    return np.dtype(getattr(data, STRUCTS[name]["dtype"]))


def _fields(name):
    return STRUCTS[name]["fields"]


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_dtype_field_names(name):
    expected = tuple(spec[1] for spec in _fields(name))
    assert _dtype(name).names == expected


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_dtype_itemsize_matches_native_size(name):
    dtype = _dtype(name)
    assert dtype.itemsize == STRUCTS[name]["size"]
    assert dtype.itemsize == ctypes.sizeof(getattr(core, name))


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_dtype_offsets_formats_and_widths(name):
    dtype = _dtype(name)
    for c_name, np_name, kind, offset in _fields(name):
        field_dtype, field_offset = dtype.fields[np_name]
        assert field_offset == offset, "%s.%s offset" % (name, np_name)
        assert field_dtype.itemsize == width_of(kind), "%s.%s width" % (name, np_name)
        assert field_dtype.base.kind == np_kind_of(kind), "%s.%s kind" % (name, np_name)
        if kind == "u4[50]":
            assert field_dtype.shape == (50,), "%s.%s shape" % (name, np_name)
        else:
            assert field_dtype.shape == (), "%s.%s must be scalar" % (name, np_name)


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_dtype_offsets_agree_with_ctypes_offsets(name):
    struct = getattr(core, name)
    dtype = _dtype(name)
    for c_name, np_name, _kind, _offset in _fields(name):
        assert dtype.fields[np_name][1] == getattr(struct, c_name).offset


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_dtype_has_no_implicit_fields(name):
    dtype = _dtype(name)
    expected = {spec[1] for spec in _fields(name)}
    assert set(dtype.names) == expected
    assert len(dtype.names) == len(expected)


@pytest.mark.parametrize(
    "name,np_name,expected_kind,expected_width",
    [
        ("WTSTransStruct", "index", "i", 8),
        ("WTSTransStruct", "askorder", "i", 8),
        ("WTSTransStruct", "bidorder", "i", 8),
        ("WTSTransStruct", "ttype", "u", 4),
        ("WTSTransStruct", "side", "u", 4),
        ("WTSTransStruct", "volume", "u", 4),
        ("WTSOrdQueStruct", "side", "u", 4),
        ("WTSOrdQueStruct", "qsize", "u", 4),
        ("WTSOrdQueStruct", "order_items", "u", 4),
        ("WTSOrdQueStruct", "volumes", "u", 200),
        ("WTSOrdDtlStruct", "index", "u", 8),
        ("WTSOrdDtlStruct", "price", "f", 8),
        ("WTSOrdDtlStruct", "volume", "u", 4),
        ("WTSOrdDtlStruct", "side", "u", 4),
        ("WTSOrdDtlStruct", "otype", "u", 4),
        ("WTSBarStruct", "turnover", "f", 8),
        ("WTSBarStruct", "volume", "f", 8),
        ("WTSBarStruct", "open_interest", "f", 8),
        ("WTSTickStruct", "exchg", "S", 16),
        ("WTSTickStruct", "code", "S", 32),
        ("WTSTickStruct", "action_time", "u", 4),
    ],
)
def test_dtype_field_signedness_and_width(name, np_name, expected_kind, expected_width):
    field_dtype = _dtype(name).fields[np_name][0]
    assert field_dtype.base.kind == expected_kind
    assert field_dtype.itemsize == expected_width


def test_trans_index_is_signed_while_orddtl_index_is_unsigned():
    """WTSTransStruct::index is int64_t; WTSOrdDtlStruct::index is uint64_t."""
    assert _dtype("WTSTransStruct").fields["index"][0].kind == "i"
    assert _dtype("WTSOrdDtlStruct").fields["index"][0].kind == "u"


def test_ordque_qsize_is_uint32_not_int64():
    """Regression: qsize used to be declared as a 64-bit integer."""
    assert _dtype("WTSOrdQueStruct").fields["qsize"][0] == np.dtype("u4")
