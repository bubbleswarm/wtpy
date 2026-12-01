"""T04: CLI sync | backup | verify 的退出码、报告与恢复语义。

文件名带 f10 前缀是刻意的：pytest prepend 导入模式按 basename 识别模块，
与 tests/integration/eltdx_history/test_cli.py 同名会在联合收集时互相覆盖。
"""

from __future__ import annotations

import json
import os

import pytest

from wtpy.apps.eltdx_f10 import F10Store

from _f10_support import fixture_path, load_fixture, run_cli


def _sync_profile(root: str, report) -> dict:
    code, payload = run_cli(
        root, "sync", "--input", str(fixture_path("f10_profile_sample.json")), report=report
    )
    assert code == 0
    assert payload is not None
    return payload


def test_cli_sync_infers_dataset_and_verify_ok(data_root, tmp_path) -> None:
    report = tmp_path / "sync.json"
    payload = _sync_profile(data_root, report)
    assert payload["command"] == "sync"
    assert payload["ok"] is True
    assert payload["counts"]["added"] == 1
    assert payload["datasets"] == ["profile"]

    code, verified = run_cli(data_root, "verify", report=tmp_path / "verify.json")
    assert code == 0
    assert verified["ok"] is True
    assert verified["verify"]["counts"]["profile"] == 1


def test_cli_array_input_requires_explicit_dataset(data_root, tmp_path) -> None:
    records = load_fixture("f10_profile_sample.json")["records"]
    path = tmp_path / "records.json"
    path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")

    code, payload = run_cli(data_root, "sync", "--input", str(path), report=tmp_path / "a.json")
    assert code == 2
    assert payload["ok"] is False
    assert payload["error"]["code"] == "eltdx.config"

    code, payload = run_cli(
        data_root, "sync", "--input", str(path), "--dataset", "profile", report=tmp_path / "b.json"
    )
    assert code == 0
    assert payload["counts"]["added"] == 1


def test_cli_missing_input_file_is_config_error(tmp_path) -> None:
    missing = tmp_path / "nope.json"
    code, payload = run_cli(
        tmp_path / "root", "sync", "--input", str(missing), report=tmp_path / "r.json"
    )
    assert code == 2
    assert payload["error"]["code"] == "eltdx.config"


def test_cli_unknown_dataset_is_usage_error(tmp_path) -> None:
    with pytest.raises(SystemExit) as info:
        run_cli(tmp_path / "root", "sync", "--input", str(fixture_path("f10_profile_sample.json")), "--dataset", "bogus")
    assert info.value.code == 2


def test_cli_codes_filter_skips_other_securities(data_root, tmp_path) -> None:
    code, payload = run_cli(
        data_root,
        "sync",
        "--input",
        str(fixture_path("f10_profile_sample.json")),
        "--codes",
        "SZSE.000001",
        report=tmp_path / "r.json",
    )
    assert code == 0
    assert payload["counts"]["added"] == 0
    assert payload["counts"]["skipped"] == 1


def test_cli_verify_detects_tampered_raw_json(data_root, tmp_path, storage) -> None:
    _sync_profile(data_root, tmp_path / "sync.json")
    raw_files = []
    for base, _dirs, names in os.walk(storage.raw_dir):
        raw_files.extend(os.path.join(base, name) for name in names)
    assert len(raw_files) == 1
    with open(raw_files[0], "w", encoding="utf-8") as handle:
        handle.write('{"tampered": true}')

    code, payload = run_cli(data_root, "verify", report=tmp_path / "verify.json")
    assert code == 3
    assert payload["ok"] is False
    failed = {check["name"] for check in payload["verify"]["checks"] if not check["ok"]}
    assert "profile.raw_json" in failed


def test_cli_verify_missing_database_fails(data_root, tmp_path) -> None:
    code, payload = run_cli(data_root, "verify", report=tmp_path / "verify.json")
    assert code == 3
    assert payload["ok"] is False
    checks = {check["name"]: check for check in payload["verify"]["checks"]}
    assert checks["database_exists"]["ok"] is False


def test_cli_backup_then_restore_roundtrip(data_root, tmp_path) -> None:
    _sync_profile(data_root, tmp_path / "sync.json")
    backup = tmp_path / "f10-backup.sqlite3"
    code, payload = run_cli(
        data_root, "backup", "--destination", str(backup), report=tmp_path / "backup.json"
    )
    assert code == 0
    assert payload["ok"] is True
    assert os.path.isfile(backup)

    restored_root = tmp_path / "restored"
    code, payload = run_cli(
        str(restored_root),
        "backup",
        "--restore",
        str(backup),
        "--force-restore",
        report=tmp_path / "restore.json",
    )
    assert code == 0
    assert payload["command"] == "restore"

    # 备份只含 SQLite 文件；raw JSON 按内容寻址另存，恢复到新根目录时用
    # --no-raw-check 校验数据库本身（附件/raw 缺失属于预期）。
    code, verified = run_cli(
        str(restored_root), "verify", "--no-raw-check", report=tmp_path / "verify.json"
    )
    assert code == 0
    assert verified["verify"]["counts"]["profile"] == 1
    with F10Store.open(str(restored_root), readonly=True) as reopened:
        assert reopened.counts()["f10_profile"] == 1

    # 原地恢复（覆盖）后 raw JSON 仍在，完整 verify 必须通过。
    code, payload = run_cli(
        data_root, "backup", "--restore", str(backup), "--force-restore", report=tmp_path / "inplace.json"
    )
    assert code == 0
    code, verified = run_cli(data_root, "verify", report=tmp_path / "verify2.json")
    assert code == 0
    assert verified["verify"]["ok"] is True


def test_cli_backup_refuses_existing_destination_without_overwrite(data_root, tmp_path) -> None:
    _sync_profile(data_root, tmp_path / "sync.json")
    destination = tmp_path / "taken.sqlite3"
    destination.write_bytes(b"occupied")

    code, payload = run_cli(
        data_root, "backup", "--destination", str(destination), report=tmp_path / "r.json"
    )
    # 目标已存在属于配置/用法问题：退出码 2，且绝不覆盖既有文件。
    assert code == 2
    assert payload["ok"] is False
    assert destination.read_bytes() == b"occupied"

    code, payload = run_cli(
        data_root,
        "backup",
        "--destination",
        str(destination),
        "--overwrite",
        report=tmp_path / "r2.json",
    )
    assert code == 0
    assert destination.stat().st_size > 0
