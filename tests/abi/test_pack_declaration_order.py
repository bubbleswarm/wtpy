"""The packed ctypes structs must declare _layout_ and _pack_ before _fields_.

The native headers open with #pragma pack(push, 8), so the Python declarations
carry _pack_ = 8 -- and since CPython 3.14 they must also say which layout rule
that value applies to.  Off Windows a packed Structure that sets _pack_ without
_layout_ raises a DeprecationWarning at class creation, and Python 3.19 turns
that into an error.  _layout_ = "ms" states the MSVC contract explicitly instead
of relying on the platform default.

Ordering is checked on the source, not through sizeof: on the pinned CPython
3.14.6 a late _pack_ is still honoured (measured directly -- a class that
assigns _fields_ before _pack_ = 4 reports sizeof 12, identical to the early
form), so a layout assertion cannot prove where the statement sits.
"""

from __future__ import annotations

import ast
import ctypes
from pathlib import Path

import pytest

import wtpy.WtCoreDefs as core

from abi_spec import LAYOUT, PACK, PACKED_STRUCTS


def _module_path():
    return Path(core.__file__).resolve()


def _class_nodes(tree):
    return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}


def _assignment_positions(class_node):
    """Map attribute name -> index of its first assignment in the class body."""
    positions = {}
    for position, statement in enumerate(class_node.body):
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign):
            targets = [statement.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id not in positions:
                positions[target.id] = position
    return positions


def _constant_assignment(class_node, attribute):
    """Return the literal assigned to attribute in this class body."""
    values = [
        statement.value.value
        for statement in class_node.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and statement.targets[0].id == attribute
        and isinstance(statement.value, ast.Constant)
    ]
    assert len(values) == 1, "%s must assign %s exactly once to a literal" % (class_node.name, attribute)
    return values[0]


@pytest.mark.parametrize("class_name", PACKED_STRUCTS)
def test_structs_declare_layout_and_pack(class_name):
    struct = getattr(core, class_name)
    assert struct._layout_ == LAYOUT, class_name
    assert struct._pack_ == PACK, class_name


@pytest.mark.parametrize("class_name", PACKED_STRUCTS)
def test_declarations_precede_fields(class_name):
    tree = ast.parse(_module_path().read_text(encoding="utf-8"))
    class_node = _class_nodes(tree)[class_name]
    positions = _assignment_positions(class_node)
    assert "_fields_" in positions, "%s has no _fields_" % class_name
    for attribute in ("_layout_", "_pack_"):
        assert attribute in positions, "%s has no %s" % (class_name, attribute)
        assert positions[attribute] < positions["_fields_"], (
            "%s assigns _fields_ before %s; ctypes reads both when _fields_ is installed"
            % (class_name, attribute)
        )


@pytest.mark.parametrize("class_name", PACKED_STRUCTS)
def test_declaration_values_match_the_native_contract(class_name):
    tree = ast.parse(_module_path().read_text(encoding="utf-8"))
    class_node = _class_nodes(tree)[class_name]
    assert _constant_assignment(class_node, "_layout_") == LAYOUT, class_name
    assert _constant_assignment(class_node, "_pack_") == PACK, class_name


def test_every_packed_structure_in_the_module_states_its_layout():
    packed = [
        name
        for name, value in vars(core).items()
        if isinstance(value, type)
        and issubclass(value, ctypes.Structure)
        and getattr(value, "_pack_", 0)
    ]
    assert sorted(packed) == sorted(PACKED_STRUCTS)
    undeclared = [name for name in packed if getattr(getattr(core, name), "_layout_", None) != LAYOUT]
    assert undeclared == [], undeclared
