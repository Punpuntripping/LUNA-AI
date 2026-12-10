"""The running chat turn's time limit, readable and liftable from inside the turn.

``message_service`` runs every turn under ``asyncio.timeout(LUNA_PIPELINE_TIMEOUT_S)``
and binds that timeout here (:func:`bind`) inside the pipeline task, before the
pipeline starts; the task and every task it spawns see it (contextvars copy at task
creation).

* :func:`extend_to` — the «بحث شامل» plan run lifts its turn to
  ``LUNA_EXTENDED_TIMEOUT_S`` from the turn's start (owner 2026-12-10, 30 min). It
  only ever lengthens the limit.
* :func:`seconds_left` — what the turn has left (the merge budget).
* :func:`limit_s` — the turn's limit as it stands now (the timeout log).

Nothing bound (headless editorial runs, tests) → :func:`extend_to` does nothing and
the readers return ``None``, so callers keep their own fallback. Never raises.
"""
from __future__ import annotations

import asyncio
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class _Turn:
    timeout: Any  # asyncio.Timeout
    started: float  # loop time the turn's timeout was started at


_TURN: ContextVar[_Turn | None] = ContextVar("turn_deadline", default=None)


def bind(timeout: Any, *, limit_s: float) -> Token | None:
    """Publish this turn's ``asyncio.timeout(limit_s)`` context manager, right after
    it is entered. Returns the token for ``ContextVar.reset`` (``None`` on error)."""
    try:
        when = timeout.when()
        started = when - float(limit_s) if when is not None else asyncio.get_running_loop().time()
        return _TURN.set(_Turn(timeout=timeout, started=started))
    except Exception:  # noqa: BLE001
        return None


def extend_to(total_s: float) -> bool:
    """Lift the turn's deadline to ``total_s`` seconds after the turn started.
    Never shortens it. ``True`` when the deadline moved."""
    turn = _TURN.get()
    if turn is None:
        return False
    try:
        target = turn.started + float(total_s)
        current = turn.timeout.when()
        if current is not None and current >= target:
            return False
        turn.timeout.reschedule(target)
        return True
    except Exception:  # noqa: BLE001 - an expired/exiting timeout refuses a reschedule
        return False


def seconds_left() -> float | None:
    """Seconds until the turn's timeout fires; ``None`` when no turn is bound."""
    turn = _TURN.get()
    if turn is None:
        return None
    try:
        when = turn.timeout.when()
        if when is None:
            return None
        return when - asyncio.get_running_loop().time()
    except Exception:  # noqa: BLE001
        return None


def limit_s() -> float | None:
    """The turn's whole limit in seconds as it stands now (after any lift)."""
    turn = _TURN.get()
    if turn is None:
        return None
    try:
        when = turn.timeout.when()
        return None if when is None else when - turn.started
    except Exception:  # noqa: BLE001
        return None
