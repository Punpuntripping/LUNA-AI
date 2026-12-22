"""Publish a deep_search ``AggregatorOutput`` to the workspace.

This module is the **publishing adapter**, NOT an LLM. It takes the
post-validation aggregator output produced by ``agents/deep_search_v4`` and:

  1. Inserts one row into the ``workspace_items`` table with
     ``kind='agent_search'`` and ``created_by='agent'``. The original
     "legal_synthesis" descriptor lives on as ``metadata.subtype`` so the
     frontend chip color/icon survives the schema rename.
  2. Inserts one row per ``Reference`` into ``workspace_item_references``
     (migration 049). References no longer live on ``metadata.references``.
  3. Best-effort persists the forensic backing rows
     (``retrieval_artifacts`` + ``reranker_runs``).
  4. Returns the SSE events the orchestrator must forward -- the
     ``workspace_item_created`` event.
"""
from __future__ import annotations

import logging

from agents.agent_search.deps import SearchPublishDeps
from agents.agent_search.models import SearchPublishInput, SearchPublishOutput
from backend.app.services.masking_service import decode_for_persist
from backend.app.services.workspace_service import create_workspace_item
from backend.app.services.retrieval_artifacts_service import (
    save_reranker_runs,
    save_retrieval_artifact,
)
from backend.app.services.references_service import persist_item_references
from agents.utils.tracking import track_stage
from shared.observability import get_logfire

_logfire = get_logfire()

_FALLBACK_TITLE = "إجابة البحث العميق"
_TITLE_MAX = 80

# Aggregator gap entries that describe a failed run, not something the report
# could not find. The artifact_analyzer reads metadata.gaps as the report's own
# statement of what it lacks, so these must not reach it.
_NON_REPORT_GAPS = frozenset({"no_references_after_reranker"})


def _stored_title(input: SearchPublishInput) -> str:
    """The title as saved: decoded BEFORE the cut, or a masked number the cut lands
    in could never be restored."""
    return _build_title(input, decode_for_persist)


def _build_title(input: SearchPublishInput, read=lambda text: text) -> str:
    # Router-emitted task_label is the preferred title source (content-derived
    # Arabic phrase, ≤80 chars — already sized for workspace_items.title).
    if input.task_label:
        return read(input.task_label)[:_TITLE_MAX]
    artifact = getattr(input.agg_output, "artifact", None)
    if artifact is not None and getattr(artifact, "title", None):
        return read(artifact.title)
    if input.original_query:
        return read(input.original_query)[:_TITLE_MAX]
    return _FALLBACK_TITLE


def _build_content_md(input: SearchPublishInput) -> str:
    artifact = getattr(input.agg_output, "artifact", None)
    if artifact is not None and getattr(artifact, "content", None):
        return artifact.content
    return getattr(input.agg_output, "synthesis_md", "") or ""


def _gaps_for_metadata(agg_output: object) -> list[str]:
    """The aggregator's gaps as they should be stored on the report.

    ``AggregatorOutput.gaps`` otherwise dies with the turn. Read from the agg
    output rather than the built artifact, because the aggregator builds the
    artifact before ``_enrich_gaps`` runs. Decoded like ``content_md``: DB rows
    never hold masked fakes.
    """
    return [decode_for_persist(gap) for gap in _report_gaps(agg_output)]


def _report_gaps(agg_output: object) -> list[str]:
    """The aggregator's gaps that are the report's own (pipeline text, ENCODED)."""
    # Lazy: the runner is a heavy import this adapter otherwise does not need.
    from agents.deep_search_v4.aggregator.runner import _MODEL_FAILURE_GAP_AR

    gaps: list[str] = []
    for raw in getattr(agg_output, "gaps", None) or []:
        gap = str(raw or "").strip()
        if not gap or gap in _NON_REPORT_GAPS or gap == _MODEL_FAILURE_GAP_AR:
            continue
        gaps.append(gap)
    return gaps


def _assessment_request(input: SearchPublishInput) -> str:
    request = input.original_query or input.describe_query or ""
    if input.search_request:
        request = f"{request}\n\nطلب هذا البحث: {input.search_request}" if request else input.search_request
    return request


def assessment_inputs(input: SearchPublishInput) -> dict:
    """What the search assessor reads of a report — the same text the publish
    stores, still ENCODED: ``request``, ``report``, ``report_title``, ``gaps``.
    Shared by the publish hook and the orchestrator's beside-the-responder start
    (plan §15.4 b), so both see the identical report."""
    return {
        "request": _assessment_request(input),
        "report": _build_content_md(input),
        "report_title": _build_title(input),
        "gaps": _report_gaps(input.agg_output),
    }


def _schedule_assessment(input: SearchPublishInput, deps: SearchPublishDeps, item_id: str, content_encoded: str, title: str) -> None:
    """Start the search assessor on the report just published
    (.claude/plans/search_assessor_threads.md §4: every deep search, ordinary or
    inside a «بحث شامل», the moment its report lands). Background task; off for
    the user → nothing. Never raises — the publish is done whatever happens here.

    Nothing it drafts is put to the user (``shown=False``): a «بحث شامل» search
    feeds the merge (D30), and an ordinary search shows questions only through the
    orchestrator's beside-the-responder run (§15.4 b) — which, when it started,
    already covers this report (``assessed_beside``)."""
    if input.assessed_beside:
        return
    try:
        from agents.memory.search_assessor import schedule_search_assessment

        schedule_search_assessment(
            supabase=deps.supabase,
            user_id=input.user_id,
            conversation_id=input.conversation_id,
            item_id=item_id,
            request=_assessment_request(input),
            report=content_encoded,
            report_title=title,
            gaps=_report_gaps(input.agg_output),
            message_id=input.message_id,
            case_id=input.case_id,
            shown=False,
        )
    except Exception as exc:  # noqa: BLE001
        logging.getLogger("agents.agent_search.publisher").warning(
            "search assessor not scheduled: %s", type(exc).__name__,
        )


def _build_metadata(input: SearchPublishInput) -> dict:
    """Merge artifact metadata (if any) with the deep_search-specific keys
    the frontend needs for chip color and forensic joins.

    Sets ``subtype="legal_synthesis"`` so the frontend can keep treating
    deep_search outputs as a distinct chip style after migration 026 dropped
    the ``artifact_type`` column.

    Migration 049: the ``references`` key is NO LONGER written here. The
    reference list lives in the ``workspace_item_references`` table, fetched
    by ``backend.app.services.references_service.fetch_item_references``.

    ``gaps`` is what the report says it could not establish. Later turns need
    it (plan artifact_analyzer.md §4.9), and it exists nowhere else.

    ``supplements`` / ``supplement`` — a «البحث التكميلي» report only
    (supplementary_search.md §10): the reports it completed (the next
    completion's chain and the planner's chain marker read it) and the
    completion's ids and counts. Absent on every other report.
    """
    artifact = getattr(input.agg_output, "artifact", None)
    metadata: dict = (
        dict(artifact.metadata) if artifact is not None and getattr(artifact, "metadata", None) else {}
    )
    metadata.update(
        {
            "subtype": "legal_synthesis",
            "confidence": getattr(input.agg_output, "confidence", None),
            "detail_level": input.detail_level,
            "ura_log_id": getattr(input.agg_output, "log_id", "") or "",
            "gaps": _gaps_for_metadata(input.agg_output),
        }
    )
    supplements = [str(i) for i in getattr(input, "supplements", None) or [] if i]
    if supplements:
        metadata["supplements"] = supplements
        metadata["supplement"] = dict(getattr(input, "supplement", None) or {})
    return metadata


async def _persist_forensics(
    input: SearchPublishInput,
    deps: SearchPublishDeps,
    item_id: str,
    logger: logging.Logger,
) -> None:
    """Best-effort persistence of retrieval_artifacts + reranker_runs.

    Wraps the same try/except envelope as the original inline block: a
    failure here is logged at WARNING and swallowed, never raised. The
    main item has already been persisted by the time this runs, so a
    hiccup in the forensic layer cannot lose user-visible data.

    Note: ``retrieval_artifacts.artifact_id`` continues to point at
    ``workspace_items.item_id`` -- the FK auto-followed the ALTER...RENAME
    in migration 026. Naming is unchanged for compatibility with
    ``save_retrieval_artifact``'s signature.
    """
    if input.ura is None:
        return
    try:
        ra_row = await save_retrieval_artifact(
            deps.supabase,
            user_id=input.user_id,
            conversation_id=input.conversation_id,
            message_id=input.message_id,
            artifact_id=item_id,
            ura=input.ura,
            duration_ms=None,  # TODO: wire end-to-end timing
        )
        if ra_row and ra_row.get("ura_id"):
            await save_reranker_runs(
                deps.supabase,
                ura_id=ra_row["ura_id"],
                reg_rqrs=list(input.reg_rqrs or []),
                comp_rqrs=list(input.comp_rqrs or []),
                case_rqrs=list(input.case_rqrs or []),
                per_executor_stats=dict(input.per_executor_stats or {}),
            )
    except Exception as exc:
        logger.warning(
            "retrieval_artifacts / reranker_runs persist failed: %s",
            exc,
            exc_info=True,
        )


async def publish_search_result(
    input: SearchPublishInput,
    deps: SearchPublishDeps,
) -> SearchPublishOutput:
    """Persist a deep_search aggregator output and return the SSE events
    the orchestrator should forward.

    The workspace_item insert is **not** wrapped in try/except: if the main
    persistence fails we want the orchestrator to see the exception and
    deliver a proper error response. The forensic-layer persistence
    (retrieval_artifacts + reranker_runs) IS wrapped, mirroring the
    behavior of the original inline block.

    SSE events: emits ``workspace_item_created``. Cut-1's legacy
    ``artifact_created`` alias was dropped in Wave 8B once the frontend
    rename pass replaced its event handler.
    """
    logger = deps.logger or logging.getLogger("agents.agent_search.publisher")

    title = _stored_title(input)
    content_encoded = _build_content_md(input)
    # Exit decode (وضع السرية): the aggregator output is pipeline text = encoded.
    # Restore real identifiers before persisting so the stored WI holds reals
    # (store-real invariant — DB rows must never contain fakes). Always-on:
    # decode is never gated by the masking flag.
    content_md = decode_for_persist(content_encoded)
    metadata = _build_metadata(input)

    # PII note: user_id not on this span (recoverable via Supabase join).
    # router.classify + dispatch.specialist already carry the user identity
    # for this turn.
    with track_stage(
        "publish.workspace_item",
        conversation_id=input.conversation_id,
        case_id=input.case_id,
        agent_family="publish",
        kind="agent_search",
        message_id=input.message_id,
        title_chars=len(title or ""),
        content_md_chars=len(content_md or ""),
        describe_query_chars=len(input.describe_query or ""),
        confidence=getattr(input.agg_output, "confidence", None),
    ) as _pub_span:
        row = create_workspace_item(
            deps.supabase,
            input.user_id,
            kind="agent_search",
            created_by="agent",
            title=title,
            conversation_id=input.conversation_id,
            case_id=input.case_id,
            message_id=input.message_id,
            agent_family="deep_search",
            content_md=content_md,
            metadata=metadata,
            describe_query=input.describe_query,
        )

        # Tolerate either the new or legacy column name on the returned row so
        # tests that stub create_workspace_item with the old shape keep working.
        item_id = row.get("item_id") or row.get("artifact_id") or ""
        if not item_id:
            _pub_span.set(outcome="no_item_id")
            raise RuntimeError("agent_search: publish returned no item_id")

        _pub_span.set(item_id=item_id, outcome="ok")

        # Migration 049: persist the per-WI ref state. Best-effort -- a refs
        # write hiccup must not crash the user-visible publish. ``input.ura``
        # carries the URA results we need to recover ``service_ref`` for
        # compliance refs (the ``Reference.ref_id`` only carries a hash).
        try:
            ura_results: list = []
            if input.ura is not None:
                ura_results = list(input.ura.high_results or []) + list(
                    input.ura.medium_results or []
                )
            validation = getattr(input.agg_output, "validation", None)
            cited_numbers = (
                list(validation.cited_numbers) if validation is not None else []
            )
            persist_item_references(
                deps.supabase,
                wi_id=item_id,
                references=list(input.agg_output.references or []),
                ura_results=ura_results or None,
                cited_numbers=cited_numbers,
                ref_to_sub_queries=dict(
                    getattr(input.agg_output, "ref_to_sub_queries", {}) or {}
                ),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "workspace_item_references persist failed: %s", exc, exc_info=True,
            )

        # The user's file sections the answer cites (aggregator_file_refs.md
        # §4.5) — written from the stored real rows, beside the library refs.
        # Best-effort like them: a hiccup here never fails the publish (the
        # chips are simply not drawn). No file ref → no request at all.
        file_refs = list(getattr(input.agg_output, "file_refs", None) or [])
        if file_refs:
            try:
                from backend.app.services.file_refs_service import persist_item_file_refs

                written = persist_item_file_refs(
                    deps.supabase,
                    wi_id=item_id,
                    user_id=input.user_id,
                    file_refs=file_refs,
                )
                _pub_span.set(file_refs=written)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "workspace_item_file_refs persist failed: %s", exc, exc_info=True,
                )

        # Forensic persistence is best-effort -- failure here is logged but never
        # crashes the publish. Done AFTER the main insert so the user-visible
        # item is durable even if the backing tables hiccup.
        await _persist_forensics(input, deps, item_id, logger)

        # The search assessor (shadow, flag-gated) — a background task: the
        # report is stored, nothing here waits for it.
        _schedule_assessment(input, deps, item_id, content_encoded, _build_title(input))

        # References are NOT streamed to chat. The full structured reference list
        # lives on the artifact as ``metadata.references`` (see _build_metadata);
        # the workspace ReferencePanel renders it from that JSON. The chat stream
        # only needs to know a workspace item was created.
        sse_events: list[dict] = [
            {
                "type": "workspace_item_created",
                "item_id": item_id,
                "kind": "agent_search",
                "title": row.get("title", title),
                "subtype": "legal_synthesis",
                "created_by": "agent",
            },
        ]

        return SearchPublishOutput(item_id=item_id, sse_events=sse_events)
