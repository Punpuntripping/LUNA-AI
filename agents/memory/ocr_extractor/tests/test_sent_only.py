"""OCR reads only the files a message carried (owner 2026-12-10, convo 71f57f5c):
an upload removed from the composer before sending, or never sent, is not read,
billed or marked. A failed link read keeps every candidate (fail open)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agents.memory.attachment_segmenter.tests.fake_supabase import FakeSupabase
from agents.memory.ocr_extractor import runner as ocr_runner
from agents.memory.ocr_extractor.models import OcrExtractionStats

USER = "user-1"
SETTINGS = SimpleNamespace(STORAGE_BUCKET_DOCUMENTS="documents")


@pytest.fixture(autouse=True)
def _every_file_sent():
    """Overrides the conftest fixture: the real message-link lookup here."""
    yield


def _row(item, mime="text/plain"):
    return {
        "item_id": item, "conversation_id": "c1", "kind": "attachment", "deleted_at": None,
        "title": f"{item}.pdf", "storage_path": f"u/{item}.pdf",
        "metadata": {"mime_type": mime, "file_size_bytes": 10, "upload_status": "ready"},
    }


def _db(rows, links, **kw):
    return FakeSupabase(
        {"workspace_items": rows, "message_attachments": [{"message_id": "m1", "document_id": d} for d in links]},
        **kw,
    )


def _status(db, item):
    row = next(r for r in db.tables["workspace_items"] if r["item_id"] == item)
    return row["metadata"].get("ocr_status")


def test_a_file_never_sent_is_not_read_or_marked():
    # text/plain is screened out (skipped_unsupported) with no OCR call: the pick
    # is what is under test, not the extraction.
    db = _db([_row("sent"), _row("stray")], links=["sent"])
    stats = OcrExtractionStats()
    asyncio.run(ocr_runner._run_inner(db, "c1", USER, stats, SETTINGS))
    assert stats.candidates == 1 and stats.skipped_unsupported == 1
    assert _status(db, "sent") == "skipped_unsupported"
    assert _status(db, "stray") is None  # untouched: a later send still reads it


def test_no_file_sent_means_no_candidate():
    db = _db([_row("stray")], links=[])
    stats = OcrExtractionStats()
    asyncio.run(ocr_runner._run_inner(db, "c1", USER, stats, SETTINGS))
    assert stats.candidates == 0
    assert _status(db, "stray") is None


def test_a_failed_link_read_keeps_every_candidate():
    db = _db([_row("sent"), _row("stray")], links=["sent"], fail={"message_attachments"})
    stats = OcrExtractionStats()
    asyncio.run(ocr_runner._run_inner(db, "c1", USER, stats, SETTINGS))
    assert stats.candidates == 2


def test_the_extracting_line_follows_the_same_pick():
    pdf = "application/pdf"
    assert not ocr_runner.has_unread_attachments(_db([_row("stray", pdf)], links=[]), "c1")
    assert ocr_runner.has_unread_attachments(_db([_row("stray", pdf), _row("sent", pdf)], links=["sent"]), "c1")
    assert ocr_runner.has_unread_attachments(
        _db([_row("stray", pdf)], links=[], fail={"message_attachments"}), "c1",
    )
