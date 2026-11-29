"""Guard every text open() in wtpy/apps/datahelper against the locale codec.

Python 3.14 still lets open(path, "w") use the platform locale encoding, so the
same code produced GBK json on a Chinese Windows host and UTF-8 json on Linux.
Three modules wrote their json that way, which made the output unreadable for
consumers that decode as UTF-8.  This test walks the real source with ast
instead of trusting a comment, so a new open() without an explicit encoding
fails here instead of failing on somebody else's platform.
"""

import ast
from pathlib import Path

import pytest

DATAHELPER_DIR = Path(__file__).resolve().parents[2] / "wtpy" / "apps" / "datahelper"
MODULE_PATHS = sorted(DATAHELPER_DIR.rglob("*.py"))


def _text_mode_opens(path):
    """Yield (lineno, mode, has_encoding) for every open() call in a source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            name = func.id
        elif isinstance(func, ast.Attribute):
            name = func.attr
        else:
            continue
        if name != "open":
            continue

        mode = "r"
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            if isinstance(node.args[1].value, str):
                mode = node.args[1].value
        for keyword in node.keywords:
            if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
                if isinstance(keyword.value.value, str):
                    mode = keyword.value.value

        if "b" in mode:
            continue

        has_encoding = any(keyword.arg == "encoding" for keyword in node.keywords)
        yield node.lineno, mode, has_encoding


def test_the_source_tree_was_actually_scanned():
    names = [path.name for path in MODULE_PATHS]
    assert "DHBaostock.py" in names
    assert "DHRqData.py" in names
    assert "DHTushare.py" in names
    assert "DHTqSdk.py" in names


@pytest.mark.parametrize("path", MODULE_PATHS, ids=lambda path: path.name)
def test_text_open_declares_an_encoding(path):
    offenders = [
        "%s:%d open(..., %r) without encoding=" % (path.name, lineno, mode)
        for lineno, mode, has_encoding in _text_mode_opens(path)
        if not has_encoding
    ]
    assert offenders == []


def test_the_json_writers_are_the_ones_that_were_broken():
    """Keep the regression explicit: the three json writers must all declare utf-8."""
    for name in ("DHBaostock.py", "DHTushare.py", "DHRqData.py"):
        text = (DATAHELPER_DIR / name).read_text(encoding="utf-8")
        assert text.count("json.dumps(stocks, sort_keys=True") == 2, name
        assert text.count("encoding='utf-8'") >= 2, name
        assert "open(filename, 'w')" not in text, name
        assert "open(filename, 'w+')" not in text, name
