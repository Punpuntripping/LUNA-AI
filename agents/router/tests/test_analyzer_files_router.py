"""Router side of the analyzer's files (.claude/plans/analyzer_attachments.md D3, D6).

* flag off (``RouterDeps.analyzer_files_on`` False, the default): the prompt is
  ``SYSTEM_PROMPT`` — no word of the files paragraph, the CheckPriorReports
  section pinned word for word, the output schema unchanged;
* flag on: the paragraph sits right after the CheckPriorReports guidance — in
  both the today's and the attachment-agent prompt, nowhere else;
* the panel-answer rule (everyone): «السؤال من ريحان: …» / «الجواب من المستخدم: …»,
  and the older «س: …» / «ج: …» still named;
* ``run_router`` puts the flag on ``RouterDeps``; an earlier file named in
  ``attached_wis`` resolves on a CheckPriorReports with few reports.

Offline; ``asyncio.run`` (CI has no pytest-asyncio).
"""
from __future__ import annotations

import asyncio
import hashlib
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

import agents.router.router as rr
from agents.models import ChatResponse, CheckPriorReports

USER = "22222222-2222-2222-2222-222222222222"
CONVO = "33333333-3333-3333-3333-333333333333"

_SECTION_HEAD = "## Before searching again — CheckPriorReports\n"
_SECTION_NEXT = "\n## When to route to deep_search (DispatchAgent):\n"
# The CheckPriorReports section as it stands at master 7a58a24 — the flag-off
# prompt must keep it word for word.
_SECTION_SHA256 = "abfbbe1cd0b1ea5615c03612cadcd052fda52b4cff140b766c3489e56a7a0dcb"

_ALL_PROMPTS = (
    "SYSTEM_PROMPT",
    "SYSTEM_PROMPT_ATTACHMENT_AGENT",
    "SYSTEM_PROMPT_ANALYZER_FILES",
    "SYSTEM_PROMPT_ATTACHMENT_AGENT_ANALYZER_FILES",
)


def _section(prompt: str) -> str:
    start = prompt.index(_SECTION_HEAD)
    return prompt[start:prompt.index(_SECTION_NEXT, start)]


def _deps(**over: Any) -> rr.RouterDeps:
    base: dict[str, Any] = dict(
        supabase=None, user_id=USER, conversation_id=CONVO, case_id=None,
        case_memory_md=None, case_metadata=None, user_preferences=None,
    )
    base.update(over)
    return rr.RouterDeps(**base)


def _instructions(deps: rr.RouterDeps) -> str:
    infos: list[AgentInfo] = []

    def respond(_messages: list, info: AgentInfo) -> ModelResponse:
        infos.append(info)
        return ModelResponse(parts=[ToolCallPart(
            tool_name="final_result_ChatResponse",
            args={"type": "chat", "message": "هذا رد كافٍ وطويل بما يكفي للاختبار."},
        )])

    async def _go() -> None:
        with rr.router_agent.override(model=FunctionModel(respond)):
            await rr.router_agent.run("س", deps=deps)

    asyncio.run(_go())
    return infos[0].instructions or ""


# --------------------------------------------------------------------------- #
# Flag off — today's prompt and schema
# --------------------------------------------------------------------------- #


def test_router_deps_default_is_off():
    assert _deps().analyzer_files_on is False


@pytest.mark.parametrize("agent_on", [False, True])
def test_flag_off_gets_todays_prompt(agent_on):
    text = _instructions(_deps(attachment_agent_on=agent_on))
    today = rr.SYSTEM_PROMPT_ATTACHMENT_AGENT if agent_on else rr.SYSTEM_PROMPT
    assert text.startswith(f"{today.strip()}\n\n{rr.inject_today()}")
    assert rr.ANALYZER_FILES_GUIDANCE.strip() not in text
    assert "The check reads the user's files too." not in text


def test_flag_off_section_is_pinned_word_for_word():
    section = _section(rr.SYSTEM_PROMPT)
    assert hashlib.sha256(section.encode("utf-8")).hexdigest() == _SECTION_SHA256
    assert _section(rr.SYSTEM_PROMPT_ATTACHMENT_AGENT) == section


def test_the_check_reports_schema_is_unchanged():
    """The flag never touches the output tool: ``attached_wis`` keeps its words."""
    assert CheckPriorReports.model_fields["attached_wis"].description == (
        "With more than 3 prior reports: the ones most likely to hold the "
        "answer. Otherwise empty."
    )
    assert set(CheckPriorReports.model_fields) == {
        "type", "task_label", "target_wi", "attached_wis", "target_item_id", "attached_item_ids",
    }


# --------------------------------------------------------------------------- #
# Flag on — the paragraph, once, right after the CheckPriorReports guidance
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("agent_on", "expected"),
    [
        (False, "SYSTEM_PROMPT_ANALYZER_FILES"),
        (True, "SYSTEM_PROMPT_ATTACHMENT_AGENT_ANALYZER_FILES"),
    ],
)
def test_flag_on_gets_the_files_prompt(agent_on, expected):
    text = _instructions(_deps(attachment_agent_on=agent_on, analyzer_files_on=True))
    assert text.startswith(f"{getattr(rr, expected).strip()}\n\n{rr.inject_today()}")


@pytest.mark.parametrize(
    ("off_name", "on_name"),
    [
        ("SYSTEM_PROMPT", "SYSTEM_PROMPT_ANALYZER_FILES"),
        ("SYSTEM_PROMPT_ATTACHMENT_AGENT", "SYSTEM_PROMPT_ATTACHMENT_AGENT_ANALYZER_FILES"),
    ],
)
def test_the_files_prompt_differs_only_by_the_paragraph(off_name, on_name):
    off, on = getattr(rr, off_name), getattr(rr, on_name)
    anchor = rr.CHECK_REPORTS_ANCHOR
    assert rr._PROMPT_TAIL.count(anchor) == 1
    assert on == off.replace(anchor, anchor + rr.ANALYZER_FILES_GUIDANCE, 1)
    assert on.count(rr.ANALYZER_FILES_GUIDANCE) == 1
    # Inside the CheckPriorReports section, closing its guidance.
    assert _section(on).endswith(anchor + rr.ANALYZER_FILES_GUIDANCE)


def test_the_paragraph_says_what_the_owner_asked():
    g = rr.ANALYZER_FILES_GUIDANCE
    assert "earlier files (`kind=attachment`)" in g
    assert "an earlier search already read" in g
    assert "name that file's WI-N in `attached_wis`" in g
    assert "even with 3 or fewer reports" in g
    assert "the check reads it" in g
    assert 'CheckPriorReports(target_wi="WI-3", attached_wis=["WI-1"])' in g
    assert "The files attached to this message reach the check by themselves" in g
    assert "{" not in g  # no placeholder left for _assemble_prompt to fill


def test_a_file_named_in_attached_wis_resolves_with_few_reports():
    ctx = SimpleNamespace(deps=SimpleNamespace(wi_alias_map={1: "file-1", 3: "rep-3"}))
    value = CheckPriorReports(task_label="فسخ الإيجار", target_wi="WI-3", attached_wis=["WI-1"])
    out = rr._validate_and_resolve_dispatch(ctx, value)
    assert (out.target_item_id, out.attached_item_ids) == ("rep-3", ["file-1"])


# --------------------------------------------------------------------------- #
# D6 — the panel's labels (every prompt, not flagged)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("name", _ALL_PROMPTS)
def test_panel_answer_rule_names_both_label_forms(name):
    prompt = getattr(rr, name)
    line = next(
        ln for ln in prompt.splitlines()
        if ln.startswith("- A reply may also END with `〔[نظام] أسئلة المتابعة المعروضة")
    )
    assert "«السؤال من ريحان: …» / «الجواب من المستخدم: …» pairs" in line
    assert "(older messages: «س: …» / «ج: …»)" in line
    assert "the question is ours, the answer is the user's" in line
    assert "sometimes with files attached" in line
    assert "deep_search → `CheckPriorReports` with the tag's WI-N" in line


# --------------------------------------------------------------------------- #
# run_router plumbing
# --------------------------------------------------------------------------- #


class _Span:
    def __enter__(self) -> "_Span":
        return self

    def __exit__(self, *_a: Any) -> bool:
        return False

    def record_run(self, *_a: Any, **_k: Any) -> None:
        pass

    def set(self, **_k: Any) -> None:
        pass

    def set_outcome(self, *_a: Any) -> None:
        pass


def test_run_router_puts_the_flag_on_router_deps(monkeypatch):
    seen: list[rr.RouterDeps] = []
    stages: list[dict] = []

    async def _fake_run(_q: str, *, deps: rr.RouterDeps, **_k: Any) -> Any:
        seen.append(deps)
        return SimpleNamespace(
            output=ChatResponse(message="رد قصير كافٍ للاختبار هنا."),
            usage=lambda: SimpleNamespace(requests=1, output_tokens=1),
        )

    def _stage(*_a: Any, **kwargs: Any) -> _Span:
        stages.append(kwargs)
        return _Span()

    monkeypatch.setattr(rr.router_agent, "run", _fake_run)
    monkeypatch.setattr(rr, "track_stage", _stage)
    common = dict(
        question="س", supabase=None, user_id=USER, conversation_id=CONVO, case_id=None,
        case_memory_md=None, case_metadata=None, user_preferences=None, message_history=[],
    )
    asyncio.run(rr.run_router(**common, analyzer_files_on=True))
    asyncio.run(rr.run_router(**common))
    assert [d.analyzer_files_on for d in seen] == [True, False]
    assert [s["analyzer_files"] for s in stages] == [True, False]
