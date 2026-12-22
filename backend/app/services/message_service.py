"""
Message business logic.
Orchestrates the full message pipeline: save → context → stream → update.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncGenerator, Optional

from fastapi import HTTPException, Request
from supabase import Client as SupabaseClient

from backend.app.errors import LunaHTTPException, ErrorCode
from backend.app.services.audit_service import write_audit_log
from backend.app.services.case_service import get_user_id
from backend.app.services.demo_service import demo_shared_with
from backend.app.services import push_service
from backend.app.services import quota_reset_notice_service
from backend.app.services import question_service
from backend.app.services.first_message_trial import maybe_start_first_message_trial
from backend.app.services.masking_service import (
    build_turn_codec,
    decode_text,
    emit_decode_telemetry,
)
from agents.orchestrator import handle_message
from agents.utils.follow_up_flags import (
    follow_up_questions_enabled,
    set_client_follow_up_sheet,
)
from agents.utils.writer_lead_flags import WRITE_NOW, set_writer_turn, writer_lead_enabled
from agents.utils import turn_deadline
from shared import quota
from shared.config import get_settings
from shared.db.run import run_db, run_db_retry
from shared.files import store as files_store
from shared.observability import get_logfire
from shared.privacy import StreamDecoder

logger = logging.getLogger(__name__)
_logfire = get_logfire()

# Arabic constants for pipeline timeout (design_2 fix_1)
_PIPELINE_TIMEOUT_MSG_AR = (
    "عذراً، استغرقت معالجة طلبك وقتاً أطول من المعتاد فتم إيقافها. "
    "يرجى المحاولة مرة أخرى."
)
_PIPELINE_TIMEOUT_PARTIAL_NOTE_AR = (
    "\n\n_توقّف إكمال هذا الرد لتجاوز المهلة الزمنية المحددة._"
)


# Convo-1 forensics bug #1 fix: when an SSE consumer exits before the pipeline
# task has finished (Railway gateway timeout, browser navigation, repeat-send,
# explicit Stop), the pipeline is moved here instead of cancelled. The Task
# runs to natural completion in the background, the workspace_item still
# publishes, and the artifact is visible to the user on next page load.
#
# Without this registry, the local pipeline_task variable would be GC'd after
# send_message_stream returns and Python would log a "Task was destroyed but it
# is pending" warning. The add_done_callback (registered at the detach site)
# discards the reference once the task naturally completes.
_inflight_pipelines: set[asyncio.Task] = set()


@dataclass
class _ActiveRun:
    """One in-flight turn for a conversation.

    ``task`` is None during the setup window between reserving the slot (right
    after the dedup check) and the pipeline task being spawned. That window
    now contains awaits (run_db inserts, quota check) and a yield, so a client
    disconnect inside it raises CancelledError/GeneratorExit past the
    early-return handlers and can leak an unbound reservation. ``reserved_at``
    lets the dedup guard reclaim such a leaked slot after
    ``_RESERVATION_STALE_S`` instead of locking the conversation forever.

    ``user_id`` is the sender, so the per-user parallel cap (migration 171) can
    count a user's live runs across conversations — see _user_inflight_runs.
    """

    assistant_msg_id: str
    user_id: str
    task: asyncio.Task | None = None
    reserved_at: float = dataclasses.field(default_factory=time.monotonic)


# An unbound reservation (task=None) older than this is considered leaked —
# the setup window is a few DB round-trips; even with pathological quota
# rehydration + 15s httpx timeouts it cannot legitimately take this long.
_RESERVATION_STALE_S = 180.0


# Per-conversation in-flight registry, keyed by conversation_id. An entry lives
# from the moment a turn reserves its slot until that turn's pipeline task
# completes — INCLUDING background completion after an SSE detach. A second send
# for a conversation that already has a live entry is rejected (see the dedup
# guard at the top of send_message_stream) so one question can't bill two full
# pipeline runs. Keyed per conversation: other conversations stream freely in
# parallel. This is distinct from `_inflight_pipelines` (a GC-keepalive set for
# detached tasks); both can hold the same task.
_active_runs: dict[str, _ActiveRun] = {}


def _run_is_live(run: _ActiveRun, now: float | None = None) -> bool:
    """Same liveness rule as the dedup guard: an unbound reservation counts
    until it goes stale; a bound one until its task is done. A paused run
    (agent_question / ask_user) has no entry at all, so it never counts."""
    if run.task is None:
        return (now if now is not None else time.monotonic()) - run.reserved_at <= _RESERVATION_STALE_S
    return not run.task.done()


def _user_inflight_runs(user_id: str, exclude_conversation_id: str) -> list[str]:
    """Conversation ids of the user's OTHER live runs — including runs detached
    to the background by a disconnect/Stop (they are still running and still
    billing, so they still hold a slot).

    In-process only. That is authoritative because main.py refuses
    WEB_CONCURRENCY > 1: every tab and device of a user lands on this worker.
    Synchronous, no awaits — called right after the slot is reserved, so two
    sends arriving in the same tick each see the other (at worst both refused,
    never both admitted past the cap).
    """
    now = time.monotonic()
    return [
        cid
        for cid, run in list(_active_runs.items())
        if cid != exclude_conversation_id
        and run.user_id == user_id
        and _run_is_live(run, now)
    ]


def conversation_run_active(conversation_id: str) -> bool:
    """Whether this conversation has a live run in this process — the truth the
    messages list hands the client so a placeholder whose run died with a
    restart stops showing «ريحان يفكّر». Authoritative for the same reason
    as _user_inflight_runs (single worker)."""
    run = _active_runs.get(conversation_id)
    return run is not None and _run_is_live(run)


def _user_inflight_count(user_id: str, exclude_conversation_id: str) -> int:
    return len(_user_inflight_runs(user_id, exclude_conversation_id))


# Parallel-limit copy (Latin digits only). The upgrade pitch names «القصوى»,
# the only purchasable plan with more than one concurrent run.
_PARALLEL_UPGRADE_PLAN = "max"
_PARALLEL_UPGRADE_CAP = 5


class _ParallelLimitReached(Exception):
    """Raised inside the gate block when k + 1 > the plan's max_parallel_runs."""

    def __init__(self, cap: int, plan_id: str | None, running: list[str]) -> None:
        super().__init__(f"parallel_limit: {len(running)}/{cap}")
        self.cap = cap
        self.plan_id = plan_id
        self.running = running

    def to_event_payload(self) -> dict:
        if self.cap <= 1:
            detail = (
                "يمكنك تشغيل محادثة واحدة في الوقت نفسه. "
                "تتيح باقة «القصوى» حتى 5 محادثات متزامنة."
            )
        else:
            detail = f"وصلت إلى الحدّ الأقصى ({self.cap} محادثات جارية). انتظر اكتمال إحداها."
        return {
            "detail": detail,
            "limit": self.cap,
            "running": len(self.running),
            "running_conversation_ids": list(self.running),
            "upgrade_plan": (
                _PARALLEL_UPGRADE_PLAN if self.cap < _PARALLEL_UPGRADE_CAP else None
            ),
        }


def _is_valid_uuid(value: str) -> bool:
    """Cheap pre-flight UUID syntax check.

    The frontend can briefly hold an optimistic placeholder id like
    ``optimistic-1779397580677`` for a conversation that hasn't been
    persisted yet. If that placeholder leaks into a request URL, passing it
    straight to Supabase produces a ``invalid input syntax for type uuid``
    error that bubbles up as 500 and trips the SSE retry loop in
    ``frontend/hooks/use-chat.ts`` (the user sees «فشل الاتصال بعد عدة
    محاولات»).

    Validating up front lets us return a clean 404 (non-retryable) and keep
    the error surface honest — the conversation genuinely doesn't exist.
    """
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def verify_conversation_ownership(
    supabase: SupabaseClient,
    conversation_id: str,
    user_id: str,
) -> dict:
    """Verify conversation exists and belongs to user. Returns conversation row."""
    if not _is_valid_uuid(conversation_id):
        # Optimistic placeholder or malformed id — treat as "not found" so the
        # frontend gets a non-retryable 404 with a clean Arabic detail string.
        raise LunaHTTPException(
            status_code=404,
            code=ErrorCode.CONV_NOT_FOUND,
            detail="المحادثة غير موجودة",
        )
    try:
        result = (
            supabase.table("conversations")
            .select("*")
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .is_("deleted_at", "null")
            .maybe_single()
            .execute()
        )
    except Exception as e:
        logger.exception("Error verifying conversation: %s", e)
        raise LunaHTTPException(status_code=500, code=ErrorCode.INTERNAL_ERROR, detail="حدث خطأ داخلي")

    if result is None or result.data is None:
        raise LunaHTTPException(status_code=404, code=ErrorCode.CONV_NOT_FOUND, detail="المحادثة غير موجودة")

    return result.data


def verify_conversation_read_access(
    supabase: SupabaseClient,
    conversation_id: str,
    user_id: str,
) -> dict:
    """READ-ONLY gate: ownership, OR one of the shared demo conversations.

    ⚠ Never call this from a write path. ``verify_conversation_ownership`` is
    the gate for POST/PATCH/DELETE — sending a message, uploading an
    attachment, importing a blog into a conversation — and it is deliberately
    left strict so a non-owner is still refused everywhere in the demos. This
    variant exists only so ``list_messages`` can render the tours' transcripts.

    The relaxation is keyed on the hardcoded ``demo_service.DEMO_CONVERSATIONS``
    ids alone, each shared with this viewer (``demo_shared_with`` — the rollout
    switch); the row must still exist and still be un-deleted.
    """
    if not demo_shared_with(conversation_id, user_id):
        return verify_conversation_ownership(supabase, conversation_id, user_id)

    try:
        result = (
            supabase.table("conversations")
            .select("*")
            .eq("conversation_id", conversation_id)
            .is_("deleted_at", "null")
            .maybe_single()
            .execute()
        )
    except Exception as e:
        logger.exception("Error loading demo conversation: %s", e)
        raise LunaHTTPException(status_code=500, code=ErrorCode.INTERNAL_ERROR, detail="حدث خطأ داخلي")

    if result is None or result.data is None:
        raise LunaHTTPException(status_code=404, code=ErrorCode.CONV_NOT_FOUND, detail="المحادثة غير موجودة")

    return result.data


def list_messages(
    supabase: SupabaseClient,
    auth_id: str,
    conversation_id: str,
    *,
    limit: int = 50,
    before: Optional[str] = None,
) -> dict:
    """Paginated message list with ownership check. Newest first.

    Read path — so it goes through ``verify_conversation_read_access``, which
    is ownership plus the shared demo conversations. Sending a message still
    goes through the strict ``verify_conversation_ownership``.
    """
    user_id = get_user_id(supabase, auth_id)
    # ``verify_conversation_ownership`` already short-circuits on invalid UUID
    # via the _is_valid_uuid pre-flight, so the optimistic-placeholder case
    # is handled here transparently.
    verify_conversation_read_access(supabase, conversation_id, user_id)

    limit = max(1, min(limit, 100))

    try:
        query = (
            supabase.table("messages")
            .select("*", count="exact")
            .eq("conversation_id", conversation_id)
            .order("created_at", desc=True)
            .limit(limit + 1)  # Fetch one extra to check has_more
        )

        if before:
            # Cursor: get messages created before the cursor message
            cursor_result = (
                supabase.table("messages")
                .select("created_at")
                .eq("message_id", before)
                .maybe_single()
                .execute()
            )
            if cursor_result and cursor_result.data:
                query = query.lt("created_at", cursor_result.data["created_at"])

        result = query.execute()
    except Exception as e:
        logger.exception("Error listing messages: %s", e)
        raise LunaHTTPException(status_code=500, code=ErrorCode.MSG_LIST_FAILED, detail="حدث خطأ أثناء جلب الرسائل")

    messages = result.data or []
    has_more = len(messages) > limit
    if has_more:
        messages = messages[:limit]

    # Load attachments for each message
    message_ids = [m["message_id"] for m in messages]
    attachments_map: dict[str, list] = {}

    if message_ids:
        try:
            # ``document_id`` is a workspace_items.item_id (FK re-pointed from
            # case_documents in migration 088); embed the item for the chip's
            # title/kind. ``filename`` keeps its legacy key name for the
            # frontend Attachment type.
            att_result = (
                supabase.table("message_attachments")
                .select("*, workspace_items(title, kind, metadata)")
                .in_("message_id", message_ids)
                .execute()
            )
            for att in (att_result.data or []):
                mid = att["message_id"]
                wi = att.get("workspace_items", {}) or {}
                attachments_map.setdefault(mid, []).append({
                    "id": att["id"],
                    "document_id": att["document_id"],
                    "attachment_type": att.get("attachment_type") or "file",
                    "filename": wi.get("title", ""),
                    "file_size": None,
                    "kind": wi.get("kind", "attachment"),
                })
        except Exception as e:
            logger.warning("Error loading attachments: %s", e)

    # Enrich messages with attachments
    enriched = []
    for m in messages:
        enriched.append({
            "message_id": m["message_id"],
            "conversation_id": m["conversation_id"],
            "role": m["role"],
            "content": m.get("content", ""),
            "model": m.get("model"),
            "attachments": attachments_map.get(m["message_id"], []),
            "metadata": m.get("metadata") or {},
            "created_at": m["created_at"],
            # Window B Tasks 5–7: pass the persisted linkage through to the UI
            # so a refresh / scroll-load still shows the source chip and the
            # clickable [n] citations on prior assistant messages.
            "artifact_ids": m.get("artifact_ids"),
            "referenced_item_ids": m.get("referenced_item_ids"),
        })

    return {
        "messages": enriched,
        "has_more": has_more,
    }


# ── Module-level sync helpers for run_db wraps ────────────────────────────────
# Each wraps a single Supabase operation so it can be dispatched off the event
# loop via `await run_db(helper, supabase, ...)`. Keeping them as named
# functions (rather than lambdas) makes stack traces readable and satisfies
# the run_db pattern that passes fn + args.

def _is_duplicate_key(exc: Exception) -> bool:
    """Did this insert already land on an earlier, timed-out attempt?

    Message ids are generated client-side, so retrying a write that actually
    succeeded (only its response was lost) collides with ``messages_pkey``. That
    collision is proof of success, not a failure.

    Matched on text because postgrest-py raises a generic APIError whose shape
    has changed between versions — same reasoning as
    ``payment_service._is_unique_violation``.
    """
    text = str(exc).lower()
    return "23505" in text or "duplicate key" in text or "already exists" in text


def _insert_turn_rows(
    supabase: SupabaseClient,
    user_msg_id: str,
    assistant_msg_id: str,
    conversation_id: str,
    content: str,
    user_created_at: str,
    assistant_created_at: str,
) -> None:
    """Insert the user message AND the assistant placeholder in ONE statement.

    Why not two inserts: as a sequential pair, a transport failure on the second
    left the user row committed with no assistant row — a turn no pipeline ever
    ran and nothing could ever retry. Forensics found 31 such orphans between
    2026-03-13 and 2026-08-10 (~3.7% of all user messages, hitting brand-new
    conversations and follow-ups at the same rate, so not user-triggered). Each
    one stranded a question in the thread forever and then reached the NEXT
    request's history as a second consecutive user message — precisely the
    failure the quota gate above was restructured to prevent.

    A multi-row PostgREST insert is a single statement, so it is all-or-nothing:
    either the turn exists or nothing was written and the send can be retried
    cleanly. That atomicity is also what makes this safe to hand to
    ``run_db_retry`` — there is no partial state for a second attempt to trip on,
    and the only way a retry can fail is the duplicate-key that means it worked.

    Timestamps are explicit and derived from ONE clock read because both rows
    would otherwise share the statement's ``now()`` and tie. Every reader here
    orders by ``created_at`` (history builder, list_messages, the memory agents),
    and a tie lets the placeholder sort ahead of the question it answers.
    """
    try:
        supabase.table("messages").insert([
            {
                "message_id": user_msg_id,
                "conversation_id": conversation_id,
                "role": "user",
                "content": content,
                "created_at": user_created_at,
            },
            {
                "message_id": assistant_msg_id,
                "conversation_id": conversation_id,
                "role": "assistant",
                "content": "",
                "model": "ريحان",
                "created_at": assistant_created_at,
            },
        ]).execute()
    except Exception as e:  # noqa: BLE001
        if _is_duplicate_key(e):
            return  # a prior attempt landed; only its response was lost
        raise


def _insert_extra_usage_message(
    supabase: SupabaseClient,
    message_id: str,
    user_id: str,
    period: str,
) -> None:
    """Tag the USER message the quota gate admitted on extra usage (migration
    240, ``extra_usage_messages``). Its llm_calls — which carry this id as
    ``message_id`` — are then billed to the extra balance and leave the
    session / weekly windows (240's get_user_usage_windows).

    Idempotent for ``run_db_retry``: the id is the PK, so the only way a retry
    can fail is the duplicate key that means the first attempt landed."""
    try:
        supabase.table("extra_usage_messages").insert({
            "message_id": message_id,
            "user_id": user_id,
            "period": period,
        }).execute()
    except Exception as e:  # noqa: BLE001
        if _is_duplicate_key(e):
            return
        raise


def _insert_unsent_message(
    supabase: SupabaseClient,
    row: dict,
) -> None:
    """Record a send the quota gate refused (migration 135).

    Deliberately writes to `unsent_messages`, NOT to `messages` — see the
    migration header. Nothing downstream reads this table, so a row here is
    invisible to conversation history, to the memory agents and to the message
    endpoint by construction rather than by filtering.
    """
    supabase.table("unsent_messages").insert(row).execute()


async def _record_unsent(
    supabase: SupabaseClient,
    *,
    user_id: str,
    conversation_id: str,
    content: str,
    reason: str,
    attachment_ids: list[str] | None,
    plan_id: str | None = None,
    meter: str | None = None,
    period: str | None = None,
    used: float | None = None,
    limit: float | None = None,
) -> None:
    """Best-effort capture of a blocked send. NEVER raises.

    This runs on the user's way out of a refused send, so it must not be able
    to change that outcome: if the insert fails the user still gets their
    `quota_exceeded` event and their composer back. Losing one analytics row is
    strictly preferable to turning a quota block into an error.
    """
    try:
        await run_db(
            _insert_unsent_message,
            supabase,
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "content": content,
                "reason": reason,
                "plan_id": plan_id,
                "meter": meter,
                "period": period,
                "used_amount": used,
                "limit_amount": limit,
                "attachment_ids": list(attachment_ids or []) or None,
            },
        )
    except Exception:  # noqa: BLE001
        logger.warning(
            "Failed to record unsent message (reason=%s, conversation=%s)",
            reason,
            conversation_id,
            exc_info=True,
        )


def _insert_attachment_links(
    supabase: SupabaseClient,
    user_msg_id: str,
    attachment_ids: list,
    user_id: str,
) -> list[str]:
    """Link workspace items to the user message (chip persistence). Returns the
    ids linked (the owned ones).

    Only items the sender owns are linked — the ids come from the client, so
    without this filter a crafted send could link (and later read the title
    of) another user's workspace item.
    """
    owned = (
        supabase.table("workspace_items")
        .select("item_id")
        .in_("item_id", [str(a) for a in attachment_ids])
        .eq("user_id", user_id)
        .is_("deleted_at", "null")
        .execute()
    )
    owned_ids = [r["item_id"] for r in (owned.data or [])]
    if not owned_ids:
        return []
    rows = [
        {"message_id": user_msg_id, "document_id": item_id}
        for item_id in owned_ids
    ]
    supabase.table("message_attachments").insert(rows).execute()
    return [str(i) for i in owned_ids]


def _attachment_page_counts(
    supabase: SupabaseClient,
    attachment_ids: list,
    user_id: Optional[str] = None,
    *,
    for_gate: bool = False,
) -> list[int]:
    """One entry per attachment this send will OCR: its page count (the
    upload-time client estimate, ``metadata.page_count``), or a 1-page floor
    when unknown. Feeds the quota gate's ``ocr_page_counts``.

    Left out, because OCR will never read them:
      * non-``attachment`` kinds — blog paste-chips and notes ride the same
        ``attachment_ids`` array;
      * attachments that already carry ``metadata.ocr_status`` — OCR attempts a
        file once (``ocr_extractor.runner``), so a re-sent file costs nothing.

    ``for_gate`` (owner, 2026-11-23): with ``OCR_TEXT_LAYER_OVERFLOW_ENABLED`` a
    PDF is never refused for OCR pages — what the budget cannot cover is read
    from its own text layer, free. So a send carrying a new PDF returns ``[]``
    (nothing for the gate to refuse); only a send of images alone, with not one
    page left, is still refused.

    A failed lookup counts one page per id — the gate must still run.

    Files in their own table (my_files_phase2.md §C4): with the read switch on
    for ``user_id`` the "attempt once" marker and the page count are read from
    ``user_files``.
    """
    if not attachment_ids:
        return []
    try:
        result = (
            supabase.table("workspace_items")
            .select(files_store.with_file_id(
                "item_id, kind, metadata", user_id=user_id, supabase=supabase,
            ))
            .in_("item_id", list(attachment_ids))
            .execute()
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("OCR page count query failed; using 1/attachment: %s", e)
        return [1] * len(attachment_ids)

    rows_by_id = {
        r.get("item_id"): r
        for r in files_store.overlay_files(
            supabase, getattr(result, "data", None) or [], user_id=user_id,
        )
    }
    counts: list[int] = []
    has_pdf = False
    for aid in attachment_ids:
        row = rows_by_id.get(aid)
        if row is not None and row.get("kind") != "attachment":
            continue  # blog import / note — no OCR
        meta = (row or {}).get("metadata") or {}
        if "ocr_status" in meta:
            continue  # already attempted — OCR never reads it again
        # a PDF already found to have no text layer can only wait for OCR pages
        has_pdf = has_pdf or (
            meta.get("mime_type") == "application/pdf" and not meta.get("ocr_no_text_layer")
        )
        try:
            pages = int(meta.get("page_count"))
        except (TypeError, ValueError):
            pages = 0
        counts.append(pages if pages > 0 else 1)  # unknown → 1-page floor
    if for_gate and has_pdf:
        from agents.memory.ocr_extractor.runner import text_layer_overflow_enabled

        if text_layer_overflow_enabled():
            return []
    return counts


def _estimate_ocr_pages(supabase: SupabaseClient, attachment_ids: list) -> int:
    """Total of :func:`_attachment_page_counts` (kept for the eval scripts)."""
    return sum(_attachment_page_counts(supabase, attachment_ids))


def _delete_message_row(supabase: SupabaseClient, message_id: str) -> None:
    supabase.table("messages").delete().eq("message_id", message_id).execute()


def _update_message_content(
    supabase: SupabaseClient,
    message_id: str,
    update_data: dict,
) -> None:
    supabase.table("messages").update(update_data).eq("message_id", message_id).execute()


def _decoded_strings(codec: Any, value: Any) -> Any:
    """Every string in a JSON-shaped value, decoded: DB rows hold no fakes."""
    if isinstance(value, str):
        return decode_text(codec, value, emit=False)
    if isinstance(value, list):
        return [_decoded_strings(codec, v) for v in value]
    if isinstance(value, dict):
        return {k: _decoded_strings(codec, v) for k, v in value.items()}
    return value


def _merged_message_metadata(
    supabase: SupabaseClient,
    message_id: str,
    patch: dict,
) -> dict:
    """Return the row's current ``metadata`` with ``patch`` merged on top.

    ``messages.metadata`` is jsonb NOT NULL default ``'{}'`` and the assistant
    placeholder is inserted without it, so today it is almost always ``{}`` —
    but the update REPLACES the whole column, so read-merge rather than assume:
    a key another writer set mid-turn must survive. Raises on a failed read; the
    caller then skips the metadata write instead of clobbering unseen keys.
    """
    resp = (
        supabase.table("messages")
        .select("metadata")
        .eq("message_id", message_id)
        .maybe_single()
        .execute()
    )
    existing = (getattr(resp, "data", None) or {}).get("metadata") if resp else None
    return {**(existing if isinstance(existing, dict) else {}), **patch}


#: The keys of one question on the ``follow_up_questions`` SSE event — the
#: client's ``FollowUpQuestion`` (frontend/lib/contracts/follow-up-questions.ts).
#: An allow-list: why_open / thread / answer / closed_by never reach the wire.
_FOLLOW_UP_QUESTION_KEYS = (
    "question_id", "message_id", "text", "kind", "priority",
    "options", "document", "seq", "status", "created_at",
    # «أسئلة الكاتب»: present on the writer's rows only.
    "asked_by", "multi", "request_id",
)
#: The waiting request on the same event, and the writer planner's progress line.
_WRITER_REQUEST_KEYS = ("request_id", "before", "asked_at", "item_id", "draft_no", "question_ids")
_DRAFT_KEYS = ("draft_thread_id", "draft_no", "based_on_item_id", "change_label")


def _follow_up_question_payload(raw: Any) -> dict | None:
    """One orchestrator question → its wire shape, or None when it has no id or
    no text. The text is REAL already (the assessor decodes before storing) —
    never decoded here."""
    if not isinstance(raw, dict):
        return None
    qid = str(raw.get("question_id") or "").strip()
    text = str(raw.get("text") or "").strip()
    if not qid or not text:
        return None
    out = {k: raw[k] for k in _FOLLOW_UP_QUESTION_KEYS if k in raw}
    out["question_id"], out["text"] = qid, text
    return out


def _touches_follow_up_questions(
    user_id: str, question_answers: Any, skipped_question_ids: Any,
) -> bool:
    """Whether a send must update ``conversation_questions`` (plan §15.4 e): it
    carries answers / skips, or the feature is on for the user (then ANY message
    parks the open questions). False = no DB call, no thread hop — today's path.
    Cheap: settings + allowlist only."""
    return (
        bool(question_answers or skipped_question_ids)
        or follow_up_questions_enabled(user_id)
        or writer_lead_enabled(user_id)
    )


def _plan_choice_dict(plan_choice: Any) -> dict:
    """``{"run_id", "option"}`` from the request's ``PlanChoice`` (or a dict as-is) —
    the orchestrator takes plain data, not a backend model."""
    if hasattr(plan_choice, "model_dump"):
        return plan_choice.model_dump()
    return dict(plan_choice)


def _update_conversation_meta(
    supabase: SupabaseClient,
    conversation_id: str,
    conv_update: dict,
) -> None:
    supabase.table("conversations").update(conv_update).eq(
        "conversation_id", conversation_id
    ).execute()


# ─────────────────────────────────────────────────────────────────────────────


async def send_message_stream(
    supabase: SupabaseClient,
    *,
    user_id: str,
    conversation_id: str,
    conv: dict,
    content: str,
    request: Request,
    attachment_ids: list[str] | None = None,
    plan_choice: Any = None,
    client_features: list[str] | None = None,
    question_answers: list[Any] | None = None,
    skipped_question_ids: list[str] | None = None,
    open_item_id: str | None = None,
    writer_choice: str | None = None,
) -> AsyncGenerator[str, None]:
    """
    Main message pipeline. Yields SSE-formatted strings.

    Ownership is verified by the caller BEFORE this generator runs.

    ``plan_choice`` (``requests.PlanChoice`` or a ``{"run_id", "option"}`` dict): a
    «بحث شامل» plan-card button, handed to the orchestrator; ``None`` for a typed
    message (the orchestrator call is then exactly today's).

    «أسئلة المتابعة» (search_assessor_threads.md §15.4): ``client_features`` is
    published to the pipeline task (``follow_up_flags`` ContextVar);
    ``question_answers`` (``requests.QuestionAnswer`` or dicts) and
    ``skipped_question_ids`` are applied to ``conversation_questions`` after the
    user message is saved and before the AI call. All None = today's call.

    ``open_item_id`` (the draft on the user's screen) and ``writer_choice``
    («اكتب مباشرة») are published for the writer planner the same way
    (``writer_lead_flags.set_writer_turn``); nothing else reads them.

    1. Save user message + assistant placeholder in ONE atomic insert
       (BEFORE AI call — crash-safe)
    3. Yield message_start event
    4. Call RAG pipeline → yield token events
    5. Yield citations event
    6. Update assistant message with full content
    7. Update conversation metadata
    8. Yield done event
    """

    # 0. In-flight dedup guard (per conversation). If a pipeline is already
    # running for THIS conversation — because the user resent after the first
    # SSE stream silently dropped, or the frontend auto-reconnect re-POSTed —
    # do NOT start a second pipeline. That would re-run the whole deep_search
    # for the same question and bill it twice (forensics: convo cb348fe6, ~2×
    # cost). Point the client at the existing in-flight assistant message and
    # return without saving a duplicate user message. The detach-to-background
    # policy keeps the first run alive, so its answer still surfaces on
    # completion. The check is keyed on conversation_id: other conversations
    # are unaffected. ``task.done()`` lets a finished-but-not-yet-cleaned slot
    # fall through (the done_callback clears it asynchronously).
    existing = _active_runs.get(conversation_id)
    if (
        existing is not None
        and existing.task is None
        and time.monotonic() - existing.reserved_at > _RESERVATION_STALE_S
    ):
        # Leaked reservation: a previous send's setup window was killed by a
        # client disconnect (CancelledError/GeneratorExit bypasses the
        # early-return cleanup) and never spawned its task. Reclaim instead of
        # locking this conversation until restart.
        _logfire.warning(
            "message.stream.stale_reservation_reclaimed",
            conversation_id=conversation_id,
            stale_assistant_message_id=existing.assistant_msg_id,
            age_s=round(time.monotonic() - existing.reserved_at, 1),
        )
        _active_runs.pop(conversation_id, None)
        existing = None
    if existing is not None and (existing.task is None or not existing.task.done()):
        _logfire.warning(
            "message.stream.duplicate_send_rejected",
            conversation_id=conversation_id,
            existing_assistant_message_id=existing.assistant_msg_id,
        )
        yield _sse_event("duplicate", {
            "assistant_message_id": existing.assistant_msg_id,
            "conversation_id": conversation_id,
            "detail": "ما زال يتم إنشاء الرد على رسالتك السابقة وسيظهر هنا حال اكتماله.",
        })
        return

    # 0b. Reserve the per-conversation in-flight slot SYNCHRONOUSLY, immediately
    # after the dedup check and before ANY await. A placeholder message_id is
    # used; the real assistant_msg_id is written into the slot once the
    # placeholder is inserted below. This closes the race: if a concurrent send
    # arrives during any of the awaits that follow (quota check, user-msg insert,
    # placeholder insert) it will see task=None and block. Every early-return
    # path between here and the task-spawn must explicitly clear the slot.
    _SLOT_PLACEHOLDER = "__reserving__"
    _active_runs[conversation_id] = _ActiveRun(
        assistant_msg_id=_SLOT_PLACEHOLDER, user_id=user_id,
    )
    # The user's OTHER live runs, counted in the same synchronous stretch as the
    # reservation (see _user_inflight_runs for why that ordering matters).
    _inflight_others = _user_inflight_runs(user_id, conversation_id)

    # 0b-bis. Automatic free trial (migration 253, owner 2026-12-16): any
    # account that may take the free trial gets it at its first message, on
    # any surface (3 days; 7 for legal / specialist / entrepreneur) — claimed
    # HERE, before the gate, so the trial's limits already apply to this
    # message. Never raises (the slot above is reserved); the
    # `free_trial_started` event goes out right after `message_start`.
    trial_started = await maybe_start_first_message_trial(
        getattr(request.app.state, "redis", None), supabase, user_id,
    )

    # 0c. Quota gate — fires once per message, BEFORE anything is persisted.
    #
    # Ordering matters and is deliberate: a blocked send writes NOTHING THE
    # THREAD CAN SEE. An earlier build saved the user row first and let the gate
    # reject afterwards, which left a permanently unanswered user message in the
    # thread — nothing ever picked it back up when the window reset, no retry
    # path could reach it (`QuotaBanner` has no retry, and `retryMessage`
    # re-sends the *content* as a new row), and `context_service` fed the orphan
    # turn into the NEXT request's history as a second consecutive user message.
    # The client re-hydrates the composer from the `quota_exceeded` event
    # instead, so nothing is lost.
    #
    # The refused text IS captured, but into `unsent_messages` (migration 135)
    # via `_record_unsent` on each block path below — a table no history
    # builder, memory agent or message endpoint queries, so it cannot reproduce
    # the orphan-turn bug. It exists to answer "what were users trying to ask
    # when they hit the wall", nothing more: nothing replays those rows, and
    # they must never be inserted into `messages` instead.
    #
    # Nothing here depends on the user message existing — the meters key off
    # user_id, and OCR projection off attachment_ids — so the gate sits cleanly
    # above the insert. Three independent meters (ocr / ord / web): if any
    # (meter, period) is over limit, emit `quota_exceeded` and end the stream
    # without spawning the pipeline.
    #
    # Parallel conversations (migration 171) ride the same gate, ahead of the
    # meters: when the user already has k >= 1 other runs live, k + 1 must fit
    # plans.max_parallel_runs for their EFFECTIVE plan (max/dev = 5, else 1),
    # or the send is refused with `parallel_limit` — same "writes nothing the
    # thread can see" rule, captured into unsent_messages. k is then passed to
    # quota.check so each limited window must also hold the points reserve.
    # k == 0 skips the cap read entirely: a lone send is exactly as before.
    #
    # OCR page budget (plan ocr_page_budget.md): the gate gets one page count per
    # file this send will OCR and refuses only when NOT ONE page can be read. A
    # file bigger than what is left is no longer refused — the OCR runner reads
    # the pages the budget allows and tells the user which. The post-OCR ledger
    # row stays the authoritative billing count. A send with a PDF is never
    # refused (2026-11-23): its pages past the budget come from its text layer.
    ocr_page_counts: list[int] = []
    if attachment_ids:
        try:
            ocr_page_counts = await run_db(
                _attachment_page_counts, supabase, attachment_ids,
                user_id=user_id, for_gate=True,
            )
        except Exception:  # noqa: BLE001
            ocr_page_counts = [1] * len(attachment_ids)
    # A passing check returns the send's deep-search gate (migration 197, plan
    # deep_search_plan_gate.md) — built from the same RPC row, handed to
    # handle_message below. The orchestrator asks it at every deep_search entry
    # point; a refusal there still saves the turn (it IS the reply).
    deep_search_gate: quota.DeepSearchGate | None = None
    try:
        if _inflight_others:
            # Fails closed exactly like the gate (QuotaUnavailable / PlanInactive
            # are handled below), so an unreadable cap never admits a run.
            _cap, _cap_plan = await quota.parallel_cap(supabase, user_id)
            if len(_inflight_others) + 1 > _cap:
                raise _ParallelLimitReached(_cap, _cap_plan, _inflight_others)
        deep_search_gate = await quota.check(
            getattr(request.app.state, "redis", None),
            supabase,
            user_id,
            ocr_page_counts=ocr_page_counts,
            needs_ord=True,
            needs_web=False,  # future skill
            inflight_runs=len(_inflight_others),
        )
    except _ParallelLimitReached as pl:
        _logfire.info(
            "message.parallel_limit",
            conversation_id=conversation_id,
            running=len(pl.running),
            limit=pl.cap,
            plan_id=pl.plan_id,
        )
        _active_runs.pop(conversation_id, None)  # release slot — task never created
        await _record_unsent(
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            reason="parallel_limit",
            attachment_ids=attachment_ids,
            plan_id=pl.plan_id,
            # Counts, not points: runs already live / the plan's cap.
            used=float(len(pl.running)),
            limit=float(pl.cap),
        )
        yield _sse_event("parallel_limit", pl.to_event_payload())
        return
    except quota.PlanInactive as pi:
        # No plan assigned (users.plan_id IS NULL) — account locked until the
        # operator activates it in Supabase. Same SSE event as quota_exceeded
        # so the existing banner renders the Arabic notice. Carries plan_id=None
        # so the frontend does NOT offer plans for sale: buying one does not
        # unlock an unactivated account.
        _logfire.info("message.plan_inactive", conversation_id=conversation_id)
        _active_runs.pop(conversation_id, None)  # release slot — task never created
        await _record_unsent(
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            reason="plan_inactive",
            attachment_ids=attachment_ids,
        )
        yield _sse_event("quota_exceeded", pi.to_event_payload())
        return
    except quota.QuotaExceeded as qe:
        _logfire.info(
            "message.quota_exceeded",
            conversation_id=conversation_id,
            meter=qe.meter,
            period=qe.period,
            used=float(qe.used),
            limit=float(qe.limit),
            plan_id=qe.plan_id,
            reason=qe.reason,  # "parallel_reserve" = points left, not enough for k+1
        )
        _active_runs.pop(conversation_id, None)  # release slot — task never created
        await _record_unsent(
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            reason="quota_exceeded",
            attachment_ids=attachment_ids,
            plan_id=qe.plan_id,
            meter=qe.meter,
            period=qe.period,
            used=float(qe.used),
            limit=float(qe.limit),
        )
        # «تجدّد رصيدك» (migration 249): out of points → push when they are
        # back. Not for the parallel reserve (points left) or OCR. Never raises.
        if qe.meter == "ord" and qe.reason == "limit":
            await quota_reset_notice_service.remember_block(
                supabase, user_id=user_id, period=qe.period, resets_at=qe.resets_at,
            )
        yield _sse_event("quota_exceeded", qe.to_event_payload())
        return
    except quota.QuotaUnavailable as qu:
        # Quota store is degraded — fail closed so we don't silently allow
        # unlimited spend. Nothing has been persisted yet, so no orphan rows.
        _logfire.warn(
            "message.quota_unavailable",
            conversation_id=conversation_id,
            meter=qu.meter,
            period=qu.period,
        )
        _active_runs.pop(conversation_id, None)  # release slot — task never created
        await _record_unsent(
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            content=content,
            reason="quota_unavailable",
            attachment_ids=attachment_ids,
            meter=qu.meter,
            period=qu.period,
        )
        yield _sse_event("error", {
            "detail": quota.QUOTA_UNAVAILABLE_AR,
            "code": "QUOTA_UNAVAILABLE",
        })
        return

    # 1. Persist the turn BEFORE the AI call (Absolute Rule #7).
    #
    # Both rows go in ONE atomic statement, retried on transport failure — see
    # _insert_turn_rows for why this is not two sequential inserts. The failure
    # mode it removes: user row committed, assistant row missing, no pipeline
    # ever spawned, and nothing in the system able to retry it.
    user_msg_id = str(uuid.uuid4())
    assistant_msg_id = str(uuid.uuid4())
    _turn_at = datetime.now(timezone.utc)
    try:
        await run_db_retry(
            _insert_turn_rows,
            supabase,
            user_msg_id,
            assistant_msg_id,
            conversation_id,
            content,
            _turn_at.isoformat(),
            (_turn_at + timedelta(milliseconds=1)).isoformat(),
        )
    except Exception as e:
        logger.exception("Error saving turn rows: %s", e)
        _active_runs.pop(conversation_id, None)  # release slot — task never created
        # The insert is all-or-nothing, so nothing was persisted: the client can
        # re-send this exact text instead of stranding a half-turn in the thread.
        yield _sse_event("error", {
            "detail": "تعذّر إرسال رسالتك. يرجى المحاولة مرة أخرى.",
        })
        return

    # 1b. Bind the reserved slot to the real assistant_msg_id now that the rows
    # exist. No await between here and the insert above, so the slot is coherent
    # before any concurrent path can re-inspect it.
    _active_runs[conversation_id] = _ActiveRun(
        assistant_msg_id=assistant_msg_id, user_id=user_id,
    )

    # 1b'. الاستخدام الإضافي (migration 240, yearly_and_extra_usage.md §3). The
    # gate admitted this send on the extra-usage balance (a session / weekly
    # limit is used up): tag the USER message — saved above, so the tag always
    # names a real row — BEFORE the pipeline starts, so every llm_calls row of
    # this turn (message_id = user_msg_id, set by handle_message's
    # collect_llm_calls) is billed to the balance. A failed tag is logged and
    # the turn goes on: the user was admitted, and the cost then lands in the
    # spent windows instead (never a lost message).
    extra_admission = getattr(deep_search_gate, "extra_usage", None)
    if extra_admission is not None:
        tagged = True
        try:
            await run_db_retry(
                _insert_extra_usage_message,
                supabase, user_msg_id, user_id, extra_admission.period,
            )
        except Exception as e:  # noqa: BLE001
            tagged = False
            logger.error(
                "extra usage tag FAILED for message=%s user=%s (turn continues; its "
                "cost lands in the used-up %s window): %s",
                user_msg_id, user_id, extra_admission.period, e,
            )
        _logfire.info(
            "message.extra_usage",
            conversation_id=conversation_id,
            user_message_id=user_msg_id,
            period=extra_admission.period,
            reason=extra_admission.reason,
            remaining_points=extra_admission.remaining_points,
            granted_points=extra_admission.granted_points,
            tagged=tagged,
        )

    # 1c. Audit is a side-effect, not part of the turn. Unguarded, a failure here
    # escaped the generator with both rows already committed — leaving an empty
    # assistant placeholder that no pipeline would ever fill, i.e. the same dead
    # turn by a different door.
    try:
        await run_db(
            write_audit_log,
            supabase,
            user_id=user_id,
            action="create",
            resource_type="message",
            resource_id=user_msg_id,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Audit log write failed for message %s: %s", user_msg_id, e)

    # 1d. Link attachments to user message (if any)
    linked_attachment_ids: list[str] = []
    if attachment_ids:
        try:
            linked_attachment_ids = await run_db(
                _insert_attachment_links,
                supabase, user_msg_id, attachment_ids, user_id,
            ) or []
        except Exception as e:
            logger.warning("Error linking attachments: %s", e)

    # 1e. «أسئلة المتابعة» (search_assessor_threads.md §15.4 e, D27/D28/D33). The
    # user message is saved above (Absolute Rule 7); record what it did to the
    # conversation's questions BEFORE the AI call, so this turn's assessor and
    # router already see the answers: answered rows → answered (answer +
    # answer_message_id = this message), every other open row → pending. No DB
    # call when nothing was answered / skipped and the feature is off for the
    # user. Never fails the send.
    # Published to the writer planner only once stored: when the write fails, the
    # message is read as typed text and no answer is lost.
    answered_question_ids: list[str] = []
    if _touches_follow_up_questions(user_id, question_answers, skipped_question_ids):
        try:
            await run_db(
                question_service.record_answers,
                supabase,
                conversation_id=conversation_id,
                user_id=user_id,
                answer_message_id=user_msg_id,
                answers=question_answers,
                skipped_question_ids=skipped_question_ids,
                attached_ids=linked_attachment_ids,
            )
            answered_question_ids = [
                str(a["question_id"] if isinstance(a, dict) else a.question_id) for a in question_answers or []
            ]
            if writer_choice == WRITE_NOW:
                # They name the request to go on with when it is not the last one.
                answered_question_ids += list(skipped_question_ids or [])
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "follow-up questions: recording answers failed for message %s (%s)",
                user_msg_id, type(e).__name__,
            )

    # 2. Build the turn's identifier-masking codec (وضع السرية) ONCE. This single
    # instance serves BOTH the pipeline (passed to handle_message, which publishes
    # it on a ContextVar for history-encode + workspace_items publisher-decode)
    # AND this relay's SSE stream-decode + persist-decode below. build_turn_codec
    # is resilient — a failure degrades to an empty passthrough codec. The mapping
    # table is loaded even when masking is disabled: decode is always-on, so a
    # paused run captured while masking was ON still decodes after a later OFF.
    codec = await run_db(build_turn_codec, supabase, user_id)

    # 3. Yield message_start
    yield _sse_event("message_start", {
        "user_message_id": user_msg_id,
        "assistant_message_id": assistant_msg_id,
        "conversation_id": conversation_id,
    })
    if trial_started is not None:
        # Additive: older clients drop the unknown event name.
        yield _sse_event("free_trial_started", trial_started)
    # 3b. (240) the composer notice «رسائلك الآن من الاستخدام الإضافي» — right
    # after message_start, so a client always knows the turn first. Additive:
    # a client that does not know the event ignores it.
    if extra_admission is not None:
        yield _sse_event("extra_usage", extra_admission.to_event_payload())

    # ── message.stream span ────────────────────────────────────────────────
    # Wraps the SSE consumer loop + pipeline_task lifecycle. Tagged with
    # conversation_id + both message ids so the Logfire trace tree for one
    # turn (router.classify → dispatch.specialist → … → SSE drain) is
    # filterable end-to-end on conversation_id alone.
    #
    # Cancellation source is recorded as the ``outcome`` attribute set in the
    # finally block — it surfaces *why* pipeline_task.cancel() fired (the
    # smoking-gun bug from convo-1 forensics). Possible values:
    #   completed              — pipeline finished naturally, sentinel drained.
    #   client_disconnect      — request.is_disconnected() flipped True.
    #   stream_cancelled       — asyncio.CancelledError raised in the consumer
    #                            (usually Railway gateway timeout, occasionally
    #                            a hard-kill from upstream).
    #   error                  — unhandled exception escaped the consumer.
    full_content = ""
    paused = False
    _stream_outcome = "unknown"
    _disconnect_detected = False
    _turn_started_at = time.monotonic()  # web push: «إجابتك جاهزة» only for long / detached turns
    # PII note: user_id intentionally NOT propagated here. The pre-existing
    # router.classify + dispatch.specialist spans (which DO carry user_id)
    # cover the per-turn user identity; downstream spans pivot by
    # conversation_id alone to keep user_id off ~10× more span surfaces.
    _stream_span = _logfire.span(
        "message.stream",
        conversation_id=conversation_id,
        user_message_id=user_msg_id,
        assistant_message_id=assistant_msg_id,
        case_id=conv.get("case_id"),
        attachment_count=len(attachment_ids or []),
    )
    _stream_span.__enter__()

    queue: asyncio.Queue[str | None] = asyncio.Queue()

    async def heartbeat_producer() -> None:
        """Send heartbeat every 15s to keep Railway proxy alive."""
        try:
            while True:
                await asyncio.sleep(15)
                await queue.put(_sse_event("heartbeat", {}))
        except asyncio.CancelledError:
            pass

    # Window B Tasks 5–7: capture every workspace_item produced by this turn
    # (and every prior card the planner pointed back to via build_artifact=False)
    # so we can write them onto the messages row at `done` time AND echo them
    # on the outgoing `done` SSE event. Without this, MessageBubble's
    # `hasArtifacts` gate (frontend/components/chat/MessageBubble.tsx:105)
    # never flips True and the inline source chip + clickable [n] citations
    # stay dark for every assistant message.
    captured_artifact_ids: list[str] = []
    captured_referenced_ids: list[str] = []
    # Next-step chips (plan next_step_suggestions.md §3.6) — DECODED items from
    # the turn's `next_steps` event, persisted to messages.metadata.next_steps at
    # `done`. Key is `next_steps`, never `suggestions` (= agent_question chips).
    captured_next_steps: list[dict] = []
    # Unified responder follow-up question (plan unified_responder.md §6.4 /
    # D10) — DECODED text from the turn's `follow_up` event, persisted to
    # messages.metadata.follow_up_question (+ question_basis) at `done` in the
    # same merged patch as next_steps. None = the turn asked nothing.
    captured_follow_up: dict | None = None
    # «القوالب المستخدمة في الكتابة» — the writer's `templates_used` event,
    # persisted to messages.metadata.templates_used at `done`. None = the turn
    # drafted nothing; [] = a draft built without a template (still persisted,
    # so the chat line can say «لم يُستخدم قالب» after a reload).
    captured_templates_used: list[dict] | None = None
    # Server-only `reply_metadata` (artifact_analyzer): merged into
    # messages.metadata at `done`, decoded, never sent to the client.
    captured_reply_metadata: dict = {}
    # OCR page-budget notices (ocr_page_budget.md D8b): «استخرجنا 100 صفحة من
    # أصل …» — from the `ocr_progress` (phase done) event, persisted to
    # messages.metadata.ocr_notices at `done`.
    captured_ocr_notices: list[str] = []
    # «أسئلة المتابعة» (search_assessor_threads.md §15.4 c) — `[{question_id,
    # text}]` from the turn's `follow_up_questions` event, persisted to
    # messages.metadata.follow_up_questions at `done` (same merged patch as
    # next_steps). The rows themselves live in conversation_questions.
    captured_follow_up_questions: list[dict] = []
    # The reply went out before its questions were ready (the ceiling path):
    # metadata.follow_up_questions_pending = true; the client polls GET …/questions.
    captured_follow_up_questions_pending = False

    async def pipeline_producer() -> None:
        """Run agent pipeline and put SSE events on the queue."""
        nonlocal full_content, paused, captured_templates_used, captured_follow_up
        nonlocal captured_follow_up_questions_pending
        # وضع السرية: buffered stream-decode of assistant text deltas. A fake can
        # split across SSE chunks, so the decoder holds back digit-run tails and
        # flushes on the first non-run char or at finalize(). full_content keeps
        # the RAW (encoded) pipeline text — it is decoded once at persist time.
        # Only `token` events pass through the decoder; every other SSE event
        # (heartbeat/status/citation/workspace/ask_user/…) is relayed untouched.
        stream_decoder = StreamDecoder(codec)
        try:
            _turn_limit_s = get_settings().LUNA_PIPELINE_TIMEOUT_S
            async with asyncio.timeout(_turn_limit_s) as _turn_timeout:
                # Inside this task, so the pipeline and its tasks see it: the «بحث
                # شامل» plan run lifts it to LUNA_EXTENDED_TIMEOUT_S, its merge
                # budgets from what is left (agents/utils/turn_deadline.py).
                turn_deadline.bind(_turn_timeout, limit_s=_turn_limit_s)
                async for event in handle_message(
                    question=content,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    supabase=supabase,
                    case_id=conv.get("case_id"),
                    user_message_id=user_msg_id,
                    assistant_message_id=assistant_msg_id,
                    codec=codec,
                    deep_search_gate=deep_search_gate,
                    # «بحث شامل» plan-card button only — a typed message passes
                    # nothing, so its call is exactly today's.
                    **({"plan_choice": _plan_choice_dict(plan_choice)} if plan_choice is not None else {}),
                ):
                    event_type = event.get("type")

                    if event_type == "token":
                        text = event.get("text", "")
                        full_content += text  # RAW/encoded — decoded at persist
                        decoded_piece = stream_decoder.feed(text)
                        if decoded_piece:
                            await queue.put(_sse_event("token", {"text": decoded_piece}))

                    elif event_type == "agent_selected":
                        await queue.put(_sse_event("agent_selected", {
                            "agent_family": event["agent_family"],
                        }))

                    elif event_type == "agent_run_started":
                        await queue.put(_sse_event("agent_run_started", {
                            "agent_family": event["agent_family"],
                            "subtype": event.get("subtype"),
                        }))

                    elif event_type == "agent_run_finished":
                        await queue.put(_sse_event("agent_run_finished", {
                            "agent_family": event["agent_family"],
                        }))

                    elif event_type == "workspace_item_created":
                        item_id = event.get("item_id")
                        # Capture for the messages.artifact_ids write at done time.
                        # Skip None / duplicates defensively — the orchestrator emits
                        # one event per publish, but a future retry path could emit
                        # twice and we don't want duplicate uuids in the array.
                        if item_id and item_id not in captured_artifact_ids:
                            if event.get("primary"):
                                # «بحث شامل»: the merged answer is the turn's primary
                                # item (its citation target) though it is created last.
                                captured_artifact_ids.insert(0, item_id)
                            else:
                                captured_artifact_ids.append(item_id)
                        payload = {
                            "item_id": item_id,
                            "kind": event.get("kind"),
                            "title": event.get("title", ""),
                            "created_by": event.get("created_by"),
                        }
                        if event.get("subtype") is not None:
                            payload["subtype"] = event["subtype"]
                        payload.update({k: event[k] for k in _DRAFT_KEYS if event.get(k) is not None})
                        await queue.put(_sse_event("workspace_item_created", payload))

                    elif event_type == "workspace_item_updated":
                        updated_id = event.get("item_id")
                        # Capture for the messages.artifact_ids write at done time.
                        # The artifact-editor tool edits an existing item in place
                        # (§7) and emits this event instead of workspace_item_created.
                        # That edited item must still reach messages.artifact_ids so
                        # _load_wi_provenance tags THIS edit turn — otherwise a
                        # "refine the last artifact" follow-up routes provenance-blind.
                        # Same defensive guard as the created branch: skip None /
                        # duplicates (a future retry could emit twice).
                        if updated_id and updated_id not in captured_artifact_ids:
                            captured_artifact_ids.append(updated_id)
                        await queue.put(_sse_event("workspace_item_updated", {
                            "item_id": updated_id,
                            # An earlier draft the user asked to see again.
                            **({"open": True} if event.get("open") else {}),
                        }))

                    elif event_type == "writer_progress":
                        await queue.put(_sse_event("writer_progress", {
                            "phase": event.get("phase"),
                            **({"draft_no": event["draft_no"]} if event.get("draft_no") else {}),
                        }))

                    elif event_type == "workspace_item_locked":
                        await queue.put(_sse_event("workspace_item_locked", {
                            "item_id": event.get("item_id"),
                            "locked_until": event.get("locked_until"),
                        }))

                    elif event_type == "workspace_item_unlocked":
                        await queue.put(_sse_event("workspace_item_unlocked", {
                            "item_id": event.get("item_id"),
                        }))

                    elif event_type == "referenced_existing_item":
                        # Phase E (§3.5 / §6.3): planner responder identified a
                        # prior artifact that covers the current question — no new
                        # card is published. Frontend highlights / chips the
                        # existing card by item_id.
                        ref_id = event.get("item_id")
                        if ref_id and ref_id not in captured_referenced_ids:
                            captured_referenced_ids.append(ref_id)
                        await queue.put(_sse_event("referenced_existing_item", {
                            "item_id": ref_id,
                        }))

                    elif event_type == "ocr_progress":
                        # «ريحان يستخرج المستندات» while OCR runs, then the
                        # page-budget notices. Static Arabic built from page
                        # numbers and the user's own filename — store-real, no
                        # decode. Unknown to older clients (ignored).
                        notices = [
                            str(n) for n in (event.get("notices") or []) if str(n).strip()
                        ]
                        if notices:
                            captured_ocr_notices[:] = notices
                        progress = {
                            "phase": event.get("phase", ""),
                            "notices": notices,
                        }
                        # Which pre-router stage runs (extended_search.md D34):
                        # extracting / summarizing / arranging / organizing /
                        # threads. Older clients read only the phase.
                        if event.get("stage"):
                            progress["stage"] = str(event["stage"])
                        await queue.put(_sse_event("ocr_progress", progress))

                    elif event_type == "status":
                        # Never relayed. The executor loops narrate onto
                        # `status`: reranker internals AND every sub-query the
                        # expanders wrote («بحث في السوابق القضائية: …»). The
                        # sub-queries are the search logic itself — shown in the
                        # «بحث عميق» window they let anyone reverse-engineer it
                        # (owner, 2026-10-26). Progress reaches the client via
                        # `agent_progress` (static stage labels + counts) only.
                        pass

                    elif event_type == "agent_progress":
                        # deep_search live progress bar (planning → searching →
                        # aggregating → writing → done). Stage labels + counts
                        # are static Arabic strings built in the orchestrator —
                        # never LLM output of encoded input — so no decode
                        # needed. `data` is restricted to the display keys the
                        # frontend consumes; internal keys (e.g. phase names)
                        # stay off the wire.
                        raw_data = event.get("data", {}) or {}
                        await queue.put(_sse_event("agent_progress", {
                            "stage": event.get("stage", ""),
                            "text": event.get("text", ""),
                            "data": {
                                k: raw_data[k]
                                # `searches` = {total, done}: «بحث شامل»'s parallel
                                # searches (absent on an ordinary deep search).
                                for k in ("sources", "queries", "elapsed_s", "searches")
                                if k in raw_data
                            },
                        }))

                    elif event_type == "deep_search_gated":
                        # The plan gate refused a deep search (migration 197).
                        # The Arabic reply already went out as `token`s and is
                        # persisted at `done` like any reply — this only tells
                        # the client to offer the upgrade. Static server copy, no
                        # decode. NEVER `quota_exceeded`: both clients read that
                        # as "nothing was saved" and drop the user's message.
                        # Shipped app builds ignore the unknown event name.
                        await queue.put(_sse_event("deep_search_gated", {
                            k: event.get(k)
                            for k in (
                                "reason", "plan_id", "upgrade_options",
                                "resets_at", "message_ar",
                            )
                        }))

                    elif event_type == "ask_user":
                        await queue.put(_sse_event("ask_user", {
                            "question": event.get("question", ""),
                        }))

                    elif event_type == "agent_question":
                        # Planner paused — the question was already inserted as an
                        # assistant message by the orchestrator via _record_deferred.
                        # Mark the stream as paused so we skip writing an empty
                        # assistant placeholder on the subsequent 'done' event.
                        paused = True
                        # وضع السرية: the question was generated from ENCODED
                        # planner input and can carry fakes. Decode before it
                        # reaches the user's screen (store-real applies to the
                        # matching messages row too — decoded in _record_deferred).
                        # «بحث شامل» plan card: its text was decoded once already
                        # (record_extended_pause stores and returns it real), and
                        # only this pause names its reason on the event — every
                        # other pause relays exactly today's payload.
                        is_plan_card = event.get("pause_reason") == "extended_plan"
                        question_payload = {
                            "run_id": event.get("run_id", ""),
                            "question": (
                                event.get("question", "") if is_plan_card
                                else decode_text(codec, event.get("question", ""), emit=True)
                            ),
                            "suggestions": event.get("suggestions", []),
                        }
                        if is_plan_card:
                            question_payload["pause_reason"] = "extended_plan"
                        await queue.put(_sse_event("agent_question", question_payload))

                    elif event_type == "reply_metadata":
                        captured_reply_metadata.update(
                            _decoded_strings(codec, event.get("metadata") or {})
                        )

                    elif event_type == "next_steps":
                        # وضع السرية: chips were generated from ENCODED input and
                        # can carry fakes in label/prompt — decode before the SSE
                        # AND before persist (store-real), same as agent_question.
                        items: list[dict] = []
                        for raw in event.get("items") or []:
                            if not isinstance(raw, dict):
                                continue
                            items.append({
                                "kind": raw.get("kind", ""),
                                "label": decode_text(codec, raw.get("label", ""), emit=True),
                                "prompt": decode_text(codec, raw.get("prompt", ""), emit=True),
                            })
                        if items:
                            captured_next_steps[:] = items
                            # The orchestrator emits chips after the LAST token,
                            # so flush any decode-buffer tail now — otherwise it
                            # would surface as a token AFTER the chips (finalize
                            # is idempotent; `done` below flushes "" then).
                            tail = stream_decoder.finalize()
                            if tail:
                                await queue.put(_sse_event("token", {"text": tail}))
                            await queue.put(_sse_event("next_steps", {"items": items}))

                    elif event_type == "follow_up":
                        # وضع السرية: the question was generated from ENCODED
                        # input — decode it like the next_steps chips (it is
                        # also the bubble's last paragraph, already decoded on
                        # the token stream). question_basis is internal: decoded
                        # and persisted, never forwarded to the client.
                        question = decode_text(
                            codec, str(event.get("question") or ""), emit=True
                        ).strip()
                        if question:
                            basis_raw = event.get("basis")
                            basis = (
                                decode_text(codec, str(basis_raw), emit=False).strip()
                                if basis_raw
                                else ""
                            )
                            captured_follow_up = {
                                "follow_up_question": question,
                                "question_basis": basis or None,
                            }
                            # Emitted after the LAST token: flush the decode tail
                            # first so no token trails the event (as next_steps).
                            tail = stream_decoder.finalize()
                            if tail:
                                await queue.put(_sse_event("token", {"text": tail}))
                            # Forwarded for future clients; web
                            # (toTypedSSEEvent / use-chat switch) and mobile
                            # (run-send default branch) ignore unknown events.
                            await queue.put(_sse_event("follow_up", {"question": question}))

                    elif event_type == "follow_up_questions":
                        # «أسئلة المتابعة» under the reply (plan §15.4 c). The
                        # rows were stored REAL by the assessor — no decode. Keys
                        # are allow-listed (never why_open / thread / answer).
                        questions = [
                            q for q in (
                                _follow_up_question_payload(raw)
                                for raw in (event.get("questions") or [])
                            ) if q is not None
                        ]
                        if questions:
                            captured_follow_up_questions[:] = [
                                {
                                    "question_id": q["question_id"], "text": q["text"],
                                    # Who is waiting for it, not who first asked it.
                                    **({"asked_by": "writer"} if event.get("writer_request") else {}),
                                }
                                for q in questions
                            ]
                            # After the LAST token: flush the decode tail first
                            # so no token trails the event (as next_steps).
                            tail = stream_decoder.finalize()
                            if tail:
                                await queue.put(_sse_event("token", {"text": tail}))
                            await queue.put(_sse_event("follow_up_questions", {
                                "message_id": str(event.get("message_id") or assistant_msg_id),
                                "questions": questions,
                                **({"writer_request": {
                                    k: request_info.get(k) for k in _WRITER_REQUEST_KEYS
                                }} if (request_info := event.get("writer_request")) else {}),
                            }))

                    elif event_type == "follow_up_questions_pending":
                        # Past the ceiling: the reply goes out now and the client
                        # polls GET …/questions?message_id= until they land.
                        captured_follow_up_questions_pending = True
                        tail = stream_decoder.finalize()
                        if tail:
                            await queue.put(_sse_event("token", {"text": tail}))
                        await queue.put(_sse_event("follow_up_questions_pending", {
                            "message_id": str(event.get("message_id") or assistant_msg_id),
                        }))

                    elif event_type == "templates_used":
                        # Titles come from template rows / repo files (store-real),
                        # never from LLM text — no decode needed.
                        used = [
                            u for u in (event.get("items") or [])
                            if isinstance(u, dict) and u.get("template_id")
                        ]
                        captured_templates_used = used
                        await queue.put(_sse_event("templates_used", {"items": used}))

                    elif event_type == "agent_resumed":
                        await queue.put(_sse_event("agent_resumed", {
                            "run_id": event.get("run_id", ""),
                            "agent_family": event.get("agent_family", ""),
                        }))

                    elif event_type == "done":
                        # وضع السرية: flush any decode-buffer tail held back mid-
                        # stream as a final token, then emit decode counters.
                        tail = stream_decoder.finalize()
                        if tail:
                            await queue.put(_sse_event("token", {"text": tail}))
                        emit_decode_telemetry(
                            stream_decoder.restored_count, stream_decoder.tripwires
                        )

                        usage = event.get("usage", {})

                        # 5. Update assistant message with full content.
                        # Skip when the stream ended as a pause (agent_question event
                        # was emitted): the question row was already inserted by the
                        # orchestrator and the placeholder we created here is empty.
                        if paused:
                            # Delete the empty placeholder we created above — the
                            # real question message was inserted by _record_deferred.
                            try:
                                await run_db(
                                    _delete_message_row, supabase, assistant_msg_id
                                )
                            except Exception as e:
                                logger.warning(
                                    "Could not delete paused assistant placeholder: %s", e
                                )
                        else:
                            try:
                                # وضع السرية: full_content is encoded pipeline
                                # output; the stored row must hold reals. Decode
                                # once (emit=False — the SSE stream already emitted
                                # decode counters for the same text).
                                update_data: dict = {
                                    "content": decode_text(
                                        codec, full_content, emit=False
                                    )
                                }
                                if usage:
                                    update_data["prompt_tokens"] = usage.get("prompt_tokens", 0)
                                    update_data["completion_tokens"] = usage.get(
                                        "completion_tokens", 0
                                    )
                                # Window B Tasks 5–7: persist the linkage. Only
                                # write when non-empty so legacy / mock-RAG / Q&A
                                # rows keep NULL (frontend treats null === [] for
                                # gating, but NULL is the cleaner signal that "no
                                # agent run published an artifact for this turn").
                                if captured_artifact_ids:
                                    update_data["artifact_ids"] = captured_artifact_ids
                                if captured_referenced_ids:
                                    update_data["referenced_item_ids"] = captured_referenced_ids
                                # Next-step chips → metadata.next_steps, merged
                                # over the row's existing metadata (the update
                                # replaces the column). A failed read skips the
                                # chips rather than clobbering unseen keys.
                                # ONE merged patch — two separate merges would
                                # overwrite each other in update_data.
                                meta_patch: dict = {}
                                if captured_next_steps:
                                    meta_patch["next_steps"] = captured_next_steps
                                if captured_follow_up:
                                    meta_patch.update(captured_follow_up)
                                if captured_templates_used is not None:
                                    meta_patch["templates_used"] = captured_templates_used
                                if captured_ocr_notices:
                                    meta_patch["ocr_notices"] = captured_ocr_notices
                                if captured_follow_up_questions:
                                    meta_patch["follow_up_questions"] = captured_follow_up_questions
                                if captured_follow_up_questions_pending:
                                    meta_patch["follow_up_questions_pending"] = True
                                meta_patch.update(captured_reply_metadata)
                                if meta_patch:
                                    try:
                                        update_data["metadata"] = await run_db(
                                            _merged_message_metadata,
                                            supabase, assistant_msg_id,
                                            meta_patch,
                                        )
                                    except Exception:
                                        logger.warning(
                                            "message metadata read failed — "
                                            "%s not persisted", sorted(meta_patch),
                                            exc_info=True,
                                        )

                                await run_db(
                                    _update_message_content,
                                    supabase, assistant_msg_id, update_data,
                                )
                                # style_profiler (unified_responder.md §7 / P4):
                                # post-turn, fire-and-forget, AFTER the assistant
                                # row is saved. No-op unless
                                # STYLE_PROFILE_REFRESH_ENABLED + a flagged family;
                                # the profiler itself decides whether a refresh
                                # is due (every N user messages). Never raises.
                                from agents.responder.wiring import (
                                    schedule_style_refresh,
                                )

                                schedule_style_refresh(
                                    supabase, user_id, conversation_id=conversation_id
                                )
                            except Exception as e:
                                logger.exception("Error updating assistant message: %s", e)

                        # 6. Update conversation metadata
                        try:
                            now = datetime.now(timezone.utc).isoformat()

                            conv_update: dict = {
                                "updated_at": now,
                            }
                            current_count = conv.get("message_count", 0)
                            # On pause: only the user message was saved (the
                            # question row is inserted by _record_deferred
                            # separately).
                            msg_delta = 1 if paused else 2  # user + assistant
                            conv_update["message_count"] = current_count + msg_delta

                            # Auto-title from first message
                            if current_count == 0:
                                title = content[:60].strip()
                                if len(content) > 60:
                                    title += "..."
                                conv_update["title_ar"] = title

                            await run_db(
                                _update_conversation_meta,
                                supabase, conversation_id, conv_update,
                            )
                        except Exception as e:
                            logger.exception("Error updating conversation: %s", e)

                        # 7. Yield done event. Echo the captured arrays so the
                        # frontend cache injection in use-chat.ts can light up
                        # the chip + citation linking immediately, without
                        # waiting for the next messages-list refetch.
                        await queue.put(_sse_event("done", {
                            "message_id": assistant_msg_id,
                            "usage": {
                                "prompt_tokens": usage.get("prompt_tokens", 0),
                                "completion_tokens": usage.get("completion_tokens", 0),
                            },
                            "artifact_ids": captured_artifact_ids or None,
                            "referenced_item_ids": captured_referenced_ids or None,
                        }))

                        # Web push «إجابتك جاهزة» (pwa_step1.md §1D). Only when
                        # the turn was long (>20s) or the SSE consumer already
                        # left (disconnect / cancelled stream → _stream_outcome
                        # is no longer "unknown"); never for a pause (that is a
                        # question, not an answer). Fire-and-forget: sync,
                        # never raises, content-free payload.
                        if not paused and (
                            _disconnect_detected
                            or _stream_outcome != "unknown"
                            or time.monotonic() - _turn_started_at > 20
                        ):
                            push_service.schedule_turn_ready(
                                user_id, conversation_id, supabase=supabase,
                            )

        except TimeoutError:
            # Pipeline exceeded LUNA_PIPELINE_TIMEOUT_S (LUNA_EXTENDED_TIMEOUT_S
            # for a «بحث شامل» plan run, which lifts its turn). Log, update the
            # placeholder row with whatever partial content arrived, and
            # send an error SSE event so the frontend can show the Arabic
            # message. The asyncio.timeout() cancel unwinds through
            # collect_llm_calls.__exit__ → flush + quota settle by contract
            # (usage_sink.py), so all LLM calls made up to this point ARE
            # already billed — no refund needed; the timeout only stops
            # future spend.
            _logfire.error(
                "message.stream.pipeline_timeout",
                conversation_id=conversation_id,
                assistant_message_id=assistant_msg_id,
                user_message_id=user_msg_id,
                timeout_s=turn_deadline.limit_s() or get_settings().LUNA_PIPELINE_TIMEOUT_S,
                partial_chars=len(full_content),
                paused=paused,
            )
            try:
                if paused:
                    # A pause already happened but the 'done' cleanup didn't
                    # run — the question row exists; delete the empty
                    # placeholder (mirrors the paused branch in 'done' above).
                    await run_db(_delete_message_row, supabase, assistant_msg_id)
                elif full_content:
                    await run_db(
                        _update_message_content,
                        supabase,
                        assistant_msg_id,
                        {
                            # وضع السرية: decode the encoded partial before persist
                            # (store-real). The Arabic timeout note carries no PII.
                            "content": decode_text(codec, full_content, emit=False)
                            + _PIPELINE_TIMEOUT_PARTIAL_NOTE_AR,
                            "metadata": {"kind": "pipeline_timeout", "partial": True},
                        },
                    )
                else:
                    await run_db(
                        _update_message_content,
                        supabase,
                        assistant_msg_id,
                        {
                            "content": _PIPELINE_TIMEOUT_MSG_AR,
                            "metadata": {"kind": "pipeline_timeout"},
                        },
                    )
            except Exception:
                logger.warning("pipeline_timeout: placeholder cleanup failed", exc_info=True)
            await queue.put(_sse_event("error", {
                "detail": _PIPELINE_TIMEOUT_MSG_AR,
                "code": "PIPELINE_TIMEOUT",
            }))
        except Exception as e:
            logger.exception("Error in agent pipeline: %s", e)
            await queue.put(_sse_event("error", {"detail": "حدث خطأ أثناء معالجة الرسالة"}))
        finally:
            await queue.put(None)  # Sentinel: pipeline complete

    # Ownership guard: if our reservation was reclaimed as stale while setup
    # was pathologically slow (and possibly taken over by a newer send), abort
    # rather than spawn a second pipeline for the same conversation — the
    # double-billing this dedup exists to prevent.
    _slot = _active_runs.get(conversation_id)
    if _slot is None or _slot.assistant_msg_id != assistant_msg_id:
        _logfire.warning(
            "message.stream.reservation_lost_abort",
            conversation_id=conversation_id,
            assistant_message_id=assistant_msg_id,
        )
        await run_db(_delete_message_row, supabase, assistant_msg_id)
        yield _sse_event("error", {"detail": "حدث خطأ أثناء معالجة الرسالة، يرجى إعادة المحاولة"})
        return

    # «أسئلة المتابعة» (plan §15.4 d): publish whether this client shows the
    # sheet. A ContextVar is copied into a task when the task is CREATED, so it
    # is set right here — the pipeline task and everything it spawns read it
    # (follow_up_flags.client_has_follow_up_sheet). Reset straight after, with
    # no await in between: the copy is taken, and this request's own context
    # does not keep the value.
    _sheet_token = set_client_follow_up_sheet(client_features)
    _writer_token = set_writer_turn(
        client_features=client_features, open_item_id=open_item_id,
        writer_choice=writer_choice, question_ids=answered_question_ids,
    )
    try:
        heartbeat_task = asyncio.create_task(heartbeat_producer())
        pipeline_task = asyncio.create_task(pipeline_producer())
    finally:
        try:
            _sheet_token.var.reset(_sheet_token)
            _writer_token.var.reset(_writer_token)
        except Exception:  # noqa: BLE001
            pass

    # Bind the spawned task to the reserved in-flight slot and arrange cleanup.
    # The done-callback clears the slot when the pipeline finishes — whether it
    # completes while the consumer is attached OR in the background after a
    # detach — so a later send for this conversation is allowed once the run is
    # truly over. The identity guard avoids a stale callback clobbering a newer
    # run that legitimately took the slot.
    _slot.task = pipeline_task

    def _clear_active_run(_done: asyncio.Task) -> None:
        cur = _active_runs.get(conversation_id)
        if cur is not None and cur.task is _done:
            _active_runs.pop(conversation_id, None)

    pipeline_task.add_done_callback(_clear_active_run)

    try:
        while True:
            if await request.is_disconnected():
                _disconnect_detected = True
                _stream_outcome = "client_disconnect"
                logger.info("Client disconnected during streaming for conversation %s", conversation_id)
                break
            try:
                item = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue  # Re-check disconnect
            if item is None:
                _stream_outcome = "completed"
                break
            yield item
    except asyncio.CancelledError:
        _stream_outcome = "stream_cancelled"
        logger.info("SSE stream cancelled for conversation %s (client disconnect)", conversation_id)
        raise  # MUST re-raise per asyncio contract
    except Exception as e:
        _stream_outcome = "error"
        try:
            _stream_span.set_attribute("error", str(e))
            _stream_span.set_attribute("error.type", type(e).__name__)
        except Exception:
            pass
        logger.exception("Error in agent pipeline: %s", e)
        yield _sse_event("error", {"detail": "حدث خطأ أثناء معالجة الرسالة"})
    finally:
        heartbeat_task.cancel()
        # Convo-1 forensics bug #1 fix: do NOT cancel the pipeline_task when
        # the SSE consumer exits early (Railway gateway timeout, browser nav,
        # repeat-send, explicit Stop). Before this fix, the cancel cascaded
        # into in-flight LLM streams and silently dropped:
        #   (a) ~$0.05–$0.10 of LLM spend per cancelled dispatch
        #   (b) the workspace_item that the pipeline would have published
        # New behavior: detach the pipeline to a module-level registry so it
        # runs to natural completion in the background, publishes the artifact,
        # and the user sees the card on next page load.
        #
        # The smoking-gun warning event still fires because "consumer exited
        # while pipeline was still running" is itself worth alerting on —
        # frequent occurrences may indicate broken UX or under-tuned gateway
        # timeouts.
        pipeline_already_done = pipeline_task.done()
        if not pipeline_already_done:
            try:
                _stream_span.set_attribute(
                    "pipeline_task.detached_to_background", True
                )
                _logfire.warning(
                    "message.stream.pipeline_detached",
                    conversation_id=conversation_id,
                    user_message_id=user_msg_id,
                    outcome=_stream_outcome,
                    disconnect_detected=_disconnect_detected,
                )
            except Exception:
                pass
            # Module-level set keeps the task alive past this function's exit
            # and prevents Python's "Task was destroyed but it is pending"
            # warning. add_done_callback removes the reference on completion.
            _inflight_pipelines.add(pipeline_task)
            pipeline_task.add_done_callback(_inflight_pipelines.discard)
        try:
            _stream_span.set_attributes({
                "outcome": _stream_outcome,
                "disconnect_detected": _disconnect_detected,
                "pipeline_task.done_before_detach": pipeline_already_done,
                "pipeline_task.detached": not pipeline_already_done,
                "paused": paused,
                "full_content_chars": len(full_content or ""),
            })
        except Exception:
            pass
        _stream_span.__exit__(None, None, None)


def _sse_event(event_type: str, data: dict) -> str:
    """Format an SSE event string."""
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
