"""eltdx 接入的配置、路径与 SQLite 契约（T01 冻结）。

本模块只定义契约与可复用工具，不实现行情解析、历史回补或 F10 采集业务：

* 解析器配置读取与校验：EltdxParserConfig / load_parser_config / build_from_config；
* 数据根目录与子目录布局：EltdxStorage；
* SQLite schema、PRAGMA、事务、备份与单写入者文件锁；
* 历史与 F10 CLI 的模块名、数据集名、周期映射和退出码。

模块导入不要求安装 eltdx，也不访问网络或真实主站。
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Iterator, Mapping

from wtpy.apps.EltdxCommon import (
    AdjustmentFactor,
    BAR_PERIOD_MAP,
    ELTDX_COMMIT_PIN,
    ELTDX_REQUIREMENT,
    EltdxConfigError,
    EltdxError,
    INSTRUMENT_TYPES,
    sha256_file,
    split_full_code,
    to_wt_full_code,
)

__all__ = [
    "DEFAULT_PARSER_ID",
    "ELTDX_DATA_ROOT_ENV",
    "ELTDX_CONFIG_ENV",
    "DEFAULT_CONFIG_PATH",
    "DB_FILENAME",
    "RAW_DIRNAME",
    "ATTACHMENTS_DIRNAME",
    "BACKUPS_DIRNAME",
    "STATE_DIRNAME",
    "WRITER_LOCK_FILENAME",
    "SCHEMA_VERSION",
    "SCHEMA_META_SCHEMA",
    "ADJ_FACTOR_EVENT_TABLE",
    "ADJ_FACTOR_LEGACY_TABLE",
    "ADJ_FACTOR_EVENT_DATASET",
    "ADJ_FACTOR_EVENT_SCHEMA",
    "LEGACY_ADJ_FACTOR_MARKER_KEY",
    "LEGACY_ADJ_FACTOR_MARKER_VALUE",
    "SQLITE_BUSY_TIMEOUT_MS",
    "SQLITE_PRAGMAS",
    "SQLITE_READONLY_PRAGMAS",
    "F10_DATASETS",
    "F10_TABLES",
    "HISTORY_PERIOD_MAP",
    "HISTORY_CLI_MODULE",
    "F10_CLI_MODULE",
    "HISTORY_REPORT_SCHEMA",
    "F10_REPORT_SCHEMA",
    "CLI_EXIT_OK",
    "CLI_EXIT_USAGE",
    "CLI_EXIT_FAILURE",
    "CLI_EXIT_CODES",
    "EltdxWriterBusyError",
    "EltdxParserConfig",
    "EltdxStorage",
    "EltdxWriterLock",
    "load_yaml",
    "load_parser_config",
    "parse_parser_config",
    "build_from_config",
    "resolve_data_root",
    "sqlite_connect",
    "sqlite_readonly_uri",
    "transaction",
    "schema_statements",
    "apply_schema",
    "schema_version_of",
    "migrate_schema",
    "read_adj_factor_events",
    "legacy_adj_factor_rows",
    "backup_database",
    "restore_database",
]

DEFAULT_PARSER_ID = "eltdx"

#: 数据根目录环境变量；Docker 启动器通过它挂载现有 market-data 命名卷。
ELTDX_DATA_ROOT_ENV = "WTPY_ELTDX_DATA_ROOT"
#: 配置文件路径环境变量；未设置时使用 DEFAULT_CONFIG_PATH。
ELTDX_CONFIG_ENV = "WTPY_ELTDX_CONFIG"
DEFAULT_CONFIG_PATH = "/etc/wtpy/datakit/eltdx.yaml"

DB_FILENAME = "eltdx_f10.sqlite3"
RAW_DIRNAME = "raw"
ATTACHMENTS_DIRNAME = "attachments"
BACKUPS_DIRNAME = "backups"
STATE_DIRNAME = "state"
WRITER_LOCK_FILENAME = ".writer.lock"

#: SQLite schema 版本；任何 DDL 变化必须递增并写迁移，不允许静默改结构。
#: v2 新增 adj_factor_event（复权事件仿射对），v1 的 adj_factor 保留但弃用。
SCHEMA_VERSION = 2
SCHEMA_META_SCHEMA = "eltdx.sqlite.v2"

#: 复权事件表：每个除权事件日期一行，必须同时保存前复权/后复权 scale+offset。
ADJ_FACTOR_EVENT_TABLE = "adj_factor_event"
#: v1 遗留的单因子表；无法表达 offset，禁止再作为 load_adj_factors 的数据源。
ADJ_FACTOR_LEGACY_TABLE = "adj_factor"
#: 新 F10 数据集名称与报告 schema。
ADJ_FACTOR_EVENT_DATASET = "adj_factor_event"
ADJ_FACTOR_EVENT_SCHEMA = "eltdx.adj_factor_event.v1"
#: schema_meta 中标记遗留单因子表的键与固定值。
LEGACY_ADJ_FACTOR_MARKER_KEY = "adj_factor_legacy"
LEGACY_ADJ_FACTOR_MARKER_VALUE = "deprecated_single_factor"
SQLITE_BUSY_TIMEOUT_MS = 5000

#: 写入连接 PRAGMA：WAL + FULL 同步 + busy timeout，保证单写入者下的持久性。
SQLITE_PRAGMAS = {
    "journal_mode": "WAL",
    "synchronous": "FULL",
    "busy_timeout": SQLITE_BUSY_TIMEOUT_MS,
    "foreign_keys": "ON",
    "temp_store": "MEMORY",
}
#: 只读连接 PRAGMA：不切换 journal_mode，避免只读进程写文件头。
SQLITE_READONLY_PRAGMAS = {
    "busy_timeout": SQLITE_BUSY_TIMEOUT_MS,
    "query_only": "ON",
    "temp_store": "MEMORY",
}

#: F10 数据集的稳定名称（CLI 与 ingestion_state.dataset 共用）。
F10_DATASETS = ("profile", "financial", "dividend", "theme", "announcement")

#: F10 SQLite 表名（含索引状态表与 schema 元数据表）。
F10_TABLES = (
    "schema_meta",
    "ingestion_state",
    "f10_profile",
    "f10_financial",
    "f10_dividend",
    "f10_theme",
    "f10_announcement",
    "f10_attachment",
    "adj_factor",
    ADJ_FACTOR_EVENT_TABLE,
)

#: 历史 K 线上游周期 -> WT 周期（与 BAR_PERIOD_MAP 同一份定义，禁止各自维护）。
HISTORY_PERIOD_MAP = BAR_PERIOD_MAP

HISTORY_CLI_MODULE = "wtpy.apps.EltdxHistory"
F10_CLI_MODULE = "wtpy.apps.eltdx_f10.cli"

#: 历史/F10 导入报告 schema，供 QA 解析。
HISTORY_REPORT_SCHEMA = "eltdx.history.report.v1"
F10_REPORT_SCHEMA = "eltdx.f10.report.v1"

CLI_EXIT_OK = 0
CLI_EXIT_USAGE = 2
CLI_EXIT_FAILURE = 3
CLI_EXIT_CODES = {
    "ok": CLI_EXIT_OK,
    "usage": CLI_EXIT_USAGE,
    "failure": CLI_EXIT_FAILURE,
}


class EltdxWriterBusyError(EltdxConfigError):
    """单写入者锁被占用。"""

    code = "eltdx.writer_busy"


# ---------------------------------------------------------------------------
# 解析器配置
# ---------------------------------------------------------------------------

_UNSET = object()


@dataclass(frozen=True)
class EltdxParserConfig:
    """冻结的 EltdxParser 配置契约。

    from_config(path, parser_id="eltdx") 必须返回据此配置构造的 parser；
    显式 codes 只用于确定性启动，订阅仍以引擎回调为准。
    """

    parser_id: str = DEFAULT_PARSER_ID
    enabled: bool = True
    codes: tuple[str, ...] = ()
    timeout: float = 3.0
    pool_size: int = 2
    lot_size: float = 100.0
    sec_type: str = "stock"
    allow_bj: bool = False
    allow_convertible_bond: bool = False
    reconnect_backoff_initial: float = 1.0
    reconnect_backoff_max: float = 30.0
    reconnect_max_attempts: int = 0
    subscribe_debounce_ms: int = 200
    data_root: str | None = None
    source: str | None = None
    extras: Mapping[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        parser_id = _require_text(self.parser_id, "parser_id")
        if not parser_id or parser_id != parser_id.strip():
            raise EltdxConfigError("parser_id 必须是非空且无首尾空白的字符串", detail={"parser_id": self.parser_id})
        timeout = _as_float(self.timeout, "timeout", minimum=0.001)
        pool_size = _as_int(self.pool_size, "pool_size", minimum=1)
        lot_size = _as_float(self.lot_size, "lot_size", minimum=0.001)
        sec_type = _require_text(self.sec_type, "sec_type").strip().lower()
        if sec_type not in INSTRUMENT_TYPES:
            raise EltdxConfigError(
                "sec_type 必须是 %s 之一" % (list(INSTRUMENT_TYPES),),
                detail={"sec_type": self.sec_type},
            )
        allow_bj = _as_bool(self.allow_bj, "allow_bj")
        allow_convertible_bond = _as_bool(self.allow_convertible_bond, "allow_convertible_bond")
        if allow_convertible_bond and sec_type != "convertible_bond":
            raise EltdxConfigError(
                "allow_convertible_bond 只对 sec_type=convertible_bond 有意义",
                detail={"sec_type": sec_type},
            )
        backoff_initial = _as_float(self.reconnect_backoff_initial, "reconnect_backoff_initial", minimum=0.0)
        backoff_max = _as_float(self.reconnect_backoff_max, "reconnect_backoff_max", minimum=0.0)
        if backoff_max < backoff_initial:
            raise EltdxConfigError(
                "reconnect_backoff_max 不得小于 reconnect_backoff_initial",
                detail={"initial": backoff_initial, "max": backoff_max},
            )
        max_attempts = _as_int(self.reconnect_max_attempts, "reconnect_max_attempts", minimum=0)
        debounce_ms = _as_int(self.subscribe_debounce_ms, "subscribe_debounce_ms", minimum=0)
        codes = _normalize_codes(self.codes, allow_bj=allow_bj)
        data_root = self.data_root
        if data_root is not None:
            data_root = _require_text(data_root, "data_root").strip()
            if not data_root:
                raise EltdxConfigError("data_root 不得为空字符串")
        extras = dict(self.extras or {})
        object.__setattr__(self, "parser_id", parser_id)
        object.__setattr__(self, "enabled", _as_bool(self.enabled, "enabled"))
        object.__setattr__(self, "codes", codes)
        object.__setattr__(self, "timeout", timeout)
        object.__setattr__(self, "pool_size", pool_size)
        object.__setattr__(self, "lot_size", lot_size)
        object.__setattr__(self, "sec_type", sec_type)
        object.__setattr__(self, "allow_bj", allow_bj)
        object.__setattr__(self, "allow_convertible_bond", allow_convertible_bond)
        object.__setattr__(self, "reconnect_backoff_initial", backoff_initial)
        object.__setattr__(self, "reconnect_backoff_max", backoff_max)
        object.__setattr__(self, "reconnect_max_attempts", max_attempts)
        object.__setattr__(self, "subscribe_debounce_ms", debounce_ms)
        object.__setattr__(self, "data_root", data_root)
        object.__setattr__(self, "source", self.source)
        object.__setattr__(self, "extras", extras)

    def parser_kwargs(self) -> dict[str, Any]:
        """构造 parser 的关键字参数；EltdxParser.__init__ 必须接受这些键。"""
        return {
            "codes": list(self.codes),
            "timeout": self.timeout,
            "pool_size": self.pool_size,
            "lot_size": self.lot_size,
            "sec_type": self.sec_type,
            "allow_bj": self.allow_bj,
            "allow_convertible_bond": self.allow_convertible_bond,
            "config": self,
        }

    def required_pool_size(self) -> int:
        """上游要求的最小连接数：每连接 100 只，向上取整，不含预留连接。"""
        return max(1, (len(self.codes) + 99) // 100)

    def to_dict(self) -> dict[str, Any]:
        return {
            "parser_id": self.parser_id,
            "enabled": self.enabled,
            "codes": list(self.codes),
            "timeout": self.timeout,
            "pool_size": self.pool_size,
            "lot_size": self.lot_size,
            "sec_type": self.sec_type,
            "allow_bj": self.allow_bj,
            "allow_convertible_bond": self.allow_convertible_bond,
            "reconnect_backoff_initial": self.reconnect_backoff_initial,
            "reconnect_backoff_max": self.reconnect_backoff_max,
            "reconnect_max_attempts": self.reconnect_max_attempts,
            "subscribe_debounce_ms": self.subscribe_debounce_ms,
            "data_root": self.data_root,
            "source": self.source,
            "extras": dict(self.extras),
        }


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise EltdxConfigError("%s 必须是字符串" % (name,), detail={name: value})
    return value


def _as_float(value: Any, name: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or value is None:
        raise EltdxConfigError("%s 必须是数值" % (name,), detail={name: value})
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise EltdxConfigError("%s 必须是数值" % (name,), detail={name: value}) from None
    if number != number or number in (float("inf"), float("-inf")):
        raise EltdxConfigError("%s 必须是有限数值" % (name,), detail={name: value})
    if minimum is not None and number < minimum:
        raise EltdxConfigError("%s 不得小于 %s" % (name, minimum), detail={name: value})
    return number


def _as_int(value: Any, name: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or value is None:
        raise EltdxConfigError("%s 必须是整数" % (name,), detail={name: value})
    if isinstance(value, float):
        if not value.is_integer():
            raise EltdxConfigError("%s 必须是整数" % (name,), detail={name: value})
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or (text[0] in "+-" and not text[1:].isdigit()) or (text[0] not in "+-" and not text.isdigit()):
            raise EltdxConfigError("%s 必须是整数" % (name,), detail={name: value})
        number = int(text)
    else:
        number = int(value)
    if minimum is not None and number < minimum:
        raise EltdxConfigError("%s 不得小于 %s" % (name, minimum), detail={name: value})
    return number


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "on", "1"):
            return True
        if lowered in ("false", "no", "off", "0"):
            return False
    raise EltdxConfigError("%s 必须是布尔值" % (name,), detail={name: value})


def _normalize_codes(codes: Any, *, allow_bj: bool) -> tuple[str, ...]:
    if codes is None:
        return ()
    if isinstance(codes, str):
        items: list[Any] = [codes]
    elif isinstance(codes, (list, tuple, set, frozenset)):
        items = list(codes)
    else:
        raise EltdxConfigError("codes 必须是字符串或字符串列表", detail={"codes": repr(codes)})
    seen: dict[str, None] = {}
    for item in items:
        try:
            market, code = split_full_code(item)
            full_code = to_wt_full_code(market, code, allow_bj=allow_bj)
        except EltdxError as exc:
            raise EltdxConfigError(
                "codes 中存在非法合约：%r" % (item,),
                code="eltdx.config",
                detail={"value": item, "cause": exc.code},
            ) from None
        seen.setdefault(full_code, None)
    return tuple(seen)


def load_yaml(path: str | os.PathLike[str]) -> Any:
    """读取 YAML 配置；缺失文件或语法错误转成 EltdxConfigError。"""
    target = os.fspath(path)
    if not os.path.isfile(target):
        raise EltdxConfigError(
            "配置文件不存在：%s" % (target,),
            code="eltdx.config",
            detail={"path": target},
        )
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML 是运行依赖
        raise EltdxConfigError(
            "缺少 PyYAML，无法读取 %s" % (target,),
            code="eltdx.config",
            detail={"path": target},
        ) from None
    try:
        with open(target, "r", encoding="utf-8") as handle:
            document = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        raise EltdxConfigError(
            "配置文件解析失败：%s（%s）" % (target, exc),
            code="eltdx.config",
            detail={"path": target},
        ) from None
    return document


_KNOWN_CONFIG_KEYS = (
    "parser_id",
    "id",
    "name",
    "enabled",
    "codes",
    "timeout",
    "pool_size",
    "pool",
    "lot_size",
    "sec_type",
    "allow_bj",
    "allow_convertible_bond",
    "reconnect_backoff_initial",
    "reconnect_backoff_max",
    "reconnect_max_attempts",
    "subscribe_debounce_ms",
    "data_root",
)


def _config_from_block(block: Any, *, parser_id: str, source: str | None, inherit_enabled: Any = _UNSET) -> EltdxParserConfig:
    if not isinstance(block, Mapping):
        raise EltdxConfigError(
            "parser 配置块必须是映射：%s" % (source or "<memory>",),
            detail={"source": source},
        )
    if "pool_size" in block and "pool" in block and block["pool"] != block["pool_size"]:
        raise EltdxConfigError(
            "pool 与 pool_size 冲突，必须只保留一个",
            detail={"pool": block["pool"], "pool_size": block["pool_size"]},
        )
    enabled_value = block.get("enabled", inherit_enabled)
    extras = {
        key: value
        for key, value in block.items()
        if key not in _KNOWN_CONFIG_KEYS and key != "enabled"
    }
    kwargs: dict[str, Any] = {
        "parser_id": block.get("parser_id", block.get("id", block.get("name", parser_id))),
        "codes": block.get("codes", ()),
        "timeout": block.get("timeout", 3.0),
        "pool_size": block.get("pool_size", block.get("pool", 2)),
        "lot_size": block.get("lot_size", 100.0),
        "sec_type": block.get("sec_type", "stock"),
        "allow_bj": block.get("allow_bj", False),
        "allow_convertible_bond": block.get("allow_convertible_bond", False),
        "reconnect_backoff_initial": block.get("reconnect_backoff_initial", 1.0),
        "reconnect_backoff_max": block.get("reconnect_backoff_max", 30.0),
        "reconnect_max_attempts": block.get("reconnect_max_attempts", 0),
        "subscribe_debounce_ms": block.get("subscribe_debounce_ms", 200),
        "data_root": block.get("data_root"),
        "source": source,
        "extras": extras,
    }
    if enabled_value is not _UNSET:
        kwargs["enabled"] = enabled_value
    return EltdxParserConfig(**kwargs)


def parse_parser_config(
    document: Any,
    *,
    parser_id: str = DEFAULT_PARSER_ID,
    source: str | None = None,
) -> EltdxParserConfig:
    """从已解析的 YAML 文档中取出冻结的 parser 配置。

    支持三种形态（其余形态一律报错，不做猜测）：

    1. 顶层以 parser_id 为键，例如 {"eltdx": {"codes": [...]}}；
    2. 顶层为 parser 块本身，含 id/name/parser_id 或唯一 module 键；
    3. 顶层含 mdparsers / parsers 列表，按 id/name 匹配 parser_id。
    """
    if document is None:
        raise EltdxConfigError("配置文件为空：%s" % (source or "<memory>",), detail={"source": source})
    if not isinstance(document, Mapping):
        raise EltdxConfigError(
            "配置文档必须是映射：%s" % (source or "<memory>",),
            detail={"source": source},
        )
    if parser_id in document and isinstance(document[parser_id], Mapping):
        block = document[parser_id]
        inherit = document.get("enabled", _UNSET) if isinstance(document.get(parser_id), Mapping) else _UNSET
        return _config_from_block(block, parser_id=parser_id, source=source, inherit_enabled=inherit)
    for key in ("mdparsers", "parsers"):
        if key in document:
            entries = document[key]
            if isinstance(entries, Mapping):
                entries = [entries]
            if not isinstance(entries, (list, tuple)):
                raise EltdxConfigError("%s 必须是列表或映射" % (key,), detail={"source": source, "key": key})
            matches = []
            for entry in entries:
                if not isinstance(entry, Mapping):
                    raise EltdxConfigError("%s 中的每一项必须是映射" % (key,), detail={"source": source})
                marker = entry.get("id", entry.get("name", entry.get("parser_id")))
                if marker is None:
                    continue
                if str(marker).strip() == parser_id:
                    matches.append(entry)
            if not matches:
                raise EltdxConfigError(
                    "在 %s 中找不到 parser_id=%r" % (key, parser_id),
                    detail={"source": source, "parser_id": parser_id},
                )
            if len(matches) > 1:
                raise EltdxConfigError(
                    "%s 中 parser_id=%r 出现 %d 次，必须唯一" % (key, parser_id, len(matches)),
                    detail={"source": source, "parser_id": parser_id},
                )
            return _config_from_block(
                matches[0],
                parser_id=parser_id,
                source=source,
                inherit_enabled=document.get("enabled", _UNSET),
            )
    marker = document.get("parser_id", document.get("id", document.get("name")))
    if marker is not None:
        if str(marker).strip() != parser_id:
            raise EltdxConfigError(
                "配置块的 id/name=%r 与请求的 parser_id=%r 不一致" % (marker, parser_id),
                detail={"source": source, "parser_id": parser_id},
            )
        return _config_from_block(document, parser_id=parser_id, source=source)
    if any(key in document for key in _KNOWN_CONFIG_KEYS):
        return _config_from_block(document, parser_id=parser_id, source=source)
    raise EltdxConfigError(
        "无法在 %s 中定位 parser_id=%r 的配置块" % (source or "<memory>", parser_id),
        detail={"source": source, "keys": sorted(map(str, document.keys()))},
    )


def load_parser_config(path: str | os.PathLike[str], *, parser_id: str = DEFAULT_PARSER_ID) -> EltdxParserConfig:
    """读取配置文件并返回冻结的 parser 配置。"""
    target = os.fspath(path)
    return parse_parser_config(load_yaml(target), parser_id=parser_id, source=target)


def build_from_config(parser_cls: Any, config: EltdxParserConfig) -> Any:
    """按冻结契约实例化 parser 类。

    parser_cls.__init__ 必须接受 (id, *, codes, timeout, pool_size, lot_size,
    sec_type, allow_bj, allow_convertible_bond, config)。from_config 只做这一层适配。
    """
    if not config.enabled:
        raise EltdxConfigError(
            "eltdx parser 未启用（enabled=false），不得创建实例",
            detail={"parser_id": config.parser_id},
        )
    return parser_cls(config.parser_id, **config.parser_kwargs())


# ---------------------------------------------------------------------------
# 数据根目录
# ---------------------------------------------------------------------------


def resolve_data_root(
    root: str | os.PathLike[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """确定数据根目录：显式参数 > 环境变量 > 当前目录下的 eltdx_data。"""
    env = os.environ if environ is None else environ
    candidate = root
    if candidate is None:
        candidate = env.get(ELTDX_DATA_ROOT_ENV) or os.path.join(os.getcwd(), "eltdx_data")
    text = os.fspath(candidate).strip()
    if not text:
        raise EltdxConfigError("数据根目录不得为空")
    absolute = os.path.abspath(os.path.expanduser(text))
    return absolute


@dataclass(frozen=True)
class EltdxStorage:
    """SQLite 数据库、原始 JSON、附件、备份与状态目录的固定布局。"""

    root: str
    db_path: str
    raw_dir: str
    attachments_dir: str
    backups_dir: str
    state_dir: str
    lock_path: str

    @classmethod
    def from_root(
        cls,
        root: str | os.PathLike[str] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        db_filename: str = DB_FILENAME,
    ) -> 'EltdxStorage':
        resolved = resolve_data_root(root, environ=environ)
        if not os.path.isabs(resolved):
            raise EltdxConfigError("数据根目录必须是绝对路径：%s" % (resolved,), detail={"root": resolved})
        db_path = os.path.join(resolved, db_filename)
        if os.path.basename(db_path) == "data.db":
            raise EltdxConfigError(
                "禁止复用监控 data.db；F10 必须使用独立数据库文件",
                detail={"db_path": db_path},
            )
        return cls(
            root=resolved,
            db_path=db_path,
            raw_dir=os.path.join(resolved, RAW_DIRNAME),
            attachments_dir=os.path.join(resolved, ATTACHMENTS_DIRNAME),
            backups_dir=os.path.join(resolved, BACKUPS_DIRNAME),
            state_dir=os.path.join(resolved, STATE_DIRNAME),
            lock_path=os.path.join(resolved, WRITER_LOCK_FILENAME),
        )

    def ensure(self) -> 'EltdxStorage':
        for directory in (self.root, self.raw_dir, self.attachments_dir, self.backups_dir, self.state_dir):
            os.makedirs(directory, exist_ok=True)
        return self

    def as_dict(self) -> dict[str, str]:
        return {
            "root": self.root,
            "db_path": self.db_path,
            "raw_dir": self.raw_dir,
            "attachments_dir": self.attachments_dir,
            "backups_dir": self.backups_dir,
            "state_dir": self.state_dir,
            "lock_path": self.lock_path,
        }

    def raw_json_path(self, dataset: str, security: str, content_hash: str) -> str:
        """原始 JSON 固定落在 raw/<dataset>/<security>/<sha256>.json。"""
        dataset_name = _require_text(dataset, "dataset").strip()
        security_name = _require_text(security, "security").strip().replace(".", "_")
        if not dataset_name or not security_name:
            raise EltdxConfigError("dataset/security 不得为空")
        digest = _require_text(content_hash, "content_hash").strip().lower()
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise EltdxConfigError("content_hash 必须是 64 位小写十六进制", detail={"content_hash": content_hash})
        return os.path.join(self.raw_dir, dataset_name, security_name, digest + ".json")


# ---------------------------------------------------------------------------
# SQLite 连接、schema、事务
# ---------------------------------------------------------------------------

_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ingestion_state (
        dataset TEXT NOT NULL,
        security TEXT NOT NULL DEFAULT '',
        last_attempt_ts INTEGER,
        last_success_ts INTEGER,
        cursor TEXT,
        source_version TEXT,
        error_code TEXT,
        updated_ts INTEGER NOT NULL,
        PRIMARY KEY (dataset, security)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_profile (
        security TEXT PRIMARY KEY,
        market TEXT NOT NULL,
        code TEXT NOT NULL,
        name TEXT,
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_profile_code ON f10_profile (code)
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_financial (
        financial_id TEXT PRIMARY KEY,
        security TEXT NOT NULL,
        report_date INTEGER NOT NULL,
        report_type TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL,
        UNIQUE (security, report_date, report_type)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_financial_security ON f10_financial (security, report_date)
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_dividend (
        dividend_id TEXT PRIMARY KEY,
        security TEXT NOT NULL,
        ex_date INTEGER NOT NULL,
        plan_key TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL,
        UNIQUE (security, ex_date, plan_key)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_dividend_security ON f10_dividend (security, ex_date)
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_theme (
        theme_id TEXT PRIMARY KEY,
        security TEXT NOT NULL,
        theme_code TEXT NOT NULL DEFAULT '',
        theme_name TEXT,
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL,
        UNIQUE (security, theme_code)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_theme_code ON f10_theme (theme_code)
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_announcement (
        announcement_id TEXT PRIMARY KEY,
        security TEXT NOT NULL,
        announce_date INTEGER NOT NULL,
        title TEXT,
        url TEXT,
        payload_json TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL,
        UNIQUE (security, announcement_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_announcement_security ON f10_announcement (security, announce_date)
    """,
    """
    CREATE TABLE IF NOT EXISTS f10_attachment (
        sha256 TEXT PRIMARY KEY,
        rel_path TEXT NOT NULL,
        bytes INTEGER NOT NULL,
        media_type TEXT,
        source_url TEXT,
        security TEXT,
        fetched_ts INTEGER NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_f10_attachment_security ON f10_attachment (security)
    """,
    """
    CREATE TABLE IF NOT EXISTS adj_factor (
        security TEXT NOT NULL,
        trade_date INTEGER NOT NULL,
        factor REAL NOT NULL,
        source_version TEXT NOT NULL,
        updated_ts INTEGER NOT NULL,
        PRIMARY KEY (security, trade_date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS adj_factor_event (
        security TEXT NOT NULL,
        event_date INTEGER NOT NULL,
        event_time INTEGER NOT NULL DEFAULT 150000,
        qfq_scale REAL NOT NULL,
        qfq_offset REAL NOT NULL,
        hfq_scale REAL NOT NULL,
        hfq_offset REAL NOT NULL,
        content_hash TEXT NOT NULL,
        source_version TEXT NOT NULL,
        fetched_ts INTEGER NOT NULL,
        updated_ts INTEGER NOT NULL,
        PRIMARY KEY (security, event_date)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_adj_factor_event_security ON adj_factor_event (security)
    """,
)


def schema_statements() -> tuple[str, ...]:
    """返回冻结的 DDL 语句（幂等，可重复执行）。"""
    return _SCHEMA_STATEMENTS


def sqlite_readonly_uri(path: str | os.PathLike[str]) -> str:
    """返回 SQLite 只读 URI；只读连接不得切换 journal_mode。"""
    absolute = os.path.abspath(os.fspath(path)).replace("\\", "/")
    return "file:%s?mode=ro" % (absolute,)


def sqlite_connect(
    path: str | os.PathLike[str],
    *,
    readonly: bool = False,
    timeout_sec: float = 30.0,
    pragmas: Mapping[str, Any] | None = None,
) -> sqlite3.Connection:
    """打开 SQLite 连接并应用冻结的 PRAGMA。"""
    target = os.fspath(path)
    if readonly:
        conn = sqlite3.connect(sqlite_readonly_uri(target), uri=True, timeout=float(timeout_sec))
        applied = dict(SQLITE_READONLY_PRAGMAS)
    else:
        directory = os.path.dirname(os.path.abspath(target))
        if directory:
            os.makedirs(directory, exist_ok=True)
        conn = sqlite3.connect(target, timeout=float(timeout_sec))
        applied = dict(SQLITE_PRAGMAS)
    if pragmas:
        applied.update(pragmas)
    conn.row_factory = sqlite3.Row
    for key, value in applied.items():
        if isinstance(value, bool):
            literal = "ON" if value else "OFF"
        elif isinstance(value, str) and not value.lstrip("+-").isdigit():
            literal = value
        else:
            literal = str(int(value))
        conn.execute("PRAGMA %s=%s" % (key, literal))
    return conn


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """事务上下文：外层立即事务，内层复用已有事务，异常回滚。"""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def apply_schema(conn: sqlite3.Connection) -> int:
    """幂等创建 schema 并写入版本；返回 schema 版本。"""
    for statement in _SCHEMA_STATEMENTS:
        conn.execute(statement)
    current = schema_version_of(conn)
    if current is not None and current > SCHEMA_VERSION:
        raise EltdxConfigError(
            "数据库 schema 版本 %s 高于本代码支持的 %s，拒绝降级写入" % (current, SCHEMA_VERSION),
            code="eltdx.storage",
            detail={"schema_version": current, "supported": SCHEMA_VERSION},
        )
    with transaction(conn):
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('schema', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (SCHEMA_META_SCHEMA,),
        )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('eltdx_requirement', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (ELTDX_REQUIREMENT,),
        )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES ('eltdx_commit', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (ELTDX_COMMIT_PIN,),
        )
        legacy_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (ADJ_FACTOR_LEGACY_TABLE,),
        ).fetchone()
        legacy_rows = 0
        if legacy_table is not None:
            legacy_rows = int(
                conn.execute("SELECT COUNT(*) FROM %s" % (ADJ_FACTOR_LEGACY_TABLE,)).fetchone()[0]
            )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (LEGACY_ADJ_FACTOR_MARKER_KEY, LEGACY_ADJ_FACTOR_MARKER_VALUE),
        )
        conn.execute(
            "INSERT INTO schema_meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (LEGACY_ADJ_FACTOR_MARKER_KEY + "_rows", str(legacy_rows)),
        )
    return SCHEMA_VERSION


def schema_version_of(conn: sqlite3.Connection) -> int | None:
    """读取数据库中的 schema 版本；不存在时返回 None。"""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_meta'"
    ).fetchone()
    if row is None:
        return None
    row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    if row is None:
        return None
    try:
        return int(row[0])
    except (TypeError, ValueError):
        raise EltdxConfigError(
            "schema_meta.schema_version 不是整数：%r" % (row[0],),
            code="eltdx.storage",
        ) from None


def migrate_schema(conn: sqlite3.Connection) -> int:
    """v1 -> v2 增量迁移（幂等）；等价于 apply_schema，语义见契约文档。"""
    return apply_schema(conn)


def legacy_adj_factor_rows(conn: sqlite3.Connection) -> int:
    """返回 v1 遗留单因子表的行数；表不存在时返回 0。"""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (ADJ_FACTOR_LEGACY_TABLE,),
    ).fetchone()
    if row is None:
        return 0
    return int(conn.execute("SELECT COUNT(*) FROM %s" % (ADJ_FACTOR_LEGACY_TABLE,)).fetchone()[0])


def read_adj_factor_events(conn: sqlite3.Connection, security: str | None = None) -> list[dict[str, Any]]:
    """读取复权事件（含 scale+offset 四元组），按证券与事件日期升序。

    表缺失抛 eltdx.storage；行损坏抛 eltdx.adj，不把无法表示的系数交给调用方。
    返回值必须经 wt_multiplicative_series 判定后才能进入 load_adj_factors。
    """
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (ADJ_FACTOR_EVENT_TABLE,),
    ).fetchone()
    if row is None:
        raise EltdxConfigError(
            "数据库缺少 %s 表，请先执行 apply_schema/migrate_schema" % (ADJ_FACTOR_EVENT_TABLE,),
            code="eltdx.storage",
            detail={"table": ADJ_FACTOR_EVENT_TABLE},
        )
    sql = (
        "SELECT security, event_date, event_time, qfq_scale, qfq_offset, hfq_scale, hfq_offset, "
        "content_hash, source_version, fetched_ts, updated_ts FROM %s" % (ADJ_FACTOR_EVENT_TABLE,)
    )
    params: tuple[Any, ...] = ()
    if security:
        sql += " WHERE security=?"
        params = (security,)
    sql += " ORDER BY security, event_date"
    rows = conn.execute(sql, params).fetchall()
    result: list[dict[str, Any]] = []
    for item in rows:
        try:
            factor = AdjustmentFactor.from_record(
                {
                    "event_date": item["event_date"],
                    "event_time": item["event_time"],
                    "qfq_scale": item["qfq_scale"],
                    "qfq_offset": item["qfq_offset"],
                    "hfq_scale": item["hfq_scale"],
                    "hfq_offset": item["hfq_offset"],
                }
            )
        except EltdxError as exc:
            raise type(exc)(
                "复权事件行损坏：%s" % (exc,),
                code=exc.code,
                detail={**exc.detail, "security": item["security"], "event_date": item["event_date"]},
            ) from None
        payload = factor.as_dict()
        payload.update(
            {
                "security": item["security"],
                "content_hash": item["content_hash"],
                "source_version": item["source_version"],
                "fetched_ts": int(item["fetched_ts"]),
                "updated_ts": int(item["updated_ts"]),
            }
        )
        result.append(payload)
    return result


# ---------------------------------------------------------------------------
# 单写入者锁
# ---------------------------------------------------------------------------


class EltdxWriterLock:
    """基于操作系统文件锁的单写入者契约。

    Windows 使用 msvcrt.locking，POSIX 使用 fcntl.flock；锁文件位于数据根目录，
    不参与备份。多进程同时写 SQLite 时第二个进程必须快速失败。
    """

    def __init__(self, path: str | os.PathLike[str], *, timeout: float = 0.0, poll_interval: float = 0.05):
        self.path = os.path.abspath(os.fspath(path))
        self.timeout = float(timeout)
        self.poll_interval = max(0.005, float(poll_interval))
        self._handle: Any = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> 'EltdxWriterLock':
        if self._handle is not None:
            return self
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        handle = open(self.path, "a+b")
        try:
            while True:
                if _try_lock(handle):
                    handle.seek(0)
                    handle.truncate()
                    handle.write(("pid=%d\n" % (os.getpid(),)).encode("ascii"))
                    handle.flush()
                    self._handle = handle
                    return self
                if time.monotonic() >= deadline:
                    raise EltdxWriterBusyError(
                        "已有进程持有 eltdx 写入锁：%s" % (self.path,),
                        detail={"path": self.path},
                    )
                time.sleep(self.poll_interval)
        except BaseException:
            _unlock(handle)
            handle.close()
            raise

    def release(self) -> None:
        handle = self._handle
        if handle is None:
            return
        self._handle = None
        try:
            _unlock(handle)
        finally:
            handle.close()

    def __enter__(self) -> 'EltdxWriterLock':
        return self.acquire()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def _try_lock(handle: Any) -> bool:
    if sys.platform.startswith("win"):
        import msvcrt

        try:
            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle: Any) -> None:
    try:
        if sys.platform.startswith("win"):
            import msvcrt

            try:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl

            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
    except (OSError, ValueError):
        pass


# ---------------------------------------------------------------------------
# 备份与恢复
# ---------------------------------------------------------------------------


def backup_database(
    source: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """用 SQLite 在线备份 API 生成一致性备份，并校验完整性与 hash。"""
    source_path = os.path.abspath(os.fspath(source))
    destination_path = os.path.abspath(os.fspath(destination))
    if not os.path.isfile(source_path):
        raise EltdxConfigError(
            "备份源数据库不存在：%s" % (source_path,),
            code="eltdx.storage",
            detail={"source": source_path},
        )
    if source_path == destination_path:
        raise EltdxConfigError("备份目标不得与源相同", code="eltdx.storage", detail={"path": source_path})
    if os.path.exists(destination_path) and not overwrite:
        raise EltdxConfigError(
            "备份目标已存在，需显式 overwrite=True：%s" % (destination_path,),
            code="eltdx.storage",
            detail={"destination": destination_path},
        )
    directory = os.path.dirname(destination_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    if os.path.exists(destination_path) and overwrite:
        os.unlink(destination_path)
    source_conn = sqlite3.connect(source_path, timeout=30.0)
    target_conn = sqlite3.connect(destination_path, timeout=30.0)
    try:
        source_conn.backup(target_conn)
        target_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        integrity = target_conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise EltdxConfigError(
                "备份完整性校验失败：%r" % (integrity,),
                code="eltdx.storage",
                detail={"destination": destination_path},
            )
        version = schema_version_of(target_conn)
    except BaseException:
        target_conn.close()
        source_conn.close()
        with contextlib.suppress(OSError):
            os.unlink(destination_path)
        raise
    else:
        target_conn.close()
        source_conn.close()
    return {
        "source": source_path,
        "destination": destination_path,
        "bytes": os.path.getsize(destination_path),
        "sha256": sha256_file(destination_path),
        "schema_version": version,
    }


def restore_database(
    backup: str | os.PathLike[str],
    target: str | os.PathLike[str],
    *,
    overwrite: bool = False,
) -> dict[str, Any]:
    """从备份恢复数据库；先校验备份可读，再原子替换目标。"""
    backup_path = os.path.abspath(os.fspath(backup))
    target_path = os.path.abspath(os.fspath(target))
    if not os.path.isfile(backup_path):
        raise EltdxConfigError(
            "备份文件不存在：%s" % (backup_path,),
            code="eltdx.storage",
            detail={"backup": backup_path},
        )
    probe = sqlite3.connect(sqlite_readonly_uri(backup_path), uri=True)
    try:
        integrity = probe.execute("PRAGMA integrity_check").fetchone()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise EltdxConfigError(
                "备份文件完整性校验失败：%r" % (integrity,),
                code="eltdx.storage",
                detail={"backup": backup_path},
            )
    finally:
        probe.close()
    if os.path.exists(target_path) and not overwrite:
        raise EltdxConfigError(
            "恢复目标已存在，需显式 overwrite=True：%s" % (target_path,),
            code="eltdx.storage",
            detail={"target": target_path},
        )
    directory = os.path.dirname(target_path) or "."
    os.makedirs(directory, exist_ok=True)
    temporary = target_path + ".restore-tmp"
    with contextlib.suppress(OSError):
        os.unlink(temporary)
    source_conn = sqlite3.connect(sqlite_readonly_uri(backup_path), uri=True)
    target_conn = sqlite3.connect(temporary)
    try:
        source_conn.backup(target_conn)
        target_conn.execute("PRAGMA integrity_check").fetchone()
    finally:
        target_conn.close()
        source_conn.close()
    os.replace(temporary, target_path)
    return {
        "backup": backup_path,
        "target": target_path,
        "bytes": os.path.getsize(target_path),
        "sha256": sha256_file(target_path),
    }
