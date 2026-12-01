"""Shared helpers for the offline eltdx docker-runtime suite (T05).

Everything here is static or stub-driven: no container runtime is called, no Linux
.so is loaded and eltdx itself is never imported. The launcher is executed with a
stub wtpy package so its decision logic can run on the review host.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_DIR = REPO_ROOT / "deploy" / "docker"
RUN_DATAKIT = DOCKER_DIR / "run_datakit.py"
VERIFY_RUNTIME = DOCKER_DIR / "verify_runtime.py"
CONSTRAINTS_ELTDX = DOCKER_DIR / "constraints-eltdx.txt"
CONSTRAINTS_BASELINE = DOCKER_DIR / "constraints.txt"
ELTDX_DOCUMENT = DOCKER_DIR / "config" / "datakit" / "eltdx.yaml"
ELTDX_README = DOCKER_DIR / "ELTDX.md"
DOCKERFILE_ELTDX = REPO_ROOT / "Dockerfile.eltdx"
COMPOSE_ELTDX = REPO_ROOT / "compose.eltdx.yaml"
COMPOSE_BASELINE = REPO_ROOT / "compose.yaml"
DOCKERFILE_BASELINE = REPO_ROOT / "Dockerfile"
ELTDX_COMMON = REPO_ROOT / "wtpy" / "apps" / "EltdxCommon.py"
ELTDX_CONFIG_MODULE = REPO_ROOT / "wtpy" / "apps" / "EltdxConfig.py"
APP_DIR = REPO_ROOT / "wtpy" / "apps"

#: SHA-256 of eltdx-3.3.7-cp310-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl
#: (PyPI JSON API). It is duplicated here so a silent lock edit fails the suite.
WHEEL_SHA256 = "0f3f2f5e33833c4ba6313cacd4a962d968ab28a88d76ea6ab7a1bee04bbb08c0"

ELTDX_ENV_VARS = (
    "WTPY_ELTDX_CONFIG",
    "WTPY_ELTDX_ENABLED",
    "WTPY_ELTDX_PARSER_ID",
    "WTPY_ELTDX_DATA_ROOT",
    "WTPY_DATAKIT_CONFIG",
    "WTPY_DATAKIT_LOG_CONFIG",
)

PARSER_SOURCE = {
    # The real T02 class is not available on the review host; the launcher only needs
    # the attribute to exist, so the stub keeps the import contract observable.
    "usable": "class EltdxParser:\n"
    "    def __init__(self, parser_id, **kwargs):\n"
    "        self.parser_id = parser_id\n"
    "        self.kwargs = kwargs\n"
    "        self.calls = []\n"
    "    def id(self):\n"
    "        return self.parser_id\n"
    "    def init(self, engine):\n"
    "        self.calls.append('init')\n"
    "        self.engine = engine\n"
    "    def disconnect(self):\n"
    "        self.calls.append('disconnect')\n"
    "    def release(self):\n"
    "        self.calls.append('release')\n",
    # A wheel-less environment fails exactly like this: importing the parser module
    # raises ModuleNotFoundError with name "eltdx".
    "missing-dependency": "import eltdx  # noqa: F401\n"
    "class EltdxParser:\n"
    "    pass\n",
    "no-class": "ELTDX_PLACEHOLDER = True\n",
}


def load_module(path, name, monkeypatch=None):
    """Exec a source file under a module name; the module is registered first.

    dataclasses resolve cls.__module__ through sys.modules while the class body is
    being processed, so the module must be registered *before* exec_module.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    if monkeypatch is not None:
        monkeypatch.setitem(sys.modules, name, module)
    else:
        sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_eltdx_common(monkeypatch=None):
    """Load wtpy/apps/EltdxCommon.py without importing the wtpy package."""
    return load_module(ELTDX_COMMON, "eltdx_common_under_test", monkeypatch)


def load_eltdx_config_module(monkeypatch):
    """Load wtpy/apps/EltdxConfig.py with a stub parent package.

    The module imports EltdxCommon relatively; a stub package whose __path__ points at
    wtpy/apps lets the real relative import work while wtpy/__init__.py (native
    porters) is never executed.
    """
    package = types.ModuleType("wtpy")
    package.__path__ = [str(REPO_ROOT / "wtpy")]
    apps = types.ModuleType("wtpy.apps")
    apps.__path__ = [str(APP_DIR)]
    monkeypatch.setitem(sys.modules, "wtpy", package)
    monkeypatch.setitem(sys.modules, "wtpy.apps", apps)
    return load_module(ELTDX_CONFIG_MODULE, "wtpy.apps.EltdxConfig", monkeypatch)


class FakeConfig:
    """Minimal stand-in for wtpy.apps.EltdxConfig.EltdxParserConfig."""

    def __init__(self, parser_id="eltdx", *, enabled=True, codes=("SSE.600000",), pool_size=2, sec_type="stock"):
        self.parser_id = parser_id
        self.enabled = enabled
        self.codes = tuple(codes)
        self.pool_size = pool_size
        self.sec_type = sec_type


class FakeParser:
    def __init__(self, parser_id="eltdx", **kwargs):
        self.parser_id = parser_id
        self.kwargs = kwargs
        self.calls = []
        self.engine = None
        self.release_delay = 0.0

    def id(self):
        return self.parser_id

    def init(self, engine):
        self.calls.append("init")
        self.engine = engine

    def disconnect(self):
        self.calls.append("disconnect")

    def release(self):
        self.calls.append("release")
        if self.release_delay:
            import time

            time.sleep(self.release_delay)


class FakeEngine:
    def __init__(self):
        self.initialize_kwargs = None
        self.parsers = []
        self.run_calls = []

    def initialize(self, **kwargs):
        self.initialize_kwargs = kwargs

    def add_exetended_parser(self, parser):
        self.parsers.append(parser)

    def run(self, bAsync=False):
        self.run_calls.append(bAsync)


class Recorder:
    """Mutable record shared with the stubbed config module."""

    def __init__(self, config):
        self.config = config
        self.load_calls = []
        self.build_calls = []
        self.parser = "auto"
        self.errors = {"load": None, "build": None}

    def load_parser_config(self, path, *, parser_id="eltdx"):
        self.load_calls.append((str(path), parser_id))
        if self.errors["load"] is not None:
            raise self.errors["load"]
        return self.config

    def build_from_config(self, parser_cls, config):
        self.build_calls.append((parser_cls, config))
        if self.errors["build"] is not None:
            raise self.errors["build"]
        if self.parser == "auto":
            return parser_cls(config.parser_id, config=config)
        return self.parser


def install_stubs(monkeypatch, tmp_path, *, parser_source="usable", config=None, engine=None):
    """Register stub wtpy + wtpy.apps.{EltdxConfig,EltdxParser} modules.

    Returns (recorder, parser_package_dir). The parser module is a real file so the
    import machinery reproduces a missing eltdx dependency instead of hiding it.
    """
    package_dir = tmp_path / "stub_package"
    package_dir.mkdir(exist_ok=True)
    (package_dir / "EltdxParser.py").write_text(
        PARSER_SOURCE[parser_source], encoding="utf-8"
    )
    recorder = Recorder(config if config is not None else FakeConfig())

    engine_cls = engine if engine is not None else FakeEngine
    wtpy = types.ModuleType("wtpy")
    wtpy.__path__ = []
    wtpy.WtDtEngine = engine_cls
    apps = types.ModuleType("wtpy.apps")
    apps.__path__ = [str(package_dir)]
    config_module = types.ModuleType("wtpy.apps.EltdxConfig")
    config_module.load_parser_config = recorder.load_parser_config
    config_module.build_from_config = recorder.build_from_config
    config_module.EltdxParserConfig = FakeConfig
    for name, module in (
        ("wtpy", wtpy),
        ("wtpy.apps", apps),
        ("wtpy.apps.EltdxConfig", config_module),
    ):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "wtpy.apps.EltdxParser", raising=False)
    return recorder, package_dir


def load_run_datakit():
    """Load deploy/docker/run_datakit.py without executing main()."""
    return load_module(RUN_DATAKIT, "wtpy_run_datakit_under_test")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ELTDX_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def launcher(monkeypatch):
    return load_run_datakit()
