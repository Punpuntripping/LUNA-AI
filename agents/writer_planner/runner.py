"""Turn orchestrator for the writer_planner.

Public entrypoint: :func:`handle_writer_planner_turn`. Called from the
orchestrator's ``_run_writer`` (replaces the legacy direct-writer
invocation per `.claude/plans/writer_planner.md` § Orchestrator wiring
change).

Returns :class:`WriterPlannerTurnResult` — one of ``kind='completed'``
(planner finished; writing executor drafted; row published), ``kind='paused'``
(planner called ``ask_user`` or ``present_plan_for_approval``; orchestrator
must persist the deferred state and surface the question_text to chat), or
``kind='handoff'`` (the reply to a pause was a *different request*; the
orchestrator drops the pause and re-routes it through the router).

Pause-resume contract:
    Fresh dispatch:    handle_writer_planner_turn(major_input, supabase)
    Resume:            handle_writer_planner_turn(major_input, supabase,
                                                  message_history=...,
                                                  deferred_results=...)
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import httpx

from agents.models import MajorAgentInput, SpecialistResult
from agents.utils.tracking import track_stage
from agents.writer import (
    WriterInput,
    build_writer_deps,
    handle_writer_turn,
    publish_writer_result,
)
from agents.writer.models import (
    AnalyzedItem,
    TemplateRef,
    WriterPackage,
    WriterStyle,
    WriterSubtype,
)
from agents.writer.system_templates import get_system_template
from backend.app.services.preferences_service import get_detail_level
from backend.app.services.writer_planner_context import (
    load_template_catalog,
    load_writer_planner_context,
)

from shared.observability import get_logfire

from .agent import WRITER_PLANNER_LIMITS, create_writer_planner_decider
from .deps import WriterPlannerDeps, build_writer_planner_deps
from .models import PlannerDecision, PlannerRole
from .prompts import build_writer_planner_instructions
from .walkers import build_analyzed_items_direct

if TYPE_CHECKING:  # pragma: no cover
    from pydantic_ai import DeferredToolRequests
    from pydantic_ai.messages import ModelMessage
    from supabase import Client as SupabaseClient


logger = logging.getLogger(__name__)
_logfire = get_logfire()


# ---------------------------------------------------------------------------
# Turn-result envelope
# ---------------------------------------------------------------------------


@dataclass
class WriterPlannerTurnResult:
    """What :func:`handle_writer_planner_turn` returns.

    ``kind='completed'`` — the executor drafted + published. ``result`` is the
    SpecialistResult the orchestrator returns to the caller.

    ``kind='paused'`` — the planner's run ended with a DeferredToolRequests.
    ``planner_result`` (raw AgentRunResult) + ``deferred`` carry the pause
    state; ``pause_reason`` is the tool-name-derived value the orchestrator
    writes to ``agent_runs.pause_reason`` (migration 053).

    ``kind='handoff'`` — the planner emitted ``aborted=True`` *on a resume*:
    the user answered its question with a different request. The orchestrator
    drops the pause and re-routes the reply through the router, exactly like
    the deep_search planner's ``PlannerDecision.aborted`` path. Only ever
    returned on the resume leg; a fresh dispatch that aborts still comes back
    ``completed`` with an apology (re-routing there would bounce straight back
    to the router that just dispatched us).
    """

    kind: Literal["completed", "paused", "handoff"]
    # completed
    result: SpecialistResult | None = None
    # paused
    planner_result: Any = None
    deferred: "DeferredToolRequests | None" = None
    pause_reason: Literal["clarify", "approve_plan"] | None = None
    # handoff — the planner's Arabic rationale for giving up (logs/telemetry only;
    # the router re-reads the user's reply itself, it is not shown to the user).
    handoff_reason: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pause_reason_for_tool(tool_name: str) -> Literal["clarify", "approve_plan"]:
    """Map a deferred tool name to the agent_runs.pause_reason value."""
    if tool_name == "present_plan_for_approval":
        return "approve_plan"
    return "clarify"  # default — covers ask_user + any future deferred-with-no-mapping


def _encode_template_titles(titles: list) -> list:
    """Encode قوالبي titles the planner sees (وضع السرية). Passthrough when no
    turn codec is active / masking disabled. Never raises — a hiccup keeps the
    raw title rather than dropping the template from the planner's context.
    """
    from backend.app.services.masking_service import active_codec

    codec = active_codec()
    if codec is None or not titles:
        return titles
    import dataclasses

    out = []
    for t in titles:
        try:
            out.append(dataclasses.replace(t, title=codec.encode(t.title)))
        except Exception:  # noqa: BLE001
            out.append(t)
    return out


def _resolve_decision_aliases(
    decision: PlannerDecision,
    deps: WriterPlannerDeps,
) -> tuple[list[str], dict[str, PlannerRole]]:
    """Convert WI-{seq} aliases on a PlannerDecision into UUIDs.

    The decider emits ``selected_wis`` (list of aliases) and
    ``role_assignments`` keyed by alias. Walkers, DB queries, and
    downstream agents all operate on UUIDs — this helper closes the gap.

    Behaviour:
      - Resolves each alias in ``decision.selected_wis`` via
        ``deps.resolve_wi_alias``.
      - Unknown aliases are dropped from the selection with a warning
        (defense-in-depth — the decider speaks aliases drawn from its
        context, but a stale or hallucinated alias on the final emission
        is dropped here rather than failing the turn).
      - The role map is re-keyed alias → UUID. Aliases without a UUID
        resolution are dropped silently; aliases that resolved to a UUID
        already present in the map (collision) keep the first role seen.

    Returns:
        (selected_uuids, role_assignments_by_uuid) — both ready for the
        walkers' UUID-based signatures.
    """
    selected_uuids: list[str] = []
    seen_uuids: set[str] = set()
    alias_to_uuid: dict[str, str] = {}
    for alias in decision.selected_wis:
        uuid = deps.resolve_wi_alias(alias)
        if uuid is None:
            logger.warning(
                "writer_planner: dropping unresolvable alias %r from "
                "selected_wis (not in conversation alias map)",
                alias,
            )
            continue
        alias_to_uuid[alias] = uuid
        if uuid in seen_uuids:
            # Duplicate after resolution — preserve first occurrence's order.
            continue
        seen_uuids.add(uuid)
        selected_uuids.append(uuid)

    role_map_by_uuid: dict[str, PlannerRole] = {}
    for alias, role in decision.role_assignments.items():
        uuid = alias_to_uuid.get(alias) or deps.resolve_wi_alias(alias)
        if uuid is None:
            logger.warning(
                "writer_planner: dropping role assignment for unresolvable "
                "alias %r (role=%s)",
                alias, role,
            )
            continue
        # First role wins on collision.
        role_map_by_uuid.setdefault(uuid, role)

    return selected_uuids, role_map_by_uuid


async def _build_writer_planner_deps_from_input(
    major_input: MajorAgentInput,
    supabase: "SupabaseClient",
    http_client: httpx.AsyncClient,
    *,
    assistant_message_id: str | None = None,
) -> WriterPlannerDeps:
    """Hydrate WriterPlannerDeps from MajorAgentInput + DB loaders.

    Loads conversation-scope prior_artifacts via writer_planner_context. The
    style fields fall back to user_preferences (detail_level). Never raises:
    a missing prior_artifacts load returns [].

    ``assistant_message_id`` is threaded onto ``WriterPlannerDeps.message_id``
    and downstream to ``publish_writer_result`` so the produced
    workspace_item gets ``message_id`` populated (chat ↔ artifact linkage).
    """
    # Style: detail_level from user_preferences; tone defaults to 'formal' (v1).
    try:
        detail_level = get_detail_level(supabase, major_input.user_id)
    except Exception:
        logger.warning(
            "writer_planner: get_detail_level failed; defaulting to 'medium'",
            exc_info=True,
        )
        detail_level = "medium"
    style = WriterStyle(detail_level=detail_level, tone="formal")  # type: ignore[arg-type]

    prior_artifacts = await load_writer_planner_context(
        supabase=supabase,
        user_id=major_input.user_id,
        conversation_id=major_input.conversation_id,
    )

    # Template catalog — the user's own قوالب (خاص) + our general ones (عام) the
    # user has not hidden. Passive context (titles + labels only; the runner
    # fetches the chosen body later). Never raises (returns []).
    user_templates = await load_template_catalog(
        supabase=supabase,
        user_id=major_input.user_id,
    )
    # وضع السرية: the planner reads these titles in its <templates_catalog> block —
    # encode identifiers/emails in each so the planner LLM never sees raw PII.
    # The TPL-{n} alias / template_id the planner selects by is untouched, so
    # resolution is unaffected; the body is fetched + masked later at the writer
    # prompt. Persist of any minted fakes happens before the planner agent.run.
    user_templates = _encode_template_titles(user_templates)

    return build_writer_planner_deps(
        supabase=supabase,
        http_client=http_client,
        user_id=major_input.user_id,
        conversation_id=major_input.conversation_id,
        message_id=assistant_message_id,
        turn_number=0,    # incremented across resumes by orchestrator if needed
        intent=major_input.describe_query,
        recent_messages=list(major_input.recent_messages),
        case_brief=None,  # v1 — placeholder; case_brief loader is in a separate plan
        # Conversation compaction back-story. Already encoded with the turn codec
        # by the orchestrator (fresh dispatch inherits load_router_context's
        # encode; the resume paths encode in _load_compaction_summary), so it is
        # forwarded verbatim — see WriterPlannerDeps.compaction_summary_md.
        compaction_summary_md=major_input.compaction_summary_md,
        # Same contract as the compaction summary, on every entry: forwarded verbatim.
        conversation_memory_md=major_input.conversation_memory_md,
        attached_items=list(major_input.attached_items),
        prior_artifacts=prior_artifacts,
        user_templates=user_templates,
        style=style,
    )


def _sole_system_template_for(deps: WriterPlannerDeps, subtype: str) -> str | None:
    """The id of the ONLY visible system template for ``subtype``, else None."""
    ids = [
        t.template_id for t in deps.user_templates
        if getattr(t, "scope", "user") == "system" and getattr(t, "subtype", None) == subtype
    ]
    return ids[0] if len(ids) == 1 else None


async def _fetch_chosen_template(
    deps: WriterPlannerDeps,
    template_id: str,
) -> "TemplateRef | None":
    """Fetch a template's body + labels → TemplateRef.

    A قالب عام (system template id) comes from the repo file; anything else is a
    قالب خاص row scoped to deps.user_id. Returns None on any miss / error — the
    executor's prompt covers the no-template path, so a failed fetch degrades to
    "draft without a template" rather than failing the turn.
    """
    system = get_system_template(template_id)
    if system is not None:
        return TemplateRef(
            template_id=system.template_id,
            template_type=system.subtype,
            title=system.title,
            body_md=system.body_md,
            scope="system",
            court=system.court,
            sources=list(system.sources),
        )
    try:
        res = (
            deps.supabase
            .table("user_templates")
            .select("template_id, title, content_md")
            .eq("template_id", template_id)
            .eq("user_id", deps.user_id)
            .is_("deleted_at", None)
            .limit(1)
            .execute()
        )
    except Exception:
        logger.warning(
            "writer_planner: fetch chosen template failed id=%s",
            template_id, exc_info=True,
        )
        return None
    rows = getattr(res, "data", None) or []
    if not rows:
        return None
    row = rows[0]
    return TemplateRef(
        template_id=str(row.get("template_id") or template_id),
        title=str(row.get("title") or ""),
        body_md=str(row.get("content_md") or ""),
    )


#: First lines of the pinned-texts source: what it is and how a document uses it.
#: The writer's own rules already allow citing what sits in <sources>; this says how.
PINNED_SOURCE_NOTE_AR = (
    "هذه نصوص رسمية من مكتبة ريحان ثُبّتت لهذه الصياغة بنصها الكامل. "
    "عند الاستشهاد بها يُذكر النص باسمه (مثل: المادة 77 من نظام العمل) ويُنقل حرفيًا عند الاقتباس. "
    "ليست مرفقًا من مرفقات المستخدم ولا مرجعًا مرقّمًا."
)


def _pinned_card_events(deps: WriterPlannerDeps) -> list[dict]:
    """The «النصوص المثبّتة» card events of this leg, so the chat shows the card."""
    if not getattr(deps, "completion_search", False):
        return []
    try:
        from agents.tool_repository.completion_search_tool import card_events

        return card_events(deps)
    except Exception:  # noqa: BLE001
        return []


async def _add_pinned_texts(package: WriterPackage, deps: WriterPlannerDeps, result: Any) -> None:
    """Append the run's pinned official texts to ``package`` as one ``source`` item.

    The item is the conversation's «النصوص المثبّتة» card (so it has a ``WI-N``
    handle), but its body is only what THIS run pinned, in full. When the planner
    picked the card as well, it stays one item: this run's texts in full, then the
    card's other texts as the card shows them — never the same text twice. Never
    raises: a draft without the extra source is better than no draft.
    """
    if not getattr(deps, "completion_search", False):
        return
    try:
        from agents.tool_repository.completion_search_tool import collect_turn_pins, render_pins_block
        from shared.workspace.pinned_texts import KIND, TITLE_AR, fill_draft_status, render_card

        pins = await collect_turn_pins(deps, result.all_messages())
        body = render_pins_block(pins)
        if not body:
            return
        marker, _, sections = body.partition("\n\n")
        body = f"{marker}\n{PINNED_SOURCE_NOTE_AR}\n\n{sections}"
        rows = (
            deps.supabase.table("workspace_items").select("item_id,wi_seq,metadata")
            .eq("conversation_id", deps.conversation_id).eq("user_id", deps.user_id).eq("kind", KIND)
            .is_("deleted_at", "null").limit(1).execute().data or []
        )
        card = rows[0] if rows else {}
        card_id = str(card.get("item_id") or "")
        picked = next((i for i in package.analyzed_items if card_id and i.item_id == card_id), None)
        if picked is not None:
            pinned = {str(p.get("key") or "") for p in pins}
            meta = card.get("metadata") if isinstance(card.get("metadata"), dict) else {}
            others = [
                e for e in meta.get("entries") or []
                if isinstance(e, dict) and str(e.get("key") or "") not in pinned
            ]
            if others:
                # An entry pinned before 2026-12-15 carries no draft line: read it again.
                others = fill_draft_status(deps.supabase, others)
                body = f"{body}\n\n{render_card(others)}"
            picked.body_md = body
            picked.word_count_before = picked.word_count_after = len(body.split())
            return
        words = len(body.split())
        package.analyzed_items.append(AnalyzedItem(
            item_id=str(card.get("item_id") or "pinned-texts"),
            wi_seq=card.get("wi_seq"),
            title=TITLE_AR,
            kind=KIND,
            role="source",
            need="full",
            body_md=body,
            word_count_before=words,
            word_count_after=words,
        ))
    except Exception:  # noqa: BLE001
        logger.warning("writer_planner: could not add the pinned texts to the package", exc_info=True)


async def _build_package_from_decision(
    decision: PlannerDecision,
    deps: WriterPlannerDeps,
    *,
    selected_uuids: list[str],
    role_assignments_by_uuid: dict[str, PlannerRole],
    templates: list[TemplateRef] | None = None,
) -> WriterPackage:
    """Assemble a WriterPackage from a finalized PlannerDecision + deps.

    One deterministic path: ``build_analyzed_items_direct`` fetches the full
    ``content_md`` (plus the used-reference manifest for refs-family items)
    for every selected WI and builds ``need='full'`` AnalyzedItems. The old
    analyzer verdict-walk branch was removed — the planner inspects content
    live via ``unfold_workspace_item`` during its run, so no triage state has
    to survive the pause boundary.

    ``selected_uuids`` and ``role_assignments_by_uuid`` are the
    alias-resolver's outputs — the walker operates on UUIDs end-to-end (DB
    queries). The aliases the planner emitted in ``decision.selected_wis``
    are decoupled from the walker surface at this seam.

    templates: optional pre-fetched TemplateRef list — the قوالبي template the
    planner chose (resolved from a ``TPL-{n}`` alias and fetched by the caller).
    Empty when the planner picked no template, or when the user attached a
    role='template' item this turn (that rides in analyzed_items instead).
    """
    analyzed = await build_analyzed_items_direct(
        selected_ids=selected_uuids,
        role_assignments=role_assignments_by_uuid,
        deps=deps,
    )

    return WriterPackage(
        intent_ar=decision.intent_ar,
        subtype=decision.subtype,
        edit_mode=decision.edit_mode,
        plan_md=decision.plan_md,
        parties=list(decision.parties),
        analyzed_items=analyzed,
        templates=list(templates or []),
        style=deps.style,
    )


def _aborted_result(decision: PlannerDecision) -> SpecialistResult:
    """Return a SpecialistResult for the rare aborted path (off-script reply)."""
    return SpecialistResult(
        output_item_id=None,
        chat_summary=(
            decision.rationale
            or "تعذّر بناء خطّة كتابة من ردّك الأخير. حاول إعادة الصياغة بمعطيات أوضح."
        ),
        key_findings=[],
        sse_events=[],
        model_used="writer_planner_decider",
        tokens_in=0,
        tokens_out=0,
        per_phase_stats={},
    )


WRITER_PAID_ONLY_REPLY_AR = (
    "كتابة المستند متاحة في الباقات المدفوعة. هذه خطة المستند كما أعددتها "
    "لك، وعند الاشتراك في إحدى الباقات المدفوعة أطلب الكتابة مرة أخرى "
    "لأكتبه لك كاملاً."
)


def _paid_only_result(decision: PlannerDecision, access: Any) -> SpecialistResult:
    """The reply for a draft the paid-only gate refused: the planner's plan
    (the part these plans keep) under the upgrade line, plus the
    ``paid_feature_gated`` event for the client's upgrade offer."""
    plan_md = (decision.plan_md or "").strip()
    summary = WRITER_PAID_ONLY_REPLY_AR + (f"\n\n{plan_md}" if plan_md else "")
    return SpecialistResult(
        output_item_id=None,
        chat_summary=summary,
        key_findings=[],
        sse_events=[{"type": "paid_feature_gated", **access.event_payload("writer")}],
        model_used="writer_paid_only",
        tokens_in=0,
        tokens_out=0,
        per_phase_stats={"paid_only": True},
    )


# ---------------------------------------------------------------------------
# Public entrypoint
# ---------------------------------------------------------------------------


async def handle_writer_planner_turn(
    major_input: MajorAgentInput,
    supabase: "SupabaseClient",
    *,
    message_history: "list[ModelMessage] | None" = None,
    deferred_results: Any = None,
    subtype_hint: str | None = None,
    assistant_message_id: str | None = None,
) -> WriterPlannerTurnResult:
    """Run one writer_planner turn — fresh dispatch OR resume.

    Args:
        major_input: Router-emitted MajorAgentInput (describe_query +
            attached_items + recent_messages + user/conversation ids).
        supabase: Sync Supabase client.
        message_history: Set on RESUME. The orchestrator loads
            ``agent_runs.message_history`` (bytes) and passes the deserialized
            ModelMessage list. None for fresh dispatches.
        deferred_results: Set on RESUME. The user's reply wrapped in a
            DeferredToolResults({tool_call_id: reply}) by the orchestrator.
        subtype_hint: Optional hint from the router (e.g. ``'contract'``).
            Currently unused — the planner derives subtype from the
            intent. Accepted for forward-compat with orchestrator wiring.
        assistant_message_id: FK to the assistant-message placeholder
            allocated by message_service. Threaded to
            ``WriterPlannerDeps.message_id`` and to the publisher's
            ``WriterInput.message_id`` so the published workspace_item
            carries the message_id linkage. ``None`` is tolerated (the row
            then publishes with NULL — same behavior as pre-Phase-3, kept
            for legacy / standalone-script entry points).

    Returns:
        WriterPlannerTurnResult.
    """
    t0 = time.perf_counter()
    _ = subtype_hint  # forward-compat; the decider picks subtype itself

    async with httpx.AsyncClient(timeout=60.0) as http_client:
        # --- 1. Hydrate deps ----------------------------------------------
        deps = await _build_writer_planner_deps_from_input(
            major_input, supabase, http_client,
            assistant_message_id=assistant_message_id,
        )

        # --- 2. Run agent (fresh or resume) -------------------------------
        # The argument is passed only when Completion Search is on for this
        # user, so with the flag off this is today's call, unchanged.
        agent = (
            create_writer_planner_decider(completion_search=True)
            if getattr(deps, "completion_search", False)
            else create_writer_planner_decider()
        )
        run_kwargs: dict[str, Any] = {
            "deps": deps,
            "usage_limits": WRITER_PLANNER_LIMITS,
        }
        if message_history is not None:
            run_kwargs["message_history"] = message_history
        if deferred_results is not None:
            run_kwargs["deferred_tool_results"] = deferred_results

        # Fresh dispatch sends the user prompt; resume relies on history.
        user_prompt = major_input.describe_query if message_history is None else None

        # وضع السرية: the dynamic instructions render <attached_items> +
        # <prior_artifacts> (title + summary) through the active turn codec — the
        # proven turn-2..4 eager-summary leak surface. That render runs INSIDE
        # agent.run (too late to persist), so pre-mint the fakes here by rendering
        # once (build_writer_planner_instructions is pure — the in-run render
        # produces the identical encoded prompt, encode being idempotent).
        from backend.app.services.masking_service import (
            active_codec as _active_codec,
            persist_new_mappings as _persist_new_mappings,
        )
        if _active_codec() is not None:
            try:
                build_writer_planner_instructions(deps)
            except Exception:  # noqa: BLE001
                logger.debug(
                    "writer_planner: instruction pre-mint render failed", exc_info=True
                )
        # Flush any fakes minted above (attached/prior render) AND while encoding
        # the قوالبي titles (deps.user_templates) BEFORE the planner LLM reads them —
        # a fresh-process resume reloads the codec from DB. Delta-only + no-op when
        # disabled.
        _persist_new_mappings(supabase, major_input.user_id, _active_codec())

        # writer.plan span covers ONLY the planner-decider run; the executor
        # (writer.execute) and publish (publish.workspace_item) get their own
        # spans downstream.
        with track_stage(
            "writer.plan",
            conversation_id=major_input.conversation_id,
            case_id=major_input.case_id,
            agent_family="writing",
            input_obj=deps,
            resumed=message_history is not None,
        ) as _t:
            try:
                result = await agent.run(user_prompt, **run_kwargs) if user_prompt else await agent.run(**run_kwargs)
            except Exception as exc:
                logger.exception("writer_planner: agent.run() raised — %s", exc)
                _t.set(error=str(exc))
                _t.set_outcome("error")
                # Degraded fallback: surface a chat-level error instead of crashing.
                return WriterPlannerTurnResult(
                    kind="completed",
                    result=SpecialistResult(
                        output_item_id=None,
                        chat_summary=(
                            "حدث خطأ أثناء التخطيط للكتابة. حاول إعادة الطلب بعد قليل."
                        ),
                        key_findings=[],
                        sse_events=[],
                        model_used="writer_planner_decider",
                        tokens_in=0,
                        tokens_out=0,
                        per_phase_stats={"error": str(exc)},
                    ),
                )
            _t.record_run(result, slot="writer_planner_decider")

        output = result.output

        # --- 3. Pause branch ---------------------------------------------
        # Lazy import — DeferredToolRequests is from pydantic_ai which the
        # type-check block also references.
        from pydantic_ai import DeferredToolRequests

        if isinstance(output, DeferredToolRequests):
            # Determine pause_reason from the (single) deferred tool call.
            tool_name = ""
            calls = getattr(output, "calls", None) or []
            if calls:
                tool_name = str(getattr(calls[0], "tool_name", "") or "")
            pause_reason = _pause_reason_for_tool(tool_name)
            logger.info(
                "writer_planner: paused (tool=%s pause_reason=%s present_count=%d)",
                tool_name, pause_reason, deps.present_count,
            )
            return WriterPlannerTurnResult(
                kind="paused",
                planner_result=result,
                deferred=output,
                pause_reason=pause_reason,
            )

        # --- 4. Final decision ------------------------------------------
        if not isinstance(output, PlannerDecision):
            logger.error(
                "writer_planner: unexpected output type %r — degrading",
                type(output).__name__,
            )
            return WriterPlannerTurnResult(
                kind="completed",
                result=SpecialistResult(
                    output_item_id=None,
                    chat_summary="تعذّر إكمال التخطيط للكتابة في هذه المحاولة.",
                    key_findings=[],
                    sse_events=[],
                    model_used="writer_planner_decider",
                    tokens_in=0,
                    tokens_out=0,
                    per_phase_stats={},
                ),
            )

        decision = output

        if decision.aborted:
            # On a RESUME, aborted means "the reply was a different request" —
            # hand the turn back to the router so the user's actual ask reaches
            # whichever family owns it (search, lookup, a plain answer). This is
            # the writer-side twin of the deep_search planner's aborted path
            # (orchestrator ``_resume_major_agent_inner`` → ``_route``); without
            # it a mid-pause digression dead-ended in an apology, because the
            # only thing a paused writing run could do with a reply was try to
            # draft from it.
            #
            # On a FRESH dispatch there is nothing to hand back to: the router
            # chose `writing` microseconds ago, so re-routing the same message
            # would bounce straight back here. Keep the apology there.
            if message_history is not None:
                logger.info(
                    "writer_planner: decision.aborted=True on resume — handing "
                    "the turn back to the router (reason=%s)",
                    (decision.rationale or "")[:160] or "unspecified",
                )
                return WriterPlannerTurnResult(
                    kind="handoff",
                    handoff_reason=decision.rationale or None,
                )
            logger.info(
                "writer_planner: decision.aborted=True — surfacing rationale to chat"
            )
            return WriterPlannerTurnResult(
                kind="completed",
                result=_aborted_result(decision),
            )

        # --- 4b. Paid-only gate (owner 2026-11-25) -----------------------
        # Writing the document belongs to the paid plans. A free or marketing_*
        # user still gets the planner's plan; the executor (the costly step)
        # never runs for them. Fails open inside paid_feature_access.
        from shared.quota import paid_feature_access

        access = await paid_feature_access(supabase, major_input.user_id)
        if not access.allowed:
            logger.info(
                "writer_planner: paid-only gate refused the draft (plan=%s)",
                access.plan_id,
            )
            return WriterPlannerTurnResult(
                kind="completed",
                result=_paid_only_result(decision, access),
            )

        # --- 5. Resolve WI-{seq} aliases → UUIDs (alias protocol) --------
        # The decider speaks aliases (selected_wis is list[WI-{seq}],
        # role_assignments is dict[WI-{seq}, role]); walkers + DB queries
        # speak UUIDs. Defensive resolution at this seam — a stale or
        # hallucinated alias on the final emission is dropped here rather
        # than failing the turn.
        selected_uuids, role_map_by_uuid = _resolve_decision_aliases(
            decision, deps
        )
        logger.info(
            "writer_planner: resolved %d/%d selected aliases → UUIDs",
            len(selected_uuids), len(decision.selected_wis),
        )

        # --- 5b. Resolve the chosen template (A2: attached template wins) -----
        # When the user attached a role='template' item THIS turn it rides in
        # analyzed_items and takes precedence — ignore any chosen_template.
        chosen_template_ref: TemplateRef | None = None
        has_attached_template = any(
            r == "template" for r in role_map_by_uuid.values()
        )
        if decision.chosen_template and has_attached_template:
            logger.info(
                "writer_planner: ignoring chosen_template (user attached a "
                "role='template' item this turn — attached wins)"
            )
        elif decision.chosen_template:
            tpl_id = deps.resolve_tpl_alias(decision.chosen_template)
            if tpl_id is None:
                logger.warning(
                    "writer_planner: chosen_template alias %r unresolvable — "
                    "drafting without a library template",
                    decision.chosen_template,
                )
            else:
                chosen_template_ref = await _fetch_chosen_template(deps, tpl_id)
                if chosen_template_ref is None:
                    logger.warning(
                        "writer_planner: chosen_template %s → %s but fetch "
                        "returned nothing — drafting without a library template",
                        decision.chosen_template, tpl_id,
                    )
        elif decision.edit_mode == "fresh":
            # Safety net: the planner named no template, but exactly ONE visible
            # قالب عام exists for this subtype (e.g. memo/default) — use it. When
            # several fit (one per court) only the planner can choose.
            only = _sole_system_template_for(deps, decision.subtype)
            if only is not None:
                chosen_template_ref = await _fetch_chosen_template(deps, only)
                logger.info(
                    "writer_planner: no chosen_template — defaulting to the sole "
                    "system template for subtype=%s", decision.subtype,
                )

        # --- 6. Build WriterPackage from decision ------------------------
        package = await _build_package_from_decision(
            decision,
            deps,
            selected_uuids=selected_uuids,
            role_assignments_by_uuid=role_map_by_uuid,
            templates=[chosen_template_ref] if chosen_template_ref else None,
        )

        # --- 6b. The official texts pinned in this run (completion_search.md §4.4)
        # travel to the writer as ONE extra source. Rebuilt from the run's whole
        # message history, so a text pinned before the plan-approval pause is
        # still there after it. No-op when the flag is off or nothing was pinned.
        await _add_pinned_texts(package, deps, result)

        # --- 7. Run the writing executor on the package ------------------
        from agents.responder.wiring import responder_unified

        _unified_voice = responder_unified("writer")
        exec_deps = build_writer_deps(
            supabase=supabase,
            http_client=http_client,
            conversation_id=major_input.conversation_id,
            case_id=major_input.case_id,
            describe_query=decision.intent_ar,
            task_label=major_input.task_label,
            attached_items=list(major_input.attached_items),
            revising_item_id=(
                package.prior_draft().item_id
                if package.prior_draft()
                else major_input.target_item_id
            ),
            detail_level=deps.style.detail_level,
            tone=deps.style.tone,
            conversation_memory_md=major_input.conversation_memory_md,
            # رسائل الترحيب — set only when this is the user's opening turn, in
            # which case the executor's chat_summary is their first ever reply.
            # Unified responder (plan unified_responder.md §5.3): the greeting
            # moves to the responder, so the executor gets none. The welcome
            # block is the executor's LAST dynamic instruction, so dropping it
            # leaves the cached prefix untouched.
            welcome_instruction=(
                None if _unified_voice else major_input.welcome_instruction
            ),
        )

        # وضع السرية: the writer executor's system prompt is assembled by
        # render_package_for_system_prompt, which encodes the whole package
        # (templates + analyzed sources + plan). That render runs INSIDE agent.run
        # (too late to persist), so pre-mint the fakes here by rendering+encoding
        # once, then persist BEFORE the executor LLM runs (idempotent — the
        # in-run render produces the identical encoded prompt). No-op/passthrough
        # when masking is disabled or no turn codec is active.
        _codec_exec = _active_codec()
        if _codec_exec is not None:
            try:
                from agents.writer.prompts import render_package_for_system_prompt
                # render already applies the encode; calling it here mints the
                # fakes into the shared turn codec.
                render_package_for_system_prompt(package)
            except Exception:  # noqa: BLE001
                logger.debug("writer_planner: package pre-mint render failed", exc_info=True)
            _persist_new_mappings(supabase, major_input.user_id, _codec_exec)

        llm_output = await handle_writer_turn(package, exec_deps)

        # --- 8. Publish ---------------------------------------------------
        # The package path of handle_writer_turn does NOT publish;
        # the planner runner owns publication per § Publisher relocation.
        # Build a WriterInput envelope via from_package for the
        # publisher's input contract.
        publish_input = WriterInput.from_package(  # type: ignore[attr-defined]
            package,
            user_id=major_input.user_id,
            conversation_id=major_input.conversation_id,
            case_id=major_input.case_id,
            message_id=assistant_message_id,
            revising_item_id=exec_deps.revising_item_id,
        )

        try:
            writer_output = await publish_writer_result(
                llm_output, publish_input, exec_deps
            )
        except Exception:
            # The draft completed but persistence failed. Surface a status event
            # + a chat note instead of raising (which would lose the work behind
            # a generic error token). The early return cleanly skips the
            # templates_used event below (it reads writer_output).
            logger.error("writer publish failed", exc_info=True)
            _logfire.error(
                "writer.publish_failed",
                conversation_id=major_input.conversation_id,
            )
            return WriterPlannerTurnResult(
                kind="completed",
                result=SpecialistResult(
                    output_item_id=None,
                    chat_summary="تعذّر حفظ المسودة في مساحة العمل. يرجى إعادة المحاولة.",
                    key_findings=[],
                    sse_events=[{
                        "type": "status",
                        "text": "تعذّر حفظ المسودة في مساحة العمل بعد اكتمال الكتابة.",
                    }],
                    model_used="writer_planner_decider",
                    tokens_in=0,
                    tokens_out=0,
                    per_phase_stats={},
                ),
            )

        duration = time.perf_counter() - t0
        logger.info(
            "writer_planner: completed turn item_id=%s "
            "present=%d items=%d duration=%.2fs",
            writer_output.item_id,
            deps.present_count,
            len(package.analyzed_items),
            duration,
        )

        # «القوالب المستخدمة في الكتابة» — the templates the draft was built on,
        # as recorded on the WI (metadata.templates_used). Always emitted on a
        # fresh draft so the chat can say «لم يُستخدم قالب» when the list is empty.
        sse_events = _pinned_card_events(deps) + list(writer_output.sse_events or [])
        if decision.edit_mode == "fresh":
            sse_events.append({
                "type": "templates_used",
                "item_id": writer_output.item_id,
                "items": list(writer_output.metadata.get("templates_used") or []),
            })

        # --- 9. The voice (unified responder only) ------------------------
        # Old path: the executor's chat_summary passes through. Flagged: the
        # responder writes the bubble from the planner's decision + the
        # executor's product; the executor's chat_summary is ignored (the field
        # stays in its schema until the plan's §9 cleanup).
        chat_summary = writer_output.chat_summary or ""
        next_steps: list = []
        follow_up_question: str | None = None
        question_basis: str | None = None
        if _unified_voice:
            (
                chat_summary, next_steps, follow_up_question, question_basis,
            ) = await _writing_voice(
                major_input=major_input,
                supabase=supabase,
                decision=decision,
                llm_output=llm_output,
                writer_output=writer_output,
                chosen_template_ref=chosen_template_ref,
            )

        return WriterPlannerTurnResult(
            kind="completed",
            result=SpecialistResult(
                output_item_id=writer_output.item_id,
                chat_summary=chat_summary,
                key_findings=list(writer_output.key_findings or []),
                next_steps=next_steps,
                follow_up_question=follow_up_question,
                question_basis=question_basis,
                sse_events=sse_events,
                model_used=writer_output.metadata.get(
                    "model_used", "writer_planner_decider"
                ),
                tokens_in=0,
                tokens_out=0,
                per_phase_stats={
                    "present_count": deps.present_count,
                    "selected_aliases": len(decision.selected_wis),
                    "selected_uuids": len(selected_uuids),
                    "package_items": len(package.analyzed_items),
                },
            ),
        )


#: Unified responder failure line (plan unified_responder.md §5.3) — the
#: executor's key_findings follow it as bullets («النقاط أدناه»).
WRITING_FALLBACK_LINE = "أعددت المسودة في البطاقة المرفقة، وراجع النقاط أدناه."


async def _writing_voice(
    *,
    major_input: MajorAgentInput,
    supabase: Any,
    decision: PlannerDecision,
    llm_output: Any,
    writer_output: Any,
    chosen_template_ref: Any,
) -> tuple[str, list, str | None, str | None]:
    """The bubble of a completed drafting turn, written by the unified responder.

    Returns ``(chat_summary, next_steps, follow_up_question, question_basis)``.
    Never raises: a responder failure yields :data:`WRITING_FALLBACK_LINE`
    (opened with the composed greeting when this turn owed one, so the welcome
    is never burned on an exception), no chips and no question.

    Inputs (§5.3): the planner's ``intent_ar`` / ``plan_md`` /
    ``chosen_template`` / ``parties`` / ``edit_mode`` / ``subtype``; the
    executor's draft, ``notes_ar``, ``confidence``, ``key_findings``; the
    ``[…]`` placeholders the draft left unfilled. وضع السرية: the draft is
    re-assembled from the executor's RAW output (``_assemble_content(llm_output)``
    — the encoded domain the executor wrote in), NOT the decoded
    ``writer_output.content_md``; notes / findings / parties are likewise the
    encoded pipeline values. The responder's text therefore leaves encoded and
    rides the same relay decode the executor's ``chat_summary`` did.

    The «ما تُرفقه» exhibit guide and the ``مرفق n · WI-n`` annotations are
    applied to the responder's summary exactly as the publisher applied them to
    the executor's.
    """
    from agents.responder import ResponderInput, WritingArtifact, run_responder
    from agents.responder.wiring import (
        extract_unfilled_placeholders,
        load_profession_group,
        load_style_profile,
    )
    from agents.writer.publisher import _assemble_content, _chat_summary_with_guide

    exhibits = list((getattr(writer_output, "metadata", None) or {}).get("exhibits") or [])
    try:
        draft_md = _assemble_content(llm_output)
    except Exception:  # noqa: BLE001 — a malformed output must not cost the turn
        draft_md = ""
    template_label = None
    if chosen_template_ref is not None:
        template_label = (
            getattr(chosen_template_ref, "title", None)
            or getattr(chosen_template_ref, "name", None)
            or decision.chosen_template
        )
    elif decision.chosen_template:
        template_label = decision.chosen_template
    if template_label:
        # وضع السرية: a قوالبي title is user text — same encode the planner's
        # template list got (``_encode_template_titles``); passthrough when off.
        try:
            from backend.app.services.masking_service import active_codec

            _codec = active_codec()
            if _codec is not None:
                template_label = _codec.encode(str(template_label))
        except Exception:  # noqa: BLE001
            logger.debug("writer_planner: template title encode failed", exc_info=True)
    artifact = WritingArtifact(
        intent_ar=decision.intent_ar or major_input.describe_query or "",
        title_ar=str(getattr(llm_output, "title_ar", "") or ""),
        draft_md=draft_md,
        subtype=str(getattr(decision, "subtype", "memo") or "memo"),
        edit_mode=str(getattr(decision, "edit_mode", "fresh") or "fresh"),
        plan_md=getattr(decision, "plan_md", "") or "",
        chosen_template=str(template_label) if template_label else None,
        parties=list(getattr(decision, "parties", None) or []),
        notes_ar=[str(n) for n in (getattr(llm_output, "notes_ar", None) or [])],
        confidence=str(getattr(llm_output, "confidence", "medium") or "medium"),
        key_findings=[str(k) for k in (getattr(llm_output, "key_findings", None) or [])],
        unfilled_placeholders=extract_unfilled_placeholders(draft_md),
    )
    out = None
    try:
        out = await run_responder(
            ResponderInput(
                mode="writing",
                artifact=artifact,
                router_context=getattr(major_input, "router_context", None),
                # Headless / resume: the package (intent + plan + draft) is what
                # the executor had — no wider conversation context.
                fallback_context=None,
                # A field of its own: `router_context` is None on a resume leg.
                conversation_memory_md=major_input.conversation_memory_md,
                welcome=getattr(major_input, "welcome", None),
                welcome_instruction=major_input.welcome_instruction,
                profession_group=load_profession_group(supabase, major_input.user_id),
                # P4 — users.user_id (MajorAgentInput.user_id is the users PK).
                style_profile=load_style_profile(supabase, major_input.user_id),
                conversation_id=major_input.conversation_id,
                case_id=major_input.case_id,
            )
        )
    except Exception:  # noqa: BLE001 — run_responder never raises; belt-and-braces
        logger.warning("writer_planner: unified responder wiring raised", exc_info=True)
        out = None

    if out is None:
        logger.warning(
            "writer_planner: unified responder failed for conversation %s — "
            "templated line + key_findings",
            major_input.conversation_id,
        )
        line = WRITING_FALLBACK_LINE
        welcome = getattr(major_input, "welcome", None)
        if welcome is not None:
            try:
                from agents.utils.welcome import compose_opening

                opening = (compose_opening(welcome) or "").strip()
                if opening:
                    line = f"{opening}\n\n{line}"
            except Exception:  # noqa: BLE001
                logger.debug("writer_planner: compose_opening failed", exc_info=True)
        return _chat_summary_with_guide(line, exhibits), [], None, None

    return (
        _chat_summary_with_guide(out.chat_summary_md, exhibits),
        list(out.next_steps),
        out.follow_up_question,
        out.question_basis,
    )


__all__ = [
    "WriterPlannerTurnResult",
    "handle_writer_planner_turn",
    "WRITING_FALLBACK_LINE",
]
