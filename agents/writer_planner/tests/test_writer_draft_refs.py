"""The writer's reference lines name a consultation draft (owner 2026-12-15).

``fetch_item_references`` rebuilds a report's references from the DB, so the
standing is read fresh: a chunk through ``ura.enrich`` (→ ``reg_status``), an
article or a whole regulation through ``references_service`` (→ ``status_note``).
``_render_refs_md`` tags a draft only; a law in force is byte-identical; the
writer never gets a repeal tag here (unchanged). Law names invented.
"""
from __future__ import annotations

import asyncio

import pytest

from agents.deep_search_v4.aggregator.models import Reference
from agents.writer.prompts import _SHARED_ROLE_AR
from agents.writer_planner.walkers import _render_refs_md
from backend.app.services import references_service as rs
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR, REPEALED_LABEL_AR


def _ref(n: int, title: str, note: str = "") -> Reference:
    return Reference(
        n=n, domain="regulations", source_type="chunk", ref_id=f"reg:{n}",
        title=title, regulation_title=title, relevance="high",
        snippet=f"مقتطف {n}", status_note=note,
    )


def test_the_draft_line_is_tagged_and_the_rest_is_unchanged():
    out = _render_refs_md([
        _ref(2, "نظام الأسواق", ""),
        _ref(1, "نظام الأسواق المقترح", DRAFT_CONSULTATION_LABEL_AR),
        _ref(3, "نظام قديم", REPEALED_LABEL_AR),
    ])
    assert out.split("\n") == [
        f"[1] نظام الأسواق المقترح (حالة النظام: {DRAFT_CONSULTATION_LABEL_AR}) — مقتطف 1",
        "[2] نظام الأسواق — مقتطف 2",
        "[3] نظام قديم — مقتطف 3",
    ]


def test_the_writer_is_told_what_the_tag_means():
    assert "A reference or text marked «حالة النظام: مسودة …» is a draft published for" in _SHARED_ROLE_AR
    assert "never present it as applicable law" in _SHARED_ROLE_AR


@pytest.fixture
def corpus(monkeypatch):
    regs = {
        "reg-d": {"id": "reg-d", "clean_title": "نظام الأسواق المقترح", "status_class": "consultation_ended",
                  "status_raw": "منتهي", "llm_summary": "ملخص"},
        "reg-f": {"id": "reg-f", "clean_title": "نظام الأسواق", "status_class": "in_force",
                  "status_raw": "ساري", "llm_summary": "ملخص"},
    }
    arts = {
        "a-d": {"id": "a-d", "regulation_id": "reg-d", "article_number": "264", "content": "نص"},
        "a-f": {"id": "a-f", "regulation_id": "reg-f", "article_number": "264", "content": "نص"},
    }
    monkeypatch.setattr(rs, "_fetch_articles_by_id", lambda _s, ids: {i: arts[i] for i in ids})
    monkeypatch.setattr(rs, "_fetch_regulations_by_id", lambda _s, ids: {i: regs[i] for i in ids})


def test_an_article_reference_carries_the_draft_in_process_only(corpus):
    rows = [{"n": 1, "ref_id": "article:a-d", "item_id": "a-d"}, {"n": 2, "ref_id": "article:a-f", "item_id": "a-f"}]
    shells = asyncio.run(rs._build_article_shells(None, rows))
    draft = rs._reference_from_article_shell(1, shells[1])
    law = rs._reference_from_article_shell(2, shells[2])
    assert draft.status_note == DRAFT_CONSULTATION_LABEL_AR and law.status_note == ""
    assert "status_note" not in draft.model_dump()          # never reaches the client


def test_a_whole_regulation_reference_carries_the_draft(corpus):
    rows = [{"n": 1, "ref_id": "regdoc:reg-d", "item_id": "reg-d"}, {"n": 2, "ref_id": "regdoc:reg-f", "item_id": "reg-f"}]
    shells = asyncio.run(rs._build_regdoc_shells(None, rows))
    assert rs._reference_from_regdoc_shell(1, shells[1]).status_note == DRAFT_CONSULTATION_LABEL_AR
    assert rs._reference_from_regdoc_shell(2, shells[2]).status_note == ""
