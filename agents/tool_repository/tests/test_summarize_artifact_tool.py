"""The router's ``summarize_artifact`` tool (editor_summarize.md D2/D3).

Same gates as ``edit_artifact``; on success the new copy's alias + card go
into the deps and a ``workspace_item_created`` event is queued.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

import agents.artifact_editor.summarize as sm
import shared.quota as quota
from agents.artifact_editor.agent import EditorResult
from agents.artifact_editor.length import Length
from agents.tool_repository import edit_artifact as ea

SOURCE = "11111111-1111-1111-1111-111111111111"
NEW = "33333333-3333-3333-3333-333333333333"
USER = "22222222-2222-2222-2222-222222222222"


class _CaptureAgent:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self, fn=None, **_kw):
        def deco(f):
            self.tools[f.__name__] = f
            return f
        return deco(fn) if fn else deco


@pytest.fixture
def paid(monkeypatch):
    state = SimpleNamespace(allowed=True)

    async def fake_access(_sb, _uid):
        return SimpleNamespace(allowed=state.allowed,
                               event_payload=lambda f: {"feature": f})

    monkeypatch.setattr(quota, "paid_feature_access", fake_access)
    return state


@pytest.fixture
def summarizer(monkeypatch):
    calls: list[dict] = []
    state = SimpleNamespace(outcome=None)

    async def fake(_sb, **kw):
        calls.append(kw)
        return state.outcome

    monkeypatch.setattr(sm, "run_artifact_summarizer", fake)
    state.calls = calls
    return state


def _deps():
    return SimpleNamespace(
        supabase=object(), user_id=USER, user_message="لخصها في ٥٠٠٠ حرف",
        conversation_id="c", message_id="m-1", wi_alias_map={3: SOURCE},
        workspace_item_summaries=[], pending_sse_events=[], wi_lock_policy=None,
    )


def _call(deps, target="WI-3", task="لخصها في ٥٠٠٠ حرف", **targets):
    agent = _CaptureAgent()
    ea.register_summarize_artifact(agent)
    fn = agent.tools["summarize_artifact"]
    return asyncio.run(fn(SimpleNamespace(deps=deps), target, task, **targets))


def test_a_new_copy_is_announced_with_counted_lengths(paid, summarizer):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="edited", change_summary="أبقيت الدفوع وحذفت الديباجة."),
        new_item_id=NEW, wi_seq=12, title="مذكرة — نسخة مختصرة",
        kind="agent_writing", subtype="defense_brief",
        before=Length(words=3571, chars=20725, chars_no_spaces=17155),
        after=Length(words=800, chars=4950, chars_no_spaces=4100),
    )
    deps = _deps()
    out = _call(deps, target_chars=5000)

    assert out.startswith("[WI-12] نسخة مختصرة جديدة من WI-3 (الأصل WI-3 لم يتغيّر).")
    assert "الطول قبل: 20725 حرفاً و3571 كلمة — وبعد: 4950 حرفاً و800 كلمة" in out
    assert deps.wi_alias_map[12] == NEW
    assert deps.workspace_item_summaries[-1]["item_id"] == NEW
    assert deps.pending_sse_events == [{
        "type": "workspace_item_created", "item_id": NEW, "kind": "agent_writing",
        "title": "مذكرة — نسخة مختصرة", "created_by": "agent", "subtype": "defense_brief",
    }]
    [call] = summarizer.calls
    assert call["item_id"] == SOURCE and call["task"] == "لخصها في ٥٠٠٠ حرف"
    assert call["user_message"] == "لخصها في ٥٠٠٠ حرف" and call["message_id"] == "m-1"
    assert call["target_chars"] == 5000 and call["target_words"] is None


def test_no_change_reports_the_current_length_and_queues_nothing(paid, summarizer):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="no_change", change_summary="المستند أقصر من المطلوب."),
        before=Length(words=700, chars=4100, chars_no_spaces=3500),
    )
    deps = _deps()
    out = _call(deps)
    assert out == "المستند أقصر من المطلوب.\nطول المستند الحالي (محسوب): 4100 حرفاً و700 كلمة."
    assert deps.pending_sse_events == [] and 12 not in deps.wi_alias_map


def test_failure_is_passed_through(paid, summarizer):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="failed", change_summary="تعذّر الاختصار."),
    )
    deps = _deps()
    assert _call(deps) == "تعذّر الاختصار."
    assert deps.pending_sse_events == []


def test_unknown_alias_is_refused_before_the_summarizer(paid, summarizer):
    out = _call(_deps(), target="WI-99")
    assert "WI-99 غير موجود" in out
    assert summarizer.calls == []


def test_free_plan_is_refused_like_edit_artifact(paid, summarizer):
    paid.allowed = False
    deps = _deps()
    out = _call(deps)
    assert out.startswith("〔[نظام] PLAN LOCK — DELIBERATE, NOT AN ERROR.")
    assert summarizer.calls == []
    assert deps.pending_sse_events == [{"type": "paid_feature_gated", "feature": "writer"}]


def test_the_router_registers_both_editor_tools():
    from agents.router.router import router_agent

    tools = router_agent._function_toolset.tools
    assert "edit_artifact" in tools and "summarize_artifact" in tools


CHIPS = [{"kind": "answer", "label": f"{p}% — نحو 100 حرف",
          "prompt": f"لخّصها إلى {p}% من حجمها الحالي"} for p in (70, 50, 30)]


@pytest.fixture
def asked(monkeypatch):
    calls: list[dict] = []

    def fake(_sb, **kw):
        calls.append(kw)
        return "اسأله عن الحجم.", list(CHIPS)

    monkeypatch.setattr(sm, "size_question", fake)
    return calls


def _no_size_deps():
    deps = _deps()
    deps.user_message = "لخصها"
    deps.pending_next_steps = []
    return deps


def test_no_size_asks_with_chips_and_runs_nothing(paid, summarizer, asked):
    deps = _no_size_deps()
    out = _call(deps, task="لخصها")
    assert out == "اسأله عن الحجم."
    assert deps.pending_next_steps == CHIPS
    assert summarizer.calls == [] and deps.pending_sse_events == []
    assert asked[0]["item_id"] == SOURCE and asked[0]["user_id"] == USER


def test_the_gate_comes_before_the_size_question(paid, summarizer, asked):
    paid.allowed = False
    deps = _no_size_deps()
    _call(deps, task="لخصها")
    assert asked == [] and deps.pending_next_steps == []


def test_a_size_in_the_raw_message_is_not_borrowed(paid, summarizer, asked):
    # «اختصر WI-1 إلى 3000 حرف ولخص WI-3»: WI-3's task names no size → ask.
    deps = _no_size_deps()
    deps.user_message = "اختصر WI-1 إلى 3000 حرف ولخص WI-3"
    _call(deps, task="ولخص WI-3")
    assert len(asked) == 1 and summarizer.calls == []


def test_a_size_in_the_task_is_enough(paid, summarizer, asked):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="no_change", change_summary="قصير أصلاً."),
        before=Length(words=10, chars=60, chars_no_spaces=50),
    )
    deps = _no_size_deps()
    _call(deps, task="لخّصها إلى 50% من حجمها الحالي")
    assert asked == [] and len(summarizer.calls) == 1


def test_a_pinned_share_is_passed_through(paid, summarizer, asked):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="no_change", change_summary="قصير أصلاً."),
        before=Length(words=10, chars=60, chars_no_spaces=50),
    )
    deps = _no_size_deps()
    _call(deps, task="النص", target_percent=50)
    assert asked == []
    assert summarizer.calls[0]["target_percent"] == 50


def test_a_finished_summary_clears_the_size_chips(paid, summarizer, asked):
    summarizer.outcome = sm.SummaryOutcome(
        result=EditorResult(status="edited", change_summary="تم."),
        new_item_id=NEW, wi_seq=12, title="مذكرة — نسخة مختصرة",
        kind="agent_writing", subtype=None,
        before=Length(words=100, chars=600, chars_no_spaces=500),
        after=Length(words=40, chars=240, chars_no_spaces=200),
    )
    deps = _no_size_deps()
    deps.pending_next_steps = list(CHIPS)  # asked earlier in this turn
    _call(deps, task="النص", target_percent=50)
    assert deps.pending_next_steps == []
    assert deps.workspace_item_summaries[-1]["title"] == "مذكرة — نسخة مختصرة"
