"""Follow-ups to the system line (shared/workspace/merge_family.py), 2026-11-28.

- A report whose summary is not written yet still says so in ``<prior_searches>``
  (planner and responder): the system line alone used to read as a summary.
- The compactor keeps the system line whole outside its 600-char summary cut,
  and is told what the line means — only when one is present.
- The writer planner's plan lists the searches the draft rests on, and between a
  «بحث شامل»'s merged answer and its reports it selects the merged answer only,
  unless the user asks otherwise.

Plain pytest (CI). All text invented.
"""
from __future__ import annotations

import pytest

from agents.deep_search_v4.planner import prompts as pp
from agents.deep_search_v4.planner.models import PriorSearchSummary
from agents.memory.convo_compactor import prompts as cp
from agents.responder import prompts as rp
from agents.writer_planner import prompts as wp

LINE = "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-4 في الجواب المدمج WI-6. استند إلى الملف WI-1.〕"
PENDING = "(summary is being generated — may not be available yet)"


def _ps(summary: str) -> PriorSearchSummary:
    return PriorSearchSummary(
        item_id="r3", wi_seq=3, title="عنوان", describe_query="سؤال",
        summary=summary, confidence="high", created_at="",
    )


@pytest.fixture(autouse=True)
def _no_codec(monkeypatch):
    import backend.app.services.masking_service as ms

    monkeypatch.setattr(ms, "active_codec", lambda: None)


# ── The pending note survives the system line ────────────────────────────────


@pytest.mark.parametrize("render", [pp._render_prior_searches, rp._render_prior_searches])
def test_a_line_alone_still_says_the_summary_is_pending(render) -> None:
    text = render([_ps(LINE)])
    assert f"<summary>{LINE}\n{PENDING}</summary>" in text


@pytest.mark.parametrize("render", [pp._render_prior_searches, rp._render_prior_searches])
def test_a_written_summary_gets_no_pending_note(render) -> None:
    text = render([_ps(f"{LINE}\nملخص مكتوب")])
    assert PENDING not in text and f"<summary>{LINE}\nملخص مكتوب</summary>" in text


@pytest.mark.parametrize("render", [pp._render_prior_searches, rp._render_prior_searches])
def test_no_summary_and_no_line_renders_as_before(render) -> None:
    assert f"<summary>{PENDING}</summary>" in render([_ps("")])


# ── The compactor ─────────────────────────────────────────────────────────────


def _items(summary: str) -> list[dict]:
    return [{"wi_seq": 3, "kind": "agent_search", "title": "تقرير", "summary": summary}]


def test_compactor_keeps_the_line_whole_and_cuts_only_the_summary() -> None:
    body = "س" * 700
    rendered = cp._render_items(_items(f"{LINE}\n{body}"))
    assert rendered.startswith(f"- WI-3 (agent_search) — تقرير\n  {LINE}\n  ")
    summary_part = rendered.split(f"{LINE}\n  ", 1)[1]
    assert summary_part == cp._clip(body, cp._MAX_ITEM_SUMMARY_CHARS)


def test_compactor_is_told_what_the_line_means_only_when_present() -> None:
    with_line = cp.build_user_message([], _items(f"{LINE}\nملخص"))
    assert cp._SYSTEM_LINE_NOTE in with_line
    assert with_line.index("</workspace_items>") < with_line.index(cp._SYSTEM_LINE_NOTE) < with_line.index("<messages>")
    without = cp.build_user_message([], _items("ملخص عادي"))
    assert cp._SYSTEM_LINE_NOTE not in without
    assert without == (
        "<prior_summary>\n(none — this is the first compaction of this conversation)\n</prior_summary>"
        "\n\n<workspace_items>\n- WI-3 (agent_search) — تقرير\n  ملخص عادي\n</workspace_items>"
        "\n\n<messages>\n(no messages)\n</messages>"
    )


def test_compactor_note_says_never_copy_the_markers() -> None:
    assert "never copy these markers" in cp._SYSTEM_LINE_NOTE
    assert "«استند إلى الملف WI-n»" in cp._SYSTEM_LINE_NOTE


# ── The writer planner ────────────────────────────────────────────────────────


def test_the_plan_lists_the_searches_it_rests_on() -> None:
    prompt = wp.WRITER_PLANNER_SYSTEM_PROMPT
    assert "## الأطراف" in prompt
    order = [prompt.index(h) for h in (
        "## النماذج المقترحة", "## الأطراف", "## البحوث التي سأعتمد عليها", "## ما سيتضمنه المستند",
    )]
    assert order == sorted(order)
    assert "lists every search report (`kind=agent_search`) in\n`selected_wis`" in prompt
    assert "follows the user's request first, then your judgment." in prompt


def test_between_a_merged_answer_and_its_reports_the_merged_answer_only() -> None:
    note = wp._MERGE_FAMILY_NOTE
    assert "Between them, select the merged item only" in note
    assert "only when the user asks for them or names one, and then follow the user" in note
    assert "dropped" not in note  # no exception of the planner's own any more
