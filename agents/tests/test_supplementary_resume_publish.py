"""«البحث التكميلي» at the orchestrator: the resumed decider and the publish
(supplementary_search.md §3 step 8, §10; build contract §E).

- A paused deep search resumed by a flagged user gets the supplementary decider in
  each of its three branches (one planner, Completion Search, plain), so the
  resumed turn can name the reports it completes exactly as a fresh turn can; the
  decision it returns is what the search runs on. Flag off → today's calls,
  argument for argument.
- ``_run_deep_search`` hands the completion's record (set by ``run_retrieval``) to
  the publisher, which writes ``metadata.supplements`` / ``metadata.supplement``;
  an ordinary turn passes nothing and the metadata has neither key.

Sync tests with ``asyncio.run`` (CI has no pytest-asyncio). Synthetic data only.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import DeferredToolRequests
from pydantic_ai.messages import ToolCallPart

import agents.deep_search_v4.planner.agent as planner_agent
import agents.orchestrator as orch
from agents.agent_search import publisher
from agents.agent_search.models import SearchPublishOutput
from agents.models import MajorAgentInput

USER = "user-A"
CONVO = "conv-A"


def _collect(agen) -> list[dict]:
    async def _run() -> list[dict]:
        return [ev async for ev in agen]

    return asyncio.run(_run())


async def _none(*_a: Any, **_k: Any) -> None:
    return None


def _flags(monkeypatch, *, supplementary: bool, one_planner: bool, completion_search: bool) -> None:
    monkeypatch.setattr(
        "agents.utils.supplementary_flags.supplementary_enabled", lambda _u: supplementary,
    )
    monkeypatch.setattr("agents.utils.one_planner_flags.one_planner_enabled", lambda _u: one_planner)
    monkeypatch.setattr(
        "agents.utils.citation_pin_flags.completion_search_enabled", lambda _u: completion_search,
    )


# --------------------------------------------------------------------------- #
# The resumed decider
# --------------------------------------------------------------------------- #


class _PlannerResult:
    def __init__(self, output: Any) -> None:
        self.output = output

    def all_messages_json(self) -> bytes:
        return b"[]"

    def all_messages(self) -> list:
        return []


def _resume_env(monkeypatch) -> dict:
    state: dict = {"open_points": 0}

    def _open_points(_sb: Any, deps: Any, _prior: Any) -> None:
        state["open_points"] += 1

    monkeypatch.setattr(orch, "_load_attached_items", lambda *_a, **_k: [])
    monkeypatch.setattr(orch, "_load_reply_attachment_ids", lambda *_a: [])
    monkeypatch.setattr(orch, "_load_recent_messages", lambda *_a, **_k: [])
    monkeypatch.setattr(orch, "_load_compaction_summary", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_load_conversation_memory", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_load_prior_search_summaries", lambda *_a, **_k: [])
    monkeypatch.setattr(orch, "_load_planner_open_points", _open_points)
    monkeypatch.setattr(orch, "_settle_memory_writer", _none)
    monkeypatch.setattr(orch, "_check_deep_search_gate", _none)
    monkeypatch.setattr(orch, "analyzer_enabled", lambda _u: False)
    monkeypatch.setattr(orch, "_one_planner_on", lambda _u: False)
    monkeypatch.setattr(orch, "_feed_resume_decider", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "_resolve_pause_loud", lambda *_a, **_k: None)
    monkeypatch.setattr(orch, "resolve_pause", lambda *_a, **_k: True)
    monkeypatch.setattr(orch, "_record_deferred", lambda **_kw: ("سؤال آخر", "run-2"))
    monkeypatch.setattr(
        "backend.app.services.masking_service.persist_new_mappings", lambda *_a, **_k: 0,
    )
    return state


def _decider_factory(output: Any, seen: dict):
    class _Decider:
        async def run(self, *_a: Any, deps: Any = None, **_k: Any) -> Any:
            seen["deps"] = deps
            return _PlannerResult(output)

    def factory(*args: Any, **kwargs: Any) -> Any:
        seen["args"], seen["kwargs"] = args, kwargs
        return _Decider()

    return factory


def _resume() -> list[dict]:
    pending = {
        "run_id": "run-1", "agent_family": "deep_search", "task_label": "بحث",
        "message_history": b"[]", "deferred_payload": {"tool_call_id": "tc-1"},
    }
    return _collect(orch._resume_major_agent_inner(
        pending=pending, user_reply="نعم", supabase=object(), user_id=USER,
        conversation_id=CONVO, case_id=None, user_message_id="um1", assistant_message_id="am1",
    ))


def _again() -> DeferredToolRequests:
    return DeferredToolRequests(calls=[ToolCallPart(
        tool_name="ask_user", args={"question": "؟"}, tool_call_id="tc-2",
    )])


# What master passes in each branch (the flag off).
_BRANCHES = {
    "one_planner": (dict(one_planner=True, completion_search=False),
                    {"completion_search": False, "one_planner": True, "extended": None}),
    "completion_search": (dict(one_planner=False, completion_search=True), {"completion_search": True}),
    "plain": (dict(one_planner=False, completion_search=False), {}),
}


@pytest.mark.parametrize("branch", sorted(_BRANCHES))
def test_a_flagged_resume_gets_the_supplementary_decider(monkeypatch, branch):
    flags, todays_kwargs = _BRANCHES[branch]
    _flags(monkeypatch, supplementary=True, **flags)
    state = _resume_env(monkeypatch)
    seen: dict = {}
    monkeypatch.setattr(planner_agent, "create_planner_decider", _decider_factory(_again(), seen))

    events = _resume()

    assert seen["args"] == ()
    assert seen["kwargs"] == {**todays_kwargs, "supplementary": True}
    assert seen["deps"].supplementary_on is True
    assert state["open_points"] == 1
    assert any(e.get("type") == "agent_question" for e in events)


@pytest.mark.parametrize("branch", sorted(_BRANCHES))
def test_flag_off_resume_is_todays_call(monkeypatch, branch):
    flags, todays_kwargs = _BRANCHES[branch]
    _flags(monkeypatch, supplementary=False, **flags)
    state = _resume_env(monkeypatch)
    seen: dict = {}
    monkeypatch.setattr(planner_agent, "create_planner_decider", _decider_factory(_again(), seen))

    _resume()

    assert seen["kwargs"] == todays_kwargs
    assert seen["deps"].supplementary_on is False
    assert state["open_points"] == 0


def test_the_resumed_decision_is_what_the_search_runs_on(monkeypatch):
    from agents.deep_search_v4.planner.models import SupplementaryPlannerDecision

    _flags(monkeypatch, supplementary=True, one_planner=False, completion_search=False)
    _resume_env(monkeypatch)
    decision = SupplementaryPlannerDecision(
        mode="reg_compliance_led", rationale="r", supplements=["WI-1"], completion_points=["T1"],
    )
    seen: dict = {}
    monkeypatch.setattr(planner_agent, "create_planner_decider", _decider_factory(decision, seen))

    async def _no_pins(*_a: Any, **_k: Any) -> tuple[list, list]:
        return [], []

    async def _search(_major_input: Any, *_a: Any, **kw: Any) -> Any:
        seen["search_decision"] = kw.get("decision")
        raise RuntimeError("stop after capture")

    monkeypatch.setattr(orch, "_completion_pins_after_resume", _no_pins)
    monkeypatch.setattr(orch, "_run_deep_search", _search)
    monkeypatch.setattr(orch, "_is_search_newcomer", lambda *_a: False, raising=False)
    monkeypatch.setattr("agents.utils.search_first.is_search_newcomer", lambda *_a: False)

    _resume()

    # _run_deep_search settles it (settle_supplements) on its fresh deps.
    assert seen["search_decision"] is decision


# --------------------------------------------------------------------------- #
# The publish
# --------------------------------------------------------------------------- #


RECORD = {
    "supplements": ["wi-1"],
    "supplement": {
        "chain": ["WI-1"], "chain_item_ids": ["wi-1"], "graded": {"g1": 1, "g2": 0, "g3": 1},
        "carried": [{"ref_id": "reg:c", "origin_item_id": "wi-1", "origin_sub_query_index": 0}],
        "injected": ["reg:c"], "points": ["T1"], "prompt_version": "completion-v1",
    },
}


@pytest.fixture
def ds_turn(monkeypatch):
    """``_run_deep_search`` with the planner turn and the publish replaced."""
    import agents.agent_search as agent_search
    import agents.deep_search_v4.planner as planner_pkg

    seen: dict[str, Any] = {"record": None}

    def fake_deps(**_kw: Any) -> Any:
        return SimpleNamespace(
            _turn_pins={}, _events=[], after_handback=False, recent_messages=[],
            extended_offer=None, one_planner=False,
        )

    async def fake_turn(_query: str, deps: Any, decision: Any = None, pinned: Any = None, **_k: Any) -> Any:
        if seen["record"] is not None:
            deps._supplement = seen["record"]
        agg_output = SimpleNamespace(
            gaps=[], confidence="high", log_id="log-1", artifact=None,
            synthesis_md="## الخلاصة\n\nنص [1]", references=[], model_used=None,
        )
        return SimpleNamespace(
            kind="completed", agg_output=agg_output, retrieval_query="سؤال", assessment=None,
            response=SimpleNamespace(build_artifact=True, chat_summary_md="ملخص", next_steps=[]),
        )

    async def fake_publish(publish_input: Any, _deps: Any) -> SearchPublishOutput:
        seen["input"] = publish_input
        seen["metadata"] = publisher._build_metadata(publish_input)
        return SearchPublishOutput(item_id="wi-2", sse_events=[])

    monkeypatch.setattr(planner_pkg, "build_planner_deps", fake_deps)
    monkeypatch.setattr(planner_pkg, "handle_planner_turn", fake_turn)
    monkeypatch.setattr(agent_search, "publish_search_result", fake_publish)
    monkeypatch.setattr("backend.app.services.preferences_service.get_detail_level", lambda *_a: "medium")
    monkeypatch.setattr("backend.app.services.masking_service.persist_new_mappings", lambda *_a, **_k: 0)
    monkeypatch.setattr(orch, "_load_prior_search_summaries", lambda *_a, **_k: [])
    monkeypatch.setattr(orch, "_one_planner_on", lambda _u: False)
    return seen


def _run_ds() -> Any:
    major_input = MajorAgentInput(
        describe_query="سؤال", task_label="عنوان", attached_items=[], recent_messages=[],
        user_id=USER, conversation_id=CONVO,
    )
    return asyncio.run(orch._run_deep_search(major_input, object(), assistant_message_id="am1"))


def test_a_completion_publishes_its_record(ds_turn):
    ds_turn["record"] = RECORD
    out = _run_ds()

    assert out.kind == "completed" and out.result.output_item_id == "wi-2"
    assert ds_turn["input"].supplements == ["wi-1"]
    assert ds_turn["input"].supplement == RECORD["supplement"]
    meta = ds_turn["metadata"]
    assert meta["supplements"] == ["wi-1"]
    assert meta["supplement"] == RECORD["supplement"]
    assert meta["subtype"] == "legal_synthesis" and meta["gaps"] == []


def test_an_ordinary_turn_publishes_no_supplement_keys(ds_turn):
    out = _run_ds()

    assert out.kind == "completed"
    assert ds_turn["input"].supplements == [] and ds_turn["input"].supplement is None
    meta = ds_turn["metadata"]
    assert "supplements" not in meta and "supplement" not in meta
    assert set(meta) == {"subtype", "confidence", "detail_level", "ura_log_id", "gaps"}


def test_build_metadata_without_supplements_keeps_todays_keys():
    """The publisher reads the new fields with getattr: older inputs still work."""
    bare = SimpleNamespace(
        agg_output=SimpleNamespace(gaps=[], confidence="medium", log_id="l", artifact=None),
        detail_level="medium",
    )
    assert set(publisher._build_metadata(bare)) == {
        "subtype", "confidence", "detail_level", "ura_log_id", "gaps",
    }
