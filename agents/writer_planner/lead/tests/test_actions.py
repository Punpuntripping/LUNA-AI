"""What the lead planner does with a message (writer_lead_drafts.md §3.3, §5)."""
from __future__ import annotations

import pytest

import agents.artifact_editor.agent as editor
import agents.artifact_editor.summarize as summarizer
from agents.writer_planner.lead.tests.fake_db import FakeDB
from agents.writer_planner.lead.tests.kit import (
    CONV, MEMO, USER, Desk, Planner, decide, item, job, three_drafts,
)
from pydantic_ai.models.function import FunctionModel


def _db(*extra, **tables):
    return FakeDB(workspace_items=[*three_drafts(), *extra], **tables)


def _model(planner):
    return FunctionModel(planner.__call__)


# 1
def test_only_the_reply_about_212_is_its_own_document(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("write", jobs=[job(
        based_on="WI-2", scope="section_only", change_label="الرد على مطالبة التأخير وحدها")]))
    out = desk.run("أعطني فقط الرد على 212,000", turn={"open_item_id": "d1"})
    new = desk.db.item(out.result.output_item_id)
    assert new["draft_thread_id"] == new["item_id"] and new["based_on_item_id"] == "d1"
    assert desk.db.item("d1")["content_md"] == MEMO and len(desk.db.drafts()) == 4
    package = desk.packages[0]
    assert [(i.item_id, i.role) for i in package.analyzed_items] == [("d1", "source"), ("rep", "source")]
    assert package.edit_mode == "fresh" and "أعطني فقط الرد على 212,000" in package.intent_ar


# 2
def test_the_one_before_last_opens_the_stored_draft(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("open_draft", target_wi="WI-3", reply_ar="هذه المسودة 2."))
    out = desk.run("رجّع اللي قبل الأخيرة")
    assert out.result.sse_events == [{"type": "workspace_item_updated", "item_id": "d2", "open": True}]
    assert len(desk.db.drafts()) == 3 and not desk.packages
    prompt = desk.planner.prompts[0]
    assert "WI-4 | المسودة 3 (latest)" in prompt and "WI-3 | المسودة 2 | change=ملخّصة إلى النصف" in prompt


# 3
def test_an_edit_gets_the_users_words_and_what_must_stay(monkeypatch):
    seen = Planner(("edit_supabase_md", {"item_id": "d1", "edits": [
        {"old_text": "تأخر التسليم 40 يوماً.", "new_text": "تأخر التسليم."}]}),
        ("final_result", {"status": "edited", "change_summary": "اختُصرت الوقائع"}))
    desk = Desk(monkeypatch, _db(), decide(
        "edit", target_wi="WI-2", change_label="اختصار الوقائع", keep_unchanged="بقية الأقسام كما هي"))
    with editor.editor_agent.override(model=_model(seen)):
        out = desk.run("انقل المواد للأخير واختصر الوقائع", turn={"open_item_id": "d1"})
    new = desk.db.item(out.result.output_item_id)
    assert (new["draft_no"], new["draft_thread_id"], new["based_on_item_id"]) == (4, "d1", "d1")
    assert new["content_md"] == MEMO.replace("تأخر التسليم 40 يوماً.", "تأخر التسليم.")
    asked = str(seen.messages[0])
    assert "انقل المواد للأخير واختصر الوقائع" in asked and "بقية الأقسام كما هي" in seen.prompts[0]
    assert {"type": "writer_progress", "phase": "editing", "draft_no": 4} in desk.events


# 4
def test_an_expansion_is_a_new_document_with_the_old_one_and_its_research(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("write", jobs=[job(based_on="WI-2", change_label="توسيع قسم المليون")]))
    out = desk.run("وسّع قسم المليون", turn={"open_item_id": "d1"})
    package = desk.packages[0]
    assert [(i.item_id, i.role) for i in package.analyzed_items] == [("d1", "prior_draft"), ("rep", "source")]
    assert package.edit_mode == "revise" and desk.db.item("d1")["deleted_at"] is None
    assert desk.db.item(out.result.output_item_id)["draft_no"] == 1
    assert desk.session["held"] and desk.session["last_item_id"] == out.result.output_item_id


# 5
def test_a_change_after_going_back_is_built_on_the_open_draft(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("answer", reply_ar="تمام"))
    desk.run("غيّر الاسم", turn={"open_item_id": "d1"})
    assert "WI-2 | المسودة 1 | words=" in desk.planner.prompts[0]
    line = next(x for x in desk.planner.prompts[0].splitlines() if "WI-2 |" in x)
    assert "open on the user's screen" in line


# 6
def test_a_named_size_goes_straight_to_the_summary(monkeypatch):
    short = "## الطلبات\n1. رفض الدعوى."
    done = ("final_result", {"status": "edited", "change_summary": "بقيت الطلبات"})
    desk = Desk(monkeypatch, _db(), decide(
        "summarize", target_wi="WI-2", target_percent=50, change_label="ملخّصة إلى النصف"))
    with summarizer.summarizer_agent.override(model=_model(Planner(
            ("write_draft", {"content_md": short}), done, done, done))):
        out = desk.run("لخصها إلى 50%", turn={"open_item_id": "d1"})
    new = desk.db.item(out.result.output_item_id)
    assert new["draft_no"] == 4 and new["change_label"] == "ملخّصة إلى النصف"
    assert not desk.db.rows("conversation_questions")


# 7
def test_a_legal_question_is_handed_back_and_the_hold_ends(monkeypatch):
    desk = Desk(monkeypatch, _db(writer_sessions=[{"conversation_id": CONV, "user_id": USER, "held": True}]),
                decide("handback"))
    out = desk.run("ما مدة التقادم؟", allow_handback=True)
    assert out.kind == "handoff" and desk.session["held"] is False


def test_it_cannot_hand_back_what_the_router_sent(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("handback"), decide("answer", reply_ar="هذا شرح المذكرة"))
    out = desk.run("اشرح المذكرة")
    assert out.result.chat_summary == "هذا شرح المذكرة"


# 9
def test_a_failed_writer_leaves_no_document(monkeypatch):
    def boom(_p):
        raise RuntimeError("down")

    desk = Desk(monkeypatch, _db(), decide("write", jobs=[job(based_on="WI-4")]), write=boom)
    out = desk.run("أعد صياغتها")
    assert len(desk.db.drafts()) == 3 and "لم يُحفظ شيء" in out.result.chat_summary
    assert out.result.output_item_id is None


# 10
@pytest.mark.parametrize("fails", [False, True])
def test_two_documents_two_threads_and_one_failure_keeps_the_other(monkeypatch, fails):
    from agents.writer.models import WriterLLMOutput

    def write(p):
        if fails and p.subtype == "letter":
            raise RuntimeError("down")
        return WriterLLMOutput(title_ar=p.subtype, confidence="high", chat_summary="تم",
                               sections=[{"heading_ar": "أ", "body_md": "ب"}])

    desk = Desk(monkeypatch, _db(), decide("write", jobs=[job(), job(subtype="letter")]), write=write)
    desk.db.insert("writer_sessions", {
        "conversation_id": CONV, "user_id": USER, "held": True, "notes_md": "",
        "pending_request": {"request_id": "r1", "words": ["اكتب مذكرة وخطاباً"], "asked_at": ""}})
    out = desk.run("اكتب مباشرة", turn={"writer_choice": "write_now"})
    new = [d for d in desk.db.drafts() if d["item_id"] not in ("d1", "d2", "d3")]
    assert len(new) == (1 if fails else 2) and all(d["draft_no"] == 1 for d in new)
    assert ("تعذّرت كتابة المستند الآخر" in out.result.chat_summary) is fails
    assert all("اكتب مذكرة وخطاباً" in p.intent_ar for p in desk.packages)


# 11
def test_a_foreign_open_item_is_ignored(monkeypatch):
    foreign = item("x9", user_id="someone")
    desk = Desk(monkeypatch, _db(foreign), decide("edit", target_wi="WI-5"), decide("answer", reply_ar="؟"))
    desk.run("عدّلها", turn={"open_item_id": "x9"})
    drafts = desk.planner.prompts[0].split("<drafts>")[1].split("</drafts>")[0]
    assert "open on the user's screen" not in drafts and "WI-5" not in drafts
    assert not desk.planner.steps  # the edit of the foreign draft was refused, then it answered


def test_a_new_document_needs_a_plan(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("write", jobs=[job()]),
                ("present_plan_for_approval", {"plan_md": "## خطة"}))
    out = desk.run("اكتب مذكرة جديدة عن الإيجار")
    assert out.kind == "paused" and out.pause_reason == "approve_plan" and not desk.packages
    assert desk.session["pending_request"]["words"] == ["اكتب مذكرة جديدة عن الإيجار"]


def test_after_the_plan_the_writer_gets_the_first_request_and_the_reply(monkeypatch):
    from pydantic_ai import DeferredToolResults
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    desk = Desk(monkeypatch, _db(), ("present_plan_for_approval", {"plan_md": "## خطة"}),
                decide("write", jobs=[job(plan_md="## خطة")]))
    paused = desk.run("اكتب مذكرة جديدة عن الإيجار")
    call = paused.deferred.calls[0].tool_call_id
    history = ModelMessagesTypeAdapter.validate_json(paused.planner_result.all_messages_json())
    out = desk.run("موافق، واذكر تاريخ الإخلاء", message_history=history,
                   deferred_results=DeferredToolResults(calls={call: "موافق، واذكر تاريخ الإخلاء"}))
    assert out.result.output_item_id
    assert "اكتب مذكرة جديدة عن الإيجار\n\nموافق، واذكر تاريخ الإخلاء" in desk.packages[0].intent_ar


def test_the_plan_without_the_writer_changes_nothing(monkeypatch):
    for step in (decide("edit", target_wi="WI-2"), decide("summarize", target_wi="WI-2", target_percent=50),
                 decide("write", jobs=[job(based_on="WI-2")])):
        desk = Desk(monkeypatch, _db(), step, paid=False)
        out = desk.run("عدّلها")
        assert len(desk.db.drafts()) == 3
        assert out.result.sse_events[0]["type"] == "paid_feature_gated"


def test_the_cap_is_checked_before_a_writer_starts(monkeypatch):
    rows = [item(f"x{i}") for i in range(45)]
    desk = Desk(monkeypatch, FakeDB(workspace_items=rows), decide("write", jobs=[job(based_on="WI-1")]))
    out = desk.run("أعد كتابتها")
    assert "الحد الأقصى" in out.result.chat_summary and not desk.packages


def test_notes_are_kept_and_shown_next_time(monkeypatch):
    desk = Desk(monkeypatch, _db(), decide("answer", reply_ar="تمام"),
                decide("edit", target_wi="WI-4", notes_md="العميل يرفض ذكر الصلح"))
    seen = Planner(("final_result", {"status": "no_change", "change_summary": "لا تغيير"}))
    desk.planner.steps.reverse()
    with editor.editor_agent.override(model=_model(seen)):
        desk.run("لا تذكر الصلح")
    desk.run("وش كتبنا؟")
    assert "العميل يرفض ذكر الصلح" in desk.planner.prompts[1]


def test_the_open_draft_wins_over_the_one_just_discussed(monkeypatch):
    db = FakeDB(workspace_items=three_drafts())
    wrong, right = decide("write", jobs=[job(based_on="WI-3")]), decide("write", jobs=[job(based_on="WI-2")])
    desk = Desk(monkeypatch, db, wrong, right)
    desk.run("أعطني فقط قسم الرد على التأخير", turn={"open_item_id": "d1"})
    assert "Open on the user's screen now: WI-2" in desk.planner.prompts[0]
    assert db.drafts()[-1]["based_on_item_id"] == "d1"


def test_a_draft_the_user_names_is_used_though_another_is_open(monkeypatch):
    db = FakeDB(workspace_items=three_drafts())
    named = decide("write", jobs=[job(based_on="WI-3")])
    desk = Desk(monkeypatch, db, named, named)
    desk.run("وسّع المسودة الثانية", turn={"open_item_id": "d1"})
    assert db.drafts()[-1]["based_on_item_id"] == "d2"


def test_rewriting_one_section_is_an_edit():
    from types import SimpleNamespace

    from agents.writer_planner.lead.prompts import lead_system_prompt

    assert "| ONE section reworded, rewritten or made stronger" in lead_system_prompt()

    def shown(copy_only: bool) -> str:
        return editor.inject_artifact(SimpleNamespace(deps=editor.EditorDeps(
            supabase=None, item_id="d1", user_id=USER, conversation_id=CONV, artifact_title="مذكرة",
            artifact_content_md=MEMO, user_message="أعد صياغة قسم الوقائع", task="أعد صياغة قسم الوقائع",
            copy_only=copy_only,
        )))

    assert "## Rewriting one section" in shown(True)
    assert "## Rewriting one section" not in shown(False)  # the feature off: today's prompt


def test_a_draft_keeps_its_own_values_only_with_the_feature_on():
    from types import SimpleNamespace

    def shown(copy_only: bool) -> str:
        return editor.inject_artifact(SimpleNamespace(deps=editor.EditorDeps(
            supabase=None, item_id="d1", user_id=USER, conversation_id=CONV, artifact_title="مذكرة",
            artifact_content_md=MEMO, user_message="x", task="x", copy_only=copy_only,
            conversation_memory_md="<conversation_memory>45</conversation_memory>",
        )))

    on, off = shown(True), shown(False)
    assert editor.DRAFT_VALUES_NOTE in on and editor.DRAFT_MEMORY_NOTE in on
    assert editor._MEMORY_CONTEXT_NOTE not in on
    assert editor.DRAFT_VALUES_NOTE not in off and editor._MEMORY_CONTEXT_NOTE in off


# owner 2026-12-23: a section on its own is copied unless the user asks for more
def test_a_section_on_its_own_is_copied_word_for_word(monkeypatch):
    db = _db(workspace_item_references=[])
    desk = Desk(monkeypatch, db,
                decide("copy_section", target_wi="WI-2", copy_headings=["قسم لا وجود له"]),
                decide("copy_section", target_wi="WI-2", copy_headings=["## الوقائع"], change_label="الوقائع وحدها"))
    out = desk.run("أعطني قسم الوقائع فقط", turn={"open_item_id": "d1"})
    new = desk.db.item(out.result.output_item_id)
    assert new["content_md"] == "## الوقائع\nتأخر التسليم 40 يوماً." and new["content_md"] in MEMO
    assert new["draft_thread_id"] == new["item_id"] and new["based_on_item_id"] == "d1"
    assert new["title"] == "الوقائع — مذكرة جوابية" and "المسودة 1" in out.result.chat_summary
    assert desk.db.item("d1")["content_md"] == MEMO and not desk.packages and not desk.planner.steps


def test_cutting_sections_by_heading():
    from agents.artifact_editor.copy_section import cut_sections, heading_list

    md = ("# مذكرة\n\n## أولاً: الدفوع\n\n### 1. السقف\nنص أ\n\n### 2. الإثبات\nنص ب\n\n---\n\n"
          "## الطلبات\n1. رفض\n\n**التوقيع:**\nالمحامي")
    assert cut_sections(md, ["الدفوع"])[0] == "## أولاً: الدفوع\n\n### 1. السقف\nنص أ\n\n### 2. الإثبات\nنص ب"
    assert cut_sections(md, ["١. السقف"])[0] == "### 1. السقف\nنص أ"
    text, names = cut_sections(md, ["التوقيع", "السقف", "الدفوع"])
    assert names == ["أولاً: الدفوع", "التوقيع"] and text.count("نص أ") == 1 and text.endswith("المحامي")
    assert cut_sections(md, ["غير موجود"]) is None and cut_sections(md, []) is None
    assert cut_sections("## س\nأ\n## س\nب", ["س"]) is None
    assert heading_list(md)[0] == "مذكرة"
