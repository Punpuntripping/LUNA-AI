"""«البحث التكميلي» off = today's decider, byte for byte (plan
supplementary_search.md §4.2, §10, §13).

The decider is built per call, so a flagged user gets a subclass output type and
an extra prompt section, and everyone else must see exactly what they saw before
the feature: the static system prompt, the per-turn instructions, the tools and
the output schema the model reads.

The digests were captured from the untouched planner (master 0a3f611) before the
feature was written. If one fails, either the flag-off path is not neutral (fix
the code), or someone deliberately changed the planner prompt or schema — then
re-capture the digest in the same commit and say so. Never paste in whatever the
code now produces to make it green.
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agents.deep_search_v4.planner import agent as agent_mod
from agents.deep_search_v4.planner import prompts as prompts_mod
from agents.deep_search_v4.planner.deps import PlannerDeps
from agents.deep_search_v4.planner.models import PlannerDecision, PriorSearchSummary
from agents.models import ChatMessageSnapshot, WorkspaceItemSnapshot

FIXED_TODAY = "اليوم: 2026-12-13"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def _noop_embed(_text: str) -> list[float]:
    return []


def identity_deps(**extra) -> PlannerDeps:
    """A turn that renders every decider block (synthetic text only)."""
    deps = PlannerDeps(
        supabase=None,
        embedding_fn=_noop_embed,
        user_id="user-identity",
        conversation_id="convo-identity",
        case_brief="موجز قضية تجريبي",
        compaction_summary_md="ملخص سابق للمحادثة",
        conversation_memory_md="<conversation_memory>\nذاكرة تجريبية\n</conversation_memory>",
        recent_messages=[
            ChatMessageSnapshot(role="user", content="سؤال أول", created_at="2026-12-01T10:00:00Z"),
            ChatMessageSnapshot(role="assistant", content="جواب أول", created_at="2026-12-01T10:01:00Z"),
            ChatMessageSnapshot(role="user", content="سؤال جديد", created_at="2026-12-01T10:05:00Z"),
        ],
        prior_searches=[
            PriorSearchSummary(
                item_id="11111111-1111-1111-1111-111111111111", wi_seq=1, title="بحث أول",
                describe_query="وصف أول", summary="خلاصة أولى", confidence="high",
                created_at="2026-12-01T10:02:00Z",
            ),
            PriorSearchSummary(
                item_id="22222222-2222-2222-2222-222222222222", wi_seq=3, title="بحث ثانٍ",
                describe_query="وصف ثانٍ", summary="", confidence="medium",
                created_at="2026-12-01T10:04:00Z",
            ),
        ],
        attached_items=[
            WorkspaceItemSnapshot(
                item_id="33333333-3333-3333-3333-333333333333", kind="note", title="مذكرة",
                content_md="نص المذكرة", wi_seq=2,
            ),
        ],
        analyzer_handoff=None,
    )
    for key, value in extra.items():
        setattr(deps, key, value)
    return deps


def _capture() -> tuple:
    """A model that records what the decider reads, then decides."""
    seen: dict = {}

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen["instructions"] = info.instructions or ""
        seen["output_tools"] = [
            {"name": t.name, "description": t.description, "schema": t.parameters_json_schema}
            for t in info.output_tools
        ]
        seen["function_tools"] = sorted(t.name for t in info.function_tools)
        tool = next(t for t in info.output_tools if "PlannerDecision" in t.name or t.name == "final_result")
        return ModelResponse(parts=[ToolCallPart(
            tool_name=tool.name,
            args=PlannerDecision(mode="reg_compliance_led", rationale="ر").model_dump(),
        )])

    return fn, seen


def _schema_digest(seen: dict) -> str:
    return _sha(json.dumps(seen["output_tools"], ensure_ascii=False, sort_keys=True))


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(prompts_mod, "today_line", lambda: FIXED_TODAY)


async def _run(monkeypatch, deps: PlannerDeps, **factory_kw) -> dict:
    fn, seen = _capture()
    monkeypatch.setattr(agent_mod, "get_agent_model", lambda *_a, **_k: FunctionModel(fn))
    decider = agent_mod.create_planner_decider(**factory_kw)
    await decider.run(prompts_mod.build_decider_user_message("سؤال جديد"), deps=deps)
    return seen


def _offer() -> SimpleNamespace:
    return SimpleNamespace(available=True, instructions="## «بحث شامل» متاح\nبيانات تجريبية")


# --------------------------------------------------------------------------- pins

PIN_SYSTEM_PROMPT = "02465aa65518c38587af425d65dc22c208f22371085ef573e85ef0cf37bb563f"
PIN_SYSTEM_PROMPT_COMPLETION = "da80506950d985444328067ec5b9129c962f8e88265e6b16acb33603e7c024fc"
PIN_INSTRUCTIONS = "b3db561eaf62439eef888c62be5909da84ead0992c0378d6ae179cd0c92f6239"
PIN_SCHEMA_PLAIN = "1fdea4e45669ae8b1e7a3ffae7daaf9c5f49b0f9f1ee1c15407c81213ea6c93c"
# The one planner without «بحث شامل» has a single output tool, so its schema is
# the plain decider's.
PIN_SCHEMA_ONE_PLANNER = PIN_SCHEMA_PLAIN
PIN_SCHEMA_ONE_PLANNER_OFFER = "adf540f9f726d16b91d19c020e7b00e51c59a2e0b69a7838d7ef3828658f4575"
PIN_RESPONDER_CONTEXT = "970b76df89a9c407ee73be524654f37b12923c12ed2151cd92cfefd2fae58d43"


def test_static_prompts_unchanged() -> None:
    assert _sha(prompts_mod.PLANNER_DECIDER_SYSTEM_PROMPT) == PIN_SYSTEM_PROMPT
    assert _sha(prompts_mod.decider_system_prompt(True)) == PIN_SYSTEM_PROMPT_COMPLETION


def test_responder_context_unchanged() -> None:
    # The responder renders <prior_searches> too; it never shows the chain marker.
    assert _sha(prompts_mod.render_responder_context(identity_deps())) == PIN_RESPONDER_CONTEXT


@pytest.mark.asyncio
async def test_plain_decider_reads_what_it_read_before(monkeypatch, fixed_today) -> None:
    seen = await _run(monkeypatch, identity_deps())
    assert _sha(seen["instructions"]) == PIN_INSTRUCTIONS
    assert _schema_digest(seen) == PIN_SCHEMA_PLAIN
    assert seen["function_tools"] == ["ask_user", "fetch_article", "unfold_workspace_item"]


@pytest.mark.asyncio
async def test_one_planner_schema_unchanged(monkeypatch, fixed_today) -> None:
    seen = await _run(monkeypatch, identity_deps(one_planner=True), one_planner=True)
    assert _schema_digest(seen) == PIN_SCHEMA_ONE_PLANNER
    seen = await _run(
        monkeypatch, identity_deps(one_planner=True), one_planner=True, extended=_offer(),
    )
    assert _schema_digest(seen) == PIN_SCHEMA_ONE_PLANNER_OFFER
