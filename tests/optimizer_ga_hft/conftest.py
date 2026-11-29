# -*- coding: utf-8 -*-
"""Fixtures for the GA / HFT optimizer spawn regression suite.

Both optimizers read logcfg_tpl.yaml and write outputs_bt relative to the
current working directory, so native tests run inside a private tmp_path work
directory that monkeypatch.chdir() restores afterwards.
"""

import pathlib
import sys

import pytest

TESTS_DIR = pathlib.Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]

for _path in (str(TESTS_DIR), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import ga_hft_helpers as helpers  # noqa: E402  (needs the sys.path entry above)


def pytest_configure(config):
    config.addinivalue_line("markers", "native: exercises a real wtpy native backtest")


@pytest.fixture(scope="session")
def repo_root():
    return REPO_ROOT


@pytest.fixture()
def helpers_module():
    return helpers


@pytest.fixture()
def cta_workdir(tmp_path, monkeypatch):
    """Private CWD with a logcfg template and a minimal CTA backtest config."""
    work = pathlib.Path(tmp_path) / "cta_work"
    work.mkdir()
    helpers.write_logcfg_template(work)
    helpers.write_cta_backtest_config(work)
    monkeypatch.chdir(work)
    return work


def require_native_data():
    if not helpers.native_data_available():
        pytest.skip("demo dependency files or csv bars are not available")


@pytest.fixture()
def native_data():
    require_native_data()
    return helpers
