"""البحث أولاً — a user with no search yet: a document request goes to deep_search.

Owner 2026-12-13 (``agents/utils/search_first.py``):
* new = no ``agent_search`` / ``agent_writing`` item on the account;
* the router's writing route is replaced for them (prompt block + validator),
  except a file summary; ``edit_artifact`` is withheld;
* the deep_search reply carries a note to end on the draft as the next step.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic_ai import ModelRetry

from agents.deep_search_v4.aggregator.models import AggregatorOutput
from agents.deep_search_v4.planner import runner as planner_runner
from agents.deep_search_v4.planner.deps import PlannerDeps, build_planner_deps
from agents.deep_search_v4.planner.models import PlannerDecision
from agents.deep_search_v4.planner.prompts import build_responder_instructions
from agents.models import DispatchAgent, MajorAgentInput
from agents.responder.models import DeepSearchArtifact, ResponderInput
from agents.responder.prompts import build_turn_message
from agents.router import router as rr
from agents.tool_repository.handback_guard import hide_edit_on_handback_or_search_first
from agents.utils import search_first as sf

USER = "11111111-1111-1111-1111-111111111111"
WI1 = "aaaaaaaa-0000-0000-0000-000000000001"
WI2 = "aaaaaaaa-0000-0000-0000-000000000002"


# ── is_search_newcomer ───────────────────────────────────────────────────────


class _Query:
    def __init__(self, rows: list[dict] | None = None, boom: bool = False):
        self.rows = rows or []
        self.boom = boom
        self.calls: list[tuple] = []

    def select(self, *a):
        self.calls.append(("select", a))
        return self

    def eq(self, *a):
        self.calls.append(("eq", a))
        return self

    def in_(self, *a):
        self.calls.append(("in_", a))
        return self

    def limit(self, *a):
        self.calls.append(("limit", a))
        return self

    def execute(self):
        if self.boom:
            raise RuntimeError("db down")
        return SimpleNamespace(data=self.rows)


def _db(q: _Query) -> Any:
    seen: list[str] = []

    def _table(name: str) -> _Query:
        seen.append(name)
        return q

    return SimpleNamespace(table=_table, seen=seen)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setattr(sf, "get_settings", lambda: SimpleNamespace(SEARCH_FIRST_ENABLED=True))


def test_a_user_with_no_search_or_draft_is_new(flag_on):
    q = _Query([])
    db = _db(q)
    assert sf.is_search_newcomer(db, USER) is True
    assert db.seen == ["workspace_items"]
    assert ("eq", ("user_id", USER)) in q.calls
    assert ("in_", ("kind", ["agent_search", "agent_writing"])) in q.calls


def test_one_search_or_draft_ends_it(flag_on):
    assert sf.is_search_newcomer(_db(_Query([{"item_id": WI1}])), USER) is False


def test_errors_and_missing_user_route_as_usual(flag_on):
    assert sf.is_search_newcomer(_db(_Query(boom=True)), USER) is False
    assert sf.is_search_newcomer(_db(_Query([])), "") is False
    assert sf.is_search_newcomer(_db(_Query([])), None) is False


def test_the_kill_switch_turns_it_off(monkeypatch):
    monkeypatch.setattr(sf, "get_settings", lambda: SimpleNamespace(SEARCH_FIRST_ENABLED=False))
    assert sf.is_search_newcomer(_db(_Query([])), USER) is False


def test_the_switch_is_on_by_default():
    from shared.config import Settings

    assert Settings.model_fields["SEARCH_FIRST_ENABLED"].default is True


def test_only_a_summary_keeps_the_writer():
    assert sf.keeps_writing("summary") is True
    assert sf.keeps_writing(" Summary ") is True
    for sub in ("memo", "defense_brief", "contract", "letter", "legal_opinion", None, ""):
        assert sf.keeps_writing(sub) is False


# ── Router: prompt block ─────────────────────────────────────────────────────


def _deps(**over: Any) -> rr.RouterDeps:
    base: dict[str, Any] = dict(
        supabase=None, user_id=USER, conversation_id="c", case_id=None,
        case_memory_md=None, case_metadata=None, user_preferences=None,
        wi_alias_map={1: WI1, 2: WI2},
    )
    base.update(over)
    return rr.RouterDeps(**base)


def test_router_deps_default_is_off():
    assert _deps().search_first is False


def test_the_block_shows_only_for_a_new_user():
    on = rr.inject_search_first(SimpleNamespace(deps=_deps(search_first=True)))
    off = rr.inject_search_first(SimpleNamespace(deps=_deps()))
    assert on == sf.ROUTER_BLOCK
    assert off == ""
    assert 'agent_family="deep_search"' in on
    assert "summarize" in on  # the kept exception is spelled out
    assert "Nothing to search on" in on


def test_the_static_prompt_is_unchanged_for_everyone_else():
    # Per-user state never enters the cached system prompt.
    assert "has not seen a search yet" not in rr.SYSTEM_PROMPT
    assert "has not seen a search yet" not in rr.SYSTEM_PROMPT_ATTACHMENT_AGENT


# ── Router: output validator ─────────────────────────────────────────────────


def _validate(value, *, retry: int = 0, **deps_over):
    ctx = SimpleNamespace(deps=_deps(**deps_over), retry=retry)
    return rr._validate_and_resolve_dispatch(ctx, value)


def _writing(**over: Any) -> DispatchAgent:
    base: dict[str, Any] = dict(
        agent_family="writing", task_label="لائحة اعتراضية على حكم عمالي", subtype="defense_brief",
    )
    base.update(over)
    return DispatchAgent(**base)


def test_a_new_users_writing_dispatch_is_sent_back_once():
    with pytest.raises(ModelRetry) as exc:
        _validate(_writing(attached_wis=["WI-1"]), search_first=True)
    assert "deep_search" in str(exc.value)


def test_then_the_validator_reroutes_it_to_deep_search():
    out = _validate(
        _writing(attached_wis=["WI-1"], target_wi="WI-2"), retry=1, search_first=True,
    )
    assert out.agent_family == "deep_search"
    assert out.subtype is None
    assert out.target_wi is None and out.target_item_id is None
    # The document they wanted edited becomes what the search reads.
    assert out.attached_wis == ["WI-1", "WI-2"]
    assert out.attached_item_ids == [WI1, WI2]
    assert out.task_label == "لائحة اعتراضية على حكم عمالي"


def test_a_file_summary_still_goes_to_the_writer():
    out = _validate(_writing(subtype="summary", attached_wis=["WI-1"]), search_first=True)
    assert out.agent_family == "writing"
    assert out.subtype == "summary"


def test_everyone_else_keeps_the_writer():
    out = _validate(_writing(attached_wis=["WI-1"]))
    assert out.agent_family == "writing"
    assert out.subtype == "defense_brief"


def test_a_new_users_deep_search_passes_untouched():
    out = _validate(
        DispatchAgent(agent_family="deep_search", task_label="حقوق العامل عند الفصل", attached_wis=["WI-1"]),
        search_first=True,
    )
    assert out.agent_family == "deep_search"
    assert out.attached_item_ids == [WI1]


# ── edit_artifact is withheld ────────────────────────────────────────────────


def _prepare(**deps_over):
    tool_def = object()
    ctx = SimpleNamespace(deps=SimpleNamespace(**deps_over))
    return tool_def, asyncio.run(hide_edit_on_handback_or_search_first(ctx, tool_def))


def test_edit_artifact_is_hidden_from_a_new_user():
    _, got = _prepare(search_first=True, planner_handback=None)
    assert got is None


def test_edit_artifact_is_still_hidden_on_a_hand_back_turn():
    _, got = _prepare(search_first=False, planner_handback="عام جداً")
    assert got is None


def test_edit_artifact_is_offered_to_everyone_else():
    tool_def, got = _prepare(search_first=False, planner_handback=None)
    assert got is tool_def
    # Deps that never heard of the rule (another agent) see the tool too.
    tool_def, got = _prepare()
    assert got is tool_def


# ── run_router puts the flag on the deps ─────────────────────────────────────


def test_run_router_carries_search_first(monkeypatch):
    seen: dict[str, Any] = {}

    async def _fake_run(_q, *, deps, **_k):
        seen.setdefault("flags", []).append(deps.search_first)
        return SimpleNamespace(
            output=rr.ChatResponse(message="رد قصير كافٍ للاختبار هنا."),
            usage=lambda: SimpleNamespace(requests=1, output_tokens=1),
        )

    class _Span:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def record_run(self, *_a, **_k):
            pass

        def set(self, **_k):
            seen.setdefault("span", []).append(_k)

        def set_outcome(self, *_a):
            pass

    monkeypatch.setattr(rr.router_agent, "run", _fake_run)
    monkeypatch.setattr(rr, "track_stage", lambda *_a, **_k: seen.setdefault("stage", []).append(_k) or _Span())
    for flag in (True, False):
        asyncio.run(rr.run_router(
            question="اكتب لي مذكرة", supabase=None, user_id=USER, conversation_id="c",
            case_id=None, case_memory_md=None, case_metadata=None, user_preferences=None,
            message_history=[], search_first=flag,
        ))
    assert seen["flags"] == [True, False]
    assert [s["search_first"] for s in seen["stage"]] == [True, False]


# ── The search reply's note ──────────────────────────────────────────────────


def test_the_note_renders_only_when_on():
    assert sf.render_responder_note(True) == sf.RESPONDER_NOTE
    assert sf.render_responder_note(False) is None
    assert "`draft`" in sf.RESPONDER_NOTE


def test_major_agent_input_defaults_to_no_note():
    inp = MajorAgentInput(describe_query="س", task_label="ت", user_id=USER, conversation_id="c")
    assert inp.first_search_note is None


def test_build_planner_deps_carries_the_note():
    deps = build_planner_deps(
        supabase=MagicMock(), embedding_fn=AsyncMock(), http_client=MagicMock(),
        jina_api_key="", first_search_note=sf.RESPONDER_NOTE,
    )
    assert deps.first_search_note == sf.RESPONDER_NOTE
    assert build_planner_deps(
        supabase=MagicMock(), embedding_fn=AsyncMock(), http_client=MagicMock(), jina_api_key="",
    ).first_search_note is None


def _planner_deps(agg: AggregatorOutput | None, note: str | None) -> PlannerDeps:
    deps = PlannerDeps(supabase=MagicMock(), embedding_fn=AsyncMock(return_value=[0.0]))
    deps._agg_output = agg
    deps._decision = PlannerDecision(mode="reg_compliance_led", support=False, rationale="اختبار")
    deps.first_search_note = note
    return deps


def test_planner_responder_gets_the_note_on_a_finished_search():
    agg = AggregatorOutput(synthesis_md="خلاصة البحث", confidence="high")
    with_note = build_responder_instructions(_planner_deps(agg, sf.RESPONDER_NOTE))
    without = build_responder_instructions(_planner_deps(agg, None))
    assert sf.RESPONDER_NOTE.strip() in with_note
    assert "first search" not in without
    # Ahead of the digest, like the welcome.
    assert with_note.index("first search") < with_note.index("## Search outcome")


def test_planner_responder_drops_the_note_when_the_search_failed():
    text = build_responder_instructions(_planner_deps(None, sf.RESPONDER_NOTE))
    assert "first search" not in text


def test_unified_responder_gets_the_note_in_deep_search_mode_only():
    art = DeepSearchArtifact(query="س", search_mode="reg_compliance_led", synthesis_md="ج", confidence="high")
    msg = build_turn_message(ResponderInput(mode="deep_search", artifact=art, first_search_note=sf.RESPONDER_NOTE))
    assert sf.RESPONDER_NOTE.strip() in msg
    assert "first search" not in build_turn_message(ResponderInput(mode="deep_search", artifact=art))


def test_the_planner_runner_hands_the_note_to_the_unified_responder(monkeypatch):
    captured: dict[str, Any] = {}

    async def _run_responder(inp, **_kw):
        captured["inp"] = inp

    monkeypatch.setattr("agents.responder.run_responder", _run_responder)
    monkeypatch.setattr("agents.responder.wiring.load_profession_group", lambda *_a: None)
    monkeypatch.setattr("agents.responder.wiring.load_style_profile", lambda *_a: None)
    agg = AggregatorOutput(synthesis_md="خلاصة البحث", confidence="high")
    deps = _planner_deps(agg, sf.RESPONDER_NOTE)
    asyncio.run(planner_runner._run_unified_responder("سؤال", deps, agg, deps._decision))
    assert captured["inp"].first_search_note == sf.RESPONDER_NOTE
