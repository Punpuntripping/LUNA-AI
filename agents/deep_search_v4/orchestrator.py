"""End-to-end URA pipeline runner (Loop V2).

Pipeline:
    reg_search phase   ┐  (regulations + appendixes + circulars + services,
                       │   unified ``search_topics`` corpus)
                       ├── asyncio.gather → list[shared.RerankerQueryResult] x 2
    case_search phase  ┘                                 │
                                                          ▼
                                            build_ura_from_phases()
                                                          │
                                                          ▼
                                              UnifiedRetrievalArtifact (2.0)
                                                          │
                                                          ▼
                                            AggregatorInput.from_ura(...)
                                                          │
                                                          ▼
                                            handle_aggregator_turn(...)
                                                          │
                                                          ▼
                                                   AggregatorOutput

Wave D replaced the old two-stage ``PartialURA -> URA`` plumbing with peer
executors running in parallel and a single-pass merger. The reg_compliance
executor spans the statutory ground AND the procedural/services ground (the
unified ``search_topics`` corpus). Phase failures are isolated: an individual
executor throwing does not kill the loop -- its phase is logged and returns an
empty ``list[RerankerQueryResult]``.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time as _time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from supabase import Client as SupabaseClient

from agents.deep_search_v4.aggregator.deps import build_aggregator_deps
from agents.deep_search_v4.aggregator.models import AggregatorInput, AggregatorOutput, PriorReport
from agents.deep_search_v4.aggregator.runner import handle_aggregator_turn
from agents.deep_search_v4.case_search.loop import run_case_search
from agents.deep_search_v4.case_search.models import CaseSearchDeps
from agents.deep_search_v4.reg_compliance_search.logger import (
    create_run_dir,
    make_log_id,
    save_run_json,
    save_run_overview_md,
)
from agents.deep_search_v4.reg_compliance_search.loop import ExpanderNode, reg_compliance_graph
from agents.deep_search_v4.reg_compliance_search.models import (
    LoopState as RegComplianceLoopState,
    RegComplianceSearchDeps,
    RegSearchResult,
)
from agents.deep_search_v4.shared import DEFAULT_SEARCH_CONCURRENCY
from agents.deep_search_v4.shared.case_documents import (
    FileRefDoc,
    build_case_document_blocks,
    build_case_document_blocks_segmented,
    forwardable_documents,
    parse_wi_aliases,
)
from agents.utils.aggregator_file_ref_flags import file_refs_enabled
from agents.utils.attachment_delivery import delivery_enabled
from agents.deep_search_v4.shared.context import ContextBlock
from agents.deep_search_v4.shared.models import RerankerQueryResult
from agents.deep_search_v4.ura.case_adapter import case_to_rqr
from agents.deep_search_v4.ura.enrich import enrich_ura
from agents.deep_search_v4.ura.merger import build_ura_from_phases
from agents.deep_search_v4.ura.pinned import pin_article_40
from agents.deep_search_v4.ura.reg_adapter import reg_compliance_to_rqr
from agents.deep_search_v4.ura.schema import UnifiedRetrievalArtifact
from agents.deep_search_v4.planner import PlannerDeps, RetrievalConfig
from agents.deep_search_v4.sector_picker import run_sector_picker
from agents.deep_search_v4.sector_picker.file_context import load_file_threads
from agents.utils.agent_models import usage_by_model
from agents.utils.conversation_memory import CONVERSATION_MEMORY_LABEL
from agents.utils.prior_coverage import PRIOR_COVERAGE_LABEL, render_prior_coverage
from agents.utils.tracking import track_stage
from shared.config import get_settings
from shared.observability import get_logfire

logger = logging.getLogger(__name__)
_logfire = get_logfire()


DetailLevel = Literal["low", "medium", "high"]


@dataclass
class FullLoopDeps:
    """Dependencies for :func:`run_full_loop`.

    Supabase + embedding_fn are shared across the reg + case phases. The reg
    executor spans regulations, appendixes, circulars and services (unified
    ``search_topics`` corpus). The aggregator gets its own deps constructed
    internally via :func:`build_aggregator_deps`, threaded with ``detail_level``.

    Callers that want to persist the retrieval artifact / reranker_runs can
    read back ``_ura``, ``_reg_rqrs``, ``_case_rqrs`` after ``run_full_loop``
    returns. ``_per_executor_stats`` carries per-phase timing + token totals
    (populated by the phase wrappers).
    """

    supabase: SupabaseClient
    embedding_fn: Callable[[str], Awaitable[list[float]]]
    model_override: str | None = None
    jina_api_key: str = ""
    http_client: httpx.AsyncClient | None = None
    use_reranker: bool = False
    expander_prompt_key: str = "prompt_1"
    case_expander_prompt_key: str = "prompt_4"   # sectioned default (case_expander_prompt_4.md; rollback = "prompt_3")
    concurrency: int = DEFAULT_SEARCH_CONCURRENCY
    unfold_mode: str = "precise"
    include_reg_compliance: bool = True
    include_cases: bool = True
    detail_level: DetailLevel = "medium"
    # DEPRECATED — the planner redesign moved planning out of run_full_loop into
    # the planner-owned loop (``run_retrieval`` + ``handle_planner_turn``). These
    # two fields are inert: run_full_loop no longer runs a planner. Kept only so
    # existing CLI / monitor constructors don't break.
    enable_planner: bool = False
    planner_model: str | None = None
    # Planner-driven runtime knobs. ``run_retrieval`` populates these from the
    # mode-derived ``RetrievalConfig``.
    # Per-executor result budget ("reg" / "cases"). When set, the case loop
    # derives reranker_max_keep dynamically from it; when None the fixed
    # ``*_max_keep`` caps apply. reg_compliance ignores it and keeps a flat
    # ``reg_max_keep`` by query count. See MODE_PROFILES.md §1.
    result_budget: dict[str, int] | None = None
    sectors_override: list[str] | None = None
    # Sector AND-filter as an in-flight future, resolved by the sector_picker
    # agent running in parallel with the executors. When set, the executors'
    # filter steps ``await`` this future at the join point (post-RPC, before the
    # reranker). When ``None``, executors fall back to the static
    # ``sectors_override`` above. The future itself may resolve to
    # ``None`` (picker timed out / errored / emitted an out-of-bound list) —
    # the loops treat that as "no filter". Populated by ``run_retrieval``;
    # left ``None`` by CLI / monitor paths that construct ``FullLoopDeps``
    # directly without the planner-driven picker.
    sectors_future: "asyncio.Future[list[str] | None] | None" = None
    # Editorial query cap — the operator's ``cap`` off the Blog-Post API,
    # carried here by ``build_retrieval_config`` (expander_query_cap.md §6).
    # Copied verbatim onto BOTH executors: the same ceiling is appended to every
    # expander user message in this run and is what each loop clamps to.
    # ``None`` — every in-app turn and every CLI / monitor path that builds
    # FullLoopDeps by hand — renders no block and installs no clamp.
    expander_query_cap: int | None = None
    case_score_threshold: float | None = None
    # Phase 6 clarification hook — superseded by the deferred-tool path in
    # cut-2 (Task 13.7).  ask_user is now a @agent.tool_plain on the planner
    # that raises CallDeferred; the orchestrator receives a DeferredToolRequests
    # output and handles the resume cycle directly.  The callable field has been
    # removed; callers that previously set ask_user= should be updated.
    # Per-run flat keep cap for each domain's reranker. One cap over all kept
    # results; within the cap, high-relevance results are ordered ahead of
    # medium, ties broken by score (descending), before truncation.
    # Lowered by query count: ``reg_compliance_search.loop.keep_for_query_count``.
    reg_max_keep: int = 10
    # Cases: 7 total per sub-query (high + medium together, NOT per tier).
    # Clamped by ``case_search.loop.MAX_KEEP_PER_SUBQUERY`` — see that constant.
    case_max_keep: int = 7
    # Optional logger injected by the monitor harness so the aggregator's
    # exact prompt + raw LLM output + thinking + validation all land on disk
    # alongside the per-phase logs. Production callers leave this None.
    aggregator_logger: Any | None = None
    # Planner-curated context bundle (§3.6 / §4 / §5.1 / §5.3). The same
    # filtered list flows to every executor's ``LoopState.context_blocks`` AND
    # to ``AggregatorInput.context_blocks``. ``run_retrieval`` populates this
    # from ``decision.context_labels``; ``run_full_loop`` reads it. Default
    # empty preserves pre-redesign behavior. NEVER threaded into any reranker.
    context_blocks: list[ContextBlock] = field(default_factory=list)
    # Case documents (case_documents_forwarding.md §3.2) — one ``case_document``
    # block per uploaded case paper attached to this turn, one list per
    # recipient: ``"case"`` / ``"reg"`` (every document's summary, plus the full
    # text of those the planner named for that expander) and ``"aggregator"``
    # (every document in full). Kept apart from ``context_blocks`` because the
    # three lists differ; ``_with_case_documents`` splices each into its
    # recipient's copy right after ``case_brief``. ``run_retrieval`` populates
    # it; empty (the default, and every turn without an uploaded case paper)
    # leaves every expander / aggregator message byte-identical. NEVER reaches
    # the sector_picker or a reranker.
    case_document_blocks: dict[str, list[ContextBlock]] = field(default_factory=dict)
    # The aggregator's file refs (aggregator_file_refs.md §4.1 / §4.2): the
    # documents its case_document list numbered (WI number → item, the sections
    # it was shown). Empty (the default, the flag off, «بحث موسّع», or no document
    # shown with text) leaves the aggregator's input, prompt and output as before.
    case_document_file_refs: list[FileRefDoc] = field(default_factory=list)
    # «البحث التكميلي» (supplementary_search.md §3 steps 4–7): the turn's
    # ``CompletionBundle`` when the planner named earlier reports and the bundle
    # was built; ``None`` on every ordinary search (flag off, no report named, a
    # failed build), which leaves every call site as it was. Read at the call
    # sites only — each expander's own ``<completion>`` body, the carried sources
    # after the Article 40 pin, the aggregator's ``<prior_reports>`` — so it never
    # reaches the sector_picker or a reranker.
    completion: Any = None
    _events: list[dict] = field(default_factory=list)
    # Telemetry stash — the planner's RetrievalConfig / decision, when run via
    # run_retrieval. Typed Any to keep this module decoupled from the schema.
    _plan: Any = None
    # Telemetry stash — the ``case_docs.*`` attributes ``run_retrieval`` computed
    # while building ``case_document_blocks``; stamped on the
    # ``deep_search.aggregator`` span. Empty when the turn forwards no document.
    _case_docs_telemetry: dict[str, Any] = field(default_factory=dict)
    _ura: UnifiedRetrievalArtifact | None = None
    _reg_rqrs: list[RerankerQueryResult] = field(default_factory=list)
    _case_rqrs: list[RerankerQueryResult] = field(default_factory=list)
    _per_executor_stats: dict[str, dict] = field(default_factory=dict)
    # Log dirs created by each phase -- monitor reads these to copy raw
    # expander / search / reranker dumps into the monitor session folder.
    _reg_log_dir: str | None = None
    _case_log_dir: str | None = None
    # AggregatorInput as actually handed to handle_aggregator_turn (post-merge,
    # post-from_ura). Useful for the monitor to render exactly what the LLM saw.
    _aggregator_input: Any | None = None
    # «البحث التكميلي»: the carried ref_ids that actually entered the URA (a
    # source the fresh search found again is not among them). Empty otherwise.
    _carried_ref_ids: list[str] = field(default_factory=list)
    # Conversation identity — populated by ``run_retrieval`` from PlannerDeps so
    # every span emitted inside ``run_full_loop`` (per-phase, aggregator) can be
    # filtered by conversation_id in Logfire without a trace_id pivot. Defaults
    # to empty for CLI / smoke-test paths that have no real conversation.
    # NOTE: only conversation_id is propagated here (user_id is intentionally
    # NOT carried). The monitor / forensic agent recovers user_id via Supabase
    # join when needed; keeping user_id off ~10× more span surfaces is a
    # belt-and-suspenders PII reduction. router.classify + dispatch.specialist
    # still carry user_id from before — those are the canonical user-tagged spans.
    conversation_id: str = ""
    # Live SSE progress sink — copied from ``PlannerDeps.emit_sse`` by
    # ``run_retrieval``. Fired DIRECTLY (never via ``_events``) at four
    # boundaries only: the end of each executor phase and just before the
    # aggregator turn. ``None`` for CLI / monitor / smoke-test callers that
    # build FullLoopDeps by hand → every emit site is a guarded no-op.
    emit_sse: Callable[[dict], None] | None = None

    def __post_init__(self) -> None:
        # ``DetailLevel`` is a dataclass type hint, not a runtime constraint.
        # Defend against CLIs / tests / future callers that skip the preferences
        # service allow-list. Production path (``get_detail_level`` +
        # ``build_aggregator_deps``) already double-validates; this is the third
        # layer so the value that ends up in prompts is always one of three.
        if self.detail_level not in ("low", "medium", "high"):
            logger.warning(
                "FullLoopDeps.detail_level=%r invalid; falling back to 'medium'",
                self.detail_level,
            )
            self.detail_level = "medium"


# ---------------------------------------------------------------------------
# Live progress (SSE `agent_progress`) — phase-boundary events only
# ---------------------------------------------------------------------------

# Arabic labels for the three executor phases. Static labels + numbers ONLY —
# progress text is relayed to the client WITHOUT passing through the وضع السرية
# StreamDecoder (only `token` events are decoded), so it must never carry
# LLM-derived content (sector names, titles, …) that could leak a fake identifier.
_PHASE_TEXT_AR = {
    "reg_compliance": "اكتمل البحث في الأنظمة والتعاميم والخدمات",
    "case": "اكتمل البحث في الأحكام القضائية",
}

# Appended to the reg phase line only while official principles are retrieved
# (OFFICIAL_PRINCIPLES_ENABLED) — a status line must not claim a search that
# did not run.
_PRINCIPLES_PHASE_SUFFIX_AR = "والمبادئ القضائية"


def _principles_enabled() -> bool:
    """``OFFICIAL_PRINCIPLES_ENABLED`` — False on any settings failure."""
    try:
        return bool(getattr(get_settings(), "OFFICIAL_PRINCIPLES_ENABLED", False))
    except Exception:  # pragma: no cover - config must never break a search
        return False


def _reg_phase_text() -> str:
    """The reg phase's completion line, naming principles when they are searched."""
    text = _PHASE_TEXT_AR["reg_compliance"]
    if _principles_enabled():
        return f"{text} {_PRINCIPLES_PHASE_SUFFIX_AR}"
    return text


def _count_sources(rqrs: list[RerankerQueryResult]) -> int:
    """Total kept results across a phase's per-sub-query reranker outputs."""
    total = 0
    for rqr in rqrs or []:
        try:
            total += len(rqr.results or [])
        except Exception:  # pragma: no cover - defensive
            continue
    return total


def _emit_progress(deps: FullLoopDeps, stage: str, text: str = "", **data: Any) -> None:
    """Fire ONE ``agent_progress`` event on ``deps.emit_sse`` — guarded, best-effort.

    Called DIRECTLY and never appended to ``deps._events``: that list is
    batch-flushed by the orchestrator right before the answer tokens, so an event
    living on both surfaces would be delivered twice. Never raises — a broken
    progress sink must not perturb retrieval.

    The ~50 free-text ``status`` emits inside the executor loops (loop.py /
    search.py) deliberately stay on ``_events`` (batched) — this is the
    phase-boundary feed only.
    """
    sink = getattr(deps, "emit_sse", None)
    if sink is None:
        return
    try:
        sink({
            "type": "agent_progress",
            "stage": stage,
            "text": text,
            "data": {k: v for k, v in data.items() if v is not None},
        })
    except Exception:
        logger.debug("emit_progress failed (stage=%s)", stage, exc_info=True)


# ---------------------------------------------------------------------------
# Per-call cost ledger (llm_calls) — per-stage emission
# ---------------------------------------------------------------------------

# inner_usage `agent` role → ledger stage label. Rerankers collapse to one
# "reranker" row per executor (all rounds summed); anything unmapped keeps its
# own role so cost is never silently dropped.
_STAGE_LABELS = {"expander": "expansion", "reranker": "reranker"}


def _emit_executor_ledger(executor_short: str, inner_usage: list[dict]) -> None:
    """Emit per-stage ``llm_calls`` rows for one executor.

    Splits ``inner_usage`` by sub-agent role → ``deep_search.expansion.{exec}``
    and ``deep_search.reranker.{exec}`` (reranker rounds summed), each priced per
    model. Runs inside the dispatch's capture scope; a no-op outside it. Never
    raises — telemetry must not perturb retrieval.
    """
    try:
        from agents.utils.usage_sink import record_call
        buckets: dict[str, list[dict]] = {}
        for u in inner_usage or []:
            role = str(u.get("agent") or "")
            stage = _STAGE_LABELS.get(role, role or "unknown")
            buckets.setdefault(stage, []).append(u)
        for stage, entries in buckets.items():
            for model, toks in usage_by_model(entries).items():
                ti, to = int(toks.get("input", 0) or 0), int(toks.get("output", 0) or 0)
                if not ti and not to:
                    continue
                record_call(
                    agent=f"deep_search.{stage}.{executor_short}",
                    model=model,
                    agent_family="deep_search",
                    tokens_in=ti,
                    tokens_out=to,
                    tokens_reasoning=int(toks.get("reasoning", 0) or 0),
                    tokens_cached=int(toks.get("cached", 0) or 0),
                )
    except Exception:
        logger.debug("executor ledger emit failed for %s", executor_short, exc_info=True)


def _emit_search_fee(executor_short: str, queries_used: list[str]) -> None:
    """Bill the flat per-search fee for every sub-query this executor ran
    (all rounds, incl. the focus-instruction fallback). Never raises."""
    try:
        from agents.utils.usage_sink import record_search_fee
        record_search_fee(
            agent=f"deep_search.search_fee.{executor_short}",
            agent_family="deep_search",
            count=len(queries_used or []),
        )
    except Exception:
        logger.debug("search fee emit failed for %s", executor_short, exc_info=True)


# ---------------------------------------------------------------------------
# Case documents — per-recipient splice
# ---------------------------------------------------------------------------


def _with_case_documents(
    blocks: list[ContextBlock] | None,
    extra: list[ContextBlock] | None,
) -> list[ContextBlock]:
    """``blocks`` with the recipient's ``case_document`` blocks spliced in.

    Inserted right after ``case_brief`` — or at the front when there is none —
    so the reader meets the facts of the matter, then the statute text, then the
    planner's gloss, then the lessons. Always returns a fresh list; with no
    ``extra`` it is a plain copy of ``blocks``, so a turn without an uploaded
    case paper renders exactly what it rendered before.
    """
    base = list(blocks or [])
    if not extra:
        return base
    at = next((i + 1 for i, b in enumerate(base) if b.label == "case_brief"), 0)
    return base[:at] + list(extra) + base[at:]


def _case_documents_for(deps: FullLoopDeps, recipient: str) -> list[ContextBlock]:
    """The ``case_document`` blocks built for one recipient (may be empty)."""
    return list((deps.case_document_blocks or {}).get(recipient) or [])


# ---------------------------------------------------------------------------
# «البحث التكميلي» — the completion bundle at the call sites
# ---------------------------------------------------------------------------


def _completion_kw(deps: FullLoopDeps, side: str) -> dict[str, Any]:
    """``{"completion_md": body}`` for one expander (``"reg"`` / ``"case"``) on a
    completion turn, else ``{}``, so an ordinary search calls its executor exactly
    as before. Each side gets its own body: the same ``<focus>``, then only the
    earlier sub-queries of its own side (already escaped by the bundle)."""
    bundle = deps.completion
    if bundle is None:
        return {}
    body = getattr(bundle, f"expander_body_{side}_md", None)
    return {"completion_md": body} if body else {}


def _completes_reports(bundle: Any) -> bool:
    """The aggregator reads earlier reports this turn — what turns on its
    completion rules and the reminder-rule header of ``prior_coverage``."""
    return bool(getattr(bundle, "prior_reports", None))


def _apply_completion(agg_input: AggregatorInput, bundle: Any) -> None:
    """The reports this turn completes and the points it starts from, onto the
    aggregator's input.

    Passed raw: ``build_aggregator_user_message`` escapes both, and the bundle
    leaves them unescaped for that reason. A malformed report costs the
    aggregator its ``<prior_reports>`` (it then writes as on an ordinary search),
    never the turn.
    """
    try:
        reports = [PriorReport(**d) for d in bundle.prior_reports or []]
    except Exception:  # noqa: BLE001 - a completion is never worth the turn
        logger.warning("run_full_loop: prior reports not passed to the aggregator", exc_info=True)
        return
    if reports:
        agg_input.prior_reports = reports
        agg_input.completion_focus_md = bundle.focus_md


# ---------------------------------------------------------------------------
# Phase wrappers
# ---------------------------------------------------------------------------


async def _run_reg_compliance_phase(
    query: str,
    query_id: int,
    deps: FullLoopDeps,
) -> tuple[list[RerankerQueryResult], str, list[str]]:
    """Run the reg_search graph through the reranker and return shared RQRs.

    Returns ``(rqrs, log_id, sectors)``:
        - ``rqrs`` -- shared RerankerQueryResult list (typed to
          ``RegURAResult`` via the reg adapter). Empty on failure.
        - ``log_id`` -- always populated so downstream URA / aggregator
          share the same trace id.
        - ``sectors`` -- expander-picked legal sectors (passed on to
          ``build_ura_from_phases`` as ``sector_filter``).

    Mirrors the old ``_run_reg_search_phase`` behavior for the best-effort
    ``run.md`` / ``run.json`` log writes so the reg_search log directory
    stays consistent.
    """
    if not deps.include_reg_compliance:
        # Mirror the disabled-phase contract used by the case phase below.
        # We still record a zeroed ``_per_executor_stats`` entry so monitor
        # logs see the phase as "ran with 0 work" rather than missing entirely.
        deps._per_executor_stats["reg_search"] = {
            "duration_ms": 0,
            "total_tokens_in": 0,
            "total_tokens_out": 0,
        }
        _logfire.info(
            "deep_search.phase.reg_compliance.skipped",
            query_id=query_id,
            conversation_id=deps.conversation_id or None,
        )
        return ([], "", [])

    log_id = (
        make_log_id(query_id)
        if query_id
        else datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    )
    create_run_dir(log_id)
    with track_stage(
        "deep_search.phase.reg_compliance",
        conversation_id=deps.conversation_id or None,
        agent_family="deep_search",
        query_id=query_id,
        log_id=log_id,
        expander_prompt_key=deps.expander_prompt_key,
        unfold_mode=deps.unfold_mode,
        concurrency=deps.concurrency,
        reg_max_keep=deps.reg_max_keep,
        # ``0`` reads as "not pinned" — there is no cap of 0 (the wire floors
        # it at 2), so 0 is the only honest absent value for an int attribute.
        expander_query_cap=deps.expander_query_cap or 0,
    ) as _phase_span:
        reg_deps = RegComplianceSearchDeps(
            supabase=deps.supabase,
            embedding_fn=deps.embedding_fn,
            _query_id=query_id,
            # Thread the live progress sink so the per-sub-query topic line
            # streams as it happens instead of arriving in the terminal batch.
            emit_sse=deps.emit_sse,
        )
        reg_deps._log_id = log_id

        state = RegComplianceLoopState(
            focus_instruction=query,
            user_context="",
            expander_prompt_key=deps.expander_prompt_key,
            model_override=deps.model_override,
            unfold_mode=deps.unfold_mode,
            concurrency=deps.concurrency,
            skip_aggregator=True,
            reranker_max_keep=deps.reg_max_keep,
            sectors_override=(
                list(deps.sectors_override) if deps.sectors_override else None
            ),
            sectors_future=deps.sectors_future,
            # The shared bundle + this expander's case documents (summaries,
            # full text only for the planner's ``reg_full_text_wis``).
            context_blocks=_with_case_documents(
                deps.context_blocks, _case_documents_for(deps, "reg")
            ),
            # Editorial query cap — the same ceiling the case phase gets.
            expander_query_cap=deps.expander_query_cap,
            # «البحث التكميلي»: this expander's <completion> body, read on every
            # round. Nothing on an ordinary search.
            **_completion_kw(deps, "reg"),
        )

        t0 = _time.perf_counter()
        error_msg: str | None = None
        try:
            await reg_compliance_graph.run(ExpanderNode(), state=state, deps=reg_deps)
        except Exception as exc:
            logger.error("reg_search phase failed: %s", exc, exc_info=True)
            error_msg = str(exc)

        duration = _time.perf_counter() - t0
        deps._events.extend(reg_deps._events + state.sse_events)

        reranker_results = list(state.reranker_results)
        logger.info(
            "_run_reg_compliance_phase: log_id=%s, %d reranker sub-queries, duration=%.2fs",
            log_id, len(reranker_results), duration,
        )

        total_in = sum(int(u.get("input_tokens", 0) or 0) for u in state.inner_usage)
        total_out = sum(int(u.get("output_tokens", 0) or 0) for u in state.inner_usage)
        total_cached = sum(int(u.get("cached_tokens", 0) or 0) for u in state.inner_usage)
        deps._per_executor_stats["reg_search"] = {
            "duration_ms": int(duration * 1000),
            "total_tokens_in": total_in,
            "total_tokens_out": total_out,
            # Prompt-cache-read subset of total_tokens_in (per-query visibility).
            "total_tokens_cached": total_cached,
            # Per-model token split — kept for the monitor / per_phase_stats.
            "per_model": usage_by_model(state.inner_usage),
        }
        _emit_executor_ledger("reg_compliance", state.inner_usage)
        _emit_search_fee("reg_compliance", state.all_queries_used)

        placeholder = RegSearchResult(
            quality="pending",
            summary_md=(
                "URA pipeline: reg_search phase completed; aggregator runs downstream."
            ),
            citations=[],
            domain="regulations",
            queries_used=list(state.all_queries_used),
            rounds_used=state.round_count,
            expander_prompt_key=deps.expander_prompt_key,
            aggregator_prompt_key="prompt_1",
        )
        try:
            save_run_overview_md(
                log_id=log_id,
                focus_instruction=query,
                user_context="",
                expander_prompt_key=deps.expander_prompt_key,
                aggregator_prompt_key="prompt_1",
                duration_s=duration,
                result=placeholder,
                round_summaries=[],
            )
            save_run_json(
                log_id=log_id,
                focus_instruction=query,
                user_context="",
                expander_prompt_key=deps.expander_prompt_key,
                aggregator_prompt_key="prompt_1",
                duration_s=duration,
                result=placeholder,
                events=list(reg_deps._events),
                round_summaries=[],
                search_results_log=list(state.search_results_log),
                inner_usage=list(state.inner_usage),
                error=error_msg,
                query_id=query_id,
                models={},
                thinking_effort=None,
                step_timings=dict(state.step_timings),
            )
        except Exception as exc:
            logger.debug("reg_search phase: log write failed: %s", exc)

        # Reg expander no longer picks sectors (planner is the sole source).
        # The phase still returns this slot for backward compat — always empty.
        sectors: list[str] = []

        # Hand the per-phase log dir back to the monitor (best-effort path -- the
        # writer above stamps `reg_search/reports/query_{id}/{log_id}/`).
        try:
            from agents.deep_search_v4.reg_compliance_search.logger import LOGS_DIR as _REG_LOGS
            deps._reg_log_dir = str(_REG_LOGS / log_id)
        except Exception:
            pass

        _phase_span.set(
            duration_ms=int(duration * 1000),
            total_tokens_in=total_in,
            total_tokens_out=total_out,
            rqr_count=len(reranker_results),
            sectors=sectors,
            rounds_used=state.round_count,
        )
        # Retrieval health (incident 2026-08-22). Before this, the phase span
        # reported outcome="ok" with rqr_count=10 while all ten search_topics
        # RPCs were dying on httpx.ReadTimeout — every failure had been
        # laundered into an empty result set, so nothing distinguished "the
        # corpus is silent" from "the database never answered". `max_score` is
        # the only mechanical relevance signal that survives an empty rerank:
        # 0.0 with failed_queries=0 is a genuine miss, a high value with zero
        # results kept means strong candidates were retrieved and then dropped.
        try:
            _failed = [sr for sr in state.all_search_results if getattr(sr, "error", None)]
            _phase_span.set(
                failed_queries=len(_failed),
                total_queries=len(state.all_search_results),
                max_score=round(
                    max((getattr(sr, "max_score", 0.0) for sr in state.all_search_results),
                        default=0.0),
                    4,
                ),
                gate_wait_ms=round(
                    max((getattr(sr, "gate_wait_ms", 0.0) for sr in state.all_search_results),
                        default=0.0),
                    1,
                ),
            )
            if _failed:
                # set_outcome is absent on the LUNA_TRACK_DISABLE no-op handle
                # (agents/utils/tracking.py) — guarded like loop.py::_stamp_span.
                try:
                    _phase_span.set_outcome("degraded")
                except Exception:  # noqa: BLE001 - telemetry is best-effort
                    pass
                _phase_span.set(
                    failed_errors=sorted({sr.error for sr in _failed if sr.error}),
                )
        except Exception as exc:  # noqa: BLE001 - telemetry must never break retrieval
            logger.debug("reg_search phase: retrieval telemetry failed: %s", exc)
        if error_msg:
            _phase_span.set(error=error_msg)

        if error_msg and not reranker_results:
            # Graph crashed before producing anything; surface an empty phase so
            # the orchestrator can still assemble the URA from the other two.
            _emit_progress(
                deps, "searching", _reg_phase_text(),
                phase="reg_compliance", sources=0, queries=0,
            )
            return ([], log_id, sectors)

        reg_rqrs = reg_compliance_to_rqr(reranker_results)
        _emit_progress(
            deps, "searching", _reg_phase_text(),
            phase="reg_compliance",
            sources=_count_sources(reg_rqrs),
            queries=len(reg_rqrs),
        )
        return (reg_rqrs, log_id, sectors)


async def _run_case_phase(
    query: str,
    query_id: int,
    deps: FullLoopDeps,
) -> list[RerankerQueryResult]:
    """Run the case_search pipeline and return shared RQRs.

    Returns ``[]`` when disabled via ``deps.include_cases`` or on phase
    failure.
    """
    if not deps.include_cases:
        deps._per_executor_stats["case_search"] = {
            "duration_ms": 0,
            "total_tokens_in": 0,
            "total_tokens_out": 0,
        }
        _logfire.info(
            "deep_search.phase.case.skipped",
            query_id=query_id,
            conversation_id=deps.conversation_id or None,
        )
        return []

    case_budget: int | None = None
    if deps.result_budget:
        case_budget = deps.result_budget.get("cases")

    case_deps = CaseSearchDeps(
        supabase=deps.supabase,
        embedding_fn=deps.embedding_fn,
        _query_id=query_id,
        reranker_max_keep=deps.case_max_keep,
        result_budget=case_budget,
        # Thread the live progress sink so each per-sub-query topic line streams
        # as it happens instead of arriving in the terminal batch.
        emit_sse=deps.emit_sse,
    )
    # Best-effort: thread case score threshold when the deps object exposes it.
    if deps.case_score_threshold is not None:
        try:
            case_deps.score_threshold = deps.case_score_threshold  # type: ignore[attr-defined]
        except Exception:
            pass

    t0 = _time.perf_counter()
    try:
        result = await run_case_search(
            focus_instruction=query,
            user_context="",
            deps=case_deps,
            expander_prompt_key=deps.case_expander_prompt_key,
            model_override=deps.model_override,
            concurrency=deps.concurrency,
            # Wave 5 (plan §9 / decision D3): the case executor no longer
            # consumes the sector_picker. `sectors_future` is gone from
            # run_case_search entirely — case retrieval runs unfiltered because
            # the 9,860 cases with an empty `legal_domains` are exactly the
            # batch the retarget was built to recover, and `legal_domains &&
            # p_sectors` drops every one of them. `sectors_override` survives
            # as a CLI-only hatch. The picker still runs for reg_search — do
            # not re-thread it here.
            sectors_override=deps.sectors_override,
            score_threshold=deps.case_score_threshold,
            # The shared bundle + this expander's case documents (summaries,
            # full text only for the planner's ``case_full_text_wis``).
            context_blocks=_with_case_documents(
                deps.context_blocks, _case_documents_for(deps, "case")
            ) or None,
            # Editorial query cap — the same ceiling the reg phase gets.
            # Under واقعة معينة (reg_compliance_led + support) both executors run
            # and both are asked for the same cap; that is the point of D7.
            # ⚠ Not "the cap split between them" — a job's width is a property
            # of the question, not of the executor.
            expander_query_cap=deps.expander_query_cap,
            # «البحث التكميلي»: this expander's <completion> body, read on every
            # expander run. Nothing on an ordinary search.
            **_completion_kw(deps, "case"),
        )
    except Exception as exc:
        logger.error("case_search phase failed: %s", exc, exc_info=True)
        deps._events.extend(case_deps._events)
        deps._per_executor_stats["case_search"] = {
            "duration_ms": int((_time.perf_counter() - t0) * 1000),
            "total_tokens_in": 0,
            "total_tokens_out": 0,
        }
        _emit_progress(
            deps, "searching", _PHASE_TEXT_AR["case"],
            phase="case", sources=0, queries=0,
        )
        return []

    deps._events.extend(case_deps._events)
    # `run_case_search` mirrors `state.inner_usage` onto the result before
    # returning, so we can total tokens here the same way the reg phase does.
    total_in = sum(int(u.get("input_tokens", 0) or 0) for u in result.inner_usage)
    total_out = sum(int(u.get("output_tokens", 0) or 0) for u in result.inner_usage)
    total_cached = sum(int(u.get("cached_tokens", 0) or 0) for u in result.inner_usage)
    deps._per_executor_stats["case_search"] = {
        "duration_ms": int((_time.perf_counter() - t0) * 1000),
        "total_tokens_in": total_in,
        "total_tokens_out": total_out,
        "total_tokens_cached": total_cached,
        "per_model": usage_by_model(result.inner_usage),
    }
    _emit_executor_ledger("case", result.inner_usage)
    _emit_search_fee("case", result.queries_used)
    try:
        from agents.deep_search_v4.case_search.logger import LOGS_DIR as _CASE_LOGS
        if case_deps._log_id:
            deps._case_log_dir = str(_CASE_LOGS / case_deps._log_id)
    except Exception:
        pass
    rqrs = case_to_rqr(result)
    # Retrieval health (incident 2026-08-22). NOTE this is a bare log record,
    # not a track_stage span — unlike the reg phase, `_run_case_phase` was never
    # wrapped, so it has no `outcome` field to be wrong: during the incident the
    # case phase was SILENT rather than misreporting. `outcome` is emitted
    # explicitly below so the two phases are queryable the same way; promoting
    # this record to a real span is a separate change.
    # `retrieval` is filled by run_case_search and is empty on the legacy
    # (non-sectioned) path, which has no per-channel fan-out.
    _retrieval = getattr(result, "retrieval", None) or {}
    _failed_q = int(_retrieval.get("failed_queries", 0) or 0)
    _logfire.info(
        "deep_search.phase.case",
        query_id=query_id,
        conversation_id=deps.conversation_id or None,
        log_id=getattr(case_deps, "_log_id", None),
        duration_ms=deps._per_executor_stats["case_search"]["duration_ms"],
        total_tokens_in=total_in,
        total_tokens_out=total_out,
        rqr_count=len(rqrs),
        case_max_keep=deps.case_max_keep,
        # ``0`` reads as "not pinned". This phase has no track_stage span (see
        # the note above), so the attribute rides the log record instead — same
        # key as the reg phase's span attribute so the two stay queryable
        # together.
        expander_query_cap=deps.expander_query_cap or 0,
        outcome="degraded" if _failed_q else "ok",
        failed_queries=_failed_q,
        total_queries=int(_retrieval.get("total_queries", 0) or 0),
        max_score=_retrieval.get("max_score", 0.0),
        gate_wait_ms=_retrieval.get("gate_wait_ms", 0.0),
        # Observation only — no branching reads this yet. Feeds the decision on
        # where to trigger the thin-cases escalation (see
        # .claude/plans/deep_search_retrieval_reliability.md §C2).
        distinct_cases=_retrieval.get("distinct_cases"),
    )
    _emit_progress(
        deps, "searching", _PHASE_TEXT_AR["case"],
        phase="case",
        sources=_count_sources(rqrs),
        queries=len(rqrs),
    )
    return rqrs


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def run_full_loop(
    query: str,
    query_id: int,
    deps: FullLoopDeps,
    prompt_key: str = "prompt_1",
) -> AggregatorOutput:
    """Two-way parallel executor pipeline -> URA 2.0 -> aggregator.

    Runs ``_run_reg_compliance_phase`` (regulations + appendixes + circulars + services)
    and ``_run_case_phase`` concurrently via :func:`asyncio.gather`, merges
    their shared ``RerankerQueryResult`` streams into a single
    ``UnifiedRetrievalArtifact`` via :func:`build_ura_from_phases`, then
    invokes the aggregator with URA + ``detail_level`` threaded through.
    """
    with track_stage(
        "deep_search.run_full_loop",
        conversation_id=deps.conversation_id or None,
        agent_family="deep_search",
        query_id=query_id,
        query_length=len(query),
        detail_level=deps.detail_level,
        include_reg_compliance=deps.include_reg_compliance,
        include_cases=deps.include_cases,
        enable_planner=deps.enable_planner,
        prompt_key=prompt_key,
        concurrency=deps.concurrency,
    ) as _full_span:
        # No planner branch here. The planner redesign moved planning into the
        # planner-owned loop: the planner derives a RetrievalConfig and calls
        # ``run_retrieval``, which assembles a populated ``FullLoopDeps`` (executor
        # toggles, caps, budgets, ``prompt_key``) before invoking ``run_full_loop``.
        # ``run_full_loop`` is now a thin gather → merge → aggregator pass.

        logger.info(
            "run_full_loop[%s]: launching reg + case in parallel "
            "(include_reg_compliance=%s include_cases=%s)",
            query_id,
            deps.include_reg_compliance,
            deps.include_cases,
        )

        (reg_sqs, reg_log_id, sectors), case_sqs = await asyncio.gather(
            _run_reg_compliance_phase(query, query_id, deps),
            _run_case_phase(query, query_id, deps),
        )

        # Stash raw RQR lists on deps so the orchestrator layer can persist
        # pre-merge reranker_runs without re-invoking the phases.
        deps._reg_rqrs = list(reg_sqs or [])
        deps._case_rqrs = list(case_sqs or [])

        # Sector filter source: the sector_picker future (when wired via
        # ``run_retrieval``) or the static ``sectors_override`` (CLI / monitor
        # paths). The gather above has finished, so retrieval no longer needs
        # the picker. The executors consumed it with a bounded grace and never
        # cancel it, so it may still be running (the picker is uncapped by
        # design). Read it if already resolved; otherwise REAP it here — the
        # uncapped picker is bounded by retrieval lifetime, not a fixed timeout.
        sector_filter: list[str] = []
        sector_source = "none"
        if deps.sectors_future is not None:
            fut = deps.sectors_future
            picked = None
            if fut.cancelled():
                picked = None
            elif fut.done():
                try:
                    picked = fut.result()
                except Exception as exc:
                    logger.warning(
                        "run_full_loop[%s]: sector_picker future raised %s; "
                        "treating as no filter",
                        query_id, type(exc).__name__,
                    )
                    picked = None
            else:
                # Still pending at end of retrieval — reap so it does not orphan.
                fut.cancel()
                await asyncio.gather(fut, return_exceptions=True)
                logger.info(
                    "run_full_loop[%s]: sector_picker still pending at end of "
                    "retrieval — reaped, no filter recorded",
                    query_id,
                )
            if picked:
                sector_filter = list(picked)
                sector_source = "picker"
        elif deps.sectors_override:
            sector_filter = list(deps.sectors_override)
            sector_source = "override"
        logger.info(
            "run_full_loop[%s]: sector_filter source=%s value=%s",
            query_id, sector_source, sector_filter,
        )

        # The reg phase carries regulations, appendixes, circulars AND services
        # (unified ``search_topics`` corpus); the merger routes each kept row by
        # its own ``result.domain``.
        ura = build_ura_from_phases(
            reg_rqrs=reg_sqs,
            case_rqrs=case_sqs,
            original_query=query,
            query_id=query_id,
            log_id=reg_log_id,
            sector_filter=sector_filter,
        )
        # v3.0 two-view URA: post-merge enrichment fills the heavy fields (full
        # chunk content, cross-refs, landing urls, entity names) for the surviving
        # deduped results, and drops empty-content reg results. Best-effort.
        await enrich_ura(ura, deps.supabase)
        # Official principles (plan D6): when a 18329 principle survived, pin
        # المادة 40 من اللائحة التنفيذية لطرق الاعتراض على الأحكام at the END of
        # the medium tier so the aggregator can cite it. After enrich — the
        # principles' entity_ref is only certain once hydrated. Fail-soft.
        if _principles_enabled():
            await pin_article_40(deps.supabase, ura)
        # «البحث التكميلي» (plan §6): the sources an earlier search kept and no
        # report cited, appended at the end of their tier — after the pin, so the
        # fresh results keep the low [n]. One the fresh search found again is
        # skipped: the fresh copy wins. Never raises.
        if deps.completion is not None:
            from agents.deep_search_v4.supplementary import inject_carried

            deps._carried_ref_ids = inject_carried(ura, deps.completion.carried)
            logger.info(
                "run_full_loop[%s]: carried %d of %d source(s) into the URA",
                query_id, len(deps._carried_ref_ids), len(deps.completion.carried or []),
            )
        deps._ura = ura
        logger.info(
            "run_full_loop[%s]: URA built -- high=%d medium=%d (reg=%s cases=%s)",
            query_id,
            len(ura.high_results),
            len(ura.medium_results),
            ura.produced_by.get("reg_search"),
            ura.produced_by.get("case_search"),
        )

        agg_input = AggregatorInput.from_ura(
            ura,
            prompt_key=prompt_key,
            detail_level=deps.detail_level,
        )
        # Thread the planner-curated context bundle into the aggregator user
        # message (rendered before <references> by build_aggregator_user_message).
        # SAME filtered list the executors received -- §3.6 (run_retrieval changes)
        # -- plus the aggregator's own case documents, every one in full
        # (case_documents_forwarding.md §3.2).
        # ``AggregatorInput.context_blocks`` defaults to []; setting it after
        # ``from_ura`` avoids touching the classmethod (out of scope per Phase D).
        agg_blocks = _with_case_documents(
            deps.context_blocks, _case_documents_for(deps, "aggregator")
        )
        if agg_blocks:
            agg_input.context_blocks = agg_blocks
        # File refs (aggregator_file_refs.md §4.2 / §4.4): the numbered documents
        # go along so the runner can resolve the tags the aggregator writes; the
        # deps switch picks the prompt with the file-tag rules. Nothing numbered →
        # both stay off and the turn is byte-identical to before.
        if deps.case_document_file_refs:
            agg_input.file_ref_docs = list(deps.case_document_file_refs)
        # «البحث التكميلي» (plan §8.1): the picked reports in full + the chosen
        # points. Their presence is what turns the completion rules on in the
        # runner; an ordinary search sets nothing.
        if deps.completion is not None:
            _apply_completion(agg_input, deps.completion)
        deps._aggregator_input = agg_input
        agg_deps = build_aggregator_deps(
            detail_level=deps.detail_level,
            supabase=deps.supabase,
            logger=deps.aggregator_logger,
        )
        agg_deps.file_refs = bool(agg_input.file_ref_docs)
        # Live progress: executors are done + the URA is merged — the aggregator
        # (one long LLM call) starts now. Counts stay OUT of this event: the
        # per-phase `searching` events already carry the source tallies the bar
        # displays, and a second (deduped, smaller) number here would make the
        # count visibly shrink mid-run.
        # The aggregator WRITES the answer (synthesis_md + [n] citations) — it is
        # not a merge step. The reranking that precedes it is the `evaluating`
        # stage, emitted from the executor loops' RerankerNodes.
        _emit_progress(deps, "aggregating", "كتابة الإجابة وتوثيق المراجع")

        with track_stage(
            "deep_search.aggregator",
            conversation_id=deps.conversation_id or None,
            agent_family="deep_search",
            query_id=query_id,
            prompt_key=prompt_key,
            detail_level=deps.detail_level,
            ura_high=len(ura.high_results),
            ura_medium=len(ura.medium_results),
        ) as _agg_span:
            if deps._case_docs_telemetry:
                _agg_span.set(**deps._case_docs_telemetry)
            if deps.completion is not None:
                from agents.deep_search_v4.aggregator.prompts import COMPLETION_PROMPT_VERSION

                _agg_span.set(**{
                    # Absent when no report body reached the aggregator: the
                    # rules were not in its prompt.
                    **({"completion.prompt_version": COMPLETION_PROMPT_VERSION}
                       if agg_input.prior_reports else {}),
                    "completion.prior_reports": len(agg_input.prior_reports),
                    "completion.carried": len(deps._carried_ref_ids),
                })
            agg_output = await handle_aggregator_turn(agg_input, agg_deps)
            _agg_span.set(
                references=len(agg_output.references),
                confidence=agg_output.confidence,
                model_used=getattr(agg_output, "model_used", None),
            )
            if agg_deps.file_refs:
                from agents.deep_search_v4.aggregator.prompts import FILE_REFS_PROMPT_VERSION

                _agg_span.set(**{
                    "file_refs.prompt_version": FILE_REFS_PROMPT_VERSION,
                    "file_refs.count": len(getattr(agg_output, "file_refs", None) or []),
                })
        deps._events.extend(agg_deps._events)

        logger.info(
            "run_full_loop[%s]: done -- %d references, confidence=%s",
            query_id,
            len(agg_output.references),
            agg_output.confidence,
        )

        _full_span.set(
            references=len(agg_output.references),
            confidence=agg_output.confidence,
            ura_high=len(ura.high_results),
            ura_medium=len(ura.medium_results),
            sector_source=sector_source,
            sector_filter=sector_filter,
        )
        for _phase, _stats in (deps._per_executor_stats or {}).items():
            _full_span.set(**{
                f"phase.{_phase}.duration_ms": _stats.get("duration_ms"),
                f"phase.{_phase}.tokens_in": _stats.get("total_tokens_in"),
                f"phase.{_phase}.tokens_out": _stats.get("total_tokens_out"),
            })
        return agg_output


# ---------------------------------------------------------------------------
# Planner phase 2 — run_retrieval
# ---------------------------------------------------------------------------


def _spawn_sector_picker_task(
    *,
    query: str,
    decision: Any,
    deps: PlannerDeps,
    config: RetrievalConfig,
) -> "asyncio.Future[list[str] | None]":
    """Spawn the sector_picker as a background task, return the future to await.

    The picker runs in parallel with the executors. Each executor awaits this
    future at its sector-filter join point (post-RPC, before the reranker). The
    picker reads the assembled ``ContextBlock`` list the aggregator + expanders
    will see, so its view of the question matches what the rest of the pipeline
    gets — minus the documents' text, which only the two expanders and the
    aggregator receive (case_documents_forwarding.md D11). Of the documents the
    picker gets each one's heading + summary and the files' «الخيوط» (owner
    2026-12-07, ``sector_picker.file_context``): without them «حلّل العقد المرفق»
    reached it with no subject at all.

    Resolves to ``list[str]`` (2-7 canonical sector names) when the picker
    emits a valid filter, or ``None`` for every failure mode (timeout, error,
    null output, under-min / over-max). The loops treat ``None`` as
    "no filter" and run unfiltered.
    """
    # Re-derive the context blocks the picker should see. We can't take the
    # ``selected_blocks`` list from the caller because at picker-spawn time
    # the local variable is in a different scope — recompute here. Cheap.
    # planner_brief is passed to the picker as a dedicated param below, so it is
    # excluded from this block list to avoid a double render.
    blocks = _select_forwarded_blocks(decision, deps, include_planner_brief=False)

    planner_brief = ""
    if decision is not None:
        planner_brief = (getattr(decision, "planner_brief", "") or "").strip()

    mode = (
        config.mode
        if getattr(config, "mode", None) is not None
        else (getattr(decision, "mode", None) or "reg_compliance_led")
    )

    # The documents the expanders get, as heading + summary only — never their
    # text. Under «بحث شامل» that is every file the runner attached.
    items = getattr(deps, "attached_items", None) or []
    whole_file = _whole_file_caps(deps) is not None
    docs = _whole_file_documents(items) if whole_file else forwardable_documents(items)
    try:
        document_blocks = build_case_document_blocks(docs, []) if docs else []
    except Exception:  # noqa: BLE001 - the picker runs without them
        logger.warning("sector_picker: document summaries failed", exc_info=True)
        document_blocks = []
    # Their «الخيوط», read inside the task so no executor waits on the read.
    # «بحث شامل» skips it: each search's planner_brief carries its own threads.
    thread_item_ids = [] if whole_file else [str(d.item_id) for d in docs]
    user_id = str(getattr(deps, "user_id", "") or "")

    async def _pick() -> list[str] | None:
        threads: list[str] = []
        if thread_item_ids:
            t0 = _time.perf_counter()
            try:
                threads = await load_file_threads(
                    deps.supabase, thread_item_ids, user_id=user_id
                )
            except Exception:  # noqa: BLE001 - no threads; the picker still runs
                logger.warning("sector_picker: file threads failed", exc_info=True)
            logger.info(
                "sector_picker: %d file thread line(s) for %d document(s) in %.2fs",
                len(threads), len(thread_item_ids), _time.perf_counter() - t0,
            )
        return await run_sector_picker(
            query=query,
            mode=mode,
            planner_brief=planner_brief,
            context_blocks=blocks,
            case_documents=document_blocks,
            file_threads=threads,
            model_override=deps.model_override,
            query_id=getattr(deps, "query_id", 0) or 0,
            conversation_id=getattr(deps, "conversation_id", "") or "",
        )

    # asyncio.create_task wraps the coroutine into a Task (which is an
    # awaitable Future). Multiple awaiters share the resolved value.
    return asyncio.create_task(_pick(), name="deep_search.sector_picker")


def _build_candidate_context_blocks(
    decision: Any,
    deps: PlannerDeps,
    *,
    completion: bool = False,
) -> dict[str, ContextBlock]:
    """Build the candidate ``ContextBlock`` objects from planner decision + deps.

    Returns a dict keyed by label so the filter step in :func:`run_retrieval`
    can pick by label without scanning. A source is silently skipped when it
    would produce an empty body (e.g. ``deps.case_brief is None``,
    ``decision.planner_brief`` blank, ``deps.prior_searches`` empty).

    Five labels are emitted: ``conversation_memory``, ``case_brief``,
    ``statute_articles``, ``planner_brief``, ``prior_search_lessons``.
    Attachments are not built here:
    uploaded case papers travel as ``case_document`` blocks, built per recipient
    by ``run_retrieval`` (:func:`_build_case_document_lists`) and spliced in at
    each call site by :func:`_with_case_documents` — deliberately outside this
    builder, so the sector_picker (which also goes through
    :func:`_select_forwarded_blocks`) never receives them. Every other attached
    item stays planner-only; the planner distills what matters from it into
    ``planner_brief``. Note that ``recent_messages`` is NOT a context block — it
    reaches the decider prompt only via dynamic instructions (handled by the
    planner in Wave 2), never downstream.

    ``completion`` — a «البحث التكميلي» turn whose aggregator reads the earlier
    reports: ``prior_coverage`` gets the reminder-rule header (plan §9).
    """
    candidates: dict[str, ContextBlock] = {}

    # conversation_memory — persistence="conversation". The rendered block, as
    # it came: already encoded and escaped. ``getattr`` because the block is an
    # addition and test doubles for these deps predate it.
    memory_md = getattr(deps, "conversation_memory_md", None)
    if memory_md:
        candidates[CONVERSATION_MEMORY_LABEL] = ContextBlock(
            label=CONVERSATION_MEMORY_LABEL,
            body=memory_md,
            persistence="conversation",
        )

    # case_brief — persistence="case" (lives with the case across turns).
    if deps.case_brief:
        candidates["case_brief"] = ContextBlock(
            label="case_brief",
            body=deps.case_brief,
            persistence="case",
        )

    # planner_brief — persistence="turn" (recomputed per dispatch).
    brief = (decision.planner_brief or "").strip() if decision is not None else ""
    if brief:
        candidates["planner_brief"] = ContextBlock(
            label="planner_brief",
            body=brief,
            persistence="turn",
        )

    # statute_articles — persistence="turn". The VERBATIM text of every article
    # `fetch_article` resolved this turn, uncapped.
    #
    # This block exists so the article text stops travelling by way of the
    # planner's typing. Before it, `planner_brief` was the only channel: the
    # decider prompt asked the planner to "carry the returned article text
    # verbatim into planner_brief", and whatever it retyped — or forgot to — was
    # what the expanders and the aggregator got. That coupling already cost one
    # incident (see _CANONICAL_LABEL_ORDER's ccd1afea scar) and it is what made a
    # planner-side length cap impossible: capping what the planner reads would
    # have capped what everyone downstream reads.
    #
    # Now the two are independent. `fetch_article` caps `.text` for the planner
    # and keeps `.content` whole; the whole bodies arrive here, and the brief goes
    # back to being what it is named — the planner's own framing.
    #
    # Reads `_flushed_articles`, NOT `_fetched_articles`: `flush_statute_package`
    # snapshot-and-clears the latter during the decider phase (so a second flush
    # cannot double-write the workspace item), which runs BEFORE this builder.
    # Rendered by the same `build_statute_package_md` that writes the pinned
    # workspace item, so the block and the item can never drift apart.
    fetched = list(getattr(deps, "_flushed_articles", None) or [])
    if fetched:
        from agents.tool_repository.fetch_article import build_statute_package_md

        candidates["statute_articles"] = ContextBlock(
            label="statute_articles",
            body=build_statute_package_md(fetched),
            persistence="turn",
        )
    # Completion Search (completion_search.md §4.4): the same block, built from the
    # texts pinned this turn — including the ones pinned around an `ask_user` pause,
    # which the old accumulator lost. An article keeps the `## نص المادة …` heading
    # the executors' prompts name; a ruling, a circular, a principle or a service
    # comes under its own title.
    turn_pins = list((getattr(deps, "_turn_pins", None) or {}).values())
    if turn_pins:
        from agents.tool_repository.completion_search_tool import render_pins_block

        body = render_pins_block(turn_pins)
        if body:
            candidates["statute_articles"] = ContextBlock(
                label="statute_articles", body=body, persistence="turn",
            )

    # prior_search_lessons — persistence="conversation".
    # Rendered per §4.2: list of {title, describe_query, confidence, summary}.
    # NEVER the full content_md or original references. When summary is empty
    # (e.g. async trigger hasn't fired yet), render only the other three rows.
    if deps.prior_searches:
        from shared.workspace.merge_family import strip_family_line

        rendered = []
        for ps in deps.prior_searches:
            lines = [
                f"- العنوان: {ps.title}",
                f"  السؤال: {ps.describe_query}",
                f"  الثقة: {ps.confidence}",
            ]
            # The system line (the «بحث شامل» relation, the cited files) names
            # WI-n, which the searches never see — it is for the planner /
            # responder only (merge_family.py).
            summary = strip_family_line(ps.summary)
            if summary:
                lines.append(f"  الخلاصة: {summary}")
            rendered.append("\n".join(lines))
        candidates["prior_search_lessons"] = ContextBlock(
            label="prior_search_lessons",
            body="\n\n".join(rendered),
            persistence="conversation",
        )

    # prior_coverage — what the artifact_analyzer established and what is missing.
    # On a completion the earlier report reaches the aggregator whole, so "do not
    # repeat it" gives way to the reminder rule; "do not search for it again"
    # stays for the expanders.
    handoff = getattr(deps, "analyzer_handoff", None)
    if handoff:
        candidates[PRIOR_COVERAGE_LABEL] = ContextBlock(
            label=PRIOR_COVERAGE_LABEL,
            body=(
                render_prior_coverage(handoff, completion=True)
                if completion else render_prior_coverage(handoff)
            ),
            persistence="turn",
        )

    # NOTE: attachments are NOT candidates here. Uploaded case papers reach the
    # expanders + aggregator as ``case_document`` blocks built per recipient in
    # ``run_retrieval`` (case_documents_forwarding.md §3.2) — kept out of this
    # builder so the sector_picker path never sees them. Every other attached
    # item (chat, official record, notes, reference, non-attachment kinds) stays
    # with the planner decider, which distills what matters into
    # ``planner_brief``; its raw content_md never flows downstream.

    return candidates


# Canonical render order for forwarded context blocks. ``case_brief`` and
# ``planner_brief`` are authoritative planner facts (case memory, fetched-article
# text, distilled attachments) and are ALWAYS forwarded when non-empty —
# regardless of whether the planner remembered to list them in
# ``context_labels``. A forgotten label must never again silently drop a
# fetched-article brief from the expander/aggregator (scar: convo ccd1afea —
# planner wrote the brief but emitted ``context_labels=["prior_search_lessons"]``
# so the 3 fetched articles reached nobody). ``prior_search_lessons`` stays
# opt-in via the declared labels.
# ``statute_articles`` sits ahead of ``planner_brief``: it is the primary source
# — verbatim statute text — and the brief is the planner's commentary on it, so
# the reader meets the rule before the gloss. It is force-forwarded for the same
# reason the two briefs are, and with more at stake: since the decider prompt no
# longer asks the planner to retype article bodies into ``planner_brief``, this
# block is now the ONLY path those bodies have downstream. Dropping it would not
# degrade the context, it would empty it.
# ``conversation_memory`` leads and is forced: the planner has no label for it and
# no say in it. Its place in this order matters less than it looks, because each
# renderer pulls it out of the list and prints it ahead of ``<context_blocks>``,
# which is also why a ``case_document`` spliced to the front of a bundle with no
# ``case_brief`` (see ``_with_case_documents``) changes nothing.
_CANONICAL_LABEL_ORDER = (
    CONVERSATION_MEMORY_LABEL,
    "case_brief", "statute_articles", PRIOR_COVERAGE_LABEL, "planner_brief",
    "prior_search_lessons",
)
_FORCE_FORWARD_LABELS = frozenset(
    {
        CONVERSATION_MEMORY_LABEL, "case_brief", "statute_articles", "planner_brief",
        PRIOR_COVERAGE_LABEL,
    }
)


def _select_forwarded_blocks(
    decision: Any,
    deps: PlannerDeps,
    *,
    include_planner_brief: bool,
    completion: bool = False,
) -> list[ContextBlock]:
    """Pick the ``ContextBlock`` list to forward downstream.

    The two briefs are force-included when present; ``prior_search_lessons`` is
    included only when the planner declared it in ``context_labels``.

    ``include_planner_brief=False`` is used by the sector_picker, which renders
    ``planner_brief`` through its own dedicated ``<planner_brief>`` tag (it is
    passed to ``run_sector_picker`` as a separate param) and would otherwise
    double-render it inside ``<context_blocks>``.

    ``completion`` — see :func:`_build_candidate_context_blocks`. Only
    ``run_retrieval``'s own list passes it; the sector_picker's stays as it is.
    """
    candidates = _build_candidate_context_blocks(decision, deps, completion=completion)
    declared = set(getattr(decision, "context_labels", None) or [])
    forced = _FORCE_FORWARD_LABELS if include_planner_brief else (
        _FORCE_FORWARD_LABELS - {"planner_brief"}
    )
    return [
        candidates[label]
        for label in _CANONICAL_LABEL_ORDER
        if label in candidates and (label in forced or label in declared)
    ]


def _whole_file_caps(deps: Any) -> tuple[int, int] | None:
    """«بحث شامل» only: ``(per_doc_cap, total_cap)`` when the caller asked for
    whole-file delivery, else ``None``.

    Set by ``agents/deep_search_v4/extended/runner.py`` on the ``PlannerDeps`` of
    each parallel search (a plain instance attribute — no field on the dataclass).
    Every other caller leaves it unset, so the ordinary path is untouched.
    """
    caps = getattr(deps, "_case_doc_caps", None)
    if (
        not isinstance(caps, (tuple, list))
        or len(caps) != 2
        or not all(isinstance(c, int) and c > 0 for c in caps)
    ):
        return None
    return int(caps[0]), int(caps[1])


def _whole_file_documents(items: Any) -> list[Any]:
    """Every attachment with a ``wi_seq``, once each, in order — no ``doc_type`` filter.

    Whole-file delivery (extended search): the runner put exactly the documents it
    wants every search to read on ``attached_items``.
    """
    docs: list[Any] = []
    seen: set[str] = set()
    for item in items or []:
        if getattr(item, "kind", None) != "attachment" or getattr(item, "wi_seq", None) is None:
            continue
        item_id = str(getattr(item, "item_id", "") or "")
        if item_id in seen:
            continue
        seen.add(item_id)
        docs.append(item)
    return docs


def _file_refs_on(deps: Any) -> bool:
    """The aggregator may cite the user's file sections this turn
    (aggregator_file_refs.md §4.9): the flag is on for the user. Under «بحث شامل»
    (whole-file delivery) only when the runner tagged the documents
    (``deps._whole_file_refs``, set by ``extended/runner.py`` with the same flag)."""
    if not file_refs_enabled(getattr(deps, "user_id", None)):
        return False
    return _whole_file_caps(deps) is None or bool(getattr(deps, "_whole_file_refs", None))


#: A label of a tagged document as the aggregator is shown it: 〔F3·S7 · …〕 / 〔F3〕.
_SHOWN_TAG_RE = re.compile(r"〔F(\d+)(?:·S(\d+))?(?:〕| ·)")


def _shown_whole_file_refs(refs: Any, blocks: Any) -> list[FileRefDoc]:
    """«بحث شامل»: the runner's ``FileRefDoc`` list kept to what the aggregator was
    actually shown — a document over the total cap is dropped, and a document cut at
    its cap keeps only the sections whose label made it in."""
    shown: dict[int, set[int | None]] = {}
    for block in blocks or []:
        for m in _SHOWN_TAG_RE.finditer(str(getattr(block, "body", "") or "")):
            shown.setdefault(int(m.group(1)), set()).add(int(m.group(2)) if m.group(2) else None)
    out: list[FileRefDoc] = []
    for doc in refs or []:
        seen = shown.get(int(doc.wi_seq))
        if not seen:
            continue
        if doc.sections:
            kept = tuple(s for s in doc.sections if int(s[0]) in seen)
            if kept:
                out.append(FileRefDoc(wi_seq=doc.wi_seq, item_id=doc.item_id, sections=kept))
        elif None in seen:
            out.append(doc)
    return out


def _build_case_document_lists(
    decision: Any,
    deps: PlannerDeps,
    sections_by_id: dict[str, Any] | None = None,
    *,
    file_ref_docs: list[FileRefDoc] | None = None,
) -> tuple[dict[str, list[ContextBlock]], dict[str, Any]]:
    """Build this turn's per-recipient ``case_document`` lists (§3.2).

    ``file_ref_docs`` (aggregator_file_refs.md §4.2): when a list is passed, the
    AGGREGATOR's list puts the ready file tag on its documents (``〔F3·S7 · …〕`` on
    each section, ``〔F3〕`` over a whole text; F + the heading's WI number) and those
    documents are appended to it.
    The expanders' lists never are. Under whole-file delivery («بحث شامل») the documents
    already carry their labels (the extended runner put them in), and the list gets the
    runner's ``deps._whole_file_refs`` kept to what the aggregator was shown.

    Returns ``(lists, telemetry)``. ``lists`` is keyed by recipient:

    - ``"case"`` / ``"reg"`` — every forwarded document's summary, plus the full
      text of the documents the planner named in ``case_full_text_wis`` /
      ``reg_full_text_wis``;
    - ``"aggregator"`` — every document in full, planner-named first so they
      win the total cap.

    ``decision is None`` (editorial / replay paths) → the expanders get
    summaries only; the aggregator still reads everything. Built from
    ``deps.attached_items`` as-is — those are the planner's already-encoded
    copies (وضع السرية), so nothing here encodes or decodes. No forwardable
    document → ``({}, {})``.

    Whole-file delivery («بحث شامل», ``deps._case_doc_caps`` set): every attached
    document travels (no ``doc_type`` filter), through the plain builder at those
    caps; segmented section selection is not used.
    """
    caps = _whole_file_caps(deps)
    if caps is not None:
        docs = _whole_file_documents(getattr(deps, "attached_items", None) or [])
    else:
        docs = forwardable_documents(getattr(deps, "attached_items", None) or [])
    if not docs:
        return {}, {}
    case_ids = parse_wi_aliases(getattr(decision, "case_full_text_wis", None) or [], docs)
    reg_ids = parse_wi_aliases(getattr(decision, "reg_full_text_wis", None) or [], docs)
    agg_ids = list(dict.fromkeys([*case_ids, *reg_ids, *(str(d.item_id) for d in docs)]))

    lists: dict[str, list[ContextBlock]] = {}
    telemetry: dict[str, Any] = {"case_docs.count": len(docs)}
    truncated: list[str] = []
    over_total: list[str] = []
    for recipient, ids in (("case", case_ids), ("reg", reg_ids), ("aggregator", agg_ids)):
        stats: dict[str, Any] = {}
        numbering = (
            file_ref_docs if recipient == "aggregator" and caps is None else None
        )
        if caps is not None:
            lists[recipient] = build_case_document_blocks(
                docs, ids, per_doc_cap=caps[0], total_cap=caps[1], stats=stats
            )
        elif sections_by_id is None:
            lists[recipient] = build_case_document_blocks(
                docs, ids, stats=stats, file_ref_docs=numbering
            )
        else:
            # Segmented delivery (attachment_segmentation.md §4.6): core
            # sections, 100k / 300k caps, full text within the caps as fallback.
            lists[recipient] = build_case_document_blocks_segmented(
                docs, ids, sections_by_id, stats=stats, file_ref_docs=numbering
            )
            telemetry[f"case_docs.segmented.{recipient}"] = stats["segmented"]
            telemetry[f"case_docs.fallback.{recipient}"] = stats["fallback"]
            telemetry[f"case_docs.trim_factor.{recipient}"] = stats["trim_factor"]
        telemetry[f"case_docs.full_text.{recipient}"] = stats["full_text"]
        telemetry[f"case_docs.full_text_chars.{recipient}"] = stats["full_text_chars"]
        truncated += [a for a in stats["truncated"] if a not in truncated]
        over_total += [f"{recipient}:{a}" for a in stats["over_total"]]
    telemetry["case_docs.truncated"] = truncated
    telemetry["case_docs.over_total"] = over_total
    if caps is not None:
        telemetry["case_docs.whole_file_caps"] = list(caps)
        if file_ref_docs is not None:
            file_ref_docs.extend(_shown_whole_file_refs(
                getattr(deps, "_whole_file_refs", None), lists.get("aggregator"),
            ))
    if file_ref_docs is not None and (caps is None or getattr(deps, "_whole_file_refs", None)):
        telemetry["case_docs.file_refs.docs"] = len(file_ref_docs)
        telemetry["case_docs.file_refs.sections"] = sum(len(d.sections) for d in file_ref_docs)
    return lists, telemetry


async def _build_completion(decision: Any, deps: PlannerDeps) -> Any | None:
    """«البحث التكميلي» (supplementary_search.md §3 step 4): the ``CompletionBundle``
    for the earlier reports the planner named, or ``None``.

    ``decision.supplement_item_ids`` is filled and checked by the runner
    (``settle_supplements``) and exists only on a flagged user's decision, so a
    decision naming no report — every ordinary search, every «بحث شامل» search —
    reads nothing. A build that fails or finds no live report is logged once and
    the turn runs as an ordinary search: a completion is never worth the turn.
    """
    picked = [str(i) for i in (getattr(decision, "supplement_item_ids", None) or []) if i]
    if not picked:
        return None
    from agents.utils.supplementary_flags import supplementary_enabled

    user_id = str(getattr(deps, "user_id", "") or "")
    if not supplementary_enabled(user_id):
        return None
    conversation_id = str(getattr(deps, "conversation_id", "") or "")
    t0 = _time.perf_counter()
    bundle = None
    error = ""
    try:
        from agents.deep_search_v4.supplementary import build_bundle, render_focus

        # The chosen points' stored text, as the planner side holds it (encoded,
        # unescaped): the expanders' <focus> and the aggregator's <completion_focus>.
        focus_md = render_focus(
            getattr(deps, "open_points", None) or [],
            getattr(decision, "completion_points", None) or [],
        )
        # D24: the cited sources the planner recalled, as the runner settled them
        # against this turn's <cited_refs>.
        shown_refs = getattr(deps, "prior_refs", None) or {}
        recalled = [
            shown_refs[i] for i in (getattr(decision, "recall_refs", None) or []) if i in shown_refs
        ]
        # Sync reads; the turn codec rides into the thread (contextvars).
        bundle = await asyncio.to_thread(
            build_bundle,
            deps.supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            picked_item_ids=picked,
            focus_md=focus_md,
            recalled=recalled,
        )
    except Exception as exc:  # noqa: BLE001 - fall back to an ordinary search
        error = type(exc).__name__
        bundle = None
    duration_ms = int((_time.perf_counter() - t0) * 1000)
    if bundle is None:
        logger.warning(
            "run_retrieval: completion of %d report(s) not built%s — ordinary search",
            len(picked), f" ({error})" if error else "",
        )
        _logfire.info(
            "deep_search.supplementary",
            conversation_id=conversation_id or None,
            outcome="fallback",
            picked=len(picked),
            error=error or None,
            duration_ms=duration_ms,
        )
        return None
    meta = bundle.metadata or {}
    logger.info(
        "run_retrieval: completion of %s — chain=%s graded=%s carried=%d",
        [r.alias for r in bundle.picked], meta.get("chain"), meta.get("graded"),
        len(bundle.carried or []),
    )
    _logfire.info(
        "deep_search.supplementary",
        conversation_id=conversation_id or None,
        outcome="built",
        picked=len(bundle.picked or []),
        chain=len(bundle.chain or []),
        prior_reports=len(bundle.prior_reports or []),
        graded=meta.get("graded"),
        carried=len(bundle.carried or []),
        recalled=len(meta.get("recalled") or []),
        points=len(getattr(decision, "completion_points", None) or []),
        duration_ms=duration_ms,
    )
    return bundle


def _supplement_record(bundle: Any, injected: list[str], decision: Any) -> dict[str, Any]:
    """What the new report's ``workspace_items.metadata`` keeps of the completion
    (plan §10), as ``SearchPublishInput`` keyword arguments:

    - ``supplements`` — the item_ids of the reports it completed: the chain the
      next completion follows, and the planner's chain marker;
    - ``supplement`` — the bundle's ids and counts, the carried ref_ids that
      actually entered the references (``injected``), the points chosen, and the
      prompt version when the aggregator read the reports.

    Ids, aliases and counts only — no text, encoded or real.
    """
    supplement = dict(bundle.metadata or {})
    supplement["injected"] = list(injected or [])
    supplement["points"] = [str(p) for p in getattr(decision, "completion_points", None) or []]
    if _completes_reports(bundle):
        from agents.deep_search_v4.aggregator.prompts import COMPLETION_PROMPT_VERSION

        supplement["prompt_version"] = COMPLETION_PROMPT_VERSION
    return {
        "supplements": [str(r.item_id) for r in bundle.picked or []],
        "supplement": supplement,
    }


async def run_retrieval(
    query: str,
    config: RetrievalConfig,
    deps: PlannerDeps,
) -> AggregatorOutput:
    """Planner phase 2 — assemble ``FullLoopDeps`` from a ``RetrievalConfig`` and run it.

    Builds the internal ``FullLoopDeps`` (executor toggles, expander caps,
    result budgets, sector override) from the mode-derived ``config``, runs
    ``run_full_loop`` (gather → URA merge → enrich → aggregator), then copies the
    read-back fields off the internal deps onto ``PlannerDeps`` so artifact
    persistence and the monitor still see them (PLANNER_REDESIGN_PLAN.md §6
    Blocking 3). The ``enrich_ura`` stage already runs inside ``run_full_loop``.

    Called by ``planner.handle_planner_turn`` (lazy-imported there to break the
    planner → orchestrator import cycle).
    """
    # Assemble the forwarded context blocks. case_brief + planner_brief are
    # force-forwarded when non-empty regardless of the planner's declared
    # context_labels (see _select_forwarded_blocks); prior_search_lessons is
    # opt-in. The SAME bundle flows to all executor expanders AND the aggregator
    # (§3.6).
    #
    # Reranker exposure — SUPERSEDED 2026-07-24 (plan §7 / decision D6). This
    # used to read "the reranker continues to receive zero blocks -- enforced by
    # the executors not threading context_blocks into reranker calls (Wave 3A)".
    # BOTH executors now pass exactly ONE block to their reranker: the
    # ``planner_brief`` body, selected inside each executor's RerankerNode and
    # rendered as a <planner_brief> tag at the head of the reranker user message
    # (head placement keeps the prefix cacheable across the N concurrent calls
    # in a turn). ``case_brief``, ``prior_search_lessons`` and
    # ``conversation_memory`` never reach a reranker. Do not "restore" the
    # zero-blocks rule.
    decision = deps._decision
    # «البحث التكميلي»: the earlier reports the planner named, bundled once, before
    # the blocks are selected (the prior_coverage header follows it). ``None`` —
    # every ordinary search, the flag off, a failed build — is today's search.
    completion = await _build_completion(decision, deps)
    selected_blocks: list[ContextBlock] = _select_forwarded_blocks(
        decision, deps, include_planner_brief=True,
        completion=_completes_reports(completion),
    )
    if selected_blocks:
        logger.info(
            "run_retrieval: context_blocks selected = %s",
            [b.label for b in selected_blocks],
        )

    # Case documents — the uploaded case papers the router attached to THIS
    # turn, one list per recipient (case_documents_forwarding.md §3.2). Built
    # once here and spliced in at the reg / case / aggregator call sites; NOT
    # part of ``selected_blocks``, so the sector_picker below never sees them.
    # A failure costs the documents, never the turn.
    # Segmented delivery (attachment_segmentation.md §4.6.4): the segmenter is
    # critical for both expanders and the aggregator, never for the planner —
    # this one wait (up to its 5-minute ceiling) covers all three, which start
    # after it. Off → ``None`` → the old first-12k builder, byte-identical.
    # «بحث شامل» (``deps._case_doc_caps``): every document reaches the search
    # whole, with its code-written section markers — no section selection, no wait.
    case_document_sections: dict[str, Any] | None = None
    case_document_sections_telemetry: dict[str, Any] = {}
    if _whole_file_caps(deps) is None and delivery_enabled(getattr(deps, "user_id", None)):
        try:
            from agents.helpers import WAIT_STATUS_TEXT
            from agents.utils.attachment_sections import wait_and_load_sections

            # Every forwarded document: a long one is segmented alone, and the
            # small files of one message are segmented together when they pass
            # 5k between them (owner rule 2026-11-12). The helper's applies_to
            # answers "not applicable" at once for the rest.
            long_ids = [
                str(d.item_id)
                for d in forwardable_documents(getattr(deps, "attached_items", None) or [])
                if str(getattr(d, "content_md", "") or "").strip()
            ]
            (
                case_document_sections,
                case_document_sections_telemetry,
            ) = await wait_and_load_sections(
                long_ids,
                consumer="aggregator",
                supabase=deps.supabase,
                user_id=deps.user_id,
                on_wait=lambda: _emit_progress(deps, "planning", WAIT_STATUS_TEXT),
                encode=True,
            )
        except Exception:  # noqa: BLE001 - no sections = full text within the caps
            logger.warning(
                "run_retrieval: segment wait/load failed — full-text fallback",
                exc_info=True,
            )
            case_document_sections = {}

    # The aggregator's file refs (aggregator_file_refs.md §4.2): numbered only
    # when the flag is on for the user — under «بحث شامل», only when the extended
    # runner tagged the documents (``_file_refs_on``).
    file_ref_docs: list[FileRefDoc] | None = [] if _file_refs_on(deps) else None
    try:
        case_document_blocks, case_docs_telemetry = _build_case_document_lists(
            decision, deps, case_document_sections, file_ref_docs=file_ref_docs
        )
        if case_docs_telemetry and case_document_sections_telemetry:
            case_docs_telemetry.update(case_document_sections_telemetry)
    except Exception:  # noqa: BLE001 - forwarding is additive; retrieval must run
        logger.warning(
            "run_retrieval: case_document blocks failed — forwarding none",
            exc_info=True,
        )
        case_document_blocks, case_docs_telemetry = {}, {}
        file_ref_docs = None
    if case_docs_telemetry:
        logger.info(
            "run_retrieval: case_documents count=%d full_text case=%s reg=%s "
            "aggregator=%s truncated=%s over_total=%s",
            case_docs_telemetry["case_docs.count"],
            case_docs_telemetry["case_docs.full_text.case"],
            case_docs_telemetry["case_docs.full_text.reg"],
            case_docs_telemetry["case_docs.full_text.aggregator"],
            case_docs_telemetry["case_docs.truncated"],
            case_docs_telemetry["case_docs.over_total"],
        )

    # Spawn the sector_picker in parallel with the executors. The picker reads
    # the query + planner_brief + assembled context_blocks and emits a 2-7
    # sector AND-filter (or null → unfiltered). Each executor awaits this
    # future at its sector-filter join point:
    #   - reg_search / case_search: post-RPC, before the reranker.
    # The expander + embed + RPC chain in reg/case runs concurrently with the
    # picker LLM call. Picker failure → future resolves to None → unfiltered.
    sectors_future = _spawn_sector_picker_task(
        query=query,
        decision=decision,
        deps=deps,
        config=config,
    )

    full_deps = FullLoopDeps(
        supabase=deps.supabase,
        embedding_fn=deps.embedding_fn,
        model_override=deps.model_override,
        jina_api_key=deps.jina_api_key,
        http_client=deps.http_client,
        concurrency=deps.concurrency,
        unfold_mode=deps.unfold_mode,
        include_reg_compliance=config.include_reg_compliance,
        include_cases=config.include_cases,
        detail_level=deps.detail_level,
        result_budget=dict(config.result_budget),
        # Editorial query cap (expander_query_cap.md §6). ``None`` on every
        # in-app dispatch; when set, BOTH phases below get the same ceiling.
        expander_query_cap=config.expander_query_cap,
        # Wave A: ``sectors_override`` retained for non-picker callers (CLI,
        # monitor, smoke tests that build FullLoopDeps directly). When the
        # picker is wired (any planner-driven dispatch), ``sectors_future``
        # is the live source and ``sectors_override`` is left ``None``.
        sectors_override=None,
        sectors_future=sectors_future,
        aggregator_logger=deps.aggregator_logger,
        enable_planner=False,
        context_blocks=selected_blocks,
        case_document_blocks=case_document_blocks,
        case_document_file_refs=list(file_ref_docs or []),
        completion=completion,
        conversation_id=getattr(deps, "conversation_id", "") or "",
        # Live progress sink — the SAME callback the planner's logger fires
        # (PlannerDeps.emit_sse). None outside a real dispatch → guarded no-op.
        emit_sse=getattr(deps, "emit_sse", None),
    )
    full_deps._plan = config
    full_deps._case_docs_telemetry = case_docs_telemetry

    agg_output = await run_full_loop(
        query=query,
        query_id=deps.query_id,
        deps=full_deps,
        prompt_key=config.aggregator_prompt_key,
    )

    # Publisher read-back — copy everything the orchestrator / monitor needs off
    # the internal FullLoopDeps onto the PlannerDeps. Without this, artifact
    # persistence breaks (§6 Blocking 3).
    deps._ura = full_deps._ura
    deps._reg_rqrs = list(full_deps._reg_rqrs or [])
    # PlannerDeps keeps _comp_rqrs / _comp_log_dir as the persistence read-back
    # contract (the parent orchestrator reads them via getattr for
    # SearchPublishInput). The standalone compliance phase is retired and
    # FullLoopDeps no longer sources them, so they stay empty/None — services
    # now ride inside _reg_rqrs.
    deps._comp_rqrs = []
    deps._case_rqrs = list(full_deps._case_rqrs or [])
    deps._per_executor_stats = dict(full_deps._per_executor_stats or {})
    deps._reg_log_dir = full_deps._reg_log_dir
    deps._comp_log_dir = None
    deps._case_log_dir = full_deps._case_log_dir
    deps._aggregator_input = full_deps._aggregator_input
    deps._events.extend(full_deps._events)
    deps._agg_output = agg_output
    # «البحث التكميلي»: what the publish writes into the new report's metadata
    # (``_run_deep_search`` passes it on). Set on a completion turn only.
    if completion is not None:
        deps._supplement = _supplement_record(completion, full_deps._carried_ref_ids, decision)
    return agg_output


__all__ = ["FullLoopDeps", "DetailLevel", "run_full_loop", "run_retrieval"]
