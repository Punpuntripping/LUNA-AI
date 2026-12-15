"""``simple_search`` opening a consultation draft (owner 2026-12-15).

``search_topics`` still returns drafts, so every level that opens a regulation
(the whole document, a chunk, an article) prints the draft line right under its
header. A law in force opens byte-identically; a repealed law keeps its repeal
line and gets no draft line. Law names invented. Sync only, no network.
"""
from __future__ import annotations

import asyncio
from datetime import date

import pytest

from agents.simple_search import unfold as unfold_module
from agents.simple_search.models import ResolvedObject
from agents.simple_search.prompts import _SHARED_ROLE
from agents.simple_search.tests.test_searcher_versions import (
    FakeSupabase,
    article,
    chunk,
    regulation,
)
from agents.simple_search.unfold import unfold
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR
from shared.library.supersession import reset_cache

LINE = f"**حالة النظام:** {DRAFT_CONSULTATION_LABEL_AR}"
REG, CHUNK, ART = (
    "e0000000-0000-4000-8000-000000000001",
    "e0000000-0000-4000-8000-000000000002",
    "e0000000-0000-4000-8000-000000000003",
)
TITLE = "نظام الأسواق المقترح"
STATUS = {
    "draft": ("consultation_ended", "منتهي"),
    "in_force": ("in_force", "ساري"),
    "repealed": ("cancelled", "لاغي"),
}
LEVELS = {
    "regulation_doc": ResolvedObject(level="regulation_doc", regulation_id=REG),
    "chunk": ResolvedObject(level="chunk", chunk_id=CHUNK),
    "article": ResolvedObject(level="article", regulation_id=REG, article_id=ART),
}


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_cache()
    yield
    reset_cache()


def _open(monkeypatch, kind: str, level: str) -> str:
    status_class, status_raw = STATUS[kind]
    client = FakeSupabase({
        "regulations_v2": [regulation(REG, TITLE, status_class=status_class, status_raw=status_raw)],
        "articles_v2": [article(ART, REG, "264", "يجب أن يشتمل السند لأمر على البيانات الآتية.")],
        "chunks_v2": [chunk(CHUNK, REG, 1)],
    })
    monkeypatch.setattr(unfold_module, "riyadh_today", lambda: date(2026, 12, 15))
    result = asyncio.run(unfold(client, LEVELS[level]))
    assert result.ok
    assert result.chars == len(result.text)   # the line is inside the measurement
    return result.text


@pytest.mark.parametrize("level", sorted(LEVELS))
def test_every_level_of_a_draft_carries_the_line_once(monkeypatch, level):
    text = _open(monkeypatch, "draft", level)
    assert text.count(LINE) == 1


def test_the_article_line_sits_under_the_header_before_the_text(monkeypatch):
    text = _open(monkeypatch, "draft", "article")
    assert text == f"## نص المادة 264 من {TITLE}\n\n{LINE}\n\nيجب أن يشتمل السند لأمر على البيانات الآتية."


@pytest.mark.parametrize("level", sorted(LEVELS))
def test_a_law_in_force_has_no_line(monkeypatch, level):
    text = _open(monkeypatch, "in_force", level)
    assert "حالة النظام" not in text and "مسودة" not in text


@pytest.mark.parametrize("level", sorted(LEVELS))
def test_a_repealed_law_keeps_its_line_and_gets_no_draft_line(monkeypatch, level):
    text = _open(monkeypatch, "repealed", level)
    assert "مسودة" not in text
    if level == "chunk":   # the reranker framing carries the repeal line, as before
        assert "لم يعد سارياً" in text


def test_the_responder_is_told_what_the_line_means():
    assert "If `<object>` carries a «حالة النظام: مسودة …» line" in _SHARED_ROLE
    assert "say plainly in that opening framing that it is a draft that was published for consultation" in _SHARED_ROLE
