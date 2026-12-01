"""确定性 JSON 与 SHA-256 工具契约。"""

from __future__ import annotations

import json
import os

import pytest

from wtpy.apps.EltdxCommon import (
    EltdxRecordError,
    canonical_json,
    canonical_json_bytes,
    read_json,
    sha256_file,
    sha256_hex,
    write_json_atomic,
)


def test_canonical_json_sorts_and_compacts():
    assert canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'
    assert canonical_json({"cn": "行情", "n": None}) == '{"cn":"行情","n":null}'


def test_canonical_json_rejects_nan_and_unserializable():
    with pytest.raises(EltdxRecordError):
        canonical_json({"x": float("nan")})
    with pytest.raises(EltdxRecordError):
        canonical_json({"x": {1, 2}})


def test_canonical_bytes_are_utf8():
    assert canonical_json_bytes({"a": "行"}) == '{"a":"行"}'.encode("utf-8")


def test_sha256_known_vector():
    assert sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert sha256_hex(b"abc") == sha256_hex("abc")


def test_write_json_atomic_is_deterministic_and_hashes(tmp_path):
    target = tmp_path / "nested" / "dir" / "payload.json"
    digest = write_json_atomic(target, {"b": 2, "a": 1})
    assert target.is_file()
    assert digest == sha256_file(target)
    assert digest == sha256_hex(canonical_json_bytes({"a": 1, "b": 2}))
    again = write_json_atomic(target, {"a": 1, "b": 2})
    assert again == digest
    assert read_json(target) == {"a": 1, "b": 2}
    leftovers = [name for name in os.listdir(target.parent) if name.startswith(".tmp-")]
    assert leftovers == []


def test_read_json_round_trip_unicode(tmp_path):
    target = tmp_path / "u.json"
    write_json_atomic(target, {"行情": "sh600000"})
    with open(target, "r", encoding="utf-8") as handle:
        assert json.load(handle) == {"行情": "sh600000"}
    assert read_json(target) == {"行情": "sh600000"}
