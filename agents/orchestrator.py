"""Agent orchestrator — routes messages, dispatches specialists, records runs.

Wave 9 rewrite (Task 7):
- OpenTask / TaskContinue / TaskEnd → gone (no task_state table dependency).
- agents.state imports → gone.
- Full specialist body NEVER streamed to chat; only chat_summary + key_findings.
- Pre-router memory hook: resummarize_dirty_items + compact_conversation.
- Memory agent: _start_memory_writer runs on every user message, beside the router
  or ahead of a resume. The task is handed down, and a dispatch or a resume leg
  waits for it before reading memory. A chat reply never does.
- Cap pre-flight: refuse deep_search / writing dispatch when workspace_items >= 15.
- Deep-search plan gate (migration 197): every deep_search entry point asks
  _check_deep_search_gate first; a refusal is streamed + saved as the reply,
  with a `deep_search_gated` event for the client's upgrade offer.
- Token/cost: handle_message opens a collect_llm_calls scope; every model call
  in the turn lands one row in the llm_calls ledger (deep_search fed from its
  per_phase_stats), flushed + quota-settled once at turn end. No completed-run
  agent_runs row is written — cost lives in llm_calls, outcome on the Logfire span.
- Pause/resume state lives in paused_runs (migration 060), written via
  agents/paused_runs.py and deleted on resolve. run_id (migration 061) ties a
  run's llm_calls across the pause boundary.

Planner-redesign rewiring:
- The planner owns the loop. _run_deep_search builds PlannerDeps and calls
  handle_planner_turn (phase 1 decide → phase 2 retrieve → phase 3 respond),
  returning a _DeepSearchOutcome (kind="completed" | "paused").
- Pre-route pause check: _find_awaiting_user / _expired / _resume_major_agent.
- A phase-1 ask_user pause comes back as kind="paused"; _dispatch writes the
  paused_runs row + agent_question message and keeps the run alive.

Planner → router hand-back (both planners):
- A reply to a pause that is a NEW request, not an answer, must not dead-end in
  the family that asked. The deep_search planner signals this with
  PlannerDecision.aborted; the writer_planner returns kind="handoff" (its own
  aborted flag, resume leg only). Both land on the same move here: resolve the
  pause, release the reply's agent_answer tag, re-route through _route so the
  router can pick whichever family the user actually asked for.
- _run_deep_search accepts an optional `decision`: on resume, _resume_major_agent
  resumes planner_decider itself, then passes the PlannerDecision so phases 2–3
  run through the same convergence point as a fresh dispatch.

simple_search pause/resume (plan §13l, the §13j fix wave):
- The family writes its OWN paused_runs row, so the orchestrator never assumes
  the open pause belongs to it (_own_simple_search_pause) and never re-reads the
  slot for the question text (_SkipRunRecord carries it).
- A pause MAY carry answers — they are streamed AND persisted before the
  question goes out (_persist_paused_delivery); a paused turn writes no
  assistant row otherwise, because message_service deletes the placeholder.
- _resume_simple_search_leg feeds the reply back through the family's own
  resume entry point instead of the shared DeferredToolResults path.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import TYPE_CHECKING, AsyncGenerator

from supabase import Client as SupabaseClient

if TYPE_CHECKING:  # annotation only — the helpers are imported where used.
    from agents.deep_search_v4.planner.models import PinnedPlan
    from agents.utils.welcome import WelcomeState
    from shared.quota import DeepSearchGate, DeepSearchGated

import agents.helpers as helper_frame
import agents.memory.agent as memory
from agents.memory.convo_memory_writer import (
    build_memory_writer_input,
    schedule_memory_writer,
)
from agents.memory.ocr_extractor import (
    OCR_FAILED_NOTICE,
    budget_notices,
    has_unread_attachments,
    run_ocr_extraction,
)
from agents.memory.summarize import summarize_workspace_item
from agents.deep_search_v4.planner.logger import (
    EVENT_DECIDED,
    EVENT_RESPONDED,
    EVENT_RETRIEVAL_DONE,
)
from agents.deep_search_v4.planner.models import PriorSearchSummary
# «بحث شامل» plan card's pause_reason (the module is the shared contract — no logic).
from agents.deep_search_v4.extended.models import PAUSE_REASON as _EXTENDED_PAUSE_REASON
from agents.models import (
    MAX_ATTACHED_ITEMS,
    ChatResponse,
    CheckPriorReports,
    DispatchAgent,
    MajorAgentInput,
    ChatMessageSnapshot,
    NextStep,
    WorkspaceItemSnapshot,
    SpecialistResult,
)
from agents.deep_search_v4.planner.runner import may_revert
from agents.simple_search.runner import (
    FALLBACK_RUNNER_ERROR as _SS_FALLBACK_RUNNER_ERROR,
    fallback_result as _ss_fallback_result,
    run_simple_search,
)
from agents.tool_repository.save_memo import MEMO_SUBTYPE, NOTE_KIND
from agents.paused_runs import (
    PauseRecord,
    find_open_pause,
    is_expired,
    record_pause,
    resolve_pause,
)
from agents.utils.conversation_memory import memory_enabled
from agents.utils.prior_coverage import NEW_FILE_MAX_CHARS, analyzer_enabled, files_enabled
from agents.utils.reading_corrections import with_corrections
from agents.utils.reply_guard import ReplyGuard, scrub_reply
from agents.utils.usage_sink import bind_run_id, collect_llm_calls, record_call
from agents.utils.writer_lead_flags import bind_writer_lead, writer_lead_on
from shared.attachments.overlay import correct_rows
from shared.files import store as files_store
from shared.observability import get_logfire
from shared.workspace.merge_family import (
    is_merged,
    listing_lines,
    load_family_lines,
    with_family_line,
)

logger = logging.getLogger(__name__)
_logfire = get_logfire()

# Workspace item kinds counted toward the per-conversation cap.
# ⚠ The DB trigger enforce_artifact_cap() holds its own copy of this number
# (migration 236; 257 counts a draft thread once) — change both together, DB
# first when raising.
_CAP_KINDS = ("agent_search", "agent_writing", "note")
_WORKSPACE_CAP = 45

# Number of recent messages to load for MajorAgentInput (the planners'
# conversation window). Bumped 3→5 so the planners see enough turns to follow
# multi-step exchanges (e.g. ask_user round-trips + the original request).
_RECENT_MESSAGES_N = 5
# Over-fetch buffer so empty placeholder rows (the assistant row inserted before
# the agent runs) can be dropped without shrinking the real window below N.
_RECENT_MESSAGES_BUFFER = 5
# The artifact_analyzer reads 6 rows before the current message (owner decision).
_ANALYZER_RECENT_ROWS = 7

# How long a task waits for the memory agent (conversation_memory_agent.md §4). A
# failure guard, so a dead provider cannot hang a task: normal runs end in seconds
# and the wait ends with them. A full-length message took about 30 seconds in the
# eval, and the owner's rule is that the task waits for it, so this stays above
# that. Past this the task goes on with the old memory and the entry lands for the
# next turn.
MEMORY_WRITER_CEILING_S = 60.0

# Step 0a's status line when an attachment could not be read (both paths).
_OCR_FAILED_STATUS = (
    "تعذّرت قراءة بعض المرفقات، وسيتابع المساعد الإجابة دون "
    "الاستناد إلى محتواها."
)


def _corrupted_file_notice(name: str) -> str:
    """The line above the reply for a file of this message labelled ``corrupted``
    (owner 2026-12-10, convo 71f57f5c). Not «a PDF with selectable text»: a broken
    text layer is what such a file usually is."""
    return (
        f"تعذّرت قراءة «{name}»: النص المستخرج منه مشوّه في كل صفحاته، فلم نعتمد على "
        "شيء منه. أرسل نسخة أخرى منه، كملف Word أو صور واضحة لصفحاته."
    )
# The user's notice when OCR outran its ceiling on the helper frame: the run is
# not cancelled, its text lands for the next turn.
_OCR_STILL_RUNNING_NOTICE = (
    "لم يكتمل استخراج المستندات بعد، فتابع ريحان الإجابة دونها؛ "
    "سيكون محتواها متاحاً في رسالتك التالية."
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _coerce_next_steps(raw: Any) -> list[NextStep]:
    """Normalise a family's next-step chips into ``NextStep`` models. Never raises.

    Families hand back ``NextStep`` instances (or dicts after a salvage); anything
    that does not validate is dropped — a chip is never worth failing a turn.
    """
    out: list[NextStep] = []
    for item in raw or []:
        try:
            out.append(item if isinstance(item, NextStep) else NextStep.model_validate(item))
        except Exception:  # noqa: BLE001 — chips are best-effort
            logger.warning("dropping malformed next_step: %r", item)
    return out


def _next_steps_event(steps: list[NextStep] | None) -> dict | None:
    """The ``next_steps`` SSE event for a completed delivery, or ``None`` if empty.

    Emitted once per turn AFTER the last ``token`` and BEFORE ``done`` (plan
    next_step_suggestions.md §3.6). Never on a paused delivery — a question
    follows there, and chips would compete with it. Labels/prompts are still
    ENCODED here under وضع السرية; message_service decodes them on relay, same
    as agent_question.
    """
    if not steps:
        return None
    return {"type": "next_steps", "items": [s.model_dump() for s in steps]}


def _bubble_tokens(result: Any) -> list[str]:
    """The ``token`` texts of a completed delivery, in order.

    No follow-up question (every unflagged path) → EXACTLY the historical
    emission: ``chat_summary`` as one token, then ``"\\n\\n• …"`` key_findings
    bullets as a second. With a question (unified responder, plan
    unified_responder.md §6.2) → one token assembled by
    :func:`agents.utils.history.compose_bubble`: summary → bullets → the
    question as its own LAST paragraph, after the closing line. The tokens are
    still ENCODED under وضع السرية; message_service stream-decodes and
    persists their concatenation, so persisted content == streamed content.
    """
    summary = getattr(result, "chat_summary", "") or ""
    findings = list(getattr(result, "key_findings", None) or [])
    question = (getattr(result, "follow_up_question", None) or "").strip()
    if not question:
        out: list[str] = []
        if summary:
            out.append(summary)
        if findings:
            out.append("\n\n" + "\n".join(f"• {k}" for k in findings))
        return out
    from agents.utils.history import compose_bubble

    return [compose_bubble(summary, findings, question)]


def _follow_up_event(result: Any) -> dict | None:
    """The ``follow_up`` SSE event for a completed delivery, or None.

    Plan unified_responder.md §6.4 / D10: emitted AFTER the bubble's last
    ``token`` and BEFORE ``next_steps`` / ``done`` — only when the unified
    responder asked a question (every unflagged path → None → historical event
    shape). The question is ALSO the bubble's last paragraph (``_bubble_tokens``);
    this event exists so message_service can persist it, decoded, to
    ``messages.metadata.follow_up_question`` (+ ``question_basis``). Both values
    are still ENCODED here under وضع السرية — message_service decodes them.
    """
    question = (getattr(result, "follow_up_question", None) or "").strip()
    if not question:
        return None
    basis = (getattr(result, "question_basis", None) or "").strip() or None
    return {"type": "follow_up", "question": question, "basis": basis}


def _zero_usage(model: str) -> dict:
    return {"prompt_tokens": 0, "completion_tokens": 0, "model": model}


def _count_artifact_kinds(supabase: SupabaseClient, conversation_id: str) -> int:
    """Count non-deleted workspace_items in the capped kinds for this conversation.

    Pinned core-message memos (``kind='note'``, ``metadata.subtype='memo'``) are
    EXCLUDED from the count: they're durable context the router saves to prevent
    information loss, not generated artifacts, so they must never consume a slot
    in the per-conversation cap. The count is done Python-side (no ``count=exact``)
    because the memo exclusion keys on a JSON field whose NULL semantics make a
    PostgREST ``neq`` filter unsafe (NULL <> 'memo' is NULL, not true).

    With drafts as threads on for this turn (``writer_lead_on``) a thread counts
    once, as in enforce_artifact_cap() since migration 257.
    """
    threads_on = writer_lead_on()
    columns = "item_id, kind, metadata" + (", draft_thread_id" if threads_on else "")
    try:
        result = (
            supabase.table("workspace_items")
            .select(columns)
            .eq("conversation_id", conversation_id)
            .in_("kind", list(_CAP_KINDS))
            .is_("deleted_at", "null")
            .execute()
        )
        rows = result.data or []
    except Exception as e:
        logger.warning("_count_artifact_kinds failed: %s", e)
        return 0

    count = 0
    seen_threads: set[str] = set()
    for row in rows:
        md = row.get("metadata") or {}
        if row.get("kind") == NOTE_KIND and isinstance(md, dict) and md.get("subtype") == MEMO_SUBTYPE:
            continue  # pinned memo — exempt from the cap
        thread = row.get("draft_thread_id") if threads_on else None
        if thread:
            if thread in seen_threads:
                continue  # another draft of a counted thread
            seen_threads.add(thread)
        count += 1
    return count


def _owned_item_exists(
    supabase: SupabaseClient,
    item_id: str,
    user_id: str,
    conversation_id: str,
) -> bool:
    """True iff ``item_id`` is a live workspace item of (user_id, conversation_id).

    Gate for the router-emitted ``target_item_id`` before it reaches any
    service-role write path (writer revision soft-delete, cap bypass). Same
    load-bearing scope filters as :func:`_load_attached_items`. Fails CLOSED:
    any lookup error returns False (code review 2026-09-25 A3/A12).
    """
    if not (item_id and user_id and conversation_id):
        return False
    try:
        res = (
            supabase.table("workspace_items")
            .select("item_id, user_id")
            .eq("item_id", item_id)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .maybe_single()
            .execute()
        )
    except Exception as e:
        logger.warning("_owned_item_exists: lookup failed for %s: %s", item_id, e)
        return False
    data = getattr(res, "data", None) if res is not None else None
    return bool(data) and str(data.get("user_id") or "") == str(user_id)


def _load_attached_items(
    supabase: SupabaseClient,
    item_ids: list[str],
    user_id: str,
    conversation_id: str,
) -> list[WorkspaceItemSnapshot]:
    """Hydrate workspace item UUIDs into full WorkspaceItemSnapshot objects.

    Scope: ONLY items in the current conversation owned by the current user.
    The ``.eq("user_id", user_id)`` + ``.eq("conversation_id", conversation_id)``
    filters are **load-bearing** (§6.4 of the redesign spec): the backend's
    Supabase client runs as ``service_role`` and bypasses RLS, so these filters
    are the actual scope enforcement, not a defense-in-depth supplement.

    The router may emit a hallucinated ``attached_item_ids`` UUID that doesn't
    belong to this conversation or user; those rows are silently dropped (no
    error) so a single bad id doesn't poison the dispatch.
    """
    if not item_ids:
        return []
    # Files in their own table (my_files_phase2.md §C4): rows first, one
    # user_files overlay for all of them, then the snapshots — same order.
    columns = files_store.with_file_id(
        "item_id, wi_seq, kind, title, content_md, summary, metadata",
        user_id=user_id, supabase=supabase,
    )
    loaded: list[tuple[str, dict]] = []
    for item_id in item_ids:
        try:
            row = (
                supabase.table("workspace_items")
                .select(columns)
                .eq("item_id", item_id)
                .eq("user_id", user_id)
                .eq("conversation_id", conversation_id)
                .is_("deleted_at", "null")
                .maybe_single()
                .execute()
            )
            if row and getattr(row, "data", None):
                loaded.append((item_id, row.data))
        except Exception as e:
            logger.warning("_load_attached_items: could not load %s: %s", item_id, e)
    overlaid = files_store.overlay_files(
        supabase, [d for _iid, d in loaded], user_id=user_id,
    )
    # An uploaded file's text fixes (attachment_agent.md §3.3): the planner's
    # <attached_items>, case documents, simple search, the legacy writer context
    # and the extended fallback all read these snapshots. REAL text (each consumer
    # encodes later); one read for every row; none / a failed read = as is.
    overlaid = correct_rows(supabase, overlaid, user_id=user_id)
    # A merged «بحث شامل» answer and the reports it merged
    # (shared/workspace/merge_family.py): each member carries its code-written
    # relation line, and any attached report the files it cited, on that same
    # line. The attached set rarely holds the whole family, so the lines come
    # from one read of the conversation's reports, plus one of the attached
    # reports' file refs — made only when a report is attached. A failed read =
    # no line (or no file part), snapshots as before.
    family: dict[str, str] = {}
    attached_reports = [
        str(d.get("item_id") or "") for d in overlaid if (d.get("kind") or "") == "agent_search"
    ]
    if attached_reports:
        family = load_family_lines(
            supabase, user_id=user_id, conversation_id=conversation_id,
            report_ids=attached_reports,
        )
    snapshots: list[WorkspaceItemSnapshot] = []
    for (item_id, _raw), d in zip(loaded, overlaid):
        try:
            family_line = family.get(str(d.get("item_id", item_id))) or ""
            content = d.get("content_md") or ""
            if (d.get("kind") or "") == "agent_search":
                # A report's [F1·S7] file tags become words from its
                # workspace_item_file_refs rows (aggregator_file_refs.md §4.7),
                # so no agent copies a raw tag. No tag → no read, text as is.
                from shared.workspace.file_refs import labelled_report_text

                content = labelled_report_text(supabase, str(d.get("item_id", item_id)), content)
            snapshots.append(
                WorkspaceItemSnapshot(
                    item_id=d.get("item_id", item_id),
                    wi_seq=d.get("wi_seq"),
                    kind=d.get("kind") or "unknown",
                    title=d.get("title") or "",
                    # A report carries its saved reading corrections, so the
                    # planner and the writer read the note with the text.
                    content_md=with_corrections(content, d.get("metadata")),
                    # The artifact_summarizer's summary — what a forwarded
                    # case document carries to the deep_search expanders
                    # (case_documents_forwarding.md §3.6). May be empty
                    # (not written yet). A «بحث شامل» member's summary opens
                    # with its relation line (the writer planner reads it).
                    summary=with_family_line(d.get("summary") or "", family_line),
                    metadata=d.get("metadata") or {},
                    # The same line on its own, for a reader that shows the
                    # report's body rather than its summary (the deep_search
                    # planner's <attached_items>). Never put into content_md,
                    # which is quoted and copied downstream.
                    family_line=family_line,
                )
            )
        except Exception as e:
            logger.warning("_load_attached_items: could not load %s: %s", item_id, e)
    return snapshots


async def _refresh_gate_after_files(
    supabase: SupabaseClient,
    user_id: str,
    user_message_id: str | None,
    *,
    item_ids: list[str] | None = None,
) -> None:
    """Re-read the turn's deep-search points after the file helpers' wait.

    The send's gate (``shared.quota.active_deep_search_gate``) is read before the
    turn. OCR, the summaries, the segmenter, the citation pins and the angle map
    then spend points of their own, each settling its ledger rows when it ends,
    and the planners offered plans from the stale figure (convo 71f57f5c,
    2026-12-10: a 17-point plan offered with ~6 really left, refused at the
    click). Only when this message carried files (``item_ids``, else read);
    a turn without them spends nothing here. Republished for the rest of the turn
    (``handle_message`` resets it at the end). Never raises.
    """
    from shared import quota as _quota

    try:
        gate = _quota.active_deep_search_gate()
        if gate is None or not gate.windows:
            return
        if item_ids is None:
            item_ids = await asyncio.to_thread(_load_reply_attachment_ids, supabase, user_message_id)
        if not item_ids:
            return
        fresh = await _quota.refresh_deep_search_gate(supabase, user_id, gate)
        if fresh is gate or fresh is None:
            return
        _quota.set_deep_search_gate(fresh)
        logger.info(
            "deep-search points re-read after the file helpers: %s → %s",
            gate.remaining, fresh.remaining,
        )
    except Exception:  # noqa: BLE001 - the send-time figure stands
        logger.warning("deep-search points re-read failed", exc_info=True)


async def _corrupted_file_notices(
    supabase: SupabaseClient,
    user_message_id: str | None,
    *,
    item_ids: list[str] | None = None,
) -> list[str]:
    """One notice per file of this message the summarizer labelled ``corrupted``,
    read after the summaries' wait. They ride ``ocr_progress`` → done with the OCR
    notices and are stored on the reply (``metadata.ocr_notices``), so the web and
    the app show them above the reply as they are. The router is told the notice is
    there (``router_context_render.CORRUPTED_FILE_INSTRUCTION``). ``item_ids`` =
    the message's files, else read. Never raises: ``[]``."""
    from agents.memory.attachment_segmenter.bundles import corrupted_attachment_names

    try:
        if item_ids is None:
            item_ids = await asyncio.to_thread(_load_reply_attachment_ids, supabase, user_message_id)
        if not item_ids:
            return []
        names = await asyncio.to_thread(corrupted_attachment_names, supabase, item_ids)
        return [_corrupted_file_notice(n) for n in names]
    except Exception:  # noqa: BLE001 - the router still tells the user
        logger.warning("corrupted-file notices failed", exc_info=True)
        return []


def _load_reply_attachment_ids(
    supabase: SupabaseClient, user_message_id: str | None
) -> list[str]:
    """Workspace item ids the user attached to THIS message.

    Resume legs skip the router, so nothing else names the reply's attachments;
    without this a file sent as the answer to a pause never reaches the resumed
    agent. Feed the result to ``_load_attached_items`` (which enforces the
    user/conversation scope). Best-effort: on failure returns ``[]``.
    """
    if not user_message_id:
        return []
    try:
        resp = (
            supabase.table("message_attachments")
            .select("document_id")
            .eq("message_id", user_message_id)
            .execute()
        )
        return [
            str(r["document_id"])
            for r in (getattr(resp, "data", None) or [])
            if r.get("document_id")
        ]
    except Exception as e:
        logger.warning("_load_reply_attachment_ids failed: %s", e)
        return []


def _resume_attachment_ids(
    supabase: SupabaseClient, pending: dict | None, user_message_id: str | None
) -> list[str]:
    """The files a resume leg works on: the ones the paused leg had
    (``deferred_payload.attached_item_ids``, saved by :func:`_record_deferred`)
    first, then the ones attached to the reply — deduped.

    Without the saved ids a clarifying question stripped the router's files from
    the search (prod 2026-11-27: the report said the attached judgment was not
    available). A pause recorded before the ids were saved has no key → the
    reply's files only, as before. Feed the result to ``_load_attached_items``,
    which still enforces the user/conversation scope (a file deleted in between
    simply drops)."""
    payload = (pending or {}).get("deferred_payload") or {}
    saved = payload.get("attached_item_ids") if isinstance(payload, dict) else None
    saved_ids = [str(i) for i in saved if i] if isinstance(saved, list) else []
    reply_ids = _load_reply_attachment_ids(supabase, user_message_id)
    return list(dict.fromkeys([*saved_ids, *reply_ids]))


@dataclass(frozen=True)
class _NewFiles:
    """The user's files attached to THIS message, as the files gate counts them
    (plan analyzer_attachments.md D1)."""

    #: Their item ids, in the message's order.
    item_ids: list[str]
    #: ``content_md`` characters, all of them together.
    chars: int = 0
    #: Files with no text yet (OCR not done or failed, nothing readable).
    unread: int = 0
    #: The files could not be read: nothing is known about their text.
    failed: bool = False

    @property
    def over(self) -> bool:
        """More than the analyzer reads whole: a new deep search reads them."""
        return self.failed or self.unread > 0 or self.chars > NEW_FILE_MAX_CHARS


def _load_new_files(
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    user_message_id: str | None,
) -> _NewFiles:
    """The files attached to this message: the user's live ``kind='attachment'``
    items in this conversation (an upload, or a file picked from «الملفات», which
    becomes such an item here). A library page (``references``), an imported blog
    post (``agent_search``) or a note on the message is not a file and is left to
    the router as before.

    Same scope filters as :func:`_load_attached_items` (service role, no RLS), and
    the same ``user_files`` overlay for the text. A failed read is ``failed``: the
    gate then searches, with the message's ids (``_load_attached_items`` scopes
    them again). Never raises.
    """
    ids = list(dict.fromkeys(_load_reply_attachment_ids(supabase, user_message_id)))
    if not ids:
        return _NewFiles(item_ids=[])
    try:
        resp = (
            supabase.table("workspace_items")
            .select(files_store.with_file_id(
                "item_id, content_md", user_id=user_id, supabase=supabase,
            ))
            .in_("item_id", ids)
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .eq("kind", "attachment")
            .is_("deleted_at", "null")
            .execute()
        )
        rows = files_store.overlay_files(
            supabase, list(getattr(resp, "data", None) or []), user_id=user_id,
        )
    except Exception as e:  # noqa: BLE001 — the gate searches instead
        logger.warning("_load_new_files: read failed (%s)", type(e).__name__)
        return _NewFiles(item_ids=ids, failed=True)
    by_id = {str(r.get("item_id")): r for r in rows if r.get("item_id")}
    item_ids = [i for i in ids if i in by_id]
    texts = [str(by_id[i].get("content_md") or "") for i in item_ids]
    return _NewFiles(
        item_ids=item_ids,
        chars=sum(len(t) for t in texts),
        unread=sum(1 for t in texts if not t.strip()),
    )


def _files_first(
    new_file_ids: list[str], picked_ids: list[str], keep_ids: list[str] | None = None,
) -> list[str]:
    """The items a search reads: the files attached to this message first, then
    the router's picks, then ``keep_ids`` (the router's pinned memos), deduped.

    Within ``MAX_ATTACHED_ITEMS`` the way ``_dispatch`` expects it: the cap binds
    the router's picks, so they make room — a new file is never dropped for an
    older pick, and a memo is kept as ``_route`` always keeps it.
    """
    new = list(dict.fromkeys(i for i in new_file_ids if i))
    keep = [i for i in dict.fromkeys(keep_ids or []) if i and i not in new]
    picks = [
        i for i in dict.fromkeys(picked_ids) if i and i not in new and i not in keep
    ]
    room = max(0, MAX_ATTACHED_ITEMS - len(new) - len(keep))
    return [*new, *picks[:room], *keep]


def _log_files_gate(gate: _NewFiles, conversation_id: str) -> None:
    """One line per gated turn: the counts and what the gate chose. Ids and
    counts only, never text or names. Never raises."""
    decision = "deep_search" if gate.over else ("analyzer" if gate.item_ids else "no_files")
    try:
        logger.info(
            "analyzer files gate: files_n=%d chars=%d unread=%d failed=%s decision=%s",
            len(gate.item_ids), gate.chars, gate.unread, gate.failed, decision,
        )
        _logfire.info(
            "artifact_analyzer.files_gate",
            conversation_id=conversation_id,
            files_n=len(gate.item_ids),
            chars=gate.chars,
            unread=gate.unread,
            failed=gate.failed,
            limit=NEW_FILE_MAX_CHARS,
            decision=decision,
        )
    except Exception:  # noqa: BLE001 — telemetry is never worth the turn
        pass


def _encode_attached_for_planner(
    snapshots: list[WorkspaceItemSnapshot],
) -> list[WorkspaceItemSnapshot]:
    """Return planner-only copies with title/content_md/summary encoded (وضع السرية).

    GAP fix: the deep_search ``planner_decider`` renders a force-attached item's
    full ``content_md`` (and title) INLINE in its ``<attached_items>`` block
    (``agents/deep_search_v4/planner/prompts.py::_render_attached_items``) — a
    distinct, eager, tool-free path separate from the ``unfold_workspace_item``
    tool that Phase 3b already covers. Encode the LLM-bound fields so the decider
    never sees raw PII.

    Crucially this returns fresh COPIES (``model_copy``): the shared snapshot
    objects stay REAL because the SAME ``_load_attached_items`` output also feeds
    user-facing paths (e.g. the writer_planner save-offer ``title_hint`` and the
    writer executor, which has its own encode hook). Only the planner's copies
    carry fakes. Byte-identical (returns the originals) when masking is disabled /
    no turn codec is active. The CALLER persists the minted fakes before the
    decider LLM runs.
    """
    from backend.app.services.masking_service import active_codec, encode_active

    if active_codec() is None or not snapshots:
        return list(snapshots)
    encoded: list[WorkspaceItemSnapshot] = []
    for s in snapshots:
        try:
            encoded.append(
                s.model_copy(
                    update={
                        "title": encode_active(s.title),
                        "content_md": encode_active(s.content_md),
                        "summary": encode_active(s.summary),
                    }
                )
            )
        except Exception:  # noqa: BLE001
            logger.debug(
                "_encode_attached_for_planner: encode failed for %s — keeping raw",
                getattr(s, "item_id", "?"), exc_info=True,
            )
            encoded.append(s)
    return encoded


def _load_wi_provenance(
    supabase: SupabaseClient, conversation_id: str
) -> dict[str, tuple[int | None, str, str]]:
    """Map ``item_id → (wi_seq, kind, title)`` for this conversation's items.

    Feeds the provenance tag prepended to assistant turns in
    :func:`_load_recent_messages` — same marker the router sees, so the
    planners know which agent produced a past turn, which WI it created, and
    what that WI is about. Never raises — ``{}`` on any error (turns then
    render untagged).
    """
    try:
        resp = (
            supabase.table("workspace_items")
            .select("item_id, wi_seq, kind, title")
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .execute()
        )
        rows = (resp.data if resp and getattr(resp, "data", None) else []) or []
    except Exception as e:
        logger.warning("_load_wi_provenance failed: %s", e)
        return {}
    out: dict[str, tuple[int | None, str, str]] = {}
    for row in rows:
        iid = row.get("item_id")
        if iid:
            out[str(iid)] = (row.get("wi_seq"), row.get("kind") or "", row.get("title") or "")
    return out


def _load_recent_messages(
    supabase: SupabaseClient,
    conversation_id: str,
    n: int = _RECENT_MESSAGES_N,
    *,
    user_id: str | None = None,
    full: bool = False,
) -> list[ChatMessageSnapshot]:
    """Load the last N messages for the conversation as ChatMessageSnapshot objects.

    ``full=True`` (the two planners — deep_search and writing) loads what the
    router sees instead of a tail: every message strictly after
    ``conversations.compacted_through_message_id``, through the router's own
    loader (``agents.router.context._load_messages_after_cutoff``), so the
    cutoff and the attachment tags cannot drift apart. ``n`` is ignored. A
    specialist's paused question gets the router's pause marker, and the
    router's reply after a planner hand-back gets ``HANDBACK_TAG``. Owner ask
    2026-11-16: «both planners see the full msg history, as the router».

    Assistant turns that published a workspace item get a provenance tag
    prepended to their content (which agent produced the turn + which WI it
    created) — the SAME marker the router sees via ``messages_to_history``.
    This lets the planners follow multi-step exchanges and recognise a
    refinement of a prior output instead of re-planning from scratch.
    User turns get the twin marker: which workspace items (uploaded files /
    attached blogs) the user attached to that specific message. Assistant turns
    that offered next-step chips (``metadata.next_steps``) get the
    ``build_next_steps_note`` line appended, so a typed «نعم» stays resolvable.

    Empty-content rows are dropped BEFORE taking the last ``n`` — the assistant
    placeholder that ``message_service`` inserts before the agent runs is
    empty, and counting it would silently shrink the real window (pushing the
    foundational first message out). A small fetch buffer covers it.

    Identifier masking (وضع السرية): this is the single choke point for chat
    history feeding the planners/writer. Each assembled row (provenance tag +
    body) is passed through the turn's active codec so the planners see fakes,
    not real PII. Byte-identical passthrough when masking is disabled. New fakes
    created here are persisted before the LLM consumes them (needs ``user_id``).
    """
    from agents.utils.history import (  # pure utils — no import cycle
        append_next_steps_note,
        append_quote_refs,
        build_handback_tag,
        build_pause_question_tag,
        build_provenance_tag,
        is_handback_reply,
        provenance_item_ids,
        build_user_attachment_tag,
        neutralize_system_brackets,
    )
    from backend.app.services.masking_service import active_codec, persist_new_mappings

    codec = active_codec()

    try:
        if full:
            from agents.router.context import _load_messages_after_cutoff

            # Chronological already; drop the empty placeholder rows only.
            rows = [
                r for r in _load_messages_after_cutoff(supabase, conversation_id)
                if (r.get("content") or "").strip()
            ]
        else:
            result = (
                supabase.table("messages")
                .select("message_id, role, content, artifact_ids, referenced_item_ids, metadata, created_at")
                .eq("conversation_id", conversation_id)
                .order("created_at", desc=True)
                .limit(n + _RECENT_MESSAGES_BUFFER)
                .execute()
            )
            # Newest-first → chronological; drop empty placeholder rows, keep last n.
            ordered = list(reversed(result.data or []))
            rows = [r for r in ordered if (r.get("content") or "").strip()][-n:]
    except Exception as e:
        logger.warning("_load_recent_messages failed: %s", e)
        return []

    wi_provenance = _load_wi_provenance(supabase, conversation_id)

    # USER-turn attachment map (message_id → attached workspace item ids) so
    # user rows get the build_user_attachment_tag marker — the user-turn twin
    # of the assistant provenance tag, and the SAME marker the router sees via
    # messages_to_history. Best-effort: on failure the turns render untagged.
    # The router's loader (full mode) has already put them on each row.
    attachments_by_message: dict[str, list[str]] = {}
    user_msg_ids = [
        str(r["message_id"])
        for r in rows
        if r.get("message_id") and (r.get("role") or "") == "user"
    ]
    if full:
        for r in rows:
            ids = r.get("attached_wi_ids")
            if ids and r.get("message_id"):
                attachments_by_message[str(r["message_id"])] = [str(i) for i in ids]
    elif user_msg_ids and wi_provenance:
        try:
            att_resp = (
                supabase.table("message_attachments")
                .select("message_id, document_id")
                .in_("message_id", user_msg_ids)
                .execute()
            )
            for att in (getattr(att_resp, "data", None) or []):
                mid, did = att.get("message_id"), att.get("document_id")
                if mid and did:
                    attachments_by_message.setdefault(str(mid), []).append(str(did))
        except Exception as e:
            logger.warning("_load_recent_messages: attachments load failed: %s", e)

    snapshots = []
    for row in rows:
        role = row.get("role") or "user"
        if role not in ("user", "assistant"):
            role = "user"
        # The body first: from here on, a system line is one the app added.
        content = neutralize_system_brackets(row.get("content") or "")
        if role == "assistant" and wi_provenance:
            artifact_ids = provenance_item_ids(row)
            if artifact_ids:
                tag = build_provenance_tag(artifact_ids, wi_provenance)
                if tag:
                    content = f"{tag}\n{content}"
        if role == "assistant" and full:
            # The router's two leading markers, in its order (messages_to_history).
            for lead in (build_pause_question_tag(row), build_handback_tag(row)):
                if lead:
                    content = f"{lead}\n{content}"
        if role == "assistant":
            # The quotes behind a prior-report reply's [n], then the chips offered
            # under it (metadata.next_steps) — the SAME surface the router sees via
            # messages_to_history. Encoded below with the rest of the surface.
            content = append_next_steps_note(append_quote_refs(content, row), row)
        elif role == "user" and wi_provenance:
            attached_ids = attachments_by_message.get(str(row.get("message_id") or ""))
            if attached_ids:
                tag = build_user_attachment_tag(attached_ids, wi_provenance)
                if tag:
                    content = f"{tag}\n{content}"
        # Mask the fully-assembled surface (tag + body) before it feeds an LLM.
        if codec is not None:
            try:
                content = codec.encode(content)
            except Exception:
                logger.debug("history encode failed for one row", exc_info=True)
        snapshots.append(
            ChatMessageSnapshot(
                role=role,
                content=content,
                created_at=row.get("created_at") or "",
                planner_handback=role == "assistant" and is_handback_reply(row),
            )
        )
    # Persist any fakes minted while encoding history — synchronously, before the
    # planner LLM reads them (a fresh-process resume reloads the codec from DB).
    if codec is not None and user_id:
        persist_new_mappings(supabase, user_id, codec)
    return snapshots


def _last_reply_was_handback(messages: list[ChatMessageSnapshot] | None) -> bool:
    """True when the last assistant reply explored a planner hand-back.

    This turn's own assistant placeholder is empty and never reaches the list,
    so the last assistant snapshot is the reply the user is now answering.
    """
    for m in reversed(messages or []):
        if getattr(m, "role", "") == "assistant":
            return bool(getattr(m, "planner_handback", False))
    return False


# Cap on how many prior agent_search items to surface to the planner. Bounded
# by _WORKSPACE_CAP but the planner only needs the most relevant recents —
# 10 leaves room for older sub-tasks without ballooning the decider prompt.
_PRIOR_SEARCH_LIMIT = 10
# «البحث التكميلي» (supplementary_search.md D11): a flagged user's planner sees
# the last 5 searches and picks the reports to complete from them.
_SUPPLEMENTARY_PRIOR_SEARCH_LIMIT = 5


def _supplementary_on(user_id: str) -> bool:
    """SUPPLEMENTARY_SEARCH_ENABLED for this user. Never raises (off on error)."""
    from agents.utils.supplementary_flags import supplementary_enabled

    return supplementary_enabled(user_id)


def _load_case_brief(
    supabase: SupabaseClient, case_id: str, user_id: str
) -> str | None:
    """Render a planner-facing case brief string from lawyer_cases + case_memories.

    Wraps the existing :func:`agents.router.context._load_case_block` so both
    the router and the planner read from the same source. The router consumes
    a ``(metadata, memory_md)`` tuple; the planner only needs the rendered
    markdown — we return that directly. Returns ``None`` on any DB failure or
    when neither the case row nor its memories yielded anything to render.

    The ``user_id`` is threaded through to ``_load_case_block`` so the
    ``lawyer_cases`` lookup is scoped to ``lawyer_user_id = user_id``. This
    filter is **load-bearing** (§6.4) — service_role bypasses RLS.
    """
    if not case_id:
        return None
    try:
        from agents.router.context import _load_case_block  # lazy import
        _metadata, memory_md = _load_case_block(supabase, case_id, user_id)
    except Exception as e:
        logger.warning("_load_case_brief failed for case_id=%s: %s", case_id, e)
        return None

    # وضع السرية: the case brief (<case_brief> block) reaches the planner_decider
    # LLM directly and is stored REAL (store-real invariant). Encode it here at
    # assembly and persist any minted fakes before the decider consumes them
    # (fresh dispatch AND resume both call this loader). Passthrough when masking
    # is disabled / no turn codec is active.
    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    codec = active_codec()
    if codec is not None and memory_md:
        memory_md = encode_active(memory_md)
        persist_new_mappings(supabase, user_id, codec)
    return memory_md


def _load_compaction_summary(
    supabase: SupabaseClient, conversation_id: str, user_id: str
) -> str | None:
    """Latest ``kind='convo_context'`` ``content_md`` — the compaction back-story.

    **RESUME PATHS ONLY.** A fresh dispatch already has this value: ``_route``
    calls ``load_router_context``, which returns it (encoded) as
    ``ctx.compaction_summary_md`` on its way into ``run_router``, and passes it
    down to ``_dispatch`` — re-querying there would be a second DB round-trip per
    turn for a value already in hand. The resume legs (``_resume_major_agent``)
    skip the router entirely, so they have no such value and call this.

    Same contract as ``agents.router.context._load_workspace_item_summaries``
    (which returns this alongside the item summaries the router needs): most
    recent non-deleted ``convo_context`` row for the conversation. Narrowed to
    ``kind='convo_context'`` + ``LIMIT 1`` because the resume legs want ONLY this
    — the router's variant also carries every other item's title/summary.

    The ``.eq("user_id", user_id)`` filter is **load-bearing**: this client runs
    as ``service_role`` and bypasses RLS, so the explicit owner filter is the
    scope enforcement. The text lands verbatim in a planner's system prompt, so a
    row belonging to another user reaching it is a prompt-injection surface, not
    merely a data leak.

    وضع السرية: ``convo_context.content_md`` is stored REAL (store-real
    invariant). Encoded here at load — the same place, and for the same reason,
    as ``_load_case_brief`` — and any minted fakes are persisted immediately so a
    fresh-process resume can decode them. Byte passthrough when masking is off.

    Never raises: any DB failure returns ``None`` (the block is then simply
    omitted, exactly as on a conversation that was never compacted).
    """
    if not conversation_id:
        return None
    try:
        resp = (
            supabase.table("workspace_items")
            .select("content_md")
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .eq("kind", "convo_context")
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = (getattr(resp, "data", None) or [])
    except Exception as e:
        logger.warning(
            "_load_compaction_summary failed for conversation_id=%s: %s",
            conversation_id, e,
        )
        return None
    if not rows:
        return None
    md = (rows[0].get("content_md") or "").strip() or None
    if md is None:
        return None

    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    codec = active_codec()
    if codec is not None:
        md = encode_active(md)
        if user_id:
            persist_new_mappings(supabase, user_id, codec)
    return md


def _load_conversation_memory(
    supabase: SupabaseClient, conversation_id: str, user_id: str
) -> str | None:
    """The rendered ``<conversation_memory>`` block, encoded, or ``None``.

    **RESUME PATHS ONLY**, like ``_load_compaction_summary`` and for the same
    reason: a fresh dispatch gets the block from ``_route``, with what the memory
    agent wrote this turn. The resume legs skip the router, so they wait for the
    memory agent and load it here.

    Same contract too. Owner-scoped (``load_conversation_memory`` filters on
    both ids: this client is ``service_role`` and the text lands in system
    prompts). Stored REAL, encoded at load, with any minted fakes persisted
    before the LLM reads them. Never raises: on any failure the block is simply
    omitted, as on a conversation with no memory. ``None`` with no query while
    the feature is off.
    """
    from agents.utils.conversation_memory import (
        encode_entries,
        load_conversation_memory,
        render_conversation_memory,
    )
    from backend.app.services.masking_service import (
        active_codec,
        persist_new_mappings,
    )

    try:
        entries = load_conversation_memory(supabase, conversation_id, user_id)
        if not entries:
            return None
        encoded = encode_entries(entries)
        persist_new_mappings(supabase, user_id, active_codec())
        return render_conversation_memory(encoded)
    except Exception as e:  # noqa: BLE001
        logger.warning(
            "_load_conversation_memory failed for conversation_id=%s: %s",
            conversation_id, type(e).__name__,
        )
        return None


def _prior_family_lines(
    supabase: SupabaseClient,
    rows: list[dict],
    *,
    user_id: str,
    conversation_id: str,
    limit: int = _PRIOR_SEARCH_LIMIT,
) -> dict[str, str]:
    """``{item_id: system line}`` for the prior-search rows — the «بحث شامل»
    relation and the files each report cited (one read of the rows' file refs).

    The relation from the rows already loaded (their ``metadata`` holds
    subtype/children) when they are the conversation's whole report list, or
    hold no merged item (a merged item is newer than its reports, so a report
    in the window has its merged item there too). When the window is full
    (``limit``: the window the rows were read with — 5 for a «البحث التكميلي»
    user) and holds a merged item, its oldest reports may sit past the window, so the
    relation comes from one read of every report — only then. Never raises: any
    error = no lines.
    """
    try:
        if len(rows) < limit or not any(is_merged(r) for r in rows):
            return listing_lines(supabase, rows, user_id=user_id, conversation_id=conversation_id)
        return load_family_lines(
            supabase, user_id=user_id, conversation_id=conversation_id,
            report_ids=[str(r.get("item_id")) for r in rows if r.get("item_id")],
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("_prior_family_lines: «بحث شامل» relation skipped: %s", e)
        return {}


def _prior_chain_aliases(rows: list[dict]) -> dict[str, list[str]]:
    """«البحث التكميلي» chain marker (supplementary_search.md §4.1, D13):
    ``{item_id: ["WI-1", …]}`` for each report whose ``metadata.supplements`` names
    the reports it completed, as aliases, in the stored order. Only reports in the
    window resolve — the chain is followed within the last 5 searches — and a
    report never names itself."""
    seq_of = {
        str(r.get("item_id")): r.get("wi_seq")
        for r in rows
        if r.get("item_id") and r.get("wi_seq") is not None
    }
    out: dict[str, list[str]] = {}
    for row in rows:
        metadata = row.get("metadata")
        completed = metadata.get("supplements") if isinstance(metadata, dict) else None
        if not isinstance(completed, list):
            continue
        own = str(row.get("item_id") or "")
        aliases: list[str] = []
        for item_id in completed:
            seq = seq_of.get(str(item_id))
            if seq is None or str(item_id) == own or f"WI-{seq}" in aliases:
                continue
            aliases.append(f"WI-{seq}")
        if aliases:
            out[own] = aliases
    return out


def _load_planner_open_points(
    supabase: SupabaseClient, deps: Any, prior_searches: list[PriorSearchSummary],
) -> None:
    """«البحث التكميلي» (supplementary_search.md §4.1): the threads and assessed
    report requests the planner may name in ``completion_points``, onto ``deps``.
    Flagged users only (``deps.supplementary_on``): nothing is read otherwise.
    ``prior_searches`` is what ``<prior_searches>`` shows this turn. The loader
    encodes and persists the fakes itself. Never raises: no points = an ordinary
    search."""
    if not getattr(deps, "supplementary_on", False):
        return
    try:
        from agents.deep_search_v4.supplementary.open_points import load_open_points

        points = load_open_points(
            supabase,
            user_id=deps.user_id,
            conversation_id=deps.conversation_id,
            prior_searches=prior_searches,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("_load_planner_open_points: skipped (%s)", type(e).__name__)
        points = []
    deps.open_points = list(points)
    deps.open_point_ids = {p.id for p in points}


#: How long a reply may wait for ``<open_points>``. Past it the turn goes on without
#: the block. The writer planner has minutes of work ahead, the router seconds.
_ROUTER_POINTS_WAIT_S = 4.0
_WRITER_POINTS_WAIT_S = 15.0


async def _load_shared_open_points(
    supabase: SupabaseClient, user_id: str, conversation_id: str, *, max_wait_s: float,
) -> str | None:
    """The ``<open_points>`` block for the router and the writer planner
    (shared_context.md): the same points, numbers and text the search planner reads.
    None with the flag off (nothing is read), with no points, past ``max_wait_s``, or
    on any failure. The text is encoded, and the fakes persisted, after the timed
    read, so a read we gave up on never touches the turn codec."""
    from agents.utils.shared_context import shared_context_enabled

    if not shared_context_enabled(user_id):
        return None
    try:
        from agents.deep_search_v4.supplementary.open_points import (
            encode_points,
            load_open_points,
            render_open_points,
        )

        prior = await asyncio.to_thread(
            _load_prior_search_summaries, supabase, conversation_id, user_id,
        )
        points = await asyncio.wait_for(
            asyncio.to_thread(
                load_open_points, supabase, user_id=user_id, conversation_id=conversation_id,
                prior_searches=prior, encode=False,
            ),
            timeout=max_wait_s,
        )
        await asyncio.to_thread(encode_points, supabase, user_id, points)
        return render_open_points(points)
    except Exception as e:  # noqa: BLE001
        logger.warning("_load_shared_open_points: skipped (%s)", type(e).__name__)
        return None


def _load_planner_prior_refs(
    supabase: SupabaseClient, deps: Any, prior_searches: list[PriorSearchSummary],
) -> None:
    """«البحث التكميلي» D24: the sources each report in ``<prior_searches>`` cited
    — ``<cited_refs>``, the ids ``recall_refs`` may name — onto ``deps``. Flagged
    users only. The loader encodes the titles and persists the fakes itself.
    Never raises: nothing loaded = nothing to recall."""
    if not getattr(deps, "supplementary_on", False):
        return
    try:
        from agents.deep_search_v4.supplementary.recall import load_prior_refs

        refs = load_prior_refs(
            supabase,
            user_id=deps.user_id,
            conversation_id=deps.conversation_id,
            prior_searches=prior_searches,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("_load_planner_prior_refs: skipped (%s)", type(e).__name__)
        refs = []
    deps.prior_refs = {r.id: r for r in refs}


def _load_prior_search_summaries(
    supabase: SupabaseClient, conversation_id: str, user_id: str
) -> list[PriorSearchSummary]:
    """Hydrate prior ``kind='agent_search'`` items into ``PriorSearchSummary`` list.

    Filters by ``user_id`` AND ``conversation_id`` (both **load-bearing** —
    service_role bypasses RLS per §6.4 of the redesign spec), ``kind='agent_search'``,
    and ``deleted_at IS NULL``. Confidence comes from ``metadata.confidence``
    and defaults to ``"medium"`` when missing or when the value isn't one of
    the three accepted literals. ``summary`` may be NULL/empty — see Window D
    race in §11a; tolerated by including empty string so the planner can still
    reason about prior task identity.

    Capped at :data:`_PRIOR_SEARCH_LIMIT` (most recent first; a «البحث التكميلي»
    user gets :data:`_SUPPLEMENTARY_PRIOR_SEARCH_LIMIT`), ordered by
    ``created_at DESC`` then re-sorted for chronological rendering downstream.
    For a «البحث التكميلي» user each summary also carries its chain marker
    (``supplements``: the aliases of the reports it completed).
    """
    if not conversation_id:
        return []
    supplementary = _supplementary_on(user_id)
    limit = _SUPPLEMENTARY_PRIOR_SEARCH_LIMIT if supplementary else _PRIOR_SEARCH_LIMIT
    try:
        result = (
            supabase.table("workspace_items")
            .select("item_id, wi_seq, title, describe_query, summary, metadata, created_at")
            .eq("user_id", user_id)
            .eq("conversation_id", conversation_id)
            .eq("kind", "agent_search")
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
        )
        rows = result.data or []
    except Exception as e:
        logger.warning(
            "_load_prior_search_summaries failed for conversation_id=%s: %s",
            conversation_id, e,
        )
        return []

    # وضع السرية: the prior-search comprehension the planner_decider reads
    # (<prior_searches> block → title + describe_query + summary) is stored REAL
    # (store-real invariant) and reaches the decider LLM raw without this wrap.
    # Encode the text fields at assembly; item_id / wi_seq (the alias handles)
    # stay untouched so the WI-{seq} resolver still works. New fakes are persisted
    # BELOW, before the decider LLM consumes them (this loader runs on both fresh
    # dispatch AND resume, so both paths are covered here). Passthrough when
    # masking is disabled / no turn codec is active.
    from backend.app.services.masking_service import (
        active_codec,
        encode_active,
        persist_new_mappings,
    )

    family = _prior_family_lines(
        supabase, rows, user_id=user_id, conversation_id=conversation_id, limit=limit,
    )
    chain = _prior_chain_aliases(rows) if supplementary else {}
    summaries: list[PriorSearchSummary] = []
    for row in rows:
        metadata = row.get("metadata") or {}
        confidence_raw = (
            metadata.get("confidence") if isinstance(metadata, dict) else None
        )
        confidence = (
            confidence_raw
            if confidence_raw in ("high", "medium", "low")
            else "medium"
        )
        try:
            summaries.append(
                PriorSearchSummary(
                    item_id=row.get("item_id") or "",
                    wi_seq=row.get("wi_seq"),
                    title=encode_active(row.get("title") or ""),
                    describe_query=encode_active(row.get("describe_query") or ""),
                    # With the reading corrections saved on it, so a new search
                    # does not lean on a sentence a full text showed wrong. The
                    # system line (a «بحث شامل» member's relation, the files a
                    # report cited) goes first, AFTER the encode: it holds only
                    # WI-n and fixed Arabic.
                    summary=with_family_line(
                        encode_active(
                            with_corrections(row.get("summary") or "", metadata)
                        ),
                        family.get(str(row.get("item_id") or "")),
                    ),
                    confidence=confidence,
                    created_at=row.get("created_at") or "",
                    supplements=chain.get(str(row.get("item_id") or ""), []),
                )
            )
        except Exception as exc:
            logger.warning(
                "_load_prior_search_summaries: skipping malformed row %r: %s",
                row.get("item_id"), exc,
            )
    # Flush any fakes minted while encoding the summaries — synchronously, before
    # the planner decider reads them (a fresh-process resume reloads the codec
    # from DB). Delta-only + no-op when disabled / no codec active.
    codec = active_codec()
    if codec is not None:
        persist_new_mappings(supabase, user_id, codec)
    return summaries


def _feed_resume_decider(planner_result: Any, slot: str = "planner_decider") -> None:
    """Emit one ``deep_search.planner`` ledger row for the RESUME decider.

    Every other deep_search stage now self-emits at its own boundary (executors,
    sector_picker, aggregator in deep_search_v4; the fresh planner decide+respond
    in planner/runner.py). The one exception is the resume decider, which runs
    raw in ``_resume_major_agent_inner`` outside ``handle_planner_turn`` — feed it
    here. Best-effort; appends to the active scope and inherits the bound run_id.
    """
    try:
        usage = planner_result.usage()
        ti = int(getattr(usage, "input_tokens", 0) or 0)
        to = int(getattr(usage, "output_tokens", 0) or 0)
        if not ti and not to:
            return
        details = getattr(usage, "details", None) or {}
        from agents.utils.agent_models import AGENT_MODELS, resolve_chain
        # ``slot``: the one planner (ONE_PLANNER_ENABLED) bills at its V4.1 slot.
        model = resolve_chain(AGENT_MODELS[slot])[0] if slot in AGENT_MODELS else None
        record_call(
            agent="deep_search.planner",
            model=model,
            agent_family="deep_search",
            tokens_in=ti,
            tokens_out=to,
            tokens_reasoning=int(details.get("reasoning_tokens", 0) or 0),
            tokens_cached=int(getattr(usage, "cache_read_tokens", 0) or 0),
        )
    except Exception:
        logger.debug("resume decider ledger feed failed", exc_info=True)


# ---------------------------------------------------------------------------
# Pause / resume helpers (Task 13.4 / 13.5)
# ---------------------------------------------------------------------------


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _find_awaiting_user(
    supabase: SupabaseClient,
    conversation_id: str,
    user_id: str,
) -> dict | None:
    """Return the most-recent open pause for this conversation, or None.

    Thin delegate to ``paused_runs.find_open_pause`` (migration 060 moved
    pause state out of agent_runs into its own delete-on-resolve table)."""
    return find_open_pause(supabase, conversation_id, user_id)


def _expired(pending: dict) -> bool:
    """Return True when the pause window has passed.

    Thin delegate to ``paused_runs.is_expired``."""
    return is_expired(pending)


def _resolve_pause_loud(supabase: SupabaseClient, run_id: str, *, where: str) -> bool:
    """resolve_pause + Logfire alarm on failure.

    A failed DELETE means the next message will re-attach to a consumed pause —
    the stale-pause guard in ``_handle_message_inner`` (``_pause_is_current``)
    is the recovery path; this event is the alert."""
    ok = resolve_pause(supabase, run_id)
    if not ok:
        _logfire.warning("paused_runs.resolve_failed", run_id=str(run_id), where=where)
    return ok


def _pause_is_current(
    supabase: SupabaseClient,
    pending: dict,
    conversation_id: str,
    current_placeholder_id: str | None,
) -> bool:
    """True when the pause's question is still the conversation's last real
    assistant turn.

    A *live* pause's question message (inserted by ``_record_deferred`` with
    ``metadata.kind="agent_question"`` and ``metadata.run_id``) is the most
    recent assistant message — EXCLUDING this turn's empty placeholder, which
    message_service inserts BEFORE handle_message runs (critical edge: without
    the exclusion every legitimate resume looks stale).

    Fail-OPEN on read errors (never drop a live pause on a flaky query)."""
    try:
        rows = (
            supabase.table("messages")
            .select("message_id, content, metadata")
            .eq("conversation_id", conversation_id)
            .eq("role", "assistant")
            .order("created_at", desc=True)
            .limit(3)
            .execute()
        ).data or []
    except Exception:
        return True
    for row in rows:
        if current_placeholder_id and row.get("message_id") == current_placeholder_id:
            continue  # this turn's own empty placeholder
        if not (row.get("content") or "").strip() and not (row.get("metadata") or {}):
            continue  # orphaned empty placeholder from a failed pause-cleanup delete
        meta = row.get("metadata") or {}
        return (
            meta.get("kind") == "agent_question"
            and str(meta.get("run_id") or "") == str(pending.get("run_id") or "")
        )
    return True  # nothing visible to judge by — fail open


def _release_agent_answer_tag(
    supabase: SupabaseClient, user_message_id: str | None
) -> None:
    """Undo the ``metadata.kind='agent_answer'`` tag on the user's reply.

    ``_resume_major_agent_inner`` tags every reply as an answer to the pending
    question before it knows what the reply actually is. When the reply turns
    out to be a NEW request and the turn is handed back to the router, that tag
    is wrong: the web and mobile chats would label the message «(جواب)».

    Best-effort — a failed patch costs only that label."""
    if not user_message_id:
        return
    try:
        supabase.table("messages").update({"metadata": {}}).eq(
            "message_id", user_message_id
        ).execute()
    except Exception as e:
        logger.warning(
            "_release_agent_answer_tag: could not clear metadata on %s: %s",
            user_message_id, e,
        )


# ---------------------------------------------------------------------------
# Deep-search plan gate (migration 197, .claude/plans/deep_search_plan_gate.md)
# ---------------------------------------------------------------------------


async def _check_deep_search_gate(
    supabase: SupabaseClient,
    user_id: str,
    *,
    entry: str,
    conversation_id: str,
) -> "DeepSearchGated | None":
    """May a NEW deep search start here? ``None`` = yes.

    Asked at all four deep_search entry points — router dispatch (``_dispatch``,
    which also covers every re-route back through ``_route``), the simple_search
    fallback on a fresh turn and on a resume, and a paused deep_search resume.
    Never on the editorial pin: ``_dispatch`` skips it, and that headless path
    publishes no gate on the ContextVar either.

    Never raises — a gate failure must not cost the turn its answer
    (``deep_search_block`` already fails open on its own reads).
    """
    from shared import quota

    gate = quota.active_deep_search_gate()
    if gate is None or not gate.active:
        return None
    try:
        block = await quota.deep_search_block(supabase, user_id, gate)
    except Exception:  # noqa: BLE001
        logger.warning("deep-search gate evaluation failed — gate open", exc_info=True)
        return None
    if block is not None:
        # No agent_runs row (no run exists); this event is the record. user_id
        # stays off it, as on dispatch.specialist.
        _logfire.info(
            "deep_search.gated",
            entry=entry,
            conversation_id=conversation_id,
            plan_id=block.plan_id,
            reason=block.reason,
            remaining=None if block.remaining is None else round(block.remaining, 2),
            used=block.used,
            limit=block.limit,
        )
    return block


def _gated_events(block: "DeepSearchGated") -> list[dict]:
    """A refused deep search, as the turn's delivery: the ``deep_search_gated``
    event (the client's upgrade offer), then the Arabic reply as one ``token`` —
    which message_service persists as the assistant message at ``done``."""
    return [
        {"type": "deep_search_gated", **block.to_event_payload()},
        {"type": "token", "text": block.reply_ar},
    ]


async def _resume_major_agent(
    pending: dict,
    user_reply: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    assistant_message_id: str | None = None,
    memory_task: "asyncio.Task | None" = None,
) -> AsyncGenerator[dict, None]:
    """Resume a paused agent run — binds the original run's id so the resume
    leg's LLM calls share it (migration 061), then delegates to the body."""
    with bind_run_id(str(pending.get("run_id", ""))):
        async for ev in _resume_major_agent_inner(
            pending=pending,
            user_reply=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev


async def _resume_major_agent_inner(
    pending: dict,
    user_reply: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    assistant_message_id: str | None = None,
    memory_task: "asyncio.Task | None" = None,
) -> AsyncGenerator[dict, None]:
    """Resume a paused agent run after the user has replied to an ask_user question.

    ``deep_search`` and ``writing`` resume through the shared
    ``DeferredToolResults`` rehydration below; ``simple_search`` resumes through
    its own family entry point (``_resume_simple_search_leg``, §13l.4). Any
    other agent_family (memory, etc.) is abandoned and re-routed fresh via the
    normal router path.

    ``assistant_message_id`` is the FK of the assistant-message placeholder
    for THIS resume turn (a new placeholder is created on every user reply
    by message_service.py). Threaded to the downstream publish step so the
    artifact produced on resume carries ``workspace_items.message_id``.

    ``memory_task`` is this message's memory agent run. Each of the three legs
    waits for it before it reads memory. Every re-route hands it on, so the turn
    never starts a second run for one message.
    """
    import base64

    from pydantic_ai import DeferredToolResults
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    run_id: str = str(pending.get("run_id", ""))
    agent_family: str = str(pending.get("agent_family", ""))

    # ── Tag the user-reply message with the run_id so history readers can
    #    correlate it. The user message was already inserted by message_service
    #    BEFORE handle_message is called; we PATCH its metadata here rather
    #    than double-inserting.
    if user_message_id:
        try:
            supabase.table("messages").update(
                {"metadata": {"kind": "agent_answer", "run_id": run_id}}
            ).eq("message_id", user_message_id).execute()
        except Exception as e:
            logger.warning("_resume_major_agent: could not patch user message metadata: %s", e)

    yield {"type": "agent_resumed", "run_id": run_id, "agent_family": agent_family}

    # ── simple_search resume (§13l.4) ───────────────────────────────────────
    # The family owns its own loop and its own rehydration, so it does NOT go
    # through the shared DeferredToolResults path below — it takes the pause row
    # whole. Before this branch existed the searcher's ask_user was write-only:
    # the row fell through to the "unsupported family" abandon below, was
    # DELETED, and the user's answer was re-routed as a brand-new turn with the
    # candidate list and the tool call gone (measured, §13j #2 / state-02).
    if agent_family == "simple_search":
        async for ev in _resume_simple_search_leg(
            pending=pending,
            user_reply=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    # ── Only deep_search + writing support resume; abandon everything else. ──
    if agent_family not in ("deep_search", "writing"):
        logger.info(
            "_resume_major_agent: agent_family=%s does not support resume; abandoning run_id=%s",
            agent_family, run_id,
        )
        _resolve_pause_loud(supabase, run_id, where="abandon_unsupported_family")
        # Re-route the user reply through the normal router.
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _route(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    if agent_family == "writing" and writer_lead_on():
        # A plan or a question put by the planner that ran before WRITER_LEAD went on
        # for this user is finished by that planner: its history holds tools the lead
        # planner does not have. The lead one saves its own plans in writer_sessions.
        from agents.writer_planner.lead.session import load_session

        _lead_session = await asyncio.to_thread(
            load_session, supabase, user_id=user_id, conversation_id=conversation_id,
        )
        if _lead_session.pending is None or not _lead_session.pending.plan:
            bind_writer_lead(None)

    # ── Rehydrate message history + build DeferredToolResults ───────────────
    # Shared by both resume families: the pause row's serialized
    # ``message_history`` bytes (written by _record_deferred via
    # planner_result.all_messages_json()) + the user's reply wrapped in a
    # DeferredToolResults keyed by the stored tool_call_id.
    try:
        raw_history = pending.get("message_history")
        if isinstance(raw_history, bytes):
            history_bytes = raw_history
        elif isinstance(raw_history, str):
            # PostgREST returns BYTEA as Postgres-native '\x'-prefixed hex
            # by default. Some serializers also produce base64 — handle both.
            if raw_history.startswith("\\x"):
                history_bytes = bytes.fromhex(raw_history[2:])
            else:
                history_bytes = base64.b64decode(raw_history)
        else:
            raise ValueError(f"unexpected message_history type: {type(raw_history)}")

        history = ModelMessagesTypeAdapter.validate_json(history_bytes)

        deferred_payload = pending.get("deferred_payload") or {}
        tool_call_id = deferred_payload.get("tool_call_id")
        if not tool_call_id:
            raise ValueError("deferred_payload missing tool_call_id")

        results = DeferredToolResults(calls={tool_call_id: user_reply})
    except Exception as exc:
        logger.error(
            "_resume_major_agent: failed to rehydrate state for run_id=%s: %s",
            run_id, exc, exc_info=True,
        )
        _resolve_pause_loud(supabase, run_id, where="rehydrate_failed")
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _route(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    # ── writing resume ──────────────────────────────────────────────────────
    # The writer_planner owns its own loop; on resume we hand it the rehydrated
    # history + the user's reply and it drives writing_executor + publish (or
    # pauses again on a 2nd present_plan round). Mirrors the fresh-dispatch
    # writing branch in _dispatch (~line 1144): completed → stream the
    # SpecialistResult; paused → re-record the pause and keep the run alive.
    if agent_family == "writing":
        yield {"type": "agent_run_started", "agent_family": "writing", "subtype": None}
        # Set when the planner pauses AGAIN and we re-record a NEW pause row on
        # the SAME run_id — the finally must then NOT resolve_pause (that would
        # delete the row we just wrote and kill the chained pause).
        _rewrote_pause = False
        # Set when the planner reports the reply was a DIFFERENT request
        # (kind='handoff'). The pause still dies in the finally — but instead of
        # streaming a result we re-route the reply through the router, below the
        # try/finally so the writing run is closed out first.
        _handoff = False
        try:
            # The files the paused writer had (router pick, saved on the pause)
            # + the reply's — not the reply's alone.
            attached_items = _load_attached_items(
                supabase,
                _resume_attachment_ids(supabase, pending, user_message_id),
                user_id,
                conversation_id,
            )
            recent_messages = _load_recent_messages(
                supabase, conversation_id, user_id=user_id, full=True,
            )
            # Resume skips the router, so there is no load_router_context value
            # to inherit — load (and encode) it here. Without this a resumed
            # writer_planner silently loses the conversation's back-story that
            # the fresh dispatch had.
            compaction_summary_md = _load_compaction_summary(
                supabase, conversation_id, user_id
            )
            resumed_task_label = (
                (pending.get("task_label") or "").strip()
                # The lead planner's documents are named by their writer.
                or ("" if writer_lead_on() else "متابعة المحادثة")
            )
            # Memory first. The planner and the writer run inside one call, so
            # there is no later point to wait in.
            await _settle_memory_writer(memory_task, conversation_id, consumer="writer_planner")
            major_input = MajorAgentInput(
                describe_query=user_reply,
                task_label=resumed_task_label,
                attached_items=attached_items,
                recent_messages=recent_messages,
                compaction_summary_md=compaction_summary_md,
                conversation_memory_md=_load_conversation_memory(
                    supabase, conversation_id, user_id
                ),
                target_item_id=None,
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
            )

            if writer_lead_on():
                _lead: dict = {}
                async for ev in _run_writer_live(
                    _lead, major_input, None, supabase,
                    assistant_message_id=assistant_message_id,
                    user_message_id=user_message_id,
                    message_history=history,
                    deferred_results=results,
                ):
                    yield ev
                wp_outcome = _lead["result"]
            else:
                wp_outcome = await _run_writer(
                    major_input,
                    None,  # subtype hint — advisory only, planner re-derives
                    supabase,
                    assistant_message_id=assistant_message_id,
                    message_history=history,
                    deferred_results=results,
                )

            if wp_outcome.kind == "paused":
                # The planner paused AGAIN (e.g. a 2nd present_plan round).
                # Mirror the deep_search chained-pause path (~line 565): mint a
                # FRESH run_id for the new pause (paused_runs.run_id is the PK —
                # reusing this leg's id would collide on INSERT and silently drop
                # the new row), then resolve THIS leg's consumed row. Keep the run
                # alive — do NOT abandon. The decider self-captures its cost via
                # the tracking hook, so no explicit feed here. _rewrote_pause
                # stops the finally from resolving the (already-resolved) old id.
                _rewrote_pause = True
                new_question, new_run_id = _record_deferred(
                    supabase=supabase,
                    planner_result=wp_outcome.planner_result,
                    planner_output=wp_outcome.deferred,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    case_id=case_id,
                    user_message_id=user_message_id,
                    agent_family="writing",
                    describe_query=user_reply,
                    # Inherit the original task_label (router did not re-run).
                    task_label=(pending.get("task_label") if pending else None),
                    pause_reason=wp_outcome.pause_reason or "clarify",
                    # Carry the files forward so the next resume still has them.
                    attached_item_ids=[s.item_id for s in attached_items],
                )
                # Close out the previous run row (superseded by the new one).
                _resolve_pause_loud(
                    supabase, run_id, where="writing_chained_pause_supersede"
                )
                yield {
                    "type": "agent_question",
                    "run_id": new_run_id or "",
                    "question": new_question,
                }
                yield {"type": "done", "usage": _zero_usage("paused")}
                yield {"type": "agent_run_finished", "agent_family": "writing"}
                return

            if wp_outcome.kind == "handoff":
                # The reply did not answer the pause — it asked for something
                # else (a lookup, a search, a procedural question). Drafting
                # cannot serve that; the router can. Fall out of the try so the
                # finally drops the pause and the writing run is closed, then
                # re-route below.
                logger.info(
                    "_resume_major_agent: writer_planner handed off run_id=%s "
                    "to the router (reason=%s)",
                    run_id, (wp_outcome.handoff_reason or "")[:160] or "unspecified",
                )
                _handoff = True
            else:
                # completed — stream the SpecialistResult (mirror fresh dispatch).
                run_result = wp_outcome.result
                for ev in run_result.sse_events:
                    yield ev
                for _text in _bubble_tokens(run_result):
                    yield {"type": "token", "text": _text}
                if (fu_ev := _follow_up_event(run_result)) is not None:
                    yield fu_ev
                for fq_ev in run_result.follow_up_events:
                    yield fq_ev
                # Writer turns carry chips only on the unified responder path
                # (empty otherwise → no event, historical shape).
                if (ns_ev := _next_steps_event(run_result.next_steps)) is not None:
                    yield ns_ev
                yield {
                    "type": "done",
                    "usage": {
                        "prompt_tokens": run_result.tokens_in or 0,
                        "completion_tokens": run_result.tokens_out or 0,
                        "model": run_result.model_used or "writer_planner_decider",
                    },
                }
        except asyncio.CancelledError:
            logger.info(
                "_resume_major_agent: writing run cancelled mid-resume run_id=%s",
                run_id,
            )
            raise
        except Exception as exc:
            logger.error(
                "_resume_major_agent: writing run failed for run_id=%s: %s",
                run_id, exc, exc_info=True,
            )
            yield {
                "type": "token",
                "text": "عذراً، حدث خطأ أثناء استئناف الكتابة. يرجى المحاولة مرة أخرى.",
            }
            yield {"type": "done", "usage": _zero_usage("error")}
        finally:
            # The pause is consumed (resumed to completion / error / cancel) —
            # drop the row so it can't be resumed again. Skip when we re-wrote a
            # chained pause: that branch already resolved THIS leg's row and
            # persisted a NEW row under a fresh run_id which must survive.
            if not _rewrote_pause:
                _resolve_pause_loud(supabase, run_id, where="writing_resume_finally")

        yield {"type": "agent_run_finished", "agent_family": "writing"}

        # ── Handoff → the router owns the rest of this turn ──────────────────
        # Emitted AFTER agent_run_finished so the client sees the writing run
        # closed before whatever family the router picks opens its own. The
        # reply is no longer an answer to a question, so its agent_answer tag is
        # released.
        if _handoff:
            _release_agent_answer_tag(supabase, user_message_id)
            async for ev in _route(
                question=user_reply,
                supabase=supabase,
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
                user_message_id=user_message_id,
                assistant_message_id=assistant_message_id,
                memory_task=memory_task,
            ):
                yield ev
        return

    # ── Deep-search plan gate (migration 197) — before the planner resumes ──
    # A deep_search pause is always phase 1, so this leg is where the run would
    # start retrieving: gate it like a fresh dispatch, before the decider spends
    # anything. A refused resume MUST resolve its pause row — left open, every
    # next message would be pulled back into this run. The reply keeps its
    # agent_answer tag: it did answer the question.
    gated = await _check_deep_search_gate(
        supabase, user_id, entry="ds_resume", conversation_id=conversation_id,
    )
    if gated is not None:
        _resolve_pause_loud(supabase, run_id, where="deep_search_gated")
        for ev in _gated_events(gated):
            yield ev
        yield {"type": "done", "usage": _zero_usage("deep_search_gated")}
        yield {"type": "agent_run_finished", "agent_family": "deep_search"}
        return

    # ── Resume the planner_decider (phase 1) with the user's answer ──────────
    # The two-phase planner resumes ONLY phase 1 here — it yields a
    # PlannerDecision. Phases 2–3 then run via _run_deep_search(decision=...),
    # the same convergence point as a fresh dispatch.
    #
    # Phase C: the decider's deps_type is now PlannerDeps (no longer None) — we
    # build a minimal deps object so the resume call still satisfies the
    # decider's contract. The comprehension surface is hydrated here too: the
    # user's clarification reply is already in `messages` (patched above before
    # this resume entry), so `recent_messages` reload picks it up. The decider
    # itself reads its prior turn's bytes from `message_history`, so the
    # rendered comprehension is the *post-pause* world, not the pre-pause one
    # (per §6.3.1).
    #
    # Live progress: same queue bridge as the fresh dispatch (see _dispatch's
    # deep_search branch). Opened HERE so the resume decider's deps carry the
    # sink too — without it a resumed run would show no progress at all. The
    # queue is drained by the bridge around the _run_deep_search call below; if
    # the decider pauses again we return early and the queue is simply dropped.
    # The tracker itself is painted only once the decider has accepted the reply
    # (below): a hand-back must not start one, or the client seals a deep_search
    # chip onto whatever the router answers. Until then the client shows its
    # generic indicator.
    ds_t0 = perf_counter()
    progress_q: asyncio.Queue[dict] = asyncio.Queue()
    total_sources = 0

    try:
        import httpx as _httpx

        from agents.deep_search_v4.planner import PlannerDecision, build_planner_deps
        from agents.deep_search_v4.planner.agent import (
            create_planner_decider,
            PLANNER_DECIDER_LIMITS,
        )
        from agents.utils.embeddings import embed_regulation_query_alibaba
        from shared.config import get_settings as _get_settings
        from pydantic_ai import DeferredToolRequests

        _resume_case_brief = (
            _load_case_brief(supabase, case_id, user_id) if case_id else None
        )
        _resume_prior_searches = _load_prior_search_summaries(
            supabase, conversation_id, user_id,
        )
        # The files the paused search had (the router's pick, saved on the
        # pause) + the reply's. Computed once: the search below (phases 2–3)
        # loads the same list.
        _resume_attachment_id_list = _resume_attachment_ids(
            supabase, pending, user_message_id,
        )
        _resume_attached_items = _load_attached_items(
            supabase,
            _resume_attachment_id_list,
            user_id,
            conversation_id,
        )
        _resume_recent_messages = _load_recent_messages(
            supabase, conversation_id, user_id=user_id, full=True,
        )
        # Resume skips the router, so there is no load_router_context value to
        # inherit — load (and encode) it here. Loaded ONCE and reused by the
        # phase-2/3 MajorAgentInput below, so the resume leg still costs a single
        # read. Without it a resumed decider loses the back-story the fresh
        # dispatch had, which is the same bug in a different path.
        _resume_compaction_summary = _load_compaction_summary(
            supabase, conversation_id, user_id
        )
        # Same for the memory, once the memory agent is done with this reply: one
        # read for this leg, reused below.
        await _settle_memory_writer(memory_task, conversation_id, consumer="deep_planner")
        _resume_conversation_memory = _load_conversation_memory(
            supabase, conversation_id, user_id
        )
        _resume_settings = _get_settings()
        _resume_analyzer = ((pending or {}).get("deferred_payload") or {}).get("analyzer") or {}
        _resume_checked = bool(_resume_analyzer.get("checked")) or not analyzer_enabled(user_id)

        # Rebuild the WI alias map on resume — PlannerDeps is never persisted
        # across pause, so the map has to be reconstructed from the same
        # surfaces the original dispatch saw.
        _resume_alias_map: dict[int, str] = {}
        for _p in _resume_prior_searches:
            if _p.wi_seq is not None and _p.item_id:
                _resume_alias_map[int(_p.wi_seq)] = _p.item_id
        for _s in _resume_attached_items:
            if _s.wi_seq is not None and _s.item_id:
                _resume_alias_map[int(_s.wi_seq)] = _s.item_id

        # وضع السرية: mask the attached items' inline content_md/title for the
        # decider (parity with fresh dispatch). Copies only; alias map built above
        # from the REAL ids. On resume the list holds the paused search's files
        # plus the reply's (_resume_attachment_ids). case_brief +
        # prior_searches were already encoded/persisted inside their loaders.
        _resume_attached_items = _encode_attached_for_planner(_resume_attached_items)

        # The one planner (ONE_PLANNER_ENABLED, one_planner.md): the reply comes back
        # to the planner that asked, so «بحث شامل» must be offered here too — this is
        # where «ابغى بحث شامل» in answer to its question lands (convo fa4fd43c,
        # 2026-11-27). Built before the persist below (its data block is encoded).
        _resume_offer = None
        if _one_planner_on(user_id):
            _resume_offer = await _resume_extended_offer(
                supabase,
                pending=pending,
                user_id=user_id,
                conversation_id=conversation_id,
                reply_item_ids=[str(s.item_id) for s in _resume_attached_items if getattr(s, "item_id", None)],
                wi_alias_map=_resume_alias_map,
            )

        async with _httpx.AsyncClient(timeout=30.0) as _resume_http:
            # Flush any attached-item fakes minted just above before the resume
            # decider LLM reads them. Delta-only + no-op when disabled / no codec.
            from backend.app.services.masking_service import (
                active_codec as _active_codec,
                persist_new_mappings as _persist_new_mappings,
            )
            _persist_new_mappings(supabase, user_id, _active_codec())

            _resume_deps = build_planner_deps(
                supabase=supabase,
                embedding_fn=embed_regulation_query_alibaba,
                http_client=_resume_http,
                jina_api_key=_resume_settings.JINA_RERANKER_API_KEY or "",
                user_id=user_id,
                conversation_id=conversation_id,
                case_brief=_resume_case_brief,
                recent_messages=_resume_recent_messages,
                compaction_summary_md=_resume_compaction_summary,
                conversation_memory_md=_resume_conversation_memory,
                prior_searches=_resume_prior_searches,
                attached_items=_resume_attached_items,
                wi_alias_map=_resume_alias_map,
                # Live progress sink — drained by the bridge below.
                emit_sse=progress_q.put_nowait,
                analyzer_handoff=_resume_analyzer.get("handoff"),
                analyzer_checked=_resume_checked,
            )
            # «البحث التكميلي»: the same open points as the fresh leg (flagged only).
            if getattr(_resume_deps, "supplementary_on", False):
                await asyncio.to_thread(
                    _load_planner_open_points, supabase, _resume_deps, _resume_prior_searches,
                )
                await asyncio.to_thread(
                    _load_planner_prior_refs, supabase, _resume_deps, _resume_prior_searches,
                )

            # Same tool set as the fresh leg. The argument is passed only when
            # Completion Search is on for this user: off = today's call, unchanged.
            # «البحث التكميلي» follows the same rule, so a resumed turn can name
            # the reports it completes exactly as a fresh one can.
            _resume_sup_kw = (
                {"supplementary": True} if getattr(_resume_deps, "supplementary_on", False) else {}
            )
            if getattr(_resume_deps, "one_planner", False):
                # The one planner on V4.1, with the turn's «بحث شامل» offer.
                _resume_deps.extended_offer = _resume_offer
                planner_decider = create_planner_decider(
                    completion_search=bool(getattr(_resume_deps, "completion_search", False)),
                    one_planner=True,
                    extended=_resume_offer,
                    **_resume_sup_kw,
                )
            else:
                planner_decider = (
                    create_planner_decider(completion_search=True, **_resume_sup_kw)
                    if getattr(_resume_deps, "completion_search", False)
                    else create_planner_decider(**_resume_sup_kw)
                )
            planner_result = await planner_decider.run(
                "",  # user_prompt unused on resume — history provides full context
                message_history=history,
                deferred_tool_results=results,
                deps=_resume_deps,
                usage_limits=PLANNER_DECIDER_LIMITS,
            )
            planner_output = planner_result.output
            # The resume decider runs raw (not run_tracked) and outside
            # handle_planner_turn's stats, so feed its cost to the ledger
            # (run_id already bound by the wrapper).
            _feed_resume_decider(
                planner_result,
                slot="deep_planner" if getattr(_resume_deps, "one_planner", False) else "planner_decider",
            )
    except Exception as exc:
        logger.error(
            "_resume_major_agent: planner resume failed for run_id=%s: %s",
            run_id, exc, exc_info=True,
        )
        _resolve_pause_loud(supabase, run_id, where="planner_resume_failed")
        yield {"type": "agent_run_finished", "agent_family": "deep_search"}
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _route(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    # ── Another pause? (chained ask_user) ───────────────────────────────────
    if isinstance(planner_output, DeferredToolRequests):
        new_question, new_run_id = _record_deferred(
            supabase=supabase,
            planner_result=planner_result,
            planner_output=planner_output,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            agent_family="deep_search",
            describe_query=user_reply,
            # Inherit the original task_label from the paused row so the chained
            # pause carries the same label forward (router did not re-run here).
            task_label=(pending.get("task_label") if pending else None),
            analyzer=_resume_analyzer or None,
            extended=(_offer_pause_payload(_resume_deps) if getattr(_resume_deps, "one_planner", False) else None),
            # Carry the files forward so the next resume still has them.
            attached_item_ids=[s.item_id for s in _resume_attached_items],
        )
        # Close out the previous run row (it's superseded by the new one).
        _resolve_pause_loud(supabase, run_id, where="ds_chained_pause_supersede")
        yield {"type": "agent_question", "run_id": new_run_id or "", "question": new_question}
        yield {"type": "done", "usage": _zero_usage("paused")}
        return

    # ── The one planner planned «بحث شامل» — a plan card, under a new run id ──
    from agents.deep_search_v4.planner.agent import _is_extended_plan

    if _is_extended_plan(planner_output):
        from agents.deep_search_v4.extended.wiring import ExtendedTurn as _ExtendedTurn
        from agents.deep_search_v4.planner.prompts import compose_resumed_query as _compose_resumed

        _card_task_label = (pending.get("task_label") if pending else None) or ""
        try:
            _card_query = _compose_resumed(planner_result.all_messages()) or user_reply
        except Exception:  # noqa: BLE001 - never lose the card over the query text
            _card_query = user_reply
        _card_run_id = str(uuid.uuid4())
        planned = await _one_planner_card(
            supabase,
            input=MajorAgentInput(
                describe_query=_card_query,
                task_label=_card_task_label or "متابعة المحادثة",
                attached_items=[],
                recent_messages=_resume_recent_messages,
                target_item_id=None,
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
                analyzer_handoff=_resume_analyzer.get("handoff"),
                analyzer_checked=_resume_checked,
            ),
            turn=_ExtendedTurn(
                run_id=_card_run_id, user_message_id=user_message_id, task_label=_card_task_label,
            ),
            offer=_resume_offer,
            raw_plan=planner_output,
            planner_result=planner_result,
            recent_messages=_resume_recent_messages,
            query=_card_query,
        )
        if planned is not None:
            # Same events as a chained ask_user pause (and as the fresh card).
            _resolve_pause_loud(supabase, run_id, where="ds_extended_card_supersede")
            yield {
                "type": "agent_question",
                "run_id": _card_run_id,
                "question": planned.question,
                "pause_reason": _EXTENDED_PAUSE_REASON,
            }
            yield {"type": "done", "usage": _zero_usage("paused")}
            return
        # No card (the workspace filled meanwhile, a failed write): run the plan as
        # one search covering what it planned.
        logger.info("_resume_major_agent: one planner's plan got no card run_id=%s — one search", run_id)
        planner_output = _single_search_of_plan(planner_output)

    # ── PlannerDecision.aborted — give up on deep_search, re-route fresh ────
    if isinstance(planner_output, PlannerDecision) and planner_output.aborted:
        logger.info(
            "_resume_major_agent: planner handed off run_id=%s to the router "
            "(reason=%s)",
            run_id, (planner_output.rationale or "")[:160] or "unspecified",
        )
        _resolve_pause_loud(supabase, run_id, where="planner_aborted")
        # Same order as the writer's hand-off: the client sees this run closed
        # before whatever family the router picks opens its own.
        yield {"type": "agent_run_finished", "agent_family": "deep_search"}
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _route(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    # ── PlannerDecision.already_covered — check what we hold, do not search ─
    # A reply to a planner question never passes the router, so this is the one
    # place such a turn can reach the analyzer (plan artifact_analyzer.md D14).
    if (
        isinstance(planner_output, PlannerDecision)
        and may_revert(planner_output, _resume_deps)
    ):
        _resolve_pause_loud(supabase, run_id, where="planner_reverted")
        yield {"type": "agent_run_finished", "agent_family": "deep_search"}
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _run_prior_check(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            task_label=(pending or {}).get("task_label") or user_reply[:80],
            target_item_id=None,
            attached_item_ids=[],
            compaction_summary_md=_resume_compaction_summary,
            conversation_memory_md=_resume_conversation_memory,
            after_revert=True,
        ):
            yield ev
        return

    # ── Unexpected output type — bail out cleanly ───────────────────────────
    if not isinstance(planner_output, PlannerDecision):
        logger.error(
            "_resume_major_agent: unexpected planner output type=%s for run_id=%s",
            type(planner_output), run_id,
        )
        _resolve_pause_loud(supabase, run_id, where="unexpected_planner_output")
        yield {"type": "token", "text": "حدث خطأ أثناء استئناف البحث. يرجى المحاولة مرة أخرى."}
        yield {"type": "done", "usage": _zero_usage("error")}
        return

    # The reply was an answer: this turn is a search, so the tracker can start.
    yield _make_progress("planning", "استئناف البحث وتحليل الردّ")

    t0 = perf_counter()
    run_result: SpecialistResult | None = None
    status = "ok"
    err_payload: dict | None = None

    try:
        # The same files the decider resume had (saved pause files + the reply's).
        attached_items = _load_attached_items(
            supabase,
            _resume_attachment_id_list,
            user_id,
            conversation_id,
        )
        recent_messages = _load_recent_messages(
            supabase, conversation_id, user_id=user_id, full=True,
        )
        # On resume the router has NOT re-run, so task_label is inherited from
        # the paused agent_runs row (populated at original dispatch time). Fall
        # back to a placeholder if missing — keeps the required MajorAgentInput
        # field satisfied without inventing data.
        resumed_task_label = (pending.get("task_label") or "").strip() or "متابعة المحادثة"
        # The search runs on the original message + the planner's question(s) +
        # the user's reply, word for word — never the bare reply alone, and
        # never a planner rewording (the planner no longer restates).
        from agents.deep_search_v4.planner.prompts import compose_resumed_query

        try:
            resumed_query = compose_resumed_query(planner_result.all_messages())
        except Exception:  # never lose the search over the query text
            logger.warning(
                "_resume_major_agent: could not compose the resumed query for "
                "run_id=%s; searching on the reply alone", run_id, exc_info=True,
            )
            resumed_query = ""
        resumed_query = resumed_query or user_reply
        # البحث أولاً survives the pause: the same lookup as _route. A search
        # report is only written when a search finishes, so a user who was new
        # when the search paused is still new here.
        from agents.utils.search_first import is_search_newcomer, render_responder_note

        _resume_first_search = await asyncio.to_thread(
            is_search_newcomer, supabase, user_id,
        )
        major_input = MajorAgentInput(
            describe_query=resumed_query,
            task_label=resumed_task_label,
            attached_items=attached_items,
            recent_messages=recent_messages,
            # Reuse the value the decider resume above already loaded + encoded
            # — no second read on the same leg.
            compaction_summary_md=_resume_compaction_summary,
            conversation_memory_md=_resume_conversation_memory,
            target_item_id=None,
            first_search_note=render_responder_note(_resume_first_search),
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            analyzer_handoff=_resume_analyzer.get("handoff"),
            analyzer_checked=_resume_checked,
        )

        # Phases 2–3 run via the same convergence point as fresh dispatch.
        # decision is supplied → phase 1 is skipped → cannot pause again.
        # Same live-progress queue bridge as _dispatch: run it as a task, drain
        # the queue while it works, yield each translated event immediately.
        # Completion Search (completion_search.md §4.4): the texts pinned in this
        # run — before the pause (rebuilt from the history's tags and the card) and
        # during the resumed decider leg (still on _resume_deps) — go with the
        # search. Phases 2–3 run on fresh deps, and without this hand-over the
        # `statute_articles` block would be empty after every clarifying question.
        _carried_pins, _carried_events = await _completion_pins_after_resume(
            _resume_deps, planner_result,
        )
        _carried = (
            {"carried_pins": _carried_pins, "carried_events": _carried_events}
            if (_carried_pins or _carried_events) else {}
        )
        ds_task = asyncio.create_task(
            _run_deep_search(
                major_input, supabase, decision=planner_output,
                assistant_message_id=assistant_message_id,
                emit_sse=progress_q.put_nowait,
                **_carried,
            )
        )
        try:
            while not ds_task.done():
                try:
                    raw = await asyncio.wait_for(
                        progress_q.get(), timeout=_PROGRESS_POLL_S
                    )
                except asyncio.TimeoutError:
                    continue
                prog = _progress_from_planner_event(raw)
                if prog is None:
                    continue
                total_sources += _progress_sources(prog)
                yield prog

            while True:  # tail drain
                try:
                    raw = progress_q.get_nowait()
                except asyncio.QueueEmpty:
                    break
                prog = _progress_from_planner_event(raw)
                if prog is None:
                    continue
                total_sources += _progress_sources(prog)
                yield prog

            ds_outcome = await ds_task  # re-raises on failure
        finally:
            # Generator closed / body raised → never orphan the run.
            # CancelledError is NOT swallowed.
            if not ds_task.done():
                ds_task.cancel()

        run_result = ds_outcome.result

        yield _make_progress(
            "done",
            "اكتمل البحث",
            sources=total_sources,
            elapsed_s=round(perf_counter() - ds_t0, 1),
        )

        # Skip events already streamed LIVE via the progress queue (executor topic
        # lines tagged `streamed`) — kept on `_events` for forensic dumps, but
        # re-yielding here would double-send them.
        for ev in run_result.sse_events:
            if ev.get("streamed"):
                continue
            yield ev

        for _text in _bubble_tokens(run_result):
            yield {"type": "token", "text": _text}
        if (fu_ev := _follow_up_event(run_result)) is not None:
            yield fu_ev
        for fq_ev in run_result.follow_up_events:
            yield fq_ev

        # Chips after the last token, before done — the resume leg is where
        # deliveries got dropped before ([responder-resume]); mirror _dispatch.
        if (ns_ev := _next_steps_event(run_result.next_steps)) is not None:
            yield ns_ev

        yield {
            "type": "done",
            "usage": {
                "prompt_tokens": run_result.tokens_in or 0,
                "completion_tokens": run_result.tokens_out or 0,
                "model": run_result.model_used or "deep_search_v4",
            },
        }

    except asyncio.CancelledError:
        # Convo-1 forensics bug #2: cancellation during resume must NOT persist
        # as status='ok'. See _dispatch sibling handler for the rationale.
        logger.info(
            "_resume_major_agent: deep_search run cancelled mid-resume run_id=%s",
            run_id,
        )
        status = "cancelled"
        err_payload = {
            "type": "CancelledError",
            "message": "resume cancelled mid-run",
        }
        raise

    except Exception as exc:
        logger.error(
            "_resume_major_agent: deep_search run failed for run_id=%s: %s",
            run_id, exc, exc_info=True,
        )
        status = "error"
        err_payload = {"type": type(exc).__name__, "message": str(exc)[:500]}
        yield {
            "type": "token",
            "text": "عذراً، حدث خطأ أثناء استئناف البحث. يرجى المحاولة مرة أخرى.",
        }
        yield {"type": "done", "usage": _zero_usage("error")}

    finally:
        # Cost self-emits at each stage's boundary (executors / sector_picker /
        # aggregator in deep_search_v4, planner respond in planner/runner.py;
        # the resume decider fed above) — all inside the capture scope. Nothing
        # to feed here.
        # The pause is consumed (resumed to completion / error / cancel) — drop
        # the paused_runs row so it can't be resumed again. status / err_payload
        # are surfaced via the Logfire span + SSE; no DB row to flip.
        _resolve_pause_loud(supabase, run_id, where="ds_resume_finally")

    yield {"type": "agent_run_finished", "agent_family": "deep_search"}


def _note_simple_search_handoff(
    ss_outcome: Any,
    *,
    leg: str,
    conversation_id: str,
    span: Any = None,
) -> str:
    """Log + stamp one simple_search → deep_search hand-off. Returns its code.

    Plan ``simple_search_compliance_path.md`` §6: the hand-off now fires on
    simple_search FAILURES too (``fallback_reason`` set), not only on the
    searcher's deliberate abort. Both legs (fresh dispatch, resume) emit the
    same ``simple_search.handoff_deep_search`` event so ONE Logfire query counts
    the fallback rate across them — a high rate means the router or the
    searcher is wrong, not that the fallback is working. ``span`` is the
    dispatch span when there is one (fresh leg): it gets ``dispatch.fallback``
    — the failure code, or ``searcher_abort`` for a deliberate abort.

    Duck-typed reads (``getattr``): the orchestration tests script a local
    stand-in for the C1 result, and an older family build has no
    ``fallback_reason`` at all. Never raises — telemetry must not cost the turn
    its answer.
    """
    reason = str(getattr(ss_outcome, "fallback_reason", "") or "")
    abort_reason = str(getattr(ss_outcome, "abort_reason", "") or "")
    code = reason or "searcher_abort"
    if reason:
        logger.warning(
            "simple_search %s FAILED for conversation %s — falling back to "
            "deep_search (fallback_reason=%s, abort_reason=%s)",
            leg, conversation_id, reason, abort_reason or "unspecified",
        )
    else:
        logger.info(
            "simple_search %s aborted for conversation %s — handing off to "
            "deep_search (reason=%s)",
            leg, conversation_id, abort_reason or "unspecified",
        )
    try:
        if span is not None:
            span.set_attributes({"dispatch.fallback": code})
        _logfire.info(
            "simple_search.handoff_deep_search",
            leg=leg,
            conversation_id=conversation_id,
            fallback=code,
            fallback_reason=reason,
        )
    except Exception:  # noqa: BLE001 — telemetry only
        pass
    return code


async def _resume_simple_search_leg(
    *,
    pending: dict,
    user_reply: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    assistant_message_id: str | None = None,
    memory_task: "asyncio.Task | None" = None,
) -> AsyncGenerator[dict, None]:
    """Resume a paused ``simple_search`` run with the user's reply (§13l.4).

    The family's own entry point does the rehydrating: the pause row carries the
    searcher's ``message_history`` + ``deferred_payload``, and
    ``resume_simple_search`` feeds the reply back into the same run. Everything
    after that is the fresh-dispatch shape — messages, cards, a possible SECOND
    pause, a possible abort — so this leg handles it the same way ``_dispatch``
    does, and the pause row is resolved exactly once.
    """
    run_id: str = str(pending.get("run_id", ""))

    yield {"type": "agent_run_started", "agent_family": "simple_search", "subtype": None}

    # Imported here, not at module scope: a deploy where the family half of the
    # §13l wave has NOT landed must fail loudly at the one call site instead of
    # taking the whole orchestrator down at import time.
    try:
        from agents.simple_search.runner import resume_simple_search
    except ImportError as exc:
        logger.error(
            "_resume_simple_search_leg: resume_simple_search is missing — the "
            "simple_search family does not implement §13l.4 in this build "
            "(run_id=%s): %s", run_id, exc, exc_info=True,
        )
        _logfire.error(
            "simple_search.resume_unavailable",
            run_id=run_id,
            conversation_id=conversation_id,
            error=str(exc)[:200],
        )
        # The pause is unconsumable — drop it and give the user an answer via the
        # normal router rather than a dead turn. The alarm above is the signal.
        _resolve_pause_loud(supabase, run_id, where="ss_resume_symbol_missing")
        yield {"type": "agent_run_finished", "agent_family": "simple_search"}
        _release_agent_answer_tag(supabase, user_message_id)
        async for ev in _route(
            question=user_reply,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        ):
            yield ev
        return

    # Set when a pause row must SURVIVE this leg (the searcher asked again). The
    # finally must then not resolve — same discipline as the writing branch's
    # `_rewrote_pause`, and for the same reason: resolving would delete the row
    # the next turn has to resume.
    _keep_pause = False
    # Resume skips the router. Memory first, then one read for this leg, reused by
    # the hand-off.
    await _settle_memory_writer(memory_task, conversation_id, consumer="other")
    conversation_memory_md = _load_conversation_memory(
        supabase, conversation_id, user_id
    )
    try:
        try:
            ss_outcome = await resume_simple_search(
                user_reply,
                pending,
                supabase,
                user_id,
                conversation_id,
                case_id,
                # Parity with the fresh dispatch, which hands the family the same
                # window it hands the planners. The pause row rehydrates the RUN;
                # it does not carry the conversation the run is happening in.
                recent_messages=_load_recent_messages(
                    supabase, conversation_id, user_id=user_id
                ),
                conversation_memory_md=conversation_memory_md,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — §6: hand off, never banner
            # Defence in depth (plan simple_search_compliance_path.md §6). The
            # runner now contains its own searcher failures, but anything that
            # still ESCAPES the family — this is where 93fafee7's resume leg
            # showed «عذراً، حدث خطأ أثناء استئناف البحث» — becomes the same
            # aborted shape the runner returns, so the abort branch below answers
            # it through deep_search with the reply and the full conversation
            # window. Contained HERE, around the family call only, and not in the
            # outer ``except``: by the time that one fires, either deep_search
            # itself failed (nothing left to fall back to) or part of a
            # simple_search answer was already streamed, and a second answer on
            # top of it would be worse than the banner.
            logger.error(
                "_resume_simple_search_leg: resume_simple_search raised for "
                "run_id=%s — falling back to deep_search: %s",
                run_id, exc, exc_info=True,
            )
            ss_outcome = _ss_fallback_result(_SS_FALLBACK_RUNNER_ERROR)

        # ── Abort → hand off to deep_search ─────────────────────────────────
        # Same precedent as the fresh-dispatch branch in _dispatch: the searcher
        # has established this is not a lookup, the router already established it
        # is a legal question, and there is exactly one family left. Going
        # straight there is deterministic and terminal — re-routing could loop.
        # Since §6 this is ALSO the failure path: a searcher that exhausted its
        # limits or raised, a loop with nothing accepted, and the escape caught
        # just above all arrive here as ``aborted`` + ``fallback_reason``. The
        # pause row is still consumed by the finally — harmless now, because the
        # reply is answered by deep_search instead of being lost to a banner.
        if ss_outcome.aborted:
            _note_simple_search_handoff(
                ss_outcome, leg="resume", conversation_id=conversation_id,
            )
            # Deep-search plan gate (migration 197): a refused hand-off answers
            # with the refusal instead. This leg's pause row is consumed by the
            # finally below, exactly as on every other outcome here.
            gated = await _check_deep_search_gate(
                supabase, user_id, entry="ss_resume_fallback",
                conversation_id=conversation_id,
            )
            if gated is not None:
                for ev in _gated_events(gated):
                    yield ev
                yield {"type": "done", "usage": _zero_usage("deep_search_gated")}
                yield {"type": "agent_run_finished", "agent_family": "simple_search"}
                return
            major_input = MajorAgentInput(
                describe_query=user_reply,
                task_label=(pending.get("task_label") or "").strip() or "متابعة المحادثة",
                attached_items=_load_attached_items(
                    supabase, [], user_id, conversation_id
                ),
                recent_messages=_load_recent_messages(
                    supabase, conversation_id, user_id=user_id, full=True,
                ),
                compaction_summary_md=_load_compaction_summary(
                    supabase, conversation_id, user_id
                ),
                conversation_memory_md=conversation_memory_md,
                target_item_id=None,
                # No welcome on any resume leg: resolve_welcome runs in _route
                # only, so a run that paused can never re-greet mid-conversation.
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
            )
            ds_handoff = await _run_deep_search(
                major_input, supabase, assistant_message_id=assistant_message_id,
            )
            if ds_handoff.kind == "paused":
                # A FRESH run_id is minted for the planner's row (paused_runs.run_id
                # is the PK — reusing this leg's would collide on INSERT); this
                # leg's row is dropped by the finally below.
                new_question, new_run_id = _record_deferred(
                    supabase=supabase,
                    planner_result=ds_handoff.planner_result,
                    planner_output=ds_handoff.deferred,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    case_id=case_id,
                    user_message_id=user_message_id,
                    agent_family="deep_search",
                    describe_query=user_reply,
                    task_label=(pending.get("task_label") if pending else None),
                    # What this leg searched with, so its resume has the same files.
                    attached_item_ids=[s.item_id for s in major_input.attached_items],
                )
                yield {
                    "type": "agent_question",
                    "run_id": new_run_id or "",
                    "question": new_question,
                }
                yield {"type": "done", "usage": _zero_usage("paused")}
                yield {"type": "agent_run_finished", "agent_family": "simple_search"}
                return

            if ds_handoff.kind == "reverted":
                # The planner found the answer already held: no search ran and
                # there is no result to stream. Answer from what we hold, the
                # same move the deep_search dispatch makes (it used to read
                # ``None.sse_events`` here and end the turn on the error banner).
                yield {"type": "agent_run_finished", "agent_family": "simple_search"}
                async for ev in _run_prior_check(
                    question=user_reply,
                    supabase=supabase,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    case_id=case_id,
                    user_message_id=user_message_id,
                    assistant_message_id=assistant_message_id,
                    task_label=(pending.get("task_label") or "").strip() or user_reply[:80],
                    target_item_id=None,
                    attached_item_ids=[],
                    compaction_summary_md=major_input.compaction_summary_md,
                    conversation_memory_md=conversation_memory_md,
                    after_revert=True,
                ):
                    yield ev
                return

            ds_result = ds_handoff.result
            for ev in ds_result.sse_events:
                if ev.get("streamed"):
                    continue
                yield ev
            for _text in _bubble_tokens(ds_result):
                yield {"type": "token", "text": _text}
            if (fu_ev := _follow_up_event(ds_result)) is not None:
                yield fu_ev
            for fq_ev in ds_result.follow_up_events:
                yield fq_ev
            if (ns_ev := _next_steps_event(ds_result.next_steps)) is not None:
                yield ns_ev
            yield {
                "type": "done",
                "usage": {
                    "prompt_tokens": ds_result.tokens_in or 0,
                    "completion_tokens": ds_result.tokens_out or 0,
                    "model": ds_result.model_used or "deep_search_v4",
                },
            }
            yield {"type": "agent_run_finished", "agent_family": "simple_search"}
            return

        delivered = [m for m in ss_outcome.chat_messages if m and m.strip()]
        answer_text = "\n\n".join(delivered)
        ss_question = (ss_outcome.question_text or "").strip()

        for ev in ss_outcome.sse_events:
            if ev.get("streamed"):
                continue
            yield ev

        # ── The searcher asked AGAIN ────────────────────────────────────────
        if ss_outcome.paused and not ss_question:
            # Same guard as the fresh-dispatch branch: a pause with nothing to
            # ask must not survive as an invisible row. This leg's row goes in
            # the finally; a NEW one the runner may have opened goes here.
            logger.warning(
                "simple_search resume paused with an empty question_text "
                "(conversation %s) — resolving the orphan pause row",
                conversation_id,
            )
            orphan = _own_simple_search_pause(supabase, conversation_id, user_id)
            orphan_id = str((orphan or {}).get("run_id") or "")
            if orphan_id and orphan_id != run_id:
                _resolve_pause_loud(
                    supabase, orphan_id, where="ss_pause_without_question"
                )
        elif ss_outcome.paused:
            open_row = _own_simple_search_pause(supabase, conversation_id, user_id)
            if open_row is not None:
                next_run_id = str(open_row.get("run_id") or "")
                pause_reason = str(open_row.get("pause_reason") or "clarify")
                if answer_text:
                    yield {"type": "token", "text": answer_text}
                _persist_paused_delivery(
                    supabase,
                    conversation_id=conversation_id,
                    answer_text=answer_text,
                    artifact_ids=list(ss_outcome.created_item_ids),
                    question=ss_question,
                    run_id=next_run_id,
                    pause_reason=pause_reason,
                )
                if next_run_id and next_run_id != run_id:
                    # The runner opened a NEW row — this leg's is superseded and
                    # must go now (the finally is skipped so the new one lives).
                    _resolve_pause_loud(
                        supabase, run_id, where="ss_resume_chained_pause_supersede"
                    )
                _keep_pause = True
                yield {
                    "type": "agent_question",
                    "run_id": next_run_id,
                    "question": ss_question,
                    "pause_reason": pause_reason,
                }
                yield {"type": "done", "usage": _zero_usage("paused")}
                yield {"type": "agent_run_finished", "agent_family": "simple_search"}
                return

            # paused=True with no row of ours: the runner declined to re-open the
            # slot (§13l.3) or the write failed. Deliver the question as text —
            # this leg's row is consumed by the finally, and the user's answer
            # comes back as a fresh routed turn.
            logger.warning(
                "simple_search resume paused for conversation %s with no pause "
                "row of its own — delivering the question as text (§13l.3)",
                conversation_id,
            )
            if ss_question:
                delivered = delivered + [ss_question]
                answer_text = "\n\n".join(delivered)

        # Unified responder only: the follow-up question as the bubble's last
        # paragraph — never on a paused leg (its question was just delivered).
        _ss_follow_up = (
            None if ss_outcome.paused
            else (getattr(ss_outcome, "follow_up_question", None) or "").strip() or None
        )
        if _ss_follow_up:
            from agents.utils.history import compose_bubble

            answer_text = compose_bubble(answer_text, None, _ss_follow_up)
        if answer_text:
            yield {"type": "token", "text": answer_text}
        if _ss_follow_up:
            yield {
                "type": "follow_up",
                "question": _ss_follow_up,
                "basis": (getattr(ss_outcome, "question_basis", None) or "").strip()
                or None,
            }
        # Chips only on a clean delivery: a paused run that fell through to here
        # just delivered its question as text, and chips would compete with it.
        if not ss_outcome.paused and (
            ns_ev := _next_steps_event(
                _coerce_next_steps(getattr(ss_outcome, "next_steps", None))
            )
        ) is not None:
            yield ns_ev
        yield {
            "type": "done",
            "usage": _zero_usage("simple_search"),
        }

    except asyncio.CancelledError:
        logger.info(
            "_resume_simple_search_leg: cancelled mid-resume run_id=%s", run_id,
        )
        raise
    except Exception as exc:
        # Reached only AFTER the family returned: a failure escaping the family
        # itself was already turned into a deep_search hand-off above. What is
        # left is deep_search failing on that hand-off (nothing left to fall
        # back to) or delivery failing mid-stream (a second answer would stack
        # on a partial one) — the generic banner stands for both.
        logger.error(
            "_resume_simple_search_leg: resume failed for run_id=%s: %s",
            run_id, exc, exc_info=True,
        )
        yield {
            "type": "token",
            "text": "عذراً، حدث خطأ أثناء استئناف البحث. يرجى المحاولة مرة أخرى.",
        }
        yield {"type": "done", "usage": _zero_usage("error")}
    finally:
        # Consumed (answered / aborted / errored / cancelled) → the row goes, so
        # it can never be resumed twice. Skipped only when a pause row must
        # survive this leg (the chained-pause branch above).
        if not _keep_pause:
            _resolve_pause_loud(supabase, run_id, where="ss_resume_finally")

    yield {"type": "agent_run_finished", "agent_family": "simple_search"}


def _record_deferred(
    *,
    supabase: SupabaseClient,
    planner_result: Any,
    planner_output: Any,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    agent_family: str,
    describe_query: str,
    task_label: str | None = None,
    pause_reason: str = "clarify",
    run_id: str | None = None,
    analyzer: dict | None = None,
    extended: dict | None = None,
    attached_item_ids: list[str] | None = None,
) -> tuple[str, str | None]:
    """Persist pause state for a DeferredToolRequests planner output.

    ``extended`` (the one planner, ONE_PLANNER_ENABLED): what the resume leg needs
    to offer «بحث شامل» again — ``ExtendedOffer.pause_payload()`` or ``{"off":
    True}`` for a run that must stay one search. ``None`` → no key (today).

    Inserts the paused_runs row (migration 060) and the agent_question message
    row. Returns (question_text, run_id).  Both are best-effort; run_id may be
    None on DB failure.

    ``attached_item_ids`` — the files the paused leg was working on (the router's
    pick on a fresh dispatch; on a chained pause, everything the resumed leg had).
    Saved as ``deferred_payload.attached_item_ids`` so the resume leg gets them
    back (:func:`_resume_attachment_ids`): the reply carries only the files the
    user attached to it. ``None`` → the key is not written (resume = reply files only).

    ``task_label`` is the router-emitted short Arabic label for the dispatched
    task (Wave 1 redesign). Persisted to ``paused_runs.task_label`` so the
    resume path can recover it without re-running the router.

    ``pause_reason`` (migration 053) distinguishes pause flavors:
        'clarify'      — ask_user deferred (plain Arabic question)
        'approve_plan' — present_plan_for_approval deferred (plan_md awaiting yes/no/edit)
    Legacy ask_user callers (deep_search) accept the default 'clarify'. The
    writer_planner runner derives the value from the deferred tool_name.
    """
    from typing import Any as _Any

    pending_call = planner_output.calls[0]
    # ToolCallPart.args is `str | dict | None` (JSON string when from streaming
    # providers, dict when synthesized locally); args_as_dict() normalizes both.
    pending_args = pending_call.args_as_dict()
    # Pull the question text from whichever arg the deferred tool used:
    # ask_user → 'question' ; present_plan_for_approval → 'plan_md'.
    question = (
        pending_args.get("question")
        or pending_args.get("plan_md")
        or ""
    )
    now = _now_utc()

    deferred_payload: dict[str, _Any] = {
        "tool_call_id": pending_call.tool_call_id,
        "tool_name": pending_call.tool_name,
        "args": pending_args,
        "partial_output": None,
        # Deps do not survive a pause. Losing this state across one is
        # what got the old item_analyzer removed (2026-06-08).
        "analyzer": analyzer,
    }
    if extended is not None:
        from agents.deep_search_v4.extended.offer import PAUSE_KEY as _OFFER_PAUSE_KEY

        deferred_payload[_OFFER_PAUSE_KEY] = extended
    if attached_item_ids is not None:
        # Same reason: the router's file pick is deps-only, and a resume without
        # it searched without the user's documents (prod, 2026-11-27).
        deferred_payload["attached_item_ids"] = list(
            dict.fromkeys(str(i) for i in attached_item_ids if i)
        )

    run_id = record_pause(
        supabase,
        PauseRecord(
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            agent_family=agent_family,
            task_label=task_label,
            pause_reason=pause_reason,
            message_history=planner_result.all_messages_json(),
            deferred_payload=deferred_payload,
            question_text=question,
            asked_at=now,
            expires_at=now + timedelta(hours=24),
        ),
        run_id=run_id,
    )

    # Insert the question as an assistant message so it appears in chat history.
    # وضع السرية: the pause question was generated from ENCODED planner input, so
    # it can carry fakes. Decode before the messages insert so the reloaded chat
    # view shows the user's REAL identifiers (store-real invariant). The SSE
    # `agent_question` payload is decoded independently in message_service — both
    # sites decode so the streamed and reloaded views stay consistent. emit=False
    # here (message_service emits the decode counters for the same text).
    from backend.app.services.masking_service import active_codec as _active_codec, decode_text as _decode_text
    # Saved before the event reaches ReplyGuard, so it is cleaned here too.
    stored_question = scrub_reply(_decode_text(_active_codec(), question, emit=False))
    try:
        supabase.table("messages").insert({
            "message_id": str(uuid.uuid4()),
            "conversation_id": conversation_id,
            "role": "assistant",
            "content": stored_question,
            "metadata": {
                "kind": "agent_question",
                "run_id": run_id,
                "agent_family": agent_family,
                "pause_reason": pause_reason,
            },
        }).execute()
    except Exception as e:
        logger.warning("_record_deferred: failed to insert agent_question message: %s", e)

    return question, run_id


# Needed for _record_deferred type annotation
from typing import Any, Callable  # noqa: E402 — after class definitions


class _HandBackToRouter(Exception):
    """The deep_search planner found the request too general to search."""

    def __init__(self, note: str = "") -> None:
        super().__init__(note)
        self.note = note or ""


class _LeadHandBack(Exception):
    """The writer planner held the conversation and this message is not writing."""


class _RevertToAnalyzer(Exception):
    """Raised in _dispatch when the planner finds the answer already held."""


class _SkipRunRecord(Exception):
    """Raised inside _dispatch's try block to skip the agent_runs INSERT.

    Used when the run transitions to 'awaiting_user' and is persisted by
    _record_deferred instead of by the normal finally block.

    ``question`` / ``run_id`` / ``pause_reason`` carry the pause identity when
    the raising branch already KNOWS it — the simple_search family, whose runner
    writes its own pause row (§13l.2). The handler then emits THAT question
    instead of re-querying ``_find_awaiting_user``: since §13l.3 the runner
    declines to write a second row when the conversation's single pause slot is
    occupied, so the row that query returns may belong to another family
    entirely. Measured (§13j #3): with a months-old planner pause open, the user
    was shown the PLANNER's question and their reply resumed deep_search.

    ``question is None`` keeps the legacy behaviour for deep_search / writing —
    there ``_record_deferred`` wrote the row microseconds earlier, so re-reading
    it is safe and carries the freshest text.
    """

    def __init__(
        self,
        *,
        question: str | None = None,
        run_id: str = "",
        pause_reason: str = "clarify",
    ) -> None:
        super().__init__(question or "")
        self.question = question
        self.run_id = run_id
        self.pause_reason = pause_reason


# ---------------------------------------------------------------------------
# simple_search pause plumbing (§13l.1–.3)
# ---------------------------------------------------------------------------
#
# The searcher's pause row is written by ``simple_search/runner.py`` itself, not
# by ``_record_deferred``. Two consequences the orchestrator has to carry:
#
#   1. The row may not exist. §13l.3: when the conversation's single pause slot
#      is already taken the runner does NOT open a second one. Whatever
#      ``find_open_pause`` returns then belongs to somebody else, and presenting
#      it as this turn's question is the §13j #3 swap.
#   2. Nobody inserts the ``agent_question`` message row. ``_record_deferred``
#      does that for the planner families; without it the paused turn leaves no
#      assistant message behind, ``_pause_is_current`` finds no matching
#      ``metadata.run_id`` on the next user message and the stale-pause guard
#      drops the pause before ``_resume_major_agent`` ever sees it — i.e. the
#      resume branch of §13l.4 could never fire.


def _own_simple_search_pause(
    supabase: SupabaseClient, conversation_id: str, user_id: str
) -> dict | None:
    """The open pause row this family owns, or None.

    A row of any other ``agent_family`` is NOT ours: per §13l.3 the runner
    declines to record when the slot is occupied, so a foreign row means this
    turn's question has no answer-channel at all. Returning None is what routes
    the caller onto the "deliver the question as text" path instead of emitting
    an ``agent_question`` that would resume the wrong agent.
    """
    row = _find_awaiting_user(supabase, conversation_id, user_id)
    if row and str(row.get("agent_family") or "") == "simple_search":
        return row
    return None


def _insert_assistant_message(
    supabase: SupabaseClient,
    *,
    conversation_id: str,
    content: str,
    metadata: dict | None = None,
    artifact_ids: list[str] | None = None,
) -> str | None:
    """Insert one assistant message row. Best-effort; returns its id or None.

    وضع السرية: ``content`` is pipeline output built from ENCODED input, so it
    can carry fakes. Decoded once here (store-real invariant) exactly like
    ``_record_deferred`` does for the planner question. ``emit=False`` — the SSE
    relay in message_service emits decode counters for the same text.
    """
    from backend.app.services.masking_service import (
        active_codec as _active_codec,
        decode_text as _decode_text,
    )

    message_id = str(uuid.uuid4())
    payload: dict = {
        "message_id": message_id,
        "conversation_id": conversation_id,
        "role": "assistant",
        "content": _decode_text(_active_codec(), content, emit=False),
    }
    if metadata is not None:
        payload["metadata"] = metadata
    if artifact_ids:
        payload["artifact_ids"] = list(artifact_ids)
    try:
        supabase.table("messages").insert(payload).execute()
        return message_id
    except Exception as e:  # noqa: BLE001 — persistence must not break the turn
        logger.warning("_insert_assistant_message failed: %s", e)
        return None


def _persist_paused_delivery(
    supabase: SupabaseClient,
    *,
    conversation_id: str,
    answer_text: str,
    artifact_ids: list[str] | None,
    question: str,
    run_id: str,
    agent_family: str = "simple_search",
    pause_reason: str = "clarify",
) -> None:
    """Persist a deliver-then-ask turn as TWO assistant rows, answer first.

    message_service treats the ``agent_question`` SSE event as "this turn wrote
    no assistant message": it DELETES the empty placeholder it created and never
    writes ``full_content``. The frontend agrees — its ``agent_question`` handler
    calls ``finishStreaming()``, which discards the streaming bubble and waits
    for the refetch. So on a paused turn, text that is only STREAMED is text the
    user watches disappear. §13l.1 says the answers the family already charged
    for are delivered; delivering them means persisting them here.

    Order is load-bearing: the question row must be the conversation's most
    recent assistant message, because that is the single row
    ``_pause_is_current`` judges the pause by on the user's next turn.
    """
    if answer_text.strip():
        _insert_assistant_message(
            supabase,
            conversation_id=conversation_id,
            content=answer_text,
            # No `kind`: this is an ordinary answer bubble. `agent_answer` is the
            # USER-side marker for a reply to an agent question (see the metadata
            # patch in _resume_major_agent_inner) — reusing it here would mislabel
            # the assistant's own text.
            metadata={"run_id": run_id, "agent_family": agent_family},
            # message_service captures workspace_item_created ids into
            # messages.artifact_ids at `done` — but only on the non-paused path.
            # Without this the cards published by a paused turn lose their chat
            # linkage (chip + citation resolution) permanently.
            artifact_ids=artifact_ids,
        )
    if question.strip():
        _insert_assistant_message(
            supabase,
            conversation_id=conversation_id,
            content=scrub_reply(question),
            metadata={
                "kind": "agent_question",
                "run_id": run_id,
                "agent_family": agent_family,
                "pause_reason": pause_reason,
            },
        )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

# Cap for the fallback workspace-item title on a pinned (router-less) dispatch.
_HEADLESS_LABEL_CHARS = 60


def _headless_task_label(question: str) -> str:
    """Stand in for the router-emitted ``task_label`` on a pinned dispatch.

    The router never runs on that path (blog_subjects.md §5), and ``task_label``
    becomes the generated workspace item's title. A truncated question is a poor
    title but an honest one; the editorial job overwrites it with the article's
    real headline at publish time anyway, so this only ever shows in an admin
    view of the throwaway conversation.
    """
    text = " ".join((question or "").split())
    if not text:
        return "بحث تحريري"
    if len(text) <= _HEADLESS_LABEL_CHARS:
        return text
    return text[:_HEADLESS_LABEL_CHARS].rstrip() + "..."


async def handle_message(
    question: str,
    user_id: str,
    conversation_id: str,
    supabase: SupabaseClient,
    case_id: str | None = None,
    user_message_id: str | None = None,
    assistant_message_id: str | None = None,
    codec: Any = None,
    pinned_plan: "PinnedPlan | None" = None,
    deep_search_gate: "DeepSearchGate | None" = None,
    plan_choice: Any = None,
) -> AsyncGenerator[dict, None]:
    """Public entry point for all chat turns.

    Thin wrapper that opens the per-turn token/cost capture scope
    (``collect_llm_calls``) around the whole turn — OCR, memory pre-hook,
    router, dispatch, and the resume path. Every LLM call inside accrues to one
    ``llm_calls`` buffer attributed to ``user_message_id`` and flushed (+ quota
    settled) once when this generator finishes or is closed (SSE disconnect /
    gateway timeout included). See ``agents/utils/usage_sink.py``.

    ``codec`` (وضع السرية identifier masking): the per-turn ``PrivacyCodec``.
    ``message_service`` builds it once and passes it here (it reuses the same
    instance for SSE stream-decode + persist-decode). When ``None`` — the blog
    API front door (``deepsearch_api/generate.py``) calls this directly — one is
    built internally the same way. The codec is published on a ContextVar for the
    whole pipeline so ``_load_recent_messages`` (history encode) and the
    workspace_items publishers can reach it via ``masking_service.active_codec()``.
    The mapping table is loaded even when masking is disabled — decode is
    always-on; only encode honours the flag.

    ``pinned_plan`` (:class:`agents.deep_search_v4.planner.PinnedPlan`) is the
    HEADLESS editorial pin — ``.claude/plans/blog_subjects.md`` §5. Set only by
    the blog API's ``generate_answer_headless``; ``None`` for every in-app turn.

    ⚠ **A pinned plan ALWAYS forces the agent family; it only SOMETIMES carries
    a decision.** An editorial job always wants ``deep_search`` — that is what
    the wing is for — so its presence bypasses the router's family choice
    unconditionally, whether or not both ``mode`` and ``support`` were supplied.
    Conflating "forces the family" with "carries a decision" is the easy mistake
    here.

    ``deep_search_gate`` (:class:`shared.quota.DeepSearchGate`, migration 197) is
    what ``message_service``'s quota check returned for this send. Published on
    a ContextVar for the turn; every deep_search entry point asks it before a
    new search starts (``_check_deep_search_gate``). ``None`` — the blog API's
    headless front door — means no gate.

    ``plan_choice`` (``{"run_id", "option"}``): a «بحث شامل» plan-card button
    (``SendMessageRequest.plan_choice``); ``None`` for every typed message.
    """
    from backend.app.services.masking_service import (
        build_turn_codec,
        reset_active_codec,
        set_active_codec,
    )
    from shared import quota as _quota

    if codec is None:
        # Sync DB load (one SELECT) off the event loop. build_turn_codec is
        # fully resilient — a failure degrades to an empty passthrough codec.
        codec = await asyncio.to_thread(build_turn_codec, supabase, user_id)

    _codec_token = set_active_codec(codec)
    # Set even when None: a turn must never inherit another turn's gate.
    _gate_token = _quota.set_deep_search_gate(deep_search_gate)
    # writer_lead_drafts.md: resolved once for the turn (never for a headless pin).
    bind_writer_lead(None if pinned_plan is not None else user_id)
    try:
        with collect_llm_calls(
            supabase,
            conversation_id=conversation_id,
            user_id=user_id,
            message_id=user_message_id,
            case_id=case_id,
        ):
            guard = ReplyGuard(conversation_id)
            async for ev in _handle_message_inner(
                question=question,
                user_id=user_id,
                conversation_id=conversation_id,
                supabase=supabase,
                case_id=case_id,
                user_message_id=user_message_id,
                assistant_message_id=assistant_message_id,
                codec=codec,
                pinned_plan=pinned_plan,
                plan_choice=plan_choice,
            ):
                yield guard.check(ev)
    finally:
        # No-op unless the helper frame bound this turn's helpers. The helpers
        # themselves go on: their tasks hold their own context.
        helper_frame.unbind_turn()
        _quota.reset_deep_search_gate(_gate_token)
        reset_active_codec(_codec_token)


async def _handle_message_inner(
    question: str,
    user_id: str,
    conversation_id: str,
    supabase: SupabaseClient,
    case_id: str | None = None,
    user_message_id: str | None = None,
    assistant_message_id: str | None = None,
    codec: Any = None,
    pinned_plan: "PinnedPlan | None" = None,
    plan_choice: Any = None,
) -> AsyncGenerator[dict, None]:
    """Main entry point for all chat turns.

    1. Pre-router memory hook (best-effort).
    2. Run router which fans out to specialist agents.

    ``user_message_id`` is the FK of the persisted user message (inserted
    before the AI call, per CLAUDE.md rule #7). Threaded to
    ``agent_runs.message_id`` so the audit row links to the triggering
    message.

    ``assistant_message_id`` is the FK of the assistant-message placeholder
    (allocated by ``backend/app/services/message_service.py`` before this
    function is called). Threaded all the way to the publishers so any
    workspace_item produced by this turn carries it as
    ``workspace_items.message_id`` — the assistant message that produced
    the artifact. Without this, agent-produced workspace_items end up with
    a NULL message_id and the chat ↔ artifact linkage breaks.

    ``codec`` is the turn's masking codec (already published on the ContextVar
    by ``handle_message``). Used here to encode ``question`` ONCE at intake.
    """
    # ── Intake encode (وضع السرية) ──────────────────────────────────────────
    # Mask identifiers/emails in the user's message ONCE at the top so every
    # downstream prompt assembly sees fakes, not real PII: the normal path
    # (router `question`, dispatch `describe_query=question`) AND the resume
    # path (the pause branch below consumes the same `question` as `user_reply`).
    # Byte-identical passthrough when masking is disabled. New fakes are persisted
    # IMMEDIATELY — before the router LLM — so a pause/resume in a fresh process
    # can still decode them; then the encoded text is self-audited (Layer 4).
    if codec is not None:
        from backend.app.services.masking_service import (
            audit_encoded,
            emit_encoded_count,
            persist_new_mappings,
        )
        try:
            question = codec.encode(question)
        except Exception:
            logger.warning("intake encode failed; using raw question", exc_info=True)
        n_new = persist_new_mappings(supabase, user_id, codec)
        emit_encoded_count(n_new)
        audit_encoded(question, codec)

    # ── Editorial pin — the router is BYPASSED (blog_subjects.md §5) ────────
    # A pinned plan always forces the family, so there is nothing for the router
    # to decide. Skipping it is not merely an optimisation: the router can
    # answer directly with a ChatResponse, which produces NO workspace item, and
    # a headless editorial job with no artifact is forced to `low` confidence
    # and never publishes. One LLM call saved, one whole failure mode removed.
    #
    # Steps 0a/0b/0/1 are skipped with it, and each is a no-op on this path by
    # construction: the job creates a THROWAWAY conversation per run, so there
    # can be no pending pause to resume, no history to compact, and no
    # attachment to OCR.
    if pinned_plan is not None:
        async for ev in _dispatch(
            agent_family=pinned_plan.agent_family,
            # Marketing's questions are curated and self-contained — the raw
            # question IS the query (the router never paraphrases either).
            describe_query=question,
            task_label=pinned_plan.task_label or _headless_task_label(question),
            target_item_id=None,
            attached_item_ids=[],
            subtype=None,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            compaction_summary_md=None,
            # No greeting: there is no reader of this conversation.
            welcome=None,
            pinned_plan=pinned_plan,
        ):
            yield ev
        return

    # Helper frame (HELPER_FRAME_ENABLED, helper_frame.md): ``None`` while the
    # flag is off, and steps 0a, 0b and 1 run inline exactly as before. On, they
    # run as helpers and each agent waits only for the helpers critical for it.
    turn = _open_helper_turn(
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        user_message_id=user_message_id,
    )

    if turn is not None:
        # 0a + 0b on the frame: same place, same waits for the router.
        async for ev in _run_pre_router_helpers(turn):
            yield ev
    else:
        # 0a. OCR memory step — extract text from new PDF/image attachments so the
        #     router (and any dispatched or RESUMED agent) can see document content.
        #     Runs before the pause check: a reply to a paused agent can carry
        #     attachments too, and the resume legs below read them via
        #     _load_reply_attachment_ids.
        ocr_item_ids: list[str] = []
        _ocr_failed = 0
        ocr_stats = None
        # «ريحان يستخرج المستندات» while OCR runs (ocr_page_budget.md, owner 11-16).
        _extracting = has_unread_attachments(supabase, conversation_id)
        if _extracting:
            yield {"type": "ocr_progress", "phase": "extracting"}
        try:
            # Whole-step budget — 10 minutes (owner 2026-11-16) for big files;
            # the same as the helper frame's OCR ceiling.
            ocr_stats = await asyncio.wait_for(
                run_ocr_extraction(supabase, conversation_id, user_id),
                timeout=600.0,
            )
            ocr_item_ids = ocr_stats.filled_item_ids
            _ocr_failed = ocr_stats.failed
        except (asyncio.TimeoutError, Exception):
            logger.warning("OCR extraction step failed", exc_info=True)
            _ocr_failed = 1
        if _ocr_failed:
            yield {"type": "status", "text": _OCR_FAILED_STATUS}
        _notices = _ocr_notices(ocr_stats, failed=bool(_ocr_failed))
        if _extracting or _notices:
            yield {"type": "ocr_progress", "phase": "done", "notices": _notices}

        # 0b. Summarize the freshly-OCR'd attachments inline (awaited) before
        #     routing or resuming.
        for _ocr_item_id in ocr_item_ids:
            try:
                await summarize_workspace_item(supabase, _ocr_item_id)
            except Exception:
                logger.warning("inline summarize failed for %s", _ocr_item_id, exc_info=True)
        if ocr_item_ids:
            # The label comes with the summary; the last "done" list is the one kept.
            _corrupted = await _corrupted_file_notices(supabase, user_message_id)
            if _corrupted:
                yield {"type": "ocr_progress", "phase": "done", "notices": _notices + _corrupted}

    # The points the router and the planners read: the files above just spent
    # theirs, after the send-time read (convo 71f57f5c, 2026-12-10).
    await _refresh_gate_after_files(
        supabase, user_id, user_message_id,
        item_ids=(turn.message_item_ids or None) if turn is not None else None,
    )

    # The memory agent starts here, the one start point for a user message. The
    # router path and the resume path both pass through, and the pinned plan has
    # already returned. The task is handed down rather than looked up: a lookup
    # finds nothing for a run that already finished, and the turn would then keep
    # the entries it read before that run.
    memory_task = _start_memory_writer(
        question=question,
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        user_message_id=user_message_id,
    )
    if turn is not None:
        # Same task, same start point. The frame holds it so every wait on it
        # goes through the matrix: not the router, everyone after it.
        turn.adopt("memory", memory_task)

    # 0. Pre-route pause check — resume a pending major agent if one exists.
    pending = _find_awaiting_user(supabase, conversation_id, user_id)
    # «بحث شامل» plan card (extended_search.md §4.4, D31/D32): a button or a label's
    # exact text runs that option; a button of a card that is no longer live gets a
    # short reply; anything else typed — or an expired card — resolves the card and
    # this message goes to the router below as a normal turn.
    if plan_choice is not None or (
        pending and str(pending.get("pause_reason") or "") == _EXTENDED_PAUSE_REASON
    ):
        from agents.deep_search_v4.extended import wiring as _extended

        card_reply = _extended.answer_card_reply(
            supabase, pending, reply=question, plan_choice=plan_choice,
            user_id=user_id, conversation_id=conversation_id,
            user_message_id=user_message_id, current_placeholder_id=assistant_message_id,
        )
        if card_reply.kind != "route":
            async for ev in _extended.run_card_reply(
                card_reply, supabase=supabase, user_id=user_id,
                conversation_id=conversation_id, case_id=case_id,
                user_message_id=user_message_id,
                assistant_message_id=assistant_message_id, memory_task=memory_task,
            ):
                yield ev
            return
        if card_reply.pending_resolved:
            pending = None  # the card is resolved — normal routing below
    # Defensive stale check: a pause whose resolve DELETE silently failed (or
    # whose question never surfaced) must not re-attach. _pause_is_current is
    # fail-open and excludes THIS turn's empty placeholder so legitimate resumes
    # still fire.
    if pending and not _expired(pending) and not _pause_is_current(
        supabase, pending, conversation_id, assistant_message_id
    ):
        _logfire.warning(
            "paused_runs.stale_pause_dropped",
            run_id=str(pending.get("run_id", "")),
            conversation_id=conversation_id,
        )
        _resolve_pause_loud(
            supabase, str(pending.get("run_id", "")), where="stale_pause_guard"
        )
        pending = None  # fall through to normal routing
    if pending:
        if _expired(pending):
            logger.info(
                "handle_message: run_id=%s expired; marking timeout and proceeding normally",
                pending.get("run_id"),
            )
            _resolve_pause_loud(
                supabase, str(pending.get("run_id", "")), where="pause_expired"
            )
            # fall through to normal flow
        else:
            async for ev in _resume_major_agent(
                pending=pending,
                user_reply=question,
                supabase=supabase,
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
                user_message_id=user_message_id,
                assistant_message_id=assistant_message_id,
                memory_task=memory_task,
            ):
                yield ev
            return

    # 1. Pre-router memory hook — best-effort, never aborts the turn.
    if turn is not None:
        # A helper critical for the router, started here as before: on the
        # routing path only, after the pause check.
        turn.start("pre_router_memory")
        await turn.settle("pre_router_memory", consumer="router")
    else:
        try:
            await memory.resummarize_dirty_items(supabase, conversation_id)
            await memory.compact_conversation(supabase, conversation_id, user_id)
        except Exception:
            logger.warning("memory pre-hook failed", exc_info=True)

    def _router_turn() -> AsyncGenerator[dict, None]:
        return _route(
            question=question,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
        )

    # 2. The writer planner takes the message when it carries answers to its
    # questions, or while it holds the conversation (writer_lead_drafts.md §3.4).
    lead_turn = None
    if writer_lead_on():
        from agents.writer_planner.lead.gate import resolve_turn

        lead_turn = await asyncio.to_thread(
            resolve_turn, supabase, user_id=user_id, conversation_id=conversation_id,
        )
    if lead_turn is not None and lead_turn.takes:
        async for ev in _writer_holds(
            lead_turn,
            question=question,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            memory_task=memory_task,
            router_turn=_router_turn,
        ):
            yield ev
        return

    async for ev in _router_turn():
        yield ev


async def _writer_holds(
    lead_turn: Any,
    *,
    question: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    assistant_message_id: str | None,
    memory_task: "asyncio.Task | None",
    router_turn: Callable[[], AsyncGenerator[dict, None]],
) -> AsyncGenerator[dict, None]:
    """Send this message to the writer planner before the router sees it. The router
    did not run, so what it would have handed down is loaded here, as a resume does."""
    yield {"type": "agent_selected", "agent_family": "writing"}
    await _settle_memory_writer(memory_task, conversation_id, consumer="writer_planner")
    files = list(lead_turn.pending.attached_item_ids) if lead_turn.pending else []
    async for ev in _dispatch(
        agent_family="writing",
        describe_query=question,
        task_label="",
        target_item_id=None,
        attached_item_ids=list(dict.fromkeys([*files, *_load_reply_attachment_ids(supabase, user_message_id)])),
        subtype=None,
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        user_message_id=user_message_id,
        assistant_message_id=assistant_message_id,
        compaction_summary_md=_load_compaction_summary(supabase, conversation_id, user_id),
        conversation_memory_md=_load_conversation_memory(supabase, conversation_id, user_id),
        lead_handback=router_turn if lead_turn.can_handback else None,
    ):
        yield ev


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------


def _classify_follow_up(pending: Any, decision: Any) -> str | None:
    """Did this turn's router decision treat the user's message as an ANSWER to
    the follow-up question under the previous reply? (unified_responder.md §6.1
    rule 7 / §6.4 / §8.)

    Returns ``None`` (no pending question), ``"answered"`` or ``"unanswered"``.

    Heuristic — structural, no extra LLM call, mirrors the router's answer rule
    («route to the SAME family with target_wi = that turn's WI»):

    * ``"answered"`` ⇔ the router DISPATCHED with ``target_item_id`` equal to one
      of the items the asking reply produced (``pending.item_ids``) — i.e. it
      routed the message as a refine of that turn.
    * everything else is ``"unanswered"``: a fresh dispatch (new target / no
      target), a direct ``ChatResponse``, or an asking reply that produced no
      item (nothing structural to anchor on — counted conservatively, which
      at worst suppresses ONE follow-up question; never a nag).
    """
    if pending is None:
        return None
    item_ids = {str(i) for i in (getattr(pending, "item_ids", None) or []) if i}
    if isinstance(decision, (DispatchAgent, CheckPriorReports)) and item_ids:
        target = getattr(decision, "target_item_id", None)
        if target and str(target) in item_ids:
            return "answered"
    return "unanswered"


def _record_follow_up_status(
    ctx: Any, decision: Any, conversation_id: str
) -> str | None:
    """Stamp ``ctx.follow_up_status`` (read by the unified responder through the
    verbatim RouterContext) and emit the §8 telemetry. Never raises.

    ``follow_up_answered`` is a Logfire event, NOT an ``analytics_events`` row:
    that table is session-keyed (``session_key`` NOT NULL = a browser tab's
    sessionStorage key, migration 139) and documented as written only by the
    public events route — a server-minted key would show up as a phantom
    session in every session-based funnel query.
    """
    try:
        status = _classify_follow_up(getattr(ctx, "pending_follow_up", None), decision)
        if hasattr(ctx, "follow_up_status"):
            ctx.follow_up_status = status
        if status is not None:
            _logfire.info(
                "follow_up_answered" if status == "answered" else "follow_up_unanswered",
                conversation_id=conversation_id,
                follow_up_status=status,
                agent_family=getattr(decision, "agent_family", None),
                decision_type=type(decision).__name__,
                asking_message_id=getattr(
                    getattr(ctx, "pending_follow_up", None), "message_id", None
                ),
            )
        return status
    except Exception:  # noqa: BLE001 — telemetry must never break routing
        logger.debug("follow-up status classification failed", exc_info=True)
        return None


def _start_memory_writer(
    *,
    question: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
) -> "asyncio.Task | None":
    """Start the memory agent on this message. ``None`` when it did not start.

    It does not run for a user the feature is off for, or for a message with no
    text. Never raises: a failure here costs an entry, never the turn. The window
    is read here because the runner cannot import from this module, and the read
    stays on the event loop because it encodes with the codec the turn shares.
    ``question`` is already encoded. Spec: conversation_memory_agent.md §4, §5.
    """
    if not question.strip() or not memory_enabled(user_id):
        return None
    try:
        return schedule_memory_writer(
            build_memory_writer_input(
                rows=_load_recent_messages(supabase, conversation_id, user_id=user_id),
                question=question,
                conversation_id=conversation_id,
                user_id=user_id,
                message_id=user_message_id,
                case_id=case_id,
            ),
            supabase,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "convo_memory_writer not started: conversation_id=%s error=%s",
            conversation_id, type(exc).__name__,
        )
        return None


def _open_helper_turn(
    *,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
) -> "helper_frame.TurnHelpers | None":
    """This turn's helpers, published for every task the turn creates later, or
    ``None`` while ``HELPER_FRAME_ENABLED`` is off. ``None`` too if the frame
    cannot start: the turn then runs the steps inline, as before. Never raises.

    OCR and the summary go through this module's names, the same calls as the
    inline steps (and the seams the orchestrator's tests patch).
    """
    try:
        from shared.config import get_settings

        if not get_settings().HELPER_FRAME_ENABLED:
            return None

        async def _ocr(ctx: "helper_frame.HelperContext") -> Any:
            return await run_ocr_extraction(ctx.supabase, ctx.conversation_id, ctx.user_id)

        async def _summary(ctx: "helper_frame.HelperContext") -> Any:
            return await summarize_workspace_item(ctx.supabase, ctx.item_id)

        turn = helper_frame.TurnHelpers(
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            message_id=user_message_id,
            runs={"ocr": _ocr, "summary": _summary},
        )
        helper_frame.bind_turn(turn)
        return turn
    except Exception:  # noqa: BLE001
        logger.warning("helper frame not started; running the steps inline", exc_info=True)
        return None


async def _run_pre_router_helpers(
    turn: "helper_frame.TurnHelpers",
) -> AsyncGenerator[dict, None]:
    """Steps 0a + 0b on the helper frame.

    With ``ROUTER_HELPER_WAITS_*`` off for the user: OCR, the status line, then the
    summaries — today's step exactly. On (D34/D35):

    The router waits: OCR up to its ceiling, the status line if an attachment
    could not be read, then the summaries, then — on this message's files — the
    segmenter and the citation pins together, then the angle map (owner
    2026-11-27, extended_search.md D34). Still before the pause check, so a file
    sent as the answer to a pause reaches the resumed agent with its sections.
    The summaries run in parallel, and a run past its ceiling is never cancelled
    — its result lands for the next turn.

    The client sees one ``ocr_progress`` "extracting" event per stage that is
    still running after ``_STAGE_AFTER_S`` (``stage`` = which one: the web shows
    «ريحان يستخرج المستندات» / «يلخص» / «يرتب» / «ينظم» / «يستخرج الخيوط»),
    and one "done" with the OCR notices at the end. Older clients read only the
    phase and keep «ريحان يستخرج المستندات» throughout.
    """
    from agents.utils.router_wait_flags import router_helper_waits_enabled

    # D34/D35 behind ROUTER_HELPER_WAITS_*: off = today's step, byte-identical.
    waits_on = router_helper_waits_enabled(turn.user_id)
    # «ريحان يستخرج المستندات» while OCR runs (ocr_page_budget.md, owner 11-16).
    extracting = has_unread_attachments(turn.supabase, turn.conversation_id)
    shown = extracting
    if extracting:
        yield (
            _ocr_stage_event("extracting") if waits_on
            else {"type": "ocr_progress", "phase": "extracting"}
        )
    turn.start("ocr")
    ocr = (await turn.ready("router", only=("ocr",))).helper("ocr")
    timed_out = ocr.reason == "timeout"
    if timed_out:
        logger.warning("OCR past its ceiling; the router goes on without it")
    failed = (getattr(ocr.result, "failed", 0) or 0) if ocr.ok else 1
    if failed:
        yield {"type": "status", "text": _OCR_FAILED_STATUS}
    notices = _ocr_notices(ocr.result if ocr.ok else None, failed=bool(failed), timed_out=timed_out)
    if not waits_on:
        if extracting or notices:
            yield {"type": "ocr_progress", "phase": "done", "notices": notices}
        await turn.ready("router", only=("summary",))
        # The label comes with the summary: a second "done" replaces the notices
        # (message_service keeps the last list), so it carries the OCR ones too.
        corrupted = await _corrupted_file_notices(turn.supabase, turn.message_id)
        if corrupted:
            yield {"type": "ocr_progress", "phase": "done", "notices": notices + corrupted}
        return
    async for ev in _wait_with_stage(turn.ready("router", only=("summary",)), "summarizing"):
        shown = True
        yield ev
    turn.message_item_ids = await asyncio.to_thread(
        _load_reply_attachment_ids, turn.supabase, turn.message_id
    )
    if turn.message_item_ids:
        async for ev in _wait_attachment_helpers(turn, turn.message_item_ids):
            shown = True
            yield ev
        notices = notices + await _corrupted_file_notices(
            turn.supabase, turn.message_id, item_ids=turn.message_item_ids
        )
    if shown or notices:
        yield {"type": "ocr_progress", "phase": "done", "notices": notices}


#: A stage still running after this long is shown to the user (``ocr_progress``).
#: Shorter waits — a small file the helper does not apply to, a stored result —
#: show nothing, so the line never flickers.
_STAGE_AFTER_S = 1.0

#: ``ocr_progress.stage`` values, in the order they run. The web's phrases live in
#: ``frontend/components/chat/FilesProgress.tsx`` (the «تجهيز المستندات» card).
OCR_STAGES = ("extracting", "summarizing", "arranging", "organizing", "threads")


def _ocr_stage_event(stage: str) -> dict:
    return {"type": "ocr_progress", "phase": "extracting", "stage": stage}


async def _wait_with_stage(
    awaitable: "Any", stage: str
) -> AsyncGenerator[dict, None]:
    """Await ``awaitable``; if it is still running after ``_STAGE_AFTER_S``, yield
    the stage's ``ocr_progress`` event first. The awaited result is dropped (the
    callers read what they need from the turn or the store)."""
    task = asyncio.ensure_future(awaitable)
    try:
        done, _ = await asyncio.wait({task}, timeout=_STAGE_AFTER_S)
        if not done:
            yield _ocr_stage_event(stage)
            await asyncio.wait({task})
        if not task.cancelled() and task.exception() is not None:
            logger.warning("pre-router wait (%s) failed", stage, exc_info=task.exception())
    finally:
        # Our own waiter only: the helper runs are separate tasks, never cancelled.
        if not task.done():
            task.cancel()


async def _wait_attachment_helpers(
    turn: "helper_frame.TurnHelpers", item_ids: list[str]
) -> AsyncGenerator[dict, None]:
    """The router's wait on this message's files (D34): the segmenter and the
    citation pins side by side, then the angle map. Each up to its own ceiling;
    a helper off for this user, or a file it does not apply to, is
    ``not_applicable`` at once. The files are then marked as waited for, so no
    agent after the router waits on them again. Never raises.

    The angle map is WAITED for, and started here only for a «الملفات» copy that
    needs one (:func:`_wait_angle_maps`); otherwise it starts where it did before
    — when a segmenter run ends."""
    from agents.helpers import ensure_ready

    def wait(helper: str) -> "Any":
        return ensure_ready(
            helper, item_ids, consumer="router", supabase=turn.supabase, user_id=turn.user_id,
        )

    segmenter = asyncio.ensure_future(wait("segmenter"))
    pins = asyncio.ensure_future(wait("citation_pins"))
    try:
        async for ev in _wait_with_stage(segmenter, "arranging"):
            yield ev
        async for ev in _wait_with_stage(pins, "organizing"):
            yield ev
        turn.mark_waited("segmenter", item_ids)
        turn.mark_waited("citation_pins", item_ids)
        async for ev in _wait_with_stage(_wait_angle_maps(turn, item_ids), "threads"):
            yield ev
        turn.mark_waited("angle_map", item_ids)
    finally:
        for task in (segmenter, pins):
            if not task.done():
                task.cancel()


async def _wait_angle_maps(turn: "helper_frame.TurnHelpers", item_ids: list[str]) -> None:
    """The angle-map part of the router's wait (owner 2026-11-27,
    ``agents/memory/angle_mapper/library.py``).

    * A «الملفات» copy whose file has a fresh map anywhere carries it: nothing to
      start or wait for.
    * A «الملفات» copy whose file has no map anywhere, on Pro / Pro Plus / Max: its
      map is STARTED and waited for here (``ensure_ready`` → the helper frame →
      the unchanged runner, which maps the message's files and charges it like
      any map). Whether the file qualifies is the helper's own ``applies_to``.
    * Every other file (a new upload, or a copy on another plan): its runs already
      going are only waited for — a new upload's map starts when its segmenter
      ends — and nothing is started (``_wait_in_flight``).

    Each up to the helper's ceiling; never cancels a run. Never raises."""
    from agents.memory.angle_mapper.library import library_items_to_map

    to_map = await library_items_to_map(turn.supabase, item_ids, user_id=turn.user_id)
    picked = set(to_map)
    waits = [_wait_in_flight("angle_map", [i for i in item_ids if i not in picked])]
    if to_map:
        from agents.helpers import ensure_ready

        logger.info("angle_map: starting the map of %d library file(s)", len(to_map))
        waits.append(ensure_ready(
            "angle_map", to_map, consumer="router", supabase=turn.supabase, user_id=turn.user_id,
        ))
    await asyncio.gather(*waits)


async def _wait_in_flight(helper: str, item_ids: list[str]) -> None:
    """Wait, up to the helper's ceiling, for its runs already going in this process
    on ``item_ids`` (this turn's, or a consumer's). Starts nothing and never
    cancels a run: past the ceiling it goes on and lands for the next turn."""
    from agents.helpers import registry as helper_registry
    from agents.helpers._runtime import inflight

    spec = helper_registry.get_spec(helper)
    tasks = {t for t in (inflight(helper, str(i)) for i in item_ids) if t is not None}
    if spec is None or not tasks:
        return
    await asyncio.wait(tasks, timeout=spec.ceiling_s)


def _ocr_notices(stats: "Any", *, failed: bool, timed_out: bool = False) -> list[str]:
    """The user's notices for this turn's OCR (``ocr_progress`` → done).

    ``status`` lines never reach the client (message_service drops them), so
    these ride their own event and are persisted on the reply as
    ``metadata.ocr_notices`` (ocr_page_budget.md D8b).
    """
    notices: list[str] = []
    if timed_out:
        notices.append(_OCR_STILL_RUNNING_NOTICE)
    elif failed:
        notices.append(OCR_FAILED_NOTICE)
    notices.extend(budget_notices(stats))
    return notices


def _one_planner_on(user_id: str | None) -> bool:
    """The ONE deep-search planner on V4.1 for this user (ONE_PLANNER_ENABLED,
    .claude/plans/one_planner.md). Never raises; off on error."""
    try:
        from agents.utils.one_planner_flags import one_planner_enabled

        return one_planner_enabled(user_id)
    except Exception:  # noqa: BLE001
        return False


def _router_extended_view(
    supabase: SupabaseClient, user_id: str, workspace_item_summaries: list[dict]
) -> "Any":
    """«بحث شامل» as the router sees it this turn (``extended.router_view``), or
    ``None`` while the flag is off for the user. Sync (DB reads). Never raises."""
    try:
        from agents.deep_search_v4.extended.router_view import router_extended_view

        return router_extended_view(
            supabase, user_id=user_id, workspace_item_summaries=workspace_item_summaries,
        )
    except Exception:  # noqa: BLE001 - no section = no extended search offered
        logger.warning("extended_search: router view unavailable", exc_info=True)
        return None


def _memory_consumer(agent_family: str | None) -> str:
    """The helper-frame consumer a dispatched family waits as."""
    return {"deep_search": "deep_planner", "writing": "writer_planner"}.get(
        agent_family or "", "other"
    )


async def _settle_memory_writer(
    task: "asyncio.Task | None", conversation_id: str, *, consumer: str = "other"
) -> bool:
    """Wait for this message's memory agent, up to the ceiling. True when it ended
    cleanly. False with no wait when it never started.

    ``asyncio.wait``, never ``wait_for``, which would cancel the run: past the
    ceiling it keeps running and its entry lands for the next turn. Never raises
    for the run's sake: a run that failed leaves the memory as it was.

    ``consumer`` names the waiting agent for the helper frame, which takes the
    wait when it holds this run (``HELPER_FRAME_ENABLED``); unused otherwise.
    """
    if task is None:
        return False
    turn = helper_frame.current_turn()
    if turn is not None and turn.holds(task):
        got = await turn.settle("memory", consumer=consumer)
        if got.reason == "timeout":
            _logfire.info("convo_memory_writer.past_ceiling", conversation_id=conversation_id)
        elif not got.ok:
            logger.warning("convo_memory_writer ended early: conversation_id=%s", conversation_id)
        return got.ok
    done, _ = await asyncio.wait({task}, timeout=MEMORY_WRITER_CEILING_S)
    if not done:
        _logfire.info("convo_memory_writer.past_ceiling", conversation_id=conversation_id)
        return False
    if task.cancelled() or task.exception() is not None:
        logger.warning("convo_memory_writer ended early: conversation_id=%s", conversation_id)
        return False
    return True


async def _wait_for_memory_writer(
    ctx: Any, task: "asyncio.Task | None", conversation_id: str, *, consumer: str = "other"
) -> None:
    """Hold a dispatch until this message's memory agent ends, up to the ceiling.

    Agents read the memory when they start, so without this the search on the
    very turn the user corrected something would start without the correction
    (conversation_memory_agent.md §4). ``ctx`` travels on as ``router_context``,
    so the responder reads what the specialist reads.

    Any run that read the rows updates ``ctx``, even if it changed nothing or its
    model failed: it read them after any run ahead of it in the queue, and the
    router's context may have been loaded before that one finished. Only a failed
    read leaves ``ctx`` alone, because its ``entries`` are empty.
    """
    from agents.utils.conversation_memory import render_conversation_memory

    if not await _settle_memory_writer(task, conversation_id, consumer=consumer):
        return
    output = task.result()
    if output.read_ok:
        ctx.conversation_memory = output.entries
        ctx.conversation_memory_md = render_conversation_memory(output.entries)


def _has_prior_report(ctx: Any) -> bool:
    return any(
        s.get("kind") == "agent_search"
        for s in getattr(ctx, "workspace_item_summaries", None) or []
    )


async def _delivery_events(
    run_result: SpecialistResult,
    agent_family: str,
    supabase: SupabaseClient,
    user_id: str,
    welcome: "WelcomeState | None",
) -> AsyncGenerator[dict, None]:
    """Stream a finished result: queued events, bubble, question, chips, done."""
    # Skip events already streamed LIVE via the progress queue (executor topic
    # lines tagged `streamed`): they stay on `_events` for forensic dumps, but
    # re-yielding here would double-send them.
    for ev in run_result.sse_events:
        if ev.get("streamed"):
            continue
        yield ev

    # chat_summary to chat (the full body stays in the workspace item), then
    # key_findings as a single bullet block, then (unified responder only) the
    # follow-up question as the last paragraph.
    for i, text in enumerate(_bubble_tokens(run_result)):
        yield {"type": "token", "text": text}
        if i == 0 and run_result.chat_summary:
            # The reply, welcome and all, reached the user. A turn that only
            # ASKED leaves the welcome unspent for the next one: every paused
            # branch of the callers either raised before here or cleared it.
            from agents.utils.welcome import mark_welcomed

            mark_welcomed(supabase, user_id, welcome)

    if (fu_ev := _follow_up_event(run_result)) is not None:
        yield fu_ev
    for fq_ev in run_result.follow_up_events:
        yield fq_ev
    if (ns_ev := _next_steps_event(run_result.next_steps)) is not None:
        yield ns_ev

    yield {
        "type": "done",
        "usage": {
            "prompt_tokens": run_result.tokens_in or 0,
            "completion_tokens": run_result.tokens_out or 0,
            "model": run_result.model_used or agent_family,
        },
    }


async def _save_reading_corrections(
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    corrections: list,
    message_id: str | None,
) -> None:
    """Save what the full text corrected as a note on each report (D13). Never raises.

    The model read the report under وضع السرية, so its words are decoded first:
    stored text is always real.
    """
    from agents.utils.reading_corrections import save
    from backend.app.services.masking_service import active_codec, decode_text

    codec = active_codec()
    try:
        await asyncio.to_thread(
            save,
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            corrections=corrections,
            message_id=message_id,
            decode=lambda text: decode_text(codec, text, emit=False),
        )
    except Exception as exc:  # noqa: BLE001 — the note is never worth the reply
        logger.warning("reading corrections not saved: %s", exc)


async def _run_prior_check(
    *,
    question: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None,
    assistant_message_id: str | None,
    task_label: str,
    target_item_id: str | None,
    attached_item_ids: list[str],
    compaction_summary_md: str | None = None,
    conversation_memory_md: str | None = None,
    welcome: "WelcomeState | None" = None,
    router_context: Any = None,
    after_revert: bool = False,
    file_item_ids: list[str] | None = None,
    new_file_item_ids: list[str] | None = None,
    search_item_ids: list[str] | None = None,
) -> AsyncGenerator[dict, None]:
    """Answer from what we hold, or start the search (plan artifact_analyzer.md).

    Runs before ``_dispatch``, so it is not behind the deep-search gate: a free
    user at their limit still gets an answer from their own report, and meets the
    gate only when a real search is needed. A failed analyzer comes back
    insufficient, so the turn searches as it would have without it.

    The user's files (plan analyzer_attachments.md, ``files_enabled``):
    ``file_item_ids`` are the ids the analyzer may read as files — the small files
    attached to this message and the router's picks; ``None`` = the picks
    (``attached_item_ids``). It keeps only the user's attachments. Flag off, it
    gets none, as before. ``new_file_item_ids`` marks which of them came with this
    message. ``search_item_ids`` are what an "insufficient" search reads (the new
    files first); ``None`` = ``attached_item_ids``.
    """
    from agents.memory.artifact_analyzer import AnalyzerCall, analyze
    from agents.responder.prior_report import write_prior_report_reply
    from agents.responder.ruling_links import ruling_links
    from agents.utils.shared_context import memory_for

    files_on = files_enabled(user_id)
    files = (
        list(dict.fromkeys(attached_item_ids if file_item_ids is None else file_item_ids))
        if files_on else []
    )
    new_files = list(dict.fromkeys(new_file_item_ids or [])) if files_on else []
    result = await analyze(
        AnalyzerCall(
            question=question,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            recent_messages=_load_recent_messages(
                supabase, conversation_id, _ANALYZER_RECENT_ROWS, user_id=user_id,
            ),
            picked_item_ids=attached_item_ids,
            # A «بحث شامل»: its merged answer alone, unless this names one of its reports.
            pointed_item_id=target_item_id,
            after_revert=after_revert,
            file_item_ids=tuple(files),
            new_file_item_ids=tuple(new_files),
            conversation_memory_md=memory_for(user_id, conversation_memory_md),
        ),
        supabase,
    )
    handoff = result.handoff()
    handoff_dict = handoff.model_dump() if handoff is not None else None
    if result.reading_errors:
        await _save_reading_corrections(
            supabase, user_id, conversation_id, result.reading_errors, assistant_message_id,
        )

    if result.verdict == "insufficient":
        yield {"type": "agent_selected", "agent_family": "deep_search"}
        async for ev in _dispatch(
            agent_family="deep_search",
            describe_query=question,
            task_label=task_label,
            target_item_id=target_item_id,
            # The files attached to this message ride along (D1/D2).
            attached_item_ids=(
                attached_item_ids if search_item_ids is None else search_item_ids
            ),
            subtype=None,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            compaction_summary_md=compaction_summary_md,
            conversation_memory_md=conversation_memory_md,
            welcome=welcome,
            router_context=router_context,
            analyzer_handoff=handoff_dict,
            analyzer_checked=True,
        ):
            yield ev
        return

    reply = await write_prior_report_reply(
        result,
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        router_context=router_context,
        conversation_memory_md=conversation_memory_md,
    )
    metadata: dict = {"prior_report": True}
    if result.verdict == "partial":
        # Read back next turn if the user accepts the offer to search.
        metadata["analyzer_handoff"] = handoff_dict
    links = await ruling_links(supabase, result)
    if links:
        # «اقرأ الحكم كاملًا» under the reply (plan artifact_analyzer_scope_full_text.md D14).
        metadata["library_links"] = links
    yield {"type": "reply_metadata", "metadata": metadata}
    async for ev in _delivery_events(reply, "prior_report", supabase, user_id, welcome):
        yield ev


async def _route(
    question: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None = None,
    assistant_message_id: str | None = None,
    memory_task: "asyncio.Task | None" = None,
) -> AsyncGenerator[dict, None]:
    """Run the router LLM; on ChatResponse stream tokens; on DispatchAgent call _dispatch.

    ``memory_task`` is this message's memory agent run, started by
    ``_handle_message_inner`` and running beside the router. Only a dispatch waits
    for it. ``_route`` never starts one, so a re-route cannot run it twice.
    """
    from agents.router.context import load_router_context
    from agents.router.router import run_router
    from agents.utils.welcome import mark_welcomed, resolve_welcome
    from shared.workspace.preview_lock import resolve_lock_policy

    # WI preview lock (wi_preview_lock.md §6): paid/free resolved ONCE per turn,
    # here, and handed to the router only (RouterDeps + its context fallback).
    # None — no lookup at all — while WI_PREVIEW_LOCK_ENABLED is off. The
    # specialists dispatched below never see it: they keep full content.
    wi_lock_policy = await resolve_lock_policy(supabase, user_id)

    ctx = load_router_context(
        supabase, user_id, conversation_id, case_id, wi_lock_policy=wi_lock_policy,
    )

    # رسائل الترحيب — resolved ONCE here and handed to whichever agent ends up
    # writing this turn's reply (router / planner_responder / writer_planner),
    # so the three can never disagree about whether the user was greeted.
    # Resolving in _route rather than handle_message is deliberate: the resume
    # path (_resume_major_agent) never reaches here, so a run that paused for a
    # clarifying question cannot re-greet the user mid-conversation.
    welcome = resolve_welcome(supabase, user_id, conversation_id)

    # البحث أولاً (agents/utils/search_first.py): no search report or draft on
    # the account yet → a document request goes to deep_search, not the writer.
    # One indexed read; False on any error (today's routing).
    from agents.utils.search_first import is_search_newcomer

    search_first = await asyncio.to_thread(is_search_newcomer, supabase, user_id)

    # «بحث شامل» (extended_search.md D34): the router chooses it. What it is told —
    # available with the mapped files, or not with the reason. None (no read) while
    # the flag is off for this user. Built before the persist below: its angle
    # titles are encoded with the turn codec.
    extended_view = await asyncio.to_thread(
        _router_extended_view, supabase, user_id, ctx.workspace_item_summaries,
    )

    # Threads with their scores and what each report left open (shared_context.md).
    # A thread needs a file and a report point needs a report: neither, no read.
    if any(
        str(s.get("kind") or "") in ("attachment", "agent_search")
        for s in ctx.workspace_item_summaries
    ):
        ctx.open_points_md = await _load_shared_open_points(
            supabase, user_id, conversation_id, max_wait_s=_ROUTER_POINTS_WAIT_S,
        )

    # وضع السرية: load_router_context assembled the router's prior-turn history
    # through messages_to_history, which encodes each message via the active
    # codec. Any fake minted there must be persisted BEFORE the router LLM reads
    # it (a fresh-process resume reloads the codec from DB). Delta-only + no-op
    # when masking is disabled / no codec is active.
    from backend.app.services.masking_service import active_codec, persist_new_mappings

    persist_new_mappings(supabase, user_id, active_codec())

    # Attachment agent (attachment_agent.md §2.1): on for this user, the router
    # reads the user's uploaded files through ``ask_attachment_agent``. Off, the
    # router is today's.
    from agents.utils.attachment_agent_flags import attachment_agent_enabled

    router_result = await run_router(
        question=question,
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        case_memory_md=ctx.case_memory_md,
        case_metadata=ctx.case_metadata,
        user_preferences=ctx.user_preferences,
        user_call_name=ctx.user_call_name,
        welcome=welcome,
        message_history=ctx.message_history,
        workspace_item_summaries=ctx.workspace_item_summaries,
        compaction_summary_md=ctx.compaction_summary_md,
        wi_lock_policy=wi_lock_policy,
        conversation_memory=ctx.conversation_memory,
        extended_view=extended_view,
        attachment_agent_on=attachment_agent_enabled(user_id),
        message_id=user_message_id,
        search_first=search_first,
        # The analyzer reads the user's files (analyzer_attachments.md D3): the
        # router may name an earlier file for the check. Only when the check runs.
        analyzer_files_on=analyzer_enabled(user_id) and files_enabled(user_id),
        open_points_md=getattr(ctx, "open_points_md", None),
    )

    # Drain any save_memo side effects FIRST so the pinned-memo chip appears
    # whether the router answered directly or dispatched. force_attach holds the
    # memo item_id(s) to merge into a dispatch's attached items below.
    for ev in router_result.sse_events:
        yield ev
    result = router_result.output
    force_attach_item_ids = list(router_result.force_attach_item_ids)
    # Follow-up capture (unified_responder.md §6.4 / §8): was the user's message
    # an answer to the question under the previous reply? Stamped on ctx so the
    # responder (which receives ctx verbatim) does not nag on "unanswered".
    _record_follow_up_status(ctx, result, conversation_id)

    # The files gate (plan analyzer_attachments.md D1): set when this message's
    # files hold more text than the analyzer reads whole, so the turn searches.
    files_gate_searched = False
    if isinstance(result, CheckPriorReports):
        new_files: list[str] = []
        if analyzer_enabled(user_id) and _has_prior_report(ctx):
            if files_enabled(user_id):
                gate = await asyncio.to_thread(
                    _load_new_files, supabase, user_id, conversation_id, user_message_id,
                )
                new_files = gate.item_ids
                files_gate_searched = gate.over
                _log_files_gate(gate, conversation_id)
            if not files_gate_searched:
                # A task like a dispatch: it may start the search, and its reply
                # reads the memory, so a correction in this message must land first.
                await _wait_for_memory_writer(
                    ctx, memory_task, conversation_id, consumer="analyzer"
                )
                async for ev in _run_prior_check(
                    question=question,
                    supabase=supabase,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    case_id=case_id,
                    user_message_id=user_message_id,
                    assistant_message_id=assistant_message_id,
                    task_label=result.task_label,
                    target_item_id=result.target_item_id,
                    attached_item_ids=list(
                        dict.fromkeys([*result.attached_item_ids, *force_attach_item_ids])
                    ),
                    compaction_summary_md=ctx.compaction_summary_md,
                    conversation_memory_md=ctx.conversation_memory_md,
                    welcome=welcome,
                    router_context=ctx,
                    # The small new files and the earlier files the router named
                    # (D2/D3); the analyzer keeps only the user's attachments.
                    file_item_ids=list(dict.fromkeys([*new_files, *result.attached_item_ids])),
                    new_file_item_ids=new_files,
                    search_item_ids=(
                        _files_first(new_files, result.attached_item_ids, force_attach_item_ids)
                        if new_files else None
                    ),
                ):
                    yield ev
                return
        dispatch = result.to_dispatch()
        if files_gate_searched:
            # The new files first; the memos join below, as on any dispatch.
            dispatch.attached_item_ids = _files_first(new_files, result.attached_item_ids)
        result = dispatch

    if isinstance(result, ChatResponse):
        # Fake-stream word-by-word — no agent_runs row for direct chat responses.
        words = result.message.split(" ")
        for i, word in enumerate(words):
            token = word if i == 0 else f" {word}"
            yield {"type": "token", "text": token}
            await asyncio.sleep(0.03)

        # Chips a router tool built in code for this reply (editor_summarize.md:
        # the size choices for «لخصها» with no size). After the last token,
        # before ``done`` — same slot as a specialist's chips.
        chips_event = _next_steps_event(
            _coerce_next_steps(getattr(router_result, "next_steps", None))
        )
        if chips_event:
            yield chips_event

        # The reply reached the user — stamp the first-ever welcome as spent.
        mark_welcomed(supabase, user_id, welcome)

        yield {
            "type": "done",
            "usage": _zero_usage("router"),
        }
        return

    if isinstance(result, DispatchAgent):
        yield {"type": "agent_selected", "agent_family": result.agent_family}
        # Memory first, then the task. A chat reply never reaches this: no agent
        # follows it, and nothing may wait for the run after ``done``.
        # ``agents/memory/convo_memory_writer/runner.py`` says why.
        await _wait_for_memory_writer(
            ctx, memory_task, conversation_id,
            consumer=_memory_consumer(result.agent_family),
        )
        # Merge any save_memo force-attach id(s) into the LLM-selected attachments
        # (deduped) so the specialist always sees the pinned core message even if
        # the LLM forgot to attach it. The memo is included unconditionally — it's
        # the conversation's anchor — so this may exceed MAX_ATTACHED_ITEMS; that
        # cap binds the LLM's attached_wis, not this orchestrator-side merge.
        attached_item_ids = list(result.attached_item_ids)
        for _iid in force_attach_item_ids:
            if _iid and _iid not in attached_item_ids:
                attached_item_ids.append(_iid)
        # «نعم، ابحث» after a partial verdict: search what the analyzer found
        # missing, and do not ask it again.
        handoff = ctx.pending_handoff if result.accepts_search_offer else None
        async for ev in _dispatch(
            agent_family=result.agent_family,
            # The router no longer paraphrases the query; the specialist gets
            # the user's raw message (plus recent_messages for context).
            describe_query=question,
            task_label=result.task_label,
            target_item_id=result.target_item_id,
            attached_item_ids=attached_item_ids,
            subtype=result.subtype,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            # Reuse the value load_router_context already produced for the
            # router (encoded there, persisted by the persist_new_mappings call
            # above) — the specialists' planners need the same back-story, and
            # re-querying it here would be a second DB round-trip per turn.
            compaction_summary_md=ctx.compaction_summary_md,
            conversation_memory_md=ctx.conversation_memory_md,
            welcome=welcome,
            # Unified responder (plan unified_responder.md D4): the SAME
            # RouterContext object the router just read — encoded once above,
            # never reloaded. Consumed only by flagged families.
            router_context=ctx,
            analyzer_handoff=handoff,
            # The files gate searched instead of the analyzer (D1): the planner
            # may not send the turn back to it either.
            analyzer_checked=handoff is not None or files_gate_searched,
            # The router chose this family: a too-general request may come back.
            # Not when the user accepted a partial verdict's offer to search.
            allow_handback=handoff is None,
            # «بحث شامل» only when the router chose it (D34); the planning turn
            # re-checks eligibility and falls back to today's planner silently.
            extended_allowed=bool(getattr(result, "extended", False)),
            search_first=search_first,
        ):
            yield ev
        return

    # Defensive fallback — should never reach here.
    logger.error("run_router returned unexpected type: %s", type(result))
    yield {"type": "token", "text": "حدث خطأ في توجيه الطلب. يرجى المحاولة مرة أخرى."}
    yield {"type": "done", "usage": _zero_usage("error")}


async def _route_after_handback(
    question: str,
    handback_note: str,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    welcome: "WelcomeState | None" = None,
    router_context: "Any | None" = None,
) -> AsyncGenerator[dict, None]:
    """The router's chat reply after the deep_search planner handed a request back.

    The planner found the request too general to search (a broad topic, an
    article on a theme, a field with no question in it). The router runs again
    on the same turn with the planner's note and may only talk: it reflects back
    what it understood and asks what the search would need (``RouterDeps.
    planner_handback`` — its validator refuses any dispatch). The reply is
    marked ``metadata.planner_handback`` so every agent reading the history
    knows the user's next message answers it, and the planner does not hand the
    same request back twice. Owner ask 2026-11-16: «route back to the router,
    explore and reflect».
    """
    from agents.router.context import load_router_context
    from agents.router.router import HANDBACK_FALLBACK_AR, run_router
    from agents.utils.welcome import mark_welcomed
    from backend.app.services.masking_service import active_codec, persist_new_mappings
    from shared.workspace.preview_lock import resolve_lock_policy

    wi_lock_policy = await resolve_lock_policy(supabase, user_id)
    ctx = router_context or load_router_context(
        supabase, user_id, conversation_id, case_id, wi_lock_policy=wi_lock_policy,
    )
    # Any fake minted by a fresh load must be stored before the router reads it.
    persist_new_mappings(supabase, user_id, active_codec())
    # The attachment agent's tool is withheld on this talk-only run, so the router
    # keeps today's «own documents» section and today's unfold here
    # (``attachment_agent_on=False``): with the agent's section and the unfold
    # redirect but no tool, it could not read any uploaded file on this turn.
    router_result = await run_router(
        question=question,
        supabase=supabase,
        user_id=user_id,
        conversation_id=conversation_id,
        case_id=case_id,
        case_memory_md=ctx.case_memory_md,
        case_metadata=ctx.case_metadata,
        user_preferences=ctx.user_preferences,
        user_call_name=ctx.user_call_name,
        welcome=welcome,
        message_history=ctx.message_history,
        workspace_item_summaries=ctx.workspace_item_summaries,
        compaction_summary_md=ctx.compaction_summary_md,
        wi_lock_policy=wi_lock_policy,
        conversation_memory=ctx.conversation_memory,
        planner_handback=handback_note or "",
        attachment_agent_on=False,
        open_points_md=getattr(ctx, "open_points_md", None),
    )
    for ev in router_result.sse_events:
        yield ev
    result = router_result.output
    if isinstance(result, ChatResponse) and (result.message or "").strip():
        message = result.message
    else:
        logger.warning(
            "router after hand-back returned %s for conversation %s — using the "
            "fallback question", type(result).__name__, conversation_id,
        )
        message = HANDBACK_FALLBACK_AR

    # Server-only: merged into this reply's metadata by message_service.
    yield {
        "type": "reply_metadata",
        "metadata": {
            "planner_handback": True,
            "planner_handback_note": handback_note or "",
        },
    }
    words = message.split(" ")
    for i, word in enumerate(words):
        yield {"type": "token", "text": word if i == 0 else f" {word}"}
        await asyncio.sleep(0.03)
    mark_welcomed(supabase, user_id, welcome)
    yield {"type": "done", "usage": _zero_usage("router")}


# ---------------------------------------------------------------------------
# deep_search live progress  (SSE `agent_progress`)
# ---------------------------------------------------------------------------
#
# The deep_search run takes 1–4 minutes. Without a live feed the user stares at a
# typing indicator. `_dispatch` bridges the planner's in-process event stream to
# SSE through an asyncio.Queue: `PlannerDeps.emit_sse` (planner/deps.py) fires on
# every planner lifecycle event (planner/logger.py `emit`), plus the four phase
# -boundary events fired directly by deep_search_v4/orchestrator.py.
#
# TRAP — double-send: `planner/logger.emit()` ALSO appends the raw event to
# `deps._events`, which `_run_deep_search` copies into `SpecialistResult.sse_events`
# and `_dispatch` batch-yields just before the answer tokens. Raw `planner_*` events
# carry no "type" key so message_service's relay whitelist ignores them — harmless.
# NEVER append a translated `agent_progress` event onto `_events`: it would be sent
# once live and once again in that terminal batch.

# The five ordered stage keys of the wire contract. Anything else is dropped —
# the contract is closed.
# Stage keys name the PIPELINE COMPONENT that is running; the frontend maps each
# to a user-facing label. Ordered:
#   planning     — planner_decider picks mode/sectors
#   searching    — expander + vector search across reg/case/compliance
#   evaluating   — the per-sub-query rerankers score/keep/drop (inside the
#                  executor loops, so it overlaps the tail of `searching`)
#   aggregating  — the AGGREGATOR, which WRITES the answer (synthesis_md with
#                  [n] citations). This is the long stage, not a merge step.
#   writing      — planner_responder produces the chat summary of that answer
# Stage order is enforced client-side (monotonic): the executors run in
# parallel, so a slower phase can emit `searching` after a faster one already
# pushed the run to `evaluating`. Counts still merge; the stage never regresses.
_PROGRESS_STAGES = (
    "planning", "searching", "evaluating", "aggregating", "writing", "done",
)

# Queue poll interval for the progress bridge. Bounds how long a finished
# deep_search task waits before `_dispatch` notices; also the drain granularity.
_PROGRESS_POLL_S = 0.2


def _make_progress(stage: str, text: str = "", **data: Any) -> dict:
    """Build one ``agent_progress`` pipeline event (relayed by message_service).

    ``text`` is an Arabic **label** and ``data`` holds **numbers only** — never
    LLM-derived content. Progress text is not routed through the وضع السرية
    StreamDecoder (only ``token`` events are), so it must never be able to carry
    a fake identifier minted from encoded input.
    """
    return {
        "type": "agent_progress",
        "stage": stage,
        "text": text,
        "data": {k: v for k, v in data.items() if v is not None},
    }


def _progress_from_planner_event(event: dict) -> dict | None:
    """Translate ONE raw pipeline event → an ``agent_progress`` event, or ``None``.

    Pure (no I/O, no state) so the mapping is unit-testable. Inputs are whatever
    lands on ``PlannerDeps.emit_sse``:

    * planner lifecycle events (``{"event": "planner_…", …}`` — planner/logger.py)
    * pre-built ``agent_progress`` events fired by the deep_search_v4 phase
      wrappers (``{"type": "agent_progress", …}``) — re-normalized, passed through.

    Returns ``None`` for anything that carries no progress meaning:

    * ``planner_paused`` — the run is alive but waiting on the user. The frontend
      clears the bar on ``agent_question``; emitting a ``done`` here would seal a
      summary chip for a run that never finished.
    * ``planner_error`` — the run degrades but still terminates through the normal
      completion path, whose ``done`` event carries the real totals.
    * free-text ``status`` / ``tool_call`` records — those stay batch-flushed.
    """
    if not isinstance(event, dict):
        return None

    # Executor topic lines (``{"type": "status", …}``) now stream LIVE through the
    # queue bridge. They are NOT progress-bar events — message_service sanitizes +
    # decodes them at the relay. Pass through unchanged (the mapper stays pure) so
    # the drain loop yields them as-is; ``_progress_sources`` returns 0 for them
    # (no ``stage`` key), so they never inflate the completion chip's source total.
    if event.get("type") == "status":
        return event

    # Already-shaped progress (deep_search_v4 phase wrappers call emit_sse with a
    # built event). Re-normalize rather than trust the shape.
    if event.get("type") == "agent_progress":
        stage = str(event.get("stage") or "")
        if stage not in _PROGRESS_STAGES:
            return None
        return _make_progress(
            stage,
            str(event.get("text") or ""),
            **dict(event.get("data") or {}),
        )

    name = event.get("event")

    if name == EVENT_DECIDED:
        # Phase 1 resolved → the three executors are about to run.
        return _make_progress("searching", "بدء البحث في الأنظمة والأحكام والاشتراطات")

    if name == EVENT_RETRIEVAL_DONE:
        # Phase 2 (executors → URA → AGGREGATOR) is DONE — the answer itself is
        # already written by the aggregator. What follows is the responder
        # turning it into the chat summary, i.e. the `writing` stage = PRESENTING
        # the answer, not composing it.
        conf = event.get("confidence")
        return _make_progress(
            "writing",
            "تلخيص الإجابة للمحادثة",
            confidence=(
                round(float(conf), 3) if isinstance(conf, (int, float)) else None
            ),
        )

    if name == EVENT_RESPONDED:
        # Phase 3 done → answer tokens are imminent. Same stage (the bar never
        # regresses); the detail line just refreshes.
        return _make_progress("writing", "جارٍ عرض الإجابة")

    return None


def _progress_sources(event: dict) -> int:
    """Retrieved-source count carried by a translated ``searching`` event (else 0).

    Summed across the three executor phases → the total on the terminal ``done``
    event (the completion chip's «N مصدرًا»).
    """
    if event.get("stage") != "searching":
        return 0
    try:
        return int((event.get("data") or {}).get("sources") or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


async def _dispatch(
    agent_family: str,
    describe_query: str,
    task_label: str,
    target_item_id: str | None,
    attached_item_ids: list[str],
    subtype: str | None,
    supabase: SupabaseClient,
    user_id: str,
    conversation_id: str,
    case_id: str | None,
    user_message_id: str | None = None,
    assistant_message_id: str | None = None,
    compaction_summary_md: str | None = None,
    welcome: "WelcomeState | None" = None,
    pinned_plan: "PinnedPlan | None" = None,
    router_context: "Any | None" = None,
    conversation_memory_md: str | None = None,
    analyzer_handoff: dict | None = None,
    analyzer_checked: bool = False,
    allow_handback: bool = False,
    extended_allowed: bool = False,
    extended_off: bool = False,
    search_first: bool = False,
    lead_handback: "Callable[[], AsyncGenerator[dict, None]] | None" = None,
) -> AsyncGenerator[dict, None]:
    """Invoke the appropriate specialist agent and stream results.

    ``lead_handback`` (writer_lead_drafts.md §3.4, set by ``_writer_holds`` only):
    the writer planner took this message before the router. When it finds the message
    is not about writing, this run is closed and what the call returns — the router's
    turn — is streamed.

    ``search_first`` (set by ``_route`` only): البحث أولاً — the user has no
    search or draft yet (``agents/utils/search_first.py``). A deep_search reply
    then carries the first-search note: end on the draft as the next step.

    ``extended_allowed``: a deep_search dispatch may go to «بحث شامل» (flag-gated
    inside ``_run_deep_search``). True only when the router chose it
    (``DispatchAgent.extended``, D34 — owner 2026-11-27, replacing D30's silent
    code decision on every deep-search turn). Every other caller — the analyzer's
    "insufficient", the plan card's «بحث عادي» (D31) — runs today's deep search.

    With the ONE planner on for the user (ONE_PLANNER_ENABLED, one_planner.md) the
    router's choice is a HINT (owner O1): every deep_search dispatch offers «بحث
    شامل» to the planner, which decides — except ``extended_off`` (the plan card's
    «بحث عادي»), which stays one search.

    ``allow_handback`` (set by ``_route`` only): the deep_search planner may
    hand a request it finds too general to search back to the router, which
    then explores it with the user in a chat reply (``_route_after_handback``).
    Every other caller leaves it False, and the planner then searches.

    Ownership gate: a router-emitted ``target_item_id`` that is not a live
    item of (user_id, conversation_id) is dropped to None before anything
    downstream sees it — the writer's revision path soft-deletes the target
    with the service-role client.

    Cap pre-flight: families deep_search and writing refuse when workspace_items
    would exceed _WORKSPACE_CAP, UNLESS this is a writing revision of a
    verified owned item (the publisher soft-deletes the revised row, so the
    count does not grow). deep_search always inserts a new row, so the cap
    always applies to it. Memory family bypasses cap.

    ``describe_query`` is the router-emitted query description (Wave 1
    redesign — was ``briefing`` pre-redesign). ``task_label`` is the
    router-emitted short Arabic content-derived label used as both the
    workspace item title and the ``agent_runs.task_label`` value.

    ``compaction_summary_md`` is handed down from ``_route``, which got it from
    ``load_router_context`` (already encoded with the turn codec) — NOT re-read
    here. It rides ``MajorAgentInput`` to both planners, which have no other
    trace of the turns behind ``compacted_through_message_id``.

    ``welcome`` likewise rides down from ``_route``: when the dispatched
    specialist is the one that writes this turn's reply, it owns the greeting
    (see ``agents/utils/welcome.py``). It is stamped as spent only once the run
    has actually produced a result — a paused run leaves it unspent so the
    user's welcome survives to their next conversation.

    ``pinned_plan`` rides the headless editorial path (blog_subjects.md §5) and
    is consumed ONLY by the deep_search branch — which is the only family a pin
    ever selects, since it is what forced this dispatch in the first place.

    ``router_context`` is the ``RouterContext`` ``_route`` built and the router
    read (unified_responder.md D4) — carried on ``MajorAgentInput`` to the
    family runners, consumed only by families on RESPONDER_UNIFIED_FAMILIES.
    ``None`` for pinned / headless dispatches (no router ran).

    ``conversation_memory_md`` is the rendered memory block as it stands once
    ``_route`` has waited for the memory agent, already encoded. It rides
    ``MajorAgentInput`` to the planners and goes straight to
    ``run_simple_search``. ``None`` for pinned / headless dispatches, which have
    no chat to remember.
    """
    # ── Ownership gate on the router-emitted target ─────────────────────
    if target_item_id is not None and not _owned_item_exists(
        supabase, target_item_id, user_id, conversation_id
    ):
        logger.warning(
            "_dispatch: dropping target_item_id %s — not a live item of this "
            "user/conversation", target_item_id,
        )
        target_item_id = None

    # ── Cap pre-flight ──────────────────────────────────────────────────
    # Bypass ONLY for a writing revision of a verified owned item (the gate
    # above has already nulled any unverified target).
    _is_owned_revision = agent_family == "writing" and target_item_id is not None
    # The lead planner may only be answering, or adding a draft to a document that
    # is counted already: it checks the cap itself, before a writer starts.
    _is_owned_revision = _is_owned_revision or (agent_family == "writing" and writer_lead_on())
    if agent_family in ("deep_search", "writing") and not _is_owned_revision:
        count = _count_artifact_kinds(supabase, conversation_id)
        if count >= _WORKSPACE_CAP:
            yield {
                "type": "token",
                "text": (
                    "وصلت إلى الحد الأقصى من المستندات في هذه المحادثة (45). "
                    "يرجى حذف مستند قبل إنشاء جديد."
                ),
            }
            yield {"type": "done", "usage": _zero_usage("cap_rejected")}
            return  # NO agent_runs row on cap rejection.

    # ── Deep-search plan gate (migration 197) ───────────────────────────
    # Same shape as the cap rejection: no run, no agent_run_started, no
    # progress bar — the refusal streams as this turn's reply and is saved
    # like one. Covers every re-route back through _route too (planner abort,
    # writer hand-off). The editorial pin is exempt (headless, no plan).
    if agent_family == "deep_search" and pinned_plan is None:
        gated = await _check_deep_search_gate(
            supabase, user_id, entry="dispatch", conversation_id=conversation_id,
        )
        if gated is not None:
            for ev in _gated_events(gated):
                yield ev
            yield {"type": "done", "usage": _zero_usage("deep_search_gated")}
            return  # NO agent_runs row on a gate refusal either.

    t0 = perf_counter()
    yield {"type": "agent_run_started", "agent_family": agent_family, "subtype": subtype}

    run_result: SpecialistResult | None = None
    err_payload: dict | None = None
    status = "ok"
    reverted = False
    # Set when the deep_search planner hands a general request back (below).
    handback_note: str | None = None
    lead_handed_back = False
    # With the analyzer off, the planner has nothing to revert to.
    analyzer_checked = analyzer_checked or not analyzer_enabled(user_id)

    # One logical run id for this dispatch. Allocated up front so every LLM call
    # in the run — and, if it pauses, the paused_runs row + the resume leg —
    # share it on their llm_calls rows (migration 061). bind_run_id tags rows
    # nested in this block; pass the same id to _record_deferred on pause.
    run_id = str(uuid.uuid4())

    # PII note: user_id intentionally NOT on this span. The monitor recovers
    # user_id via Supabase join on conversation_id — every persisted row
    # (messages, conversations, workspace_items, llm_calls) carries user_id as a
    # column. Keeping user_id off Logfire spans narrows the PII surface area.
    with bind_run_id(run_id), _logfire.span(
        "dispatch.specialist",
        agent_family=agent_family,
        subtype=subtype,
        conversation_id=conversation_id,
        case_id=case_id,
        target_item_id=target_item_id,
        attached_count=len(attached_item_ids),
    ) as _dispatch_span:
        # §6.1 / Wave 1 redesign — surface the router-emitted dispatch context
        # as Logfire attributes so dashboards can filter on task identity.
        # `describe_query_chars` (not full text) keeps span attribute size
        # bounded — describe_query can be up to ~150 words and full-text in
        # attributes balloons telemetry cost.
        try:
            _dispatch_span.set_attributes({
                "dispatch.task_label": task_label,
                "dispatch.describe_query_chars": len(describe_query or ""),
                "dispatch.agent_family": agent_family,
                "dispatch.attached_item_count": len(attached_item_ids or []),
            })
        except Exception:
            pass
        try:
            # Build MajorAgentInput — hydrate attached items + recent messages.
            # _load_attached_items takes user_id + conversation_id so the
            # workspace_items lookup is scoped to this conversation only
            # (load-bearing — service_role bypasses RLS per §6.4).
            attached_items = _load_attached_items(
                supabase, attached_item_ids, user_id, conversation_id
            )
            # The two planners read the whole conversation, as the router does;
            # the other families keep the short tail.
            recent_messages = _load_recent_messages(
                supabase, conversation_id, user_id=user_id,
                full=agent_family in ("deep_search", "writing"),
            )

            # The rendered block travels, not the state: the specialists need
            # the words, and keeping the composition in welcome.py is what makes
            # the router's greeting and a specialist's greeting identical.
            from agents.utils.search_first import render_responder_note
            from agents.utils.welcome import render_welcome_instruction

            major_input = MajorAgentInput(
                describe_query=describe_query,
                task_label=task_label,
                attached_items=attached_items,
                recent_messages=recent_messages,
                compaction_summary_md=compaction_summary_md,
                conversation_memory_md=conversation_memory_md,
                target_item_id=target_item_id,
                welcome_instruction=render_welcome_instruction(welcome) or None,
                first_search_note=render_responder_note(
                    search_first and agent_family == "deep_search"
                ),
                user_id=user_id,
                conversation_id=conversation_id,
                case_id=case_id,
                router_context=router_context,
                welcome=welcome,
                analyzer_handoff=analyzer_handoff,
                analyzer_checked=analyzer_checked,
                allow_handback=(
                    allow_handback
                    and agent_family == "deep_search"
                    and pinned_plan is None
                ),
            )

            if agent_family == "deep_search":
                # The planner owns the loop: _run_deep_search → handle_planner_turn
                # runs phase 1 (decide) → phase 2 (retrieve) → phase 3 (respond).
                # A phase-1 ask_user pause comes back as kind="paused".
                #
                # Live progress bridge: the run is a 1–4 min blocking await, so we
                # drive it as a task and drain an asyncio.Queue that the planner
                # (+ the deep_search_v4 phase wrappers) feed via `emit_sse`. Each
                # drained event is translated and yielded IMMEDIATELY — before the
                # answer tokens — instead of accumulating on `deps._events` and
                # flushing in one useless batch at the end.
                ds_t0 = perf_counter()
                progress_q: asyncio.Queue[dict] = asyncio.Queue()
                total_sources = 0

                # Painted before anything is awaited, so the bar appears at once.
                yield _make_progress("planning", "تحليل السؤال وتخطيط البحث")

                # «بحث شامل»: what the extended planner needs from this dispatch
                # to record a plan card under this run's id (None = never).
                from agents.deep_search_v4.extended.wiring import ExtendedTurn

                if _one_planner_on(user_id):
                    # One planner: «بحث شامل» is offered to the planner on every
                    # dispatch; the router's choice is only a hint (owner O1).
                    _extended_turn = (
                        ExtendedTurn(
                            run_id=run_id, user_message_id=user_message_id, task_label=task_label,
                            hint=bool(extended_allowed),
                        )
                        if pinned_plan is None and not extended_off else None
                    )
                else:
                    _extended_turn = (
                        ExtendedTurn(
                            run_id=run_id, user_message_id=user_message_id, task_label=task_label,
                        )
                        if extended_allowed and pinned_plan is None else None
                    )
                # put_nowait: the sink is a SYNC callback (planner/logger.emit
                # calls it inline) and the queue is unbounded → never blocks,
                # never raises QueueFull.
                ds_task = asyncio.create_task(
                    _run_deep_search(
                        major_input, supabase,
                        assistant_message_id=assistant_message_id,
                        emit_sse=progress_q.put_nowait,
                        pinned_plan=pinned_plan,
                        extended=_extended_turn,
                    )
                )
                try:
                    while not ds_task.done():
                        try:
                            raw = await asyncio.wait_for(
                                progress_q.get(), timeout=_PROGRESS_POLL_S
                            )
                        except asyncio.TimeoutError:
                            continue  # nothing yet — re-check task completion
                        prog = _progress_from_planner_event(raw)
                        if prog is None:
                            continue
                        total_sources += _progress_sources(prog)
                        yield prog

                    # Task finished — drain whatever landed after the last poll.
                    while True:
                        try:
                            raw = progress_q.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                        prog = _progress_from_planner_event(raw)
                        if prog is None:
                            continue
                        total_sources += _progress_sources(prog)
                        yield prog

                    # Re-raises whatever _run_deep_search raised — the existing
                    # CancelledError / Exception handlers below are unchanged.
                    ds_outcome = await ds_task
                finally:
                    # Generator closed (SSE disconnect / Stop button) or the body
                    # raised → never orphan the run. CancelledError is NOT
                    # swallowed: it propagates to the handler below.
                    if not ds_task.done():
                        ds_task.cancel()

                if ds_outcome.kind == "reverted":
                    raise _RevertToAnalyzer()
                if ds_outcome.kind == "handback":
                    raise _HandBackToRouter(ds_outcome.handback_note)
                if ds_outcome.kind == "extended_paused":
                    # «بحث شامل» plan card — already recorded under this run_id
                    # (pause row + card row); the turn ends like an ask_user pause.
                    raise _SkipRunRecord(
                        question=ds_outcome.question or "",
                        run_id=run_id,
                        pause_reason=_EXTENDED_PAUSE_REASON,
                    )
                if ds_outcome.kind == "paused":
                    # The pause-triggering decider's cost is emitted by
                    # handle_planner_turn (phase-1 pause path → deep_search.planner).
                    # Persist the pause row + question message, then skip the
                    # normal completed path (the run stays alive). Pass run_id so
                    # the paused_runs row + resume leg share this run's id.
                    _record_deferred(
                        supabase=supabase,
                        planner_result=ds_outcome.planner_result,
                        planner_output=ds_outcome.deferred,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        case_id=case_id,
                        user_message_id=user_message_id,
                        agent_family=agent_family,
                        describe_query=describe_query,
                        task_label=task_label,
                        run_id=run_id,
                        analyzer={"handoff": analyzer_handoff, "checked": analyzer_checked},
                        extended=ds_outcome.extended_payload,
                        # The router's files: the resume leg loads them back.
                        attached_item_ids=[s.item_id for s in major_input.attached_items],
                    )
                    raise _SkipRunRecord()
                run_result = ds_outcome.result

                # Terminal progress event — totals for the completion chip
                # («بحث عميق · N مصدرًا · m:ss»). Emitted only on the completed
                # path: a paused run raised _SkipRunRecord above, so it never
                # seals a chip.
                yield _make_progress(
                    "done",
                    "اكتمل البحث",
                    sources=total_sources,
                    elapsed_s=round(perf_counter() - ds_t0, 1),
                )
            elif agent_family == "writing":
                # The writer_planner owns the loop: it may pause for ask_user
                # ('clarify') or present_plan_for_approval ('approve_plan'),
                # then on resume drives writing_executor + publish.
                if writer_lead_on():
                    _lead: dict = {}
                    async for ev in _run_writer_live(
                        _lead, major_input, subtype, supabase,
                        assistant_message_id=assistant_message_id,
                        user_message_id=user_message_id,
                        lead_handback=lead_handback is not None,
                    ):
                        yield ev
                    wp_outcome = _lead["result"]
                    if wp_outcome.kind == "handoff":
                        raise _LeadHandBack()
                else:
                    wp_outcome = await _run_writer(
                        major_input, subtype, supabase,
                        assistant_message_id=assistant_message_id,
                    )
                if wp_outcome.kind == "paused":
                    # The writer_planner decider self-captures via the tracking
                    # hook (track_stage.record_run → llm_calls), so no explicit
                    # feed here (that would double-count).
                    # Persist the pause row with pause_reason (migration 053).
                    # Same flow as the deep_search branch above; pass run_id so
                    # the resume leg shares this run's id.
                    _record_deferred(
                        supabase=supabase,
                        planner_result=wp_outcome.planner_result,
                        planner_output=wp_outcome.deferred,
                        user_id=user_id,
                        conversation_id=conversation_id,
                        case_id=case_id,
                        user_message_id=user_message_id,
                        agent_family=agent_family,
                        describe_query=describe_query,
                        task_label=task_label,
                        pause_reason=wp_outcome.pause_reason or "clarify",
                        run_id=run_id,
                        # The router's files: the resume leg loads them back.
                        attached_item_ids=[s.item_id for s in major_input.attached_items],
                    )
                    raise _SkipRunRecord()
                run_result = wp_outcome.result
            elif agent_family == "simple_search":
                # The lookup family (plan .claude/plans/simple_search_family.md).
                # runner.run_simple_search owns its own loop — searcher → up to 3
                # synthesizers, 3 rejection cycles from ONE shared per-turn pool —
                # and returns the pinned §12a C1 shape.
                try:
                    ss_outcome = await run_simple_search(
                        describe_query,
                        supabase,
                        user_id,
                        conversation_id,
                        case_id,
                        attached_items=attached_items,
                        # The SAME window the planners get — built once above for
                        # MajorAgentInput, so provenance tags and the masking codec
                        # ride along rather than being re-derived.
                        recent_messages=recent_messages,
                        welcome=welcome,
                        router_context=router_context,
                        conversation_memory_md=conversation_memory_md,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — §6: hand off, never banner
                    # Defence in depth (plan simple_search_compliance_path.md
                    # §6). The runner contains its own failures now; anything
                    # that still escapes it used to reach the catch-all below and
                    # show «عذراً، حدث خطأ أثناء تنفيذ المهمة» on a question
                    # deep_search could still answer. It becomes the runner's own
                    # aborted shape instead (``paused=False``, so the pause branch
                    # cannot fire), and the abort branch below hands it off — ONE
                    # code path for a deliberate abort and a crash alike.
                    logger.error(
                        "simple_search raised for conversation %s — falling back "
                        "to deep_search: %s", conversation_id, exc, exc_info=True,
                    )
                    ss_outcome = _ss_fallback_result(_SS_FALLBACK_RUNNER_ERROR)

                if ss_outcome.paused:
                    # ── §13l.1 deliver-then-ask + §13l.2 question_text wins ────
                    # A pause is no longer a discard. The family may have already
                    # produced — and CHARGED unlocks for — answers before the
                    # searcher asked its question (measured: 3 unlocks, zero
                    # replies, §13j #1). Those answers go out FIRST; the question
                    # follows.
                    own_pause = _own_simple_search_pause(
                        supabase, conversation_id, user_id
                    )
                    delivered = [
                        m for m in ss_outcome.chat_messages if m and m.strip()
                    ]
                    answer_text = "\n\n".join(delivered)
                    ss_question = (ss_outcome.question_text or "").strip()

                    if own_pause is not None and not ss_question:
                        # A pause with nothing to ask is not a pause — it is an
                        # invisible row that would hijack the user's NEXT message
                        # into a resume of a question they were never shown. Drop
                        # it and finish the turn as a normal delivery.
                        logger.warning(
                            "simple_search paused with an empty question_text "
                            "(conversation %s) — resolving the orphan pause row",
                            conversation_id,
                        )
                        _resolve_pause_loud(
                            supabase,
                            str(own_pause.get("run_id") or ""),
                            where="ss_pause_without_question",
                        )
                        own_pause = None

                    # Cards published before the pause — drained here exactly like
                    # the completed path (skipping anything already streamed).
                    for ev in ss_outcome.sse_events:
                        if ev.get("streamed"):
                            continue
                        yield ev

                    if own_pause is not None:
                        if answer_text:
                            yield {"type": "token", "text": answer_text}
                            # The user got an answer this turn, welcome and all —
                            # so the welcome is SPENT. The invariant the tail's
                            # mark_welcomed encodes ("a turn that only asked a
                            # question leaves it unspent") is preserved by the
                            # `if answer_text` gate, not broken by it.
                            from agents.utils.welcome import mark_welcomed

                            mark_welcomed(supabase, user_id, welcome)
                        _persist_paused_delivery(
                            supabase,
                            conversation_id=conversation_id,
                            answer_text=answer_text,
                            artifact_ids=list(ss_outcome.created_item_ids),
                            question=ss_question,
                            run_id=str(own_pause.get("run_id") or ""),
                            pause_reason=str(
                                own_pause.get("pause_reason") or "clarify"
                            ),
                        )
                        raise _SkipRunRecord(
                            question=ss_question,
                            run_id=str(own_pause.get("run_id") or ""),
                            pause_reason=str(
                                own_pause.get("pause_reason") or "clarify"
                            ),
                        )

                    # No row of OURS — the slot was taken (§13l.3) or the insert
                    # failed. There is nothing to resume, so this turn must NOT
                    # emit agent_question: that would hand the reply to whichever
                    # family owns the slot. Apply §13l.3's own rule from this
                    # side — the question travels as the last chat message and
                    # the user's answer arrives as a fresh routed turn.
                    logger.warning(
                        "simple_search paused for conversation %s with no pause "
                        "row of its own — delivering the question as text "
                        "(§13l.3)", conversation_id,
                    )
                    ss_outcome.chat_messages = (
                        delivered + ([ss_question] if ss_question else [])
                    )
                    ss_outcome.sse_events = []  # already drained above
                    if not delivered:
                        # Question-only turn: no answer reached the user, so the
                        # welcome is not spent. Clearing the state here is what
                        # keeps the tail's unconditional mark_welcomed honest
                        # (mark_welcomed(None) is a no-op by contract).
                        welcome = None

                if ss_outcome.aborted:
                    # The searcher established this is not a lookup — most often
                    # an INTEGRATIVE question across several documents («قارن
                    # الحكمين»), which this family cannot answer by construction:
                    # each object goes to a separate synthesizer that never sees
                    # the others, so a fan-out returns unrelated summaries and
                    # spends an unlock per ruling.
                    #
                    # Hand off DIRECTLY to deep_search — do NOT re-route via
                    # _route. The router is what sent us here this turn and the
                    # Case-C eval shows it would do so again (0/9 on comparison),
                    # so recursing risks a loop AND a second wrong choice. Going
                    # straight to deep_search is deterministic and terminal: the
                    # router already established this is a legal question, the
                    # searcher has now established it is not a lookup, and there
                    # is exactly one family left.
                    #
                    # Since §6 this is ALSO the failure path — a searcher budget
                    # hit or crash, a loop with nothing accepted, or the escape
                    # caught just above all arrive as ``aborted`` +
                    # ``fallback_reason``, logged and stamped on the span here.
                    _note_simple_search_handoff(
                        ss_outcome, leg="dispatch",
                        conversation_id=conversation_id, span=_dispatch_span,
                    )
                    gated = await _check_deep_search_gate(
                        supabase, user_id, entry="ss_fallback",
                        conversation_id=conversation_id,
                    )
                    if gated is not None:
                        # The plan gate (migration 197) refused the hand-off: the
                        # refusal is this turn's reply, delivered by the normal
                        # path below (event, text, done, run finished). No
                        # greeting rides it, so the welcome stays unspent.
                        run_result = SpecialistResult(
                            chat_summary=gated.reply_ar,
                            sse_events=[
                                {"type": "deep_search_gated", **gated.to_event_payload()}
                            ],
                            model_used="deep_search_gated",
                        )
                        welcome = None
                    else:
                        # The planner reads the whole conversation, as the
                        # router does — not the short tail simple_search got.
                        ds_handoff = await _run_deep_search(
                            major_input.model_copy(update={
                                "recent_messages": _load_recent_messages(
                                    supabase, conversation_id,
                                    user_id=user_id, full=True,
                                ),
                            }),
                            supabase,
                            assistant_message_id=assistant_message_id,
                        )
                        if ds_handoff.kind == "paused":
                            _record_deferred(
                                supabase=supabase,
                                planner_result=ds_handoff.planner_result,
                                planner_output=ds_handoff.deferred,
                                user_id=user_id,
                                conversation_id=conversation_id,
                                case_id=case_id,
                                user_message_id=user_message_id,
                                agent_family="deep_search",
                                describe_query=describe_query,
                                task_label=task_label,
                                run_id=run_id,
                                # The router's files: the resume leg loads them back.
                                attached_item_ids=[
                                    s.item_id for s in major_input.attached_items
                                ],
                            )
                            raise _SkipRunRecord()
                        if ds_handoff.kind == "reverted":
                            # The planner found the answer already held: answer
                            # from it after this run closes, exactly as the
                            # deep_search branch does. Without this the turn read
                            # ``None.sse_events`` and ended on the error banner
                            # (convo 4ea4e212, 2026-11-16).
                            raise _RevertToAnalyzer()
                        run_result = ds_handoff.result
                    # Skip the simple_search result assembly below entirely —
                    # deep_search (or its refusal) owns this turn's answer now.
                    ss_outcome = None

                # Fan-out: each synthesizer wrote its own reply. They concatenate
                # into the single assistant message this turn streams — the SSE
                # contract is one message per turn, so separate 'token' yields
                # would append to the same bubble anyway.
                # (Skipped when the abort branch above handed off to deep_search.)
                run_result = run_result if ss_outcome is None else SpecialistResult(
                    output_item_id=(
                        ss_outcome.created_item_ids[0]
                        if ss_outcome.created_item_ids else None
                    ),
                    chat_summary="\n\n".join(
                        m for m in ss_outcome.chat_messages if m and m.strip()
                    ),
                    # A pause that fell through here (no row of ours) delivers
                    # its question as the last message — no chips beside it.
                    next_steps=(
                        []
                        if ss_outcome.paused
                        else _coerce_next_steps(
                            getattr(ss_outcome, "next_steps", None)
                        )
                    ),
                    sse_events=list(ss_outcome.sse_events),
                    model_used="simple_search",
                    # Unified responder only; never beside a delivered question.
                    follow_up_question=(
                        None
                        if ss_outcome.paused
                        else getattr(ss_outcome, "follow_up_question", None)
                    ),
                    question_basis=(
                        None
                        if ss_outcome.paused
                        else getattr(ss_outcome, "question_basis", None)
                    ),
                )
            elif agent_family == "memory":
                run_result = await _run_memory(
                    describe_query=describe_query,
                    conversation_id=conversation_id,
                    user_id=user_id,
                    supabase=supabase,
                )
            else:
                logger.error("_dispatch: unknown agent_family=%s", agent_family)
                yield {"type": "token", "text": "حدث خطأ: نوع المهمة غير معروف."}
                yield {"type": "done", "usage": _zero_usage("error")}
                return

            async for ev in _delivery_events(
                run_result, agent_family, supabase, user_id, welcome,
            ):
                yield ev

        except _RevertToAnalyzer:
            reverted = True

        except _LeadHandBack:
            lead_handed_back = True
            status = "handback"

        except _HandBackToRouter as hb:
            # No search ran (the quota counts only runs that reached retrieval).
            # The router answers this turn, below, once this run is closed.
            handback_note = hb.note
            status = "handback"

        except _SkipRunRecord as skip:
            # Phase-1 ask_user pause — _run_deep_search returned kind="paused"
            # and the deep_search branch already persisted the awaiting_user row
            # + question message via _record_deferred. The run is alive; no
            # completed agent_runs row should be written and no error SSE.
            # Re-query the fresh row to emit the agent_question SSE event.
            # pause_reason (migration 053) tells the frontend whether to render
            # a plain question ('clarify') or a plan_md block with inline
            # approve/reject affordances ('approve_plan').
            if skip.question is not None:
                # §13l.2 — the raiser handed us the question the agent ACTUALLY
                # asked. Emit it verbatim; never re-query the slot, which may be
                # held by an older pause of a different family (§13j #3).
                yield {
                    "type": "agent_question",
                    "run_id": skip.run_id,
                    "question": skip.question,
                    "pause_reason": skip.pause_reason,
                }
            else:
                deferred_row = _find_awaiting_user(supabase, conversation_id, user_id)
                if deferred_row:
                    yield {
                        "type": "agent_question",
                        "run_id": str(deferred_row.get("run_id", "")),
                        "question": deferred_row.get("question_text", ""),
                        "pause_reason": deferred_row.get("pause_reason", "clarify"),
                    }
            yield {"type": "done", "usage": _zero_usage("paused")}
            return  # run stays alive (paused_runs row written); just emit SSE

        except asyncio.CancelledError:
            # Convo-1 forensics bug #2: SSE consumer / Railway gateway / explicit
            # client disconnect cancels the pipeline task mid-run. The Exception
            # handler below does NOT catch CancelledError (it's BaseException in
            # py 3.8+), so without this branch the `finally` block records
            # status='ok' — silently lying about what happened. Set status here
            # then re-raise per the asyncio contract; the finally block writes
            # the row honestly. Partial-token capture from in-flight executor
            # stats is deferred (run_result is None on cancel — see note in
            # convo_1_report/SYNTHESIS.md §4 bug #2).
            logger.info(
                "specialist %s cancelled mid-run (SSE disconnect, gateway, or stop)",
                agent_family,
            )
            status = "cancelled"
            err_payload = {
                "type": "CancelledError",
                "message": "pipeline cancelled mid-run",
            }
            raise

        except Exception as exc:
            logger.error("specialist %s failed: %s", agent_family, exc, exc_info=True)
            status = "error"
            err_payload = {"type": type(exc).__name__, "message": str(exc)[:500]}
            yield {
                "type": "token",
                "text": "عذراً، حدث خطأ أثناء تنفيذ المهمة. يرجى المحاولة مرة أخرى.",
            }
            yield {"type": "done", "usage": _zero_usage("error")}

        finally:
            # deep_search cost self-emits per stage inside deep_search_v4
            # (expansion/reranker per executor, sector_picker, aggregator) and in
            # planner/runner.py (planner) — all inside this capture scope. Every
            # other family is captured per-call by the tracking hook. Nothing to
            # feed here.
            # No completed-run DB row is written anymore: cost lives in llm_calls
            # and nothing reads completed agent_runs rows. The run's outcome still
            # matters for forensics, so stamp it onto the dispatch Logfire span.
            try:
                _dispatch_span.set_attributes({
                    "dispatch.status": status,
                    "dispatch.duration_ms": int((perf_counter() - t0) * 1000),
                    "dispatch.error": (err_payload or {}).get("message") if err_payload else None,
                    "dispatch.output_item_id": getattr(run_result, "output_item_id", None),
                })
            except Exception:
                pass

    yield {"type": "agent_run_finished", "agent_family": agent_family}

    if lead_handed_back and lead_handback is not None:
        # The router owns the rest of this turn, like a reply that left a paused plan.
        async for ev in lead_handback():
            yield ev

    if reverted:
        # After the close above: the client must see this run end before the reply.
        async for ev in _run_prior_check(
            question=describe_query,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
            task_label=task_label,
            target_item_id=target_item_id,
            attached_item_ids=attached_item_ids,
            compaction_summary_md=compaction_summary_md,
            conversation_memory_md=conversation_memory_md,
            welcome=welcome,
            router_context=router_context,
            after_revert=True,
        ):
            yield ev

    if handback_note is not None:
        # After the close above, for the same reason as the revert.
        async for ev in _route_after_handback(
            question=describe_query,
            handback_note=handback_note,
            supabase=supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            case_id=case_id,
            welcome=welcome,
            router_context=router_context,
        ):
            yield ev


# ---------------------------------------------------------------------------
# Specialist runners
# ---------------------------------------------------------------------------


@dataclass
class _DeepSearchOutcome:
    """What :func:`_run_deep_search` returns.

    - ``kind="completed"`` — the planner ran phases 2–3; ``result`` is the
      ``SpecialistResult`` to stream.
    - ``kind="reverted"`` — the planner found the answer already held. No search
      ran; the caller runs the artifact_analyzer.
    - ``kind="paused"`` — phase 1 called ``ask_user``; ``planner_result`` +
      ``deferred`` carry the pause state for :func:`_record_deferred`.
    - ``kind="handback"`` — phase 1 found the request too general to search;
      ``handback_note`` tells the router why. No search ran.
    - ``kind="extended_paused"`` — «بحث شامل»: the extended planner planned several
      searches and the plan card is already recorded (pause row + card row);
      ``question`` is the card's text for the ``agent_question`` event.
    """

    kind: str  # "completed" | "paused" | "reverted" | "handback" | "extended_paused"
    result: SpecialistResult | None = None
    planner_result: Any = None
    deferred: Any = None
    handback_note: str = ""
    question: str | None = None
    # paused, one planner only: what the resume leg needs to offer «بحث شامل»
    # again (``_record_deferred(extended=)``). None = today (no key).
    extended_payload: dict | None = None


def _offer_pause_payload(deps: Any) -> dict:
    """The one planner's clarify pause: what its resume leg needs to offer «بحث شامل»
    again — the offer's inputs, or ``{"off": True}`` when this run had none (off for
    the user, or a run that must stay one search)."""
    offer = getattr(deps, "extended_offer", None)
    try:
        return offer.pause_payload() if offer is not None else {"off": True}
    except Exception:  # noqa: BLE001
        return {"off": True}


async def _resume_extended_offer(
    supabase: SupabaseClient,
    *,
    pending: dict | None,
    user_id: str,
    conversation_id: str,
    reply_item_ids: list[str],
    wi_alias_map: dict[int, str],
) -> Any | None:
    """The one planner's «بحث شامل» offer on a resume leg (``offer.resume_offer_inputs``):
    the paused run's files + hint, plus the reply's files (none at all → the
    conversation's files, inside ``prepare_offer``). ``None`` = no offer. Never raises."""
    try:
        from agents.deep_search_v4.extended.offer import PAUSE_KEY, prepare_offer, resume_offer_inputs

        payload = ((pending or {}).get("deferred_payload") or {}).get(PAUSE_KEY)
        inputs = resume_offer_inputs(payload, reply_item_ids=reply_item_ids)
        if inputs is None:
            return None
        item_ids, hint = inputs
        return await asyncio.to_thread(
            prepare_offer,
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            item_ids=item_ids,
            hint=hint,
            wi_alias_map=wi_alias_map,
        )
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - no offer = the planner plans as usual
        logger.warning("one_planner: resume offer failed", exc_info=True)
        return None


def _single_search_of_plan(plan: Any) -> Any:
    """A «بحث شامل» plan that got no card, run as ONE search: its one mode when all its
    searches share it, else ``full`` (the plan wanted both sides somewhere)."""
    from agents.deep_search_v4.planner import PlannerDecision

    modes = {getattr(r, "mode", "reg_compliance_led") for r in getattr(plan, "requests", []) or []}
    mode = modes.pop() if len(modes) == 1 else "full"
    return PlannerDecision(
        mode=mode,
        support=False,
        rationale=("one_planner: plan without a card — one search. " + (getattr(plan, "rationale", "") or ""))[:600],
        request_quotes=list(getattr(plan, "request_quotes", []) or []),
    )


async def _one_planner_card(
    supabase: SupabaseClient,
    *,
    input: Any,
    turn: Any,
    offer: Any,
    raw_plan: Any,
    planner_result: Any,
    recent_messages: Any,
    query: str,
) -> Any | None:
    """The one planner's «بحث شامل» plan → its card (``wiring.record_plan_card``).

    ``raw_plan`` — the plan as the planner wrote it (encoded); decoded here.
    ``query`` — the message the searches run on (on a resume: the original +
    question + reply); the plan's ``request_quotes`` put the earlier turns' words
    before it, as a decision's do. ``None`` = no card — the caller runs one search.
    """
    if turn is None or offer is None or not getattr(offer, "available", False) or raw_plan is None:
        return None
    try:
        from agents.deep_search_v4.extended.offer import decode_offer_plan, planner_points
        from agents.deep_search_v4.extended.wiring import record_plan_card
        from agents.deep_search_v4.planner.prompts import compose_request_query

        plan = decode_offer_plan(raw_plan)
        describe_query = (
            compose_request_query(list(plan.request_quotes), list(recent_messages or []), query)
            if plan.request_quotes else query
        )
        return await record_plan_card(
            supabase,
            input=input,
            turn=turn,
            plan=plan,
            offer=offer,
            planner_points=planner_points(planner_result),
            describe_query=describe_query,
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - never lose the turn over the card
        logger.warning("one_planner: plan card failed (%s) — one search", type(exc).__name__, exc_info=True)
        return None


async def _completion_pins_after_resume(resume_deps: Any, planner_result: Any) -> tuple[list[dict], list[dict]]:
    """``(pins, card events)`` to hand from a resumed decider leg to phases 2–3.

    Empty and free when Completion Search is off for this user. Never raises: a
    pin that cannot be rebuilt is left out and the search runs without it.
    """
    if not getattr(resume_deps, "completion_search", False):
        return [], []
    try:
        from agents.tool_repository.completion_search_tool import card_events, collect_turn_pins

        pins = await collect_turn_pins(resume_deps, planner_result.all_messages())
        return pins, card_events(resume_deps)
    except Exception:  # noqa: BLE001
        logger.warning("_resume_major_agent: could not carry the pinned texts", exc_info=True)
        return [], []


async def _run_deep_search(
    input: MajorAgentInput,
    supabase: SupabaseClient,
    decision: Any = None,
    *,
    assistant_message_id: str | None = None,
    emit_sse: Callable[[dict], None] | None = None,
    pinned_plan: "PinnedPlan | None" = None,
    carried_pins: list[dict] | None = None,
    carried_events: list[dict] | None = None,
    extended: Any = None,
) -> _DeepSearchOutcome:
    """Run the planner-driven deep_search_v4 loop.

    Builds ``PlannerDeps``, then runs ``handle_planner_turn`` — phase 1 decide
    (skipped when ``decision`` is supplied), phase 2 retrieve, phase 3 respond.

    - On a phase-1 ``ask_user`` pause → returns ``kind="paused"`` (the caller
      persists it via ``_record_deferred``). Only happens on fresh dispatch.
    - Otherwise: branches on ``response.build_artifact`` (Phase E §6.3).
      * ``build_artifact=True`` (default) → publishes the ``agent_search``
        artifact via ``publish_search_result``; ``output_item_id`` is set.
      * ``build_artifact=False`` → publish is SKIPPED entirely
        (``output_item_id`` stays ``None``). When ``response.referenced_item_id``
        is set (prior-artifact-covers branch), appends a
        ``referenced_existing_item`` SSE event so the frontend can highlight or
        chip the existing card. The user-facing chat summary still flows from
        the responder's ``chat_summary_md`` (its ``next_steps`` ride
        separately on ``SpecialistResult.next_steps``).
    Returns ``kind="completed"`` with a ``SpecialistResult`` in either branch.

    ``decision``: supplied on the resume path (phase 1 already resolved by
    ``_resume_major_agent``); ``None`` on fresh dispatch.

    ``pinned_plan``: the headless editorial pin (blog_subjects.md §5). It
    contributes a ``decision`` **only when BOTH ``mode`` and ``support`` were
    supplied** — that is the one row of §5's table where phase 1 is skipped
    entirely. With either half absent the pin rides through to the runner, which
    runs phase 1 and overlays whatever was given. It also carries
    ``editorial`` (the aggregator prompt twin) and ``headless`` (a phase-1 pause
    has no user to answer it, so it becomes the safe default instead of
    stranding the run).

    ``emit_sse``: sync sink for LIVE progress events (``_dispatch``'s queue
    ``put_nowait``). Threaded into ``PlannerDeps.emit_sse`` → fired by
    ``planner/logger.emit`` on every lifecycle event and by the deep_search_v4
    phase wrappers at each executor/aggregator boundary. ``None`` (CLI, tests,
    monitor) → the hook stays dead and everything batches as before.

    The user-facing chat summary is written by the **planner** (phase 3):
    ``SpecialistResult.chat_summary`` = the planner's ``chat_summary_md``; its
    ``next_steps`` chips go to ``SpecialistResult.next_steps``. ``key_findings``
    was historically copied from the aggregator artifact; since Wave 10 the aggregator no longer emits it
    (the per-artifact agent-facing summary is written asynchronously by the
    Supabase-trigger-driven ``artifact_summarizer`` to ``workspace_items.summary``).

    ``extended`` (``agents.deep_search_v4.extended.wiring.ExtendedTurn``): set by
    ``_dispatch`` only — «بحث شامل» may plan this fresh turn (flag off → nothing
    happens, no read). Several planned searches → the plan card is recorded and
    ``kind="extended_paused"`` comes back; anything else (one search, not eligible, a
    failure) → today's turn below, exactly, with ``decision`` still ``None`` (D6).
    """
    # The ONE planner (ONE_PLANNER_ENABLED, one_planner.md): no separate extended
    # planner — the deep-search planner itself is offered «بحث شامل» below.
    one_planner = _one_planner_on(getattr(input, "user_id", None))
    # «بحث شامل» (extended_search.md §4.1, D30): an eligible fresh turn asks the
    # angle-aware planner first. Any failure, "not eligible" or a one-search plan →
    # today's path.
    if not one_planner and extended is not None and decision is None and pinned_plan is None:
        from agents.deep_search_v4.extended.wiring import plan_extended_turn

        planned = await plan_extended_turn(input, supabase, turn=extended)
        if planned is not None:
            return _DeepSearchOutcome(kind="extended_paused", question=planned.question)

    import httpx

    from agents.agent_search import (
        SearchPublishDeps,
        SearchPublishInput,
        publish_search_result,
    )
    from agents.deep_search_v4.planner import build_planner_deps, handle_planner_turn
    from agents.utils.embeddings import embed_regulation_query_alibaba
    from backend.app.services.preferences_service import get_detail_level
    from shared.config import get_settings

    # Read detail_level from user_preferences; swallow errors and default.
    try:
        detail_level = get_detail_level(supabase, input.user_id)
    except Exception:
        logger.warning("get_detail_level failed; defaulting to 'medium'", exc_info=True)
        detail_level = "medium"

    settings = get_settings()
    sse_events: list[dict] = []
    output_item_id: str | None = None

    # Editorial pin → a PlannerDecision, but ONLY when fully pinned (§5's table).
    # `decision` is already set on the resume path; a pin never rides a resume.
    if decision is None and pinned_plan is not None:
        decision = pinned_plan.decision()
        if decision is not None:
            logger.info(
                "deep_search: fully pinned by the editorial job "
                "(mode=%s support=%s) — phase 1 skipped",
                decision.mode, decision.support,
            )

    # Phase C — hydrate the comprehension surface for the planner decider.
    # These loaders are best-effort; failures return safe defaults so a flaky
    # DB query doesn't abort the dispatch. Reload on every entry into
    # _run_deep_search (including resume) per the invariant in
    # `planner/deps.py` — PlannerDeps is never persisted across pause.
    case_brief = (
        _load_case_brief(supabase, input.case_id, input.user_id)
        if input.case_id
        else None
    )
    prior_searches = _load_prior_search_summaries(
        supabase, input.conversation_id, input.user_id
    )

    # Migration 052 / agent communication protocol: build the seq → UUID
    # alias map the planner's referenced_wi resolver and unfold_workspace_item
    # tool consult. Includes every WI the planner could see in prompts —
    # prior searches AND attached items.
    wi_alias_map: dict[int, str] = {}
    for prior in prior_searches:
        if prior.wi_seq is not None and prior.item_id:
            wi_alias_map[int(prior.wi_seq)] = prior.item_id
    for snap in input.attached_items:
        if snap.wi_seq is not None and snap.item_id:
            wi_alias_map[int(snap.wi_seq)] = snap.item_id

    # وضع السرية: encode the attached items' inline content_md + title for the
    # planner_decider (GAP: <attached_items> renders full content_md eagerly).
    # Copies only — the shared snapshots stay REAL for other consumers. The alias
    # map above is already built from the REAL item_id/wi_seq (encoding preserves
    # both). Fakes minted here are flushed by the persist below, before the
    # decider LLM runs. (case_brief + prior_searches were already encoded +
    # persisted inside their loaders; recent_messages inside _load_recent_messages.)
    _planner_attached = _encode_attached_for_planner(list(input.attached_items))

    async with httpx.AsyncClient(timeout=30.0) as http_client:
        deps = build_planner_deps(
            supabase=supabase,
            embedding_fn=embed_regulation_query_alibaba,
            http_client=http_client,
            jina_api_key=settings.JINA_RERANKER_API_KEY or "",
            detail_level=detail_level,
            user_id=input.user_id,
            conversation_id=input.conversation_id,
            case_brief=case_brief,
            recent_messages=list(input.recent_messages),
            # The compacted back-story for the turns `recent_messages` (a fixed
            # tail, NOT cutoff-filtered) no longer shows. Rides MajorAgentInput
            # from _dispatch/_resume_major_agent already encoded with the turn
            # codec — do NOT re-encode (idempotent, but pointless) and do NOT
            # re-query (the caller already paid for the read).
            compaction_summary_md=input.compaction_summary_md,
            # Already rendered and encoded, by _route or the resume leg.
            conversation_memory_md=input.conversation_memory_md,
            prior_searches=prior_searches,
            attached_items=_planner_attached,
            wi_alias_map=wi_alias_map,
            # رسائل الترحيب — set only when this dispatch is a user's opening
            # turn, in which case the responder writes their first ever reply.
            welcome_instruction=input.welcome_instruction,
            # البحث أولاً — the user's first search: end on the draft.
            first_search_note=input.first_search_note,
            # Live progress sink (None outside _dispatch → hook stays dead).
            emit_sse=emit_sse,
            # Unified responder (plan unified_responder.md §4.3): the router's
            # context VERBATIM (None on resume / pinned / headless) + the
            # welcome state. Read by phase 3 only when deep_search is flagged.
            router_context=getattr(input, "router_context", None),
            welcome=getattr(input, "welcome", None),
            analyzer_handoff=input.analyzer_handoff,
            analyzer_checked=input.analyzer_checked,
        )
        # Resume only: the official texts this run pinned around its pause, and
        # the card events of the resumed decider leg (completion_search.md §4.4).
        for _pin in carried_pins or []:
            if _pin.get("key"):
                deps._turn_pins.setdefault(_pin["key"], _pin)
        deps._events.extend(carried_events or [])

        # A request handed back once and explored with the user is not handed
        # back again: the user has answered, so this run searches.
        deps.after_handback = _last_reply_was_handback(input.recent_messages)
        deps.handback_allowed = bool(
            getattr(input, "allow_handback", False)
            and decision is None
            and pinned_plan is None
            and not deps.after_handback
        )

        # «البحث التكميلي»: the open points the planner may name — flagged users
        # only. On a resume's phases 2–3 they are what the resumed decision's
        # points are checked against.
        if getattr(deps, "supplementary_on", False):
            await asyncio.to_thread(_load_planner_open_points, supabase, deps, prior_searches)
            await asyncio.to_thread(_load_planner_prior_refs, supabase, deps, prior_searches)

        # The one planner: what it is told about «بحث شامل» this turn (available /
        # not, with the reason). Built BEFORE the persist below — its data block is
        # encoded with the turn codec. None = off for this user, or a run that must
        # stay one search («بحث عادي», a pin, a resume's phases 2–3).
        if one_planner and extended is not None and decision is None and pinned_plan is None:
            from agents.deep_search_v4.extended.offer import prepare_offer

            deps.extended_offer = await asyncio.to_thread(
                prepare_offer,
                supabase,
                user_id=input.user_id,
                conversation_id=input.conversation_id,
                item_ids=[str(s.item_id) for s in input.attached_items if getattr(s, "item_id", None)],
                hint=bool(getattr(extended, "hint", False)),
                wi_alias_map=wi_alias_map,
            )

        # Flush the attached-item fakes minted just above BEFORE the decider LLM
        # reads them (a fresh-process resume reloads the codec from DB). Delta-only
        # + no-op when masking is disabled / no turn codec is active.
        from backend.app.services.masking_service import (
            active_codec as _active_codec,
            persist_new_mappings as _persist_new_mappings,
        )
        _persist_new_mappings(supabase, input.user_id, _active_codec())

        # «أسئلة المتابعة» (search_assessor_threads.md §15.4 b): the assessor
        # starts the moment the report is ready, beside the responder.
        deps.on_report_ready = _follow_up_assessment_hook(
            input, supabase, assistant_message_id=assistant_message_id, detail_level=detail_level,
        )

        # The planner owns the loop — decide → retrieve → respond. Never raises.
        # `describe_query` is the renamed positional parameter (Phase C —
        # previously `briefing`, mechanical rename per the Wave 1 plan-reviewer
        # follow-up note).
        turn = await handle_planner_turn(
            input.describe_query, deps, decision=decision, pinned=pinned_plan,
        )

        if turn.kind == "extended":
            # The one planner planned «بحث شامل»: record the card and pause on it.
            planned = await _one_planner_card(
                supabase,
                input=input,
                turn=extended,
                offer=deps.extended_offer,
                raw_plan=turn.extended_plan,
                planner_result=turn.planner_result,
                recent_messages=deps.recent_messages,
                query=input.describe_query,
            )
            if planned is not None:
                return _DeepSearchOutcome(kind="extended_paused", question=planned.question)
            # No card (the workspace filled meanwhile, a failed write) → one search:
            # the planner again, without «بحث شامل».
            deps.extended_offer = None
            turn = await handle_planner_turn(
                input.describe_query, deps, decision=decision, pinned=pinned_plan,
            )

        # Pipeline-accumulated SSE events (planner + executor progress).
        sse_events.extend(deps._events)
        # Unified responder only (None on the old path).
        follow_up_question = getattr(turn, "follow_up_question", None)
        question_basis = getattr(turn, "question_basis", None)

        if turn.kind == "reverted":
            return _DeepSearchOutcome(kind="reverted")

        if turn.kind == "handback":
            return _DeepSearchOutcome(
                kind="handback", handback_note=turn.handback_note or "",
            )

        if turn.kind == "paused":
            # Phase-1 ask_user pause — hand the raw pause state back to the
            # caller, which records the awaiting_user row.
            return _DeepSearchOutcome(
                kind="paused",
                planner_result=turn.planner_result,
                deferred=turn.deferred,
                extended_payload=_offer_pause_payload(deps) if one_planner else None,
            )

        # ── completed — Phase E publish-gate branch (§6.3) ─────────────────
        # `response.build_artifact` is the orchestrator's branch input:
        #   True  → publish the agent_search artifact (default path).
        #   False → skip publish entirely; output_item_id stays None. When
        #           response.referenced_item_id is set, emit a
        #           `referenced_existing_item` SSE event so the frontend can
        #           highlight/chip the prior covering card.
        agg_output = turn.agg_output
        response = turn.response
        should_publish = (
            agg_output is not None
            and response is not None
            and getattr(response, "build_artifact", True)
        )
        # The query the search ran on — the user's message as written (on a
        # resume: original + question + reply; when the message only made sense
        # with earlier turns: those turns' words + the message). Never reworded.
        effective_describe_query = (
            getattr(turn, "retrieval_query", None) or input.describe_query
        )
        if should_publish:
            try:
                publish_input = SearchPublishInput(
                    user_id=input.user_id,
                    conversation_id=input.conversation_id,
                    case_id=input.case_id,
                    message_id=assistant_message_id,
                    agg_output=agg_output,
                    original_query=effective_describe_query,
                    detail_level=detail_level,
                    ura=getattr(deps, "_ura", None),
                    reg_rqrs=list(getattr(deps, "_reg_rqrs", []) or []),
                    comp_rqrs=list(getattr(deps, "_comp_rqrs", []) or []),
                    case_rqrs=list(getattr(deps, "_case_rqrs", []) or []),
                    per_executor_stats=dict(
                        getattr(deps, "_per_executor_stats", {}) or {}
                    ),
                    # Wave 1 redesign: router-emitted title/query description.
                    task_label=input.task_label,
                    describe_query=effective_describe_query,
                    assessed_beside=getattr(turn, "assessment", None) is not None,
                    # «البحث التكميلي»: the reports this one completed + the
                    # completion's ids and counts. Set by run_retrieval on a
                    # completion turn only; nothing otherwise.
                    **(getattr(deps, "_supplement", None) or {}),
                )
                publish_result = await publish_search_result(
                    publish_input,
                    SearchPublishDeps(supabase=supabase, logger=logger),
                )
                sse_events.extend(publish_result.sse_events)
                output_item_id = publish_result.item_id
            except Exception as exc:
                logger.warning("deep_search artifact persist failed: %s", exc, exc_info=True)
                _logfire.error(
                    "deep_search.publish_failed",
                    conversation_id=input.conversation_id,
                    error=str(exc)[:300],
                )
                sse_events.append({
                    "type": "status",
                    "text": (
                        "تعذّر حفظ نتيجة البحث كبطاقة في مساحة العمل — "
                        "الإجابة معروضة في المحادثة لكنها لن تظهر ضمن المستندات."
                    ),
                })
        elif response is not None and not getattr(response, "build_artifact", True):
            # Phase E build_artifact=False branch: no new card, no publish.
            # When the responder identified a prior covering artifact, emit a
            # SSE event so the frontend can highlight/chip the existing card.
            referenced_item_id = getattr(response, "referenced_item_id", None)
            if referenced_item_id:
                sse_events.append({
                    "type": "referenced_existing_item",
                    "item_id": referenced_item_id,
                })
            logger.info(
                "deep_search: build_artifact=False (referenced_item_id=%s) — "
                "skipped publish",
                referenced_item_id,
            )

    # «أسئلة المتابعة» — bind the beside assessment to the published report and
    # wait for its questions (D22: up to FOLLOW_UP_CEILING_S after the
    # responder); not published (build_artifact=False, D35) → dropped.
    follow_up_events = await _follow_up_question_events(
        getattr(turn, "assessment", None),
        item_id=output_item_id,
        message_id=assistant_message_id,
    )

    # Aggregate token usage from per-executor stats. Every phase that runs
    # an LLM populates ``deps._per_executor_stats[<phase>]`` with a
    # ``per_tier`` breakdown — covered phases (Wave-N cost-ledger fix):
    #   - ``reg_search`` / ``compliance_search`` / ``case_search`` (expander
    #     tier_1 + reranker tier_2; written by each loop)
    #   - ``planner`` (decider + responder, both tier_1; written by
    #     ``_finalize_planner_stats`` in ``deep_search_v4/planner/runner.py``)
    #   - ``aggregator`` (tier_1; written at the end of
    #     ``deep_search_v4/orchestrator.run_full_loop``)
    # ``estimate_run_cost`` walks ``per_tier`` first → prices each phase at
    # its real tier. Without this aggregation the planner-decider /
    # planner-responder / aggregator LLM calls were silently uncounted,
    # producing the ~10× under-count observed in conv accbc49c.
    stats: dict = dict(getattr(deps, "_per_executor_stats", {}) or {})
    # §7 forensic surface — planner decisions on this turn. EVENT_DECIDED /
    # EVENT_RESPONDED already log these to Logfire for dashboards; this writes
    # them to agent_runs.per_phase_stats for post-hoc SQL queries.
    decision = getattr(deps, "_decision", None)
    if decision is not None:
        stats["planner_brief"] = getattr(decision, "planner_brief", "") or ""
        stats["context_labels_used"] = list(getattr(decision, "context_labels", []) or [])
    if response is not None:
        stats["build_artifact"] = getattr(response, "build_artifact", True)
        stats["referenced_item_id"] = getattr(response, "referenced_item_id", None)
    tokens_in = sum(
        int(v.get("total_tokens_in", 0) or 0)
        for v in stats.values()
        if isinstance(v, dict)
    )
    tokens_out = sum(
        int(v.get("total_tokens_out", 0) or 0)
        for v in stats.values()
        if isinstance(v, dict)
    )

    # chat_summary = planner's phase-3 prose ONLY. Next-step offers travel as
    # structured chips (SpecialistResult.next_steps → `next_steps` SSE event),
    # never as text in the bubble (plan next_step_suggestions.md §3.6).
    # `response` already captured above for the build_artifact branch.
    chat_summary = (getattr(response, "chat_summary_md", "") or "") if response else ""
    next_steps = (
        _coerce_next_steps(getattr(response, "next_steps", None)) if response else []
    )
    # key_findings: aggregator no longer emits these (Wave 10 — moved to the
    # async artifact_summarizer). Kept as a default-empty list so the SSE
    # bullet block simply yields nothing for deep_search turns.
    key_findings: list[str] = []
    model_used = (
        getattr(agg_output, "model_used", None) or "deep_search_v4"
        if agg_output
        else "deep_search_v4"
    )

    return _DeepSearchOutcome(
        kind="completed",
        result=SpecialistResult(
            output_item_id=output_item_id,
            chat_summary=chat_summary,
            key_findings=key_findings,
            next_steps=next_steps,
            sse_events=sse_events,
            model_used=model_used,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            per_phase_stats=stats,
            follow_up_question=follow_up_question,
            question_basis=question_basis,
            follow_up_events=follow_up_events,
        ),
    )


def _follow_up_assessment_hook(
    input: Any,
    supabase: SupabaseClient,
    *,
    assistant_message_id: str | None,
    detail_level: str,
) -> Callable[[str, Any], Any] | None:
    """``PlannerDeps.on_report_ready`` for this turn, or None when the «أسئلة
    المتابعة» sheet is off for this turn — the flag is off for the user, or the
    client did not declare ``follow_up_sheet`` (an app build without the sheet, a
    headless caller: no assessor beside, no wait, today's reply) — or there is
    no reply to put them under.

    The hook starts the search assessor on the aggregator's report — the SAME
    request / report / title / gaps the publish will store (``assessment_inputs``),
    still ENCODED — before the responder runs (§15.4 b). Never raises."""
    if not assistant_message_id:
        return None
    try:
        from agents.utils.follow_up_flags import follow_up_sheet_active

        if not follow_up_sheet_active(getattr(input, "user_id", None)):
            return None
    except Exception:  # noqa: BLE001
        return None

    def _hook(retrieval_query: str, agg_output: Any) -> Any:
        from agents.agent_search import SearchPublishInput
        from agents.agent_search.publisher import assessment_inputs
        from agents.memory.search_assessor import start_beside_assessment

        query = retrieval_query or input.describe_query
        texts = assessment_inputs(SearchPublishInput(
            user_id=input.user_id,
            conversation_id=input.conversation_id,
            case_id=input.case_id,
            message_id=assistant_message_id,
            agg_output=agg_output,
            original_query=query,
            detail_level=detail_level,
            task_label=input.task_label,
            describe_query=query,
        ))
        return start_beside_assessment(
            supabase=supabase,
            user_id=input.user_id,
            conversation_id=input.conversation_id,
            message_id=assistant_message_id,
            case_id=input.case_id,
            **texts,
        )

    return _hook


def _public_question(row: dict) -> dict:
    """A stored ``conversation_questions`` row as the client sees it (contract
    ``FollowUpQuestion``): never ``why_open`` / ``thread`` / ``assessment_item_id``."""
    return {
        "question_id": row.get("question_id"),
        "message_id": row.get("message_id"),
        "text": row.get("text") or "",
        "kind": row.get("kind") or "fact",
        "priority": row.get("priority") or 2,
        "options": list(row.get("options") or []),
        "document": row.get("document") or "",
        "seq": row.get("seq") or 1,
        "status": row.get("status") or "open",
        **({"created_at": row["created_at"]} if row.get("created_at") else {}),
    }


def follow_up_question_events(rows: list[dict] | None, message_id: str | None) -> list[dict]:
    """The SSE events for a reply's follow-up questions (§15.4 c): the questions
    when ready, ``follow_up_questions_pending`` when not (``rows is None``), none
    when there are none. Text is REAL (stored rows)."""
    if not message_id:
        return []
    if rows is None:
        return [{"type": "follow_up_questions_pending", "message_id": message_id}]
    if not rows:
        return []
    return [{
        "type": "follow_up_questions",
        "message_id": message_id,
        "questions": [_public_question(r) for r in rows],
    }]


async def _follow_up_question_events(
    assessment: Any, *, item_id: str | None, message_id: str | None,
) -> list[dict]:
    """Bind the beside assessment to its published report and wait for its
    questions; drop it when nothing was published. Never raises."""
    if assessment is None:
        return []
    try:
        if not item_id:
            assessment.drop()
            return []
        assessment.bind(item_id=item_id)
        rows = await assessment.questions()
    except Exception as exc:  # noqa: BLE001
        logger.warning("follow-up questions: wait failed (%s)", type(exc).__name__)
        return []
    return follow_up_question_events(rows, message_id)


async def _run_writer(
    input: MajorAgentInput,
    subtype: str | None,
    supabase: SupabaseClient,
    assistant_message_id: str | None = None,
    *,
    message_history: Any = None,
    deferred_results: Any = None,
    user_message_id: str | None = None,
    lead_handback: bool = False,
    emit_sse: Callable[[dict], None] | None = None,
):
    """Run the writer_planner → writing_executor pipeline.

    With WRITER_LEAD_ENABLED on for the user (writer_lead_drafts.md) the planner that
    owns all writing runs instead; ``user_message_id``, ``lead_handback`` (it took the
    message before the router, so it may give it back) and ``emit_sse`` are its only.

    Replaces the legacy direct-writer invocation per
    ``.claude/plans/writer_planner.md`` § Orchestrator wiring change. The
    writer_planner (Layer-2 Major) owns the loop: it may pause for
    ``ask_user`` or ``present_plan_for_approval``, then on resume drives
    the writing_executor (Layer-3 Task) and publishes the workspace_item.

    ``assistant_message_id`` is the assistant-message FK that the publisher
    stamps onto ``workspace_items.message_id`` so the chat ↔ artifact
    linkage is queryable. Threaded through from message_service →
    handle_message → _dispatch → here → handle_writer_planner_turn →
    publish_input.

    ``message_history`` + ``deferred_results`` are set ONLY on resume (see
    ``_resume_major_agent_inner``): the rehydrated pydantic-ai
    ``list[ModelMessage]`` and the ``DeferredToolResults({tool_call_id:
    user_reply})``. On fresh dispatch both are ``None`` and the planner runs
    from the user prompt. Forwarded verbatim to ``handle_writer_planner_turn``
    (the writer_planner runner is resume-ready — it branches on whether
    ``message_history`` is set).

    Returns:
        ``WriterPlannerTurnResult`` (see ``agents.writer_planner.runner``).
        Callers must branch on ``.kind``:
          - ``'completed'`` → ``.result`` is the SpecialistResult to stream.
          - ``'paused'``    → ``.planner_result`` + ``.deferred`` + ``.pause_reason``
            feed ``_record_deferred``; the run stays alive.
          - ``'handoff'``   → resume only: the reply to the pause was a DIFFERENT
            request. Drop the pause and re-route the reply through ``_route``.

    ``subtype`` is forwarded as a hint but the planner derives the final
    subtype from the user's intent — the router's hint is advisory only.
    """
    if writer_lead_on():
        from agents.writer_planner.lead.runner import handle_writer_lead_turn

        return await handle_writer_lead_turn(
            input,
            supabase,
            open_points_md=await _load_shared_open_points(
                supabase, input.user_id, input.conversation_id, max_wait_s=_WRITER_POINTS_WAIT_S,
            ),
            assistant_message_id=assistant_message_id,
            user_message_id=user_message_id,
            message_history=message_history,
            deferred_results=deferred_results,
            allow_handback=lead_handback,
            emit_sse=emit_sse,
        )

    from agents.writer_planner import handle_writer_planner_turn

    return await handle_writer_planner_turn(
        major_input=input,
        supabase=supabase,
        subtype_hint=subtype,
        assistant_message_id=assistant_message_id,
        message_history=message_history,
        deferred_results=deferred_results,
    )


async def _run_writer_live(outcome: dict, *args: Any, **kwargs: Any) -> AsyncGenerator[dict, None]:
    """``_run_writer`` with the lead planner's progress events yielded as they come;
    its result is left in ``outcome["result"]``. Raises what the run raised."""
    queue: asyncio.Queue[dict] = asyncio.Queue()
    task = asyncio.create_task(_run_writer(*args, emit_sse=queue.put_nowait, **kwargs))
    try:
        while not task.done():
            getter = asyncio.ensure_future(queue.get())
            await asyncio.wait({task, getter}, return_when=asyncio.FIRST_COMPLETED)
            if getter.done():
                yield getter.result()
            else:
                getter.cancel()
        while not queue.empty():
            yield queue.get_nowait()
        outcome["result"] = await task
    finally:
        if not task.done():
            task.cancel()


async def _run_memory(
    describe_query: str,
    conversation_id: str,
    user_id: str,
    supabase: SupabaseClient,
) -> SpecialistResult:
    """Run the memory family.

    Wave 9: delegates to compact_conversation as a best-effort fallback.
    The router does not normally dispatch to memory.

    ``describe_query`` is accepted for parity with the other dispatch paths
    (Wave 1 redesign). Memory's output items are sparse — task_label /
    describe_query plumbing into a publisher surface is deferred until memory
    grows a real artifact pipeline.
    """
    # Silence unused-arg lint; reserved for the future memory artifact pipeline.
    _ = describe_query

    new_item_id: str | None = None
    try:
        new_item_id = await memory.compact_conversation(
            supabase=supabase,
            conversation_id=conversation_id,
            user_id=user_id,
        )
    except Exception as exc:
        logger.warning("_run_memory compact_conversation failed: %s", exc, exc_info=True)

    summary = (
        "تمت معالجة الذاكرة: ضغط المحادثة اكتمل."
        if new_item_id
        else "لا حاجة لضغط المحادثة في الوقت الحالي."
    )

    return SpecialistResult(
        output_item_id=new_item_id,
        chat_summary=summary,
        key_findings=[],
        sse_events=[],
        model_used="memory",
        tokens_in=0,
        tokens_out=0,
        per_phase_stats={},
    )


