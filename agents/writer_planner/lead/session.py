"""``writer_sessions`` (migration 257): is the writer planner holding the
conversation, its notes, the draft it last worked on, and the request waiting for
the user's answers (writer_lead_drafts.md §3.4, §3.5).

There is no waiting process. The turn ends when the questions show, and
``asked_at`` alone decides who gets a TYPED message: the planner within
:data:`WAIT_MINUTES`, the router after. An answer from the sheet reaches the
planner at any time.

Service-role client: every statement filters on ``user_id`` and
``conversation_id``. Text is stored REAL (callers decode).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

logger = logging.getLogger(__name__)

TABLE = "writer_sessions"
WAIT_MINUTES = 10
#: Requests replaced by a newer one before they were answered. Their questions
#: stay in «الأسئلة المعلقة», so answering one later must still find its request.
_KEEP_OLDER = 5


@dataclass(frozen=True)
class PendingRequest:
    """What the user asked for, kept until the questions about it are answered."""

    request_id: str
    #: The user's messages, word for word (REAL text).
    words: tuple[str, ...] = ()
    #: summarize | expand | rewrite | edit | new_document
    before: str = "new_document"
    target_item_id: str | None = None
    asked_at: str = ""
    question_ids: tuple[str, ...] = ()
    #: The questions went out as chat text (a client without the sheet).
    plain: bool = False
    attached_item_ids: tuple[str, ...] = ()
    #: No questions: a plan is waiting for approval and the request is kept for it.
    plan: bool = False
    #: With ``plan``: the request whose questions were answered before the plan.
    round_id: str | None = None

    def waiting(self, now: datetime | None = None) -> bool:
        try:
            asked = datetime.fromisoformat(self.asked_at.replace("Z", "+00:00"))
        except ValueError:
            return False
        return (now or datetime.now(timezone.utc)) - asked < timedelta(minutes=WAIT_MINUTES)

    def to_json(self) -> dict:
        return {
            "request_id": self.request_id, "words": list(self.words), "before": self.before,
            "target_item_id": self.target_item_id, "asked_at": self.asked_at,
            "question_ids": list(self.question_ids), "plain": self.plain,
            "attached_item_ids": list(self.attached_item_ids), "plan": self.plan,
            "round_id": self.round_id,
        }

    @classmethod
    def from_json(cls, raw: Any) -> "PendingRequest | None":
        if not isinstance(raw, dict) or not raw.get("request_id"):
            return None
        return cls(
            request_id=str(raw["request_id"]),
            words=tuple(str(w) for w in raw.get("words") or []),
            before=str(raw.get("before") or "new_document"),
            target_item_id=str(raw.get("target_item_id") or "") or None,
            asked_at=str(raw.get("asked_at") or ""),
            question_ids=tuple(str(q) for q in raw.get("question_ids") or []),
            plain=bool(raw.get("plain")),
            attached_item_ids=tuple(str(i) for i in raw.get("attached_item_ids") or []),
            plan=bool(raw.get("plan")),
            round_id=str(raw.get("round_id") or "") or None,
        )


@dataclass(frozen=True)
class WriterSession:
    held: bool = False
    notes_md: str = ""
    last_item_id: str | None = None
    pending: PendingRequest | None = None
    older: tuple[PendingRequest, ...] = field(default=())

    def request(self, request_id: str | None) -> PendingRequest | None:
        return next(
            (r for r in (self.pending, *self.older) if r is not None and r.request_id == request_id), None,
        )


def load_session(supabase: Any, *, user_id: str, conversation_id: str) -> WriterSession:
    """The conversation's session; an empty one when there is none or on an error."""
    try:
        rows = (
            supabase.table(TABLE).select("held, notes_md, last_item_id, pending_request")
            .eq("conversation_id", conversation_id).eq("user_id", user_id).limit(1).execute().data or []
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("writer lead: session read failed (%s)", type(exc).__name__)
        return WriterSession()
    if not rows:
        return WriterSession()
    row = rows[0]
    raw = row.get("pending_request") if isinstance(row.get("pending_request"), dict) else {}
    older = tuple(r for r in (PendingRequest.from_json(o) for o in raw.get("older") or []) if r)
    return WriterSession(
        held=bool(row.get("held")), notes_md=str(row.get("notes_md") or ""),
        last_item_id=str(row.get("last_item_id") or "") or None,
        pending=PendingRequest.from_json(raw), older=older,
    )


def save_session(supabase: Any, session: WriterSession, *, user_id: str, conversation_id: str) -> bool:
    """Write the whole session. ``False`` on a failure (logged, never raised)."""
    pending: dict | None = session.pending.to_json() if session.pending else None
    if session.older:
        pending = {**(pending or {}), "older": [r.to_json() for r in session.older[:_KEEP_OLDER]]}
    try:
        supabase.table(TABLE).upsert({
            "conversation_id": conversation_id, "user_id": user_id, "held": session.held,
            "notes_md": session.notes_md, "last_item_id": session.last_item_id, "pending_request": pending,
        }, on_conflict="conversation_id").execute()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("writer lead: session write failed (%s)", type(exc).__name__)
        return False


__all__ = ["PendingRequest", "WAIT_MINUTES", "WriterSession", "load_session", "save_session"]
