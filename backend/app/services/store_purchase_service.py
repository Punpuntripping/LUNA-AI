"""In-app purchases — RevenueCat → Apple / Google / Test Store (mobile Phase 4b).

`.claude/plans/mobile/08_phase4b_build_spec.md` §2 (this module is §2.2, §2.3
and §2.5); verified store facts in `agents_reports/phase4_iap_research_2026-10-28.md`
(cited below as "research §X"). Schema: migration 194.

ONE RECONCILE, TWO DOORS
------------------------
``reconcile()`` is the only code that writes store state. The RevenueCat
webhook (``handle_webhook``) and the app's pull (``app_sync``) both call it, so
the two paths cannot drift (spec §2.5). It is STATE-BASED: whatever event
triggered it, it first re-reads the customer from RevenueCat REST v1 and takes
expiry / refund / auto-renew / billing-issue state from there, because webhook
delivery is at-least-once and NOT ordered (research §D4) and RevenueCat itself
recommends "calling the GET /subscribers REST API endpoint after receiving any
webhook" (research §D5). The webhook event adds exactly one thing REST v1 does
not have: the precise transaction it describes (price paid, currency, offer,
original transaction id) — the "hint".

What a reconcile pass does, in order:

1. **Ledger.** One ``payment_transactions`` row per store transaction,
   idempotent on ``(provider, store_transaction_id)`` (194
   ``uniq_payment_store_txn``). The hint's transaction from the event's own
   fields; every REST product's latest transaction too (an estimate when no
   event ever priced it — §2.5 ``amount_source: rest_estimate``; a later
   webhook for the same transaction corrects it). Rows are INSERTed already
   ``paid``: 114's receipt trigger fires on ``UPDATE OF status`` and a store row
   must never get a receipt number. A store row is never UPDATEd into ``paid``.
2. **Refunds** — ONLY what REST confirms (``refunded_at`` on the product, or
   on the Basic purchase; security review M4). A CANCELLATION carrying
   ``cancel_reason = CUSTOMER_SUPPORT`` / a negative price (research §D3) that
   REST does not confirm yet is answered ``refund_unconfirmed`` and changes
   nothing. A confirmed one: the row → ``refunded``, the plan ends if it was
   that payment's term, the seat is released ``'refund'`` (the tier stays unused
   — pricing v2 §1.4-7). A refund REST no longer shows (REFUND_REVERSED) puts
   the row back to ``paid`` and the grant step re-grants it.
3. **Expiry** of inactive products (``least(expires_at, store expiry)``).
4. **Grants** for active products: ``grant_store_plan`` (pro / max, the STORE's
   expiry) or ``grant_plan`` with the store source (basic), preceded by the
   web's prior snapshot and followed by its usage reset; then the seat claim
   (live + batch + user-initiated only) behind the ineligible-offer guard; and
   the B5 crossover refund when a store sale replaces a running web plan.
5. **Auto-renew / billing-issue flags** (REST ``unsubscribe_detected_at`` /
   ``billing_issues_detected_at``): ``renewal_cancelled_at`` + seat release
   ``'cancelled'``, or the undo + ``restore_early_adopter_seat`` (web
   cancel / reactivate parity, pricing v2 §1.4-6); ``store_billing_issue_at``.

Every state mutation first matches the subscription row on source + plan +
product + chain (194 header: ``grant_plan`` never clears the store columns, so
they can name an OLD chain).

Security review (2026-10-28): users are found ONLY by ``users.purchases_user_id``
(M1, the opaque RevenueCat App User ID); sales that moved no real money
(sandbox, Test Store) count only for the ``IAP_TEST_USER_IDS`` allowlist and
never replace a running web plan (M2); one reconcile per user at a time, a
best-effort Redis lock (L2); store rows carry no name / email snapshot (L3).

Never here: receipts, VAT, consent, Moyasar renewals — Apple / Google are
merchant of record. The ONE Moyasar call is the optional B5 crossover refund.

LOGGING: ids only. Never a token, a receipt, a raw body, an email or the
RevenueCat key (spec §2.2 last bullet).
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid as uuid_module
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from supabase import Client as SupabaseClient

from backend.app import errors as app_errors
from backend.app.errors import ErrorCode, LunaHTTPException, MSG_SERVICE_UNAVAILABLE
from backend.app.services import payment_service as ps
from backend.app.services import revenuecat_client
from backend.app.services import subscription_service
from backend.app.services.audit_service import write_audit_log
from shared.config import get_settings
from shared.db.run import run_db
from shared.observability import get_logfire

logger = logging.getLogger(__name__)
_logfire = get_logfire()


# ═══════════════════════════════════════════════════════════════════════════
# 1. Vocabulary
# ═══════════════════════════════════════════════════════════════════════════

PROVIDER_APPLE = "apple"
PROVIDER_GOOGLE = "google"
PROVIDER_TEST_STORE = "test_store"
STORE_PROVIDERS = frozenset({PROVIDER_APPLE, PROVIDER_GOOGLE, PROVIDER_TEST_STORE})

# Webhook ``store`` (UPPERCASE, research §D2) and REST v1 ``store`` (lowercase,
# research §E1) → our provider / user_subscriptions.source. Everything else
# (AMAZON, STRIPE, PROMOTIONAL, RC_BILLING, MAC_APP_STORE, …) is ignored.
WEBHOOK_STORE_PROVIDER = {
    "APP_STORE": PROVIDER_APPLE,
    "PLAY_STORE": PROVIDER_GOOGLE,
    "TEST_STORE": PROVIDER_TEST_STORE,
}
REST_STORE_PROVIDER = {
    "app_store": PROVIDER_APPLE,
    "play_store": PROVIDER_GOOGLE,
    "test_store": PROVIDER_TEST_STORE,
}

# Product → plan (spec §2.2). Google ids are RevenueCat's
# ``subscriptionId:basePlanId`` in webhooks (research §D2) and the bare
# subscription id as a REST v1 key (research §E1) — both are listed.
PRODUCT_PLAN: dict[str, str] = {
    "rayhan_pro_monthly": "pro",
    "rayhan_pro_monthly_offer": "pro",
    "pro:monthly": "pro",
    "pro": "pro",
    "rayhan_max_monthly": "max",
    "max:monthly": "max",
    "max": "max",
    "rayhan_basic_7d": "basic",
    "basic_7d": "basic",
}
# The ONE Google base plan (spec §2.4: base plan = ``monthly``).
GOOGLE_BASE_PLAN = "monthly"

# What the app buys at the regular price, per store (spec §2.3).
APPLE_REGULAR_PRODUCT = {"pro": "rayhan_pro_monthly", "max": "rayhan_max_monthly",
                         "basic": "rayhan_basic_7d"}
GOOGLE_REGULAR_PRODUCT = {"pro": "pro:monthly", "max": "max:monthly", "basic": "basic_7d"}

SUBSCRIPTION_PLAN_IDS = ("pro", "max")
BASIC_PLAN_ID = "basic"

# §1.1: a non-SAR purchase is booked at RevenueCat's USD price × the SAR peg.
SAR_PER_USD = Decimal("3.75")

# RevenueCat event types (research §D1).
EV_TEST = "TEST"
EV_INITIAL_PURCHASE = "INITIAL_PURCHASE"
EV_RENEWAL = "RENEWAL"
EV_NON_RENEWING_PURCHASE = "NON_RENEWING_PURCHASE"
EV_PRODUCT_CHANGE = "PRODUCT_CHANGE"
EV_CANCELLATION = "CANCELLATION"
EV_UNCANCELLATION = "UNCANCELLATION"
EV_EXPIRATION = "EXPIRATION"
EV_BILLING_ISSUE = "BILLING_ISSUE"
EV_TRANSFER = "TRANSFER"
EV_REFUND_REVERSED = "REFUND_REVERSED"

PURCHASE_EVENTS = frozenset({EV_INITIAL_PURCHASE, EV_RENEWAL, EV_NON_RENEWING_PURCHASE,
                             EV_PRODUCT_CHANGE})
# The events that trigger a reconcile. REFUND_REVERSED (App Store only,
# research §D1) runs the ordinary REST reconcile: a product REST shows active
# again re-grants (security review M4). TRANSFER, SUBSCRIPTION_PAUSED,
# TEMPORARY_ENTITLEMENT_GRANT, SUBSCRIPTION_EXTENDED and the rest log an outcome
# and change nothing (spec §2.2) — the next lifecycle event or app-sync picks up
# whatever REST says by then.
LIFECYCLE_EVENTS = PURCHASE_EVENTS | frozenset(
    {EV_CANCELLATION, EV_UNCANCELLATION, EV_EXPIRATION, EV_BILLING_ISSUE, EV_REFUND_REVERSED}
)

# ``cancel_reason`` (research §D2/§D3). CUSTOMER_SUPPORT = a refund; it does NOT
# mean auto-renew was turned off. BILLING_ERROR = the store could not charge —
# not a user opt-out (web parity: a dunning lapse keeps the seat, 192 I2).
CANCEL_REASON_REFUND = "CUSTOMER_SUPPORT"
CANCEL_REASON_BILLING = "BILLING_ERROR"

PERIOD_INTRO = "INTRO"
PERIOD_PROMOTIONAL = "PROMOTIONAL"

OFFER_KIND_INTRO = "intro"
OFFER_KIND_PROMOTIONAL = "promotional"
OFFER_KIND_DEVELOPER = "developer_offer"

INITIATED_BY_USER = ps.INITIATED_BY_USER
INITIATED_BY_RENEWAL = ps.INITIATED_BY_RENEWAL

# A RENEWAL is a true renewal when the same store chain was running at (or
# within this long before) the charged period's start. Anything later is a
# lapsed user resubscribing — RevenueCat reports that as RENEWAL too
# ("An existing subscription has been renewed or a lapsed user has
# resubscribed") — and a resubscribe is a decision that may claim a seat.
RENEWAL_GAP_TOLERANCE = timedelta(days=1)

# Basic is sold as a one-time 7-day product; REST v1 lists every purchase.
NON_SUBSCRIPTION_SCAN_LIMIT = 20
# Two ledger rows for one non-renewing purchase must never stack 7 more days:
# a webhook transaction id and a REST id may differ (research §E1 lists only
# `id` for non-subscriptions), so a row of the same product within this window
# of the same purchase time is the same purchase.
NON_SUBSCRIPTION_SAME_PURCHASE_WINDOW = timedelta(minutes=2)

# B5 (security review M5): the unused web value is measured over the WHOLE
# remaining web term — same-plan web purchases STACK (grant_plan adds
# duration_days), so a term can be funded by several Moyasar payments. No
# one-period clamp (that clamp exists to stop a CREDIT exceeding one period's
# price; here money goes BACK, and what goes back is what was paid for and not
# used). Bounded by the cash of the payments themselves. How many of the
# user's newest Moyasar rows for the replaced plan are walked.
CROSSOVER_LOOKBACK = 24
# A pending crossover carries its per-payment split as an operator note (ids +
# amounts only), so the refund — or a human — knows which payments to refund.
CROSSOVER_SPLIT_PREFIX = "split:"

# L2 — one reconcile per user at a time (webhook vs app-sync vs a redelivery).
# A Redis SET NX lock; Redis down → proceed unlocked (logged).
RECONCILE_LOCK_PREFIX = "store:reconcile:"
RECONCILE_LOCK_TTL_S = 60
WEBHOOK_LOCK_WAIT_S = 2.0      # busy → 503, RevenueCat redelivers
APP_SYNC_LOCK_WAIT_S = 5.0     # busy → the current state, unreconciled
LOCK_POLL_S = 0.1
_UNLOCK_LUA = ("if redis.call('get', KEYS[1]) == ARGV[1] then "
               "return redis.call('del', KEYS[1]) else return 0 end")

# Webhook / app-sync outcome vocabulary (revenuecat_events.outcome, free text).
OUTCOME_TEST = "test"
OUTCOME_UNKNOWN_USER = "unknown_user"
OUTCOME_IGNORED_STORE = "ignored_store"
OUTCOME_UNKNOWN_PRODUCT = "unknown_product"
OUTCOME_NO_ACTION = "no_action"
OUTCOME_NO_CHANGE = "no_change"
OUTCOME_SANDBOX_IGNORED = "sandbox_ignored"
OUTCOME_SANDBOX_WOULD_REPLACE_WEB = "sandbox_would_replace_web_plan"
OUTCOME_REFUND_UNCONFIRMED = "refund_unconfirmed"


class StoreRetryable(Exception):
    """A transient failure (RevenueCat REST down / unconfigured, REST lagging
    behind the event, a DB write that failed). The webhook answers 5xx so
    RevenueCat redelivers (up to 5 times over ~80 min — research §D4)."""


class StoreBadRequest(Exception):
    """The (authenticated) body is not a RevenueCat event at all."""


# ═══════════════════════════════════════════════════════════════════════════
# 2. Small helpers
# ═══════════════════════════════════════════════════════════════════════════


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def _str(value: Any) -> Optional[str]:
    """A non-empty string, or None. Numbers become strings: Apple transaction
    ids arrive as numbers in REST v1 (research §E1: "parse defensively")."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        value = str(int(value)) if float(value).is_integer() else str(value)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None


def _ms(value: Any) -> Optional[datetime]:
    """RevenueCat ``*_ms`` (epoch milliseconds) → aware datetime."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000.0, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _ts(value: Any) -> Optional[datetime]:
    return ps._parse_ts(value) if isinstance(value, str) else None


def _is_uuid(value: Any) -> bool:
    try:
        uuid_module.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _tel(level: str, name: str, **fields: Any) -> None:
    """Logfire, ids only. Telemetry must never touch the money path."""
    try:
        getattr(_logfire, level)(name, **fields)
    except Exception:  # noqa: BLE001
        pass


def iap_enabled() -> bool:
    return bool(getattr(get_settings(), "APP_IAP_ENABLED", False))


def nonlive_allowed(user_id: Optional[str]) -> bool:
    """IAP_TEST_USER_IDS — the NON-LIVE allowlist (security review M2). Only
    these accounts (users.user_id) get a plan from a sale that moved no real
    money: Apple / Google SANDBOX (TestFlight, App Review, license testers) and
    the RevenueCat Test Store. Everyone else's non-live sale is ignored."""
    if not user_id:
        return False
    allow = getattr(get_settings(), "iap_test_user_ids", frozenset())
    return str(user_id).strip().lower() in allow


def plan_for_product(product_id: Optional[str]) -> Optional[str]:
    return PRODUCT_PLAN.get((product_id or "").strip()) if product_id else None


def canonical_product_id(product_id: Optional[str], provider: Optional[str] = None,
                         *, base_plan: Optional[str] = None) -> Optional[str]:
    """The webhook form of a product id: Google subscriptions as
    ``subscriptionId:basePlanId``. A REST v1 Play key has no base plan (research
    §E1) — it comes back from ``product_plan_identifier``, else our one base
    plan. Apple / Test Store / one-time products are returned as-is."""
    pid = (product_id or "").strip()
    if not pid:
        return None
    if provider == PROVIDER_GOOGLE and ":" not in pid and PRODUCT_PLAN.get(pid) in SUBSCRIPTION_PLAN_IDS:
        return f"{pid}:{(base_plan or GOOGLE_BASE_PLAN).strip()}"
    return pid


def _offer_store(provider: str, product_id: str) -> str:
    """Which ``store_offer_batches.store`` maps this purchase. The Test Store
    has no rows of its own (194 comment); it borrows the row set whose product
    ids it uses, so a Test Store run exercises the same mapping."""
    if provider in (PROVIDER_APPLE, PROVIDER_GOOGLE):
        return provider
    return PROVIDER_GOOGLE if (":" in product_id or product_id in GOOGLE_REGULAR_PRODUCT.values()) \
        else PROVIDER_APPLE


def _normalize_offer_ref(ref: Optional[str]) -> Optional[str]:
    """``monthly:pro-t1-a`` (a SubscriptionOption id, spec §2.4) → ``pro-t1-a``."""
    ref = _str(ref)
    if not ref:
        return None
    return ref.rsplit(":", 1)[-1].strip() or None


def _live_at(row: dict, at: datetime) -> bool:
    start = ps._parse_ts(row.get("valid_from"))
    end = ps._parse_ts(row.get("valid_to"))
    if start is not None and at < start:
        return False
    return end is None or at < end


def _running(sub: Optional[dict], at: Optional[datetime] = None) -> bool:
    if not sub or not sub.get("plan_id") or sub.get("plan_id") == "free":
        return False
    expires = ps._parse_ts(sub.get("expires_at"))
    return expires is None or expires > (at or _now())


# ═══════════════════════════════════════════════════════════════════════════
# 3. Parsing — the webhook event and the REST v1 subscriber
# ═══════════════════════════════════════════════════════════════════════════


@dataclass
class EventFacts:
    """A RevenueCat webhook event, parsed defensively (research §D2: "treat
    Sometimes fields as optional keys, and don't assume Always fields are
    non-null")."""

    event_id: str
    type: str
    app_user_id: Optional[str] = None
    original_app_user_id: Optional[str] = None
    aliases: list[str] = field(default_factory=list)
    store: Optional[str] = None
    environment: Optional[str] = None
    product_id: Optional[str] = None
    new_product_id: Optional[str] = None
    period_type: Optional[str] = None
    purchased_at: Optional[datetime] = None
    expiration_at: Optional[datetime] = None
    event_at: Optional[datetime] = None
    transaction_id: Optional[str] = None
    original_transaction_id: Optional[str] = None
    price_usd: Optional[Decimal] = None
    price_local: Optional[Decimal] = None
    currency: Optional[str] = None
    cancel_reason: Optional[str] = None
    offer_ref: Optional[str] = None

    @property
    def provider(self) -> Optional[str]:
        return WEBHOOK_STORE_PROVIDER.get((self.store or "").upper())

    @property
    def livemode(self) -> bool:
        # spec §2.2: livemode = environment == PRODUCTION and store != TEST_STORE
        return (self.environment or "").upper() == "PRODUCTION" and \
            (self.store or "").upper() != "TEST_STORE"

    @property
    def purchase_product(self) -> Optional[str]:
        """The product a purchase event bought. PRODUCT_CHANGE names the old
        product in ``product_id`` and the new one in ``new_product_id`` (App
        Store, deferred Play changes, research §D2)."""
        if self.type == EV_PRODUCT_CHANGE and self.new_product_id:
            return canonical_product_id(self.new_product_id, self.provider)
        return canonical_product_id(self.product_id, self.provider)

    @property
    def is_refund(self) -> bool:
        """CANCELLATION with cancel_reason CUSTOMER_SUPPORT and/or a negative
        price (research §D3)."""
        if self.type != EV_CANCELLATION:
            return False
        negative = any(p is not None and p < 0 for p in (self.price_usd, self.price_local))
        return (self.cancel_reason or "").upper() == CANCEL_REASON_REFUND or negative


def parse_event(event: Any) -> EventFacts:
    if not isinstance(event, dict):
        raise StoreBadRequest("event is not an object")
    event_id = _str(event.get("id"))
    event_type = (_str(event.get("type")) or "").upper()
    if not event_id or not event_type:
        raise StoreBadRequest("event has no id / type")
    aliases = event.get("aliases") if isinstance(event.get("aliases"), list) else []
    # The store offer used. RevenueCat names it in different fields per store
    # and the docs do not pin it down (research §D2 lists `discount_identifier`
    # and `offer_code`); read both, prefer the discount id. Unknown → the batch
    # mapping falls back to the live rows / the quote (_map_batch).
    offer_ref = _normalize_offer_ref(event.get("discount_identifier")) or \
        _normalize_offer_ref(event.get("offer_code"))
    return EventFacts(
        event_id=event_id,
        type=event_type,
        app_user_id=_str(event.get("app_user_id")),
        original_app_user_id=_str(event.get("original_app_user_id")),
        aliases=[a for a in (_str(x) for x in aliases) if a],
        store=(_str(event.get("store")) or "").upper() or None,
        environment=(_str(event.get("environment")) or "").upper() or None,
        product_id=_str(event.get("product_id")),
        new_product_id=_str(event.get("new_product_id")),
        period_type=(_str(event.get("period_type")) or "").upper() or None,
        purchased_at=_ms(event.get("purchased_at_ms")),
        expiration_at=_ms(event.get("expiration_at_ms")),
        event_at=_ms(event.get("event_timestamp_ms")),
        transaction_id=_str(event.get("transaction_id")),
        original_transaction_id=_str(event.get("original_transaction_id")),
        price_usd=_decimal(event.get("price")),
        price_local=_decimal(event.get("price_in_purchased_currency")),
        currency=(_str(event.get("currency")) or "").upper() or None,
        cancel_reason=(_str(event.get("cancel_reason")) or "").upper() or None,
        offer_ref=offer_ref,
    )


@dataclass
class StoreEntry:
    """One product (subscription) or one purchase (non-subscription) from REST
    v1 ``GET /subscribers`` (research §E1)."""

    kind: str                              # "subscription" | "non_subscription"
    product_id: str                        # canonical (webhook) form
    plan_id: str
    provider: str
    livemode: bool
    store_transaction_id: Optional[str]
    purchased_at: Optional[datetime]
    expires_at: Optional[datetime]         # grace-aware; None for non-subscriptions
    period_type: Optional[str]
    refunded_at: Optional[datetime] = None
    unsubscribed_at: Optional[datetime] = None
    billing_issue_at: Optional[datetime] = None
    price_local: Optional[Decimal] = None
    currency: Optional[str] = None

    @property
    def is_subscription(self) -> bool:
        return self.kind == "subscription"

    def active(self, now: datetime) -> bool:
        if self.refunded_at is not None:
            return False
        if self.is_subscription:
            return self.expires_at is not None and self.expires_at > now
        return False                       # non-subscriptions: see _basic_window_open


def _rest_price(raw: dict) -> tuple[Optional[Decimal], Optional[str]]:
    """Newer v1 payloads carry ``price: {amount, currency}``; older ones none."""
    price = raw.get("price")
    if isinstance(price, dict):
        return _decimal(price.get("amount")), (_str(price.get("currency")) or "").upper() or None
    return None, None


def parse_subscriber(body: Any) -> list[StoreEntry]:
    """REST v1 body (or its ``subscriber`` object) → mapped store entries.
    Products we do not sell and stores we do not take are dropped silently."""
    if isinstance(body, dict) and isinstance(body.get("subscriber"), dict):
        subscriber = body["subscriber"]
    else:
        subscriber = body if isinstance(body, dict) else {}
    out: list[StoreEntry] = []

    subs = subscriber.get("subscriptions")
    for key, raw in (subs.items() if isinstance(subs, dict) else []):
        if not isinstance(raw, dict):
            continue
        provider = REST_STORE_PROVIDER.get((_str(raw.get("store")) or "").lower())
        if provider is None:
            continue
        product_id = canonical_product_id(str(key), provider,
                                          base_plan=_str(raw.get("product_plan_identifier")))
        plan_id = plan_for_product(product_id) or plan_for_product(str(key))
        if plan_id not in SUBSCRIPTION_PLAN_IDS or not product_id:
            continue
        expires = _ts(raw.get("expires_date"))
        grace = _ts(raw.get("grace_period_expires_date"))
        if grace is not None and (expires is None or grace > expires):
            expires = grace                # access continues through the grace period
        amount, currency = _rest_price(raw)
        out.append(StoreEntry(
            kind="subscription",
            product_id=product_id,
            plan_id=plan_id,
            provider=provider,
            livemode=not bool(raw.get("is_sandbox")) and provider != PROVIDER_TEST_STORE,
            store_transaction_id=_str(raw.get("store_transaction_id")),
            purchased_at=_ts(raw.get("purchase_date")),
            expires_at=expires,
            period_type=(_str(raw.get("period_type")) or "").upper() or None,
            refunded_at=_ts(raw.get("refunded_at")),
            unsubscribed_at=_ts(raw.get("unsubscribe_detected_at")),
            billing_issue_at=_ts(raw.get("billing_issues_detected_at")),
            price_local=amount,
            currency=currency,
        ))

    non_subs = subscriber.get("non_subscriptions")
    for key, purchases in (non_subs.items() if isinstance(non_subs, dict) else []):
        plan_id = plan_for_product(str(key))
        if plan_id != BASIC_PLAN_ID or not isinstance(purchases, list):
            continue
        rows = [p for p in purchases if isinstance(p, dict)]
        rows.sort(key=lambda p: _ts(p.get("purchase_date")) or datetime.min.replace(tzinfo=timezone.utc))
        for raw in rows[-NON_SUBSCRIPTION_SCAN_LIMIT:]:
            provider = REST_STORE_PROVIDER.get((_str(raw.get("store")) or "").lower())
            if provider is None:
                continue
            amount, currency = _rest_price(raw)
            out.append(StoreEntry(
                kind="non_subscription",
                product_id=str(key),
                plan_id=plan_id,
                provider=provider,
                livemode=not bool(raw.get("is_sandbox")) and provider != PROVIDER_TEST_STORE,
                # The store's id when REST gives it, else RevenueCat's own id.
                store_transaction_id=_str(raw.get("store_transaction_id")) or _str(raw.get("id")),
                purchased_at=_ts(raw.get("purchase_date")),
                expires_at=None,
                period_type=None,
                # L5: a refunded non-renewing purchase (Basic) carries it too.
                refunded_at=_ts(raw.get("refunded_at")),
                price_local=amount,
                currency=currency,
            ))
    return out


def _matching_entry(entries: list[StoreEntry], *, provider: Optional[str],
                    product_id: Optional[str], txn: Optional[str],
                    purchased_at: Optional[datetime]) -> Optional[StoreEntry]:
    """The REST entry an event names: the product's entry for a subscription;
    for a non-renewing purchase the same transaction id, else the same
    purchase time (REST may list it under RevenueCat's own id, research §E1)."""
    matching = [e for e in entries if e.provider == provider and e.product_id == product_id]
    if not matching:
        return None
    if matching[0].is_subscription:
        return matching[0]
    hit = next((e for e in matching if txn and e.store_transaction_id == txn), None)
    if hit is None and purchased_at is not None:
        hit = next((e for e in matching if e.purchased_at is not None and
                    abs(e.purchased_at - purchased_at) <= NON_SUBSCRIPTION_SAME_PURCHASE_WINDOW), None)
    return hit


# ═══════════════════════════════════════════════════════════════════════════
# 4. DB helpers — sync, always through run_db()
# ═══════════════════════════════════════════════════════════════════════════

# 194 columns are named explicitly: this module requires 194 (deploy order 194
# → backend, 194 header).
_STORE_TXN_COLUMNS = (
    "payment_id, user_id, plan_id, amount_sar, currency, status, provider, paid_at, "
    "fulfilled_at, revoked_at, refunded_amount_sar, created_at, initiated_by, "
    "period_start, promo_batch_id, intro_offer_terms, raw_payload, livemode, "
    "store_transaction_id, store_original_transaction_id, store_product_id, "
    "store_offer_ref, store_period_type, store_currency, store_price_local"
)
_SUB_COLUMNS = (
    "user_id, plan_id, source, started_at, expires_at, renewal_cancelled_at, "
    "store_product_id, store_original_transaction_id, store_billing_issue_at"
)


def _rows(res: Any) -> list[dict]:
    data = getattr(res, "data", None)
    if isinstance(data, dict):
        return [data]
    return [r for r in (data or []) if isinstance(r, dict)]


def _fetch_sub(supabase: SupabaseClient, user_id: str) -> Optional[dict]:
    rows = _rows(
        supabase.table("user_subscriptions").select(_SUB_COLUMNS)
        .eq("user_id", user_id).limit(1).execute()
    )
    return rows[0] if rows else None


def _update_sub(supabase: SupabaseClient, user_id: str, patch: dict) -> None:
    """Never names ``plan_id``, so ``trg_user_subscriptions_assignment`` (BEFORE
    UPDATE OF plan_id) stays asleep (194 I6)."""
    assert "plan_id" not in patch
    supabase.table("user_subscriptions").update(
        {**patch, "updated_at": ps._now_iso()}
    ).eq("user_id", user_id).execute()


def _find_store_payment(supabase: SupabaseClient, provider: str, txn_id: str) -> Optional[dict]:
    rows = _rows(
        supabase.table("payment_transactions").select(_STORE_TXN_COLUMNS)
        .eq("provider", provider).eq("store_transaction_id", txn_id).limit(1).execute()
    )
    return rows[0] if rows else None


def _find_same_purchase(
    supabase: SupabaseClient, user_id: str, provider: str, product_id: str,
    purchased_at: Optional[datetime],
) -> Optional[dict]:
    """A non-renewing purchase already booked under a different id (see
    NON_SUBSCRIPTION_SAME_PURCHASE_WINDOW)."""
    if purchased_at is None:
        return None
    rows = _rows(
        supabase.table("payment_transactions").select(_STORE_TXN_COLUMNS)
        .eq("user_id", user_id).eq("provider", provider)
        .eq("store_product_id", product_id).order("paid_at", desc=True).limit(50).execute()
    )
    for row in rows:
        paid = ps._parse_ts(row.get("paid_at"))
        if paid is not None and abs(paid - purchased_at) <= NON_SUBSCRIPTION_SAME_PURCHASE_WINDOW:
            return row
    return None


def _insert_store_payment(supabase: SupabaseClient, payload: dict) -> dict:
    """INSERT … already ``paid`` (or ``refunded``); a lost race on
    ``uniq_payment_store_txn`` returns the winner's row ("already recorded")."""
    try:
        res = supabase.table("payment_transactions").insert(payload).execute()
        rows = _rows(res)
        if rows:
            return rows[0]
        raise RuntimeError("payment_transactions insert returned no row")
    except Exception as exc:  # noqa: BLE001
        if not ps._is_unique_violation(exc):
            raise
        existing = _find_store_payment(
            supabase, payload["provider"], payload["store_transaction_id"]
        )
        if existing is None:
            # Another unique index (uniq_payment_renewal_period, pre-scoping):
            # nothing to return — let the caller retry.
            raise
        return existing


def _update_payment(supabase: SupabaseClient, payment_id: str, patch: dict) -> Optional[dict]:
    """⚠ Never with ``status: 'paid'`` — the one store row that goes back to
    ``paid`` is a reversed refund, and it has its own helper below."""
    assert patch.get("status") != "paid"
    rows = _rows(
        supabase.table("payment_transactions")
        .update({**patch, "updated_at": ps._now_iso()})
        .eq("payment_id", payment_id).execute()
    )
    return rows[0] if rows else None


def _reverse_refund_row(supabase: SupabaseClient, payment_id: str) -> Optional[dict]:
    """REFUND_REVERSED (security review M4): the store gave the money back to
    us, so the row is ``paid`` again and un-granted, and the ordinary grant step
    re-grants it. Safe ONLY for a store row: 194 (A1) scoped the receipt trigger
    to ``provider = 'moyasar'``, so this UPDATE OF status takes no receipt
    number. Callers pass store rows only (``_reverse_refunds``)."""
    rows = _rows(
        supabase.table("payment_transactions")
        .update({"status": "paid", "refunded_amount_sar": None, "revoked_at": None,
                 "fulfilled_at": None, "updated_at": ps._now_iso()})
        .eq("payment_id", payment_id).eq("status", "refunded").execute()
    )
    return rows[0] if rows else None


# ── L2: one reconcile per user at a time (best effort) ──────────────────────

async def _acquire_reconcile_lock(redis: Any, user_id: str, wait_s: float) -> tuple[str, Optional[str]]:
    """``("acquired", token)`` / ``("busy", None)`` / ``("unavailable", None)``.
    The client is the shared ``shared.cache.redis`` singleton the app keeps on
    ``app.state.redis`` (None mid-outage). Unavailable → the caller proceeds
    unlocked: every reconcile step is idempotent, the lock only stops two
    passes interleaving."""
    if redis is None:
        logger.warning("store reconcile lock: Redis unavailable — proceeding unlocked (user=%s)", user_id)
        return "unavailable", None
    key = f"{RECONCILE_LOCK_PREFIX}{user_id}"
    token = uuid_module.uuid4().hex
    deadline = time.monotonic() + max(0.0, wait_s)
    try:
        while True:
            if await redis.set(key, token, nx=True, ex=RECONCILE_LOCK_TTL_S):
                return "acquired", token
            if time.monotonic() >= deadline:
                return "busy", None
            await asyncio.sleep(LOCK_POLL_S)
    except Exception as exc:  # noqa: BLE001
        logger.warning("store reconcile lock: Redis error — proceeding unlocked (user=%s): %s",
                       user_id, type(exc).__name__)
        return "unavailable", None


async def _release_reconcile_lock(redis: Any, user_id: str, token: Optional[str]) -> None:
    """Compare-and-delete: never releases a lock another pass took after ours
    expired."""
    if redis is None or not token:
        return
    try:
        await redis.eval(_UNLOCK_LUA, 1, f"{RECONCILE_LOCK_PREFIX}{user_id}", token)
    except Exception as exc:  # noqa: BLE001 — the TTL frees it anyway
        logger.warning("store reconcile lock: release failed (user=%s): %s", user_id, type(exc).__name__)


def _resolve_user(supabase: SupabaseClient, candidates: list[str]) -> tuple[Optional[str], Optional[str]]:
    """``(users.user_id, the RevenueCat id that matched)`` or ``(None, None)``.

    Security review M1: the RevenueCat App User ID is ``users.purchases_user_id``
    (194 A4) — opaque, server-issued, returned ONLY by ``/auth/me``. Candidates
    (spec §2.2 order: app_user_id, original_app_user_id, aliases) are matched
    against that column and nothing else. ``users.user_id`` is semi-public
    (unsubscribe links) and ``users.auth_id`` is in every JWT: matching either
    would let anyone who knows one ``logIn`` as that account in RevenueCat and
    buy under — or refund out of — someone else's subscription. Anonymous ids
    ($RCAnonymousID:…) are never UUIDs and never match."""
    ordered: list[str] = []
    for c in candidates:
        if c and _is_uuid(c) and c.lower() not in (o.lower() for o in ordered):
            ordered.append(c)
    if not ordered:
        return None, None
    rows = _rows(
        supabase.table("users").select("user_id, purchases_user_id")
        .in_("purchases_user_id", ordered).execute()
    )
    by_purchases_id = {str(r.get("purchases_user_id")).lower(): r for r in rows
                       if r.get("purchases_user_id") and r.get("user_id")}
    for c in ordered:
        if c.lower() in by_purchases_id:
            return str(by_purchases_id[c.lower()]["user_id"]), c
    return None, None


def _purchases_user_id(supabase: SupabaseClient, user_id: str) -> Optional[str]:
    """The caller's OWN RevenueCat App User ID (194 A4), or None."""
    rows = _rows(
        supabase.table("users").select("purchases_user_id").eq("user_id", user_id).limit(1).execute()
    )
    value = (rows[0] if rows else {}).get("purchases_user_id")
    return str(value) if value else None


def _offer_rows(supabase: SupabaseClient, *, store: str, product_id: Optional[str] = None,
                batch_id: Optional[str] = None) -> list[dict]:
    """``store_offer_batches`` rows (history included; windows are filtered by
    the caller with ``_live_at``)."""
    q = supabase.table("store_offer_batches").select(
        "id, store, product_id, offer_kind, offer_ref, batch_id, valid_from, valid_to"
    ).eq("store", store)
    if product_id:
        q = q.eq("product_id", product_id)
    if batch_id:
        q = q.eq("batch_id", batch_id)
    return _rows(q.execute())


def _batch_row(supabase: SupabaseClient, batch_id: str) -> Optional[dict]:
    rows = _rows(
        supabase.table("promo_batches")
        .select("batch_id, plan_id, price_tier, price_sar, months")
        .eq("batch_id", batch_id).limit(1).execute()
    )
    return rows[0] if rows else None


def _promo_quote(supabase: SupabaseClient, user_id: str, plan_id: str) -> Optional[dict]:
    """``promo_quote(user, plan)`` (192). FAIL CLOSED: an error is "no quote"
    (192's own comment on the function)."""
    try:
        res = supabase.rpc("promo_quote", {"p_user_id": user_id, "p_plan_id": plan_id}).execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("promo_quote unavailable for user=%s plan=%s — no quote: %s",
                       user_id, plan_id, exc)
        return None
    rows = _rows(res)
    if not rows or not rows[0].get("batch_id"):
        return None
    row = rows[0]
    months = ps._quote_months(row.get("months"))
    if months is None:
        return None
    return {"batch_id": str(row["batch_id"]), "price_tier": row.get("price_tier"),
            "months": months}


def _promo_tier_used(supabase: SupabaseClient, user_id: str, plan_id: str, tier: Any) -> Optional[bool]:
    """``promo_tier_used`` (192), or None when it cannot be read."""
    try:
        res = supabase.rpc("promo_tier_used", {
            "p_user_id": user_id, "p_plan_id": plan_id, "p_tier": int(tier),
        }).execute()
    except Exception as exc:  # noqa: BLE001
        logger.error("promo_tier_used failed for user=%s plan=%s tier=%s: %s",
                     user_id, plan_id, tier, exc)
        return None
    data = getattr(res, "data", None)
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict):
        data = next(iter(data.values()), None)
    return bool(data)


def _seat_rows(supabase: SupabaseClient, *, user_id: Optional[str] = None,
               payment_id: Optional[str] = None) -> list[dict]:
    q = supabase.table("early_adopter_seats").select(
        "seat_id, user_id, payment_id, batch_id, released_at"
    )
    if user_id:
        q = q.eq("user_id", user_id)
    if payment_id:
        q = q.eq("payment_id", payment_id)
    return _rows(q.execute())


def _live_seat_in_chain(supabase: SupabaseClient, user_id: str, provider: str,
                        product_id: Optional[str]) -> bool:
    """Is the user's live seat one this store chain claimed? A store refund
    releases only that seat — never a web seat the store sale did not take."""
    live = [s for s in _seat_rows(supabase, user_id=user_id) if not s.get("released_at")]
    payment_ids = [str(s["payment_id"]) for s in live if s.get("payment_id")]
    if not payment_ids:
        return False
    rows = _rows(
        supabase.table("payment_transactions").select("payment_id, provider, store_product_id")
        .in_("payment_id", payment_ids).execute()
    )
    return any(
        r.get("provider") == provider
        and canonical_product_id(r.get("store_product_id"), provider) == product_id
        for r in rows
    )


def _grant_store_plan(supabase: SupabaseClient, user_id: str, plan_id: str, source: str,
                      payment_id: str, expires_at: datetime) -> Optional[dict]:
    rows = _rows(supabase.rpc("grant_store_plan", {
        "p_user_id": user_id, "p_plan_id": plan_id, "p_source": source,
        "p_payment_id": payment_id, "p_expires_at": expires_at.isoformat(),
    }).execute())
    return rows[0] if rows else None


def _grant_basic(supabase: SupabaseClient, user_id: str, source: str, payment_id: str) -> Optional[dict]:
    """``grant_plan`` with the STORE source (spec §1.6: Basic keeps grant_plan)."""
    rows = _rows(supabase.rpc("grant_plan", {
        "p_user_id": user_id, "p_plan_id": BASIC_PLAN_ID, "p_source": source,
        "p_payment_id": payment_id,
    }).execute())
    return rows[0] if rows else None


# ── revenuecat_events (194 §4) ──────────────────────────────────────────────

def _event_received(supabase: SupabaseClient, facts: EventFacts) -> str:
    """INSERT … ON CONFLICT DO NOTHING. Returns ``"new"``, ``"retry"`` (a row
    exists with ``processed_at`` NULL — a previous attempt failed mid-way, so
    process it again) or ``"duplicate"`` (``processed_at`` set — skip)."""
    payload = {
        "event_id": facts.event_id,
        "event_type": facts.type,
        "app_user_id": facts.app_user_id,
        "store": facts.store,
        "environment": facts.environment,
        "product_id": facts.product_id,
    }
    inserted = _rows(
        supabase.table("revenuecat_events")
        .upsert(payload, on_conflict="event_id", ignore_duplicates=True).execute()
    )
    if inserted:
        return "new"
    rows = _rows(
        supabase.table("revenuecat_events").select("event_id, processed_at")
        .eq("event_id", facts.event_id).limit(1).execute()
    )
    if rows and rows[0].get("processed_at"):
        return "duplicate"
    return "retry"


def _event_finish(supabase: SupabaseClient, event_id: str, *, outcome: str,
                  user_id: Optional[str], payment_id: Optional[str], processed: bool) -> None:
    patch: dict[str, Any] = {"outcome": outcome[:200]}
    if user_id:
        patch["user_id"] = user_id
    if payment_id:
        patch["payment_id"] = payment_id
    if processed:
        patch["processed_at"] = ps._now_iso()
    try:
        supabase.table("revenuecat_events").update(patch).eq("event_id", event_id).execute()
    except Exception as exc:  # noqa: BLE001 — bookkeeping only
        logger.error("revenuecat_events update failed for event=%s: %s", event_id, exc)


# ═══════════════════════════════════════════════════════════════════════════
# 5. Money + batch mapping
# ═══════════════════════════════════════════════════════════════════════════


def _sar_amount(local: Optional[Decimal], currency: Optional[str],
                usd: Optional[Decimal]) -> Optional[Decimal]:
    """§1.1: the local price when it is SAR, else RevenueCat's USD price × 3.75,
    half-up to 2 dp. None = unknown."""
    if local is not None and (currency or "").upper() == "SAR":
        return ps.q2(abs(local))
    if usd is not None:
        return ps.q2(abs(usd) * SAR_PER_USD)
    if local is not None and (currency or "").upper() == "USD":
        return ps.q2(abs(local) * SAR_PER_USD)
    return None


def _list_price(plans: dict[str, dict], plan_id: str) -> Decimal:
    return ps.q2((plans.get(plan_id) or {}).get("price_sar") or "0")


def _map_batch(
    supabase: SupabaseClient,
    *,
    user_id: str,
    provider: str,
    product_id: str,
    plan_id: str,
    period_type: Optional[str],
    offer_ref: Optional[str],
    purchased_at: Optional[datetime],
    amount: Optional[Decimal],
    list_price: Decimal,
) -> Optional[dict]:
    """The seat batch a discounted store purchase sold (spec §2.2 step 2):
    first the ``store_offer_batches`` row live at ``purchased_at``, else the
    offer ref. Returns ``{batch_id, price_tier, price_sar, months, offer_kind,
    offer_ref}`` or None (regular price / not mappable)."""
    if plan_id not in SUBSCRIPTION_PLAN_IDS:
        return None
    store = _offer_store(provider, product_id)
    ref = _normalize_offer_ref(offer_ref)
    period = (period_type or "").upper()
    discounted = period in (PERIOD_INTRO, PERIOD_PROMOTIONAL) or bool(ref)
    if not discounted and store == PROVIDER_GOOGLE and amount is not None \
            and amount + Decimal("0.01") < list_price:
        # A Play developer offer may be reported NORMAL; a charge below list
        # is a discount whatever the label says.
        discounted = True
    if not discounted:
        return None
    if store == PROVIDER_APPLE:
        kind = OFFER_KIND_INTRO if period == PERIOD_INTRO else OFFER_KIND_PROMOTIONAL
    else:
        kind = OFFER_KIND_DEVELOPER
    at = purchased_at or _now()

    rows = [r for r in _offer_rows(supabase, store=store, product_id=product_id)
            if r.get("offer_kind") == kind]
    live = [r for r in rows if _live_at(r, at)]
    if kind == OFFER_KIND_INTRO:
        candidates = live
    elif ref:
        candidates = [r for r in live if r.get("offer_ref") == ref]
        if not candidates:
            # "else the offer ref": the same offer, any window, newest first
            candidates = sorted((r for r in rows if r.get("offer_ref") == ref),
                                key=lambda r: str(r.get("valid_from") or ""), reverse=True)[:1]
    else:
        candidates = live

    batch_id: Optional[str] = None
    if len(candidates) == 1:
        batch_id = str(candidates[0]["batch_id"])
    elif len(candidates) > 1:
        # Several live offers on one product and no id in the event: the quote
        # the backend showed this user is the one they bought (taken BEFORE the
        # grant, so the user is not yet on the plan it describes).
        quote = _promo_quote(supabase, user_id, plan_id)
        match = [c for c in candidates if quote and c.get("batch_id") == quote["batch_id"]]
        if match:
            batch_id = str(match[0]["batch_id"])
    if batch_id is None and ref and kind != OFFER_KIND_INTRO:
        # Naming convention (spec §1.3): Apple promo id = batch id, Google
        # offer id = batch id with hyphens.
        batch_id = ref.replace("-", "_")
    if batch_id is None:
        logger.warning("store offer unmapped: provider=%s product=%s kind=%s user=%s",
                       provider, product_id, kind, user_id)
        _tel("warning", "store.offer_unmapped", provider=provider, product_id=product_id,
             offer_kind=kind, user_id=user_id)
        return None
    batch = _batch_row(supabase, batch_id)
    if batch is None or batch.get("plan_id") != plan_id:
        logger.warning("store offer maps to unusable batch=%s (plan %s) for product=%s",
                       batch_id, plan_id, product_id)
        return None
    months = ps._quote_months(batch.get("months"))
    if months is None:
        return None
    return {"batch_id": str(batch["batch_id"]), "price_tier": batch.get("price_tier"),
            "price_sar": ps.q2(batch.get("price_sar") or "0"), "months": months,
            "offer_kind": kind,
            "offer_ref": "intro" if kind == OFFER_KIND_INTRO else (ref or batch_id)}


def _classify(*, event_type: Optional[str], kind: str, provider: str, product_id: str,
              plan_id: str, purchased_at: Optional[datetime], sub: Optional[dict]) -> str:
    """``initiated_by`` for a store row (spec §2.2 step 1: 'renewal' for RENEWAL,
    else 'user'). A RENEWAL only counts as one when the SAME store chain was
    running at the period start (RENEWAL_GAP_TOLERANCE): RevenueCat also calls
    a lapsed user's resubscribe a RENEWAL, and that is a purchase decision.
    REST-only rows (app-sync) use the same test."""
    if kind != "subscription" or event_type in (EV_INITIAL_PURCHASE, EV_PRODUCT_CHANGE,
                                                EV_NON_RENEWING_PURCHASE):
        return INITIATED_BY_USER
    if not sub or sub.get("source") != provider or sub.get("plan_id") != plan_id:
        return INITIATED_BY_USER
    if canonical_product_id(sub.get("store_product_id"), provider) not in (None, product_id):
        return INITIATED_BY_USER
    expires = ps._parse_ts(sub.get("expires_at"))
    at = purchased_at or _now()
    if expires is not None and expires + RENEWAL_GAP_TOLERANCE < at:
        return INITIATED_BY_USER
    return INITIATED_BY_RENEWAL


def _chain_matches(sub: Optional[dict], *, provider: str, plan_id: str,
                   product_id: Optional[str], original_txn: Optional[str]) -> bool:
    """Is the subscription row THIS store chain? source + plan + product +
    original transaction id (when both sides know it). 194: grant_plan never
    clears the store columns, so they can name an old chain."""
    if not sub or sub.get("source") != provider or sub.get("plan_id") != plan_id:
        return False
    sub_product = canonical_product_id(sub.get("store_product_id"), provider)
    if sub_product and product_id and sub_product != product_id:
        return False
    sub_chain = _str(sub.get("store_original_transaction_id"))
    if sub_chain and original_txn and sub_chain != original_txn:
        return False
    return True


# ═══════════════════════════════════════════════════════════════════════════
# 6. Reconcile
# ═══════════════════════════════════════════════════════════════════════════


@dataclass
class _Pass:
    """State of one reconcile pass."""

    user_id: str
    via: str
    hint: Optional[EventFacts]
    plans: dict[str, dict]
    sub: Optional[dict]
    actions: list[str] = field(default_factory=list)
    payment_id: Optional[str] = None

    def act(self, action: str) -> None:
        if action not in self.actions:
            self.actions.append(action)


def _raw_payload(p: _Pass, amount_source: str) -> dict:
    """What a store row says about where it came from. Ids only — never a
    receipt, a token or the event body."""
    payload: dict[str, Any] = {"source": "revenuecat", "via": p.via, "amount_source": amount_source}
    if p.hint is not None:
        payload["event_id"] = p.hint.event_id
        payload["event_type"] = p.hint.type
    return payload


def _batch_terms(batch: dict, amount: Decimal, amount_source: str) -> dict:
    """``intro_offer_terms`` for a store batch sale (spec §2.2 step 2). The
    claim RPC freezes the seat's price from ``offer_sar`` and gates on
    ``amount_sar <= offer_sar + 0.01`` — equal by construction here."""
    terms: dict[str, Any] = {"offer_sar": ps._money(amount), "offer_months": batch["months"],
                             "store": True}
    if amount_source != "event":
        terms["amount_source"] = amount_source
    return terms


async def _book_row(
    supabase: SupabaseClient,
    p: _Pass,
    *,
    provider: str,
    kind: str,
    product_id: str,
    plan_id: str,
    txn: str,
    original_txn: Optional[str],
    purchased_at: Optional[datetime],
    period_type: Optional[str],
    offer_ref: Optional[str],
    livemode: bool,
    amount: Optional[Decimal],
    amount_source: str,
    price_local: Optional[Decimal],
    currency: Optional[str],
    event_type: Optional[str],
    refunded: bool = False,
) -> dict:
    """Insert one store ledger row (idempotent), or correct an estimated one."""
    existing = await run_db(_find_store_payment, supabase, provider, txn)
    if existing is None and kind != "subscription":
        existing = await run_db(_find_same_purchase, supabase, p.user_id, provider,
                                product_id, purchased_at)
    list_price = _list_price(p.plans, plan_id)

    if existing is not None:
        if existing.get("user_id") not in (None, p.user_id):
            # A transaction id booked for another account (RevenueCat TRANSFER).
            logger.error("store txn already booked for another user: payment=%s user=%s",
                         existing.get("payment_id"), p.user_id)
            _tel("error", "store.txn_other_user", payment_id=existing.get("payment_id"),
                 user_id=p.user_id)
            return existing
        source_now = ((existing.get("raw_payload") or {}).get("amount_source")
                      if isinstance(existing.get("raw_payload"), dict) else None)
        if amount_source == "event" and amount is not None and source_now in ("rest_estimate", "rest_price"):
            # §2.5: "A later webhook for the same transaction corrects the amount."
            patch: dict[str, Any] = {
                "amount_sar": ps._money(amount),
                "raw_payload": _raw_payload(p, "event"),
            }
            if price_local is not None:
                patch["store_price_local"] = str(price_local)
            if currency:
                patch["store_currency"] = currency
            if original_txn:
                patch["store_original_transaction_id"] = original_txn
            if period_type:
                patch["store_period_type"] = period_type
            batch_id = existing.get("promo_batch_id")
            if batch_id is None and existing.get("initiated_by") == INITIATED_BY_USER:
                batch = await run_db(
                    _map_batch, supabase, user_id=p.user_id, provider=provider,
                    product_id=product_id, plan_id=plan_id, period_type=period_type,
                    offer_ref=offer_ref, purchased_at=purchased_at, amount=amount,
                    list_price=list_price,
                )
                if batch is not None:
                    patch["promo_batch_id"] = batch["batch_id"]
                    patch["store_offer_ref"] = batch["offer_ref"]
                    patch["intro_offer_terms"] = _batch_terms(batch, amount, "event")
                else:
                    patch["intro_offer_terms"] = None      # drop the estimate note
            elif batch_id is not None:
                terms = existing.get("intro_offer_terms") if isinstance(existing.get("intro_offer_terms"), dict) else {}
                patch["intro_offer_terms"] = {**terms, "offer_sar": ps._money(amount)}
                patch["intro_offer_terms"].pop("amount_source", None)
            updated = await run_db(_update_payment, supabase, existing["payment_id"], patch)
            p.act("amount_corrected")
            return {**existing, **(updated or patch)}
        return existing

    initiated_by = _classify(event_type=event_type, kind=kind, provider=provider,
                             product_id=product_id, plan_id=plan_id,
                             purchased_at=purchased_at, sub=p.sub)
    batch = None
    if initiated_by == INITIATED_BY_USER:
        batch = await run_db(
            _map_batch, supabase, user_id=p.user_id, provider=provider, product_id=product_id,
            plan_id=plan_id, period_type=period_type, offer_ref=offer_ref,
            purchased_at=purchased_at, amount=amount, list_price=list_price,
        )
    if amount is None:
        # §2.5 estimate: the store's local price when present (handled by the
        # caller), else the batch price when a discounted offer was sold, else
        # the plan's list price.
        amount = batch["price_sar"] if batch is not None else list_price
        amount_source = "rest_estimate"

    now = _now()
    paid_at = min(purchased_at, now) if purchased_at else now
    # L3: NO customer_name/email snapshot. 117 snapshots identity so a Moyasar
    # receipt survives the account; Apple / Google are merchant of record and
    # issue their own, so a store row keeps no PII beyond user_id.
    payload: dict[str, Any] = {
        "user_id": p.user_id,
        "plan_id": plan_id,
        "amount_sar": ps._money(amount),
        "currency": ps.CURRENCY,
        # INSERTed in its final state: never UPDATEd into 'paid' (114 trigger).
        "status": "refunded" if refunded else "paid",
        "provider": provider,
        "livemode": bool(livemode),
        "paid_at": _iso(paid_at),
        "initiated_by": initiated_by,
        "store_transaction_id": txn,
        "store_original_transaction_id": original_txn,
        "store_product_id": product_id,
        "store_offer_ref": batch["offer_ref"] if batch else (offer_ref if offer_ref else None),
        "store_period_type": period_type,
        "store_currency": currency,
        "store_price_local": str(price_local) if price_local is not None else None,
        "raw_payload": _raw_payload(p, amount_source),
    }
    if initiated_by == INITIATED_BY_RENEWAL:
        # 132's biconditional: renewal ⇔ period_start NOT NULL.
        payload["period_start"] = _iso(purchased_at or now)
    if batch is not None:
        payload["promo_batch_id"] = batch["batch_id"]
        payload["intro_offer_terms"] = _batch_terms(batch, amount, amount_source)
    elif amount_source != "event":
        payload["intro_offer_terms"] = {"amount_source": amount_source}
    if refunded:
        payload["refunded_amount_sar"] = ps._money(amount)
    row = await run_db(_insert_store_payment, supabase, payload)
    p.act("recorded")
    _tel("info", "store.payment_recorded", payment_id=row.get("payment_id"), user_id=p.user_id,
         provider=provider, product_id=product_id, plan_id=plan_id,
         initiated_by=initiated_by, livemode=bool(livemode),
         batch_id=(batch or {}).get("batch_id"), amount_source=amount_source)
    return row


async def _book_from_event(supabase: SupabaseClient, p: _Pass, hint: EventFacts,
                           entry: Optional[StoreEntry]) -> Optional[dict]:
    product_id = hint.purchase_product
    plan_id = plan_for_product(product_id)
    provider = hint.provider
    if not product_id or not plan_id or not provider or not hint.transaction_id:
        return None
    amount = _sar_amount(hint.price_local, hint.currency, hint.price_usd)
    kind = "non_subscription" if plan_id == BASIC_PLAN_ID else "subscription"
    return await _book_row(
        supabase, p, provider=provider, kind=kind, product_id=product_id, plan_id=plan_id,
        txn=hint.transaction_id, original_txn=hint.original_transaction_id,
        purchased_at=hint.purchased_at, period_type=hint.period_type,
        offer_ref=hint.offer_ref,
        livemode=hint.livemode and (entry.livemode if entry is not None else True),
        amount=amount, amount_source="event" if amount is not None else "event_estimate",
        price_local=hint.price_local, currency=hint.currency, event_type=hint.type,
    )


async def _book_from_rest(supabase: SupabaseClient, p: _Pass, entry: StoreEntry) -> Optional[dict]:
    if not entry.store_transaction_id:
        return None
    amount = _sar_amount(entry.price_local, entry.currency, None)
    original_txn = None
    if entry.is_subscription and _chain_matches(p.sub, provider=entry.provider, plan_id=entry.plan_id,
                                                product_id=entry.product_id, original_txn=None):
        # REST v1 carries no original transaction id: a renewal of the running
        # chain inherits it; anything else stays NULL until a webhook says.
        original_txn = _str((p.sub or {}).get("store_original_transaction_id"))
    return await _book_row(
        supabase, p, provider=entry.provider, kind=entry.kind, product_id=entry.product_id,
        plan_id=entry.plan_id, txn=entry.store_transaction_id, original_txn=original_txn,
        purchased_at=entry.purchased_at, period_type=entry.period_type, offer_ref=None,
        livemode=entry.livemode, amount=amount,
        amount_source="rest_price" if amount is not None else "rest_estimate",
        price_local=entry.price_local, currency=entry.currency, event_type=None,
        refunded=entry.refunded_at is not None,
    )


async def _apply_refund(supabase: SupabaseClient, p: _Pass, row: dict, entry: Optional[StoreEntry],
                        original_txn: Optional[str]) -> None:
    """Spec §2.2 CANCELLATION (refund): row → refunded + refunded_amount_sar,
    end the plan if it was this payment's term, release the seat 'refund'.
    ``revoked_at`` marks the plan/seat half done, so a retry finishes it once."""
    payment_id = row["payment_id"]
    if row.get("status") != "refunded":
        await run_db(_update_payment, supabase, payment_id, {
            "status": "refunded",               # never 'paid' (114)
            "refunded_amount_sar": ps._money(row.get("amount_sar")),
        })
        row["status"] = "refunded"
        p.act("refunded")
    if row.get("revoked_at"):
        return
    sub = await run_db(_fetch_sub, supabase, p.user_id)
    ended = False
    chain = original_txn or _str(row.get("store_original_transaction_id"))
    if _chain_matches(sub, provider=row["provider"], plan_id=row.get("plan_id"),
                      product_id=row.get("store_product_id"), original_txn=chain) and _running(sub):
        # The store took the money back for the term this payment bought, so
        # access ends now. The prior plan is NOT restored: a web plan it
        # replaced was refunded by B5, and a store row's source must not keep
        # describing a plan the store no longer bills (managed_by).
        await run_db(_update_sub, supabase, p.user_id, {"expires_at": ps._now_iso()})
        p.sub = await run_db(_fetch_sub, supabase, p.user_id)
        ended = True
    # Web parity: a refund releases the seat (pricing v2 §1.4-7) — here only
    # the seat this store chain holds. 192's release also gives back an
    # 'upgraded' seat this purchase superseded (the row is 'refunded' first).
    if await run_db(_live_seat_in_chain, supabase, p.user_id, row["provider"],
                    canonical_product_id(row.get("store_product_id"), row["provider"])):
        await run_db(subscription_service.release_early_adopter_seat, supabase, p.user_id,
                     reason=subscription_service.RELEASE_REASON_REFUND, plan_id=row.get("plan_id"))
        p.act("seat_released")
    await run_db(_update_payment, supabase, payment_id, {"revoked_at": ps._now_iso()})
    row["revoked_at"] = ps._now_iso()
    _tel("info", "store.refund", payment_id=payment_id, user_id=p.user_id,
         provider=row.get("provider"), plan_ended=ended)
    await run_db(write_audit_log, supabase, user_id=p.user_id, action="update",
                 resource_type="payment_transaction", resource_id=payment_id,
                 metadata={"event": "store_refunded", "provider": row.get("provider"),
                           "plan_id": row.get("plan_id"), "plan_ended": ended})


async def _sync_expiry(supabase: SupabaseClient, p: _Pass, entry: StoreEntry,
                       original_txn: Optional[str]) -> None:
    """EXPIRATION (inactive product): ``expires_at = least(expires_at, store
    expiry)``. Active product: the store's expiry IS the term (an extension or
    a grace period moves it without a new transaction)."""
    if entry.expires_at is None:
        return
    sub = p.sub
    if not _chain_matches(sub, provider=entry.provider, plan_id=entry.plan_id,
                          product_id=entry.product_id, original_txn=original_txn):
        return
    current = ps._parse_ts((sub or {}).get("expires_at"))
    now = _now()
    target = entry.expires_at
    if entry.active(now):
        if current is not None and abs((current - target).total_seconds()) < 1:
            return
        action = "expiry_synced"
    else:
        if current is not None and current <= target:
            return
        action = "expired"
    await run_db(_update_sub, supabase, p.user_id, {"expires_at": target.isoformat()})
    p.sub = {**(sub or {}), "expires_at": target.isoformat()}
    p.act(action)


async def _crossover_record(supabase: SupabaseClient, p: _Pass, row: dict,
                            sub_now: dict) -> Optional[dict]:
    """B5 (spec §2.2 step 7): the unused value of the running WEB plan this
    store sale replaces, recorded as ``pending`` BEFORE the grant (afterwards
    the replaced term is gone). One row per store sale (UNIQUE)."""
    plans = dict(p.plans)
    old_plan = sub_now.get("plan_id")
    if old_plan and old_plan not in plans:
        plans.update(await run_db(ps._fetch_plans, supabase, [old_plan]))
    allocations = await run_db(_crossover_allocations, supabase, p.user_id, sub_now, plans, _now())
    amount = ps.q2(sum((a for _pid, a in allocations), Decimal("0")))
    payload = {
        "user_id": p.user_id,
        "store_payment_id": row["payment_id"],
        # the newest funding payment; the full split rides in `reason`
        "web_payment_id": allocations[0][0] if allocations else None,
        "amount_sar": ps._money(amount),
        "status": "pending",
        "reason": _encode_split(allocations),
    }
    record = await run_db(_insert_crossover, supabase, payload)
    if record.get("status") == "pending":
        # M5: a pending crossover is money owed to a customer — an operator
        # must see it (auto-refund off is the default).
        logger.warning("store.crossover_refund pending: user=%s store_payment=%s amount=%s payments=%d",
                       p.user_id, row["payment_id"], ps._money(amount), len(allocations))
        _tel("warning", "store.crossover_refund", user_id=p.user_id,
             store_payment_id=row["payment_id"], web_payment_id=payload["web_payment_id"],
             amount_sar=ps._money(amount), payments=len(allocations), status="pending")
    p.act("crossover_recorded")
    return record


def _crossover_allocations(supabase: SupabaseClient, user_id: str, sub: dict,
                           plans: dict[str, dict], at: datetime) -> list[tuple[str, Decimal]]:
    """``[(web payment_id, unused SAR), …]``, newest payment first (M5).

    The remaining web window is ``[at, expires_at)``. Same-plan web purchases
    stack ``duration_days`` each onto the term (grant_plan), so walking the
    term's unrevoked Moyasar payments newest-first, each funded the
    ``duration_days`` just before the previous one's start. A payment's unused
    value = its CASH (``amount_sar`` minus anything already refunded) × the
    share of its window still ahead. Each is capped at its own cash, so the
    total never exceeds what was paid. Payments older than the term
    (``paid_at`` before ``started_at``) funded an earlier term and are ignored;
    a window no payment funded (a code / manual grant) is owed nothing."""
    plan_id = sub.get("plan_id")
    expires = ps._parse_ts(sub.get("expires_at"))
    duration = (plans.get(plan_id) or {}).get("duration_days")
    if not plan_id or expires is None or expires <= at or not duration:
        return []
    period = timedelta(days=int(duration))
    started = ps._parse_ts(sub.get("started_at"))
    rows = _rows(
        supabase.table("payment_transactions")
        .select("payment_id, amount_sar, refunded_amount_sar, status, paid_at, fulfilled_at, revoked_at")
        .eq("user_id", user_id).eq("plan_id", plan_id).eq("provider", ps.PROVIDER)
        .eq("status", "paid").order("paid_at", desc=True).limit(CROSSOVER_LOOKBACK).execute()
    )
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    funding = sorted(
        (r for r in rows
         if r.get("fulfilled_at") and not r.get("revoked_at") and r.get("amount_sar") is not None
         and (started is None or (ps._parse_ts(r.get("paid_at")) or epoch) >= started - timedelta(days=1))),
        key=lambda r: ps._parse_ts(r.get("paid_at")) or epoch, reverse=True,
    )
    out: list[tuple[str, Decimal]] = []
    window_end = expires
    for r in funding:
        if window_end <= at:
            break
        window_start = window_end - period
        unused_s = (window_end - max(window_start, at)).total_seconds()
        cash = max(Decimal("0"), ps._dec(r.get("amount_sar")) - ps._dec(r.get("refunded_amount_sar")))
        value = min(cash, ps.q2(cash * Decimal(str(unused_s)) / Decimal(str(period.total_seconds()))))
        if value > 0:
            out.append((str(r["payment_id"]), value))
        window_end = window_start
    return out


def _encode_split(allocations: list[tuple[str, Decimal]]) -> Optional[str]:
    if not allocations:
        return None
    return CROSSOVER_SPLIT_PREFIX + ",".join(f"{pid}={ps._money(a)}" for pid, a in allocations)


def _decode_split(record: dict) -> list[tuple[str, Decimal]]:
    """The split stored by ``_crossover_record``; falls back to the whole
    amount against ``web_payment_id``."""
    note = str(record.get("reason") or "")
    out: list[tuple[str, Decimal]] = []
    if note.startswith(CROSSOVER_SPLIT_PREFIX):
        for part in note[len(CROSSOVER_SPLIT_PREFIX):].split(","):
            pid, _sep, amount = part.partition("=")
            if _is_uuid(pid) and _decimal(amount) is not None:
                out.append((pid, ps.q2(_decimal(amount))))
    if not out and record.get("web_payment_id"):
        out.append((str(record["web_payment_id"]), ps.q2(record.get("amount_sar") or "0")))
    return out


def _insert_crossover(supabase: SupabaseClient, payload: dict) -> dict:
    try:
        rows = _rows(supabase.table("store_crossover_refunds").insert(payload).execute())
        if rows:
            return rows[0]
    except Exception as exc:  # noqa: BLE001
        if not ps._is_unique_violation(exc):
            raise
    rows = _rows(
        supabase.table("store_crossover_refunds").select("*")
        .eq("store_payment_id", payload["store_payment_id"]).limit(1).execute()
    )
    if not rows:
        raise RuntimeError("store_crossover_refunds row missing after insert")
    return rows[0]


def _claim_crossover(supabase: SupabaseClient, record_id: str) -> bool:
    """Exactly one process may decide a pending crossover (conditional UPDATE on
    ``decided_at IS NULL`` — a double Moyasar refund is worse than none)."""
    rows = _rows(
        supabase.table("store_crossover_refunds")
        .update({"decided_at": ps._now_iso()})
        .eq("id", record_id).eq("status", "pending").is_("decided_at", "null").execute()
    )
    return bool(rows)


def _decide_crossover(supabase: SupabaseClient, record_id: str, patch: dict) -> None:
    supabase.table("store_crossover_refunds").update(patch).eq("id", record_id).execute()


async def _crossover_refund(supabase: SupabaseClient, p: _Pass, record: dict) -> None:
    """Only with STORE_CROSSOVER_AUTO_REFUND: Moyasar ``refund_at_provider`` →
    refunded / failed / skipped. Never retried (Moyasar refunds are not)."""
    if not getattr(get_settings(), "STORE_CROSSOVER_AUTO_REFUND", False):
        return
    if record.get("status") != "pending" or record.get("decided_at"):
        return
    record_id = str(record["id"])
    if not await run_db(_claim_crossover, supabase, record_id):
        return
    amount = ps.q2(record.get("amount_sar") or "0")
    split = _decode_split(record)
    refunded_refs: list[str] = []
    failures = 0
    skipped = 0
    for web_payment_id, part in split:
        if part * 100 < ps.MIN_HALALAS:
            skipped += 1                       # Moyasar cannot refund under 1.00
            continue
        web = await run_db(ps._get_transaction, supabase, web_payment_id)
        if not web or web.get("provider") != ps.PROVIDER or not web.get("provider_ref"):
            skipped += 1
            continue
        try:
            await ps.refund_at_provider(str(web["provider_ref"]), ps.to_halalas(part))
            refunded_refs.append(str(web["provider_ref"]))
        except ps.MoyasarError as exc:
            failures += 1
            logger.error("crossover refund failed: record=%s web_payment=%s (%s)",
                         record_id, web_payment_id, type(exc).__name__)
    note = _encode_split(split)               # keep the split for the audit trail
    if failures:
        status = "failed"
        reason = f"failed {failures}/{len(split)}; refunded {len(refunded_refs)} | {note}"
    elif refunded_refs:
        status = "refunded"
        reason = f"skipped {skipped}/{len(split)} | {note}" if skipped else note
    else:
        status = "skipped"
        reason = "below_minimum" if amount * 100 < ps.MIN_HALALAS else "no_web_payment"
    reason = reason[:1000] if reason else None
    await run_db(_decide_crossover, supabase, record_id,
                 {"status": status, "reason": reason,
                  "provider_ref": ",".join(refunded_refs)[:500] or None,
                  "decided_at": ps._now_iso()})
    p.act(f"crossover_{status}")
    _tel("error" if status == "failed" else "info", "store.crossover_refund",
         user_id=p.user_id, store_payment_id=record.get("store_payment_id"),
         web_payment_id=record.get("web_payment_id"), amount_sar=ps._money(amount),
         status=status, reason=reason)


async def _claim_seat(supabase: SupabaseClient, p: _Pass, row: dict) -> None:
    """Seat (spec §2.2 step 5) behind the ineligible-offer guard (step 6)."""
    batch_id = row.get("promo_batch_id")
    if not (row.get("livemode") and batch_id and row.get("status") == "paid"
            and row.get("initiated_by") == INITIATED_BY_USER
            and row.get("plan_id") in SUBSCRIPTION_PLAN_IDS):
        return
    payment_id = row["payment_id"]
    own = await run_db(_seat_rows, supabase, payment_id=payment_id)
    if not own:
        terms = row.get("intro_offer_terms") if isinstance(row.get("intro_offer_terms"), dict) else {}
        if terms.get("offer_ineligible"):
            return
        live = [s for s in await run_db(_seat_rows, supabase, user_id=p.user_id)
                if not s.get("released_at")]
        same_batch = any(s.get("batch_id") == batch_id for s in live)
        if not same_batch:
            batch = await run_db(_batch_row, supabase, str(batch_id))
            used = await run_db(_promo_tier_used, supabase, p.user_id, row["plan_id"],
                                (batch or {}).get("price_tier") or 0) if batch else None
            if used is None:
                _tel("error", "store.offer_check_failed", payment_id=payment_id, user_id=p.user_id)
                return
            if used:
                # The store sold an offer this user's tier history does not
                # allow: Apple's own intro rules (the accepted leak, spec §2.4)
                # — or a tampered client buying a promotional / developer offer
                # the backend never quoted (security review M3: eligibility is
                # client-side until a server-side hold exists). They paid: the
                # plan stands, the seat does not. ERROR, ids only, so an alert
                # can key on it.
                logger.error("store.offer_ineligible: payment=%s user=%s batch=%s provider=%s",
                             payment_id, p.user_id, batch_id, row.get("provider"))
                _tel("error", "store.offer_ineligible", payment_id=payment_id,
                     user_id=p.user_id, batch_id=str(batch_id), provider=row.get("provider"))
                await run_db(_update_payment, supabase, payment_id,
                             {"intro_offer_terms": {**terms, "offer_ineligible": True}})
                p.act("offer_ineligible")
                return
    claim = await run_db(subscription_service.claim_early_adopter_seat, supabase, p.user_id,
                         payment_id, plan_id=row.get("plan_id"))
    if (claim or {}).get("action") == subscription_service.CLAIM_ACTION_CLAIMED:
        p.act("seat_claimed")
        await run_db(ps._alert_if_batch_near_full, supabase, str(batch_id))


async def _grant_row(supabase: SupabaseClient, p: _Pass, row: dict,
                     entry: Optional[StoreEntry]) -> None:
    """Grant one paid store row (spec §2.2 steps 3–7)."""
    if row.get("status") != "paid" or row.get("user_id") != p.user_id:
        return
    plan_id = row.get("plan_id")
    provider = row["provider"]
    if row.get("fulfilled_at"):
        await _claim_seat(supabase, p, row)   # idempotent; finishes a crashed pass
        return
    if not row.get("livemode") and not nonlive_allowed(p.user_id):
        # M2, second wall: no real money moved and this account is not on the
        # non-live allowlist (the entries are filtered before this already).
        p.act(OUTCOME_SANDBOX_IGNORED)
        return

    sub_now = await run_db(_fetch_sub, supabase, p.user_id)
    if (not row.get("livemode") and _running(sub_now)
            and (sub_now or {}).get("source") == subscription_service.PAID_SOURCE):
        # M2: a sale that moved no real money never replaces a plan someone
        # PAID for on the web (there would be no crossover refund either).
        logger.warning("store.sandbox_would_replace_web_plan: payment=%s user=%s",
                       row["payment_id"], p.user_id)
        _tel("warning", "store.sandbox_would_replace_web_plan", payment_id=row["payment_id"],
             user_id=p.user_id)
        p.act(OUTCOME_SANDBOX_WOULD_REPLACE_WEB)
        return
    current_rank = ps._plan_rank((sub_now or {}).get("plan_id"))
    new_rank = ps._plan_rank(plan_id)
    if (_running(sub_now) and current_rank is not None and new_rank is not None
            and current_rank > new_rank
            and not _chain_matches(sub_now, provider=provider, plan_id=plan_id,
                                   product_id=row.get("store_product_id"), original_txn=None)):
        # Never downgrade a running higher plan (a late Pro renewal after a
        # switch to Max, or a store purchase below a running web plan). The
        # row stays unfulfilled; a later pass grants it once that plan ends.
        logger.warning("store grant deferred (lower than running %s): payment=%s plan=%s",
                       (sub_now or {}).get("plan_id"), row["payment_id"], plan_id)
        _tel("warning", "store.grant_deferred", payment_id=row["payment_id"], user_id=p.user_id,
             plan_id=plan_id, running_plan=(sub_now or {}).get("plan_id"))
        p.act("lower_than_running")
        return

    crossover = None
    if (row.get("initiated_by") == INITIATED_BY_USER and plan_id in SUBSCRIPTION_PLAN_IDS
            and row.get("livemode") and sub_now and sub_now.get("source") == subscription_service.PAID_SOURCE
            and _running(sub_now)):
        crossover = await _crossover_record(supabase, p, row, sub_now)

    payment_id = row["payment_id"]
    # Web order (_mark_paid_and_grant): snapshot → grant → usage reset.
    await run_db(ps._stamp_prior_snapshot, supabase, payment_id)
    if plan_id == BASIC_PLAN_ID:
        granted = await run_db(_grant_basic, supabase, p.user_id, provider, payment_id)
        # grant_plan neither sets nor clears the store columns (194): name the
        # chain the running Basic now belongs to, so refunds / events match it.
        # The renewal opt-out is cleared HERE, not by clear_renewal_cancellation:
        # that helper leaves store-billed rows alone, and after grant_plan this
        # row's source is already the store (integration check note 3). Basic
        # never renews, so an old web cancellation flag means nothing on it.
        try:
            await run_db(_update_sub, supabase, p.user_id, {
                "store_product_id": row.get("store_product_id"),
                "store_original_transaction_id": row.get("store_original_transaction_id"),
                "store_billing_issue_at": None,
                "renewal_cancelled_at": None,
            })
        except Exception as exc:  # noqa: BLE001 — the plan IS granted
            logger.error("store basic: chain columns not stamped for user=%s: %s", p.user_id, exc)
    else:
        expires = entry.expires_at if entry is not None else None
        if expires is None or expires <= _now():
            return                             # never grant an expired term (store_expiry_invalid)
        granted = await run_db(_grant_store_plan, supabase, p.user_id, plan_id, provider,
                               payment_id, expires)
    await run_db(ps._stamp_usage_reset, supabase, payment_id)
    row["fulfilled_at"] = ps._now_iso()
    p.sub = await run_db(_fetch_sub, supabase, p.user_id)
    p.act("renewed" if row.get("initiated_by") == INITIATED_BY_RENEWAL else "granted")

    await _claim_seat(supabase, p, row)
    if crossover is not None:
        await _crossover_refund(supabase, p, crossover)

    await run_db(write_audit_log, supabase, user_id=p.user_id, action="update",
                 resource_type="payment_transaction", resource_id=payment_id,
                 metadata={"event": "store_paid", "provider": provider, "plan_id": plan_id,
                           "initiated_by": row.get("initiated_by"),
                           "livemode": bool(row.get("livemode")),
                           "promo_batch_id": row.get("promo_batch_id"),
                           "expires_at": (granted or {}).get("expires_at")})
    _tel("info", "store.granted", payment_id=payment_id, user_id=p.user_id, provider=provider,
         plan_id=plan_id, initiated_by=row.get("initiated_by"))


async def _sync_flags(supabase: SupabaseClient, p: _Pass, entry: StoreEntry,
                      original_txn: Optional[str]) -> None:
    """Auto-renew + billing-issue state of the running chain (spec §2.2
    CANCELLATION / UNCANCELLATION / BILLING_ISSUE), from REST."""
    now = _now()
    sub = p.sub
    if not entry.is_subscription or not entry.active(now) or not _running(sub):
        return
    if not _chain_matches(sub, provider=entry.provider, plan_id=entry.plan_id,
                          product_id=entry.product_id, original_txn=original_txn):
        return
    hint = p.hint
    billing_error_cancel = bool(hint and hint.type == EV_CANCELLATION
                                and (hint.cancel_reason or "") == CANCEL_REASON_BILLING)
    opted_out = (entry.unsubscribed_at is not None and entry.billing_issue_at is None
                 and not billing_error_cancel)
    if opted_out and not (sub or {}).get("renewal_cancelled_at"):
        when = (hint.event_at if hint and hint.type == EV_CANCELLATION and hint.event_at
                else entry.unsubscribed_at)
        await run_db(_update_sub, supabase, p.user_id, {"renewal_cancelled_at": _iso(when)})
        # Web cancel parity (pricing v2 §1.4-6): the seat goes, the tier is used.
        await run_db(subscription_service.release_early_adopter_seat, supabase, p.user_id,
                     reason=subscription_service.RELEASE_REASON_CANCELLED, plan_id=entry.plan_id)
        p.sub = {**(sub or {}), "renewal_cancelled_at": _iso(when)}
        p.act("renewal_cancelled")
        _tel("info", "store.renewal_cancelled", user_id=p.user_id, provider=entry.provider)
    elif entry.unsubscribed_at is None and (sub or {}).get("renewal_cancelled_at"):
        await run_db(_update_sub, supabase, p.user_id, {"renewal_cancelled_at": None})
        # Web reactivate parity: the undo restores the seat.
        await run_db(subscription_service.restore_early_adopter_seat, supabase, p.user_id,
                     plan_id=entry.plan_id)
        p.sub = {**(sub or {}), "renewal_cancelled_at": None}
        p.act("renewal_restored")
        _tel("info", "store.renewal_restored", user_id=p.user_id, provider=entry.provider)

    has_issue = bool((p.sub or {}).get("store_billing_issue_at"))
    if entry.billing_issue_at is not None and not has_issue:
        await run_db(_update_sub, supabase, p.user_id, {"store_billing_issue_at": ps._now_iso()})
        p.sub = {**(p.sub or {}), "store_billing_issue_at": ps._now_iso()}
        p.act("billing_issue")
        _tel("info", "store.billing_issue", user_id=p.user_id, provider=entry.provider)
    elif entry.billing_issue_at is None and has_issue:
        await run_db(_update_sub, supabase, p.user_id, {"store_billing_issue_at": None})
        p.sub = {**(p.sub or {}), "store_billing_issue_at": None}
        p.act("billing_issue_cleared")


def _basic_window_open(entry: StoreEntry, plans: dict[str, dict], now: datetime) -> bool:
    days = (plans.get(BASIC_PLAN_ID) or {}).get("duration_days") or 7
    return entry.purchased_at is not None and entry.purchased_at + timedelta(days=int(days)) > now


async def reconcile(
    supabase: SupabaseClient,
    *,
    user_id: str,
    subscriber: Any,
    hint: Optional[EventFacts] = None,
    via: str,
) -> dict:
    """THE store reconcile (module docstring). ``subscriber`` is the REST v1
    body. Returns ``{"actions": [...], "payment_id": …}``."""
    now = _now()
    parsed = parse_subscriber(subscriber)
    # M2: sandbox + Test Store sales count only for the non-live allowlist.
    entries = [e for e in parsed if e.livemode or nonlive_allowed(user_id)]
    plans = await run_db(ps._fetch_plans, supabase, ["basic", "pro", "max"])
    p = _Pass(user_id=user_id, via=via, hint=hint, plans=plans,
              sub=await run_db(_fetch_sub, supabase, user_id))
    if len(entries) < len(parsed):
        p.act(OUTCOME_SANDBOX_IGNORED)

    # rows touched this pass, per (provider, product): (entry, [rows])
    work: dict[tuple[str, str], tuple[Optional[StoreEntry], list[dict]]] = {}

    def _slot(entry: Optional[StoreEntry], provider: str, product: str):
        key = (provider, product)
        if key not in work:
            work[key] = (entry, [])
        elif work[key][0] is None and entry is not None:
            work[key] = (entry, work[key][1])
        return work[key][1]

    def _add(rows: list[dict], row: Optional[dict]) -> None:
        if row and row.get("payment_id") not in {r.get("payment_id") for r in rows}:
            rows.append(row)

    # ── 1. ledger ────────────────────────────────────────────────────────
    hint_entry: Optional[StoreEntry] = None
    if hint is not None and hint.type in PURCHASE_EVENTS and hint.provider:
        product = hint.purchase_product
        if product:
            slot_product = product
            hint_entry = _matching_entry(entries, provider=hint.provider, product_id=product,
                                         txn=hint.transaction_id, purchased_at=hint.purchased_at)
            if plan_for_product(product) == BASIC_PLAN_ID:
                if hint_entry is None:
                    raise StoreRetryable("rest_missing_purchase")
                slot_product = f"{product}#{hint_entry.store_transaction_id}"
            else:
                if hint_entry is None:
                    if hint.type == EV_PRODUCT_CHANGE:
                        hint_entry = None      # a deferred change: nothing bought yet
                    else:
                        # REST does not know a purchase the event announces:
                        # RevenueCat is behind itself. Redeliver.
                        raise StoreRetryable("rest_missing_product")
            if hint.type != EV_PRODUCT_CHANGE or (
                    hint_entry is not None and hint_entry.store_transaction_id == hint.transaction_id):
                row = await _book_from_event(supabase, p, hint, hint_entry)
                if row is not None:
                    _add(_slot(hint_entry, hint.provider, slot_product), row)
                    p.payment_id = row.get("payment_id")

    for entry in entries:
        row = await _book_from_rest(supabase, p, entry)
        rows = _slot(entry, entry.provider, entry.product_id if entry.is_subscription
                     else f"{entry.product_id}#{entry.store_transaction_id}")
        _add(rows, row)

    def _otid_for(entry: StoreEntry, rows: list[dict]) -> Optional[str]:
        if hint is not None and hint.original_transaction_id and hint.provider == entry.provider and \
                canonical_product_id(hint.product_id, hint.provider) == entry.product_id:
            return hint.original_transaction_id
        latest = next((r for r in rows if r.get("store_transaction_id") == entry.store_transaction_id), None)
        return _str((latest or {}).get("store_original_transaction_id"))

    def _entry_rows(entry: StoreEntry, rows: list[dict]) -> list[dict]:
        """The ledger rows of THIS entry's transaction, ours only. A
        non-subscription slot is one purchase, whatever id each row carries."""
        own = [r for r in rows if r.get("user_id") == user_id]
        if not entry.is_subscription:
            return own
        return [r for r in own if r.get("store_transaction_id") == entry.store_transaction_id]

    # ── 2. refunds — ONLY what REST confirms (security review M4) ───────
    # A webhook's refund signal alone never moves money state: _process_event
    # answers `refund_unconfirmed` before reconciling when REST disagrees.
    for (_provider, _product), (entry, rows) in work.items():
        if entry is None:
            continue
        if entry.refunded_at is not None:
            for row in _entry_rows(entry, rows):
                await _apply_refund(supabase, p, row, entry, _otid_for(entry, rows))
        else:
            # REFUND_REVERSED (or any pass after one): REST no longer shows the
            # refund, so the money is ours again — back to paid, re-granted below.
            for row in _entry_rows(entry, rows):
                if row.get("status") == "refunded" and row.get("provider") in STORE_PROVIDERS:
                    reversed_row = await run_db(_reverse_refund_row, supabase, row["payment_id"])
                    if reversed_row is not None:
                        row.update({"status": "paid", "refunded_amount_sar": None,
                                    "revoked_at": None, "fulfilled_at": None})
                        p.act("refund_reversed")
                        logger.warning("store.refund_reversed: payment=%s user=%s",
                                       row["payment_id"], user_id)
                        _tel("warning", "store.refund_reversed", payment_id=row["payment_id"],
                             user_id=user_id, provider=row.get("provider"))

    # ── 3. expiry of inactive subscription products ─────────────────────
    for (_provider, _product), (entry, rows) in work.items():
        if entry is not None and entry.is_subscription and not entry.active(now):
            await _sync_expiry(supabase, p, entry, _otid_for(entry, rows))

    # ── 4. grants: active subscriptions (lowest rank first), then Basic ──
    active = [(e, rows) for (e, rows) in work.values()
              if e is not None and e.is_subscription and e.active(now)]
    active.sort(key=lambda item: (ps._plan_rank(item[0].plan_id) or 0,
                                  item[0].expires_at or now))
    for entry, rows in active:
        for row in sorted(rows, key=lambda r: str(r.get("paid_at") or "")):
            await _grant_row(supabase, p, row, entry)
        await _sync_expiry(supabase, p, entry, _otid_for(entry, rows))
    for entry, rows in [(e, r) for (e, r) in work.values()
                        if e is not None and not e.is_subscription]:
        if entry.refunded_at is not None or not _basic_window_open(entry, plans, now):
            continue
        for row in rows:
            await _grant_row(supabase, p, row, entry)

    # ── 5. auto-renew + billing-issue flags ─────────────────────────────
    for entry, rows in active:
        await _sync_flags(supabase, p, entry, _otid_for(entry, rows))

    return {"actions": list(p.actions), "payment_id": p.payment_id}


# ═══════════════════════════════════════════════════════════════════════════
# 7. Webhook (spec §2.2)
# ═══════════════════════════════════════════════════════════════════════════


async def _fetch_truth(app_user_id: str) -> dict:
    """REST v1 re-read; any failure is retryable (spec §2.2 "If the API is down
    → 5xx"). A 4xx is retryable too: it is our key/config, and an event must
    not be marked processed without the truth."""
    try:
        return await revenuecat_client.get_subscriber(app_user_id)
    except revenuecat_client.RevenueCatError as exc:
        raise StoreRetryable(f"revenuecat_rest:{type(exc).__name__}") from exc


def _refund_confirmed(entries: list[StoreEntry], facts: EventFacts) -> bool:
    """M4: does REST show the refund the event announces? ``refunded_at`` on
    the product's entry — for Basic, on the matching ``non_subscriptions``
    purchase (L5)."""
    entry = _matching_entry(entries, provider=facts.provider,
                            product_id=canonical_product_id(facts.product_id, facts.provider),
                            txn=facts.transaction_id, purchased_at=facts.purchased_at)
    return entry is not None and entry.refunded_at is not None


async def _process_event(supabase: SupabaseClient, facts: EventFacts,
                         redis: Any = None) -> tuple[str, Optional[str], Optional[str]]:
    """→ ``(outcome, user_id, payment_id)``."""
    if facts.type == EV_TEST:
        return OUTCOME_TEST, None, None

    candidates = [c for c in (facts.app_user_id, facts.original_app_user_id) if c]
    candidates += [a for a in facts.aliases if _is_uuid(a)]
    user_id, matched_id = await run_db(_resolve_user, supabase, candidates)
    if user_id is None or matched_id is None:
        _tel("info", "store.event", event_id=facts.event_id, event_type=facts.type,
             outcome=OUTCOME_UNKNOWN_USER)
        return OUTCOME_UNKNOWN_USER, None, None

    if facts.type not in LIFECYCLE_EVENTS:
        if facts.type == EV_TRANSFER:
            # The RevenueCat project must restore with "keep with original App
            # User ID" (spec §6); a transfer means it does not.
            logger.warning("store TRANSFER event=%s user=%s — check RevenueCat restore behaviour",
                           facts.event_id, user_id)
            _tel("warning", "store.transfer", event_id=facts.event_id, user_id=user_id)
        return OUTCOME_NO_ACTION, user_id, None

    provider = facts.provider
    if provider is None:
        return OUTCOME_IGNORED_STORE, user_id, None
    if not facts.livemode and not nonlive_allowed(user_id):
        # M2: sandbox / Test Store sales grant nothing outside the allowlist.
        _tel("info", "store.event", event_id=facts.event_id, event_type=facts.type,
             outcome=OUTCOME_SANDBOX_IGNORED, user_id=user_id)
        return OUTCOME_SANDBOX_IGNORED, user_id, None

    products = [facts.product_id] + ([facts.new_product_id] if facts.new_product_id else [])
    if not facts.product_id or any(plan_for_product(canonical_product_id(x, provider)) is None
                                   for x in products if x):
        logger.warning("store event for an unknown product: event=%s product=%s",
                       facts.event_id, facts.product_id)
        _tel("warning", "store.unknown_product", event_id=facts.event_id,
             product_id=facts.product_id, user_id=user_id)
        return OUTCOME_UNKNOWN_PRODUCT, user_id, None

    lock, token = await _acquire_reconcile_lock(redis, user_id, WEBHOOK_LOCK_WAIT_S)
    if lock == "busy":
        # Another pass is reconciling this user: RevenueCat redelivers (503)
        # and the retry re-reads REST after that pass is done.
        raise StoreRetryable("reconcile_locked")
    try:
        body = await _fetch_truth(matched_id)
        if facts.is_refund and not _refund_confirmed(parse_subscriber(body), facts):
            # M4: the event says refund, REST does not (yet). Change nothing;
            # a later event or app-sync applies it once REST shows it.
            logger.warning("store.refund_unconfirmed: event=%s user=%s", facts.event_id, user_id)
            _tel("warning", "store.refund_unconfirmed", event_id=facts.event_id, user_id=user_id,
                 provider=provider)
            return OUTCOME_REFUND_UNCONFIRMED, user_id, None
        result = await reconcile(supabase, user_id=user_id, subscriber=body, hint=facts, via="webhook")
    finally:
        await _release_reconcile_lock(redis, user_id, token)
    outcome = ",".join(result["actions"]) or OUTCOME_NO_CHANGE
    return outcome, user_id, result.get("payment_id")


async def handle_webhook(supabase: SupabaseClient, body: Any, *, redis: Any = None) -> dict:
    """An ALREADY-AUTHENTICATED RevenueCat webhook body (``{"api_version",
    "event": {…}}``, research §D2). Returns the 200 answer; raises
    ``StoreBadRequest`` (→ 400) or ``StoreRetryable`` / anything else (→ 5xx,
    RevenueCat redelivers). ``redis`` = ``app.state.redis`` for the per-user
    reconcile lock (None → unlocked, logged)."""
    if not isinstance(body, dict):
        raise StoreBadRequest("body is not an object")
    facts = parse_event(body.get("event"))

    with _logfire.span("store.webhook", event_id=facts.event_id, event_type=facts.type):
        state = await run_db(_event_received, supabase, facts)
        if state == "duplicate":
            _tel("info", "store.event", event_id=facts.event_id, event_type=facts.type,
                 outcome="duplicate")
            return {"status": "duplicate", "event_id": facts.event_id}
        try:
            outcome, user_id, payment_id = await _process_event(supabase, facts, redis)
        except StoreRetryable as exc:
            await run_db(_event_finish, supabase, facts.event_id, outcome=f"retry:{exc}",
                         user_id=None, payment_id=None, processed=False)
            _tel("warning", "store.event", event_id=facts.event_id, event_type=facts.type,
                 outcome="retry")
            raise
        except Exception as exc:
            await run_db(_event_finish, supabase, facts.event_id,
                         outcome=f"error:{type(exc).__name__}", user_id=None, payment_id=None,
                         processed=False)
            _tel("error", "store.event", event_id=facts.event_id, event_type=facts.type,
                 outcome="error")
            raise
        await run_db(_event_finish, supabase, facts.event_id, outcome=outcome,
                     user_id=user_id, payment_id=payment_id, processed=True)
        _tel("info", "store.event", event_id=facts.event_id, event_type=facts.type,
             outcome=outcome, user_id=user_id, payment_id=payment_id,
             provider=facts.provider, livemode=facts.livemode)
        return {"status": "ok", "event_id": facts.event_id, "outcome": outcome}


# ═══════════════════════════════════════════════════════════════════════════
# 8. app-sync (spec §2.5)
# ═══════════════════════════════════════════════════════════════════════════


def purchases_disabled_error() -> LunaHTTPException:
    return LunaHTTPException(
        status_code=403,
        code=ErrorCode("APP_PURCHASES_DISABLED"),
        detail=getattr(app_errors, "MSG_APP_PURCHASES_DISABLED", "الاشتراك من التطبيق غير متاح حالياً"),
    )


def _unavailable() -> LunaHTTPException:
    return LunaHTTPException(status_code=503, code=ErrorCode.SERVICE_UNAVAILABLE,
                             detail=MSG_SERVICE_UNAVAILABLE, headers={"Retry-After": "30"})


async def app_sync(supabase: SupabaseClient, user_id: str, *, redis: Any = None) -> dict:
    """Pull reconcile for THIS user, then the ``GET /payments/subscription``
    payload (``SubscriptionState``). RevenueCat is asked about the caller's OWN
    ``purchases_user_id`` (M1) — never an id from the request."""
    if not iap_enabled():
        raise purchases_disabled_error()
    if not revenuecat_client.is_configured():
        raise _unavailable()
    with _logfire.span("store.app_sync", user_id=user_id):
        try:
            purchases_id = await run_db(_purchases_user_id, supabase, user_id)
        except Exception as exc:  # noqa: BLE001 — 42703 before 194, or the DB
            logger.error("app-sync: purchases_user_id unreadable for user=%s (%s)",
                         user_id, type(exc).__name__)
            raise _unavailable()
        if not purchases_id:
            logger.error("app-sync: user=%s has no purchases_user_id (194 not applied?)", user_id)
            raise _unavailable()
        lock, token = await _acquire_reconcile_lock(redis, user_id, APP_SYNC_LOCK_WAIT_S)
        if lock == "busy":
            # Another pass (a webhook) is reconciling this user right now; the
            # app polls, so answer with the state as it stands.
            _tel("info", "store.app_sync", user_id=user_id, outcome="locked")
            return await subscription_service.get_subscription(supabase, user_id)
        try:
            try:
                body = await revenuecat_client.get_subscriber(purchases_id)
            except revenuecat_client.RevenueCatError as exc:
                logger.warning("app-sync: RevenueCat unavailable for user=%s (%s)",
                               user_id, type(exc).__name__)
                raise _unavailable()
            try:
                result = await reconcile(supabase, user_id=user_id, subscriber=body, via="app_sync")
            except StoreRetryable:
                raise _unavailable()
            except Exception as exc:  # noqa: BLE001 — every step is idempotent: the next sync finishes it
                logger.exception("app-sync reconcile failed for user=%s: %s", user_id, type(exc).__name__)
                _tel("error", "store.app_sync_failed", user_id=user_id, error=type(exc).__name__)
                raise _unavailable()
        finally:
            await _release_reconcile_lock(redis, user_id, token)
        _tel("info", "store.app_sync", user_id=user_id,
             outcome=",".join(result["actions"]) or OUTCOME_NO_CHANGE)
    return await subscription_service.get_subscription(supabase, user_id)


# ═══════════════════════════════════════════════════════════════════════════
# 9. app-offers (spec §2.3)
# ═══════════════════════════════════════════════════════════════════════════

APP_STORES = ("apple", "google")
OFFER_PLAN_IDS = ("pro", "max")


def _offer(product_id: str, purchase: str, *, offer_ref: Optional[str] = None,
           months: Optional[int] = None, limited: bool = False) -> dict:
    """``AppStoreOffer`` (frontend/lib/contracts/payments.ts). Never a count, a
    batch id, a tier number or a price (spec §2.3-7). ``intro_eligibility_jws``
    is always null in v1 (spec §2.4)."""
    return {"product_id": product_id, "purchase": purchase, "offer_ref": offer_ref,
            "intro_eligibility_jws": None, "offer_months": months, "limited_seats": bool(limited)}


def _apple_plan_products(plan_id: str) -> frozenset[str]:
    """Every Apple product that sells ``plan_id`` (one subscription group)."""
    return frozenset(p for p, plan in PRODUCT_PLAN.items()
                     if plan == plan_id and p.startswith("rayhan_"))


def _live_intro_on(supabase: SupabaseClient, product_id: str, now: datetime) -> Optional[dict]:
    """The Apple intro on sale on ``product_id`` right now → ``{batch_id,
    months}``, or None."""
    row = next((r for r in _offer_rows(supabase, store=PROVIDER_APPLE, product_id=product_id)
                if r.get("offer_kind") == OFFER_KIND_INTRO and _live_at(r, now)), None)
    if row is None:
        return None
    batch = _batch_row(supabase, str(row["batch_id"]))
    months = ps._quote_months((batch or {}).get("months"))
    return {"batch_id": str(row["batch_id"]), "months": months} if months else None


def _plan_offer(supabase: SupabaseClient, *, user_id: str, store: str, plan_id: str,
                intro_eligible: frozenset[str]) -> dict:
    """One plan's offer for a purchasable plan (sync; through run_db)."""
    regular = APPLE_REGULAR_PRODUCT[plan_id] if store == "apple" else GOOGLE_REGULAR_PRODUCT[plan_id]
    quote = _promo_quote(supabase, user_id, plan_id)
    now = _now()
    if quote is not None:
        months = quote["months"]
        rows = [r for r in _offer_rows(supabase, store=store, batch_id=quote["batch_id"])
                if _live_at(r, now)]
        if store == "apple":
            intro = next((r for r in rows if r.get("offer_kind") == OFFER_KIND_INTRO
                          and r.get("product_id") in intro_eligible), None)
            if intro is not None:
                return _offer(str(intro["product_id"]), "intro", months=months, limited=True)
            if _apple_plan_products(plan_id) & intro_eligible:
                # The device says this Apple ID is NEW to the group, and the
                # quoted batch has no intro on an eligible product. Apple only
                # signs promotional offers for customers who had a subscription
                # (research §B1), so `promotional` would be refused; a plain buy
                # gets the main product's intro whatever we say — the accepted
                # leak (spec §2.4), booked without a seat by the webhook's offer
                # guard. Say what Apple will actually charge.
                mapped = _live_intro_on(supabase, regular, now)
                _tel("info", "store.intro_leak_possible", user_id=user_id, plan_id=plan_id,
                     product_id=regular)
                return _offer(regular, "intro", months=(mapped or {}).get("months"),
                              limited=mapped is not None)
            promo = next((r for r in rows if r.get("offer_kind") == OFFER_KIND_PROMOTIONAL), None)
            if promo is not None:
                return _offer(str(promo["product_id"]), "promotional",
                              offer_ref=str(promo["offer_ref"]), months=months, limited=True)
        else:
            dev = next((r for r in rows if r.get("offer_kind") == OFFER_KIND_DEVELOPER), None)
            if dev is not None:
                return _offer(str(dev["product_id"]), "developer_offer",
                              offer_ref=str(dev["offer_ref"]), months=months, limited=True)
        logger.warning("app-offers: quote has no live %s mapping (plan=%s user=%s)",
                       store, plan_id, user_id)
    if store == "apple" and _apple_plan_products(plan_id) & intro_eligible:
        # No quote (or no usable mapping), but the device is NEW to the group:
        # a plain buy of the main product gets its intro whatever we say, and
        # nothing in v1 can stop it (spec §2.4) — the accepted leak, booked
        # without a seat by the webhook's offer guard. Make the screen match
        # the charge. No live intro on the product → nothing to leak: regular.
        mapped = _live_intro_on(supabase, regular, now)
        if mapped is not None:
            _tel("info", "store.intro_leak_possible", user_id=user_id, plan_id=plan_id,
                 product_id=regular)
            return _offer(regular, "intro", months=mapped["months"], limited=True)
    return _offer(regular, "regular")


async def app_offers(supabase: SupabaseClient, user_id: str, *, store: str,
                     intro_eligible: frozenset[str]) -> dict:
    """``AppOffersResponse`` for THIS user on THIS store."""
    enabled = iap_enabled()
    # Switched off, read only pre-194 columns: the "disabled" answer must not
    # 500 if the backend ships before migration 194 is applied.
    sub = await run_db(_fetch_sub if enabled else subscription_service._fetch_subscription,
                       supabase, user_id)
    managed = subscription_service.managed_by(sub)
    running = _running(sub)
    current_plan = (sub or {}).get("plan_id") if running else None
    shape = {"enabled": False, "managed_by": managed, "current_plan": current_plan,
             "pro": None, "max": None, "basic": None, "prompt": None, "ends_web_plan": False}
    if not enabled:
        return shape
    shape["enabled"] = True
    if managed in APP_STORES and managed != store:
        return shape                          # billed by the OTHER store: nothing here

    plans = await run_db(ps._fetch_plans, supabase, ["basic", "pro", "max"])
    current_rank = ps._plan_rank(current_plan) if running else None
    source = (sub or {}).get("source")
    # The Test Store stands in for whichever store the dev build runs on.
    this_store = source in (store, PROVIDER_TEST_STORE)

    for plan_id in OFFER_PLAN_IDS:
        if (plans.get(plan_id) or {}).get("price_sar") is None:
            continue
        rank = ps._plan_rank(plan_id)
        if current_rank is not None and rank is not None and rank < current_rank:
            continue                          # no downgrade (web create_checkout)
        if running and current_plan == plan_id and this_store:
            continue                          # already on it with this store
        shape[plan_id] = await run_db(_plan_offer, supabase, user_id=user_id, store=store,
                                      plan_id=plan_id, intro_eligible=intro_eligible)

    if (plans.get(BASIC_PLAN_ID) or {}).get("price_sar") is not None:
        rank = ps._plan_rank(BASIC_PLAN_ID)
        if not (current_rank is not None and rank is not None and rank < current_rank):
            product = APPLE_REGULAR_PRODUCT[BASIC_PLAN_ID] if store == "apple" \
                else GOOGLE_REGULAR_PRODUCT[BASIC_PLAN_ID]
            shape["basic"] = _offer(product, "regular")

    reason, _ended_at = ps._basic_ended(sub)
    if reason and any((shape.get(k) or {}).get("limited_seats") for k in OFFER_PLAN_IDS):
        shape["prompt"] = reason
    shape["ends_web_plan"] = managed == "moyasar"
    return shape
