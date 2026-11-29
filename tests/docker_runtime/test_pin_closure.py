"""Does constraints.txt equal the real dependency closure of setup.py?

verify_runtime.check_dependencies() fails the image self-check for any pin that pip
never installs. Rebuilding that closure offline needs distribution metadata, which
comes from two sources:

  * the local wheel cache (.wheels/) for 44 wheels,
  * tests/docker_runtime/data/pypi_metadata.json for the few pins whose wheels are not
    cached (moocore, cffi, pycparser, platformdirs, packaging, pip). That file is a
    verbatim snapshot of the public PyPI JSON API with provenance.

History worth keeping: a first pass that only used .wheels/ reported cffi, pycparser
and platformdirs as spurious pins, because moocore's wheel was missing and its
requires_dist (cffi, numpy, platformdirs) was therefore invisible. The external
metadata resolves that chain and constraints.txt matches the closure exactly:
33 runtime pins plus the packaging build pin.

Skipped when the (untracked) .wheels/ cache is absent.
"""

from __future__ import annotations

import importlib.util
import json
import types
from pathlib import Path

import pytest

from _support import CONSTRAINTS, REPO_ROOT, WHEELS_DIR

EXTERNAL_METADATA = Path(__file__).with_name("data") / "pypi_metadata.json"

pytestmark = pytest.mark.skipif(
    not any(WHEELS_DIR.glob("*.whl")),
    reason="no local wheel cache (.wheels/) to resolve the dependency closure offline",
)


def load_audit():
    path = Path(__file__).with_name("audit_pin_closure.py")
    spec = importlib.util.spec_from_file_location("wtpy_pin_closure_audit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def audit():
    return load_audit()


@pytest.fixture(scope="module")
def result(audit):
    args = types.SimpleNamespace(
        wheels=str(WHEELS_DIR),
        constraints=str(CONSTRAINTS),
        external_metadata=str(EXTERNAL_METADATA),
        python_full_version="3.14.10",
    )
    return args, audit.evaluate(args)


def test_closure_equals_constraints(result):
    _args, result = result
    assert result["problems"] == [], "\n".join(result["problems"])
    assert result["spurious"] == []
    assert result["unpinned"] == []


def test_every_constraint_pin_is_reachable_from_the_declared_roots(result):
    _args, result = result
    unreachable = sorted(set(result["constraints"]) - set(result["resolved"]))
    assert not unreachable, (
        "these constraints are not reachable from setup.py install_requires plus the "
        "Dockerfile build toolchain, so nothing would install them: %s" % unreachable
    )


def test_the_contested_chain_is_moocore_to_cffi_and_platformdirs(result):
    _args, result = result
    required_by = result["required_by"]
    assert required_by.get("cffi") == "moocore"
    assert required_by.get("platformdirs") == "moocore"
    assert required_by.get("pycparser") == "cffi"
    assert required_by.get("packaging") == "wheel"


def test_external_metadata_versions_agree_with_constraints(result):
    _args, result = result
    for name, entry in result["external"].items():
        if name in result["constraints"]:
            assert entry["version"] == result["constraints"][name], (
                "%s: external metadata says %s, constraints.txt pins %s"
                % (name, entry["version"], result["constraints"][name])
            )


def test_external_metadata_records_its_provenance():
    data = json.loads(EXTERNAL_METADATA.read_text(encoding="utf-8"))
    provenance = data["provenance"]
    assert provenance["source"].startswith("https://pypi.org/")
    assert provenance["retrieved"]
    for name, entry in data["packages"].items():
        assert entry["version"], name
        assert isinstance(entry["requires_dist"], list), name


def test_evidence_report_lists_every_cached_wheel(result, audit, tmp_path):
    args, result = result
    args.evidence = str(tmp_path / "evidence.md")
    text = audit.render_evidence(result, args)
    for name in sorted(result["wheels"]):
        for entry in result["wheels"][name]:
            assert entry["filename"] in text, "%s missing from the evidence report" % entry["filename"]
    assert "moocore" in text and "pypi-json" in text
