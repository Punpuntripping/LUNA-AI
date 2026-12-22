"""
Pydantic request models for API endpoints.
"""
from __future__ import annotations

import uuid as _uuid
from typing import Any, Literal, Optional

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from shared.identity import MAX_CALL_NAME_LEN, clean_name


def _reject_null_bytes(v: str) -> str:
    """Reject strings containing null bytes (PostgreSQL incompatible)."""
    if v and "\x00" in v:
        raise ValueError("يحتوي النص على أحرف غير مسموحة")
    return v


# ── Auth ──────────────────────────────────────────────

class LoginRequest(BaseModel):
    """POST /api/v1/auth/login"""
    email: EmailStr
    password: str = Field(..., min_length=1)


class RefreshRequest(BaseModel):
    """POST /api/v1/auth/refresh"""
    refresh_token: str = Field(..., min_length=1)


class DeleteAccountRequest(BaseModel):
    """POST /api/v1/auth/delete-account

    ``password`` is optional at the schema level only: Google-OAuth-only users
    have no password identity to re-enter. Whether it is actually required is
    decided SERVER-side (live GoTrue identity check), never by the client.
    """
    password: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    """POST /api/v1/auth/change-password"""
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8)  # mirrors the signup rule (LoginForm.tsx)


class SetPasswordRequest(BaseModel):
    """POST /api/v1/auth/set-password

    First password for an account that has none (Google-OAuth-only signups —
    the majority of the user base). There is deliberately no ``current_password``
    because there is nothing to re-enter; the route instead refuses outright
    unless the server confirms the account is password-less, so this can never
    become a password-overwrite endpoint that skips re-authentication.
    """
    new_password: str = Field(..., min_length=8)  # mirrors the signup rule (LoginForm.tsx)


class UpdateProfessionRequest(BaseModel):
    """PATCH /api/v1/auth/profession — onboarding profession answer.

    ``profession_label`` (the finer segment — chip pick or free-typed «أخرى»
    text) is only meaningful for the specialist/individual groups; the route
    forces it to None for the others, mirroring the DB comment on
    users.profession_label (migration 115).
    """
    profession_group: str = Field(..., min_length=1)
    profession_label: Optional[str] = Field(None, max_length=120)

    @field_validator("profession_group")
    @classmethod
    def check_profession_group(cls, v: str) -> str:
        allowed = {"legal", "entrepreneur", "specialist", "individual", "declined"}
        if v not in allowed:
            raise ValueError("قيمة المهنة غير صحيحة")
        return v

    @field_validator("profession_label", mode="before")
    @classmethod
    def clean_profession_label(cls, v):
        if not isinstance(v, str):
            return v
        v = _reject_null_bytes(v).strip()
        return v or None


class UpdatePreferredNameRequest(BaseModel):
    """PATCH /api/v1/auth/preferred-name — «بماذا تحب أن نناديك؟» (migration 122).

    ``preferred_name`` is nullable on purpose: sending null (or an empty
    string, which the validator folds to null) CLEARS the override, and the
    app goes back to deriving a first name from ``full_name_ar``.

    This value is rendered into the router's instructions, so it is normalised
    here rather than trusted: ``clean_name`` strips control characters and line
    breaks (a newline is the cheapest way to fake an instruction block) and
    caps the length at ``MAX_CALL_NAME_LEN``, which is also the column width.
    """
    preferred_name: Optional[str] = Field(None, max_length=MAX_CALL_NAME_LEN)

    @field_validator("preferred_name", mode="before")
    @classmethod
    def clean_preferred_name(cls, v):
        if not isinstance(v, str):
            return v
        return clean_name(_reject_null_bytes(v))


# ── Cases ──────────────────────────────────────────────

class CreateCaseRequest(BaseModel):
    """POST /api/v1/cases"""
    case_name: str = Field(..., min_length=2, max_length=255)
    case_type: str = Field(default="عام")
    description: Optional[str] = Field(None, max_length=2000)
    case_number: Optional[str] = Field(None, max_length=100)
    court_name: Optional[str] = Field(None, max_length=255)
    priority: str = Field(default="medium")

    @field_validator("case_name", "description", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


class UpdateCaseRequest(BaseModel):
    """PUT /api/v1/cases/{case_id}"""
    case_name: Optional[str] = Field(None, min_length=2, max_length=255)
    case_type: Optional[str] = None
    description: Optional[str] = Field(None, max_length=2000)
    case_number: Optional[str] = Field(None, max_length=100)
    court_name: Optional[str] = Field(None, max_length=255)
    priority: Optional[str] = None

    @field_validator("case_name", "description", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


class UpdateCaseStatusRequest(BaseModel):
    """PATCH /api/v1/cases/{case_id}/status"""
    status: str = Field(...)


# ── Conversations ──────────────────────────────────────

class CreateConversationRequest(BaseModel):
    """POST /api/v1/conversations"""
    case_id: Optional[str] = None  # UUID string or null for general convo


class UpdateConversationRequest(BaseModel):
    """PATCH /api/v1/conversations/{conversation_id}

    Rename (``title_ar``) and star toggle (``starred``) share the same PATCH.
    At least one of the two fields must be supplied.
    """
    title_ar: Optional[str] = Field(None, min_length=1, max_length=500)
    starred: Optional[bool] = None

    @field_validator("title_ar", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @model_validator(mode="after")
    def at_least_one_field(self) -> "UpdateConversationRequest":
        if self.title_ar is None and self.starred is None:
            raise ValueError("يجب تحديد العنوان أو حالة التمييز")
        return self


# ── Messages ──────────────────────────────────────────

class PlanChoice(BaseModel):
    """A «بحث شامل» plan-card button (frontend/lib/contracts/extended-plan.ts
    ``PlanChoicePayload``): the card's paused run + the option pressed."""
    run_id: str = Field(..., min_length=1, max_length=64)
    option: Literal["plan", "cheaper", "ordinary"]


_MSG_BAD_QUESTION_ID = "معرف السؤال غير صالح"
_MSG_BAD_DOCUMENT_ID = "معرف المستند غير صالح"


def _canonical_uuid(v: Any, message: str) -> str:
    """``v`` as a canonical (lower-case, hyphenated) UUID string, or ValueError
    with the Arabic ``message``. Ids reach Postgres ``uuid`` columns: a malformed
    one would otherwise surface as a 500 from PostgREST."""
    if not isinstance(v, str):
        raise ValueError(message)
    try:
        return str(_uuid.UUID(v.strip()))
    except (ValueError, AttributeError):
        raise ValueError(message) from None


def _uuid_list(values: Optional[list], message: str) -> Optional[list[str]]:
    """Canonical UUIDs, first occurrence kept. ``None`` stays ``None``."""
    if values is None:
        return None
    out: list[str] = []
    for v in values:
        u = _canonical_uuid(v, message)
        if u not in out:
            out.append(u)
    return out


class QuestionAnswer(BaseModel):
    """One answer from the «أسئلة المتابعة» sheet
    (frontend/lib/contracts/follow-up-questions.ts ``FollowUpAnswer``; the
    display-only ``document_names`` never reaches the backend — extra keys are
    ignored)."""
    question_id: str
    choice: Optional[str] = Field(None, max_length=300)
    text: Optional[str] = Field(None, max_length=4_000)
    # Files attached to a document question (also sent in ``attachment_ids``).
    document_ids: Optional[list[str]] = Field(None, max_length=10)
    # A question that takes several choices («اختر ما ينطبق»): all of them, the
    # first also in ``choice``. Absent for a single choice.
    choices: Optional[list[str]] = Field(None, max_length=10)

    @field_validator("choices")
    @classmethod
    def check_choices(cls, v):
        for c in v or []:
            if len(c) > 300:
                raise ValueError("الاختيار أطول من المسموح")
            _reject_null_bytes(c)
        return v

    @field_validator("question_id", mode="before")
    @classmethod
    def check_question_id(cls, v):
        return _canonical_uuid(v, _MSG_BAD_QUESTION_ID)

    @field_validator("choice", "text", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @field_validator("document_ids")
    @classmethod
    def check_document_ids(cls, v):
        return _uuid_list(v, _MSG_BAD_DOCUMENT_ID)


class SendMessageRequest(BaseModel):
    """POST /api/v1/conversations/{conversation_id}/messages"""
    content: str = Field(..., min_length=1, max_length=10_000)
    attachment_ids: Optional[list[str]] = None  # document_ids to attach to the message
    # Set only by a plan-card button (``content`` is then the button's label);
    # absent / null for every typed message.
    plan_choice: Optional[PlanChoice] = None
    # What this client can show (search_assessor_threads.md §15.4 d):
    # ``["follow_up_sheet"]`` makes the responder stop asking in the bubble.
    # Absent on old app builds — they keep today's behaviour.
    client_features: Optional[list[str]] = Field(None, max_length=10)
    # «أسئلة المتابعة» sheet (§15.4 e): the answers sent with this message
    # (``content`` is the text the client built: «السؤال من ريحان: …» /
    # «الجواب من المستخدم: …» per answer — «س: …» / «ج: …» from old app builds;
    # nothing here reads it) and the questions skipped in the same sheet. Both
    # absent on a typed message.
    question_answers: Optional[list[QuestionAnswer]] = Field(None, max_length=10)
    skipped_question_ids: Optional[list[str]] = Field(None, max_length=30)
    # The draft open on the user's screen (writer_lead_drafts.md §3.6): what a
    # writing request in this message applies to. A hint: the planner looks it up
    # among the user's own drafts of this conversation, so any other id is ignored.
    open_item_id: Optional[str] = None
    # «اكتب مباشرة» on the writer's questions: go on without the answers.
    writer_choice: Optional[Literal["write_now"]] = None

    @field_validator("open_item_id", mode="before")
    @classmethod
    def check_open_item_id(cls, v):
        return v if v is None else _canonical_uuid(v, _MSG_BAD_DOCUMENT_ID)

    @field_validator("writer_choice", mode="before")
    @classmethod
    def check_writer_choice(cls, v):
        # Ahead of the Literal check, so the refusal reads in Arabic.
        if v not in (None, "write_now"):
            raise ValueError("الاختيار غير صالح")
        return v

    @field_validator("content", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @field_validator("client_features")
    @classmethod
    def check_client_features(cls, v):
        if v is None:
            return v
        for f in v:
            if len(f) > 40:
                raise ValueError("اسم الميزة أطول من المسموح")
            _reject_null_bytes(f)
        return v

    @field_validator("skipped_question_ids")
    @classmethod
    def check_skipped_question_ids(cls, v):
        return _uuid_list(v, _MSG_BAD_QUESTION_ID)


class UpdateQuestionsRequest(BaseModel):
    """PATCH /api/v1/conversations/{conversation_id}/questions — «تخطي» without
    sending anything. Only ``open`` → ``pending``."""
    question_ids: list[str] = Field(..., min_length=1, max_length=50)
    status: Literal["pending"]

    @field_validator("question_ids")
    @classmethod
    def check_question_ids(cls, v):
        return _uuid_list(v, _MSG_BAD_QUESTION_ID)

    @field_validator("status", mode="before")
    @classmethod
    def check_status(cls, v):
        # Ahead of the Literal check, so the refusal reads in Arabic.
        if v != "pending":
            raise ValueError("حالة السؤال غير صالحة")
        return v


# ── Memories ──────────────────────────────────────────

class CreateMemoryRequest(BaseModel):
    """POST /api/v1/cases/{case_id}/memories"""
    memory_type: str  # fact, document_reference, strategy, deadline, party_info
    content_ar: str = Field(..., min_length=1, max_length=5_000)

    @field_validator("content_ar", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


class UpdateMemoryRequest(BaseModel):
    """PATCH /api/v1/memories/{memory_id}"""
    content_ar: Optional[str] = Field(None, max_length=5_000)
    memory_type: Optional[str] = None

    @field_validator("content_ar", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


# ── Workspace items (post-026) ─────────────────────────

class UpdateWorkspaceItemRequest(BaseModel):
    """PATCH /api/v1/workspace/{item_id}

    Same shape as the legacy artifact update -- only title and content_md.
    """
    title: Optional[str] = None
    content_md: Optional[str] = None


# ── Preferences ──────────────────────────────────────────

class UpdatePreferencesRequest(BaseModel):
    """PATCH /api/v1/preferences"""
    preferences: dict


class UpdateMarketingEmailRequest(BaseModel):
    """PATCH /api/v1/preferences/marketing-email"""
    marketing_opt_in: bool


# ── Templates (قوالبي — per-user markdown templates) ────

class CreateTemplateRequest(BaseModel):
    """POST /api/v1/templates"""
    title: str = Field(..., min_length=1, max_length=500)
    content_md: str = Field(default="", max_length=200_000)

    @field_validator("title", "content_md", mode="before")
    @classmethod
    def check_template_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: str) -> str:
        # min_length=1 still admits whitespace-only — the title is mandatory.
        if not v.strip():
            raise ValueError("عنوان القالب مطلوب")
        return v.strip()


class UpdateTemplateRequest(BaseModel):
    """PATCH /api/v1/templates/{template_id}"""
    title: Optional[str] = Field(default=None, min_length=1, max_length=500)
    content_md: Optional[str] = Field(default=None, max_length=200_000)

    @field_validator("title", "content_md", mode="before")
    @classmethod
    def check_template_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v: Optional[str]) -> Optional[str]:
        # When provided, the title cannot be blanked out — it stays mandatory.
        if v is None:
            return v
        if not v.strip():
            raise ValueError("عنوان القالب مطلوب")
        return v.strip()


class IngestTemplateRequest(BaseModel):
    """POST /api/v1/templates/ingest

    Asks the ingester agent to clean ONE attached workspace item into a
    reusable template and save it to قوالبي. Only the item_id is supplied —
    ownership + provenance are set server-side.
    """
    item_id: str = Field(..., min_length=1, max_length=100)


# ── Plan activation codes ──────────────────────────────

class RedeemCodeRequest(BaseModel):
    """POST /api/v1/plans/redeem

    The user-typed activation code. Normalization (uppercase, strip separators)
    happens server-side in the redeem RPC, so we accept dashes/spaces/lowercase
    here. min_length is lenient (3) — anything shorter is obviously not a code
    and is rejected before it reaches the brute-force counter.
    """
    code: str = Field(..., min_length=3, max_length=64)

    @field_validator("code", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


# ── Payments (Moyasar) ─────────────────────────────────

class CheckoutRequest(BaseModel):
    """POST /api/v1/payments/checkout

    ``plan_id`` and NOTHING else. The amount, the upgrade credit, the VAT split
    and the currency are all computed server-side from ``plans.price_sar`` — a
    client-supplied amount is the one thing a payment API must never accept.
    """
    plan_id: str = Field(..., min_length=1, max_length=64)
    # Optional, additive (yearly_and_extra_usage.md §3): "standard" (the
    # default — the plan's own term) or "yearly" (365 days, web only). A plain
    # string checked in ``payment_service.create_checkout`` so a bad value is
    # refused with the Arabic envelope, not FastAPI's English 422 (rule 5).
    # Old app builds never send it.
    billing_term: Optional[str] = Field(None, max_length=16)
    # Optional, additive (new_year_offer.md §2, migration 245): the slug of a
    # message-only yearly offer campaign, from the message's link
    # (/pay/pro?term=yearly&offer=new-year). Only asks: the server decides
    # whether this user gets the campaign price. Ignored unless the term is
    # yearly. Old app builds never send it.
    offer: Optional[str] = Field(None, max_length=32)

    @field_validator("plan_id", "billing_term", "offer", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


class TamaraCheckoutRequest(BaseModel):
    """POST /api/v1/payments/tamara/checkout (247, tamara_bnpl.md)

    A YEARLY sale paid through Tamara. ``plan_id`` / ``offer`` mean exactly what
    they mean on /checkout (the server prices it the same way); ``phone`` is the
    customer's Saudi mobile, which Tamara requires and we never store — it is
    checked (05… / +9665…) in ``tamara_service`` so a bad value is refused in
    Arabic, not with FastAPI's English 422 (rule 5).
    """
    plan_id: str = Field(..., min_length=1, max_length=64)
    offer: Optional[str] = Field(None, max_length=32)
    phone: str = Field(..., min_length=1, max_length=32)
    is_mobile: bool = False

    @field_validator("plan_id", "offer", "phone", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v).strip() if isinstance(v, str) else v


class TamaraVerifyRequest(BaseModel):
    """POST /api/v1/payments/tamara/verify — OUR payment id, from the callback
    URL. Bound to the caller and to a Tamara row server-side; whatever Tamara
    appended to the redirect is never read."""
    payment_id: str = Field(..., min_length=1, max_length=64)


class VerifyPaymentRequest(BaseModel):
    """POST /api/v1/payments/verify

    ``moyasar_id`` is the provider's payment UUID, read from the callback URL
    (``/pay/callback?id=…``) or handed over by the form's ``on_completed`` before
    the 3DS redirect. It is attacker-controllable: the server binds it to a row
    via ``metadata.payment_id`` + the caller's ``user_id``, never by trusting it.
    """
    moyasar_id: str = Field(..., min_length=1, max_length=64)


class CancelSubscriptionRequest(BaseModel):
    """POST /api/v1/payments/subscription/cancel

    The exit survey: a REQUIRED single-select ``reason`` and an OPTIONAL
    free-text ``comment``.

    ``reason`` is typed as a plain string here and checked against the four
    allowed keys in ``subscription_service.CANCEL_REASONS`` (which mirrors the
    CHECK constraint in migration 120). A ``Literal`` would reject a bad value
    with FastAPI's default 422 — an ENGLISH envelope — and every user-facing
    error in this product is Arabic (rule 5). The UI only ever sends the four
    radio keys, so the refusal is unreachable in practice; it is the shape of it
    that matters.
    """
    reason: str = Field(..., min_length=1, max_length=32)
    comment: Optional[str] = Field(None, max_length=2000)

    @field_validator("reason", "comment", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


class DowngradeSubscriptionRequest(BaseModel):
    """POST /api/v1/payments/subscription/downgrade

    ``plan_id`` — the plan to move to at the next renewal — and what the
    dialog SHOWED for it: ``expected_price_sar`` (the option's
    ``promo_price_sar`` when set, else its ``price_sar``; a 2-dp string like
    every amount on this API, a JSON number is accepted too) and
    ``expected_promo_months`` (the option's ``promo_months``, null for a list
    price). The promise itself is still quoted server-side
    (``payment_service.fresh_purchase_quote``); the expected values only let the
    server refuse (409 SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED) when that quote
    moved between the dialog and the tap — price OR months — so no promise is
    stored that the user did not see.

    Both are plain strings validated in ``subscription_service.schedule_downgrade``
    so a bad value is refused with the Arabic envelope, not FastAPI's English
    422 (rule 5).
    """
    plan_id: str = Field(..., min_length=1, max_length=64)
    expected_price_sar: str = Field(..., min_length=1, max_length=16)
    # The months the dialog showed at that price — the option's
    # ``promo_months`` (an int), or null for a list price. REQUIRED but
    # nullable: the key must be sent, ``null`` is a real answer.
    expected_promo_months: Optional[int] = Field(...)
    # Optional, additive (yearly_and_extra_usage.md §3): the TERM the next
    # renewal switches to. Only "standard" (monthly) is schedulable — a yearly
    # subscriber may move to the same plan monthly or a lower plan monthly.
    # Omitted / null = "standard". Validated in the service (Arabic envelope).
    billing_term: Optional[str] = Field(None, max_length=16)

    @field_validator("plan_id", "billing_term", mode="before")
    @classmethod
    def check_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v

    @field_validator("expected_price_sar", mode="before")
    @classmethod
    def price_as_text(cls, v):
        # A JSON number (99.9) is accepted as its text; the service compares it
        # as money, so "99.9" and "99.90" are the same price.
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return str(v)
        return _reject_null_bytes(v) if isinstance(v, str) else v


class RecurringConsentRequest(BaseModel):
    """POST /api/v1/payments/{payment_id}/consent

    ``{"accepted": true}`` and nothing else — deliberately. The disclosure TEXT
    is never sent by the client: the server builds it from ``plans`` (see
    ``payment_method_service.recurring_disclosure_ar``), publishes it on the
    checkout session so the page renders exactly those words, and hashes that
    same string. A client cannot therefore claim it agreed to different terms
    than the ones on file.

    ``accepted: false`` is refused with 400 rather than silently recording a
    non-consent: there is no such thing as consent by omission here.
    """
    accepted: bool = Field(...)


class ApplePaySessionRequest(BaseModel):
    """POST /api/v1/payments/applepay/session

    ``validation_url`` comes from Safari's ``onvalidatemerchant`` event. The
    server checks it is an ``https://*.apple.com`` URL before proxying it to
    Moyasar's merchant-validation endpoint.
    """
    validation_url: str = Field(..., min_length=1, max_length=2048)


# ── Resumable uploads (TUS) ─────────────────────────────

class UploadInitRequest(BaseModel):
    """POST /api/v1/cases/{case_id}/documents/init
       POST /api/v1/conversations/{conversation_id}/workspace/attachments/init

    Body the client sends BEFORE pushing bytes via TUS. The server reserves
    the storage path, creates a placeholder row, and returns the URL+expiry
    the browser uses for the resumable upload.
    """
    filename: str = Field(..., min_length=1, max_length=500)
    mime_type: str = Field(..., min_length=1, max_length=100)
    # The outer bound for both routes (chat attachments: 250 MB). Each route's
    # own cap is enforced in upload_session_service.init_upload — case
    # documents stay at 50 MB there.
    size_bytes: int = Field(..., gt=0, le=250 * 1024 * 1024)
    # Client-reported page count (PDF parsed in-browser; images → 1). Feeds the
    # OCR quota gate's upfront projection so a multi-page document is counted
    # before OCR runs. An ESTIMATE only — the post-OCR settle (real Mistral page
    # count) stays authoritative — so it is never trusted for billing. Clamped
    # server-side; None when the client couldn't determine it. Ignored by the
    # case-documents init flow.
    page_count: Optional[int] = Field(None, ge=1, le=10_000)

    @field_validator("filename", mode="before")
    @classmethod
    def check_filename_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v


# ── «ملفاتي» (my_files.md §11) ───────────────────────────

class FileMatchRequest(BaseModel):
    """POST /api/v1/files/match — asked BEFORE the upload session is opened.

    The same three fields the init call sends (``UploadInitRequest``), so the
    client passes what it is about to upload. No upper bound on ``size_bytes``:
    a file the upload would refuse simply matches nothing (the match is
    advisory — it must never be the reason a pick fails).
    """
    filename: str = Field(..., min_length=1, max_length=500)
    # Bounded like any id / size that ends up in a query: the documents bucket
    # takes 250 MB at most (migration 217), and a conversation id is a uuid.
    size_bytes: int = Field(..., ge=0, le=250 * 1024 * 1024)
    mime_type: str = Field(..., min_length=1, max_length=100)
    conversation_id: Optional[str] = Field(default=None, max_length=36)

    @field_validator("filename", mode="before")
    @classmethod
    def check_filename_null_bytes(cls, v):
        return _reject_null_bytes(v) if isinstance(v, str) else v
