"""The «بحث شامل» relation reaches every listing the router, the deep_search
planner and the responder read (shared/workspace/merge_family.py).

A merged answer (``metadata.subtype='extended_synthesis'``, ``metadata.children``)
and the reports it merged used to be listed as independent reports. Now each
member's summary OPENS with its code-written relation line — after the content
fallback, the reading corrections and the masking encode — and a conversation
with no «بحث شامل» renders exactly as before.

Sync tests only: CI installs plain pytest, without pytest-asyncio. No network.
All text invented.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import agents.orchestrator as orch
import agents.router.context as rctx
from agents.deep_search_v4.planner import prompts as pp
from agents.deep_search_v4.planner.models import PriorSearchSummary
from agents.models import WorkspaceItemSnapshot
from agents.responder import prompts as rp
from agents.router import router as rr
from agents.utils.reading_corrections import KEY as CORRECTIONS_KEY, with_corrections
from agents.utils.router_context_render import render_router_workspace_summaries
from shared.workspace import merge_family as mf
from shared.workspace.file_refs import FILE_REFS_TABLE

USER = "user-A"
CONVO = "conv-A"


# ── An in-memory workspace_items table ───────────────────────────────────────


def _project(row: dict, columns: str) -> dict:
    """What PostgREST hands back for ``columns``: ``alias:metadata->>key`` /
    ``alias:metadata->key`` become top-level keys, and ``metadata`` itself only
    comes back when it is selected."""
    out = dict(row)
    md = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    plain: set[str] = set()
    for token in (t.strip() for t in columns.split(",")):
        if ":" in token:
            alias, expr = (p.strip() for p in token.split(":", 1))
            for op in ("->>", "->"):
                if expr.startswith("metadata" + op):
                    out[alias] = md.get(expr[len("metadata" + op):])
                    break
        elif token:
            plain.add(token)
    if "*" not in plain and "metadata" not in plain:
        out.pop("metadata", None)
    return out


class _Query:
    def __init__(self, db: "_DB", name: str) -> None:
        self.db = db
        self.name = name
        self.rows = [dict(r) for r in db.tables.get(name, [])]
        self.columns = "*"
        self.single = False
        self.n: int | None = None
        # ``file.user_id`` & co: filters on the embedded cited file (!inner).
        self.embed_filters: list[tuple[str, Any]] = []
        self.calls: list[tuple] = []

    def select(self, columns: str = "*", *_a: Any, **_k: Any) -> "_Query":
        self.columns = columns
        self.db.selects.append((self.name, columns))
        return self

    def eq(self, column: str, value: Any) -> "_Query":
        self.calls.append(("eq", column, value))
        if "." in column:
            self.embed_filters.append((column.split(".", 1)[1], value))
            return self
        self.rows = [r for r in self.rows if r.get(column) == value]
        return self

    def neq(self, column: str, value: Any) -> "_Query":
        self.rows = [r for r in self.rows if r.get(column) != value]
        return self

    def in_(self, column: str, values: list[Any]) -> "_Query":
        self.calls.append(("in", column, list(values)))
        self.rows = [r for r in self.rows if r.get(column) in values]
        return self

    def is_(self, column: str, _value: Any) -> "_Query":
        self.calls.append(("is", column, _value))
        if "." in column:
            self.embed_filters.append((column.split(".", 1)[1], None))
            return self
        self.rows = [r for r in self.rows if r.get(column) is None]
        return self

    def _cited_files(self) -> SimpleNamespace:
        """``workspace_item_file_refs`` with its file embedded (mf.CITED_FILE_COLUMNS)."""
        self.db.refs_queries.append(self.calls)
        if self.db.fail_refs:
            raise RuntimeError("db down")
        assert self.columns == mf.CITED_FILE_COLUMNS, self.columns
        items = {r["item_id"]: r for r in self.db.tables["workspace_items"]}
        out = []
        for ref in self.rows:
            f = items.get(ref["item_id"])
            if f is None or any(f.get(k) != v for k, v in self.embed_filters):
                continue  # !inner: a row whose file fails the filters is dropped
            out.append({"wi_id": ref["wi_id"], "file": {
                k: f.get(k) for k in ("wi_seq", "user_id", "conversation_id", "deleted_at")
            }})
        return SimpleNamespace(data=out)

    def order(self, column: str, desc: bool = False) -> "_Query":
        self.rows.sort(key=lambda r: r.get(column) or "", reverse=desc)
        return self

    def limit(self, n: int) -> "_Query":
        self.n = n
        return self

    def maybe_single(self) -> "_Query":
        self.single = True
        return self

    def execute(self) -> SimpleNamespace:
        if self.name == FILE_REFS_TABLE:
            return self._cited_files()
        if self.db.fail_family and self.columns == mf.FAMILY_COLUMNS:
            raise RuntimeError("db down")
        rows = [_project(r, self.columns) for r in self.rows]
        if self.n is not None:
            rows = rows[: self.n]
        if self.single:
            return SimpleNamespace(data=rows[0] if rows else None)
        return SimpleNamespace(data=rows)


class _DB:
    def __init__(self, items: list[dict], *, refs: list[dict] | None = None,
                 fail_family: bool = False, fail_refs: bool = False) -> None:
        self.tables = {"workspace_items": items, FILE_REFS_TABLE: refs or []}
        self.selects: list[tuple[str, str]] = []
        self.refs_queries: list[list[tuple]] = []
        self.fail_family = fail_family
        self.fail_refs = fail_refs

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def family_reads(self) -> int:
        return sum(1 for _t, cols in self.selects if cols == mf.FAMILY_COLUMNS)

    def refs_reads(self) -> int:
        return sum(1 for t, _cols in self.selects if t == FILE_REFS_TABLE)


def _item(seq: int, item_id: str, *, kind: str = "agent_search", summary: Any = "",
          content_md: str = "", metadata: dict | None = None, deleted: bool = False,
          **over: Any) -> dict:
    row = {
        "item_id": item_id, "wi_seq": seq, "kind": kind, "title": f"عنوان {seq}",
        "summary": summary, "content_md": content_md,
        "created_at": f"2026-11-28T10:00:{seq:02d}+00:00",
        "user_id": USER, "conversation_id": CONVO,
        "deleted_at": "2026-11-28T11:00:00+00:00" if deleted else None,
        "describe_query": f"سؤال {seq}",
        "metadata": metadata if metadata is not None else {"subtype": "legal_synthesis"},
    }
    row.update(over)
    return row


def _merged(seq: int, item_id: str, children: list[str], **over: Any) -> dict:
    return _item(seq, item_id, metadata={
        "subtype": mf.MERGED_SUBTYPE, "children": children, "confidence": "high",
    }, **over)


def _family_items() -> list[dict]:
    """An attachment, a plain report, and a «بحث شامل»: WI-3/4/5 merged into
    WI-6, listed in the merger's order (5, 3, 4) — not ascending."""
    return [
        _item(1, "att-1", kind="attachment", summary="ملخص الحكم المرفق",
              metadata={"doc_type": "judgment"}, doc_type="judgment"),
        _item(2, "rep-2", summary="بحث مستقل عن مدة التجربة"),
        _item(3, "rep-3", summary="تقرير الأنظمة: المادة 77"),
        _item(4, "rep-4", summary="تقرير الأحكام: تعويض الفصل"),
        _item(5, "rep-5", summary="تقرير الإجراءات: رفع الدعوى"),
        _merged(6, "mrg-6", ["rep-5", "rep-3", "rep-4"], summary="الجواب المدمج: للعامل التعويض"),
    ]


LINES = mf.family_lines(_family_items())


def test_the_fixture_is_one_family_with_four_lines() -> None:
    assert set(LINES) == {"rep-3", "rep-4", "rep-5", "mrg-6"}
    assert LINES["mrg-6"].startswith("〔[نظام] «بحث شامل»:")
    assert "WI-3، WI-4، WI-5" in LINES["mrg-6"]  # ascending, whatever the merger's order
    assert all(LINES[c].startswith("〔[نظام] تقرير من «بحث شامل»:") for c in ("rep-3", "rep-4", "rep-5"))
    assert "WI-6" in LINES["rep-3"]


# ── Router: _load_workspace_item_summaries ───────────────────────────────────


def _router(items: list[dict]) -> dict[str, dict]:
    summaries, _ = rctx._load_workspace_item_summaries(_DB(items), CONVO, USER)
    return {s["item_id"]: s for s in summaries}


def test_router_summary_opens_with_the_line() -> None:
    by_id = _router(_family_items())
    for iid in ("rep-3", "rep-4", "rep-5", "mrg-6"):
        raw = next(r for r in _family_items() if r["item_id"] == iid)["summary"]
        assert by_id[iid]["summary"] == f"{LINES[iid]}\n{raw}"
    # Not family members: untouched.
    assert by_id["rep-2"]["summary"] == "بحث مستقل عن مدة التجربة"
    assert by_id["att-1"]["summary"] == "ملخص الحكم المرفق"


def test_router_render_shows_the_line_first_inside_the_summary() -> None:
    summaries, _ = rctx._load_workspace_item_summaries(_DB(_family_items()), CONVO, USER)
    block = render_router_workspace_summaries(summaries)
    assert f'<item wi="WI-6" kind="agent_search">\n    <title>عنوان 6</title>\n    <summary>{LINES["mrg-6"]}\n' in block


def test_router_null_summary_still_gets_the_content_fallback_then_the_line() -> None:
    items = _family_items()
    items[3] = _item(4, "rep-4", summary=None, content_md="## الخلاصة\n\nنص التقرير الرابع")
    by_id = _router(items)
    s = by_id["rep-4"]
    assert s["summary_is_content"] is True and s["summary_truncated"] is False
    assert s["summary"] == f"{LINES['rep-4']}\n## الخلاصة\n\nنص التقرير الرابع"
    block = render_router_workspace_summaries(list(by_id.values()))
    assert f"<content>{LINES['rep-4']}\n## الخلاصة" in block


def test_router_line_goes_before_the_reading_corrections() -> None:
    corrections = [{"report_text": "المادة 77", "corrected_text": "المادة 80", "source_name": "نظام العمل"}]
    items = _family_items()
    items[2] = _item(3, "rep-3", summary="تقرير الأنظمة: المادة 77",
                     metadata={"subtype": "legal_synthesis", CORRECTIONS_KEY: corrections})
    by_id = _router(items)
    corrected = with_corrections("تقرير الأنظمة: المادة 77", corrections)
    assert corrected != "تقرير الأنظمة: المادة 77"
    assert by_id["rep-3"]["summary"] == f"{LINES['rep-3']}\n{corrected}"


def test_router_without_a_family_is_unchanged() -> None:
    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    by_id = _router(items)
    for row in items:
        assert by_id[row["item_id"]]["summary"] == row["summary"]
    block = render_router_workspace_summaries(list(by_id.values()))
    assert "〔" not in block


def test_router_deleted_merged_item_drops_every_line() -> None:
    items = _family_items()
    items[5]["deleted_at"] = "2026-11-28T11:00:00+00:00"
    by_id = _router(items)
    assert "mrg-6" not in by_id
    assert all("〔" not in (s["summary"] or "") for s in by_id.values())


def test_router_a_broken_relation_never_fails_the_load(monkeypatch) -> None:
    def boom(*_a, **_k):
        raise ValueError("bad row")

    monkeypatch.setattr(rctx, "listing_lines", boom)
    by_id = _router(_family_items())
    assert by_id["mrg-6"]["summary"] == "الجواب المدمج: للعامل التعويض"


def test_router_select_projects_the_two_columns() -> None:
    db = _DB(_family_items())
    rctx._load_workspace_item_summaries(db, CONVO, USER)
    [(table, cols)] = [s for s in db.selects if s[0] == "workspace_items"]
    assert "subtype:metadata->>subtype" in cols and "children:metadata->children" in cols


# ── Planner / responder: _load_prior_search_summaries ────────────────────────


@pytest.fixture
def no_codec(monkeypatch):
    from backend.app.services import masking_service as ms

    monkeypatch.setattr(ms, "active_codec", lambda: None)
    return ms


def _prior(db: _DB) -> dict[str, PriorSearchSummary]:
    return {p.item_id: p for p in orch._load_prior_search_summaries(db, CONVO, USER)}


def test_prior_summary_opens_with_the_line(no_codec) -> None:
    db = _DB(_family_items())
    by_id = _prior(db)
    assert set(by_id) == {"rep-2", "rep-3", "rep-4", "rep-5", "mrg-6"}  # reports only
    for iid in ("rep-3", "rep-4", "rep-5", "mrg-6"):
        raw = next(r for r in _family_items() if r["item_id"] == iid)["summary"]
        assert by_id[iid].summary == f"{LINES[iid]}\n{raw}"
    assert by_id["rep-2"].summary == "بحث مستقل عن مدة التجربة"
    assert db.family_reads() == 0  # the window held every report: no second read


def test_prior_line_is_added_after_the_encode(no_codec, monkeypatch) -> None:
    monkeypatch.setattr(no_codec, "encode_active", lambda text: f"ENC({text})" if text else text)
    by_id = _prior(_DB(_family_items()))
    assert by_id["mrg-6"].summary == f"{LINES['mrg-6']}\nENC(الجواب المدمج: للعامل التعويض)"
    assert by_id["rep-2"].summary == "ENC(بحث مستقل عن مدة التجربة)"


def test_prior_empty_summary_becomes_the_line_alone(no_codec) -> None:
    items = _family_items()
    items[5] = _merged(6, "mrg-6", ["rep-5", "rep-3", "rep-4"], summary=None)
    assert _prior(_DB(items))["mrg-6"].summary == LINES["mrg-6"]


def test_prior_without_a_family_is_unchanged_and_reads_once(no_codec) -> None:
    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    db = _DB(items)
    by_id = _prior(db)
    for row in items:
        if row["kind"] == "agent_search":
            assert by_id[row["item_id"]].summary == row["summary"]
    assert db.family_reads() == 0


def test_prior_full_window_reads_the_whole_family(no_codec) -> None:
    # 8 newer plain reports push WI-3 and WI-4 out of the 10-row window.
    items = _family_items() + [_item(seq, f"new-{seq}", summary=f"بحث {seq}") for seq in range(7, 15)]
    db = _DB(items)
    by_id = _prior(db)
    assert len(by_id) == orch._PRIOR_SEARCH_LIMIT
    assert "rep-3" not in by_id and "rep-4" not in by_id
    assert db.family_reads() == 1
    # The merged line still names every report, not just those in the window.
    assert by_id["mrg-6"].summary.startswith(LINES["mrg-6"])
    assert by_id["rep-5"].summary.startswith(LINES["rep-5"])


def test_prior_failed_family_read_is_no_line(no_codec) -> None:
    items = _family_items() + [_item(seq, f"new-{seq}", summary=f"بحث {seq}") for seq in range(7, 15)]
    by_id = _prior(_DB(items, fail_family=True))
    assert by_id["mrg-6"].summary == "الجواب المدمج: للعامل التعويض"


# ── Attached items: _load_attached_items ─────────────────────────────────────


@pytest.fixture
def plain_overlays(monkeypatch):
    monkeypatch.setattr(orch.files_store, "overlay_files", lambda _s, rows, **_k: rows)
    monkeypatch.setattr(orch, "correct_rows", lambda _s, rows, **_k: rows)


def test_attached_snapshot_carries_the_line(plain_overlays) -> None:
    items = _family_items()
    items[5]["content_md"] = "## الجواب المدمج\n\nنص [1]"
    db = _DB(items)
    snaps = {s.item_id: s for s in orch._load_attached_items(db, ["mrg-6", "rep-4", "att-1"], USER, CONVO)}
    # Only the merged item and one report are attached: the line still names all.
    assert snaps["mrg-6"].family_line == LINES["mrg-6"]
    assert snaps["mrg-6"].summary == f"{LINES['mrg-6']}\nالجواب المدمج: للعامل التعويض"
    assert snaps["rep-4"].family_line == LINES["rep-4"]
    # The report's own text is never touched — it is what gets quoted downstream.
    assert snaps["mrg-6"].content_md == "## الجواب المدمج\n\nنص [1]"
    assert snaps["att-1"].family_line == "" and snaps["att-1"].summary == "ملخص الحكم المرفق"
    assert db.family_reads() == 1


def test_attached_without_a_report_makes_no_family_read(plain_overlays) -> None:
    db = _DB(_family_items())
    [snap] = orch._load_attached_items(db, ["att-1"], USER, CONVO)
    assert snap.family_line == "" and snap.summary == "ملخص الحكم المرفق"
    assert db.family_reads() == 0


def test_attached_without_a_family_is_unchanged(plain_overlays) -> None:
    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    [snap] = orch._load_attached_items(_DB(items), ["rep-3"], USER, CONVO)
    assert snap.family_line == "" and snap.summary == "تقرير الأنظمة: المادة 77"


def test_attached_failed_family_read_is_no_line(plain_overlays) -> None:
    [snap] = orch._load_attached_items(_DB(_family_items(), fail_family=True), ["mrg-6"], USER, CONVO)
    assert snap.family_line == "" and snap.summary == "الجواب المدمج: للعامل التعويض"


def test_planner_encode_copy_keeps_the_line(plain_overlays, monkeypatch) -> None:
    from backend.app.services import masking_service as ms

    monkeypatch.setattr(ms, "active_codec", lambda: object())
    monkeypatch.setattr(ms, "encode_active", lambda text: f"ENC({text})" if text else text)
    [snap] = orch._load_attached_items(_DB(_family_items()), ["mrg-6"], USER, CONVO)
    [enc] = orch._encode_attached_for_planner([snap])
    assert enc.family_line == LINES["mrg-6"]  # outside the codec


# ── Planner prompt renders ───────────────────────────────────────────────────


def _snap(seq: int, item_id: str, *, family_line: str = "", kind: str = "agent_search") -> WorkspaceItemSnapshot:
    return WorkspaceItemSnapshot(
        item_id=item_id, wi_seq=seq, kind=kind, title=f"عنوان {seq}",
        content_md=f"نص {seq}", summary=f"ملخص {seq}", family_line=family_line,
    )


def _ps(seq: int, item_id: str, summary: str) -> PriorSearchSummary:
    return PriorSearchSummary(
        item_id=item_id, wi_seq=seq, title=f"عنوان {seq}", describe_query=f"سؤال {seq}",
        summary=summary, confidence="high", created_at="",
    )


def test_markers_match_the_helpers_lines() -> None:
    fam = mf.families_from_rows(_family_items())[0]
    for markers in (pp.FAMILY_LINE_MARKERS, rp.FAMILY_LINE_MARKERS):
        assert mf.merged_line(fam).startswith(markers[0])
        assert mf.child_line(fam, "rep-3").startswith(markers[1])
        for m in markers:
            assert m in pp.FAMILY_LEGEND and m in rp.FAMILY_LEGEND
            assert m in rr.SYSTEM_PROMPT


def test_planner_attached_item_shows_the_line_above_its_title() -> None:
    block = pp._render_attached_items([_snap(6, "mrg-6", family_line=LINES["mrg-6"]), _snap(2, "rep-2")])
    assert (
        f'  <attached_item wi="WI-6" kind="agent_search">\n    {LINES["mrg-6"]}\n'
        "    <title>عنوان 6</title>\n    <content_md>نص 6</content_md>"
    ) in block
    assert '<attached_item wi="WI-2" kind="agent_search">\n    <title>عنوان 2</title>' in block
    assert block.endswith("</attached_items>\n" + pp.FAMILY_LEGEND)
    assert block.count(pp.FAMILY_LEGEND) == 1


def test_planner_attached_without_a_family_is_unchanged() -> None:
    block = pp._render_attached_items([_snap(2, "rep-2"), _snap(3, "rep-3")])
    assert block == (
        "<attached_items>\n"
        '  <attached_item wi="WI-2" kind="agent_search">\n'
        "    <title>عنوان 2</title>\n    <content_md>نص 2</content_md>\n  </attached_item>\n"
        '  <attached_item wi="WI-3" kind="agent_search">\n'
        "    <title>عنوان 3</title>\n    <content_md>نص 3</content_md>\n  </attached_item>\n"
        "</attached_items>"
    )


def test_planner_prior_searches_legend_only_with_a_family() -> None:
    plain = pp._render_prior_searches([_ps(2, "rep-2", "ملخص")])
    assert pp.FAMILY_LEGEND not in plain and plain.endswith("</prior_searches>")
    fam = pp._render_prior_searches([_ps(2, "rep-2", "ملخص"), _ps(6, "mrg-6", f"{LINES['mrg-6']}\nملخص")])
    assert f"<summary>{LINES['mrg-6']}\nملخص</summary>" in fam
    assert fam.endswith("</prior_searches>\n" + pp.FAMILY_LEGEND)


def _deps(**over: Any) -> SimpleNamespace:
    base = dict(
        conversation_memory_md=None, case_brief=None, compaction_summary_md=None,
        recent_messages=None, prior_searches=None, attached_items=None,
        analyzer_handoff=None, after_handback=False, completion_search=False, user_id=USER,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_decider_carries_one_legend_when_both_blocks_hold_a_family() -> None:
    out = pp.build_decider_instructions(_deps(
        prior_searches=[_ps(6, "mrg-6", f"{LINES['mrg-6']}\nملخص")],
        attached_items=[_snap(6, "mrg-6", family_line=LINES["mrg-6"])],
    ))
    assert out.count(pp.FAMILY_LEGEND) == 1
    assert f"\n    {LINES['mrg-6']}\n    <title>" in out
    # Attached only → its own legend.
    out = pp.build_decider_instructions(_deps(attached_items=[_snap(6, "mrg-6", family_line=LINES["mrg-6"])]))
    assert out.count(pp.FAMILY_LEGEND) == 1


def test_decider_without_a_family_has_no_legend() -> None:
    out = pp.build_decider_instructions(_deps(
        prior_searches=[_ps(2, "rep-2", "ملخص")], attached_items=[_snap(2, "rep-2")],
    ))
    assert pp.FAMILY_LEGEND not in out and "«بحث شامل»" not in out


# ── Responder prompt ─────────────────────────────────────────────────────────


def test_responder_prior_searches_legend_only_with_a_family() -> None:
    plain = rp._render_prior_searches([_ps(2, "rep-2", "ملخص")])
    assert plain.endswith("</prior_searches>") and rp.FAMILY_LEGEND not in plain
    fam = rp._render_prior_searches([_ps(6, "mrg-6", f"{LINES['mrg-6']}\nملخص")])
    assert f"<summary>{LINES['mrg-6']}\nملخص</summary>" in fam
    assert fam.endswith("</prior_searches>\n" + rp.FAMILY_LEGEND)
    assert "`referenced_wi`" in rp.FAMILY_LEGEND


# ── Router prompt ────────────────────────────────────────────────────────────


def test_router_prompt_explains_the_marker_in_both_variants() -> None:
    for prompt in (rr.SYSTEM_PROMPT, rr.SYSTEM_PROMPT_ATTACHMENT_AGENT):
        assert prompt.count("is the merged answer of one «بحث شامل»") == 1
        assert "(for a «بحث شامل», its merged item — § Selecting attached_wis)" in prompt


# ── Conversation compactor: the WI grounding list ────────────────────────────


def test_compactor_items_carry_the_line() -> None:
    from agents.memory.agent import _load_compaction_context

    loaded = _load_compaction_context(_DB(_family_items()), CONVO, USER)
    assert loaded is not None
    _prior_md, items = loaded
    by_seq = {i["wi_seq"]: i for i in items}
    assert by_seq[6]["summary"] == f"{LINES['mrg-6']}\nالجواب المدمج: للعامل التعويض"
    assert by_seq[3]["summary"] == f"{LINES['rep-3']}\nتقرير الأنظمة: المادة 77"
    assert by_seq[2]["summary"] == "بحث مستقل عن مدة التجربة"
    assert set(by_seq[6]) == {"wi_seq", "kind", "title", "summary", "doc_type"}


def test_compactor_without_a_family_is_unchanged() -> None:
    from agents.memory.agent import _load_compaction_context

    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    _prior_md, out = _load_compaction_context(_DB(items), CONVO, USER)
    assert [i["summary"] for i in out] == [r["summary"] for r in items]


# ── Router tool list_workspace_items: a "family" key on members only ─────────


def _list_tool(items: list[dict]) -> list[dict]:
    import asyncio

    ctx = SimpleNamespace(deps=SimpleNamespace(supabase=_DB(items), conversation_id=CONVO, user_id=USER))
    return asyncio.run(rr.list_workspace_items(ctx))


def test_router_list_tool_names_the_family() -> None:
    by_wi = {i["wi"]: i for i in _list_tool(_family_items())}
    assert by_wi["WI-6"]["family"] == LINES["mrg-6"]
    assert by_wi["WI-3"]["family"] == LINES["rep-3"]
    assert "family" not in by_wi["WI-2"] and "family" not in by_wi["WI-1"]
    assert by_wi["WI-6"]["artifact_type"] == mf.MERGED_SUBTYPE


def test_router_list_tool_without_a_family_has_no_new_key() -> None:
    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    out = _list_tool(items)
    assert out and all(set(i) == {"wi", "title", "kind_hint", "artifact_type", "created_at"} for i in out)


# ── deep search prior_search_lessons: the searches never see the WI line ─────


def test_prior_search_lessons_drop_the_family_line() -> None:
    from agents.deep_search_v4.orchestrator import _build_candidate_context_blocks

    def _ps(summary: str) -> SimpleNamespace:
        return SimpleNamespace(title="بحث", describe_query="سؤال", confidence="high", summary=summary)

    deps = SimpleNamespace(
        case_brief="", _flushed_articles=[],
        prior_searches=[
            _ps(mf.with_family_line("الجواب المدمج", LINES["mrg-6"])),
            _ps(LINES["rep-3"]),            # a line with no summary under it
            _ps("خلاصة عادية"),
        ],
    )
    decision = SimpleNamespace(planner_brief="", context_labels=["prior_search_lessons"])
    body = _build_candidate_context_blocks(decision, deps)["prior_search_lessons"].body
    assert "〔[نظام]" not in body and "WI-" not in body
    assert "  الخلاصة: الجواب المدمج" in body and "  الخلاصة: خلاصة عادية" in body
    assert body.count("الخلاصة:") == 2


# ══ The files a report cited, on the same system line ═════════════════════════
#
# Conversation eec19452's shape: merged WI-6 and its reports WI-3/4/5 all cite
# the uploaded file WI-1 (workspace_item_file_refs), and so does the plain
# report WI-2. Each row is one [F1·S…] tag; the stored wi_seq is never trusted.

M6 = "〔[نظام] «بحث شامل»: جواب واحد يدمج التقارير WI-3، WI-4، WI-5 — هي مصادره. استند إلى الملف WI-1.〕"
R3 = "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-4، WI-5 في الجواب المدمج WI-6. استند إلى الملف WI-1.〕"
R2 = "〔[نظام] استند إلى الملف WI-1.〕"


def _refs(*pairs: tuple[str, str]) -> list[dict]:
    return [
        {"wi_id": wi, "item_id": item, "wi_seq": 99, "ref_id": f"F99.S{n}", "n": n}
        for n, (wi, item) in enumerate(pairs, start=1)
    ]


def _cites() -> list[dict]:
    return _refs(("mrg-6", "att-1"), ("mrg-6", "att-1"), ("rep-3", "att-1"), ("rep-4", "att-1"),
                 ("rep-5", "att-1"), ("rep-2", "att-1"))


def _assert_scoped(db: _DB) -> None:
    for calls in db.refs_queries:
        assert ("eq", "file.user_id", USER) in calls
        assert ("eq", "file.conversation_id", CONVO) in calls
        assert ("is", "file.deleted_at", "null") in calls


def test_router_summaries_name_the_cited_file() -> None:
    db = _DB(_family_items(), refs=_cites())
    summaries, _ = rctx._load_workspace_item_summaries(db, CONVO, USER)
    by_id = {s["item_id"]: s for s in summaries}
    assert by_id["mrg-6"]["summary"] == f"{M6}\nالجواب المدمج: للعامل التعويض"
    assert by_id["rep-3"]["summary"] == f"{R3}\nتقرير الأنظمة: المادة 77"
    assert by_id["rep-2"]["summary"] == f"{R2}\nبحث مستقل عن مدة التجربة"
    assert by_id["att-1"]["summary"] == "ملخص الحكم المرفق"     # the file itself: untouched
    assert all(s["summary"].count("〔") <= 1 for s in summaries)  # one line, never two
    assert db.refs_reads() == 1 and db.family_reads() == 0
    _assert_scoped(db)
    [calls] = db.refs_queries
    assert sorted(next(c for c in calls if c[0] == "in")[2]) == ["mrg-6", "rep-2", "rep-3", "rep-4", "rep-5"]
    block = render_router_workspace_summaries(summaries)
    assert f"<summary>{R2}\nبحث مستقل" in block


def test_router_deleted_file_is_not_named() -> None:
    items = _family_items()
    items[0]["deleted_at"] = "2026-11-28T11:00:00+00:00"   # WI-1 deleted …
    items.append(_item(7, "att-7", kind="attachment", summary="ملف آخر"))  # … another file stays
    db = _DB(items, refs=_cites())
    by_id = {s["item_id"]: s for s in rctx._load_workspace_item_summaries(db, CONVO, USER)[0]}
    assert db.refs_reads() == 1
    for iid in ("rep-3", "rep-4", "rep-5", "mrg-6"):
        assert by_id[iid]["summary"].startswith(LINES[iid] + "\n")   # the family line alone
    assert by_id["rep-2"]["summary"] == "بحث مستقل عن مدة التجربة"   # no line at all


def test_router_foreign_or_unnumbered_file_is_not_named() -> None:
    items = _family_items() + [
        _item(1, "other-conv-file", kind="attachment", conversation_id="conv-B"),
        _item(1, "other-user-file", kind="attachment", user_id="user-B"),
        _item(0, "unnumbered", kind="attachment", wi_seq=None),
    ]
    db = _DB(items, refs=_refs(("rep-2", "other-conv-file"), ("rep-2", "other-user-file"),
                               ("rep-2", "unnumbered")))
    by_id = {s["item_id"]: s for s in rctx._load_workspace_item_summaries(db, CONVO, USER)[0]}
    assert by_id["rep-2"]["summary"] == "بحث مستقل عن مدة التجربة"


def test_router_no_file_refs_is_byte_identical_and_reads_once() -> None:
    db = _DB(_family_items())
    with_read = rctx._load_workspace_item_summaries(db, CONVO, USER)
    assert with_read == rctx._load_workspace_item_summaries(_DB(_family_items(), fail_refs=True), CONVO, USER)
    assert db.refs_reads() == 1
    # The old behaviour exactly: the family lines, nothing else.
    by_id = {s["item_id"]: s for s in with_read[0]}
    assert by_id["mrg-6"]["summary"] == f"{LINES['mrg-6']}\nالجواب المدمج: للعامل التعويض"
    assert by_id["rep-2"]["summary"] == "بحث مستقل عن مدة التجربة"


def test_router_no_file_in_the_conversation_makes_no_refs_read() -> None:
    items = [r for r in _family_items() if r["kind"] != "attachment"]
    items.append(_item(9, "cc-9", kind="convo_context", content_md="ملخص المحادثة"))
    db = _DB(items, refs=_cites())
    rctx._load_workspace_item_summaries(db, CONVO, USER)
    assert db.refs_reads() == 0


def test_prior_summaries_name_the_cited_file(no_codec) -> None:
    db = _DB(_family_items(), refs=_cites())
    by_id = _prior(db)
    assert by_id["mrg-6"].summary == f"{M6}\nالجواب المدمج: للعامل التعويض"
    assert by_id["rep-3"].summary == f"{R3}\nتقرير الأنظمة: المادة 77"
    assert by_id["rep-2"].summary == f"{R2}\nبحث مستقل عن مدة التجربة"
    assert db.refs_reads() == 1 and db.family_reads() == 0
    _assert_scoped(db)


def test_prior_without_a_family_still_names_the_file(no_codec) -> None:
    items = [r for r in _family_items() if r["item_id"] != "mrg-6"]
    by_id = _prior(_DB(items, refs=_cites()))
    assert by_id["rep-2"].summary == f"{R2}\nبحث مستقل عن مدة التجربة"
    assert by_id["rep-3"].summary == f"{R2}\nتقرير الأنظمة: المادة 77"


def test_prior_full_window_names_the_files_of_the_window(no_codec) -> None:
    items = _family_items() + [_item(seq, f"new-{seq}", summary=f"بحث {seq}") for seq in range(7, 15)]
    db = _DB(items, refs=_cites())
    by_id = _prior(db)
    assert db.family_reads() == 1 and db.refs_reads() == 1
    [calls] = db.refs_queries
    assert set(next(c for c in calls if c[0] == "in")[2]) == set(by_id)   # the window only
    assert by_id["mrg-6"].summary.startswith(M6 + "\n")
    assert by_id["rep-5"].summary.startswith(
        "〔[نظام] تقرير من «بحث شامل»: دُمج مع WI-3، WI-4 في الجواب المدمج WI-6. استند إلى الملف WI-1.〕\n"
    )


def test_prior_failed_refs_read_is_no_file_part(no_codec) -> None:
    by_id = _prior(_DB(_family_items(), refs=_cites(), fail_refs=True))
    assert by_id["mrg-6"].summary == f"{LINES['mrg-6']}\nالجواب المدمج: للعامل التعويض"
    assert by_id["rep-2"].summary == "بحث مستقل عن مدة التجربة"


def test_attached_snapshot_line_names_the_file(plain_overlays) -> None:
    db = _DB(_family_items(), refs=_cites())
    snaps = {s.item_id: s for s in orch._load_attached_items(db, ["mrg-6", "rep-2", "att-1"], USER, CONVO)}
    assert snaps["mrg-6"].family_line == M6
    assert snaps["mrg-6"].summary == f"{M6}\nالجواب المدمج: للعامل التعويض"
    assert snaps["rep-2"].family_line == R2
    assert snaps["att-1"].family_line == ""
    assert db.family_reads() == 1 and db.refs_reads() == 1
    [calls] = db.refs_queries
    assert next(c for c in calls if c[0] == "in")[2] == ["mrg-6", "rep-2"]   # the attached reports
    _assert_scoped(db)


def test_attached_without_a_report_reads_no_refs(plain_overlays) -> None:
    db = _DB(_family_items(), refs=_cites())
    orch._load_attached_items(db, ["att-1"], USER, CONVO)
    assert db.refs_reads() == 0


def test_router_list_tool_carries_the_file_part() -> None:
    ctx = SimpleNamespace(deps=SimpleNamespace(
        supabase=_DB(_family_items(), refs=_cites()), conversation_id=CONVO, user_id=USER,
    ))
    import asyncio

    by_wi = {i["wi"]: i for i in asyncio.run(rr.list_workspace_items(ctx))}
    assert by_wi["WI-6"]["family"] == M6
    assert by_wi["WI-2"]["family"] == R2
    assert "family" not in by_wi["WI-1"]


def test_compactor_items_carry_the_file_part() -> None:
    from agents.memory.agent import _load_compaction_context

    _prior_md, items = _load_compaction_context(_DB(_family_items(), refs=_cites()), CONVO, USER)
    by_seq = {i["wi_seq"]: i for i in items}
    assert by_seq[6]["summary"] == f"{M6}\nالجواب المدمج: للعامل التعويض"
    assert by_seq[2]["summary"] == f"{R2}\nبحث مستقل عن مدة التجربة"
    assert by_seq[1]["summary"] == "ملخص الحكم المرفق"


def test_planner_legend_follows_a_file_only_line() -> None:
    block = pp._render_attached_items([_snap(2, "rep-2", family_line=R2)])
    assert f'<attached_item wi="WI-2" kind="agent_search">\n    {R2}\n    <title>' in block
    assert block.endswith("</attached_items>\n" + pp.FAMILY_LEGEND)
    prior = pp._render_prior_searches([_ps(2, "rep-2", f"{R2}\nملخص")])
    assert prior.endswith("</prior_searches>\n" + pp.FAMILY_LEGEND)
    out = pp.build_decider_instructions(_deps(
        prior_searches=[_ps(2, "rep-2", f"{R2}\nملخص")],
        attached_items=[_snap(2, "rep-2", family_line=R2)],
    ))
    assert out.count(pp.FAMILY_LEGEND) == 1


def test_responder_legend_follows_a_file_only_line() -> None:
    out = rp._render_prior_searches([_ps(2, "rep-2", f"{R2}\nملخص")])
    assert out.endswith("</prior_searches>\n" + rp.FAMILY_LEGEND)


FILE_SENTENCE_BITS = ("«استند إلى الملف WI-n» (or «الملفات …»)", "〔[نظام] استند إلى الملف …〕",
                      "names the user's file(s) that report relied on")


def test_every_legend_explains_the_file_part_once() -> None:
    for text in (pp.FAMILY_LEGEND, rp.FAMILY_LEGEND):
        for bit in FILE_SENTENCE_BITS:
            assert text.count(bit) == 1, (bit, text)
    for prompt in (rr.SYSTEM_PROMPT, rr.SYSTEM_PROMPT_ATTACHMENT_AGENT):
        for bit in FILE_SENTENCE_BITS:
            assert prompt.count(bit) == 1, bit
        # «never write these markers yourself» still closes the same bullet.
        bullet = next(line for line in prompt.splitlines() if "is the merged answer of one «بحث شامل»" in line)
        assert "names the user's file(s) that report relied on (context only, never write these markers yourself)." in bullet


def test_prior_search_lessons_drop_the_file_line_too() -> None:
    from agents.deep_search_v4.orchestrator import _build_candidate_context_blocks

    def _one(summary: str) -> SimpleNamespace:
        return SimpleNamespace(title="بحث", describe_query="سؤال", confidence="high", summary=summary)

    deps = SimpleNamespace(case_brief="", _flushed_articles=[], prior_searches=[
        _one(mf.with_family_line("الجواب المدمج", M6)),
        _one(mf.with_family_line("بحث عادي", R2)),
        _one(R2),
    ])
    decision = SimpleNamespace(planner_brief="", context_labels=["prior_search_lessons"])
    body = _build_candidate_context_blocks(decision, deps)["prior_search_lessons"].body
    assert "〔" not in body and "WI-" not in body and "استند إلى" not in body
    assert "  الخلاصة: الجواب المدمج" in body and "  الخلاصة: بحث عادي" in body
    assert body.count("الخلاصة:") == 2
