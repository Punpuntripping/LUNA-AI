"""Grading the earlier sub-queries (plan §5, §13 «Grade boundaries», «Citation parser»)."""
from __future__ import annotations

import pytest
from _supp_fixtures import article40, case, reg, ref, report, run, ura_row

from agents.deep_search_v4.supplementary.chain import resolve_chain
from agents.deep_search_v4.supplementary.grade import (
    citation_numbers,
    display_order,
    grade_chain,
    group_of,
)
from agents.deep_search_v4.supplementary.load import ChainData
from agents.deep_search_v4.supplementary.models import GradedSubQuery


@pytest.mark.parametrize(
    ("kept", "cited", "group"),
    [(0, 0, "G1"), (1, 0, "G1"), (2, 1, "G1"), (2, 2, "G2"), (3, 2, "G2"), (3, 1, "G3"), (7, 0, "G3")],
)
def test_group_boundaries(kept, cited, group):
    assert group_of(kept, cited) == group


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("أ [3] ب", {3}),
        ("أ [3,14] ب", {3, 14}),
        ("أ [3، 14] ب", {3, 14}),
        ("أ [ 3 ] ب", {3}),
        ("أ [3 , 14]", {3, 14}),
        ("أ [F3·S7] ب [F2]", set()),
        ("[المادة 3](https://example.test/a) و [3](https://example.test/b)", set()),
        ("نص بلا علامات (81)", set()),
    ],
)
def test_citation_parser(text, numbers):
    assert citation_numbers(text) == numbers


def _data(content: dict, uras: list[dict], runs: list[dict], refs: list[dict]) -> ChainData:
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


def _by_index(grading) -> dict[int, GradedSubQuery]:
    return {g.index: g for g in grading.graded}


def test_year_in_brackets_counts_only_through_a_reference_number():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row("r1", "u1", sub_queries=[(0, "regulations", "سؤال")], high=[reg("x1", sq=[0])])
    data = _data(
        {"r1": "صدر عام [1446] وفق [2]"},
        [u], [run("u1", 0, ["x1", "x2", "x3"])],
        [ref("r1", 1, "reg:x1"), ref("r1", 2, "reg:x2")],
    )
    g = _by_index(grade_chain(chain, data))[0]
    assert (g.kept, g.cited) == (3, 1)


def test_grades_from_runs_and_ignores_sufficient():
    rep = report("r1", 4, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row(
        "r1", "u1",
        sub_queries=[(0, "regulations", "س0"), (1, "regulations", "س1"), (2, "cases", "س2")],
    )
    runs = [
        run("u1", 0, [], sufficient=True),
        run("u1", 1, ["a", "b"], sufficient=False),
        run("u1", 2, ["c1", "c2", "c3"], family="case_search", sufficient=True),
    ]
    refs = [ref("r1", 1, "reg:a"), ref("r1", 2, "reg:b"), ref("r1", 3, "case:CR-1", "c1")]
    data = _data({"r1": "أ [1] ب [2]"}, [u], runs, refs)
    grades = _by_index(grade_chain(chain, data))
    assert (grades[0].kept, grades[0].cited, grades[0].group) == (0, 0, "G1")
    assert (grades[1].kept, grades[1].cited, grades[1].group) == (2, 2, "G2")
    assert grades[1].settled_in == "WI-4"
    # A ruling's run stores cases.id; [3] is not in the body, so none is cited.
    assert (grades[2].kept, grades[2].cited, grades[2].group) == (3, 0, "G3")


def test_ruling_cited_through_its_reference_item_id():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row("r1", "u1", sub_queries=[(0, "cases", "س")])
    refs = [ref("r1", 1, "case:CR-1", "c1"), ref("r1", 2, "case:CR-2", "c2")]
    data = _data({"r1": "[1][2]"}, [u], [run("u1", 0, ["c1", "c2", "c3"], family="case_search")], refs)
    g = _by_index(grade_chain(chain, data))[0]
    assert (g.kept, g.cited, g.group) == (3, 2, "G2")


def test_source_cited_only_by_a_later_chain_report_counts():
    wi1 = report("wi1", 1, minute=1, content="لا علامات")
    wi2 = report("wi2", 2, minute=2, content="نقل [1] و [2]", supplements=["wi1"])
    chain = resolve_chain([wi2, wi1], ["wi2"])
    u1 = ura_row("wi1", "u1", sub_queries=[(0, "regulations", "س")])
    data = _data(
        {"wi1": "لا علامات", "wi2": "نقل [1] و [2]"},
        [u1], [run("u1", 0, ["a", "b", "c"])],
        # WI-2 cites two of WI-1's kept sources under its own numbering.
        [ref("wi2", 1, "reg:a"), ref("wi2", 2, "reg:b"), ref("wi1", 1, "reg:c", used=False)],
    )
    g = _by_index(grade_chain(chain, data))[0]
    assert (g.item_id, g.kept, g.cited, g.group) == ("wi1", 3, 2, "G2")
    assert g.settled_in == "WI-2"


def test_articles_and_long_and_empty_sub_queries_are_not_graded():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row(
        "r1", "u1",
        sub_queries=[(0, "regulations", "س"), (1, "articles", "مادة"), (2, "regulations", "ط" * 1001),
                     (3, "regulations", "ط" * 1000), (4, "regulations", "  ")],
    )
    data = _data({}, [u], [run("u1", i, ["a"]) for i in range(5)], [])
    grading = grade_chain(chain, data)
    assert sorted(_by_index(grading)) == [0, 3]
    assert grading.skipped == {"articles": 1, "too_long": 1, "no_text": 1}


def test_without_a_run_the_ura_record_counts_and_the_article_pin_does_not():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row(
        "r1", "u1", sub_queries=[(0, "cases", "س")],
        high=[case("CR-1", "high", [0])], medium=[case("CR-2", sq=[0]), case("CR-3", sq=[0]), article40([0])],
    )
    data = _data({"r1": "[1]"}, [u], [], [ref("r1", 1, "case:CR-1", "c1")])
    g = _by_index(grade_chain(chain, data))[0]
    assert (g.kept, g.cited, g.group) == (3, 1, "G3")


def test_a_run_the_ura_does_not_list_is_still_graded():
    rep = report("r1", 1, minute=1)
    chain = resolve_chain([rep], ["r1"])
    u = ura_row("r1", "u1", sub_queries=[])
    data = _data({}, [u], [run("u1", 5, ["a"], family="case_search", text="نص من السجل")], [])
    g = _by_index(grade_chain(chain, data))[5]
    assert (g.domain, g.text, g.group) == ("cases", "نص من السجل", "G1")


def test_merged_answer_citations_count_and_it_is_not_graded_itself():
    k = report("k", 1, minute=1)
    m = report("m", 2, minute=2, merged_children=["k"])
    chain = resolve_chain([m, k], ["m"])
    u = ura_row("k", "u1", sub_queries=[(0, "regulations", "س")])
    data = _data(
        {"k": "", "m": "دمج [4] و [7]"}, [u], [run("u1", 0, ["a", "b", "c"])],
        [ref("m", 4, "reg:a"), ref("m", 7, "reg:b")],
    )
    grading = grade_chain(chain, data)
    assert [(g.item_id, g.group, g.settled_in) for g in grading.graded] == [("k", "G2", "WI-2")]


def test_display_order_groups_then_picked_then_newest():
    a = report("a", 1, minute=1)
    b = report("b", 2, minute=2, supplements=["a"])
    c = report("c", 3, minute=3)
    chain = resolve_chain([c, b, a], ["b", "c"])

    def g(item, idx, group):
        return GradedSubQuery(item, "", idx, "regulations", "س", 0, 0, group)

    ordered = display_order(
        [g("a", 0, "G1"), g("b", 1, "G2"), g("c", 0, "G1"), g("b", 0, "G1"), g("a", 1, "G3"), g("c", 2, "G1")],
        chain,
    )
    assert [(x.item_id, x.index, x.group) for x in ordered] == [
        ("c", 0, "G1"), ("c", 2, "G1"), ("b", 0, "G1"), ("a", 0, "G1"), ("b", 1, "G2"), ("a", 1, "G3"),
    ]
