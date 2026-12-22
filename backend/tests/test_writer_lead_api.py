"""The writer planner's side of the API (writer_lead_drafts.md §3.5–§3.6): what a send
carries, what the stream and the lists give back, and that all of it is absent while
the feature is off. Offline, on the in-memory database of ``test_follow_up_questions``.
"""
from __future__ import annotations

import pytest
from pydantic import ValidationError

import backend.app.api.workspace as workspace_api
import backend.app.services.message_service as ms
import backend.app.services.question_service as qs
import test_follow_up_questions as fu
from agents.memory.search_assessor import store
from agents.utils.writer_lead_flags import writer_turn
from backend.app.api import conversations as conversations_api
from backend.app.models.requests import SendMessageRequest

send_env = fu.send_env
REQUEST = {"request_id": "r1", "before": "summarize", "asked_at": "2027-01-01T00:00:00+00:00",
           "item_id": "d1", "draft_no": 1, "question_ids": ["q1"]}


@pytest.fixture
def on(monkeypatch):
    for module in (ms, qs, store, workspace_api, conversations_api):
        monkeypatch.setattr(module, "writer_lead_enabled", lambda _uid: True)


def _asked(monkeypatch, db, **send):
    seen: dict = {}

    async def pipeline(**_kw):
        seen["turn"] = writer_turn()
        yield fu._DONE

    monkeypatch.setattr(ms, "handle_message", pipeline)
    fu._drain(db, **send)
    return seen["turn"]


def test_send_fields():
    item = fu._uid()
    body = SendMessageRequest(content="x", open_item_id=item.upper(), writer_choice="write_now")
    assert body.open_item_id == item and SendMessageRequest(content="x").writer_choice is None
    for bad in ({"open_item_id": "x"}, {"writer_choice": "later"}):
        with pytest.raises(ValidationError) as err:
            SendMessageRequest(content="x", **bad)
        assert "صالح" in str(err.value)


def test_the_pipeline_sees_what_the_send_carried(monkeypatch, send_env, on):
    (q,) = fu._seed(send_env, fu._question(asked_by="writer", request_id="r1"))
    left = fu._uid()
    turn = _asked(
        monkeypatch, send_env, client_features=["writer_questions"], open_item_id="d1",
        question_answers=[{"question_id": q["question_id"], "choice": "أ", "choices": ["أ", "ب"]}],
        skipped_question_ids=[left],
    )
    assert turn.client_questions and turn.open_item_id == "d1" and not turn.write_now
    assert turn.question_ids == (q["question_id"],)
    assert send_env.q(q["question_id"])["answer"]["choices"] == ["أ", "ب"]
    turn = _asked(monkeypatch, send_env, writer_choice="write_now", skipped_question_ids=[left])
    assert turn.write_now and turn.question_ids == (left,)
    assert writer_turn().question_ids == ()


def test_answers_that_were_not_stored_leave_the_message_as_typed_text(monkeypatch, send_env, on):
    send_env.fail_tables.add("conversation_questions")
    turn = _asked(monkeypatch, send_env, question_answers=[{"question_id": fu._uid(), "text": "نعم"}])
    assert turn.question_ids == ()


def test_the_stream_relays_drafts_progress_and_the_waiting_request(monkeypatch, send_env):
    q = fu._q_event(asked_by="writer", multi=True, request_id="r1", why_open="سر")
    kept: dict = {}

    async def pipeline(**kw):
        kept["reply"] = kw["assistant_message_id"]
        yield {"type": "writer_progress", "phase": "editing", "draft_no": 4}
        yield {"type": "workspace_item_created", "item_id": "d4", "kind": "agent_writing", "title": "م",
               "created_by": "agent", "draft_thread_id": "d1", "draft_no": 4, "based_on_item_id": "d3"}
        yield {"type": "workspace_item_updated", "item_id": "d1", "open": True}
        yield {"type": "follow_up_questions", "questions": [q], "writer_request": {**REQUEST, "words": ["سر"]}}
        yield fu._DONE

    monkeypatch.setattr(ms, "handle_message", pipeline)
    events = dict(fu._drain(send_env))
    assert events["writer_progress"] == {"phase": "editing", "draft_no": 4}
    created = events["workspace_item_created"]
    assert (created["draft_thread_id"], created["draft_no"], created["based_on_item_id"]) == ("d1", 4, "d3")
    assert events["workspace_item_updated"] == {"item_id": "d1", "open": True}
    asked = events["follow_up_questions"]
    assert asked["writer_request"] == REQUEST and asked["questions"][0]["multi"] is True
    assert "why_open" not in asked["questions"][0]
    assert fu._messages_metadata(send_env, kept["reply"])["follow_up_questions"][0]["asked_by"] == "writer"


def _rows(db):
    return fu._seed(
        db, fu._question(seq=1, asked_by="search", multi=False, request_id=None),
        fu._question(seq=2, asked_by="writer", multi=True, request_id="r1"),
    )


def test_every_client_lists_the_writers_questions_and_the_web_gets_who_asked(monkeypatch, on):
    db = fu._DB()
    _rows(db)
    db.tables["writer_sessions"] = [{
        "conversation_id": fu.CONV, "user_id": fu.ME, "held": True, "notes_md": "", "last_item_id": None,
        "pending_request": {**REQUEST, "words": ["لخص"], "question_ids": ["q1"]}}]
    plain = fu._client(db).get(fu._url()).json()
    assert [q["seq"] for q in plain["questions"]] == [1, 2]
    assert all(set(q) == fu._PUBLIC_KEYS for q in plain["questions"])
    assert "writer_requests" not in plain
    full = fu._client(db).get(fu._url(), params={"include": "writer"}).json()
    assert [(q["seq"], q["asked_by"], q["multi"]) for q in full["questions"]] == [
        (1, "search", False), (2, "writer", True)]
    (waiting,) = full["writer_requests"]
    assert waiting["request_id"] == "r1" and "words" not in waiting


def test_off_the_list_and_the_items_are_todays(monkeypatch):
    db = fu._DB()
    _rows(db)
    selects = []
    query = fu._Query.select
    monkeypatch.setattr(fu._Query, "select", lambda self, cols="*", **k: selects.append(cols) or query(self, cols, **k))
    body = fu._client(db).get(fu._url(), params={"include": "writer"}).json()
    assert set(body) == {"questions"} and all(set(q) == fu._PUBLIC_KEYS for q in body["questions"])
    assert not any("asked_by" in s for s in selects)
    assert not set(_item()) & {"draft_thread_id", "draft_no", "based_on_item_id", "change_label"}


def _item():
    return workspace_api._to_response({
        "item_id": "d2", "user_id": fu.ME, "kind": "agent_writing", "title": "م", "created_at": "x", "updated_at": "x",
        "draft_thread_id": "d1", "draft_no": 2, "based_on_item_id": "d1", "change_label": "ملخّصة",
    }).model_dump()


def test_on_an_item_carries_its_thread(on):
    item = _item()
    assert (item["draft_thread_id"], item["draft_no"], item["based_on_item_id"], item["change_label"]) == (
        "d1", 2, "d1", "ملخّصة")


def test_the_search_assessor_does_not_see_the_writers_questions(on):
    db = fu._DB()
    _rows(db)
    assert len(store.load_conversation_questions(db, fu.CONV, fu.ME)) == 1
