"""«البحث التكميلي» — what the orchestrator loads for the planner (plan
supplementary_search.md §4.1, D11, D13).

- the prior-search window: 5 for flagged users, 10 for everyone else, with the
  «بحث شامل» family rule reading past a full window;
- the chain marker data on ``PriorSearchSummary`` (flag on only);
- the open points on the planner deps (flag on only, fail-soft).
"""
from __future__ import annotations

from typing import Any

import pytest

from agents import orchestrator as orch
from agents.deep_search_v4.planner.deps import PlannerDeps
from agents.deep_search_v4.supplementary import open_points as op_mod
from agents.deep_search_v4.supplementary.open_points import OpenPoint
from agents.utils import supplementary_flags

USER = "user-1"
CONVO = "convo-1"


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db: "_DB", table: str):
        self.db, self.table, self.filters, self.n = db, table, [], None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.filters.append((col, val))
        return self

    def is_(self, *_a, **_k):
        return self

    def in_(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, n):
        self.n = n
        return self

    def execute(self):
        self.db.queries.append((self.table, dict(self.filters), self.n))
        rows = [r for r in self.db.rows if all(r.get(c, v) == v for c, v in self.filters)]
        rows.sort(key=lambda r: r["created_at"], reverse=True)
        return _Result(rows[: self.n] if self.n else rows)


class _DB:
    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.queries: list = []

    def table(self, name):
        return _Query(self, name)


def _report(seq: int, *, supplements: list[str] | None = None) -> dict:
    meta: dict[str, Any] = {"confidence": "high"}
    if supplements is not None:
        meta["supplements"] = supplements
    return {
        "item_id": f"rep-{seq}", "wi_seq": seq, "title": f"بحث {seq}", "describe_query": f"وصف {seq}",
        "summary": f"خلاصة {seq}", "metadata": meta, "created_at": f"2026-12-{seq:02d}T10:00:00Z",
        "user_id": USER, "conversation_id": CONVO, "kind": "agent_search",
    }


@pytest.fixture
def flag(monkeypatch):
    state = {"on": False}
    monkeypatch.setattr(supplementary_flags, "supplementary_enabled", lambda _uid: state["on"])
    # The window's family lines are not under test here.
    monkeypatch.setattr(orch, "_prior_family_lines", lambda *_a, **_k: {})
    return state


def _limit_of(db: _DB) -> int:
    (_table, _filters, n) = next(q for q in db.queries if q[0] == "workspace_items")
    return n


# --------------------------------------------------------------------------- window


def test_limits() -> None:
    assert (orch._PRIOR_SEARCH_LIMIT, orch._SUPPLEMENTARY_PRIOR_SEARCH_LIMIT) == (10, 5)


def test_loader_reads_ten_with_the_flag_off(flag) -> None:
    db = _DB([_report(s) for s in range(1, 13)])
    out = orch._load_prior_search_summaries(db, CONVO, USER)
    assert _limit_of(db) == 10 and len(out) == 10


def test_loader_reads_five_with_the_flag_on(flag) -> None:
    flag["on"] = True
    db = _DB([_report(s) for s in range(1, 13)])
    out = orch._load_prior_search_summaries(db, CONVO, USER)
    assert _limit_of(db) == 5
    assert [p.wi_seq for p in out] == [12, 11, 10, 9, 8]


def test_family_rule_uses_the_window_it_was_given(monkeypatch) -> None:
    """A full window holding a merged item reads the whole family — at 5 as at 10."""
    calls: list[str] = []
    monkeypatch.setattr(orch, "listing_lines", lambda *_a, **_k: calls.append("window") or {})
    monkeypatch.setattr(orch, "load_family_lines", lambda *_a, **_k: calls.append("family") or {})
    merged = {"item_id": "m", "metadata": {"subtype": "extended_merged", "children": ["a"]}}
    rows = [merged, *({"item_id": f"r{i}", "metadata": {}} for i in range(4))]
    monkeypatch.setattr(orch, "is_merged", lambda r: r is merged)
    orch._prior_family_lines(None, rows, user_id=USER, conversation_id=CONVO, limit=5)
    orch._prior_family_lines(None, rows, user_id=USER, conversation_id=CONVO)
    assert calls == ["family", "window"]


# --------------------------------------------------------------------------- chain marker


def test_chain_marker_flag_on(flag) -> None:
    flag["on"] = True
    rows = [
        _report(1),
        _report(2),
        # Completed WI-1 and WI-2; names itself and an item outside the window too.
        _report(3, supplements=["rep-2", "rep-1", "rep-3", "rep-old", "rep-2"]),
        _report(4, supplements="rep-1"),  # malformed: not a list
    ]
    out = {p.item_id: p for p in orch._load_prior_search_summaries(_DB(rows), CONVO, USER)}
    assert out["rep-3"].supplements == ["WI-2", "WI-1"]
    assert out["rep-4"].supplements == []
    assert out["rep-1"].supplements == []


def test_chain_marker_flag_off(flag) -> None:
    rows = [_report(1), _report(2, supplements=["rep-1"])]
    out = {p.item_id: p for p in orch._load_prior_search_summaries(_DB(rows), CONVO, USER)}
    assert out["rep-2"].supplements == []


def test_chain_stops_at_the_window(flag) -> None:
    flag["on"] = True
    rows = [_report(1), *(_report(s) for s in range(2, 7)), _report(7, supplements=["rep-1", "rep-6"])]
    out = {p.item_id: p for p in orch._load_prior_search_summaries(_DB(rows), CONVO, USER)}
    assert "rep-1" not in out
    assert out["rep-7"].supplements == ["WI-6"]


# --------------------------------------------------------------------------- open points


async def _noop_embed(_t: str) -> list[float]:
    return []


def _deps(on: bool) -> PlannerDeps:
    return PlannerDeps(
        supabase=None, embedding_fn=_noop_embed, user_id=USER, conversation_id=CONVO,
        supplementary_on=on,
    )


def test_open_points_only_for_flagged_users(monkeypatch) -> None:
    calls: list = []
    point = OpenPoint(id="T1", kind="thread", title="خيط")
    monkeypatch.setattr(op_mod, "load_open_points", lambda *a, **k: calls.append(k) or [point])

    off = _deps(False)
    orch._load_planner_open_points(None, off, [])
    assert calls == [] and off.open_points == [] and off.open_point_ids == set()

    on = _deps(True)
    priors = ["shown"]
    orch._load_planner_open_points(None, on, priors)
    assert on.open_points == [point] and on.open_point_ids == {"T1"}
    assert calls == [{"user_id": USER, "conversation_id": CONVO, "prior_searches": priors}]


def test_open_points_fail_soft(monkeypatch) -> None:
    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(op_mod, "load_open_points", boom)
    deps = _deps(True)
    orch._load_planner_open_points(None, deps, [])
    assert deps.open_points == [] and deps.open_point_ids == set()
