"""A whole turn through ``_handle_message_inner``: who takes the message, and the
router answering in the same turn after a handback (writer_lead_drafts.md §3.4,
§5 tests 7 and 8). The turn plumbing is the memory-router suite's."""
from __future__ import annotations

import asyncio

import pytest

import agents.orchestrator as orch
import agents.router.router as rr
import agents.utils.writer_lead_flags as flags
from agents.tests.test_conversation_memory_router import (  # noqa: F401 - fixtures
    CONVO, USER, _chatting, _collect, _dispatch, _response, _Script, flag_off, seen_route,
)
from agents.writer_planner.lead.tests.fake_db import FakeDB
from agents.writer_planner.lead.tests.kit import Desk, decide, item, job
from pydantic_ai.models.function import FunctionModel


def _mine(**kw):
    return {**kw, "user_id": USER, "conversation_id": CONVO}


def _db(*, held: bool, **session):
    return FakeDB(
        workspace_items=[_mine(**item("d1"))],
        conversations=[_mine(deleted_at=None)],
        writer_sessions=[_mine(held=held, notes_md="", last_item_id="d1", pending_request=None, **session)],
    )


def _turn(db, script, question, on=True, **turn):
    a, b = flags._TURN_ON.set(on), flags.set_writer_turn(**turn)
    try:
        with rr.router_agent.override(model=FunctionModel(script.respond)):
            return asyncio.run(asyncio.wait_for(_collect(orch._handle_message_inner(
                question=question, user_id=USER, conversation_id=CONVO, supabase=db,
                user_message_id=None, codec=None,
            )), timeout=20))
    finally:
        flags._TURN.reset(b)
        flags._TURN_ON.reset(a)


def _text(events):
    return "".join(e.get("text", "") for e in events if e["type"] == "token")




@pytest.fixture
def router_calls(monkeypatch):
    seen: list[str] = []
    real = orch._route

    def spy(**kw):
        seen.append(kw["question"])
        return real(**kw)

    monkeypatch.setattr(orch, "_route", spy)
    return seen


def test_while_held_the_planner_takes_the_message(monkeypatch, flag_off, seen_route, router_calls):
    db = _db(held=True)
    Desk(monkeypatch, db, decide("answer", reply_ar="المذكرة ترد على مطالبتين"))
    events = _turn(db, _chatting(), "اشرح المذكرة")
    assert router_calls == [] and "المذكرة ترد على مطالبتين" in _text(events)
    assert "done" in [e["type"] for e in events]


# 7
def test_a_legal_question_after_delivery_is_answered_by_the_router_in_the_same_turn(
    monkeypatch, flag_off, seen_route, router_calls,
):
    db = _db(held=True)
    Desk(monkeypatch, db, decide("handback"))
    events = _turn(db, _chatting("مدة التقادم سنة."), "ما مدة التقادم؟")
    assert router_calls == ["ما مدة التقادم؟"] and "مدة التقادم سنة." in _text(events)
    assert [e["type"] for e in events].count("done") == 1
    assert db.rows("writer_sessions")[0]["held"] is False


def test_sent_back_to_writing_it_may_not_hand_back_again(monkeypatch, flag_off, seen_route, router_calls):
    db = _db(held=True)
    desk = Desk(monkeypatch, db, decide("handback"), decide("handback"), decide("answer", reply_ar="تفضل"))
    events = _turn(db, _Script(_response(_dispatch("writing"))), "وش رايك؟")
    assert router_calls == ["وش رايك؟"] and "تفضل" in _text(events) and not desk.planner.steps


def test_not_held_the_router_goes_first(monkeypatch, flag_off, seen_route, router_calls):
    db = _db(held=False)
    desk = Desk(monkeypatch, db, decide("write", jobs=[job(based_on="WI-1")]))
    events = _turn(db, _Script(_response(_dispatch("writing"))), "وسّعها")
    assert router_calls == ["وسّعها"] and len(db.drafts()) == 2 and len(desk.packages) == 1
    progress = [e for e in events if e["type"] == "writer_progress"]
    assert [p["phase"] for p in progress] == ["planning", "writing"]
    created = next(e for e in events if e["type"] == "workspace_item_created")
    assert created["draft_no"] == 1 and created["based_on_item_id"] == "d1"


def test_off_nothing_of_the_feature_runs(monkeypatch, flag_off, seen_route, router_calls):
    db = FakeDB(migrated=False, workspace_items=[_mine(**item("d1"))], conversations=[_mine(deleted_at=None)])
    events = _turn(db, _chatting("أهلاً"), "مرحبا", on=False)
    assert router_calls == ["مرحبا"] and "أهلاً" in _text(events)
    assert not any(t in ("writer_sessions", "conversation_questions") for t, _ in db.selects)


def test_no_user_is_off_even_when_the_list_is_empty(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(flags, "get_settings", lambda: SimpleNamespace(WRITER_LEAD_ENABLED=True, WRITER_LEAD_USERS=""))
    assert flags.writer_lead_enabled(USER) is True
    assert flags.writer_lead_enabled(None) is False and flags.writer_lead_enabled("") is False


@pytest.mark.parametrize("pending, lead_takes_it", [
    (None, False), ({"request_id": "p", "plan": True}, True), ({"request_id": "q"}, False),
])
def test_a_plan_put_by_the_old_planner_is_finished_by_it(monkeypatch, pending, lead_takes_it):
    from types import SimpleNamespace

    from pydantic_ai.messages import ModelMessagesTypeAdapter

    monkeypatch.setattr(flags, "get_settings", lambda: SimpleNamespace(WRITER_LEAD_ENABLED=True, WRITER_LEAD_USERS=""))
    db = _db(held=False)
    db.rows("writer_sessions")[0]["pending_request"] = pending
    took: list[str] = []

    class _Stop(Exception):
        pass

    async def _old(*_a, **_k):
        took.append("old")
        raise _Stop

    async def _lead(*_a, **_k):
        took.append("lead")
        raise _Stop
        yield

    monkeypatch.setattr(orch, "_run_writer", _old)
    monkeypatch.setattr(orch, "_run_writer_live", _lead)
    token = flags._TURN_ON.set(True)
    try:
        asyncio.run(_collect(orch._resume_major_agent_inner(
            pending={"run_id": "r1", "agent_family": "writing", "task_label": "مذكرة",
                     "message_history": "\\x" + ModelMessagesTypeAdapter.dump_json([]).hex(),
                     "deferred_payload": {"tool_call_id": "c1"}},
            user_reply="نعم", supabase=db, user_id=USER, conversation_id=CONVO, case_id=None, user_message_id=None,
        )))
    except _Stop:
        pass
    finally:
        flags._TURN_ON.reset(token)
    assert took == ["lead" if lead_takes_it else "old"]
