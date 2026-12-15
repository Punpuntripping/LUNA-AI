"""The report analyzer and consultation drafts (owner 2026-12-15).

A search stored before 2026-12-15 holds ``reg_status = ""`` for a draft, so the
analyzer reads the regulation's status again; the draft line then shows in
``<sources>`` and next to the opened text. A stored repeal line is kept, a law in
force is unchanged. Synthetic text only.
"""
from __future__ import annotations

import asyncio

from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from agents.memory.artifact_analyzer.context import load_reports, load_sources
from agents.memory.artifact_analyzer.deps import AnalyzerDeps
from agents.memory.artifact_analyzer.prompts import SYSTEM_PROMPT
from agents.memory.artifact_analyzer.tools import register_open_sources
from agents.tests.test_artifact_analyzer import ARTICLE, CONVO, REPEALED, USER, _call, _db, _reg, _ura
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR


def _world():
    db = _db()
    db.tables["retrieval_artifacts"][0]["ura_json"] = _ura(
        [_reg("c1"), _reg("c2", reg_status=REPEALED), _reg("c3")]
    )
    db.tables["chunks_v2"][0]["regulation_id"] = "reg-draft"
    db.tables["chunks_v2"][1]["regulation_id"] = "reg-old"
    db.tables["chunks_v2"].append(
        {"id": "c3", "title": "المادة 9", "summary": "ملخص", "content": "نص ساري", "regulation_id": "reg-law"}
    )
    db.tables["regulations_v2"] = [
        {"id": "reg-draft", "status_class": "consultation_ended"},
        {"id": "reg-old", "status_class": "cancelled"},
        {"id": "reg-law", "status_class": "in_force"},
    ]
    return db


def _sources(db):
    return {s.ref_id: s for s in load_sources(db, load_reports(db, _call()))}


def test_an_old_stored_draft_is_flagged_after_the_status_is_read_again():
    sources = _sources(_world())
    assert sources["reg:c1"].status == DRAFT_CONSULTATION_LABEL_AR
    assert sources["reg:c2"].status == REPEALED            # the stored repeal line wins
    assert sources["reg:c3"].status == ""
    assert f"**حالة النظام**: {DRAFT_CONSULTATION_LABEL_AR}" in sources["reg:c1"].block


def test_no_status_read_when_nothing_is_unflagged():
    db = _db()                                             # chunks carry no regulation id
    db.broken.add("regulations_v2")
    assert [s.status for s in load_sources(db, load_reports(db, _call()))] == ["", REPEALED]


def test_the_opened_text_of_a_draft_carries_its_line():
    db = _world()
    reports = load_reports(db, _call())
    sources = load_sources(db, reports)
    deps = AnalyzerDeps(
        supabase=db, user_id=USER, conversation_id=CONVO,
        reports={r.label: r for r in reports}, sources={s.label: s for s in sources},
    )
    labels = {s.ref_id: s.label for s in sources}
    step = {"n": 0}

    async def fn(messages, info):
        step["n"] += 1
        if step["n"] == 1:
            return ModelResponse(parts=[ToolCallPart("open_sources", {"labels": list(labels.values())})])
        return ModelResponse(parts=[TextPart("تم")])

    agent = Agent(FunctionModel(fn), deps_type=AnalyzerDeps, output_type=str)
    register_open_sources(agent)
    result = asyncio.run(agent.run("افتح", deps=deps))
    (opened,) = [
        str(p.content) for m in result.all_messages() for p in getattr(m, "parts", [])
        if isinstance(p, ToolReturnPart)
    ]
    blocks = {b.split("]")[0].lstrip("#[ "): b for b in opened.split("\n\n")}
    assert blocks[labels["reg:c1"]].split("\n")[1:] == [
        f"**حالة النظام**: {DRAFT_CONSULTATION_LABEL_AR}", *ARTICLE.split("\n"),
    ]
    assert "حالة النظام" not in blocks[labels["reg:c2"]]   # a repeal stays in <sources> only
    assert "حالة النظام" not in blocks[labels["reg:c3"]]
    # The quote check compares against the text alone, never the line.
    assert deps.opened[labels["reg:c1"]] == ARTICLE


def test_the_prompt_reads_both_kinds_of_status():
    assert "If a source's **حالة النظام** reads «ملغي …», it is" in SYSTEM_PROMPT
    assert "If it reads «مسودة …», it is a" in SYSTEM_PROMPT
