"""«البحث التكميلي» — the planner side (plan supplementary_search.md §4).

The decision's ``supplements`` / ``completion_points`` and the code that settles
them, the flagged schema, the prompt section, ``<open_points>`` and the chain
marker on ``<prior_searches>``. Flag-off byte identity is pinned separately in
``test_supplementary_flag_off_identity.py``.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agents.deep_search_v4.planner import agent as agent_mod
from agents.deep_search_v4.planner import prompts as prompts_mod
from agents.deep_search_v4.planner import runner as runner_mod
from agents.deep_search_v4.planner.models import (
    MAX_COMPLETION_POINTS,
    MAX_SUPPLEMENTS,
    PlannerDecision,
    PriorSearchSummary,
    SupplementaryPlannerDecision,
)
from agents.deep_search_v4.planner.prompts import (
    PLANNER_DECIDER_SYSTEM_PROMPT,
    SUPPLEMENTARY_RULE,
    build_decider_instructions,
    with_supplementary,
)
from agents.deep_search_v4.planner.runner import settle_supplements
from agents.deep_search_v4.supplementary.open_points import OpenPoint

from agents.deep_search_v4.planner.tests.test_supplementary_flag_off_identity import (
    FIXED_TODAY,
    identity_deps,
)

UUID_1 = "11111111-1111-1111-1111-111111111111"
UUID_3 = "22222222-2222-2222-2222-222222222222"
UUID_ATTACHED = "33333333-3333-3333-3333-333333333333"

POINTS = [
    OpenPoint(id="T1", kind="thread", title="خيط أول", side="لصالح الموكّل"),
    OpenPoint(id="T2", kind="thread", title="خيط ثانٍ", score=3, lean="for", missing="تاريخ الإشعار"),
    OpenPoint(id="R3", kind="report", title="بحث ثانٍ", score=4, item_id=UUID_3, wi_seq=3,
              missing="بدء الحساب", search_hint="احتساب المدة"),
]


def _on_deps(**extra):
    deps = identity_deps(supplementary_on=True, open_points=list(POINTS), open_point_ids={p.id for p in POINTS})
    for key, value in extra.items():
        setattr(deps, key, value)
    return deps


def _decision(**kw) -> SupplementaryPlannerDecision:
    return SupplementaryPlannerDecision(mode="reg_compliance_led", rationale="ر", **kw)


# --------------------------------------------------------------------------- validator


def test_aliases_resolve_to_shown_reports() -> None:
    out = settle_supplements(_decision(supplements=["WI-3", "wi-1"]), _on_deps())
    assert out.supplements == ["WI-3", "WI-1"]
    assert out.supplement_item_ids == [UUID_3, UUID_1]


def test_unknown_aliases_are_dropped() -> None:
    # WI-2 is an attached item (in the alias map, not in <prior_searches>); WI-9 is nothing.
    out = settle_supplements(_decision(supplements=["WI-2", "WI-9", "WI-3", "نص"]), _on_deps())
    assert out.supplements == ["WI-3"]
    assert out.supplement_item_ids == [UUID_3]


def test_a_raw_uuid_of_a_shown_report_counts_once() -> None:
    out = settle_supplements(_decision(supplements=[UUID_1, "WI-1", UUID_ATTACHED]), _on_deps())
    assert out.supplements == ["WI-1"]
    assert out.supplement_item_ids == [UUID_1]


def test_supplements_cap() -> None:
    deps = _on_deps()
    deps.prior_searches = [
        *deps.prior_searches,
        PriorSearchSummary(item_id="44444444-4444-4444-4444-444444444444", wi_seq=5, title="ب",
                           describe_query="", confidence="low", created_at=""),
    ]
    out = settle_supplements(_decision(supplements=["WI-5", "WI-3", "WI-1"]), deps)
    assert MAX_SUPPLEMENTS == 2
    assert out.supplements == ["WI-5", "WI-3"]


def test_points_known_capped_and_deduplicated() -> None:
    ids = [f"T{n}" for n in range(1, 13)]
    deps = _on_deps(open_point_ids=set(ids))
    out = settle_supplements(
        _decision(supplements=["WI-3"], completion_points=["t2", "T2", "T99", *ids]), deps,
    )
    assert MAX_COMPLETION_POINTS == 8
    assert out.completion_points == ["T2", "T1", "T3", "T4", "T5", "T6", "T7", "T8"]


def test_unknown_point_ids_dropped() -> None:
    out = settle_supplements(_decision(supplements=["WI-3"], completion_points=["R3", "T7", "R1"]), _on_deps())
    assert out.completion_points == ["R3"]


def test_points_cleared_without_supplements() -> None:
    out = settle_supplements(_decision(completion_points=["T1", "R3"]), _on_deps())
    assert (out.supplements, out.completion_points, out.supplement_item_ids) == ([], [], [])
    # …also when every alias was unknown.
    out = settle_supplements(_decision(supplements=["WI-9"], completion_points=["T1"]), _on_deps())
    assert (out.supplements, out.completion_points) == ([], [])


def test_flag_off_clears_both() -> None:
    deps = _on_deps(supplementary_on=False)
    out = settle_supplements(_decision(supplements=["WI-3"], completion_points=["T1"]), deps)
    assert (out.supplements, out.completion_points, out.supplement_item_ids) == ([], [], [])


def test_model_written_item_ids_are_overwritten() -> None:
    out = settle_supplements(
        _decision(supplements=["WI-1"], supplement_item_ids=["not-a-real-id"]), _on_deps(),
    )
    assert out.supplement_item_ids == [UUID_1]


def test_ordinary_decision_and_extended_plan_untouched(monkeypatch) -> None:
    base = PlannerDecision(mode="full", rationale="ر")
    assert settle_supplements(base, _on_deps()) is base
    assert not hasattr(base, "supplements")
    plan = SimpleNamespace(requests=[1, 2], supplements=["WI-3"])
    monkeypatch.setattr(runner_mod, "_is_extended_plan", lambda v: v is plan)
    assert settle_supplements(plan, _on_deps()) is plan


def test_one_search_plan_carries_no_supplements() -> None:
    """«بحث شامل» run as one search (D15): its decision is the plain class."""
    plan = SimpleNamespace(
        requests=[SimpleNamespace(mode="full", why="")], rationale="خطة", request_quotes=[],
    )
    decision = agent_mod._decision_of_single_plan(plan)
    assert type(decision) is PlannerDecision


def test_none_and_bare_string_are_lists() -> None:
    d = SupplementaryPlannerDecision.model_validate(
        {"mode": "full", "rationale": "ر", "supplements": "WI-3", "completion_points": None},
    )
    assert (d.supplements, d.completion_points) == (["WI-3"], [])


# --------------------------------------------------------------------------- schema


def test_flagged_schema_is_base_plus_three_fields() -> None:
    base = PlannerDecision.model_json_schema()
    flagged = SupplementaryPlannerDecision.model_json_schema()
    assert flagged["title"] == base["title"] == "PlannerDecision"
    assert flagged["description"] == base["description"]
    assert set(flagged["properties"]) - set(base["properties"]) == {
        "supplements", "completion_points", "recall_refs",
    }
    # The resolver-filled field is never shown to the model.
    assert "supplement_item_ids" not in flagged["properties"]
    for name, prop in base["properties"].items():
        assert flagged["properties"][name] == prop


# --------------------------------------------------------------------------- prompts


def test_section_appended_only_when_flagged() -> None:
    assert "البحث التكميلي" not in PLANNER_DECIDER_SYSTEM_PROMPT
    flagged = with_supplementary(PLANNER_DECIDER_SYSTEM_PROMPT)
    # The fetch tool's «a prior search cites it» case now points at recall_refs (D24).
    assert prompts_mod._PRIOR_SEARCH_FETCH_CASE in PLANNER_DECIDER_SYSTEM_PROMPT
    expected = PLANNER_DECIDER_SYSTEM_PROMPT.replace(
        prompts_mod._PRIOR_SEARCH_FETCH_CASE, prompts_mod._PRIOR_SEARCH_RECALL_CASE,
    )
    assert flagged == f"{expected}\n\n{SUPPLEMENTARY_RULE}"
    assert prompts_mod._PRIOR_SEARCH_FETCH_CASE not in flagged
    for needle in ("`supplements`", "`completion_points`", "<open_points>", "ما غيّرته المعلومة الجديدة",
                   "`already_covered`", "at most 2", "`recall_refs`", "<cited_refs>", "at most 10"):
        assert needle in SUPPLEMENTARY_RULE


def test_complete_search_prompt_points_prior_citations_at_recall() -> None:
    """The complete_search section words the same case; a flagged decider reads it
    as «recall it», never «fetch it» (D24)."""
    base = prompts_mod.decider_system_prompt(True)
    assert base.count(prompts_mod._PRIOR_SEARCH_FETCH_CASE) == 1
    flagged = with_supplementary(base)
    assert prompts_mod._PRIOR_SEARCH_FETCH_CASE not in flagged
    assert flagged.count(prompts_mod._PRIOR_SEARCH_RECALL_CASE) == 1


def _chained_priors(deps):
    deps.prior_searches[1].supplements = ["WI-1"]
    return deps


def test_flag_off_rendering_ignores_points_and_chain(monkeypatch) -> None:
    monkeypatch.setattr(prompts_mod, "today_line", lambda: FIXED_TODAY)
    plain = build_decider_instructions(identity_deps())
    loaded = _chained_priors(_on_deps())
    assert build_decider_instructions(loaded) == plain
    assert prompts_mod.render_responder_context(loaded) == prompts_mod.render_responder_context(identity_deps())


def test_flag_on_rendering(monkeypatch) -> None:
    monkeypatch.setattr(prompts_mod, "today_line", lambda: FIXED_TODAY)
    text = build_decider_instructions(_chained_priors(_on_deps()), supplementary=True)
    assert '<prior_search wi="WI-1" confidence="high">' in text
    assert '<prior_search wi="WI-3" confidence="medium" supplements="WI-1">' in text
    assert "<open_points>" in text
    assert text.index("</prior_searches>") < text.index("<open_points>") < text.index("<attached_items>")
    # No points loaded → no block.
    bare = build_decider_instructions(_on_deps(open_points=[], open_point_ids=set()), supplementary=True)
    assert "<open_points>" not in bare


# --------------------------------------------------------------------------- the decider, end to end


def _model(decision: dict, seen: dict) -> FunctionModel:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen["instructions"] = info.instructions or ""
        seen["tools"] = {t.name: t.parameters_json_schema for t in info.output_tools}
        tool = next(t for t in info.output_tools if "PlannerDecision" in t.name or t.name == "final_result")
        return ModelResponse(parts=[ToolCallPart(tool_name=tool.name, args=decision)])

    return FunctionModel(fn)


async def _turn(monkeypatch, deps, decision: dict) -> tuple:
    seen: dict = {}
    monkeypatch.setattr(prompts_mod, "today_line", lambda: FIXED_TODAY)
    monkeypatch.setattr(agent_mod, "get_agent_model", lambda *_a, **_k: _model(decision, seen))
    captured: dict = {}

    async def retrieval(query, config, d):
        captured["decision"] = d._decision
        raise RuntimeError("stop after phase 1")

    result = await runner_mod.handle_planner_turn("سؤال جديد", deps, run_retrieval=retrieval)
    return result, seen, captured


@pytest.mark.asyncio
async def test_flagged_turn_reads_the_section_and_settles(monkeypatch) -> None:
    deps = _chained_priors(_on_deps())
    result, seen, captured = await _turn(monkeypatch, deps, {
        "mode": "reg_compliance_led", "rationale": "ر",
        "supplements": ["WI-3", "WI-9"], "completion_points": ["T2", "T9"],
    })
    assert SUPPLEMENTARY_RULE in seen["instructions"]
    assert "<open_points>" in seen["instructions"]
    assert 'supplements="WI-1"' in seen["instructions"]
    schema = next(iter(seen["tools"].values()))
    assert {"supplements", "completion_points"} <= set(schema["properties"])
    decision = captured["decision"]
    assert isinstance(decision, SupplementaryPlannerDecision)
    assert (decision.supplements, decision.completion_points, decision.supplement_item_ids) == (
        ["WI-3"], ["T2"], [UUID_3],
    )
    assert result.decision is decision


@pytest.mark.asyncio
async def test_flagged_one_planner_with_offer(monkeypatch) -> None:
    deps = _on_deps(one_planner=True, extended_offer=SimpleNamespace(available=True, instructions="عرض"))
    _result, seen, captured = await _turn(monkeypatch, deps, {
        "mode": "full", "rationale": "ر", "supplements": ["WI-1"], "completion_points": ["R3"],
    })
    assert set(seen["tools"]) == {"final_result_PlannerDecision", "final_result_ExtendedSearchPlan"}
    assert "supplements" in seen["tools"]["final_result_PlannerDecision"]["properties"]
    assert captured["decision"].supplement_item_ids == [UUID_1]


@pytest.mark.asyncio
async def test_unflagged_turn_has_no_fields(monkeypatch) -> None:
    deps = identity_deps()
    _result, seen, captured = await _turn(monkeypatch, deps, {"mode": "full", "rationale": "ر"})
    assert SUPPLEMENTARY_RULE not in seen["instructions"]
    assert "supplements" not in next(iter(seen["tools"].values()))["properties"]
    assert type(captured["decision"]) is PlannerDecision


@pytest.mark.asyncio
async def test_resume_decision_is_settled_too(monkeypatch) -> None:
    deps = _on_deps()
    captured: dict = {}

    async def retrieval(query, config, d):
        captured["decision"] = d._decision
        raise RuntimeError("stop")

    decision = _decision(supplements=["WI-1", "WI-2"], completion_points=["T1", "X"])
    await runner_mod.handle_planner_turn("رد", deps, decision=decision, run_retrieval=retrieval)
    assert captured["decision"].supplements == ["WI-1"]
    assert captured["decision"].completion_points == ["T1"]
    assert captured["decision"].supplement_item_ids == [UUID_1]


def test_salvager_builds_the_flagged_class() -> None:
    coerce = agent_mod._one_planner_salvager(False, SupplementaryPlannerDecision)
    out = coerce('{"mode": "full", "rationale": "ر", "supplements": ["WI-1"]}')
    assert isinstance(out, SupplementaryPlannerDecision) and out.supplements == ["WI-1"]
    plain = agent_mod._one_planner_salvager(False)
    assert type(plain('{"mode": "full", "rationale": "ر"}')) is PlannerDecision
