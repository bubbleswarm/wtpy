"""Integration checks that need a real tqsdk installation.

tqsdk 3.10.6 declares pandas<3.1, so it cannot live in the project environment
(pandas 3.1.1) and this file is expected to skip there.  It runs in the
isolated environment D:/code/wtpy/.venv-tqsdk314, which is the only place the
real package is available.

Nothing here authenticates or touches the network: the checks only prove that
the helper's import surface and the private calls it makes still exist in the
installed release.  A real download still needs an account and is out of scope.
"""

import inspect

import pandas as pd
import pytest

tqsdk = pytest.importorskip(
    "tqsdk",
    reason="tqsdk 3.10.6 needs pandas<3.1; run this file in .venv-tqsdk314",
)



def test_installed_tqsdk_satisfies_its_own_pandas_pin():
    major, minor = (int(part) for part in pd.__version__.split(".")[:2])
    assert (major, minor) < (3, 1), "tqsdk requires pandas<3.1, found " + pd.__version__


def test_helper_module_imports_against_the_real_sdk(load_module):
    module = load_module("DHTqSdk")
    helper = module.DHTqSdk()

    assert helper.isAuthed is False
    assert module.TqApi is tqsdk.TqApi
    assert module.TqAuth is tqsdk.TqAuth


def test_kline_call_signature_still_matches_the_helper():
    parameters = inspect.signature(tqsdk.TqApi.get_kline_data_series).parameters

    for name in ("symbol", "duration_seconds", "start_dt", "end_dt", "adj_type"):
        assert name in parameters, "get_kline_data_series lost the %s argument" % name
    assert parameters["adj_type"].default is None


def test_symbol_info_and_quotes_surface_exists():
    assert hasattr(tqsdk.TqApi, "query_quotes")
    assert hasattr(tqsdk.TqApi, "query_symbol_info")
    assert hasattr(tqsdk.TqApi, "close")
    assert "symbol" in inspect.signature(tqsdk.TqApi.query_symbol_info).parameters


def test_helper_reports_missing_adjust_factor_api(load_module):
    helper = load_module("DHTqSdk").DHTqSdk()

    with pytest.raises(Exception, match="has not Adj Factors api"):
        helper.dmpAdjFactorsToFile(["SSE.600000"], "unused.json")
