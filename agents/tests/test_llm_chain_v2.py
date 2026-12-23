"""Retry chain v2 (LLM_CHAIN_V2, 2026-12-19).

Owner rule (2026-12-18): a retry never changes model. It walks the SAME model
across providers, Wafer → Baseten → OpenRouter → Alibaba, and a reply cut off at
the token limit or empty moves on like an HTTP error. The rerankers keep their
own chain (D2). Plan: .claude/plans/llm_retry_same_model_next_provider.md.
"""
from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.exceptions import FallbackExceptionGroup, ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ThinkingPart, ToolCallPart
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from agents import model_registry
from agents.utils import agent_models, usage_sink
from agents.utils.agent_models import (
    AGENT_MODELS,
    MODEL_CHAINS,
    ModelPolicy,
    build_fallback_model,
    get_agent_model,
    get_agent_model_after,
    host_of_response,
    key_of_response,
    last_host,
    resolve_chain,
    resolve_chain_v2,
)
from pydantic_ai.exceptions import ModelAPIError

W41 = "wafer-deepseek-v4.1-flash-1017"
B41 = "baseten-deepseek-v4.1-flash-1017"
OR41 = "or-deepseek-v4.1-flash-1017"
ALI41 = "alibaba-deepseek-v4.1-flash-1017"
B0731 = "baseten-deepseek-v4-flash-0731"
OR0731 = "or-deepseek-v4-flash-0731"
ALI0731 = "deepseek-v4-flash"

WAFER_HEADED = (
    "router", "artifact_analyzer", "aggregator", "agent_writer", "extended_merger",
    "extended_merger_many", "search_assessor", "angle_mapper", "artifact_editor",
)
BASETEN_V41_HEADED = ("reg_compliance_expander", "case_search_expander", "extended_planner", "deep_planner")
RERANKERS = ("reg_compliance_reranker", "case_search_reranker")


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(model_registry, "get_api_key", lambda provider: "test-key")


@pytest.fixture
def v2(monkeypatch, keys):
    monkeypatch.setattr(agent_models, "chain_v2_enabled", lambda: True)


def _keys_of(model: FallbackModel) -> list[str]:
    return [
        model_registry.registry_key_for(cell.model_name, provider=_provider_of(cell)) or cell.model_name
        for cell in model.models
    ]


def _provider_of(cell: Any) -> str | None:
    url = str(getattr(cell, "base_url", "") or "")
    for fragment, host in agent_models._HOST_OF_URL:
        if fragment in url:
            return host
    return "openrouter" if "openrouter" in type(cell).__name__.lower() else None


# ── chains ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("slot", WAFER_HEADED)
def test_v41_slots_walk_v41_across_all_four_hosts(slot: str) -> None:
    assert resolve_chain_v2(AGENT_MODELS[slot]) == [W41, B41, OR41, ALI41]


@pytest.mark.parametrize("slot", BASETEN_V41_HEADED)
def test_baseten_headed_slots_keep_baseten_first(slot: str) -> None:
    """D6 (expanders/planners Wafer-first) is not confirmed: the head stays
    where the policy puts it, the rest follow in the owner's order."""
    assert resolve_chain_v2(AGENT_MODELS[slot]) == [B41, W41, OR41, ALI41]


def test_flash_slots_walk_0731_and_never_change_model() -> None:
    assert resolve_chain_v2(AGENT_MODELS["planner_decider"]) == [OR0731, ALI0731]


def test_no_slot_calls_the_0731_baseten_retired() -> None:
    """Baseten retires 0731 at 2026-12-24 01:00 UTC; the flash slots head on
    OpenRouter since 2026-12-23 (owner). Holds with the flag on and off."""
    flash = [s for s, p in AGENT_MODELS.items() if isinstance(p, ModelPolicy) and p.head == OR0731]
    assert {"responder", "attachment_segmenter", "convo_memory_writer", "sector_picker"} <= set(flash)
    for slot, policy in AGENT_MODELS.items():
        if isinstance(policy, ModelPolicy):
            assert B0731 not in resolve_chain_v2(policy) + resolve_chain(policy), slot


def test_openrouter_calls_are_never_billed_at_zero(monkeypatch) -> None:
    """The flash slots head on OpenRouter, so a missed price lookup would record
    every one of them at $0 and the quota would not count it. Loaded the way
    production loads it, from the model_pricing row migration 256 added."""
    from types import SimpleNamespace

    from shared.pricing import registry as pricing

    row = {"model_name": OR0731, "prompt_price_per_1m": "0.0600", "completion_price_per_1m": "0.1800",
           "cached_input_price_per_1m": "0.0150", "is_active": True}
    query = SimpleNamespace(execute=lambda: SimpleNamespace(data=[row]))
    query.select = query.eq = lambda *a, **k: query
    monkeypatch.setattr(pricing, "_CACHE", {})
    assert pricing.load_pricing(SimpleNamespace(table=lambda name: query)) == 1
    # The registry key (sector_picker, failed runs) and the name OpenRouter echoes.
    for name in (OR0731, "deepseek/deepseek-v4-flash-0731"):
        assert agent_models.cost_usd(name, 1_000_000, 1_000_000) == pytest.approx(0.24), name


@pytest.mark.parametrize("slot", RERANKERS)
def test_rerankers_keep_their_own_chain(slot: str) -> None:
    assert resolve_chain_v2(AGENT_MODELS[slot]) == resolve_chain(AGENT_MODELS[slot])


def test_every_chain_serves_one_model() -> None:
    for model, keys in MODEL_CHAINS.items():
        ids = {model_registry.get_model_config(k).model_id.rsplit("/", 1)[-1].lower() for k in keys}
        assert ids == {model}, (model, ids)


def test_every_v2_slot_chain_stays_on_its_head_model() -> None:
    for slot, policy in AGENT_MODELS.items():
        if not isinstance(policy, ModelPolicy):
            continue
        chain = resolve_chain_v2(policy)
        model = agent_models.chain_model_of(chain[0])
        if model is None:
            continue
        assert all(agent_models.chain_model_of(key) == model for key in chain), slot


def test_flag_off_builds_todays_chain(keys) -> None:
    model = build_fallback_model(AGENT_MODELS["aggregator"], slot="aggregator")
    assert len(model.models) == 4
    assert model._response_handlers == []
    assert all(cell.client.max_retries == 2 for cell in model.models)


def test_flag_off_ignores_after(keys) -> None:
    model = get_agent_model_after("aggregator", "wafer")
    assert model is not None and model.models[0].model_name == "DeepSeek-V4.1-Flash-1017"


# ── built cells ─────────────────────────────────────────────────────────────

def test_v2_aggregator_cells(v2) -> None:
    model = get_agent_model("aggregator")
    assert _keys_of(model) == [W41, B41, OR41, ALI41]
    assert len(model._response_handlers) == 1
    for cell in model.models:
        assert cell.client.max_retries == 0, cell.model_name
        assert cell.settings["max_tokens"] == 60_000, cell.model_name


def test_v2_openrouter_cell_requires_its_parameters_and_thinks(v2) -> None:
    for slot, effort in (("aggregator", {"effort": "xhigh"}), ("router", {"enabled": True})):
        cell = get_agent_model(slot).models[2]
        assert cell.model_name == "deepseek/deepseek-v4.1-flash-1017"
        extra = cell.settings["extra_body"]
        assert extra["provider"] == {"require_parameters": True, "data_collection": "deny", "zdr": True}
        assert extra["reasoning"] == effort


def test_v2_leaves_reranker_cells_as_they_were(v2) -> None:
    model = get_agent_model("reg_compliance_reranker")
    assert model._response_handlers == []
    assert all(cell.client.max_retries == 2 for cell in model.models)


def test_v2_missing_openrouter_key_drops_only_that_cell(v2, monkeypatch) -> None:
    monkeypatch.setattr(
        model_registry, "get_api_key", lambda provider: "" if provider == "openrouter" else "k"
    )
    assert _keys_of(get_agent_model("aggregator")) == [W41, B41, ALI41]


# ── agent-level retry starts after the provider that failed ─────────────────

def test_after_wafer_starts_at_baseten(v2) -> None:
    assert _keys_of(get_agent_model_after("aggregator", "wafer")) == [B41, OR41, ALI41]


def test_after_baseten_on_a_baseten_headed_slot(v2) -> None:
    assert _keys_of(get_agent_model_after("case_search_expander", "baseten")) == [W41, OR41, ALI41]


def test_after_the_last_provider_there_is_nothing_left(v2) -> None:
    assert get_agent_model_after("aggregator", "alibaba") is None


def test_after_an_unknown_provider_is_the_whole_chain(v2) -> None:
    assert _keys_of(get_agent_model_after("aggregator", None)) == [W41, B41, OR41, ALI41]


def _reply(url: str, name: str = "DeepSeek-V4.1-Flash-1017") -> ModelResponse:
    return ModelResponse(parts=[TextPart("x")], model_name=name, provider_url=url)


def test_last_host_reads_the_last_reply() -> None:
    msgs = [_reply("https://pass.wafer.ai/v1"), _reply("https://inference.baseten.co/v1")]
    assert last_host(msgs) == "baseten"


def test_last_host_with_no_reply_is_the_slot_head() -> None:
    assert last_host([], "aggregator") == "wafer"
    assert last_host([], "case_search_expander") == "baseten"
    assert last_host([]) is None


@pytest.mark.parametrize(
    ("url", "name", "host", "key"),
    [
        ("https://pass.wafer.ai/v1", "DeepSeek-V4.1-Flash-1017", "wafer", W41),
        ("https://inference.baseten.co/v1", "deepseek-ai/DeepSeek-V4.1-Flash-1017", "baseten", B41),
        ("https://openrouter.ai/api/v1", "deepseek/deepseek-v4.1-flash-1017", "openrouter", OR41),
        ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "deepseek-v4.1-flash-1017", "alibaba", ALI41),
        ("https://inference.baseten.co/v1", "deepseek-v4-flash-0731", "baseten", B0731),
        ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "deepseek-v4-flash-0731", "alibaba", ALI0731),
    ],
)
def test_a_reply_names_its_host_and_registry_key(url, name, host, key) -> None:
    reply = _reply(url, name)
    assert host_of_response(reply) == host
    assert key_of_response(reply) == key


# ── a cut-off or empty reply moves to the next provider ─────────────────────

def _cell(name: str, response: ModelResponse | Exception, calls: list[str]) -> FunctionModel:
    def respond(messages: list, info: AgentInfo) -> ModelResponse:
        calls.append(name)
        if isinstance(response, Exception):
            raise response
        return response

    # FunctionModel stamps its own name on every reply: give it the host's echo.
    echo = getattr(response, "model_name", None)
    return FunctionModel(respond, model_name=echo or name)


def _cut(text: str = "") -> ModelResponse:
    parts = [ThinkingPart("long thinking")] + ([TextPart(text)] if text else [])
    return ModelResponse(
        parts=parts, finish_reason="length", model_name="DeepSeek-V4.1-Flash-1017",
        provider_url="https://pass.wafer.ai/v1",
        usage=RequestUsage(input_tokens=1000, output_tokens=8192),
    )


def _ok(text: str = "answer") -> ModelResponse:
    return ModelResponse(parts=[TextPart(text)], finish_reason="stop")


def _chain(*cells: FunctionModel, slot: str = "aggregator") -> FallbackModel:
    return FallbackModel(*cells, fallback_on=[ModelAPIError, agent_models._reply_check(slot)])


class _Ledger:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def table(self, name: str) -> "_Ledger":
        return self

    def insert(self, rows: list[dict]) -> "_Ledger":
        self.rows.extend(rows)
        return self

    def execute(self) -> None:
        return None


def test_the_handler_is_a_response_handler() -> None:
    model = _chain(_cell("a", _ok(), []), _cell("b", _ok(), []))
    assert len(model._response_handlers) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("cut", [_cut(), _cut("half an ans")])
async def test_a_cut_off_reply_goes_to_the_next_provider(cut: ModelResponse) -> None:
    calls: list[str] = []
    ledger = _Ledger()
    agent = Agent(_chain(_cell("wafer", cut, calls), _cell("baseten", _ok("from baseten"), calls)))
    with usage_sink.collect_llm_calls(ledger, conversation_id="c", user_id="u"):
        result = await agent.run("q")
    assert result.output == "from baseten"
    assert calls == ["wafer", "baseten"]
    [row] = ledger.rows
    assert row["outcome"] == "rejected"
    assert row["cost_usd"] == 0
    assert row["subtype"] == "fallback_rejected:length"
    assert row["model"] == W41
    assert (row["tokens_in"], row["tokens_out"]) == (1000, 8192)
    assert row["agent_family"] is None


@pytest.mark.anyio
async def test_a_thinking_only_reply_goes_to_the_next_provider() -> None:
    calls: list[str] = []
    empty = ModelResponse(parts=[ThinkingPart("hmm")], finish_reason="stop")
    agent = Agent(_chain(_cell("wafer", empty, calls), _cell("baseten", _ok(), calls)))
    assert (await agent.run("q")).output == "answer"
    assert calls == ["wafer", "baseten"]


class _Out(BaseModel):
    n: int


@pytest.mark.anyio
async def test_a_tool_call_reply_is_accepted() -> None:
    calls: list[str] = []
    call = ModelResponse(parts=[ToolCallPart("final_result", {"n": 1})], finish_reason="tool_call")
    agent = Agent(
        _chain(_cell("wafer", call, calls), _cell("baseten", _ok(), calls)), output_type=_Out
    )
    assert (await agent.run("q")).output.n == 1
    assert calls == ["wafer"]


@pytest.mark.anyio
async def test_an_http_error_still_moves_on() -> None:
    calls: list[str] = []
    err = ModelHTTPError(status_code=429, model_name="wafer")
    agent = Agent(_chain(_cell("wafer", err, calls), _cell("baseten", _ok(), calls)))
    assert (await agent.run("q")).output == "answer"
    assert calls == ["wafer", "baseten"]


@pytest.mark.anyio
async def test_every_provider_cut_off_fails_the_run() -> None:
    calls: list[str] = []
    agent = Agent(_chain(_cell("wafer", _cut(), calls), _cell("baseten", _cut(), calls)))
    with pytest.raises(FallbackExceptionGroup):
        await agent.run("q")
    assert calls == ["wafer", "baseten"]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


# ── plan_agent_retry: what an agent-level retry runs on ─────────────────────

def test_retry_off_v2_is_todays_retry(keys) -> None:
    plan = agent_models.plan_agent_retry("aggregator", RuntimeError("x"), [])
    assert plan.retry and plan.model is None


def test_retry_after_a_wafer_reply_starts_at_baseten(v2) -> None:
    msgs = [_reply("https://pass.wafer.ai/v1")]
    plan = agent_models.plan_agent_retry("agent_writer", RuntimeError("bad output"), msgs)
    assert plan.retry and plan.failed == "wafer"
    assert _keys_of(plan.model) == [B41, OR41, ALI41]


def test_retry_with_no_reply_skips_the_head_that_stalled(v2) -> None:
    plan = agent_models.plan_agent_retry("aggregator", TimeoutError(), [])
    assert plan.failed == "wafer"
    assert _keys_of(plan.model) == [B41, OR41, ALI41]


def test_a_second_retry_with_no_reply_skips_the_chain_it_ran_on(v2) -> None:
    first = agent_models.plan_agent_retry("angle_mapper", TimeoutError(), [])
    second = agent_models.plan_agent_retry("angle_mapper", TimeoutError(), [], used=first.model)
    assert second.failed == "baseten"
    assert _keys_of(second.model) == [OR41, ALI41]


def test_no_retry_when_every_provider_already_failed(v2) -> None:
    exc = FallbackExceptionGroup("all failed", [RuntimeError("a")])
    plan = agent_models.plan_agent_retry("aggregator", exc, [])
    assert not plan.retry and plan.model is None


def test_no_retry_after_the_last_provider(v2) -> None:
    msgs = [_reply("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "deepseek-v4.1-flash-1017")]
    assert not agent_models.plan_agent_retry("aggregator", RuntimeError("x"), msgs).retry


def test_reranker_retries_stay_as_today(v2) -> None:
    exc = FallbackExceptionGroup("all failed", [RuntimeError("a")])
    plan = agent_models.plan_agent_retry("reg_compliance_reranker", exc, [])
    assert plan.retry and plan.model is None


def test_fired_model_names_the_cell_that_answered() -> None:
    msgs = [_reply("https://inference.baseten.co/v1", "deepseek-ai/DeepSeek-V4.1-Flash-1017")]
    assert agent_models.fired_model(msgs) == B41


# ── the aggregator and writer retries, end to end (FunctionModel cells) ─────

WAFER_URL = "https://pass.wafer.ai/v1"
BASETEN_URL = "https://inference.baseten.co/v1"


def _never_valid(messages: list, info: AgentInfo) -> ModelResponse:
    """Wafer answers, but never with output that validates."""
    return ModelResponse(
        parts=[TextPart("not the schema")], model_name="DeepSeek-V4.1-Flash-1017", provider_url=WAFER_URL,
    )


def _valid(output: BaseModel):
    def respond(messages: list, info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, output.model_dump())],
            model_name="deepseek-ai/DeepSeek-V4.1-Flash-1017", provider_url=BASETEN_URL,
        )

    return respond


def _after_spy(monkeypatch, respond) -> list:
    asked: list = []

    def after(slot: str, failed: str | None):
        asked.append((slot, failed))
        return FallbackModel(
            FunctionModel(respond, model_name="deepseek-ai/DeepSeek-V4.1-Flash-1017"),
            fallback_on=[ModelAPIError, agent_models._reply_check(slot)],
        )

    monkeypatch.setattr(agent_models, "get_agent_model_after", after)
    return asked


def test_aggregator_retry_runs_on_the_providers_after_wafer(monkeypatch, v2) -> None:
    import asyncio

    from agents.deep_search_v4.aggregator import runner as agg_runner
    from agents.deep_search_v4.aggregator.deps import AggregatorDeps
    from agents.deep_search_v4.aggregator.models import AggregatorLLMOutput

    good = AggregatorLLMOutput(synthesis_md="## الخلاصة\n\nنص", used_refs=[], gaps=[], confidence="high")
    monkeypatch.setattr(
        agg_runner, "create_aggregator_agent",
        lambda prompt_key="prompt_1", model_name=None, *, file_refs=False: Agent(
            FunctionModel(_never_valid, model_name="DeepSeek-V4.1-Flash-1017"),
            output_type=AggregatorLLMOutput,
        ),
    )
    asked = _after_spy(monkeypatch, _valid(good))
    output, model, raw, result = asyncio.run(agg_runner._run_single_shot(
        None, AggregatorDeps(build_artifact=False), "q",
        stage_key="single", model_name="label", prompt_key="prompt_1", allow_fallback=True,
    ))
    assert asked == [("aggregator", "wafer")]
    assert output.synthesis_md == good.synthesis_md
    assert model == B41  # the cell that answered, not the "gemini-3-flash" label
    assert set(raw) == {"single", "single_fallback"}


def test_aggregator_does_not_retry_when_every_provider_failed(monkeypatch, v2) -> None:
    import asyncio

    from agents.deep_search_v4.aggregator import runner as agg_runner
    from agents.deep_search_v4.aggregator.deps import AggregatorDeps
    from agents.deep_search_v4.aggregator.models import AggregatorLLMOutput

    def all_failed(messages: list, info: AgentInfo) -> ModelResponse:
        raise FallbackExceptionGroup("All models from FallbackModel failed", [RuntimeError("cut")])

    monkeypatch.setattr(
        agg_runner, "create_aggregator_agent",
        lambda prompt_key="prompt_1", model_name=None, *, file_refs=False: Agent(
            FunctionModel(all_failed), output_type=AggregatorLLMOutput,
        ),
    )
    asked = _after_spy(monkeypatch, _never_valid)
    output, _model, raw, result = asyncio.run(agg_runner._run_single_shot(
        None, AggregatorDeps(build_artifact=False), "q",
        stage_key="single", model_name="label", prompt_key="prompt_1", allow_fallback=True,
    ))
    assert asked == []
    assert set(raw) == {"single"}
    assert result is None and output.confidence == "low"  # the degraded placeholder


def test_writer_retry_runs_on_the_providers_after_wafer(monkeypatch, v2) -> None:
    import asyncio

    from agents.writer import runner as writer_runner
    from agents.writer.deps import WriterDeps
    from agents.writer.models import WriterLLMOutput

    good = WriterLLMOutput(
        title_ar="مذكرة", sections=[{"heading_ar": "## أ", "body_md": "نص"}], citations_used=[],
        confidence="high", notes_ar=[], chat_summary="تم",
    )
    monkeypatch.setattr(
        writer_runner, "create_writer_agent",
        lambda deps=None, *, subtype="memo", model_name=None: Agent(
            FunctionModel(_never_valid, model_name="DeepSeek-V4.1-Flash-1017"),
            output_type=WriterLLMOutput, deps_type=WriterDeps,
        ),
    )
    asked = _after_spy(monkeypatch, _valid(good))
    output, label = asyncio.run(writer_runner._run_writer("memo", "q", WriterDeps()))
    assert asked == [("agent_writer", "wafer")]
    assert output.title_ar == "مذكرة"
    assert label == B41


# ── a run that raises still lands its finished requests in the ledger ───────

def test_writer_failed_attempt_is_ledgered_at_zero(monkeypatch, v2) -> None:
    import asyncio

    from agents.writer import runner as writer_runner
    from agents.writer.deps import WriterDeps
    from agents.writer.models import WriterLLMOutput

    good = WriterLLMOutput(
        title_ar="مذكرة", sections=[{"heading_ar": "## أ", "body_md": "نص"}], citations_used=[],
        confidence="high", notes_ar=[], chat_summary="تم",
    )
    monkeypatch.setattr(
        writer_runner, "create_writer_agent",
        lambda deps=None, *, subtype="memo", model_name=None: Agent(
            FunctionModel(_never_valid, model_name="DeepSeek-V4.1-Flash-1017"),
            output_type=WriterLLMOutput, deps_type=WriterDeps,
        ),
    )
    _after_spy(monkeypatch, _valid(good))
    ledger = _Ledger()

    async def run() -> None:
        with usage_sink.collect_llm_calls(ledger, conversation_id="c", user_id="u"):
            await writer_runner._run_writer("memo", "q", WriterDeps())

    asyncio.run(run())
    failed = [r for r in ledger.rows if r["outcome"] == "error"]
    assert len(failed) == 1
    [row] = failed
    assert row["agent"] == "writer.execute" and row["subtype"] == "failed_run"
    assert row["model"] == W41 and row["cost_usd"] == 0
    assert row["tokens_in"] > 0 and row["requests"] >= 2  # the first reply + its re-prompt
    assert row["agent_family"] is None
    ok = [r for r in ledger.rows if r["outcome"] == "ok"]
    # The retry, served after Wafer, is billed as usual (ok rows keep the echo name).
    assert ok and ok[0]["model"] == "deepseek-ai/DeepSeek-V4.1-Flash-1017"


@pytest.mark.anyio
@pytest.mark.parametrize("on", [True, False])
async def test_run_tracked_ledgers_a_raised_run_only_on_v2(monkeypatch, keys, on) -> None:
    from agents.utils import tracking

    monkeypatch.setattr(agent_models, "chain_v2_enabled", lambda: on)
    agent = Agent(FunctionModel(_never_valid, model_name="DeepSeek-V4.1-Flash-1017"), output_type=_Out)
    ledger = _Ledger()
    with usage_sink.collect_llm_calls(ledger, conversation_id="c", user_id="u"):
        with pytest.raises(Exception):
            await tracking.run_tracked(agent, "q", deps=None, stage="router.classify", slot="router")
    rows = [r for r in ledger.rows if r["outcome"] == "error"]
    if not on:
        assert rows == []
        return
    [row] = rows
    assert row["agent"] == "router.classify" and row["cost_usd"] == 0
    assert row["model"] == W41  # no captured reply here → the slot's head
    assert row["tokens_in"] > 0


@pytest.mark.anyio
async def test_run_tracked_leaves_a_callers_usage_alone(monkeypatch, v2) -> None:
    from pydantic_ai.usage import RunUsage

    from agents.utils import tracking

    agent = Agent(FunctionModel(_never_valid, model_name="DeepSeek-V4.1-Flash-1017"), output_type=_Out)
    mine = RunUsage()
    ledger = _Ledger()
    with usage_sink.collect_llm_calls(ledger, conversation_id="c", user_id="u"):
        with pytest.raises(Exception):
            await tracking.run_tracked(agent, "q", deps=None, stage="x", slot="router", usage=mine)
    assert mine.requests >= 1 and ledger.rows == []
