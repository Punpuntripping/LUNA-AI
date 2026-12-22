"""«أسئلة المتابعة» — the follow-up questions put to the user under a deep-search
reply (.claude/plans/search_assessor_threads.md §15.3, §15.4 e).

Table ``conversation_questions`` (migration 238). The search assessor
(``agents/memory/search_assessor/store.py``) inserts the rows and closes the ones
a later search answers (D34). This module is the backend's side:

* :func:`list_questions` — the sheet, the line under each asking reply and the
  «الأسئلة المعلقة (n)» pill (``GET …/questions``).
* :func:`mark_pending` — «تخطي» without sending anything (``PATCH …/questions``).
* :func:`record_answers` — on every user message, after the message row is
  saved and BEFORE the AI call: answered rows → ``answered``; every other row of
  the conversation still ``open`` → ``pending`` (skipped in the sheet, or ignored
  because the user typed something else — D28 / D33).

The client is service_role and bypasses RLS: EVERY query here filters on the
owner's ``user_id`` AND on ``conversation_id`` itself, so a foreign or unknown
question id simply matches nothing. Rows hold REAL text (the assessor decodes
before storing) — nothing here decodes. ``why_open`` / ``thread`` / ``answer`` /
``closed_by`` never leave this module. Failures are logged with the exception
CLASS NAME only (PostgREST errors can echo row values).
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any, Optional

from supabase import Client as SupabaseClient

from agents.utils.writer_lead_flags import writer_lead_enabled
from backend.app.errors import ErrorCode, LunaHTTPException

logger = logging.getLogger(__name__)

QUESTIONS_TABLE = "conversation_questions"
QUESTION_STATUSES: tuple[str, ...] = ("open", "pending", "answered", "closed")
DEFAULT_LIST_STATUSES: tuple[str, ...] = ("open", "pending")
#: Most rows one GET returns (the pill has no cap in v1 — plan §15.10).
MAX_LIST = 100
#: The ONLY columns read for the client (why_open / thread / answer / closed_by
#: are never selected).
PUBLIC_COLUMNS = "question_id, message_id, text, kind, priority, options, document, seq, status, created_at"
#: Read as well for a client that shows the writer's questions (migration 257).
WRITER_COLUMNS = ", asked_by, multi, request_id"
#: A question can be answered from the sheet (open) or later from the pill (pending).
_ANSWERABLE = ["open", "pending"]

MSG_LIST_FAILED = "تعذّر جلب أسئلة المتابعة"
MSG_UPDATE_FAILED = "تعذّر تحديث أسئلة المتابعة"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _data(resp: Any) -> list[dict]:
    return list(getattr(resp, "data", None) or [])


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _clean_options(raw: Any) -> list[dict]:
    """``[{label, description}]`` — malformed entries dropped."""
    out: list[dict] = []
    for o in raw if isinstance(raw, list) else []:
        if isinstance(o, str):
            label, description = o.strip(), ""
        elif isinstance(o, Mapping):
            label = str(o.get("label") or "").strip()
            description = str(o.get("description") or "").strip()
        else:
            continue
        if label:
            out.append({"label": label, "description": description})
    return out


def _public_row(row: Mapping[str, Any]) -> dict:
    """One row as the client sees it (``FollowUpQuestion`` in the TS contract)."""
    created = row.get("created_at")
    return {
        "question_id": str(row.get("question_id") or ""),
        "message_id": str(row["message_id"]) if row.get("message_id") else None,
        "text": str(row.get("text") or ""),
        "kind": str(row.get("kind") or "fact"),
        "priority": _int(row.get("priority"), 2),
        "options": _clean_options(row.get("options")),
        "document": str(row.get("document") or ""),
        "seq": _int(row.get("seq"), 0),
        "status": str(row.get("status") or "open"),
        "created_at": str(created) if created else None,
        # Selected only for a client that shows the writer's questions.
        **({
            "asked_by": str(row.get("asked_by") or "search"),
            "multi": bool(row.get("multi")),
            "request_id": str(row["request_id"]) if row.get("request_id") else None,
        } if "asked_by" in row else {}),
    }


def _unique(ids: Optional[Iterable[Any]]) -> list[str]:
    out: list[str] = []
    for i in ids or []:
        s = str(i or "").strip()
        if s and s not in out:
            out.append(s)
    return out


# --------------------------------------------------------------------------- reads


def list_questions(
    supabase: SupabaseClient,
    *,
    conversation_id: str,
    user_id: str,
    statuses: Optional[Iterable[str]] = None,
    message_id: Optional[str] = None,
    writer: bool = False,
) -> list[dict]:
    """The conversation's questions in ``statuses`` (default open + pending),
    optionally only those asked by ``message_id``. Oldest reply first, then
    ``seq``; at most :data:`MAX_LIST`. Raises a 500 (Arabic) on a failed read.

    «أسئلة الكاتب» (writer_lead_drafts.md §3.5): with the feature on for the user,
    ``writer`` — this client shows them — adds them; without it they are left out,
    so an app that cannot show them never lists them. Feature off = today's query."""
    writer_lead = writer_lead_enabled(user_id)
    wanted = [s for s in _unique(statuses) if s in QUESTION_STATUSES] or list(DEFAULT_LIST_STATUSES)
    try:
        query = (
            supabase.table(QUESTIONS_TABLE)
            .select(PUBLIC_COLUMNS + (WRITER_COLUMNS if writer_lead and writer else ""))
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .in_("status", wanted)
        )
        if message_id:
            query = query.eq("message_id", message_id)
        if writer_lead and not writer:
            query = query.eq("asked_by", "search")
        # The NEWEST rows when there are more than MAX_LIST (the latest reply's
        # questions must not be the ones cut), served oldest first.
        rows = _data(query.order("created_at", desc=True).order("seq", desc=True).limit(MAX_LIST).execute())
        rows.reverse()
    except Exception as exc:  # noqa: BLE001
        logger.warning("follow-up questions: list failed (%s)", type(exc).__name__)
        raise LunaHTTPException(status_code=500, code=ErrorCode.INTERNAL_ERROR, detail=MSG_LIST_FAILED) from None
    return [_public_row(r) for r in rows if isinstance(r, Mapping) and r.get("question_id") and r.get("text")]


def list_writer_requests(supabase: SupabaseClient, *, conversation_id: str, user_id: str) -> list[dict]:
    """The writing requests still waiting for answers, for the sheet's header and
    clock. Never raises (``load_session`` and ``load_threads`` answer empty)."""
    from agents.writer.drafts import load_threads
    from agents.writer_planner.lead.runner import public_request
    from agents.writer_planner.lead.session import load_session

    ids = {"user_id": user_id, "conversation_id": conversation_id}
    session = load_session(supabase, **ids)
    waiting = [r for r in (session.pending, *session.older) if r is not None and not r.plan]
    if not waiting:
        return []
    threads = load_threads(supabase, **ids)
    return [public_request(r, threads) for r in waiting]


# --------------------------------------------------------------------------- writes


def mark_pending(
    supabase: SupabaseClient,
    *,
    conversation_id: str,
    user_id: str,
    question_ids: Iterable[str],
) -> int:
    """«تخطي» without a message: the given ``open`` questions → ``pending``.
    Pending / answered / closed rows are left alone. Returns how many changed.
    Raises a 500 (Arabic) on a failed write."""
    ids = _unique(question_ids)
    if not ids:
        return 0
    try:
        resp = (
            supabase.table(QUESTIONS_TABLE)
            .update({"status": "pending", "updated_at": _now()})
            .in_("question_id", ids)
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .eq("status", "open")
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("follow-up questions: mark pending failed (%s)", type(exc).__name__)
        raise LunaHTTPException(status_code=500, code=ErrorCode.INTERNAL_ERROR, detail=MSG_UPDATE_FAILED) from None
    return len(_data(resp))


def _answer_fields(answer: Any, attached: Optional[set[str]] = None) -> Optional[tuple[str, dict]]:
    """``(question_id, {choice, text, document_ids})`` from a ``QuestionAnswer``
    (or a dict). ``document_ids`` keeps only ids this message actually linked
    (``attached`` — owned by the sender); ``None`` keeps none. ``None`` when it
    carries nothing — an empty answer is a skip."""
    if hasattr(answer, "model_dump"):
        answer = answer.model_dump()
    if not isinstance(answer, Mapping):
        return None
    qid = str(answer.get("question_id") or "").strip()
    choice = str(answer.get("choice") or "").strip() or None
    text = str(answer.get("text") or "").strip() or None
    document_ids = [i for i in _unique(answer.get("document_ids")) if attached and i in attached]
    choices = [c for c in _unique(answer.get("choices")) if c]
    choice = choice or (choices[0] if choices else None)
    if not qid or not (choice or text or document_ids):
        return None
    return qid, {
        "choice": choice, "text": text, "document_ids": document_ids,
        **({"choices": choices} if len(choices) > 1 else {}),
    }


def record_answers(
    supabase: SupabaseClient,
    *,
    conversation_id: str,
    user_id: str,
    answer_message_id: str,
    answers: Optional[Iterable[Any]] = None,
    skipped_question_ids: Optional[Iterable[str]] = None,
    attached_ids: Optional[Iterable[str]] = None,
) -> dict[str, int]:
    """Apply one user message to the conversation's questions (plan §15.4 e).
    ``attached_ids`` — the workspace items this message linked (owned by the
    sender); an answer's ``document_ids`` outside them are dropped.

    1. Each answered question (``open`` or ``pending``) → ``answered`` with
       ``answer = {choice, text, document_ids}`` and ``answer_message_id`` = the
       saved user message. Answered / closed rows are never touched.
    2. Every row of the conversation still ``open`` → ``pending``. That covers
       ``skipped_question_ids`` (skipped in the sheet) AND every question the
       user moved past by typing something else (D28 / D33) — one statement.

    An answer that carries nothing counts as a skip; an id both answered and
    skipped counts as answered. Raises on a DB failure — the caller (the send
    path) logs and goes on. Returns ``{"answered": n, "pending": m}``.
    """
    seen: set[str] = set()
    answered_rows: list[tuple[str, dict]] = []
    attached = {str(i) for i in attached_ids or [] if i}
    for raw in answers or []:
        fields = _answer_fields(raw, attached)
        if fields is None or fields[0] in seen:
            continue
        seen.add(fields[0])
        answered_rows.append(fields)

    now = _now()
    answered = 0
    for qid, answer in answered_rows:
        resp = (
            supabase.table(QUESTIONS_TABLE)
            .update({
                "status": "answered",
                "answer": answer,
                "answer_message_id": answer_message_id,
                "updated_at": now,
            })
            .eq("question_id", qid)
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .in_("status", _ANSWERABLE)
            .execute()
        )
        answered += len(_data(resp))

    # Skipped ids need no statement of their own: an ``open`` one is parked by
    # the blanket update below, anything else stays as it is.
    skipped = [i for i in _unique(skipped_question_ids) if i not in seen]
    resp = (
        supabase.table(QUESTIONS_TABLE)
        .update({"status": "pending", "updated_at": now})
        .eq("conversation_id", conversation_id)
        .eq("user_id", user_id)
        .eq("status", "open")
        .execute()
    )
    pending = len(_data(resp))
    logger.info(
        "follow-up questions: answered=%d pending=%d (skipped sent=%d)",
        answered, pending, len(skipped),
    )
    return {"answered": answered, "pending": pending}


__all__ = [
    "DEFAULT_LIST_STATUSES",
    "MAX_LIST",
    "PUBLIC_COLUMNS",
    "QUESTIONS_TABLE",
    "QUESTION_STATUSES",
    "list_questions",
    "list_writer_requests",
    "mark_pending",
    "record_answers",
]
