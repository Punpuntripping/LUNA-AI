"""«النصوص المثبّتة» — a text from a consultation draft says so (owner 2026-12-15).

The entry stores the draft line under ``status``; the card prints it under the
heading. An in-force entry keeps its exact shape and bytes. An entry stored
before the field existed is read again in one batch. Synthetic text only.
"""
from __future__ import annotations

from types import SimpleNamespace

import shared.workspace.pinned_texts as pt
from shared.library.reg_status import DRAFT_CONSULTATION_LABEL_AR
from shared.workspace.tests.test_pinned_texts import CONV, USER, CardDb, pin

LINE = f"**حالة النظام:** {DRAFT_CONSULTATION_LABEL_AR}"
D3 = pin("article:d3", "المادة 3 من نظام مقترح", "نص مشروع.", regulation_id="reg-d", article_id="d3")
L77 = pin("article:a77", "المادة 77 من نظام العمل", "نص المادة السابعة والسبعين.",
          regulation_id="reg-l", article_id="a77")


def test_the_card_prints_the_line_under_the_drafts_heading_only():
    db = CardDb()
    pt.add_agent_pins(db, user_id=USER, conversation_id=CONV, pins=[D3, L77], by="deep_planner",
                      statuses={"reg-d": DRAFT_CONSULTATION_LABEL_AR})
    draft, law = db.card["metadata"]["entries"]
    assert draft["status"] == DRAFT_CONSULTATION_LABEL_AR
    assert "status" not in law
    md = db.card["content_md"]
    assert f"## المادة 3 من نظام مقترح\n\n{LINE}\n\nنص مشروع." in md
    assert "## المادة 77 من نظام العمل\n\nنص المادة السابعة والسبعين." in md
    assert md.count("حالة النظام") == 1


def test_an_in_force_card_is_byte_identical_to_before():
    with_map, without = CardDb(), CardDb()
    pt.add_agent_pins(with_map, user_id=USER, conversation_id=CONV, pins=[L77], by="deep_planner",
                      statuses={"reg-d": DRAFT_CONSULTATION_LABEL_AR})
    pt.add_agent_pins(without, user_id=USER, conversation_id=CONV, pins=[L77], by="deep_planner")
    assert with_map.card["content_md"] == without.card["content_md"]
    assert with_map.card["metadata"] == without.card["metadata"]


def test_a_later_pin_of_the_same_text_adds_the_line():
    old = pt.entry_from_pin(D3, by="deep_planner")
    new = pt.entry_from_pin(D3, by="writer_planner", status=DRAFT_CONSULTATION_LABEL_AR)
    merged, changed = pt.merge_entries([old], [new])
    assert changed and merged[0]["status"] == DRAFT_CONSULTATION_LABEL_AR


class _Regs:
    def __init__(self, calls: list) -> None:
        self.calls, self.ids = calls, []

    def select(self, _cols):
        return self

    def in_(self, _col, ids):
        self.ids = list(ids)
        return self

    def execute(self):
        self.calls.append(sorted(self.ids))
        rows = {"reg-d": "consultation_ended", "reg-l": "in_force"}
        return SimpleNamespace(data=[{"id": i, "status_class": rows[i]} for i in self.ids if i in rows])


def test_entries_stored_before_the_field_are_read_again_in_one_batch():
    calls: list = []
    supabase = SimpleNamespace(table=lambda name: _Regs(calls))
    stored = [pt.entry_from_pin(D3, by="deep_planner"), pt.entry_from_pin(L77, by="deep_planner")]
    filled = pt.fill_draft_status(supabase, stored)
    assert [e.get("status") for e in filled] == [DRAFT_CONSULTATION_LABEL_AR, None]
    assert calls == [["reg-d", "reg-l"]]
    assert "status" not in stored[0]                   # the input is not mutated
    assert pt.fill_draft_status(supabase, filled[:1]) == filled[:1] and len(calls) == 1
