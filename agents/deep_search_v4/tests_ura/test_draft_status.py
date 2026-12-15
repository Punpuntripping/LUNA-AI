"""Consultation drafts on the deep-search path (owner 2026-12-15).

A draft («استطلاع») that still reaches the aggregator carries the draft line in
``reg_status`` → ``<status>``, the writer's ``Reference.status_note`` and the
extended merger's ``<draft>``. An in-force text gets nothing; a repealed text
keeps its repeal line; the reranker's own line stays repeal-only.
"""
from __future__ import annotations

import asyncio
from datetime import date

import pytest

from agents.deep_search_v4.aggregator.models import AggregatorInput
from agents.deep_search_v4.aggregator.preprocessor import (
    _reference_from_ura,
    preprocess_references,
)
from agents.deep_search_v4.aggregator.prompts import (
    _SHARED_ROLE_AR,
    build_aggregator_user_message,
)
from agents.deep_search_v4.extended_merger.prompts import _render_reference
from agents.deep_search_v4.ura import enrich
from agents.deep_search_v4.ura.schema import RegURAResult, UnifiedRetrievalArtifact
from shared.library.reg_status import (
    DRAFT_CONSULTATION_LABEL_AR,
    REPEALED_LABEL_AR,
)
from shared.library.supersession import SupersessionMap, reranker_status

_CHUNK_ID = "11111111-1111-1111-1111-111111111111"
_REG_ID = "44444444-4444-4444-4444-444444444444"

_ROWS = {
    "draft": ("consultation_ended", "منتهي"),
    "in_force": ("in_force", "ساري"),
    "repealed": ("cancelled", "لاغي"),
}
_EXPECTED = {
    "draft": DRAFT_CONSULTATION_LABEL_AR,
    "in_force": "",
    "repealed": f"{REPEALED_LABEL_AR} (النص الأصلي: لاغي)",
}


def _enrich(monkeypatch, status_class: str, status_raw: str) -> RegURAResult:
    monkeypatch.setattr(
        enrich, "_fetch_chunks",
        lambda *a, **kw: {_CHUNK_ID: {
            "id": _CHUNK_ID, "regulation_id": _REG_ID, "content": "المادة 264: يجب أن يشتمل السند لأمر…",
            "context": "", "owns": {},
        }},
    )
    monkeypatch.setattr(
        enrich, "_fetch_regulations",
        lambda *a, **kw: {_REG_ID: {
            "id": _REG_ID, "clean_title": "نظام المعاملات التجارية", "scope": "", "landing_url": "",
            "pdf_url": "", "doc_type_raw": "", "status_class": status_class, "status_raw": status_raw,
        }},
    )
    monkeypatch.setattr(enrich, "_fetch_cross_refs", lambda *a, **kw: {})
    monkeypatch.setattr(enrich, "load_supersessions", lambda _s: SupersessionMap())
    monkeypatch.setattr(enrich, "riyadh_today", lambda: date(2026, 12, 15))
    shell = RegURAResult(ref_id=f"reg:{_CHUNK_ID}", source_type="reg_chunk", relevance="high")
    asyncio.run(enrich._enrich_regulations([shell], supabase=object()))
    return shell


@pytest.mark.parametrize("kind", _ROWS)
def test_enrich_stores_the_draft_line_and_keeps_the_repeal_line(monkeypatch, kind):
    shell = _enrich(monkeypatch, *_ROWS[kind])
    assert shell.reg_status == _EXPECTED[kind]
    assert shell.for_aggregator(n=1).reg_status == _EXPECTED[kind]
    assert shell.for_reference().status_note == _EXPECTED[kind]


@pytest.mark.parametrize("kind", _ROWS)
def test_the_reranker_line_stays_repeal_only(kind):
    status_class, status_raw = _ROWS[kind]
    row = {"id": _REG_ID, "status_class": status_class, "status_raw": status_raw}
    line = reranker_status(SupersessionMap(), row, "c", "سؤال", date(2026, 12, 15))
    assert line == ("" if kind != "repealed" else _EXPECTED["repealed"])


def _result(ref: str, status: str) -> RegURAResult:
    return RegURAResult(
        ref_id=f"reg:{ref}", source_type="reg_chunk", relevance="high",
        reg_title="نظام المعاملات التجارية" if ref == "d" else "نظام الشركات",
        chunk_content=f"نص {ref}", reg_status=status,
    )


def _blocks() -> list[str]:
    agg_input = AggregatorInput(
        original_query="ما بيانات السند لأمر؟", sub_queries=[],
        ura=UnifiedRetrievalArtifact(high_results=[
            _result("d", DRAFT_CONSULTATION_LABEL_AR),
            _result("f", ""),
            _result("r", REPEALED_LABEL_AR),
        ]),
    )
    references, _ = preprocess_references(agg_input)
    message = build_aggregator_user_message(agg_input, references)
    body = message[message.index("<references"):message.index("</references>")]
    return body.split("<reference cite=")[1:]


def test_the_aggregator_sees_the_draft_in_status_and_nothing_on_law_in_force():
    draft, in_force, repealed = _blocks()
    assert f"<status>{DRAFT_CONSULTATION_LABEL_AR}</status>" in draft
    assert "<status>" not in in_force and "مسودة" not in in_force
    assert f"<status>{REPEALED_LABEL_AR}</status>" in repealed


def test_the_aggregator_rule_names_both_kinds_of_status():
    assert "A reference whose `<status>` element reads «ملغي …» has been REPEALED" in _SHARED_ROLE_AR
    assert "that reads «مسودة …» marks a draft published for public consultation" in _SHARED_ROLE_AR
    assert "say plainly in the same sentence that it is a draft that was published for consultation" in _SHARED_ROLE_AR
    # No new <draft> element: prompt_3's stages already use <draft> for the answer draft.
    assert "`<draft>`" not in _SHARED_ROLE_AR


def test_the_reference_carries_the_draft_in_process_only():
    ref = _reference_from_ura(1, _result("d", DRAFT_CONSULTATION_LABEL_AR))
    assert ref.status_note == DRAFT_CONSULTATION_LABEL_AR
    # Never serialized: the client payload and stored metadata are unchanged.
    assert "status_note" not in ref.model_dump()
    assert _reference_from_ura(2, _result("f", "")).status_note == ""


@pytest.mark.parametrize(
    "note, tag",
    [
        (DRAFT_CONSULTATION_LABEL_AR, "draft"),
        (REPEALED_LABEL_AR, "status"),
        ("ملغي — حلّ محله نظام الشركات", "status"),  # was mis-tagged <draft> before
    ],
)
def test_the_extended_merger_tags_drafts_and_repeals_apart(note, tag):
    ref = _reference_from_ura(1, _result("d", note))
    block = "\n".join(_render_reference(1, ref))
    assert f"<{tag}>{note}</{tag}>" in block
    other = "status" if tag == "draft" else "draft"
    assert f"<{other}>" not in block
