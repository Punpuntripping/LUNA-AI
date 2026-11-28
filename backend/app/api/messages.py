"""
Message endpoints.
GET  /conversations/{conversation_id}/messages — list messages
POST /conversations/{conversation_id}/messages — send message (SSE stream)
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from supabase import Client as SupabaseClient

from backend.app.deps import get_current_user, get_supabase
from backend.app.models.requests import SendMessageRequest
from backend.app.models.responses import MessageListResponse
from shared.auth.jwt import AuthUser
from backend.app.services import message_service
from backend.app.services.case_service import get_user_id
from backend.app.services.demo_service import is_open_demo_conversation
from backend.app.services.paid_features import access_for_auth_id
from shared.db.run import run_db

router = APIRouter()


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=MessageListResponse,
)
async def list_messages(
    conversation_id: str,
    limit: int = Query(50, ge=1, le=100),
    before: Optional[str] = Query(None),
    user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """List messages for a conversation (newest first, cursor-based pagination)."""
    # Snapshot BEFORE the read: a run writes its content and only then frees
    # its slot, so "not active here" + "still empty in the read" = dead run.
    run_active = message_service.conversation_run_active(conversation_id)
    result = await run_db(
        message_service.list_messages,
        supabase,
        user.auth_id,
        conversation_id,
        limit=limit,
        before=before,
    )
    # Inside the «البحث الشامل» demo everything is open to every viewer (owner,
    # 2026-11-28): no free-plan strip there. ``conversation_id`` must equal that
    # HARDCODED id (demo_service.OPEN_DEMO_KEYS) — the messages were just read by
    # that id, and ``list_messages`` only reads a non-owner's conversation when
    # it is a demo shared with them. The original demo keeps the strip.
    if not is_open_demo_conversation(conversation_id):
        _strip_paid_sources(
            result.get("messages") or [], await _sources_allowed(supabase, user.auth_id, result)
        )
    return {**result, "run_active": run_active}


# Paid-only sources (owner 2026-11-25): the quotes behind a reply's [n] and the
# «اقرأ الحكم كاملًا» links are sources — a free / marketing_* user gets the
# reply text only. Old replies included: the gate is at read time. Not in the
# «البحث الشامل» demo conversation (see ``list_messages``).
_SOURCE_METADATA_KEYS = ("quote_refs", "library_links")


async def _sources_allowed(supabase: SupabaseClient, auth_id: str, result: dict) -> bool:
    """Ask the plan only when a message on this page carries sources."""
    if not any(
        isinstance(m.get("metadata"), dict)
        and any(m["metadata"].get(k) for k in _SOURCE_METADATA_KEYS)
        for m in result.get("messages") or []
    ):
        return True
    return (await access_for_auth_id(supabase, auth_id)).allowed


def _strip_paid_sources(messages: list[dict], allowed: bool) -> None:
    if allowed:
        return
    for m in messages:
        md = m.get("metadata")
        if isinstance(md, dict) and any(k in md for k in _SOURCE_METADATA_KEYS):
            m["metadata"] = {k: v for k, v in md.items() if k not in _SOURCE_METADATA_KEYS}


@router.post("/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    body: SendMessageRequest,
    request: Request,
    user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Send a message and receive SSE stream response."""
    # Pre-flight ownership check — BEFORE StreamingResponse (security fix)
    user_id = await run_db(get_user_id, supabase, user.auth_id)
    conv = await run_db(
        message_service.verify_conversation_ownership, supabase, conversation_id, user_id
    )

    return StreamingResponse(
        message_service.send_message_stream(
            supabase,
            user_id=user_id,
            conversation_id=conversation_id,
            conv=conv,
            content=body.content,
            request=request,
            attachment_ids=body.attachment_ids,
            plan_choice=body.plan_choice,
        ),
        media_type="text/event-stream",
        headers={
            # no-transform stops an intermediary (Cloudflare, once the zone is
            # proxied) from compressing or otherwise rewriting the stream —
            # the usual cause of SSE arriving buffered behind a CDN.
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
