"""附件下载：显式配置、host 白名单、大小/超时约束和内容哈希。

公告正文 PDF 的 URL 来自上游（真实样本是 data.tdx.com.cn），默认**不下载**：
只有调用方显式给出 AttachmentPolicy(enabled=True, allowed_hosts=(...)) 才会联网，
并且：

* 只允许 http/https，且 host 必须精确在白名单里（大小写不敏感）；
* 拒绝带 userinfo 的 URL，拒绝跨 host 重定向（3xx 直接失败）；
* Content-Length 与流式读取都受 max_bytes 限制；
* 读取完成后按 SHA-256 落盘，索引行由调用方写入 f10_attachment。
"""

from __future__ import annotations

import time
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping
from urllib.parse import urlsplit

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxRecordError, sha256_hex

from .attachments import save_attachment

__all__ = [
    "AttachmentPolicy",
    "DEFAULT_MAX_BYTES",
    "fetch_attachment",
    "save_remote_attachment",
]

#: 单个附件默认上限：20 MiB。
DEFAULT_MAX_BYTES = 20 * 1024 * 1024

#: 单次读取块大小。
CHUNK_SIZE = 64 * 1024


@dataclass(frozen=True)
class AttachmentPolicy:
    """附件下载策略；enabled=False 时任何下载请求都会被拒绝。"""

    enabled: bool = False
    allowed_hosts: tuple[str, ...] = ()
    max_bytes: int = DEFAULT_MAX_BYTES
    timeout_sec: float = 10.0

    def __post_init__(self) -> None:
        if isinstance(self.max_bytes, bool) or not isinstance(self.max_bytes, int) or self.max_bytes <= 0:
            raise EltdxConfigError(
                "附件大小上限必须是正整数",
                detail={"max_bytes": self.max_bytes},
            )
        if float(self.timeout_sec) <= 0:
            raise EltdxConfigError(
                "附件下载超时必须为正数",
                detail={"timeout_sec": self.timeout_sec},
            )

    def normalized_hosts(self) -> tuple[str, ...]:
        return tuple(sorted({str(host).strip().lower() for host in self.allowed_hosts if str(host).strip()}))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """禁止重定向：跨 host 跳转必须由调用方重新配置白名单。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 - 标准接口
        return None


def _default_fetcher(url: str, timeout: float) -> tuple[int, Mapping[str, str], Iterator[bytes]]:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "wtpy-eltdx-f10/1 (+offline-contract)"},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    response = opener.open(request, timeout=float(timeout))
    headers = {str(key).lower(): str(value) for key, value in response.headers.items()}

    def chunks() -> Iterator[bytes]:
        try:
            while True:
                block = response.read(CHUNK_SIZE)
                if not block:
                    break
                yield block
        finally:
            response.close()

    return int(getattr(response, "status", 0) or 0), headers, chunks()


def _validate_url(url: Any, policy: AttachmentPolicy) -> str:
    if not policy.enabled:
        raise EltdxConfigError(
            "附件下载未启用：必须显式配置 AttachmentPolicy(enabled=True) 与 host 白名单",
            detail={"url": str(url)[:200]},
        )
    if not isinstance(url, str) or not url.strip():
        raise EltdxRecordError("附件 URL 必须是非空字符串", detail={"url": url})
    text = url.strip()
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise EltdxConfigError(
            "附件 URL 只允许 http/https",
            detail={"url": text[:200], "scheme": parts.scheme},
        )
    if parts.username or parts.password:
        raise EltdxConfigError(
            "附件 URL 不允许携带用户信息",
            detail={"url": text[:200]},
        )
    host = (parts.hostname or "").lower()
    if not host:
        raise EltdxConfigError("附件 URL 缺少 host", detail={"url": text[:200]})
    if host not in policy.normalized_hosts():
        raise EltdxConfigError(
            "附件 host 不在白名单内",
            detail={"host": host, "allowed": list(policy.normalized_hosts())},
        )
    return text


def fetch_attachment(
    url: Any,
    policy: AttachmentPolicy,
    *,
    fetcher: Callable[[str, float], tuple[int, Mapping[str, str], Iterator[bytes]]] | None = None,
) -> tuple[bytes, str | None]:
    """按策略下载一个附件，返回 (bytes, content_type)。任何越界都直接失败。"""
    target = _validate_url(url, policy)
    fetch = fetcher or _default_fetcher
    status, headers, chunks = fetch(target, float(policy.timeout_sec))
    if status and not 200 <= int(status) < 300:
        raise EltdxRecordError(
            "附件下载返回非成功状态码",
            detail={"url": target[:200], "status": int(status)},
        )
    length = headers.get("content-length") or headers.get("Content-Length")
    if length is not None:
        try:
            declared = int(str(length).strip())
        except (TypeError, ValueError):
            declared = None
        if declared is not None and declared > policy.max_bytes:
            raise EltdxRecordError(
                "附件超过配置的大小上限",
                detail={"url": target[:200], "declared_bytes": declared, "max_bytes": policy.max_bytes},
            )
    buffer = bytearray()
    for chunk in chunks:
        if not chunk:
            continue
        buffer.extend(chunk)
        if len(buffer) > policy.max_bytes:
            raise EltdxRecordError(
                "附件流式读取超过配置的大小上限",
                detail={"url": target[:200], "max_bytes": policy.max_bytes},
            )
    if not buffer:
        raise EltdxRecordError("附件内容为空", detail={"url": target[:200]})
    media_type = headers.get("content-type") or headers.get("Content-Type")
    return bytes(buffer), (media_type.split(";")[0].strip() if media_type else None)


def save_remote_attachment(
    storage: Any,
    url: Any,
    policy: AttachmentPolicy,
    *,
    security: str | None = None,
    fetcher: Callable[[str, float], tuple[int, Mapping[str, str], Iterator[bytes]]] | None = None,
    clock: Any = None,
) -> dict[str, Any]:
    """下载并按 SHA-256 落盘，返回可直接写 f10_attachment 的元数据。"""
    data, media_type = fetch_attachment(url, policy, fetcher=fetcher)
    # save_attachment 的 clock 参数是取时间戳的 callable，这里统一折算成整数秒。
    if clock is not None and callable(clock):
        fetched_ts = int(clock())
    elif clock is not None:
        fetched_ts = int(clock)
    else:
        fetched_ts = int(time.time())
    meta = save_attachment(
        storage,
        data,
        media_type=media_type,
        source_url=str(url).strip(),
        security=security,
        filename=str(url).strip().rsplit("/", 1)[-1],
        fetched_ts=fetched_ts,
    )
    meta["sha256_verified"] = sha256_hex(data) == meta["sha256"]
    return meta
