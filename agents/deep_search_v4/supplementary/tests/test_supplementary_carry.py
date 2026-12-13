"""Carried sources (plan §6, §13 «Carry»)."""
from __future__ import annotations

from _supp_fixtures import article40, case, circular, principle, reg, ref, report, run, service, ura_row

from agents.deep_search_v4.supplementary.carry import (
    carried_before_map,
    inject_carried,
    select_carried,
    settle_exhausted,
)
from agents.deep_search_v4.supplementary.chain import resolve_chain
from agents.deep_search_v4.supplementary.grade import grade_chain
from agents.deep_search_v4.supplementary.load import ChainData
from agents.deep_search_v4.supplementary.models import CarriedSource
from agents.deep_search_v4.ura.schema import (
    ArticleURAResult,
    CaseURAResult,
    CircularURAResult,
    ComplianceURAResult,
    PrincipleURAResult,
    RegURAResult,
    UnifiedRetrievalArtifact,
)


def _data(content: dict, uras: list[dict], runs: list[dict] = (), refs: list[dict] = ()) -> ChainData:
    data = ChainData(content=dict(content))
    for row in uras:
        data.uras[row["artifact_id"]] = row["ura_json"]
        data.ura_ids[row["artifact_id"]] = row["ura_id"]
    owner = {v: k for k, v in data.ura_ids.items()}
    for r in runs:
        data.runs.setdefault(owner[r["ura_id"]], []).append(r)
    for r in refs:
        data.refs.setdefault(r["wi_id"], []).append(r)
    return data


def _carry(chain, data, **kw):
    grading = grade_chain(chain, data)
    return select_carried(chain, grading.graded, data, grading.cited, **kw)


def test_uncited_sources_of_g3_only_cited_excluded_origin_recorded():
    rep = report("r1", 3, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row(
        "r1", "u1",
        sub_queries=[(0, "regulations", "س0"), (1, "regulations", "س1")],
        high=[reg("a", "high", [0])],
        medium=[reg("b", sq=[0]), reg("c", sq=[0]), reg("d", sq=[1]), reg("e", sq=[1])],
    )
    # s0 kept a, b, c and the body cites a → G3. s1 kept d, e, both cited → G2.
    runs = [run("u1", 0, ["a", "b", "c"]), run("u1", 1, ["d", "e"])]
    refs = [ref("r1", 1, "reg:a"), ref("r1", 2, "reg:d"), ref("r1", 3, "reg:e")]
    carried, qualified = _carry(chain, _data({"r1": "[1] [2] [3]"}, [u], runs, refs))
    assert [c.ref_id for c in carried] == ["reg:b", "reg:c"]
    assert qualified == 2
    assert all(
        (c.origin_item_id, c.origin_alias, c.origin_sub_query_index) == ("r1", "WI-3", 0) for c in carried
    )


def test_order_high_then_kept_by_then_most_recent_report():
    old = report("old", 1, minute=1)
    new = report("new", 2, minute=2, supplements=["old"])
    chain = resolve_chain([new, old], ["new"])
    u_old = ura_row(
        "old", "u_old", sub_queries=[(0, "regulations", "س"), (1, "regulations", "س")],
        high=[reg("h_old", "high", [0])],
        medium=[reg("m_twice", sq=[0, 1]), reg("m_old", sq=[0]), reg("pad", sq=[1]), reg("pad2", sq=[1])],
    )
    u_new = ura_row(
        "new", "u_new", sub_queries=[(0, "regulations", "س")],
        medium=[reg("m_new", sq=[0]), reg("m_new2", sq=[0]), reg("m_new3", sq=[0])],
    )
    runs = [
        run("u_old", 0, ["h_old", "m_twice", "m_old"]),
        run("u_old", 1, ["m_twice", "pad", "pad2"]),
        run("u_new", 0, ["m_new", "m_new2", "m_new3"]),
    ]
    carried, _ = _carry(chain, _data({}, [u_old, u_new], runs))
    order = [c.ref_id for c in carried]
    assert order[0] == "reg:h_old"                       # high first
    assert order[1] == "reg:m_twice"                     # kept by 2 sub-queries
    assert order[2:5] == ["reg:m_new", "reg:m_new2", "reg:m_new3"]  # the newer report
    assert carried[1].kept_by == 2
    assert {c.ref_id for c in carried} >= {"reg:m_old", "reg:pad", "reg:pad2"}


def test_ceiling_of_twenty_and_qualified_count():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    ids = [f"s{i:02d}" for i in range(27)]
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "س")], medium=[reg(i, sq=[0]) for i in ids])
    carried, qualified = _carry(chain, _data({}, [u], [run("u1", 0, ids)]))
    assert len(carried) == 20 and qualified == 27
    assert [c.ref_id for c in carried] == [f"reg:{i}" for i in ids[:20]]


def test_dedupe_across_reports_newest_origin_and_high_wins():
    a = report("a", 1, minute=1)
    b = report("b", 2, minute=2, supplements=["a"])
    chain = resolve_chain([b, a], ["b"])
    u_a = ura_row("a", "ua", sub_queries=[(0, "regulations", "س")],
                  high=[reg("shared", "high", [0])], medium=[reg("x", sq=[0]), reg("y", sq=[0])])
    u_b = ura_row("b", "ub", sub_queries=[(0, "regulations", "س")],
                  medium=[reg("shared", sq=[0]), reg("z", sq=[0]), reg("w", sq=[0])])
    runs = [run("ua", 0, ["shared", "x", "y"]), run("ub", 0, ["shared", "z", "w"])]
    carried, qualified = _carry(chain, _data({}, [u_a, u_b], runs))
    shared = [c for c in carried if c.ref_id == "reg:shared"]
    assert len(shared) == 1 and qualified == 5
    # Kept high by the older report: that occurrence is carried.
    assert (shared[0].relevance, shared[0].origin_item_id, shared[0].kept_by) == ("high", "a", 2)
    assert isinstance(shared[0].result, RegURAResult) and shared[0].result.relevance == "high"


def test_typed_rebuild_per_domain_articles_never_carried():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    rows = [reg("r", sq=[0]), case("CR-9", sq=[1]), principle("p", sq=[0]), service("abc", sq=[0]),
            circular("c", sq=[0]), article40([0, 1])]
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "س"), (1, "cases", "س")], medium=rows)
    runs = [
        run("u1", 0, ["r", "p", "svc-uuid", "c"]),
        # The ruling's run stores cases.id, never its case_ref; the URA's record finds the row.
        run("u1", 1, ["cid-1", "cid-2", "cid-3"], family="case_search"),
    ]
    carried, _ = _carry(chain, _data({}, [u], runs))
    by_ref = {c.ref_id: c.result for c in carried}
    assert set(by_ref) == {"reg:r", "case:CR-9", "principle:p", "compliance:abc", "circular:c"}
    assert isinstance(by_ref["reg:r"], RegURAResult)
    assert isinstance(by_ref["case:CR-9"], CaseURAResult)
    assert isinstance(by_ref["principle:p"], PrincipleURAResult)
    assert isinstance(by_ref["compliance:abc"], ComplianceURAResult)
    assert isinstance(by_ref["circular:c"], CircularURAResult)
    assert by_ref["case:CR-9"].case_content.startswith("ملخص حكم")
    assert all(r.appears_in_sub_queries == [] for r in by_ref.values())


def test_a_row_that_no_longer_validates_is_skipped():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    broken = principle("p", sq=[0])
    del broken["principle_id"]
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "س")],
                medium=[broken, reg("a", sq=[0]), reg("b", sq=[0])])
    carried, qualified = _carry(chain, _data({}, [u], [run("u1", 0, ["p", "a", "b"])]))
    assert [c.ref_id for c in carried] == ["reg:a", "reg:b"] and qualified == 2


def test_no_g3_no_carry():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "س")], medium=[reg("a", sq=[0])])
    assert _carry(chain, _data({}, [u], [run("u1", 0, ["a"])])) == ([], 0)


# -- carried at most once (D22) -------------------------------------------------


def _carried_twice_setup(injected: list[str], wi2_content: str = "", wi2_refs: list[dict] = ()):
    """WI-1 searched: sub-query 0 kept a, b, c (none cited) → G3. WI-2 is the
    completion that carried ``injected`` into itself."""
    wi1 = report("r1", 1, minute=1)
    wi2 = report("r2", 2, minute=2, supplements=["r1"], injected=injected)
    chain = resolve_chain([wi2, wi1], ["r2"])
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "س")],
                medium=[reg("a", sq=[0]), reg("b", sq=[0]), reg("c", sq=[0])])
    data = _data({"r1": "", "r2": wi2_content}, [u], [run("u1", 0, ["a", "b", "c"])], list(wi2_refs))
    before = carried_before_map(chain.reports)
    grading = grade_chain(chain, data)
    exhausted = settle_exhausted(chain, grading.graded, data, grading.cited, before)
    carried, qualified = select_carried(chain, grading.graded, data, grading.cited, carried_before=before)
    return grading.graded, exhausted, carried, qualified


def test_a_source_carried_once_is_never_carried_again():
    graded, exhausted, carried, qualified = _carried_twice_setup(["reg:a", "reg:b"])
    # c was never carried: the sub-query still has a source to carry → stays G3.
    assert [c.ref_id for c in carried] == ["reg:c"] and qualified == 1
    assert exhausted == 0
    assert [(g.group, g.exhausted) for g in graded] == [("G3", False)]


def test_g3_whose_uncited_sources_were_all_carried_once_is_sufficient():
    graded, exhausted, carried, qualified = _carried_twice_setup(["reg:a", "reg:b", "reg:c"])
    assert (carried, qualified, exhausted) == ([], 0, 1)
    [g] = graded
    assert (g.group, g.exhausted, g.settled_in) == ("G2", True, "WI-2")


def test_carried_and_cited_there_is_settled_the_rest_spent():
    # WI-2 cited a (one cite: still G3 by citations); b and c went unused twice.
    graded, exhausted, carried, _ = _carried_twice_setup(
        ["reg:a", "reg:b", "reg:c"], wi2_content="[1]", wi2_refs=[ref("r2", 1, "reg:a")],
    )
    [g] = graded
    assert (g.cited, g.group, g.exhausted, carried, exhausted) == (1, "G2", True, [], 1)


def test_no_report_carried_anything_changes_nothing():
    graded, exhausted, carried, _ = _carried_twice_setup([])
    assert exhausted == 0 and [c.ref_id for c in carried] == ["reg:a", "reg:b", "reg:c"]
    assert graded[0].group == "G3" and not graded[0].exhausted


def test_carried_before_map_names_the_newest_report_and_both_key_forms():
    older = resolve_chain([report("r1", 1, minute=1, injected=["reg:x"])], ["r1"]).reports
    newer = resolve_chain([report("r2", 2, minute=2, injected=["reg:x", "case:CR-9"])], ["r2"]).reports
    before = carried_before_map([*newer, *older])  # newest first
    assert before == {"reg:x": "WI-2", "x": "WI-2", "case:CR-9": "WI-2", "CR-9": "WI-2"}


# -- inject_carried -----------------------------------------------------------


def _source(result, relevance="medium") -> CarriedSource:
    return CarriedSource(result.ref_id, relevance, "old", "WI-1", 0, 1, result)


def _fresh_ura() -> UnifiedRetrievalArtifact:
    return UnifiedRetrievalArtifact(
        high_results=[RegURAResult(ref_id="reg:f1", source_type="chunk", relevance="high",
                                   appears_in_sub_queries=[0])],
        medium_results=[
            RegURAResult(ref_id="reg:f2", source_type="chunk", relevance="medium", appears_in_sub_queries=[1]),
            ArticleURAResult(ref_id="article:a40", relevance="medium", article_id="a40"),
        ],
    )


def test_inject_appends_at_tier_end_fresh_wins_and_clears_indexes():
    ura = _fresh_ura()
    carried_high = RegURAResult(ref_id="reg:c1", source_type="chunk", relevance="high", appears_in_sub_queries=[4])
    carried_med = RegURAResult(ref_id="reg:c2", source_type="chunk", relevance="medium", appears_in_sub_queries=[2])
    dup = RegURAResult(ref_id="reg:f2", source_type="chunk", relevance="medium", chunk_content="قديم")
    injected = inject_carried(
        ura, [_source(carried_high, "high"), _source(dup), _source(carried_med), _source(carried_med)],
    )
    assert injected == ["reg:c1", "reg:c2"]
    assert [r.ref_id for r in ura.high_results] == ["reg:f1", "reg:c1"]
    # After the Article 40 pin, which stays where it was.
    assert [r.ref_id for r in ura.medium_results] == ["reg:f2", "article:a40", "reg:c2"]
    assert ura.medium_results[0].chunk_content == ""          # the fresh copy, untouched
    assert ura.high_results[1].appears_in_sub_queries == []
    assert carried_high.appears_in_sub_queries == [4]         # the bundle's object is not mutated
    assert ura.high_results[1] is not carried_high


def test_inject_round_trips_through_the_stored_shape():
    ura = _fresh_ura()
    inject_carried(ura, [_source(CaseURAResult(ref_id="case:CR-1", source_type="case", relevance="medium"))])
    assert UnifiedRetrievalArtifact.model_validate(ura.model_dump()) == ura


def test_inject_on_no_ura_is_a_no_op():
    assert inject_carried(None, [_source(RegURAResult(ref_id="reg:x", source_type="chunk", relevance="high"))]) == []


def test_inject_never_raises():
    class Broken:
        high_results = None

        @property
        def medium_results(self):
            raise RuntimeError("boom")

    assert inject_carried(Broken(), []) == []
