"""Shared helpers and fixtures for the offline docker-runtime review suite.

Imported explicitly by the test modules instead of relying on conftest.py, because the
checkout already has conftest.py files in sibling test directories and a bare
"import conftest" would be ambiguous.

Everything here is static or stub-driven: no Linux .so is loaded, no container runtime
is called and the real wtpy package is never imported.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = REPO_ROOT / "Dockerfile"
COMPOSE_FILE = REPO_ROOT / "compose.yaml"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
README = REPO_ROOT / "deploy" / "docker" / "README.md"
ENV_EXAMPLE = REPO_ROOT / "deploy" / "docker" / "env.example"
CONSTRAINTS = REPO_ROOT / "deploy" / "docker" / "constraints.txt"
REQUIREMENTS = REPO_ROOT / "requirements.txt"
REQUIREMENTS_TEST = REPO_ROOT / "requirements-test.txt"
SETUP_PY = REPO_ROOT / "setup.py"
VERIFY_RUNTIME = REPO_ROOT / "deploy" / "docker" / "verify_runtime.py"
WHEELS_DIR = REPO_ROOT / ".wheels"
NATIVE_ROOT = REPO_ROOT / "wtpy" / "wrapper" / "linux"
CONFIG_DIR = REPO_ROOT / "deploy" / "docker" / "config"
STRATEGY_DIR = REPO_ROOT / "deploy" / "docker" / "strategy"
COMMON_DIR = REPO_ROOT / "demos" / "common"
METADATA_FIXTURE = REPO_ROOT / "tests" / "docker_runtime" / "data" / "pypi_metadata.json"

PIN_RE = re.compile(r"^([A-Za-z0-9._-]+)==([^\s,;]+)$")

#: Sonames the Debian bookworm-slim runtime provides. Everything a shipped .so
#: declares must be in this set or the documented legacy USTP pair.
BASE_IMAGE_SONAMES = frozenset(
    {
        "libc.so.6",
        "libm.so.6",
        "libdl.so.2",
        "libpthread.so.0",
        "librt.so.1",
        "libgcc_s.so.1",
        "libstdc++.so.6",
        "ld-linux-x86-64.so.2",
    }
)


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def load_python_file(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_pins(text, *, source):
    """Parse exact 'name==version' entries, rejecting looser requirement forms."""
    pins = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        match = PIN_RE.match(line)
        assert match is not None, "%s has a non-exact requirement: %r" % (source, raw)
        name = canonical(match.group(1))
        assert name not in pins, "%s pins %s twice" % (source, name)
        pins[name] = match.group(2)
    return pins


def read_setup_pins(setup_py=SETUP_PY):
    """Extract setup(install_requires=[...]) without importing setup.py."""
    import ast

    tree = ast.parse(Path(setup_py).read_text(encoding="utf-8"))
    literals = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                literals[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                continue
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg != "install_requires":
                continue
            if isinstance(keyword.value, ast.Name):
                entries = literals[keyword.value.id]
            else:
                entries = ast.literal_eval(keyword.value)
            return read_pins("\n".join(str(entry) for entry in entries), source="setup.py")
    raise AssertionError("setup.py declares no install_requires")


def documented_pin_counts():
    """Every 'N 个...锁包' count stated in the docker README."""
    text = README.read_text(encoding="utf-8")
    return [int(value) for value in re.findall(r"(\d+)\s*个(?:直接/传递)?锁包", text)]


def constraint_header_claims():
    """Rows/direct-pin counts stated in the constraints.txt header comment."""
    text = CONSTRAINTS.read_text(encoding="utf-8")
    header = "\n".join(line for line in text.splitlines() if line.startswith("#"))
    rows = re.search(r"(\d+)\s+rows below", header)
    direct = re.search(r"(\d+)\s+direct pins", header)
    return {
        "header": header,
        "rows": int(rows.group(1)) if rows else None,
        "direct": int(direct.group(1)) if direct else None,
    }


def dockerignore_patterns():
    patterns = []
    for line in DOCKERIGNORE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(line)
    return patterns


def is_ignored(relative_path):
    """Approximate Docker's .dockerignore matching for a repo-relative posix path."""
    relative_path = relative_path.replace("\\", "/")
    while relative_path.startswith("./"):
        relative_path = relative_path[2:]
    segments = relative_path.split("/")
    for pattern in dockerignore_patterns():
        if pattern.startswith("!"):
            continue
        candidate = pattern.rstrip("/")
        if "/" in candidate:
            if fnmatch.fnmatch(relative_path, candidate):
                return True
            if relative_path.startswith(candidate + "/"):
                return True
        elif any(fnmatch.fnmatch(segment, candidate) for segment in segments):
            return True
    return False


def _stub(name, **attributes):
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    return module


@pytest.fixture()
def verify(monkeypatch):
    """exec deploy/docker/verify_runtime.py with numpy/pandas/wtpy stubbed out.

    The production module imports numpy, pandas and the compiled porters at import
    time, none of which can load on Windows; the stub keeps the pure-Python checks
    executable on the review host with PACKAGE_DIR aimed at the checkout.
    """
    stubs = {
        "numpy": _stub("numpy", __version__="2.5.5"),
        "pandas": _stub("pandas", __version__="3.1.1"),
        "wtpy": _stub(
            "wtpy",
            __file__=str(REPO_ROOT / "wtpy" / "__init__.py"),
            EngineType=types.SimpleNamespace(ET_CTA="ET_CTA", ET_HFT="ET_HFT", ET_SEL="ET_SEL"),
            WtBtEngine=type("WtBtEngine", (), {}),
            WtDtEngine=type("WtDtEngine", (), {}),
            WtDtServo=type("WtDtServo", (), {}),
            WtEngine=type("WtEngine", (), {}),
        ),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    module = load_python_file(VERIFY_RUNTIME, "wtpy_verify_runtime_under_test")
    assert module.PACKAGE_DIR == REPO_ROOT / "wtpy"
    return module


@pytest.fixture(scope="session")
def elf():
    return load_python_file(REPO_ROOT / "tests" / "docker_runtime" / "elf_needed.py", "wtpy_elf_needed")
