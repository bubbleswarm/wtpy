"""Static contract for Dockerfile.eltdx and deploy/docker/constraints-eltdx.txt (T05).

T05 cannot build the image (T08 does that), so every promise the packaging makes is
checked as text here: hash-mode wheel install, no Rust toolchain, no eltdx extras,
the non-root runtime, the eltdx data root and a build-time native check.
"""

from __future__ import annotations

import re

import pytest

from eltdx_support import (
    CONSTRAINTS_ELTDX,
    DOCKERFILE_BASELINE,
    DOCKERFILE_ELTDX,
    ELTDX_COMMON,
    ELTDX_DOCUMENT,
    ELTDX_README,
    WHEEL_SHA256,
    load_eltdx_common,
)
from _support import is_ignored


@pytest.fixture(scope="module")
def text():
    return DOCKERFILE_ELTDX.read_text(encoding="utf-8")


def test_base_image_is_the_baseline_tag(text):
    match = re.search(r"^ARG BASE_IMAGE=(\S+)$", text, re.MULTILINE)
    assert match, "Dockerfile.eltdx declares no ARG BASE_IMAGE"
    assert match.group(1) == "wtpy:0.9.9.3-py314"
    assert re.search(r"^FROM \$\{BASE_IMAGE\}$", text, re.MULTILINE)


def test_eltdx_is_installed_wheel_only_with_required_hashes(text):
    assert "COPY deploy/docker/constraints-eltdx.txt /tmp/eltdx-requirements.txt" in text
    assert "--require-hashes" in text
    assert "--only-binary=:all:" in text
    assert "-r /tmp/eltdx-requirements.txt" in text
    assert "rm -f /tmp/eltdx-requirements.txt" in text
    assert "python -m pip check" in text


def test_no_rust_toolchain_or_optional_eltdx_extras(text):
    lowered = text.lower()
    for forbidden in ("maturin", "cargo", "rustup", "rustc"):
        assert forbidden not in lowered, "the image must stay binary-only"
    for extra in ("[http]", "[mcp]", "[dev]"):
        assert extra not in text, "optional eltdx extras must never be enabled"


def test_build_time_check_covers_version_native_extension_and_ldd(text):
    assert "'3.3.7'" in text
    assert "rglob('*.so')" in text
    assert "'ldd'" in text
    assert "'not found'" in text


def test_eltdx_data_root_uses_the_existing_storage_volume(text):
    # The F10 root is /var/lib/wtpy/storage/eltdx, a subdirectory of the baseline
    # market-data volume: no second volume, no second state directory, no second
    # ownership rule may be added here.
    assert "/var/lib/wtpy/eltdx" not in text
    assert "eltdx-data" not in text
    baseline = DOCKERFILE_BASELINE.read_text(encoding="utf-8")
    assert "/var/lib/wtpy/storage" in baseline
    assert "chown -R wtpy:wtpy /var/lib/wtpy /etc/wtpy /opt/wtpy" in baseline


def test_runtime_user_and_entrypoint_match_the_baseline(text):
    users = [line.strip() for line in text.splitlines() if line.startswith("USER ")]
    assert users[-1] == "USER 10001:10001"
    baseline = DOCKERFILE_BASELINE.read_text(encoding="utf-8")
    for directive in ('ENTRYPOINT ["python"]', 'CMD ["/opt/wtpy/src/deploy/docker/verify_runtime.py"]'):
        assert directive in text
        assert directive in baseline


def test_no_inbound_port_is_exposed(text):
    assert "EXPOSE" not in text
    assert "ports:" not in text


def test_eltdx_lock_pins_exactly_one_hashed_wheel():
    lines = [
        line
        for line in CONSTRAINTS_ELTDX.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    joined = " ".join(line.strip().rstrip("\\") for line in lines)
    hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", joined)
    requirements = [
        part
        for part in re.split(r"\s+", re.sub(r"--hash=sha256:[0-9a-f]{64}", "", joined))
        if part
    ]
    assert requirements == ["eltdx==3.3.7"], requirements
    assert hashes == [WHEEL_SHA256]


def test_lock_version_matches_the_frozen_pin():
    common = load_eltdx_common()
    assert common.ELTDX_VERSION_PIN == "3.3.7"
    assert "eltdx==" + common.ELTDX_VERSION_PIN in CONSTRAINTS_ELTDX.read_text(encoding="utf-8")
    assert common.ELTDX_COMMIT_PIN == "b6ed3ea30f4d4cb48535672f72102bae10429931"


def test_lock_and_document_reach_the_build_context_and_mount():
    assert not is_ignored("deploy/docker/constraints-eltdx.txt")
    assert ELTDX_DOCUMENT.parent.name == "datakit"
    assert ELTDX_DOCUMENT.is_file()
    assert "enabled: false" in ELTDX_DOCUMENT.read_text(encoding="utf-8")


def test_baseline_packaging_files_stay_untouched():
    assert "eltdx" not in DOCKERFILE_BASELINE.read_text(encoding="utf-8")
    assert "eltdx" not in (DOCKERFILE_BASELINE.parent / "compose.yaml").read_text(encoding="utf-8")
    assert (DOCKERFILE_BASELINE.parent / "deploy" / "docker" / "README.md").is_file()


def test_deployment_document_covers_the_operational_contract():
    document = ELTDX_README.read_text(encoding="utf-8")
    for phrase in ("Dockerfile.eltdx", "compose.eltdx.yaml", "enabled: false", "25", "T08"):
        assert phrase in document
