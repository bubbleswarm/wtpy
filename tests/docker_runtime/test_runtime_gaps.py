"""Contracts for the runtime gaps this review found.

Each test encodes behaviour the deployment documentation promises, reading the
Dockerfile, compose.yaml, the monitor package and the pin files directly rather than
trusting verify_runtime.py. Tests that stay red are open defects.
"""

from __future__ import annotations

import re

import pytest

from _support import (
    COMPOSE_FILE,
    CONSTRAINTS,
    DOCKERFILE,
    ENV_EXAMPLE,
    REPO_ROOT,
    REQUIREMENTS,
    read_pins,
    read_setup_pins,
    verify,  # noqa: F401  (fixture)
)

yaml = pytest.importorskip("yaml")

MONITOR_SOURCE = REPO_ROOT / "wtpy" / "monitor" / "WtMonSvr.py"
RUN_MONITOR = REPO_ROOT / "deploy" / "docker" / "run_monitor.py"
STATE_ROOT = "/var/lib/wtpy"


def compose_document():
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


def named_volume_targets():
    targets = set()
    for service in compose_document()["services"].values():
        for spec in service.get("volumes") or []:
            parts = spec.split(":")
            if len(parts) >= 2 and not parts[0].startswith(".") and not parts[0].startswith("/"):
                targets.add(parts[1])
    return targets


def seeded_state_directories(dockerfile):
    """Directories for which the Dockerfile creates a .keep marker."""
    seeded = set(re.findall(r"%s/([A-Za-z0-9_.-]+)/\.keep" % re.escape(STATE_ROOT), dockerfile))
    loop = re.search(r"for\s+(\w+)\s+in\s+([^;]+);\s*do(.{0,400}?)done", dockerfile, re.DOTALL)
    if loop and "%s/$%s/.keep" % (STATE_ROOT, loop.group(1)) in loop.group(3):
        seeded.update(loop.group(2).split())
    return seeded


def test_monitor_uses_pycryptodome_for_token_protection():
    monitor = MONITOR_SOURCE.read_text(encoding="utf-8", errors="replace")
    assert "from Crypto.Cipher import AES" in monitor
    assert "WTPY_MONITOR_TOKEN" in RUN_MONITOR.read_text(encoding="utf-8")
    assert any(
        "WTPY_MONITOR_TOKEN" in path.read_text(encoding="utf-8")
        for path in (ENV_EXAMPLE, COMPOSE_FILE)
    ), "the token environment variable is no longer documented"


def test_token_backend_is_installed_by_an_install_path():
    """A constraints.txt row alone installs nothing; pip only installs dependencies."""
    install_sources = []
    if {"pycryptodome", "pycryptodomex"} & set(read_setup_pins()):
        install_sources.append("setup.py")
    if {"pycryptodome", "pycryptodomex"} & set(
        read_pins(REQUIREMENTS.read_text(encoding="utf-8"), source="requirements.txt")
    ):
        install_sources.append("requirements.txt")
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    if re.search(r"pip\s+install[^\n]*\bpycryptodomex?\b", dockerfile):
        install_sources.append("Dockerfile")
    pinned = "pycryptodome" in read_pins(CONSTRAINTS.read_text(encoding="utf-8"), source="constraints.txt")
    assert install_sources, (
        "pycryptodome is %s in constraints.txt, but no install path pulls it in: "
        "pip install . only installs setup.py dependencies, so the image would carry a "
        "constraint nothing satisfies and verify_runtime._require_pins reports "
        "installed=None" % ("pinned" if pinned else "not pinned")
    )


def test_state_directories_are_seeded_for_fresh_named_volumes():
    """A fresh named volume on an empty image directory stays root:root."""
    targets = named_volume_targets()
    assert targets, "compose no longer uses named volumes"
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    seeded = seeded_state_directories(dockerfile)
    missing = sorted(target for target in targets if target.rsplit("/", 1)[-1] not in seeded)
    assert not missing, (
        "these named-volume mount points get no .keep marker, so Docker leaves a fresh "
        "volume root-owned and uid 10001 cannot write: %s" % missing
    )
    assert "chown -R wtpy:wtpy %s" % STATE_ROOT in dockerfile


def test_self_check_watches_the_same_state_directories_as_compose(verify):
    assert set(verify.STATE_DIRECTORIES) == named_volume_targets()


def test_missing_abi_spec_fails_the_self_check(verify, monkeypatch):
    """tests/abi/abi_spec.py is a required assertion, not an optional extra."""
    monkeypatch.setattr(verify, "_find_abi_spec", lambda: None)
    monkeypatch.setattr(
        verify,
        "check_python",
        lambda: {"python": "3.14", "python_implementation": "CPython", "python_required": "3.14"},
    )
    monkeypatch.setattr(verify, "check_ctypes_layout", lambda: {})
    monkeypatch.setattr(verify, "check_build_tools", lambda: {})
    monkeypatch.setattr(verify, "check_dependencies", lambda: {})
    monkeypatch.setattr(verify, "check_numpy_pandas_abi", lambda: {"numpy": "?", "pandas": "?"})
    with pytest.raises(RuntimeError, match="required ABI struct layout"):
        verify.main()


def test_struct_layout_status_reports_the_degradation(verify, monkeypatch):
    monkeypatch.setattr(verify, "_find_abi_spec", lambda: None)
    report = verify.check_struct_layouts()
    assert report.get("status") == "unavailable"
    assert "detail" in report


def test_engine_log_profiles_ship_inside_the_image():
    """check_engines must configure logging with files the image really contains."""
    import ast

    tree = ast.parse((REPO_ROOT / "deploy" / "docker" / "verify_runtime.py").read_text(encoding="utf-8"))

    def div_parts(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            return div_parts(node.left) + div_parts(node.right)
        return []

    profiles = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp):
            parts = div_parts(node)
            if len(parts) >= 2 and any(part.startswith("logcfg") for part in parts):
                profiles.add("/".join(parts))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if node.value.endswith((".yaml", ".json")) and "logcfg" in node.value:
                profiles.add(node.value)
    assert profiles, "no log profile paths found in verify_runtime.py"
    missing = sorted(path for path in profiles if not (REPO_ROOT / path).is_file())
    assert not missing, "engine log profiles referenced by the self-check are missing: %s" % missing

def test_keep_markers_are_chowned_after_creation_and_before_dropping_privileges():
    """Ordering matters: a chown before the touch would leave the marker root-owned."""
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    seeded = seeded_state_directories(dockerfile)
    assert seeded, "no .keep markers are created"
    last_touch = max(
        dockerfile.rindex("touch %s/%s/.keep" % (STATE_ROOT, name)) for name in sorted(seeded)
    )
    chown_index = dockerfile.index("chown -R wtpy:wtpy %s" % STATE_ROOT)
    user_index = dockerfile.index("USER 10001:10001")
    assert chown_index > last_touch, "the .keep markers are created after the chown"
    assert user_index > chown_index, "privileges drop before the state dirs are chowned"


def test_check_engines_does_not_depend_on_the_caller_working_directory():
    """The self-check may start from any mount, so log paths must not rely on cwd."""
    source = (REPO_ROOT / "deploy" / "docker" / "verify_runtime.py").read_text(encoding="utf-8")
    assert "source_root = Path(__file__).resolve().parents[2]" in source
    assert "os.chdir(str(source_root))" in source
    assert "os.chdir(previous_cwd)" in source, "the working directory is never restored"
    assert "finally:" in source

def test_check_auth_decodes_the_token_payload_before_indexing():
    """Cross-scan finding in monitor code: the token branch indexes a JSON string."""
    source = MONITOR_SOURCE.read_text(encoding="utf-8", errors="replace")
    start = source.index("def check_auth")
    end = source.index("def get_cfg_tree")
    segment = source[start:end]
    assert "json.loads" in segment, (
        "check_auth assigns AES_Decrypt(seckey, token) to tokeninfo and then reads "
        "tokeninfo[expiretime]; AES_Decrypt returns a JSON string, so every valid token "
        "raises TypeError and the token-protected endpoints return HTTP 500. "
        "See WtMonSvr.py:115 and :124."
    )

def test_native_validation_install_is_resilient_to_a_slow_index():
    """The ryzen native leg runs the same pip resolution as the image build.

    pip defaults to a 15 s socket timeout and 5 retries; the pydantic-core simple index
    page is 8.26 MB, so a truncated response leaves pip with zero candidates and it
    reports a bogus ResolutionImpossible."""
    script = REPO_ROOT / "deploy" / "validation" / "scripts" / "40_native_py314.sh"
    if not script.is_file():
        pytest.skip("native validation script is not present")
    text = script.read_text(encoding="utf-8")

    assert re.search(r"export PIP_DEFAULT_TIMEOUT=", text), (
        "the native leg must export a raised pip socket timeout (PIP_DEFAULT_TIMEOUT)"
    )
    assert re.search(r"export PIP_RETRIES=", text), (
        "the native leg must export raised pip retries (PIP_RETRIES)"
    )
    assert re.search(r"--timeout\s", text) and re.search(r"--retries\s", text), (
        "pass --timeout/--retries explicitly on the installs as well"
    )
    # every pip install in the script must carry the network policy
    installs = [line for line in text.splitlines() if "-m pip install" in line]
    assert installs, "no pip install invocation found"
    untimed = [line for line in installs if "PIP_NET" not in line and "--timeout" not in line]
    assert not untimed, (
        "these pip installs run with pip default 15 s timeout: %s" % untimed
    )
    if "VAL_WHEELHOUSE" in text:
        assert "--no-index" in text and "--find-links" in text, (
            "wheelhouse mode must bypass the network with --no-index --find-links"
        )
        assert "is not a directory" in text, (
            "a missing wheelhouse directory must fail loudly instead of falling back "
            "to the network"
        )