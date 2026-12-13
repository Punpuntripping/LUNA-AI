"""Carry the sources an earlier search kept but no report cited (plan §6, D10).

* **Candidates** — every source a G3 sub-query kept that no chain report cites,
  rebuilt from the earlier ``ura_json`` row into its typed URA result class, so
  nothing is fetched again. Deduplicated by ``ref_id`` across the chain.
* **Order** — ``high`` before ``medium``, then how many graded sub-queries of
  the chain kept it, then the most recent report. At most :data:`CEILING`.
* **Injection** (:func:`inject_carried`) — into the new search's URA after
  ``enrich_ura`` and ``pin_article_40`` (the ``ura/pinned.py`` pattern): a source
  the fresh search found too keeps its fresh copy; the others go at the END of
  their tier, so fresh sources keep the low ``[n]``, with
  ``appears_in_sub_queries = []`` because their indexes belong to another search.

A sub-query's kept rows are read from the URA row's ``appears_in_sub_queries``
(the URA's global numbering, as ``reranker_runs``), joined with the run's kept
ids where the bare id is the row's own (regulations, circulars, principles). A
ruling's run stores ``cases.id`` while its URA row is ``case:<case_ref>``, so
the URA's own record is what finds the row.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agents.deep_search_v4.ura.schema import URAResult

from .chain import Chain
from .grade import ARTICLES, kept_from_runs, row_members, source_keys, ura_rows
from .load import ChainData
from .models import CEILING, CarriedSource, GradedSubQuery

logger = logging.getLogger(__name__)

_URA_RESULT: TypeAdapter = TypeAdapter(URAResult)


def rebuild_result(row: Mapping[str, Any]) -> Any | None:
    """A stored ``ura_json`` result row → its typed class (the ``domain``
    discriminator picks it), with no sub-query indexes. ``None`` when the row
    no longer validates."""
    try:
        result = _URA_RESULT.validate_python(dict(row))
    except ValidationError as exc:
        logger.warning(
            "supplementary: stored row %s not rebuilt (%d error(s))",
            row.get("ref_id"), exc.error_count(),
        )
        return None
    result.appears_in_sub_queries = []
    return result


@dataclass
class _Candidate:
    ref_id: str
    relevance: str
    row: dict
    origin_item_id: str
    origin_alias: str
    origin_index: int
    origin_rank: int
    origin_pos: int
    kept_by: int = 0
    cited: bool = False

    def sort_key(self) -> tuple:
        return (
            0 if self.relevance == "high" else 1,
            -self.kept_by,
            self.origin_rank,
            self.origin_pos,
        )


def _membership(row: Mapping[str, Any], kept_index: Mapping[str, set[int]]) -> set[int]:
    members = row_members(row)
    for key in source_keys(row.get("ref_id")):
        members |= kept_index.get(key, set())
    return members


def carry_candidates(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
) -> list[_Candidate]:
    """Every uncited source of a G3 sub-query, once, in carry order."""
    graded = list(graded)
    g3 = {(g.item_id, g.index) for g in graded if g.group == "G3"}
    if not g3:
        return []
    graded_idx: dict[str, set[int]] = {}
    for g in graded:
        graded_idx.setdefault(g.item_id, set()).add(g.index)

    found: dict[str, _Candidate] = {}
    for report in chain.reports:  # newest first
        ura = data.uras.get(report.item_id)
        if not ura:
            continue
        kept_index: dict[str, set[int]] = {}
        for idx, ids in kept_from_runs(data.runs.get(report.item_id) or []).items():
            for ref in ids:
                kept_index.setdefault(ref, set()).add(idx)
        rank = chain.rank.get(report.item_id, 0)
        for pos, (tier, row) in enumerate(ura_rows(ura)):
            ref_id = str(row.get("ref_id") or "").strip()
            if not ref_id or row.get("domain") in (None, "", ARTICLES):
                continue
            counted = _membership(row, kept_index) & graded_idx.get(report.item_id, set())
            if not counted:
                continue
            relevance = row.get("relevance") if row.get("relevance") in ("high", "medium") else tier
            g3_hits = sorted(i for i in counted if (report.item_id, i) in g3)
            cand = found.get(ref_id)
            if cand is None:
                if not g3_hits:
                    # Kept by a sub-query that is not G3: it counts toward
                    # ``kept_by`` once a G3 occurrence makes it a candidate.
                    cand = _Candidate(ref_id, relevance, row, "", "", -1, rank, pos)
                else:
                    cand = _Candidate(
                        ref_id, relevance, row, report.item_id, report.alias,
                        g3_hits[0], rank, pos,
                    )
                cand.cited = bool(source_keys(ref_id) & cited)
                found[ref_id] = cand
            elif g3_hits and (
                not cand.origin_item_id
                or (relevance == "high" and cand.relevance != "high")
            ):
                # The newest G3 occurrence is the origin, unless an older one
                # kept it at a higher relevance.
                cand.relevance, cand.row = relevance, row
                cand.origin_item_id, cand.origin_alias = report.item_id, report.alias
                cand.origin_index, cand.origin_rank, cand.origin_pos = g3_hits[0], rank, pos
            cand.kept_by += len(counted)

    out = [c for c in found.values() if c.origin_item_id and not c.cited]
    out.sort(key=_Candidate.sort_key)
    return out


def select_carried(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
    *,
    ceiling: int = CEILING,
) -> tuple[list[CarriedSource], int]:
    """The sources to carry (at most ``ceiling``) and how many qualified."""
    carried: list[CarriedSource] = []
    qualified = 0
    for cand in carry_candidates(chain, graded, data, cited):
        result = rebuild_result(cand.row)
        if result is None:
            continue
        qualified += 1
        if len(carried) >= ceiling:
            continue
        carried.append(CarriedSource(
            ref_id=cand.ref_id,
            relevance="high" if cand.relevance == "high" else "medium",
            origin_item_id=cand.origin_item_id,
            origin_alias=cand.origin_alias,
            origin_sub_query_index=cand.origin_index,
            kept_by=cand.kept_by,
            result=result,
        ))
    return carried, qualified


def inject_carried(ura: Any, carried: Iterable[CarriedSource]) -> list[str]:
    """Append the carried sources to ``ura``; return the ``ref_id``s appended.

    A ``ref_id`` the URA already holds is skipped (the fresh copy wins). Each
    goes at the end of its tier as a copy, with ``appears_in_sub_queries = []``.
    Never raises: on an error the sources appended so far stay and are returned.
    """
    injected: list[str] = []
    if ura is None:
        return injected
    try:
        present = {
            str(getattr(r, "ref_id", "") or "")
            for r in list(ura.high_results or []) + list(ura.medium_results or [])
        }
        for source in carried or ():
            if not source.ref_id or source.ref_id in present or source.result is None:
                continue
            result = source.result.model_copy(deep=True)
            result.appears_in_sub_queries = []
            tier = ura.high_results if source.relevance == "high" else ura.medium_results
            tier.append(result)
            present.add(source.ref_id)
            injected.append(source.ref_id)
    except Exception as exc:  # noqa: BLE001 — carried sources are additive
        logger.warning("supplementary: carried sources not all injected: %s", exc)
    return injected


__all__ = ["carry_candidates", "inject_carried", "rebuild_result", "select_carried"]
