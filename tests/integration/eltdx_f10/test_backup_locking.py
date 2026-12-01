"""T04: 单写入者 + WAL + 备份/恢复的一致性边界。"""

from __future__ import annotations

import json
import os

import pytest

from wtpy.apps.EltdxConfig import EltdxWriterBusyError, backup_database, restore_database
from wtpy.apps.eltdx_f10 import F10Store, verify_database

from _f10_support import fixture_path, load_fixture, run_cli


def _ingest_profile(store) -> None:
    store.ingest("profile", load_fixture("f10_profile_sample.json")["records"])


def test_second_writer_is_rejected_while_first_holds_lock(store, storage) -> None:
    with pytest.raises(EltdxWriterBusyError):
        F10Store.open(storage.root)
    # 第一个写入者仍然可用，锁没有被误释放。
    _ingest_profile(store)
    assert store.counts()["f10_profile"] == 1


def test_lock_is_released_on_close(storage) -> None:
    with F10Store.open(storage.root) as first:
        _ingest_profile(first)
    with F10Store.open(storage.root) as second:
        assert second.counts()["f10_profile"] == 1
        _ingest_profile(second)
        assert second.counts()["f10_profile"] == 1


def test_database_uses_wal_journal(store) -> None:
    mode = store.connection.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    assert store.connection.execute("PRAGMA foreign_keys").fetchone()[0] in (0, 1)


def test_readers_can_observe_committed_rows_while_writer_open(store, storage) -> None:
    _ingest_profile(store)
    readonly = F10Store.open(storage.root, readonly=True)
    try:
        assert readonly.counts()["f10_profile"] == 1
    finally:
        readonly.close()
    result = verify_database(storage)
    assert result["ok"] is True


def test_backup_while_writer_open_is_consistent(store, storage, tmp_path) -> None:
    _ingest_profile(store)
    destination = tmp_path / "live-backup.sqlite3"
    info = backup_database(storage.db_path, destination)
    assert os.path.isfile(destination)
    assert isinstance(info, dict)

    restored = tmp_path / "restored.sqlite3"
    restore_database(destination, restored)
    with F10Store.open(storage.root, db_path=restored, readonly=True) as handle:
        assert handle.counts()["f10_profile"] == 1
    with F10Store.open(storage.root, db_path=str(restored), readonly=True) as handle:
        row = handle.fetch("profile")[0]
        payload = json.loads(row["payload_json"])
        assert payload["industry"] == "示例行业"


def test_restore_refuses_to_overwrite_without_flag(data_root, tmp_path) -> None:
    code, _ = run_cli(
        data_root,
        "sync",
        "--input",
        str(fixture_path("f10_profile_sample.json")),
        report=tmp_path / "s.json",
    )
    assert code == 0
    backup = tmp_path / "b.sqlite3"
    code, _ = run_cli(data_root, "backup", "--destination", str(backup), report=tmp_path / "b.json")
    assert code == 0

    code, payload = run_cli(
        data_root, "backup", "--restore", str(backup), report=tmp_path / "r.json"
    )
    # 目标数据库已存在且未给 --force-restore：配置错误，退出码 2。
    assert code == 2
    assert payload["ok"] is False
