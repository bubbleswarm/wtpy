"""Static contract checks for the production Dockerfile.

These encode what the deployment documentation promises: a tag+digest pinned
CPython 3.14 base, the pinned build toolchain, a non-root runtime user, the
constraints file used only at build time, and the self-check as the default command.
"""

from __future__ import annotations

import re

import pytest

from _support import DOCKERFILE, VERIFY_RUNTIME, is_ignored


@pytest.fixture(scope="module")
def text():
    return DOCKERFILE.read_text(encoding="utf-8")


def test_base_image_is_pinned_by_tag_and_digest(text):
    match = re.search(r"^ARG BASE_IMAGE=(\S+)$", text, re.MULTILINE)
    assert match, "Dockerfile declares no ARG BASE_IMAGE"
    image = match.group(1)
    assert re.fullmatch(
        r"python:3\.14(?:\.\d+)?-slim-bookworm@sha256:[0-9a-f]{64}", image
    ), "base image must be python:3.14*-slim-bookworm pinned by a full digest, got %r" % image
    assert re.search(r"^FROM \$\{BASE_IMAGE\}$", text, re.MULTILINE)


def test_constraints_file_is_used_only_at_build_time(text):
    assert "COPY deploy/docker/constraints.txt /tmp/wtpy-constraints.txt" in text
    assert "--constraint /tmp/wtpy-constraints.txt" in text
    assert "rm -f /tmp/wtpy-constraints.txt" in text
    # The file must still exist in the build context: it ships for the runtime check.
    assert not is_ignored("deploy/docker/constraints.txt")


def test_build_toolchain_is_pinned_and_installed_before_the_project(text):
    assert len(re.findall(r"(?:pip|setuptools|wheel)==\d", text)) == 3
    install_index = text.index("--no-build-isolation")
    for pin in ("pip==", "setuptools==", "wheel=="):
        assert text.index(pin) < install_index, "%s is pinned after the project install" % pin


def test_project_install_carries_no_ad_hoc_pins(text):
    start = text.index("--no-build-isolation")
    end = text.index("COPY . .")
    block = text[start:end]
    assert "--constraint /tmp/wtpy-constraints.txt" in block
    assert not re.search(r"[A-Za-z0-9._-]+==\d", block), (
        "the project install must not add pins of its own: %r" % block
    )


def test_full_context_copy_happens_after_the_project_install(text):
    assert text.index("COPY . .") > text.index("--no-build-isolation")


def test_runtime_user_is_non_root_10001(text):
    assert "groupadd --gid 10001 wtpy" in text
    assert "useradd --uid 10001 --gid 10001" in text
    assert text.index("USER 10001:10001") > text.index("useradd")
    assert "USER root" not in text
    assert text.index("USER 10001:10001") < text.index('ENTRYPOINT ["python"]')


def test_self_check_is_the_default_command(text):
    assert 'ENTRYPOINT ["python"]' in text
    assert 'CMD ["/opt/wtpy/src/deploy/docker/verify_runtime.py"]' in text
    assert VERIFY_RUNTIME.is_file()


def test_self_check_and_entrypoint_scripts_ship_in_the_image(text):
    for relative in (
        "deploy/docker/verify_runtime.py",
        "deploy/docker/run_monitor.py",
        "deploy/docker/run_datakit.py",
        "deploy/docker/run_cta.py",
        "deploy/docker/constraints.txt",
        "tests/abi/abi_spec.py",
    ):
        assert not is_ignored(relative), "%s would be missing from the image" % relative


def test_apt_layer_is_minimal_and_cleaned(text):
    assert "--no-install-recommends" in text
    assert "rm -rf /var/lib/apt/lists/*" in text


def test_build_fails_fast_on_wrong_python(text):
    assert "assert sys.version_info[:2] == (3, 14)" in text


def test_image_metadata_matches_the_package_version(text):
    version = re.search(r"ARG WTPY_VERSION=(\S+)", text).group(1)
    package_version = re.search(
        r"VERSION = '([^']+)'", (DOCKERFILE.parent / "setup.py").read_text(encoding="utf-8")
    ).group(1)
    assert version == package_version


def test_no_remote_artifact_fetch_in_the_build(text):
    assert not re.search(r"^\s*ADD\s+https?://", text, re.MULTILINE)
    assert "curl " not in text and "wget " not in text


def test_healthcheck_is_owned_by_compose(text):
    assert "HEALTHCHECK" not in text, "healthcheck lives in compose.yaml; both would drift"

def test_build_tolerates_slow_or_truncated_index_pages():
    """pip defaults: 15 s socket timeout, 5 retries; the pydantic-core page is 8.26 MB."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    if "find-links" in text or "no-index" in text:
        return  # a wheelhouse install never touches a remote index
    timeout = re.search(r"PIP_DEFAULT_TIMEOUT=(\d+)", text) or re.search(r"--timeout[= ](\d+)", text)
    retries = re.search(r"PIP_RETRIES=(\d+)", text) or re.search(r"--retries[= ](\d+)", text)
    assert timeout and int(timeout.group(1)) >= 120, (
        "the image build resolves the whole closure from PyPI with pip default 15 s socket "
        "timeout. The pydantic-core simple index page is 8.26 MB; a truncated read leaves pip "
        "with zero candidates and it reports a bogus ResolutionImpossible for pydantic-core. "
        "Set ENV PIP_DEFAULT_TIMEOUT=180 (or pass --timeout 180)."
    )
    assert retries and int(retries.group(1)) >= 5, (
        "raise retries too: ENV PIP_RETRIES=10 (or --retries 10)."
    )

def test_project_install_is_wheel_only():
    """No compiler in the image: a source build here would fail the build outright."""
    text = DOCKERFILE.read_text(encoding="utf-8")
    start = text.index("--no-build-isolation")
    end = text.index("COPY . .")
    block = text[start:end]
    assert "--only-binary=:all:" in block, (
        "the closure was resolved against cp314 manylinux/abi3 wheels; install with "
        "--only-binary=:all: so a missing wheel fails here instead of trying to compile "
        "in an image that has no build toolchain."
    )
