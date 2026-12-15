"""A pinned text whose regulation is a draft carries the draft line (owner 2026-12-15).

The planner already reads «تنبيه: هذا النص ليس نظامًا ساريًا» in the tool's reply;
before this, ``render_pins_block`` dropped it, so the ``statute_articles`` block the
search agents and the aggregator read had none. Now the draft line sits under the
text's heading — in the block, on the card, and after a pause. Synthetic text only.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from pydantic_ai.messages import ModelRequest, ToolReturnPart

import agents.tool_repository.completion_search_tool as tool
from agents.completion_search.models import Pin
from agents.completion_search.tests.test_planner_tool import Deps
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR
from shared.workspace.tests.test_pinned_texts import CardDb

LINE = f"**حالة النظام:** {DRAFT_CONSULTATION_LABEL_AR}"
DRAFT_TITLE = "المادة 3 من نظام التجربة المقترح"
LAW_TITLE = "المادة 56 من نظام المعاملات المدنية"


class _Regs:
    def __init__(self, db: "Db") -> None:
        self.db, self.ids = db, []

    def select(self, _cols):
        return self

    def in_(self, _col, ids):
        self.ids = list(ids)
        return self

    def execute(self):
        self.db.status_reads += 1
        return SimpleNamespace(data=[
            {"id": i, "status_class": self.db.statuses[i]} for i in self.ids if i in self.db.statuses
        ])


class Db(CardDb):
    """The card table, plus ``regulations_v2`` for the status read."""

    def __init__(self, statuses: dict[str, str]) -> None:
        super().__init__()
        self.statuses, self.status_reads = statuses, 0

    def table(self, name: str):
        return _Regs(self) if name == "regulations_v2" else super().table(name)


def _pins() -> list[Pin]:
    return [
        Pin(key="article:d3", source_type="article", title=DRAFT_TITLE, text="نص مشروع لم يصدر.",
            confidence="high", regulation_id="reg-draft", article_id="d3", article_number="3"),
        Pin(key="article:c56", source_type="article", title=LAW_TITLE, text="نص المادة السادسة والخمسين.",
            confidence="high", regulation_id="reg-civil", article_id="c56", article_number="56"),
    ]


def _pinned() -> Deps:
    deps = Deps(supabase=Db({"reg-draft": "consultation_ended", "reg-civil": "in_force"}))
    asyncio.run(tool._pin(deps, _pins(), caller="deep_planner", decode=None))
    return deps


def test_the_block_puts_the_draft_line_under_the_drafts_heading_only():
    deps = _pinned()
    assert deps.supabase.status_reads == 1          # one batched read for every pin
    records = list(deps._turn_pins.values())
    assert [r["status"] for r in records] == [DRAFT_CONSULTATION_LABEL_AR, ""]
    block = tool.render_pins_block(records)
    assert f"## نص {DRAFT_TITLE}\n\n{LINE}\n\nنص مشروع لم يصدر." in block
    # The law in force is byte-identical to before.
    assert f"## نص {LAW_TITLE}\n\nنص المادة السادسة والخمسين." in block
    assert block.count("حالة النظام") == 1


def test_the_card_shows_and_keeps_the_draft_line():
    deps = _pinned()
    card = deps.supabase.card
    draft, law = card["metadata"]["entries"]
    assert draft["status"] == DRAFT_CONSULTATION_LABEL_AR and "status" not in law
    assert f"## {DRAFT_TITLE}\n\n{LINE}\n\nنص مشروع لم يصدر." in card["content_md"]
    assert f"## {LAW_TITLE}\n\nنص المادة السادسة والخمسين." in card["content_md"]


def _history(deps: Deps) -> list:
    tags = " ".join(f"[P-{r['short_id']}]" for r in deps._turn_pins.values())
    return [ModelRequest(parts=[ToolReturnPart(tool_name="complete_search", content=tags, tool_call_id="t1")])]


def test_after_a_pause_the_rebuilt_pin_keeps_the_draft_line():
    first = _pinned()
    fresh = Deps(supabase=first.supabase)
    pins = asyncio.run(tool.collect_turn_pins(fresh, _history(first)))
    assert [(p["title"], p["status"]) for p in pins] == [
        (DRAFT_TITLE, DRAFT_CONSULTATION_LABEL_AR), (LAW_TITLE, ""),
    ]
    assert LINE in tool.render_pins_block(pins)


def test_a_card_written_before_the_line_existed_is_read_again():
    first = _pinned()
    for entry in first.supabase.card["metadata"]["entries"]:
        entry.pop("status", None)                   # as every card before 2026-12-15
    fresh = Deps(supabase=first.supabase)
    reads = first.supabase.status_reads
    pins = asyncio.run(tool.collect_turn_pins(fresh, _history(first)))
    assert [p["status"] for p in pins] == [DRAFT_CONSULTATION_LABEL_AR, ""]
    assert first.supabase.status_reads == reads + 1


def test_an_unreadable_status_is_no_line_and_the_pin_still_lands():
    deps = Deps(supabase=CardDb())                  # no regulations_v2: the read fails
    asyncio.run(tool._pin(deps, _pins(), caller="deep_planner", decode=None))
    assert [r["status"] for r in deps._turn_pins.values()] == ["", ""]
    assert "حالة النظام" not in tool.render_pins_block(deps._turn_pins.values())
    assert len(deps.supabase.card["metadata"]["entries"]) == 2
