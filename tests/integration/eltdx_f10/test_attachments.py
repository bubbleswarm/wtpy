"""T04: 附件按 SHA-256 内容寻址落盘与索引一致性。"""

from __future__ import annotations

import os

import pytest

from wtpy.apps.EltdxCommon import EltdxConfigError, EltdxRecordError, sha256_hex
from wtpy.apps.eltdx_f10 import (
    attachment_path,
    normalize_attachment,
    save_attachment,
    verify_database,
)

from _f10_support import fixture_records

PDF_BYTES = b"%PDF-1.4\nsynthetic eltdx attachment for offline tests\n%%EOF\n"


def test_save_attachment_is_content_addressed(storage) -> None:
    meta = save_attachment(
        storage,
        PDF_BYTES,
        media_type="application/pdf",
        source_url="https://example.invalid/a.pdf",
        security="SSE.600000",
    )
    digest = sha256_hex(PDF_BYTES)
    assert meta["sha256"] == digest
    assert meta["bytes"] == len(PDF_BYTES)
    assert meta["security"] == "SSE.600000"
    assert meta["rel_path"] == "attachments/%s/%s.pdf" % (digest[:2], digest)

    path = attachment_path(storage, meta["rel_path"])
    assert os.path.isfile(path)
    with open(path, "rb") as handle:
        assert handle.read() == PDF_BYTES

    # 同一内容重复保存不会产生新文件，也不改哈希。
    again = save_attachment(storage, PDF_BYTES, media_type="application/pdf")
    assert again["sha256"] == digest
    assert again["rel_path"] == meta["rel_path"]


def test_register_attachment_is_idempotent(store, storage) -> None:
    meta = save_attachment(storage, PDF_BYTES, media_type="application/pdf", security="SSE.600000")
    first = store.register_attachments([meta])
    second = store.register_attachments([meta])

    assert first["counts"]["added"] == 1
    assert second["counts"]["duplicate"] == 1
    assert store.counts()["f10_attachment"] == 1

    result = verify_database(storage, require_attachment_files=True)
    assert result["ok"] is True, result["checks"]
    assert result["attachments"]["checked"] == 1
    assert result["attachments"]["missing"] == 0


def test_index_only_records_verify_with_warning(store, storage) -> None:
    records = fixture_records("f10_attachment_index_sample.json")
    report = store.register_attachments(records)
    assert report["counts"]["added"] == 1

    lenient = verify_database(storage)
    assert lenient["ok"] is True
    assert lenient["attachments"]["missing"] == 1
    assert any("附件" in warning for warning in lenient["warnings"])

    strict = verify_database(storage, require_attachment_files=True)
    assert strict["ok"] is False
    failed = {check["name"] for check in strict["checks"] if not check["ok"]}
    assert "attachment.files" in failed


def test_tampered_attachment_is_detected(store, storage) -> None:
    meta = save_attachment(storage, PDF_BYTES, media_type="application/pdf")
    store.register_attachments([meta])
    path = attachment_path(storage, meta["rel_path"])
    with open(path, "wb") as handle:
        handle.write(b"tampered")

    result = verify_database(storage, require_attachment_files=True)
    assert result["ok"] is False
    assert result["attachments"]["mismatched"] == 1


def test_attachment_metadata_validation() -> None:
    with pytest.raises(EltdxRecordError):
        normalize_attachment({"sha256": "not-a-digest", "rel_path": "attachments/x.pdf", "bytes": 1})

    digest = "a" * 64
    with pytest.raises((EltdxRecordError, EltdxConfigError)):
        normalize_attachment(
            {"sha256": digest, "rel_path": "../../etc/passwd", "bytes": 1}
        )
    with pytest.raises((EltdxRecordError, EltdxConfigError)):
        normalize_attachment(
            {"sha256": digest, "rel_path": "attachments/%s/%s.pdf" % (digest[:2], digest), "bytes": -1}
        )
    with pytest.raises((EltdxRecordError, EltdxConfigError)):
        normalize_attachment({"sha256": digest, "rel_path": "attachments/x.pdf", "bytes": 1})


def test_save_attachment_rejects_non_bytes_and_bad_extension(storage) -> None:
    with pytest.raises(EltdxRecordError):
        save_attachment(storage, "not-bytes\\n")
    with pytest.raises((EltdxRecordError, EltdxConfigError)):
        save_attachment(storage, PDF_BYTES, extension="../exe")
