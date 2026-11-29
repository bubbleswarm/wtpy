"""Checks that need a real Docker daemon (absent on this review host).

Skipped rather than dropped: each test documents the container-level assertion the
maintainers should run once a daemon exists. See docs/python-3.14-docker-review.md.
"""

from __future__ import annotations

import pytest

CONTAINER_REASON = (
    "requires a Docker daemon; no daemon is reachable on the review host. Run the "
    "documented command on a Linux host and turn this into an executed check."
)


@pytest.mark.skip(reason=CONTAINER_REASON)
def test_fresh_named_volumes_are_writable_by_uid_10001():
    """The self-check's state-directory probe must pass on a brand new volume.

    Recipe:
        docker volume create wtpy-monitor-data
        docker run --rm --user 10001:10001 -v wtpy-monitor-data:/var/lib/wtpy/monitor \
            wtpy:0.9.9.3-py314 /opt/wtpy/src/deploy/docker/verify_runtime.py
    Expected: state_directories reports every mount point writable. A volume created
    by an older image (root:root, no .keep) must fail loudly instead.
    """


@pytest.mark.skip(reason=CONTAINER_REASON)
def test_default_command_passes_inside_the_image():
    """docker compose run --rm --no-deps monitor must exit 0 with status ok."""


@pytest.mark.skip(reason=CONTAINER_REASON)
def test_healthcheck_reports_healthy_with_a_monitor_token_set():
    """WTPY_MONITOR_TOKEN needs pycryptodome installed in the image, not just pinned."""


@pytest.mark.skip(reason=CONTAINER_REASON)
def test_build_context_size_excludes_local_caches():
    """docker build --progress=plain must not transfer .pylibs*/.wheels/pip-* content."""
