"""The reads behind a completion bundle (plan §5.2, §10). All stored; no migration.

Service-role client: the ``user_id`` + ``conversation_id`` filters on
``workspace_items`` and ``retrieval_artifacts`` are the boundary. The two tables
with neither column are read only by keys those reads returned —
``reranker_runs`` by ``ura_id``, ``workspace_item_references`` by ``wi_id``.

Every read is batched (one ``in_`` per table). A read that fails raises: the
caller (:func:`build_bundle`) turns any failure into an ordinary search.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from .chain import REPORT_COLUMNS

#: Ids per request (``in_`` travels in the URL).
_ID_BATCH = 100
#: PostgREST returns at most 1,000 rows per response and says nothing when it
#: cuts. A report holds up to 122 reference rows and a search up to 25 reranker
#: runs (prod, 60 days), so these batches stay under the cap; a cut list would
#: read cited sources as uncited.
_REFS_BATCH = 8
_RUNS_BATCH = 20
_ROW_CAP = 1000

#: ``sufficient`` is never read (D18): it has been TRUE on every sub-query since 11-20.
_RUN_COLUMNS = "ura_id, agent_family, sub_query_index, sub_query_text, kept_results"
_REF_COLUMNS = "wi_id, n, ref_id, item_id, domain, used"


@dataclass
class ChainData:
    content: dict[str, str] = field(default_factory=dict)       # item_id → content_md (stored real)
    uras: dict[str, dict] = field(default_factory=dict)         # item_id → ura_json
    ura_ids: dict[str, str] = field(default_factory=dict)       # item_id → ura_id
    runs: dict[str, list[dict]] = field(default_factory=dict)   # item_id → reranker_runs rows
    refs: dict[str, list[dict]] = field(default_factory=dict)   # item_id → workspace_item_references rows


def _batches(ids: Iterable[str], size: int = _ID_BATCH) -> list[list[str]]:
    unique = list(dict.fromkeys(str(i) for i in ids if i))
    return [unique[i:i + size] for i in range(0, len(unique), size)]


def _rows(resp: Any, table: str) -> list[dict]:
    rows = [r for r in (getattr(resp, "data", None) or []) if isinstance(r, dict)]
    if len(rows) >= _ROW_CAP:
        raise RuntimeError(f"{table}: {len(rows)} rows in one response — possibly cut")
    return rows


def load_report_rows(supabase: Any, *, user_id: str, conversation_id: str) -> list[dict]:
    """The conversation's live reports, newest first (:data:`REPORT_COLUMNS`)."""
    resp = (
        supabase.table("workspace_items")
        .select(REPORT_COLUMNS)
        .eq("user_id", user_id)
        .eq("conversation_id", conversation_id)
        .eq("kind", "agent_search")
        .is_("deleted_at", "null")
        .order("created_at", desc=True)
        .execute()
    )
    return _rows(resp, "workspace_items")


def load_chain_data(
    supabase: Any,
    *,
    user_id: str,
    conversation_id: str,
    report_ids: Iterable[str],
    searched_ids: Iterable[str],
) -> ChainData:
    """``content_md`` + references for ``report_ids`` (every chain report — the
    citation marks of each count), search results + reranker runs for
    ``searched_ids`` (the reports with a search of their own)."""
    data = ChainData()
    report_ids = list(report_ids)
    searched_ids = list(searched_ids)

    for batch in _batches(report_ids):
        rows = (
            supabase.table("workspace_items")
            .select("item_id, content_md")
            .in_("item_id", batch)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .execute()
        )
        for row in _rows(rows, "workspace_items"):
            data.content[str(row["item_id"])] = str(row.get("content_md") or "")

    for batch in _batches(searched_ids):
        rows = (
            supabase.table("retrieval_artifacts")
            .select("ura_id, artifact_id, ura_json, created_at")
            .in_("artifact_id", batch)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .execute()
        )
        for row in _rows(rows, "retrieval_artifacts"):
            item_id = str(row.get("artifact_id") or "")
            # One search per report; should a second row exist, the newest wins.
            if item_id and item_id not in data.uras and isinstance(row.get("ura_json"), dict):
                data.uras[item_id] = row["ura_json"]
                data.ura_ids[item_id] = str(row["ura_id"])

    owner = {ura_id: item_id for item_id, ura_id in data.ura_ids.items()}
    for batch in _batches(owner, _RUNS_BATCH):
        rows = (
            supabase.table("reranker_runs")
            .select(_RUN_COLUMNS)
            .in_("ura_id", batch)
            .execute()
        )
        for row in _rows(rows, "reranker_runs"):
            item_id = owner.get(str(row.get("ura_id") or ""))
            if item_id:
                data.runs.setdefault(item_id, []).append(row)

    # Only ids the user-scoped read above returned: the table has no user column.
    for batch in _batches((i for i in report_ids if i in data.content), _REFS_BATCH):
        rows = (
            supabase.table("workspace_item_references")
            .select(_REF_COLUMNS)
            .in_("wi_id", batch)
            .execute()
        )
        for row in _rows(rows, "workspace_item_references"):
            data.refs.setdefault(str(row.get("wi_id") or ""), []).append(row)

    return data


__all__ = ["ChainData", "load_chain_data", "load_report_rows"]
