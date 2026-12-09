"""The «أسئلة المتابعة» sheet: on/off for a user, and whether this turn's client
can show it (.claude/plans/search_assessor_threads.md §15.4 d, g).

* :func:`follow_up_questions_enabled` — ``FOLLOW_UP_QUESTIONS_ENABLED`` and (no
  ``FOLLOW_UP_QUESTIONS_USERS`` allowlist, or the user is on it), AND the search
  assessor itself is on for the user. Decides whether the assessor runs beside the
  responder and its questions are stored and sent under the reply.
* :func:`set_client_follow_up_sheet` / :func:`client_has_follow_up_sheet` — the
  client declared ``client_features: ["follow_up_sheet"]`` on this send.
  ``message_service`` sets it before the pipeline task starts; every task the
  turn spawns inherits it (contextvars copy at task creation).
* :func:`follow_up_sheet_active` — both: only then does the responder stop
  asking (D20). An old app build keeps the responder's question.

A leaf module like ``search_assessor_flags.py``. Never raises; off on error.
"""
from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

from shared.config import get_settings

from .search_assessor_flags import search_assessor_enabled
from .segmenter_flags import _on_for

#: The feature name a client sends in ``SendMessageRequest.client_features``.
FOLLOW_UP_SHEET_FEATURE = "follow_up_sheet"

_CLIENT_SHEET: ContextVar[bool] = ContextVar("follow_up_sheet_client", default=False)


def follow_up_questions_enabled(user_id: Any) -> bool:
    """Flag + allowlist for this ``users.user_id``, and the assessor on for them."""
    try:
        settings = get_settings()
        return _on_for(
            getattr(settings, "FOLLOW_UP_QUESTIONS_ENABLED", False),
            getattr(settings, "FOLLOW_UP_QUESTIONS_USERS", None),
            user_id,
        ) and search_assessor_enabled(user_id)
    except Exception:  # noqa: BLE001
        return False


def set_client_follow_up_sheet(client_features: Any) -> Token:
    """Record whether this send's client can show the sheet. Returns the token
    for ``ContextVar.reset``; callers in a long-lived task may ignore it."""
    try:
        on = FOLLOW_UP_SHEET_FEATURE in {str(f) for f in (client_features or [])}
    except Exception:  # noqa: BLE001
        on = False
    return _CLIENT_SHEET.set(on)


def client_has_follow_up_sheet() -> bool:
    return _CLIENT_SHEET.get()


def follow_up_sheet_active(user_id: Any) -> bool:
    """The responder stops asking: the flag is on for the user AND the client
    declared the sheet."""
    return client_has_follow_up_sheet() and follow_up_questions_enabled(user_id)


__all__ = [
    "FOLLOW_UP_SHEET_FEATURE",
    "client_has_follow_up_sheet",
    "follow_up_questions_enabled",
    "follow_up_sheet_active",
    "set_client_follow_up_sheet",
]
