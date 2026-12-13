"""Tamara — buy now, pay later, on YEARLY plans only (247, tamara_bnpl.md).

Owner 2026-12-12: Tamara is offered beside the card form on the yearly page and
nowhere else. The money rules are payment_service's, unchanged — this module
only opens Tamara's checkout and turns what Tamara says about an order into the
same three outcomes a card payment has: paid (→ the one shared paid path),
failed, refunded.

THE FLOW
    1. ``create_checkout`` prices the sale through ``payment_service.create_checkout``
       (provider="tamara": same price, credit, guards and row as a card
       purchase), asks Tamara's pre-check, opens a Tamara checkout session
       for exactly that amount, and stamps the order id on the row
       (``provider_ref``). The browser is sent to Tamara's page.
    2. The customer finishes (or cancels) on Tamara and comes back to
       ``/pay/callback?provider=tamara&payment_id=…``; that page calls
       ``verify_order``. Tamara also calls our webhook (``handle_notification``).
    3. Both run ``_settle``: re-read the order from Tamara (the body of a
       webhook and the query string of a redirect are triggers, never
       evidence), check it is OUR order for OUR amount, then move it forward —
       approved → authorise → capture — and only when Tamara itself reports
       ``fully_captured`` mark the row paid and grant, through
       ``payment_service._mark_paid_and_grant``. Idempotent end to end: every
       step re-reads, a 409 from Tamara means someone else already moved it.

WHY CAPTURE AT ONCE: a subscription is delivered the moment it is granted, so
the whole order is captured immediately (Tamara settles a captured order to us;
an approved order that is never authorised expires after 72 hours and the
customer is not charged).

NEVER: a card token (the customer pays Tamara, not us), a renewal (renewal_service
refuses a term no Moyasar payment funded — a Tamara term simply ends), VAT on
the Tamara order (our receipts carry no tax language, so neither does Tamara's
invoice), or a customer phone number stored by us (it goes to Tamara only).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from supabase import Client as SupabaseClient

from backend.app.errors import ErrorCode, LunaHTTPException, MSG_SERVICE_UNAVAILABLE
from backend.app.services import payment_service as ps
from backend.app.services import tamara_client as tc
from backend.app.services.audit_service import write_audit_log
from shared.config import get_settings
from shared.db.run import run_db

logger = logging.getLogger(__name__)

PROVIDER = ps.PROVIDER_TAMARA
# The ONE number a Tamara order is opened at: "pay in 4". Sent only when the
# account turns out to have Tamara's single checkout OFF (see _open_session).
INSTALMENTS = 4
# At most this many forward moves per settle (approved → authorised → captured).
MAX_STEPS = 3

# ── Arabic messages (rule 5) ──────────────────────────────────────────────────
TAMARA_UNAVAILABLE_AR = "الدفع بالتقسيط عبر تمارا غير متاح حالياً، يمكنك الدفع بالبطاقة"
TAMARA_PHONE_INVALID_AR = "أدخل رقم جوال سعودي صحيح يبدأ بـ 05"
TAMARA_NOT_ELIGIBLE_AR = (
    "لا تتيح تمارا تقسيط هذا المبلغ لهذا الرقم حالياً، يمكنك الدفع بالبطاقة"
)
TAMARA_CHECKOUT_FAILED_AR = "تعذّر فتح صفحة تمارا الآن، حاول مجدداً أو ادفع بالبطاقة"

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_PHONE_RE = re.compile(r"^(?:00966|\+966|966|0)?(5\d{8})$")


class TamaraMismatch(Exception):
    """The order Tamara reports is not the one our row priced."""


# ═══════════════════════════════════════════════════════════════════════════
# helpers
# ═══════════════════════════════════════════════════════════════════════════


def normalize_phone(raw: Any) -> Optional[str]:
    """A Saudi mobile as ``+9665XXXXXXXX``, or None. Accepts 05…, 5…, 9665…,
    +9665…, 009665…, Arabic-Indic digits, spaces and dashes."""
    if not isinstance(raw, str):
        return None
    s = re.sub(r"[\s\-()‎‏]", "", raw.translate(_ARABIC_DIGITS))
    m = _PHONE_RE.match(s)
    return f"+966{m.group(1)}" if m else None


def _split_name(full: Optional[str]) -> tuple[str, str]:
    """Tamara requires a first AND a last name. A one-word name (353 of our
    users) is sent as both; no name at all is the generic «عميل»."""
    parts = [p for p in str(full or "").split() if p]
    if not parts:
        return "عميل", "ريحان"
    if len(parts) == 1:
        return parts[0], parts[0]
    return parts[0], " ".join(parts[1:])


def _ddmmyyyy(value: Any) -> Optional[str]:
    ts = ps._parse_ts(value)
    return ts.strftime("%d-%m-%Y") if ts else None


def _risk_profile(supabase: SupabaseClient, user_id: str) -> dict:
    """Tamara's ``risk_assessment`` from what we hold anyway: the account's age
    and its paid purchases. Sync. Best effort — an empty dict on any failure
    (the field is required, its contents are not)."""
    out: dict[str, Any] = {"is_premium_customer": False, "total_order_count": 0,
                           "order_count_last_24h": 0, "date_first_paid": None,
                           "date_last_paid": None}
    try:
        users = getattr(
            supabase.table("users").select("created_at").eq("user_id", user_id).limit(1).execute(),
            "data", None,
        ) or []
        created = _ddmmyyyy((users[0] if users else {}).get("created_at"))
        if created:
            out["account_creation_date"] = created
        rows = getattr(
            supabase.table("payment_transactions")
            .select("paid_at, status")
            .eq("user_id", user_id)
            .in_("provider", list(ps.OWN_PROVIDERS))
            .in_("status", ["paid", "refunded"])
            .limit(200)
            .execute(),
            "data", None,
        ) or []
        paid = sorted(t for t in (ps._parse_ts(r.get("paid_at")) for r in rows) if t)
        if paid:
            now = ps._now()
            out["total_order_count"] = len(paid)
            out["order_count_last_24h"] = sum(1 for t in paid if now - t <= timedelta(hours=24))
            out["date_first_paid"] = paid[0].strftime("%d-%m-%Y")
            out["date_last_paid"] = paid[-1].strftime("%d-%m-%Y")
            out["is_premium_customer"] = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("tamara risk profile unreadable for user=%s: %s", user_id, exc)
    return out


def _item(row_or_quote: dict, name: str) -> dict:
    """The ONE line of a yearly order. VAT-free on purpose (module docstring):
    unit = total = what the customer pays."""
    plan_id = str(row_or_quote.get("plan_id") or "plan")
    amount = ps.q2(row_or_quote.get("amount_sar"))
    return {
        "reference_id": plan_id,
        "type": "Digital",
        "name": (name or plan_id)[:255],
        "sku": f"rayhan-{plan_id}-yearly"[:128],
        "quantity": 1,
        "unit_price": tc.money(amount),
        "discount_amount": tc.money(0),
        "tax_amount": tc.money(0),
        "total_amount": tc.money(amount),
    }


def _callback_url(payment_id: str) -> str:
    base = get_settings().PUBLIC_WEB_URL
    return f"{base}/pay/callback?provider=tamara&payment_id={payment_id}"


def _order_summary(order: dict) -> dict:
    """What we keep of a Tamara order on our row (raw_payload). No consumer
    block, no address: Tamara holds those; we keep the money facts."""
    keep = ("order_id", "order_reference_id", "order_number", "status", "payment_type",
            "instalments", "total_amount", "captured_amount", "refunded_amount",
            "canceled_amount", "paid_amount", "settlement_status", "settlement_date",
            "created_at")
    return {k: order.get(k) for k in keep if k in order}


def _as_fetched(order: dict) -> dict:
    """The provider object ``payment_service``'s shared paths take: ``id`` is
    what they stamp as ``provider_ref``; ``source.message`` is what
    ``_mark_failed`` records as the decline reason."""
    status = str(order.get("status") or "").lower()
    return {
        "id": order.get("order_id"),
        "provider": PROVIDER,
        "status": status,
        "source": {"message": f"tamara:{status}" if status else None},
        "order": _order_summary(order),
    }


def _assert_matches(row: dict, order: dict) -> None:
    """The order Tamara reports must be the one we priced (the Moyasar rule)."""
    if str(order.get("order_reference_id") or "") != str(row.get("payment_id")):
        raise TamaraMismatch(
            f"order_reference_id={order.get('order_reference_id')!r} names another payment"
        )
    ref = row.get("provider_ref")
    if ref and str(ref) != str(order.get("order_id")):
        raise TamaraMismatch(f"order_id={order.get('order_id')!r} is not this row's {ref!r}")
    total = order.get("total_amount") or {}
    if tc.amount_of(total) != ps.q2(row.get("amount_sar")):
        raise TamaraMismatch(
            f"amount mismatch: tamara={tc.amount_of(total)} expected={ps.q2(row.get('amount_sar'))}"
        )
    if str((total or {}).get("currency") or "").upper() != ps.CURRENCY:
        raise TamaraMismatch(f"currency mismatch: {total.get('currency')!r}")


def _get_row_by_order(supabase: SupabaseClient, order_id: str) -> Optional[dict]:
    res = (
        supabase.table("payment_transactions")
        .select(ps._TXN_COLUMNS)
        .eq("provider", PROVIDER)
        .eq("provider_ref", str(order_id))
        .limit(1)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _locate(supabase: SupabaseClient, order: dict) -> Optional[dict]:
    """Our row for a fetched Tamara order: by ``provider_ref`` first, then by
    ``order_reference_id`` (= our payment_id) for a row whose stamp was lost.
    Only ever a Tamara row."""
    row = _get_row_by_order(supabase, str(order.get("order_id") or ""))
    if row is not None:
        return row
    candidate = order.get("order_reference_id")
    if candidate and ps._is_uuid(candidate):
        row = ps._get_transaction(supabase, str(candidate))
        if row and ps._is_tamara_row(row) and not row.get("provider_ref"):
            return row
        if row:
            logger.warning("tamara order %s names payment=%s (provider=%r ref=%r) — not taken",
                           order.get("order_id"), candidate, row.get("provider"),
                           row.get("provider_ref"))
    return None


# ═══════════════════════════════════════════════════════════════════════════
# 1. checkout
# ═══════════════════════════════════════════════════════════════════════════


async def _open_session(payload: dict) -> dict:
    """``POST /checkout``, first as Tamara's single checkout (the customer picks
    the plan on Tamara's page). An account with single checkout OFF answers
    400 asking for a payment type — then ONE retry as "pay in 4". A 400 opens
    no order, so the retry cannot make a second one."""
    try:
        return await tc.create_checkout(payload)
    except tc.TamaraError as exc:
        text = f"{exc.payload}".lower()
        if exc.status == 400 and ("payment_type" in text or "instalment" in text):
            logger.info("tamara: single checkout is off for this account — retrying as pay-in-%d",
                        INSTALMENTS)
            return await tc.create_checkout(
                {**payload, "payment_type": "PAY_BY_INSTALMENTS", "instalments": INSTALMENTS}
            )
        raise


async def _expire_row(supabase: SupabaseClient, payment_id: str, reason: str) -> None:
    """A quote that never reached Tamara stops being an open quote."""
    try:
        await run_db(ps._update_transaction, supabase, payment_id,
                     {"status": ps.STATUS_EXPIRED, "decline_reason": reason[:500]})
    except Exception as exc:  # noqa: BLE001
        logger.warning("tamara: could not expire payment=%s (%s)", payment_id, exc)


async def create_checkout(
    supabase: SupabaseClient,
    user_id: str,
    plan_id: str,
    *,
    phone: str,
    offer: Optional[str] = None,
    is_mobile: bool = False,
) -> dict:
    """Price a yearly sale, open a Tamara checkout for it, return its URL.

    Refusals: 403 FORBIDDEN (Tamara not offered to this user), 400
    VALIDATION_ERROR (not a Saudi mobile), every refusal of a card checkout
    (same guards, same codes), 409 PAYMENT_TAMARA_NOT_ELIGIBLE (Tamara's
    pre-check said no — the card form is still there), 502
    PAYMENT_PROVIDER_ERROR (Tamara refused the session), 503 when Tamara is
    unreachable or unconfigured.
    """
    if not tc.sale_enabled(user_id):
        raise LunaHTTPException(status_code=403, code=ErrorCode.FORBIDDEN,
                                detail=TAMARA_UNAVAILABLE_AR)
    phone_e164 = normalize_phone(phone)
    if phone_e164 is None:
        raise LunaHTTPException(status_code=400, code=ErrorCode.VALIDATION_ERROR,
                                detail=TAMARA_PHONE_INVALID_AR)

    quote = await ps.create_checkout(
        supabase, user_id, plan_id, billing_term=ps.BILLING_TERM_YEARLY, offer=offer,
        provider=PROVIDER,
    )
    payment_id = str(quote["payment_id"])
    amount = ps.q2(quote["amount_sar"])
    customer = await run_db(ps._fetch_customer_identity, supabase, user_id)

    # Tamara's pre-check (advisory, ~2s cap). False = Tamara will decline:
    # say so here instead of sending the customer to a page that refuses them.
    # None (no answer) = let them try, as Tamara advises.
    eligible = await tc.check_eligibility(amount, phone_e164, customer.get("email"))
    if eligible is False:
        await _expire_row(supabase, payment_id, "tamara:not_eligible")
        logger.info("tamara checkout: user=%s payment=%s not eligible (amount=%s)",
                    user_id, payment_id, amount)
        raise LunaHTTPException(status_code=409, code=ErrorCode.PAYMENT_TAMARA_NOT_ELIGIBLE,
                                detail=TAMARA_NOT_ELIGIBLE_AR)

    first, last = _split_name(customer.get("full_name_ar"))
    risk = await run_db(_risk_profile, supabase, user_id)
    callback = _callback_url(payment_id)
    payload = {
        "order_reference_id": payment_id,
        "order_number": payment_id,
        "description": str(quote.get("description") or "")[:255],
        "country_code": "SA",
        "locale": "ar_SA",
        "platform": "Rayhan web",
        "is_mobile": bool(is_mobile),
        "total_amount": tc.money(amount),
        "shipping_amount": tc.money(0),
        "tax_amount": tc.money(0),
        "items": [_item(quote, str(quote.get("description") or ""))],
        "consumer": {
            "first_name": first,
            "last_name": last,
            "phone_number": phone_e164,
            **({"email": customer["email"]} if customer.get("email") else {}),
        },
        "merchant_url": {"success": callback, "failure": callback, "cancel": callback},
        "risk_assessment": risk,
        "additional_data": {"billing_term": "yearly"},
    }

    try:
        session = await _open_session(payload)
    except tc.TamaraUnconfigured:
        await _expire_row(supabase, payment_id, "tamara:unconfigured")
        raise LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                                detail=TAMARA_UNAVAILABLE_AR, headers={"Retry-After": "60"})
    except tc.TamaraUnavailable as exc:
        await _expire_row(supabase, payment_id, "tamara:unavailable")
        logger.warning("tamara checkout: Tamara unreachable for payment=%s: %s", payment_id, exc)
        raise LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                                detail=MSG_SERVICE_UNAVAILABLE, headers={"Retry-After": "5"})
    except tc.TamaraError as exc:
        await _expire_row(supabase, payment_id, f"tamara:checkout_refused:{exc.status}")
        logger.error("tamara checkout refused for payment=%s: %s payload=%r",
                     payment_id, exc, exc.payload)
        raise LunaHTTPException(status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR,
                                detail=TAMARA_CHECKOUT_FAILED_AR)

    order_id = session.get("order_id")
    checkout_url = session.get("checkout_url")
    if not ps._is_uuid(order_id) or not isinstance(checkout_url, str) \
            or not checkout_url.startswith("https://"):
        await _expire_row(supabase, payment_id, "tamara:bad_session")
        logger.error("tamara checkout for payment=%s answered an unusable session: %r",
                     payment_id, {k: session.get(k) for k in ("order_id", "status")})
        raise LunaHTTPException(status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR,
                                detail=TAMARA_CHECKOUT_FAILED_AR)

    await run_db(ps._update_transaction, supabase, payment_id, {
        "provider_ref": str(order_id),
        "raw_payload": {
            "id": str(order_id),
            "provider": PROVIDER,
            "status": str(session.get("status") or "new"),
            "checkout_id": session.get("checkout_id"),
        },
    })
    await run_db(
        write_audit_log, supabase, user_id=user_id, action="update",
        resource_type="payment_transaction", resource_id=payment_id,
        metadata={"event": "tamara_checkout_opened", "plan_id": plan_id,
                  "amount_sar": ps._money(amount), "order_id": str(order_id),
                  "eligible": eligible},
    )
    logger.info("tamara checkout opened: user=%s plan=%s payment=%s order=%s amount=%s",
                user_id, plan_id, payment_id, order_id, amount)
    return {
        "payment_id": payment_id,
        "checkout_url": checkout_url,
        "amount_sar": ps._money(amount),
        "plan_id": plan_id,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 2. settle — the one path the callback page and the webhook share
# ═══════════════════════════════════════════════════════════════════════════


async def _capture(row: dict, order: dict) -> None:
    order_items = [i for i in (order.get("items") or []) if isinstance(i, dict)]
    items = [
        {
            "reference_id": str(i.get("reference_id") or row.get("plan_id")),
            "type": str(i.get("type") or "Digital"),
            "name": str(i.get("name") or row.get("plan_id")),
            "sku": str(i.get("sku") or f"rayhan-{row.get('plan_id')}-yearly"),
            "quantity": int(i.get("quantity") or 1),
            "total_amount": i.get("total_amount") or tc.money(row.get("amount_sar")),
            **({"unit_price": i["unit_price"]} if i.get("unit_price") else {}),
            **({"tax_amount": i["tax_amount"]} if i.get("tax_amount") else {}),
            **({"discount_amount": i["discount_amount"]} if i.get("discount_amount") else {}),
        }
        for i in order_items
    ] or [_item(row, str(row.get("plan_id") or ""))]
    await tc.capture_order(
        str(order.get("order_id")), ps.q2(row.get("amount_sar")), items,
        shipped_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


async def _settle(supabase: SupabaseClient, row: dict, order: dict, *, source: str) -> dict:
    """Move one order forward and record the outcome. ``order`` is a FRESH
    ``GET /orders/{id}``; raises TamaraMismatch / TamaraError for the caller to
    map. Every forward step re-reads the order, so a step someone else already
    took (409) is simply observed, never repeated."""
    payment_id = row["payment_id"]
    _assert_matches(row, order)
    order_id = str(order.get("order_id"))

    if row.get("status") == "refunded":
        # Never walk a refunded payment forward again (the Moyasar rule). The
        # refund event that follows our own self-serve refund still runs the
        # shared refund path, which knows it already ran once.
        if str(order.get("status") or "").lower() in ("fully_refunded", "partially_refunded"):
            return await ps._mark_refunded(supabase, row, _as_fetched(order))
        return {"status": "refunded", "payment_id": payment_id, "granted": False}

    for _step in range(MAX_STEPS):
        status = str(order.get("status") or "").lower()
        try:
            if status == "approved":
                await tc.authorise_order(order_id)
            elif status == "authorised":
                await _capture(row, order)
            else:
                break
        except tc.TamaraConflict as exc:
            # Someone else moved it (the other path, Tamara's auto-authorise)
            # or it can no longer move (expired / canceled): re-read and see.
            logger.info("tamara %s: %s on order=%s — re-reading", source, exc, order_id)
        order = await tc.get_order(order_id)
        _assert_matches(row, order)

    status = str(order.get("status") or "").lower()
    fetched = _as_fetched(order)
    logger.info("tamara %s: payment=%s order=%s status=%s", source, payment_id, order_id, status)

    if status == "fully_captured":
        return await ps._mark_paid_and_grant(supabase, row, fetched)
    if status in ("fully_refunded", "partially_refunded"):
        return await ps._mark_refunded(supabase, row, fetched)
    if status in ("declined", "expired", "canceled"):
        return await ps._mark_failed(supabase, row, fetched)

    # new / approved / authorised (a step failed) / partially_captured /
    # updated: nothing to record yet — keep the provider id, grant nothing.
    if status == "partially_captured":
        logger.error("tamara: order=%s for payment=%s is PARTIALLY captured — we never do that",
                     order_id, payment_id)
    await run_db(ps._update_transaction, supabase, payment_id,
                 {"provider_ref": order_id, "raw_payload": fetched})
    return {"status": "pending", "payment_id": payment_id, "granted": False,
            "provider_status": status or None}


# ═══════════════════════════════════════════════════════════════════════════
# 3. the callback page
# ═══════════════════════════════════════════════════════════════════════════


def _not_found() -> LunaHTTPException:
    return LunaHTTPException(status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND,
                             detail=ps.PAYMENT_NOT_FOUND_AR)


async def verify_order(supabase: SupabaseClient, user_id: str, payment_id: str) -> dict:
    """``/pay/callback?provider=tamara&payment_id=…`` — the browser-side sync.

    Binding: OUR ``payment_id`` → our row → ``row.user_id == caller`` and a
    Tamara row. Whatever Tamara appended to the redirect (``paymentStatus``,
    ``orderId``) is never read: the order is fetched by the id ON THE ROW.
    Same answers as ``/payments/verify`` (pending / paid / failed / refunded).
    """
    if not ps._is_uuid(payment_id):
        raise _not_found()
    row = await run_db(ps._get_transaction, supabase, str(payment_id))
    if row is None or row.get("user_id") != user_id or not ps._is_tamara_row(row):
        raise _not_found()
    order_id = row.get("provider_ref")
    if not order_id:
        # The session never opened (the row is expired) — nothing to verify.
        return {"status": "failed" if row.get("status") in ("expired", "failed") else "pending",
                "payment_id": row["payment_id"], "granted": False}

    try:
        order = await tc.get_order(str(order_id))
    except tc.TamaraUnconfigured:
        raise LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                                detail=ps.PAYMENTS_UNAVAILABLE_AR, headers={"Retry-After": "60"})
    except tc.TamaraNotFound:
        raise _not_found()
    except tc.TamaraUnavailable as exc:
        logger.warning("tamara unreachable during verify: %s", exc)
        raise LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                                detail=MSG_SERVICE_UNAVAILABLE, headers={"Retry-After": "5"})
    except tc.TamaraError as exc:
        logger.warning("tamara error during verify: %s", exc)
        raise LunaHTTPException(status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR,
                                detail=ps.PROVIDER_ERROR_AR)

    try:
        return await _settle(supabase, row, order, source="verify")
    except TamaraMismatch as exc:
        logger.error("tamara verify: %s for payment=%s — no grant", exc, payment_id)
        raise LunaHTTPException(status_code=400, code=ErrorCode.PAYMENT_PROVIDER_ERROR,
                                detail=ps.PAYMENT_MISMATCH_AR)
    except tc.TamaraError as exc:
        # A forward step failed (capture refused, Tamara down mid-way). The
        # order is still Tamara's to settle; the webhook or the next verify
        # takes it from where it stands.
        logger.warning("tamara verify: step failed for payment=%s: %s payload=%r",
                       payment_id, exc, exc.payload)
        return {"status": "pending", "payment_id": row["payment_id"], "granted": False,
                "provider_status": str(order.get("status") or "") or None}
    except Exception as exc:  # noqa: BLE001
        # Money may be in and the row marked paid; only the grant failed. Never
        # 500 the callback page (the Moyasar rule) — the webhook finishes it.
        logger.exception("tamara verify: settle failed for payment=%s: %s", payment_id, exc)
        current = await run_db(ps._get_transaction, supabase, str(payment_id)) or row
        return {"status": "paid" if current.get("status") == "paid" else "pending",
                "payment_id": row["payment_id"], "granted": False,
                "plan_id": row.get("plan_id"), "expires_at": None}


# ═══════════════════════════════════════════════════════════════════════════
# 4. the webhook
# ═══════════════════════════════════════════════════════════════════════════


async def handle_notification(supabase: SupabaseClient, body: dict) -> dict:
    """An ALREADY-AUTHENTICATED Tamara notification. The body names the order;
    everything else comes from a fresh ``GET /orders/{id}``. Answers a small
    dict (200) for every content problem; raises ``ps.WebhookRetryable`` (503 —
    Tamara retries at 1, 3, 10, 25 and 60 minutes) only when another attempt
    would genuinely help."""
    event = str(body.get("event_type") or "").strip()
    order_id = body.get("order_id")
    if not order_id or not ps._is_uuid(order_id):
        logger.warning("tamara webhook %s ignored: no usable order id", event or "<none>")
        return {"status": "ignored", "reason": "no_order_id"}

    try:
        order = await tc.get_order(str(order_id))
    except tc.TamaraNotFound:
        logger.warning("tamara webhook %s: order %s not found for our token", event, order_id)
        return {"status": "ignored", "reason": "provider_not_found"}
    except (tc.TamaraUnavailable, tc.TamaraUnconfigured) as exc:
        logger.error("tamara webhook %s: re-fetch failed (%s) — asking for a retry", event, exc)
        raise ps.WebhookRetryable(str(exc))
    except tc.TamaraError as exc:
        logger.error("tamara webhook %s: re-fetch rejected (%s)", event, exc)
        return {"status": "ignored", "reason": "provider_error"}

    try:
        row = await run_db(_locate, supabase, order)
    except Exception as exc:  # noqa: BLE001
        logger.exception("tamara webhook %s: row lookup failed: %s", event, exc)
        raise ps.WebhookRetryable(str(exc))
    if row is None:
        logger.warning("tamara webhook %s: no payment row for order %s", event, order_id)
        return {"status": "ignored", "reason": "unknown_order"}

    try:
        result = await _settle(supabase, row, order, source=f"webhook:{event or '?'}")
    except TamaraMismatch as exc:
        logger.error("tamara webhook %s: %s for payment=%s — no DB write",
                     event, exc, row.get("payment_id"))
        return {"status": "ignored", "reason": "order_mismatch"}
    except tc.TamaraUnavailable as exc:
        raise ps.WebhookRetryable(str(exc))
    except tc.TamaraError as exc:
        # A forward step refused (not a transport failure). Retrying the
        # same notification would hit the same wall; the callback page and
        # Tamara's next event still re-read.
        logger.error("tamara webhook %s: step refused for payment=%s: %s payload=%r",
                     event, row.get("payment_id"), exc, exc.payload)
        return {"status": "ignored", "reason": "step_refused"}
    except Exception as exc:  # noqa: BLE001
        logger.exception("tamara webhook %s: processing failed for %s: %s", event, order_id, exc)
        raise ps.WebhookRetryable(str(exc))
    return {"status": "ok", "event": event, **result}
