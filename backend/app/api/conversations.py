"""
Conversations API routes — /api/v1/conversations/
8 endpoints: list, create, detail, update, delete, end-session, and the
«أسئلة المتابعة» pair (GET / PATCH /{conversation_id}/questions).
"""
from __future__ import annotations

import logging
import uuid as uuid_module
from typing import Optional

from fastapi import APIRouter, Depends, Query
from supabase import Client as SupabaseClient

from agents.utils.writer_lead_flags import writer_lead_enabled
from backend.app.deps import get_current_user, get_supabase, validate_uuid
from backend.app.errors import ErrorCode, LunaHTTPException
from backend.app.models.requests import (
    CreateConversationRequest,
    UpdateConversationRequest,
    UpdateQuestionsRequest,
)
from backend.app.models.responses import (
    ConversationDetail,
    ConversationListResponse,
    ConversationResponse,
    ConversationSummary,
    FollowUpQuestionsResponse,
    SuccessResponse,
    UpdateQuestionsResponse,
)
from backend.app.services import conversation_service, question_service
from backend.app.services.case_service import get_user_id
from backend.app.services.message_service import (
    verify_conversation_ownership,
    verify_conversation_read_access,
)
from shared.auth.jwt import AuthUser
from shared.db.run import run_db

logger = logging.getLogger(__name__)

router = APIRouter()


# ============================================
# GET / — List conversations
# ============================================

@router.get("", response_model=ConversationListResponse)
async def list_conversations(
    case_id: Optional[str] = Query(None, description="Filter by case_id (UUID)"),
    q: Optional[str] = Query(None, description="Search titles + message content"),
    starred: bool = Query(False, description="Return only starred conversations"),
    limit: int = Query(50, ge=1, le=100, description="Max items to return"),
    offset: int = Query(0, ge=0, description="Number of items to skip"),
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """List conversations for the authenticated user.

    Optional filters: ``case_id``, ``starred``. When ``q`` is a non-empty
    string, searches both conversation titles and message content (the result
    rows carry ``snippet``/``match_type``).
    """
    if q is not None and q.strip():
        data = await run_db(
            conversation_service.search_conversations,
            supabase,
            current_user.auth_id,
            q,
            starred=starred,
            limit=limit,
            offset=offset,
        )
    else:
        data = await run_db(
            conversation_service.list_conversations,
            supabase,
            current_user.auth_id,
            case_id=case_id,
            starred=starred,
            limit=limit,
            offset=offset,
        )

    return ConversationListResponse(
        conversations=[_to_conversation_summary(c) for c in data["conversations"]],
        total=data["total"],
        has_more=data["has_more"],
    )


# ============================================
# POST / — Create conversation
# ============================================

@router.post("", response_model=ConversationResponse, status_code=201)
async def create_conversation(
    body: CreateConversationRequest,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Create a new conversation, optionally linked to a case."""
    data = await run_db(
        conversation_service.create_conversation,
        supabase,
        current_user.auth_id,
        case_id=body.case_id,
    )

    return ConversationResponse(conversation=_to_conversation_detail(data))


# ============================================
# GET /{conversation_id} — Conversation detail
# ============================================

@router.get("/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(
    conversation_id: str,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Get a single conversation by ID."""
    validate_uuid(conversation_id, "معرف المحادثة")
    data = await run_db(
        conversation_service.get_conversation,
        supabase,
        current_user.auth_id,
        conversation_id,
    )

    return ConversationResponse(conversation=_to_conversation_detail(data))


# ============================================
# PATCH /{conversation_id} — Update conversation
# ============================================

@router.patch("/{conversation_id}", response_model=ConversationResponse)
async def update_conversation(
    conversation_id: str,
    body: UpdateConversationRequest,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Update a conversation's title and/or starred state."""
    validate_uuid(conversation_id, "معرف المحادثة")
    data = await run_db(
        conversation_service.update_conversation,
        supabase,
        current_user.auth_id,
        conversation_id,
        title_ar=body.title_ar,
        starred=body.starred,
    )

    return ConversationResponse(conversation=_to_conversation_detail(data))


# ============================================
# DELETE /{conversation_id} — Soft-delete
# ============================================

@router.delete("/{conversation_id}", response_model=SuccessResponse)
async def delete_conversation(
    conversation_id: str,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Soft-delete a conversation."""
    validate_uuid(conversation_id, "معرف المحادثة")
    await run_db(
        conversation_service.delete_conversation,
        supabase,
        current_user.auth_id,
        conversation_id,
    )

    return SuccessResponse(success=True)


# ============================================
# POST /{conversation_id}/end-session — End session
# ============================================

@router.post("/{conversation_id}/end-session", response_model=ConversationResponse)
async def end_session(
    conversation_id: str,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """End a conversation session (sets ended_at timestamp)."""
    validate_uuid(conversation_id, "معرف المحادثة")
    data = await run_db(
        conversation_service.end_session,
        supabase,
        current_user.auth_id,
        conversation_id,
    )

    return ConversationResponse(conversation=_to_conversation_detail(data))


# ============================================
# «أسئلة المتابعة» — GET / PATCH /{conversation_id}/questions
# (.claude/plans/search_assessor_threads.md §15.4 e; wire shapes in
# frontend/lib/contracts/follow-up-questions.ts)
# ============================================

_MSG_BAD_QUESTION_STATUS = "حالة السؤال غير صالحة"
_MSG_BAD_MESSAGE_ID = "معرف الرسالة غير صالح"


def _parse_statuses(raw: Optional[str]) -> list[str]:
    """``open,pending`` → ``["open", "pending"]``. Absent / blank → the default
    (open + pending). Any unknown status → 422 (Arabic)."""
    parts = [p.strip() for p in (raw or "").split(",") if p.strip()]
    if not parts:
        return list(question_service.DEFAULT_LIST_STATUSES)
    out: list[str] = []
    for p in parts:
        if p not in question_service.QUESTION_STATUSES:
            raise LunaHTTPException(
                status_code=422, code=ErrorCode.VALIDATION_ERROR, detail=_MSG_BAD_QUESTION_STATUS,
            )
        if p not in out:
            out.append(p)
    return out


def _parse_message_id(raw: Optional[str]) -> Optional[str]:
    if raw is None or not raw.strip():
        return None
    try:
        return str(uuid_module.UUID(raw.strip()))
    except (ValueError, AttributeError):
        raise LunaHTTPException(
            status_code=422, code=ErrorCode.VALIDATION_ERROR, detail=_MSG_BAD_MESSAGE_ID,
        ) from None


@router.get("/{conversation_id}/questions", response_model=FollowUpQuestionsResponse)
async def list_follow_up_questions(
    conversation_id: str,
    # Parsed by hand (not Query constraints) so every refusal is the Arabic 422.
    status: Optional[str] = Query(
        None, description="Comma list of open,pending,answered,closed (default open,pending)",
    ),
    message_id: Optional[str] = Query(None, description="Only the questions this reply asked"),
    include: Optional[str] = Query(
        None, description="``writer``: this client shows the writer's questions too",
    ),
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """The sheet / the line under a reply / the «الأسئلة المعلقة» pill."""
    statuses = _parse_statuses(status)
    wanted_message_id = _parse_message_id(message_id)
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    # Read path: the owner, or a viewer of a shared demo conversation — whose
    # list is then empty, since rows are filtered on the CALLER's user_id. Any
    # other non-owner gets the same 404 as every conversation route.
    await run_db(verify_conversation_read_access, supabase, conversation_id, user_id)
    questions = await run_db(
        question_service.list_questions,
        supabase,
        conversation_id=conversation_id,
        user_id=user_id,
        statuses=statuses,
        message_id=wanted_message_id,
        **({"writer": True} if include == "writer" else {}),
    )
    requests = None
    if include == "writer" and writer_lead_enabled(user_id):
        requests = await run_db(
            question_service.list_writer_requests, supabase, conversation_id=conversation_id, user_id=user_id,
        )
    return FollowUpQuestionsResponse(questions=questions, writer_requests=requests)


@router.patch("/{conversation_id}/questions", response_model=UpdateQuestionsResponse)
async def update_follow_up_questions(
    conversation_id: str,
    body: UpdateQuestionsRequest,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """«تخطي» without sending anything: open → pending. Ids not in this
    conversation, not the caller's, or not open are simply not counted."""
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    await run_db(verify_conversation_ownership, supabase, conversation_id, user_id)
    updated = await run_db(
        question_service.mark_pending,
        supabase,
        conversation_id=conversation_id,
        user_id=user_id,
        question_ids=body.question_ids,
    )
    return UpdateQuestionsResponse(updated=updated)


# ============================================
# MAPPERS — raw dict → Pydantic model
# ============================================

def _to_conversation_summary(data: dict) -> ConversationSummary:
    """Map a raw conversation dict to ConversationSummary."""
    starred_at = data.get("starred_at")
    return ConversationSummary(
        conversation_id=data["conversation_id"],
        case_id=data.get("case_id"),
        title_ar=data.get("title_ar"),
        message_count=data.get("message_count", 0),
        is_active=data.get("is_active", True),
        is_starred=data.get("is_starred", starred_at is not None),
        starred_at=starred_at,
        is_demo=bool(data.get("is_demo", False)),
        demo_key=data.get("demo_key"),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        snippet=data.get("snippet"),
        match_type=data.get("match_type"),
    )


def _to_conversation_detail(data: dict) -> ConversationDetail:
    """Map a raw conversation dict to ConversationDetail."""
    starred_at = data.get("starred_at")
    return ConversationDetail(
        conversation_id=data["conversation_id"],
        case_id=data.get("case_id"),
        title_ar=data.get("title_ar"),
        message_count=data.get("message_count", 0),
        is_active=data.get("is_active", True),
        is_starred=data.get("is_starred", starred_at is not None),
        starred_at=starred_at,
        is_demo=bool(data.get("is_demo", False)),
        demo_key=data.get("demo_key"),
        model_name=data.get("model"),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        snippet=data.get("snippet"),
        match_type=data.get("match_type"),
    )
