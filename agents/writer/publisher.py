"""Persist a WriterLLMOutput as a workspace_item (kind='agent_writing').

This publisher turns the structured LLM output into:
    1. A markdown body (assembled from sections).
    2. A row in the ``workspace_items`` table with ``kind='agent_writing'``
       and ``created_by='agent'``. The post-026 schema no longer constrains
       subtype to an enum -- the WriterSubtype is written verbatim into
       ``metadata.subtype`` so contract / memo / legal_opinion /
       defense_brief / letter / summary all round-trip without the Cut-1
       defense_brief|letter -> memo fallback.
    3. A revision: if ``input.revising_item_id`` is provided, the old row is
       soft-deleted (``deleted_at = now()``) and a brand-new row is inserted.
       No in-place edit -- versioning falls out of soft-delete + new row.
       With drafts as threads on (writer_lead_drafts.md) nothing is deleted: the
       row joins the thread ``deps.draft`` names, or starts a new one.
    4. Lock semantics: writes ``locked_by_agent_until = now() + ttl`` on the
       row immediately after the insert, then clears it (sets to ``None``)
       at the end of publish. Cut-1 stored this in ``metadata.locked_until``
       as a stopgap; this Wave 8A revision uses the real column.
    5. SSE events: ``workspace_item_created`` + ``workspace_item_locked`` +
       ``workspace_item_unlocked`` per the wave_8 SSE vocabulary table.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from agents.utils.tracking import track_stage
from agents.utils.writer_lead_flags import writer_lead_on
from backend.app.services.masking_service import decode_for_persist
from backend.app.services.workspace_service import create_workspace_item
from shared.observability import get_logfire

from .deps import WriterDeps
from .drafts import DraftLink, draft_event_fields
from .exhibits import (
    annotate_chat_aliases,
    build_alias_map,
    exhibits_metadata,
    format_exhibit_guide_ar,
    renumber_chat_refs,
    sanitize_document,
)
from .lock import write_lock_column
from .models import WriterInput, WriterLLMOutput, WriterOutput
from .system_templates import strip_drafting_comments

if TYPE_CHECKING:
    pass


# Matches the LLM-facing WI-{seq} alias. Case-insensitive to tolerate models
# that lowercase the prefix; the resolver canonicalises to upper internally.
_WI_RE = re.compile(r"^WI-(\d+)$", re.IGNORECASE)


logger = logging.getLogger(__name__)
_logfire = get_logfire()


def _assemble_content(llm_output: WriterLLMOutput) -> str:
    """Concatenate title + sections into a single markdown string.

    Layout::

        # <title_ar>

        ## <heading_1>

        <body_1>

        ## <heading_2>

        <body_2>
    """
    parts: list[str] = [f"# {llm_output.title_ar.strip()}", ""]
    for sec in llm_output.sections:
        heading = sec.heading_ar.strip()
        # Tolerate models that forget the leading ##.
        if heading and not heading.startswith("#"):
            heading = f"## {heading}"
        parts.append(heading)
        parts.append("")
        parts.append(sec.body_md.strip())
        parts.append("")
    return "\n".join(parts).rstrip()


def _soft_delete_revising(
    supabase,
    item_id: str,
    *,
    user_id: str,
    conversation_id: str | None = None,
) -> None:
    """Mark the revised row as deleted -- best-effort, never raises.

    The client is service-role (RLS bypassed), so the ``user_id`` (+
    ``conversation_id`` when known) filters are the load-bearing ownership
    check: a revision id that is not the caller's own row matches zero rows
    instead of deleting someone else's item (code review 2026-09-25 A3).
    Fails closed (no-op) without a user_id.
    """
    if not item_id or not user_id:
        return
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        q = (
            supabase.table("workspace_items")
            .update({"deleted_at": now_iso, "updated_at": now_iso})
            .eq("item_id", item_id)
            .eq("user_id", user_id)
        )
        if conversation_id:
            q = q.eq("conversation_id", conversation_id)
        q.is_("deleted_at", "null").execute()
    except Exception as exc:
        logger.warning(
            "agent_writer: soft-delete of revising row %s failed: %s",
            item_id, exc, exc_info=True,
        )


# ``_set_lock_column`` is preserved as a thin alias for backwards compatibility
# with any in-tree call sites; the canonical implementation lives in
# ``agents.writer.lock`` so streaming callers can use ``agent_lock_scope``
# (Wave 8D) for heartbeat-style holds.
_set_lock_column = write_lock_column


def _emit(deps: WriterDeps, event: dict) -> None:
    """Append the event to the deps run-state and forward to emit_sse."""
    deps._events.append(event)
    if deps.emit_sse is not None:
        try:
            deps.emit_sse(event)
        except Exception:
            logger.debug("agent_writer: emit_sse failed", exc_info=True)


def _persist_writer_references(
    *,
    deps: WriterDeps,
    llm_output: WriterLLMOutput,
    input: WriterInput,
    new_item_id: str,
    metadata: dict,
) -> int:
    """Project source-WI references into the new agent_writing WI's
    ``workspace_item_references`` rows + ``metadata.references``.

    Bug #1 fix (`agents_reports/convo_accbc49c_2/critical_bugs.md` §2).
    Resolves each ``CitationRef(wi="WI-N", n=K)`` in
    ``llm_output.citations_used`` to a source-WI ref row via
    ``input.research_items`` (which the runner populated with
    ``{item_id, wi_seq, ...}`` per research item), fetches the matching
    source rows from ``workspace_item_references``, and inserts new rows
    on the new WI. The new ``n`` reuses the writer's actual citation number
    (``source_n``) so the panel badges match the ``(n)`` markers in body_md;
    it only falls back to compact ``1..K`` order-of-emission sequencing when
    those numbers collide across source WIs (``UNIQUE (wi_id, n)`` guard).

    The new WI's ``metadata["references"]`` is mutated in place with a
    forensics-friendly view (``n``, ``source_wi``, ``source_n``,
    ``ref_id``, ``domain``) so the frontend's ``ReferencePanel`` can
    surface the disambiguation.

    Returns:
        Number of new ref rows persisted (0 if nothing matched or supabase
        is unavailable).
    """
    if not deps.supabase or not llm_output.citations_used:
        return 0

    # Build {wi_seq: source_item_id} from the runner-supplied research_items.
    source_alias_map: dict[int, str] = {}
    for item in (input.research_items or []):
        if not isinstance(item, dict):
            continue
        seq = item.get("wi_seq")
        iid = item.get("item_id") or item.get("artifact_id")
        if seq is not None and iid:
            try:
                source_alias_map[int(seq)] = str(iid)
            except (TypeError, ValueError):
                continue

    # Resolve each CitationRef to (source_item_id, source_n) preserving order.
    resolved_picks: list[tuple[str, int]] = []
    for cr in (llm_output.citations_used or []):
        wi_raw = (getattr(cr, "wi", "") or "").strip()
        m = _WI_RE.match(wi_raw)
        if not m:
            logger.warning(
                "writer.publisher: malformed CitationRef.wi=%r — skipping", wi_raw
            )
            continue
        seq = int(m.group(1))
        source_iid = source_alias_map.get(seq)
        if not source_iid:
            logger.warning(
                "writer.publisher: CitationRef wi=%s not in source_alias_map "
                "(known seqs=%s) — skipping",
                wi_raw,
                sorted(source_alias_map.keys()),
            )
            continue
        try:
            n_val = int(getattr(cr, "n", 0))
        except (TypeError, ValueError):
            logger.warning(
                "writer.publisher: CitationRef.n is not an int (wi=%s) — skipping",
                wi_raw,
            )
            continue
        if n_val < 1:
            logger.warning(
                "writer.publisher: CitationRef.n=%d < 1 (wi=%s) — skipping",
                n_val, wi_raw,
            )
            continue
        resolved_picks.append((source_iid, n_val))

    if not resolved_picks:
        return 0

    # Fetch source ref rows; batch by source_item_id to keep query count low.
    needed: dict[str, set[int]] = {}
    for sid, n in resolved_picks:
        needed.setdefault(sid, set()).add(n)

    source_refs: dict[tuple[str, int], dict] = {}
    for sid, n_set in needed.items():
        try:
            resp = (
                deps.supabase.table("workspace_item_references")
                .select(
                    "ref_id, item_id, domain, n, relevance, sub_queries, "
                    "content_word_count"
                )
                .eq("wi_id", sid)
                .in_("n", list(n_set))
                .execute()
            )
            for row in (getattr(resp, "data", None) or []):
                try:
                    source_refs[(sid, int(row["n"]))] = row
                except (KeyError, TypeError, ValueError):
                    continue
        except Exception as exc:
            logger.warning(
                "writer.publisher: failed to fetch refs for source %s: %s",
                sid, exc,
            )

    # Resolve every pick to its source row first (preserving the writer's
    # emission order, dropping unresolvable picks).
    resolved_rows: list[tuple[str, int, dict]] = []
    for (sid, source_n) in resolved_picks:
        src_row = source_refs.get((sid, source_n))
        if src_row is None:
            logger.warning(
                "writer.publisher: no source ref row for (%s, n=%d) — skipping",
                sid, source_n,
            )
            continue
        resolved_rows.append((sid, source_n, src_row))

    # Number the new WI's references. PREFERRED: reuse the writer's actual
    # citation number (``source_n``) verbatim, so the المراجع panel badges line
    # up with the ``(n)`` markers in body_md one-for-one — citing ``(11)`` in
    # the prose lands on the card labelled ``11``, not a resequenced ``3``.
    # This only holds when those numbers are globally unique across the picks;
    # if two citations share a ``source_n`` (e.g. the writer pulled ``n=5`` from
    # TWO different source WIs) they would collide on the ``UNIQUE (wi_id, n)``
    # constraint, so we fall back to compact ``1..K`` sequencing for the whole
    # list (a multi-source body is already ambiguous there — the per-WI numbers
    # cannot both legitimately render as ``5``).
    source_ns = [sn for (_sid, sn, _row) in resolved_rows]
    use_source_n = len(set(source_ns)) == len(source_ns)
    if not use_source_n:
        logger.info(
            "writer.publisher: citation source_n values collide (%s) on WI %s "
            "— falling back to compact 1..K reference numbering",
            source_ns, new_item_id,
        )

    # Build new workspace_item_references rows + the forensics view for metadata.
    new_ref_rows: list[dict] = []
    metadata_refs_view: list[dict] = []
    for idx, (sid, source_n, src_row) in enumerate(resolved_rows, start=1):
        new_n = source_n if use_source_n else idx
        new_ref_rows.append({
            "wi_id": new_item_id,
            "domain": src_row["domain"],
            "n": new_n,
            "relevance": src_row.get("relevance") or "high",
            "used": True,
            "sub_queries": src_row.get("sub_queries") or [],
            "ref_id": src_row["ref_id"],
            "item_id": src_row.get("item_id"),
            "content_word_count": int(src_row.get("content_word_count") or 0),
        })
        reverse_alias = next(
            (f"WI-{seq}" for seq, iid in source_alias_map.items() if iid == sid),
            None,
        )
        metadata_refs_view.append({
            "n": new_n,
            "source_wi": reverse_alias,
            "source_n": source_n,
            "ref_id": src_row["ref_id"],
            "domain": src_row["domain"],
        })

    if new_ref_rows:
        try:
            deps.supabase.table("workspace_item_references").insert(
                new_ref_rows
            ).execute()
        except Exception as exc:
            logger.warning(
                "writer.publisher: workspace_item_references batch insert failed: %s",
                exc, exc_info=True,
            )

    # Surface to the frontend's ReferencePanel via metadata.references.
    if metadata_refs_view:
        metadata["references"] = metadata_refs_view
        try:
            deps.supabase.table("workspace_items").update(
                {"metadata": metadata}
            ).eq("item_id", new_item_id).execute()
        except Exception as exc:
            logger.warning(
                "writer.publisher: metadata update with references failed: %s",
                exc,
            )

    return len(new_ref_rows)


def _chat_summary_with_guide(chat_summary: str, exhibits: list[dict]) -> str:
    """Append the «ما تُرفقه» block so the lawyer knows which card is which مرفق.

    Built in code from ``exhibits`` — not by the LLM — so the numbers can never
    drift from the document body.
    """
    summary = annotate_chat_aliases(chat_summary, exhibits)
    guide = format_exhibit_guide_ar(exhibits)
    if not guide:
        return summary
    return f"{summary.rstrip()}\n\n{guide}" if summary.strip() else guide


async def publish_writer_result(
    llm_output: WriterLLMOutput,
    input: WriterInput,
    deps: WriterDeps,
) -> WriterOutput:
    """Persist a writer LLM output as a workspace_item and emit SSE events.

    Pipeline:
        1. (Revision case) soft-delete ``input.revising_item_id``.
        2. Assemble ``content_md`` from sections.
        3. Insert a new ``workspace_items`` row via ``create_workspace_item``
           with ``kind='agent_writing'`` and ``created_by='agent'``.
        4. Acquire lock: write ``locked_by_agent_until = now + ttl`` directly
           on the column. Emit ``workspace_item_created`` +
           ``workspace_item_locked``.
        5. Release lock: write ``locked_by_agent_until = NULL``.
           Emit ``workspace_item_unlocked``.
        6. Return a populated ``WriterOutput``.

    Returns:
        WriterOutput with ``locked_until=None`` (lock released by end of
        publish in Cut-1; Wave 8D will hold the lock through token-by-token
        streaming).
    """
    # PII note: user_id not on this span (recoverable via Supabase join).
    # router.classify + dispatch.specialist already carry the user identity
    # for this turn.
    with track_stage(
        "publish.workspace_item",
        conversation_id=input.conversation_id,
        case_id=input.case_id,
        agent_family="publish",
        kind="agent_writing",
        message_id=input.message_id,
        subtype=input.subtype,
        revising_item_id=input.revising_item_id,
        confidence=getattr(llm_output, "confidence", None),
    ) as _pub_span:
        # 1. Revision: soft-delete the row being revised. With drafts as threads
        # on, the old draft stays.
        threads_on = writer_lead_on()
        if input.revising_item_id and not threads_on:
            _soft_delete_revising(
                deps.supabase,
                input.revising_item_id,
                user_id=input.user_id,
                conversation_id=input.conversation_id,
            )

        # 2a. «مرفق رقم n», never WI-{seq}: rewrite any alias the writer leaked
        # into the document and settle the exhibits list. Never refuses — an
        # alias it cannot map is stripped. See
        # .claude/plans/writer_exhibit_numbering.md.
        aliases = build_alias_map(
            [*(input.alias_items or []), *(input.research_items or [])]
        )
        sanitized = sanitize_document(
            title=llm_output.title_ar,
            sections=list(llm_output.sections),
            exhibits=list(llm_output.exhibits or []),
            aliases=aliases,
            subtype=input.subtype,
        )
        llm_output = llm_output.model_copy(update={
            "title_ar": sanitized.title,
            "sections": sanitized.sections,
            "exhibits": sanitized.exhibits,
            # The LLM wrote its chat text with its own exhibit numbers — keep
            # it in step with the (possibly reordered) document.
            "chat_summary": renumber_chat_refs(
                llm_output.chat_summary or "", sanitized.renumber
            ),
            "key_findings": [
                renumber_chat_refs(k, sanitized.renumber)
                for k in (llm_output.key_findings or [])
            ],
        })
        leak_stats = sanitized.stats
        _pub_span.set(
            exhibits=len(sanitized.exhibits),
            wi_leaks_attachment=leak_stats.leaks_attachment,
            wi_leaks_stripped=leak_stats.leaks_stripped,
            wi_leaks_unknown=leak_stats.leaks_unknown,
            exhibits_added=leak_stats.exhibits_added,
            exhibits_dropped=leak_stats.exhibits_dropped,
            exhibits_renumbered=leak_stats.renumbered,
        )
        if leak_stats.total_leaks or leak_stats.exhibits_dropped:
            logger.warning(
                "agent_writer: WI alias guard rewrote document "
                "(attachment=%d stripped=%d unknown=%d added=%d dropped=%d)",
                leak_stats.leaks_attachment, leak_stats.leaks_stripped,
                leak_stats.leaks_unknown, leak_stats.exhibits_added,
                leak_stats.exhibits_dropped,
            )

        # 2b. Build the markdown body.
        content_md = _assemble_content(llm_output)
        # Exit decode (وضع السرية): the writer output is pipeline text = encoded.
        # Restore real identifiers before the workspace_items write so the stored
        # document holds reals (store-real invariant). Decode is always-on.
        content_md = decode_for_persist(content_md)
        # Template drafting guidance («<!-- … -->») is for the writer, never the
        # document — strip any that survived into the draft.
        if "<!--" in content_md:
            logger.warning("agent_writer: stripped template drafting comments from draft")
            content_md = strip_drafting_comments(content_md)

        # 3. Build metadata BEFORE the insert so the same dict ships into the row
        # AND drives the SSE event payloads. The subtype is preserved verbatim --
        # post-026 there is no enum constraint to dodge.
        research_item_ids = [
            item.get("item_id") or item.get("artifact_id")
            for item in (input.research_items or [])
            if isinstance(item, dict)
        ]
        research_item_ids = [r for r in research_item_ids if r]

        # Bug #1 fix: serialize CitationRef objects to dicts for JSON storage in
        # metadata. The LLM emits a list of {wi, n} pairs; we persist them as
        # forensic record + use them below to project the new WI's
        # workspace_item_references rows.
        citations_used_serialized: list[dict] = []
        for cr in (llm_output.citations_used or []):
            try:
                citations_used_serialized.append({"wi": cr.wi, "n": int(cr.n)})
            except Exception:
                # Defensive: tolerate odd shapes (legacy callers, tests).
                continue

        metadata: dict = {
            "subtype": input.subtype,
            "model_used": deps.primary_model,
            "confidence": llm_output.confidence,
            "citations_used": citations_used_serialized,
            "notes": [decode_for_persist(n) for n in (llm_output.notes_ar or [])],
            "research_item_ids": research_item_ids,
            "detail_level": input.detail_level,
            "tone": input.tone,
            "revised_from": input.revising_item_id,
            # Which templates the draft was built on — the chat line under the
            # reply («القوالب المستخدمة في الكتابة») is fed from the same list.
            "templates_used": list(input.templates_used),
        }
        exhibits_meta = exhibits_metadata(llm_output.exhibits, aliases)
        if exhibits_meta:
            # Chat copy keeps the pipeline (encoded) labels — the chat relay
            # decodes them; the stored row holds reals (store-real invariant).
            metadata["exhibits"] = [
                {**e, "label_ar": decode_for_persist(e["label_ar"])}
                for e in exhibits_meta
            ]

        # Title preference: router-emitted task_label (content-derived Arabic
        # phrase) wins over the LLM's title_ar when set. Falls back to title_ar.
        title = (deps.task_label or "").strip() or llm_output.title_ar

        row = create_workspace_item(
            deps.supabase,
            input.user_id,
            kind="agent_writing",
            created_by="agent",
            title=title,
            conversation_id=input.conversation_id,
            case_id=input.case_id,
            message_id=input.message_id,
            agent_family="writing",
            content_md=content_md,
            metadata=metadata,
            describe_query=deps.describe_query,
            **((deps.draft or DraftLink()).columns() if threads_on else {}),
        )

        # Tolerate either the new or legacy column name on the returned row so
        # tests that stub create_workspace_item with the old shape keep working.
        item_id = row.get("item_id") or row.get("artifact_id") or ""
        if not item_id:
            raise RuntimeError("agent_writer: publish returned no item_id")

        # 3b. Project source-WI references into the new WI's
        # workspace_item_references rows so the frontend's ReferencePanel
        # can resolve every (n) marker in the body. This is Bug #1's fix —
        # before this block the bypass-path writer turns landed (n) markers
        # in content_md with no backing rows, leaving `ReferencePanel` empty.
        references_persisted = _persist_writer_references(
            deps=deps,
            llm_output=llm_output,
            input=input,
            new_item_id=item_id,
            metadata=metadata,
        )
        _pub_span.set(references_persisted=int(references_persisted))

        # 4. Acquire lock on the real column.
        locked_until_dt = datetime.now(timezone.utc) + timedelta(
            seconds=deps.lock_ttl_seconds
        )
        locked_until_iso = locked_until_dt.isoformat()
        _set_lock_column(deps.supabase, item_id, locked_until_iso)

        # SSE events.
        _emit(deps, {
            "type": "workspace_item_created",
            "item_id": item_id,
            "kind": "agent_writing",
            "subtype": input.subtype,
            # The saved title: the real numbers, not the model's masked ones.
            "title": row.get("title", title),
            "created_by": "agent",
            **(draft_event_fields(row) if threads_on else {}),
        })
        _emit(deps, {
            "type": "workspace_item_locked",
            "item_id": item_id,
            "locked_until": locked_until_iso,
        })

        # 5. Release lock immediately for Cut-1 (no token-stream yet -- the full
        # body arrived in one LLM response). Wave 8D will hold the lock through
        # the streaming window.
        _set_lock_column(deps.supabase, item_id, None)
        _emit(deps, {"type": "workspace_item_unlocked", "item_id": item_id})

        _pub_span.set(
            item_id=item_id,
            title_chars=len(title or ""),
            content_md_chars=len(content_md or ""),
            outcome="ok",
        )

        return WriterOutput(
            item_id=item_id,
            kind="agent_writing",
            subtype=input.subtype,
            title=title,
            content_md=content_md,
            confidence=llm_output.confidence,
            notes=list(llm_output.notes_ar or []),
            metadata=metadata,
            sse_events=list(deps._events),
            locked_until=None,
            chat_summary=_chat_summary_with_guide(
                llm_output.chat_summary or "", exhibits_meta
            ),
            key_findings=[
                annotate_chat_aliases(k, exhibits_meta)
                for k in (llm_output.key_findings or [])
            ],
        )


__all__ = [
    "publish_writer_result",
    "_assemble_content",
]
