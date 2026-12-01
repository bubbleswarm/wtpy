"""T04: SQLite 为唯一后端时的文件持久化、权限与备份边界。"""

from __future__ import annotations

import os
import stat

from _f10_support import fixture_path, load_fixture, run_cli

from wtpy.apps.eltdx_f10 import F10Store, save_attachment, verify_database


def test_database_and_raw_files_are_regular_readable_files(store, storage) -> None:
    store.ingest("profile", load_fixture("f10_profile_sample.json")["records"])
    store.ingest_adj_factors(load_fixture("adj_factor_sample.json")["records"])

    files = [storage.db_path]
    for base, _dirs, names in os.walk(storage.raw_dir):
        files.extend(os.path.join(base, name) for name in names)
    files.extend(
        os.path.join(base, name)
        for base, _dirs, names in os.walk(storage.backups_dir)
        for name in names
    )
    assert len(files) >= 2
    for path in files:
        info = os.stat(path)
        assert stat.S_ISREG(info.st_mode), path
        assert info.st_size > 0, path
        assert os.access(path, os.R_OK), path


def test_saved_attachment_file_survives_store_reopen(data_root, storage) -> None:
    with F10Store.open(storage.root) as store:
        meta = save_attachment(storage, b"%PDF-1.4 durable", media_type="application/pdf")
        store.register_attachments([meta])
    with F10Store.open(storage.root, readonly=True) as reopened:
        assert reopened.counts()["f10_attachment"] == 1
    assert verify_database(storage, require_attachment_files=True)["ok"] is True


def test_cli_sync_multiple_inputs_into_custom_db_path(data_root, tmp_path) -> None:
    custom_db = tmp_path / "custom" / "f10.sqlite3"
    code, payload = run_cli(
        data_root,
        "sync",
        "--input",
        str(fixture_path("f10_profile_sample.json")),
        "--input",
        str(fixture_path("adj_factor_sample.json")),
        "--db",
        str(custom_db),
        report=tmp_path / "sync.json",
    )
    assert code == 0
    assert os.path.isfile(custom_db)
    assert payload["datasets"] == ["profile", "adj_factor"]
    assert payload["counts"]["added"] == 1 + 3

    code, verified = run_cli(
        data_root, "verify", "--db", str(custom_db), report=tmp_path / "verify.json"
    )
    assert code == 0
    assert verified["verify"]["db_path"] == str(custom_db)
    assert verified["verify"]["counts"]["adj_factor"] == 3


def test_cli_verify_strict_attachments_fails_for_index_only(data_root, tmp_path) -> None:
    code, payload = run_cli(
        data_root,
        "sync",
        "--input",
        str(fixture_path("f10_attachment_index_sample.json")),
        report=tmp_path / "sync.json",
    )
    assert code == 0
    assert payload["counts"]["added"] == 1

    code, payload = run_cli(
        data_root, "verify", "--require-attachment-files", report=tmp_path / "verify.json"
    )
    assert code == 3
    failed = {check["name"] for check in payload["verify"]["checks"] if not check["ok"]}
    assert "attachment.files" in failed


def test_verify_detects_newer_schema_version(store, storage) -> None:
    from wtpy.apps.eltdx_f10 import verify_database

    store.ingest("profile", load_fixture("f10_profile_sample.json")["records"])
    with store.transaction() as conn:
        conn.execute("UPDATE schema_meta SET value='99' WHERE key='schema_version'")

    result = verify_database(storage)
    assert result["ok"] is False
    checks = {check["name"]: check for check in result["checks"]}
    assert checks["schema_version"]["ok"] is False
    assert int(checks["schema_version"]["detail"]["found"]) == 99


def test_writer_refuses_database_from_newer_code(data_root, storage) -> None:
    import pytest

    from wtpy.apps.EltdxCommon import EltdxConfigError

    with F10Store.open(storage.root) as first:
        with first.transaction() as conn:
            conn.execute("UPDATE schema_meta SET value='99' WHERE key='schema_version'")

    with pytest.raises(EltdxConfigError):
        F10Store.open(storage.root)
