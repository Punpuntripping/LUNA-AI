"""Payments API — /api/v1/payments (Moyasar, one-time checkout).

`.claude/plans/moyasar_payments.md` Phase C. Thin routes: validate, resolve the
caller, delegate to ``backend.app.services.payment_service``, return.

    POST /checkout          authed   price a purchase, open an `initiated` row
    POST /verify            authed   sync one payment with Moyasar's truth
    POST /webhook/moyasar   NO JWT   Moyasar's server-to-server event
    POST /tamara/checkout   authed   a YEARLY sale through Tamara (buy now, pay later) → its checkout URL
    POST /tamara/verify     authed   sync one Tamara order (the callback page)
    POST /webhook/tamara    NO JWT   Tamara's notification (tamaraToken JWT, HS256)
    POST /{payment_id}/refund authed self-serve refund inside 24h
    POST /{payment_id}/consent authed record auto-renewal consent (flag-gated)
    GET  /history           authed   the caller's receipts
    GET  /method            authed   the stored card (brand/last4 only, never the token)
    DELETE /method          authed   forget the stored card + revoke it at Moyasar
    POST /applepay/session  authed   Apple Pay merchant-validation proxy — UNUSED
    GET  /early-adopter     NO JWT   is a promo open, at what prices, for how many months
    GET  /intro-offer       authed   may the CALLER buy عرض الشهر الأول, and at what
    GET  /subscription      authed   plan + term + cancel eligibility + plan change
    POST /subscription/cancel     authed  opt out of renewal + exit survey
    POST /subscription/reactivate authed  undo that opt-out
    POST /subscription/downgrade  authed  move to a lower plan at the next renewal
    DELETE /subscription/downgrade authed undo that scheduled change

Three things are unusual here and all of them are deliberate:

* **The webhook has no auth dependency.** Moyasar authenticates with a shared
  ``secret_token`` *inside the JSON body* — there is no HMAC header to verify.
  It is compared constant-time (``hmac.compare_digest`` on bytes, the
  ``internal_webhooks.py`` pattern) and the endpoint is fail-closed: with
  ``MOYASAR_WEBHOOK_SECRET`` unset, every call 401s.
* **The webhook almost never returns non-2xx.** Moyasar retries 5 times over
  ~2h and then drops the event forever, so an unknown payment, an unhandled
  event type, or a mode mismatch answers 200 + a log line. The only exceptions:
  401 for a bad secret, and 503 when a transient provider/DB failure means a
  retry would genuinely help.
* **``GET /early-adopter`` has no auth dependency either**, because the public
  pricing page and the landing page render from it before anyone signs in. Auth
  in this backend is per-endpoint (there is no global middleware), so omitting
  ``Depends(get_current_user)`` is what makes a route anonymous — the same
  posture ``public_ask.py`` and ``public_library.py`` use. It is READ-ONLY, it
  touches no per-user state, its answer is identical for every caller, and it is
  server-side cached (~30s) so a crawler cannot turn it into a query per request.
  **It carries no remaining count, no seat total and no closing date** — the
  campaign's scarcity is «المقاعد محدودة» and nothing more (early_adopters.md
  §1.10, §7).
"""
from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from supabase import Client as SupabaseClient

from backend.app.deps import get_current_user, get_supabase, validate_uuid
from backend.app.errors import ErrorCode, LunaHTTPException
from backend.app.models.requests import (
    ApplePaySessionRequest,
    CancelSubscriptionRequest,
    CheckoutRequest,
    DowngradeSubscriptionRequest,
    RecurringConsentRequest,
    TamaraCheckoutRequest,
    TamaraVerifyRequest,
    VerifyPaymentRequest,
)
from backend.app.services import (
    payment_method_service,
    payment_service,
    subscription_service,
    tamara_client,
    tamara_service,
)
from backend.app.services.case_service import get_user_id
from shared.auth.jwt import AuthUser
from shared.config import get_settings
from shared.db.run import run_db

logger = logging.getLogger(__name__)

router = APIRouter()

# Money answers are per-user and must never be reused by another visitor —
# same posture as the library's per-user reveals.
_NO_STORE = "private, no-store"


# ── /checkout ────────────────────────────────────────────────────────────────

@router.post("/checkout")
async def checkout(
    payload: CheckoutRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Price a purchase and open an ``initiated`` ledger row.

    No Moyasar call happens here — the browser's ``moyasar.js`` form creates the
    payment using the returned ``amount_halalas`` + ``publishable_key``, and
    carries ``metadata: {payment_id}`` so both confirmation paths can find our
    row again.

    **This supersedes the caller's previous open quote** (migration 119): a user
    may hold at most one payable ``initiated`` row, because two discounted rows
    priced against the same untouched subscription would each apply the full
    upgrade credit. The old row moves to ``expired``; if money somehow still
    lands on it, it is honoured — expiry is bookkeeping about the QUOTE, never
    about the money.

    Returns::

        {
          "payment_id": "<uuid>",          # put this in the form's metadata
          "plan_id": "pro",
          "plan_name_ar": "الاحترافية",
          "amount_halalas": 8990,          # int — what the form charges
          "amount_sar": "89.90",           # 2-dp string
          "credit_sar": "0.00",            # prorated upgrade credit, "0.00" if none
          "vat_amount_sar": "11.73",
          "currency": "SAR",
          "description": "ريحان — الاحترافية",
          "publishable_key": "pk_test_…",
          "callback_url": "https://rayhanai.com/pay/callback",
          "applepay_enabled": false,     # MOYASAR_APPLEPAY_ENABLED — form offers Apple Pay only when true
          "requires_recurring_consent": true,
          "recurring_disclosure_ar": "…",  # v3-intro on an offer row (flag off); v4-tiers
                                           #   (the batch schedule) on any batch sale (ladder_v2)
          "intro_offer": null,             # عرض الشهر الأول: the GET /intro-offer object minus
                                           #   "eligible" ({"profession_group", "first_month_sar",
                                           #   "then_sar", "then_months", "list_sar", "offer_sar",
                                           #   "offer_months", "reason", "basic_ended_at"}) when
                                           #   this checkout is the offer
          "non_refundable": false,         # true when intro_offer is set, or on a Basic offer sale
          "promo": null,                   # ladder_v2 batch sale: {"price_sar": "19.90",
                                           #   "months": 2, "list_sar": "94.90"} — the price
                                           #   before any upgrade credit; never a batch id,
                                           #   tier number or seat count
          "billing_term": "standard",      # 239 — "standard" | "yearly" (additive)
          "term_days": 30,                 # what this purchase buys (365 for yearly)
          "yearly": null,                  # yearly sale: {"offer": true, "list_sar": "990.90",
                                           #   "renews_sar": "990.90",
                                           #   "refund_policy": "full_30d" | null}
          "offer_campaign": null           # 245 — asked with ``offer``: {"status", "title_ar"}
        }

    ``billing_term`` (body, optional — 239, yearly_and_extra_usage.md §3):
    omitted / "standard" is the checkout above, unchanged. "yearly" sells 365
    days of pro / pro_plus / max (web only) at ``yearly_checkout_price`` — the
    first-year offer once per person per plan, else the yearly list price — and
    never through the monthly ladder (no batch, seat or intro offer).

    Pricing: ONE ``promo_checkout_price(user, plan)`` row (migration 192)
    decides the regime — ``ladder_v2`` off, today's pricing; on, the row's
    price, batch and Tier 1 group are charged and stamped as-is.

    Errors: 400 PAYMENT_PLAN_NOT_PURCHASABLE (unknown plan / price_sar NULL),
    409 PAYMENT_DOWNGRADE_BLOCKED (a higher plan is still active),
    409 SUBSCRIPTION_MANAGED_BY_STORE (App Store / Google Play bills the running
    plan — Phase 4b; nothing is written),
    503 SERVICE_UNAVAILABLE (Moyasar keys not configured),
    503 PAYMENT_PRICING_UNAVAILABLE («تعذّر تجهيز الدفع الآن، حاول مرة أخرى بعد
    قليل» — promo_checkout_price failed; nothing is written and the catalog
    price is never used as a fallback; retry).
    Yearly (239): 400 VALIDATION_ERROR (unknown ``billing_term``), 400
    PAYMENT_PLAN_NOT_PURCHASABLE (not on sale yearly), 409
    PAYMENT_YEARLY_ACTIVE (a paid yearly term runs; only a higher YEARLY plan
    may be bought — the move to monthly is scheduled in the settings), 503
    PAYMENT_PRICING_UNAVAILABLE (yearly_checkout_price failed).

    ``offer`` (body, optional — 245, new_year_offer.md §2): the slug of a
    message-only yearly offer campaign («عرض السنة الجديدة» = "new-year"),
    from the message's link. With ``billing_term: "yearly"`` it asks for the
    campaign price; the server grants it only to a recipient, for the plan in
    their message, inside the campaign window, while their first-year offer is
    unused. The response then carries ``"offer_campaign": {"status": "ok" |
    "ended" | "not_started" | "not_recipient" | "wrong_plan" | "used" |
    "not_found" | "not_on_sale", "title_ar": ... | null}`` — on anything but
    "ok" the row is the ordinary yearly sale. Without ``offer`` (or on a
    standard checkout) ``offer_campaign`` is null. Never an end date.
    503 PAYMENT_PRICING_UNAVAILABLE when the campaign read fails.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.create_checkout(
        supabase, user_id, payload.plan_id, billing_term=payload.billing_term,
        offer=payload.offer,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /verify ──────────────────────────────────────────────────────────────────

@router.post("/verify")
async def verify(
    payload: VerifyPaymentRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Sync one payment with Moyasar and grant the plan when it is paid.

    Called twice per purchase: once from ``on_completed`` before the 3DS
    redirect (status ``initiated`` → ``pending``), once from ``/pay/callback``
    after it (``paid`` / ``failed``). Safe to call repeatedly — ``grant_plan``
    no-ops on ``fulfilled_at``.

    Returns one of::

        {"status": "pending", "payment_id": "…", "granted": false,
         "provider_status": "initiated"}

        {"status": "paid", "payment_id": "…", "granted": true,
         "plan_id": "pro", "plan_name_ar": "الاحترافية",
         "expires_at": "2026-09-02T…", "amount_sar": "89.90"}

        {"status": "failed", "payment_id": "…", "granted": false,
         "provider_message": "Insufficient funds"}

    ``granted: false`` on a ``paid`` response means the money landed but the
    grant did not — the webhook (or another /verify) will finish it; the page
    should say "payment received, activating" rather than showing an error.

    One ``granted: false`` case does NOT self-heal and carries a
    ``review_reason``: the row's upgrade credit was re-derived from live
    subscription state at fulfilment and is no longer owed (migration 119). The
    payment is held for an operator — still ``paid``, still refundable by the
    customer for 24h — and retrying reaches the same verdict.

    Errors: 404 PAYMENT_NOT_FOUND (unknown id, another user's payment, or an id
    from the other key mode), 400 PAYMENT_PROVIDER_ERROR (amount/currency
    disagree with our row), 503 on provider/auth outage.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.verify_payment(supabase, user_id, payload.moyasar_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /webhook/moyasar (no JWT) ────────────────────────────────────────────────

def _webhook_authorized(body: dict) -> bool:
    """Constant-time check of the body's ``secret_token``.

    Fail-closed: an unset ``MOYASAR_WEBHOOK_SECRET`` rejects everything, exactly
    like ``INTERNAL_WEBHOOK_SECRET``. Compared on BYTES because
    ``hmac.compare_digest`` raises TypeError on non-ASCII ``str`` — and this
    value arrives from an unauthenticated request body, so a junk token would
    turn a clean 401 into a 500 (which Moyasar would then retry).
    """
    expected = (get_settings().MOYASAR_WEBHOOK_SECRET or "").strip()
    if not expected:
        logger.error("Moyasar webhook called but MOYASAR_WEBHOOK_SECRET is unset — refused")
        return False
    supplied = body.get("secret_token")
    supplied = supplied.strip() if isinstance(supplied, str) else ""
    return hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8"))


@router.post("/webhook/moyasar")
async def moyasar_webhook(
    request: Request,
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Moyasar server-to-server event. NOT for browsers.

    Flow: parse → constant-time ``secret_token`` → reject a ``live`` flag that
    disagrees with our key mode → **re-fetch the payment from the API** and act
    only on that object → route by event type.

    ``payment_paid`` runs the same mark-paid + snapshot + grant path as
    ``/verify``; ``payment_failed``/``payment_abandoned`` mark the row failed;
    ``payment_refunded`` marks it refunded and calls ``revoke_plan_grant``.
    Anything else is answered 200 and logged.

    Responses: 200 ``{"status": "ok"|"ignored", …}`` · 401 on a bad/absent
    secret · 503 only when a retry would help (provider unreachable, DB write
    failed).
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — malformed body: no secret is provable
        logger.warning("Moyasar webhook: unparseable body")
        raise LunaHTTPException(
            status_code=401, code=ErrorCode.AUTH_INVALID, detail="invalid webhook payload"
        )

    if not isinstance(body, dict) or not _webhook_authorized(body):
        raise LunaHTTPException(
            status_code=401, code=ErrorCode.AUTH_INVALID, detail="invalid webhook secret"
        )

    try:
        result = await payment_service.handle_webhook_event(supabase, body)
    except payment_service.WebhookRetryable as exc:
        # The ONE deliberate non-2xx on a verified event: money moved but our
        # books didn't. Spending one of the 5 retries buys a real second chance,
        # which is exactly what retries are for. Content problems never land
        # here — they return 200 above.
        logger.error("Moyasar webhook asking for retry: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"status": "retry", "detail": "temporary processing failure"},
            headers={"Retry-After": "60"},
        )
    except Exception as exc:  # noqa: BLE001
        # Belt and braces: an unexpected bug must not 500 into Moyasar's retry
        # budget. Log loudly, answer 200 — /verify remains the second path.
        logger.exception("Moyasar webhook handler crashed: %s", exc)
        return {"status": "ignored", "reason": "handler_error"}

    return result


# ── Tamara (247, .claude/plans/tamara_bnpl.md) — yearly plans only ──────────

@router.post("/tamara/checkout")
async def tamara_checkout(
    payload: TamaraCheckoutRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Price a YEARLY sale and open a Tamara checkout session for it.

    Same price, upgrade credit and guards as ``POST /checkout`` with
    ``billing_term: "yearly"`` (and it supersedes the caller's open quote the
    same way); the row is ``provider = 'tamara'``. Returns::

        {"payment_id": "…", "checkout_url": "https://checkout.tamara.co/…",
         "amount_sar": "790.90", "plan_id": "pro"}

    The browser goes to ``checkout_url``; Tamara sends the customer back to
    ``/pay/callback?provider=tamara&payment_id=…`` whatever the outcome.

    Errors: 403 FORBIDDEN (Tamara not offered to this user), 400
    VALIDATION_ERROR (not a Saudi mobile), the card checkout's own refusals,
    409 PAYMENT_TAMARA_NOT_ELIGIBLE (Tamara's pre-check declined), 502
    PAYMENT_PROVIDER_ERROR (Tamara refused the session), 503.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await tamara_service.create_checkout(
        supabase, user_id, payload.plan_id, phone=payload.phone, offer=payload.offer,
        is_mobile=payload.is_mobile,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


@router.post("/tamara/verify")
async def tamara_verify(
    payload: TamaraVerifyRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Sync one Tamara order and grant the plan once Tamara has it captured.

    Same answers as ``/verify``: ``pending`` (not finished on Tamara yet),
    ``paid`` (+ ``granted``), ``failed`` (declined / canceled / expired),
    ``refunded``. Safe to call repeatedly.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await tamara_service.verify_order(supabase, user_id, payload.payment_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


def _tamara_token(request: Request) -> str:
    """``tamaraToken`` arrives as a query parameter AND as ``Authorization:
    Bearer`` — either is accepted; both are the same JWT."""
    token = request.query_params.get("tamaraToken") or ""
    if not token:
        auth = request.headers.get("authorization") or ""
        if auth.lower().startswith("bearer "):
            token = auth[7:]
    return token.strip()


@router.post("/webhook/tamara")
async def tamara_webhook(
    request: Request,
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Tamara's server-to-server notification. NOT for browsers.

    Flow: verify ``tamaraToken`` (HS256 with TAMARA_NOTIFICATION_TOKEN,
    issuer "Tamara", unexpired) → parse the body for the order id → **re-fetch
    the order** and act only on that (``tamara_service.handle_notification``).

    Responses: 200 ``{"status": "ok"|"ignored", …}`` · 401 on a bad/absent
    token · 503 only when a retry would help (Tamara retries at 1, 3, 10, 25
    and 60 minutes, then never again).
    """
    if tamara_client.verify_notification_token(_tamara_token(request)) is None:
        raise LunaHTTPException(
            status_code=401, code=ErrorCode.AUTH_INVALID, detail="invalid tamara token"
        )
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        logger.warning("Tamara webhook: unparseable body")
        return {"status": "ignored", "reason": "unparseable_body"}
    if not isinstance(body, dict):
        return {"status": "ignored", "reason": "unparseable_body"}

    try:
        result = await tamara_service.handle_notification(supabase, body)
    except payment_service.WebhookRetryable as exc:
        logger.error("Tamara webhook asking for retry: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"status": "retry", "detail": "temporary processing failure"},
            headers={"Retry-After": "60"},
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Tamara webhook handler crashed: %s", exc)
        return {"status": "ignored", "reason": "handler_error"}
    return result


# ── /history ─────────────────────────────────────────────────────────────────

@router.get("/history")
async def history(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """The caller's own receipts, newest first, capped at 50.

    Moyasar payments only (Phase 4b): an App Store / Google Play purchase is
    receipted and refunded by the store, so it never appears here.

    Returns ``{"payments": [ …summary… ]}`` where each item is::

        {
          "payment_id", "plan_id", "plan_name_ar",
          "status": "initiated"|"expired"|"paid"|"failed"|"refunded",
          "currency": "SAR",
          "amount_sar": "89.90", "amount_halalas": 8990,
          "vat_amount_sar": "11.73", "net_amount_sar": "78.17",
          "upgrade_credit_sar": "0.00",
          "refund_fee_sar": null, "refunded_amount_sar": null,
          "provider": "moyasar",
          "created_at", "paid_at", "fulfilled_at", "updated_at",
          "refundable": true,               # status=paid AND within 24h AND not superseded
          "superseded": false,              # a later upgrade already spent this one's value
          "non_refundable": false,          # عرض الشهر الأول first month or a Basic offer sale
          "refund_deadline": "2026-08-04T…" # paid_at + 24h, null before payment
        }

    ``refundable`` is computed server-side on purpose: the 24h promise is
    measured by the server's clock, and the receipts list must not decide it
    from the browser's. ``superseded`` is the second reason it can be false —
    refunds unwind newest-first (see ``/{payment_id}/refund``), and this list is
    the only place that can see all of the caller's payments at once, so it is
    resolved here rather than per row.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    payments = await payment_service.list_history(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return {"payments": payments}


# ── /early-adopter (PUBLIC — no auth dependency) ─────────────────────────────
# المشتركون الأوائل, `.claude/plans/early_adopters.md` §4. The one door the
# campaign has onto the public internet.

# Anonymous and identical for everyone, so it may be cached at the edge and in
# the browser — unlike every other answer in this file, which is per-user money.
# The TTL matches the service-side cache and is bounded by /pricing's own
# `revalidate = 60`; closing the campaign therefore shows a stale promo for at
# most ~a minute, which is why the runbook's ISR purge (percent-encoded) exists.
_PUBLIC_CACHE = "public, max-age=30"


@router.get("/early-adopter")
async def early_adopter(
    response: Response,
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Is the launch campaign taking new seats, and at what prices?

    **Public.** No ``Depends(get_current_user)``, by design — /pricing, the
    landing page and the upgrade dialog all render this before signup.

    Returns::

        {"open": true,
         "promo":  {"pro": "59.90", "pro_plus": "99.90", "max": "169.90"},
         "months": {"pro": 2, "pro_plus": 2, "max": 2}}

    A plan appears only while it has an open general offer: ``pro_plus`` from
    the moment ``pro_plus_t1_a`` is enabled (it ships disabled, 225), and any
    plan drops out when its batches fill.

    …or, once the campaign is closed, disabled, or unreadable::

        {"open": false, "promo": {}, "months": {}}

    Prices are 2-dp STRINGS, the same wire format as ``amount_sar`` everywhere
    else here; ``months`` is how many 30-day months each price lasts. Both come
    from ``promo_public_quote()`` (migration 192): with ``ladder_v2`` the
    GENERAL quote per plan (Pro Tier 2 — Tier 1 is a personal offer — and Max's
    open tier), and a plan with no open batch drops out; without it, today's
    ``plans.promo_price_sar`` with ``months = promo_days / 30``. Batches are
    rows, so a rollover changes this answer without a deploy.

    **What this deliberately does NOT return: how many seats are left, how many
    there ever were, which batch or tier is selling, or when the campaign
    ends.** The remaining count never
    leaves the server (early_adopters.md §1.10) — after the campaign closes a
    visitor simply sees the list price, with no explanation and no way to tell
    "closed" from "never existed".

    Never errors: an unreadable campaign answers ``open: false`` rather than a
    5xx, because a marketing page must not break on a promotion.
    """
    result = await payment_service.early_adopter_campaign_state(supabase)
    response.headers["Cache-Control"] = _PUBLIC_CACHE
    return result


# ── /intro-offer (عرض الشهر الأول — profession_intro_offer.md) ───────────────
# Per-user, unlike /early-adopter: the answer depends on the caller's declared
# profession, plan and purchase history, so it is authed and never cached.

@router.get("/intro-offer")
async def intro_offer(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """May the caller buy عرض الشهر الأول right now, and at what prices?

    Returns::

        {"eligible": true,
         "profession_group": "legal",       # legal | specialist | entrepreneur
         "offer_sar": "19.90",              # 2-dp strings, like every amount here
         "offer_months": 2,                 # months charged at offer_sar (incl. today)
         "list_sar": "94.90",               # every month after that
         "reason": "basic_ended",           # or null — see below
         "basic_ended_at": "2026-11-02T…",  # or null
         # legacy keys, kept truthful for older clients:
         "first_month_sar": "19.90",        # = offer_sar
         "then_sar": "19.90",               # = offer_sar
         "then_months": 1}                  # = offer_months − 1

    With ``early_adopter_campaign.ladder_v2`` off the offer is today's: one
    month at the profession price, then the seat price for ``then_months`` (2)
    months — and ``offer_sar``, ``offer_months``, ``reason`` and
    ``basic_ended_at`` are all null, so the web keeps today's rendering (it
    reads null ``offer_*`` as the pre-192 backend).

    ``reason = "basic_ended"`` (ladder_v2 only) when the caller is eligible AND
    their most recent plan was ``basic`` and it has expired; ``basic_ended_at``
    is that expiry. A Basic user is never offered Tier 1 while Basic runs, so
    the popup trigger shows the offer the first visit after it ends.

    …or, when not eligible (wrong profession, subscribed, tier already used,
    campaign over, seats gone, anything unreadable)::

        {"eligible": false, "profession_group": null, "first_month_sar": null,
         "then_sar": null, "then_months": 2, "list_sar": null,
         "offer_sar": null, "offer_months": null, "reason": null,
         "basic_ended_at": null}

    **No end date and no seat count, ever** (§1 rule 9) — "not eligible" is the
    whole answer once the offer is over. Checkout re-derives eligibility itself;
    this route only decides whether the popup is shown.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.intro_offer_state(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /yearly (yearly_and_extra_usage.md §3, migration 239) ───────────────────
# Per-user (the offer is once per person per plan, the full refund once per
# person), so authed and never cached. A static path, declared before the
# templated /{payment_id}/… routes.

@router.get("/yearly")
async def yearly(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """What a yearly term costs THE CALLER right now, per plan.

    Returns::

        {"plans": {"pro": {"price_sar": "790.90",   # what checkout charges (before credit)
                           "list_sar": "990.90",    # the yearly list price (renewals)
                           "offer": true}, …},      # false once this person used the offer
         "full_refund_available": true,             # the one 30-day full refund on a new
                                                    #   yearly purchase is unused
         "extra_points": {"pro": 100, "pro_plus": 250, "max": 500}}   # 244: = the weekly limit

    A plan is MISSING from ``plans`` when yearly is not on sale for it (or its
    price is unreadable right now — checkout re-decides). Never an error.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.yearly_state(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /applepay/session ────────────────────────────────────────────────────────

@router.post("/applepay/session")
async def applepay_session(
    payload: ApplePaySessionRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
):
    """Apple Pay merchant validation — proxies ``GET /v1/applepay/initiate``.

    ⚠ **NOTHING CALLS THIS. Do not wire a checkout back to it.** The Apple Pay
    button posts merchant validation straight to
    ``https://api.moyasar.com/v1/applepay/initiate``, which is what Moyasar's
    guide prescribes and what their SDK is built against — see
    ``frontend/lib/moyasar.ts``. This route was written from the plan's
    unverified guess ("likely a thin backend route proxying the call",
    moyasar_payments.md §Apple Pay step 3) and, once Apple Pay was switched on,
    it silently failed every payment for two reasons that no proxy can fix:
    moyasar.js sends an ``X-Moyasar-Form-Version`` header our CORS allowlist
    rejected at preflight, and it sends no Authorization header, so the
    dependency below 401s it. Kept only as the starting point should we ever
    move to our own Apple Developer merchant certificate, where a server-side
    session really would be required.
    """
    result = await payment_service.applepay_session(payload.validation_url)
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /subscription ────────────────────────────────────────────────────────────
# The cancellation feature (`.claude/plans/subscription_cancellation.md`). It
# lives on the payments router because إعدادات الحساب reads it next to the
# receipts list and because "what did you buy, and until when" is the same
# question /history answers per row — but the logic is in its own service:
# nothing here moves money.

@router.get("/subscription")
async def subscription(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """The caller's subscription as إعدادات الحساب renders it.

    Returns::

        {
          "plan_id": "pro",                     # null when there is no row
          "plan_name_ar": "الاحترافية",
          "expires_at": "2026-09-02T…",         # null for a non-expiring grant
          "source": "payment",                  # payment|code|manual|signup|trial|apple|google|test_store
          "cancellable": true,                  # a PAID (web) term still running — never a store row
          "renewal_cancelled_at": null,         # set = already opted out
          "renewal_grace_until": null,          # 196: set ONLY while a declined
                                                #   renewal keeps the plan past
                                                #   expires_at — it runs to here
          "managed_by": "moyasar",              # Phase 4b: who bills the RUNNING plan —
                                                #   "moyasar" | "apple" | "google" | null
                                                #   (no running plan, a grant, or the Test Store)
          "store_billing_issue": false,         # Phase 4b: the store reports a billing problem
                                                #   on a running store plan
          "early_adopter": {                    # المشتركون الأوائل — the CALLER's own seat
            "is_member": true,
            "promo_ends_at": "2026-11-14T…",    # null when not a member
            "returnable": false,                # started on عرض الشهر الأول → a cancel
                                                #   does NOT forfeit the price for good
            "tier_rules": false                 # 192 ladder_v2: cancelling loses the seat
          },                                    #   and its tier; never-used tiers stay open
          # 226 — تغيير الباقة (scheduled downgrade). Additive.
          "pending_plan_id": "pro_plus",        # null when no change is scheduled
          "pending_plan_name_ar": "الاحترافية بلس",
          "pending_price_sar": "99.90",         # the price PROMISED when scheduled — the
                                                #   most the next renewal charges (less
                                                #   only if a fresh quote then is lower);
                                                #   never null while a change is pending
          "pending_promo_months": 2,            # months at that price when it is an offer
          "downgrade_options": [                # empty unless: paid term running and
            {"plan_id": "pro_plus",             #   renewal not cancelled; only renewable,
             "name_ar": "الاحترافية بلس",       #   purchasable plans below the current
             "price_sar": "149.90",             #   one, nearest first
             "promo_price_sar": "99.90",        # null unless the first renewal is below list
             "promo_months": 2},                # null unless that price is a batch offer
            {"plan_id": "pro", "name_ar": "الاحترافية", "price_sar": "94.90",
             "promo_price_sar": null, "promo_months": null}
          ],
          "downgrade_blocked_reason": null      # "no_payment_method" while options
                                                #   are listed but no chargeable card
                                                #   exists — POST would 409
        }

    The change takes effect at the next renewal (``expires_at``, or
    ``renewal_grace_until`` while a declined renewal is retried): the current
    term runs out untouched and is never refunded or shortened.

    ``cancellable`` describes the SUBSCRIPTION, not the button: it stays true
    while ``renewal_cancelled_at`` is set, because an undo makes cancelling
    legal again. The dialog reads both.

    ``early_adopter`` exists so the cancel flow can render the forfeiture
    warning (early_adopters.md §6.2): cancelling releases the seat and the promo
    price is gone for good, while an undo before ``expires_at`` restores it.
    It reports membership and nothing else — **there is no seat count on this
    payload, and there will not be one** (§1.10). It is always present:
    ``{"is_member": false, "promo_ends_at": null}`` covers "no campaign", "not a
    member" and "the seat table could not be read", which are indistinguishable
    to a client on purpose.

    This exists rather than a ``source`` field on ``GET /usage`` because the
    quota report is read on the message path by every send — a money-shaped
    field does not belong on it.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await subscription_service.get_subscription(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


@router.post("/subscription/cancel")
async def cancel_subscription(
    payload: CancelSubscriptionRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Opt out of renewal and record the exit survey.

    Body ``{"reason": "expensive"|"no_longer_needed"|"something_wrong"|"other",
    "comment": "…"?}``. Returns the same shape as ``GET /subscription``, with
    ``renewal_cancelled_at`` now set.

    **Nothing about the current term changes** — access runs to ``expires_at``
    and then falls back to the free plan, exactly as it would have. This is not
    a refund (that is ``POST /{payment_id}/refund``, unrelated and unchanged),
    and in Wave 1 it stops no automatic charge, because there is none.

    A scheduled downgrade is dropped in the same write (cancel wins), and
    ``POST /subscription/reactivate`` does not bring it back.

    Errors: 400 VALIDATION_ERROR (unknown reason),
    409 SUBSCRIPTION_MANAGED_BY_STORE (App Store / Google Play bills it — cancel
    there), 409 SUBSCRIPTION_NOT_CANCELLABLE (no paid subscription with a
    running term), 409 SUBSCRIPTION_ALREADY_CANCELLED (a second call — never a
    second survey row), 503 when the write itself fails.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await subscription_service.cancel_renewal(
        supabase, user_id, reason=payload.reason, comment=payload.comment
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


@router.post("/subscription/reactivate")
async def reactivate_subscription(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Undo a cancellation («تراجع عن الإلغاء»). Free — no money moved either way.

    Clears ``renewal_cancelled_at`` and stamps ``revoked_at`` on the newest
    un-revoked survey row. Returns the refreshed ``GET /subscription`` shape.

    Errors: 409 SUBSCRIPTION_MANAGED_BY_STORE (App Store / Google Play bills it),
    409 SUBSCRIPTION_NOT_CANCELLABLE (nothing to undo, or the term has
    already ended — a lapsed plan comes back only through a new purchase),
    503 when the write itself fails.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await subscription_service.reactivate_renewal(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


@router.post("/subscription/downgrade")
async def schedule_subscription_downgrade(
    payload: DowngradeSubscriptionRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """«تغيير الباقة» — move to a LOWER plan at the next renewal.

    Body ``{"plan_id": "pro_plus"|"pro", "expected_price_sar": "99.90",
    "expected_promo_months": 2|null}`` — all three keys REQUIRED;
    ``expected_price_sar`` / ``expected_promo_months`` are what the dialog
    showed for that option (its ``promo_price_sar`` + ``promo_months`` when set,
    else ``price_sar`` + null). Returns
    the ``GET /subscription`` shape with ``pending_*`` set to the stored
    promise. Nothing is charged now and the current term is not touched; the
    renewal grants the target at the promised price or a strictly cheaper
    fresh one. Choosing the pending plan again is a no-op (the stored promise
    stands); choosing another lower plan replaces it.

    Errors, in this order: 409 SUBSCRIPTION_NOT_CANCELLABLE (no paid
    subscription with a running term), 409 SUBSCRIPTION_ALREADY_CANCELLED
    (renewal is cancelled — undo the cancel first), 409
    SUBSCRIPTION_DOWNGRADE_INVALID (not a renewable, purchasable plan ranked
    below the current one — basic and free never are), 409
    SUBSCRIPTION_DOWNGRADE_NO_METHOD (no chargeable stored card), 409
    SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED (the price or its months moved since
    the dialog — nothing written; re-read GET and confirm again), 503 when the
    quote or the write fails.

    ``billing_term`` (optional, 239 — default "standard"): the term the next
    renewal moves to. A YEARLY subscriber may schedule the monthly term of the
    same plan or of a lower one (the options carry ``billing_term:
    "standard"``); the response's ``renewal_billing_term`` is then "standard".
    Any other value → 409 SUBSCRIPTION_DOWNGRADE_INVALID.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await subscription_service.schedule_downgrade(
        supabase, user_id, payload.plan_id, payload.expected_price_sar,
        payload.expected_promo_months, billing_term=payload.billing_term,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


@router.delete("/subscription/downgrade")
async def cancel_subscription_downgrade(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """«تراجع» — drop the scheduled plan change; the renewal goes back to the
    current plan. Returns the ``GET /subscription`` shape. A no-op 200 when
    nothing is pending. 503 when the write itself fails."""
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await subscription_service.cancel_scheduled_downgrade(supabase, user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /method (stored card — auto-renewal plan §6 / §8) ────────────────────────
# The card-update surface the dunning ladder needs. Read is display-only; the
# token itself has no route, on any method, ever.

@router.get("/method")
async def payment_method(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """The caller's stored card, as إعدادات الحساب renders it.

    Returns (flat — ``has_method`` is the only field guaranteed meaningful)::

        {
          "enabled": true,                  # SUBSCRIPTION_AUTO_RENEWAL_ENABLED
          "has_method": true,
          "payment_method_id": "<uuid>",
          "provider": "moyasar",
          "brand": "mada",                  # may be null
          "last4": "1234",                  # may be null
          "exp_month": 12, "exp_year": 2030,
          "consent_given_at": "2026-08-11T…",
          "created_at": "2026-08-11T…"
        }

    With the feature off, or with nothing stored, every field but ``enabled``
    is null/false and the DB is not touched at all — so "feature off", "no
    card" and "backend predates this endpoint" all look the same to the
    settings dialog, which is what keeps a billing hiccup from standing in
    front of the password and delete-account controls.

    There is **no field carrying the provider token**, on any branch: it is not
    selected on this path, so it cannot be serialized by accident.
    """
    response.headers["Cache-Control"] = _NO_STORE
    if not payment_method_service.auto_renewal_enabled():
        return {"enabled": False, **payment_method_service.describe_method(None)}
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    row = await run_db(payment_method_service.get_active_method, supabase, user_id)
    return {"enabled": True, **payment_method_service.describe_method(row)}


@router.delete("/method")
async def delete_payment_method(
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Forget the caller's stored card («حذف البطاقة المحفوظة»).

    Marks the row revoked AND asks Moyasar to invalidate the token — a live
    token behind a card the user believes they deleted is the bug this endpoint
    exists to prevent.

    Deliberately NOT gated on the feature flag: a card stored while the feature
    was on must remain deletable after it is turned off.

    Returns ``{"revoked": bool, "provider_confirmed": bool, "has_method": false,
    …the emptied card shape}`` — the emptied state rides along so the caller can
    write it straight into its cache.

    ``revoked: false`` simply means there was nothing stored (idempotent, never
    an error). ``provider_confirmed: false`` with ``revoked: true`` means our row
    is gone but Moyasar did not confirm — logged at ERROR for an operator; the
    user is still shown a success, because from their side the card IS
    forgotten.
    """
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_method_service.revoke_active_method(
        supabase, user_id, reason="user_request"
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /{payment_id}/consent ────────────────────────────────────────────────────
# Declared before /{payment_id}/refund but after every static path, for the
# same declaration-order reason noted below.

@router.post("/{payment_id}/consent")
async def recurring_consent(
    payment_id: str,
    payload: RecurringConsentRequest,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Record consent to auto-renewal for an open checkout, BEFORE it is paid.

    Body: ``{"accepted": true}``. The page must call this after the user ticks
    the checkbox and **before** mounting the Moyasar form with
    ``credit_card: {save_card: true}`` — a token stored against a payment with
    no consent record is refused at capture time and silently discarded.

    Returns::

        {"enabled": true, "accepted": true, "payment_id": "<uuid>",
         "plan_id": "pro", "consent_given_at": "2026-08-11T…",
         "disclosure_version": "v1",
         "recurring_disclosure_ar": "بتأكيد الشراء تُفوّض «ريحان» …"}

    …or, when the feature is off::

        {"enabled": false, "accepted": false, "payment_id": "<uuid>",
         "consent_given_at": null}

    The flag-off answer is a **200**, not an error: the page calls this
    unconditionally for pro/max and branches on ``enabled``. It is also exactly
    what the checkout session's ``requires_recurring_consent: false`` already
    told the page to expect, so a correct client never gets here with the flag
    down.

    Idempotent — a reload returns the FIRST consent, with its original
    timestamp.

    Errors: 400 VALIDATION_ERROR (``accepted`` not true),
    404 PAYMENT_NOT_FOUND (unknown / another user's payment),
    409 PAYMENT_CONSENT_INVALID (the payment is no longer an open checkout, or
    the plan does not renew — ``basic`` never does),
    503 SERVICE_UNAVAILABLE (the consent write failed; the purchase must not
    proceed as a recurring one on an unprovable consent).
    """
    validate_uuid(payment_id, "معرف عملية الدفع")
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.record_recurring_consent(
        supabase, user_id, payment_id, accepted=payload.accepted
    )
    response.headers["Cache-Control"] = _NO_STORE
    return result


# ── /{payment_id}/refund ─────────────────────────────────────────────────────
# Declared LAST: FastAPI matches in declaration order, so every static path
# above wins over this template.

@router.post("/{payment_id}/refund")
async def refund(
    payment_id: str,
    response: Response,
    current_user: AuthUser = Depends(get_current_user),
    supabase: SupabaseClient = Depends(get_supabase),
):
    """Self-serve refund of the caller's own payment, inside 24 hours.

    Refunds ``amount − 2.00 SAR`` (the disclosed processing fee), stamps
    ``refund_fee_sar`` + ``refunded_amount_sar``, and revokes the granted term
    via ``revoke_plan_grant`` — a refund is an UNDO, so a refunded upgrade
    restores the prior plan rather than destroying it.

    **Refunds unwind newest-first.** A payment whose value a LATER purchase
    already spent as an upgrade credit is refused (409): returning it would hand
    back the money while ``revoke_plan_grant`` — correctly — declines to eat
    days of the plan the user currently holds. Refunding the newest purchase
    first RESTORES the plan underneath it and un-blocks the one below
    automatically, so the whole ladder is still self-serve, just in order.

    Returns the updated receipt (same shape as ``/history`` items) plus::

        "revoked": true,
        "revoke_action": "restored"|"subtracted"|"already_revoked"|…

    ``revoked: false`` with ``revoke_action: "plan_switched"`` means the money
    went back and the entitlement STANDS — it is logged at ERROR and needs a
    human. Self-serve refunds cannot produce it any more (the guard above
    refuses first); a dashboard-side refund still can.

    Errors: 404 PAYMENT_NOT_FOUND (not the caller's / unknown),
    409 PAYMENT_REFUND_WINDOW_CLOSED (past 24h, already refunded, not paid, or
    superseded by a later upgrade),
    409 PAYMENT_NOT_REFUNDABLE (an عرض الشهر الأول first month, or an App Store /
    Google Play payment — the store refunds those, Phase 4b),
    502 PAYMENT_PROVIDER_ERROR (Moyasar refused the refund).
    """
    validate_uuid(payment_id, "معرف عملية الدفع")
    user_id = await run_db(get_user_id, supabase, current_user.auth_id)
    result = await payment_service.refund_payment(supabase, user_id, payment_id)
    response.headers["Cache-Control"] = _NO_STORE
    return result
