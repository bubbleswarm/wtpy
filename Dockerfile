# syntax=docker/dockerfile:1
#
# Base image is pinned by tag *and* by digest. The rolling tags
# python:3.14-slim-bookworm and python:3.14.10-slim-bookworm currently resolve to
# the same OCI image index (created 2026-11-24, PYTHON_VERSION=3.14.10, Debian
# bookworm-slim). Re-resolve and update both the tag and this digest together:
#   docker buildx imagetools inspect python:3.14-slim-bookworm
#   docker manifest inspect python:3.14-slim-bookworm
ARG BASE_IMAGE=python:3.14-slim-bookworm@sha256:e60ad028afdcdd14772a3d46decf0eaf616720f9102aeb4397a2045ff6718c3d

FROM ${BASE_IMAGE}

ARG WTPY_VERSION=0.9.9.3
ARG WTPY_REVISION=local

LABEL org.opencontainers.image.title="wtpy" \
      org.opencontainers.image.version="${WTPY_VERSION}" \
      org.opencontainers.image.revision="${WTPY_REVISION}"

# A truncated PyPI index page makes pip see zero candidates for that project
# (e.g. pydantic-core serves an ~8 MB index page) and fail with
# ResolutionImpossible, which is a transport fault, not a pin conflict.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DEFAULT_TIMEOUT=180 \
    PIP_RETRIES=10 \
    TZ=Asia/Shanghai

# Fail the build immediately if the base image stops shipping CPython 3.14.
RUN python -VV \
    && python -c "import sys; assert sys.version_info[:2] == (3, 14), sys.version"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 wtpy \
    && useradd --uid 10001 --gid 10001 --home-dir /opt/wtpy --no-create-home \
           --shell /usr/sbin/nologin wtpy

COPY deploy/docker/constraints.txt /tmp/wtpy-constraints.txt

# Build toolchain pinned to the versions used when deploy/docker/constraints.txt
# was generated, so a rebuild resolves the same production dependency set.
RUN python -m pip install --no-cache-dir --upgrade \
        --timeout 180 --retries 10 \
        pip==26.3 \
        setuptools==84.2.1 \
        wheel==0.48.0

WORKDIR /opt/wtpy/src
# The package tree is copied first so the expensive dependency install stays a
# cacheable layer; the full-context copy below adds deploy/, tests/abi and the
# remaining runtime inputs the self-check reads. The small overlap is
# intentional: the install layer must not be invalidated by deployment edits.
COPY setup.py README.md MANIFEST.in ./
COPY wtpy ./wtpy

# Every runtime production pin (direct and transitive) comes from
# deploy/docker/constraints.txt; the three build tools above are pinned
# separately and are not part of that runtime lock. No extra ad-hoc pin is
# allowed here. pip check fails the build on any conflict.
# --only-binary=:all: keeps the install wheel-only (the lock was resolved against
# cp314 manylinux/abi3 wheels and the image has no compiler). The explicit
# --timeout/--retries mirror PIP_DEFAULT_TIMEOUT/PIP_RETRIES, and one
# whole-install retry is layered on top: a full failure is then almost always a
# real resolution error, and it still fails the build.
RUN python -m pip install --no-cache-dir --no-build-isolation \
        --only-binary=:all: --timeout 180 --retries 10 \
        --constraint /tmp/wtpy-constraints.txt \
        . \
    || (echo "project install failed, retrying once" \
        && python -m pip install --no-cache-dir --no-build-isolation \
               --only-binary=:all: --timeout 180 --retries 10 \
               --constraint /tmp/wtpy-constraints.txt \
               .) \
    && python -m pip check \
    && rm -f /tmp/wtpy-constraints.txt

COPY . .

# Every writable state directory becomes a named volume at run time. Docker only
# copies the image directory's ownership into a *fresh* volume when that directory
# is non-empty, so each one gets a chowned .keep marker; verify_runtime.py probes
# both the marker and an actual write as uid 10001.
RUN mkdir -p \
        /var/lib/wtpy/storage \
        /var/lib/wtpy/run \
        /var/lib/wtpy/datakit \
        /var/lib/wtpy/cta \
        /var/lib/wtpy/monitor \
        /var/lib/wtpy/deploy \
        /etc/wtpy/common \
        /etc/wtpy/cta \
        /etc/wtpy/datakit \
        /opt/wtpy/strategy \
    && touch /var/lib/wtpy/storage/.keep \
    && touch /var/lib/wtpy/run/.keep \
    && touch /var/lib/wtpy/datakit/.keep \
    && touch /var/lib/wtpy/cta/.keep \
    && touch /var/lib/wtpy/monitor/.keep \
    && touch /var/lib/wtpy/deploy/.keep \
    && chown -R wtpy:wtpy /var/lib/wtpy /etc/wtpy /opt/wtpy

USER 10001:10001
ENTRYPOINT ["python"]
CMD ["/opt/wtpy/src/deploy/docker/verify_runtime.py"]
