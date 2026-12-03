"""In-app purchases API — /api/v1/payments (RevenueCat → Apple / Google).

`.claude/plans/mobile/08_phase4b_build_spec.md` §2.2, §2.3, §2.5. Thin routes:
authenticate, validate, delegate to ``store_purchase_service``, return.

    POST /revenuecat/webhook  NO JWT   RevenueCat's server-to-server event
    GET  /app-offers          authed   what THIS user may buy on THIS store, and how
    POST /app-sync            authed   pull reconcile from RevenueCat REST → SubscriptionState

Mounted under the SAME prefix as ``api/payments.py``. None of these paths can
reach that router's templates: its only path parameters are
``POST /{payment_id}/refund`` and ``POST /{payment_id}/consent`` (exactly two
segments ending in ``refund`` / ``consent``), and nothing here ends that way;
``main.py`` also includes this router FIRST, so a literal path here always wins
(`test_store_routes_resolve_to_this_router` pins it).

The webhook (research §D4):
* **Auth** — the ``Authorization`` header RevenueCat sends on every delivery
  vs ``REVENUECAT_WEBHOOK_AUTH``, constant-time on bytes, checked BEFORE the
  body is read (security review L1). Unset secret → 503 (RevenueCat retries;
  nothing is processed unauthenticated). Wrong → 401. Then a 64 KB cap (413,
  on the declared length and while streaming), then the optional HMAC
  (``X-RevenueCat-Webhook-Signature: t=…,v1=…``, HMAC-SHA256 over
  ``"<t>.<raw body>"``, 5-minute tolerance) when
  ``REVENUECAT_WEBHOOK_HMAC_SECRET`` is set. The global per-IP limiter skips
  this path (``rate_limit.SHARED_SECRET_WEBHOOK_PATHS``).
* **Answers** — 200 for every event that was handled OR deliberately ignored
  (duplicate, TEST, unknown user / product / store); 400 for an authenticated
  body that is not an event; 503 when a retry genuinely helps (RevenueCat REST
  down, a DB write failed, the 45 s budget ran out); 500 on a bug — RevenueCat
  retries any non-200 up to 5 times over ~80 min, and app-sync is the second
  path after that.
* It is never logged: no body, no header, no receipt.

⚠ Like ``/webhook/moyasar`` it carries NO JWT dependency, so it must stay
carved out of any edge challenge rule.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from supabase import Client as SupabaseClient

from backend.app.deps import get_current_user, get_redis, get_supabase
from backend.app.errors import ErrorCode, LunaHTTPException, MSG_SERVICE_UNAVAILABLE
from backend.app.middleware.route_limits import RouteRateLimiter
from backend.app.services import store_purchase_service as store
from backend.app.services.case_service import get_user_id
from shared.auth.jwt import AuthUser
from shared.config import get_settings
from shared.db.run import run_db

logger = logging.getLogger(__name__)

router = APIRouter()

_NO_STORE = "private, no-store"

# RevenueCat disconnects at 60 s (research §D4); answer well before it.
WEBHOOK_BUDGET_S = 45.0
# Optional HMAC: RevenueCat recomputes `t` on every delivery (research §D4).
HMAC_TOLERANCE_S = 300
HMAC_HEADER = "x-revenuecat-webhook-signature"

# Every app-sync is one RevenueCat REST call: bound it per VERIFIED user. The
# app calls it after a purchase / restore and on launch (spec §4.1 P2), so 10
# a minute is generous.
app_sync_rate_limit = RouteRateLimiter(scope="store_sync", limit=10, window_seconds=60)

MSG_WEBHOOK_UNAUTHORIZED = "رمز التحقق غير صالح"
MSG_WEBHOOK_BAD_BODY = "بيانات الطلب غير صالحة"
MSG_WEBHOOK_TOO_LARGE = "حجم الطلب أكبر من المسموح"
MSG_INVALID_STORE = "المتجر غير صالح"

# A RevenueCat event is a few KB (research §D2); anything near this is not one.
MAX_WEBHOOK_BODY_BYTES = 64 * 1024

MAX_INTRO_ELIGIBLE = 10
MAX_PRODUCT_ID_LEN = 100


# ── response models (frontend/lib/contracts/payments.ts — names identical) ──


class AppStoreOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: str
    purchase: Literal["intro", "promotional", "developer_offer", "regular"]
    offer_ref: Optional[str]
    intro_eligibility_jws: Optional[str]
    offer_months: Optional[int]
    limited_seats: bool


class AppOffersResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    managed_by: Optional[Literal["moyasar", "apple", "google"]]
    current_plan: Optional[str]
    pro: Optional[AppStoreOffer]
    pro_plus: Optional[AppStoreOffer]
    max: Optional[AppStoreOffer]
    basic: Optional[AppStoreOffer]
    prompt: Optional[Literal["basic_ended"]]
    ends_web_plan: bool


# ── webhook auth ─────────────────────────────────────────────────────────────


def _bytes(value: str) -> bytes:
    return value.encode("utf-8", errors="surrogatepass")


def _authorize_header(request: Request) -> None:
    """The shared ``Authorization`` secret — checked BEFORE a byte of the body
    is read (security review L1). 503 when unconfigured, 401 when wrong.
    Constant-time on BYTES (a non-ASCII ``str`` makes ``compare_digest`` raise —
    that would be a 500)."""
    expected = (getattr(get_settings(), "REVENUECAT_WEBHOOK_AUTH", None) or "").strip()
    if not expected:
        logger.error("RevenueCat webhook called but REVENUECAT_WEBHOOK_AUTH is unset — 503")
        raise LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                                detail=MSG_SERVICE_UNAVAILABLE, headers={"Retry-After": "300"})
    supplied = (request.headers.get("authorization") or "").strip()
    if not hmac.compare_digest(_bytes(supplied), _bytes(expected)):
        raise LunaHTTPException(status_code=401, code=ErrorCode.AUTH_INVALID,
                                detail=MSG_WEBHOOK_UNAUTHORIZED)


def _authorize_signature(request: Request, raw_body: bytes) -> None:
    """The optional HMAC over the raw body (needs the body, so it runs after
    the header check and the size cap)."""
    secret = (getattr(get_settings(), "REVENUECAT_WEBHOOK_HMAC_SECRET", None) or "").strip()
    if secret and not _hmac_ok(request.headers.get(HMAC_HEADER) or "", raw_body, secret):
        raise LunaHTTPException(status_code=401, code=ErrorCode.AUTH_INVALID,
                                detail=MSG_WEBHOOK_UNAUTHORIZED)


def _too_large() -> LunaHTTPException:
    return LunaHTTPException(status_code=413, code=ErrorCode.VALIDATION_ERROR,
                             detail=MSG_WEBHOOK_TOO_LARGE)


async def _read_capped_body(request: Request) -> bytes:
    """L1: refuse a declared ``Content-Length`` over the cap before reading,
    and stop reading a chunked body the moment it passes the cap."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            length = int(declared)
        except ValueError:
            raise LunaHTTPException(status_code=400, code=ErrorCode.VALIDATION_ERROR,
                                    detail=MSG_WEBHOOK_BAD_BODY)
        if length > MAX_WEBHOOK_BODY_BYTES:
            raise _too_large()
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_WEBHOOK_BODY_BYTES:
            raise _too_large()
        chunks.append(chunk)
    return b"".join(chunks)


def _hmac_ok(header: str, raw_body: bytes, secret: str, *, now: Optional[float] = None) -> bool:
    """``t=<unix>,v1=<hex>``: HMAC-SHA256 over ``"<t>.<raw body>"`` (research §D4)."""
    parts: dict[str, list[str]] = {}
    for item in header.split(","):
        key, sep, value = item.strip().partition("=")
        if sep:
            parts.setdefault(key.strip(), []).append(value.strip())
    try:
        ts = int((parts.get("t") or [""])[0])
    except ValueError:
        return False
    if abs((now if now is not None else time.time()) - ts) > HMAC_TOLERANCE_S:
        return False
    digest = hmac.new(_bytes(secret), str(ts).encode("ascii") + b"." + raw_body,
                      hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(_bytes(sig.lower()), _bytes(digest))
               for sig in parts.get("v1") or [])


# ── POST /revenuecat/webhook (no JWT) ───────────────────────────────────────


@router.post("/revenuecat/webhook")
async def revenuecat_webhook(
    request: Request,
    supabase: SupabaseClient = Depends(get_supabase),
    redis=Depends(get_redis),
):
    """RevenueCat server-to-server event. NOT for browsers or the app.

    Order (security review L1): the ``Authorization`` header → the 64 KB cap
    (413) → read the body → the optional HMAC → parse.

    Returns ``{"status": "ok", "event_id", "outcome"}`` (``outcome`` = what the
    reconcile did: ``granted``, ``renewed``, ``refunded``, ``refund_reversed``,
    ``renewal_cancelled``, ``unknown_user``, ``ignored_store``,
    ``sandbox_ignored``, ``sandbox_would_replace_web_plan``,
    ``refund_unconfirmed``, ``unknown_product``, ``test``, ``no_action``,
    ``no_change`` …) or ``{"status": "duplicate", "event_id"}``. 503 also when
    another reconcile holds this user's lock (RevenueCat redelivers).
    """
    _authorize_header(request)
    raw = await _read_capped_body(request)
    _authorize_signature(request, raw)
    try:
        body = json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        body = None
    if not isinstance(body, dict):
        raise LunaHTTPException(status_code=400, code=ErrorCode.VALIDATION_ERROR,
                                detail=MSG_WEBHOOK_BAD_BODY)
    try:
        return await asyncio.wait_for(store.handle_webhook(supabase, body, redis=redis),
                                      WEBHOOK_BUDGET_S)
    except store.StoreBadRequest:
        raise LunaHTTPException(status_code=400, code=ErrorCode.VALIDATION_ERROR,
                                detail=MSG_WEBHOOK_BAD_BODY)
    except (store.StoreRetryable, asyncio.TimeoutError) as exc:
        logger.warning("RevenueCat webhook asking for a retry: %s", type(exc).__name__)
        return JSONResponse(status_code=503,
                            content={"status": "retry", "detail": MSG_SERVICE_UNAVAILABLE},
                            headers={"Retry-After": "60"})
    except LunaHTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        # Unlike /webhook/moyasar, a bug here is a 5xx on purpose: RevenueCat's
        # retries and the event row (processed_at NULL) are the recovery, and
        # app-sync is the second path after them.
        logger.exception("RevenueCat webhook handler failed: %s", type(exc).__name__)
        return JSONResponse(status_code=500,
                            content={"status": "error", "detail": MSG_SERVICE_UNAVAILABLE})


# ── GET /app-offers ──────────────────────────────────────────────────────────


def _parse_intro_eligible(raw: Optional[str]) -> frozenset[str]:
    if not raw:
        return frozenset()
    items = [s.strip() for s in raw.split(",") if s.strip()]
    return frozenset(s for s in items[:MAX_INTRO_ELIGIBLE] if len(s) <= MAX_PRODUCT_ID_LEN)


@router.get("/app-offers", response_model=AppOffersResponse)
async def app_offers(
    response: Response,
    store_name: str = Query(..., alias="store"),
    intro_eligible: Optional[str] = Query(None, max_length=1000),
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """What the caller may buy in the app, on ``store`` = ``apple`` | ``google``.

    ``intro_eligible`` = csv of the product ids the DEVICE reports as
    intro-eligible (Apple; Android sends nothing).

    Returns ``AppOffersResponse`` (frontend/lib/contracts/payments.ts)::

        {"enabled": true, "managed_by": null, "current_plan": null,
         "pro": {"product_id": "rayhan_pro_monthly", "purchase": "intro",
                 "offer_ref": null, "intro_eligibility_jws": null,
                 "offer_months": 2, "limited_seats": false},
         "pro_plus": {…}, "max": {…},
         "basic": {"product_id": "rayhan_basic_7d", "purchase": "regular", …},
         "prompt": null, "ends_web_plan": false}

    Never a seat count, a batch id, a tier number or a price (spec §2.3-7);
    ``offer_ref`` is an opaque store offer id. App offers are uncapped
    (``limited_seats`` always false, spec 08 O7). Rate-limited by the global
    middleware like the other authed payment GETs.

    Errors: 400 VALIDATION_ERROR («المتجر غير صالح») for any other ``store``.
    """
    store_value = (store_name or "").strip().lower()
    if store_value not in store.APP_STORES:
        raise LunaHTTPException(status_code=400, code=ErrorCode.VALIDATION_ERROR,
                                detail=MSG_INVALID_STORE)
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await store.app_offers(supabase, user_id, store=store_value,
                                    intro_eligible=_parse_intro_eligible(intro_eligible))
    response.headers["Cache-Control"] = _NO_STORE
    return AppOffersResponse.model_validate(result)


# ── POST /app-sync ───────────────────────────────────────────────────────────


@router.post("/app-sync")
async def app_sync(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
    redis=Depends(get_redis),
    _rl=Depends(app_sync_rate_limit),
):
    """Pull reconcile: read RevenueCat REST v1 for the CALLER's own
    ``purchases_user_id`` and run the same reconcile as the webhook. Returns the
    ``GET /payments/subscription`` payload (``SubscriptionState``: plan_id,
    plan_name_ar, expires_at, source, cancellable, renewal_cancelled_at,
    managed_by, store_billing_issue, plus early_adopter). While another
    reconcile holds this user's lock it waits briefly, then returns the state
    as it stands (the app keeps polling).

    Errors: 403 APP_PURCHASES_DISABLED («الاشتراك من التطبيق غير متاح حالياً»)
    while ``APP_IAP_ENABLED`` is off; 503 SERVICE_UNAVAILABLE when no RevenueCat
    key is configured, RevenueCat is unreachable or the account has no
    purchases id (194 not applied); 429 past 10 a minute.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await store.app_sync(supabase, user_id, redis=redis)
    response.headers["Cache-Control"] = _NO_STORE
    return result
