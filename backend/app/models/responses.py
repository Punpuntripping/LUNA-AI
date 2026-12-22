"""
Pydantic response models for API endpoints.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional


from pydantic import BaseModel, SerializerFunctionWrapHandler, model_serializer


# ── Shared ────────────────────────────────────────────

class SuccessResponse(BaseModel):
    """Generic success envelope."""
    success: bool = True


# ── Auth ──────────────────────────────────────────────

class UserProfile(BaseModel):
    """Embedded user profile in auth responses."""
    user_id: str
    email: str
    full_name_ar: Optional[str] = None
    # «بماذا تحب أن نناديك؟» (migration 122). `preferred_name` is the raw
    # override (None = never answered → the settings field shows the derived
    # default); `call_name` is the resolved answer the app actually uses —
    # override first, else a first name derived from full_name_ar, else None
    # when we have no name at all. See shared/identity.py.
    preferred_name: Optional[str] = None
    call_name: Optional[str] = None
    subscription_tier: Optional[str] = None  # legacy column — superseded by plan_id
    plan_id: Optional[str] = None            # None = account not activated yet
    created_at: Optional[datetime] = None
    # Account-deletion grace window (migration 090).
    deletion_pending: bool = False
    deletion_requested_at: Optional[datetime] = None
    purge_at: Optional[datetime] = None       # server-computed: requested_at + 30 days
    # True when the account holds a password credential (migration 141). Drives
    # which form إعدادات الحساب shows (تعيين vs تغيير كلمة المرور) and which
    # branch DeleteAccountDialog confirms with. Server-resolved on purpose: the
    # client used to infer this from the Supabase session's app_metadata, which
    # still reads ["google"] after an OAuth user sets a password.
    has_password: bool = False
    # Onboarding profession segment (migration 115). None (JSON null) means
    # "never asked" and PROMPTS the frontend — degraded paths that could not
    # read the users row must send the "unknown" sentinel instead (fail-closed).
    profession_group: Optional[str] = "unknown"
    profession_label: Optional[str] = None


class LoginResponse(BaseModel):
    """POST /api/v1/auth/login"""
    access_token: str
    refresh_token: str
    user: UserProfile


class TokenResponse(BaseModel):
    """POST /api/v1/auth/refresh"""
    access_token: str
    refresh_token: str


class UserProfileResponse(BaseModel):
    """GET /api/v1/auth/me — full profile from users table."""
    user_id: str
    # The opaque RevenueCat App User ID the app passes to `Purchases.logIn`
    # (users.purchases_user_id, migration 194 A4 — security review M1). ONLY
    # here: never on the login / signup payloads, never in a URL, email or log.
    # None before 194 is applied (the app then keeps in-app purchases off).
    purchases_user_id: Optional[str] = None
    email: str
    full_name_ar: Optional[str] = None
    # See UserProfile above — same pair, same meaning (migration 122).
    preferred_name: Optional[str] = None
    call_name: Optional[str] = None
    subscription_tier: Optional[str] = None  # legacy column — superseded by plan_id
    plan_id: Optional[str] = None            # None = account not activated yet
    # When this account last activated a paid plan BY PAYING FOR IT — None for
    # free, dev, comped and expired subscriptions alike. Server-resolved
    # (`subscription_service.resolve_paid_activated_at`) because "paid" is a
    # three-column question — source + plan + a term still running — and the
    # client had no way to ask it: it inferred paid-ness from `plan_id != free`
    # and opened the post-purchase intro tour for every internal grant.
    # Absent on LoginResponse.user by design: /login does not read the
    # subscription at all, and /me lands moments later with the real answer.
    paid_activated_at: Optional[datetime] = None
    # Paid-only features (owner 2026-11-25): the writer, sources and PDF / Word
    # export. False for free and every marketing_* trial (EFFECTIVE plan); None
    # = not resolved (the /login shape) — clients treat None as allowed, the
    # server enforces regardless.
    paid_features: Optional[bool] = None
    created_at: Optional[datetime] = None
    # Account-deletion grace window (migration 090).
    deletion_pending: bool = False
    deletion_requested_at: Optional[datetime] = None
    purge_at: Optional[datetime] = None       # server-computed: requested_at + 30 days
    # See UserProfile above — same field, same meaning (migration 141).
    has_password: bool = False
    # Onboarding profession segment (migration 115). None (JSON null) = never
    # asked → the frontend shows the profession prompt. "unknown" = fail-closed
    # sentinel for degraded reads — never prompts, never written to the DB.
    profession_group: Optional[str] = "unknown"
    profession_label: Optional[str] = None


class ProfessionResponse(BaseModel):
    """PATCH /api/v1/auth/profession — echo of the stored answer."""
    profession_group: str
    profession_label: Optional[str] = None


class PreferredNameResponse(BaseModel):
    """PATCH /api/v1/auth/preferred-name — echo of the stored answer.

    ``call_name`` is re-resolved server-side rather than echoed back from the
    request, so clearing the override returns the derived default in the same
    round trip (the settings field refills with it).
    """
    preferred_name: Optional[str] = None
    call_name: Optional[str] = None


# ── Conversations ──────────────────────────────────────
# NOTE: Defined before Cases because CaseDetailResponse references ConversationSummary.

class ConversationSummary(BaseModel):
    """Conversation list item."""
    conversation_id: str
    case_id: Optional[str] = None
    title_ar: Optional[str] = None
    message_count: int = 0
    is_active: bool = True
    is_starred: bool = False
    starred_at: Optional[str] = None  # ISO string or null
    # Derived server-side from the hardcoded demo ids (``demo_service``), never
    # stored and never read back off the client. True for the shared demo
    # conversations the product tours run on — the frontend pins them, chips
    # them and renders them read-only off this flag alone, so the ids stay
    # server-side. ``demo_key`` says WHICH demo ("workspace" = the original
    # «محادثة تجريبية», "shamil" = «البحث الشامل»), so the web picks the tour
    # script; None on every other conversation.
    is_demo: bool = False
    demo_key: Optional[Literal["workspace", "shamil"]] = None
    created_at: datetime
    updated_at: datetime
    # Search-result-only fields. ``snippet`` is a ~160-char excerpt of the
    # matching message (populated only when the hit was in message content).
    # ``match_type`` is the surface that matched ("title" preferred when both).
    # Both are None outside of a search response.
    snippet: Optional[str] = None
    match_type: Optional[Literal["title", "message"]] = None


class ConversationDetail(ConversationSummary):
    """Full conversation details."""
    model_name: Optional[str] = None


class ConversationListResponse(BaseModel):
    """GET /api/v1/conversations"""
    conversations: list[ConversationSummary]
    total: int
    has_more: bool


class ConversationResponse(BaseModel):
    """Single conversation envelope."""
    conversation: ConversationDetail


# ── «أسئلة المتابعة» (search_assessor_threads.md §15) ─────
# Wire shapes: frontend/lib/contracts/follow-up-questions.ts. Deliberately NO
# why_open / thread / answer / closed_by — the model is the allow-list, so a
# stray column can never reach the client.

class FollowUpChoiceOut(BaseModel):
    label: str
    description: str = ""


class FollowUpQuestionOut(BaseModel):
    question_id: str
    message_id: Optional[str] = None  # the assistant reply that asked it
    text: str
    kind: str                          # fact | ocr | fork | priority | document
    priority: int                      # 3 «حاسم» · 2 «مهم»
    options: list[FollowUpChoiceOut] = []
    document: str = ""                 # kind document only
    seq: int = 0
    status: str                        # open | pending | answered | closed
    created_at: Optional[str] = None   # ISO, passed through as stored
    # «أسئلة الكاتب» (writer_lead_drafts.md §3.5). Absent from the JSON unless the
    # client asked for the writer's questions and the feature is on for the user.
    asked_by: Optional[str] = None     # search | writer
    multi: Optional[bool] = None       # several choices can be picked
    request_id: Optional[str] = None   # the writer request that waits for it

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler: SerializerFunctionWrapHandler):
        return _without_none(handler(self), ("asked_by", "multi", "request_id"))


def _without_none(data, keys: tuple[str, ...]):
    if isinstance(data, dict):
        for key in keys:
            if data.get(key) is None:
                data.pop(key, None)
    return data


class WriterRequestOut(BaseModel):
    """A writing request waiting for the answers to its questions."""
    request_id: str
    before: str                        # summarize | expand | rewrite | edit | new_document
    asked_at: str
    item_id: Optional[str] = None      # the draft it is about
    draft_no: Optional[int] = None
    question_ids: list[str] = []


class FollowUpQuestionsResponse(BaseModel):
    """GET /api/v1/conversations/{conversation_id}/questions"""
    questions: list[FollowUpQuestionOut]
    writer_requests: Optional[list[WriterRequestOut]] = None

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler: SerializerFunctionWrapHandler):
        return _without_none(handler(self), ("writer_requests",))


class UpdateQuestionsResponse(BaseModel):
    """PATCH /api/v1/conversations/{conversation_id}/questions"""
    updated: int


# ── Cases ──────────────────────────────────────────────

class CaseSummary(BaseModel):
    """Case list item."""
    case_id: str
    case_name: str
    case_type: str
    status: str
    priority: str
    description: Optional[str] = None
    case_number: Optional[str] = None
    court_name: Optional[str] = None
    conversation_count: int = 0
    document_count: int = 0
    created_at: datetime
    updated_at: datetime


class CaseDetail(CaseSummary):
    """Full case details."""
    parties: Optional[dict] = None


class CaseStats(BaseModel):
    """Aggregated statistics for a case."""
    total_conversations: int = 0
    total_documents: int = 0
    total_memories: int = 0


class CaseListResponse(BaseModel):
    """GET /api/v1/cases"""
    cases: list[CaseSummary]
    total: int
    page: int
    per_page: int


class CreateCaseResponse(BaseModel):
    """POST /api/v1/cases — returns case + first conversation."""
    case: CaseDetail
    first_conversation_id: str


class CaseResponse(BaseModel):
    """Single case envelope (for update/archive)."""
    case: CaseDetail


class CaseDetailResponse(BaseModel):
    """GET /api/v1/cases/{case_id} — case + conversations + stats."""
    case: CaseDetail
    conversations: list[ConversationSummary]
    stats: CaseStats


# ── Messages ──────────────────────────────────────────

class AttachmentResponse(BaseModel):
    """Attachment metadata within a message."""
    id: str
    document_id: str
    attachment_type: str
    filename: str
    file_size: Optional[int] = None
    # ``workspace_items.kind`` of the attached item (embedded by the service
    # via the migration-088 FK join). Lets the frontend chip distinguish an
    # uploaded file from a blog/analysis item attached from within the convo.
    kind: Optional[str] = None


class MessageResponse(BaseModel):
    """Single message in a conversation."""
    message_id: str
    conversation_id: str
    role: str
    content: str
    model: Optional[str] = None
    attachments: list[AttachmentResponse] = []
    metadata: dict = {}
    created_at: str
    # Window B Tasks 5–7: workspace_items linked to this message.
    # ``artifact_ids`` — items this assistant message produced; drives the
    #   inline source chip + clickable [n] citations.
    # ``referenced_item_ids`` — items the planner pointed back to via
    #   build_artifact=False; drives the "راجع البطاقة السابقة" chip.
    # Both are None for user, agent_question, and pre-Window-B rows.
    artifact_ids: Optional[list[str]] = None
    referenced_item_ids: Optional[list[str]] = None


class MessageListResponse(BaseModel):
    """GET /api/v1/conversations/{conversation_id}/messages"""
    messages: list[MessageResponse]
    has_more: bool
    # True while this conversation has a live run in this process (snapshotted
    # BEFORE the messages read). An empty assistant placeholder with
    # run_active=False has nothing left to fill it — the run died (restart /
    # deploy) — so the client fails it instead of showing «ريحان يفكّر».
    run_active: bool = False


# ── Documents ─────────────────────────────────────────

class DocumentResponse(BaseModel):
    """Single document metadata."""
    document_id: str
    case_id: str
    document_name: str
    mime_type: str
    file_size_bytes: int
    extraction_status: str
    created_at: str


class DocumentListResponse(BaseModel):
    """GET /api/v1/cases/{case_id}/documents"""
    documents: list[DocumentResponse]
    total: int


class DownloadResponse(BaseModel):
    """GET /api/v1/documents/{document_id}/download"""
    url: str
    expires_at: str


# ── Memories ──────────────────────────────────────────

class MemoryResponse(BaseModel):
    """Single memory entry."""
    memory_id: str
    case_id: str
    memory_type: str
    content_ar: str
    confidence_score: Optional[float] = None
    created_at: str
    updated_at: str


class MemoryListResponse(BaseModel):
    """GET /api/v1/cases/{case_id}/memories"""
    memories: list[MemoryResponse]
    total: int


# ── Workspace items (post-026) ───────────────────────────


class WorkspaceItemPreview(BaseModel):
    """The WI preview lock on one item (``.claude/plans/wi_preview_lock.md`` §4).

    Present only on a LOCKED item — a free user's agent report / draft created
    after launch. ``content_md`` is then the visible part (~40% of the body,
    cut at a block / sentence boundary) followed by one fixed Arabic line for
    clients that predate this field (``LEGACY_WALL_SUFFIX``, which new clients
    strip). ``shown_chars`` / ``total_chars`` count characters of the visible
    part (without that line) and of the whole stored body;
    ``hidden_ref_count`` = used citations that only the hidden part cites.
    """
    locked: bool = True
    shown_chars: int
    total_chars: int
    hidden_ref_count: int = 0


class WorkspaceItemResponse(BaseModel):
    """Single workspace item.

    Replaces ArtifactResponse. ``artifact_type`` is gone -- subtype now lives
    in ``metadata.subtype`` and is treated as a free-form string by the
    backend.
    """
    item_id: str
    user_id: str
    conversation_id: Optional[str] = None
    case_id: Optional[str] = None
    message_id: Optional[str] = None
    # Migration 052: conversation-scoped 1-based alias — the "{seq}" in the
    # «WI-{seq}» the router/planner speak OUT LOUD to the user ("حفظته … (WI-1)").
    # The UI renders it as a badge on the card so that sentence resolves to a
    # visible thing. NULL for items with no conversation home.
    wi_seq: Optional[int] = None
    agent_family: Optional[str] = None
    kind: str
    created_by: str
    title: str
    content_md: Optional[str] = None
    storage_path: Optional[str] = None
    document_id: Optional[str] = None
    is_visible: bool = True
    # User 👍/👎 rating: 'up' | 'down' | None (migration 073).
    feedback: Optional[str] = None
    metadata: dict = {}
    created_at: str
    updated_at: str
    # WI preview lock — set only on a locked item. See WorkspaceItemPreview.
    preview: Optional[WorkspaceItemPreview] = None
    # «ملفاتي» (my_files.md §11): the file card's two summary lines — plain
    # text, ≤ 280 chars, "" when the summary is not written yet. Set on
    # ``kind='attachment'`` only; every other kind leaves it None (absent).
    summary_preview: Optional[str] = None
    # Attachments only, and only when True (files_service.reattach_advised):
    # «ننصح بإعادة إرفاق هذا الملف». Absent from the JSON otherwise.
    reattach_advised: Optional[bool] = None
    # Drafts as threads (migration 257, writer_lead_drafts.md §3.6). Absent from
    # the JSON for an item that is not a draft, and while the feature is off.
    draft_thread_id: Optional[str] = None
    draft_no: Optional[int] = None
    based_on_item_id: Optional[str] = None
    change_label: Optional[str] = None

    @model_serializer(mode="wrap")
    def _omit_absent_preview(self, handler: SerializerFunctionWrapHandler):
        # (No return annotation on purpose: with one, the OpenAPI serialization
        # schema of this model collapses to a bare object.)
        # An open item serializes WITHOUT the key, so every response is
        # byte-identical to before the lock existed (always, while
        # WI_PREVIEW_LOCK_ENABLED is off). Clients read a missing key as open.
        # ``summary_preview`` follows the same rule: a non-attachment item
        # serializes exactly as before the field existed.
        data = handler(self)
        if isinstance(data, dict):
            for key in (
                "preview", "summary_preview", "reattach_advised",
                "draft_thread_id", "draft_no", "based_on_item_id", "change_label",
            ):
                if data.get(key) is None:
                    data.pop(key, None)
        return data


class WorkspaceItemListResponse(BaseModel):
    """GET /api/v1/conversations/{id}/workspace or cases/{id}/workspace"""
    items: list[WorkspaceItemResponse]
    total: int


# ── «ملفاتي» — the user's files (.claude/plans/my_files.md §11) ──────────
# Field names are the contract the web client is built against: additive
# changes only.

#: ``agents/memory/artifact_summarizer/models.py`` ``DocType`` — the summarizer's
#: ``metadata.doc_type``. A drift test in backend/tests/test_files_service.py
#: keeps the two lists equal. ``corrupted`` (2026-12-10) is additive: the web and
#: app clients coerce a label they do not know to untyped ("other" group).
FileDocType = Literal[
    "judgment", "hearing_minutes", "claim", "memo", "contract", "chat", "letter",
    "financial", "official_record", "expert_report", "statement", "user_notes",
    "reference", "other", "corrupted",
]


class LibraryFile(BaseModel):
    """One row of GET /api/v1/files — light: no text, no full summary."""
    item_id: str
    title: str
    filename: Optional[str] = None           # metadata.filename (the upload's own name)
    mime_type: Optional[str] = None
    doc_type: Optional[FileDocType] = None   # None = no type yet
    summary_preview: str = ""                # plain text, ≤ 280 chars
    page_count: Optional[int] = None
    chars: int = 0                           # length of the extracted text
    has_sections: bool = False               # a map exists and is not stale
    original_available: bool = False         # the original file can still be opened
    conversation_id: Optional[str] = None
    wi_seq: Optional[int] = None
    copies: int = 1                          # identical files folded into this row
    created_at: str
    reattach_advised: bool = False           # «ننصح بإعادة إرفاق هذا الملف» (no reason shown)
    original_purged: bool = False            # the retention sweep removed the original
    # Phase 2 (my_files_phase2.md §D): the user_files row behind this item. Set
    # only while the files read switch is on; absent from the JSON otherwise,
    # so the response is byte-identical to Phase 1 with the switch off.
    file_id: Optional[str] = None

    @model_serializer(mode="wrap")
    def _omit_absent_file_id(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        if isinstance(data, dict) and data.get("file_id") is None:
            data.pop("file_id", None)
        return data


class LibraryFileListResponse(BaseModel):
    """GET /api/v1/files — newest first, at most 500."""
    files: list[LibraryFile]
    total: int
    type_counts: dict[str, int]              # keys: a FileDocType, or "untyped"


class FilePinnedText(BaseModel):
    """«النصوص المثبّتة» — one official article the file cites, in the library's
    current wording (FILE_PINNED_TEXTS_UI_*)."""
    article_id: str
    title: str                               # «المادة 77 من نظام العمل»
    text: str


class FileSection(BaseModel):
    """One shown section of an opened file (boilerplate / repeats left out)."""
    seq: int
    what: str
    is_metadata: bool
    page_from: Optional[int] = None
    page_to: Optional[int] = None
    document_index: Optional[int] = None     # index into ``documents``; None = one document
    content_md: str
    # seg-v5.2: whose words the section carries. All None on older maps.
    owner_class: Optional[str] = None        # fixed key (claimant, respondent, court, expert…)
    owner: Optional[str] = None              # the document's own role words («المدعى عليه الثاني»)
    brought_by: Optional[str] = None         # the party that filed it, when not the owner
    # The official articles this section cites. Empty with FILE_PINNED_TEXTS_UI off.
    pinned_texts: list[FilePinnedText] = []


class FileDocument(BaseModel):
    """One document inside a file that holds several."""
    name: str


class LibraryFileDetail(LibraryFile):
    """GET /api/v1/files/{item_id} — everything the opened file needs."""
    summary: Optional[str] = None            # full markdown summary
    content_md: str = ""                     # full extracted text
    documents: list[FileDocument] = []       # empty unless 2+ documents
    sections: Optional[list[FileSection]] = None  # None = no map or a stale map
    # A file shown as full text (no sections): the articles it cites, each once.
    # With sections they ride on each section instead.
    pinned_texts: list[FilePinnedText] = []


class FileMatch(BaseModel):
    """An existing copy of the file the user is about to upload."""
    item_id: str
    title: str
    created_at: str
    same_conversation: bool
    wi_seq: Optional[int] = None


class FileMatchResponse(BaseModel):
    """POST /api/v1/files/match"""
    match: Optional[FileMatch] = None


class FilesStatusResponse(BaseModel):
    """GET /api/v1/files/status — whether «الملفات» is on for the caller."""
    enabled: bool
    #: «الأوجه» in an opened file (ANGLE_MAP_UI_*) — only ever true with ``enabled``.
    angle_maps: bool = False
    #: «النصوص المثبّتة» on the file and the card under «الملفات»
    #: (FILE_PINNED_TEXTS_UI_*) — only ever true with ``enabled``.
    pinned_texts: bool = False


# ── «الأوجه» — GET /api/v1/files/angle-maps[/{map_id}] (.claude/plans/angle_map_ui.md)

class AngleSectionRefOut(BaseModel):
    ref: str
    side: Optional[Literal["own", "opp", "neutral"]] = None


class AngleOut(BaseModel):
    seq: int
    kind: Literal["strengthen", "attack", "answer"]
    strength: Literal["strong", "medium", "weak"]
    for_side: str = ""
    for_party: str = ""
    title: str = ""
    argument: str = ""
    legal_question: str = ""
    weakness: str = ""
    ocr_suspect: bool = False
    sections: list[AngleSectionRefOut] = []


class AngleGapOut(BaseModel):
    kind: Literal["missing", "contradiction", "unanswered"]
    issue: str = ""
    ocr_suspect: bool = False
    sections: list[AngleSectionRefOut] = []


class AngleMapSectionOut(BaseModel):
    ref: str
    document: int
    seq: int
    what: str = ""
    value: str = ""
    owner_class: Optional[str] = None
    owner: Optional[str] = None
    brought_by: Optional[str] = None
    page_from: Optional[int] = None
    page_to: Optional[int] = None
    side: Optional[Literal["own", "opp", "neutral"]] = None
    content_md: str = ""
    # The official articles this section cites. Empty with FILE_PINNED_TEXTS_UI off.
    pinned_texts: list[FilePinnedText] = []


class AngleMapDocumentOut(BaseModel):
    index: int
    item_id: str
    title: str = ""
    doc_type: Optional[str] = None
    wi_seq: Optional[int] = None


class AngleMapByDocumentOut(BaseModel):
    document: int
    side: str = ""
    party: str = ""


class AngleMapClientOut(BaseModel):
    side: str = ""
    party: str = ""
    basis: str = ""
    confidence: Literal["clear", "likely", "unclear"] = "unclear"
    by_document: list[AngleMapByDocumentOut] = []


class AngleMapLeftOutOut(BaseModel):
    item_id: str
    title: str = ""
    reason: str = ""


class AngleMapOut(BaseModel):
    map_id: str
    conversation_id: Optional[str] = None
    conversation_title: Optional[str] = None
    message_id: Optional[str] = None
    created_at: str = ""
    prompt_version: str = ""
    client: AngleMapClientOut
    documents: list[AngleMapDocumentOut] = []
    left_out: list[AngleMapLeftOutOut] = []
    sections: list[AngleMapSectionOut] = []
    angles: list[AngleOut] = []
    gaps: list[AngleGapOut] = []


class AngleKindCountsOut(BaseModel):
    strengthen: int = 0
    attack: int = 0
    answer: int = 0


class AngleMapSummaryOut(BaseModel):
    """One row of GET /api/v1/files/angle-maps — a map without its sections or angles."""
    map_id: str
    conversation_id: Optional[str] = None
    conversation_title: Optional[str] = None
    message_id: Optional[str] = None
    created_at: str = ""
    documents: list[AngleMapDocumentOut] = []
    angle_count: int = 0
    kinds: AngleKindCountsOut = AngleKindCountsOut()


class AngleMapListResponse(BaseModel):
    """GET /api/v1/files/angle-maps — the caller's fresh maps, newest first."""
    maps: list[AngleMapSummaryOut] = []


# ── Preferences ──────────────────────────────────────────

class PreferencesResponse(BaseModel):
    """GET/PATCH /api/v1/preferences"""
    user_id: str
    preferences: dict


class MarketingEmailResponse(BaseModel):
    """GET/PATCH /api/v1/preferences/marketing-email"""
    marketing_opt_in: bool


# ── Templates (قوالبي — per-user markdown templates) ────

class TemplateResponse(BaseModel):
    """One template: a قالب خاص (user_templates row, ``scope='user'``) or a
    قالب عام (repo file, ``scope='system'`` — read-only, no user_id/timestamps)."""
    template_id: str
    user_id: Optional[str] = None
    title: str
    content_md: str = ""
    created_by: str = "user"
    metadata: dict = {}
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    scope: Literal["user", "system"] = "user"
    subtype: Optional[str] = None
    court: Optional[str] = None
    sources: list[str] = []


class TemplateListResponse(BaseModel):
    """GET /api/v1/templates"""
    templates: list[TemplateResponse]


class IngestTemplateResponse(BaseModel):
    """POST /api/v1/templates/ingest

    ``ok=True`` carries the new template_id + title. ``ok=False`` carries the
    Arabic ``error`` message (the failure path never raises a 5xx for the
    frontend chip — it renders ``error`` in place)."""
    ok: bool
    template_id: str | None = None
    title: str | None = None
    error: str | None = None


# ── Blog / public share-by-link (مدونة) ─────────────────


class BlogPostPublicResponse(BaseModel):
    """GET /api/v1/public/blog/{token} — anonymous read of a snapshot.

    ``references`` is the stored ``references_json`` array verbatim (a list of
    serialized ``Reference`` dicts); typed as ``list[dict]`` so the snapshot
    passes through unchanged regardless of Reference schema drift.
    """
    question_text: str
    title: Optional[str] = None
    content_md: str
    references: list[dict] = []
    subtype: Optional[str] = None
    created_at: str
    # Share template: 'question' (السؤال + answer) or 'title' (مدونة article).
    display_mode: str = "question"


class ShareDraftResponse(BaseModel):
    """GET /api/v1/workspace/{item_id}/share-draft"""
    default_question: str
    # Pre-fill for the مدونة (title) template — the artifact's own title.
    default_title: Optional[str] = None


class ShareArtifactResponse(BaseModel):
    """POST /api/v1/workspace/{item_id}/share"""
    token: str
    public_url: str


class BlogCardPublic(BaseModel):
    """One card in the public blog gallery (/blog) — anonymous."""
    token: str
    title: Optional[str] = None
    snippet: str = ""
    subtype: Optional[str] = None
    view_count: int = 0
    created_at: str


class PublicBlogsResponse(BaseModel):
    """GET /api/v1/public/blogs — anonymous listing of public مدونة posts."""
    posts: list[BlogCardPublic] = []


class MyBlogItem(BaseModel):
    """One row in مدوناتي (the caller's own blogs) — owner-scoped.

    ``is_imported`` = the row is a snapshot copy saved from someone else's
    share link (``source_post_id`` set), not authored by the caller.
    """
    post_id: str
    token: str
    title: Optional[str] = None
    snippet: str = ""
    subtype: Optional[str] = None
    display_mode: str = "question"
    is_public: bool = False
    is_imported: bool = False
    created_at: str


class MyBlogsResponse(BaseModel):
    """GET /api/v1/blogs/mine — the caller's own blogs.

    ⚠ ``can_publish_public`` was REMOVED on 2026-09-02 (``blog_subjects.md``
    §8). It mirrored ``users.can_access_blog``, the curation gate that has been
    retired: the public wing is ``public_blogs`` now, written by the service
    key, so nothing this response could say about curation is true any more.
    Publishing a ``blog_posts`` row stays owner-scoped, which needs no flag.
    Do not re-add the field to "keep the client happy" — the frontend dropped
    it in the same change, and ``response_model`` would silently strip it.
    """
    posts: list[MyBlogItem] = []


class ImportBlogResponse(BaseModel):
    """POST /api/v1/blogs/import — save a shared blog into مدوناتي.

    ``already_saved`` = the caller already held a live post for this root
    (authored it, or imported it before); ``post`` is that existing row.
    """
    post: MyBlogItem
    already_saved: bool = False


class PublicBlogSubjectRef(BaseModel):
    """One subject chip under a blog's byline — links to /blog/{slug}.

    Only ACTIVE subjects are ever projected here: a chip for a retired subject
    would link to a page that 404s.
    """
    slug: str
    label_ar: str


class PublicBlogSubject(BaseModel):
    """One entry in the browse vocabulary (مواضيع) — GET /public/blogs/subjects.

    ``blog_count`` counts blogs whose CURRENT version is public + published +
    not deleted. It is what the hub cap (blog_subjects plan D13) and the ``>=1``
    sitemap filter (§7) key on — *a listed section with an empty urlset is a
    file Google refetches hourly to learn nothing.*
    """
    slug: str
    label_ar: str
    description_ar: Optional[str] = None
    sort_rank: int = 0
    blog_count: int = 0


class PublicBlogCard(BaseModel):
    """One card in the public blog gallery / a subject feed.

    Addressed by ``slug``, never a token: a public blog is open by default
    (blog_subjects plan D17), so the slug is the whole address. ``type`` is
    carried by the BLOG (D3) and renders as a badge — never a URL.
    """
    slug: str
    title: str
    type: str
    snippet: str = ""
    subjects: list[PublicBlogSubjectRef] = []
    view_count: int = 0
    created_at: str
    updated_at: Optional[str] = None


class PublicBlogListResponse(BaseModel):
    """GET /api/v1/public/blogs — the anonymous gallery feed, newest first."""
    blogs: list[PublicBlogCard] = []


class PublicBlogSubjectsResponse(BaseModel):
    """GET /api/v1/public/blogs/subjects — the full browse vocabulary."""
    subjects: list[PublicBlogSubject] = []


class PublicBlogSubjectFeedResponse(BaseModel):
    """GET /api/v1/public/blogs/subjects/{slug} — one subject's blogs."""
    subject: PublicBlogSubject
    blogs: list[PublicBlogCard] = []


class PublicBlogRelatedResponse(BaseModel):
    """GET /api/v1/public/blogs/{slug}/related — «اقرأ تاليًا».

    The SAME ``PublicBlogCard`` the gallery and the subject feeds return, on
    purpose: three surfaces, one client contract, one card component. The list
    is ranked (most shared أنظمة first) and is EMPTY rather than padded when
    nothing shares a topic — the caller renders no strip at all in that case.
    """
    blogs: list[PublicBlogCard] = []


class PublicBlogDetailResponse(BaseModel):
    """GET /api/v1/public/blogs/{slug} — one blog, the CURRENT version.

    ⚠ ``is_public`` is part of the contract, not decoration. This endpoint also
    serves RETRACTED blogs (``is_public=false``): retraction delists, it does
    not delete and does not unpublish, so the URL keeps resolving for anyone
    holding the link (plan §5). The frontend reads this flag to set
    ``robots: noindex`` (§7) — that, and not a 404, is what deindexes it.

    ⚠ Every field here must stay declared: ``response_model`` STRIPS undeclared
    keys, and a silently-dropped ``is_public`` would mean ``robots`` never goes
    ``noindex``.

    ``references`` is the stored ``references_json`` array verbatim (serialized
    ``Reference`` dicts), typed ``list[dict]`` so it passes through unchanged
    regardless of Reference schema drift. The FIELD is named for the client, not
    for the column: ``BlogArticleView`` and ``ReferencePanel`` read
    ``references`` on ``BlogPostPublicResponse`` already, so both blog surfaces
    hand the reading UI the same shape and neither needs a mapping layer.
    """
    is_public: bool
    slug: str
    title: str
    type: str
    subjects: list[PublicBlogSubjectRef] = []
    content_md: str
    references: list[dict] = []
    question_text: str = ""
    created_at: str
    updated_at: Optional[str] = None


class BlogItemResponse(BaseModel):
    """POST /api/v1/conversations/{id}/blog-items — blog → conversation.

    The copy is a ``kind='agent_search'`` workspace item (تحليل قانوني) whose
    ``workspace_item_references`` rows are materialized from the original
    shared item, so it gets the same المراجع treatment as a native search
    output. ``already_attached`` = a live import for this root post already
    exists in the conversation; ``item`` is that existing row.
    """
    item: WorkspaceItemResponse
    already_attached: bool = False


# ── Resumable uploads (TUS) ─────────────────────────────


class UploadInitResponse(BaseModel):
    """Response from the ``/init`` step of a resumable upload.

    Exactly one of ``document_id`` / ``item_id`` is set:
        * ``document_id`` — case-documents flow (POST /cases/{id}/documents/init)
        * ``item_id``     — chat-attachment flow
          (POST /conversations/{id}/workspace/attachments/init)

    ``upload_url`` is the Supabase TUS endpoint; the browser PATCHes file
    chunks there with its existing Supabase access token as Bearer. RLS
    (migration 045) restricts writes to ``storage_path``'s prefix.
    ``expires_at`` is a client-side sanity bound; storage allows ~24 h.
    """
    document_id: Optional[str] = None
    item_id: Optional[str] = None
    storage_path: str
    bucket: str
    upload_url: str
    expires_at: datetime
