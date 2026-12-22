"""Who gets this message: the writer planner or the router (writer_lead_drafts.md
§3.4). The open plan / search pause is checked before this, by the orchestrator."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from agents.utils.writer_lead_flags import WriterTurn, writer_turn

from .questions import request_ids_of
from .session import PendingRequest, WriterSession, load_session


@dataclass(frozen=True)
class LeadTurn:
    session: WriterSession
    #: The planner takes the message before the router sees it.
    takes: bool = False
    #: It may still give it back: not for answers sent from the sheet.
    can_handback: bool = False
    pending: PendingRequest | None = None
    how: str = ""


def resolve_turn(supabase: Any, *, user_id: str, conversation_id: str) -> LeadTurn:
    """1. answers to writer questions or «اكتب مباشرة» — at any time; 2. a message
    typed while the questions wait, or while the planner holds; 3. the router."""
    session = load_session(supabase, user_id=user_id, conversation_id=conversation_id)
    turn = writer_turn()
    asked = request_ids_of(
        supabase, list(turn.question_ids), user_id=user_id, conversation_id=conversation_id,
    )
    pending = next((r for r in (session.request(i) for i in asked) if r is not None), None)
    if pending is not None or asked:
        return LeadTurn(session, takes=True, pending=pending, how=_how(pending, turn))
    current = session.pending if session.pending and not session.pending.plan else None
    if turn.write_now and current is not None:
        return LeadTurn(session, takes=True, pending=current, how="write_now")
    if current is not None:
        if current.waiting():
            return LeadTurn(session, takes=True, can_handback=True, pending=current, how="typed")
        return LeadTurn(session)
    return LeadTurn(session, takes=session.held, can_handback=session.held)


def _how(pending: PendingRequest | None, turn: WriterTurn) -> str:
    if pending is None:
        return ""
    return "write_now" if turn.write_now else "sheet"


def for_dispatch(turn: LeadTurn) -> LeadTurn:
    """The same turn once the ROUTER sent it to writing: questions that went out as
    chat text have no sheet, so a late typed reply is still read as their answer; any
    other request whose wait is over is set aside, its questions still answerable."""
    current = turn.session.pending
    if turn.pending is not None or current is None:
        return turn
    if current.plain and not current.plan:
        return replace(turn, pending=current, how="typed")
    older = turn.session.older if current.plan else (current, *turn.session.older)
    return replace(turn, session=replace(turn.session, pending=None, older=older))


__all__ = ["LeadTurn", "for_dispatch", "resolve_turn"]
