"""«البحث التكميلي» — the earlier reports' cited sources the planner may recall
(plan ``.claude/plans/supplementary_search.md`` D24, owner 12-13).

The planner sees each earlier report's summary, never its references, so a law
a report discussed looked like a text to fetch again with ``complete_search``.
Now, under each report in ``<prior_searches>``, it sees the sources that report
cited — one line each, an id and a title, never the text:

    WI-2·2 — لائحة التسجيل الاختياري لمصنفات حقوق المؤلف: المادة الأولى

It names the ones the new search needs in hand (``recall_refs``, by id). Each
recalled source is rebuilt from the report's stored search results, as a
carried source is (:mod:`.carry`): no search, no model call, and it reaches the
aggregator as a source it can cite. It is the new report's own reference: the
citation shows «[n]», not the citing report's «WI-n» chip (``recalled: true``
in ``supplement.carried`` tells the frontend, D25). The expanders get each
recalled source's full text, as texts this search already holds that matter for
understanding the question — never as what the user asked about (D26). The
aggregator sees, on each earlier report's tag, the ``[n]`` of the recalled
sources that report cited (D26).

* **Cited** — a ``workspace_item_references`` row with ``used``. The pinned
  Article 40 (``articles``) is left out, as carry leaves it out: it is pinned
  again on its own.
* **Title** — what the reference card says (``preprocessor._reference_from_ura``),
  except for a regulation chunk, whose card names only the نظام: there the line
  adds the chunk's own heading (``chunks_v2.title``, or the first line of its
  text when that title is an ingest id).
* **Row** — the report's own stored row; a «بحث شامل» answer has no search of
  its own (D15), so its rows are found in its members' searches.

وضع السرية: titles are encoded with the turn codec and the new fakes persisted
before the planner reads them. Fail-soft: any error → ``[]`` (nothing to recall,
the turn otherwise unchanged).
"""
from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .carry import rebuild_result
from .grade import ARTICLES, ura_rows
from .models import CarriedSource

logger = logging.getLogger(__name__)

#: Lines shown per report (lowest ``n`` first). A report holds up to 122 rows.
MAX_REFS_PER_REPORT = 30
#: One line each, never a paragraph.
MAX_TITLE_CHARS = 180
#: The most of one recalled text an expander reads (D26). Above the corpus
#: p90 (5.2k characters; average 2.9k), so it only cuts an outlier.
MAX_RECALL_TEXT_CHARS = 6000

_REFS_BATCH = 8
_ID_BATCH = 100
_ROW_CAP = 1000

#: «WI-2·3» — and the forms a model writes it in: «WI-2:3», «WI-2/3», «WI-2 [3]».
_ID_RE = re.compile(r"^\s*WI\s*-\s*(\d+)\s*(?:[·•:/.\-]|\s)\s*\[?\s*(\d+)\s*\]?\s*$", re.IGNORECASE)
#: A chunk title that is an ingest id, not a heading: «5000_regulation_2598».
_INGEST_ID_RE = re.compile(r"^[\w\-]*\d[\w\-]*_[\w\-]+$", re.ASCII)
_ARABIC_RE = re.compile(r"[؀-ۿ]")


@dataclass
class RecallRef:
    """One cited source of an earlier report. ``title`` is ENCODED."""

    id: str                     # "WI-2·3"
    alias: str                  # "WI-2" — the report that cited it
    item_id: str                # that report's workspace item
    n: int                      # its number in that report
    ref_id: str
    domain: str
    title: str
    row: dict = field(repr=False, default_factory=dict)


def ref_key(seq: int, n: int) -> str:
    return f"WI-{seq}·{n}"


def parse_ref_id(text: Any) -> str | None:
    """A model-written id → its canonical «WI-2·3», or ``None``."""
    m = _ID_RE.match(str(text or ""))
    return ref_key(int(m.group(1)), int(m.group(2))) if m else None


def _rows(resp: Any, table: str) -> list[dict]:
    rows = [r for r in (getattr(resp, "data", None) or []) if isinstance(r, dict)]
    if len(rows) >= _ROW_CAP:
        raise RuntimeError(f"{table}: {len(rows)} rows in one response — possibly cut")
    return rows


def _batches(ids: Iterable[str], size: int) -> list[list[str]]:
    unique = list(dict.fromkeys(str(i) for i in ids if i))
    return [unique[i:i + size] for i in range(0, len(unique), size)]


def _heading(chunk_title: str, content: str) -> str:
    title = " ".join(str(chunk_title or "").split())
    if title and _ARABIC_RE.search(title) and not _INGEST_ID_RE.match(title):
        return title
    for line in str(content or "").splitlines():
        line = line.strip().lstrip("#*> ").strip().rstrip(":：").strip()
        if line:
            return " ".join(line.split())
    return ""


def ref_title(row: Mapping[str, Any], result: Any, chunk_title: str = "") -> str:
    """The one line the planner reads for a source (unencoded)."""
    if row.get("domain") == "regulations":
        reg = " ".join(str(row.get("reg_title") or "").split())
        heading = _heading(chunk_title, row.get("chunk_content") or "")
        text = f"{reg}: {heading}" if reg and heading else (reg or heading)
    else:
        from agents.deep_search_v4.aggregator.preprocessor import _reference_from_ura

        card = _reference_from_ura(0, result)
        title = " ".join(str(card.title or "").split())
        parent = " ".join(str(card.regulation_title or "").split())
        text = f"{parent}: {title}" if parent and title and parent not in title else (title or parent)
    text = text.strip()
    if len(text) > MAX_TITLE_CHARS:
        text = text[:MAX_TITLE_CHARS - 1].rstrip() + "…"
    return text


def _load(
    supabase: Any, *, user_id: str, conversation_id: str, reports: list[tuple[str, int]],
) -> list[RecallRef]:
    ids = [item_id for item_id, _ in reports]
    seq_of = dict(reports)

    refs: dict[str, list[dict]] = {}
    for batch in _batches(ids, _REFS_BATCH):
        resp = (
            supabase.table("workspace_item_references")
            .select("wi_id, n, ref_id, domain")
            .in_("wi_id", batch)
            .eq("used", True)
            .execute()
        )
        for row in _rows(resp, "workspace_item_references"):
            refs.setdefault(str(row.get("wi_id") or ""), []).append(row)
    if not refs:
        return []

    own: dict[str, dict[str, dict]] = {}       # report → ref_id → stored row
    anywhere: dict[str, dict] = {}             # ref_id → a stored row, any report
    for batch in _batches(ids, _ID_BATCH):
        resp = (
            supabase.table("retrieval_artifacts")
            .select("artifact_id, ura_json, created_at")
            .in_("artifact_id", batch)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .execute()
        )
        for art in _rows(resp, "retrieval_artifacts"):
            item_id = str(art.get("artifact_id") or "")
            if not item_id or item_id in own or not isinstance(art.get("ura_json"), dict):
                continue
            rows = {}
            for _tier, row in ura_rows(art["ura_json"]):
                ref_id = str(row.get("ref_id") or "").strip()
                if ref_id and row.get("domain") not in (None, "", ARTICLES):
                    rows.setdefault(ref_id, row)
                    anywhere.setdefault(ref_id, row)
            own[item_id] = rows

    picked: list[tuple[str, dict, dict]] = []   # (report, reference row, stored row)
    for item_id in ids:
        shown = 0
        for ref in sorted(refs.get(item_id) or [], key=lambda r: int(r.get("n") or 0)):
            ref_id = str(ref.get("ref_id") or "").strip()
            if not ref_id or ref.get("domain") == ARTICLES:
                continue
            row = (own.get(item_id) or {}).get(ref_id) or anywhere.get(ref_id)
            if row is None:
                continue
            picked.append((item_id, ref, row))
            shown += 1
            if shown >= MAX_REFS_PER_REPORT:
                break

    chunk_titles: dict[str, str] = {}
    chunk_ids = [
        str(row.get("ref_id"))[4:] for _, _, row in picked
        if row.get("domain") == "regulations" and str(row.get("ref_id") or "").startswith("reg:")
    ]
    for batch in _batches(chunk_ids, _ID_BATCH):
        resp = supabase.table("chunks_v2").select("id, title").in_("id", batch).execute()
        for c in _rows(resp, "chunks_v2"):
            chunk_titles[str(c.get("id"))] = str(c.get("title") or "")

    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    out: list[RecallRef] = []
    for item_id, ref, row in picked:
        result = rebuild_result(row)
        if result is None:
            continue
        ref_id = str(row.get("ref_id"))
        title = ref_title(row, result, chunk_titles.get(ref_id[4:], "") if ref_id.startswith("reg:") else "")
        if not title:
            continue
        seq = seq_of[item_id]
        n = int(ref.get("n"))
        out.append(RecallRef(
            id=ref_key(seq, n),
            alias=f"WI-{seq}",
            item_id=item_id,
            n=n,
            ref_id=ref_id,
            domain=str(row.get("domain") or ""),
            title=encode_active(title),
            row=row,
        ))
    codec = active_codec()
    if codec is not None:
        persist_new_mappings(supabase, user_id, codec)
    return out


def load_prior_refs(
    supabase: Any, *, user_id: str, conversation_id: str, prior_searches: Iterable[Any],
) -> list[RecallRef]:
    """The cited sources of every report ``<prior_searches>`` shows this turn,
    in its order, at most :data:`MAX_REFS_PER_REPORT` each. Never raises."""
    reports = [
        (str(p.item_id), int(p.wi_seq))
        for p in prior_searches or []
        if getattr(p, "item_id", None) and getattr(p, "wi_seq", None) is not None
    ]
    if not (supabase and user_id and conversation_id and reports):
        return []
    try:
        return _load(supabase, user_id=str(user_id), conversation_id=str(conversation_id), reports=reports)
    except Exception as exc:  # noqa: BLE001 — nothing to recall; the turn goes on
        logger.warning("supplementary: prior refs not loaded (%s: %s)", type(exc).__name__, exc)
        return []


def render_cited_refs(refs: Iterable[RecallRef], indent: str = "    ") -> str | None:
    """One report's ``<cited_refs>`` block (escaped), or ``None`` when empty."""
    lines = [f"{indent}  {html.escape(f'{r.id} — {r.title}', quote=False)}" for r in refs]
    if not lines:
        return None
    return f"{indent}<cited_refs>\n" + "\n".join(lines) + f"\n{indent}</cited_refs>"


def recalled_sources(refs: Iterable[RecallRef]) -> list[CarriedSource]:
    """The recalled refs as sources for the new search, one per ``ref_id``. The
    citing report is the origin; the new report cites the source as its own
    «[n]» (D25)."""
    out: list[CarriedSource] = []
    seen: set[str] = set()
    for ref in refs:
        if not ref.ref_id or ref.ref_id in seen:
            continue
        result = rebuild_result(ref.row)
        if result is None:
            continue
        seen.add(ref.ref_id)
        relevance = ref.row.get("relevance")
        out.append(CarriedSource(
            ref_id=ref.ref_id,
            relevance="high" if relevance == "high" else "medium",
            origin_item_id=ref.item_id,
            origin_alias=ref.alias,
            origin_sub_query_index=-1,
            kept_by=0,
            result=result,
        ))
    return out


def recalled_text(ref: RecallRef) -> str:
    """The source's text as the aggregator reads it (``render_aggregator_content``),
    for the expanders (D26), cut at :data:`MAX_RECALL_TEXT_CHARS`. Stored real:
    the caller encodes it. ``""`` when the row cannot be rebuilt; never raises."""
    try:
        from agents.deep_search_v4.aggregator.preprocessor import render_aggregator_content

        result = rebuild_result(ref.row)
        if result is None:
            return ""
        text = (render_aggregator_content(result.for_aggregator()) or "").strip()
    except Exception as exc:  # noqa: BLE001 — the title still goes
        logger.warning("supplementary: recalled text of %s not rendered: %s", ref.id, exc)
        return ""
    if len(text) > MAX_RECALL_TEXT_CHARS:
        text = text[:MAX_RECALL_TEXT_CHARS].rstrip() + " …"
    return text


def with_draft_line(text: str, line: str) -> str:
    """``text`` under a ``**حالة النظام:** …`` line when its regulation is a draft
    (``carry.refresh_draft_status``); ``text`` unchanged otherwise, or when empty."""
    if not (text and line):
        return text
    from shared.library.reg_status import STATUS_HEADING_AR

    return f"**{STATUS_HEADING_AR}:** {line}\n\n{text}"


__all__ = [
    "MAX_REFS_PER_REPORT",
    "RecallRef",
    "load_prior_refs",
    "parse_ref_id",
    "MAX_RECALL_TEXT_CHARS",
    "recalled_text",
    "recalled_sources",
    "ref_key",
    "ref_title",
    "render_cited_refs",
    "with_draft_line",
]
