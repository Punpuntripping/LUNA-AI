"""«البحث التكميلي» on the case expander — the <completion> section.

Pinned here (.claude/plans/supplementary_search.md §7, §13):

- ``completion_md=None`` leaves the user message byte-identical, capped or not.
- When set, the section is the rule constant followed by the data, verbatim,
  wrapped in ``<completion>``, OUTSIDE ``<context_blocks>`` and BEFORE the
  editorial cap block, which has to stay last.
- ``run_case_search(..., completion_md=...)`` reaches the expander of both
  pipelines (flat and sectioned) through ``LoopState.completion_md``.
- The expander system prompts never change.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agents.deep_search_v4.case_search.models import (
    ExpanderOutput,
    ExpanderOutputV2,
    LoopState,
    TypedQuery,
)
from agents.deep_search_v4.case_search.prompts import (
    COMPLETION_RULES,
    EXPANDER_PROMPTS,
    build_expander_user_message,
)
from agents.deep_search_v4.shared.context import ContextBlock

_LOOP = "agents.deep_search_v4.case_search.loop"

BODY = (
    "<focus>\n"
    "R1 — لم يُحسم: هل يسقط حق المطالبة بمضي المدة\n"
    "</focus>\n"
    "<earlier_sub_queries>\n"
    "- «لم يُجب» · WI-1 · cases · رفض دعوى الأجور لعدم الإثبات\n"
    "- «حُسم في WI-1» · WI-1 · cases · التعويض عن الفصل التعسفي\n"
    "- «نُقلت مصادره» · WI-1 · cases · الاستقالة قبل انتهاء العقد\n"
    "</earlier_sub_queries>"
)
SECTION = f"<completion>\n{COMPLETION_RULES}\n{BODY}\n</completion>"


def _blocks() -> list[ContextBlock]:
    return [ContextBlock(label="planner_brief", body="ملخص المخطط", persistence="turn")]


# ===========================================================================
# The builder
# ===========================================================================


@pytest.mark.parametrize("cap", [None, 4])
@pytest.mark.parametrize("blocks", [None, "with_blocks"])
def test_none_is_byte_identical(cap, blocks):
    blocks = _blocks() if blocks == "with_blocks" else blocks
    before = build_expander_user_message("سؤال", "سياق", context_blocks=blocks, cap=cap)
    assert build_expander_user_message(
        "سؤال", "سياق", context_blocks=blocks, cap=cap, completion_md=None
    ) == before
    assert build_expander_user_message(
        "سؤال", "سياق", context_blocks=blocks, cap=cap, completion_md=""
    ) == before
    assert "<completion>" not in before


def test_the_section_is_the_rules_then_the_data_verbatim():
    msg = build_expander_user_message("سؤال", "سياق", completion_md=BODY)
    assert msg.endswith("\n\n" + SECTION)
    assert msg == build_expander_user_message("سؤال", "سياق") + "\n\n" + SECTION


def test_outside_the_context_blocks_and_before_the_cap():
    msg = build_expander_user_message(
        "سؤال", "سياق", context_blocks=_blocks(), cap=4, completion_md=BODY
    )
    assert msg.index("</context_blocks>") < msg.index("<completion>")
    assert msg.index("</completion>") < msg.index("capped by the editor")
    # The cap overrides the prompt's own query count, so it stays LAST.
    assert msg.rstrip().endswith("only the first 4 are used.")


def test_the_rules_carry_every_group():
    for marker in ("<focus>", "«لم يُجب»", "«حُسم في WI-n»", "«نُقلت مصادره»", "never verbatim"):
        assert marker in COMPLETION_RULES
    assert "`<context_blocks>`" in COMPLETION_RULES


def test_the_system_prompts_never_mention_it():
    for prompt in EXPANDER_PROMPTS.values():
        assert "<completion>" not in prompt
        assert COMPLETION_RULES not in prompt


# ===========================================================================
# The nodes and the entry point
# ===========================================================================


class _Ctx:
    def __init__(self, state, deps) -> None:
        self.state = state
        self.deps = deps


def _fake_agent(output):
    result = MagicMock()
    result.output = output
    result.usage = MagicMock(
        return_value=MagicMock(
            requests=1, input_tokens=1, output_tokens=1, total_tokens=2, details=None,
        )
    )
    result.all_messages_json = MagicMock(return_value=b"[]")
    agent = MagicMock()
    agent.run = AsyncMock(return_value=result)
    return agent


@pytest.mark.asyncio
@pytest.mark.parametrize("completion_md", [None, BODY])
async def test_the_flat_expander_sends_the_section(case_search_deps, completion_md):
    from agents.deep_search_v4.case_search.loop import ExpanderNode

    agent = _fake_agent(ExpanderOutput(queries=["استعلام"], rationales=["سبب"]))
    state = LoopState(focus_instruction="سؤال", user_context="", completion_md=completion_md)
    case_search_deps._log_id = ""
    with patch(f"{_LOOP}.create_expander_agent", return_value=agent):
        await ExpanderNode().run(_Ctx(state, case_search_deps))

    sent = agent.run.call_args.args[0]
    if completion_md is None:
        assert sent == build_expander_user_message("سؤال", "", context_blocks=[])
    else:
        assert sent.endswith("\n\n" + SECTION)


@pytest.mark.asyncio
@pytest.mark.parametrize("completion_md", [None, BODY])
async def test_the_sectioned_expander_sends_the_section(case_search_deps, completion_md):
    from agents.deep_search_v4.case_search.loop import SectionedExpanderNode

    out = ExpanderOutputV2(queries=[TypedQuery(text="p1", channel="principle", rationale="سبب")])
    agent = _fake_agent(out)
    state = LoopState(
        focus_instruction="سؤال", user_context="", expander_prompt_key="prompt_4",
        completion_md=completion_md,
    )
    case_search_deps._log_id = ""
    with patch(f"{_LOOP}.create_expander_agent", return_value=agent):
        await SectionedExpanderNode().run(_Ctx(state, case_search_deps))

    sent = agent.run.call_args.args[0]
    if completion_md is None:
        assert sent == build_expander_user_message("سؤال", "", context_blocks=[])
    else:
        assert sent.endswith("\n\n" + SECTION)


@pytest.mark.asyncio
async def test_a_second_round_still_carries_it(case_search_deps):
    """The section is built from the state on every expander run, not once."""
    from agents.deep_search_v4.case_search.loop import ExpanderNode

    agent = _fake_agent(ExpanderOutput(queries=["استعلام"], rationales=["سبب"]))
    state = LoopState(focus_instruction="سؤال", user_context="", completion_md=BODY)
    case_search_deps._log_id = ""
    with patch(f"{_LOOP}.create_expander_agent", return_value=agent):
        await ExpanderNode().run(_Ctx(state, case_search_deps))
        await ExpanderNode().run(_Ctx(state, case_search_deps))

    assert state.round_count == 2
    assert agent.run.call_count == 2
    for call in agent.run.call_args_list:
        assert call.args[0].endswith("\n\n" + SECTION)


@pytest.mark.asyncio
@pytest.mark.parametrize("completion_md", [None, BODY])
async def test_run_case_search_threads_it_to_the_state(case_search_deps, completion_md):
    from agents.deep_search_v4.case_search import loop as loop_mod
    from agents.deep_search_v4.case_search.models import CaseSearchResult

    seen: dict = {}

    class _Graph:
        async def run(self, node, *, state, deps):
            seen["completion_md"] = state.completion_md
            return MagicMock(output=CaseSearchResult(
                reranker_results=[], queries_used=[], rounds_used=1,
                expander_prompt_key=state.expander_prompt_key,
            ))

    with (
        patch.object(loop_mod, "case_search_sectioned_graph", _Graph()),
        patch.object(loop_mod, "save_run_overview_md"),
        patch.object(loop_mod, "save_run_json"),
        patch("agents.deep_search_v4.case_search.logger.create_run_dir"),
        patch("agents.deep_search_v4.case_search.logger.make_log_id", return_value="t"),
    ):
        kwargs = {} if completion_md is None else {"completion_md": completion_md}
        await loop_mod.run_case_search("سؤال", "", case_search_deps, **kwargs)

    assert seen["completion_md"] == completion_md
