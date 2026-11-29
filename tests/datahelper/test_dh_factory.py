"""DHFactory must keep every backend import lazy and dispatch by name."""

import importlib
import sys

import pytest


HELPER_MODULES = ("DHBaostock", "DHTushare", "DHRqData", "DHTqSdk")


def test_package_import_does_not_import_any_sdk():
    for name in ("wtpy.apps.datahelper",) + HELPER_MODULES:
        sys.modules.pop(name, None)
    for name in ("baostock", "tushare", "rqdatac", "tqsdk"):
        sys.modules.pop(name, None)

    package = importlib.import_module("wtpy.apps.datahelper")

    assert hasattr(package, "DHFactory")
    for name in ("baostock", "tushare", "rqdatac", "tqsdk"):
        assert name not in sys.modules, "importing the package must not import %s" % name
    for name in HELPER_MODULES:
        assert "wtpy.apps.datahelper." + name not in sys.modules, (
            "%s must only be imported on demand" % name
        )


@pytest.mark.parametrize("helper_name, class_name, sdk_name", [
    ("baostock", "DHBaostock", "baostock"),
    ("tushare", "DHTushare", "tushare"),
    ("rqdata", "DHRqData", "rqdatac"),
    ("tqsdk", "DHTqSdk", "tqsdk"),
])
def test_create_helper_by_name(helper_name, class_name, sdk_name, monkeypatch,
                               baostock_stub, tushare_stub, rqdata_stub, tqsdk_stub):
    stub = {
        "baostock": baostock_stub,
        "tushare": tushare_stub,
        "rqdatac": rqdata_stub,
        "tqsdk": tqsdk_stub,
    }[sdk_name]()
    monkeypatch.setitem(sys.modules, sdk_name, stub)

    factory_module = importlib.import_module("wtpy.apps.datahelper.DHFactory")
    helper = factory_module.DHFactory.createHelper(helper_name)

    assert type(helper).__name__ == class_name
    assert helper.isAuthed is False


def test_name_lookup_is_case_insensitive(monkeypatch, baostock_stub):
    monkeypatch.setitem(sys.modules, "baostock", baostock_stub())
    factory_module = importlib.import_module("wtpy.apps.datahelper.DHFactory")

    assert type(factory_module.DHFactory.createHelper("BaOStock")).__name__ == "DHBaostock"


def test_unknown_helper_name_raises():
    factory_module = importlib.import_module("wtpy.apps.datahelper.DHFactory")

    with pytest.raises(Exception, match="Cannot recognize helper with name wind"):
        factory_module.DHFactory.createHelper("wind")


def test_missing_sdk_fails_loudly():
    """Without the third-party package the helper cannot be built and the error is not swallowed."""
    sys.modules.pop("wtpy.apps.datahelper.DHBaostock", None)
    sys.modules.pop("baostock", None)
    factory_module = importlib.import_module("wtpy.apps.datahelper.DHFactory")

    with pytest.raises(ModuleNotFoundError):
        factory_module.DHFactory.createHelper("baostock")
