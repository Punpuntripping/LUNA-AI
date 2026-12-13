"""Grade the chain's earlier sub-queries G1 / G2 / G3 (plan §5, D8, D9, D18).

* **kept** — the distinct sources the sub-query's reranker kept
  (``reranker_runs.kept_results``; the URA's own ``appears_in_sub_queries`` only
  when a search left no run). Never ``sufficient`` (D18).
* **cited** — how many of them a chain report cites: a source counts once ANY
  report of the chain carries its reference number as a ``[n]`` mark in its
  ``content_md`` (chain-wide, [P] §5.2), so a source WI-2 cited moves WI-1's
  sub-query up a group.

G1 kept 0, or kept 1–2 with ≤1 cited · G2 ≥2 cited · G3 ≤1 cited and ≥3 kept.
``articles`` (texts the planner fetched; never reranked) and sub-queries over
:data:`MAX_SUBQUERY_CHARS` are not graded.

Pure: stored rows in, grades out. Texts stay as stored (real); the bundle
encodes them.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .chain import Chain
from .load import ChainData
from .models import MAX_SUBQUERY_CHARS, GradedSubQuery, Group

#: A citation mark, as the postvalidator reads it (``extract_cited_numbers``,
#: which drives ``workspace_item_references.used``): ``[3]``, ``[3,14]``,
#: ``[3، 14]``, ``[ 3 ]``. A markdown link ``[3](…)`` is not a mark. A number
#: with no reference row — a year like ``[1446]`` — counts for nothing, because
#: only numbers the report's references carry are looked up (as the publishers
#: do: ``int(tok) in ref_numbers``).
CITATION_RE = re.compile(r"\[\s*(\d+(?:\s*[,،]\s*\d+)*)\s*\](?!\()")
_SPLIT_RE = re.compile(r"[,،]")

#: ``reranker_runs.agent_family`` → the URA's sub-query domain, for a run whose
#: sub-query the URA does not list.
_FAMILY_DOMAIN = {
    "reg_search": "regulations",
    "compliance_search": "compliance",
    "case_search": "cases",
}

ARTICLES = "articles"


def citation_numbers(text: str | None) -> set[int]:
    """Every number inside a citation mark of ``text``."""
    out: set[int] = set()
    for m in CITATION_RE.finditer(text or ""):
        for tok in _SPLIT_RE.split(m.group(1)):
            tok = tok.strip()
            if tok.isdigit():
                out.add(int(tok))
    return out


def source_keys(ref_id: Any, item_id: Any = None) -> set[str]:
    """The names one source goes by: ``reg:<uuid>``, the bare id after the
    prefix, and the reference row's ``item_id`` (a ruling's ``cases.id``, which
    is what its reranker run stores)."""
    keys: set[str] = set()
    ref = str(ref_id or "").strip()
    if ref:
        keys.add(ref)
        tail = ref.partition(":")[2]
        if tail:
            keys.add(tail)
    bare = str(item_id or "").strip()
    if bare:
        keys.add(bare)
    return keys


def cited_by_report(
    report_ids: Iterable[str],
    content: Mapping[str, str],
    refs: Mapping[str, list[dict]],
) -> dict[str, set[str]]:
    """``{report item_id: names of the sources its body cites}``."""
    out: dict[str, set[str]] = {}
    for item_id in report_ids:
        marks = citation_numbers(content.get(item_id))
        keys: set[str] = set()
        for row in refs.get(item_id) or []:
            try:
                n = int(row.get("n"))
            except (TypeError, ValueError):
                continue
            if n in marks:
                keys |= source_keys(row.get("ref_id"), row.get("item_id"))
        out[item_id] = keys
    return out


def group_of(kept: int, cited: int) -> Group:
    if cited >= 2:
        return "G2"
    if kept >= 3:
        return "G3"
    return "G1"


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def ura_rows(ura: Mapping[str, Any] | None) -> list[tuple[str, dict]]:
    """``(tier, row)`` for every stored result, high tier first, stored order."""
    out: list[tuple[str, dict]] = []
    for tier in ("high", "medium"):
        for row in (ura or {}).get(f"{tier}_results") or []:
            if isinstance(row, Mapping):
                out.append((tier, dict(row)))
    return out


def row_members(row: Mapping[str, Any]) -> set[int]:
    return {
        i for i in (_int(v) for v in row.get("appears_in_sub_queries") or [])
        if i is not None
    }


def kept_from_runs(runs: Iterable[Mapping[str, Any]]) -> dict[int, list[str]]:
    """``{sub_query_index: distinct kept ids}`` — bare ids, reranker order."""
    out: dict[int, list[str]] = {}
    for run in runs or []:
        idx = _int(run.get("sub_query_index"))
        if idx is None:
            continue
        kept = out.setdefault(idx, [])
        for entry in run.get("kept_results") or []:
            ref = str((entry or {}).get("ref_id") or "").strip() if isinstance(entry, Mapping) else ""
            if ref and ref not in kept:
                kept.append(ref)
    return out


@dataclass
class Grading:
    graded: list[GradedSubQuery] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=lambda: {"articles": 0, "too_long": 0, "no_text": 0})
    #: Names of every source a chain report cites.
    cited: set[str] = field(default_factory=set)


def _settled_in(
    kept_keys: list[set[str]], chain: Chain, by_report: Mapping[str, set[str]],
) -> str:
    """The chain report citing most of the kept sources; the newest on a tie."""
    best, alias = 0, ""
    for report in chain.reports:  # newest first, so a tie keeps the newest
        hits = sum(1 for keys in kept_keys if keys & by_report.get(report.item_id, set()))
        if hits > best:
            best, alias = hits, report.alias
    return alias


def grade_chain(chain: Chain, data: ChainData) -> Grading:
    """Grade every sub-query of every chain report that ran a search."""
    by_report = cited_by_report((r.item_id for r in chain.reports), data.content, data.refs)
    grading = Grading(cited=set().union(*by_report.values()) if by_report else set())

    for report in chain.reports:
        ura = data.uras.get(report.item_id)
        runs = data.runs.get(report.item_id) or []
        if ura is None and not runs:
            continue
        listed = {
            idx: q for q in (ura or {}).get("sub_queries") or []
            if isinstance(q, Mapping) and (idx := _int(q.get("index"))) is not None
        }
        run_by_idx = {
            idx: run for run in runs if (idx := _int(run.get("sub_query_index"))) is not None
        }
        kept_by_run = kept_from_runs(runs)
        rows = ura_rows(ura)

        for idx in sorted(set(listed) | set(run_by_idx)):
            sq = listed.get(idx) or {}
            run = run_by_idx.get(idx) or {}
            domain = str(sq.get("domain") or _FAMILY_DOMAIN.get(str(run.get("agent_family") or ""), ""))
            if domain == ARTICLES:
                grading.skipped["articles"] += 1
                continue
            text = str(sq.get("query") or run.get("sub_query_text") or "").strip()
            if not text:
                grading.skipped["no_text"] += 1
                continue
            if len(text) > MAX_SUBQUERY_CHARS:
                grading.skipped["too_long"] += 1
                continue

            if idx in kept_by_run:
                kept_keys = [{k} for k in kept_by_run[idx]]
            else:
                # No run stored for it: the URA's own record of what it kept.
                kept_keys = [
                    source_keys(row.get("ref_id")) for _, row in rows
                    if row.get("domain") != ARTICLES and idx in row_members(row)
                ]
            kept = len(kept_keys)
            cited = sum(1 for keys in kept_keys if keys & grading.cited)
            group = group_of(kept, cited)
            grading.graded.append(GradedSubQuery(
                item_id=report.item_id,
                report_alias=report.alias,
                index=idx,
                domain=domain,
                text=text,
                kept=kept,
                cited=cited,
                group=group,
                settled_in=(
                    _settled_in(kept_keys, chain, by_report) or report.alias
                    if group == "G2" else ""
                ),
            ))
    return grading


_GROUP_ORDER = {"G1": 0, "G2": 1, "G3": 2}


def display_order(graded: Iterable[GradedSubQuery], chain: Chain) -> list[GradedSubQuery]:
    """G1, then G2, then G3; within a group the picked reports before their
    chain ancestors, the newest report first, then the search's own order."""
    return sorted(
        graded,
        key=lambda g: (
            _GROUP_ORDER[g.group],
            chain.tier.get(g.item_id, 1),
            chain.rank.get(g.item_id, 0),
            g.index,
        ),
    )


__all__ = [
    "CITATION_RE",
    "Grading",
    "citation_numbers",
    "cited_by_report",
    "display_order",
    "grade_chain",
    "group_of",
    "kept_from_runs",
    "row_members",
    "source_keys",
    "ura_rows",
]
