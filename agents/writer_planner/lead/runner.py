"""One turn of the writer planner that owns all writing (writer_lead_drafts.md
§3.3–§3.5b). Used instead of ``handle_writer_planner_turn`` while the feature is on
for the user; the package, publish and reply steps are the ones of that runner.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import httpx

from agents.models import MajorAgentInput, SpecialistResult
from agents.utils.tracking import track_stage
from agents.utils.writer_lead_flags import writer_turn
from agents.writer import WriterInput, build_writer_deps, handle_writer_turn, publish_writer_result
from agents.writer.drafts import DraftLink, draft_event_fields, find_draft, load_threads, thread_of

from .. import runner as base
from ..agent import WRITER_PLANNER_LIMITS
from . import questions as questions_store
from .agent import SLOT, WriterLeadDeps, create_writer_lead, unanswered_row
from .answers import load_answered, render_answered
from .gate import LeadTurn, for_dispatch, resolve_turn
from .models import AskWriterQuestions, WriterJob, WriterLeadDecision
from .prompts import LeadContext, build_lead_instructions
from .session import PendingRequest, WriterSession, save_session

if TYPE_CHECKING:  # pragma: no cover
    from supabase import Client as SupabaseClient

logger = logging.getLogger(__name__)

PLAN_FAILED_AR = "حدث خطأ أثناء التخطيط للكتابة. حاول إعادة الطلب بعد قليل."
WRITE_FAILED_AR = "تعذّر إكمال كتابة المستند هذه المرة، ولم يُحفظ شيء. مسوداتك السابقة كما هي. يرجى إعادة المحاولة بعد قليل."
PAID_ONLY_CHANGE_AR = (
    "تعديل المستندات وكتابتها متاح في الباقات المدفوعة — يمكنك نسخ النص وتعديله بنفسك، "
    "أو الاشتراك في إحدى الباقات المدفوعة."
)
CAP_REACHED_AR = "وصلت إلى الحد الأقصى من المستندات في هذه المحادثة (45). يرجى حذف مستند قبل إنشاء جديد."

Emit = Callable[[dict], None]


def _encode(text: str) -> str:
    from backend.app.services.masking_service import encode_active

    return encode_active(text)


def _real(text: str) -> str:
    from backend.app.services.masking_service import decode_for_persist

    return decode_for_persist(text)


def _store_mappings(supabase: Any, user_id: str) -> None:
    """New masked values are stored before a model reads them."""
    from backend.app.services.masking_service import active_codec, persist_new_mappings

    persist_new_mappings(supabase, user_id, active_codec())


@dataclass
class _Turn:
    """The state one turn carries between its steps."""

    input: MajorAgentInput
    supabase: Any
    message_id: str | None
    user_message_id: str | None
    deps: WriterLeadDeps
    session: WriterSession
    #: The user's words this turn acts on, REAL and in order.
    words: tuple[str, ...]
    emit: Emit

    @property
    def ids(self) -> dict[str, str]:
        return {"user_id": self.input.user_id, "conversation_id": self.input.conversation_id}

    def request_text(self) -> str:
        """Those words as a model reads them."""
        return "\n\n".join(_encode(w) for w in self.words if w.strip())

    def progress(self, phase: str, draft_no: int | None = None) -> None:
        event: dict = {"type": "writer_progress", "phase": phase}
        if draft_no is not None:
            event["draft_no"] = draft_no
        try:
            self.emit(event)
        except Exception:  # noqa: BLE001 — a progress line never costs the turn
            logger.debug("writer lead: progress emit failed", exc_info=True)

    def save(self, **changes: Any) -> None:
        self.session = replace(self.session, **changes)
        save_session(self.supabase, self.session, **self.ids)


def _done(result: SpecialistResult) -> base.WriterPlannerTurnResult:
    return base.WriterPlannerTurnResult(kind="completed", result=result)


def _say(text: str, **kw: Any) -> base.WriterPlannerTurnResult:
    return _done(SpecialistResult(chat_summary=text, model_used=kw.pop("model_used", SLOT), **kw))


# ── the turn ────────────────────────────────────────────────────────────────


async def handle_writer_lead_turn(
    major_input: MajorAgentInput,
    supabase: "SupabaseClient",
    *,
    assistant_message_id: str | None = None,
    user_message_id: str | None = None,
    message_history: Any = None,
    deferred_results: Any = None,
    allow_handback: bool = False,
    emit_sse: Emit | None = None,
    open_points_md: str | None = None,
) -> base.WriterPlannerTurnResult:
    """Decide, then carry out. ``allow_handback``: the planner took this message
    before the router did (it holds the conversation), or it is a reply to a plan.
    ``open_points_md``: thread scores and what each report left open, or None."""
    resumed = message_history is not None
    ids = {"user_id": major_input.user_id, "conversation_id": major_input.conversation_id}
    lead = resolve_turn(supabase, **ids)
    if resumed:
        lead = LeadTurn(lead.session, can_handback=True)
    elif not allow_handback and not lead.pending:
        lead = for_dispatch(lead)

    async with httpx.AsyncClient(timeout=60.0) as http_client:
        turn = await _open_turn(
            major_input, supabase, http_client, lead,
            assistant_message_id=assistant_message_id, user_message_id=user_message_id,
            resumed=resumed, allow_handback=allow_handback or resumed, emit=emit_sse or (lambda _e: None),
            open_points_md=open_points_md,
        )
        turn.progress("planning")
        try:
            result = await _decide(turn, message_history, deferred_results)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("writer lead: the planner run failed — %s", exc)
            return _say(PLAN_FAILED_AR, per_phase_stats={"error": str(exc)})

        output = result.output
        from pydantic_ai import DeferredToolRequests

        if isinstance(output, DeferredToolRequests):
            _answered_by_typing(turn)
            turn.save(pending=PendingRequest(
                request_id=str(uuid.uuid4()), words=turn.words, plan=True, round_id=turn.deps.lead.current_request,
            ))
            return base.WriterPlannerTurnResult(
                kind="paused", planner_result=result, deferred=output, pause_reason="approve_plan",
            )
        if isinstance(output, AskWriterQuestions):
            return await _ask(turn, output)
        return await _carry_out(turn, output, result)


async def _open_turn(
    major_input: MajorAgentInput, supabase: Any, http_client: httpx.AsyncClient, lead: LeadTurn, *,
    assistant_message_id: str | None, user_message_id: str | None, resumed: bool,
    allow_handback: bool, emit: Emit, open_points_md: str | None = None,
) -> _Turn:
    from shared.workspace.preview_lock import resolve_lock_policy

    ids = {"user_id": major_input.user_id, "conversation_id": major_input.conversation_id}
    plain = await base._build_writer_planner_deps_from_input(
        major_input, supabase, http_client, assistant_message_id=assistant_message_id,
    )
    threads = load_threads(supabase, **ids)
    open_id = writer_turn().open_item_id
    context = LeadContext(
        threads=threads,
        open_item_id=open_id if find_draft(threads, open_id) else None,
        session=lead.session,
        pending=lead.pending,
        pending_how=lead.how,
        answered=load_answered(supabase, **ids),
        unanswered=questions_store.load_unanswered(supabase, **ids),
        can_handback=allow_handback and lead.how not in ("sheet", "write_now"),
        plan_settled=resumed or writer_turn().write_now,
        round_id=lead.session.pending.round_id if resumed and lead.session.pending else None,
        open_points_md=open_points_md,
    )
    deps = WriterLeadDeps(
        **{f.name: getattr(plain, f.name) for f in fields(plain)},
        lead=context,
        wi_lock_policy=await resolve_lock_policy(supabase, major_input.user_id),
    )
    # A draft beyond the item list's limit is still in <drafts>, so it must resolve.
    for thread in threads:
        for draft in thread.drafts:
            if draft.wi_seq is not None:
                deps.wi_alias_map.setdefault(draft.wi_seq, draft.item_id)

    message = _real(major_input.describe_query)
    earlier: tuple[str, ...] = ()
    if lead.pending is not None and lead.how != "typed":
        earlier = lead.pending.words
    elif resumed and lead.session.pending is not None and lead.session.pending.plan:
        earlier = lead.session.pending.words
    # A sheet message repeats the questions and answers, which travel on their own.
    words = earlier if lead.how in ("sheet", "write_now") else (*earlier, message)
    return _Turn(
        input=major_input, supabase=supabase, message_id=assistant_message_id,
        user_message_id=user_message_id, deps=deps, session=lead.session, words=words, emit=emit,
    )


async def _decide(turn: _Turn, message_history: Any, deferred_results: Any) -> Any:
    deps = turn.deps
    build_lead_instructions(deps, deps.lead)  # mints the masked values …
    _store_mappings(turn.supabase, turn.input.user_id)  # … and stores them first
    agent = create_writer_lead(completion_search=bool(deps.completion_search))
    kwargs: dict[str, Any] = {"deps": deps, "usage_limits": WRITER_PLANNER_LIMITS}
    if message_history is not None:
        kwargs["message_history"] = message_history
    if deferred_results is not None:
        kwargs["deferred_tool_results"] = deferred_results
    prompt = turn.input.describe_query if message_history is None else None
    with track_stage(
        "writer.plan", conversation_id=turn.input.conversation_id, case_id=turn.input.case_id,
        agent_family="writing", input_obj=deps, resumed=message_history is not None,
    ) as span:
        result = await agent.run(prompt, **kwargs)
        span.record_run(result, slot=SLOT)
    return result


def _answered_by_typing(turn: _Turn) -> None:
    """The typed message answered the open questions: keep it on them, and act on
    the request they were about."""
    ctx = turn.deps.lead
    if ctx.pending is None or ctx.pending_how != "typed":
        return
    message = _real(turn.input.describe_query)
    try:
        questions_store.record_typed_answer(
            turn.supabase, request_id=ctx.pending.request_id, text=message,
            answer_message_id=turn.user_message_id, **turn.ids,
        )
        ctx.answered = load_answered(turn.supabase, **turn.ids)
    except Exception as exc:  # noqa: BLE001 — the message itself still travels in ``words``
        logger.warning("writer lead: typed answer not stored (%s)", type(exc).__name__)
    turn.words = (*ctx.pending.words, message)


def _set_aside(turn: _Turn) -> tuple[PendingRequest, ...]:
    """The requests still waiting once this turn is over."""
    ctx, session = turn.deps.lead, turn.session
    waiting = [r for r in (session.pending, *session.older) if r is not None and not r.plan]
    if ctx.pending is None:
        return tuple(waiting)
    return tuple(r for r in waiting if r.request_id != ctx.pending.request_id)


# ── questions ───────────────────────────────────────────────────────────────

_INTRO_AR = {
    "summarize": "قبل أن ألخّص المستند، أحتاج إجابتك عمّا يلي:",
    "expand": "قبل أن أوسّع المستند، أحتاج إجابتك عمّا يلي:",
    "rewrite": "قبل أن أعيد صياغة المستند، أحتاج إجابتك عمّا يلي:",
    "edit": "قبل أن أعدّل المستند، أحتاج إجابتك عمّا يلي:",
    "new_document": "قبل أن أكتب المستند، أحتاج إجابتك عمّا يلي:",
}


async def _ask(turn: _Turn, out: AskWriterQuestions) -> base.WriterPlannerTurnResult:
    if out.before != "new_document" and (refused := await _paid_only_change(turn)) is not None:
        return refused
    ctx = turn.deps.lead
    older = _set_aside(turn)
    if ctx.pending is not None and ctx.pending_how == "typed":
        older = (ctx.pending, *older)  # a different request; the first one keeps waiting
    show = writer_turn().client_questions and bool(turn.message_id)
    request = PendingRequest(
        request_id=str(uuid.uuid4()), words=turn.words, before=out.before,
        target_item_id=turn.deps.editable_id(out.target_wi),
        asked_at=datetime.now(timezone.utc).isoformat(), plain=not show,
        attached_item_ids=tuple(s.item_id for s in turn.input.attached_items),
    )
    asked = []
    for q in out.questions:
        row = unanswered_row(ctx.unanswered, q.reuse) if q.reuse else None
        asked.append({"reuse": row["question_id"], "row": row} if row else {
            "text": _real(q.text.strip()), "why_open": _real(q.why_open.strip()), "multi": q.multi,
            "options": [{"label": _real(o.label.strip()), "description": _real(o.description.strip())} for o in q.options],
        })
    try:
        rows = questions_store.ask(
            turn.supabase, asked, message_id=turn.message_id, request_id=request.request_id, show=show, **turn.ids,
        )
    except Exception as exc:  # noqa: BLE001 — ask in the reply instead
        logger.error("writer lead: questions not stored (%s), asking as text", type(exc).__name__)
        rows, show = [], False
        request = replace(request, plain=True)
    turn.save(
        held=True, older=older,
        pending=replace(request, question_ids=tuple(str(r["question_id"]) for r in rows)),
    )
    intro = out.intro_ar.strip() or _INTRO_AR[out.before]
    if not show:
        return _say(f"{intro}\n\n{_as_text(asked)}")
    return _done(SpecialistResult(
        chat_summary=intro, model_used=SLOT,
        follow_up_events=[{
            "type": "follow_up_questions", "message_id": turn.message_id,
            "questions": [{k: r[k] for k in _PUBLIC_KEYS if k in r} for r in rows],
            "writer_request": public_request(turn.session.pending, ctx.threads),
        }],
    ))


#: ``why_open`` and the ids of the row's owner never leave the server.
_PUBLIC_KEYS = (
    "question_id", "message_id", "text", "kind", "priority", "options", "document", "seq", "status",
    "asked_by", "multi", "request_id", "created_at",
)


def _as_text(asked: list[dict]) -> str:
    """The questions for a client without the sheet. Encoded like every other reply
    text (the relay decodes it)."""
    lines = []
    for n, q in enumerate(asked, start=1):
        source = q.get("row") or q
        lines.append(f"{n}. {source['text']}")
        lines += [f"   - {o['label']}" for o in source.get("options") or [] if o.get("label")]
    return _encode("\n".join(lines))


def public_request(request: PendingRequest | None, threads: list) -> dict | None:
    """What the sheet shows of the waiting request."""
    if request is None or request.plan:
        return None
    draft = find_draft(threads, request.target_item_id)
    return {
        "request_id": request.request_id, "before": request.before, "asked_at": request.asked_at,
        "item_id": request.target_item_id, "draft_no": draft.no if draft else None,
        "question_ids": list(request.question_ids),
    }


# ── carrying out ────────────────────────────────────────────────────────────


async def _paid_only_change(turn: _Turn) -> base.WriterPlannerTurnResult | None:
    """The refusal for a plan without the writer, else None."""
    from shared.quota import paid_feature_access

    access = await paid_feature_access(turn.supabase, turn.input.user_id)
    if access.allowed:
        return None
    return _say(
        PAID_ONLY_CHANGE_AR, model_used="writer_paid_only", per_phase_stats={"paid_only": True},
        sse_events=[{"type": "paid_feature_gated", **access.event_payload("writer")}],
    )


async def _carry_out(turn: _Turn, d: WriterLeadDecision, result: Any) -> base.WriterPlannerTurnResult:
    if d.action == "handback":
        # The questions, if any, stay open; only the hold ends.
        turn.save(held=False)
        return base.WriterPlannerTurnResult(kind="handoff", handoff_reason=d.rationale or None)
    if d.notes_md is not None:
        turn.session = replace(turn.session, notes_md=_real(d.notes_md.strip()))
    if d.action in ("answer", "open_draft"):
        return _show(turn, d)

    if d.answers_pending:
        _answered_by_typing(turn)
    elif turn.deps.lead.pending_how == "typed":
        turn.deps.lead.pending = None  # a different request: the first keeps waiting
    older = _set_aside(turn)
    if d.action == "write":
        outcome = await _write(turn, d, result)
    elif (refused := await _paid_only_change(turn)) is not None:
        outcome = refused
    elif d.action == "copy_section":
        outcome = _copy(turn, d)
    else:
        outcome = await _change(turn, d)
    item_id = outcome.result.output_item_id if outcome.result else None
    turn.save(held=True, pending=None, older=older, last_item_id=item_id or turn.session.last_item_id)
    return outcome


def _show(turn: _Turn, d: WriterLeadDecision) -> base.WriterPlannerTurnResult:
    draft = find_draft(turn.deps.lead.threads, turn.deps.draft_id(d.target_wi))
    events: list[dict] = []
    reply = d.reply_ar.strip()
    if draft is not None and d.action == "open_draft":
        events.append({"type": "workspace_item_updated", "item_id": draft.item_id, "open": True})
        reply = reply or f"هذه المسودة {draft.no} من «{_encode(draft.title)}»."
    turn.save(held=True, last_item_id=draft.item_id if draft else turn.session.last_item_id)
    return _say(reply, sse_events=events)


def _next_no(turn: _Turn, item_id: str) -> int:
    draft = find_draft(turn.deps.lead.threads, item_id)
    thread = thread_of(turn.deps.lead.threads, draft) if draft else None
    return thread.latest.no + 1 if thread else 1


def _answers(turn: _Turn, *, for_edit: bool = False) -> str:
    """The answers for the writer, the editor and the summarizer (no WI-n)."""
    ctx = turn.deps.lead
    return render_answered(ctx.answered, planner=False, current=ctx.current_request, for_edit=for_edit)


async def _change(turn: _Turn, d: WriterLeadDecision) -> base.WriterPlannerTurnResult:
    """A small change or a summary: the next draft of the same document."""
    item_id = turn.deps.editable_id(d.target_wi)
    assert item_id is not None  # check_decision
    request, answers = turn.request_text(), _answers(turn, for_edit=True)
    _store_mappings(turn.supabase, turn.input.user_id)
    turn.progress("editing" if d.action == "edit" else "summarizing", _next_no(turn, item_id))
    common = {
        "item_id": item_id, "user_message": request, "message_id": turn.message_id,
        "conversation_memory_md": turn.input.conversation_memory_md, "change_label": d.change_label, **turn.ids,
    }
    if d.action == "edit":
        from agents.artifact_editor.drafts import edit_as_draft

        done = await edit_as_draft(
            turn.supabase, task=f"{request}\n\n{answers}" if answers else request,
            planner_note=d.keep_unchanged.strip() or None, **common,
        )
        text = done.result.change_summary
    else:
        from agents.artifact_editor.summarize import run_artifact_summarizer

        done = await run_artifact_summarizer(
            turn.supabase, task=request, as_draft=True, answers_md=answers or None,
            target_chars=d.target_chars, target_words=d.target_words, target_percent=d.target_percent, **common,
        )
        text = "\n".join(t for t in (done.result.change_summary, done.length_line if done.row else "") if t)
    if done.result.assumptions:
        text = f"{text}\n(افتراضات المحرّر: {done.result.assumptions})"
    if not done.row:
        return _say(text)
    return _say(text, output_item_id=str(done.row["item_id"]), sse_events=[_created(done.row)])


def _copy(turn: _Turn, d: WriterLeadDecision) -> base.WriterPlannerTurnResult:
    """Sections of a draft, word for word, as a new document."""
    from agents.artifact_editor.copy_section import copy_section

    if _cap_reached(turn):
        return _say(CAP_REACHED_AR, model_used="cap_rejected")
    item_id = turn.deps.editable_id(d.target_wi)
    assert item_id is not None  # check_decision
    done = copy_section(
        turn.supabase, item_id=item_id, headings=[_real(h) for h in d.copy_headings],
        message_id=turn.message_id, change_label=d.change_label, **turn.ids,
    )
    if done is None:
        return _say("تعذّر نسخ القسم هذه المرة، ولم يتغيّر شيء. اطلبه مرة أخرى.")
    row, names = done
    draft = find_draft(turn.deps.lead.threads, item_id)
    source = f"المسودة {draft.no}" if draft else "المستند"
    what = " و".join(f"«{n}»" for n in names)
    return _say(
        _encode(f"نُسخ {what} من {source} كما هو، حرفاً بحرف، في مستند مستقل. ولم يتغيّر المستند الأصلي."),
        output_item_id=str(row["item_id"]), sse_events=[_created(row)],
    )


def _created(row: dict) -> dict:
    return {
        "type": "workspace_item_created", "item_id": str(row["item_id"]), "kind": row.get("kind"),
        "title": row.get("title") or "", "created_by": "agent",
        "subtype": (row.get("metadata") or {}).get("subtype"), **draft_event_fields(row),
    }


@dataclass
class _Written:
    job: WriterJob
    decision: Any
    llm_output: Any
    output: Any
    template: Any


async def _write(turn: _Turn, d: WriterLeadDecision, result: Any) -> base.WriterPlannerTurnResult:
    """One writer, or two side by side. One failing does not lose the other."""
    from shared.quota import paid_feature_access

    access = await paid_feature_access(turn.supabase, turn.input.user_id)
    if not access.allowed:
        return _done(base._paid_only_result(d.jobs[0].decision(), access))
    if _cap_reached(turn):
        return _say(CAP_REACHED_AR, model_used="cap_rejected")

    turn.progress("writing")
    results = await asyncio.gather(
        *(_write_one(turn, job, result, alone=len(d.jobs) == 1) for job in d.jobs), return_exceptions=True,
    )
    written: list[_Written] = []
    for job, r in zip(d.jobs, results):
        if isinstance(r, _Written):
            written.append(r)
        elif isinstance(r, asyncio.CancelledError):
            raise r
        else:
            logger.error("writer lead: a writer failed (%s) — %s", job.subtype, r, exc_info=r)
    if not written:
        return _say(WRITE_FAILED_AR)

    events = base._pinned_card_events(turn.deps)
    used: list[dict] = []
    for w in written:
        events += list(w.output.sse_events or [])
        used += list(w.output.metadata.get("templates_used") or [])
    if any(not w.job.based_on for w in written):
        events.append({"type": "templates_used", "item_id": written[0].output.item_id, "items": used})

    first = written[0]
    reply = {"chat_summary": first.output.chat_summary or "", "key_findings": list(first.output.key_findings or [])}
    if len(d.jobs) > 1:
        reply = {"chat_summary": _both(d.jobs, written), "key_findings": []}
    else:
        from agents.responder.wiring import responder_unified

        if responder_unified("writer"):
            summary, steps, question, basis = await base._writing_voice(
                major_input=turn.input, supabase=turn.supabase, decision=first.decision,
                llm_output=first.llm_output, writer_output=first.output, chosen_template_ref=first.template,
            )
            reply |= {
                "chat_summary": summary, "next_steps": steps, "follow_up_question": question, "question_basis": basis,
            }
    return _done(SpecialistResult(
        output_item_id=first.output.item_id, sse_events=events,
        model_used=first.output.metadata.get("model_used", SLOT),
        per_phase_stats={"writers": len(d.jobs), "written": len(written)}, **reply,
    ))


def _both(jobs: list[WriterJob], written: list[_Written]) -> str:
    """The reply for two documents: each one's own summary, and any that failed."""
    parts = [f"**{w.llm_output.title_ar}**\n{(w.output.chat_summary or '').strip()}" for w in written]
    done = {id(w.job) for w in written}
    for job in jobs:
        if id(job) not in done:
            parts.append(
                f"تعذّرت كتابة المستند الآخر هذه المرة ({_SUBTYPE_AR.get(job.subtype, 'مستند')})، ولم يُحفظ منه شيء. "
                "اطلبه مرة أخرى لأكتبه."
            )
    return "\n\n".join(parts)


_SUBTYPE_AR = {
    "contract": "عقد", "memo": "مذكرة", "legal_opinion": "رأي قانوني", "defense_brief": "لائحة دفاع",
    "letter": "خطاب", "summary": "ملخص", "statement_of_claim": "صحيفة دعوى",
}


def _cap_reached(turn: _Turn) -> bool:
    from agents.orchestrator import _WORKSPACE_CAP, _count_artifact_kinds

    return _count_artifact_kinds(turn.supabase, turn.input.conversation_id) >= _WORKSPACE_CAP


async def _write_one(turn: _Turn, job: WriterJob, result: Any, *, alone: bool) -> _Written:
    """The package, the writer and the publish for one job. Raises on a failure."""
    deps, major_input = turn.deps, turn.input
    decision = job.decision()
    selected, roles = base._resolve_decision_aliases(decision, deps)
    base_id = deps.editable_id(job.based_on)
    if base_id is not None:
        selected, roles = _with_old_draft(deps, base_id, job, selected, roles)

    template = None
    if "template" not in roles.values():
        template_id = deps.resolve_tpl_alias(decision.chosen_template) if decision.chosen_template else (
            base._sole_system_template_for(deps, decision.subtype) if base_id is None else None
        )
        if template_id:
            template = await base._fetch_chosen_template(deps, template_id)

    # The writer gets the user's own words beside the planner's description.
    decision = decision.model_copy(update={
        "intent_ar": f"{decision.intent_ar}\n\nنص طلب المستخدم كما كتبه:\n{turn.request_text()}",
    })
    package = await base._build_package_from_decision(
        decision, deps, selected_uuids=selected, role_assignments_by_uuid=roles,
        templates=[template] if template else None,
    )
    package.answered_questions_md = _answers(turn)
    await base._add_pinned_texts(package, deps, result)

    from agents.responder.wiring import responder_unified
    from agents.writer.prompts import render_package_for_system_prompt

    exec_deps = build_writer_deps(
        supabase=turn.supabase, http_client=deps.http_client, conversation_id=major_input.conversation_id,
        case_id=major_input.case_id, describe_query=job.intent_ar,
        # The router's title is for one fresh document; every other one is named by its writer.
        task_label=major_input.task_label if base_id is None and alone else "",
        attached_items=list(major_input.attached_items), revising_item_id=base_id,
        detail_level=deps.style.detail_level, tone=deps.style.tone,
        conversation_memory_md=major_input.conversation_memory_md,
        welcome_instruction=None if responder_unified("writer") else major_input.welcome_instruction,
        draft=DraftLink(based_on_item_id=base_id, change_label=job.change_label if base_id else None),
    )
    render_package_for_system_prompt(package)  # mints the masked values
    _store_mappings(turn.supabase, major_input.user_id)

    llm_output = await handle_writer_turn(package, exec_deps)
    output = await publish_writer_result(
        llm_output,
        WriterInput.from_package(
            package, user_id=major_input.user_id, conversation_id=major_input.conversation_id,
            case_id=major_input.case_id, message_id=turn.message_id, revising_item_id=base_id,
        ),
        exec_deps,
    )
    return _Written(job=job, decision=job.decision(), llm_output=llm_output, output=output, template=template)


def _with_old_draft(
    deps: WriterLeadDeps, base_id: str, job: WriterJob, selected: list[str], roles: dict,
) -> tuple[list[str], dict]:
    """Add the old draft and the research it was written from, whatever the planner
    listed. Only items of this conversation (the alias map) are added."""
    draft = find_draft(deps.lead.threads, base_id)
    mine = set(deps.wi_alias_map.values())
    research = [i for i in (draft.research_item_ids if draft else ()) if i in mine and i != base_id]
    roles = {i: ("source" if r == "prior_draft" else r) for i, r in roles.items()}
    roles[base_id] = "prior_draft" if job.scope == "whole" else "source"
    for item_id in research:
        roles.setdefault(item_id, "source")
    return list(dict.fromkeys([base_id, *selected, *research])), roles


__all__ = ["handle_writer_lead_turn", "public_request"]
