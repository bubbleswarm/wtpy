"""附件按 SHA-256 落盘与索引（T04）。

冻结契约（EltdxConfig 第十三节）：

* 附件目录 <root>/attachments/<sha256 前 2 位>/<sha256>.<ext>；
* 数据库只保存 sha256、相对路径、字节数、媒体类型、来源 URL 和采集时间；
* 文件内容不入库，也不写入 DSB。

写入语义：内容寻址 + 原子替换。同一内容重复保存命中同一路径且不重写文件；
既有文件内容与期望哈希不一致时必须报错，绝不覆盖。
"""

from __future__ import annotations

import os
import tempfile
from typing import Any, Mapping

from wtpy.apps.EltdxCommon import (
    EltdxConfigError,
    EltdxRecordError,
    sha256_file,
    sha256_hex,
)
from wtpy.apps.EltdxConfig import EltdxStorage

from .models import normalize_security, resolve_timestamp

__all__ = [
    "ATTACHMENT_DATASET",
    "ATTACHMENT_EXTENSIONS",
    "attachment_path",
    "attachment_rel_path",
    "extension_for",
    "normalize_attachment",
    "save_attachment",
]

ATTACHMENT_DATASET = "attachment"

#: 媒体类型到扩展名的固定映射；未识别时退回 .bin，不做内容嗅探。
ATTACHMENT_EXTENSIONS = {
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/json": ".json",
    "application/xml": ".xml",
    "text/plain": ".txt",
    "text/html": ".html",
    "text/csv": ".csv",
    "application/msword": ".doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.ms-excel": ".xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}

_DEFAULT_EXTENSION = ".bin"


def extension_for(media_type: Any = None, filename: Any = None) -> str:
    """确定附件扩展名：先看文件名后缀，再看媒体类型映射，最后 .bin。"""
    if isinstance(filename, str) and filename.strip():
        suffix = os.path.splitext(filename.strip())[1].lower()
        if suffix and _valid_extension(suffix):
            return suffix
    if isinstance(media_type, str) and media_type.strip():
        mapped = ATTACHMENT_EXTENSIONS.get(media_type.strip().lower())
        if mapped:
            return mapped
    return _DEFAULT_EXTENSION


def _valid_extension(value: str) -> bool:
    if not value.startswith(".") or len(value) > 12:
        return False
    return value[1:].isalnum()


def _normalize_extension(value: str) -> str:
    text = value.strip().lower()
    if not text.startswith("."):
        text = "." + text
    if not _valid_extension(text):
        raise EltdxConfigError(
            "附件扩展名非法：%r" % (value,),
            detail={"extension": value},
        )
    return text


def attachment_rel_path(digest: str, extension: str = _DEFAULT_EXTENSION) -> str:
    """返回冻结布局下的相对路径（统一使用 / 分隔，便于跨平台比对）。"""
    if not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise EltdxConfigError(
            "附件 sha256 必须是 64 位小写十六进制",
            detail={"sha256": digest},
        )
    ext = _normalize_extension(extension)
    return "attachments/" + digest[:2] + "/" + digest + ext


def normalize_rel_path(rel_path: Any) -> str:
    """校验并归一相对路径，拒绝绝对路径、盘符和 .. 穿越。"""
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise EltdxConfigError("附件相对路径必须是非空字符串", detail={"rel_path": rel_path})
    text = rel_path.strip().replace("\\", "/")
    if text.startswith("/") or os.path.isabs(text):
        raise EltdxConfigError("附件相对路径不得为绝对路径", detail={"rel_path": rel_path})
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        raise EltdxConfigError("附件相对路径不得为空", detail={"rel_path": rel_path})
    if ":" in parts[0]:
        raise EltdxConfigError("附件相对路径不得包含盘符", detail={"rel_path": rel_path})
    if any(part == ".." for part in parts):
        raise EltdxConfigError("附件相对路径不得包含上级目录", detail={"rel_path": rel_path})
    return "/".join(parts)


def attachment_path(storage: EltdxStorage, rel_path: Any) -> str:
    """把数据库中的相对路径解析为根目录下的绝对路径。"""
    normalized = normalize_rel_path(rel_path)
    absolute = os.path.abspath(os.path.join(storage.root, *normalized.split("/")))
    root = os.path.abspath(storage.root)
    if os.path.commonpath([absolute, root]) != root:
        raise EltdxConfigError(
            "附件路径越出数据根目录",
            detail={"rel_path": normalized, "root": root},
        )
    return absolute


def _validate_layout(rel_path: str, digest: str) -> None:
    parts = rel_path.split("/")
    if len(parts) != 3 or parts[0] != "attachments":
        raise EltdxConfigError(
            "附件相对路径必须形如 attachments/<前2位>/<sha256>.<ext>",
            detail={"rel_path": rel_path},
        )
    if parts[1] != digest[:2]:
        raise EltdxConfigError(
            "附件子目录必须是 sha256 前 2 位",
            detail={"rel_path": rel_path, "expected": digest[:2]},
        )
    if os.path.splitext(parts[2])[0] != digest:
        raise EltdxConfigError(
            "附件文件名必须等于 sha256",
            detail={"rel_path": rel_path, "sha256": digest},
        )


def _write_bytes_atomic(path: str, data: bytes) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(mode="wb", dir=directory, prefix=".tmp-", delete=False)
    temp_path = handle.name
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def save_attachment(
    storage: EltdxStorage,
    data: Any,
    *,
    media_type: str | None = None,
    source_url: str | None = None,
    security: str | None = None,
    extension: str | None = None,
    filename: str | None = None,
    fetched_ts: int | None = None,
    clock: Any = None,
) -> dict[str, Any]:
    """把附件内容按 SHA-256 落盘，返回可直接写索引行的元数据。"""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise EltdxRecordError(
            "附件内容必须是字节串",
            detail={"type": type(data).__name__},
        )
    raw = bytes(data)
    digest = sha256_hex(raw)
    ext = _normalize_extension(extension) if extension else extension_for(media_type, filename)
    rel_path = attachment_rel_path(digest, ext)
    path = attachment_path(storage, rel_path)
    if os.path.exists(path):
        actual = sha256_file(path)
        if actual != digest:
            raise EltdxConfigError(
                "既有附件内容与期望 SHA-256 不一致，拒绝覆盖",
                code="eltdx.storage",
                detail={"path": path, "expected": digest, "actual": actual},
            )
    else:
        _write_bytes_atomic(path, raw)
    timestamp = resolve_timestamp(fetched_ts if fetched_ts is not None else clock, field="fetched_ts")
    return {
        "sha256": digest,
        "rel_path": rel_path,
        "bytes": len(raw),
        "media_type": media_type,
        "source_url": source_url,
        "security": normalize_security(security) if security else None,
        "fetched_ts": timestamp,
    }


def normalize_attachment(
    record: Any,
    *,
    fetched_ts: int | None = None,
    clock: Any = None,
) -> dict[str, Any]:
    """规范化一条附件索引记录（只保存元数据，不读取也不下载文件）。"""
    if not isinstance(record, Mapping):
        raise EltdxRecordError(
            "附件索引记录必须是映射",
            detail={"type": type(record).__name__},
        )
    digest = record.get("sha256")
    if not isinstance(digest, str) or len(digest.strip()) != 64 or any(
        ch not in "0123456789abcdef" for ch in digest.strip().lower()
    ):
        raise EltdxRecordError(
            "附件 sha256 必须是 64 位十六进制",
            detail={"sha256": digest},
        )
    digest = digest.strip().lower()
    rel_path = normalize_rel_path(record.get("rel_path"))
    _validate_layout(rel_path, digest)
    size = record.get("bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise EltdxRecordError(
            "附件字节数必须是非负整数",
            detail={"sha256": digest, "bytes": size},
        )
    media_type = record.get("media_type")
    if media_type is not None and not isinstance(media_type, str):
        raise EltdxRecordError(
            "附件媒体类型必须是字符串或 null",
            detail={"sha256": digest, "media_type": media_type},
        )
    source_url = record.get("source_url")
    if source_url is not None and not isinstance(source_url, str):
        raise EltdxRecordError(
            "附件来源 URL 必须是字符串或 null",
            detail={"sha256": digest, "source_url": source_url},
        )
    security = record.get("security")
    timestamp = resolve_timestamp(fetched_ts if fetched_ts is not None else clock, field="fetched_ts")
    return {
        "sha256": digest,
        "rel_path": rel_path,
        "bytes": size,
        "media_type": media_type,
        "source_url": source_url,
        "security": normalize_security(security) if security else None,
        "fetched_ts": timestamp,
    }
