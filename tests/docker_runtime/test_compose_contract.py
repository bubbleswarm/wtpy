"""Static contract checks for compose.yaml.

"Docker compose config" is run separately in the review; these tests pin the
properties that matter: loopback-only publication, a healthcheck that hits a route
the monitor actually serves, non-root hardening, bind mounts that exist on the host,
and named volumes covering every writable state directory.

Compose values may be written as an environment default, so the tests compare the
documented default (the part after ":-") against the Dockerfile.
"""

from __future__ import annotations

import re

import pytest

from _support import COMMON_DIR, COMPOSE_FILE, CONFIG_DIR, DOCKERFILE, REPO_ROOT, STRATEGY_DIR

yaml = pytest.importorskip("yaml")

COMPOSE = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]
TRADING = ("datakit", "cta")
DEFAULT_RE = re.compile(r"^\$\{[A-Za-z_][A-Za-z0-9_]*:-(.*)\}$", re.DOTALL)


def documented_default(value):
    """Return the fallback of an "env var with default" expression."""
    if not isinstance(value, str):
        return value
    match = DEFAULT_RE.match(value.strip())
    return match.group(1) if match else value


def volume_specs(service):
    return list(SERVICES[service].get("volumes") or [])


def named_volume_targets(service):
    targets = {}
    for spec in volume_specs(service):
        parts = spec.split(":")
        if len(parts) < 2:
            continue
        source, target = parts[0], parts[1]
        if not source.startswith(".") and not source.startswith("/") and not source.startswith("~"):
            targets[target] = source
    return targets


def bind_mounts(service):
    """Map container target -> host source for every bind mount of a service."""
    bindings = {}
    for spec in volume_specs(service):
        parts = spec.split(":")
        if len(parts) >= 2 and parts[0].startswith("."):
            bindings[parts[1]] = parts[0]
    return bindings


def resolve_container_path(service, container_path):
    """Map a container path through the longest matching bind mount."""
    bindings = bind_mounts(service)
    matches = [
        target for target in bindings
        if container_path == target or container_path.startswith(target + "/")
    ]
    if not matches:
        return None
    target = max(matches, key=len)
    source = (REPO_ROOT / bindings[target]).resolve()
    return source / container_path[len(target) :].lstrip("/")


def test_monitor_is_the_only_default_service():
    assert "profiles" not in SERVICES["monitor"]
    for name in TRADING:
        assert SERVICES[name]["profiles"] == ["trading"]
    assert set(SERVICES) == {"monitor", "datakit", "cta"}


def test_ports_are_published_on_loopback_only():
    for name, service in SERVICES.items():
        for port in service.get("ports") or []:
            assert port.startswith("127.0.0.1:"), "%s publishes %r beyond loopback" % (name, port)


def test_healthcheck_hits_the_route_the_monitor_serves():
    healthcheck = SERVICES["monitor"]["healthcheck"]
    test = healthcheck["test"]
    assert test[0] == "CMD"
    command = test[-1]
    assert "hasbt" in command
    assert "127.0.0.1:8080" in command
    assert SERVICES["monitor"]["environment"]["WTPY_MONITOR_PORT"] == "8080"
    source = (REPO_ROOT / "wtpy" / "monitor" / "WtMonSvr.py").read_text(encoding="utf-8", errors="replace")
    assert '@app.get("/hasbt")' in source


def test_services_run_unprivileged_and_hardened():
    for name, service in SERVICES.items():
        assert service["user"] == "10001:10001", name
        assert service["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in service["security_opt"], name
        assert service["init"] is True, name
        assert documented_default(service["image"]).startswith("wtpy:"), name


def test_restart_policies():
    assert SERVICES["monitor"]["restart"] == "unless-stopped"
    assert SERVICES["datakit"]["restart"] == "unless-stopped"
    assert SERVICES["cta"]["restart"] == "no"


def test_bind_mount_sources_exist():
    for service in ("datakit", "cta"):
        for target, source in bind_mounts(service).items():
            assert (REPO_ROOT / source).resolve().is_dir(), (
                "bind source %s for %s does not exist" % (source, target)
            )


def test_mounted_configuration_files_exist():
    for service in TRADING:
        for key, value in SERVICES[service]["environment"].items():
            if not isinstance(value, str):
                continue
            if not (value.startswith("/etc/wtpy/") or value.startswith("/opt/wtpy/")):
                continue
            host = resolve_container_path(service, value)
            assert host is not None, "%s mounts nothing for %s=%s" % (service, key, value)
            assert host.exists(), "%s expects %s=%s but %s is missing" % (service, key, value, host)
            if host.is_dir():
                assert value.rstrip("/").endswith(("/common", "/strategy")), (
                    "%s=%s resolves to a directory where a file is expected" % (key, value)
                )
            else:
                assert host.is_file(), "%s=%s is not a regular file" % (key, value)


def test_common_basefiles_are_mounted_for_trading_services():
    for service in TRADING:
        bindings = bind_mounts(service)
        assert "/etc/wtpy/common" in bindings, service
        assert (REPO_ROOT / bindings["/etc/wtpy/common"]).resolve() == COMMON_DIR.resolve()
    for required in ("commodities.json", "contracts.json", "holidays.json", "sessions.json"):
        assert (COMMON_DIR / required).is_file(), "demos/common lacks %s" % required


def test_strategy_directory_is_mounted_read_only():
    bindings = bind_mounts("cta")
    assert "/opt/wtpy/strategy" in bindings, "cta does not mount a strategy directory"
    assert (REPO_ROOT / bindings["/opt/wtpy/strategy"]).resolve() == STRATEGY_DIR.resolve()
    assert any("strategy" in spec and spec.endswith(":ro") for spec in SERVICES["cta"]["volumes"])


def test_every_declared_named_volume_is_used_and_declared():
    declared = set(COMPOSE["volumes"])
    used = set()
    for service in SERVICES:
        used.update(named_volume_targets(service).values())
    assert used == declared, "declared %s, used %s" % (sorted(declared), sorted(used))


def test_writable_state_directories_are_volume_backed():
    expectations = {
        "monitor": ["/var/lib/wtpy/monitor", "/var/lib/wtpy/deploy"],
        "datakit": ["/var/lib/wtpy/datakit", "/var/lib/wtpy/run", "/var/lib/wtpy/storage"],
        "cta": ["/var/lib/wtpy/cta", "/var/lib/wtpy/run", "/var/lib/wtpy/storage"],
    }
    for service, paths in expectations.items():
        targets = set(named_volume_targets(service))
        for path in paths:
            assert path in targets, "%s writes %s without a volume" % (service, path)


def test_shared_runtime_state_is_shared_between_trading_services():
    datakit = named_volume_targets("datakit")
    cta = named_volume_targets("cta")
    for target in ("/var/lib/wtpy/run", "/var/lib/wtpy/storage"):
        assert datakit[target] == cta[target], "%s is not shared" % target


def test_working_directories_are_volume_backed():
    for service in ("monitor", "datakit", "cta"):
        working_dir = SERVICES[service]["working_dir"]
        targets = set(named_volume_targets(service))
        assert any(working_dir == target or working_dir.startswith(target + "/") for target in targets), (
            "%s runs in %s, which is not backed by a volume" % (service, working_dir)
        )


def test_compose_base_image_matches_the_dockerfile():
    compose_value = documented_default(SERVICES["monitor"]["build"]["args"]["BASE_IMAGE"])
    dockerfile_value = re.search(
        r"^ARG BASE_IMAGE=(\S+)$", DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE
    ).group(1)
    assert compose_value == dockerfile_value


def test_image_tag_tracks_version_and_interpreter():
    image = documented_default(SERVICES["monitor"]["image"])
    version = documented_default(SERVICES["monitor"]["build"]["args"]["WTPY_VERSION"])
    assert re.fullmatch(r"wtpy:%s-py314" % re.escape(version), image), image


def test_generated_directory_stays_inside_the_container_volume():
    generated = SERVICES["cta"]["environment"]["WTPY_CTA_GENERATED_DIR"]
    assert generated.startswith("/var/lib/wtpy/cta/")
