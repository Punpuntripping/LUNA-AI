"""The writer planner and the writer read the «بحث شامل» family relation.

A merged «بحث شامل» answer (``metadata.subtype='extended_synthesis'``) and the
reports it merged (``metadata.children``) get one code-written line each from
``shared/workspace/merge_family.py``:

- ``load_writer_planner_context`` puts the line FIRST in each member's summary,
  so the planner's 500-character cut keeps it (``<prior_artifacts>``);
- the planner's instructions explain the line, only when one is shown;
- ``build_analyzed_items_direct`` carries it onto ``AnalyzedItem.family_line``
  and the writer reads it in the item's header (``family="…"``), never in the
  body it drafts from, with a one-line note above the package;
- with no family, nothing changes.

Plain pytest (no pytest-asyncio): coroutines run under ``asyncio.run``.
"""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from agents.models import WorkspaceItemSnapshot
from agents.writer.models import AnalyzedItem, WriterPackage, WriterStyle
from agents.writer.prompts import (
    _MERGE_FAMILY_NOTE as WRITER_NOTE,
    _PACKAGE_PREAMBLE_AR,
    render_package_for_system_prompt,
)
from agents.writer_planner import walkers
from agents.writer_planner.deps import build_writer_planner_deps
from agents.writer_planner.prompts import (
    _MERGE_FAMILY_NOTE as PLANNER_NOTE,
    _render_attached_items,
    _render_prior_artifacts,
    build_writer_planner_instructions,
)
from backend.app.services.masking_service import reset_active_codec, set_active_codec
from backend.app.services.writer_planner_context import load_writer_planner_context
from shared.files.tests.user_files_fake import FakeSupabase
from shared.privacy import PrivacyCodec
from shared.workspace.merge_family import FAMILY_COLUMNS, family_lines, with_family_line

USER = "11111111-1111-1111-1111-111111111111"
CONV = "cccccccc-0000-0000-0000-000000000001"
MERGED, R3, R4, R5 = "item-merged", "item-r3", "item-r4", "item-r5"
ATT, NOTE = "item-att", "item-note"

LONG_SUMMARY = "ملخص تقرير طويل يشرح المسألة " * 80    # ≈ 2,300 chars, like a real one
REAL_ID = "5012349876"                                 # a ≥8-digit identifier the codec masks


def _row(item_id: str, wi_seq: int, minute: int, *, kind: str = "agent_search",
         metadata: dict | None = None, summary: str = LONG_SUMMARY) -> dict:
    return {
        "item_id": item_id, "user_id": USER, "conversation_id": CONV, "kind": kind,
        "wi_seq": wi_seq, "title": f"عنوان {wi_seq}", "summary": summary,
        "content_md": f"نص البند {wi_seq} [1]", "word_count": 300,
        "metadata": metadata or {}, "created_at": f"2026-11-28T10:{minute:02d}:00+00:00",
        "deleted_at": None,
    }


def _family_rows() -> list[dict]:
    """Attachment WI-1, note WI-2, reports WI-3..5, merged WI-6 (newest).

    The merger lists its reports out of WI order, as it does live."""
    return [
        _row(ATT, 1, 1, kind="attachment", metadata={"doc_type": "judgment"}),
        _row(NOTE, 2, 2, kind="note"),
        _row(R3, 3, 3, metadata={"subtype": "legal_synthesis"}),
        _row(R4, 4, 4, metadata={"subtype": "legal_synthesis"}),
        _row(R5, 5, 5, metadata={"subtype": "legal_synthesis"}),
        _row(MERGED, 6, 6, metadata={"subtype": "extended_synthesis", "children": [R4, R5, R3]}),
    ]


def _plain_rows() -> list[dict]:
    """The same conversation with no «بحث شامل»: three ordinary reports."""
    return [
        _row(ATT, 1, 1, kind="attachment", metadata={"doc_type": "judgment"}),
        _row(NOTE, 2, 2, kind="note"),
        _row(R3, 3, 3, metadata={"subtype": "legal_synthesis"}),
        _row(R4, 4, 4, metadata={"subtype": "legal_synthesis"}),
    ]


def _db(rows: list[dict]) -> FakeSupabase:
    return FakeSupabase(triggers=False, workspace_items=rows)


def _item_selects(sb: FakeSupabase) -> list[str]:
    return [cols for table, cols in sb.selects if table == "workspace_items"]


EXPECTED = family_lines(_family_rows())   # the helper's own lines for these rows


def _deps(supabase, *, prior=None, attached=None):
    return build_writer_planner_deps(
        supabase=supabase, user_id=USER, conversation_id=CONV, intent="اكتب مذكرة",
        prior_artifacts=prior or [], attached_items=attached or [],
        style=WriterStyle(detail_level="medium", tone="formal"),
    )


# ── the fixture itself ──────────────────────────────────────────────────────


def test_fixture_is_one_family_of_four():
    assert set(EXPECTED) == {MERGED, R3, R4, R5}
    assert all(line.startswith("〔[نظام]") for line in EXPECTED.values())


# ── prior_artifacts: load_writer_planner_context ────────────────────────────


def test_loader_puts_the_line_first_in_each_member_summary():
    sb = _db(_family_rows())
    views = asyncio.run(load_writer_planner_context(sb, USER, CONV))
    by_id = {v.item_id: v for v in views}
    for item_id, line in EXPECTED.items():
        assert by_id[item_id].summary == with_family_line(LONG_SUMMARY, line)
        assert by_id[item_id].summary.startswith(line + "\n")
    # Non-members, and every other field, as before.
    assert by_id[ATT].summary == LONG_SUMMARY and by_id[NOTE].summary == LONG_SUMMARY
    assert by_id[ATT].doc_type == "judgment"
    assert by_id[MERGED].title == "عنوان 6" and by_id[MERGED].wi_seq == 6
    # Under the limit the loader's own rows resolve the families: one read.
    assert len(_item_selects(sb)) == 1
    assert "subtype:metadata->>subtype" in _item_selects(sb)[0]
    assert "children:metadata->children" in _item_selects(sb)[0]


def test_loader_at_the_limit_reads_the_families_on_their_own():
    """Newest 2 of 6 rows: the merged item's reports are cut off from the list,
    yet its line still names all three of them."""
    sb = _db(_family_rows())
    views = asyncio.run(load_writer_planner_context(sb, USER, CONV, limit=2))
    assert [v.item_id for v in views] == [MERGED, R5]
    assert views[0].summary.startswith(EXPECTED[MERGED] + "\n")
    assert views[1].summary.startswith(EXPECTED[R5] + "\n")
    assert _item_selects(sb)[1] == FAMILY_COLUMNS


def test_loader_family_read_failure_means_no_line():
    class _FailingFamilyRead(FakeSupabase):
        def table(self, name):
            q = super().table(name)
            real_select = q.select

            def select(cols="*", count=None):
                if cols == FAMILY_COLUMNS:
                    raise RuntimeError("boom")
                return real_select(cols, count)

            q.select = select
            return q

    sb = _FailingFamilyRead(triggers=False, workspace_items=_family_rows())
    views = asyncio.run(load_writer_planner_context(sb, USER, CONV, limit=2))
    assert [v.summary for v in views] == [LONG_SUMMARY, LONG_SUMMARY]


def test_loader_without_a_family_leaves_every_summary_as_stored():
    sb = _db(_plain_rows())
    views = asyncio.run(load_writer_planner_context(sb, USER, CONV))
    assert {v.item_id: v.summary for v in views} == {r["item_id"]: r["summary"] for r in _plain_rows()}
    assert len(_item_selects(sb)) == 1


# ── the planner's render: the line survives the 500-char cut ────────────────


def _rendered_summary(block: str) -> str:
    return block.split("    summary: ", 1)[1]


def test_prior_artifacts_render_keeps_the_line_through_the_cut():
    views = asyncio.run(load_writer_planner_context(_db(_family_rows()), USER, CONV))
    merged = next(v for v in views if v.item_id == MERGED)
    block = _render_prior_artifacts([merged])
    shown = _rendered_summary(block)
    assert len(shown) <= 500 and shown.endswith("…")     # the summary WAS cut
    assert shown.startswith(EXPECTED[MERGED] + "\n")       # …and the line is intact


def test_attached_items_render_keeps_the_line_through_the_cut():
    """The orchestrator prefixes attached items' summaries the same way."""
    snap = WorkspaceItemSnapshot(
        item_id=R3, kind="agent_search", title="تقرير", word_count=300, wi_seq=3,
        summary=with_family_line(LONG_SUMMARY, EXPECTED[R3]), content_md="",
    )
    shown = _rendered_summary(_render_attached_items([snap]))
    assert len(shown) <= 500 and shown.startswith(EXPECTED[R3] + "\n")


def test_the_line_passes_the_codec_unchanged():
    views = asyncio.run(load_writer_planner_context(_db(_family_rows()), USER, CONV))
    merged = next(v for v in views if v.item_id == MERGED)
    view = dataclasses.replace(merged, summary=with_family_line(f"هوية {REAL_ID}", EXPECTED[MERGED]))
    token = set_active_codec(PrivacyCodec(enabled=True))
    try:
        block = _render_prior_artifacts([view])
    finally:
        reset_active_codec(token)
    assert REAL_ID not in block                    # the codec is on…
    assert _rendered_summary(block).startswith(EXPECTED[MERGED] + "\n")  # …and left the line alone


# ── the planner's note ──────────────────────────────────────────────────────


def test_planner_note_explains_the_line_once_above_the_lists():
    views = asyncio.run(load_writer_planner_context(_db(_family_rows()), USER, CONV))
    text = build_writer_planner_instructions(_deps(None, prior=views))
    assert text.count(PLANNER_NOTE) == 1
    assert text.index("# User context items") < text.index(PLANNER_NOTE) < text.index("<attached_items>")


def test_planner_note_also_follows_an_attached_family_member():
    snap = WorkspaceItemSnapshot(
        item_id=MERGED, kind="agent_search", title="جواب مدمج", word_count=900, wi_seq=6,
        summary=with_family_line(LONG_SUMMARY, EXPECTED[MERGED]), content_md="",
    )
    assert PLANNER_NOTE in build_writer_planner_instructions(_deps(None, attached=[snap]))


def test_planner_note_names_every_opening_the_helper_writes():
    """If the helper's wording drifts, the note's detection must be updated too."""
    from agents.writer_planner.prompts import _FAMILY_LINE_OPENINGS
    from shared.workspace.merge_family import FILES_OPENING, file_line

    openings = {line.split(":", 1)[0] + ":" for line in EXPECTED.values()}
    assert openings | {FILES_OPENING} == set(_FAMILY_LINE_OPENINGS)
    assert file_line([1]).startswith(FILES_OPENING)
    for opening in _FAMILY_LINE_OPENINGS:
        assert opening in PLANNER_NOTE


def test_planner_instructions_without_a_family_carry_no_note():
    views = asyncio.run(load_writer_planner_context(_db(_plain_rows()), USER, CONV))
    text = build_writer_planner_instructions(_deps(None, prior=views))
    assert PLANNER_NOTE not in text and "〔[نظام]" not in text


# ── the writer: AnalyzedItem.family_line, filled by the walker ──────────────


def _walk(sb: FakeSupabase, selected: list[str], monkeypatch) -> list[AnalyzedItem]:
    async def no_refs(_sb, _ids):
        return {}

    async def no_bodies(_ids, _index, _deps, _roles=None):
        return {}

    monkeypatch.setattr(walkers, "_fetch_used_refs_for_items", no_refs)
    monkeypatch.setattr(walkers, "_attachment_bodies", no_bodies)
    return asyncio.run(walkers.build_analyzed_items_direct(
        selected_ids=selected, role_assignments={i: "source" for i in selected}, deps=_deps(sb),
    ))


def test_walker_carries_the_relation_onto_each_selected_member(monkeypatch):
    sb = _db(_family_rows())
    items = {ai.item_id: ai for ai in _walk(sb, [MERGED, R3, ATT], monkeypatch)}
    assert items[MERGED].family_line == EXPECTED[MERGED]
    assert items[R3].family_line == EXPECTED[R3]
    assert items[ATT].family_line == ""
    # Never inside the body the writer drafts from.
    for ai in items.values():
        assert "〔[نظام]" not in ai.body_md
    assert items[MERGED].body_md == "نص البند 6 [1]"
    # One family read on top of the item fetch.
    assert _item_selects(sb).count(FAMILY_COLUMNS) == 1


def test_walker_reads_no_family_when_no_report_is_selected(monkeypatch):
    sb = _db(_family_rows())
    items = _walk(sb, [ATT, NOTE], monkeypatch)
    assert [ai.family_line for ai in items] == ["", ""]
    assert FAMILY_COLUMNS not in _item_selects(sb)


def test_walker_family_read_failure_means_no_line(monkeypatch):
    sb = _db(_family_rows())
    monkeypatch.setattr(walkers, "load_family_lines", lambda *a, **k: {})
    items = _walk(sb, [MERGED, R3], monkeypatch)
    assert [ai.family_line for ai in items] == ["", ""]


def test_walker_without_a_family_builds_items_as_before(monkeypatch):
    items = _walk(_db(_plain_rows()), [R3, R4], monkeypatch)
    assert [ai.family_line for ai in items] == ["", ""]


def test_analyzed_item_family_line_round_trips_and_defaults_empty():
    ai = AnalyzedItem(item_id="x", title="t", kind="agent_search", role="source", need="full",
                      body_md="b", word_count_before=1, word_count_after=1, family_line=EXPECTED[R4])
    assert AnalyzedItem.model_validate(ai.model_dump()).family_line == EXPECTED[R4]
    old = ai.model_dump()
    old.pop("family_line")
    assert AnalyzedItem.model_validate(old).family_line == ""


# ── the writer's render: header attribute + note ────────────────────────────


def _ai(item_id: str, wi_seq: int, family_line: str = "", *, kind: str = "agent_search") -> AnalyzedItem:
    return AnalyzedItem(
        item_id=item_id, wi_seq=wi_seq, title=f"عنوان {wi_seq}", kind=kind, role="source",
        need="full", body_md=f"نص البند {wi_seq} [1]", word_count_before=3, word_count_after=3,
        resolved_refs_md="[1] نظام العمل — المادة 77", family_line=family_line,
    )


def _package(*items: AnalyzedItem) -> WriterPackage:
    return WriterPackage(
        intent_ar="اكتب مذكرة.", subtype="memo", edit_mode="fresh", plan_md="",
        analyzed_items=list(items), templates=[], style=WriterStyle(detail_level="medium", tone="formal"),
    )


def test_writer_reads_the_relation_in_the_item_header_not_the_body():
    out = render_package_for_system_prompt(_package(
        _ai(MERGED, 6, EXPECTED[MERGED]), _ai(R3, 3, EXPECTED[R3]), _ai(ATT, 1, kind="attachment"),
    ))
    assert f'<source kind="agent_search" wi="WI-6" family="{EXPECTED[MERGED]}" need="full">' in out
    assert f'<source kind="agent_search" wi="WI-3" family="{EXPECTED[R3]}" need="full">' in out
    assert '<source kind="attachment" wi="WI-1" need="full">' in out
    # Each line appears exactly once — in its header, not again in a body.
    assert out.count(EXPECTED[MERGED]) == 1 and out.count(EXPECTED[R3]) == 1
    # The note sits between the preamble and the package, once.
    assert out.count(WRITER_NOTE) == 1
    assert out.index(_PACKAGE_PREAMBLE_AR) < out.index(WRITER_NOTE) < out.index("<package>")


def test_writer_header_passes_the_codec_unchanged():
    item = _ai(MERGED, 6, EXPECTED[MERGED]).model_copy(update={"body_md": f"هوية {REAL_ID}"})
    token = set_active_codec(PrivacyCodec(enabled=True))
    try:
        out = render_package_for_system_prompt(_package(item))
    finally:
        reset_active_codec(token)
    assert REAL_ID not in out
    assert f'family="{EXPECTED[MERGED]}"' in out


@pytest.mark.parametrize("items", [
    [("r", 3), ("s", 4)],
    [("a", 1)],
])
def test_writer_render_without_a_family_has_no_attribute_and_no_note(items):
    out = render_package_for_system_prompt(_package(*[_ai(i, s) for i, s in items]))
    assert "family=" not in out and WRITER_NOTE not in out
    assert out.startswith(_PACKAGE_PREAMBLE_AR + "\n<package>")


# ── the files a report cited, on the same line ──────────────────────────────

from shared.workspace import merge_family as mf  # noqa: E402

FILE_M = "〔[نظام] «بحث شامل»: جواب واحد يدمج التقارير WI-3، WI-4، WI-5 — هي مصادره. استند إلى الملف WI-1.〕"
FILE_R3 = "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-4، WI-5 في الجواب المدمج WI-6. استند إلى الملف WI-1.〕"
FILE_ONLY = "〔[نظام] استند إلى الملف WI-1.〕"


@pytest.fixture
def cited(monkeypatch):
    """The file-refs read (its query is pinned in shared/workspace/tests): every
    report asked about cited WI-1; records what was asked."""
    calls: list[dict] = []

    def fake(_sb, report_ids, *, user_id, conversation_id):
        ids = list(report_ids)
        calls.append({"ids": ids, "user_id": user_id, "conversation_id": conversation_id})
        return {i: (1,) for i in ids}

    monkeypatch.setattr(mf, "load_cited_files", fake)
    return calls


def test_loader_names_the_cited_file_in_each_report_summary(cited):
    views = {v.item_id: v for v in asyncio.run(load_writer_planner_context(_db(_family_rows()), USER, CONV))}
    assert views[MERGED].summary.startswith(FILE_M + "\n")
    assert views[R3].summary.startswith(FILE_R3 + "\n")
    assert views[ATT].summary == LONG_SUMMARY and views[NOTE].summary == LONG_SUMMARY
    [call] = cited
    assert sorted(call["ids"]) == sorted([MERGED, R3, R4, R5])        # the reports only
    assert call["user_id"] == USER and call["conversation_id"] == CONV
    # Through the 500-char cut, the whole line survives.
    shown = _rendered_summary(_render_prior_artifacts([views[MERGED]]))
    assert shown.startswith(FILE_M + "\n")


def test_loader_at_the_limit_asks_for_the_shown_reports_only(cited):
    views = asyncio.run(load_writer_planner_context(_db(_family_rows()), USER, CONV, limit=2))
    assert [v.item_id for v in views] == [MERGED, R5]
    assert views[0].summary.startswith(FILE_M + "\n")
    [call] = cited
    assert call["ids"] == [MERGED, R5]


def test_loader_plain_report_gets_the_file_only_line_and_the_note(cited):
    views = asyncio.run(load_writer_planner_context(_db(_plain_rows()), USER, CONV))
    by_id = {v.item_id: v for v in views}
    assert by_id[R3].summary == with_family_line(LONG_SUMMARY, FILE_ONLY)
    text = build_writer_planner_instructions(_deps(None, prior=views))
    assert text.count(PLANNER_NOTE) == 1
    assert "names the user's file(s) that report relied on" in PLANNER_NOTE


def test_loader_no_file_in_the_conversation_asks_nothing(cited):
    # Reports only (a note, a file — any numbered item besides reports — could be cited).
    rows = [r for r in _plain_rows() if r["kind"] == "agent_search"]
    views = asyncio.run(load_writer_planner_context(_db(rows), USER, CONV))
    assert cited == []
    assert {v.item_id: v.summary for v in views} == {r["item_id"]: r["summary"] for r in rows}


def test_walker_line_names_the_file_for_the_selected_reports(cited, monkeypatch):
    items = {ai.item_id: ai for ai in _walk(_db(_family_rows()), [MERGED, R3, ATT], monkeypatch)}
    assert items[MERGED].family_line == FILE_M
    assert items[R3].family_line == FILE_R3
    assert items[ATT].family_line == ""
    [call] = cited
    assert call["ids"] == [MERGED, R3]
    assert "〔[نظام]" not in items[MERGED].body_md


def test_writer_reads_a_file_only_line_in_the_header_with_the_note():
    out = render_package_for_system_prompt(_package(
        _ai(R3, 3, FILE_ONLY), _ai(ATT, 1, kind="attachment"),
    ))
    assert f'<source kind="agent_search" wi="WI-3" family="{FILE_ONLY}" need="full">' in out
    assert out.count(WRITER_NOTE) == 1
    # The guard covers the file's WI-N too, and the note says which item it is.
    assert "Never copy the note, or the WI-N it names, into the document." in WRITER_NOTE
    assert "«استند إلى الملف WI-N» (or «الملفات …») in it names the user's document(s)" in WRITER_NOTE
