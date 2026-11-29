"""Assert the ctypes mirror in wtpy.WtCoreDefs against the golden header layout.

The golden file is derived from WonderTrader src/Includes/WTSStruct.h at tag
v0.9.9 (see abi/golden_abi_wondertrader_v0_9_9.json).  A failure here means the
Python mirror and the native records disagree on bytes, which silently corrupts
every tick / order-detail / transaction record read from the native engine.
"""
from __future__ import annotations

import ctypes

import pytest

from wtpy.WtCoreDefs import (
    WTSBarStruct,
    WTSOrdDtlStruct,
    WTSOrdQueStruct,
    WTSTickStruct,
    WTSTransStruct,
)

STRUCT_BY_NAME = {
    "WTSTickStruct": WTSTickStruct,
    "WTSBarStruct": WTSBarStruct,
    "WTSOrdQueStruct": WTSOrdQueStruct,
    "WTSOrdDtlStruct": WTSOrdDtlStruct,
    "WTSTransStruct": WTSTransStruct,
}

SCALAR_CTYPE_BY_KIND = {
    "u4": ctypes.c_uint32,
    "u8": ctypes.c_uint64,
    "i8": ctypes.c_int64,
    "f8": ctypes.c_double,
}

ALL_STRUCTS = sorted(STRUCT_BY_NAME)


def _declared_types(struct_cls: type) -> dict:
    """Field name -> declared ctypes type (a class, unlike the CField descriptor)."""
    return {name: field_type for name, field_type in struct_cls._fields_}


def _offset(struct_cls: type, name: str) -> int:
    return getattr(struct_cls, name).offset


@pytest.mark.abi
@pytest.mark.parametrize("struct_name", ALL_STRUCTS)
def test_struct_size_matches_header(golden: dict, struct_name: str) -> None:
    expected = golden["structs"][struct_name]["size"]
    actual = ctypes.sizeof(STRUCT_BY_NAME[struct_name])
    assert actual == expected, (
        "%s is %d bytes in the ctypes mirror but %d bytes in %s at %s"
        % (struct_name, actual, expected, golden["provenance"]["headers"]["structures"],
           golden["provenance"]["tag"])
    )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name", ALL_STRUCTS)
def test_field_names_and_order_match_header(golden: dict, struct_name: str) -> None:
    expected_fields = golden["structs"][struct_name].get("fields") or []
    if not expected_fields:
        pytest.skip("no field-level proposition recorded for %s" % struct_name)
    # The mirror is allowed a different spelling per field (header reserve_ ->
    # ctypes reserve, header union member add -> ctypes diff); the mapping is
    # recorded in the golden file and asserted here instead of assumed.
    declared = [name for name, *_ in STRUCT_BY_NAME[struct_name]._fields_]
    expected = [field.get("ctypes_name", field["name"]) for field in expected_fields]
    assert declared == expected, (
        "%s declares %s, the header layout maps to %s" % (struct_name, declared, expected)
    )


@pytest.mark.abi
@pytest.mark.parametrize("struct_name", ALL_STRUCTS)
def test_field_offsets_and_widths_match_header(golden: dict, struct_name: str) -> None:
    struct_cls = STRUCT_BY_NAME[struct_name]
    expected_fields = golden["structs"][struct_name].get("fields") or []
    if not expected_fields:
        pytest.skip("no field-level proposition recorded for %s" % struct_name)
    declared = _declared_types(struct_cls)

    for field in expected_fields:
        header_name = field["name"]
        name = field.get("ctypes_name", header_name)
        field_type = declared[name]
        kind = field["kind"]
        label = "%s.%s (header %s)" % (struct_name, name, header_name)

        assert _offset(struct_cls, name) == field["offset"], (
            "%s is at offset %d, header layout requires %d"
            % (label, _offset(struct_cls, name), field["offset"])
        )

        if kind == "char_array":
            assert issubclass(field_type, ctypes.Array), label
            assert field_type._type_ is ctypes.c_char, label
            assert field_type._length_ == field["count"], label
            assert ctypes.sizeof(field_type) == field["count"], label
        elif kind == "array":
            element = SCALAR_CTYPE_BY_KIND[field["of"]]
            assert issubclass(field_type, ctypes.Array), label
            assert field_type._type_ is element, "%s element type is not %s" % (label, element)
            assert field_type._length_ == field["count"], label
            assert ctypes.sizeof(field_type) == field["count"] * ctypes.sizeof(element), label
        else:
            expected_type = SCALAR_CTYPE_BY_KIND[kind]
            assert field_type is expected_type, (
                "%s is declared as %r, header layout requires %r "
                "(width and signedness both matter)"
                % (label, field_type, expected_type)
            )
            assert ctypes.sizeof(field_type) == ctypes.sizeof(expected_type), label


@pytest.mark.abi
def test_target_layouts_explicitly(golden: dict) -> None:
    """Pin the three release-blocking layouts as named facts, not just numbers."""
    ordque = golden["structs"]["WTSOrdQueStruct"]
    orddtl = golden["structs"]["WTSOrdDtlStruct"]
    trans = golden["structs"]["WTSTransStruct"]
    ordque_fields = {field["name"]: field for field in ordque["fields"]}
    orddtl_fields = {field["name"]: field for field in orddtl["fields"]}
    trans_fields = {field["name"]: field for field in trans["fields"]}

    assert ordque["size"] == 280
    assert ordque_fields["volumes"] == {"name": "volumes", "kind": "array", "of": "u4", "count": 50, "offset": 80}
    assert orddtl["size"] == 96
    assert orddtl_fields["index"] == {"name": "index", "kind": "u8", "offset": 64}
    assert trans["size"] == 112
    assert trans_fields["index"] == {"name": "index", "kind": "i8", "offset": 64}
    assert trans_fields["price"]["offset"] == 80
    assert trans_fields["askorder"] == {"name": "askorder", "kind": "i8", "offset": 96}
    assert trans_fields["bidorder"] == {"name": "bidorder", "kind": "i8", "offset": 104}
