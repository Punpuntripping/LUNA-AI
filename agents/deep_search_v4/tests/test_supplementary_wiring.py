"""«البحث التكميلي» wired into the live deep search (supplementary_search.md §3,
build contract §E).

One mocked turn runs through the real ``run_retrieval`` → ``run_full_loop``: the
reg and case expander NODES run for real (two rounds each, the model replaced),
the real aggregator runner runs on a ``FunctionModel``, and the report metadata is
built by the real publisher. Only the edges are stubbed: the sector picker, the
searches and rerankers (the URA is handed in), enrichment, the Article 40 fetch.

Pinned here:

- flag on + the planner named a report → the bundle is built; each expander gets
  its OWN body in round 1 and round 2; the carried sources sit at the end of their
  tier, after the Article 40 pin, and a fresh copy wins; the aggregator gets
  ``prior_reports`` and the focus, escaped exactly once, under the completion
  prompt; ``prior_coverage`` carries the completion header; the aggregator span
  records the prompt version; the metadata holds ids and counts only;
- flag on + no report named, flag off, a bundle that comes back ``None`` or raises
  → the same turn, byte for byte (expander messages, picker and context blocks,
  aggregator prompt, message and input, URA order, references, metadata), and the
  turn completes.

The capture below runs unchanged on a master checkout: that is how flag off was
compared with master (build_E.md). Sync tests with ``asyncio.run`` (CI has no
pytest-asyncio). No network, no DB write, synthetic text only.
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
import re
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agents.agent_search import publisher
from agents.agent_search.models import SearchPublishInput
from agents.deep_search_v4 import orchestrator as orch
from agents.deep_search_v4.aggregator import runner as agg_runner
from agents.deep_search_v4.aggregator.models import AggregatorLLMOutput
from agents.deep_search_v4.aggregator.prompts import get_aggregator_prompt
from agents.deep_search_v4.case_search import loop as case_loop
from agents.deep_search_v4.case_search.models import (
    CaseSearchResult,
    ExpanderOutputV2,
    TypedQuery,
)
from agents.deep_search_v4.planner.apply import build_retrieval_config
from agents.deep_search_v4.planner.deps import PlannerDeps
from agents.deep_search_v4.planner.models import PlannerDecision
from agents.deep_search_v4.reg_compliance_search import loop as reg_loop
from agents.deep_search_v4.reg_compliance_search.models import ExpanderOutput, WeakAxis
from agents.deep_search_v4.ura.schema import (
    ArticleURAResult,
    CaseURAResult,
    RegURAResult,
    UnifiedRetrievalArtifact,
)

USER = "11111111-1111-1111-1111-111111111111"
CONVO = "22222222-2222-2222-2222-222222222222"
QUERY = "سؤال تجريبي عن العقد"
BRIEF = "موجز تجريبي"
HANDOFF = {"restatement": "إعادة صياغة تجريبية", "missing": ["نقطة ناقصة تجريبية"]}
SYNTHESIS = "## الخلاصة\n\nنص تجريبي [1]"
# Stored text with characters a prompt block must escape, once.
FOCUS_MISSING = "شرط <أ> & شرط ب"
REPORT_BODY = "الخلاصة الأولى [1] وفق شرط <ب> & غيره."


# ---------------------------------------------------------------------------
# The mocked turn
# ---------------------------------------------------------------------------


class _Ctx:
    def __init__(self, state: Any, deps: Any) -> None:
        self.state = state
        self.deps = deps


class _Span:
    def __init__(self, attrs: dict) -> None:
        self.attrs = attrs

    def set(self, **kw: Any) -> None:
        self.attrs.update(kw)

    def set_outcome(self, *_a: Any, **_k: Any) -> None:
        pass


def _expander_agent(output: Any) -> Any:
    result = MagicMock()
    result.output = output
    result.usage = MagicMock(return_value=MagicMock(
        requests=1, input_tokens=1, output_tokens=1, total_tokens=2, details=None,
    ))
    result.all_messages_json = MagicMock(return_value=b"[]")
    agent = MagicMock()
    agent.run = AsyncMock(return_value=result)
    return agent


def _fresh_ura() -> UnifiedRetrievalArtifact:
    """What this turn's own search found: ``reg:b`` is also one of the sources
    the earlier search kept and its report never cited."""
    return UnifiedRetrievalArtifact(
        log_id="log-test",
        original_query=QUERY,
        produced_by={"reg_search": True, "compliance_search": False, "case_search": True},
        sub_queries=[
            {"index": 0, "domain": "regulations", "query": "استعلام أنظمة", "rationale": ""},
            {"index": 1, "domain": "cases", "query": "استعلام أحكام", "rationale": ""},
        ],
        high_results=[RegURAResult(
            ref_id="reg:fresh", source_type="chunk", relevance="high",
            appears_in_sub_queries=[0], reg_title="نظام حديث", chunk_content="نص حديث",
        )],
        medium_results=[
            RegURAResult(
                ref_id="reg:b", source_type="chunk", relevance="medium",
                appears_in_sub_queries=[0], reg_title="نظام تجريبي",
                chunk_content="نص حديث للمادة ب",
            ),
            CaseURAResult(
                ref_id="case:CR-F", source_type="case", relevance="medium",
                appears_in_sub_queries=[1], case_content="ملخص حكم حديث", court="محكمة تجريبية",
            ),
        ],
    )


async def _pin_article_40(_supabase: Any, ura: Any) -> bool:
    ura.medium_results.append(ArticleURAResult(
        ref_id="article:a40", relevance="medium", article_id="a40", content="نص مادة مثبتة",
    ))
    return True


async def _noop(*_a: Any, **_k: Any) -> None:
    return None


async def _embed(_q: str) -> list[float]:  # pragma: no cover - never invoked
    return []


def _install(mp: Any) -> dict:
    """Stub the edges of one turn; returns the capture dict the stubs fill."""
    cap: dict[str, Any] = {"spans": {}, "agg_instructions": [], "agg_messages": []}

    mp.setattr("agents.utils.today.riyadh_today", lambda: date(2026, 1, 1))
    mp.setattr(orch, "delivery_enabled", lambda _u: False)
    mp.setattr(orch, "file_refs_enabled", lambda _u: False)

    @contextlib.contextmanager
    def _track(stage: str, **identity: Any):
        attrs = dict(identity)
        cap["spans"].setdefault(stage, []).append(attrs)
        yield _Span(attrs)

    mp.setattr(orch, "track_stage", _track)

    async def _picker(**kw: Any) -> None:
        cap["picker_blocks"] = [[b.label, b.body] for b in kw.get("context_blocks") or []]
        return None

    async def _threads(*_a: Any, **_k: Any) -> list:
        return []

    mp.setattr(orch, "run_sector_picker", _picker)
    mp.setattr(orch, "load_file_threads", _threads)

    # reg: the real ExpanderNode, round 1, then a weak-axes round 2.
    reg_agent = _expander_agent(ExpanderOutput(queries=["استعلام"], rationales=["سبب"]))
    mp.setattr(reg_loop, "create_expander_agent", lambda *_a, **_k: reg_agent)

    async def _reg_graph(_node: Any, *, state: Any, deps: Any) -> None:
        await asyncio.sleep(0)  # the sector picker task runs first
        deps._log_id = ""
        await reg_loop.ExpanderNode().run(_Ctx(state, deps))
        state.weak_axes = [WeakAxis(reason="محور ضعيف تجريبي", suggested_query="استعلام بديل")]
        await reg_loop.ExpanderNode().run(_Ctx(state, deps))
        cap["reg"] = [c.args[0] for c in reg_agent.run.call_args_list]

    mp.setattr(orch, "reg_compliance_graph", SimpleNamespace(run=_reg_graph))
    mp.setattr(orch, "create_run_dir", lambda *_a, **_k: None)
    mp.setattr(orch, "save_run_overview_md", lambda *_a, **_k: None)
    mp.setattr(orch, "save_run_json", lambda *_a, **_k: None)

    # case: the real run_case_search, its sectioned graph running the real
    # SectionedExpanderNode twice.
    case_agent = _expander_agent(ExpanderOutputV2(
        queries=[TypedQuery(text="استعلام", channel="principle", rationale="سبب")],
    ))
    mp.setattr(case_loop, "create_expander_agent", lambda *_a, **_k: case_agent)

    async def _case_graph(_node: Any, *, state: Any, deps: Any) -> Any:
        deps._log_id = ""
        for _ in range(2):
            await case_loop.SectionedExpanderNode().run(_Ctx(state, deps))
        cap["case"] = [c.args[0] for c in case_agent.run.call_args_list]
        return SimpleNamespace(output=CaseSearchResult(
            reranker_results=[], queries_used=list(state.all_queries_used),
            rounds_used=state.round_count, expander_prompt_key=state.expander_prompt_key,
        ))

    mp.setattr(case_loop, "case_search_sectioned_graph", SimpleNamespace(run=_case_graph))
    mp.setattr(case_loop, "save_run_overview_md", lambda *_a, **_k: None)
    mp.setattr(case_loop, "save_run_json", lambda *_a, **_k: None)
    mp.setattr("agents.deep_search_v4.case_search.logger.create_run_dir", lambda *_a, **_k: None)
    mp.setattr(orch, "case_to_rqr", lambda _r: [])

    # The URA this turn's search found; enrichment off; the Article 40 pin on.
    mp.setattr(orch, "build_ura_from_phases", lambda **_kw: _fresh_ura())
    mp.setattr(orch, "enrich_ura", _noop)
    mp.setattr(orch, "_principles_enabled", lambda: True)
    mp.setattr(orch, "pin_article_40", _pin_article_40)

    # The aggregator: the real runner, the model a FunctionModel.
    def _model(messages: list, info: AgentInfo) -> ModelResponse:
        request = messages[-1]
        cap["agg_instructions"].append((request.instructions or "").strip())
        cap["agg_messages"].append("".join(
            p.content for p in request.parts
            if isinstance(p, UserPromptPart) and isinstance(p.content, str)
        ))
        out = AggregatorLLMOutput(synthesis_md=SYNTHESIS, used_refs=[1], gaps=[], confidence="high")
        return ModelResponse(parts=[ToolCallPart(tool_name=info.output_tools[0].name, args=out.model_dump())])

    def _make(prompt_key: str = "prompt_1", model_name: Any = None, *, file_refs: bool = False) -> Agent:
        return Agent(
            FunctionModel(_model), output_type=AggregatorLLMOutput,
            instructions=get_aggregator_prompt(prompt_key, file_refs=file_refs),
        )

    mp.setattr(agg_runner, "create_aggregator_agent", _make)
    mp.setattr(agg_runner, "create_dcr_agents", lambda model_name=None, *, file_refs=False: tuple(
        _make(k, file_refs=file_refs) for k in ("prompt_3_draft", "prompt_3_critique", "prompt_3_rewrite")
    ))
    return cap


def _deps(decision: Any, *, supabase: Any = None) -> PlannerDeps:
    return PlannerDeps(
        supabase=supabase if supabase is not None else object(),  # type: ignore[arg-type]
        embedding_fn=_embed,
        user_id=USER,
        conversation_id=CONVO,
        case_brief="ملخص القضية التجريبي",
        analyzer_handoff=dict(HANDOFF),
        _decision=decision,
    )


def plain_decision() -> PlannerDecision:
    return PlannerDecision(mode="full", rationale="r", planner_brief=BRIEF)


def run_turn(mp: Any, deps: PlannerDeps) -> dict:
    """Run the mocked turn on ``deps``; everything the turn sent and stored."""
    cap = _install(mp)
    decision = deps._decision
    agg_output = asyncio.run(orch.run_retrieval(QUERY, build_retrieval_config(decision), deps))
    agg_input = deps._aggregator_input
    ura = deps._ura
    metadata = publisher._build_metadata(SearchPublishInput(
        user_id=USER, conversation_id=CONVO, agg_output=agg_output, original_query=QUERY,
        detail_level="medium", ura=ura,
        # What _run_deep_search hands the publisher (agents/orchestrator.py).
        **(getattr(deps, "_supplement", None) or {}),
    ))
    return {
        "reg": cap.get("reg"),
        "case": cap.get("case"),
        "picker_blocks": cap.get("picker_blocks"),
        "context_blocks": [[b.label, b.body] for b in agg_input.context_blocks],
        "agg_instructions": cap["agg_instructions"],
        "agg_messages": cap["agg_messages"],
        "prior_reports": [r.model_dump() for r in getattr(agg_input, "prior_reports", None) or []],
        "completion_focus_md": getattr(agg_input, "completion_focus_md", None),
        "ura_high": [[r.ref_id, list(r.appears_in_sub_queries)] for r in ura.high_results],
        "ura_medium": [[r.ref_id, list(r.appears_in_sub_queries)] for r in ura.medium_results],
        "references": [[r.n, r.ref_id] for r in agg_output.references],
        "synthesis": agg_output.synthesis_md,
        "agg_span": cap["spans"]["deep_search.aggregator"][0],
        "metadata": json.loads(json.dumps(metadata, ensure_ascii=False, default=str)),
    }


def capture_ordinary_turn() -> dict:
    """The ordinary (flag-off) turn — also run on a master checkout."""
    with pytest.MonkeyPatch.context() as mp:
        return run_turn(mp, _deps(plain_decision()))


# ---------------------------------------------------------------------------
# Flag on — a completion
# ---------------------------------------------------------------------------


def _flag(mp: Any, on: bool) -> None:
    mp.setattr("agents.utils.supplementary_flags.supplementary_enabled", lambda _u: on)


def _world() -> Any:
    """WI-1 of this conversation: three earlier sub-queries — reg 0 kept a, b, c
    and the report cites only a (G3: b and c are carried); case 1 kept two
    rulings, none cited (G1); reg 2 kept one (G1)."""
    from agents.deep_search_v4.supplementary.tests._supp_fixtures import (
        case,
        db,
        ref,
        reg,
        report,
        run,
        ura_row,
    )

    wi1 = report("wi1", 1, minute=1, content=REPORT_BODY, user_id=USER, conversation_id=CONVO)
    u1 = ura_row(
        "wi1", "u1", user_id=USER, conversation_id=CONVO,
        sub_queries=[(0, "regulations", "سؤال أنظمة سابق"), (1, "cases", "سؤال أحكام سابق"),
                     (2, "regulations", "سؤال أنظمة ثالث")],
        high=[reg("a", "high", [0])],
        medium=[reg("b", sq=[0]), reg("c", sq=[0]), case("CR-1", sq=[1]), case("CR-2", sq=[1]),
                reg("d", sq=[2])],
    )
    runs = [run("u1", 0, ["a", "b", "c"]), run("u1", 1, ["CR-1", "CR-2"], family="case_search"),
            run("u1", 2, ["d"])]
    return db([wi1], [u1], runs, [ref("wi1", 1, "reg:a")])


def _open_points() -> list:
    from agents.deep_search_v4.supplementary.open_points import OpenPoint

    return [OpenPoint(id="T1", kind="thread", title="خيط تجريبي", missing=FOCUS_MISSING,
                      search_hint="وجهة تجريبية")]


def supplementary_decision(*, supplements: list[str], points: list[str]) -> Any:
    """A flagged user's decision, settled as the runner settles it."""
    from agents.deep_search_v4.planner.models import SupplementaryPlannerDecision

    decision = SupplementaryPlannerDecision(
        mode="full", rationale="r", planner_brief=BRIEF,
        supplements=list(supplements), completion_points=list(points),
    )
    decision.supplement_item_ids = ["wi1" for _ in supplements]
    return decision


def _flagged_deps(decision: Any, *, supabase: Any = None) -> PlannerDeps:
    deps = _deps(decision, supabase=supabase if supabase is not None else _world())
    deps.supplementary_on = True
    deps.open_points = _open_points()
    deps.open_point_ids = {"T1"}
    return deps


@pytest.fixture
def spy_bundle(monkeypatch):
    """The real ``build_bundle``, recorded."""
    import agents.deep_search_v4.supplementary as supp

    real = supp.build_bundle
    calls: list[dict] = []

    def spy(*a: Any, **kw: Any) -> Any:
        bundle = real(*a, **kw)
        calls.append({"kwargs": kw, "bundle": bundle})
        return bundle

    monkeypatch.setattr(supp, "build_bundle", spy)
    return calls


@pytest.fixture
def completion_turn(monkeypatch, spy_bundle):
    _flag(monkeypatch, True)
    deps = _flagged_deps(supplementary_decision(supplements=["WI-1"], points=["T1"]))
    out = run_turn(monkeypatch, deps)
    assert len(spy_bundle) == 1
    return out, spy_bundle[0]["bundle"], deps


def test_the_bundle_is_built_from_the_decision(completion_turn, spy_bundle):
    from agents.deep_search_v4.supplementary import render_focus

    _out, bundle, deps = completion_turn
    kw = spy_bundle[0]["kwargs"]
    assert kw["user_id"] == USER and kw["conversation_id"] == CONVO
    assert kw["picked_item_ids"] == ["wi1"]
    assert kw["focus_md"] == render_focus(deps.open_points, ["T1"])
    assert [r.alias for r in bundle.picked] == ["WI-1"]
    assert [c.ref_id for c in bundle.carried] == ["reg:b", "reg:c"]


def test_each_expander_gets_its_own_body_in_both_rounds(completion_turn):
    from agents.deep_search_v4.case_search.prompts import COMPLETION_RULES as CASE_RULES
    from agents.deep_search_v4.reg_compliance_search.prompts import COMPLETION_RULES as REG_RULES

    out, bundle, _deps = completion_turn
    assert bundle.expander_body_reg_md != bundle.expander_body_case_md
    reg_section = f"<completion>\n{REG_RULES}\n{bundle.expander_body_reg_md}\n</completion>"
    case_section = f"<completion>\n{CASE_RULES}\n{bundle.expander_body_case_md}\n</completion>"
    assert len(out["reg"]) == 2 and len(out["case"]) == 2
    assert "## Re-search instructions (round 2)" in out["reg"][1]
    for msg in out["reg"]:
        assert reg_section in msg
        assert "سؤال أنظمة سابق" in msg and "سؤال أحكام سابق" not in msg
    for msg in out["case"]:
        assert case_section in msg
        assert "سؤال أحكام سابق" in msg and "سؤال أنظمة سابق" not in msg


def test_the_focus_is_escaped_once_for_the_expanders(completion_turn):
    out, _bundle, _deps = completion_turn
    once = html.escape(FOCUS_MISSING, quote=False)
    for msg in out["reg"] + out["case"]:
        assert once in msg
        assert FOCUS_MISSING not in msg and "&amp;lt;" not in msg


def test_carried_sources_end_their_tier_and_fresh_wins(completion_turn):
    out, _bundle, deps = completion_turn
    assert out["ura_high"] == [["reg:fresh", [0]]]
    # Fresh first, then the Article 40 pin, then the carried source; reg:b was
    # found again, so the fresh copy stays and the carried one is not added.
    assert out["ura_medium"] == [
        ["reg:b", [0]], ["case:CR-F", [1]], ["article:a40", []], ["reg:c", []],
    ]
    b = next(r for r in deps._ura.medium_results if r.ref_id == "reg:b")
    assert b.chunk_content == "نص حديث للمادة ب"
    # A carried source is an ordinary reference: numbered last, its text shown.
    from agents.deep_search_v4.aggregator.preprocessor import preprocess_references

    refs, _ = preprocess_references(deps._aggregator_input)
    assert [r.n for r in refs][-1] == 5 and refs[-1].ref_id == "reg:c"
    assert "نص مادة تجريبية c" in out["agg_messages"][0]


def test_the_aggregator_reads_the_report_and_the_focus_once_escaped(completion_turn):
    from agents.deep_search_v4.supplementary import strip_refs

    out, bundle, _deps = completion_turn
    body = strip_refs(REPORT_BODY)
    assert out["prior_reports"] == [
        {"alias": "WI-1", "title": bundle.picked[0].title, "body_md": body, "cites": []},
    ]
    assert out["completion_focus_md"] == bundle.focus_md
    (msg,) = out["agg_messages"]
    assert html.escape(body, quote=False) in msg and "&amp;lt;" not in msg
    assert f"<completion_focus>\n{html.escape(bundle.focus_md.strip(), quote=False)}\n</completion_focus>" in msg
    assert msg.index("<prior_reports>") < msg.index("<completion_focus>") < msg.index("<context_blocks>")


def test_the_aggregator_runs_on_the_completion_prompt(completion_turn):
    from agents.deep_search_v4.aggregator.prompts import COMPLETION_PROMPT_VERSION

    out, _bundle, deps = completion_turn
    key = build_retrieval_config(deps._decision).aggregator_prompt_key
    assert out["agg_instructions"] == [get_aggregator_prompt(key, completion=True).strip()]
    span = out["agg_span"]
    assert span["completion.prompt_version"] == COMPLETION_PROMPT_VERSION
    assert span["completion.prior_reports"] == 1 and span["completion.carried"] == 1


def test_prior_coverage_carries_the_completion_header(completion_turn):
    from agents.utils.prior_coverage import render_prior_coverage

    out, _bundle, _deps = completion_turn
    blocks = dict((label, body) for label, body in out["context_blocks"])
    assert blocks["prior_coverage"] == render_prior_coverage(HANDOFF, completion=True)
    # The sector picker is not part of the completion: its copy stays ordinary.
    picker = dict((label, body) for label, body in out["picker_blocks"])
    assert picker["prior_coverage"] == render_prior_coverage(HANDOFF)


def test_the_metadata_records_ids_and_counts_only(completion_turn):
    from agents.deep_search_v4.aggregator.prompts import COMPLETION_PROMPT_VERSION

    out, bundle, _deps = completion_turn
    meta = out["metadata"]
    assert meta["supplements"] == ["wi1"]
    supplement = meta["supplement"]
    assert supplement == {
        **json.loads(json.dumps(bundle.metadata)),
        "injected": ["reg:c"],
        "points": ["T1"],
        "prompt_version": COMPLETION_PROMPT_VERSION,
    }
    assert [c["ref_id"] for c in supplement["carried"]] == ["reg:b", "reg:c"]
    # No text of any kind — no Arabic, encoded or real, anywhere in it.
    assert not re.search(r"[؀-ۿ]", json.dumps(supplement, ensure_ascii=False))
    assert meta["gaps"] == [] and meta["subtype"] == "legal_synthesis"


# ---------------------------------------------------------------------------
# Byte-identical: flag off, flag on without a report, a failed bundle
# ---------------------------------------------------------------------------


@pytest.fixture
def ordinary(monkeypatch):
    _flag(monkeypatch, False)
    return run_turn(monkeypatch, _deps(plain_decision()))


def test_an_ordinary_turn_is_todays_turn(ordinary):
    from agents.deep_search_v4.aggregator.prompts import AGGREGATOR_PROMPTS
    from agents.utils.prior_coverage import render_prior_coverage

    assert all("<completion>" not in m for m in ordinary["reg"] + ordinary["case"])
    (msg,) = ordinary["agg_messages"]
    assert "<prior_reports>" not in msg and "<completion_focus>" not in msg
    key = build_retrieval_config(plain_decision()).aggregator_prompt_key
    assert ordinary["agg_instructions"] == [AGGREGATOR_PROMPTS[key].strip()]
    assert dict(map(tuple, ordinary["context_blocks"]))["prior_coverage"] == render_prior_coverage(HANDOFF)
    assert ordinary["prior_reports"] == [] and ordinary["completion_focus_md"] is None
    assert not any(k.startswith("completion.") for k in ordinary["agg_span"])
    assert "supplements" not in ordinary["metadata"] and "supplement" not in ordinary["metadata"]
    assert ordinary["ura_medium"][-1] == ["article:a40", []]


def test_the_capture_is_deterministic(ordinary):
    assert capture_ordinary_turn() == ordinary


def test_flag_on_without_a_report_is_the_ordinary_turn(monkeypatch, ordinary, spy_bundle):
    _flag(monkeypatch, True)
    deps = _flagged_deps(supplementary_decision(supplements=[], points=[]))
    assert run_turn(monkeypatch, deps) == ordinary
    assert spy_bundle == []
    assert not hasattr(deps, "_supplement")


def test_flag_off_never_builds_even_with_ids_on_the_decision(monkeypatch, ordinary, spy_bundle):
    """settle_supplements clears the fields with the flag off; the wiring checks
    the flag again on its own."""
    _flag(monkeypatch, False)
    deps = _flagged_deps(supplementary_decision(supplements=["WI-1"], points=["T1"]))
    assert run_turn(monkeypatch, deps) == ordinary
    assert spy_bundle == []


def _failing(kind: str):
    def build(*_a: Any, **_k: Any) -> Any:
        if kind == "raise":
            raise RuntimeError("synthetic failure")
        return None

    return build


@pytest.mark.parametrize("kind", ["none", "raise"])
def test_a_failed_bundle_runs_the_ordinary_search(monkeypatch, caplog, ordinary, kind):
    import agents.deep_search_v4.supplementary as supp

    _flag(monkeypatch, True)
    monkeypatch.setattr(supp, "build_bundle", _failing(kind))
    events: list[tuple] = []
    monkeypatch.setattr(orch, "_logfire", SimpleNamespace(info=lambda *a, **k: events.append((a, k))))
    deps = _flagged_deps(supplementary_decision(supplements=["WI-1"], points=["T1"]))
    with caplog.at_level(logging.WARNING, logger=orch.logger.name):
        out = run_turn(monkeypatch, deps)
    assert out == ordinary
    assert out["synthesis"] == SYNTHESIS  # the turn completed
    assert not hasattr(deps, "_supplement")
    warnings = [r for r in caplog.records if "ordinary search" in r.getMessage()]
    assert len(warnings) == 1
    (fallback,) = [k for a, k in events if a == ("deep_search.supplementary",)]
    assert fallback["outcome"] == "fallback" and fallback["picked"] == 1
    assert fallback["error"] == ("RuntimeError" if kind == "raise" else None)


def test_a_bundle_that_finds_no_live_report_runs_the_ordinary_search(monkeypatch, ordinary, spy_bundle):
    """The real builder on a conversation without that report: ``None``."""
    from agents.deep_search_v4.supplementary.tests._supp_fixtures import db

    _flag(monkeypatch, True)
    deps = _flagged_deps(supplementary_decision(supplements=["WI-1"], points=["T1"]), supabase=db([]))
    assert run_turn(monkeypatch, deps) == ordinary
    assert [c["bundle"] for c in spy_bundle] == [None]


# ---------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------


def test_completion_kw_is_empty_on_an_ordinary_search():
    deps = orch.FullLoopDeps(supabase=object(), embedding_fn=_embed)  # type: ignore[arg-type]
    assert orch._completion_kw(deps, "reg") == {} and orch._completion_kw(deps, "case") == {}
    deps.completion = SimpleNamespace(expander_body_reg_md="<focus>\nس\n</focus>", expander_body_case_md=None)
    assert orch._completion_kw(deps, "reg") == {"completion_md": "<focus>\nس\n</focus>"}
    assert orch._completion_kw(deps, "case") == {}


def test_a_malformed_prior_report_costs_only_the_reports(caplog):
    from agents.deep_search_v4.aggregator.models import AggregatorInput

    agg_input = AggregatorInput.from_ura(_fresh_ura())
    with caplog.at_level(logging.WARNING, logger=orch.logger.name):
        orch._apply_completion(agg_input, SimpleNamespace(prior_reports=[{"alias": "WI-1"}], focus_md="س"))
    assert agg_input.prior_reports == [] and agg_input.completion_focus_md is None
    assert any("prior reports not passed" in r.getMessage() for r in caplog.records)


def test_no_report_body_means_no_completion_prompt_and_no_header_swap():
    bundle = SimpleNamespace(prior_reports=[], focus_md="س", metadata={}, picked=[])
    assert orch._completes_reports(bundle) is False
    record = orch._supplement_record(bundle, [], plain_decision())
    assert "prompt_version" not in record["supplement"]
    assert record == {"supplements": [], "supplement": {"injected": [], "points": []}}
