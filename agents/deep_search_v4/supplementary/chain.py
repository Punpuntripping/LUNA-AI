"""Which earlier reports a completion builds on (plan §5.1, D13, D15).

The planner names at most 2 reports (``picked``). From each, the chain follows
``metadata.supplements`` — the reports a completion completed, written at
publish — recursively, but only among the conversation's newest
:data:`CHAIN_WINDOW` searches, with a guard against cycles.

A merged «بحث شامل» answer has no search of its own: it stands for the reports
it merged (``metadata.children``, ``shared/workspace/merge_family.py``). Those
reports join the chain at their merged answer's tier, wherever they sit in the
conversation — their searches are its search (D15). For the window the family
is ONE search: the merged answer and its reports take one slot, so a «بحث شامل»
of four reports does not push the four searches before it out.

Pure: rows in, :class:`Chain` out.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from shared.workspace.merge_family import is_merged

from .models import CHAIN_WINDOW, MAX_PICKED, ReportRef

#: The columns the chain reads. ``subtype`` / ``children`` / ``supplements`` /
#: ``injected`` come out of ``metadata`` so the (large) metadata of a merged
#: answer is not read. ``injected`` — the sources a completion carried into the
#: report (``metadata.supplement.injected``, D22).
REPORT_COLUMNS = (
    "item_id, wi_seq, title, kind, created_at, "
    "subtype:metadata->>subtype, children:metadata->children, "
    "supplements:metadata->supplements, injected:metadata->supplement->injected"
)

#: A report without a ``wi_seq`` has no card number to name.
NO_ALIAS = "تقرير سابق"

#: ``Chain.tier`` values: a picked report (or a report a picked «بحث شامل»
#: merged) comes before a chain ancestor wherever the two are ordered.
PICKED, ANCESTOR = 0, 1


@dataclass
class Chain:
    picked: list[ReportRef] = field(default_factory=list)
    #: Every report of the chain, newest first: picked, ancestors, merged reports.
    reports: list[ReportRef] = field(default_factory=list)
    tier: dict[str, int] = field(default_factory=dict)
    #: Recency in the conversation, 0 = newest.
    rank: dict[str, int] = field(default_factory=dict)

    def ref(self, item_id: str) -> ReportRef | None:
        return next((r for r in self.reports if r.item_id == item_id), None)


def _id_list(raw: Any) -> list[str]:
    """A jsonb list of item ids, as the client hands it back (list or JSON text)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for value in raw:
        item_id = str(value or "").strip()
        if item_id and item_id not in out:
            out.append(item_id)
    return out


def _meta(row: Mapping[str, Any], key: str) -> Any:
    if key in row:
        return row.get(key)
    md = row.get("metadata")
    return md.get(key) if isinstance(md, Mapping) else None


def _injected(row: Mapping[str, Any]) -> Any:
    """``metadata.supplement.injected`` — the column alias when the read named
    it, else the nested key of a whole ``metadata``."""
    if "injected" in row:
        return row.get("injected")
    supplement = _meta(row, "supplement")
    return supplement.get("injected") if isinstance(supplement, Mapping) else None


def alias_of(wi_seq: Any) -> str:
    try:
        return f"WI-{int(wi_seq)}" if wi_seq is not None else NO_ALIAS
    except (TypeError, ValueError):
        return NO_ALIAS


def report_ref(row: Mapping[str, Any]) -> ReportRef:
    seq = row.get("wi_seq")
    try:
        seq = int(seq) if seq is not None else None
    except (TypeError, ValueError):
        seq = None
    return ReportRef(
        item_id=str(row["item_id"]),
        wi_seq=seq,
        alias=alias_of(seq),
        title=str(row.get("title") or ""),
        kind=str(row.get("kind") or "agent_search"),
        created_at=str(row.get("created_at") or ""),
        metadata={
            "subtype": str(_meta(row, "subtype") or ""),
            "children": _id_list(_meta(row, "children")),
            "supplements": _id_list(_meta(row, "supplements")),
            "injected": _id_list(_injected(row)),
        },
        is_merged=is_merged(row),
    )


def window_ids(refs_newest_first: Sequence[ReportRef], window: int = CHAIN_WINDOW) -> set[str]:
    """The item ids of the newest ``window`` searches, a «بحث شامل» family
    counting as one: its merged answer and its live reports share a slot.

    A report two merged answers list (not produced today) belongs to the newest
    one, as in the analyzer's ``report_units``.
    """
    live = {r.item_id for r in refs_newest_first}
    owner: dict[str, str] = {}  # member → its merged answer
    for ref in refs_newest_first:
        if ref.is_merged and ref.item_id not in owner:
            owner[ref.item_id] = ref.item_id
            for child in ref.metadata["children"]:
                if child in live and child not in owner:
                    owner[child] = ref.item_id
    slots: list[str] = []  # one key per search, newest first
    members: dict[str, set[str]] = {}
    for ref in refs_newest_first:
        key = owner.get(ref.item_id, ref.item_id)
        if key not in members:
            slots.append(key)
            members[key] = set()
        members[key].add(ref.item_id)
    return {m for key in slots[:max(0, window)] for m in members[key]}


def resolve_chain(
    rows_newest_first: Sequence[Mapping[str, Any]],
    picked_item_ids: Iterable[str],
    *,
    window: int = CHAIN_WINDOW,
) -> Chain:
    """The chain of the picked reports.

    ``rows_newest_first`` — the conversation's live reports (the caller's
    user + conversation read). A picked id that is not one of them is dropped,
    so nothing outside the conversation can enter the chain.
    """
    refs = [report_ref(r) for r in rows_newest_first if r.get("item_id")]
    by_id = {r.item_id: r for r in refs}
    rank = {r.item_id: i for i, r in enumerate(refs)}
    in_window = window_ids(refs, window)

    picked_ids: list[str] = []
    for raw in picked_item_ids or ():
        item_id = str(raw or "").strip()
        if item_id in by_id and item_id not in picked_ids:
            picked_ids.append(item_id)
    picked_ids = picked_ids[:MAX_PICKED]

    tier: dict[str, int] = {}

    def take(item_id: str, level: int) -> list[str]:
        """Add ``item_id`` and the reports it merged; return what was added."""
        added: list[str] = []
        stack = [item_id]
        while stack:
            current = stack.pop()
            if current in tier or current not in by_id:
                continue
            tier[current] = level
            added.append(current)
            ref = by_id[current]
            if ref.is_merged:
                stack.extend(reversed(ref.metadata["children"]))
        return added

    frontier: list[str] = []
    for item_id in picked_ids:
        frontier.extend(take(item_id, PICKED))
    while frontier:
        nxt: list[str] = []
        for item_id in frontier:
            for sup in by_id[item_id].metadata["supplements"]:
                if sup in in_window:
                    nxt.extend(take(sup, ANCESTOR))
        frontier = nxt

    reports = sorted((by_id[i] for i in tier), key=lambda r: rank[r.item_id])
    return Chain(
        picked=[by_id[i] for i in picked_ids],
        reports=reports,
        tier=tier,
        rank={r.item_id: rank[r.item_id] for r in reports},
    )


__all__ = [
    "ANCESTOR",
    "NO_ALIAS",
    "PICKED",
    "REPORT_COLUMNS",
    "Chain",
    "alias_of",
    "report_ref",
    "resolve_chain",
    "window_ids",
]
