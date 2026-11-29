"""Sentinel round-trip between the ctypes structures and the NumPy dtypes.

Layout assertions can pass while both descriptions are wrong in the same way.
This module writes sentinel values through one decoder and reads them through
the other, so a bad offset or width surfaces as a specific corrupted field.
"""
from __future__ import annotations

import ctypes

import numpy as np
import pytest

from wtpy import WtDataDefs
from wtpy.WtCoreDefs import (
    WTSOrdDtlStruct,
    WTSOrdQueStruct,
    WTSTickStruct,
    WTSTransStruct,
)

CASES = [
    ("WTSTickStruct", WTSTickStruct, "NpTypeTick"),
    ("WTSOrdQueStruct", WTSOrdQueStruct, "NpTypeOrdQue"),
    ("WTSOrdDtlStruct", WTSOrdDtlStruct, "NpTypeOrdDtl"),
    ("WTSTransStruct", WTSTransStruct, "NpTypeTrans"),
]

TARGET_STRUCTS = {name for name in ("WTSOrdQueStruct", "WTSOrdDtlStruct", "WTSTransStruct")}


def _sentinel(field: dict, index: int):
    kind = field["kind"]
    if kind == "char_array":
        seed = b"WT" + field["name"].encode("ascii").upper()
        return seed[: field["count"]].ljust(field["count"], b"~")
    if kind == "array":
        return [0x1000 + i + index for i in range(field["count"])]
    if kind == "u4":
        return (0xA1B2C3D4 + index) & 0xFFFFFFFF
    if kind == "u8":
        return 0x0123456789ABCDEF + index
    if kind == "i8":
        return -(0x0123456789ABCDEF + index)
    if kind == "f8":
        return 1000.5 + index * 7.25
    raise AssertionError("unknown field kind %r" % kind)


def _cases(golden: dict):
    for struct_name, struct_cls, np_attr in CASES:
        fields = golden["structs"][struct_name].get("fields") or []
        if fields:
            yield struct_name, struct_cls, np_attr, fields


@pytest.mark.abi
def test_ctypes_write_is_visible_to_numpy(golden: dict) -> None:
    for struct_name, struct_cls, np_attr, fields in _cases(golden):
        size = golden["structs"][struct_name]["size"]
        buffer = bytearray(size)
        instance = struct_cls.from_buffer(buffer)

        expected = {}
        for index, field in enumerate(fields):
            value = _sentinel(field, index)
            if field["kind"] == "array":
                # ctypes array fields cannot be replaced wholesale; assign the
                # elements so the write lands in the record buffer itself.
                slot = getattr(instance, field["name"])
                for position, item in enumerate(value):
                    slot[position] = item
            else:
                setattr(instance, field["name"], value)
            expected[field["name"]] = value

        decoded = np.frombuffer(bytes(buffer), dtype=np.dtype(getattr(WtDataDefs, np_attr)), count=1)[0]

        for name, value in expected.items():
            actual = decoded[name]
            if isinstance(value, bytes):
                actual = actual.tobytes()
            elif isinstance(value, list):
                actual = list(actual)
            assert actual == value, (
                "%s.%s read back as %r through %s, but %r was written through ctypes"
                % (struct_name, name, actual, np_attr, value)
            )


@pytest.mark.abi
def test_numpy_write_is_visible_to_ctypes(golden: dict) -> None:
    for struct_name, struct_cls, np_attr, fields in _cases(golden):
        dtype = np.dtype(getattr(WtDataDefs, np_attr))
        array = np.zeros(1, dtype=dtype)

        expected = {}
        for index, field in enumerate(fields):
            value = _sentinel(field, index)
            array[0][field["name"]] = value
            expected[field["name"]] = value

        instance = struct_cls.from_buffer(array)
        for name, value in expected.items():
            actual = getattr(instance, name)
            if isinstance(value, bytes):
                actual = actual.ljust(len(value), b"~")[: len(value)]
            elif isinstance(value, list):
                actual = list(actual)
            assert actual == value, (
                "%s.%s read back as %r through ctypes, but %r was written through %s"
                % (struct_name, name, actual, value, np_attr)
            )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name", sorted(TARGET_STRUCTS))
def test_dtype_rejects_truncated_buffer(golden: dict, struct_name: str) -> None:
    """A dtype that claims more bytes than the native record must refuse the buffer."""
    np_attr = dict((name, attr) for name, _cls, attr in CASES)[struct_name]
    dtype = np.dtype(getattr(WtDataDefs, np_attr))
    short = bytes(dtype.itemsize - 1)
    with pytest.raises(ValueError):
        np.frombuffer(short, dtype=dtype, count=1)
