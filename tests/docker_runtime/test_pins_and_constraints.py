"""Pin consistency: setup.py <-> requirements.txt <-> deploy/docker/constraints.txt.

deploy/docker/README.md and the constraints.txt header state how many pins exist and
how many of them are direct; verify_runtime.py re-verifies each pin against the
installed distributions. These tests keep the three declarations in lockstep and
cover the static half of the claim (test_pin_closure.py covers resolution).
"""

from __future__ import annotations

import re

import pytest

from _support import (
    CONSTRAINTS,
    DOCKERFILE,
    REQUIREMENTS,
    SETUP_PY,
    constraint_header_claims,
    documented_pin_counts,
    read_pins,
    read_setup_pins,
    verify,  # noqa: F401  (fixture)
)


@pytest.fixture(scope="module")
def setup_pins():
    return read_setup_pins()


@pytest.fixture(scope="module")
def requirement_pins():
    return read_pins(REQUIREMENTS.read_text(encoding="utf-8"), source="requirements.txt")


@pytest.fixture(scope="module")
def constraint_pins():
    return read_pins(CONSTRAINTS.read_text(encoding="utf-8"), source="constraints.txt")


def test_requirements_txt_mirrors_setup_py(setup_pins, requirement_pins):
    assert requirement_pins == setup_pins


def test_every_direct_pin_is_mirrored_by_constraints(setup_pins, constraint_pins):
    missing = sorted(set(setup_pins) - set(constraint_pins))
    assert not missing, "constraints.txt does not pin direct dependencies: %s" % missing
    mismatched = {
        name: (version, constraint_pins[name])
        for name, version in setup_pins.items()
        if constraint_pins[name] != version
    }
    assert not mismatched, "constraints.txt disagrees with setup.py: %s" % mismatched


def test_documented_pin_counts_match_constraints(constraint_pins):
    counts = documented_pin_counts()
    assert counts, "deploy/docker/README.md no longer states a pin count"
    wrong = [value for value in counts if value != len(constraint_pins)]
    assert not wrong, (
        "README states %s pins but constraints.txt has %d" % (wrong, len(constraint_pins))
    )


def test_constraints_header_matches_setup_py(setup_pins, constraint_pins):
    claims = constraint_header_claims()
    assert claims["rows"] is not None, "constraints.txt header no longer states a row count"
    assert claims["rows"] + 1 == len(constraint_pins), (
        "constraints header claims %d rows below + 1 build row, file has %d pins"
        % (claims["rows"], len(constraint_pins))
    )
    if claims["direct"] is not None:
        assert claims["direct"] == len(setup_pins), (
            "constraints header claims %d direct pins, setup.py declares %d"
            % (claims["direct"], len(setup_pins))
        )


def test_build_tool_pins_agree_between_dockerfile_and_selfcheck(verify):
    declared = dict(
        re.findall(r"(pip|setuptools|wheel)==([0-9][0-9A-Za-z.]*)", DOCKERFILE.read_text(encoding="utf-8"))
    )
    assert declared, "Dockerfile declares no build toolchain pins"
    assert declared == verify.BUILD_TOOL_PINS, (
        "Dockerfile build tool pins %s != verify_runtime BUILD_TOOL_PINS %s"
        % (declared, verify.BUILD_TOOL_PINS)
    )


def test_python_floor_agrees_everywhere(verify):
    assert verify.PYTHON_REQUIRED == (3, 14)
    assert "REQUIRES_PYTHON = '>=3.14'" in SETUP_PY.read_text(encoding="utf-8")
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert "sys.version_info[:2] == (3, 14)" in dockerfile
    assert "python:3.14-slim-bookworm" in dockerfile


def test_constraints_file_is_lf_terminated(constraint_pins):
    text = CONSTRAINTS.read_text(encoding="utf-8")
    assert "\r" not in text, "constraints.txt must be LF-only for the Linux build"
    assert text.endswith("\n"), "constraints.txt must end with a newline"
    for name, version in constraint_pins.items():
        assert version[0].isdigit(), "%s has a non-version pin %r" % (name, version)


def test_constraints_parser_ignores_comments(verify, tmp_path):
    """A commented constraints file must still parse (the file has a long header)."""
    sample = tmp_path / "constraints.txt"
    sample.write_text(
        "# Production pins for the Linux image.\n"
        "# 34 rows below are the runtime closure of the 14 direct pins.\n"
        "\n"
        "numpy==2.5.5  # direct dependency\n"
        "packaging==26.4\n",
        encoding="utf-8",
    )
    original = verify.CONSTRAINTS_CANDIDATES
    verify.CONSTRAINTS_CANDIDATES = (sample,)
    try:
        selected, parsed = verify._read_constraint_pins()
    finally:
        verify.CONSTRAINTS_CANDIDATES = original
    assert selected == sample
    assert parsed == {"numpy": "2.5.5", "packaging": "26.4"}


def test_constraints_parser_rejects_loose_requirements(verify, tmp_path):
    sample = tmp_path / "constraints.txt"
    sample.write_text("numpy>=2.5\n", encoding="utf-8")
    original = verify.CONSTRAINTS_CANDIDATES
    verify.CONSTRAINTS_CANDIDATES = (sample,)
    try:
        with pytest.raises(RuntimeError):
            verify._read_constraint_pins()
    finally:
        verify.CONSTRAINTS_CANDIDATES = original


def test_self_check_verifies_every_pin(verify, constraint_pins, setup_pins):
    """check_dependencies must compare every constraints row and every metadata pin."""
    versions = dict(constraint_pins)
    versions.update(setup_pins)
    fake_importlib = type(
        "FakeImportlib",
        (),
        {
            "metadata": type(
                "FakeMetadata",
                (),
                {
                    "version": staticmethod(lambda name: versions[name]),
                    "requires": staticmethod(
                        lambda name: ["%s==%s" % (key, value) for key, value in setup_pins.items()]
                        + ["colorama==0.4.6; sys_platform == 'win32'"]
                    ),
                },
            )(),
        },
    )()
    verify.importlib = fake_importlib
    verify._installed_version = lambda name: versions.get(name)
    verify.subprocess = type(
        "FakeSubprocess",
        (),
        {
            "run": staticmethod(
                lambda *args, **kwargs: type(
                    "Completed",
                    (),
                    {"returncode": 0, "stdout": "No broken requirements found.", "stderr": ""},
                )()
            )
        },
    )()
    report = verify.check_dependencies()
    assert report["constraints_pins_verified"] == len(constraint_pins)
    assert report["wtpy_metadata_pins_verified"] == len(setup_pins)
    assert report["pip_check"] == "ok"

def read_test_pins():
    """requirements-test.txt entries may carry an environment marker."""
    from _support import REQUIREMENTS_TEST, canonical

    pins = {}
    for raw in REQUIREMENTS_TEST.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^([A-Za-z0-9._-]+)==([^\s,;]+)(?:\s*;.*)?$", line)
        assert match is not None, "requirements-test.txt has an unexpected entry: %r" % raw
        pins[canonical(match.group(1))] = match.group(2)
    return pins


def test_test_tooling_does_not_leak_into_the_production_lock(constraint_pins, setup_pins):
    """requirements-test.txt pins stay out of the image lock (packaging is the exception)."""
    test_pins = read_test_pins()
    assert test_pins, "requirements-test.txt is empty"
    overlap = sorted(set(test_pins) & (set(constraint_pins) | set(setup_pins)))
    assert set(overlap) <= {"packaging"}, (
        "test-only tooling leaked into the production lock: %s" % overlap
    )
    for name, version in test_pins.items():
        if name == "packaging":
            assert constraint_pins.get("packaging") == version, (
                "packaging is pinned twice with different versions"
            )

def test_installed_wtpy_metadata_matches_setup_py(setup_pins):
    """Local runs read installed metadata, which must show every direct pin."""
    import importlib.metadata as metadata

    from _support import canonical

    try:
        requires = metadata.requires("wtpy") or []
    except metadata.PackageNotFoundError:
        pytest.skip("wtpy is not installed in this interpreter")
    installed = {}
    for raw in requires:
        body = raw.split(";", 1)[0].strip()
        match = re.match(r"^([A-Za-z0-9._-]+)==([^\s,;]+)$", body)
        if match:
            installed[canonical(match.group(1))] = match.group(2)
    missing = sorted(set(setup_pins) - set(installed))
    assert not missing, (
        "the installed wtpy metadata declares %d direct pins while setup.py declares %d; "
        "the image self-check verifies exactly this metadata, so a stale local install "
        "would report %d verified pins. Missing: %s. Refresh egg-info before quoting a "
        "local self-check report."
        % (len(installed), len(setup_pins), len(installed), missing)
    )

def test_repo_egg_info_metadata_matches_setup_py(setup_pins):
    """The repo-root build artifact can shadow site-packages for importlib.metadata."""
    from _support import REPO_ROOT, canonical

    requires_file = REPO_ROOT / "wtpy.egg-info" / "requires.txt"
    if not requires_file.is_file():
        pytest.skip("no wtpy.egg-info build artifact in this checkout")
    pins = {}
    for raw in requires_file.read_text(encoding="utf-8").splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line or line.startswith("["):
            continue
        match = re.match(r"^([A-Za-z0-9._-]+)==([^\s,;]+)$", line)
        if match:
            pins[canonical(match.group(1))] = match.group(2)
    missing = sorted(set(setup_pins) - set(pins))
    assert not missing, (
        "wtpy.egg-info/requires.txt is stale (declares %d pins); pytest puts the repo "
        "root first on sys.path, so importlib.metadata resolves this artifact instead of "
        "site-packages. Regenerate it (python setup.py -q egg_info). Missing: %s"
        % (len(pins), missing)
    )
