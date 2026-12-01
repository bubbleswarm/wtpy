"""T04: 附件下载策略（host 白名单、大小、超时）与 SHA-256 落盘。"""

from __future__ import annotations

import os

import pytest

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxRecordError, sha256_hex
from wtpy.apps.eltdx_f10 import AttachmentPolicy, fetch_attachment, save_remote_attachment

URL = "http://data.tdx.com.cn/tdxfiles/pdf_abg_sh/202611/600000_20261130_GGW2.pdf"
POLICY = AttachmentPolicy(enabled=True, allowed_hosts=("data.tdx.com.cn",), max_bytes=1024)


def _fetcher(payload: bytes = b"%PDF-1.4\nx\n%%EOF\n", status: int = 200, headers=None):
    def fetch(url: str, timeout: float):
        response_headers = {"content-type": "application/pdf; charset=binary"}
        response_headers.update(headers or {})
        return status, response_headers, iter([payload])

    return fetch


def test_policy_is_off_by_default() -> None:
    with pytest.raises(EltdxConfigError):
        fetch_attachment(URL, AttachmentPolicy(), fetcher=_fetcher())


def test_rejects_non_http_and_userinfo() -> None:
    with pytest.raises(EltdxConfigError):
        fetch_attachment("file:///etc/passwd", POLICY, fetcher=_fetcher())
    with pytest.raises(EltdxConfigError):
        fetch_attachment("http://user:pass@data.tdx.com.cn/a.pdf", POLICY, fetcher=_fetcher())


def test_rejects_host_outside_allowlist() -> None:
    with pytest.raises(EltdxConfigError) as info:
        fetch_attachment("http://evil.invalid/a.pdf", POLICY, fetcher=_fetcher())
    assert info.value.detail["host"] == "evil.invalid"


def test_declared_and_streamed_size_limits() -> None:
    with pytest.raises(EltdxRecordError):
        fetch_attachment(URL, POLICY, fetcher=_fetcher(headers={"content-length": "2048"}))
    with pytest.raises(EltdxRecordError):
        fetch_attachment(URL, POLICY, fetcher=_fetcher(payload=b"x" * 2048))


def test_rejects_error_status_and_empty_body() -> None:
    with pytest.raises(EltdxRecordError) as info:
        fetch_attachment(URL, POLICY, fetcher=_fetcher(status=404))
    assert info.value.detail["status"] == 404
    with pytest.raises(EltdxRecordError):
        fetch_attachment(URL, POLICY, fetcher=_fetcher(payload=b""))


def test_success_returns_bytes_and_media_type() -> None:
    data, media_type = fetch_attachment(URL, POLICY, fetcher=_fetcher())
    assert data.startswith(b"%PDF-1.4")
    assert media_type == "application/pdf"


def test_save_remote_attachment_writes_content_addressed_file(storage) -> None:
    payload = b"%PDF-1.4\nsaved attachment\n%%EOF\n"
    meta = save_remote_attachment(storage, URL, POLICY, security="SSE.600000", fetcher=_fetcher(payload))
    assert meta["sha256"] == sha256_hex(payload)
    assert meta["sha256_verified"] is True
    assert meta["security"] == "SSE.600000"
    assert meta["source_url"] == URL
    path = os.path.join(storage.attachments_dir, meta["rel_path"].split("/", 1)[1])
    assert os.path.isfile(path)
    with open(path, "rb") as handle:
        assert handle.read() == payload
