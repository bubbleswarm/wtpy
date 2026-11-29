"""Reject ctypes field types whose width depends on the C platform.

On Windows CPython aliases c_uint32 to c_ulong (both 4 bytes), so a mirror written
with c_ulong silently *looks* correct while running on the Windows wheels.  On
Linux (LP64) c_ulong is 8 bytes: the same declaration turns WTSOrdQueStruct from
280 bytes into a much larger record and every order-queue / transaction record
decoded from the bundled ELF64 libraries is misaligned.  Runtime size checks
cannot catch this on Windows, so the source is checked directly.

The WonderTrader headers use fixed-width typedefs (uint32_t / uint64_t / int64_t),
so only fixed-width ctypes types are acceptable here.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

MIRROR = Path(__file__).resolve().parents[3] / "wtpy" / "WtCoreDefs.py"

RECORD_CLASSES = (
    "WTSTickStruct",
    "WTSBarStruct",
    "WTSOrdQueStruct",
    "WTSOrdDtlStruct",
    "WTSTransStruct",
)

# Widths fixed by the header typedefs on every platform.
ALLOWED = {
    "c_char",
    "c_int8",
    "c_uint8",
    "c_int16",
    "c_uint16",
    "c_int32",
    "c_uint32",
    "c_int64",
    "c_uint64",
    "c_double",
}

# Widths that follow the C ABI of the host: correct on one platform, corrupt on
# the other.  The bundled libraries are ELF64/x86-64, so LP64 is the target.
PLATFORM_SIZED = {
    "c_long": "8 bytes on LP64 Linux (4 on Windows)",
    "c_ulong": "8 bytes on LP64 Linux (4 on Windows)",
    "c_int": "follows the compiler",
    "c_uint": "follows the compiler",
    "c_short": "follows the compiler",
    "c_ushort": "follows the compiler",
    "c_size_t": "word sized",
    "c_ssize_t": "word sized",
    "c_longdouble": "16 bytes on x86-64 Linux, 8 on MSVC",
    "c_float": "4 bytes but never used by these records",
}


def _module_constants(tree: ast.Module) -> dict:
    """name -> type expression for module-level constants such as MAX_EXCHANGE_LENGTH."""
    return {
        node.targets[0].id: node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
    }


def _type_name(node: ast.AST, constants: dict) -> str:
    if isinstance(node, ast.Name):
        if node.id in constants:
            return _type_name(constants[node.id], constants)
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        # c_char * 32  ->  "c_char[32]"
        return "%s[array]" % _type_name(node.left, constants)
    if isinstance(node, ast.Call):
        return _type_name(node.func, constants)
    return ast.dump(node)


def _record_fields(tree: ast.Module, constants: dict) -> list:
    """(class name, field name, type name, line) for every declared record field."""
    rows = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name not in RECORD_CLASSES:
            continue
        for statement in node.body:
            if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
                continue
            target = statement.targets[0]
            if not (isinstance(target, ast.Name) and target.id == "_fields_"):
                continue
            for element in statement.value.elts:
                field_name = element.elts[0].value
                rows.append(
                    (node.name, field_name, _type_name(element.elts[1], constants), element.lineno)
                )
    return rows


@pytest.mark.abi
def test_mirror_defines_every_record() -> None:
    tree = ast.parse(MIRROR.read_text(encoding="utf-8"))
    names = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
    missing = [name for name in RECORD_CLASSES if name not in names]
    assert not missing, "WtCoreDefs.py no longer defines %s" % missing


@pytest.mark.abi
def test_no_platform_sized_field_types() -> None:
    tree = ast.parse(MIRROR.read_text(encoding="utf-8"))
    constants = _module_constants(tree)
    offenders = []
    for struct_name, field_name, type_name, line in _record_fields(tree, constants):
        base = type_name.split("[")[0]
        if base in PLATFORM_SIZED:
            offenders.append(
                "%s.%s uses %s (%s) at WtCoreDefs.py:%d"
                % (struct_name, field_name, base, PLATFORM_SIZED[base], line)
            )
    assert not offenders, (
        "platform-sized ctypes types break the ABI on Linux:\n  %s"
        % "\n  ".join(offenders)
    )


@pytest.mark.abi
def test_every_field_type_is_recognised() -> None:
    """Unknown type names would silently bypass the check above."""
    tree = ast.parse(MIRROR.read_text(encoding="utf-8"))
    constants = _module_constants(tree)
    unknown = sorted(
        {
            type_name.split("[")[0]
            for _struct, _field, type_name, _line in _record_fields(tree, constants)
            if type_name.split("[")[0] not in ALLOWED | set(PLATFORM_SIZED)
        }
    )
    assert not unknown, (
        "unrecognised ctypes types in WtCoreDefs.py records: %s "
        "(add them to ALLOWED or PLATFORM_SIZED so the ABI guard stays meaningful)"
        % unknown
    )


@pytest.mark.abi
def test_records_declare_pack_eight() -> None:
    """#pragma pack(push, 8) must be mirrored, and before _fields_ to take effect."""
    tree = ast.parse(MIRROR.read_text(encoding="utf-8"))
    problems = []
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name not in RECORD_CLASSES:
            continue
        pack_line = None
        fields_line = None
        for statement in node.body:
            if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
                continue
            target = statement.targets[0]
            if not isinstance(target, ast.Name):
                continue
            if target.id == "_pack_":
                pack_line = (statement.lineno, ast.literal_eval(statement.value))
            elif target.id == "_fields_" and fields_line is None:
                fields_line = statement.lineno
        if pack_line is None:
            problems.append("%s does not declare _pack_" % node.name)
        elif pack_line[1] != 8:
            problems.append("%s declares _pack_ = %r, header uses 8" % (node.name, pack_line[1]))
        elif fields_line is not None and pack_line[0] > fields_line:
            problems.append(
                "%s sets _pack_ after _fields_ (packing silently ignored)" % node.name
            )
    assert not problems, "; ".join(problems)
