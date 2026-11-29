"""Regressions for the two container blockers found on the ryzen acceptance run.

1. verify_runtime used to instantiate all four engines in one interpreter. The
   native WonderTrader logger registers a process-global spdlog logger named
   "root", so the second engine aborted the check with spdlog_ex. Each engine must
   run in its own child interpreter, and an abort/crash/timeout must be reported
   as a failure rather than mistaken for success.
2. compose nested ./demos/common:/etc/wtpy/common:ro inside the read-only
   ./deploy/docker/config:/etc/wtpy:ro bind mount. runc cannot create a nested
   mountpoint on a read-only parent, so datakit/cta never started. Mounts must be
   siblings and every mount target must be pre-created in the Dockerfile.
"""

from __future__ import annotations

import json
import subprocess as real_subprocess
import sys
import types
from pathlib import Path

import pytest

from _support import DOCKERFILE, REPO_ROOT, verify  # noqa: F401

yaml = pytest.importorskip("yaml")

COMPOSE = yaml.safe_load((REPO_ROOT / "compose.yaml").read_text(encoding="utf-8"))
PROBE_FACTORIES = {"WtEngine", "WtBtEngine", "WtDtEngine", "WtDtServo"}
PROBE_ORDER = ["live_engine", "backtest_engine", "datakit_engine", "data_servo"]


def destination(spec):
    parts = spec.split(":")
    assert len(parts) >= 2, spec
    return parts[1]


def service_destinations(service_name):
    return [destination(spec) for spec in COMPOSE["services"][service_name].get("volumes") or []]


def all_destinations():
    targets = set()
    for service in COMPOSE["services"].values():
        for spec in service.get("volumes") or []:
            targets.add(destination(spec))
    return targets


def fake_subprocess(record, result_payload=None, returncode=0, stderr="", timeout=False):
    def run(command, **kwargs):
        record.append({"command": list(command), "kwargs": kwargs})
        if timeout:
            raise real_subprocess.TimeoutExpired(command, kwargs.get("timeout", 0))
        if result_payload is not None:
            Path(command[-1]).write_text(json.dumps(result_payload), encoding="utf-8")
        return types.SimpleNamespace(returncode=returncode, stdout="", stderr=stderr)

    return types.SimpleNamespace(run=run, TimeoutExpired=real_subprocess.TimeoutExpired)


# --------------------------------------------------------------- engine probes


def test_each_engine_runs_in_its_own_child_interpreter(verify, monkeypatch):
    record = []
    monkeypatch.setattr(
        verify, "subprocess", fake_subprocess(record, {"status": "ok", "released": True})
    )
    results = verify.check_engines()
    assert set(results) == set(PROBE_ORDER)
    assert len(record) == len(PROBE_ORDER)
    names = []
    for item in record:
        command = item["command"]
        assert command[0] == sys.executable
        assert command[2] == verify.ENGINE_PROBE_FLAG
        names.append(command[3])
        assert json.loads(command[4])["factory"] in PROBE_FACTORIES
        assert item["kwargs"].get("timeout") == verify.ENGINE_PROBE_TIMEOUT
    assert names == PROBE_ORDER


def test_parent_process_never_instantiates_an_engine(verify, monkeypatch):
    """The original bug: the second in-process engine aborted with spdlog_ex."""

    def explode(*args, **kwargs):
        raise AssertionError("engine was instantiated in the parent interpreter")

    for name in PROBE_FACTORIES:
        monkeypatch.setattr(verify, name, explode)
    monkeypatch.setattr(
        verify, "subprocess", fake_subprocess([], {"status": "ok", "released": True})
    )
    verify.check_engines()


def test_child_native_abort_is_reported_as_a_failure(verify, monkeypatch):
    monkeypatch.setattr(
        verify,
        "subprocess",
        fake_subprocess([], returncode=-6, stderr="logger with name 'root' already exists"),
    )
    with pytest.raises(RuntimeError, match="signal 6"):
        verify.check_engines()


def test_child_nonzero_exit_is_reported_as_a_failure(verify, monkeypatch):
    monkeypatch.setattr(
        verify, "subprocess", fake_subprocess([], returncode=1, stderr="traceback")
    )
    with pytest.raises(RuntimeError, match="exit code 1"):
        verify.check_engines()


def test_child_timeout_is_reported_as_a_failure(verify, monkeypatch):
    monkeypatch.setattr(verify, "subprocess", fake_subprocess([], timeout=True))
    with pytest.raises(RuntimeError, match="timed out"):
        verify.check_engines()


def test_child_exit_without_success_payload_is_a_failure(verify, monkeypatch):
    monkeypatch.setattr(verify, "subprocess", fake_subprocess([], result_payload=None))
    with pytest.raises(RuntimeError, match="no success payload"):
        verify.check_engines()


def test_probe_specs_point_at_shipped_log_profiles(verify, monkeypatch):
    record = []
    monkeypatch.setattr(
        verify, "subprocess", fake_subprocess(record, {"status": "ok", "released": True})
    )
    verify.check_engines()
    specs = {item["command"][3]: json.loads(item["command"][4]) for item in record}
    assert specs["live_engine"]["kwargs"]["logCfg"] == "deploy/docker/config/cta/logcfg.yaml"
    assert specs["backtest_engine"]["kwargs"]["logCfg"] == "demos/cta_fut_bt/logcfgbt.yaml"
    for name in ("live_engine", "backtest_engine"):
        profile = specs[name]["kwargs"]["logCfg"]
        assert (REPO_ROOT / profile).is_file()


def test_entry_point_dispatches_probes_before_main():
    source = (REPO_ROOT / "deploy" / "docker" / "verify_runtime.py").read_text(encoding="utf-8")
    tail = source.split('if __name__ == "__main__":', 1)[1]
    assert "ENGINE_PROBE_FLAG" in tail
    assert "_engine_probe_main" in tail
    assert "main()" in tail


# ---------------------------------------------------------------- mount layout


def test_no_mount_is_nested_inside_another_mount():
    destinations = all_destinations()
    nested = []
    for path in destinations:
        for other in destinations:
            if other != path and other.startswith(path.rstrip("/") + "/"):
                nested.append((path, other))
    assert not nested, "nested mount targets cannot be created by runc: %s" % nested


def test_config_and_common_are_sibling_mounts():
    for service in ("datakit", "cta"):
        destinations = service_destinations(service)
        assert "/etc/wtpy/common" in destinations, service
        assert "/etc/wtpy" not in destinations, (
            "%s mounts the whole /etc/wtpy tree read-only, which makes "
            "/etc/wtpy/common a nested mountpoint" % service
        )


def test_every_mount_target_is_pre_created_in_the_dockerfile():
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    missing = [path for path in sorted(all_destinations()) if path not in dockerfile]
    assert not missing, "the image never creates these mount targets: %s" % missing


def test_configuration_directories_are_owned_by_the_runtime_uid():
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert "chown -R wtpy:wtpy /var/lib/wtpy /etc/wtpy /opt/wtpy" in dockerfile
    assert "USER 10001:10001" in dockerfile
