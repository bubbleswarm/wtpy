"""Prove the golden layout belongs to the header the bundled libraries used.

The chain is: bundled .so files -> embedded marker WT_v0.9.9 -> WonderTrader tag
v0.9.9 -> WTSStruct.h at that tag -> field offsets in the golden file.  Each link
is checked mechanically so the evidence cannot drift silently.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

DECLARATION = re.compile(
    r"^\s*(char|uint32_t|uint64_t|int64_t|double|WTSBSDirectType|WTSTransType|WTSOrdDetailType)"
    r"\s+([A-Za-z_]\w*)\s*(?:\[\s*(\w+)\s*\])?\s*;",
    re.MULTILINE,
)

KIND_BY_CPP_TYPE = {
    "char": "char_array",
    "uint32_t": "u4",
    "uint64_t": "u8",
    "int64_t": "i8",
    "double": "f8",
    "WTSBSDirectType": "u4",
    "WTSTransType": "u4",
    "WTSOrdDetailType": "u4",
}

TARGET_STRUCTS = ("WTSOrdQueStruct", "WTSOrdDtlStruct", "WTSTransStruct")


def _git(src: Path, *args: str) -> subprocess.CompletedProcess:
    if shutil.which("git") is None:
        pytest.skip("git is not available to verify repository provenance")
    return subprocess.run(
        ["git", "-C", str(src), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _read(src: Path, relative: str) -> str:
    return (src / relative).read_text(encoding="utf-8-sig")


def _struct_body(text: str, name: str) -> str:
    match = re.search(r"struct\s+%s\s*\{" % name, text)
    assert match, "struct %s not found" % name
    depth = 1
    index = match.end()
    start = index
    while index < len(text):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start:index]
        index += 1
    raise AssertionError("unbalanced braces while reading struct %s" % name)


def _macros(src: Path, golden: dict) -> dict:
    text = _read(src, golden["provenance"]["headers"]["macros"])
    values = dict(re.findall(r"#define\s+(MAX_[A-Z_]+)\s+(\d+)", text))
    return {name: int(value) for name, value in values.items()}


@pytest.mark.provenance
def test_tag_commit_matches_golden(golden: dict, wondertrader_src: Path) -> None:
    tag = golden["provenance"]["tag"]
    expected = golden["provenance"]["commit"]
    result = _git(wondertrader_src, "rev-parse", tag)
    assert result.returncode == 0, "%s is not a tag in %s: %s" % (tag, wondertrader_src, result.stderr)
    assert result.stdout.strip() == expected, (
        "tag %s resolves to %s, golden records %s" % (tag, result.stdout.strip(), expected)
    )


@pytest.mark.provenance
def test_reference_headers_unchanged_since_tag(golden: dict, wondertrader_src: Path) -> None:
    """If any ABI header changed after the tag, the golden layout is no longer evidence."""
    tag = golden["provenance"]["tag"]
    headers = golden["provenance"]["headers"]
    for key in ("structures", "types", "macros"):
        relative = headers[key]
        result = _git(wondertrader_src, "diff", "--quiet", tag, "HEAD", "--", relative)
        assert result.returncode == 0, (
            "%s differs between %s and HEAD; re-derive the golden layout and rebuild the "
            "libraries together" % (relative, tag)
        )


@pytest.mark.provenance
def test_working_tree_headers_are_committed(golden: dict, wondertrader_src: Path) -> None:
    """The bytes that were parsed must be the committed bytes, not a local edit."""
    headers = golden["provenance"]["headers"]
    result = _git(wondertrader_src, "status", "--porcelain", "--", *headers.values())
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", "local modifications to reference headers: %s" % result.stdout


@pytest.mark.provenance
def test_headers_declare_pack_8_around_the_records(golden: dict, wondertrader_src: Path) -> None:
    text = _read(wondertrader_src, golden["provenance"]["headers"]["structures"])
    push = text.find("#pragma pack(push, 8)")
    pop = text.find("#pragma pack(pop)", push + 1)
    first_record = text.find("struct WTSOrdQueStruct")
    last_record = text.find("struct WTSTransStruct")

    assert push != -1, "the reference header no longer declares #pragma pack(push, 8)"
    assert pop != -1, "the reference header lost its matching #pragma pack(pop)"
    assert push < first_record < last_record < pop, (
        "pack(push, 8) no longer encloses the structured records"
    )


@pytest.mark.provenance
def test_macro_lengths_match_golden(golden: dict, wondertrader_src: Path) -> None:
    macros = _macros(wondertrader_src, golden)
    assert macros["MAX_EXCHANGE_LENGTH"] == golden["provenance"]["max_exchange_length"]
    assert macros["MAX_INSTRUMENT_LENGTH"] == golden["provenance"]["max_instrument_length"]


@pytest.mark.provenance
def test_enum_typedefs_are_32_bit(golden: dict, wondertrader_src: Path) -> None:
    text = _read(wondertrader_src, golden["provenance"]["headers"]["types"])
    for typedef in ("WTSBSDirectType", "WTSTransType", "WTSOrdDetailType"):
        match = re.search(r"typedef\s+(\w+)\s+%s\s*;" % typedef, text)
        assert match, "typedef %s not found" % typedef
        assert match.group(1) == "uint32_t", (
            "%s is declared as %s; a wider type changes the record layout"
            % (typedef, match.group(1))
        )


@pytest.mark.provenance
@pytest.mark.parametrize("struct_name", TARGET_STRUCTS)
def test_header_field_order_matches_golden(golden: dict, wondertrader_src: Path, struct_name: str) -> None:
    text = _read(wondertrader_src, golden["provenance"]["headers"]["structures"])
    macros = _macros(wondertrader_src, golden)
    body = _struct_body(text, struct_name)

    parsed = []
    for cpp_type, name, length in DECLARATION.findall(body):
        kind = KIND_BY_CPP_TYPE[cpp_type]
        if kind == "char_array":
            count = macros[length] if not length.isdigit() else int(length)
            parsed.append({"name": name, "kind": "char_array", "count": count})
        elif length:
            parsed.append({"name": name, "kind": "array", "of": kind, "count": int(length)})
        else:
            parsed.append({"name": name, "kind": kind})

    expected = golden["structs"][struct_name]["fields"]
    assert [field["name"] for field in parsed] == [field["name"] for field in expected], (
        "%s field order in the header no longer matches the golden layout" % struct_name
    )
    for parsed_field, golden_field in zip(parsed, expected):
        assert parsed_field["kind"] == golden_field["kind"], (
            "%s.%s is %s in the header, golden records %s"
            % (struct_name, parsed_field["name"], parsed_field["kind"], golden_field["kind"])
        )
        if parsed_field["kind"] in ("char_array", "array"):
            assert parsed_field["count"] == golden_field["count"]
        if parsed_field["kind"] == "array":
            assert parsed_field["of"] == golden_field["of"]
