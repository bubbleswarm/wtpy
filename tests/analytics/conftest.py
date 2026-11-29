"""pytest fixtures wrapping the shared builders in bt_fixtures.py."""

import pytest

import bt_fixtures

pytest_plugins = ()


@pytest.fixture()
def capital():
    return bt_fixtures.CAPITAL


@pytest.fixture()
def multi_period_rows():
    """Several months plus a year boundary (see bt_fixtures.ROWS_MULTI)."""
    return list(bt_fixtures.ROWS_MULTI)


@pytest.fixture()
def single_row():
    """A single closed trade -- the degenerate one-bucket case."""
    return list(bt_fixtures.ROWS_SINGLE)


@pytest.fixture()
def boundary_rows():
    """Trades exactly on month/year edges (see bt_fixtures.ROWS_BOUNDARY)."""
    return list(bt_fixtures.ROWS_BOUNDARY)
