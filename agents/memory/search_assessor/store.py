"""Storage of assessments and thread scores (migration 238,
.claude/plans/search_assessor_threads.md §8).

- ``search_assessments`` — one row per assessed item (the report in ``search`` mode,
  the merged item in ``merge`` mode), keyed by ``item_id``. ``questions`` carry a
  ``status``: ``open`` / ``asked`` / ``answered`` / ``merged``. When a «بحث شامل» is
  merge-assessed, its searches' questions become ``merged`` and only the merge
  row's are ``open`` (§8.1).
- ``conversation_questions`` (plan §15.3) — the questions actually put to the user,
  one row each: an ordinary search's and a merge's, never a «بحث شامل» child's.
  ``open`` → ``answered`` / ``pending`` / ``closed``. The assessor inserts them and
  closes the ones a later search answers (D34); the backend records answers and
  parks skipped ones.
- ``conversation_threads`` — one row per thread per conversation, keyed by
  ``(conversation_id, map_id, angle_seq)``. Written by the assessor only; the old
  values go to ``history`` (last :data:`HISTORY_KEEP`).

Rows hold REAL text (store-real invariant): the runner decodes before calling here.
The client is ``service_role`` (bypasses RLS): every write carries the owner's
``user_id`` and every read filters on it. Failures are logged with the exception
CLASS NAME only (PostgREST errors can echo row values).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

from agents.utils.writer_lead_flags import writer_lead_enabled

from .models import ThreadAssessment, ThreadCard

logger = logging.getLogger(__name__)

ASSESSMENTS_TABLE = "search_assessments"
THREADS_TABLE = "conversation_threads"
QUESTIONS_TABLE = "conversation_questions"
HISTORY_KEEP = 10
#: Questions already put to the user that the next assessment sees (open, pending
#: and answered), newest first.
MAX_OPEN_QUESTIONS = 30
_SEEN_STATUSES = ("open", "pending", "answered")

_THREAD_FIELDS = ("score", "lean", "finding", "missing", "closes_with", "search_hint")


def _data(resp: Any) -> list[dict]:
    return list(getattr(resp, "data", None) or [])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- assessments


def write_assessment(supabase: Any, row: Mapping[str, Any]) -> bool:
    """Insert or replace the assessment of ``row["item_id"]``. ``False`` on failure."""
    try:
        supabase.table(ASSESSMENTS_TABLE).upsert(dict(row), on_conflict="item_id").execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: assessment write failed for %s (%s)", row.get("item_id"), type(exc).__name__)
        return False


def load_conversation_questions(supabase: Any, conversation_id: str, user_id: str) -> list[dict]:
    """The conversation's questions already put to the user — open, pending and
    answered — newest first, at most :data:`MAX_OPEN_QUESTIONS`. ``[]`` on failure
    (the model then may repeat one; code drops exact repeats).

    The writer's own questions are not a search's to see or close
    (writer_lead_drafts.md §3.5); the column is read only while that feature is on."""
    try:
        query = (
            supabase.table(QUESTIONS_TABLE)
            .select("question_id, text, status, answer, created_at")
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .in_("status", list(_SEEN_STATUSES))
        )
        if writer_lead_enabled(user_id):
            query = query.eq("asked_by", "search")
        return _data(
            query
            .order("created_at", desc=True)
            .limit(MAX_OPEN_QUESTIONS)
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: conversation questions read failed (%s)", type(exc).__name__)
        return []


def answer_text(answer: Any) -> str:
    """What the user answered, as one line: the picked choice and/or the typed text,
    and a note when files were attached. ``""`` when nothing usable. The backend
    writes ``{choice, text, document_ids}`` (contract ``FollowUpAnswer``)."""
    if not isinstance(answer, Mapping):
        return ""
    parts = [str(answer.get(k) or "").strip() for k in ("choice", "text")]
    if answer.get("document_ids"):
        parts.append("أرفق المستند")
    return " — ".join(p for p in parts if p)


def insert_questions(supabase: Any, rows: Sequence[Mapping[str, Any]]) -> bool:
    """Insert the questions put to the user. ``False`` on failure."""
    if not rows:
        return True
    try:
        supabase.table(QUESTIONS_TABLE).insert([dict(r) for r in rows]).execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: questions insert failed (%s)", type(exc).__name__)
        return False


def _metadata_of(row: Any) -> dict:
    current = row.get("metadata") if isinstance(row, Mapping) else None
    return dict(current) if isinstance(current, Mapping) else {}


def load_reply(supabase: Any, *, message_id: str, conversation_id: str) -> Mapping[str, Any] | None:
    """The asking reply's ``{metadata, created_at}``, or None (missing / failed)."""
    try:
        resp = (
            supabase.table("messages").select("metadata, created_at")
            .eq("message_id", message_id).eq("conversation_id", conversation_id).limit(1).execute()
        )
        data = getattr(resp, "data", None) or []
        return data[0] if data and isinstance(data[0], Mapping) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: reply not read (%s)", type(exc).__name__)
        return None


def reply_saved_late(row: Mapping[str, Any] | None) -> bool:
    """message_service's last save of a late reply is in: it wrote
    ``follow_up_questions_pending`` = true at ``done``."""
    return _metadata_of(row).get("follow_up_questions_pending") is True


def user_moved_on(supabase: Any, *, conversation_id: str, after: str) -> bool:
    """A user message newer than ``after`` (the reply's created_at) exists."""
    if not after:
        return False
    try:
        resp = (
            supabase.table("messages").select("message_id")
            .eq("conversation_id", conversation_id).eq("role", "user").gt("created_at", after)
            .limit(1).execute()
        )
        return bool(getattr(resp, "data", None))
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: newer message check failed (%s)", type(exc).__name__)
        return False


def park_questions(supabase: Any, question_ids: Iterable[str], *, user_id: str, conversation_id: str) -> None:
    """Open questions the user already moved past → ``pending`` (D28)."""
    ids = [str(i) for i in question_ids if i]
    if not ids:
        return
    try:
        supabase.table(QUESTIONS_TABLE).update({"status": "pending", "updated_at": _now()}).in_(
            "question_id", ids
        ).eq("user_id", user_id).eq("conversation_id", conversation_id).eq("status", "open").execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: parking late questions failed (%s)", type(exc).__name__)


def note_questions_on_message(
    supabase: Any, message_id: str, rows: Sequence[Mapping[str, Any]], *, conversation_id: str,
) -> bool:
    """The late path only: name the questions that landed after the reply went out
    on its ``messages.metadata`` (``follow_up_questions`` = ``[{question_id, text}]``)
    and clear ``follow_up_questions_pending`` — also with no rows, so clients stop
    waiting. On the normal path message_service writes the same list at ``done``:
    one writer per reply, so the two read-merge-writes never cross (the caller
    waits for :func:`reply_saved_late` first). Other keys survive. ``False`` on
    failure (never raises)."""
    if not message_id or not conversation_id:
        return False
    try:
        metadata = _metadata_of(load_reply(supabase, message_id=message_id, conversation_id=conversation_id))
        if rows:
            metadata["follow_up_questions"] = [
                {"question_id": str(r.get("question_id") or ""), "text": str(r.get("text") or "")} for r in rows
            ]
        metadata["follow_up_questions_pending"] = False
        supabase.table("messages").update({"metadata": metadata}).eq("message_id", message_id).eq(
            "conversation_id", conversation_id
        ).execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: questions not noted on message (%s)", type(exc).__name__)
        return False


def close_questions(
    supabase: Any, question_ids: Iterable[str], *, user_id: str, conversation_id: str, closed_by: str,
) -> int:
    """Open / pending questions a later search answered → ``closed`` (D34). Answered
    rows are never touched. Returns how many ids were sent."""
    ids = [str(i) for i in question_ids if i]
    if not ids:
        return 0
    try:
        supabase.table(QUESTIONS_TABLE).update(
            {"status": "closed", "closed_by": closed_by, "updated_at": _now()}
        ).in_("question_id", ids).eq("user_id", user_id).eq("conversation_id", conversation_id).in_(
            "status", ["open", "pending"]
        ).execute()
        return len(ids)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: closing questions failed (%s)", type(exc).__name__)
        return 0


def mark_questions_merged(supabase: Any, item_ids: Iterable[str], *, user_id: str) -> int:
    """The searches' open questions → ``merged`` (their «بحث شامل» was merge-assessed).
    Returns how many rows were changed."""
    changed = 0
    for item_id in [str(i) for i in item_ids if i]:
        try:
            rows = _data(
                supabase.table(ASSESSMENTS_TABLE)
                .select("questions")
                .eq("item_id", item_id)
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            if not rows:
                continue
            questions = [dict(q) for q in rows[0].get("questions") or [] if isinstance(q, Mapping)]
            if not any(q.get("status", "open") == "open" for q in questions):
                continue
            for q in questions:
                if q.get("status", "open") == "open":
                    q["status"] = "merged"
            supabase.table(ASSESSMENTS_TABLE).update({"questions": questions}).eq("item_id", item_id).eq(
                "user_id", user_id
            ).execute()
            changed += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("search_assessor: marking questions merged failed for %s (%s)", item_id, type(exc).__name__)
    return changed


# --------------------------------------------------------------------------- threads


def load_thread_rows(supabase: Any, conversation_id: str, user_id: str) -> dict[tuple[str, int], dict]:
    """``{(map_id, angle_seq): row}`` of the conversation's live thread rows. Raises
    on a failed read (``threads.load_threads`` catches it)."""
    rows = _data(
        supabase.table(THREADS_TABLE)
        .select("*")
        .eq("conversation_id", conversation_id)
        .eq("user_id", user_id)
        .is_("retired_at", "null")
        .execute()
    )
    return {(str(r.get("map_id") or ""), int(r.get("angle_seq") or 0)): r for r in rows}


def _history_entry(row: Mapping[str, Any]) -> dict:
    return {
        "score": row.get("score"),
        "lean": row.get("lean"),
        "source": row.get("source"),
        "item_id": row.get("last_item_id"),
        "at": row.get("updated_at"),
    }


def apply_thread_scores(
    supabase: Any,
    *,
    conversation_id: str,
    user_id: str,
    cards: Sequence[ThreadCard],
    entries: Sequence[ThreadAssessment],
    source: str,
    item_id: str,
) -> int:
    """Write each assessed thread onto its row (insert the row when it has none).
    ``entries`` hold REAL text. Returns how many rows were written; a failed row is
    logged and skipped (the others still land)."""
    by_id = {c.id: c for c in cards}
    try:
        existing = load_thread_rows(supabase, conversation_id, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("search_assessor: thread rows read failed (%s)", type(exc).__name__)
        return 0
    written = 0
    now = _now()
    for entry in entries:
        card = by_id.get(entry.thread)
        if card is None:
            continue
        values = {k: getattr(entry, k) for k in _THREAD_FIELDS}
        values.update(source=source, last_item_id=item_id, title=card.title, updated_at=now)
        current = existing.get((card.map_id, card.seq))
        try:
            if current:
                history = [*(current.get("history") or []), _history_entry(current)][-HISTORY_KEEP:]
                supabase.table(THREADS_TABLE).update({**values, "history": history}).eq(
                    "id", current["id"]
                ).eq("user_id", user_id).execute()
            else:
                supabase.table(THREADS_TABLE).insert({
                    **values,
                    "id": str(uuid.uuid4()),
                    "conversation_id": conversation_id,
                    "user_id": user_id,
                    "map_id": card.map_id,
                    "angle_seq": card.seq,
                    "history": [],
                }).execute()
            written += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("search_assessor: thread row write failed (%s)", type(exc).__name__)
    return written


__all__ = [
    "ASSESSMENTS_TABLE",
    "HISTORY_KEEP",
    "QUESTIONS_TABLE",
    "THREADS_TABLE",
    "answer_text",
    "apply_thread_scores",
    "close_questions",
    "insert_questions",
    "load_conversation_questions",
    "load_reply",
    "load_thread_rows",
    "mark_questions_merged",
    "note_questions_on_message",
    "park_questions",
    "reply_saved_late",
    "user_moved_on",
    "write_assessment",
]
