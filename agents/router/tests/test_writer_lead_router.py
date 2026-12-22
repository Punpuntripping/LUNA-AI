"""The router while the writer planner owns all writing (writer_lead_drafts.md §3.4,
§3.8), and that nothing changes while the feature is off."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

import agents.router.router as router
import agents.utils.writer_lead_flags as flags
from agents.router.context import _load_workspace_item_summaries
from agents.writer_planner.lead.tests.fake_db import FakeDB
from agents.writer_planner.lead.tests.kit import CONV, USER, three_drafts


def _run(monkeypatch, db, *, on: bool, call=None):
    seen = []

    def model(_messages, info):
        seen.append(info)
        if call and len(seen) == 1:
            return ModelResponse(parts=[ToolCallPart(call, "{}")])
        name = next(t.name for t in info.output_tools if "Dispatch" in t.name or "dispatch" in t.name)
        return ModelResponse(parts=[ToolCallPart(name, {
            "agent_family": "writing", "task_label": "مذكرة", "subtype": "memo", "target_wi": "WI-4"})])

    token = flags._TURN_ON.set(on)
    try:
        items, _ = _load_workspace_item_summaries(db, CONV, USER)
        with router.router_agent.override(model=FunctionModel(model)):
            asyncio.run(router.run_router(
                question="اختصرها", supabase=db, user_id=USER, conversation_id=CONV, case_id=None,
                case_memory_md=None, case_metadata=None, user_preferences=None, message_history=[],
                workspace_item_summaries=items,
            ))
    finally:
        flags._TURN_ON.reset(token)
    return seen


def test_on_everything_about_a_document_goes_to_writing(monkeypatch):
    info = _run(monkeypatch, FakeDB(workspace_items=three_drafts()), on=True)[0]
    tools = {t.name for t in info.function_tools}
    assert not tools & {"edit_artifact", "summarize_artifact"}
    assert "edit_artifact" not in info.instructions and "summarize_artifact" not in info.instructions
    assert "Everything about a document we wrote goes to writing" in info.instructions
    assert "مسودة سابقة: المسودة 1 من المستند نفسه. الأحدث WI-4." in info.instructions
    assert "المسودة 3 من 3 (الأحدث)، تصحيح الاسم. رد على مطالبتين" in info.instructions


def test_off_is_todays_router(monkeypatch):
    db = FakeDB(migrated=False, workspace_items=three_drafts())
    info = _run(monkeypatch, db, on=False)[0]
    tools = {t.name for t in info.function_tools}
    assert {"edit_artifact", "summarize_artifact"} <= tools
    assert "المسودة" not in info.instructions.split("<workspace_items>")[1]
    assert router._SYSTEM_PROMPTS[(False, False)].strip() in info.instructions


@pytest.mark.parametrize("key", sorted(router._SYSTEM_PROMPTS))
def test_the_variant_builds_from_every_prompt(key):
    built = router._writer_lead_prompt(key)
    assert built and len(built) < len(router._SYSTEM_PROMPTS[key])
    deps = SimpleNamespace(attachment_agent_on=key[0], analyzer_files_on=key[1], writer_lead_on=False)
    assert router.inject_system_prompt(SimpleNamespace(deps=deps)) == router._SYSTEM_PROMPTS[key].strip()

