"""Writer questions, the answers reaching the models, and who gets a message
(writer_lead_drafts.md §3.4, §3.5, §3.5b, §5 tests 8 and 13)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

import agents.artifact_editor.agent as editor
import agents.utils.writer_lead_flags as flags
from agents.writer.prompts import render_package_for_system_prompt
from agents.writer_planner.lead.answers import load_answered, render_answered
from agents.writer_planner.lead.gate import for_dispatch, resolve_turn
from agents.writer_planner.lead.tests.fake_db import FakeDB
from agents.writer_planner.lead.tests.kit import (
    CONV, SHEET, USER, Desk, Planner, ask, decide, item, job, question, three_drafts,
)
from pydantic_ai.models.function import FunctionModel

#: Invented. Spoken style, several separate instructions, no punctuation to lean on.
LONG_ANSWER = (
    "ايه شوف انا ابغاك تستخدم كل الحجج اللي انعرضت علي كلها الدفع بعدم التنفيذ والقوة القاهرة وخطأ المورد "
    "ولا تختار وحدة وتترك الباقي\nوبعدين لازم نقدمها قبل 15/03/2027 لان الجلسة بعدها بيومين فاذكر التاريخ هذا\n"
    "ولا تستخدم كلام قاسي عن الطرف الثاني ترى بيننا شغل ما ابغى كلمة احتيال ولا تدليس\n"
    "واهم نقطة ركز عليها ان المستودع كان مغلق من طرفهم هم اسبوعين كاملين هذي اساس الموضوع"
) + "\n" + "والباقي عادي مثل ما كتبت لك قبل كذا " * 60


def _q(text="ما الذي يجب أن يبقى كاملاً؟", *labels, **kw):
    return {"text": text, "options": [{"label": x} for x in labels], **kw}


def _db(**tables):
    return FakeDB(workspace_items=three_drafts(), **tables)


def _gate(db, **turn):
    token = flags.set_writer_turn(**turn)
    try:
        return resolve_turn(db, user_id=USER, conversation_id=CONV)
    finally:
        flags._TURN.reset(token)


def _asked(monkeypatch, *more, db=None, turn=SHEET):
    desk = Desk(monkeypatch, db or _db(), ask(
        _q("ما الذي يجب أن يبقى كاملاً؟", "الطلبات", "الوقائع", multi=True), _q("كم الطول؟"), target_wi="WI-2"), *more)
    out = desk.run("لخّص المذكرة", turn={**turn, "open_item_id": "d1"})
    return desk, out


def _age(desk, minutes=11):
    row = desk.db.tables["writer_sessions"][0]
    row["pending_request"]["asked_at"] = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()


def _answer(db, qid, **answer):
    row = next(q for q in db.tables["conversation_questions"] if q["question_id"] == qid)
    row.update(status="answered", answer=answer, updated_at="2027-01-02T00:00:00+00:00")


def test_questions_go_to_the_sheet_and_nothing_is_written(monkeypatch):
    desk, out = _asked(monkeypatch)
    (event,) = out.result.follow_up_events
    assert [q["text"] for q in event["questions"]] == ["ما الذي يجب أن يبقى كاملاً؟", "كم الطول؟"]
    assert event["questions"][0]["multi"] is True and event["questions"][0]["asked_by"] == "writer"
    assert "why_open" not in event["questions"][0]
    request = event["writer_request"]
    assert (request["before"], request["item_id"], request["draft_no"]) == ("summarize", "d1", 1)
    assert len(desk.db.drafts()) == 3 and desk.session["pending_request"]["words"] == ["لخّص المذكرة"]


# 12
def test_an_app_without_the_sheet_gets_them_as_text(monkeypatch):
    desk, out = _asked(monkeypatch, turn={})
    assert out.result.follow_up_events == []
    assert "1. ما الذي يجب أن يبقى كاملاً؟\n   - الطلبات\n   - الوقائع\n2. كم الطول؟" in out.result.chat_summary
    assert {q["status"] for q in desk.db.rows("conversation_questions")} == {"pending"}


def test_the_sheets_answers_start_the_kept_request(monkeypatch):
    desk, _ = _asked(monkeypatch, decide("edit", target_wi="WI-2", change_label="تقليم"))
    ids = [q["question_id"] for q in desk.db.rows("conversation_questions")]
    _answer(desk.db, ids[0], choice="الطلبات", choices=["الطلبات", "الوقائع"], text="")
    _answer(desk.db, ids[1], choice=None, text="صفحة واحدة")
    seen = Planner(("final_result", {"status": "no_change", "change_summary": "لا"}))
    with editor.editor_agent.override(model=FunctionModel(seen.__call__)):
        desk.run("السؤال من ريحان: …", turn={**SHEET, "question_ids": ids})
    prompt = desk.planner.prompts[-1]
    assert "picked: الطلبات | الوقائع" in prompt and "لخّص المذكرة" in prompt.split("<pending_request>\n")[1]
    asked = str(seen.messages[0])
    assert "لخّص المذكرة" in asked and "صفحة واحدة" in asked and "السؤال من ريحان" not in asked
    assert desk.session["pending_request"] is None


def test_a_typed_reply_in_time_is_kept_as_the_answer(monkeypatch):
    desk, _ = _asked(monkeypatch, decide("write", jobs=[job(based_on="WI-2")], answers_pending=True))
    desk.run("خل الطلبات كاملة وكمّل", turn=SHEET, allow_handback=True)
    rows = desk.db.rows("conversation_questions")
    assert {r["status"] for r in rows} == {"answered"}
    assert {r["answer"]["text"] for r in rows} == {"خل الطلبات كاملة وكمّل"}
    package = desk.packages[0]
    assert "لخّص المذكرة\n\nخل الطلبات كاملة وكمّل" in package.intent_ar
    assert package.answered_questions_md.count("خل الطلبات كاملة وكمّل") == 1  # one reply, two questions


def test_another_request_while_waiting_leaves_the_questions_open(monkeypatch):
    desk, _ = _asked(monkeypatch, decide("write", jobs=[job(based_on="WI-4")], answers_pending=False))
    desk.run("وسّع الأخيرة", turn=SHEET, allow_handback=True)
    assert {r["status"] for r in desk.db.rows("conversation_questions")} == {"open"}
    assert desk.session["pending_request"]["older"][0]["words"] == ["لخّص المذكرة"]
    assert "لخّص المذكرة" not in desk.packages[0].intent_ar


# 8
def test_ten_minutes_then_the_router_and_a_late_answer_still_starts_it(monkeypatch):
    desk, _ = _asked(monkeypatch)
    assert _gate(desk.db).takes and _gate(desk.db).can_handback
    _age(desk)
    late = _gate(desk.db)
    assert not late.takes and for_dispatch(late).pending is None
    qid = desk.db.rows("conversation_questions")[0]["question_id"]
    answered = _gate(desk.db, question_ids=[qid])
    assert answered.takes and not answered.can_handback and answered.pending.words == ("لخّص المذكرة",)
    assert _gate(desk.db, writer_choice="write_now").how == "write_now"


def test_a_late_reply_to_text_questions_is_still_their_answer(monkeypatch):
    desk, _ = _asked(monkeypatch, turn={})
    _age(desk)
    sent = for_dispatch(_gate(desk.db))
    assert sent.how == "typed" and sent.pending.words == ("لخّص المذكرة",)


def test_a_search_question_is_put_again_not_copied(monkeypatch):
    db = _db(conversation_questions=[question("s1", status="pending", asked_by="search")])
    desk = Desk(monkeypatch, db, ask({"reuse": "Q-1"}, before="new_document"))
    out = desk.run("اكتب خطاباً", turn=SHEET)
    (row,) = db.rows("conversation_questions")
    assert row["status"] == "open" and row["asked_by"] == "search" and row["request_id"]
    assert out.result.follow_up_events[0]["questions"][0]["question_id"] == "s1"


def test_one_round_only(monkeypatch):
    desk, _ = _asked(monkeypatch, ask(_q("سؤال ثانٍ")), decide("write", jobs=[job(based_on="WI-2")]))
    out = desk.run("اكتب مباشرة", turn={**SHEET, "writer_choice": "write_now"})
    assert out.result.output_item_id and len(desk.db.rows("conversation_questions")) == 2


# 13 — word for word, to both models, with the chat already compacted
def test_a_long_answer_reaches_planner_and_writer_whole_after_compaction(monkeypatch):
    db = FakeDB(
        workspace_items=[*three_drafts(), item("cc", kind="convo_context", title="", content_md="ملخص قصير للمحادثة")],
        conversations=[{"conversation_id": CONV, "user_id": USER, "compacted_through_message_id": "m9"}],
        messages=[],
        conversation_questions=[
            question("s1", status="answered", asked_by="search", why_open="يحدد أساس الدفاع",
                     options=[{"label": "الدفع بعدم التنفيذ", "description": ""}, {"label": "القوة القاهرة"}],
                     answer={"choice": "الدفع بعدم التنفيذ", "text": LONG_ANSWER, "document_ids": ["rep"]},
                     updated_at="2027-01-01T00:00:00+00:00"),
            question("x1", status="answered", user_id="someone", answer={"text": "نص مستخدم آخر"}),
            question("o1", status="open", text="سؤال مفتوح"),
        ],
    )
    desk = Desk(monkeypatch, db, decide("write", jobs=[job(based_on="WI-2")]))
    desk.run("وسّع المذكرة")
    planner, writer = desk.planner.prompts[0], render_package_for_system_prompt(desk.packages[0])
    assert len(LONG_ANSWER) > 2000
    for prompt in (planner, writer):
        assert LONG_ANSWER in prompt and "نص مستخدم آخر" not in prompt
        block = prompt.split("<answered_questions>\n")[1].split("</answered_questions>")[0]
        for part in ("هل سُلّمت البضاعة كاملة؟", "الدفع بعدم التنفيذ | القوة القاهرة",
                     "picked: الدفع بعدم التنفيذ", "بحث التأخير", "2027-01-01", 'asked_by="the search"'):
            assert part in block
        assert "سؤال مفتوح" not in block
    assert "يحدد أساس الدفاع" in planner and "يحدد أساس الدفاع" not in writer
    assert "WI-" not in writer.split("<answered_questions>\n")[1].split("</answered_questions>")[0]


def test_a_bound_drops_whole_oldest_answers_and_says_so():
    db = _db(conversation_questions=[
        question(f"q{i}", status="answered", answer={"text": f"جواب{i} " + "ك" * 3900},
                 updated_at=f"2027-01-{i + 1:02d}T00:00:00+00:00") for i in range(6)])
    items = load_answered(db, user_id=USER, conversation_id=CONV)
    block = render_answered(items, planner=True, max_chars=13_000)
    kept = [i for i in range(6) if f"جواب{i} " + "ك" * 3900 in block]
    assert kept and kept[-1] == 5 and kept == list(range(kept[0], 6)) and "جواب0" not in block
    assert str(6 - len(kept)) in block.split("<answer ")[0]


def test_masking_encodes_the_answer_and_stores_the_mapping_first(monkeypatch):
    import backend.app.services.masking_service as masking

    order: list[str] = []
    monkeypatch.setattr(masking, "encode_active", lambda t: (t or "").replace("0551234567", "FAKE"))
    monkeypatch.setattr(masking, "persist_new_mappings", lambda *_a: order.append("stored"))
    db = _db(conversation_questions=[
        question("s1", status="answered", answer={"text": "رقمي 0551234567"}, updated_at="2027-01-01")])
    desk = Desk(monkeypatch, db, decide("answer", reply_ar="تمام"))
    original = desk.planner.steps.pop

    def _pop(_i):
        order.append("model")
        return original(0)

    class _Steps(list):
        pop = staticmethod(_pop)

    desk.planner.steps = _Steps()
    desk.run("وش كتبنا؟")
    assert order[0] == "stored" and "model" in order
    assert "رقمي FAKE" in desk.planner.prompts[0] and "0551234567" not in desk.planner.prompts[0]


def test_an_unreadable_answer_stops_the_turn(monkeypatch):
    db = _db()
    db.fail_tables = {"conversation_questions"}
    with pytest.raises(RuntimeError):
        load_answered(db, user_id=USER, conversation_id=CONV)


def _two_requests():
    return [
        question("t1", status="answered", asked_by="writer", request_id="old", text="ما النبرة؟",
                 answer={"choice": "حاسمة", "text": ""}, updated_at="2027-01-01T00:00:00+00:00"),
        question("f1", status="answered", asked_by="writer", request_id="old", text="كم يوماً تأخر التسليم؟",
                 answer={"text": "45 يوماً"}, updated_at="2027-01-01T00:00:01+00:00"),
        question("s1", status="answered", asked_by="search", text="هل وُجّه إنذار؟",
                 answer={"choice": "لا", "text": ""}, updated_at="2027-01-01T00:00:02+00:00"),
        question("t2", status="answered", asked_by="writer", request_id="now", text="كم الطول؟",
                 answer={"choice": "النصف", "text": ""}, updated_at="2027-01-01T00:00:03+00:00"),
    ]


def test_choices_made_for_an_earlier_request_do_not_lead_this_one():
    items = load_answered(_db(conversation_questions=_two_requests()), user_id=USER, conversation_id=CONV)
    mark = 'for="an earlier writing request"'
    for planner in (True, False):  # the planner and the writer still get every answer, marked
        block = render_answered(items, planner=planner, current="now")
        assert all(t in block for t in ("حاسمة", "45 يوماً", "هل وُجّه إنذار؟", "النصف"))
        assert block.count(f" {mark}>") == 2
    edit = render_answered(items, planner=False, current="now", for_edit=True)
    assert "wins over" not in edit and "do not correct the draft" in edit
    assert "حاسمة" not in edit and all(t in edit for t in ("45 يوماً", "هل وُجّه إنذار؟", "النصف"))


def test_the_round_before_a_plan_is_still_this_request_after_the_approval():
    from agents.writer_planner.lead.prompts import LeadContext
    from agents.writer_planner.lead.session import PendingRequest

    kept = PendingRequest.from_json(PendingRequest(request_id="p", plan=True, round_id="now").to_json())
    assert kept.round_id == "now" and LeadContext(round_id=kept.round_id).current_request == "now"
    assert PendingRequest.from_json({"request_id": "p"}).round_id is None


def test_the_planner_is_told_which_choices_are_over(monkeypatch):
    desk = Desk(monkeypatch, _db(conversation_questions=_two_requests()), decide("answer", reply_ar="تمام"))
    desk.run("أعد كتابة المذكرة كاملة")
    over = desk.planner.prompts[0].split("# Finished choices")[1]
    assert "ما النبرة؟ → حاسمة" in over and "كم الطول؟ → النصف" in over
    assert "45 يوماً" in over and "هل وُجّه إنذار؟" not in over  # typed ones too; never the search's

    clean = Desk(monkeypatch, _db(), decide("answer", reply_ar="تمام"))
    clean.run("أعد كتابة المذكرة كاملة")
    assert "# Finished choices" not in clean.planner.prompts[0]


@pytest.mark.parametrize("features, sheet", [
    (["follow_up_sheet"], True), (["follow_up_sheet", "writer_questions"], True), ([], False), (None, False),
])
def test_the_apps_sheet_shows_the_writers_questions(monkeypatch, features, sheet):
    desk, out = _asked(monkeypatch, turn={"client_features": features})
    events = out.result.follow_up_events or []
    assert [len(e["questions"]) for e in events] == ([2] if sheet else [])
    assert ("كم الطول؟" in out.result.chat_summary) is not sheet
    assert {q["status"] for q in desk.db.rows("conversation_questions")} == ({"open"} if sheet else {"pending"})
