"""Data shapes of «البحث التكميلي» (plan ``.claude/plans/supplementary_search.md``).

Plain dataclasses: nothing here is a model output, and nothing is validated —
every value is assembled by code from rows already stored
(``supplementary_build_contract.md`` § A).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Group = Literal["G1", "G2", "G3"]

#: Carried sources per completion search (D10).
CEILING = 20
#: A longer sub-query is not graded: corrupted ones in prod reach 130k characters.
MAX_SUBQUERY_CHARS = 1000
#: Earlier sub-query lines one expander is shown (§5.3), per expander.
EXPANDER_LINE_CAP = 60
#: The chain is followed only among the conversation's newest reports (D13).
CHAIN_WINDOW = 5
#: Reports the planner may name (D5).
MAX_PICKED = 2


@dataclass
class ReportRef:
    """One report of the completion: picked, a chain ancestor, or a merged answer's report.

    ``metadata`` holds only what the chain reads — ``subtype``, ``children``,
    ``supplements``, ``injected`` — never the row's whole metadata.
    """

    item_id: str
    wi_seq: int | None
    alias: str
    title: str
    kind: str
    created_at: str
    metadata: dict
    is_merged: bool


@dataclass
class GradedSubQuery:
    """One earlier sub-query and its grade (D8). ``text`` is encoded (masking)."""

    item_id: str
    report_alias: str
    index: int
    domain: str
    text: str
    kept: int
    cited: int
    group: Group
    #: The chain report whose citations settled it (G2 only, else ""). For an
    #: ``exhausted`` sub-query: the report its sources were last carried into.
    settled_in: str = ""
    #: G2 because it is sufficient, not because it was cited (D22): it would be
    #: G3, but every uncited source it kept was carried into a later report
    #: once already — cited there or not, a source is carried at most once.
    exhausted: bool = False


@dataclass
class CarriedSource:
    """A source an earlier search kept, no chain report cited, and no report of
    the conversation received by carry before (G3, D10, D22) — or one an earlier
    report cited that the planner recalled (D24: ``origin_*`` is the citing
    report, ``origin_sub_query_index`` is -1).

    ``result`` is the typed URA result rebuilt from the earlier ``ura_json`` row,
    with ``appears_in_sub_queries = []``: its indexes belong to another search.
    """

    ref_id: str
    relevance: Literal["high", "medium"]
    origin_item_id: str
    origin_alias: str
    origin_sub_query_index: int
    kept_by: int
    result: Any


@dataclass
class CompletionBundle:
    """Everything the completion needs downstream, assembled once per turn.

    ``prior_reports`` — ``[{"alias", "title", "body_md"}]`` for the picked
    reports only, refs stripped, encoded, NOT escaped (the aggregator's block
    escapes it). ``expander_body_reg_md`` / ``expander_body_case_md`` — one per
    expander: the same ``<focus>``, then only that side's earlier sub-queries,
    escaped inside their tags; the expander builder inserts it as it is inside
    ``<completion>`` with the rules. There is deliberately no body for both.
    ``metadata`` — what goes into the new report's ``metadata["supplement"]``:
    ids, aliases and counts only, no text. ``focus_md`` — the chosen points as
    the planner side rendered them, unchanged, for the aggregator's
    ``<completion_focus>``; kept out of ``metadata`` because it is pipeline
    (encoded) text and metadata is stored.
    """

    picked: list[ReportRef]
    chain: list[ReportRef]
    graded: list[GradedSubQuery]
    carried: list[CarriedSource]
    prior_reports: list[dict]
    expander_body_reg_md: str | None
    expander_body_case_md: str | None
    metadata: dict
    focus_md: str | None = None


__all__ = [
    "CEILING",
    "CHAIN_WINDOW",
    "EXPANDER_LINE_CAP",
    "MAX_PICKED",
    "MAX_SUBQUERY_CHARS",
    "CarriedSource",
    "CompletionBundle",
    "GradedSubQuery",
    "Group",
    "ReportRef",
]
