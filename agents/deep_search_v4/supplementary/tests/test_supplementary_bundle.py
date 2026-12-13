"""build_bundle end to end on synthetic rows: scope, masking, fail-soft (plan §10, §13)."""
from __future__ import annotations

import logging

import pytest
from _supp_fixtures import CONVO, OTHER_USER, USER, db, reg, ref, report, run, ura_row

from agents.deep_search_v4.supplementary import (
    CompletionBundle,
    build_bundle,
    inject_carried,
)
from agents.deep_search_v4.ura.schema import RegURAResult, UnifiedRetrievalArtifact
from backend.app.services import masking_service


def _world(**fail) -> object:
    """WI-1 (searched) ← WI-2 (a completion of WI-1, cites two of WI-1's sources)."""
    wi1 = report("wi1", 1, minute=1, content="الخلاصة الأولى [1]، والملف [F3·S7].")
    wi2 = report("wi2", 2, minute=2, content="تكملة [1] و [2].", supplements=["wi1"])
    foreign = report("foreign", 7, minute=9, user_id=OTHER_USER, content="لا يُقرأ")
    u1 = ura_row(
        "wi1", "u1",
        sub_queries=[(0, "regulations", "سؤال أول"), (1, "regulations", "سؤال ثانٍ"),
                     (2, "regulations", "سؤال ثالث")],
        high=[reg("a", "high", [0])],
        medium=[reg("b", sq=[0]), reg("c", sq=[0]), reg("d", sq=[1]), reg("e", sq=[1]), reg("f", sq=[2])],
    )
    u2 = ura_row("wi2", "u2", sub_queries=[(0, "regulations", "سؤال الإكمال")], medium=[reg("g", sq=[0])])
    runs = [run("u1", 0, ["a", "b", "c"]), run("u1", 1, ["d", "e"]), run("u1", 2, ["f"]),
            run("u2", 0, ["g"])]
    refs = [
        ref("wi1", 1, "reg:a"),
        ref("wi2", 1, "reg:d"), ref("wi2", 2, "reg:e"),
        ref("foreign", 1, "reg:b"),
    ]
    return db([wi1, wi2, foreign], [u1, u2], runs, refs, **fail)


def test_bundle_assembles_chain_grades_carry_and_text():
    supabase = _world()
    bundle = build_bundle(
        supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md="نقطة تجريبية",
    )
    assert isinstance(bundle, CompletionBundle)
    assert [r.alias for r in bundle.picked] == ["WI-2"]
    assert [r.alias for r in bundle.chain] == ["WI-2", "WI-1"]
    groups = {(g.report_alias, g.index): g.group for g in bundle.graded}
    # wi1/0 kept a,b,c, only a cited → G3; wi1/1 d,e cited by WI-2 → G2; the rest kept ≤1.
    assert groups == {("WI-1", 0): "G3", ("WI-1", 1): "G2", ("WI-1", 2): "G1", ("WI-2", 0): "G1"}
    assert [c.ref_id for c in bundle.carried] == ["reg:b", "reg:c"]
    # The aggregator reads the picked report only, its marks and chips stripped.
    assert bundle.prior_reports == [
        {"alias": "WI-2", "title": "عنوان تجريبي 2", "body_md": "تكملة و.", "cites": []},
    ]
    assert bundle.focus_md == "نقطة تجريبية"
    assert bundle.expander_body_reg_md.split("\n") == [
        "<focus>", "نقطة تجريبية", "</focus>", "<earlier_sub_queries>",
        "- G1 «لم يُجب» · WI-2 · الأنظمة: سؤال الإكمال",
        "- G1 «لم يُجب» · WI-1 · الأنظمة: سؤال ثالث",
        "- G2 «حُسم في WI-2» · WI-1 · الأنظمة: سؤال ثانٍ",
        "- G3 «نُقلت مصادره» · WI-1 · الأنظمة: سؤال أول",
        "</earlier_sub_queries>",
    ]
    # No case sub-query in this chain: the case expander gets the focus alone.
    assert bundle.expander_body_case_md == "<focus>\nنقطة تجريبية\n</focus>"
    assert not hasattr(bundle, "expander_body_md")
    assert bundle.metadata == {
        "chain": ["WI-2", "WI-1"],
        "chain_item_ids": ["wi2", "wi1"],
        "graded": {"g1": 2, "g2": 1, "g3": 1},
        "exhausted": 0,
        "skipped": {"articles": 0, "too_long": 0, "no_text": 0},
        "carried": [
            {"ref_id": "reg:b", "origin_item_id": "wi1", "origin_sub_query_index": 0},
            {"ref_id": "reg:c", "origin_item_id": "wi1", "origin_sub_query_index": 0},
        ],
        "recalled": [],
        "carry_candidates": 2,
        "ceiling_hit": False,
        "expander_lines": {"reg": 4, "case": 0},
    }


def test_recalled_sources_go_first_and_reach_the_expander_in_full():
    """D24/D26: the planner recalled WI-2's [2] (reg:e) and WI-1's [1] (reg:a).
    Both go in first, the citing report as origin; the uncited b, c follow; the
    reg expander reads both in full; the picked WI-2 names the one it cited."""
    from agents.deep_search_v4.supplementary.recall import RecallRef

    supabase = _world()
    recalled = [
        RecallRef(id="WI-2·2", alias="WI-2", item_id="wi2", n=2, ref_id="reg:e", domain="regulations",
                  title="نظام تجريبي: المادة الخامسة", row=reg("e", sq=[1])),
        RecallRef(id="WI-1·1", alias="WI-1", item_id="wi1", n=1, ref_id="reg:a", domain="regulations",
                  title="نظام تجريبي: المادة الأولى", row=reg("a", "high", [0])),
    ]
    bundle = build_bundle(
        supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None,
        recalled=recalled,
    )
    assert [(c.ref_id, c.origin_alias, c.relevance) for c in bundle.carried] == [
        ("reg:e", "WI-2", "medium"), ("reg:a", "WI-1", "high"), ("reg:b", "WI-1", "medium"),
        ("reg:c", "WI-1", "medium"),
    ]
    assert bundle.carried[0].result.appears_in_sub_queries == []
    assert bundle.metadata["recalled"] == ["WI-2·2", "WI-1·1"]
    assert bundle.metadata["carried"][:2] == [
        {"ref_id": "reg:e", "origin_item_id": "wi2", "origin_sub_query_index": -1, "recalled": True},
        {"ref_id": "reg:a", "origin_item_id": "wi1", "origin_sub_query_index": -1, "recalled": True},
    ]
    body = bundle.expander_body_reg_md
    assert body[body.index("<recalled_sources>"):].split("\n") == [
        "<recalled_sources>",
        '<source from="WI-2" title="نظام تجريبي: المادة الخامسة">',
        "نص مادة تجريبية e",
        "</source>",
        '<source from="WI-1" title="نظام تجريبي: المادة الأولى">',
        "نص مادة تجريبية a",
        "</source>",
        "</recalled_sources>",
    ]
    # WI-2 cites reg:d [1] and reg:e [2]; of the recalled, only reg:e is its own.
    assert [(r["alias"], r["cites"]) for r in bundle.prior_reports] == [("WI-2", ["reg:e"])]
    # No ruling recalled: the case expander has nothing at all this time.
    assert bundle.expander_body_case_md is None


def test_recalled_sources_share_the_ceiling(monkeypatch):
    """A ceiling of 2 with one recalled source leaves room for one carried one."""
    from agents.deep_search_v4.supplementary.recall import RecallRef

    monkeypatch.setattr("agents.deep_search_v4.supplementary.CEILING", 2)
    recalled = [RecallRef(id="WI-1·1", alias="WI-1", item_id="wi1", n=1, ref_id="reg:a",
                          domain="regulations", title="ت", row=reg("a", "high", [0]))]
    bundle = build_bundle(
        _world(), user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None,
        recalled=recalled,
    )
    assert [c.ref_id for c in bundle.carried] == ["reg:a", "reg:b"]
    assert bundle.metadata["carry_candidates"] == 2


def test_a_source_is_carried_once_even_when_its_carrier_is_not_in_the_chain():
    """D22: WI-3 carried b and c from WI-1 and cited neither. Picking WI-1 alone
    (WI-3 is not in its chain) must not carry them a second time: WI-1's
    sub-query 0 is sufficient — G2, settled in WI-3."""
    wi1 = report("wi1", 1, minute=1, content="الخلاصة [1].")
    wi3 = report("wi3", 3, minute=3, content="تكملة بلا إحالة.", supplements=["wi1"],
                 injected=["reg:b", "reg:c"])
    u1 = ura_row("wi1", "u1", sub_queries=[(0, "regulations", "سؤال أول")],
                 high=[reg("a", "high", [0])], medium=[reg("b", sq=[0]), reg("c", sq=[0])])
    supabase = db([wi1, wi3], [u1], [run("u1", 0, ["a", "b", "c"])], [ref("wi1", 1, "reg:a")])
    bundle = build_bundle(
        supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["wi1"], focus_md=None,
    )
    assert [r.alias for r in bundle.chain] == ["WI-1"]
    assert bundle.carried == []
    [g] = bundle.graded
    assert (g.group, g.exhausted, g.settled_in) == ("G2", True, "WI-3")
    assert bundle.metadata["exhausted"] == 1
    assert bundle.metadata["graded"] == {"g1": 0, "g2": 1, "g3": 0}
    assert bundle.expander_body_reg_md.split("\n")[1] == "- G2 «حُسم في WI-3» · WI-1 · الأنظمة: سؤال أول"


def test_every_scoped_read_filters_user_and_conversation():
    supabase = _world()
    build_bundle(supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None)
    for table in ("workspace_items", "retrieval_artifacts"):
        for spec in supabase.filters_on(table):
            assert ("eq", "user_id", USER) in spec and ("eq", "conversation_id", CONVO) in spec
    # The tables with no user column are read only by ids the scoped reads returned.
    assert supabase.filters_on("reranker_runs") == [[("in", "ura_id", ["u1", "u2"])]]
    assert supabase.filters_on("workspace_item_references") == [[("in", "wi_id", ["wi1", "wi2"])]]


def test_a_report_of_another_user_is_never_picked():
    supabase = _world()
    assert build_bundle(
        supabase, user_id=USER, conversation_id=CONVO, picked_item_ids=["foreign"], focus_md=None,
    ) is None


def test_texts_encoded_and_mappings_persisted_before_return(monkeypatch):
    events: list[str] = []
    codec = object()

    def fake_encode(text):
        events.append("encode")
        return f"⟦{text}⟧" if text else text

    def fake_persist(supabase, user_id, active):
        assert user_id == USER and active is codec
        events.append("persist")
        return 1

    monkeypatch.setattr(masking_service, "encode_active", fake_encode)
    monkeypatch.setattr(masking_service, "active_codec", lambda: codec)
    monkeypatch.setattr(masking_service, "persist_new_mappings", fake_persist)

    bundle = build_bundle(
        _world(), user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md="نقطة",
    )
    assert bundle.prior_reports[0]["body_md"] == "⟦تكملة و.⟧"
    assert bundle.prior_reports[0]["title"] == "⟦عنوان تجريبي 2⟧"
    assert {g.text for g in bundle.graded} == {"⟦سؤال أول⟧", "⟦سؤال ثانٍ⟧", "⟦سؤال ثالث⟧", "⟦سؤال الإكمال⟧"}
    assert "· WI-1 · الأنظمة: ⟦سؤال أول⟧" in bundle.expander_body_reg_md
    # The focus arrives already encoded by the planner side: passed through.
    assert "<focus>\nنقطة\n</focus>" in bundle.expander_body_reg_md
    assert events.count("persist") == 1 and events[-1] == "persist"


@pytest.mark.parametrize(
    "table", ["workspace_items", "retrieval_artifacts", "reranker_runs", "workspace_item_references"],
)
def test_any_load_failure_is_none_and_a_warning(table, caplog):
    with caplog.at_level(logging.WARNING, logger="agents.deep_search_v4.supplementary"):
        bundle = build_bundle(
            _world(fail={table}), user_id=USER, conversation_id=CONVO,
            picked_item_ids=["wi2"], focus_md="نقطة",
        )
    assert bundle is None
    assert any("ordinary search" in r.getMessage() for r in caplog.records)


def test_loader_exception_is_none(monkeypatch, caplog):
    import agents.deep_search_v4.supplementary as supp

    def boom(*_a, **_k):
        raise ValueError("synthetic")

    monkeypatch.setattr(supp, "load_chain_data", boom)
    with caplog.at_level(logging.WARNING, logger="agents.deep_search_v4.supplementary"):
        assert build_bundle(_world(), user_id=USER, conversation_id=CONVO,
                            picked_item_ids=["wi2"], focus_md=None) is None
    assert any("ValueError" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("missing", ["supabase", "user_id", "conversation_id", "picked"])
def test_nothing_to_do_is_none(missing):
    kwargs = dict(user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None)
    supabase = None if missing == "supabase" else _world()
    if missing == "picked":
        kwargs["picked_item_ids"] = []
    elif missing != "supabase":
        kwargs[missing] = ""
    assert build_bundle(supabase, **kwargs) is None


def test_carried_sources_inject_into_a_fresh_ura():
    bundle = build_bundle(_world(), user_id=USER, conversation_id=CONVO, picked_item_ids=["wi2"], focus_md=None)
    fresh = UnifiedRetrievalArtifact(
        medium_results=[RegURAResult(ref_id="reg:c", source_type="chunk", relevance="medium",
                                     appears_in_sub_queries=[0])],
    )
    assert inject_carried(fresh, bundle.carried) == ["reg:b"]
    assert [r.ref_id for r in fresh.medium_results] == ["reg:c", "reg:b"]
    assert fresh.medium_results[0].appears_in_sub_queries == [0]


def test_one_body_per_expander_each_its_own_side_each_capped():
    rep = report("r1", 5, minute=1, content="")
    sub_queries = [(i, "regulations", f"سؤال أنظمة {i}") for i in range(70)]
    sub_queries += [(70 + i, "cases", f"سؤال أحكام {i}") for i in range(5)]
    u = ura_row("r1", "u1", sub_queries=sub_queries)
    runs = [run("u1", i, []) for i in range(70)]
    runs += [run("u1", 70 + i, [], family="case_search") for i in range(5)]
    bundle = build_bundle(db([rep], [u], runs), user_id=USER, conversation_id=CONVO,
                          picked_item_ids=["r1"], focus_md="نقطة")
    reg_lines = [ln for ln in bundle.expander_body_reg_md.split("\n") if ln.startswith("- ")]
    case_lines = [ln for ln in bundle.expander_body_case_md.split("\n") if ln.startswith("- ")]
    assert len(reg_lines) == 60 and all("الأنظمة" in ln for ln in reg_lines)
    assert len(case_lines) == 5 and all("الأحكام" in ln for ln in case_lines)
    assert bundle.expander_body_reg_md.startswith("<focus>\nنقطة\n</focus>\n")
    assert bundle.expander_body_case_md.startswith("<focus>\nنقطة\n</focus>\n")
    assert bundle.metadata["expander_lines"] == {"reg": 60, "case": 5}
    assert len(bundle.graded) == 75


def test_a_response_at_the_row_cap_is_read_as_cut():
    supabase = _world()
    supabase.tables["workspace_item_references"] += [ref("wi1", 100 + i, f"reg:z{i}") for i in range(1000)]
    assert build_bundle(supabase, user_id=USER, conversation_id=CONVO,
                        picked_item_ids=["wi2"], focus_md=None) is None
