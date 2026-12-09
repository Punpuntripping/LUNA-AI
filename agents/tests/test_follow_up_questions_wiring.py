"""«أسئلة المتابعة» wiring (.claude/plans/search_assessor_threads.md §15.4 b–f):
the planner starts the assessor beside the responder, the responder stops asking
when the client shows the sheet, the orchestrator waits and yields the events in
order, the publish hook stands aside, and history names the questions."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from agents import orchestrator as orch
from agents.deep_search_v4.aggregator.models import AggregatorOutput
from agents.deep_search_v4.planner import runner as planner_runner
from agents.deep_search_v4.planner.deps import PlannerDeps
from agents.deep_search_v4.planner.models import PlannerDecision, PlannerResponse
from agents.models import NextStep, SpecialistResult
from agents.utils import follow_up_flags
from agents.utils.history import append_next_steps_note, build_follow_up_questions_note

ROW = {
    "question_id": "q1", "conversation_id": "c", "user_id": "u", "message_id": "m1",
    "assessment_item_id": "r1", "text": "متى تبلّغت؟", "why_open": "سرّي", "kind": "fact",
    "priority": 3, "thread": "T1", "options": [], "document": "", "seq": 1, "status": "open",
}


# ── orchestrator: events ───────────────────────────────────────────────────


def test_events_for_rows_pending_and_none() -> None:
    [ev] = orch.follow_up_question_events([ROW], "m1")
    assert ev["type"] == "follow_up_questions" and ev["message_id"] == "m1"
    [q] = ev["questions"]
    assert q["question_id"] == "q1" and q["priority"] == 3
    assert "why_open" not in q and "thread" not in q and "assessment_item_id" not in q
    assert orch.follow_up_question_events(None, "m1") == [
        {"type": "follow_up_questions_pending", "message_id": "m1"}]
    assert orch.follow_up_question_events([], "m1") == []
    assert orch.follow_up_question_events([ROW], None) == []


class _Assessment:
    def __init__(self, rows):
        self.rows, self.bound, self.dropped = rows, None, False

    def bind(self, *, item_id):
        self.bound = item_id

    def drop(self):
        self.dropped = True

    async def questions(self):
        return self.rows


@pytest.mark.asyncio
async def test_bind_and_wait_or_drop() -> None:
    a = _Assessment([ROW])
    evs = await orch._follow_up_question_events(a, item_id="r1", message_id="m1")
    assert a.bound == "r1" and evs[0]["type"] == "follow_up_questions"
    b = _Assessment([ROW])
    assert await orch._follow_up_question_events(b, item_id=None, message_id="m1") == []
    assert b.dropped and b.bound is None                                  # D35
    assert await orch._follow_up_question_events(None, item_id="r1", message_id="m1") == []


@pytest.mark.asyncio
async def test_delivery_order_follow_up_then_questions_then_chips_then_done(monkeypatch) -> None:
    monkeypatch.setattr("agents.utils.welcome.mark_welcomed", lambda *_a, **_k: None)
    result = SpecialistResult(
        chat_summary="الجواب",
        next_steps=[NextStep(kind="open", label="افتح", prompt="افتح التقرير")],
        follow_up_events=orch.follow_up_question_events([ROW], "m1"),
    )
    types = [ev["type"] async for ev in orch._delivery_events(result, "deep_search", MagicMock(), "u", None)]
    assert types == ["token", "follow_up_questions", "next_steps", "done"]


def test_hook_off_without_flag_or_reply(monkeypatch) -> None:
    inp = SimpleNamespace(user_id="u")
    monkeypatch.setattr(follow_up_flags, "follow_up_questions_enabled", lambda _u: False)
    assert orch._follow_up_assessment_hook(inp, MagicMock(), assistant_message_id="m1", detail_level="medium") is None
    monkeypatch.setattr(follow_up_flags, "follow_up_questions_enabled", lambda _u: True)
    assert orch._follow_up_assessment_hook(inp, MagicMock(), assistant_message_id=None, detail_level="medium") is None


def test_hook_off_for_a_client_without_the_sheet(monkeypatch) -> None:
    """Flag on, but the app build never declared ``follow_up_sheet`` (a store build,
    the headless editorial bot): no assessor beside, so no 45 s wait and no
    questions it cannot show (integration review #1)."""
    monkeypatch.setattr(follow_up_flags, "follow_up_questions_enabled", lambda _u: True)
    token = follow_up_flags.set_client_follow_up_sheet(None)
    try:
        assert orch._follow_up_assessment_hook(
            SimpleNamespace(user_id="u"), MagicMock(), assistant_message_id="m1", detail_level="medium",
        ) is None
    finally:
        token.var.reset(token)


def test_hook_starts_the_assessor_with_the_publish_texts(monkeypatch) -> None:
    monkeypatch.setattr(follow_up_flags, "follow_up_sheet_active", lambda _u: True)
    seen: dict = {}
    monkeypatch.setattr(
        "agents.memory.search_assessor.start_beside_assessment", lambda **kw: seen.update(kw) or "handle",
    )
    inp = SimpleNamespace(user_id="u", conversation_id="c", case_id=None, describe_query="السؤال FAKE",
                          task_label="عنوان")
    hook = orch._follow_up_assessment_hook(inp, MagicMock(), assistant_message_id="m1", detail_level="medium")
    agg = AggregatorOutput(synthesis_md="جواب FAKE [1]", confidence="high", gaps=["نقص FAKE"])
    assert hook("السؤال FAKE", agg) == "handle"
    assert seen["message_id"] == "m1" and seen["request"] == "السؤال FAKE"
    assert "جواب FAKE" in seen["report"]                                   # encoded, as published
    assert seen["gaps"] == ["نقص FAKE"]


# ── planner: beside + silencing ────────────────────────────────────────────


class _Handle:
    def __init__(self):
        self.ready = 0

    def mark_reply_ready(self):
        self.ready += 1


def _turn(monkeypatch, *, sheet: bool, hook_returns=None):
    monkeypatch.setattr("agents.responder.wiring.responder_unified", lambda _f: True)
    monkeypatch.setattr(follow_up_flags, "follow_up_sheet_active", lambda _u: sheet)
    order: list[str] = []
    seen_kw: dict = {}

    async def _unified(*_a, **kw):
        order.append("responder")
        seen_kw.update(kw)
        out = SimpleNamespace(follow_up_question="هل لديك العقد؟", question_basis="أساس")
        steps = [NextStep(kind="answer", label="نعم", prompt="نعم"), NextStep(kind="open", label="افتح", prompt="افتح")]
        return PlannerResponse(chat_summary_md="الملخص", next_steps=steps), out

    monkeypatch.setattr(planner_runner, "_run_unified_responder", _unified)
    deps = PlannerDeps(supabase=MagicMock(), embedding_fn=AsyncMock(return_value=[0.0]), user_id="u")

    def _hook(query, agg):
        order.append("assessor")
        return hook_returns

    deps.on_report_ready = _hook

    async def _retrieval(_q, _c, _d):
        return AggregatorOutput(synthesis_md="تقرير", confidence="high")

    decision = PlannerDecision(mode="reg_compliance_led", support=False, rationale="اختبار")
    turn = asyncio.run(planner_runner.handle_planner_turn("سؤال", deps, decision=decision, run_retrieval=_retrieval))
    return turn, order, seen_kw


def test_assessor_starts_before_the_responder_and_the_sheet_silences_it(monkeypatch) -> None:
    handle = _Handle()
    turn, order, kw = _turn(monkeypatch, sheet=True, hook_returns=handle)
    assert order == ["assessor", "responder"]
    assert turn.assessment is handle and handle.ready == 1
    assert kw.get("sheet") is True
    assert turn.follow_up_question is None and turn.question_basis is None
    assert [s.kind for s in turn.response.next_steps] == ["open"]            # no «answer» chips


def test_old_client_keeps_the_responder_question(monkeypatch) -> None:
    turn, _order, kw = _turn(monkeypatch, sheet=False, hook_returns=_Handle())
    assert "sheet" not in kw                                                 # today's call, exactly
    assert turn.follow_up_question == "هل لديك العقد؟"
    assert [s.kind for s in turn.response.next_steps] == ["answer", "open"]


def test_no_assessment_no_silencing(monkeypatch) -> None:
    turn, _order, _kw = _turn(monkeypatch, sheet=True, hook_returns=None)
    assert turn.assessment is None and turn.follow_up_question == "هل لديك العقد؟"


# ── responder note ─────────────────────────────────────────────────────────


def test_responder_turn_message_says_the_sheet_asks() -> None:
    from agents.responder import DeepSearchArtifact, ResponderInput
    from agents.responder.prompts import QUESTIONS_BELOW_NOTE, build_turn_message

    art = DeepSearchArtifact(query="س", search_mode="reg_compliance_led", synthesis_md="ج", confidence="high")
    assert QUESTIONS_BELOW_NOTE not in build_turn_message(ResponderInput(mode="deep_search", artifact=art))
    msg = build_turn_message(ResponderInput(mode="deep_search", artifact=art, questions_below=True))
    assert QUESTIONS_BELOW_NOTE in msg and msg.index(QUESTIONS_BELOW_NOTE) < msg.index("Now write")


# ── publisher stands aside ─────────────────────────────────────────────────


def test_publish_hook_stands_aside_when_assessed_beside(monkeypatch) -> None:
    from agents.agent_search import SearchPublishInput
    from agents.agent_search import publisher
    from agents.memory import search_assessor as pkg

    calls: list = []
    monkeypatch.setattr(pkg, "schedule_search_assessment", lambda **kw: calls.append(kw))
    agg = AggregatorOutput(synthesis_md="ج", confidence="high")
    base = dict(user_id="u", conversation_id="c", agg_output=agg, original_query="س", detail_level="medium")
    publisher._schedule_assessment(SearchPublishInput(**base, assessed_beside=True), SimpleNamespace(supabase=None), "r1", "ج", "t")
    assert calls == []
    publisher._schedule_assessment(SearchPublishInput(**base), SimpleNamespace(supabase=None), "r1", "ج", "t")
    assert calls[0]["shown"] is False                                        # shadow: never put to the user


# ── history ────────────────────────────────────────────────────────────────


def test_history_names_the_questions_shown() -> None:
    note = build_follow_up_questions_note([{"text": "متى تبلّغت؟"}, {"text": " "}, {"text": "من الخصم؟"}])
    assert note == "〔[نظام] أسئلة المتابعة المعروضة تحت هذا الرد: متى تبلّغت؟ · من الخصم؟〕"
    assert build_follow_up_questions_note(None) is None
    row = {"metadata": {
        "follow_up_question": "سؤال قديم؟",
        "follow_up_questions": [{"question_id": "q1", "text": "متى تبلّغت؟"}],
        "next_steps": [{"label": "افتح"}],
    }}
    out = append_next_steps_note("الرد", row).split("\n")
    assert out[0] == "الرد"
    assert out[1].startswith("〔[نظام] سُئل المستخدم") and out[2].startswith("〔[نظام] أسئلة المتابعة")
    assert out[3].startswith("〔[نظام] اقتُرح")


# ── flags ──────────────────────────────────────────────────────────────────


def test_client_feature_contextvar_reaches_spawned_tasks() -> None:
    async def main():
        follow_up_flags.set_client_follow_up_sheet(["follow_up_sheet"])

        async def child():
            return follow_up_flags.client_has_follow_up_sheet()

        return await asyncio.get_running_loop().create_task(child())

    assert asyncio.run(main()) is True
    assert follow_up_flags.client_has_follow_up_sheet() is False             # not leaked out


def test_flag_needs_the_assessor_too(monkeypatch) -> None:
    settings = SimpleNamespace(FOLLOW_UP_QUESTIONS_ENABLED=True, FOLLOW_UP_QUESTIONS_USERS="u1")
    monkeypatch.setattr(follow_up_flags, "get_settings", lambda: settings)
    monkeypatch.setattr(follow_up_flags, "search_assessor_enabled", lambda _u: True)
    assert follow_up_flags.follow_up_questions_enabled("u1") is True
    assert follow_up_flags.follow_up_questions_enabled("u2") is False
    monkeypatch.setattr(follow_up_flags, "search_assessor_enabled", lambda _u: False)
    assert follow_up_flags.follow_up_questions_enabled("u1") is False
