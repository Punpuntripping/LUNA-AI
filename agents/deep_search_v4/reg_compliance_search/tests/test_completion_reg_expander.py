"""«البحث التكميلي» on the reg_compliance expander — the <completion> section.

Pinned here (.claude/plans/supplementary_search.md §7, §13):

- ``completion_md=None`` leaves the user message byte-identical, in every round.
- When set, the section is the rule constant followed by the data, verbatim,
  wrapped in ``<completion>`` and OUTSIDE ``<context_blocks>``: the prompt calls
  context blocks background, and this section directs the search.
- The section reaches every round — round 2+ weak-axes retries included — so a
  retry cannot repeat a settled sub-query.
- The expander system prompt never changes.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.deep_search_v4.reg_compliance_search.models import (
    ExpanderOutput,
    LoopState,
    WeakAxis,
)
from agents.deep_search_v4.reg_compliance_search.prompts import (
    COMPLETION_RULES,
    EXPANDER_PROMPTS,
    build_expander_user_message,
)
from agents.deep_search_v4.shared.context import ContextBlock

_LOOP = "agents.deep_search_v4.reg_compliance_search.loop"

# Synthetic data in the shape the bundle renders (contract §A): a <focus>
# sub-block, then one graded line per earlier sub-query.
BODY = (
    "<focus>\n"
    "T2 — مدة الإخطار قبل الفصل: لم يُحسم أثر الاتفاق المكتوب\n"
    "</focus>\n"
    "<earlier_sub_queries>\n"
    "- «لم يُجب» · WI-1 · regulations · مدة الإخطار في العقد غير المحدد المدة\n"
    "- «حُسم في WI-1» · WI-1 · regulations · التعويض عن الفصل غير المشروع\n"
    "- «نُقلت مصادره» · WI-1 · regulations · مكافأة نهاية الخدمة عند الاستقالة\n"
    "</earlier_sub_queries>"
)


def _blocks() -> list[ContextBlock]:
    return [ContextBlock(label="planner_brief", body="ملخص المخطط", persistence="turn")]


# ===========================================================================
# The builder
# ===========================================================================


@pytest.mark.parametrize("blocks", [None, [], "with_blocks"])
def test_none_is_byte_identical(blocks):
    blocks = _blocks() if blocks == "with_blocks" else blocks
    before = build_expander_user_message("سؤال", "سياق", context_blocks=blocks)
    assert build_expander_user_message(
        "سؤال", "سياق", context_blocks=blocks, completion_md=None
    ) == before
    # An empty or blank body is no completion either.
    assert build_expander_user_message(
        "سؤال", "سياق", context_blocks=blocks, completion_md="  \n"
    ) == before
    assert "<completion>" not in before


def test_the_section_is_the_rules_then_the_data_verbatim():
    msg = build_expander_user_message("سؤال", "سياق", completion_md=BODY)
    section = msg[msg.index("<completion>"):]
    assert section == f"<completion>\n{COMPLETION_RULES}\n{BODY}\n</completion>"
    # Data is passed through as written — its tags are structure, not text.
    assert "<focus>" in section and "&lt;" not in section


def test_the_section_sits_outside_and_after_the_context_blocks():
    msg = build_expander_user_message(
        "سؤال", "سياق", context_blocks=_blocks(), completion_md=BODY
    )
    assert msg.index("</context_blocks>") < msg.index("<completion>")
    fence = msg[msg.index("<context_blocks>"):msg.index("</context_blocks>")]
    assert "<completion>" not in fence
    # Everything before the section is the ordinary message, unchanged.
    plain = build_expander_user_message("سؤال", "سياق", context_blocks=_blocks())
    assert msg.startswith(plain + "\n\n<completion>\n")


def test_the_rules_carry_every_group():
    for marker in ("<focus>", "«لم يُجب»", "«حُسم في WI-n»", "«نُقلت مصادره»", "never verbatim"):
        assert marker in COMPLETION_RULES
    assert "`<context_blocks>`" in COMPLETION_RULES


def test_the_system_prompts_never_mention_it():
    for prompt in EXPANDER_PROMPTS.values():
        assert "<completion>" not in prompt
        assert COMPLETION_RULES not in prompt


# ===========================================================================
# The node — every round sees the section
# ===========================================================================


class _Ctx:
    def __init__(self, state, deps) -> None:
        self.state = state
        self.deps = deps


def _fake_agent():
    result = MagicMock()
    result.output = ExpanderOutput(queries=["استعلام"], rationales=["سبب"])
    result.usage = MagicMock(
        return_value=MagicMock(
            requests=1, input_tokens=1, output_tokens=1, total_tokens=2, details=None,
        )
    )
    result.all_messages_json = MagicMock(return_value=b"[]")
    agent = MagicMock()
    agent.run = AsyncMock(return_value=result)
    return agent


async def _sent(state) -> str:
    from agents.deep_search_v4.reg_compliance_search.loop import ExpanderNode

    agent = _fake_agent()
    deps = MagicMock()
    deps._log_id = ""
    with patch(f"{_LOOP}.create_expander_agent", return_value=agent):
        await ExpanderNode().run(_Ctx(state, deps))
    return agent.run.call_args.args[0]


@pytest.mark.asyncio
async def test_round_one_carries_the_section():
    state = LoopState(focus_instruction="سؤال", user_context="", completion_md=BODY)
    sent = await _sent(state)
    assert f"<completion>\n{COMPLETION_RULES}\n{BODY}\n</completion>" in sent


@pytest.mark.asyncio
async def test_a_weak_axes_retry_still_carries_it():
    axes = [WeakAxis(reason="لا نتائج عن المدة", suggested_query="مدة الإخطار")]
    state = LoopState(
        focus_instruction="سؤال", user_context="", completion_md=BODY, weak_axes=axes,
    )
    state.round_count = 1  # the node moves it to round 2
    sent = await _sent(state)
    assert state.round_count == 2
    assert "## Re-search instructions (round 2)" in sent
    assert f"<completion>\n{COMPLETION_RULES}\n{BODY}\n</completion>" in sent
    assert sent.index("</completion>") < sent.index("## Re-search instructions")


@pytest.mark.asyncio
async def test_an_ordinary_run_sends_todays_message():
    state = LoopState(focus_instruction="سؤال", user_context="")
    assert state.completion_md is None
    sent = await _sent(state)
    assert sent == build_expander_user_message("سؤال", "", context_blocks=[])
