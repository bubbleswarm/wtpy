"""NumPy structured dtypes must describe exactly the same bytes as ctypes.

wtpy decodes native buffers through BOTH paths: the ctypes structures in
WtCoreDefs and the dtypes in WtDataDefs fed to np.frombuffer.  If a dtype is
narrower or ordered differently, samples are silently misread even though the
ctypes side is correct.

Comparison is positional because np.frombuffer binds records by byte offset; the
legacy aliases in NpTypeBar (turnover/money, volume/vol, open_interest/hold) are
a naming difference, not a layout difference, so they are reported separately.
"""
from __future__ import annotations

import ctypes

import numpy as np
import pytest

from wtpy import WtDataDefs
from wtpy.WtCoreDefs import (
    WTSBarStruct,
    WTSOrdDtlStruct,
    WTSOrdQueStruct,
    WTSTickStruct,
    WTSTransStruct,
)

# struct name, ctypes class, NumPy dtype attribute, whether field names must agree
CASES = [
    ("WTSTickStruct", WTSTickStruct, "NpTypeTick", True),
    ("WTSBarStruct", WTSBarStruct, "NpTypeBar", False),
    ("WTSOrdQueStruct", WTSOrdQueStruct, "NpTypeOrdQue", True),
    ("WTSOrdDtlStruct", WTSOrdDtlStruct, "NpTypeOrdDtl", True),
    ("WTSTransStruct", WTSTransStruct, "NpTypeTrans", True),
]

SCALAR_KIND_BY_CTYPE = {
    ctypes.c_uint32: ("u", 4),
    ctypes.c_uint64: ("u", 8),
    ctypes.c_int64: ("i", 8),
    ctypes.c_double: ("f", 8),
}


def _np_dtype(attr: str) -> np.dtype:
    dtype = getattr(WtDataDefs, attr, None)
    assert dtype is not None, "wtpy.WtDataDefs.%s is missing" % attr
    return np.dtype(dtype)


@pytest.mark.abi
def test_numpy_field_names_follow_documented_mapping(golden: dict) -> None:
    """Names may differ from the header, but only as recorded in the golden file.

    WTSBarStruct is the interesting case: NumPy calls the header's money/vol/hold
    fields turnover/volume/open_interest, so a positional comparison alone would
    let a rename slip through unnoticed.
    """
    for struct_name, _struct_cls, np_attr, _names_must_match in CASES:
        fields = golden["structs"][struct_name].get("fields") or []
        if not fields:
            continue
        dtype = _np_dtype(np_attr)
        expected = [field.get("numpy_name", field["name"]) for field in fields]
        assert list(dtype.names or ()) == expected, (
            "%s fields are %s, the header layout maps to %s" % (np_attr, list(dtype.names or ()), expected)
        )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name,struct_cls,np_attr,names_must_match", CASES)
def test_itemsize_matches_ctypes(struct_name: str, struct_cls: type, np_attr: str, names_must_match: bool) -> None:
    dtype = _np_dtype(np_attr)
    assert dtype.itemsize == ctypes.sizeof(struct_cls), (
        "%s itemsize %d != ctypes sizeof(%s) %d"
        % (np_attr, dtype.itemsize, struct_name, ctypes.sizeof(struct_cls))
    )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name,struct_cls,np_attr,names_must_match", CASES)
def test_field_order_matches_ctypes(struct_name: str, struct_cls: type, np_attr: str, names_must_match: bool) -> None:
    dtype = _np_dtype(np_attr)
    ctypes_names = [name for name, *_ in struct_cls._fields_]
    np_names = list(dtype.names or ())
    assert len(np_names) == len(ctypes_names), (
        "%s declares %d fields, %s declares %d"
        % (np_attr, len(np_names), struct_name, len(ctypes_names))
    )
    if names_must_match:
        assert np_names == ctypes_names, "%s field order differs from %s" % (np_attr, struct_name)


@pytest.mark.abi
@pytest.mark.parametrize("struct_name,struct_cls,np_attr,names_must_match", CASES)
def test_field_offsets_match_ctypes(struct_name: str, struct_cls: type, np_attr: str, names_must_match: bool) -> None:
    dtype = _np_dtype(np_attr)
    for index, (name, *rest) in enumerate(struct_cls._fields_):
        np_name = dtype.names[index]
        expected_offset = getattr(struct_cls, name).offset
        actual_offset = dtype.fields[np_name][1]
        assert actual_offset == expected_offset, (
            "field %d (%s) is at byte %d in %s but at byte %d in %s (%s)"
            % (index, name, actual_offset, np_attr, expected_offset, struct_name, name)
        )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name,struct_cls,np_attr,names_must_match", CASES)
def test_field_width_and_signedness_match_ctypes(struct_name: str, struct_cls: type, np_attr: str, names_must_match: bool) -> None:
    dtype = _np_dtype(np_attr)
    for index, (name, field_type) in enumerate(struct_cls._fields_):
        sub = dtype.fields[dtype.names[index]][0]

        if issubclass(field_type, ctypes.Array):
            if field_type._type_ is ctypes.c_char:
                # NumPy spells char[N] as a scalar bytes field ('S16', shape ())
                # or, when built element-wise, as (N,) of 'S1'.  Both are one
                # contiguous run of N bytes; the count must match either way.
                assert sub.base.kind == "S", "%s field %d must be bytes, got %r" % (np_attr, index, sub)
                byte_length = sub.base.itemsize if sub.shape == () else sub.shape[0] * sub.base.itemsize
                assert byte_length == field_type._length_, (
                    "%s field %d is %d bytes in NumPy (%r), ctypes says %d"
                    % (np_attr, index, byte_length, sub, field_type._length_)
                )
            else:
                kind, width = SCALAR_KIND_BY_CTYPE[field_type._type_]
                assert sub.base.kind == kind, (
                    "%s field %d (%s) kind %r != %r" % (np_attr, index, name, sub.base.kind, kind)
                )
                assert sub.base.itemsize == width, (
                    "%s field %d (%s) element width %d != %d"
                    % (np_attr, index, name, sub.base.itemsize, width)
                )
                assert sub.shape == (field_type._length_,), (
                    "%s field %d shape %r != (%d,)"
                    % (np_attr, index, sub.shape, field_type._length_)
                )
        else:
            kind, width = SCALAR_KIND_BY_CTYPE[field_type]
            assert sub.kind == kind, (
                "%s field %d (%s) is %r, ctypes requires %r (signedness matters: %s)"
                % (np_attr, index, name, sub, kind, field_type.__name__)
            )
            assert sub.itemsize == width, (
                "%s field %d (%s) width %d != %d" % (np_attr, index, name, sub.itemsize, width)
            )
