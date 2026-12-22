"""The writer planner owns all writing, drafts are threads: on/off for a user,
and what this turn's client sent (.claude/plans/writer_lead_drafts.md).

* :func:`writer_lead_enabled` — ``WRITER_LEAD_ENABLED`` and (no
  ``WRITER_LEAD_USERS`` allowlist, or the user is on it).
* :func:`bind_writer_lead` / :func:`writer_lead_on` — the same answer, resolved
  once per turn in ``orchestrator.handle_message`` for the code that has no user
  at hand (the cap count, the publisher). Tasks started in the turn inherit it.
* :func:`set_writer_turn` / :func:`writer_turn` — what the send carried: the
  draft open on screen, «اكتب مباشرة», and whether the client shows the writer's
  questions. ``message_service`` sets it before the pipeline task starts.

Migration 257 must be applied before the flag goes on: with it off nothing
selects or writes the new columns. A leaf module like ``follow_up_flags.py``.
Never raises; off on error (off is today's behaviour).
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any

from shared.config import get_settings

from .follow_up_flags import FOLLOW_UP_SHEET_FEATURE
from .segmenter_flags import _on_for

#: The feature name a client sends in ``SendMessageRequest.client_features``.
WRITER_QUESTIONS_FEATURE = "writer_questions"
#: ``SendMessageRequest.writer_choice`` — «اكتب مباشرة».
WRITE_NOW = "write_now"


@dataclass(frozen=True)
class WriterTurn:
    """What this send said to the writer planner."""

    client_questions: bool = False
    open_item_id: str | None = None
    write_now: bool = False
    #: conversation_questions ids this send answered (and, with «اكتب
    #: مباشرة», the ones it left).
    question_ids: tuple[str, ...] = field(default_factory=tuple)


_TURN_ON: ContextVar[bool] = ContextVar("writer_lead_turn_on", default=False)
_TURN: ContextVar[WriterTurn] = ContextVar("writer_lead_turn", default=WriterTurn())


def writer_lead_enabled(user_id: Any) -> bool:
    """Flag + allowlist for this ``users.user_id``. No user = off, also when the
    allowlist is empty: ``bind_writer_lead(None)`` is how a turn opts out."""
    if not user_id:
        return False
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "WRITER_LEAD_ENABLED", False),
            getattr(settings, "WRITER_LEAD_USERS", None),
            user_id,
        )
    except Exception:  # noqa: BLE001
        return False


def bind_writer_lead(user_id: Any) -> Token:
    """Resolve the flag for this turn."""
    return _TURN_ON.set(writer_lead_enabled(user_id))


def writer_lead_on() -> bool:
    """The flag, as resolved for the running turn (False outside one)."""
    return _TURN_ON.get()


def set_writer_turn(
    *,
    client_features: Any = None,
    open_item_id: Any = None,
    writer_choice: Any = None,
    question_ids: Any = None,
) -> Token:
    """Record what this send carried for the writer planner."""
    try:
        turn = WriterTurn(
            # The writer's questions use the search's sheet, so a client that has
            # it (the app) shows them too.
            client_questions=bool(
                {WRITER_QUESTIONS_FEATURE, FOLLOW_UP_SHEET_FEATURE} & {str(f) for f in (client_features or [])}
            ),
            open_item_id=str(open_item_id) if open_item_id else None,
            write_now=writer_choice == WRITE_NOW,
            question_ids=tuple(str(q) for q in (question_ids or [])),
        )
    except Exception:  # noqa: BLE001
        turn = WriterTurn()
    return _TURN.set(turn)


def writer_turn() -> WriterTurn:
    return _TURN.get()


__all__ = [
    "WRITER_QUESTIONS_FEATURE",
    "WRITE_NOW",
    "WriterTurn",
    "bind_writer_lead",
    "set_writer_turn",
    "writer_lead_enabled",
    "writer_lead_on",
    "writer_turn",
]
