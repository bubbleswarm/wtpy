"""eltdx F10 命令行入口（T04）。

    # 生产用法：直接采集真实 F10（eltdx Client/F10Client），默认写五个数据集。
    python -m wtpy.apps.eltdx_f10.cli sync --codes SSE.600000 [,SZSE.000001]
    python -m wtpy.apps.eltdx_f10.cli sync --codes SSE.600000 \
        --dataset financial --source-version 3.3.7 --client-timeout 8

    # 离线/补数用法：把上游 JSON 文档幂等写入（旧入口，保留）。
    python -m wtpy.apps.eltdx_f10.cli sync --input <json> [--input ...] [--dataset NAME]

    python -m wtpy.apps.eltdx_f10.cli backup [--destination PATH] [--overwrite]
    python -m wtpy.apps.eltdx_f10.cli verify [--require-attachment-files]

公共参数：--root（默认 WTPY_ELTDX_DATA_ROOT）、--db（默认 <root>/eltdx_f10.sqlite3）、
--report <path>（写 JSON 报告）、--quiet。

真实采集默认不下载公告附件；需要时显式加 --download-attachments 并给出
--attachment-host（可重复）与 --attachment-max-bytes/--attachment-timeout。

除权因子上游是前/后复权 scale+offset 仿射四元组，真实采集写入 schema v2 的
adj_factor_event（不写已弃用的 v1 adj_factor，绝不 scale-only）。WT 乘法因子通道
只能用全部 hfq_offset=0 的事件；含 offset 的证券走 EltdxDataLoader.load_final_his_bars
精确复权。--input 仍可导入 legacy adj_factor 文档，但报告会标注弃用。

锚点优先级（会写进事件 raw JSON 的 anchor_date/start_date/anchor_source/start_source/anchor_rule）：
显式 --anchor-date/--start-date > 上游 AdjustmentFactorResponse 自带值 > null（不编造）。

退出码（冻结契约）：0 成功、2 用法/配置错误、3 执行失败。
sync 会持有单写入者锁并快速失败（eltdx.writer_busy），不得在实时 Parser 回调里调用。
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import time
from dataclasses import replace
from typing import Any, Mapping

from wtpy.apps.EltdxCommon import (
    ELTDX_REQUIREMENT,
    EltdxConfigError,
    EltdxError,
    EltdxRecordError,
    read_json,
    write_json_atomic,
)
from wtpy.apps.EltdxConfig import (
    ADJ_FACTOR_EVENT_SCHEMA,
    CLI_EXIT_FAILURE,
    CLI_EXIT_OK,
    CLI_EXIT_USAGE,
    F10_DATASETS,
    F10_REPORT_SCHEMA,
    EltdxStorage,
    backup_database,
    restore_database,
)

from .attachments import ATTACHMENT_DATASET
from .collector import COLLECTABLE_DATASETS, CollectConfig, F10Collector
from .downloads import DEFAULT_MAX_BYTES, AttachmentPolicy
from .models import ADJ_EVENT_DATASET, ADJ_FACTOR_DATASET, normalize_security
from .source import detect_source_version, open_source
from .store import F10Store
from .verify import verify_database

__all__ = ["main", "build_parser", "SYNC_DATASETS", "SOURCE_DATASETS"]

#: 真实采集支持的数据集（除权因子未定契约，不在其中）。
SOURCE_DATASETS = tuple(COLLECTABLE_DATASETS)

#: sync 允许的数据集：冻结的 F10 数据集加上 T04 的附件索引、遗留单因子表与复权事件。
SYNC_DATASETS = tuple(F10_DATASETS) + (
    ATTACHMENT_DATASET,
    ADJ_FACTOR_DATASET,
    ADJ_EVENT_DATASET,
)

#: 夹具/文档 schema 到数据集名的固定映射。
SCHEMA_DATASETS = {
    "eltdx.f10.profile.v1": "profile",
    "eltdx.f10.financial.v1": "financial",
    "eltdx.f10.dividend.v1": "dividend",
    "eltdx.f10.theme.v1": "theme",
    "eltdx.f10.announcement.v1": "announcement",
    "eltdx.f10.attachment.v1": ATTACHMENT_DATASET,
    "eltdx.adj_factor.v1": ADJ_FACTOR_DATASET,
    ADJ_FACTOR_EVENT_SCHEMA: ADJ_EVENT_DATASET,
}

#: 夹具名前缀回退，避免依赖 record 顺序。
_FIXTURE_PREFIXES = (
    ("f10_profile", "profile"),
    ("f10_financial", "financial"),
    ("f10_dividend", "dividend"),
    ("f10_theme", "theme"),
    ("f10_announcement", "announcement"),
    ("f10_attachment", ATTACHMENT_DATASET),
    ("adj_factor_event", ADJ_EVENT_DATASET),
    ("adj_factor", ADJ_FACTOR_DATASET),
)


def _common_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--root", default=argparse.SUPPRESS, help="数据根目录（默认 WTPY_ELTDX_DATA_ROOT）")
    parser.add_argument("--db", default=argparse.SUPPRESS, help="SQLite 文件路径（默认 <root>/eltdx_f10.sqlite3）")
    parser.add_argument("--report", default=argparse.SUPPRESS, help="把 JSON 报告写到指定路径")
    parser.add_argument("--quiet", action="store_true", default=argparse.SUPPRESS, help="不打印 JSON 摘要")
    return parser


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器；用法错误由 argparse 以退出码 2 结束。"""
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="python -m wtpy.apps.eltdx_f10.cli",
        description="eltdx F10 本地 SQLite 库：sync / backup / verify",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser(
        "sync",
        parents=[common],
        help="默认从 eltdx 真实采集并写入 SQLite；给了 --input 则离线导入 JSON 文档",
    )
    sync.add_argument(
        "--input",
        action="append",
        default=None,
        help=(
            "离线入口：输入 JSON 文档路径（可重复）；省略时执行真实采集。"
            "注意：多个 --input 配单个 --dataset 时，所有输入文档都按该 dataset 解析 [dataset-scope]"
        ),
    )
    sync.add_argument(
        "--dataset",
        choices=SYNC_DATASETS,
        default=None,
        help="只处理一个数据集（真实采集只支持 %s）" % (", ".join(SOURCE_DATASETS),),
    )
    sync.add_argument(
        "--codes",
        action="append",
        default=None,
        help="证券代码（可重复或逗号分隔）：真实采集的标的，或 --input 的过滤条件",
    )
    sync.add_argument(
        "--source-version",
        default=None,
        help="来源版本（默认从已安装 eltdx 的包 metadata 读取，读不到用 T01 冻结 pin）",
    )
    sync.add_argument("--cursor", default=None, help="写入 ingestion_state.cursor 的游标")
    sync.add_argument("--lock-timeout", type=float, default=0.0, help="写锁等待秒数（默认 0，快速失败）")
    sync.add_argument("--client-timeout", type=float, default=8.0, help="eltdx 客户端超时秒数（默认 8）")
    sync.add_argument(
        "--anchor-date",
        default=None,
        help="复权事件的 anchor_date（前复权事件截止日期，传给上游并随事件保存）",
    )
    sync.add_argument(
        "--start-date",
        default=None,
        help="复权事件的 start_date（事件起点，通常取第一根 K 线日期）",
    )
    sync.add_argument(
        "--download-attachments",
        action="store_true",
        help="显式启用公告附件下载（必须同时给出 --attachment-host）",
    )
    sync.add_argument(
        "--attachment-host",
        action="append",
        default=None,
        help="允许下载附件的 host（可重复，精确匹配；默认不允许任何 host）",
    )
    sync.add_argument(
        "--attachment-max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help="单个附件大小上限（默认 20 MiB）",
    )
    sync.add_argument("--attachment-timeout", type=float, default=10.0, help="附件下载超时秒数")
    sync.add_argument(
        "--attachment-max-per-security",
        type=int,
        default=20,
        help="每只证券最多下载的附件数量（默认 20，0 表示不限）",
    )

    backup = sub.add_parser(
        "backup",
        parents=[common],
        help="在线备份 SQLite 数据库（只含库文件；raw JSON/附件按内容寻址另行保存）",
    )
    backup.add_argument("--destination", default=None, help="备份文件路径（默认 <root>/backups/ 下带时间戳）")
    backup.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的备份文件")
    backup.add_argument("--restore", default=None, metavar="BACKUP", help="改为从备份恢复（需配合 --force-restore）")
    backup.add_argument("--force-restore", action="store_true", help="恢复时允许覆盖现有数据库")

    verify = sub.add_parser("verify", parents=[common], help="只读校验数据库、raw JSON 与附件")
    verify.add_argument(
        "--require-attachment-files",
        action="store_true",
        help="要求每个附件索引都有落盘文件且哈希一致",
    )
    verify.add_argument("--no-raw-check", action="store_true", help="跳过 raw JSON 文件校验")
    return parser


def main(argv: Any = None) -> int:
    """CLI 主入口；返回进程退出码。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "sync":
            return _run_sync(args)
        if args.command == "backup":
            return _run_backup(args)
        if args.command == "verify":
            return _run_verify(args)
        return CLI_EXIT_USAGE
    except EltdxConfigError as exc:
        return _emit(args, False, CLI_EXIT_USAGE, exc.as_dict())
    except EltdxError as exc:
        return _emit(args, False, CLI_EXIT_FAILURE, exc.as_dict())
    except (OSError, sqlite3.Error) as exc:
        error = {
            "code": "eltdx.storage",
            "message": str(exc),
            "detail": {
                "errno": getattr(exc, "errno", None),
                "type": type(exc).__name__,
            },
        }
        return _emit(args, False, CLI_EXIT_FAILURE, error)


# ----------------------------------------------------------------------
# sync
# ----------------------------------------------------------------------
def _run_sync(args: Any) -> int:
    inputs = list(getattr(args, "input", None) or ())
    codes = _codes(getattr(args, "codes", None))
    if not inputs and not codes:
        raise EltdxConfigError(
            "sync 需要 --codes 做真实采集，或 --input 走离线导入",
            detail={"codes": None, "input": None},
        )
    store = F10Store.open(
        _root(args),
        db_path=_db(args),
        lock_timeout=float(args.lock_timeout),
    )
    db_path = store.db_path
    try:
        if inputs:
            payload = _sync_inputs(args, store, inputs, codes)
        else:
            payload = _sync_source(args, store, codes)
    finally:
        store.close()
    payload.setdefault("schema", F10_REPORT_SCHEMA)
    payload["db_path"] = db_path
    payload["root"] = _root_string(args)
    code = CLI_EXIT_OK if payload.get("ok") else CLI_EXIT_FAILURE
    return _emit(args, bool(payload.get("ok")), code, None, payload)


def _sync_inputs(args: Any, store: F10Store, inputs: list[str], codes: list[str]) -> dict[str, Any]:
    """离线入口：把上游 JSON 文档幂等写入（--input 语义保持不变）。"""
    version = args.source_version or ELTDX_REQUIREMENT
    reports: list[dict[str, Any]] = []
    totals = {"added": 0, "updated": 0, "duplicate": 0, "metadata": 0, "failed": 0, "missing": 0, "skipped": 0}
    for path in inputs:
        dataset, records = _resolve_document(path, args.dataset)
        if codes:
            records, skipped = _filter_codes(records, codes)
            totals["skipped"] += skipped
        if dataset == ATTACHMENT_DATASET:
            report = store.register_attachments(records, cursor=args.cursor)
        elif dataset == ADJ_EVENT_DATASET:
            report = store.ingest_adj_factor_events(records, source_version=version, cursor=args.cursor)
        elif dataset == ADJ_FACTOR_DATASET:
            report = store.ingest_adj_factors(records, source_version=version, cursor=args.cursor)
        else:
            report = store.ingest(dataset, records, source_version=version, cursor=args.cursor)
        for key in ("added", "updated", "duplicate", "metadata", "failed", "missing"):
            totals[key] += int(report["counts"].get(key, 0))
        reports.append(report)
    return {
        "schema": F10_REPORT_SCHEMA,
        "command": "sync",
        "mode": "input",
        "ok": True,
        "inputs": list(inputs),
        "datasets": [report["dataset"] for report in reports],
        "counts": totals,
        "reports": reports,
        "source_version": version,
        "duration_ts": int(time.time()),
    }


def _sync_source(args: Any, store: F10Store, codes: list[str]) -> dict[str, Any]:
    """生产入口：用真实 eltdx Client/F10Client 采集五个 F10 数据集。"""
    if args.dataset is not None and args.dataset not in SOURCE_DATASETS:
        raise EltdxConfigError(
            "真实采集不支持该数据集（除权因子等 T01 仿射契约）",
            detail={"dataset": args.dataset, "supported": list(SOURCE_DATASETS)},
        )
    datasets = (args.dataset,) if args.dataset else SOURCE_DATASETS
    policy = AttachmentPolicy(
        enabled=bool(args.download_attachments),
        allowed_hosts=tuple(args.attachment_host or ()),
        max_bytes=int(args.attachment_max_bytes),
        timeout_sec=float(args.attachment_timeout),
    )
    config = CollectConfig(
        datasets=tuple(datasets),
        attachment_policy=policy,
        attachment_max_per_security=int(args.attachment_max_per_security),
        source_version=args.source_version,
        anchor_date=args.anchor_date,
        start_date=args.start_date,
    )
    source = open_source(timeout_sec=float(args.client_timeout), version=args.source_version)
    try:
        collector = F10Collector(source, store, config=config)
        result = collector.collect(codes)
        version = collector.source_version
    finally:
        closer = getattr(source, "close", None)
        if callable(closer):
            closer()
    return {
        "schema": F10_REPORT_SCHEMA,
        "command": "sync",
        "mode": "source",
        "ok": bool(result["ok"]),
        "codes": list(result["securities"]),
        "datasets": list(result["datasets"]),
        "report_types": list(result["report_types"]),
        "counts": result["counts"],
        "per_dataset": result["per_dataset"],
        "reports": result["reports"],
        "errors": result["errors"],
        "warnings": result["warnings"],
        "attachments": result["attachments"],
        "pending": result["pending"],
        "source_version": version or detect_source_version(),
        "started_ts": result["started_ts"],
        "finished_ts": result["finished_ts"],
    }


def _resolve_document(path: str, explicit: str | None) -> tuple[str, list[Any]]:
    target = os.path.abspath(path)
    if not os.path.isfile(target):
        raise EltdxConfigError(
            "输入文件不存在：%s" % (target,),
            detail={"path": target},
        )
    try:
        document = read_json(target)
    except (OSError, ValueError) as exc:
        raise EltdxConfigError(
            "输入文件不是合法 JSON：%s（%s）" % (target, exc),
            detail={"path": target},
        ) from None
    if isinstance(document, list):
        if explicit is None:
            raise EltdxConfigError(
                "输入是记录数组时必须显式指定 --dataset：%s" % (target,),
                detail={"path": target},
            )
        return explicit, list(document)
    if not isinstance(document, Mapping):
        raise EltdxConfigError(
            "输入文档必须是对象或记录数组：%s" % (target,),
            detail={"path": target},
        )
    records = document.get("records")
    if not isinstance(records, list):
        raise EltdxConfigError(
            "输入文档缺少 records 数组：%s" % (target,),
            detail={"path": target},
        )
    dataset = explicit or _infer_dataset(document, target)
    return dataset, list(records)


def _infer_dataset(document: Mapping[str, Any], path: str) -> str:
    declared = document.get("dataset")
    if isinstance(declared, str) and declared.strip():
        name = declared.strip().lower()
        if name in SYNC_DATASETS:
            return name
        raise EltdxConfigError(
            "输入文档声明的 dataset 未知：%r" % (declared,),
            detail={"path": path, "supported": list(SYNC_DATASETS)},
        )
    schema = document.get("schema")
    if isinstance(schema, str) and schema.strip() in SCHEMA_DATASETS:
        return SCHEMA_DATASETS[schema.strip()]
    fixture = document.get("fixture")
    if isinstance(fixture, str):
        lowered = fixture.strip().lower()
        for prefix, dataset in _FIXTURE_PREFIXES:
            if lowered.startswith(prefix):
                return dataset
    raise EltdxConfigError(
        "无法从文档推断数据集，请显式指定 --dataset：%s" % (path,),
        detail={"path": path, "schema": schema, "fixture": fixture},
    )


def _codes(values: Any) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    for item in values:
        for part in str(item).split(","):
            text = part.strip()
            if text:
                result.append(normalize_security(text))
    return result


def _filter_codes(records: list[Any], codes: list[str]) -> tuple[list[Any], int]:
    wanted = set(codes)
    selected: list[Any] = []
    skipped = 0
    for record in records:
        if not isinstance(record, Mapping):
            raise EltdxRecordError("记录必须是映射", detail={"value": repr(record)[:80]})
        security = record.get("security")
        if security is None:
            skipped += 1
            continue
        if normalize_security(security) in wanted:
            selected.append(record)
        else:
            skipped += 1
    return selected, skipped


# ----------------------------------------------------------------------
# backup / restore
# ----------------------------------------------------------------------
def _run_backup(args: Any) -> int:
    storage = _storage(args)
    if args.restore:
        # 目标数据根目录可能尚未存在；恢复前先建好目录，避免把 OSError 当执行失败。
        os.makedirs(os.path.dirname(storage.db_path), exist_ok=True)
        result = restore_database(
            args.restore,
            storage.db_path,
            overwrite=bool(args.force_restore),
        )
        payload = {
            "schema": F10_REPORT_SCHEMA,
            "command": "restore",
            "ok": True,
            "exit_code": CLI_EXIT_OK,
            "db_path": storage.db_path,
            "restore": result,
            "duration_ts": int(time.time()),
        }
        return _emit(args, True, CLI_EXIT_OK, None, payload)
    destination = args.destination
    if not destination:
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        destination = os.path.join(storage.backups_dir, "eltdx_f10-%s.sqlite3" % (stamp,))
    result = backup_database(storage.db_path, destination, overwrite=bool(args.overwrite))
    payload = {
        "schema": F10_REPORT_SCHEMA,
        "command": "backup",
        "ok": True,
        "exit_code": CLI_EXIT_OK,
        "db_path": storage.db_path,
        "backup": result,
        "duration_ts": int(time.time()),
    }
    return _emit(args, True, CLI_EXIT_OK, None, payload)


# ----------------------------------------------------------------------
# verify
# ----------------------------------------------------------------------
def _run_verify(args: Any) -> int:
    storage = _storage(args)
    result = verify_database(
        storage,
        require_attachment_files=bool(args.require_attachment_files),
        check_raw=not bool(args.no_raw_check),
    )
    payload = {
        "schema": F10_REPORT_SCHEMA,
        "command": "verify",
        "ok": bool(result["ok"]),
        "exit_code": CLI_EXIT_OK if result["ok"] else CLI_EXIT_FAILURE,
        "db_path": storage.db_path,
        "verify": result,
        "duration_ts": int(time.time()),
    }
    code = CLI_EXIT_OK if result["ok"] else CLI_EXIT_FAILURE
    return _emit(args, bool(result["ok"]), code, None, payload)


# ----------------------------------------------------------------------
# 公共辅助
# ----------------------------------------------------------------------
def _root(args: Any) -> str | None:
    return getattr(args, "root", None)


def _db(args: Any) -> str | None:
    return getattr(args, "db", None)


def _root_string(args: Any) -> str:
    return EltdxStorage.from_root(_root(args)).root


def _storage(args: Any) -> EltdxStorage:
    storage = EltdxStorage.from_root(_root(args))
    db_path = _db(args)
    if db_path:
        storage = replace(storage, db_path=os.path.abspath(os.fspath(db_path)))
    return storage


def _emit(
    args: Any,
    ok: bool,
    code: int,
    error: Mapping[str, Any] | None,
    payload: Mapping[str, Any] | None = None,
) -> int:
    report: dict[str, Any] = dict(payload or {})
    report.setdefault("schema", F10_REPORT_SCHEMA)
    # 子命令默认就是报告里的 command；backup --restore 会显式给出 restore。
    report.setdefault("command", getattr(args, "command", None))
    report["ok"] = bool(ok)
    report["exit_code"] = int(code)
    if error is not None:
        report["error"] = dict(error)
    target = getattr(args, "report", None)
    if target:
        write_json_atomic(target, report)
    if not getattr(args, "quiet", False):
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, default=str))
    return int(code)


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
