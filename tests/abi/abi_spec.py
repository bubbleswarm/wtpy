"""Header-derived ABI layout specification for the WonderTrader core structs.

Scope
-----
This module is the single source of truth for the tests/abi regression suite.
Every number below is derived from the native C++ headers:

* the headers open with  #pragma pack(push, 8) ;
* WTSBSDirectType, WTSTransType and WTSOrdDetailType are uint32_t;
* WTSTransStruct::index/askorder/bidorder are signed int64_t, while
  WTSOrdDtlStruct::index is unsigned uint64_t.

These numbers are NOT the result of compiling native code, and the shipped
.so/.dll files were not inspected: the native evidence loop (C++
static_assert/offsetof on Linux) is closed separately.

Consequences for the Python side
--------------------------------
* ctypes: both _layout_ = "ms" and _pack_ = 8 must be assigned BEFORE _fields_.
  The pair states the native contract explicitly: since CPython 3.14 a packed
  Structure that sets _pack_ without _layout_ emits a DeprecationWarning off
  Windows, and Python 3.19 makes it an error.  The declaration order is guarded
  by AST tests, not by sizeof: on the pinned 3.14.6 a late _pack_ is still
  honoured, so sizes cannot reveal where the statement sits.
* numpy: the record dtypes must pin names/formats/offsets/itemsize explicitly
  instead of relying on align= heuristics; the default (align=False) packs
  fields tightly and drops the native padding.

A spec entry is (ctypes_name, numpy_name, kind, byte_offset).
"""

from __future__ import annotations

import ctypes

#: Native packing: #pragma pack(push, 8)
PACK = 8

#: Explicit ctypes layout contract that matches #pragma pack (MSVC rules)
LAYOUT = "ms"

#: kind -> (ctypes type, byte width, numpy base kind letter)
TYPE_INFO = {
    "u4": (ctypes.c_uint32, 4, "u"),
    "u8": (ctypes.c_uint64, 8, "u"),
    "i8": (ctypes.c_int64, 8, "i"),
    "f8": (ctypes.c_double, 8, "f"),
    "char16": (ctypes.c_char * 16, 16, "S"),
    "char32": (ctypes.c_char * 32, 32, "S"),
    "u4[50]": (ctypes.c_uint32 * 50, 200, "u"),
}

#: kinds that are fixed-size arrays: kind -> (element kind, element count)
ARRAY_KINDS = {"u4[50]": ("u4", 50)}


def ctype_of(kind):
    """ctypes type object declared for kind."""
    return TYPE_INFO[kind][0]


def width_of(kind):
    """Byte width of one kind field."""
    return TYPE_INFO[kind][1]


def np_kind_of(kind):
    """numpy base kind letter (u/i/f/S) expected for kind."""
    return TYPE_INFO[kind][2]


_TICK_HEAD = [
    ("exchg", "exchg", "char16", 0),
    ("code", "code", "char32", 16),
    ("price", "price", "f8", 48),
    ("open", "open", "f8", 56),
    ("high", "high", "f8", 64),
    ("low", "low", "f8", 72),
    ("settle_price", "settle_price", "f8", 80),
    ("upper_limit", "upper_limit", "f8", 88),
    ("lower_limit", "lower_limit", "f8", 96),
    ("total_volume", "total_volume", "f8", 104),
    ("volume", "volume", "f8", 112),
    ("total_turnover", "total_turnover", "f8", 120),
    ("turn_over", "turn_over", "f8", 128),
    ("open_interest", "open_interest", "f8", 136),
    ("diff_interest", "diff_interest", "f8", 144),
    ("trading_date", "trading_date", "u4", 152),
    ("action_date", "action_date", "u4", 156),
    ("action_time", "action_time", "u4", 160),
    ("reserve", "reserve", "u4", 164),
    ("pre_close", "pre_close", "f8", 168),
    ("pre_settle", "pre_settle", "f8", 176),
    ("pre_interest", "pre_interest", "f8", 184),
]


def _tick_fields():
    fields = list(_TICK_HEAD)
    for prefix, base in (
        ("bid_price", 192),
        ("ask_price", 272),
        ("bid_qty", 352),
        ("ask_qty", 432),
    ):
        for i in range(10):
            name = "%s_%d" % (prefix, i)
            fields.append((name, name, "f8", base + 8 * i))
    return fields


BAR_FIELDS = [
    ("date", "date", "u4", 0),
    ("reserve", "reserve", "u4", 4),
    ("time", "time", "u8", 8),
    ("open", "open", "f8", 16),
    ("high", "high", "f8", 24),
    ("low", "low", "f8", 32),
    ("close", "close", "f8", 40),
    ("settle", "settle", "f8", 48),
    ("money", "turnover", "f8", 56),
    ("vol", "volume", "f8", 64),
    ("hold", "open_interest", "f8", 72),
    ("diff", "diff", "f8", 80),
]

TRANS_FIELDS = [
    ("exchg", "exchg", "char16", 0),
    ("code", "code", "char32", 16),
    ("trading_date", "trading_date", "u4", 48),
    ("action_date", "action_date", "u4", 52),
    ("action_time", "action_time", "u4", 56),
    ("index", "index", "i8", 64),
    ("ttype", "ttype", "u4", 72),
    ("side", "side", "u4", 76),
    ("price", "price", "f8", 80),
    ("volume", "volume", "u4", 88),
    ("askorder", "askorder", "i8", 96),
    ("bidorder", "bidorder", "i8", 104),
]

ORDQUE_FIELDS = [
    ("exchg", "exchg", "char16", 0),
    ("code", "code", "char32", 16),
    ("trading_date", "trading_date", "u4", 48),
    ("action_date", "action_date", "u4", 52),
    ("action_time", "action_time", "u4", 56),
    ("side", "side", "u4", 60),
    ("price", "price", "f8", 64),
    ("order_items", "order_items", "u4", 72),
    ("qsize", "qsize", "u4", 76),
    ("volumes", "volumes", "u4[50]", 80),
]

ORDDTL_FIELDS = [
    ("exchg", "exchg", "char16", 0),
    ("code", "code", "char32", 16),
    ("trading_date", "trading_date", "u4", 48),
    ("action_date", "action_date", "u4", 52),
    ("action_time", "action_time", "u4", 56),
    ("index", "index", "u8", 64),
    ("price", "price", "f8", 72),
    ("volume", "volume", "u4", 80),
    ("side", "side", "u4", 84),
    ("otype", "otype", "u4", 88),
]

#: struct name -> {"dtype": dtype name, "size": sizeof, "fields": ordered spec}
STRUCTS = {
    "WTSTickStruct": {"dtype": "NpTypeTick", "size": 512, "fields": _tick_fields()},
    "WTSBarStruct": {"dtype": "NpTypeBar", "size": 88, "fields": BAR_FIELDS},
    "WTSTransStruct": {"dtype": "NpTypeTrans", "size": 112, "fields": TRANS_FIELDS},
    "WTSOrdQueStruct": {"dtype": "NpTypeOrdQue", "size": 280, "fields": ORDQUE_FIELDS},
    "WTSOrdDtlStruct": {"dtype": "NpTypeOrdDtl", "size": 96, "fields": ORDDTL_FIELDS},
}

#: ctypes classes that must carry an effective _pack_ = 8
PACKED_STRUCTS = tuple(sorted(STRUCTS))
