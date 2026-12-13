"""The chain a completion builds on (plan §5.1, §13 «Chain»)."""
from __future__ import annotations

from _supp_fixtures import report

from agents.deep_search_v4.supplementary.chain import ANCESTOR, PICKED, resolve_chain


def _newest_first(*rows: dict) -> list[dict]:
    return sorted(rows, key=lambda r: r["created_at"], reverse=True)


def _ids(chain) -> list[str]:
    return [r.item_id for r in chain.reports]


def test_follows_supplements_recursively_newest_first():
    a = report("a", 1, minute=1)
    b = report("b", 2, minute=2, supplements=["a"])
    c = report("c", 3, minute=3, supplements=["b"])
    chain = resolve_chain(_newest_first(a, b, c), ["c"])
    assert [r.alias for r in chain.picked] == ["WI-3"]
    assert _ids(chain) == ["c", "b", "a"]
    assert chain.tier == {"c": PICKED, "b": ANCESTOR, "a": ANCESTOR}


def test_stops_outside_the_window_of_five():
    old = report("old", 1, minute=1)
    fillers = [report(f"f{i}", i + 2, minute=i + 2) for i in range(5)]
    picked = report("p", 9, minute=9, supplements=["old", "f4"])
    rows = _newest_first(old, picked, *fillers)
    chain = resolve_chain(rows, ["p"])
    # Newest five: p, f4, f3, f2, f1 — «old» sits past the window.
    assert _ids(chain) == ["p", "f4"]


def test_a_merged_family_takes_one_slot_of_the_window():
    old = report("old", 1, minute=1)
    older = report("older", 2, minute=0)
    r1 = report("r1", 3, minute=2)
    r2 = report("r2", 4, minute=3)
    kids = [report(f"k{i}", 5 + i, minute=4 + i) for i in range(3)]
    merged = report("m", 9, minute=8, merged_children=["k0", "k1", "k2"])
    picked = report("p", 10, minute=9, supplements=["old", "older"])
    chain = resolve_chain(_newest_first(old, older, r1, r2, merged, picked, *kids), ["p"])
    # Searches, newest first: p · {m, k2, k1, k0} · r2 · r1 · old | older.
    assert _ids(chain) == ["p", "old"]


def test_a_family_past_the_window_is_out_whole():
    kid = report("k", 1, minute=1)
    merged = report("m", 2, minute=2, merged_children=["k"])
    newer = [report(f"n{i}", i + 3, minute=i + 3) for i in range(4)]
    picked = report("p", 9, minute=9, supplements=["k", "m"])
    chain = resolve_chain(_newest_first(kid, merged, picked, *newer), ["p"])
    # p · n3 · n2 · n1 · n0 fill the five slots; the family is the sixth.
    assert _ids(chain) == ["p"]


def test_window_ids_one_slot_per_family():
    from agents.deep_search_v4.supplementary.chain import report_ref, window_ids

    rows = _newest_first(
        report("m", 9, minute=9, merged_children=["k1", "k2", "gone"]),
        report("k2", 2, minute=2), report("k1", 1, minute=1), report("a", 5, minute=5),
    )
    refs = [report_ref(r) for r in rows]
    assert window_ids(refs, 1) == {"m", "k1", "k2"}
    assert window_ids(refs, 2) == {"m", "k1", "k2", "a"}
    assert window_ids(refs, 0) == set()


def test_cycle_and_self_reference_terminate():
    a = report("a", 1, minute=1, supplements=["b", "a"])
    b = report("b", 2, minute=2, supplements=["a"])
    chain = resolve_chain(_newest_first(a, b), ["b"])
    assert _ids(chain) == ["b", "a"]


def test_merged_answer_brings_its_reports_at_its_tier_even_past_the_window():
    k1 = report("k1", 1, minute=1)
    k2 = report("k2", 2, minute=2)
    others = [report(f"o{i}", i + 3, minute=i + 3) for i in range(4)]
    merged = report("m", 9, minute=9, merged_children=["k1", "k2", "gone"])
    chain = resolve_chain(_newest_first(k1, k2, merged, *others), ["m"])
    assert _ids(chain) == ["m", "k2", "k1"]
    assert chain.picked[0].is_merged is True
    assert chain.tier == {"m": PICKED, "k1": PICKED, "k2": PICKED}


def test_merged_ancestor_brings_its_reports_as_ancestors():
    k1 = report("k1", 1, minute=1)
    merged = report("m", 2, minute=2, merged_children=["k1"])
    c = report("c", 3, minute=3, supplements=["m"])
    chain = resolve_chain(_newest_first(k1, merged, c), ["c"])
    assert _ids(chain) == ["c", "m", "k1"]
    assert chain.tier == {"c": PICKED, "m": ANCESTOR, "k1": ANCESTOR}


def test_picked_reports_win_over_ancestor_tier():
    a = report("a", 1, minute=1)
    b = report("b", 2, minute=2, supplements=["a"])
    chain = resolve_chain(_newest_first(a, b), ["b", "a"])
    assert chain.tier == {"b": PICKED, "a": PICKED}


def test_unknown_ids_dropped_and_at_most_two_picked():
    rows = _newest_first(*(report(f"r{i}", i, minute=i) for i in range(1, 5)))
    chain = resolve_chain(rows, ["foreign", "r4", "r4", "r3", "r2"])
    assert [r.item_id for r in chain.picked] == ["r4", "r3"]
    assert resolve_chain(rows, ["foreign"]).picked == []


def test_alias_falls_back_without_wi_seq():
    chain = resolve_chain([report("x", None, minute=1)], ["x"])
    assert chain.picked[0].alias == "تقرير سابق"
