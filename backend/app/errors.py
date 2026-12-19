"""
Structured error codes for Luna Legal AI.
All API errors return a consistent JSON envelope:
  { "error": { "code": "...", "message": "...", "status": 4xx }, "detail": "..." }
"""
from __future__ import annotations

from enum import Enum

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class ErrorCode(str, Enum):
    """Machine-readable error codes returned in API responses."""

    # Auth
    AUTH_INVALID = "AUTH_INVALID"
    AUTH_EXPIRED = "AUTH_EXPIRED"
    AUTH_EMAIL_NOT_CONFIRMED = "AUTH_EMAIL_NOT_CONFIRMED"  # 401 — right password, confirmation link not opened yet
    FORBIDDEN = "FORBIDDEN"  # authenticated but not permitted for this resource

    # Account lifecycle
    ACCOUNT_DELETION_PENDING = "ACCOUNT_DELETION_PENDING"  # 403 — in the 30-day grace window

    # Cases
    CASE_NOT_FOUND = "CASE_NOT_FOUND"
    CASE_INVALID_TYPE = "CASE_INVALID_TYPE"
    CASE_INVALID_STATUS = "CASE_INVALID_STATUS"
    CASE_INVALID_PRIORITY = "CASE_INVALID_PRIORITY"

    # Conversations
    CONV_NOT_FOUND = "CONV_NOT_FOUND"
    CONV_ACCESS_DENIED = "CONV_ACCESS_DENIED"

    # Documents
    DOC_NOT_FOUND = "DOC_NOT_FOUND"
    # A feature that is off for this user (e.g. «الملفات» behind MY_FILES_USERS):
    # the client must hide it, not show "not found".
    FEATURE_OFF = "FEATURE_OFF"
    PAID_PLAN_REQUIRED = "PAID_PLAN_REQUIRED"  # 403 — a paid-only feature on a free / marketing plan
    DOC_TOO_LARGE = "DOC_TOO_LARGE"
    DOC_INVALID_TYPE = "DOC_INVALID_TYPE"
    DOC_EMPTY = "DOC_EMPTY"
    DOC_MAGIC_MISMATCH = "DOC_MAGIC_MISMATCH"
    DOC_UPLOAD_FAILED = "DOC_UPLOAD_FAILED"

    # Resumable upload sessions (init → TUS → finalize)
    UPLOAD_NOT_COMPLETE = "UPLOAD_NOT_COMPLETE"
    UPLOAD_SIZE_MISMATCH = "UPLOAD_SIZE_MISMATCH"
    UPLOAD_INVALID_STATE = "UPLOAD_INVALID_STATE"

    # Memories
    MEMORY_NOT_FOUND = "MEMORY_NOT_FOUND"
    MEMORY_INVALID_TYPE = "MEMORY_INVALID_TYPE"

    # Messages
    MSG_SEND_FAILED = "MSG_SEND_FAILED"
    MSG_LIST_FAILED = "MSG_LIST_FAILED"

    # Artifacts
    ARTIFACT_NOT_FOUND = "ARTIFACT_NOT_FOUND"
    ARTIFACT_NOT_EDITABLE = "ARTIFACT_NOT_EDITABLE"

    # Blog-post generation jobs (internal editorial API)
    BLOG_JOB_NOT_FOUND = "BLOG_JOB_NOT_FOUND"

    # Preferences
    PREFERENCES_FAILED = "PREFERENCES_FAILED"

    # Templates
    TEMPLATE_NOT_FOUND = "TEMPLATE_NOT_FOUND"
    TEMPLATE_FAILED = "TEMPLATE_FAILED"
    TEMPLATE_READ_ONLY = "TEMPLATE_READ_ONLY"    # قالب عام — copy it to edit

    # User
    USER_NOT_FOUND = "USER_NOT_FOUND"

    # Plan activation codes (redemption)
    CODE_INVALID = "CODE_INVALID"                # unknown / used / expired / capacity-full code
    CODE_ALREADY_REDEEMED = "CODE_ALREADY_REDEEMED"  # caller already redeemed THIS code
    PLAN_ALREADY_ACTIVE = "PLAN_ALREADY_ACTIVE"  # active paid plan can't be overwritten
    FREE_TRIAL_UNAVAILABLE = "FREE_TRIAL_UNAVAILABLE"  # the free week can't be claimed
    REDEEM_LOCKED = "REDEEM_LOCKED"              # too many failed attempts (24h wall)

    # Payments (Moyasar one-time checkout — moyasar_payments.md Phase C)
    PAYMENT_PLAN_NOT_PURCHASABLE = "PAYMENT_PLAN_NOT_PURCHASABLE"  # 400 — unknown plan / plans.price_sar IS NULL
    PAYMENT_DOWNGRADE_BLOCKED = "PAYMENT_DOWNGRADE_BLOCKED"        # 409 — a higher-ranked plan is still active
    PAYMENT_NOT_FOUND = "PAYMENT_NOT_FOUND"                        # 404 — no such payment for THIS caller (also: id unfetchable with our key)
    PAYMENT_REFUND_WINDOW_CLOSED = "PAYMENT_REFUND_WINDOW_CLOSED"  # 409 — past the 24h window, or the row is not in a refundable state
    PAYMENT_NOT_REFUNDABLE = "PAYMENT_NOT_REFUNDABLE"              # 409 — an عرض الشهر الأول first month (profession_intro_offer.md §1 rule 6)
    PAYMENT_PROVIDER_ERROR = "PAYMENT_PROVIDER_ERROR"              # 400/502 — Moyasar refused / is unreachable / the payment disagrees with our row
    PAYMENT_CONSENT_INVALID = "PAYMENT_CONSENT_INVALID"            # 409 — recurring consent asked for a plan that does not renew, or for a payment that is no longer open (auto-renewal plan §6)
    PAYMENT_PRICING_UNAVAILABLE = "PAYMENT_PRICING_UNAVAILABLE"    # 503 — promo_checkout_price (192) could not price the checkout; never falls back to the catalog (pricing_campaigns_v2.md)
    PAYMENT_YEARLY_ACTIVE = "PAYMENT_YEARLY_ACTIVE"                # 409 — a yearly term is running; only a higher YEARLY plan may be bought (yearly_and_extra_usage.md §3)
    PAYMENT_TAMARA_NOT_ELIGIBLE = "PAYMENT_TAMARA_NOT_ELIGIBLE"    # 409 — Tamara's pre-check declined this phone + amount; the card form still works (tamara_bnpl.md)

    # Subscription lifecycle (إلغاء الاشتراك — subscription_cancellation.md)
    SUBSCRIPTION_NOT_CANCELLABLE = "SUBSCRIPTION_NOT_CANCELLABLE"  # 409 — no paid running term to cancel, or nothing to undo
    SUBSCRIPTION_ALREADY_CANCELLED = "SUBSCRIPTION_ALREADY_CANCELLED"  # 409 — renewal already opted out (never a second survey row)
    SUBSCRIPTION_DOWNGRADE_INVALID = "SUBSCRIPTION_DOWNGRADE_INVALID"  # 409 — scheduled downgrade target not lower / not renewable / not purchasable (pro_plus_tier_and_downgrade.md §4)
    SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED = "SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED"  # 409 — the price that would be promised differs from the expected_price_sar the user confirmed; nothing written
    SUBSCRIPTION_DOWNGRADE_NO_METHOD = "SUBSCRIPTION_DOWNGRADE_NO_METHOD"  # 409 — no chargeable stored card, so the renewal that applies the change could not run

    # In-app purchases (mobile Phase 4b — .claude/plans/mobile/08_phase4b_build_spec.md §3)
    SUBSCRIPTION_MANAGED_BY_STORE = "SUBSCRIPTION_MANAGED_BY_STORE"  # 409 — web checkout / cancel / reactivate refused while App Store / Google Play bills the running plan
    APP_PURCHASES_DISABLED = "APP_PURCHASES_DISABLED"                # 403 — in-app purchases are switched off (APP_IAP_ENABLED)
    PAYMENT_UPCOMING_PLAN_PENDING = "PAYMENT_UPCOMING_PLAN_PENDING"  # 409 — a web plan bought during an app plan is already waiting to start (255); one waiting plan at a time

    # Library entitlement (access tiers — Layer B refusals, all HTTP 402)
    LIBRARY_QUOTA_EXCEEDED = "LIBRARY_QUOTA_EXCEEDED"  # period allowance spent
    LIBRARY_FROZEN = "LIBRARY_FROZEN"                  # paid-era unlock, now on free
    LIBRARY_ANONYMOUS = "LIBRARY_ANONYMOUS"            # no account → 402, never 401
    LIBRARY_UNRESOLVABLE = "LIBRARY_UNRESOLVABLE"      # ref_id/item could not be resolved

    # WI preview lock (wi_preview_lock.md) — 402: a free user's preview-locked
    # workspace item cannot have its body edited, or be shared / saved as a blog.
    WI_PREVIEW_LOCKED = "WI_PREVIEW_LOCKED"

    # Validation
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NO_UPDATE_DATA = "NO_UPDATE_DATA"
    INVALID_UUID = "INVALID_UUID"

    # Rate limiting
    RATE_LIMITED = "RATE_LIMITED"
    # A daily cap, not a burst: waiting a moment will not help.
    DAILY_LIMIT_REACHED = "DAILY_LIMIT_REACHED"

    # Service availability (dependency failure ≠ user error)
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"

    # Native app (iOS/Android) below the minimum supported version — 426.
    # Only ever returned to requests carrying X-App-Platform: ios|android.
    APP_UPDATE_REQUIRED = "APP_UPDATE_REQUIRED"

    # Generic
    INTERNAL_ERROR = "INTERNAL_ERROR"


# Canonical Arabic outage string — used by auth, deps, the DbDeadlineExceeded
# handler, and storage 503s. Defined module-level so every 503 path reuses it.
MSG_SERVICE_UNAVAILABLE = "الخدمة غير متاحة مؤقتاً، حاول مجدداً"

# 401 AUTH_EMAIL_NOT_CONFIRMED (POST /auth/login).
MSG_EMAIL_NOT_CONFIRMED = "الحساب غير مفعّل بعد. يرجى تأكيد بريدك الإلكتروني من الرابط المرسل إليك."

# 426 APP_UPDATE_REQUIRED (backend/app/middleware/app_version.py).
MSG_APP_UPDATE_REQUIRED = "يلزم تحديث التطبيق إلى أحدث إصدار للمتابعة"

# In-app purchases (Phase 4b). 409 SUBSCRIPTION_MANAGED_BY_STORE / 403 APP_PURCHASES_DISABLED.
MSG_SUBSCRIPTION_MANAGED_BY_STORE = (
    "اشتراكك يُدار من App Store أو Google Play، ويمكن تعديله من إعدادات الاشتراكات في جهازك."
)
MSG_APP_PURCHASES_DISABLED = "الاشتراك من التطبيق غير متاح حالياً"
# 255 (owner 2026-12-19): the web sells to an app subscriber only once the
# store renewal is off — then the web plan starts when the app plan ends.
MSG_STORE_RENEWAL_STILL_ON = (
    "أوقف تجديد اشتراكك في App Store أو Google Play أولاً من إعدادات الاشتراكات في جهازك، "
    "ثم يمكنك الاشتراك هنا ويبدأ اشتراكك الجديد عند انتهاء اشتراكك الحالي."
)
MSG_UPCOMING_PLAN_PENDING = (
    "لديك اشتراك مدفوع يبدأ عند انتهاء اشتراكك الحالي في التطبيق."
)


class LunaHTTPException(HTTPException):
    """HTTPException subclass that carries a structured ErrorCode."""

    def __init__(self, status_code: int, code: ErrorCode, detail: str, headers: dict | None = None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code


async def luna_exception_handler(request: Request, exc: LunaHTTPException):
    """Return structured error JSON for LunaHTTPException instances."""
    headers = getattr(exc, "headers", None) or {}
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code.value,
                "message": exc.detail,
                "status": exc.status_code,
            },
            "detail": exc.detail,  # backward compatibility
        },
        headers=headers,
    )


# ==========================================================================
# LIBRARY ENTITLEMENT REFUSALS (access-tiers plan, DECISIONS D14)
#
# ONE payload shape for every refused reveal — the library page gate, the
# reference-source endpoint (Phase C) and مكتبتي all return exactly this, so the
# frontend has a single branch. HTTP **402**, never 401: /library/full is
# reached from PUBLIC pages, and a 401 would trip the frontend's global
# redirect-to-login and eject a browsing anon visitor.
#
# Copy is framed as a plan feature, never a scolding (D10). The meter string
# itself lives in shared.quota so every surface that mentions فتح المصادر reads
# the same constant.
# ==========================================================================

LIBRARY_REFUSAL_STATUS = 402

MSG_LIBRARY_ANONYMOUS = "سجّل مجاناً لعرض النص كاملاً"
MSG_LIBRARY_FROZEN = "هذا المصدر محفوظ في مكتبتك — رقِّ باقتك لفتحه من جديد."
MSG_LIBRARY_UNRESOLVABLE = "تعذّر تحديد المصدر المطلوب."
MSG_LIBRARY_LOCKED = "حسابك غير مفعّل بعد. تواصل معنا لتفعيل اشتراكك."


def _frozen_message(stored_count: int) -> str:
    """«لديك {n} مصدراً محفوظاً …» when we know the shelf size (D10), else the
    generic per-item line. The count is the whole point of the CTA — it is what
    makes the upgrade prompt concrete (§5B.4)."""
    n = int(stored_count or 0)
    if n > 0:
        return f"لديك {n} مصدراً محفوظاً في مكتبتك — رقِّ باقتك لفتحها من جديد."
    return MSG_LIBRARY_FROZEN


# reason (AccessDecision.reason) → (ErrorCode, Arabic message)
_LIBRARY_REFUSAL_CODES: dict[str, ErrorCode] = {
    "anonymous": ErrorCode.LIBRARY_ANONYMOUS,
    "quota_exhausted": ErrorCode.LIBRARY_QUOTA_EXCEEDED,
    "frozen_library": ErrorCode.LIBRARY_FROZEN,
    "unresolvable": ErrorCode.LIBRARY_UNRESOLVABLE,
    "locked": ErrorCode.LIBRARY_QUOTA_EXCEEDED,
}


def library_refusal_payload(decision) -> dict:
    """Build the D14 refusal body from a ``library_service.AccessDecision``.

    Duck-typed on purpose (``reason``/``used``/``limit``/``resets_at``/
    ``stored_count``) so ``backend.app.errors`` stays import-free of the service
    layer — errors.py is imported by nearly every module, including
    library_service itself.
    """
    # Imported lazily: shared.quota pulls redis+supabase, and errors.py is on
    # the import path of essentially the whole backend.
    from shared.quota import LIBRARY_QUOTA_EXHAUSTED_AR

    reason = str(getattr(decision, "reason", "") or "unresolvable")
    stored_count = int(getattr(decision, "stored_count", 0) or 0)
    code = _LIBRARY_REFUSAL_CODES.get(reason, ErrorCode.LIBRARY_UNRESOLVABLE)

    if reason == "anonymous":
        message = MSG_LIBRARY_ANONYMOUS
    elif reason == "frozen_library":
        message = _frozen_message(stored_count)
    elif reason == "quota_exhausted":
        message = LIBRARY_QUOTA_EXHAUSTED_AR
    elif reason == "locked":
        message = MSG_LIBRARY_LOCKED
    else:
        message = MSG_LIBRARY_UNRESOLVABLE

    resets_at = getattr(decision, "resets_at", None)
    body: dict = {
        "error": {
            "code": code.value,
            "message": message,
            "status": LIBRARY_REFUSAL_STATUS,
        },
        "detail": message,          # backward compatibility with the envelope
        "reason": reason,
        "used": int(getattr(decision, "used", 0) or 0),
        "limit": getattr(decision, "limit", None),
        "resets_at": resets_at.isoformat() if hasattr(resets_at, "isoformat") else resets_at,
    }
    if reason == "frozen_library":
        body["stored_count"] = stored_count
    return body


def library_refusal_response(decision) -> JSONResponse:
    """The 402 JSONResponse for a refused reveal (D14).

    ``Cache-Control: private, no-store`` is set here and not left to the caller:
    a refusal is a per-USER answer, and one of these landing in the shared ISR /
    CDN cache would pin somebody else's exhausted quota onto every visitor.
    """
    return JSONResponse(
        status_code=LIBRARY_REFUSAL_STATUS,
        content=library_refusal_payload(decision),
        headers={"Cache-Control": "private, no-store"},
    )
