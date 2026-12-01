"""F10 全链路：sync → verify → backup → restore 的备份边界。

T06 核对项：`backup_database` 是「只含库文件」的 SQLite 在线备份（契约第十三节），
raw JSON 与附件是内容寻址文件，不随库文件走。只恢复库文件会让 `verify` 失败在
`<dataset>.raw_json` 上——这就是「raw/附件必须与 SQLite 一起处理」的可执行证据。
"""

from __future__ import annotations

import shutil

from e2e_support import fixture_path, run_f10_cli, sync_all_f10

from wtpy.apps.EltdxConfig import SCHEMA_VERSION
from wtpy.apps.eltdx_f10 import F10Store


def _failed_checks(report: dict) -> list[str]:
    return [check["name"] for check in report["verify"]["checks"] if not check["ok"]]


def test_backup_restore_needs_raw_json_alongside_sqlite(tmp_path):
    root = tmp_path / "a"
    code, payload = sync_all_f10(root)
    assert code == 0, payload
    assert payload["schema"] == "eltdx.f10.report.v1"
    assert payload["counts"]["failed"] == 0

    code, verified = run_f10_cli(root, "verify")
    assert code == 0
    assert verified["verify"]["ok"] is True
    assert verified["verify"]["raw"]["missing"] == 0

    backup_path = root / "backups" / "manual.sqlite3"
    code, payload = run_f10_cli(root, "backup", "--destination", str(backup_path))
    assert code == 0, payload
    info = payload["backup"]
    assert backup_path.is_file()
    assert info["bytes"] > 0
    assert len(info["sha256"]) == 64
    # 引用公共常量而不是字面量：T01 把 schema 升到 v2 时这里不应再漂。
    assert info["schema_version"] == SCHEMA_VERSION

    # 只把库文件恢复到全新根目录：raw JSON / 附件都没跟过来。
    fresh = tmp_path / "b"
    code, payload = run_f10_cli(fresh, "backup", "--restore", str(backup_path), "--force-restore")
    assert code == 0, payload
    assert payload["command"] == "restore"

    code, verified = run_f10_cli(fresh, "verify")
    assert code == 3, "库文件齐但 raw 缺失时必须判失败"
    assert verified["ok"] is False
    assert verified["verify"]["raw"]["missing"] > 0
    assert "profile.raw_json" in _failed_checks(verified)
    assert "tables_present" not in _failed_checks(verified), "库本身是完整的"

    # 契约给出的人工兜底开关：明确知道 raw 未搬迁时可用 --no-raw-check。
    code, verified = run_f10_cli(fresh, "verify", "--no-raw-check")
    assert code == 0
    assert verified["verify"]["ok"] is True

    # 把 raw / attachments 与库一起搬过去（等价于整根目录备份）后校验通过。
    shutil.copytree(root / "raw", fresh / "raw", dirs_exist_ok=True)
    attachments = root / "attachments"
    if attachments.is_dir():
        shutil.copytree(attachments, fresh / "attachments", dirs_exist_ok=True)
    code, verified = run_f10_cli(fresh, "verify")
    assert code == 0, _failed_checks(verified) if code else ""
    assert verified["verify"]["ok"] is True
    assert verified["verify"]["raw"]["missing"] == 0


def test_sync_is_idempotent_and_report_file_is_written(tmp_path):
    root = tmp_path / "root"
    report_path = tmp_path / "sync.json"
    code, first = sync_all_f10(root, report=report_path)
    assert code == 0
    assert report_path.is_file()
    assert first["ok"] is True and first["exit_code"] == 0
    assert first["db_path"].endswith("eltdx_f10.sqlite3")

    code, second = sync_all_f10(root)
    assert code == 0
    assert second["counts"]["added"] == 0
    assert second["counts"]["duplicate"] > 0

    code, verified = run_f10_cli(root, "verify", report=tmp_path / "verify.json")
    assert code == 0
    assert verified["verify"]["raw"]["missing"] == 0
    assert verified["verify"]["counts"]["profile"] > 0


def test_cli_exit_codes_follow_the_frozen_contract(tmp_path):
    # 输入文件不存在 → 用法/配置错误 2。注意 sync 会先建库再校验输入，
    # 所以这里用独立根目录，避免影响下面「库不存在」的断言。
    code, payload = run_f10_cli(tmp_path / "usage", "sync", "--input", str(tmp_path / "absent.json"))
    assert code == 2
    assert payload["error"]["message"]

    # 库文件不存在 → 执行失败 3，且失败在 database_exists 检查上。
    code, payload = run_f10_cli(tmp_path / "empty", "verify")
    assert code == 3
    assert payload["verify"]["ok"] is False
    assert any(
        check["name"] == "database_exists" and not check["ok"]
        for check in payload["verify"]["checks"]
    )

    # 备份目标已存在且未给 --overwrite → 用法错误 2。
    root = tmp_path / "root"
    assert sync_all_f10(root)[0] == 0
    existing = tmp_path / "existing.sqlite3"
    existing.write_bytes(b"x")
    code, payload = run_f10_cli(root, "backup", "--destination", str(existing))
    assert code == 2
    assert payload["error"]["message"]


def test_cli_sync_fails_fast_while_writer_lock_is_held(tmp_path):
    root = tmp_path / "root"
    store = F10Store.open(root)
    try:
        code, payload = run_f10_cli(root, "sync", "--input", str(fixture_path("f10_profile_sample.json")))
        assert code == 2
        assert payload["error"]["code"] == "eltdx.writer_busy"
    finally:
        store.close()
    assert sync_all_f10(root)[0] == 0
