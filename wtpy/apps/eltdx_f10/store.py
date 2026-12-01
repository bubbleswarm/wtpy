"""F10 SQLite 访问层：单写入者、事务、幂等 upsert 与 ingestion_state（T04）。

严格复用 T01 冻结的存储契约（wtpy.apps.EltdxConfig）：

* 连接 PRAGMA、只读 URI、BEGIN IMMEDIATE 事务、schema 版本检查都由 T01 提供；
* 单写入者由 EltdxWriterLock 强制，第二个进程快速失败（eltdx.writer_busy）；
* 表名、业务主键和列名直接来自冻结 schema，本模块不新增列，也不改 DDL。

幂等语义：

* content_hash 相同且常用列相同 -> duplicate（不写行，updated_ts 保持稳定）；
* 只有 source_version 不同 -> metadata（刷新来源版本与 updated_ts）；
* 内容或常用列变化 -> updated（保留业务主键，替换 payload）。

原始 JSON 按 (dataset, security, content_hash) 内容寻址写入 raw 目录，与数据库行
一一对应，重复导入不会产生重复文件。
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import time
from dataclasses import replace
from typing import Any, Iterable, Mapping

from wtpy.apps.EltdxCommon import (
    ELTDX_REQUIREMENT,
    EltdxConfigError,
    EltdxError,
    write_json_atomic,
)
from wtpy.apps.EltdxConfig import (
    ADJ_FACTOR_EVENT_TABLE,
    F10_REPORT_SCHEMA,
    F10_TABLES,
    EltdxStorage,
    EltdxWriterLock,
    apply_schema,
    sqlite_connect,
    transaction as _transaction,
)

from .attachments import ATTACHMENT_DATASET, normalize_attachment
from .models import (
    ADJ_EVENT_DATASET,
    ADJ_FACTOR_DATASET,
    DATASET_SPECS,
    AdjEventRecord,
    AdjFactorRecord,
    DatasetSpec,
    F10Record,
    build_adj_factor,
    build_adj_factor_event,
    build_record,
    dataset_spec,
    resolve_timestamp,
)

__all__ = ["F10Store", "COUNT_KEYS"]

#: 每次 ingest 报告都使用的计数键，便于 CLI/QA 统一解析。
COUNT_KEYS = ("added", "updated", "duplicate", "metadata", "failed", "missing")


def _ordered_unique(names: Iterable[str]) -> tuple[str, ...]:
    ordered: list[str] = []
    for name in names:
        if name not in ordered:
            ordered.append(name)
    return tuple(ordered)


def _write_columns(spec: DatasetSpec) -> tuple[str, ...]:
    return _ordered_unique(
        spec.key_columns
        + (spec.id_column,)
        + spec.common_columns
        + ("payload_json", "content_hash", "source_version", "fetched_ts", "updated_ts")
    )


def _update_columns(spec: DatasetSpec) -> tuple[str, ...]:
    return _ordered_unique(
        spec.common_columns
        + ("payload_json", "content_hash", "source_version", "fetched_ts", "updated_ts")
    )


_INSERT_COLUMNS = {name: _write_columns(spec) for name, spec in DATASET_SPECS.items()}
_UPDATE_COLUMNS = {name: _update_columns(spec) for name, spec in DATASET_SPECS.items()}


def _empty_counts() -> dict[str, int]:
    return {key: 0 for key in COUNT_KEYS}


def _same(existing: Any, value: Any) -> bool:
    if existing is None or value is None:
        return existing is None and value is None
    if isinstance(existing, (int, float)) and isinstance(value, (int, float)):
        return float(existing) == float(value)
    return existing == value


class F10Store:
    """F10 数据库句柄。

    写模式会持有数据根目录的写入锁并执行幂等 schema；只读模式使用
    file:...?mode=ro + query_only，不切换 journal_mode，也不创建文件。
    """

    def __init__(
        self,
        storage: EltdxStorage,
        conn: sqlite3.Connection,
        *,
        readonly: bool,
        lock: EltdxWriterLock | None = None,
        clock: Any = None,
    ) -> None:
        self._storage = storage
        self._conn = conn
        self._readonly = readonly
        self._lock = lock
        self._clock = clock or time.time
        self._closed = False

    # ------------------------------------------------------------------
    # 打开与关闭
    # ------------------------------------------------------------------
    @classmethod
    def open(
        cls,
        root: Any = None,
        *,
        environ: Mapping[str, str] | None = None,
        db_path: Any = None,
        readonly: bool = False,
        create: bool = True,
        timeout_sec: float = 30.0,
        lock_timeout: float = 0.0,
        clock: Any = None,
    ) -> 'F10Store':
        storage = EltdxStorage.from_root(root, environ=environ)
        if db_path is not None:
            storage = replace(storage, db_path=os.path.abspath(os.fspath(db_path)))
        if os.path.basename(storage.db_path) == "data.db":
            raise EltdxConfigError(
                "禁止复用监控 data.db；F10 必须使用独立数据库文件",
                code="eltdx.storage",
                detail={"db_path": storage.db_path},
            )
        if readonly:
            if not os.path.isfile(storage.db_path):
                raise EltdxConfigError(
                    "F10 数据库不存在：%s" % (storage.db_path,),
                    code="eltdx.storage",
                    detail={"db_path": storage.db_path},
                )
            conn = sqlite_connect(storage.db_path, readonly=True, timeout_sec=timeout_sec)
            return cls(storage, conn, readonly=True, clock=clock)
        if not create and not os.path.isfile(storage.db_path):
            raise EltdxConfigError(
                "F10 数据库不存在且 create=False：%s" % (storage.db_path,),
                code="eltdx.storage",
                detail={"db_path": storage.db_path},
            )
        storage.ensure()
        lock = EltdxWriterLock(storage.lock_path, timeout=float(lock_timeout))
        lock.acquire()
        try:
            conn = sqlite_connect(storage.db_path, timeout_sec=timeout_sec)
            apply_schema(conn)
        except BaseException:
            lock.release()
            raise
        return cls(storage, conn, readonly=False, lock=lock, clock=clock)

    @property
    def storage(self) -> EltdxStorage:
        return self._storage

    @property
    def db_path(self) -> str:
        return self._storage.db_path

    @property
    def readonly(self) -> bool:
        return self._readonly

    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._conn.close()
        finally:
            if self._lock is not None:
                self._lock.release()
                self._lock = None

    def __enter__(self) -> 'F10Store':
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def require_writable(self) -> None:
        if self._readonly:
            raise EltdxConfigError(
                "只读打开的 F10 数据库不允许写入",
                code="eltdx.storage",
                detail={"db_path": self._storage.db_path},
            )

    def now(self) -> int:
        return int(self._clock())

    @contextlib.contextmanager
    def transaction(self, *, immediate: bool = True) -> Any:
        """BEGIN IMMEDIATE 事务；嵌套时复用外层事务（由 T01 保证）。"""
        self.require_writable()
        with _transaction(self._conn, immediate=immediate) as conn:
            yield conn

    # ------------------------------------------------------------------
    # F10 数据集写入
    # ------------------------------------------------------------------
    def ingest(
        self,
        dataset: str,
        records: Iterable[Any],
        *,
        source_version: str | None = None,
        fetched_ts: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """把一个文档的记录写入指定数据集，全部成功或全部回滚。"""
        spec = dataset_spec(dataset)
        self.require_writable()
        started = self.now()
        timestamp = resolve_timestamp(fetched_ts if fetched_ts is not None else started, field="fetched_ts")
        items = list(records)
        counts = _empty_counts()
        try:
            built = [
                build_record(
                    spec.dataset,
                    raw,
                    source_version=source_version,
                    fetched_ts=timestamp,
                )
                for raw in items
            ]
        except EltdxError as exc:
            counts["failed"] = len(items) or 1
            self.mark_failure(
                spec.dataset,
                "",
                exc.code,
                source_version=source_version,
                cursor=cursor,
                attempted_ts=timestamp,
            )
            raise
        raw_written = 0
        securities = sorted({record.security for record in built})
        version = built[0].source_version if built else (source_version or ELTDX_REQUIREMENT)
        with _transaction(self._conn):
            for record in built:
                raw_written += self._write_raw(record)
                counts[self._upsert(self._conn, spec, record, timestamp)] += 1
                self._state_ok(self._conn, spec.dataset, record.security, timestamp, record.source_version)
            self._state_ok(self._conn, spec.dataset, "", timestamp, version, cursor=cursor)
        return self._report(
            spec,
            counts,
            started_ts=started,
            finished_ts=self.now(),
            source_version=version,
            securities=securities,
            extra={"raw_files_written": raw_written, "cursor": cursor},
        )

    def ingest_adj_factors(
        self,
        records: Iterable[Any],
        *,
        source_version: str | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """写入除权因子表，主键 (security, trade_date)。"""
        self.require_writable()
        started = self.now()
        timestamp = resolve_timestamp(started, field="updated_ts")
        items = list(records)
        counts = _empty_counts()
        try:
            built = [build_adj_factor(raw, source_version=source_version) for raw in items]
        except EltdxError as exc:
            counts["failed"] = len(items) or 1
            self.mark_failure(
                ADJ_FACTOR_DATASET,
                "",
                exc.code,
                source_version=source_version,
                cursor=cursor,
                attempted_ts=timestamp,
            )
            raise
        securities = sorted({record.security for record in built})
        version = built[0].source_version if built else (source_version or ELTDX_REQUIREMENT)
        with _transaction(self._conn):
            for record in built:
                counts[self._upsert_adj_factor(self._conn, record, timestamp)] += 1
                self._state_ok(self._conn, ADJ_FACTOR_DATASET, record.security, timestamp, record.source_version)
            self._state_ok(self._conn, ADJ_FACTOR_DATASET, "", timestamp, version, cursor=cursor)
        spec = DatasetSpec(
            dataset=ADJ_FACTOR_DATASET,
            table="adj_factor",
            id_column="security",
            key_columns=("security", "trade_date"),
            common_columns=("trade_date", "factor"),
        )
        return self._report(
            spec,
            counts,
            started_ts=started,
            finished_ts=self.now(),
            source_version=version,
            securities=securities,
            extra={"cursor": cursor},
        )

    # ------------------------------------------------------------------
    # 复权事件（schema v2：前/后复权 scale+offset 四元组）
    # ------------------------------------------------------------------
    def ingest_adj_factor_events(
        self,
        records: Iterable[Any],
        *,
        source_version: str | None = None,
        cursor: str | None = None,
        anchor_date: Any = None,
        start_date: Any = None,
    ) -> dict[str, Any]:
        """写入 adj_factor_event；四元组缺失由 build_adj_factor_event 直接拒绝。"""
        self.require_writable()
        started = self.now()
        timestamp = resolve_timestamp(started, field="fetched_ts")
        items = list(records)
        counts = _empty_counts()
        try:
            built = [
                build_adj_factor_event(
                    raw,
                    source_version=source_version,
                    fetched_ts=timestamp,
                    anchor_date=anchor_date,
                    start_date=start_date,
                )
                for raw in items
            ]
        except EltdxError as exc:
            counts["failed"] = len(items) or 1
            self.mark_failure(
                ADJ_EVENT_DATASET,
                "",
                exc.code,
                source_version=source_version,
                cursor=cursor,
                attempted_ts=timestamp,
            )
            raise
        securities = sorted({record.security for record in built})
        version = built[0].source_version if built else (source_version or ELTDX_REQUIREMENT)
        raw_written = 0
        with _transaction(self._conn):
            for record in built:
                raw_written += self._write_event_raw(record)
                counts[self._upsert_event(self._conn, record, timestamp)] += 1
                self._state_ok(
                    self._conn, ADJ_EVENT_DATASET, record.security, timestamp, record.source_version
                )
            self._state_ok(self._conn, ADJ_EVENT_DATASET, "", timestamp, version, cursor=cursor)
        spec = DatasetSpec(
            dataset=ADJ_EVENT_DATASET,
            table=ADJ_FACTOR_EVENT_TABLE,
            id_column="security",
            key_columns=("security", "event_date"),
            common_columns=(
                "event_time",
                "qfq_scale",
                "qfq_offset",
                "hfq_scale",
                "hfq_offset",
            ),
        )
        return self._report(
            spec,
            counts,
            started_ts=started,
            finished_ts=self.now(),
            source_version=version,
            securities=securities,
            extra={"raw_files_written": raw_written, "cursor": cursor},
        )

    def adj_factor_events(self, security: str | None = None) -> list[dict[str, Any]]:
        """读取 adj_factor_event 行（测试/QA 用；loader 走 T01 read_adj_factor_events）。"""
        sql = "SELECT * FROM %s" % (ADJ_FACTOR_EVENT_TABLE,)
        params: tuple[Any, ...] = ()
        if security:
            sql += " WHERE security=?"
            params = (security,)
        sql += " ORDER BY security, event_date"
        return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def _write_event_raw(self, record: AdjEventRecord) -> int:
        path = self._storage.raw_json_path(ADJ_EVENT_DATASET, record.security, record.content_hash)
        if os.path.isfile(path):
            return 0
        write_json_atomic(path, record.payload)
        return 1

    def _upsert_event(
        self,
        conn: sqlite3.Connection,
        record: AdjEventRecord,
        updated_ts: int,
    ) -> str:
        existing = conn.execute(
            "SELECT content_hash FROM %s WHERE security=? AND event_date=?"
            % (ADJ_FACTOR_EVENT_TABLE,),
            (record.security, record.event_date),
        ).fetchone()
        if existing is not None and str(existing["content_hash"]) == record.content_hash:
            return "duplicate"
        if existing is None:
            conn.execute(
                "INSERT INTO %s (security, event_date, event_time, qfq_scale, qfq_offset, "
                "hfq_scale, hfq_offset, content_hash, source_version, fetched_ts, updated_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)" % (ADJ_FACTOR_EVENT_TABLE,),
                (
                    record.security,
                    record.event_date,
                    record.event_time,
                    record.qfq_scale,
                    record.qfq_offset,
                    record.hfq_scale,
                    record.hfq_offset,
                    record.content_hash,
                    record.source_version,
                    record.fetched_ts,
                    updated_ts,
                ),
            )
            return "added"
        conn.execute(
            "UPDATE %s SET event_time=?, qfq_scale=?, qfq_offset=?, hfq_scale=?, hfq_offset=?, "
            "content_hash=?, source_version=?, fetched_ts=?, updated_ts=? "
            "WHERE security=? AND event_date=?" % (ADJ_FACTOR_EVENT_TABLE,),
            (
                record.event_time,
                record.qfq_scale,
                record.qfq_offset,
                record.hfq_scale,
                record.hfq_offset,
                record.content_hash,
                record.source_version,
                record.fetched_ts,
                updated_ts,
                record.security,
                record.event_date,
            ),
        )
        return "updated"

    def register_attachments(
        self,
        records: Iterable[Any],
        *,
        fetched_ts: int | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        """写入附件索引行；文件本身由 save_attachment 负责落盘。"""
        self.require_writable()
        started = self.now()
        timestamp = resolve_timestamp(fetched_ts if fetched_ts is not None else started, field="fetched_ts")
        items = list(records)
        counts = _empty_counts()
        try:
            metas = [normalize_attachment(raw, fetched_ts=timestamp) for raw in items]
        except EltdxError as exc:
            counts["failed"] = len(items) or 1
            self.mark_failure(
                ATTACHMENT_DATASET,
                "",
                exc.code,
                cursor=cursor,
                attempted_ts=timestamp,
            )
            raise
        securities = sorted({meta["security"] for meta in metas if meta["security"]})
        with _transaction(self._conn):
            for meta in metas:
                counts[self._write_attachment(self._conn, meta)] += 1
                if meta["security"]:
                    self._state_ok(self._conn, ATTACHMENT_DATASET, meta["security"], timestamp, "")
            self._state_ok(self._conn, ATTACHMENT_DATASET, "", timestamp, "", cursor=cursor)
        spec = DatasetSpec(
            dataset=ATTACHMENT_DATASET,
            table="f10_attachment",
            id_column="sha256",
            key_columns=("sha256",),
            common_columns=("rel_path", "bytes", "media_type", "source_url", "security"),
        )
        return self._report(
            spec,
            counts,
            started_ts=started,
            finished_ts=self.now(),
            source_version=None,
            securities=securities,
            extra={"cursor": cursor},
        )

    def upsert_attachment(self, meta: Mapping[str, Any]) -> str:
        """写入单条附件索引，返回 added/updated/duplicate。"""
        self.require_writable()
        with _transaction(self._conn):
            return self._write_attachment(self._conn, dict(meta))

    # ------------------------------------------------------------------
    # ingestion_state
    # ------------------------------------------------------------------
    def mark_failure(
        self,
        dataset: str,
        security: str,
        error_code: str,
        *,
        source_version: str | None = None,
        cursor: str | None = None,
        attempted_ts: int | None = None,
    ) -> None:
        """记录一次失败尝试；不改写 last_success_ts。"""
        self.require_writable()
        timestamp = resolve_timestamp(
            attempted_ts if attempted_ts is not None else self.now(),
            field="last_attempt_ts",
        )
        with _transaction(self._conn):
            row = self._conn.execute(
                "SELECT dataset FROM ingestion_state WHERE dataset=? AND security=?",
                (dataset, security),
            ).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO ingestion_state "
                    "(dataset, security, last_attempt_ts, last_success_ts, cursor, source_version, error_code, updated_ts) "
                    "VALUES (?, ?, ?, NULL, ?, ?, ?, ?)",
                    (dataset, security, timestamp, cursor, source_version, error_code, timestamp),
                )
            else:
                self._conn.execute(
                    "UPDATE ingestion_state SET last_attempt_ts=?, cursor=COALESCE(?, cursor), "
                    "source_version=COALESCE(?, source_version), error_code=?, updated_ts=? "
                    "WHERE dataset=? AND security=?",
                    (timestamp, cursor, source_version, error_code, timestamp, dataset, security),
                )

    def ingestion_state(self, dataset: str | None = None) -> list[dict[str, Any]]:
        """读取 ingestion_state；按 dataset/security 排序。"""
        if dataset is None:
            rows = self._conn.execute(
                "SELECT * FROM ingestion_state ORDER BY dataset, security"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM ingestion_state WHERE dataset=? ORDER BY security",
                (dataset,),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # 读取与统计
    # ------------------------------------------------------------------
    def counts(self) -> dict[str, int]:
        """返回各表行数；只统计冻结 schema 中的表。"""
        result: dict[str, int] = {}
        for table in F10_TABLES:
            if table == "schema_meta":
                continue
            result[table] = int(
                self._conn.execute("SELECT COUNT(*) FROM %s" % (table,)).fetchone()[0]
            )
        result["total_records"] = sum(
            result[table] for table in result if table.startswith("f10_") or table == "adj_factor"
        )
        return result

    def fetch(self, dataset: str, *, limit: int | None = None) -> list[dict[str, Any]]:
        """读取一个数据集的行，并把 payload_json 解析回 payload。"""
        spec = dataset_spec(dataset)
        sql = "SELECT * FROM %s ORDER BY %s" % (
            spec.table,
            ", ".join(spec.key_columns),
        )
        if limit is not None:
            sql += " LIMIT %d" % (int(limit),)
        rows = self._conn.execute(sql).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item["payload_json"])
            except (TypeError, ValueError):
                item["payload"] = None
            result.append(item)
        return result

    def adj_factor_rows(self, security: str | None = None) -> list[tuple[str, int, float]]:
        """读取除权因子，按证券与交易日排序。"""
        if security:
            rows = self._conn.execute(
                "SELECT security, trade_date, factor FROM adj_factor WHERE security=? ORDER BY trade_date",
                (security,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT security, trade_date, factor FROM adj_factor ORDER BY security, trade_date"
            ).fetchall()
        return [(row[0], int(row[1]), float(row[2])) for row in rows]

    def schema_meta(self) -> dict[str, str]:
        """读取 schema_meta 的键值。"""
        rows = self._conn.execute("SELECT key, value FROM schema_meta ORDER BY key").fetchall()
        return {row[0]: row[1] for row in rows}

    def raw_path(self, dataset: str, security: str, content_hash: str) -> str:
        """返回与数据库行对应的原始 JSON 绝对路径。"""
        return self._storage.raw_json_path(dataset, security, content_hash)

    # ------------------------------------------------------------------
    # 内部实现
    # ------------------------------------------------------------------
    def _report(
        self,
        spec: DatasetSpec,
        counts: Mapping[str, int],
        *,
        started_ts: int,
        finished_ts: int,
        source_version: str | None,
        securities: list[str],
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        report: dict[str, Any] = {
            "schema": F10_REPORT_SCHEMA,
            "dataset": spec.dataset,
            "table": spec.table,
            "db_path": self._storage.db_path,
            "records": sum(counts[key] for key in ("added", "updated", "duplicate", "metadata")),
            "counts": dict(counts),
            "securities": list(securities),
            "source_version": source_version,
            "started_ts": started_ts,
            "finished_ts": finished_ts,
        }
        if extra:
            report.update(dict(extra))
        return report

    def _write_raw(self, record: F10Record) -> int:
        path = self._storage.raw_json_path(record.dataset, record.security, record.content_hash)
        if os.path.isfile(path):
            return 0
        write_json_atomic(path, record.payload)
        return 1

    def _row_values(self, spec: DatasetSpec, record: F10Record, updated_ts: int) -> dict[str, Any]:
        values: dict[str, Any] = dict(zip(spec.key_columns, record.business_key))
        values[spec.id_column] = record.record_id
        values.update(record.columns)
        values.update(
            {
                "payload_json": record.payload_json,
                "content_hash": record.content_hash,
                "source_version": record.source_version,
                "fetched_ts": record.fetched_ts,
                "updated_ts": updated_ts,
            }
        )
        return values

    def _upsert(
        self,
        conn: sqlite3.Connection,
        spec: DatasetSpec,
        record: F10Record,
        updated_ts: int,
    ) -> str:
        where = " AND ".join("%s = ?" % (column,) for column in spec.key_columns)
        existing = conn.execute(
            "SELECT * FROM %s WHERE %s" % (spec.table, where),
            record.business_key,
        ).fetchone()
        values = self._row_values(spec, record, updated_ts)
        if existing is None:
            columns = _INSERT_COLUMNS[spec.dataset]
            conn.execute(
                "INSERT INTO %s (%s) VALUES (%s)"
                % (spec.table, ", ".join(columns), ", ".join("?" * len(columns))),
                [values[column] for column in columns],
            )
            return "added"
        unchanged = existing["content_hash"] == record.content_hash and all(
            _same(existing[column], record.columns[column])
            for column in spec.common_columns
            if column in record.columns
        )
        if unchanged:
            if existing["source_version"] == record.source_version:
                return "duplicate"
            conn.execute(
                "UPDATE %s SET source_version=?, updated_ts=? WHERE %s" % (spec.table, where),
                (record.source_version, updated_ts, *record.business_key),
            )
            return "metadata"
        columns = _UPDATE_COLUMNS[spec.dataset]
        conn.execute(
            "UPDATE %s SET %s WHERE %s"
            % (spec.table, ", ".join(column + "=?" for column in columns), where),
            [values[column] for column in columns] + list(record.business_key),
        )
        return "updated"

    def _upsert_adj_factor(
        self,
        conn: sqlite3.Connection,
        record: AdjFactorRecord,
        updated_ts: int,
    ) -> str:
        row = conn.execute(
            "SELECT factor, source_version FROM adj_factor WHERE security=? AND trade_date=?",
            (record.security, record.trade_date),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO adj_factor (security, trade_date, factor, source_version, updated_ts) "
                "VALUES (?, ?, ?, ?, ?)",
                (record.security, record.trade_date, record.factor, record.source_version, updated_ts),
            )
            return "added"
        if _same(row[0], record.factor):
            if row[1] == record.source_version:
                return "duplicate"
            conn.execute(
                "UPDATE adj_factor SET source_version=?, updated_ts=? WHERE security=? AND trade_date=?",
                (record.source_version, updated_ts, record.security, record.trade_date),
            )
            return "metadata"
        conn.execute(
            "UPDATE adj_factor SET factor=?, source_version=?, updated_ts=? WHERE security=? AND trade_date=?",
            (record.factor, record.source_version, updated_ts, record.security, record.trade_date),
        )
        return "updated"

    def _write_attachment(self, conn: sqlite3.Connection, meta: Mapping[str, Any]) -> str:
        digest = meta["sha256"]
        row = conn.execute("SELECT * FROM f10_attachment WHERE sha256=?", (digest,)).fetchone()
        fields = ("rel_path", "bytes", "media_type", "source_url", "security")
        if row is None:
            conn.execute(
                "INSERT INTO f10_attachment (sha256, rel_path, bytes, media_type, source_url, security, fetched_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    digest,
                    meta["rel_path"],
                    meta["bytes"],
                    meta.get("media_type"),
                    meta.get("source_url"),
                    meta.get("security"),
                    meta.get("fetched_ts") or self.now(),
                ),
            )
            return "added"
        if all(_same(row[field], meta.get(field)) for field in fields):
            return "duplicate"
        conn.execute(
            "UPDATE f10_attachment SET rel_path=?, bytes=?, media_type=?, source_url=?, security=?, fetched_ts=? "
            "WHERE sha256=?",
            (
                meta["rel_path"],
                meta["bytes"],
                meta.get("media_type"),
                meta.get("source_url"),
                meta.get("security"),
                meta.get("fetched_ts") or self.now(),
                digest,
            ),
        )
        return "updated"

    def _state_ok(
        self,
        conn: sqlite3.Connection,
        dataset: str,
        security: str,
        timestamp: int,
        source_version: str | None,
        *,
        cursor: str | None = None,
    ) -> None:
        row = conn.execute(
            "SELECT dataset FROM ingestion_state WHERE dataset=? AND security=?",
            (dataset, security),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO ingestion_state "
                "(dataset, security, last_attempt_ts, last_success_ts, cursor, source_version, error_code, updated_ts) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (dataset, security, timestamp, timestamp, cursor, source_version, timestamp),
            )
        else:
            conn.execute(
                "UPDATE ingestion_state SET last_attempt_ts=?, last_success_ts=?, "
                "cursor=COALESCE(?, cursor), source_version=?, error_code=NULL, updated_ts=? "
                "WHERE dataset=? AND security=?",
                (timestamp, timestamp, cursor, source_version, timestamp, dataset, security),
            )
