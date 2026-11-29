"""Build-context hygiene: what the daemon would actually send to the builder.

The image runs COPY . . for the self-check, so every local virtual environment and
dependency cache in the checkout becomes image content unless .dockerignore names
it. The review host currently has .venv, .venv-tqsdk314, .pylibs*, .wheels and pip
scratch directories at the repository root.
"""

from __future__ import annotations

import pytest

from _support import NATIVE_ROOT, REPO_ROOT, dockerignore_patterns, is_ignored

VIRTUAL_ENVS = (".venv", ".venv-tqsdk314")
LOCAL_ARTEFACTS = (
    ".pylibs",
    ".pylibs_build",
    ".pylibs_pd2",
    ".wheels",
    ".pytest_cache",
    "pytest-of-Ada",
    ".tmp314",
    ".tmp_dist",
    "pip-ephem-wheel-cache-eavkl6q2",
    "pip-metadata-00fzdw1y",
    "pip-unpack-2ow8pjua",
    "tmpcavlx32x",
    "sa4probe_m1rgzwwg",
)


def test_dockerignore_exists_and_has_patterns():
    assert dockerignore_patterns(), ".dockerignore must exist and list patterns"


@pytest.mark.parametrize("name", VIRTUAL_ENVS)
def test_no_virtual_env_enters_the_build_context(name):
    if not (REPO_ROOT / name).exists():
        pytest.skip("%s is not present in this checkout" % name)
    assert is_ignored(name), (
        "%s is not excluded by .dockerignore, so COPY . . would push a Windows "
        "virtual environment into the image" % name
    )


def test_no_local_cache_or_scratch_directory_enters_the_build_context():
    present = [name for name in LOCAL_ARTEFACTS if (REPO_ROOT / name).exists()]
    leaked = [name for name in present if not is_ignored(name)]
    assert not leaked, (
        "COPY . . would copy local build/review artefacts into the image: %s. Generic "
        "patterns (.pylibs*/, .wheels/, pip-*/, tmp*/, .tmp*/, pytest-of-*/) fix all of "
        "them at once." % leaked
    )


def test_required_build_inputs_survive_dockerignore():
    required = [
        "setup.py",
        "MANIFEST.in",
        "README.md",
        "LICENSE",
        "wtpy/__init__.py",
        "wtpy/wrapper/linux/libWtPorter.so",
        "wtpy/monitor/static/console/index.html",
        "wtpy/monitor/static/mobile/index.html",
        "deploy/docker/constraints.txt",
        "deploy/docker/verify_runtime.py",
        "deploy/docker/run_monitor.py",
        "deploy/docker/config/cta/config.yaml",
        "deploy/docker/strategy/README.md",
        "demos/common/commodities.json",
        "tests/abi/abi_spec.py",
    ]
    for relative in required:
        assert (REPO_ROOT / relative).exists(), "%s does not exist in the checkout" % relative
        assert not is_ignored(relative), "%s would be missing from the build context" % relative


def test_non_linux_wrappers_are_excluded():
    assert is_ignored("wtpy/wrapper/x64/WtPorter.dll")
    assert is_ignored("wtpy/wrapper/x86/WtPorter.dll")


def test_vcs_and_secret_material_is_excluded():
    assert is_ignored(".git/config")
    assert is_ignored(".env")
    assert is_ignored("data.db")


def test_linux_native_libraries_are_not_excluded():
    for library in sorted(NATIVE_ROOT.glob("*.so")):
        relative = library.relative_to(REPO_ROOT).as_posix()
        assert not is_ignored(relative), "%s would be missing from the image" % relative
