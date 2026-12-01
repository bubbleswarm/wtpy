"""Static contract for compose.eltdx.yaml (T05).

The eltdx stack must reuse the baseline named volumes, publish no port, keep the
same hardening and give datakit enough time to release the parser.
"""

from __future__ import annotations

import pytest
import yaml

from eltdx_support import COMPOSE_BASELINE, COMPOSE_ELTDX


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE_ELTDX.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def datakit(compose):
    return compose["services"]["datakit"]


def test_project_name_reuses_the_baseline_named_volumes(compose):
    assert compose["name"] == "wtpy"
    assert set(compose["volumes"]) == {"datakit-data", "runtime-data", "market-data"}


def test_only_datakit_is_declared(compose):
    assert set(compose["services"]) == {"datakit"}


def test_build_targets_the_eltdx_dockerfile(datakit):
    build = datakit["build"]
    assert build["context"] == "."
    assert build["dockerfile"] == "Dockerfile.eltdx"
    assert build["args"]["BASE_IMAGE"] == "${WTPY_ELTDX_BASE_IMAGE:-wtpy:0.9.9.3-py314}"
    assert "wtpy-eltdx:" in datakit["image"]


def test_hardening_matches_the_baseline(datakit):
    assert datakit["user"] == "10001:10001"
    assert datakit["init"] is True
    assert datakit["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in datakit["security_opt"]


def test_no_inbound_port_is_published(datakit):
    assert "ports" not in datakit
    baseline = yaml.safe_load(COMPOSE_BASELINE.read_text(encoding="utf-8"))
    baseline_datakit = baseline["services"]["datakit"]
    assert "ports" not in baseline_datakit


def test_stop_budget_is_25_seconds(datakit):
    assert datakit["stop_grace_period"] == "25s"


def test_eltdx_environment_points_at_the_mounted_document(datakit):
    environment = datakit["environment"]
    assert environment["WTPY_ELTDX_CONFIG"] == "/etc/wtpy/datakit/eltdx.yaml"
    assert environment["WTPY_ELTDX_DATA_ROOT"] == "/var/lib/wtpy/storage/eltdx"
    assert environment["WTPY_DATAKIT_CONFIG"] == "/etc/wtpy/datakit/dtcfg.eltdx.yaml"


def test_datakit_volume_layout(datakit):
    volumes = datakit["volumes"]
    assert "./deploy/docker/config/datakit:/etc/wtpy/datakit:ro" in volumes
    assert "market-data:/var/lib/wtpy/storage" in volumes
    assert "./demos/common:/etc/wtpy/common:ro" in volumes
    assert not any("eltdx" in entry for entry in volumes), volumes
    for entry in volumes:
        if not entry.startswith("."):
            continue
        target = entry.split(":")[1]
        assert target != "/var/lib/wtpy/storage", "market-data stays a named volume"


def test_bind_mounts_are_siblings_not_nested(datakit):
    targets = sorted(
        entry.split(":")[1] for entry in datakit["volumes"] if entry.startswith(".")
    )
    for outer in targets:
        for inner in targets:
            if outer is inner:
                continue
            assert not inner.startswith(outer.rstrip("/") + "/"), (
                "%s would be mounted inside %s" % (inner, outer)
            )


def test_datakit_runs_the_launcher(datakit):
    assert datakit["command"] == ["/opt/wtpy/src/deploy/docker/run_datakit.py"]
    assert datakit["working_dir"] == "/var/lib/wtpy/datakit"
