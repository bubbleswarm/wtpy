"""配置读取、路径、SQLite schema、单写入者与备份契约。"""

from __future__ import annotations

import os
import sqlite3

import pytest
import yaml

from wtpy.apps.EltdxConfig import (
    ADJ_FACTOR_EVENT_DATASET,
    ADJ_FACTOR_EVENT_SCHEMA,
    ADJ_FACTOR_EVENT_TABLE,
    ADJ_FACTOR_LEGACY_TABLE,
    BACKUPS_DIRNAME,
    CLI_EXIT_CODES,
    CLI_EXIT_FAILURE,
    CLI_EXIT_OK,
    CLI_EXIT_USAGE,
    DB_FILENAME,
    DEFAULT_CONFIG_PATH,
    DEFAULT_PARSER_ID,
    ELTDX_CONFIG_ENV,
    ELTDX_DATA_ROOT_ENV,
    F10_CLI_MODULE,
    F10_DATASETS,
    F10_REPORT_SCHEMA,
    F10_TABLES,
    HISTORY_CLI_MODULE,
    HISTORY_PERIOD_MAP,
    HISTORY_REPORT_SCHEMA,
    LEGACY_ADJ_FACTOR_MARKER_KEY,
    LEGACY_ADJ_FACTOR_MARKER_VALUE,
    SCHEMA_VERSION,
    SQLITE_PRAGMAS,
    EltdxParserConfig,
    EltdxStorage,
    EltdxWriterBusyError,
    EltdxWriterLock,
    apply_schema,
    backup_database,
    build_from_config,
    legacy_adj_factor_rows,
    load_parser_config,
    migrate_schema,
    parse_parser_config,
    read_adj_factor_events,
    resolve_data_root,
    restore_database,
    schema_statements,
    schema_version_of,
    sqlite_connect,
    transaction,
)
from wtpy.apps.EltdxCommon import (
    ELTDX_COMMIT_PIN,
    ELTDX_REQUIREMENT,
    ELTDX_VERSION_PIN,
    EltdxAdjustmentError,
    EltdxConfigError,
)

FIXED_NOW = 20261127


class _FakeParser:
    def __init__(self, parser_id, **kwargs):
        self.parser_id = parser_id
        self.kwargs = kwargs


def test_parser_config_defaults_are_conservative():
    config = EltdxParserConfig()
    assert config.parser_id == DEFAULT_PARSER_ID == "eltdx"
    assert config.enabled is True
    assert config.codes == ()
    assert config.timeout == 3.0
    assert config.pool_size == 2
    assert config.lot_size == 100.0
    assert config.sec_type == "stock"
    assert config.allow_bj is False
    assert config.allow_convertible_bond is False
    assert config.reconnect_max_attempts == 0
    assert config.required_pool_size() == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"pool_size": 0},
        {"lot_size": 0},
        {"sec_type": "index"},
        {"reconnect_backoff_initial": 10.0, "reconnect_backoff_max": 1.0},
        {"reconnect_max_attempts": -1},
        {"codes": ["600000"]},
        {"codes": ["SSE.6000"]},
        {"allow_convertible_bond": True},
        {"parser_id": ""},
    ],
)
def test_parser_config_rejects_invalid_values(kwargs):
    with pytest.raises(EltdxConfigError):
        EltdxParserConfig(**kwargs)


def test_parser_config_normalizes_and_dedupes_codes():
    config = EltdxParserConfig(codes=["SSE.600000", "sh600000", "SZSE.000001"])
    assert config.codes == ("SSE.600000", "SZSE.000001")
    assert config.required_pool_size() == 1
    many = EltdxParserConfig(codes=["SSE.%06d" % index for index in range(250)])
    assert many.required_pool_size() == 3
    assert EltdxParserConfig(codes=[]).required_pool_size() == 1


def test_parser_kwargs_are_frozen():
    config = EltdxParserConfig(codes=["SSE.600000"])
    kwargs = config.parser_kwargs()
    assert kwargs["codes"] == ["SSE.600000"]
    assert kwargs["config"] is config
    assert set(kwargs) == {
        "codes",
        "timeout",
        "pool_size",
        "lot_size",
        "sec_type",
        "allow_bj",
        "allow_convertible_bond",
        "config",
    }
    assert config.to_dict()["parser_id"] == "eltdx"


def test_parse_parser_config_supports_frozen_shapes():
    by_key = parse_parser_config({"eltdx": {"codes": ["SSE.600000"], "timeout": 1.5}})
    assert by_key.timeout == 1.5
    assert by_key.codes == ("SSE.600000",)

    by_list = parse_parser_config({"mdparsers": [{"id": "other"}, {"name": "eltdx", "pool_size": 3}]})
    assert by_list.parser_id == "eltdx"
    assert by_list.pool_size == 3

    by_bare = parse_parser_config({"codes": ["sh600000"], "lot_size": 100})
    assert by_bare.codes == ("SSE.600000",)

    with_aliases = parse_parser_config({"eltdx": {"name": "eltdx", "pool": 4}})
    assert with_aliases.pool_size == 4


def test_parse_parser_config_rejects_ambiguous_or_missing():
    with pytest.raises(EltdxConfigError):
        parse_parser_config({"mdparsers": [{"id": "eltdx"}, {"id": "eltdx"}]})
    with pytest.raises(EltdxConfigError):
        parse_parser_config({"mdparsers": [{"id": "other"}]})
    with pytest.raises(EltdxConfigError):
        parse_parser_config({"mdparsers": "bad"})
    with pytest.raises(EltdxConfigError):
        parse_parser_config({"eltdx": {"codes": []}}, parser_id="eltdx2")
    with pytest.raises(EltdxConfigError):
        parse_parser_config({"id": "other", "codes": []})
    with pytest.raises(EltdxConfigError):
        parse_parser_config(None)
    with pytest.raises(EltdxConfigError):
        parse_parser_config([{"id": "eltdx"}])


def test_unknown_keys_go_to_extras_and_enabled_is_inherited():
    config = parse_parser_config({"eltdx": {"codes": [], "servers": ["127.0.0.1:7709"], "enabled": True}})
    assert config.extras["servers"] == ["127.0.0.1:7709"]
    disabled = parse_parser_config({"enabled": False, "eltdx": {"codes": []}})
    assert disabled.enabled is False


def test_load_parser_config_from_yaml(tmp_path):
    path = tmp_path / "eltdx.yaml"
    path.write_text(
        yaml.safe_dump({"eltdx": {"codes": ["SSE.600000"], "timeout": 2.0, "pool_size": 2}}, allow_unicode=True),
        encoding="utf-8",
    )
    config = load_parser_config(path)
    assert config.timeout == 2.0
    assert config.source == str(path)
    with pytest.raises(EltdxConfigError):
        load_parser_config(tmp_path / "missing.yaml")


def test_build_from_config_passes_frozen_kwargs():
    config = EltdxParserConfig(codes=["SSE.600000"], timeout=2.5)
    parser = build_from_config(_FakeParser, config)
    assert parser.parser_id == "eltdx"
    assert parser.kwargs["codes"] == ["SSE.600000"]
    assert parser.kwargs["timeout"] == 2.5
    assert parser.kwargs["config"] is config

    disabled = EltdxParserConfig(enabled=False)
    with pytest.raises(EltdxConfigError):
        build_from_config(_FakeParser, disabled)


def test_cli_and_dataset_contract_constants():
    assert HISTORY_PERIOD_MAP == {"1m": "m1", "5m": "m5", "day": "d"}
    assert F10_DATASETS == ("profile", "financial", "dividend", "theme", "announcement")
    assert HISTORY_CLI_MODULE == "wtpy.apps.EltdxHistory"
    assert F10_CLI_MODULE == "wtpy.apps.eltdx_f10.cli"
    assert HISTORY_REPORT_SCHEMA == "eltdx.history.report.v1"
    assert F10_REPORT_SCHEMA == "eltdx.f10.report.v1"
    assert (CLI_EXIT_OK, CLI_EXIT_USAGE, CLI_EXIT_FAILURE) == (0, 2, 3)
    assert CLI_EXIT_CODES == {"ok": 0, "usage": 2, "failure": 3}
    assert DEFAULT_CONFIG_PATH == "/etc/wtpy/datakit/eltdx.yaml"
    assert ELTDX_CONFIG_ENV == "WTPY_ELTDX_CONFIG"
    assert ELTDX_DATA_ROOT_ENV == "WTPY_ELTDX_DATA_ROOT"


def test_storage_layout_and_raw_json_paths(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root")
    assert storage.root == str((tmp_path / "root").resolve())
    assert storage.db_path == os.path.join(storage.root, DB_FILENAME)
    assert storage.backups_dir.endswith(BACKUPS_DIRNAME)
    assert storage.ensure() is storage
    for directory in (storage.root, storage.raw_dir, storage.attachments_dir, storage.backups_dir, storage.state_dir):
        assert os.path.isdir(directory)
    digest = "a" * 64
    raw_path = storage.raw_json_path("profile", "SSE.600000", digest)
    assert raw_path == os.path.join(storage.raw_dir, "profile", "SSE_600000", digest + ".json")
    with pytest.raises(EltdxConfigError):
        storage.raw_json_path("profile", "SSE.600000", "short")
    with pytest.raises(EltdxConfigError):
        EltdxStorage.from_root(tmp_path / "root", db_filename="data.db")
    assert storage.as_dict()["db_path"] == storage.db_path


def test_resolve_data_root_precedence(tmp_path):
    env = {ELTDX_DATA_ROOT_ENV: str(tmp_path / "from_env")}
    assert resolve_data_root(None, environ=env) == str((tmp_path / "from_env").resolve())
    assert resolve_data_root(str(tmp_path / "explicit"), environ=env) == str((tmp_path / "explicit").resolve())
    default = resolve_data_root(None, environ={})
    assert os.path.isabs(default)
    assert default.endswith("eltdx_data")
    with pytest.raises(EltdxConfigError):
        resolve_data_root("   ", environ={})


def test_schema_is_idempotent_and_complete(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    conn = sqlite_connect(storage.db_path)
    try:
        assert SQLITE_PRAGMAS["journal_mode"] == "WAL"
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert SCHEMA_VERSION == 2
        assert apply_schema(conn) == SCHEMA_VERSION
        assert apply_schema(conn) == SCHEMA_VERSION
        assert schema_version_of(conn) == 2
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert set(F10_TABLES) <= tables
        meta = dict(conn.execute("SELECT key, value FROM schema_meta").fetchall())
        assert meta["eltdx_requirement"] == ELTDX_REQUIREMENT
        assert meta["eltdx_commit"] == ELTDX_COMMIT_PIN
        assert meta[LEGACY_ADJ_FACTOR_MARKER_KEY] == LEGACY_ADJ_FACTOR_MARKER_VALUE
        assert ADJ_FACTOR_EVENT_TABLE in tables
        assert ADJ_FACTOR_LEGACY_TABLE in tables
        assert len(schema_statements()) >= len(F10_TABLES)
        assert all(statement.strip().upper().startswith(("CREATE",)) for statement in schema_statements())
    finally:
        conn.close()


def test_schema_rejects_newer_database(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    conn = sqlite_connect(storage.db_path)
    try:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '99')")
        conn.commit()
    finally:
        conn.close()
    conn = sqlite_connect(storage.db_path)
    try:
        with pytest.raises(EltdxConfigError):
            apply_schema(conn)
    finally:
        conn.close()


def test_readonly_connection_cannot_write(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    writer = sqlite_connect(storage.db_path)
    apply_schema(writer)
    writer.close()
    reader = sqlite_connect(storage.db_path, readonly=True)
    try:
        assert reader.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            reader.execute("INSERT INTO schema_meta (key, value) VALUES ('x', 'y')")
    finally:
        reader.close()


def test_transaction_commits_rolls_back_and_handles_nesting(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    conn = sqlite_connect(storage.db_path)
    try:
        apply_schema(conn)
        with transaction(conn):
            conn.execute("INSERT INTO schema_meta (key, value) VALUES ('k1', 'v1')")
            with transaction(conn):
                conn.execute("INSERT INTO schema_meta (key, value) VALUES ('k2', 'v2')")
        rows = dict(conn.execute("SELECT key, value FROM schema_meta").fetchall())
        assert rows["k1"] == "v1" and rows["k2"] == "v2"

        with pytest.raises(RuntimeError):
            with transaction(conn):
                conn.execute("INSERT INTO schema_meta (key, value) VALUES ('k3', 'v3')")
                raise RuntimeError("boom")
        rows = dict(conn.execute("SELECT key, value FROM schema_meta").fetchall())
        assert "k3" not in rows
        assert not conn.in_transaction
    finally:
        conn.close()


def test_writer_lock_is_single_writer(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    first = EltdxWriterLock(storage.lock_path)
    second = EltdxWriterLock(storage.lock_path)
    first.acquire()
    try:
        assert first.held is True
        first.acquire()  # 幂等
        with pytest.raises(EltdxWriterBusyError):
            second.acquire()
        with pytest.raises(EltdxWriterBusyError):
            second.acquire()
    finally:
        first.release()
    second.acquire()
    second.release()
    assert first.held is False
    with EltdxWriterLock(storage.lock_path):
        pass
    assert os.path.isfile(storage.lock_path)


def test_backup_and_restore_round_trip(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    conn = sqlite_connect(storage.db_path)
    try:
        apply_schema(conn)
        with transaction(conn):
            conn.execute(
                "INSERT INTO f10_profile (security, market, code, name, payload_json, content_hash, source_version, fetched_ts, updated_ts) "
                "VALUES ('SSE.600000', 'sh', '600000', '示例股份', '{}', ?, 'eltdx-3.3.7', 1, 1)",
                ("b" * 64,),
            )
    finally:
        conn.close()

    backup_path = os.path.join(storage.backups_dir, "f10-20261127.sqlite3")
    info = backup_database(storage.db_path, backup_path)
    assert info["bytes"] > 0
    assert len(info["sha256"]) == 64
    assert info["schema_version"] == SCHEMA_VERSION
    with pytest.raises(EltdxConfigError):
        backup_database(storage.db_path, backup_path)
    with pytest.raises(EltdxConfigError):
        backup_database(storage.db_path, storage.db_path)

    restored = os.path.join(storage.root, "restored.sqlite3")
    restore_info = restore_database(backup_path, restored)
    assert len(restore_info["sha256"]) == 64
    with pytest.raises(EltdxConfigError):
        restore_database(backup_path, restored)
    conn = sqlite_connect(restored, readonly=True)
    try:
        row = conn.execute("SELECT name FROM f10_profile WHERE security='SSE.600000'").fetchone()
        assert row[0] == "示例股份"
        assert schema_version_of(conn) == SCHEMA_VERSION
    finally:
        conn.close()


def test_metadata_pins_are_consistent():
    assert ELTDX_VERSION_PIN == "3.3.7"
    assert ELTDX_REQUIREMENT == "eltdx==3.3.7"
    assert SCHEMA_VERSION == 2
    assert ADJ_FACTOR_EVENT_DATASET == "adj_factor_event"
    assert ADJ_FACTOR_EVENT_SCHEMA == "eltdx.adj_factor_event.v1"


def test_v1_database_migrates_to_v2_without_fabricating_events(tmp_path):
    db_path = tmp_path / "v1.sqlite3"
    conn = sqlite_connect(db_path)
    try:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE adj_factor (security TEXT NOT NULL, trade_date INTEGER NOT NULL, "
            "factor REAL NOT NULL, source_version TEXT NOT NULL, updated_ts INTEGER NOT NULL, "
            "PRIMARY KEY (security, trade_date))"
        )
        conn.execute("INSERT INTO schema_meta (key, value) VALUES ('schema_version', '1')")
        conn.execute("INSERT INTO adj_factor VALUES ('SSE.600000', 20020822, 1.5, 'eltdx:3.3.7', 1)")
        conn.commit()
    finally:
        conn.close()

    conn = sqlite_connect(db_path)
    try:
        assert schema_version_of(conn) == 1
        assert legacy_adj_factor_rows(conn) == 1
        assert migrate_schema(conn) == 2
        assert migrate_schema(conn) == 2
        assert schema_version_of(conn) == 2
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert ADJ_FACTOR_EVENT_TABLE in tables
        # 遗留单因子行原样保留，但绝不伪造 offset=0 的事件行。
        assert legacy_adj_factor_rows(conn) == 1
        assert read_adj_factor_events(conn) == []
        meta = dict(conn.execute("SELECT key, value FROM schema_meta").fetchall())
        assert meta[LEGACY_ADJ_FACTOR_MARKER_KEY] == LEGACY_ADJ_FACTOR_MARKER_VALUE
        assert meta[LEGACY_ADJ_FACTOR_MARKER_KEY + "_rows"] == "1"
    finally:
        conn.close()


def test_adj_factor_events_round_trip_and_are_validated(tmp_path):
    storage = EltdxStorage.from_root(tmp_path / "root").ensure()
    conn = sqlite_connect(storage.db_path)
    try:
        apply_schema(conn)
        with transaction(conn):
            conn.execute(
                "INSERT INTO adj_factor_event (security, event_date, event_time, qfq_scale, qfq_offset, "
                "hfq_scale, hfq_offset, content_hash, source_version, fetched_ts, updated_ts) "
                "VALUES ('SSE.600000', 20020822, 150000, 0.6666, 0.0, 1.5, 0.0, ?, 'eltdx:3.3.7', 1, 1)",
                ("c" * 64,),
            )
            conn.execute(
                "INSERT INTO adj_factor_event (security, event_date, event_time, qfq_scale, qfq_offset, "
                "hfq_scale, hfq_offset, content_hash, source_version, fetched_ts, updated_ts) "
                "VALUES ('SSE.600000', 20260716, 150000, 1.0, -0.35, 1.0, 0.35, ?, 'eltdx:3.3.7', 2, 2)",
                ("d" * 64,),
            )
        rows = read_adj_factor_events(conn, "SSE.600000")
        assert [row["event_date"] for row in rows] == [20020822, 20260716]
        assert rows[0]["hfq_scale"] == 1.5
        assert rows[1]["hfq_offset"] == 0.35
        assert rows[1]["qfq_offset"] == -0.35
        assert rows[0]["security"] == "SSE.600000"
        assert rows[0]["source_version"] == "eltdx:3.3.7"
        assert len(read_adj_factor_events(conn)) == 2
        assert read_adj_factor_events(conn, "SZSE.000001") == []

        with transaction(conn):
            conn.execute("UPDATE adj_factor_event SET hfq_offset='not-a-number' WHERE event_date=20260716")
        with pytest.raises(EltdxAdjustmentError) as excinfo:
            read_adj_factor_events(conn, "SSE.600000")
        assert excinfo.value.detail["event_date"] == 20260716
        assert excinfo.value.detail["security"] == "SSE.600000"
    finally:
        conn.close()


def test_read_adj_factor_events_requires_event_table(tmp_path):
    db_path = tmp_path / "empty.sqlite3"
    conn = sqlite_connect(db_path)
    try:
        assert legacy_adj_factor_rows(conn) == 0
        with pytest.raises(EltdxConfigError) as excinfo:
            read_adj_factor_events(conn)
        assert excinfo.value.code == "eltdx.storage"
    finally:
        conn.close()
