"""Saving drafts (writer_lead_drafts.md §3.2): always a new row, never an
overwrite, a deletion or a failure document — and today's path with the flag off."""
from __future__ import annotations

import asyncio

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

import agents.artifact_editor.agent as ed
import agents.artifact_editor.summarize as sm
import agents.orchestrator as orch
import agents.utils.writer_lead_flags as flags
import agents.writer.runner as writer_runner
from agents.artifact_editor.drafts import edit_as_draft
from agents.writer.deps import build_writer_deps
from agents.writer.drafts import DraftLink, load_threads
from agents.writer.models import WriterInput, WriterLLMOutput
from agents.writer.publisher import publish_writer_result

from agents.writer_planner.lead.tests.fake_db import FakeDB

USER, CONV = "user-1", "conv-1"
MEMO = "# مذكرة\n\n## الوقائع\nتأخر التسليم 40 يوماً.\n\n## الطلبات\n1. رفض الدعوى."


def _memo(**kw) -> dict:
    return {
        "item_id": "memo-1", "user_id": USER, "conversation_id": CONV, "kind": "agent_writing",
        "title": "مذكرة جوابية", "content_md": MEMO, "agent_family": "writing",
        "metadata": {"subtype": "memo", "research_item_ids": ["rep-1"]}, **kw,
    }


REFS = [{"wi_id": "memo-1", "domain": "regulations", "n": 1, "used": True, "ref_id": "r1", "relevance": "high",
         "sub_queries": [], "item_id": "x", "content_word_count": 3}]


@pytest.fixture
def on():
    token = flags._TURN_ON.set(True)
    yield
    flags._TURN_ON.reset(token)


def _play(*steps):
    it = iter(steps)

    def fn(_messages, info):
        name, args = next(it)
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name if name == "final" else name, args)])

    return FunctionModel(fn)


def _publish(db, *, draft=None, revising=None):
    deps = build_writer_deps(supabase=db, draft=draft)
    out = WriterLLMOutput(title_ar="خطاب", sections=[{"heading_ar": "الموضوع", "body_md": "نص"}], confidence="high")
    return asyncio.run(publish_writer_result(out, WriterInput(
        user_id=USER, conversation_id=CONV, case_id=None, message_id=None, user_request="x",
        subtype="letter", revising_item_id=revising,
    ), deps)), deps


def test_flag_off_the_revision_deletes_the_old_row_and_no_new_column_is_used():
    db = FakeDB(migrated=False, workspace_items=[_memo()])
    out, deps = _publish(db, revising="memo-1")
    assert db.item("memo-1")["deleted_at"]
    created = next(e for e in deps._events if e["type"] == "workspace_item_created")
    assert set(created) == {"type", "item_id", "kind", "subtype", "title", "created_by"}
    assert out.item_id


def test_flag_on_a_rewrite_is_a_new_thread_and_the_old_memo_stays(on):
    db = FakeDB(workspace_items=[_memo()])
    out, deps = _publish(
        db, draft=DraftLink(based_on_item_id="memo-1", change_label="إعادة صياغة"), revising="memo-1")
    old, new = db.item("memo-1"), db.item(out.item_id)
    assert old["deleted_at"] is None and old["content_md"] == MEMO
    assert (new["draft_thread_id"], new["draft_no"]) == (out.item_id, 1)
    assert (new["based_on_item_id"], new["change_label"]) == ("memo-1", "إعادة صياغة")
    created = next(e for e in deps._events if e["type"] == "workspace_item_created")
    assert created["draft_no"] == 1 and created["based_on_item_id"] == "memo-1"


def _broken_writer(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("provider down")

    monkeypatch.setattr(writer_runner, "create_writer_agent", boom)


def test_flag_off_both_attempts_failing_still_returns_the_placeholder(monkeypatch):
    _broken_writer(monkeypatch)
    out, _ = asyncio.run(writer_runner._run_writer("memo", "x", build_writer_deps()))
    assert out.title_ar == "مسوّدة غير مكتملة"


def test_flag_on_both_attempts_failing_raises(on, monkeypatch):
    _broken_writer(monkeypatch)
    with pytest.raises(writer_runner.WriterFailed):
        asyncio.run(writer_runner._run_writer("memo", "x", build_writer_deps()))


def _edit(db, *steps, **kw):
    with ed.editor_agent.override(model=_play(*steps)):
        return asyncio.run(edit_as_draft(
            db, item_id="memo-1", user_message="صحح المدة", task="صحح المدة", user_id=USER,
            conversation_id=CONV, change_label="تصحيح المدة", **kw))


FIX = ("edit_supabase_md", {"item_id": "memo-1", "edits": [{"old_text": "40 يوماً", "new_text": "45 يوماً"}]})
DONE = ("final", {"status": "edited", "change_summary": "صُححت المدة", "edits_applied": 1})


def test_an_edit_is_the_next_draft_and_the_source_is_not_written(on):
    db = FakeDB(workspace_items=[_memo()], workspace_item_references=REFS)
    out = _edit(db, FIX, DONE)
    assert out.result.status == "edited"
    assert db.item("memo-1")["content_md"] == MEMO and not db.updates
    new = db.item(out.row["item_id"])
    assert new["content_md"] == MEMO.replace("40", "45")
    assert (new["draft_thread_id"], new["draft_no"], new["change_label"]) == ("memo-1", 2, "تصحيح المدة")
    assert new["title"] == "مذكرة جوابية" and new["metadata"]["research_item_ids"] == ["rep-1"]
    assert [r["wi_id"] for r in db.rows("workspace_item_references")] == ["memo-1", new["item_id"]]


@pytest.mark.parametrize("steps", [
    [("final", {"status": "no_change", "change_summary": "لا يوجد"})],
    [DONE],   # claims an edit it never made
])
def test_no_change_saves_nothing(on, steps):
    db = FakeDB(workspace_items=[_memo()])
    out = _edit(db, *steps)
    assert out.result.status == "no_change" and out.row is None and len(db.drafts()) == 1


def test_an_edit_of_another_users_draft_is_refused_before_the_model(on):
    db = FakeDB(workspace_items=[_memo(user_id="someone-else")])
    out = _edit(db)
    assert out.result.status == "failed" and len(db.drafts()) == 1


def test_the_planner_note_and_the_users_answers_reach_the_models(on):
    seen: list[str] = []

    def spy(messages, info):
        seen.append(messages[0].instructions)
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"status": "no_change", "change_summary": "-"})])

    db = FakeDB(workspace_items=[_memo()])
    with ed.editor_agent.override(model=FunctionModel(spy)):
        asyncio.run(edit_as_draft(db, item_id="memo-1", user_message="x", task="x", user_id=USER,
                                  conversation_id=CONV, planner_note="الطلبات كما هي"))
    with sm.summarizer_agent.override(model=FunctionModel(spy)):
        asyncio.run(sm.run_artifact_summarizer(db, item_id="memo-1", user_message="x", task="x", user_id=USER,
                                               conversation_id=CONV, as_draft=True, target_percent=50,
                                               answers_md="أبقِ الطلبات كاملة"))
    assert "الطلبات كما هي" in seen[0] and "أبقِ الطلبات كاملة" in seen[1]


def test_a_summary_joins_its_sources_thread(on):
    db = FakeDB(workspace_items=[_memo()])
    short = "## الطلبات\n1. رفض الدعوى."
    with sm.summarizer_agent.override(model=_play(
        ("write_draft", {"content_md": short}), DONE, DONE, DONE,
    )):
        out = asyncio.run(sm.run_artifact_summarizer(
            db, item_id="memo-1", user_message="لخصها", task="لخصها", user_id=USER, conversation_id=CONV,
            as_draft=True, change_label="ملخّصة إلى النصف", target_percent=40))
    assert (out.row["draft_thread_id"], out.row["draft_no"]) == ("memo-1", 2)
    assert out.title == "مذكرة جوابية" and db.item("memo-1")["content_md"] == MEMO


def test_a_users_note_becomes_a_new_document_not_an_overwrite(on):
    db = FakeDB(workspace_items=[_memo(kind="note", created_by="user", metadata={})])
    out = _edit(db, FIX, DONE)
    assert out.row["kind"] == "agent_writing" and out.row["draft_no"] == 1
    assert out.row["based_on_item_id"] == "memo-1" and db.item("memo-1")["content_md"] == MEMO


def test_a_thread_counts_once_toward_the_cap():
    rows = [_memo(), _memo(item_id="d2", draft_thread_id="memo-1"), _memo(item_id="other")]
    db = FakeDB(workspace_items=rows)
    assert orch._count_artifact_kinds(db, CONV) == 3          # flag off: today's count
    assert "draft_thread_id" not in db.selects[-1][1]
    token = flags._TURN_ON.set(True)
    try:
        assert orch._count_artifact_kinds(db, CONV) == 2
    finally:
        flags._TURN_ON.reset(token)


def test_threads_are_grouped_newest_first():
    db = FakeDB(workspace_items=[
        _memo(), _memo(item_id="b"), _memo(item_id="d2", draft_thread_id="memo-1"), _memo(item_id="x", user_id="u2"),
    ])
    threads = load_threads(db, user_id=USER, conversation_id=CONV)
    assert [(t.thread_id, [d.no for d in t.drafts]) for t in threads] == [("memo-1", [1, 2]), ("b", [1])]


@pytest.mark.parametrize("enabled, users, user, expected", [
    (False, None, "u", False), (True, None, "u", True), (True, "a, b", "b", True), (True, "a", "u", False),
])
def test_flag(monkeypatch, enabled, users, user, expected):
    from types import SimpleNamespace

    monkeypatch.setattr(flags, "get_settings", lambda: SimpleNamespace(WRITER_LEAD_ENABLED=enabled, WRITER_LEAD_USERS=users))
    assert flags.writer_lead_enabled(user) is expected
