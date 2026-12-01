"""eltdx F10 本地库（T04）。

SQLite 是唯一存储后端，只复用 T01 冻结契约：

* 目录、sqlite 文件、raw/attachments/backups/state 布局：wtpy.apps.EltdxConfig；
* 代码、日期、确定性 JSON、SHA-256、错误码：wtpy.apps.EltdxCommon；
* 单写入者、WAL、事务、备份/恢复：EltdxWriterLock / transaction /
  backup_database / restore_database。

模块导入不联网、不写盘、不要求安装 eltdx。F10 采集动作只在 CLI/定时任务里执行，
不得放进实时 Parser 回调。
"""

from .attachments import (
    ATTACHMENT_DATASET,
    ATTACHMENT_EXTENSIONS,
    attachment_path,
    extension_for,
    normalize_attachment,
    save_attachment,
)
from .models import (
    ADJ_EVENT_DATASET,
    ADJ_FACTOR_DATASET,
    DATASET_SPECS,
    AdjEventRecord,
    AdjFactorRecord,
    DatasetSpec,
    F10Record,
    build_adj_factor,
    build_record,
    dataset_spec,
    normalize_security,
    record_id_for,
)
from .collector import (
    COLLECT_SCHEMA,
    COLLECTABLE_DATASETS,
    CollectConfig,
    F10Collector,
    PENDING_ADJUSTMENT_FACTORS,
)
from .downloads import (
    DEFAULT_MAX_BYTES,
    AttachmentPolicy,
    fetch_attachment,
    save_remote_attachment,
)
from .mapping import (
    affine_factor_records,
    announcement_records,
    dividend_records,
    financial_records,
    profile_record,
    require_ok,
    response_tables,
    theme_records,
)
from .source import (
    F10Source,
    TdxF10Source,
    detect_source_version,
    open_source,
    wire_code,
)
from .store import F10Store
from .verify import VERIFY_SCHEMA, verify_database, verify_store

__all__ = [
    "ADJ_FACTOR_DATASET",
    "ATTACHMENT_DATASET",
    "COLLECTABLE_DATASETS",
    "COLLECT_SCHEMA",
    "DEFAULT_MAX_BYTES",
    "AttachmentPolicy",
    "CollectConfig",
    "F10Collector",
    "F10Source",
    "PENDING_ADJUSTMENT_FACTORS",
    "TdxF10Source",
    "affine_factor_records",
    "announcement_records",
    "detect_source_version",
    "dividend_records",
    "fetch_attachment",
    "financial_records",
    "open_source",
    "profile_record",
    "require_ok",
    "response_tables",
    "save_remote_attachment",
    "theme_records",
    "wire_code",
    "ATTACHMENT_DATASET",
    "ATTACHMENT_EXTENSIONS",
    "DATASET_SPECS",
    "AdjFactorRecord",
    "DatasetSpec",
    "F10Record",
    "F10Store",
    "VERIFY_SCHEMA",
    "attachment_path",
    "ADJ_EVENT_DATASET",
    "AdjEventRecord",
    "build_adj_factor",
    "build_adj_factor_event",
    "build_record",
    "dataset_spec",
    "extension_for",
    "normalize_attachment",
    "normalize_security",
    "record_id_for",
    "save_attachment",
    "verify_database",
    "verify_store",
]
