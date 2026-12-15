"""Carry the sources an earlier search kept but no report cited (plan §6, D10).

* **Candidates** — every source a G3 sub-query kept that no chain report cites,
  rebuilt from the earlier ``ura_json`` row into its typed URA result class, so
  nothing is fetched again. Deduplicated by ``ref_id`` across the chain.
* **Carried at most once** (D22, owner 12-13) — a source a completion carried
  into a report (``metadata.supplement.injected``, any live report of the
  conversation) is never carried again. Cited there, it is settled; left
  uncited, it went unused twice — in the report that kept it and in the one it
  was carried into — and counts as sufficient. A G3 sub-query whose uncited
  sources were ALL carried once already is regraded G2 (``exhausted``,
  :func:`settle_exhausted`): its expander line then says «حُسم في» the report
  they went to, and nothing of it is carried.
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
from shared.library.reg_status import draft_line, read_status_classes

from .chain import Chain
from .grade import ARTICLES, kept_from_runs, row_members, source_keys, ura_rows
from .load import ChainData
from .models import CEILING, CarriedSource, GradedSubQuery, ReportRef

logger = logging.getLogger(__name__)

_URA_RESULT: TypeAdapter = TypeAdapter(URAResult)

#: Chunk ids per ``in_`` read (one row each, under PostgREST's 1,000-row cap).
_CHUNK_BATCH = 200


def _chunk_regulations(supabase: Any, chunk_ids: Iterable[str]) -> dict[str, str]:
    """``{chunks_v2.id: regulation_id}``, batched. Fail-soft per batch."""
    ids = sorted({c for c in chunk_ids if c})
    out: dict[str, str] = {}
    for start in range(0, len(ids), _CHUNK_BATCH):
        batch = ids[start:start + _CHUNK_BATCH]
        try:
            rows = (
                supabase.table("chunks_v2").select("id, regulation_id").in_("id", batch).execute().data
            ) or []
            for row in rows:
                if row.get("id") and row.get("regulation_id"):
                    out[str(row["id"])] = str(row["regulation_id"])
        except Exception as exc:  # noqa: BLE001 — an unread status is no line
            logger.warning("supplementary: chunk regulations not read (%d ids): %s", len(batch), exc)
    return out


def refresh_draft_status(supabase: Any, results: Iterable[Any]) -> dict[str, str]:
    """Mark every carried / recalled regulation chunk whose law is a draft.

    A URA stored before 2026-12-15 holds ``reg_status = ""`` for a draft (the line
    was repeal-only), so the stored value is not trusted: the status is read again
    — chunk → regulation, then the regulations' ``status_class``, one batched read
    each. A result whose ``reg_status`` is empty gets the draft line (→ the
    aggregator's ``<status>``); a stored repeal line is left as it is. Returns
    ``{ref_id: draft line}`` for every draft, for the expanders' recalled texts.
    Never raises: a failed read leaves the results as they were.
    """
    regs = [
        r for r in results or ()
        if getattr(r, "domain", "") == "regulations" and str(getattr(r, "ref_id", "")).startswith("reg:")
    ]
    if not (regs and supabase is not None):
        return {}
    try:
        reg_of = _chunk_regulations(supabase, (str(r.ref_id)[4:] for r in regs))
        classes = read_status_classes(supabase, reg_of.values())
    except Exception as exc:  # noqa: BLE001
        logger.warning("supplementary: draft status not read: %s", exc)
        return {}
    out: dict[str, str] = {}
    for r in regs:
        line = draft_line(classes.get(reg_of.get(str(r.ref_id)[4:], "")))
        if not line:
            continue
        out[str(r.ref_id)] = line
        if not getattr(r, "reg_status", ""):
            r.reg_status = line
    return out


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
    #: Alias of the report it was carried into before ("" = never carried).
    carried_into: str = ""

    def sort_key(self) -> tuple:
        return (
            0 if self.relevance == "high" else 1,
            -self.kept_by,
            self.origin_rank,
            self.origin_pos,
        )


def carried_before_map(reports_newest_first: Iterable[ReportRef]) -> dict[str, str]:
    """``{source name: alias of the newest report it was carried into}`` over
    the reports given — every live report of the conversation (D22)."""
    out: dict[str, str] = {}
    for ref in reports_newest_first:
        for ref_id in (ref.metadata or {}).get("injected") or []:
            for key in source_keys(ref_id):
                out.setdefault(key, ref.alias)
    return out


def _membership(row: Mapping[str, Any], kept_index: Mapping[str, set[int]]) -> set[int]:
    members = row_members(row)
    for key in source_keys(row.get("ref_id")):
        members |= kept_index.get(key, set())
    return members


@dataclass
class _Scan:
    #: Every uncited, never-carried source of a G3 sub-query, once, in carry order.
    candidates: list[_Candidate]
    #: G3 sub-queries ``(item_id, index)`` with a source still to carry.
    live: set[tuple[str, int]]
    #: G3 sub-queries with an uncited source carried before → the newest
    #: report one went to.
    spent: dict[tuple[str, int], str]


def _scan(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
    carried_before: Mapping[str, str],
) -> _Scan:
    graded = list(graded)
    g3 = {(g.item_id, g.index) for g in graded if g.group == "G3"}
    scan = _Scan(candidates=[], live=set(), spent={})
    if not g3:
        return scan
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
            keys = source_keys(ref_id)
            is_cited = bool(keys & cited)
            carried_into = next((carried_before[k] for k in sorted(keys) if k in carried_before), "")
            if not is_cited:
                for i in g3_hits:
                    if carried_into:
                        scan.spent.setdefault((report.item_id, i), carried_into)
                    else:
                        scan.live.add((report.item_id, i))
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
                cand.cited = is_cited
                cand.carried_into = carried_into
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

    scan.candidates = [
        c for c in found.values() if c.origin_item_id and not c.cited and not c.carried_into
    ]
    scan.candidates.sort(key=_Candidate.sort_key)
    return scan


def carry_candidates(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
    carried_before: Mapping[str, str] | None = None,
) -> list[_Candidate]:
    """Every uncited source of a G3 sub-query not carried before, once, in carry order."""
    return _scan(chain, graded, data, cited, carried_before or {}).candidates


def settle_exhausted(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
    carried_before: Mapping[str, str] | None,
) -> int:
    """Regrade, in place, every G3 sub-query whose uncited sources were all
    carried once already: G2, ``exhausted``, settled in the newest report one
    of them went to (D22). Returns how many. Run before :func:`select_carried`."""
    if not carried_before:
        return 0
    graded = list(graded)
    scan = _scan(chain, graded, data, cited, carried_before)
    settled = 0
    for g in graded:
        key = (g.item_id, g.index)
        if g.group == "G3" and key in scan.spent and key not in scan.live:
            g.group = "G2"
            g.settled_in = scan.spent[key]
            g.exhausted = True
            settled += 1
    return settled


def select_carried(
    chain: Chain,
    graded: Iterable[GradedSubQuery],
    data: ChainData,
    cited: set[str],
    *,
    ceiling: int = CEILING,
    carried_before: Mapping[str, str] | None = None,
) -> tuple[list[CarriedSource], int]:
    """The sources to carry (at most ``ceiling``) and how many qualified. A
    source in ``carried_before`` (:func:`carried_before_map`) never qualifies."""
    carried: list[CarriedSource] = []
    qualified = 0
    for cand in carry_candidates(chain, graded, data, cited, carried_before):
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


__all__ = [
    "carried_before_map",
    "carry_candidates",
    "inject_carried",
    "rebuild_result",
    "refresh_draft_status",
    "select_carried",
    "settle_exhausted",
]
