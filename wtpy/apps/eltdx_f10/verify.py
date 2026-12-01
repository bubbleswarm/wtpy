"""F10 数据库一致性校验（T04）。

verify 只读：使用 file:...?mode=ro + query_only 连接，不切换 journal_mode，也不写
任何行。检查项：

1. 数据库文件存在，PRAGMA integrity_check = ok；
2. schema_version 与本代码一致（高于代码版本视为失败，禁止静默降级）；
3. 冻结 schema 的 F10 表齐全；
4. 每行 payload_json 是确定性 JSON，且 content_hash 可由它重算；
5. raw JSON 文件按 (dataset, security, content_hash) 存在，SHA-256 与行一致；
6. 财务/权息/题材的派生主键可由业务主键重算；
7. 附件索引相对路径合法；可选要求文件存在且哈希一致（索引样本可能只登记元数据）；
8. adj_factor（v1 遗留）的因子是有限正数，并报告弃用与行数；
9. adj_factor_event 的四元组有限/scale 为正、event_time 合法、content_hash 与 raw
   JSON 一致；
10. 每个有复权事件的证券能否用 WT 乘法通道（全部 hfq_offset=0）表达，写成
    loader 可用性报告；非零 offset 只报告、不算数据损坏。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from wtpy.apps.EltdxCommon import (
    ADJUSTMENT_ZERO_TOLERANCE,
    AdjustmentFactor,
    EltdxAdjustmentError,
    canonical_json,
    sha256_file,
    sha256_hex,
    wt_multiplicative_series,
)
from wtpy.apps.EltdxConfig import (
    ADJ_FACTOR_EVENT_TABLE,
    F10_TABLES,
    SCHEMA_VERSION,
    EltdxStorage,
    legacy_adj_factor_rows,
    schema_version_of,
    sqlite_connect,
)

from .attachments import attachment_path
from .models import ADJ_EVENT_DATASET, DATASET_SPECS, record_id_for

__all__ = ["VERIFY_SCHEMA", "verify_database", "verify_store"]

VERIFY_SCHEMA = "eltdx.f10.verify.v1"

#: 有派生主键的数据集；公告优先使用上游 id，因此不参与重算。
_DERIVED_ID_DATASETS = ("financial", "dividend", "theme")


def _check(checks: list[dict[str, Any]], name: str, ok: bool, **detail: Any) -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


def verify_database(
    storage: EltdxStorage,
    *,
    require_attachment_files: bool = False,
    check_raw: bool = True,
    clock: Any = None,
) -> dict[str, Any]:
    """校验一个 F10 数据根目录；返回可直接写进 CLI 报告的结果字典。"""
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}
    raw_stats = {"checked": 0, "missing": 0, "mismatched": 0}
    attachment_stats = {"checked": 0, "missing": 0, "mismatched": 0}
    checked_ts = int((clock or time.time)())

    if not _check(checks, "database_exists", os.path.isfile(storage.db_path), db_path=storage.db_path):
        return _result(False, checks, warnings, counts, raw_stats, attachment_stats, checked_ts, storage)

    conn = sqlite_connect(storage.db_path, readonly=True)
    try:
        integrity = [str(row[0]).lower() for row in conn.execute("PRAGMA integrity_check").fetchall()]
        _check(checks, "integrity_check", bool(integrity) and all(item == "ok" for item in integrity), result=integrity)
        version = schema_version_of(conn)
        _check(
            checks,
            "schema_version",
            version == SCHEMA_VERSION,
            found=version,
            expected=SCHEMA_VERSION,
        )
        existing = {
            str(row[0])
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        missing_tables = [table for table in F10_TABLES if table not in existing]
        _check(checks, "tables_present", not missing_tables, missing=missing_tables)
        for spec in DATASET_SPECS.values():
            rows = conn.execute("SELECT * FROM %s" % (spec.table,)).fetchall()
            counts[spec.dataset] = len(rows)
            _verify_rows(checks, spec, rows, storage, raw_stats, check_raw=check_raw)
        attachment_rows = conn.execute("SELECT * FROM f10_attachment").fetchall()
        counts["attachment"] = len(attachment_rows)
        _verify_attachments(
            checks,
            warnings,
            attachment_rows,
            storage,
            attachment_stats,
            require_attachment_files=require_attachment_files,
        )
        factor_rows = conn.execute("SELECT security, trade_date, factor FROM adj_factor").fetchall()
        counts["adj_factor"] = len(factor_rows)
        bad_factors = [
            "%s@%s" % (row[0], row[1])
            for row in factor_rows
            if not _finite_positive(row[2])
        ]
        _check(checks, "adj_factor_values", not bad_factors, invalid=bad_factors[:20], invalid_count=len(bad_factors))
        _check(
            checks,
            "adj_factor_deprecated",
            True,
            legacy_rows=len(factor_rows),
            marker="adj_factor 为 v1 单因子表，已弃用；loader 只读 adj_factor_event",
        )
        legacy_rows = legacy_adj_factor_rows(conn)
        if factor_rows:
            warnings.append(
                "数据库仍有 %d 行 v1 遗留 adj_factor，已弃用且不参与 loader；请从上游重新采集四元组"
                % (len(factor_rows),)
            )
        event_rows = conn.execute(
            "SELECT * FROM %s ORDER BY security, event_date" % (ADJ_FACTOR_EVENT_TABLE,)
        ).fetchall()
        counts[ADJ_EVENT_DATASET] = len(event_rows)
        event_raw = {"checked": 0, "missing": 0, "mismatched": 0}
        loader = _verify_adj_events(
            checks,
            warnings,
            event_rows,
            storage,
            event_raw,
            check_raw=check_raw,
            legacy_rows=legacy_rows,
        )
        state_rows = conn.execute("SELECT * FROM ingestion_state").fetchall()
        counts["ingestion_state"] = len(state_rows)
        failed_states = [row["dataset"] for row in state_rows if row["error_code"]]
        if failed_states:
            warnings.append("ingestion_state 中仍有失败记录：%s" % (sorted(set(failed_states)),))
    finally:
        conn.close()
    ok = all(check["ok"] for check in checks)
    return _result(
        ok,
        checks,
        warnings,
        counts,
        raw_stats,
        attachment_stats,
        checked_ts,
        storage,
        event_raw=event_raw,
        loader=loader,
    )


def verify_store(store: Any, **kwargs: Any) -> dict[str, Any]:
    """对已打开的 F10Store 执行同一套只读校验。"""
    return verify_database(store.storage, **kwargs)


def _result(
    ok: bool,
    checks: list[dict[str, Any]],
    warnings: list[str],
    counts: dict[str, int],
    raw_stats: dict[str, int],
    attachment_stats: dict[str, int],
    checked_ts: int,
    storage: EltdxStorage,
    *,
    event_raw: dict[str, int] | None = None,
    loader: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": VERIFY_SCHEMA,
        "ok": bool(ok),
        "db_path": storage.db_path,
        "root": storage.root,
        "checked_ts": checked_ts,
        "counts": counts,
        "raw": dict(raw_stats),
        "adj_factor_event_raw": dict(event_raw or {}),
        "attachments": dict(attachment_stats),
        "loader": loader or {"available": False, "reason": "no_database"},
        "checks": checks,
        "warnings": warnings,
    }


def _verify_adj_events(
    checks: list[dict[str, Any]],
    warnings: list[str],
    rows: list[Any],
    storage: EltdxStorage,
    stats: dict[str, int],
    *,
    check_raw: bool,
    legacy_rows: int,
) -> dict[str, Any]:
    """校验复权事件四元组，并给出 WT 乘法通道可用性报告。"""
    invalid: list[str] = []
    bad_time: list[str] = []
    missing_raw: list[str] = []
    bad_raw: list[str] = []
    security_labels: list[str] = []
    grouped: dict[str, list[AdjustmentFactor]] = {}
    nonzero = 0
    for row in rows:
        label = "%s@%s" % (row["security"], row["event_date"])
        security = str(row["security"])
        try:
            factor = AdjustmentFactor(
                event_date=int(row["event_date"]),
                event_time=int(row["event_time"]),
                qfq_scale=float(row["qfq_scale"]),
                qfq_offset=float(row["qfq_offset"]),
                hfq_scale=float(row["hfq_scale"]),
                hfq_offset=float(row["hfq_offset"]),
            )
        except Exception:
            invalid.append(label)
            continue
        if not 0 <= factor.event_time <= 235959:
            bad_time.append(label)
        if abs(factor.hfq_offset) > ADJUSTMENT_ZERO_TOLERANCE:
            nonzero += 1
        grouped.setdefault(security, []).append(factor)
        if security not in security_labels:
            security_labels.append(security)
        if check_raw:
            stats["checked"] += 1
            path = storage.raw_json_path(ADJ_EVENT_DATASET, security, row["content_hash"])
            if not os.path.isfile(path):
                stats["missing"] += 1
                missing_raw.append(label)
                continue
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    payload = json.load(handle)
            except (OSError, ValueError):
                stats["mismatched"] += 1
                bad_raw.append(label)
                continue
            try:
                digest = sha256_hex(canonical_json(payload))
            except Exception:
                digest = None
            if digest != row["content_hash"] or sha256_file(path) != row["content_hash"]:
                stats["mismatched"] += 1
                bad_raw.append(label)
    _check(checks, "adj_factor_event.values", not invalid, invalid=invalid[:20], invalid_count=len(invalid))
    _check(checks, "adj_factor_event.event_time", not bad_time, invalid=bad_time[:20])
    if check_raw:
        _check(
            checks,
            "adj_factor_event.raw_json",
            not missing_raw and not bad_raw,
            missing=missing_raw[:20],
            mismatched=bad_raw[:20],
        )
    securities: dict[str, dict[str, Any]] = {}
    for security in security_labels:
        try:
            wt_multiplicative_series(grouped[security], security=security)
        except EltdxAdjustmentError as exc:
            securities[security] = {
                "representable": False,
                "reason": exc.detail.get("reason"),
                "detail": dict(exc.detail),
            }
        else:
            securities[security] = {"representable": True, "reason": None}
    available = bool(rows) and all(item["representable"] for item in securities.values())
    reason = None
    if not rows:
        reason = "legacy_single_factor" if legacy_rows else "no_events"
    elif not available:
        reason = "offset_not_representable"
    if nonzero:
        warnings.append(
            "有 %d 条复权事件 hfq_offset 非零：load_adj_factors 会显式拒绝（eltdx.adj），"
            "这些证券必须走 load_final_his_bars 精确复权" % (nonzero,)
        )
    if legacy_rows:
        warnings.append("v1 adj_factor 仍有 %d 行遗留数据（已弃用，不参与 loader）" % (legacy_rows,))
    return {
        "available": available,
        "reason": reason,
        "events": len(rows),
        "nonzero_offset_events": nonzero,
        "legacy_rows": legacy_rows,
        "securities": securities,
    }


def _verify_rows(
    checks: list[dict[str, Any]],
    spec: Any,
    rows: list[Any],
    storage: EltdxStorage,
    raw_stats: dict[str, int],
    *,
    check_raw: bool,
) -> None:
    hash_mismatch: list[str] = []
    non_canonical: list[str] = []
    id_mismatch: list[str] = []
    missing_raw: list[str] = []
    bad_raw: list[str] = []
    for row in rows:
        payload_json = row["payload_json"]
        content_hash = row["content_hash"]
        if sha256_hex(payload_json) != content_hash:
            hash_mismatch.append(_row_label(spec, row))
            continue
        try:
            payload = json.loads(payload_json)
            canonical = canonical_json(payload)
        except Exception:
            non_canonical.append(_row_label(spec, row))
            continue
        if canonical != payload_json:
            non_canonical.append(_row_label(spec, row))
        if spec.dataset in _DERIVED_ID_DATASETS:
            key = tuple(row[column] for column in spec.key_columns)
            if record_id_for(spec.dataset, key) != row[spec.id_column]:
                id_mismatch.append(_row_label(spec, row))
        if check_raw:
            raw_stats["checked"] += 1
            path = storage.raw_json_path(spec.dataset, row["security"], content_hash)
            if not os.path.isfile(path):
                raw_stats["missing"] += 1
                missing_raw.append(path)
            elif sha256_file(path) != content_hash:
                raw_stats["mismatched"] += 1
                bad_raw.append(path)
    _check(checks, "%s.content_hash" % (spec.dataset,), not hash_mismatch, dataset=spec.dataset, bad=hash_mismatch[:20])
    _check(
        checks,
        "%s.payload_json" % (spec.dataset,),
        not non_canonical,
        dataset=spec.dataset,
        bad=non_canonical[:20],
    )
    if spec.dataset in _DERIVED_ID_DATASETS:
        _check(
            checks,
            "%s.record_id" % (spec.dataset,),
            not id_mismatch,
            dataset=spec.dataset,
            bad=id_mismatch[:20],
        )
    if check_raw:
        _check(
            checks,
            "%s.raw_json" % (spec.dataset,),
            not missing_raw and not bad_raw,
            dataset=spec.dataset,
            missing=missing_raw[:20],
            mismatched=bad_raw[:20],
        )


def _verify_attachments(
    checks: list[dict[str, Any]],
    warnings: list[str],
    rows: list[Any],
    storage: EltdxStorage,
    stats: dict[str, int],
    *,
    require_attachment_files: bool,
) -> None:
    missing: list[str] = []
    mismatched: list[str] = []
    invalid: list[str] = []
    for row in rows:
        digest = row["sha256"]
        stats["checked"] += 1
        try:
            path = attachment_path(storage, row["rel_path"])
        except Exception:
            invalid.append("%s: %s" % (digest, row["rel_path"]))
            continue
        if not os.path.isfile(path):
            stats["missing"] += 1
            missing.append(row["rel_path"])
            continue
        if sha256_file(path) != digest:
            stats["mismatched"] += 1
            mismatched.append(row["rel_path"])
    _check(checks, "attachment.rel_path", not invalid, invalid=invalid[:20])
    if require_attachment_files:
        _check(
            checks,
            "attachment.files",
            not missing and not mismatched,
            missing=missing[:20],
            mismatched=mismatched[:20],
        )
    else:
        _check(checks, "attachment.files", not mismatched, mismatched=mismatched[:20])
        if missing:
            warnings.append(
                "有 %d 个附件只有索引、文件未落盘（未要求文件存在）：%s"
                % (len(missing), missing[:5])
            )


def _row_label(spec: Any, row: Any) -> str:
    return "%s:%s" % (spec.dataset, row[spec.id_column])


def _finite_positive(value: Any) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return number == number and number not in (float("inf"), float("-inf")) and number > 0
