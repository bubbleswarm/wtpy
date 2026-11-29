# -*- coding: utf-8 -*-
"""Fixtures for the independent GA/HFT review suite.

Deliberately independent from tests/optimizer_ga_hft: this package carries its
own config/logcfg writers so a defect in the reviewed suite cannot mask a
defect in the review.
"""

import pathlib
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]

for _path in (str(HERE), str(REPO_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import review_helpers as helpers  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "native: exercises a real wtpy native backtest")


@pytest.fixture(scope="session")
def repo_root():
    return REPO_ROOT


@pytest.fixture()
def cta_workdir(tmp_path, monkeypatch):
    work = pathlib.Path(tmp_path) / "review_cta"
    work.mkdir()
    helpers.write_logcfg_template(work)
    helpers.write_cta_backtest_config(work)
    monkeypatch.chdir(work)
    return work


@pytest.fixture()
def hft_his_tick_workdir(tmp_path, monkeypatch):
    """Private CWD with the his/ticks layout rebuilt from the shipped dumps."""
    work = pathlib.Path(tmp_path) / "review_hft_his"
    work.mkdir()
    helpers.write_logcfg_template(work)
    storage = helpers.write_his_tick_storage_for_review(work)
    helpers.write_his_tick_backtest_config(work, storage)
    monkeypatch.chdir(work)
    return work, storage


@pytest.fixture()
def hft_tick_workdir(tmp_path, monkeypatch):
    work = pathlib.Path(tmp_path) / "review_hft"
    work.mkdir()
    helpers.write_logcfg_template(work)
    helpers.write_hft_bin_backtest_config(work)
    monkeypatch.chdir(work)
    return work
