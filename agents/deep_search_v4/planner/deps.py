"""Runtime deps for the planner-driven loop (phases 2–3).

Three objects model the planner's runtime state — see PLANNER_REDESIGN_PLAN.md §6:

- :class:`PlannerDeps` — immutable infrastructure (Supabase, embedding fn, HTTP
  client, model overrides) plus the read-back slots that ``run_retrieval`` copies
  off the internal ``FullLoopDeps`` so artifact persistence and the monitor still
  work. Holds ``_agg_output`` — the ``AggregatorOutput`` stash read by phase 3
  and the degraded fallback. Also holds the per-turn **comprehension inputs**
  (post Wave 2 / Phase C): ``case_brief``, ``recent_messages``,
  ``prior_searches``, ``attached_items``, ``compaction_summary_md``, plus
  ``user_id`` / ``conversation_id`` (scope identifiers retained for telemetry +
  downstream retrieval).
- :class:`~.apply.RetrievalConfig` — the mode-derived knobs (lives in ``apply.py``).
- ``FullLoopDeps`` — the executor-config object assembled inside ``run_retrieval``.

**Invariant — ``PlannerDeps`` is never persisted and never survives a pause.**
It is rebuilt fresh by :func:`build_planner_deps` on every entry, including the
resume path. Only ``agent_runs.message_history`` (the decider's bytes) crosses
the pause boundary. Per Phase C, the **comprehension fields** (``case_brief``,
``recent_messages``, ``prior_searches``, ``attached_items``,
``compaction_summary_md``) are hydrated per turn from the orchestrator's loaders
— they are never persisted across a pause; on resume they are re-loaded fresh
(per §6.3.1 of the redesign spec).

The decider's ``deps_type`` is :class:`PlannerDeps` — phase 1 reads the
comprehension inputs (the dynamic instructions render ``recent_messages`` /
``prior_searches`` / ``attached_items`` / ``case_brief``). The attachment
``content_md`` is rendered inline, so the decider needs no DB-read tool.

Heavy types (Supabase, httpx, aggregator/URA models) are referenced under
``TYPE_CHECKING`` only, so importing this module stays cheap.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from agents.models import ChatMessageSnapshot, WorkspaceItemSnapshot

from .models import PriorSearchSummary

if TYPE_CHECKING:  # pragma: no cover - typing only
    import httpx
    from supabase import Client as SupabaseClient

    from agents.deep_search_v4.aggregator.models import AggregatorOutput
    from agents.deep_search_v4.ura.schema import UnifiedRetrievalArtifact

    from .models import PlannerDecision


DetailLevel = Literal["low", "medium", "high"]


@dataclass
class PlannerDeps:
    """Immutable infra + read-back slots for planner phases 2–3.

    Built fresh every turn by :func:`build_planner_deps`. The leading-underscore
    fields are populated by ``run_retrieval`` (read-back from ``FullLoopDeps``)
    so the orchestrator layer can persist the artifact and the monitor can
    render exactly what each phase produced.
    """

    # --- immutable infrastructure (set at construction) --------------------
    supabase: "SupabaseClient"
    embedding_fn: Callable[[str], Awaitable[list[float]]]
    http_client: "httpx.AsyncClient | None" = None
    jina_api_key: str = ""
    model_override: str | None = None
    detail_level: DetailLevel = "medium"
    query_id: int = 0
    concurrency: int = 10
    unfold_mode: str = "precise"
    aggregator_logger: Any | None = None

    # --- scope identifiers -------------------------------------------------
    # Both default to empty string so the existing planner_deps test fixture
    # (which doesn't pass them) still constructs cleanly. The orchestrator
    # always populates them in real dispatches. ``conversation_id`` flows into
    # telemetry + ``run_retrieval``; ``user_id`` is retained for parity.
    user_id: str = ""
    conversation_id: str = ""

    # --- per-turn comprehension inputs (Phase C — hydrated by orchestrator)
    # Rebuilt fresh every turn; NEVER persisted across pause. On resume the
    # orchestrator re-loads each surface (recent_messages picks up the
    # clarification reply; the others reload as a consistency invariant).
    case_brief: str | None = None
    recent_messages: list[ChatMessageSnapshot] = field(default_factory=list)
    prior_searches: list[PriorSearchSummary] = field(default_factory=list)
    attached_items: list[WorkspaceItemSnapshot] = field(default_factory=list)

    # The latest ``convo_context`` compaction summary (workspace_items.content_md
    # written by ``convo_compactor``). ``recent_messages`` holds every
    # message AFTER ``compacted_through_message_id`` (the router's window), so the
    # turns behind the cutoff reach the planner only through this summary. Mirrors the router's
    # ``RouterDeps.compaction_summary_md`` / ``inject_compaction_summary``.
    #
    # وضع السرية: stored REAL in the DB; the ORCHESTRATOR encodes it with the
    # turn codec before it lands here (fresh dispatch inherits the already-encoded
    # value from ``load_router_context``). Renderers treat it as prompt-ready.
    compaction_summary_md: str | None = None

    # The rendered ``<conversation_memory>`` block for this turn, or None. Comes
    # from ``MajorAgentInput.conversation_memory_md`` on a fresh dispatch and
    # from the orchestrator's own load on resume (the router does not run
    # there). Already rendered, encoded and escaped: printed as it is, never
    # passed through ``_esc``. Read by the decider, the old responder, the
    # unified responder and ``_build_candidate_context_blocks``.
    conversation_memory_md: str | None = None

    # From the artifact_analyzer (plan artifact_analyzer.md §4.7). The handoff is
    # what it established and what is missing. analyzer_checked means it already
    # ran this turn or is off, so the planner must search rather than revert.
    analyzer_handoff: dict | None = None
    analyzer_checked: bool = False

    # Migration 052 / agent communication protocol: per-conversation
    # ``WI-{seq}`` alias → workspace_items.item_id lookup. Built once per
    # turn from ``prior_searches`` + ``attached_items`` + any other WIs the
    # orchestrator surfaces. The responder's referenced_wi resolver consults
    # this map to resolve a WI-{n} alias back to a workspace_items.item_id.
    wi_alias_map: dict[int, str] = field(default_factory=dict)

    # رسائل الترحيب: the rendered welcome block for this turn, or None. When a
    # brand-new user's first message is dispatched straight to deep_search, the
    # responder — not the router — is the first thing they ever read from
    # ريحان, so it carries the greeting. Built by the orchestrator via
    # ``agents.utils.welcome.render_welcome_instruction`` and, like every other
    # per-turn field here, never persisted across a pause: the resume leg
    # rebuilds deps and by then the conversation is no longer new.
    welcome_instruction: str | None = None

    # البحث أولاً: the note for the responder on a user's first search
    # (``agents.utils.search_first.render_responder_note``), or None. Rebuilt on
    # the resume leg from the same lookup, so a pause does not lose it.
    first_search_note: str | None = None

    # Unified responder (plan unified_responder.md §4.3 / D4): the router's
    # ``RouterContext`` for this turn, passed through VERBATIM from
    # ``MajorAgentInput.router_context`` (already encoded — never re-encode).
    # Read by phase 3 ONLY when deep_search is on RESPONDER_UNIFIED_FAMILIES;
    # ``None`` on resume / pinned / headless dispatches → the responder falls
    # back to ``render_responder_context(deps)``.
    router_context: Any | None = None
    # The turn's ``WelcomeState`` (``MajorAgentInput.welcome``) — unused by the
    # old phase 3, carried for the unified responder.
    welcome: Any | None = None

    # True when the decider must review its understanding with the user before
    # deciding. Set by ``handle_planner_turn`` on a fresh dispatch of a long
    # message. False on resume, so the reply is never reviewed in turn.
    review_required: bool = False

    # The hand-back (plan: planner full history + hand-back, 2026-11-16). Set by
    # ``_run_deep_search`` after this is built. ``handback_allowed``: the router
    # dispatched this turn, so a too-general request may go back to it for
    # exploring — False on resume, editorial pins, the simple_search fall-back,
    # the analyzer's search, and after a hand-back. ``after_handback``: the
    # reply the user is answering was that exploration, so the decider is told
    # to search now.
    handback_allowed: bool = False
    after_handback: bool = False

    # --- SSE event sink ----------------------------------------------------
    emit_sse: Callable[[dict], None] | None = None
    _events: list[dict] = field(default_factory=list)

    # --- «أسئلة المتابعة» (search_assessor_threads.md §15.4 b) -------------
    # Set by the orchestrator when the sheet is on for the user: called with
    # ``(retrieval_query, agg_output)`` the moment the aggregator's report is
    # ready, BEFORE the responder; returns the assessment handle
    # (``BesideAssessment``) or None. The runner carries it on the turn result.
    on_report_ready: Callable[[str, Any], Any] | None = None

    # --- fetch_article accumulator -----------------------------------------
    # Successful ``fetch_article`` calls append ``{regulation, article_number,
    # content, confidence}`` here during the decider's tool loop; the runner
    # flushes them into ONE ``statute_package`` workspace item per turn/search
    # (``flush_statute_package``). Rebuilt empty every turn.
    _fetched_articles: list[dict] = field(default_factory=list)
    # The same records, kept AFTER ``flush_statute_package`` snapshot-and-clears
    # ``_fetched_articles``. Two slots rather than one because the flush happens
    # in the decider phase while the downstream ``statute_articles`` context
    # block is built later, in ``run_retrieval`` — clearing is what stops a
    # second flush double-writing the workspace item, so the block needs its own
    # surviving copy. Carries the FULL article bodies (the cap applies only to
    # what the planner reads). Rebuilt empty every turn.
    _flushed_articles: list[dict] = field(default_factory=list)

    # --- Completion Search (.claude/plans/completion_search.md §4.4) --------
    # ``completion_search``: this user's decider has ``complete_search`` /
    # ``keep_results`` instead of ``fetch_article`` (COMPLETION_SEARCH_ENABLED).
    # ``_turn_pins``: the texts pinned this turn, keyed by their identity — full
    # text, read by the ``statute_articles`` block. ``_pending_pins``: medium-
    # confidence results the decider may accept with ``keep_results``.
    completion_search: bool = False
    _turn_pins: dict = field(default_factory=dict)
    _pending_pins: dict = field(default_factory=dict)

    # --- The one planner (.claude/plans/one_planner.md, ONE_PLANNER_ENABLED) ---
    # ``one_planner``: the decider runs on V4.1 (slot ``deep_planner``) and is the
    # only planner. ``extended_offer``: what it is told about «بحث شامل» this turn
    # (``extended.offer.ExtendedOffer``; ``None`` = nothing — off for this user, or
    # a run that must stay one search, e.g. the plan card's «بحث عادي»).
    one_planner: bool = False
    extended_offer: Any | None = None

    # --- «البحث التكميلي» (.claude/plans/supplementary_search.md §4) -------
    # ``supplementary_on``: SUPPLEMENTARY_SEARCH_ENABLED for this user — the
    # decider gets the section, the flagged schema, ``<open_points>`` and the
    # chain marker. ``open_points``: the turn's ``supplementary.open_points.OpenPoint``
    # list (encoded), loaded by the orchestrator for flagged users only.
    # ``open_point_ids``: the ids rendered this turn — the only ones
    # ``completion_points`` may keep.
    supplementary_on: bool = False
    open_points: list = field(default_factory=list)
    open_point_ids: set[str] = field(default_factory=set)
    # ``prior_refs``: the sources each report in ``<prior_searches>`` cited,
    # keyed by their id («WI-2·3» → ``supplementary.recall.RecallRef``, title
    # encoded) — rendered under each report and the only ids ``recall_refs`` may
    # keep (D24). Flagged users only.
    prior_refs: dict = field(default_factory=dict)

    # --- read-back slots (populated by run_retrieval from FullLoopDeps) ----
    _per_executor_stats: dict[str, dict] = field(default_factory=dict)
    _ura: "UnifiedRetrievalArtifact | None" = None
    _reg_rqrs: list = field(default_factory=list)
    _comp_rqrs: list = field(default_factory=list)
    _case_rqrs: list = field(default_factory=list)
    _reg_log_dir: str | None = None
    _comp_log_dir: str | None = None
    _case_log_dir: str | None = None
    _aggregator_input: Any | None = None
    # The aggregator's output — read by phase 3 (planner_responder instructions)
    # and the §9 degraded fallback.
    _agg_output: "AggregatorOutput | None" = None
    # The phase-1 decision — set by handle_planner_turn before phase 3 so the
    # responder's dynamic instruction can branch its framing on decision.mode.
    _decision: "PlannerDecision | None" = None


def build_planner_deps(
    *,
    supabase: "SupabaseClient",
    embedding_fn: Callable[[str], Awaitable[list[float]]],
    http_client: "httpx.AsyncClient | None" = None,
    jina_api_key: str = "",
    model_override: str | None = None,
    detail_level: DetailLevel = "medium",
    query_id: int = 0,
    concurrency: int = 10,
    unfold_mode: str = "precise",
    aggregator_logger: Any | None = None,
    emit_sse: Callable[[dict], None] | None = None,
    # Phase C — scope + comprehension inputs (orchestrator-hydrated)
    user_id: str = "",
    conversation_id: str = "",
    case_brief: str | None = None,
    recent_messages: list[ChatMessageSnapshot] | None = None,
    prior_searches: list[PriorSearchSummary] | None = None,
    attached_items: list[WorkspaceItemSnapshot] | None = None,
    compaction_summary_md: str | None = None,
    conversation_memory_md: str | None = None,
    analyzer_handoff: dict | None = None,
    analyzer_checked: bool = False,
    wi_alias_map: dict[int, str] | None = None,
    welcome_instruction: str | None = None,
    first_search_note: str | None = None,
    router_context: Any | None = None,
    welcome: Any | None = None,
) -> PlannerDeps:
    """Construct a fresh :class:`PlannerDeps`.

    Called on every entry into the planner — both fresh dispatch and resume.
    The resume path opens a brand-new ``httpx.AsyncClient`` and calls this
    builder fresh; it never reuses a deps object across a pause (see the
    module-level invariant), which removes the dead-``http_client`` risk class.

    Comprehension kwargs (``case_brief``, ``recent_messages``, ``prior_searches``,
    ``attached_items``, ``compaction_summary_md``, plus ``user_id`` /
    ``conversation_id``) are Phase C additions — hydrated by the orchestrator per
    turn. They default to empty so legacy callers (tests, scripts) construct
    without changes.
    """
    from agents.utils.citation_pin_flags import completion_search_enabled
    from agents.utils.one_planner_flags import one_planner_enabled
    from agents.utils.supplementary_flags import supplementary_enabled

    return PlannerDeps(
        completion_search=completion_search_enabled(user_id),
        one_planner=one_planner_enabled(user_id),
        supplementary_on=supplementary_enabled(user_id),
        supabase=supabase,
        embedding_fn=embedding_fn,
        http_client=http_client,
        jina_api_key=jina_api_key,
        model_override=model_override,
        detail_level=detail_level,
        query_id=query_id,
        concurrency=concurrency,
        unfold_mode=unfold_mode,
        aggregator_logger=aggregator_logger,
        emit_sse=emit_sse,
        user_id=user_id,
        conversation_id=conversation_id,
        case_brief=case_brief,
        recent_messages=list(recent_messages) if recent_messages else [],
        prior_searches=list(prior_searches) if prior_searches else [],
        attached_items=list(attached_items) if attached_items else [],
        compaction_summary_md=compaction_summary_md or None,
        conversation_memory_md=conversation_memory_md or None,
        analyzer_handoff=analyzer_handoff,
        analyzer_checked=analyzer_checked,
        wi_alias_map=dict(wi_alias_map) if wi_alias_map else {},
        welcome_instruction=welcome_instruction or None,
        first_search_note=first_search_note or None,
        router_context=router_context,
        welcome=welcome,
    )


__all__ = ["DetailLevel", "PlannerDeps", "build_planner_deps"]
