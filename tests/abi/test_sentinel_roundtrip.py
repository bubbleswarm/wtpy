"""Byte-level sentinel tests: ctypes and numpy must read the same native memory.

For each field the buffer is zeroed, a known value is written through
ctypes.Structure.from_buffer, and only that field's byte span may become
non-zero; numpy.frombuffer over the very same bytes must decode exactly that
value.  Further tests build a whole record through ctypes, re-read it through
from_buffer_copy and np.frombuffer, do the reverse (numpy writes, ctypes reads),
and pin the multi-record stride to itemsize, which is what
np.frombuffer(c_array, dtype, count) relies on in production.
"""

from __future__ import annotations

import numpy as np
import pytest

import wtpy.WtCoreDefs as core
import wtpy.WtDataDefs as data

from abi_spec import STRUCTS, width_of

STRUCT_NAMES = sorted(STRUCTS)


def _struct(name):
    return getattr(core, name)


def _dtype(name):
    return np.dtype(getattr(data, STRUCTS[name]["dtype"]))


def _fields(name):
    return STRUCTS[name]["fields"]


def _scalar_value(kind, index):
    """Distinct, width-respecting value for one field of kind."""
    if kind == "char16":
        return b"SZSE"
    if kind == "char32":
        return b"000001"
    if kind == "u4":
        return 4000000000  # > INT32_MAX: proves unsigned 32-bit
    if kind == "u8":
        return 18000000000000000000
    if kind == "i8":
        return -1234567890123
    if kind == "f8":
        return 1234.5 + index * 0.25
    raise AssertionError("unsupported kind: %s" % kind)


def _fill_ctypes(struct, fields):
    """Assign one distinct value per field; return the expected numpy values."""
    expected = {}
    for index, (c_name, np_name, kind, _offset) in enumerate(fields):
        if kind == "u4[50]":
            values = [1000 + i for i in range(50)]
            target = getattr(struct, c_name)
            for i, value in enumerate(values):
                target[i] = value
            expected[np_name] = values
        else:
            value = _scalar_value(kind, index)
            setattr(struct, c_name, value)
            expected[np_name] = value
    return expected


def _assert_numpy_matches(array, expected, fields):
    for c_name, np_name, kind, _offset in fields:
        if kind == "u4[50]":
            assert list(array[np_name][0]) == expected[np_name], np_name
        else:
            assert array[np_name][0] == expected[np_name], "%s (%s)" % (np_name, c_name)


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_single_field_write_stays_inside_its_own_bytes(name):
    struct_cls = _struct(name)
    size = STRUCTS[name]["size"]
    for index, (c_name, np_name, kind, offset) in enumerate(_fields(name)):
        if kind == "u4[50]":
            continue  # covered by test_array_field_write_and_numpy_read
        buf = bytearray(size)
        instance = struct_cls.from_buffer(buf)
        setattr(instance, c_name, _scalar_value(kind, index))

        width = width_of(kind)
        for i in range(size):
            if offset <= i < offset + width:
                continue
            assert buf[i] == 0, "%s.%s wrote outside its bytes at %d" % (name, c_name, i)
        assert any(buf[offset : offset + width]), "%s.%s wrote nothing" % (name, c_name)

        array = np.frombuffer(bytes(buf), dtype=_dtype(name), count=1)
        assert array[np_name][0] == _scalar_value(kind, index), "%s.%s numpy read" % (
            name,
            c_name,
        )


def test_array_field_write_and_numpy_read():
    name = "WTSOrdQueStruct"
    offset, width = 80, 200
    buf = bytearray(STRUCTS[name]["size"])
    instance = core.WTSOrdQueStruct.from_buffer(buf)
    instance.volumes[0] = 0xFFFFFFFF
    instance.volumes[49] = 0xF0F0F0F0
    assert any(buf[offset : offset + width])
    assert all(b == 0 for i, b in enumerate(buf) if not (offset <= i < offset + width))
    array = np.frombuffer(bytes(buf), dtype=_dtype(name), count=1)
    assert array["volumes"][0][0] == 4294967295
    assert array["volumes"][0][49] == 0xF0F0F0F0


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_whole_record_roundtrip_ctypes_to_numpy(name):
    struct_cls = _struct(name)
    fields = _fields(name)
    instance = struct_cls()
    expected = _fill_ctypes(instance, fields)
    raw = bytes(instance)
    assert len(raw) == STRUCTS[name]["size"]

    copy = struct_cls.from_buffer_copy(raw)
    for c_name, _np_name, kind, _offset in fields:
        if kind == "u4[50]":
            assert list(getattr(copy, c_name)) == expected["volumes"]
        else:
            assert getattr(copy, c_name) == expected[_np_name]

    array = np.frombuffer(raw, dtype=_dtype(name), count=1)
    _assert_numpy_matches(array, expected, fields)

    buf = bytearray(raw)
    shared = np.frombuffer(struct_cls.from_buffer(buf), dtype=_dtype(name), count=1)
    _assert_numpy_matches(shared, expected, fields)


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_whole_record_roundtrip_numpy_to_ctypes(name):
    struct_cls = _struct(name)
    fields = _fields(name)
    size = STRUCTS[name]["size"]
    buf = bytearray(size)
    struct_cls.from_buffer(buf)

    array = np.frombuffer(struct_cls.from_buffer(buf), dtype=_dtype(name), count=1)
    assert array.flags.writeable
    expected = {}
    for index, (c_name, np_name, kind, _offset) in enumerate(fields):
        if kind == "u4[50]":
            values = [2000 + i for i in range(50)]
            array[np_name][0][:] = values
            expected[np_name] = values
        else:
            value = _scalar_value(kind, index)
            array[np_name][0] = value
            expected[np_name] = value

    decoded = struct_cls.from_buffer_copy(bytes(buf))
    for c_name, np_name, kind, _offset in fields:
        if kind == "u4[50]":
            assert list(getattr(decoded, c_name)) == expected[np_name]
        else:
            assert getattr(decoded, c_name) == expected[np_name]


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_multi_record_stride_equals_itemsize(name):
    struct_cls = _struct(name)
    dtype = _dtype(name)
    size = STRUCTS[name]["size"]
    count = 3
    buffer = bytearray(size * count)
    carray = (struct_cls * count).from_buffer(buffer)
    array = np.frombuffer(carray, dtype=dtype, count=count)
    assert array.dtype.itemsize == size
    assert array.strides == (size,)

    # Pick two scalar u4 fields from the spec so this stays generic: WTSBarStruct
    # carries date/reserve, the other records carry trading_date/action_time.
    u4_names = [np_name for _c, np_name, kind, _o in _fields(name) if kind == "u4"]
    written_by_ctypes, written_by_numpy = u4_names[0], u4_names[1]
    for i in range(count):
        setattr(carray[i], written_by_ctypes, 100 + i)
    for i in range(count):
        assert array[written_by_ctypes][i] == 100 + i

    for i in range(count):
        array[written_by_numpy][i] = 20240101 + i
    for i in range(count):
        assert getattr(carray[i], written_by_numpy) == 20240101 + i
