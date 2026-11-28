"""merger-v2.2 (owner 2026-11-28, after the first live tagged «بحث شامل», conv eec19452):
three reports or more merge at reasoning high instead of max, a contradiction is between
report bodies only (never an angle line), and a file tag stays on the words its section
holds when points are reworded or combined."""
from __future__ import annotations

import asyncio
import json

from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from agents.deep_search_v4.aggregator.models import AggregatorOutput, Reference
from agents.deep_search_v4.extended_merger import prompts as P
from agents.deep_search_v4.extended_merger import runner as merger_runner
from agents.deep_search_v4.extended_merger.agent import (
    MANY_REPORTS,
    MODEL_SLOT,
    MODEL_SLOT_MANY,
    create_merger_agent,
    merger_slot,
)
from agents.deep_search_v4.extended_merger.models import MergerAngle, MergerInput, MergerReport
from agents.utils import agent_models

WAFER = "wafer-deepseek-v4.1-flash-1017"


# --------------------------------------------------------------------------- the slot


def test_three_reports_or_more_take_the_high_slot():
    assert MANY_REPORTS == 3
    assert [merger_slot(n) for n in (1, 2, 3, 4)] == [MODEL_SLOT, MODEL_SLOT, MODEL_SLOT_MANY, MODEL_SLOT_MANY]
    assert (MODEL_SLOT, MODEL_SLOT_MANY) == ("extended_merger", "extended_merger_many")


def test_the_high_slot_is_the_merger_at_reasoning_high_on_wafer():
    many, two = agent_models.AGENT_MODELS[MODEL_SLOT_MANY], agent_models.AGENT_MODELS[MODEL_SLOT]
    assert two.reasoning == "max" and many.reasoning == "medium"
    assert agent_models.resolve_chain(many) == agent_models.resolve_chain(two)  # same models, same order
    assert agent_models._reasoning_settings(WAFER, many.reasoning) == {"extra_body": {"reasoning_effort": "high"}}


def _ref(n: int, rid: str) -> Reference:
    return Reference(n=n, source_type="chunk", regulation_title="نظام", title="نظام", relevance="high",
                     ref_id=rid, snippet="")


def _input(n_reports: int) -> MergerInput:
    reports = [
        MergerReport(title=f"بحث {i}", mode="full", focus="ف", angle_ids=[f"A{i}"],
                     output=AggregatorOutput(synthesis_md=f"نقطة {i} [1].", confidence="high",
                                             references=[_ref(1, f"reg:{i}")]))
        for i in range(1, n_reports + 1)
    ]
    angles = {f"A{i}": MergerAngle(id=f"A{i}", kind="strengthen", strength="strong", title="و", argument="ح",
                                   legal_question="س؟") for i in range(1, n_reports + 1)}
    return MergerInput(query="س", reports=reports, angles=angles, client_side="claimant")


def _fn(messages: list, info: AgentInfo) -> ModelResponse:
    out = {"angle_status": [], "resolved": [], "synthesis_md": "## الخلاصة\nنقطة [1].", "used_refs": [1],
           "gaps": [], "confidence": "medium"}
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, json.dumps(out, ensure_ascii=False))])


def _run(monkeypatch, n_reports: int) -> tuple[list[str], dict]:
    slots: list[str] = []

    def spy(**kw):
        slots.append(kw["slot"])
        return create_merger_agent(**{**kw, "model": FunctionModel(_fn)})

    monkeypatch.setattr(merger_runner, "create_merger_agent", spy)
    out, _ = asyncio.run(merger_runner.run_merger(_input(n_reports)))
    return slots, out.stats


def test_the_runner_picks_the_slot_by_finished_reports(monkeypatch):
    slots, stats = _run(monkeypatch, 2)
    assert slots == [MODEL_SLOT] and stats["model_slot"] == MODEL_SLOT
    slots, stats = _run(monkeypatch, 3)
    assert slots == [MODEL_SLOT_MANY] and stats["model_slot"] == MODEL_SLOT_MANY


def test_a_failed_report_does_not_count(monkeypatch):
    inp = _input(3)
    inp.reports[2].output = None  # the third search failed: two reports are merged
    slots: list[str] = []

    def spy(**kw):
        slots.append(kw["slot"])
        return create_merger_agent(**{**kw, "model": FunctionModel(_fn)})

    monkeypatch.setattr(merger_runner, "create_merger_agent", spy)
    asyncio.run(merger_runner.run_merger(inp))
    assert slots == [MODEL_SLOT]


# --------------------------------------------------------------------------- the two prompt lines


def test_a_contradiction_is_between_report_bodies_only():
    line = ("Only the reports' bodies can contradict each other: an angle line, `<planner_understanding>` and a "
            "report's title are machine analysis written before the research — never one side of a contradiction, "
            "and never a reading you present as a report's.")
    assert P.MERGER_SYSTEM_PROMPT.count(line) == 1
    rule3 = P.MERGER_SYSTEM_PROMPT.split("3. **When two reports contradict each other, settle it.**")[1].split("\n4.")[0]
    assert line in rule3
    assert P.PROMPT_VERSION == "merger-v2.2"


def test_a_tag_stays_on_the_words_its_section_holds():
    on = P.merger_system_prompt(file_refs=True)
    line = ("When you reword, shorten or combine points, a tag stays only on the words or the fact its own section "
            "holds — never stretch it over a clause that section does not hold.")
    assert on.count(line) == 1 and line not in P.MERGER_SYSTEM_PROMPT
    rule8 = on.split("8. **File tags — keep them with their point.**")[1].split("\n")[0]
    assert line in rule8
    assert P.FILE_REFS_PROMPT_VERSION == "merger-file-refs-v2"
