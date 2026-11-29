"""ctypes ABI tests for wtpy.WtCoreDefs (header-derived layout).

Every assertion compares the declaration against abi_spec, which records the
offsets/widths/signedness derived from the native headers.  Nothing here loads a
native library; only C fixed-width scalar sizes are assumed (int64 = 8 bytes,
double = 8 bytes, as the headers already fix them).
"""

from __future__ import annotations

import ctypes

import pytest

import wtpy.WtCoreDefs as core

from abi_spec import ARRAY_KINDS, PACK, STRUCTS, ctype_of, width_of

STRUCT_NAMES = sorted(STRUCTS)


def _struct(name):
    return getattr(core, name)


def _fields(name):
    return STRUCTS[name]["fields"]


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_pack_attribute_matches_native_packing(name):
    assert _struct(name)._pack_ == PACK


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_declared_field_names_and_order(name):
    declared = [field_name for field_name, _type in _struct(name)._fields_]
    assert declared == [spec[0] for spec in _fields(name)]


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_field_offset_width_and_declared_type(name):
    struct = _struct(name)
    declared = dict(struct._fields_)
    assert len(declared) == len(struct._fields_)
    for c_name, _np_name, kind, offset in _fields(name):
        field = getattr(struct, c_name)
        assert field.offset == offset, "%s.%s offset" % (name, c_name)
        assert field.size == width_of(kind), "%s.%s width" % (name, c_name)
        # CField._type_ was removed in CPython 3.14; the declared type is the
        # second element of the _fields_ tuple.
        declared_type = declared[c_name]
        if kind in ARRAY_KINDS:
            element_kind, count = ARRAY_KINDS[kind]
            assert issubclass(declared_type, ctypes.Array), "%s.%s array" % (name, c_name)
            assert declared_type._type_ is ctype_of(element_kind)
            assert declared_type._length_ == count
        else:
            assert declared_type is ctype_of(kind), "%s.%s ctypes type" % (name, c_name)


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_sizeof_matches_native_size(name):
    size = STRUCTS[name]["size"]
    assert ctypes.sizeof(_struct(name)) == size
    for c_name, _np_name, kind, offset in _fields(name):
        assert offset + width_of(kind) <= size, "%s.%s overflows" % (name, c_name)


@pytest.mark.parametrize("name", STRUCT_NAMES)
def test_instance_size_and_field_descriptors(name):
    struct = _struct(name)
    assert ctypes.sizeof(struct()) == STRUCTS[name]["size"]
    for c_name, _np_name, _kind, offset in _fields(name):
        assert getattr(struct, c_name).offset == offset


@pytest.mark.parametrize(
    "name,field_name,expected_type",
    [
        ("WTSTransStruct", "index", ctypes.c_int64),
        ("WTSTransStruct", "askorder", ctypes.c_int64),
        ("WTSTransStruct", "bidorder", ctypes.c_int64),
        ("WTSTransStruct", "ttype", ctypes.c_uint32),
        ("WTSTransStruct", "side", ctypes.c_uint32),
        ("WTSTransStruct", "volume", ctypes.c_uint32),
        ("WTSOrdQueStruct", "side", ctypes.c_uint32),
        ("WTSOrdQueStruct", "qsize", ctypes.c_uint32),
        ("WTSOrdQueStruct", "order_items", ctypes.c_uint32),
        ("WTSOrdDtlStruct", "index", ctypes.c_uint64),
        ("WTSOrdDtlStruct", "volume", ctypes.c_uint32),
        ("WTSOrdDtlStruct", "side", ctypes.c_uint32),
        ("WTSOrdDtlStruct", "otype", ctypes.c_uint32),
    ],
)
def test_scalar_signedness(name, field_name, expected_type):
    declared = dict(_struct(name)._fields_)
    assert declared[field_name] is expected_type


def test_unsigned_32bit_field_accepts_full_range():
    """A uint32_t field must round-trip values above INT32_MAX."""
    trans = core.WTSTransStruct()
    trans.ttype = 0xFFFFFFFF
    trans.side = 0xFFFFFFFE
    assert trans.ttype == 4294967295
    assert trans.side == 4294967294


def test_signed_64bit_fields_keep_negative_values():
    trans = core.WTSTransStruct()
    trans.index = -1
    trans.askorder = -2
    trans.bidorder = -3
    assert (trans.index, trans.askorder, trans.bidorder) == (-1, -2, -3)

    dtl = core.WTSOrdDtlStruct()
    dtl.index = 2**64 - 1
    assert dtl.index == 2**64 - 1
