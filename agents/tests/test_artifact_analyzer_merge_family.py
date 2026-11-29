"""artifact_analyzer: a «بحث شامل» is read by its merged answer alone, standing for its searches.

The extended search publishes each search as an ordinary report, then one merged
answer (``metadata.subtype='extended_synthesis'``, ``metadata.children``) that
has no search result of its own. Read as independent reports, the cap of three
dropped one of its reports, the merged answer alone had no record of what was
searched and near-empty source cards, and nothing said the reports belong
together. Here a family is one unit, read by its merged answer only: its
reports' searches stand as its search and the sources they kept as its sources.
When the user points at one of its reports (the router's pick, or its
``target_wi``), that report is read on its own instead (owner, 2026-11-28).

Runs under plain pytest: no pytest-asyncio (CI).
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from agents.memory.artifact_analyzer import AnalyzerCall, agent as agent_mod, analyze, context
from agents.memory.artifact_analyzer.context import (
    load_reports,
    load_sources,
    render_turn_message,
    report_units,
    select_reports,
)
from agents.memory.artifact_analyzer.deps import AnalyzerDeps
from agents.memory.artifact_analyzer.models import AnalyzerOutputLLM, PointLLM, QuoteLLM
from agents.memory.artifact_analyzer.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_FULL_TEXT
from agents.memory.artifact_analyzer.verify import finalize, unverified_points

USER = "user-1"
CONVO = "convo-1"
NO_RECORD = "<searched>لا يوجد سجل لهذا البحث</searched>"
REG = "الأنظمة واللوائح والتعاميم والخدمات الحكومية"
CASES = "الأحكام القضائية"


class _Query:
    def __init__(self, db: "FakeDB", table: str) -> None:
        self.db, self.table_name = db, table
        self.rows = [dict(r) for r in db.tables.get(table, [])]

    def select(self, *_: Any) -> "_Query":
        return self

    def eq(self, col: str, val: Any) -> "_Query":
        self.rows = [r for r in self.rows if r.get(col) == val]
        return self

    def in_(self, col: str, vals: list) -> "_Query":
        self.rows = [r for r in self.rows if str(r.get(col)) in {str(v) for v in vals}]
        return self

    def is_(self, col: str, _: str) -> "_Query":
        self.rows = [r for r in self.rows if r.get(col) is None]
        return self

    def lt(self, col: str, val: str) -> "_Query":
        self.rows = [r for r in self.rows if str(r.get(col)) < val]
        return self

    def order(self, col: str, desc: bool = False) -> "_Query":
        self.rows.sort(key=lambda r: str(r.get(col)), reverse=desc)
        return self

    def limit(self, n: int) -> "_Query":
        self.rows = self.rows[:n]
        return self

    def execute(self) -> SimpleNamespace:
        return SimpleNamespace(data=self.rows)


class FakeDB:
    def __init__(self, **tables: list[dict]) -> None:
        self.tables = tables

    def table(self, name: str) -> _Query:
        return _Query(self, name)


def _item(item_id: str, seq: int, created: str, **over: Any) -> dict:
    row = {
        "item_id": item_id, "wi_seq": seq, "title": f"تقرير {seq}", "kind": "agent_search",
        "content_md": f"نص التقرير {seq} <b>وسم</b> [1] وفقرة ثانية [2].",
        "summary": f"ملخص {seq}", "describe_query": f"سؤال التقرير {seq}",
        "metadata": {"subtype": "legal_synthesis", "confidence": "high", "gaps": [f"فجوة {seq}"]},
        "user_id": USER, "conversation_id": CONVO, "created_at": created, "deleted_at": None,
    }
    return {**row, **over}


def _reg(ref: str, **over: Any) -> dict:
    return {
        "ref_id": f"reg:{ref}", "domain": "regulations", "reg_title": "نظام التنفيذ",
        "reg_scope": "جميع الأحكام", "reg_status": "", "chunk_content": "نص مخزن", **over,
    }


def _ura(item_id: str, ura: dict) -> dict:
    return {"artifact_id": item_id, "user_id": USER, "deleted_at": None, "ura_json": ura}


def _call(**over: Any) -> AnalyzerCall:
    return AnalyzerCall(**{"question": "الآن", "user_id": USER, "conversation_id": CONVO, **over})


# ── A «بحث شامل» like conversation eec19452: three reports, then the merged answer ──

MERGED = "m"
#: The merger's report order is not the order the reports were published in.
CHILDREN = ["c4", "c5", "c3"]
MERGED_BODY = "الجواب المدمج: المدة سنة من انتهاء العلاقة [1]. ويُستأنس بحكم سابق [2]."
MERGED_ASKED = "ما مدة التقادم وأي محكمة تختص؟"
Q_C4 = "مدة التقادم في نظام العمل"
Q_C5 = "الاختصاص النوعي في الدعاوى العمالية"
Q_C3 = "أحكام التقادم العمالي"
RESOLVED = [
    {"topic": "مدة التقادم", "reports": [1, 3], "decision": "المدة سنة وفق النظام", "settled": True},
    {"topic": "<b>الاختصاص</b>", "reports": [2], "decision": "يعرض الجواب الرأيين", "settled": False},
    {"topic": " ", "decision": ""},
    "not-a-dict",
]


def _family_rows(**merged_over: Any) -> list[dict]:
    merged_md = {
        "subtype": "extended_synthesis", "confidence": "medium", "children": CHILDREN,
        "gaps": ["فجوة البحث الشامل"], "resolved": RESOLVED,
    }
    return [
        _item(MERGED, 6, "2026-11-28T14:05", content_md=MERGED_BODY,
              describe_query=MERGED_ASKED, metadata=merged_md, **merged_over),
        _item("c5", 5, "2026-11-28T14:01:49"),
        _item("c4", 4, "2026-11-28T14:01:27"),
        _item("c3", 3, "2026-11-28T14:01:04"),
    ]


def _ordinary(*specs: tuple[str, str]) -> list[dict]:
    return [_item(item_id, 10 + i, created) for i, (item_id, created) in enumerate(specs)]


def _three_more() -> list[dict]:
    return _ordinary(("o2", "2026-11-20"), ("o3", "2026-11-19"), ("o4", "2026-11-18"))


def _family_db(extra_items: list[dict] | None = None) -> FakeDB:
    case = {
        "ref_id": "case:K7", "domain": "cases", "title": "حكم التقادم", "court": "المحكمة العمالية",
        "city": "جدة", "date_hijri": "1446", "short_summary": "ملخص K7", "case_content": "نص K7",
    }
    return FakeDB(
        workspace_items=_family_rows() + (extra_items or []),
        retrieval_artifacts=[
            # The merged answer has no row here, by design.
            _ura("c4", {"sub_queries": [{"query": Q_C4, "domain": "regulations"}],
                        "produced_by": {"reg_search": True, "case_search": False},
                        "sector_filter": ["العمل"],
                        "high_results": [_reg("a1", reg_title="نظام العمل")],
                        "medium_results": [_reg("a2")]}),
            _ura("c5", {"sub_queries": [{"query": Q_C5, "domain": "regulations"}],
                        "produced_by": {"reg_search": True, "case_search": False},
                        "sector_filter": ["العمل", "القضاء"],
                        "high_results": [_reg("a2"), _reg("a3")]}),
            _ura("c3", {"sub_queries": [{"query": Q_C3, "domain": "cases"}],
                        "produced_by": {"reg_search": False, "case_search": True},
                        "high_results": [case]}),
        ],
        workspace_item_references=[
            # The merged answer's references keep its reports' ref_ids
            # (extended_merger/references.py dedups by ref_id and copies the Reference).
            {"wi_id": MERGED, "n": 1, "ref_id": "reg:a1", "domain": "regulations", "used": True},
            {"wi_id": MERGED, "n": 2, "ref_id": "case:K7", "domain": "cases", "used": True},
            {"wi_id": "c4", "n": 3, "ref_id": "reg:a1", "domain": "regulations", "used": True},
            {"wi_id": "c5", "n": 1, "ref_id": "reg:a3", "domain": "regulations", "used": True},
        ],
        chunks_v2=[
            {"id": "a1", "title": "المادة 1", "summary": "ملخص a1", "regulation_id": "law-1",
             "content": "نص المادة الأولى كاملًا"},
            {"id": "a2", "title": "المادة 2", "summary": "ملخص a2", "regulation_id": "law-1"},
            {"id": "a3", "title": "المادة 3", "summary": "ملخص a3", "regulation_id": "law-1"},
        ],
    )


def _ids(reports: list) -> list[str]:
    return [r.item_id for r in reports]


def _render(db: FakeDB, call: AnalyzerCall | None = None) -> tuple[list, list, str]:
    call = call or _call()
    reports = load_reports(db, call)
    sources = load_sources(db, reports)
    return reports, sources, render_turn_message(call, reports, sources)


def _deps(db: FakeDB | None = None, call: AnalyzerCall | None = None) -> AnalyzerDeps:
    db = db or _family_db()
    reports = load_reports(db, call or _call())
    sources = load_sources(db, reports)
    return AnalyzerDeps(
        supabase=db, user_id=USER, conversation_id=CONVO,
        reports={r.label: r for r in reports}, sources={s.label: s for s in sources},
    )


def _queries(report) -> list[str]:
    return [text for _, text in report.searched.queries]


# ── Which reports: a family is one unit, read by its merged answer ────────────


def test_a_family_is_read_by_its_merged_answer_alone() -> None:
    """eec19452: 4 rows read as 4 reports, so the newest 3 lost WI-3."""
    (report,) = load_reports(_family_db(), _call())
    assert (report.label, report.item_id, report.merged_searches) == ("R1", MERGED, 3)


def test_a_family_counts_once_toward_the_cap() -> None:
    assert _ids(load_reports(_family_db(_three_more()), _call())) == [MERGED, "o2", "o3"]


def test_units_are_ordered_by_their_newest_member() -> None:
    db = _family_db(_ordinary(("o1", "2026-11-29"), ("o2", "2026-11-20"), ("o3", "2026-11-19")))
    assert _ids(load_reports(db, _call())) == ["o1", MERGED, "o2"]


def test_picking_the_merged_answer_reads_it_alone() -> None:
    db = _family_db(_three_more())
    assert _ids(load_reports(db, _call(picked_item_ids=[MERGED]))) == [MERGED]


@pytest.mark.parametrize("pick", ["c3", "c5"])
def test_picking_one_of_its_reports_reads_that_report_instead(pick: str) -> None:
    db = _family_db(_three_more())
    (report,) = load_reports(db, _call(picked_item_ids=[pick]))
    assert (report.item_id, report.merged_searches, report.settled) == (pick, 0, [])


def test_pointing_at_a_report_reads_it_even_below_the_cap() -> None:
    """3 or fewer reports: the router leaves attached_wis empty, so target_wi points."""
    reports, _, text = _render(_family_db(), _call(pointed_item_id="c4"))
    assert [(r.label, r.item_id) for r in reports] == [("R1", "c4")]
    assert _queries(reports[0]) == [Q_C4]  # its own search, not the family's
    assert "<merged" not in text and "<settled>" not in text and MERGED_BODY not in text


def test_pointing_at_a_report_with_the_merged_answer_picked_reads_both() -> None:
    reports = load_reports(_family_db(), _call(picked_item_ids=[MERGED], pointed_item_id="c5"))
    assert [(r.label, r.item_id) for r in reports] == [("R1", MERGED), ("R2", "c5")]
    assert reports[0].merged_searches == 3  # still stands for all three searches


def test_a_pointed_report_counts_as_picked_above_the_cap() -> None:
    db = _family_db(_three_more())
    call = _call(picked_item_ids=["o3"], pointed_item_id="c3")
    assert _ids(load_reports(db, call)) == ["c3", "o3"]


def test_a_target_on_an_ordinary_report_changes_nothing() -> None:
    """target_wi only splits a «بحث شامل»: other turns read exactly as before."""
    db = _family_db(_three_more())
    assert _ids(load_reports(db, _call(pointed_item_id="o4"))) == [MERGED, "o2", "o3"]


def test_picks_that_match_nothing_fall_back_to_the_newest_units() -> None:
    db = _family_db(_three_more())
    assert _ids(load_reports(db, _call(picked_item_ids=["nope"]))) == [MERGED, "o2", "o3"]


def test_select_reports_reads_one_per_unit() -> None:
    rows = _family_rows() + _ordinary(("o2", "2026-11-20"))
    assert [r["item_id"] for r in select_reports(rows, [])] == [MERGED, "o2"]
    assert [r["item_id"] for r in select_reports(rows, [], "c5")] == ["c5", "o2"]
    assert [len(u) for u in report_units(rows)] == [4, 1]


def test_a_cut_off_before_the_merged_answer_reads_ordinary_reports() -> None:
    reports, _, text = _render(_family_db(), _call(reports_before="2026-11-28T14:05"))
    assert _ids(reports) == ["c5", "c4", "c3"]  # newest first, as before
    assert all(not r.merged_searches for r in reports)
    assert "<merged" not in text


def test_a_deleted_report_leaves_the_family() -> None:
    db = _family_db()
    db.tables["workspace_items"][1]["deleted_at"] = "2026-11-28T15:00"  # c5
    (report,) = load_reports(db, _call())
    assert (report.item_id, report.merged_searches) == (MERGED, 2)
    assert _queries(report) == [Q_C4, Q_C3]


def test_a_merged_answer_whose_reports_are_gone_reads_as_an_ordinary_report() -> None:
    db = _family_db()
    for row in db.tables["workspace_items"][1:]:
        row["deleted_at"] = "2026-11-28T15:00"
    reports, _, text = _render(db)
    assert _ids(reports) == [MERGED]
    assert (reports[0].merged_searches, reports[0].settled) == (0, [])
    assert NO_RECORD in text and "<settled>" not in text and "<merged" not in text


def test_another_users_report_never_lends_its_search() -> None:
    db = _family_db()
    db.tables["workspace_items"][3]["user_id"] = "someone-else"  # c3
    reports, _, text = _render(db)
    assert _ids(reports) == [MERGED] and reports[0].merged_searches == 2
    assert Q_C3 not in text and "ملخص K7" not in text


# ── How the merged answer renders ─────────────────────────────────────────────


def _block(text: str, label: str) -> str:
    start = text.index(f'<report label="{label}"')
    return text[start:text.index("</report>", start)]


def test_the_merged_answer_carries_its_reports_searches() -> None:
    _, _, text = _render(_family_db())
    merged = _block(text, "R1")
    assert merged.index('</title>\n<merged searches="3"/>\n<asked>') > 0
    assert NO_RECORD not in merged
    assert (
        "<searched>\n"
        f"<searched_in>{REG}، {CASES}</searched_in>\n"
        "<sectors>العمل، القضاء</sectors>\n"
        f'<query in="الأنظمة">{Q_C4}</query>\n'
        f'<query in="الأنظمة">{Q_C5}</query>\n'
        f'<query in="الأحكام">{Q_C3}</query>\n'
        "</searched>\n"
    ) in merged
    assert "<gap>فجوة البحث الشامل</gap>" in merged


def test_the_reports_themselves_are_not_in_the_message() -> None:
    _, _, text = _render(_family_db())
    assert text.count("<report ") == 1
    for seq in (3, 4, 5):
        assert f"نص التقرير {seq}" not in text and f"فجوة {seq}" not in text


def test_joined_scope_lists_each_query_once_and_keeps_unsearched_kinds() -> None:
    scope = context._joined_scope([
        {"sub_queries": [{"query": Q_C4, "domain": "regulations"}],
         "produced_by": {"reg_search": True, "case_search": False}},
        {"sub_queries": [{"query": Q_C4, "domain": "regulations"},
                         {"query": Q_C5, "domain": "regulations"}],
         "produced_by": {"reg_search": True, "case_search": False}},
        {},  # a search that left no record adds nothing
    ])
    assert [t for _, t in scope.queries] == [Q_C4, Q_C5]
    assert (scope.searched_in, scope.not_searched_in) == ([REG], [CASES])
    assert context._joined_scope([{}, {"sub_queries": []}]) is None


def test_settled_lists_the_merger_decisions_and_marks_the_open_ones() -> None:
    _, _, text = _render(_family_db())
    merged = _block(text, "R1")
    assert (
        "<settled>\n"
        "  <point><topic>مدة التقادم</topic><decision>المدة سنة وفق النظام</decision></point>\n"
        '  <point open="true"><topic>&lt;b&gt;الاختصاص&lt;/b&gt;</topic>'
        "<decision>يعرض الجواب الرأيين</decision></point>\n"
        "</settled>\n"
    ) in merged
    # After the gaps, before any corrections: <corrections> still ends a report.
    assert merged.index("</gaps>") < merged.index("<settled>")


def test_settled_text_is_masked(monkeypatch) -> None:
    monkeypatch.setattr(context, "encode_active", lambda t: f"ENC({t})" if t else t)
    report = load_reports(_family_db(), _call())[0]
    assert report.settled == [
        ("ENC(مدة التقادم)", "ENC(المدة سنة وفق النظام)", True),
        ("ENC(<b>الاختصاص</b>)", "ENC(يعرض الجواب الرأيين)", False),
    ]


def test_no_settled_block_when_the_merger_settled_nothing() -> None:
    db = _family_db()
    db.tables["workspace_items"][0]["metadata"]["resolved"] = []
    _, _, text = _render(db)
    assert "<settled>" not in text and '<merged searches="3"/>' in text


# ── Sources: the reports' searches are the merged answer's sources ────────────


def test_the_merged_answer_gets_its_reports_sources_credited_to_it() -> None:
    _, sources, _ = _render(_family_db())
    by_ref = {s.ref_id: s for s in sources}
    # High before medium, each source once, in the merger's order of the searches.
    assert [s.ref_id for s in sources] == ["reg:a1", "reg:a2", "reg:a3", "case:K7"]
    assert all(s.report_ids == [MERGED] for s in sources)
    # Only the merged answer's own citations: its reports were not read.
    assert by_ref["reg:a1"].cited_in == [("R1", 1)]
    assert by_ref["case:K7"].cited_in == [("R1", 2)]
    assert by_ref["reg:a3"].cited_in == []
    # The ruling's card comes from c3's search, not a bare {ref_id, domain} row.
    assert "**ملخص الحكم**: ملخص K7" in by_ref["case:K7"].block
    assert "(R1[2])" in by_ref["case:K7"].block


def test_a_pointed_report_reads_its_own_sources_and_citations() -> None:
    _, sources, _ = _render(_family_db(), _call(pointed_item_id="c5"))
    by_ref = {s.ref_id: s for s in sources}
    assert [s.ref_id for s in sources] == ["reg:a2", "reg:a3"]
    assert by_ref["reg:a3"].cited_in == [("R1", 1)] and by_ref["reg:a3"].report_ids == ["c5"]


# ── Code rules: one search, its reports' queries ──────────────────────────────


def test_the_merged_answers_asked_is_not_a_query_but_its_reports_queries_are() -> None:
    deps = _deps()
    out = AnalyzerOutputLLM(
        restatement="س", verdict="partial", points=[
            PointLLM(point="مدة التقادم", query=Q_C4),
            PointLLM(point="المحكمة المختصة", query=Q_C5),
            PointLLM(point="السؤال كله", query=MERGED_ASKED),
        ],
    )
    assert [p.query for p in unverified_points(deps, out)] == [MERGED_ASKED]


def test_a_pointed_reports_queries_are_only_its_own() -> None:
    deps = _deps(call=_call(pointed_item_id="c4"))
    out = AnalyzerOutputLLM(
        restatement="س", verdict="partial", points=[
            PointLLM(point="مدة التقادم", query=Q_C4),
            PointLLM(point="المحكمة المختصة", query=Q_C5),
        ],
    )
    assert [p.query for p in unverified_points(deps, out)] == [Q_C5]


def test_a_quote_from_the_merged_answer_resolves_its_citation_and_leans_on_it() -> None:
    deps = _deps()
    out = AnalyzerOutputLLM(
        restatement="س", verdict="sufficient",
        points=[PointLLM(point="مدة التقادم", query=Q_C4)],
        quotes=[QuoteLLM(source="R1", text="الجواب المدمج: المدة سنة من انتهاء العلاقة.")],
    )
    result = finalize(deps, out)
    assert result.verdict == "sufficient"
    (quote,) = result.quotes
    assert (quote.item_id, quote.report_id) == (MERGED, MERGED)
    # [1] and, by the same-paragraph lookahead, [2]: both resolve through R1's own
    # citations to the cards its reports' searches built.
    assert quote.source_name == "نظام العمل — المادة 1 · حكم التقادم"
    assert quote.cited_labels == ["S1", "S4"]
    assert quote.regulation_ids == ["law-1"]
    assert result.report_ids == [MERGED]


def test_an_opened_source_the_merged_answer_cited_leans_on_the_merged_answer() -> None:
    deps = _deps()
    deps.opened["S1"] = "نص المادة الأولى كاملًا"
    out = AnalyzerOutputLLM(
        restatement="س", verdict="sufficient",
        points=[PointLLM(point="مدة التقادم", query=Q_C4)],
        quotes=[QuoteLLM(source="S1", text="نص المادة الأولى كاملًا")],
    )
    (quote,) = finalize(deps, out).quotes
    assert (quote.report_id, quote.uncited) == (MERGED, False)


def test_a_gap_of_the_merged_answer_is_a_reported_gap() -> None:
    from agents.memory.artifact_analyzer.models import MissingLLM

    deps = _deps()
    out = AnalyzerOutputLLM(
        restatement="س", verdict="insufficient",
        points=[PointLLM(point="مدة التقادم", query=Q_C4)],
        missing=[MissingLLM(text="فجوة البحث الشامل", reported_gap=True)],
    )
    assert finalize(deps, out).verdict == "partial"  # D11


# ── End to end, with a scripted model ─────────────────────────────────────────


def _scripted(monkeypatch, quote_source: str, quote_text: str, query: str) -> list[str]:
    seen: list[str] = []
    steps = iter([{
        "restatement": "س", "verdict": "sufficient",
        "points": [{"point": "مدة التقادم", "query": query}],
        "quotes": [{"source": quote_source, "text": quote_text}],
        "missing": [],
    }])

    def respond(messages: list, info: Any) -> ModelResponse:
        for message in messages:
            if isinstance(message, ModelRequest):
                seen.extend(p.content for p in message.parts if isinstance(p, UserPromptPart))
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, next(steps))])

    monkeypatch.setattr(agent_mod, "get_agent_model", lambda _slot: FunctionModel(respond))
    return seen


def test_analyze_reads_the_merged_answer_alone(monkeypatch) -> None:
    seen = _scripted(monkeypatch, "R1", "الجواب المدمج: المدة سنة من انتهاء العلاقة.", Q_C4)
    result = asyncio.run(analyze(_call(), _family_db()))
    assert (result.verdict, result.degraded, result.reports_n) == ("sufficient", False, 1)
    assert result.report_ids == [MERGED]
    assert result.quotes[0].report_id == MERGED
    message = seen[0]
    assert '<merged searches="3"/>' in message and "<settled>" in message
    assert all(q in message for q in (Q_C4, Q_C5, Q_C3))
    assert message.count("<report ") == 1


def test_analyze_reads_the_report_the_user_points_at(monkeypatch) -> None:
    seen = _scripted(monkeypatch, "R1", "نص التقرير 5", Q_C5)
    result = asyncio.run(analyze(_call(pointed_item_id="c5"), _family_db()))
    assert (result.reports_n, result.report_ids) == (1, ["c5"])
    assert "<merged" not in seen[0] and MERGED_BODY not in seen[0]


# ── The prompt explains the new elements ──────────────────────────────────────


def test_prompt_explains_merged_and_settled() -> None:
    for phrase in (
        "A report marked <merged> is the merged answer of one «بحث شامل»",
        "Its <searched> holds the queries of all of them, and <sources> what they kept.",
        "<settled> lists the contradictions",
        'open="true"',
        "When reports conflict, the newest one wins. If a source",
        "- <report>: prior search reports, newest first. Each has a label (R1)",
    ):
        assert phrase in SYSTEM_PROMPT, phrase
    for gone in ("<merges>", "<merged_into>", "just before the reports it merged"):
        assert gone not in SYSTEM_PROMPT, gone
    assert all(line in SYSTEM_PROMPT_FULL_TEXT for line in SYSTEM_PROMPT.splitlines())


def test_the_orchestrator_passes_target_wi_as_the_pointed_report() -> None:
    import inspect

    from agents import orchestrator

    source = inspect.getsource(orchestrator._run_prior_check)
    assert "pointed_item_id=target_item_id," in source


# ── No family: byte-identical to the render before families ───────────────────


def _golden_db() -> FakeDB:
    corrections = [{
        "report_text": "قول خاطئ", "corrected_text": "قول صحيح", "source_name": "حكم",
        "domain": "cases", "open_key": "k1",
    }]
    return FakeDB(
        workspace_items=[
            # A merged item whose reports are all deleted: no family, read as before.
            _item("lone-merged", 9, "2026-11-05", metadata={
                "subtype": "extended_synthesis", "confidence": "medium",
                "children": ["gone-1", "gone-2"], "gaps": ["فجوة مدمجة"],
                "resolved": [{"topic": "خلاف", "decision": "قرار", "settled": True}],
            }),
            _item("gone-1", 7, "2026-11-04T10:00", deleted_at="2026-11-06"),
            _item("gone-2", 8, "2026-11-04T11:00", deleted_at="2026-11-06"),
            _item("r-new", 6, "2026-11-04", metadata={
                "confidence": "low", "reading_corrections": corrections,
            }),
            _item("r-mid", 5, "2026-11-03", metadata={"confidence": "odd", "gaps": []}, summary=""),
            _item("r-old", 4, "2026-11-02"),
            _item("other-user", 3, "2026-11-07", user_id="someone-else"),
        ],
        retrieval_artifacts=[
            {"artifact_id": "r-new", "user_id": USER, "deleted_at": None, "ura_json": {
                "sub_queries": [
                    {"query": "استعلام الأنظمة", "domain": "regulations"},
                    {"query": "استعلام الأحكام", "domain": "cases"},
                ],
                "produced_by": {"reg_search": True, "case_search": False},
                "sector_filter": ["القضاء"],
                "high_results": [_reg("c1"), {
                    "ref_id": "case:K1", "domain": "cases", "title": "حكم في نزاع",
                    "court": "المحكمة العامة", "city": "الرياض", "date_hijri": "1445",
                    "short_summary": "ملخص الحكم", "case_content": "نص الحكم",
                }],
                "medium_results": [_reg("c2", reg_status="ملغي — لم يعد سارياً")],
            }},
            {"artifact_id": "r-mid", "user_id": USER, "deleted_at": None, "ura_json": {
                "sub_queries": [{"query": "استعلام قديم", "domain": "cases"}],
                "high_results": [_reg("c1"), {
                    "ref_id": "compliance:h1", "domain": "compliance", "service_ref": "100",
                    "service_name": "خدمة", "provider_name": "جهة", "service_context": "وصف الخدمة",
                }],
            }},
        ],
        workspace_item_references=[
            {"wi_id": "r-new", "n": 1, "ref_id": "reg:c1", "domain": "regulations", "used": True},
            {"wi_id": "r-new", "n": 2, "ref_id": "case:K1", "domain": "cases", "used": True},
            {"wi_id": "r-mid", "n": 1, "ref_id": "reg:c1", "domain": "regulations", "used": True},
            {"wi_id": "lone-merged", "n": 1, "ref_id": "reg:c9", "domain": "regulations", "used": True},
            {"wi_id": "lone-merged", "n": 2, "ref_id": "reg:c1", "domain": "regulations", "used": True},
        ],
        chunks_v2=[
            {"id": "c1", "title": "المادة 1", "summary": "ملخص 1", "regulation_id": "law-1"},
            {"id": "c2", "title": "المادة 2", "summary": "ملخص 2", "regulation_id": "law-1"},
            {"id": "c9", "title": "المادة 9", "summary": "ملخص 9", "regulation_id": "law-2"},
        ],
    )


def _golden_call(**over: Any) -> AnalyzerCall:
    rows = [SimpleNamespace(role="assistant", content="رد <سابق>"), SimpleNamespace(role="user", content="الآن")]
    return _call(recent_messages=rows, **over)


#: Captured from the code before families (origin/master 6734b80), not hand-typed.
GOLDEN = {
    '': {
        'labels': [('R1', 'lone-merged'), ('R2', 'r-new'), ('R3', 'r-mid')],
        'sources': [('S1', 'reg:c1', [('R2', 1), ('R3', 1), ('R1', 2)], ['r-new', 'r-mid']), ('S2', 'case:K1', [('R2', 2)], ['r-new']), ('S3', 'reg:c2', [], ['r-new']), ('S4', 'compliance:h1', [], ['r-mid']), ('S5', 'reg:c9', [('R1', 1)], ['lone-merged'])],
        'text': (
            '<current_message>الآن</current_message>\n'
            '\n'
            '<conversation>\n'
            '<message role="assistant">رد &lt;سابق&gt;</message>\n'
            '</conversation>\n'
            '\n'
            '<report label="R1" confidence="medium">\n'
            '<title>تقرير 9</title>\n'
            '<asked>سؤال التقرير 9</asked>\n'
            '<searched>لا يوجد سجل لهذا البحث</searched>\n'
            '<content_md>\n'
            'نص التقرير 9 &lt;b&gt;وسم&lt;/b&gt; [1] وفقرة ثانية [2].\n'
            '</content_md>\n'
            '<gaps>\n'
            '  <gap>فجوة مدمجة</gap>\n'
            '</gaps>\n'
            '</report>\n'
            '\n'
            '<report label="R2" confidence="low">\n'
            '<title>تقرير 6</title>\n'
            '<asked>سؤال التقرير 6</asked>\n'
            '<searched>\n'
            '<searched_in>الأنظمة واللوائح والتعاميم والخدمات الحكومية</searched_in>\n'
            '<not_searched_in>الأحكام القضائية</not_searched_in>\n'
            '<sectors>القضاء</sectors>\n'
            '<query in="الأنظمة">استعلام الأنظمة</query>\n'
            '<query in="الأحكام">استعلام الأحكام</query>\n'
            '</searched>\n'
            '<content_md>\n'
            'نص التقرير 6 &lt;b&gt;وسم&lt;/b&gt; [1] وفقرة ثانية [2].\n'
            '</content_md>\n'
            '<gaps>\n'
            '  <report_summary>ملخص 6</report_summary>\n'
            '</gaps>\n'
            '<corrections>\n'
            'تصحيح بعد قراءة النص الكامل:\n'
            '- ورد في التقرير: «قول خاطئ». والصحيح وفق «حكم»: «قول صحيح».\n'
            '</corrections>\n'
            '</report>\n'
            '\n'
            '<report label="R3" confidence="medium">\n'
            '<title>تقرير 5</title>\n'
            '<asked>سؤال التقرير 5</asked>\n'
            '<searched>\n'
            '<searched_in>الأحكام القضائية</searched_in>\n'
            '<not_searched_in>الأنظمة واللوائح والتعاميم والخدمات الحكومية</not_searched_in>\n'
            '<query in="الأحكام">استعلام قديم</query>\n'
            '</searched>\n'
            '<content_md>\n'
            'نص التقرير 5 &lt;b&gt;وسم&lt;/b&gt; [1] وفقرة ثانية [2].\n'
            '</content_md>\n'
            '<gaps>\n'
            '\n'
            '</gaps>\n'
            '</report>\n'
            '\n'
            '<sources>\n'
            '### [S1] المادة 1  (R2[1]، R3[1]، R1[2])\n'
            '**النظام**: نظام التنفيذ\n'
            '**نطاق النظام**: جميع الأحكام\n'
            '**ملخص المقطع**: ملخص 1\n'
            '\n'
            '### [S2] حكم: حكم في نزاع  (R2[2])\n'
            '**المحكمة**: المحكمة العامة · الرياض · 1445\n'
            '**ملخص الحكم**: ملخص الحكم\n'
            '\n'
            '### [S3] المادة 2\n'
            '**النظام**: نظام التنفيذ\n'
            '**حالة النظام**: ملغي — لم يعد سارياً\n'
            '**نطاق النظام**: جميع الأحكام\n'
            '**ملخص المقطع**: ملخص 2\n'
            '\n'
            '### [S4] خدمة: خدمة\n'
            '**الجهة**: جهة\n'
            'وصف الخدمة\n'
            '\n'
            '### [S5] المادة 9  (R1[1])\n'
            '**النظام**: \n'
            '**نطاق النظام**: \n'
            '**ملخص المقطع**: ملخص 9\n'
            '</sources>'
        ),
    },
    'r-old,lone-merged': {
        'labels': [('R1', 'lone-merged'), ('R2', 'r-old')],
        'sources': [('S1', 'reg:c9', [('R1', 1)], ['lone-merged']), ('S2', 'reg:c1', [('R1', 2)], ['lone-merged'])],
        'text': (
            '<current_message>الآن</current_message>\n'
            '\n'
            '<conversation>\n'
            '<message role="assistant">رد &lt;سابق&gt;</message>\n'
            '</conversation>\n'
            '\n'
            '<report label="R1" confidence="medium">\n'
            '<title>تقرير 9</title>\n'
            '<asked>سؤال التقرير 9</asked>\n'
            '<searched>لا يوجد سجل لهذا البحث</searched>\n'
            '<content_md>\n'
            'نص التقرير 9 &lt;b&gt;وسم&lt;/b&gt; [1] وفقرة ثانية [2].\n'
            '</content_md>\n'
            '<gaps>\n'
            '  <gap>فجوة مدمجة</gap>\n'
            '</gaps>\n'
            '</report>\n'
            '\n'
            '<report label="R2" confidence="high">\n'
            '<title>تقرير 4</title>\n'
            '<asked>سؤال التقرير 4</asked>\n'
            '<searched>لا يوجد سجل لهذا البحث</searched>\n'
            '<content_md>\n'
            'نص التقرير 4 &lt;b&gt;وسم&lt;/b&gt; [1] وفقرة ثانية [2].\n'
            '</content_md>\n'
            '<gaps>\n'
            '  <gap>فجوة 4</gap>\n'
            '</gaps>\n'
            '</report>\n'
            '\n'
            '<sources>\n'
            '### [S1] المادة 9  (R1[1])\n'
            '**النظام**: \n'
            '**نطاق النظام**: \n'
            '**ملخص المقطع**: ملخص 9\n'
            '\n'
            '### [S2] المادة 1  (R1[2])\n'
            '**النظام**: \n'
            '**نطاق النظام**: \n'
            '**ملخص المقطع**: ملخص 1\n'
            '</sources>'
        ),
    },
}


@pytest.mark.parametrize("picks", ["", "r-old,lone-merged"])
def test_no_family_renders_byte_identical_to_before(picks: str) -> None:
    db = _golden_db()
    call = _golden_call(picked_item_ids=[p for p in picks.split(",") if p])
    reports = load_reports(db, call)
    sources = load_sources(db, reports)
    got = {
        "labels": [(r.label, r.item_id) for r in reports],
        "sources": [(s.label, s.ref_id, s.cited_in, s.report_ids) for s in sources],
        "text": render_turn_message(call, reports, sources),
    }
    assert got == GOLDEN[picks]
