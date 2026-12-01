"""Contract checks for deploy/docker/config/datakit/dtcfg.eltdx.yaml (T05 / T08 D-3).

eltdx carries Shanghai/Shenzhen A-share and ETF quotes. With the futures-flavoured
dtcfg.yaml (commodities/contracts/sessions) WtDataStorage writes no tick or bar file at
all, so the eltdx container gets its own datakit document with stock basefiles while
every other section and path stays identical to the baseline.
"""

from __future__ import annotations

import json

import pytest
import yaml

from eltdx_support import DOCKER_DIR, clean_env  # noqa: F401 - autouse fixture

CONFIG_DIR = DOCKER_DIR / "config" / "datakit"
BASELINE = CONFIG_DIR / "dtcfg.yaml"
ELTDX = CONFIG_DIR / "dtcfg.eltdx.yaml"
COMMON_DIR = DOCKER_DIR.parents[1] / "demos" / "common"
COMPOSE = DOCKER_DIR.parents[1] / "compose.eltdx.yaml"

STOCK_BASEFILES = {
    "commodity": "/etc/wtpy/common/stk_comms.json",
    "contract": "/etc/wtpy/common/stocks.json",
    "holiday": "/etc/wtpy/common/holidays.json",
    "session": "/etc/wtpy/common/stk_sessions.json",
    "utf-8": True,
}


@pytest.fixture(scope="module")
def document():
    return yaml.safe_load(ELTDX.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def baseline():
    return yaml.safe_load(BASELINE.read_text(encoding="utf-8"))


def test_stock_basefiles_are_selected(document):
    assert document["basefiles"] == STOCK_BASEFILES


def test_every_stock_basefile_is_shipped_and_parses(document):
    for key, container_path in STOCK_BASEFILES.items():
        if key == "utf-8":
            continue
        relative = container_path.rsplit("/", 1)[-1]
        source = COMMON_DIR / relative
        assert source.is_file(), "%s is not shipped in demos/common" % relative
        json.loads(source.read_text(encoding="utf-8"))


def test_only_basefiles_differ_from_the_baseline(document, baseline):
    assert set(document) == set(baseline)
    for section in ("broadcaster", "shmcaster", "parsers", "statemonitor", "writer"):
        assert document[section] == baseline[section], section
    assert document["basefiles"] != baseline["basefiles"]


def test_writer_paths_stay_on_the_existing_named_volumes(document):
    assert document["writer"]["path"] == "/var/lib/wtpy/storage"
    assert document["shmcaster"]["path"].startswith("/var/lib/wtpy/run/")
    assert document["parsers"] == "/etc/wtpy/datakit/mdparsers.yaml"
    assert document["statemonitor"] == "/etc/wtpy/datakit/statemonitor.yaml"


def test_baseline_document_keeps_the_futures_basefiles(baseline):
    assert baseline["basefiles"] == {
        "commodity": "/etc/wtpy/common/commodities.json",
        "contract": "/etc/wtpy/common/contracts.json",
        "holiday": "/etc/wtpy/common/holidays.json",
        "session": "/etc/wtpy/common/sessions.json",
        "utf-8": True,
    }


def test_compose_selects_the_stock_document():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    environment = compose["services"]["datakit"]["environment"]
    assert environment["WTPY_DATAKIT_CONFIG"] == "/etc/wtpy/datakit/dtcfg.eltdx.yaml"
    assert environment["WTPY_DATAKIT_LOG_CONFIG"] == "/etc/wtpy/datakit/logcfgdt.yaml"
