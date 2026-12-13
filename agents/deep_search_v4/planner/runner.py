"""Two-phase runner for the planner-driven loop.

:func:`handle_planner_turn` is the single convergence point for phases 2–3 —
both fresh dispatch (``decision=None`` → phase 1 runs here) and the resume path
(``decision`` supplied → phase 1 skipped) enter it. See PLANNER_REDESIGN_PLAN.md
§2, §9, §14.

Flow:

    PHASE 1 — decide    planner_decider.run → PlannerDecision | DeferredToolRequests
    PHASE 2 — retrieve  run_retrieval(query, config, deps) → AggregatorOutput
    PHASE 3 — respond   planner_responder.run → PlannerResponse

The runner **never raises** — every phase has a degraded fallback (§9). A
phase-1 ``DeferredToolRequests`` is a normal pause, not a failure: it is
returned to the orchestrator as ``kind="paused"`` and must not be caught into a
fallback.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Literal

from agents.models import salvage_next_steps
from agents.utils.tracking import track_stage
from shared.library.supersession import RESPONDER_VERSION_RULE
from shared.observability import get_logfire
from shared.workspace.file_refs import strip_file_tags

from .agent import (
    PLANNER_DECIDER_LIMITS,
    PLANNER_RESPONDER_LIMITS,
    _UUID_RE,
    _WI_ALIAS_RE,
    _is_extended_plan,
    create_planner_decider,
    create_planner_responder,
)
from agents.tool_repository.fetch_article import flush_statute_package
from .apply import build_retrieval_config
from .deps import PlannerDeps
from .logger import (
    EVENT_DECIDED,
    EVENT_ERROR,
    EVENT_HANDBACK,
    EVENT_PAUSED,
    EVENT_RESPONDED,
    EVENT_RETRIEVAL_DONE,
    emit,
)
from .models import (
    MAX_COMPLETION_POINTS,
    MAX_RECALL_REFS,
    MAX_SUPPLEMENTS,
    PinnedPlan,
    PlannerDecision,
    PlannerResponse,
    SupplementaryPlannerDecision,
)
from .prompts import (
    LONG_MESSAGE_REVIEW_MIN_CHARS,
    build_decider_user_message,
    build_responder_user_message,
    compose_request_query,
    render_responder_context,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from pydantic_ai import DeferredToolRequests

    from agents.deep_search_v4.aggregator.models import AggregatorOutput

logger = logging.getLogger(__name__)
_logfire = get_logfire()


# ---------------------------------------------------------------------------
# Result contract
# ---------------------------------------------------------------------------


@dataclass
class PlannerTurnResult:
    """What :func:`handle_planner_turn` returns.

    - ``kind="completed"`` — phases 2–3 ran. ``response`` / ``decision`` /
      ``agg_output`` are set; the orchestrator publishes the artifact and maps
      ``response`` onto a ``SpecialistResult``.
    - ``kind="reverted"`` — phase 1 found the answer already held, and the
      artifact_analyzer had not checked. No search ran.
    - ``kind="paused"`` — phase 1 called ``ask_user``. ``planner_result`` (the
      raw ``AgentRunResult``) and ``deferred`` carry the pause state for the
      orchestrator's ``_record_deferred``.

    ``aborted`` is never produced here — a post-resume off-script reply is
    detected by the orchestrator when it resumes ``planner_decider`` itself,
    before ``handle_planner_turn`` is called.
    """

    kind: Literal["completed", "paused", "reverted", "handback", "extended"]
    # completed
    response: PlannerResponse | None = None
    decision: PlannerDecision | None = None
    agg_output: "AggregatorOutput | None" = None
    degraded: bool = False
    # What the search ran on: the user's message, or — when it needed earlier
    # turns — those turns' words + the message (``compose_request_query``).
    # The orchestrator publishes it as the artifact's query. None = the message.
    retrieval_query: str | None = None
    # handback — phase 1 found the request too general to search (fresh
    # dispatch only, ``deps.handback_allowed``); the router explores it.
    handback_note: str = ""
    # Unified responder only (RESPONDER_UNIFIED_FAMILIES ∋ deep_search): the
    # follow-up question + its internal basis. Carried here rather than on
    # ``PlannerResponse`` so the old responder's output schema (= its tool
    # schema = its cached prefix) stays byte-identical. None on the old path.
    follow_up_question: str | None = None
    question_basis: str | None = None
    # «أسئلة المتابعة» (search_assessor_threads.md §15.4 b): the assessment started
    # beside the responder (``deps.on_report_ready``), or None. The orchestrator
    # binds it to the published report and waits for its questions.
    assessment: Any = None
    # paused (and extended: the run that planned it, for the card's planner cost)
    planner_result: Any = None
    deferred: "DeferredToolRequests | None" = None
    # extended — the one planner planned «بحث شامل» (ONE_PLANNER_ENABLED): the plan
    # as the model wrote it (ENCODED); the orchestrator decodes it into a card.
    extended_plan: Any = None


# ---------------------------------------------------------------------------
# Degraded fallbacks (§9)
# ---------------------------------------------------------------------------

_DEFAULT_DECISION_RATIONALE = "planner_error_fallback: phase-1 raised; defaulted to reg_compliance_led."


def _default_decision(reason: str) -> PlannerDecision:
    """Safe default plan when phase 1 raises (§9): reg_compliance_led, no support."""
    return PlannerDecision(
        mode="reg_compliance_led",
        support=False,
        rationale=f"planner_error_fallback: {reason}",
    )


# Reason string for the headless pause conversion — see
# ``.claude/plans/blog_subjects.md`` §5, "A pause has no user to answer it".
# Distinct from the phase-1-raised reasons on purpose: a run that fell back
# because nobody could answer a clarifying question is a DIFFERENT (and
# expected) event from one that fell back because the decider blew up, and the
# two must stay separable in the ledger and in Logfire.
EDITORIAL_PAUSE_REASON = "editorial_pause_no_user"


def _decider_slot(deps: Any) -> str:
    """The slot the decider ran on: the one planner's V4.1 slot, or today's."""
    return "deep_planner" if getattr(deps, "one_planner", False) else "planner_decider"


def _emit_decider_and_responder(deps: Any, decider_result: Any, responder_result: Any) -> None:
    """Today: one combined row (both on the decider's model). The one planner runs on
    V4.1 and the responder on its own slot — one row each, each at its own price."""
    if getattr(deps, "one_planner", False):
        _emit_planner_ledger(decider_result, slot="deep_planner")
        _emit_planner_ledger(responder_result, slot="planner_responder")
    else:
        _emit_planner_ledger(decider_result, responder_result)


def _emit_planner_ledger(*results: Any, slot: str = "planner_decider") -> None:
    """Emit ONE ``deep_search.planner`` cost-ledger row summing the given
    decider/responder ``AgentRunResult``s. Runs inside the dispatch capture
    scope; no-op outside it. Both planner sub-agents share a tier/model, so a
    single combined row priced at the planner model is accurate. Never raises."""
    try:
        from agents.utils.usage_sink import record_call
        from agents.utils.agent_models import AGENT_MODELS, resolve_chain
        ti = to = re_ = ca = 0
        for r in results:
            if r is None:
                continue
            try:
                u = r.usage()
            except Exception:
                continue
            ti += int(getattr(u, "input_tokens", 0) or 0)
            to += int(getattr(u, "output_tokens", 0) or 0)
            re_ += int((getattr(u, "details", None) or {}).get("reasoning_tokens", 0) or 0)
            ca += int(getattr(u, "cache_read_tokens", 0) or 0)
        if not ti and not to:
            return
        model = resolve_chain(AGENT_MODELS[slot])[0]
        record_call(
            agent="deep_search.planner", model=model, agent_family="deep_search",
            tokens_in=ti, tokens_out=to, tokens_reasoning=re_, tokens_cached=ca,
        )
    except Exception:
        logger.debug("planner ledger emit failed", exc_info=True)


_DEGRADED_SYNTHESIS_DIGEST_CHARS = 500


def _response_from_artifact(agg_output: "AggregatorOutput") -> PlannerResponse:
    """Phase-3 fallback when the artifact exists but the responder LLM failed.

    Uses the synthesis body's head as the chat content. The outer orchestrator
    re-runs the artifact_summarizer on the published item and overrides
    ``SpecialistResult.chat_summary`` with a proper coverage summary, so this
    fallback only surfaces when both the responder AND the summarizer fail.

    Defaults ``build_artifact=True`` (the artifact already exists — publish it).
    """
    # [F1·S7] file tags are report-only pointers (aggregator_file_refs.md §4.7).
    synthesis = strip_file_tags((getattr(agg_output, "synthesis_md", "") or "").strip())
    head = synthesis[:_DEGRADED_SYNTHESIS_DIGEST_CHARS]
    return PlannerResponse(
        chat_summary_md=head or "اكتمل البحث؛ التفاصيل والمراجع في بطاقة البحث.",
    )


def _with_transition_line(
    response: PlannerResponse, agg_output: "AggregatorOutput | None"
) -> PlannerResponse:
    """Append the aggregator's supersession sentence to the chat message.

    By code, on every completed exit of phase 3: the responder reads excerpts of
    the synthesis, and nothing makes it repeat a sentence. A law with
    no supersession data leaves ``transition_line`` empty and the message as is.
    """
    line = getattr(agg_output, "transition_line", "")
    if line:
        response.chat_summary_md = f"{response.chat_summary_md.rstrip()}\n\n{line}"
    return response


def _minimal_response(reason: str) -> PlannerResponse:
    """Phase-2 fallback when retrieval failed entirely — honest, no fabrication.

    Phase E: sets ``build_artifact=False`` because there is no aggregator output
    to publish — the orchestrator's publish branch must be skipped.
    """
    logger.warning("planner: minimal degraded response (%s)", reason)
    return PlannerResponse(
        chat_summary_md=(
            "تعذّر إكمال البحث القانوني في هذه المحاولة. يُرجى إعادة المحاولة، "
            "وإذا تكرر الأمر جرّب إعادة صياغة السؤال."
        ),
        build_artifact=False,
    )


# ---------------------------------------------------------------------------
# Phase helpers
# ---------------------------------------------------------------------------


def _ref_counts(agg_output: Any) -> dict[str, int]:
    """Per-source reference counts — same tally ``build_responder_instructions`` shows."""
    counts = {"regulations": 0, "compliance": 0, "cases": 0}
    for ref in getattr(agg_output, "references", None) or []:
        dom = getattr(ref, "domain", None)
        if dom in counts:
            counts[dom] += 1
    return counts


async def _run_unified_responder(
    retrieval_query: str,
    deps: PlannerDeps,
    agg_output: "AggregatorOutput",
    decision: PlannerDecision,
    *,
    sheet: bool = False,
) -> tuple[PlannerResponse, Any] | None:
    """Phase 3 on the unified responder (plan unified_responder.md §5.1).

    Returns ``(PlannerResponse, DeepSearchResponse)`` — the responder output
    mapped onto the existing ``PlannerResponse`` so the orchestrator's
    publish-gate branch is untouched — or ``None`` when the responder failed
    (the caller applies ``_response_from_artifact``, unchanged policy).

    Context (D4): ``deps.router_context`` verbatim when the router ran this
    turn; otherwise (resume / pinned / headless) the old phase-3 context,
    ``render_responder_context(deps)``. وضع السرية: ``synthesis_md``, gaps and
    the brief are the SAME encoded objects the old responder read from
    ``deps._agg_output`` / ``deps._decision`` — nothing is re-encoded.
    """
    from agents.responder import DeepSearchArtifact, ResponderInput, run_responder
    from agents.responder.wiring import load_profession_group, load_style_profile

    router_ctx = getattr(deps, "router_context", None)
    artifact = DeepSearchArtifact(
        query=retrieval_query,
        search_mode=getattr(decision, "mode", "reg_compliance_led") or "reg_compliance_led",
        # [F1·S7] file tags are report-only pointers (aggregator_file_refs.md
        # §4.7): the chat reply is written from the body without them.
        synthesis_md=strip_file_tags((getattr(agg_output, "synthesis_md", "") or "").strip()),
        confidence=str(getattr(agg_output, "confidence", "medium") or "medium"),
        gaps=[str(g) for g in (getattr(agg_output, "gaps", None) or [])],
        key_findings=[str(k) for k in (getattr(agg_output, "key_findings", None) or [])],
        planner_brief=getattr(decision, "planner_brief", "") or "",
        ref_counts=_ref_counts(agg_output),
        prior_searches=list(getattr(deps, "prior_searches", None) or []),
        version_rule=RESPONDER_VERSION_RULE if getattr(agg_output, "transition_line", "") else "",
    )
    inp = ResponderInput(
        mode="deep_search",
        artifact=artifact,
        router_context=router_ctx,
        fallback_context=(
            None
            if router_ctx is not None
            else render_responder_context(deps, include_memory=False)
        ),
        welcome=getattr(deps, "welcome", None),
        welcome_instruction=getattr(deps, "welcome_instruction", None),
        first_search_note=getattr(deps, "first_search_note", None),
        profession_group=load_profession_group(
            getattr(deps, "supabase", None), getattr(deps, "user_id", "")
        ),
        # P4 — users.user_id (PlannerDeps.user_id is the users PK).
        style_profile=load_style_profile(
            getattr(deps, "supabase", None), getattr(deps, "user_id", "")
        ),
        conversation_id=getattr(deps, "conversation_id", "") or "",
        wi_alias_map=dict(getattr(deps, "wi_alias_map", None) or {}),
        conversation_memory_md=getattr(deps, "conversation_memory_md", None),
        questions_below=sheet,
    )
    out = await run_responder(inp, model_override=deps.model_override)
    if out is None:
        return None
    response = PlannerResponse(
        chat_summary_md=out.chat_summary_md,
        next_steps=list(out.next_steps),
        build_artifact=bool(getattr(out, "build_artifact", True)),
        referenced_wi=getattr(out, "referenced_wi", None),
        # Resolved by the responder's own output validator against the SAME
        # deps.wi_alias_map the old planner_responder resolver consulted.
        referenced_item_id=getattr(out, "referenced_item_id", None),
    )
    response._next_steps_salvaged = bool(getattr(out, "_next_steps_salvaged", False))
    return response, out


async def _resolve_run_retrieval(injected: Callable | None) -> Callable:
    """Return the ``run_retrieval`` coroutine — injected (tests) or lazy-imported.

    The lazy import breaks the planner → deep_search_v4.orchestrator import
    cycle (PLANNER_REDESIGN_PLAN.md §6 Blocking 1).
    """
    if injected is not None:
        return injected
    from agents.deep_search_v4.orchestrator import run_retrieval  # lazy

    return run_retrieval


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def handle_planner_turn(
    describe_query: str,
    deps: PlannerDeps,
    decision: PlannerDecision | None = None,
    *,
    run_retrieval: Callable | None = None,
    pinned: PinnedPlan | None = None,
) -> PlannerTurnResult:
    """Public entry point — wraps :func:`_run_planner_turn` in a Logfire span.

    The ``deep_search.planner`` span makes the planner a visible stage in the
    trace tree (peer to ``deep_search.aggregator``); without it the planner's
    phase-1/phase-3 LLM calls are indistinguishable httpx ``POST`` spans. The
    span never changes behaviour — ``_run_planner_turn`` still never raises.

    ``describe_query`` is the router-emitted query description (Wave 1/Phase B
    redesign — renamed from positional ``briefing`` in Phase C).

    ``pinned`` (:class:`~.models.PinnedPlan`) is the headless editorial pin —
    ``.claude/plans/blog_subjects.md`` §5. It does two things and nothing
    else: overlays a partially-pinned ``mode``/``support`` onto phase 1's
    output, and converts an unanswerable phase-1 pause to the safe default —
    a headless job has nobody to ask. (It once also selected an editorial
    aggregator prompt; those prompts are gone.) ``None`` (every in-app turn)
    leaves this function behaviourally unchanged.
    """
    with track_stage(
        "deep_search.planner",
        conversation_id=getattr(deps, "conversation_id", "") or None,
        agent_family="deep_search",
        query_id=getattr(deps, "query_id", None),
        resumed=decision is not None,
    ) as span:
        result = await _run_planner_turn(
            describe_query, deps, decision,
            run_retrieval=run_retrieval, pinned=pinned,
        )
        span.set(kind=result.kind, degraded=result.degraded)
        if result.decision is not None:
            span.set(mode=result.decision.mode, support=result.decision.support)
        if pinned is not None:
            span.set(
                editorial=pinned.editorial,
                pinned_mode=pinned.mode or "",
                # "" reads as "not pinned"; False would read as "pinned off".
                pinned_support="" if pinned.support is None else pinned.support,
                # Same "not pinned" convention, in the field's own type: 0
                # reads as "not pinned" — there is no cap of 0 (the API
                # floors at 2), so the sentinel can never collide with a
                # real value.
                pinned_cap=pinned.cap or 0,
            )
        return result


def _count_workspace_reads(events: list[dict]) -> int:
    """Count workspace-unfold tool_call events emitted onto ``deps._events``.

    Used by the logger payload (§3.8) to record how many prior artifacts the
    decider opened during phase 1 — split from ``ask_user_invoked`` so a
    pathological «planner keeps reading» pattern is distinguishable from a
    «planner asked one clarifying question» pattern. Counts the current
    ``unfold_workspace_item`` tool plus the legacy ``read_workspace_item``
    name so historical events still tally.
    """
    return sum(
        1 for e in events
        if e.get("type") == "tool_call"
        and e.get("tool") in ("unfold_workspace_item", "read_workspace_item")
    )


def _ask_user_was_invoked(events: list[dict]) -> bool:
    """True iff at least one ``ask_user`` tool_call event was emitted.

    The agent infrastructure does not emit a ``tool_call`` event for
    ``ask_user`` itself (it raises ``CallDeferred`` and pauses), so we infer the
    invocation from the planner_paused lifecycle event when present.
    """
    return any(e.get("event") == EVENT_PAUSED for e in events)


def may_revert(decision: Any, deps: Any, pinned: Any = None) -> bool:
    """Plan artifact_analyzer.md D14: only when the analyzer did not check.

    ``analyzer_checked`` is what keeps a turn from bouncing: once the analyzer has
    said insufficient, this run searches whatever the decider thinks.
    """
    return bool(
        getattr(decision, "already_covered", False)
        and not getattr(deps, "analyzer_checked", False)
        and getattr(deps, "prior_searches", None)
        and pinned is None
    )


def settle_supplements(decision: Any, deps: Any) -> Any:
    """«البحث التكميلي» — ``supplements`` / ``completion_points`` settled by code,
    whatever the model wrote (.claude/plans/supplementary_search.md §4.2):

    - an alias counts only when ``<prior_searches>`` shows it this turn (a raw
      UUID of a shown report counts as its alias, as the ``referenced_wi``
      resolver accepts one). Unknown ones and repeats are dropped, and at most
      :data:`MAX_SUPPLEMENTS` stay, in the model's order;
    - ``supplement_item_ids`` is filled from the kept aliases, the way
      ``referenced_wi`` fills ``referenced_item_id``;
    - a point id counts only when it was rendered this turn
      (``deps.open_point_ids``); at most :data:`MAX_COMPLETION_POINTS` stay;
    - a ``recall_refs`` id counts only when ``<cited_refs>`` showed it this turn
      (``deps.prior_refs``), written as the model may write it («WI-2:3») and
      kept canonical («WI-2·3»); one per source, at most :data:`MAX_RECALL_REFS`
      (D24);
    - no report kept → no points, no recalled sources;
    - the flag off for this user → all cleared.

    A «بحث شامل» plan, and every plain :class:`PlannerDecision` (the flag off, or
    a «بحث شامل» run as one search — D15: a completion is always one search),
    carry no such fields and come back as they are. Never raises: on a failure
    both lists are cleared, which is an ordinary search.
    """
    if _is_extended_plan(decision) or not isinstance(decision, SupplementaryPlannerDecision):
        return decision
    raw_aliases = list(decision.supplements or [])
    raw_points = list(decision.completion_points or [])
    raw_refs = list(decision.recall_refs or [])
    aliases: list[str] = []
    item_ids: list[str] = []
    points: list[str] = []
    refs: list[str] = []
    try:
        if getattr(deps, "supplementary_on", False):
            shown = {
                int(p.wi_seq): str(p.item_id)
                for p in getattr(deps, "prior_searches", None) or []
                if getattr(p, "wi_seq", None) is not None and getattr(p, "item_id", None)
            }
            seq_of_item = {item: seq for seq, item in shown.items()}
            for raw in raw_aliases:
                text = str(raw or "").strip()
                match = _WI_ALIAS_RE.match(text)
                if match:
                    seq = int(match.group(1))
                else:
                    seq = seq_of_item.get(text) if _UUID_RE.match(text) else None
                alias = f"WI-{seq}"
                if seq not in shown or alias in aliases:
                    continue
                aliases.append(alias)
                item_ids.append(shown[seq])
                if len(aliases) == MAX_SUPPLEMENTS:
                    break
        if aliases:
            known = {str(i).upper() for i in getattr(deps, "open_point_ids", None) or ()}
            for raw in raw_points:
                point = str(raw or "").strip().upper()
                if point in known and point not in points:
                    points.append(point)
                    if len(points) == MAX_COMPLETION_POINTS:
                        break
            from agents.deep_search_v4.supplementary.recall import parse_ref_id

            shown_refs = getattr(deps, "prior_refs", None) or {}
            sources: set[str] = set()
            for raw in raw_refs:
                ref = shown_refs.get(parse_ref_id(raw) or "")
                if ref is None or ref.ref_id in sources:
                    continue
                sources.add(ref.ref_id)
                refs.append(ref.id)
                if len(refs) == MAX_RECALL_REFS:
                    break
    except Exception as exc:  # noqa: BLE001 - a completion is never worth the turn
        logger.warning("planner: supplements not settled (%s); ordinary search", type(exc).__name__)
        aliases, item_ids, points, refs = [], [], [], []
    if aliases != raw_aliases or points != raw_points or refs != raw_refs:
        logger.info(
            "planner: supplements settled %d→%d, completion_points %d→%d, recall_refs %d→%d",
            len(raw_aliases), len(aliases), len(raw_points), len(points),
            len(raw_refs), len(refs),
        )
    decision.supplements = aliases
    decision.completion_points = points
    decision.recall_refs = refs
    decision.supplement_item_ids = item_ids
    try:
        _span = _logfire.current_span()
        if _span is not None:
            _span.set_attributes({
                "planner.supplements": aliases,
                "planner.completion_points": points,
                "planner.recall_refs": refs,
            })
    except Exception:
        pass
    return decision


async def _run_planner_turn(
    describe_query: str,
    deps: PlannerDeps,
    decision: PlannerDecision | None = None,
    *,
    run_retrieval: Callable | None = None,
    pinned: PinnedPlan | None = None,
) -> PlannerTurnResult:
    """Run the planner-driven loop for one turn.

    Args:
        describe_query: the user's query (raw text). Renamed from ``briefing``
            in Phase C of the redesign — mechanical rename only.
        deps: phase 1-3 runtime deps — built fresh by ``build_planner_deps``.
            Phase C: deps now carry the comprehension surface (case_brief,
            recent_messages, prior_searches, attached_items) AND user_id /
            conversation_id; the decider's dynamic instructions read these.
        decision: when supplied (resume path) phase 1 is skipped; when ``None``
            (fresh dispatch) phase 1 runs and may pause via ``ask_user``.
        run_retrieval: optional injected retrieval coroutine — for tests. When
            ``None`` the real ``run_retrieval`` is lazy-imported.
        pinned: the headless editorial pin (``blog_subjects.md`` §5), or
            ``None`` for every in-app turn.

    Returns:
        :class:`PlannerTurnResult` — ``kind="completed"`` or ``kind="paused"``.
        Never raises. ⚠ With ``pinned.headless`` set it can never return
        ``kind="paused"`` at all: there is no user to answer the question.
    """
    query = describe_query or ""
    _decider_result: Any = None  # captured in phase 1 for the planner ledger row

    # ── PHASE 1 — decide ───────────────────────────────────────────────────
    if decision is None:
        from pydantic_ai import DeferredToolRequests  # lazy — pydantic_ai dep

        t0 = time.perf_counter()
        # Not on a headless run: nobody is there to answer the review.
        deps.review_required = (
            len(query.strip()) >= LONG_MESSAGE_REVIEW_MIN_CHARS
            and (pinned is None or not pinned.headless)
        )
        try:
            # The extra argument is passed only when Completion Search is on for
            # this user, so with the flag off this is today's call, unchanged.
            # «البحث التكميلي» follows the same rule.
            sup_kw = {"supplementary": True} if getattr(deps, "supplementary_on", False) else {}
            if getattr(deps, "one_planner", False):
                # The one planner on V4.1 (ONE_PLANNER_ENABLED): may also end in a
                # «بحث شامل» plan when the turn's offer is available.
                decider = create_planner_decider(
                    model_override=deps.model_override,
                    completion_search=bool(getattr(deps, "completion_search", False)),
                    one_planner=True,
                    extended=getattr(deps, "extended_offer", None),
                    **sup_kw,
                )
            elif getattr(deps, "completion_search", False):
                decider = create_planner_decider(
                    model_override=deps.model_override, completion_search=True, **sup_kw,
                )
            else:
                decider = create_planner_decider(model_override=deps.model_override, **sup_kw)
            # Phase C: decider's deps_type flipped from None → PlannerDeps.
            # Pass deps so the dynamic instructions render comprehension blocks
            # AND unfold_workspace_item has supabase/user_id/conversation_id.
            result = await decider.run(
                build_decider_user_message(query),
                deps=deps,
                usage_limits=PLANNER_DECIDER_LIMITS,
            )
            output = result.output
        except Exception as exc:  # phase 1 raised → safe default (§9)
            logger.warning(
                "planner: phase-1 decider raised (%s); using default decision",
                exc, exc_info=True,
            )
            emit(deps, {"event": EVENT_ERROR, "phase": "decide", "error": str(exc)})
            decision = _default_decision(type(exc).__name__)
        else:
            if isinstance(output, DeferredToolRequests):
                # Normal pause — NOT a failure. Hand back to the orchestrator.
                emit(deps, {"event": EVENT_PAUSED})
                # Persist any articles fetched before the pause as their package.
                flush_statute_package(deps)
                # Bill the decider call that asked the question. (The orchestrator
                # also emits on the pause path for the resume-decider case; this
                # covers the fresh phase-1 pause. Same label → sums in SQL.)
                _emit_planner_ledger(result, slot=_decider_slot(deps))
                if pinned is None or not pinned.headless:
                    logger.info("planner: phase-1 paused via ask_user")
                    return PlannerTurnResult(
                        kind="paused", planner_result=result, deferred=output,
                    )
                # ── Headless: a pause has no user to answer it (§5) ─────────
                # `ask_user` is registered unconditionally on the decider and
                # the prompt urges it for a vague query, an unattributed body,
                # an article number with no named نظام. In an editorial job
                # there is nobody to reply, so the run would sit paused until
                # `catchup_stuck_jobs` reaps it. A blog generated from the
                # default plan is a worse blog; a job stranded for an hour is no
                # blog at all — and the `confidence` gate still catches a
                # genuinely under-served article before it publishes.
                logger.warning(
                    "planner: phase-1 paused via ask_user on a HEADLESS run — "
                    "no user can answer it; falling back to the default decision"
                )
                emit(deps, {
                    "event": EVENT_ERROR,
                    "phase": "decide",
                    "error": EDITORIAL_PAUSE_REASON,
                })
                decision = _default_decision(EDITORIAL_PAUSE_REASON)
                # `result` is the PAUSED run; it was billed just above and holds
                # no PlannerDecision, so it must NOT ride into the phase-3
                # ledger call as `_decider_result` (that would double-bill it).
                _decided_payload = {
                    "event": EVENT_DECIDED,
                    "mode": decision.mode,
                    "support": decision.support,
                    "planner_brief_chars": 0,
                    "context_labels": [],
                    "workspace_reads_count": _count_workspace_reads(deps._events),
                    "ask_user_invoked": True,
                    "headless_pause_converted": True,
                    "duration_s": round(time.perf_counter() - t0, 3),
                }
                emit(deps, _decided_payload)
                try:
                    _span = _logfire.current_span()
                    if _span is not None:
                        _span.set_attributes({
                            "planner.mode": decision.mode,
                            "planner.support": decision.support,
                            "planner.ask_user_invoked": True,
                            "planner.headless_pause_converted": True,
                        })
                except Exception:
                    pass
            elif _is_extended_plan(output):
                # The one planner planned «بحث شامل» (.claude/plans/one_planner.md):
                # nothing runs here — the orchestrator turns the plan into a card and
                # the turn pauses on it. Articles fetched this phase are not flushed:
                # the plan's searches run later, on deps of their own.
                _emit_planner_ledger(result, slot=_decider_slot(deps))
                logger.info(
                    "planner: one planner planned «بحث شامل» (%d searches)",
                    len(getattr(output, "requests", []) or []),
                )
                try:
                    _span = _logfire.current_span()
                    if _span is not None:
                        _span.set_attributes({
                            "planner.extended": True,
                            "planner.extended_searches": len(getattr(output, "requests", []) or []),
                        })
                except Exception:
                    pass
                return PlannerTurnResult(
                    kind="extended", planner_result=result, extended_plan=output,
                )
            else:
                # PlannerDecision in hand.
                decision = output
                _decider_result = result
                # A general request goes back to the router to be explored with
                # the user. Before the statute flush: nothing is published for a
                # request that was not searched.
                if getattr(decision, "aborted", False):
                    if getattr(deps, "handback_allowed", False):
                        _emit_planner_ledger(result, slot=_decider_slot(deps))
                        logger.info(
                            "planner: request handed back to the router as too general"
                        )
                        emit(deps, {"event": EVENT_HANDBACK})
                        try:
                            _span = _logfire.current_span()
                            if _span is not None:
                                _span.set_attributes({"planner.handback": True})
                        except Exception:
                            pass
                        return PlannerTurnResult(
                            kind="handback",
                            decision=decision,
                            handback_note=(decision.handback_note or "").strip(),
                        )
                    logger.info(
                        "planner: hand-back not available on this dispatch "
                        "(after_handback=%s); searching",
                        getattr(deps, "after_handback", False),
                    )
                # One statute_package workspace item per search: flush the
                # articles accumulated by fetch_article during this decider phase.
                flush_statute_package(deps)
                if may_revert(decision, deps, pinned):
                    _emit_planner_ledger(result, slot=_decider_slot(deps))
                    logger.info("planner: answer already held, reverting to the analyzer")
                    return PlannerTurnResult(kind="reverted", decision=decision)
                _decided_payload = {
                    "event": EVENT_DECIDED,
                    "mode": decision.mode,
                    "support": decision.support,
                    "planner_brief_chars": len(getattr(decision, "planner_brief", "") or ""),
                    "context_labels": list(getattr(decision, "context_labels", []) or []),
                    "workspace_reads_count": _count_workspace_reads(deps._events),
                    "ask_user_invoked": False,  # paused-branch returned above
                    "duration_s": round(time.perf_counter() - t0, 3),
                }
                emit(deps, _decided_payload)
                # §3.8 observability — surface the EVENT_DECIDED payload as
                # attributes on the active `deep_search.planner` span so
                # dashboards can filter/alert on them. Telemetry must never
                # break the run, hence the broad except.
                try:
                    _span = _logfire.current_span()
                    if _span is not None:
                        _span.set_attributes({
                            "planner.mode": _decided_payload["mode"],
                            "planner.support": _decided_payload["support"],
                            "planner.planner_brief_chars": _decided_payload["planner_brief_chars"],
                            "planner.context_labels": _decided_payload["context_labels"],
                            "planner.workspace_reads_count": _decided_payload["workspace_reads_count"],
                            "planner.ask_user_invoked": _decided_payload["ask_user_invoked"],
                        })
                except Exception:
                    pass
                logger.info(
                    "planner: decided mode=%s support=%s brief_chars=%d labels=%s reads=%d",
                    decision.mode, decision.support,
                    len(getattr(decision, "planner_brief", "") or ""),
                    list(getattr(decision, "context_labels", []) or []),
                    _count_workspace_reads(deps._events),
                )
    else:
        # Resume path — decision already resolved by the orchestrator. The
        # decider's unfold_workspace_item tool-call events (if any) lived on the
        # PRIOR turn's deps; this turn's deps._events is fresh, so the resume
        # read-back records 0 reads (correct — no new reads happened here).
        _decided_payload = {
            "event": EVENT_DECIDED,
            "mode": decision.mode,
            "support": decision.support,
            "planner_brief_chars": len(getattr(decision, "planner_brief", "") or ""),
            "context_labels": list(getattr(decision, "context_labels", []) or []),
            "workspace_reads_count": _count_workspace_reads(deps._events),
            "ask_user_invoked": _ask_user_was_invoked(deps._events),
            "resumed": True,
        }
        emit(deps, _decided_payload)
        # §3.8 — same span-attribute surface on the resume path. Same
        # try/except guard.
        try:
            _span = _logfire.current_span()
            if _span is not None:
                _span.set_attributes({
                    "planner.mode": _decided_payload["mode"],
                    "planner.support": _decided_payload["support"],
                    "planner.planner_brief_chars": _decided_payload["planner_brief_chars"],
                    "planner.context_labels": _decided_payload["context_labels"],
                    "planner.workspace_reads_count": _decided_payload["workspace_reads_count"],
                    "planner.ask_user_invoked": _decided_payload["ask_user_invoked"],
                })
        except Exception:
            pass

    # ── Editorial partial pin — overlay (blog_subjects.md §5) ──────────────
    # `mode` set / `support` null (or the mirror) means phase 1 RAN and whatever
    # marketing supplied is laid over its output. A no-op on both the unpinned
    # row of §5's table (nothing to overlay) and the fully-pinned row (phase 1
    # never ran, so `decision` already IS the pin).
    if pinned is not None and decision is not None and not pinned.is_fully_pinned:
        overlaid = pinned.overlay(decision)
        if overlaid is not decision:
            logger.info(
                "planner: editorial pin overlaid — mode %s→%s support %s→%s",
                decision.mode, overlaid.mode, decision.support, overlaid.support,
            )
            decision = overlaid

    # «البحث التكميلي»: the fresh decision and the one the orchestrator resumed
    # both pass here. No-op on every ordinary decision.
    decision = settle_supplements(decision, deps)
    deps._decision = decision

    # ── PHASE 2 — retrieve ─────────────────────────────────────────────────
    # `editorial=True` no longer changes the aggregator prompt — the editorial
    # twins were deleted and a headless blog job now runs the same mode prompt
    # an in-app turn runs. It is still carried so the flag reaches the config;
    # what it governs lives upstream (the pause conversion, EDITORIAL_PAUSE_REASON).
    # `cap` is the editorial operator's own number (expander_query_cap.md §6).
    # It is read ONLY here and becomes `config.expander_query_cap`, the most
    # sub-queries every included executor's expander may produce. It is
    # orthogonal to the pin table above — a job may pin the cap and nothing
    # else, in which case phase 1 ran normally and only the sub-query ceiling
    # is fixed.
    # ⚠ None (every in-app turn) stays None and leaves this call unchanged —
    # never defaulted to a number, or every job that never asked to be capped
    # would be capped silently.
    config = build_retrieval_config(
        decision,
        editorial=bool(pinned is not None and pinned.editorial),
        cap=pinned.cap if pinned is not None else None,
    )
    # The user's message, exactly as written, is the retrieval query: it flows
    # to the sector_picker, the executors and the aggregator unreworded (owner
    # decision 2026-11-05 — the planner no longer restates). On the resume path
    # the orchestrator has already put the original message, the planner's
    # question and the user's reply into `query` (`compose_resumed_query`).
    # When the message only makes sense with earlier turns («نعم» to a proposal
    # to search), the decider's `request_quotes` — passages matched character
    # for character in the history — go down before it (owner 2026-11-16).
    try:
        retrieval_query = compose_request_query(
            getattr(decision, "request_quotes", None) or [],
            getattr(deps, "recent_messages", None) or [],
            query,
        )
    except Exception:  # never lose the search over the query text
        logger.warning("planner: could not compose the request query", exc_info=True)
        retrieval_query = query
    if retrieval_query != query:
        logger.info(
            "planner: search runs on %d chars of quoted turns + the message",
            len(retrieval_query) - len(query),
        )
    agg_output: "AggregatorOutput | None" = None
    degraded = False
    t1 = time.perf_counter()
    try:
        retrieval_fn = await _resolve_run_retrieval(run_retrieval)
        agg_output = await retrieval_fn(retrieval_query, config, deps)
        deps._agg_output = agg_output
        emit(deps, {
            "event": EVENT_RETRIEVAL_DONE,
            "mode": decision.mode,
            "confidence": getattr(agg_output, "confidence", None),
            "duration_s": round(time.perf_counter() - t1, 3),
        })
    except Exception as exc:  # phase 2 raised → minimal honest response (§9)
        degraded = True
        logger.error(
            "planner: phase-2 retrieval raised (%s); degraded response",
            exc, exc_info=True,
        )
        emit(deps, {"event": EVENT_ERROR, "phase": "retrieve", "error": str(exc)})
        return PlannerTurnResult(
            kind="completed",
            response=_minimal_response(type(exc).__name__),
            decision=decision,
            agg_output=None,
            degraded=True,
            retrieval_query=retrieval_query,
        )

    # ── «أسئلة المتابعة» — the assessor starts beside the responder (§15.4 b) ──
    assessment = _start_assessment(deps, retrieval_query, agg_output)

    # ── PHASE 3 — respond ──────────────────────────────────────────────────
    # Frame the chat summary around the SAME text retrieval ran on. On resume
    # that is the composed original + question + reply, never the bare reply
    # (e.g. «نعم، الاثنين»): a terse <query> against a rich retrieval digest
    # made the responder conclude "couldn't understand" and apologise.
    t2 = time.perf_counter()
    from agents.responder.wiring import responder_unified

    if responder_unified("deep_search"):
        sheet = assessment is not None and _sheet_active(deps)
        turn = await _phase3_unified(
            retrieval_query, deps, agg_output, decision,
            decider_result=_decider_result, t2=t2,
            **({"sheet": True} if sheet else {}),
        )
        _reply_ready(assessment)
        turn.assessment = assessment
        return turn
    try:
        responder = create_planner_responder(model_override=deps.model_override)
        result = await responder.run(
            build_responder_user_message(retrieval_query),
            deps=deps,
            usage_limits=PLANNER_RESPONDER_LIMITS,
        )
        response: PlannerResponse = result.output
        # Belt-and-braces: the output validator already retries/salvages bad
        # chips; re-salvaging is idempotent and guarantees a malformed chip can
        # never reach the orchestrator (chips must never fail the turn).
        _salvaged = salvage_next_steps(response.next_steps, allow_open=False)
        if _salvaged != response.next_steps:
            response.next_steps = _salvaged
            response._next_steps_salvaged = True
        # One combined planner ledger row: decider (this call's fresh phase 1)
        # + responder. On resume, _decider_result is None (the resume decider
        # ran in the orchestrator and is billed there) → responder only.
        _emit_decider_and_responder(deps, _decider_result, result)
        emit(deps, {
            "event": EVENT_RESPONDED,
            # Phase E (§3.8): publish-gate fields replace the dropped
            # `suggested_action` enum. `build_artifact` is the orchestrator's
            # branch input; `referenced_item_id` is the SSE payload for the
            # «referenced_existing_item» event when present.
            "build_artifact": response.build_artifact,
            "referenced_item_id": response.referenced_item_id,
            "duration_s": round(time.perf_counter() - t2, 3),
        })
        # §3.8 observability — surface the EVENT_RESPONDED payload as
        # attributes on the active `deep_search.planner` span. Note
        # `referenced_item_id` is post-coercion (validator on
        # PlannerResponse normalises 'None'/'null'/'' → actual None).
        try:
            _span = _logfire.current_span()
            if _span is not None:
                _span.set_attributes({
                    "planner.build_artifact": response.build_artifact,
                    "planner.referenced_item_id": response.referenced_item_id,
                    "planner.chat_summary_chars": len(response.chat_summary_md or ""),
                    "planner.responder_context_chars": len(
                        render_responder_context(deps)
                    ),
                    "next_steps.count": len(response.next_steps),
                    "next_steps.kinds": [s.kind for s in response.next_steps],
                    "next_steps.salvaged": response._next_steps_salvaged,
                })
        except Exception:
            pass
    except Exception as exc:  # phase 3 raised → reuse the artifact (§9)
        degraded = True
        logger.error(
            "planner: phase-3 responder raised (%s); response from artifact",
            exc, exc_info=True,
        )
        # Responder failed, but the decider ran — still bill it.
        _emit_planner_ledger(_decider_result, slot=_decider_slot(deps))
        emit(deps, {"event": EVENT_ERROR, "phase": "respond", "error": str(exc)})
        response = (
            _response_from_artifact(agg_output)
            if agg_output is not None
            else _minimal_response(type(exc).__name__)
        )

    _reply_ready(assessment)
    return PlannerTurnResult(
        kind="completed",
        response=_with_transition_line(response, agg_output),
        decision=decision,
        agg_output=agg_output,
        degraded=degraded,
        retrieval_query=retrieval_query,
        assessment=assessment,
    )


def _start_assessment(deps: Any, retrieval_query: str, agg_output: Any) -> Any:
    """``deps.on_report_ready(retrieval_query, agg_output)`` — the orchestrator's
    hook that starts the search assessor beside the responder. None when unset or
    it fails; never raises (a turn never fails over its follow-up questions)."""
    hook = getattr(deps, "on_report_ready", None)
    if hook is None or agg_output is None:
        return None
    try:
        return hook(retrieval_query, agg_output)
    except Exception as exc:  # noqa: BLE001
        logger.warning("planner: follow-up assessment not started (%s)", type(exc).__name__)
        return None


def _reply_ready(assessment: Any) -> None:
    """The responder finished: the reply's wait for its questions counts from now."""
    if assessment is not None:
        try:
            assessment.mark_reply_ready()
        except Exception:  # noqa: BLE001
            pass


def _sheet_active(deps: Any) -> bool:
    """The client shows the «أسئلة المتابعة» sheet and the flag is on: the
    responder stops asking (D20)."""
    try:
        from agents.utils.follow_up_flags import follow_up_sheet_active

        return follow_up_sheet_active(getattr(deps, "user_id", ""))
    except Exception:  # noqa: BLE001
        return False


async def _phase3_unified(
    retrieval_query: str,
    deps: PlannerDeps,
    agg_output: "AggregatorOutput",
    decision: PlannerDecision,
    *,
    decider_result: Any,
    t2: float,
    sheet: bool = False,
) -> PlannerTurnResult:
    """Phase 3 when deep_search is on ``RESPONDER_UNIFIED_FAMILIES``.

    Same events, span attributes and failure policy as the old block; the only
    differences are who writes the bubble (the unified responder) and the
    ledger split — the responder records its own ``responder`` row through
    ``run_tracked``, so the ``deep_search.planner`` row carries the decider
    only (no double-billing).
    """
    degraded = False
    follow_up: str | None = None
    basis: str | None = None
    unified: tuple[PlannerResponse, Any] | None = None
    try:
        unified = await _run_unified_responder(
            retrieval_query, deps, agg_output, decision, **({"sheet": True} if sheet else {}),
        )
    except Exception as exc:  # noqa: BLE001 — run_responder never raises; belt-and-braces
        logger.error("planner: unified responder wiring raised (%s)", exc, exc_info=True)
        unified = None
    _emit_planner_ledger(decider_result, slot=_decider_slot(deps))
    if unified is None:
        degraded = True
        logger.error("planner: unified responder failed; response from artifact")
        emit(deps, {"event": EVENT_ERROR, "phase": "respond", "error": "responder_failed"})
        response = _response_from_artifact(agg_output)
    else:
        response, out = unified
        follow_up = getattr(out, "follow_up_question", None)
        basis = getattr(out, "question_basis", None)
        if sheet:
            # D20 — the sheet asks; the responder's own question and its
            # «answer» chips are dropped by code whatever the model wrote.
            follow_up = basis = None
            response.next_steps = [s for s in response.next_steps if getattr(s, "kind", "") != "answer"]
        emit(deps, {
            "event": EVENT_RESPONDED,
            "build_artifact": response.build_artifact,
            "referenced_item_id": response.referenced_item_id,
            "duration_s": round(time.perf_counter() - t2, 3),
        })
        try:
            _span = _logfire.current_span()
            if _span is not None:
                _span.set_attributes({
                    "planner.build_artifact": response.build_artifact,
                    "planner.referenced_item_id": response.referenced_item_id,
                    "planner.chat_summary_chars": len(response.chat_summary_md or ""),
                    "planner.responder": "unified",
                    "planner.router_context": getattr(deps, "router_context", None) is not None,
                    "next_steps.count": len(response.next_steps),
                    "next_steps.kinds": [s.kind for s in response.next_steps],
                    "next_steps.salvaged": response._next_steps_salvaged,
                    "responder.asked_question": bool(follow_up),
                })
        except Exception:
            pass
    return PlannerTurnResult(
        kind="completed",
        response=_with_transition_line(response, agg_output),
        decision=decision,
        agg_output=agg_output,
        degraded=degraded,
        follow_up_question=follow_up,
        question_basis=basis,
        retrieval_query=retrieval_query,
    )


__all__ = ["PlannerTurnResult", "handle_planner_turn", "EDITORIAL_PAUSE_REASON", "settle_supplements"]
