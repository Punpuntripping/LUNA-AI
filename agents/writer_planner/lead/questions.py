"""The writer planner's questions, in ``conversation_questions`` beside the
search's (writer_lead_drafts.md §3.5).

A question of the search that was never answered can be put again: its row keeps
its owner and gains the writer request's ``request_id``.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from .answers import TABLE

logger = logging.getLogger(__name__)

_ROW_COLUMNS = (
    "question_id, message_id, text, why_open, kind, priority, options, document, seq, "
    "status, asked_by, multi, request_id, created_at"
)
_UNANSWERED = ["open", "pending"]
MAX_LISTED = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_unanswered(supabase: Any, *, user_id: str, conversation_id: str) -> list[dict]:
    """The conversation's questions still without an answer, newest first."""
    try:
        return (
            supabase.table(TABLE).select(_ROW_COLUMNS)
            .eq("conversation_id", conversation_id).eq("user_id", user_id).in_("status", _UNANSWERED)
            .order("created_at", desc=True).order("seq", desc=False).limit(MAX_LISTED).execute().data or []
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("writer lead: unanswered questions read failed (%s)", type(exc).__name__)
        return []


def request_ids_of(supabase: Any, question_ids: list[str], *, user_id: str, conversation_id: str) -> list[str]:
    """The writer requests these questions belong to. Unknown and foreign ids
    match nothing; a search question has none unless the writer put it again."""
    if not question_ids:
        return []
    try:
        rows = (
            supabase.table(TABLE).select("question_id, request_id")
            .in_("question_id", question_ids).eq("conversation_id", conversation_id).eq("user_id", user_id)
            .execute().data or []
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("writer lead: question owners read failed (%s)", type(exc).__name__)
        return []
    return list(dict.fromkeys(str(r["request_id"]) for r in rows if r.get("request_id")))


def ask(
    supabase: Any,
    questions: list[dict],
    *,
    user_id: str,
    conversation_id: str,
    message_id: str | None,
    request_id: str,
    show: bool = True,
) -> list[dict]:
    """Store the round and return its rows in the order asked.

    Each entry is ``{reuse: question_id}`` or ``{text, why_open, options, multi}``
    (REAL text). ``show=False`` (the client has no sheet for them) stores them as
    ``pending``, so an answer still has a row to be kept on.
    """
    now, status = _now(), "open" if show else "pending"
    out: list[dict] = []
    for seq, q in enumerate(questions, start=1):
        if q.get("reuse"):
            rows = (
                supabase.table(TABLE)
                .update({"status": status, "request_id": request_id, "updated_at": now})
                .eq("question_id", q["reuse"]).eq("conversation_id", conversation_id).eq("user_id", user_id)
                .in_("status", _UNANSWERED).execute().data or []
            )
            out += rows[:1]
            continue
        options = [{"label": o["label"], "description": o.get("description") or ""} for o in q.get("options") or []]
        row = {
            "question_id": str(uuid.uuid4()), "conversation_id": conversation_id, "user_id": user_id,
            "message_id": message_id, "text": q["text"], "why_open": q.get("why_open") or "",
            "kind": "fork" if options else "fact", "priority": 3, "options": options, "document": "",
            "seq": seq, "status": status, "created_at": now, "asked_by": "writer",
            "multi": bool(q.get("multi") and len(options) > 1), "request_id": request_id,
        }
        supabase.table(TABLE).insert(row).execute()
        out.append(row)
    return out


def record_typed_answer(
    supabase: Any, *, request_id: str, text: str, answer_message_id: str | None,
    user_id: str, conversation_id: str,
) -> int:
    """The user typed the answer instead of using the sheet: keep the whole message
    (REAL text) on every question of the request that is still unanswered."""
    rows = (
        supabase.table(TABLE)
        .update({
            "status": "answered",
            "answer": {"choice": None, "text": text, "document_ids": [], "typed": True},
            "answer_message_id": answer_message_id, "updated_at": _now(),
        })
        .eq("request_id", request_id).eq("conversation_id", conversation_id).eq("user_id", user_id)
        .in_("status", _UNANSWERED).execute().data or []
    )
    return len(rows)


__all__ = ["ask", "load_unanswered", "record_typed_answer", "request_ids_of"]
