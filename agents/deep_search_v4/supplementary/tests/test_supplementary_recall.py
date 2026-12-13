"""«البحث التكميلي» D24 — the earlier reports' cited sources the planner may recall."""
from __future__ import annotations

import pytest
from _supp_fixtures import CONVO, USER, FakeSupabase, article40, case, ref, report, reg, ura_row

from agents.deep_search_v4.planner.models import MAX_RECALL_REFS, SupplementaryPlannerDecision
from agents.deep_search_v4.planner.prompts import build_decider_instructions
from agents.deep_search_v4.planner.runner import settle_supplements
from agents.deep_search_v4.planner.tests.test_supplementary_flag_off_identity import identity_deps
from agents.deep_search_v4.supplementary.carry import rebuild_result
from agents.deep_search_v4.supplementary.recall import (
    RecallRef,
    load_prior_refs,
    parse_ref_id,
    recalled_sources,
    recalled_text,
    ref_title,
    render_cited_refs,
)
from agents.deep_search_v4.ura.schema import RegURAResult


class _Prior:
    def __init__(self, item_id: str, wi_seq: int | None) -> None:
        self.item_id, self.wi_seq = item_id, wi_seq


def _reg_row(uid: str, *, reg_title: str = "نظام تجريبي", content: str = "نص", rel: str = "medium") -> dict:
    return RegURAResult(
        ref_id=f"reg:{uid}", source_type="chunk", relevance=rel, reg_title=reg_title,
        chunk_content=content,
    ).model_dump()


# --------------------------------------------------------------------------- ids


@pytest.mark.parametrize("raw", ["WI-2·3", "wi-2·3", "WI-2:3", "WI-2/3", "WI-2 [3]", " WI - 2 · 3 ", "WI-2.3"])
def test_ids_written_any_way_resolve(raw):
    assert parse_ref_id(raw) == "WI-2·3"


@pytest.mark.parametrize("raw", ["WI-2", "3", "R3", "WI-2·", "", None, "المادة 3"])
def test_non_ids_do_not(raw):
    assert parse_ref_id(raw) is None


# --------------------------------------------------------------------------- titles


def test_a_chunk_is_titled_by_its_law_and_its_heading():
    row = _reg_row("x", reg_title="نظام حماية حقوق المؤلف", content="### المادة الثانية: المصنفات")
    title = ref_title(row, rebuild_result(row), "المادة الثانية – المادة الرابعة: نطاق المصنفات")
    assert title == "نظام حماية حقوق المؤلف: المادة الثانية – المادة الرابعة: نطاق المصنفات"


def test_an_ingest_id_title_falls_back_to_the_chunk_first_line():
    row = _reg_row("x", reg_title="لائحة التسجيل", content="\n## المادة الأولى:\n\nيكون للألفاظ…")
    assert ref_title(row, rebuild_result(row), "5000_regulation_2598") == "لائحة التسجيل: المادة الأولى"
    assert ref_title(row, rebuild_result(row), "") == "لائحة التسجيل: المادة الأولى"


def test_a_ruling_is_titled_as_its_card():
    row = case("C-1")
    title = ref_title(row, rebuild_result(row))
    assert title and "محكمة تجريبية" in title


def test_titles_stay_one_short_line():
    row = _reg_row("x", reg_title="ن" * 300, content="م")
    assert len(ref_title(row, rebuild_result(row))) <= 180


# --------------------------------------------------------------------------- load


def _world() -> FakeSupabase:
    wi1 = report("wi1", 1, minute=1, content="[1] [2]")
    wi2 = report("wi2", 2, minute=2, content="[1]")
    merged = report("m3", 3, minute=3, content="[1]", merged_children=["wi1", "wi2"])
    u1 = ura_row("wi1", "u1", sub_queries=[(0, "regulations", "س")],
                 high=[_reg_row("a", content="## المادة الأولى:\nنص", rel="high")],
                 medium=[_reg_row("b", content="### المادة الثانية\nنص"), article40()])
    u2 = ura_row("wi2", "u2", sub_queries=[(0, "cases", "س")], medium=[case("C-9")])
    refs = [
        ref("wi1", 2, "reg:b"), ref("wi1", 1, "reg:a"), ref("wi1", 3, "article:a40"),
        ref("wi1", 4, "reg:zz", used=False),
        ref("wi2", 1, "case:C-9"),
        ref("m3", 1, "reg:b"),           # the merged answer cites a member's source
        ref("m3", 2, "reg:gone"),        # …and one no search stored: not listed
    ]
    chunks = [{"id": "a", "title": "5000_regulation_1"}, {"id": "b", "title": "المادة الثانية: نطاق"}]
    return FakeSupabase({
        "workspace_items": [wi1, wi2, merged],
        "retrieval_artifacts": [u1, u2],
        "workspace_item_references": refs,
        "chunks_v2": chunks,
    })


def test_load_lists_each_reports_cited_sources_in_order():
    refs = load_prior_refs(
        _world(), user_id=USER, conversation_id=CONVO,
        prior_searches=[_Prior("wi1", 1), _Prior("wi2", 2), _Prior("m3", 3), _Prior("legacy", None)],
    )
    assert [(r.id, r.ref_id, r.alias, r.item_id) for r in refs] == [
        ("WI-1·1", "reg:a", "WI-1", "wi1"),
        ("WI-1·2", "reg:b", "WI-1", "wi1"),
        ("WI-2·1", "case:C-9", "WI-2", "wi2"),
        ("WI-3·1", "reg:b", "WI-3", "m3"),
    ]
    titles = {r.id: r.title for r in refs}
    assert titles["WI-1·1"] == "نظام تجريبي: المادة الأولى"          # ingest-id title → first line
    assert titles["WI-1·2"] == "نظام تجريبي: المادة الثانية: نطاق"   # the chunk's own title
    assert all(r.row for r in refs)


def test_load_reads_only_this_users_conversation():
    db = _world()
    load_prior_refs(db, user_id=USER, conversation_id=CONVO, prior_searches=[_Prior("wi1", 1)])
    (arts,) = db.filters_on("retrieval_artifacts")
    assert ("eq", "user_id", USER) in arts and ("eq", "conversation_id", CONVO) in arts
    (refs,) = db.filters_on("workspace_item_references")
    assert ("eq", "used", True) in refs


def test_load_never_raises():
    db = _world()
    db.fail = {"retrieval_artifacts"}
    assert load_prior_refs(db, user_id=USER, conversation_id=CONVO, prior_searches=[_Prior("wi1", 1)]) == []
    assert load_prior_refs(None, user_id=USER, conversation_id=CONVO, prior_searches=[_Prior("wi1", 1)]) == []


def test_load_caps_the_lines_per_report(monkeypatch):
    monkeypatch.setattr("agents.deep_search_v4.supplementary.recall.MAX_REFS_PER_REPORT", 1)
    refs = load_prior_refs(_world(), user_id=USER, conversation_id=CONVO, prior_searches=[_Prior("wi1", 1)])
    assert [r.id for r in refs] == ["WI-1·1"]


# --------------------------------------------------------------------------- sources


def _recall(id_: str, ref_id: str, row: dict, item_id: str = "wi1", alias: str = "WI-1") -> RecallRef:
    return RecallRef(id=id_, alias=alias, item_id=item_id, n=1, ref_id=ref_id, domain="regulations",
                     title="ت", row=row)


def test_the_expanders_read_the_text_the_aggregator_reads(monkeypatch):
    r = _recall("WI-1·1", "reg:a", reg("a"))
    assert recalled_text(r) == "نص مادة تجريبية a"
    monkeypatch.setattr("agents.deep_search_v4.supplementary.recall.MAX_RECALL_TEXT_CHARS", 5)
    assert recalled_text(r) == "نص ما …"
    assert recalled_text(_recall("WI-1·2", "reg:x", {"ref_id": "reg:x"})) == ""


def test_recalled_sources_are_citable_copies_from_the_citing_report():
    out = recalled_sources([
        _recall("WI-1·1", "reg:a", reg("a", "high", [0, 3])),
        _recall("WI-3·1", "reg:a", reg("a", "high", [0]), item_id="m3", alias="WI-3"),  # same source
        _recall("WI-1·2", "reg:b", reg("b", sq=[1])),
    ])
    assert [(s.ref_id, s.origin_alias, s.relevance, s.origin_sub_query_index) for s in out] == [
        ("reg:a", "WI-1", "high", -1), ("reg:b", "WI-1", "medium", -1),
    ]
    assert all(s.result.appears_in_sub_queries == [] for s in out)


# --------------------------------------------------------------------------- planner


UUID_1 = "11111111-1111-1111-1111-111111111111"
UUID_3 = "22222222-2222-2222-2222-222222222222"


def _shown() -> dict:
    refs = [
        _recall("WI-1·1", "reg:a", reg("a")),
        _recall("WI-1·2", "reg:b", reg("b")),
        _recall("WI-3·4", "reg:a", reg("a"), item_id=UUID_3, alias="WI-3"),  # reg:a again
    ]
    refs[0].item_id = refs[1].item_id = UUID_1
    return {r.id: r for r in refs}


def _deps(**extra):
    deps = identity_deps(supplementary_on=True, prior_refs=_shown())
    for key, value in extra.items():
        setattr(deps, key, value)
    return deps


def _decision(**kw) -> SupplementaryPlannerDecision:
    return SupplementaryPlannerDecision(mode="reg_compliance_led", rationale="ر", **kw)


def test_recall_refs_settled_to_shown_ids_one_per_source():
    out = settle_supplements(
        _decision(supplements=["WI-3"], recall_refs=["WI-1:2", "WI-9·1", "WI-1·1", "WI-3·4", "WI-1·2", "نص"]),
        _deps(),
    )
    # WI-3·4 is the same source as WI-1·1: kept once.
    assert out.recall_refs == ["WI-1·2", "WI-1·1"]


def test_recall_refs_need_a_report_and_the_flag():
    assert settle_supplements(_decision(recall_refs=["WI-1·1"]), _deps()).recall_refs == []
    deps = _deps(supplementary_on=False)
    assert settle_supplements(_decision(supplements=["WI-3"], recall_refs=["WI-1·1"]), deps).recall_refs == []


def test_recall_refs_cap():
    shown = {}
    for n in range(1, 15):
        r = _recall(f"WI-1·{n}", f"reg:{n}", reg(str(n)))
        r.item_id = UUID_1
        shown[r.id] = r
    out = settle_supplements(
        _decision(supplements=["WI-1"], recall_refs=list(shown)), _deps(prior_refs=shown),
    )
    assert MAX_RECALL_REFS == 10
    assert out.recall_refs == list(shown)[:10]


def test_cited_refs_render_under_their_report_for_the_flagged_decider_only():
    deps = _deps()
    flagged = build_decider_instructions(deps, supplementary=True)
    block = render_cited_refs([deps.prior_refs["WI-1·1"], deps.prior_refs["WI-1·2"]])
    assert block in flagged
    assert flagged.index("<cited_refs>") > flagged.index('wi="WI-1"')
    assert "WI-1·1 — ت" in flagged
    assert "<cited_refs>" not in build_decider_instructions(deps)


def test_cited_refs_escape_their_titles():
    r = _recall("WI-1·1", "reg:a", reg("a"))
    r.title = "نص <b>&</b>"
    assert "نص &lt;b&gt;&amp;&lt;/b&gt;" in render_cited_refs([r])
