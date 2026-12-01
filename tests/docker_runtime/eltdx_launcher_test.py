"""Offline tests for deploy/docker/run_datakit.py eltdx handling (T05).

The launcher is the only place that decides whether eltdx is on. These tests pin the
decisions that matter for the baseline image: a missing or disabled document must not
touch eltdx at all, an enabled document must register exactly one parser, and the
release path must stay inside the container stop budget.
"""

from __future__ import annotations

import sys
import time

import pytest

from eltdx_support import (
    ELTDX_DOCUMENT,
    FakeConfig,
    FakeEngine,
    FakeParser,
    clean_env,  # noqa: F401 - autouse fixture
    install_stubs,
    launcher,  # noqa: F401 - module fixture
)


def _enabled_document(tmp_path, text="enabled: true\n"):
    path = tmp_path / "eltdx.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_document_keeps_eltdx_untouched(launcher, monkeypatch, tmp_path):
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(tmp_path / "absent.yaml"))
    engine = FakeEngine()

    assert launcher.attach_eltdx_parser(engine) is None
    assert recorder.load_calls == []
    assert engine.parsers == []
    assert "wtpy.apps.EltdxParser" not in sys.modules


def test_document_with_enabled_false_never_builds_a_parser(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path, "parser_id: eltdx\nenabled: false\n")
    recorder, _ = install_stubs(
        monkeypatch, tmp_path, config=FakeConfig(enabled=False)
    )
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    engine = FakeEngine()

    assert launcher.attach_eltdx_parser(engine) is None
    assert recorder.load_calls == [(str(document), "eltdx")]
    assert recorder.build_calls == []
    assert engine.parsers == []
    assert "wtpy.apps.EltdxParser" not in sys.modules


@pytest.mark.parametrize("value", ["0", "false", "no", "off"])
def test_switch_off_wins_over_an_enabled_document(launcher, monkeypatch, tmp_path, value):
    document = _enabled_document(tmp_path)
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    monkeypatch.setenv("WTPY_ELTDX_ENABLED", value)

    assert launcher.attach_eltdx_parser(FakeEngine()) is None
    assert recorder.load_calls == []
    assert recorder.build_calls == []


@pytest.mark.parametrize("value", ["1", "true", "yes", "on"])
def test_switch_on_without_document_fails_loudly(launcher, monkeypatch, tmp_path, value):
    install_stubs(monkeypatch, tmp_path)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(tmp_path / "absent.yaml"))
    monkeypatch.setenv("WTPY_ELTDX_ENABLED", value)

    with pytest.raises(RuntimeError) as excinfo:
        launcher.attach_eltdx_parser(FakeEngine())
    assert "[eltdx.config]" in str(excinfo.value)


def test_unknown_switch_value_is_a_configuration_error(launcher, monkeypatch, tmp_path):
    install_stubs(monkeypatch, tmp_path)
    monkeypatch.setenv("WTPY_ELTDX_ENABLED", "maybe")

    with pytest.raises(ValueError) as excinfo:
        launcher.eltdx_switch()
    assert "WTPY_ELTDX_ENABLED" in str(excinfo.value)


def test_enabled_document_registers_one_initialised_parser(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    engine = FakeEngine()

    parser = launcher.attach_eltdx_parser(engine)

    assert parser is not None
    assert parser.parser_id == "eltdx"
    assert parser.calls == ["init"]
    assert parser.engine is engine
    assert engine.parsers == [parser]
    assert recorder.build_calls and recorder.build_calls[0][1].enabled is True


def test_parser_id_environment_selects_the_document_block(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    recorder, _ = install_stubs(
        monkeypatch, tmp_path, config=FakeConfig(parser_id="alt")
    )
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    monkeypatch.setenv("WTPY_ELTDX_PARSER_ID", "alt")

    parser = launcher.attach_eltdx_parser(FakeEngine())

    assert parser.parser_id == "alt"
    assert recorder.load_calls == [(str(document), "alt")]


def test_missing_eltdx_package_reports_the_install_command(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    install_stubs(monkeypatch, tmp_path, parser_source="missing-dependency")
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))

    with pytest.raises(RuntimeError) as excinfo:
        launcher.attach_eltdx_parser(FakeEngine())
    message = str(excinfo.value)
    assert "[eltdx.dependency]" in message
    assert "eltdx==3.3.7" in message
    assert "--only-binary=:all:" in message


def test_parser_module_without_the_class_is_a_dependency_error(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    install_stubs(monkeypatch, tmp_path, parser_source="no-class")
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))

    with pytest.raises(RuntimeError) as excinfo:
        launcher.attach_eltdx_parser(FakeEngine())
    assert "[eltdx.dependency]" in str(excinfo.value)


def test_config_load_error_propagates(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    recorder.errors["load"] = ValueError("broken document")
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))

    with pytest.raises(ValueError):
        launcher.attach_eltdx_parser(FakeEngine())


def test_shipped_document_is_disabled(launcher):
    recorder_config = None
    import yaml

    document = yaml.safe_load(ELTDX_DOCUMENT.read_text(encoding="utf-8"))
    recorder_config = document
    assert recorder_config["enabled"] is False
    assert recorder_config["parser_id"] == "eltdx"


class CapturingEngine(FakeEngine):
    """FakeEngine that keeps the instance main() created for assertions."""

    last = None

    def __init__(self):
        super().__init__()
        type(self).last = self


def test_baseline_main_keeps_the_original_engine_calls(launcher, monkeypatch, tmp_path):
    install_stubs(monkeypatch, tmp_path, engine=CapturingEngine)
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(tmp_path / "absent.yaml"))
    launcher.stop_event.set()

    assert launcher.main() == 0
    engine = CapturingEngine.last
    assert engine.initialize_kwargs == {
        "cfgfile": "/etc/wtpy/datakit/dtcfg.yaml",
        "logprofile": "/etc/wtpy/datakit/logcfgdt.yaml",
        "bCfgFile": True,
        "bLogCfgFile": True,
    }
    assert engine.run_calls == [True]
    assert engine.parsers == []


def test_main_returns_zero_and_releases_the_parser(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    parser = FakeParser()
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    recorder.parser = parser
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    launcher.stop_event.set()

    assert launcher.main() == 0
    assert parser.calls == ["init", "disconnect", "release"]


def test_hung_release_exits_hard_within_the_budget(launcher, monkeypatch, tmp_path):
    document = _enabled_document(tmp_path)
    slow = FakeParser()
    slow.release_delay = 2.0
    recorder, _ = install_stubs(monkeypatch, tmp_path)
    recorder.parser = slow
    monkeypatch.setenv("WTPY_ELTDX_CONFIG", str(document))
    monkeypatch.setattr(launcher, "ELTDX_RELEASE_TIMEOUT", 0.05)
    exited = []
    monkeypatch.setattr(launcher.os, "_exit", lambda code: exited.append(code))
    launcher.stop_event.set()

    started = time.monotonic()
    launcher.main()
    elapsed = time.monotonic() - started

    assert exited == [1]
    assert elapsed < 1.5


def test_release_of_no_parser_is_a_no_op(launcher):
    assert launcher.release_eltdx_parser(None) is True


def test_release_calls_disconnect_then_release(launcher):
    parser = FakeParser()
    assert launcher.release_eltdx_parser(parser) is True
    assert parser.calls == ["disconnect", "release"]


def test_release_failure_is_reported_but_both_steps_run(launcher, monkeypatch):
    parser = FakeParser()

    def broken():
        parser.calls.append("release")
        raise RuntimeError("boom")

    monkeypatch.setattr(parser, "release", broken)
    assert launcher.release_eltdx_parser(parser) is False
    assert parser.calls == ["disconnect", "release"]


def test_release_timeout_is_bounded(launcher, monkeypatch):
    parser = FakeParser()
    parser.release_delay = 1.0
    monkeypatch.setattr(launcher, "ELTDX_RELEASE_TIMEOUT", 0.05)

    started = time.monotonic()
    assert launcher.release_eltdx_parser(parser) is False
    assert time.monotonic() - started < 0.8
