"""Moyasar payments — checkout, verify, webhook, refund, history.

Implements `.claude/plans/moyasar_payments.md` Phase C. Wave 1 is **one-time
purchases**: the browser's `moyasar.js` form creates the payment, we only ever
price it, verify it, and grant the plan.

Three rules this module exists to enforce:

1. **The server owns the amount.** The client sends a `plan_id` and nothing
   else. Price comes from ``effective_plan_price(user, plan)`` — the catalog's
   ``price_sar`` unless a promotion says otherwise (see 138 below) — the upgrade
   credit is computed here, and the VAT split is stamped once at initiation
   (never recomputed at display time — a future rate change must not rewrite
   history).
2. **Only a re-fetch is evidence.** Both confirmation paths (the browser's
   `/verify` after the redirect, and Moyasar's webhook) re-fetch
   ``GET /v1/payments/{id}`` with our secret key and trust ONLY that object.
   The webhook body carries a shared ``secret_token`` rather than an HMAC over
   the payload, so a forged body must buy nothing.
3. **Both paths are idempotent and either one alone suffices.** The redirect can
   be lost (closed tab) and the webhook is dropped after 5 failed retries.
   Whichever arrives first grants; the second no-ops on
   ``payment_transactions.fulfilled_at`` inside ``grant_plan``.

Mode safety: there is no separate sandbox host — ``sk_test_``/``sk_live_``
decides whether real cards are charged. ``verify_moyasar_config`` is called at
boot from ``backend.app.main.create_app`` and refuses to start on a key-mode
mismatch or a live key outside production.

DB dependency: migration ``113_payment_refund_revoke.sql`` (APPLIED) adds
``vat_amount_sar``, ``net_amount_sar``, ``upgrade_credit_sar``,
``refund_fee_sar``, ``refunded_amount_sar``, ``revoked_at``, ``prior_plan_id``,
``prior_expires_at`` plus two service-role RPCs:

* ``stamp_payment_prior_snapshot(payment_id)`` — 113 deliberately did NOT touch
  ``grant_plan`` (live money path), so the upgrade snapshot is a separate call.
  Every paid path runs **mark paid → stamp_payment_prior_snapshot → grant_plan**,
  in that order, unconditionally; the RPC self-guards.
* ``revoke_plan_grant(payment_id)`` — the refund mirror. Requires the row to
  already be ``status='refunded'`` and reports what it did via its ``action``
  column (see ``REVOKE_ACTIONS_OK``).

Migration ``117_payment_retention.sql`` (APPLIED) then makes the row outlive its
buyer: ``user_id`` is nullable with ON DELETE SET NULL, and
``customer_name_snapshot`` / ``customer_email_snapshot`` carry the identity so a
payment survives account deletion as a retained financial record rather than
being cascaded away — a sequential ``receipt_no`` (114) may not have holes in it.

Migration ``119_payment_credit_integrity.sql`` closes the two money holes the
2026-08-07 security audit found, both of which were the SAME mistake — reading
live subscription state and never re-reading it:

* **H-4** the upgrade credit was priced once and never consumed, reserved or
  expired, so N checkouts opened against ONE untouched subscription each applied
  the full credit. 119 adds the ``expired`` status and a partial unique index on
  one open credited checkout per user; this module clamps the proration ratio,
  supersedes the caller's earlier open rows, and RE-DERIVES the charge from live
  state before granting (``_revalidate_credited_charge``).
* **M-1** refunding a payment whose value a later upgrade had already spent
  returned the money and kept the plan (``revoke_plan_grant`` answers
  ``plan_switched`` and no-ops). Refunds now unwind NEWEST-FIRST
  (``_is_superseded``), and ``plan_switched`` is no longer a silent success.

Migration ``120_subscription_cancellation.sql`` adds a renewal opt-out flag that
this module has exactly ONE dealing with: after a successful grant it clears
``user_subscriptions.renewal_cancelled_at`` via ``subscription_service`` —
buying again is re-opting in. Everything else about cancellation lives there.

Migration ``132_subscription_auto_renewal.sql`` (⚠ NOT APPLIED at the time of
writing) turns that flag load-bearing. This module gains exactly three dealings
with auto-renewal, and every one of them is inert while
``settings.SUBSCRIPTION_AUTO_RENEWAL_ENABLED`` is False:

* ``create_checkout`` publishes ``requires_recurring_consent`` +
  ``recurring_disclosure_ar`` (false/null with the flag down, and always for
  ``basic``);
* ``record_recurring_consent`` stamps the consent artefact on an open row;
* ``_mark_paid_and_grant`` hands the provider payload to
  ``payment_method_service.capture_payment_method``, which stores the card token
  — from BOTH confirmation paths, because 3DS destroys the callback page.
* ``_expire_open_checkouts`` now excludes ``initiated_by='renewal'``: a renewal
  row is ``initiated`` too, and superseding it would let a user kill their own
  renewal just by opening ``/pay``.

The job that spends those tokens lives in ``renewal_service`` — a separate
module, on the 113/120 precedent that the grant path is not edited for a side
concern.

Migration ``138_early_adopters.sql`` (المشتركون الأوائل — see
`.claude/plans/early_adopters.md`) makes the PRICE a function of *(user, plan,
context, now)* instead of a column. Three readers quoted ``plans.price_sar``
directly and all three now go through ``_effective_price`` → the
``effective_plan_price`` RPC: ``create_checkout`` (context ``'purchase'``),
``_upgrade_credit`` for the OLD plan (``'current'``) and — every 30 days,
unattended — ``renewal_service`` (``'current'``). Editing the column instead
would have broken in both directions: during the campaign the catalog cannot see
who is asking, and putting it back would step every early adopter up to the list
price on their next automatic charge (plan §2).

``'purchase'`` is the buy-now price (a live seat, or an open campaign);
``'current'`` is what the user's running term costs (the live-seat branch only).
Anything that asks "what may they buy this for?" uses the first; anything that
asks "what are they already paying?" uses the second.

The seat itself is subscription bookkeeping and lives in
``subscription_service`` §7. This module has exactly two dealings with it, both
in the posture ``clear_renewal_cancellation`` established — beside the money
path, never inside it, and never raising:

* ``_mark_paid_and_grant`` claims a seat AFTER ``grant_plan`` returns, for
  USER-INITIATED purchases only — an automatic renewal charge never enrols
  anybody (idempotent on ``early_adopter_seats.payment_id`` UNIQUE, which is
  what makes the webhook + ``/verify`` double-run safe);
* both refund paths release it — a refund voids the status (plan §1.5).

All of it is inert until someone flips ``early_adopter_campaign.enabled``: 138
ships it false, ``effective_plan_price`` then returns ``price_sar``, and every
claim answers ``campaign_disabled``.

Migration ``192_promo_price_tiers.sql`` (pricing campaigns v2 — see
`.claude/plans/pricing_campaigns_v2.md`) replaces the single promo with price
TIERS sold through seat BATCHES. Every behaviour change in this module is gated
on ``early_adopter_campaign.ladder_v2``, so deploying with the flag down changes
nothing a customer sees:

* checkout prices from ONE ``promo_checkout_price(user, plan)`` row and
  branches on the ``ladder_v2`` it returns — off, today's path; on, the row's
  price, batch, months and Tier 1 group are charged and stamped as-is
  (``promo_batch_id``, ``intro_offer_terms``, ``intro_offer_group``), and an
  unreadable row is a 503 (``PAYMENT_PRICING_UNAVAILABLE``), never the catalog;
* a credited v2 row is credited on the CASH the running term was bought with
  (``_funding_payment_cash``) and stamps ``credit_basis = 'cash'``; the
  fulfilment re-derivation reads that stamp, never the live flag;
* the public campaign flag is built from ``promo_public_quote()``;
* a batch claim that takes a batch to 90% raises ``promo.batch_near_full``.

Additive keys appear whatever the flag (``promo: null``, ``offer_*: null``,
``reason: null``, ``months``), a credited row stamps ``credit_basis = 'price'``
with the flag off, and ``promo_checkout_price`` is asked on every checkout, so
an RPC failure is a 503 even with the flag off.

Migrations ``225_pro_plus_plan.sql`` / ``226_scheduled_downgrade.sql``
(`.claude/plans/pro_plus_tier_and_downgrade.md`): ``pro_plus`` joins
``PLAN_RANK`` between pro and max, and ``user_subscriptions.renewal_plan_id``
schedules a move to a LOWER plan at the next renewal (checkout still refuses a
lower plan while a higher one runs). This module's dealings with it, all beside
``grant_plan`` and never raising:

* ``fresh_purchase_quote`` prices the target (``p_as_new => true``) for both the
  settings dialog and the renewal job;
* ``_mark_paid_and_grant`` clears ``renewal_plan_id`` after a user-initiated
  purchase or after the downgrade renewal itself, lets a batch-priced downgrade
  renewal claim its seat, and then (226's grant → claim → release order)
  releases the left plan's seat ``'downgraded'``.

⚠ APPLY 226 BEFORE DEPLOYING: ``subscription_service`` and ``renewal_service``
name ``renewal_plan_id`` in their selects (this module's own reads go through
``select("*")`` helpers and degrade to "nothing pending").

In-app purchases (mobile Phase 4b, `.claude/plans/mobile/08_phase4b_build_spec.md`
§3): migration 194 lets ``payment_transactions.provider`` be ``apple`` /
``google`` / ``test_store``. Apple and Google are merchant of record for those
rows, so this module treats ONLY its own providers' rows (moyasar, and
tamara since 247) as its own:
history, refunds, receipts, the paid path and the funding-cash read all skip
or refuse the rest, and checkout refuses 409 while a store bills the running
plan. A web payment refunded after a store took the plan over (B5 crossover)
is recorded as refunded but never revokes the grant or releases the seat
(``_store_crossover``). No new column is read here, and the one new table
(``store_crossover_refunds``) is read defensively, so nothing depends on 194
being applied.

Tamara (247, `.claude/plans/tamara_bnpl.md`): ``provider = 'tamara'`` rows are
OURS too (``OWN_PROVIDERS``) — history, receipts, the paid path, the
funding-cash read and refunds (through Tamara) — but are YEARLY only, never
carry a card token and never renew. ``tamara_service`` opens and settles them;
this module only prices them (``create_checkout(provider="tamara")``) and runs
the shared paid / failed / refunded paths. ⚠ APPLY 247 BEFORE DEPLOYING (the
provider CHECK refuses 'tamara' before it).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid as uuid_module
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional
from urllib.parse import quote, urlparse

import httpx
from supabase import Client as SupabaseClient

from backend.app.errors import (
    ErrorCode,
    LunaHTTPException,
    MSG_SERVICE_UNAVAILABLE,
    MSG_STORE_RENEWAL_STILL_ON,
    MSG_UPCOMING_PLAN_PENDING,
)
from backend.app.services import (
    payment_method_service,
    subscription_service,
    tamara_client,
    x_conversions_service,
)
from backend.app.services.audit_service import write_audit_log
from shared.config import get_settings
from shared.db.run import run_db
from shared.observability import get_logfire

from backend.app.services.receipt_service import (
    send_payment_receipt,
    send_refund_receipt,
)

logger = logging.getLogger(__name__)
_logfire = get_logfire()

# ── provider constants ───────────────────────────────────────────────────────

PROVIDER = "moyasar"
# Tamara (247, .claude/plans/tamara_bnpl.md): buy now, pay later on YEARLY
# plans. Its rows are OURS like Moyasar's — receipt, VAT split, grant, refund
# (through Tamara) — but never a card token and never a renewal.
PROVIDER_TAMARA = "tamara"
OWN_PROVIDERS = (PROVIDER, PROVIDER_TAMARA)
MOYASAR_API_BASE = "https://api.moyasar.com/v1"

# One tight timeout for every provider call. Moyasar is on the critical path of
# a user staring at a spinner; 15s is generous for their API and short enough
# that a hung socket cannot pin a worker thread.
HTTP_TIMEOUT_S = 15.0

# Retries are for IDEMPOTENT calls only (GET /payments/{id}). A refund POST is
# never retried automatically — a double refund is worse than a failed one.
GET_RETRIES = 2

CURRENCY = "SAR"
VAT_RATE = Decimal("0.15")          # inclusive — net = charge / 1.15
# ── Refund fee: FULL COST RECOVERY + 0.50 SAR (owner 2026-08-05) ────────────
#
# Moyasar support confirmed in writing (2026-08-05) that a refund costs the
# merchant TWICE, and neither cost is recoverable:
#   1. the ORIGINAL transaction fee is never returned (card schemes already
#      did the work) — e.g. 1.73 SAR on a 49.90 mada charge; and
#   2. a FLAT refund-execution fee of 1.00 + 15% VAT = 1.15 SAR, charged the
#      same for full or partial refunds, on every card network.
# Their worked example: 49.90 in → 48.17 credited; refund 46.90 → 48.17 −
# 46.90 − 1.15 = 0.12 SAR left. A flat 3 SAR fee was therefore break-even by
# accident, not by design.
#
# So the deduction is computed PER PAYMENT from the provider's own reported
# fee (``raw_payload.fee``, halalas — the authoritative number for THAT card
# network and plan price), never from a rate we assume:
#
#     refund_fee = original_provider_fee + REFUND_EXECUTION_FEE + MARGIN
#
# Margin is deliberately small (0.50 SAR): the fee exists to make the business
# whole on a refund, not to profit from one.
#
# If ``fee`` is missing from the stored payload (older rows, provider change),
# fall back to a conservative flat figure rather than silently under-charging.
REFUND_EXECUTION_FEE_HALALAS = 115   # Moyasar's flat refund fee, VAT included
REFUND_MARGIN_HALALAS = 50           # our 0.50 SAR — break-even + a token margin
                                     # (owner 2026-08-05: refunds should cost the
                                     # business nothing, not earn it anything)
REFUND_FEE_FALLBACK_HALALAS = 340    # ≈ a mada basic refund; used ONLY when
                                     # raw_payload.fee is absent (legacy rows)
TAMARA_REFUND_FEE_HALALAS = REFUND_FEE_FALLBACK_HALALAS  # 247 — see _refund_fee_halalas


def _refund_fee_halalas(row: dict) -> int:
    """Total deduction for THIS payment: provider costs + our 0.50 margin.

    The provider fee is read from the stored ``raw_payload`` — the value
    Moyasar itself reported for the original charge — so mada vs Visa and
    49.90 vs 219.90 are each recovered exactly, with no rate table to drift.
    """
    if _is_tamara_row(row):
        # Tamara's order carries no per-order fee figure for us to read back,
        # so its fee-deducted refund keeps the same flat figure a card refund with
        # no recorded fee does (owner to set a Tamara-specific rule).
        return TAMARA_REFUND_FEE_HALALAS
    payload = row.get("raw_payload") or {}
    provider_fee = payload.get("fee") if isinstance(payload, dict) else None
    try:
        provider_fee_halalas = int(provider_fee)
    except (TypeError, ValueError):
        logger.warning(
            "refund fee: payment=%s has no usable raw_payload.fee — using fallback",
            row.get("payment_id"),
        )
        return REFUND_FEE_FALLBACK_HALALAS
    if provider_fee_halalas < 0:
        return REFUND_FEE_FALLBACK_HALALAS
    return provider_fee_halalas + REFUND_EXECUTION_FEE_HALALAS + REFUND_MARGIN_HALALAS


REFUND_WINDOW = timedelta(hours=24)
MIN_HALALAS = 100                   # Moyasar's minimum chargeable amount
MIN_CHARGE_SAR = Decimal("1.00")
HISTORY_LIMIT = 50

# ── Yearly billing term (yearly_and_extra_usage.md, migrations 239 / 240) ────
#
# Yearly is a billing TERM, never a plan: ``plan_id`` stays pro / pro_plus /
# max, so every entitlement (quota, deep-search gate, paid-only features,
# parallel caps, library, the app) reads exactly as for a monthly subscriber.
# What a yearly payment changes is how long it buys — ``term_days`` = 365 on the
# row, which grant_plan / revoke_plan_grant read (239) — and how it refunds
# (owner 2026-12-09, migration 242): ``refund_policy = 'full_30d'`` = 100 %, no
# fee, within 30 days of paid_at — stamped on a FIRST-YEAR OFFER purchase only,
# once per person; every other yearly charge (list-price purchase, renewal) is
# refundable for 30 days, fee deducted (``YEARLY_REFUND_WINDOW`` — owner
# 2026-12-13: was 7 days).
#
# Web only (owner 2026-12-08): no store product exists, and the app never
# sends ``billing_term``. Yearly purchases never claim or release an
# early-adopter seat / promo batch, never carry an intro offer, and are priced
# by ONE read, ``yearly_checkout_price`` (offer once per person per plan, else
# list) — never by the monthly ladder.
BILLING_TERM_STANDARD = "standard"
BILLING_TERM_YEARLY = "yearly"
BILLING_TERMS = frozenset({BILLING_TERM_STANDARD, BILLING_TERM_YEARLY})
YEARLY_TERM_DAYS = 365
YEARLY_PLAN_IDS: tuple[str, ...] = ("pro", "pro_plus", "max")
REFUND_POLICY_FULL_30D = "full_30d"
FULL_REFUND_WINDOW = timedelta(days=30)
YEARLY_REFUND_WINDOW = timedelta(days=30)  # owner 2026-12-13 (was 7 days)
# Shown on GET /payments/yearly when the catalog cannot be read. The truth is
# 244's floor(plans.points_weekly) — the weekly limit itself (owner 2026-12-12;
# was weekly ÷ 2 in 240) — read live below; this is only the display fallback
# and never grants anything.
EXTRA_POINTS_FALLBACK: dict[str, int] = {"pro": 100, "pro_plus": 250, "max": 500}

# ── Message-only yearly offer campaigns (new_year_offer.md, migration 245) ───
# ``?offer=<slug>`` on /pay asks ``yearly_campaign_price`` for the campaign
# price; the server grants it only to a recipient, for the plan in their
# message, inside the window, while their first-year offer is unused. Every
# other answer prices the sale the ordinary yearly way and the page says why.
OFFER_SLUG_RE = re.compile(r"^[a-z0-9-]{1,32}$")
OFFER_CAMPAIGN_OK = "ok"
OFFER_CAMPAIGN_STATUSES = frozenset({
    OFFER_CAMPAIGN_OK, "not_found", "not_on_sale", "not_started", "ended",
    "not_recipient", "wrong_plan", "used",
})

# ── Upgrade-credit integrity (security review 2026-08-07, H-4) ───────────────
#
# The proration credit used to be priced once at checkout and never looked at
# again: nothing consumed it, reserved it, or expired it. Three layers now sit
# between a quoted credit and a granted plan, and each closes a different half
# of the hole:
#
#   1. the ratio is CLAMPED to one plan period (``_upgrade_credit``), so a
#      stacked term can never be worth more credit than one period of it. Buying
#      pro 3× used to mean 90 remaining days → 269.70 credit → a 1.00 SAR `max`,
#      which is less than the ~1.73 SAR Moyasar fee on the charge;
#   2. at most ONE open checkout per user: every new checkout supersedes the
#      caller's earlier ``initiated`` rows to ``STATUS_EXPIRED``, with 119's
#      partial unique index as the backstop. Without it a user opens N checkouts
#      against the SAME untouched subscription, each applying the full credit,
#      then pays them all;
#   3. the charge is RE-DERIVED from live state at fulfilment
#      (``_revalidate_credited_charge``) — a discount is honoured only while the
#      subscription that justified it is still standing.
#
# CREDIT_QUOTE_TTL is deliberately generous: it exists to stop a discounted
# quote being banked for days (prod held a payable 100.00 SAR `max` quote for
# three), not to punish a slow 3DS challenge, which completes in minutes.
# CREDIT_EPSILON_SAR absorbs rounding and clock skew between the two
# derivations; it can never absorb a real discount, the smallest of which is
# 1.00 SAR.
STATUS_EXPIRED = "expired"           # superseded / stale checkout (migration 119)
CREDIT_QUOTE_TTL = timedelta(hours=24)
CREDIT_EPSILON_SAR = Decimal("0.02")

# Purchasable-plan ordering. Only these four participate in the downgrade
# guard and in proration; free / marketing_* / dev are rank-less, so a user on a
# promo or dev plan can buy anything (and earns no credit — see create_checkout).
#
# `pro_plus` (الاحترافية بلس, pro_plus_tier_and_downgrade.md §0) sits between
# pro and max, so pro → pro_plus and pro_plus → max are upgrades (credited by
# _upgrade_credit) and max → pro_plus is refused here while max runs. A move
# DOWN is a scheduled change at the next renewal instead
# (subscription_service.schedule_downgrade), which reads this same ranking —
# except month → a lower YEARLY plan (243, owner 2026-12-09), sold at checkout
# with the unused month credited, because the year starts the day it is paid.
PLAN_RANK: dict[str, int] = {"basic": 1, "pro": 2, "pro_plus": 3, "max": 4}

# Webhook events we act on. Everything else (payment_authorized,
# payment_captured, payment_voided, payment_verified) is answered 200 + logged:
# we do not use manual capture, and an unhandled event must never burn a retry.
EVENT_PAID = "payment_paid"
EVENT_FAILED = "payment_failed"
EVENT_ABANDONED = "payment_abandoned"
EVENT_REFUNDED = "payment_refunded"
HANDLED_EVENTS = frozenset({EVENT_PAID, EVENT_FAILED, EVENT_ABANDONED, EVENT_REFUNDED})

# ── Arabic messages (rule 5 — every user-facing string) ──────────────────────

PAYMENTS_UNAVAILABLE_AR = "خدمة الدفع غير متاحة حالياً، حاول لاحقاً"
PLAN_NOT_PURCHASABLE_AR = "هذه الباقة غير متاحة للشراء"
DOWNGRADE_BLOCKED_AR = (
    "لديك باقة أعلى فعّالة حالياً. يمكنك التحويل إلى باقة أقل من إعدادات الحساب، "
    "ويبدأ التحويل عند التجديد."
)
PAYMENT_NOT_FOUND_AR = "لم يتم العثور على عملية الدفع"
PAYMENT_MISMATCH_AR = "بيانات عملية الدفع غير مطابقة"
PROVIDER_ERROR_AR = "تعذّر إتمام العملية مع مزوّد الدفع، حاول مجدداً"
REFUND_WINDOW_CLOSED_AR = "انتهت مهلة الاسترداد (24 ساعة). للمساعدة تواصل معنا على support@rayhanai.com"
REFUND_NOT_PAID_AR = "لا يمكن استرداد عملية غير مكتملة"
REFUND_ALREADY_AR = "تم استرداد هذه العملية من قبل"
REFUND_NOT_REFUNDABLE_AR = "اشتراك الشهر الأول بسعر العرض غير قابل للاسترداد"
REFUND_STORE_PAYMENT_AR = "تمّت هذه العملية عبر App Store أو Google Play، ويُطلب استردادها من المتجر نفسه"
REFUND_CROSSOVER_AR = (
    "يُعاد إليك المبلغ غير المستخدم من هذه العملية تلقائياً بعد اشتراكك من التطبيق. "
    "للمساعدة تواصل معنا على support@rayhanai.com"
)
REFUND_BASIC_OFFER_NOT_REFUNDABLE_AR = "الشراء بسعر العرض غير قابل للاسترداد"
REFUND_FAILED_AR = "تعذّر تنفيذ الاسترداد، تواصل معنا على support@rayhanai.com"
REFUND_SUPERSEDED_AR = (
    "لا يمكن استرداد هذه العملية لأن قيمتها استُخدمت كخصم في ترقية أحدث. "
    "استرد العملية الأحدث أولاً، أو تواصل معنا على support@rayhanai.com"
)
APPLEPAY_URL_INVALID_AR = "رابط التحقق غير صالح"
APPLEPAY_DISABLED_AR = "Apple Pay غير متاح حالياً"
TAMARA_YEARLY_ONLY_AR = "الدفع بالتقسيط عبر تمارا متاح للاشتراكات السنوية فقط"
YEARLY_ACTIVE_AR = (
    "اشتراكك السنوي فعّال. يمكنك الترقية إلى باقة سنوية أعلى، أو التحويل إلى "
    "الاشتراك الشهري من إعدادات الحساب ويبدأ التحويل عند التجديد."
)
BILLING_TERM_INVALID_AR = "مدة الاشتراك المطلوبة غير صالحة"
FULL_REFUND_WINDOW_CLOSED_AR = (
    "انتهت مهلة الاسترداد (30 يوماً). للمساعدة تواصل معنا على support@rayhanai.com"
)
YEARLY_REFUND_WINDOW_CLOSED_AR = (
    "انتهت مهلة الاسترداد (30 يوماً). للمساعدة تواصل معنا على support@rayhanai.com"
)


# ═══════════════════════════════════════════════════════════════════════════
# 1. Configuration + the boot-time mode guard
# ═══════════════════════════════════════════════════════════════════════════


class MoyasarError(Exception):
    """Any failure talking to Moyasar. ``status``/``payload`` carry their reply."""

    def __init__(self, message: str, *, status: Optional[int] = None, payload: Any = None):
        super().__init__(message)
        self.status = status
        self.payload = payload


class MoyasarNotFound(MoyasarError):
    """404 from Moyasar — the id does not exist **for our key**.

    This is what enforces test/live isolation: a sandbox payment id is simply
    not fetchable with a live key, and vice-versa, so it can never grant.
    """


class MoyasarUnavailable(MoyasarError):
    """Transport failure / 5xx — retryable, not the caller's fault."""


class MoyasarUnconfigured(MoyasarError):
    """MOYASAR_SECRET_KEY (or the publishable key) is unset — fail closed."""


class WebhookRetryable(Exception):
    """Transient failure while processing an AUTHENTICATED webhook.

    The route answers 503 so Moyasar retries. This is the ONE case where
    spending one of the 5 retries buys a real second chance (provider
    unreachable, DB write failed — money is in, the grant is not). Content
    problems — unknown payment, unhandled event, mode mismatch, amount
    disagreement — never raise this: they answer 200 and are logged.
    """


def _key_mode(raw: Optional[str], expected_prefix: str, field: str) -> Optional[str]:
    """``'test'`` / ``'live'`` for a Moyasar key; ``None`` when unset.

    A non-empty value that matches no known prefix raises: that is a typo or a
    pasted-wrong secret, and guessing its mode is exactly the accident this
    guard exists to prevent.
    """
    key = (raw or "").strip()
    if not key:
        return None
    for mode in ("test", "live"):
        if key.startswith(f"{expected_prefix}{mode}_"):
            return mode
    raise RuntimeError(
        f"{field} has an unrecognized prefix — expected "
        f"{expected_prefix}test_… or {expected_prefix}live_…"
    )


def moyasar_mode(settings=None) -> Optional[str]:
    """The configured mode (``'test'``/``'live'``), or ``None`` when no key is set.

    Never raises — the boot guard already rejected junk keys, and a webhook must
    not 500 because of config.
    """
    settings = settings or get_settings()
    try:
        return _key_mode((settings.MOYASAR_SECRET_KEY or ""), "sk_", "MOYASAR_SECRET_KEY")
    except RuntimeError:
        return None


def verify_moyasar_config(settings=None) -> None:
    """Boot guard — called from ``create_app``. Raises to refuse the boot.

    Two accidents made impossible:
      (a) **mixed modes** — a live secret key with a test publishable key (or
          vice-versa) means the browser creates a payment we can never fetch;
      (b) **a live key outside production** — ``https://api.moyasar.com/v1``
          serves both modes, so a stray ``sk_live_`` in a dev ``.env`` charges
          real cards. ``is_production`` (APP_ENV *or* ENVIRONMENT == production)
          is the gate, so neither variable alone can be forgotten into an
          accidental live run.

    No key set at all is perfectly fine — payments are simply closed (checkout
    503s, the webhook 401s) and the rest of the app boots normally.
    """
    settings = settings or get_settings()
    sk_mode = _key_mode(settings.MOYASAR_SECRET_KEY, "sk_", "MOYASAR_SECRET_KEY")
    pk_mode = _key_mode(settings.MOYASAR_PUBLISHABLE_KEY, "pk_", "MOYASAR_PUBLISHABLE_KEY")

    if sk_mode and pk_mode and sk_mode != pk_mode:
        raise RuntimeError(
            f"Moyasar key mode mismatch: MOYASAR_SECRET_KEY is '{sk_mode}' but "
            f"MOYASAR_PUBLISHABLE_KEY is '{pk_mode}'. Both keys must come from "
            "the same dashboard mode."
        )

    if "live" in (sk_mode, pk_mode) and not settings.is_production:
        raise RuntimeError(
            "Refusing to boot: a Moyasar _live_ key is configured while "
            f"ENVIRONMENT='{settings.ENVIRONMENT}' / APP_ENV='{settings.APP_ENV}'. "
            "Live keys charge real cards — use sk_test_/pk_test_ outside production."
        )

    if sk_mode:
        logger.info("Moyasar payments enabled (mode=%s)", sk_mode)


def _require_keys() -> tuple[str, str]:
    """Secret + publishable key, or a 503. Fail-closed per Phase A.

    The publishable key is required too: without it the browser cannot mount the
    form, so returning a checkout row the user can never pay would just leave
    orphan ``initiated`` rows behind.
    """
    settings = get_settings()
    secret = (settings.MOYASAR_SECRET_KEY or "").strip()
    publishable = (settings.MOYASAR_PUBLISHABLE_KEY or "").strip()
    if not secret or not publishable:
        logger.error(
            "Checkout attempted with Moyasar unconfigured (secret=%s publishable=%s)",
            bool(secret), bool(publishable),
        )
        raise LunaHTTPException(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            detail=PAYMENTS_UNAVAILABLE_AR,
            headers={"Retry-After": "60"},
        )
    return secret, publishable


# ═══════════════════════════════════════════════════════════════════════════
# 2. Money arithmetic — Decimal only, never float
# ═══════════════════════════════════════════════════════════════════════════


def _dec(value: Any, default: str = "0") -> Decimal:
    """Parse a DB numeric / JSON number into Decimal. PostgREST may hand back
    either ``49.90`` or ``"49.90"`` depending on the column type, so everything
    goes through ``str()`` first — ``Decimal(float)`` would inherit binary
    rounding error on the money path."""
    if value is None:
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def q2(value: Any) -> Decimal:
    """Quantize to 2 dp (the ``numeric(10,2)`` shape of every money column)."""
    return _dec(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def to_halalas(amount_sar: Any) -> int:
    """SAR → halalas (the unit Moyasar charges in). Trap 2 in the plan: a missed
    ×100 charges 0.49 SAR instead of 49.00."""
    return int((q2(amount_sar) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def vat_split(charge_sar: Decimal) -> tuple[Decimal, Decimal]:
    """VAT-INCLUSIVE 15% split of the **charged** amount → ``(net, vat)``.

    Stamped once at initiation and stored (plan trap 8): displays read the
    stored numbers forever, so a future rate change cannot rewrite old rows.
    49.90 → (43.39, 6.51) · 89.90 → (78.17, 11.73) · 219.90 → (191.22, 28.68).
    """
    charge = q2(charge_sar)
    net = q2(charge / (Decimal("1") + VAT_RATE))
    return net, q2(charge - net)


def _money(value: Any) -> Optional[str]:
    """Money for the wire: a fixed 2-dp STRING (``"49.90"``), or None.

    Strings, not floats, so the frontend never renders 49.900000000000006 and so
    the value round-trips into ``numeric(10,2)`` unchanged.
    """
    if value is None:
        return None
    return f"{q2(value):.2f}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _parse_ts(value: Any) -> Optional[datetime]:
    """Parse a PostgREST timestamptz into an aware datetime (UTC-assumed)."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _is_uuid(value: Any) -> bool:
    try:
        uuid_module.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


# ═══════════════════════════════════════════════════════════════════════════
# 3. Moyasar HTTP client
# ═══════════════════════════════════════════════════════════════════════════


async def _moyasar_request(
    method: str,
    path: str,
    *,
    params: Optional[dict] = None,
    json_body: Optional[dict] = None,
    authed: bool = True,
    retries: int = 0,
) -> dict:
    """One call to ``https://api.moyasar.com/v1``.

    HTTP Basic with the secret key as the username and a BLANK password (their
    scheme). ``retries`` is only ever non-zero for GETs.
    """
    settings = get_settings()
    secret = (settings.MOYASAR_SECRET_KEY or "").strip()
    if authed and not secret:
        raise MoyasarUnconfigured("MOYASAR_SECRET_KEY is not set")

    url = f"{MOYASAR_API_BASE}{path}"
    auth = (secret, "") if authed else None

    for attempt in range(retries + 1):
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
                response = await client.request(
                    method, url, params=params, json=json_body, auth=auth
                )
        except httpx.HTTPError as exc:
            if attempt < retries:
                await asyncio.sleep(0.4 * (attempt + 1))
                continue
            raise MoyasarUnavailable(f"{method} {path} transport error: {exc}") from exc

        if response.status_code >= 500:
            if attempt < retries:
                await asyncio.sleep(0.4 * (attempt + 1))
                continue
            raise MoyasarUnavailable(
                f"{method} {path} -> {response.status_code}",
                status=response.status_code,
                payload=response.text[:500],
            )

        if response.status_code == 404:
            raise MoyasarNotFound(f"{method} {path} -> 404", status=404)

        if response.status_code >= 400:
            # 401 here means OUR key is wrong — log it as a config problem, not
            # as the user's.
            if response.status_code in (401, 403):
                logger.error("Moyasar rejected our credentials on %s %s", method, path)
            raise MoyasarError(
                f"{method} {path} -> {response.status_code}",
                status=response.status_code,
                payload=response.text[:500],
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise MoyasarError(f"{method} {path} returned non-JSON") from exc
        return body if isinstance(body, dict) else {"data": body}

    raise MoyasarUnavailable(f"{method} {path} exhausted retries")  # pragma: no cover


async def fetch_payment(moyasar_id: str) -> dict:
    """``GET /v1/payments/{id}`` — the ONLY evidence either path trusts.

    The id is validated as a UUID first: it arrives from a query string
    (``/pay/callback?id=…``) and from a webhook body, and neither may be
    concatenated into a URL path unchecked.
    """
    if not _is_uuid(moyasar_id):
        raise MoyasarNotFound("malformed moyasar id")
    return await _moyasar_request(
        "GET", f"/payments/{quote(str(moyasar_id), safe='')}", retries=GET_RETRIES
    )


async def refund_at_provider(provider_ref: str, amount_halalas: int) -> dict:
    """``POST /v1/payments/{id}/refund`` with an explicit PARTIAL amount.

    Plan trap 11: calling this without ``amount`` refunds in full and silently
    gives away the 2 SAR processing fee. Never retried — a duplicated refund
    POST is worse than a failed one.
    """
    if not _is_uuid(provider_ref):
        raise MoyasarNotFound("malformed provider_ref")
    return await _moyasar_request(
        "POST",
        f"/payments/{quote(str(provider_ref), safe='')}/refund",
        json_body={"amount": int(amount_halalas)},
        retries=0,
    )


async def charge_saved_card(
    *,
    token: str,
    amount_halalas: int,
    description: str,
    payment_id: str,
    metadata: Optional[dict] = None,
) -> dict:
    """``POST /v1/payments`` against a STORED TOKEN — a merchant-initiated charge.

    The body below matches Moyasar's published contract verbatim
    (docs.moyasar.com/guides/tokenization/tokenized-cards), and tokenization was
    enabled on the live account 2026-08-12. Two consequences worth knowing:

    * **3DS is NOT triggered on a token charge** — per the docs, "the payment
      method was already verified when the token was created or saved". So the
      cardholder-absent problem the plan worried about does not arise for an
      ``active`` token. (A ``save_only`` token always challenges; ours are
      created by a real payment, so they are not save_only. ``"3ds": true`` can
      be added inside ``source`` to force a challenge — we never want that here.)
    * **ONLY an ``active`` token can be charged.** ``initiated`` / ``inactive``
      are rejected by the provider. Nothing reads token status yet — see the note
      in ``payment_method_service.extract_card_token``.

    ⚠ Still not exercised against this account. **Do not flip
    ``SUBSCRIPTION_AUTO_RENEWAL_ENABLED`` until one real charge has been made and
    the response's ``status`` checked.**

    Two hard rules, both inherited from ``refund_at_provider``:

    * **NEVER RETRIED.** ``retries=0``. This POST is not idempotent, and a
      duplicated renewal charge is materially worse than a missed one. A
      transport failure therefore leaves an AMBIGUOUS outcome, and
      ``renewal_service`` treats ambiguity as fail-closed (the row stays
      ``initiated`` and blocks every later attempt for that period until a human
      or the webhook resolves it).
    * **The amount comes from the caller, which read it from ``plans``.** No
      client is anywhere near this call.

    ``metadata.payment_id`` is what lets both ``/verify`` and the webhook find
    our row again (``_locate_transaction``) — it is the same binding a browser
    purchase carries, and it is what makes a late ``payment_paid`` webhook able
    to finish a renewal whose HTTP response we lost.
    """
    body: dict[str, Any] = {
        "amount": int(amount_halalas),
        "currency": CURRENCY,
        "description": description,
        "source": {"type": "token", "token": str(token)},
        "metadata": {"payment_id": str(payment_id), **(metadata or {})},
    }
    return await _moyasar_request("POST", "/payments", json_body=body, retries=0)


def event_mode_matches(live_flag: Any) -> bool:
    """Does an event's ``live`` flag agree with our configured key mode?

    The plan's ⚠ trap: if one endpoint URL is registered for both dashboard
    modes, a SANDBOX payment could grant a real subscription. Unknown/absent
    flag → ``True`` (nothing to disagree with; the re-fetch is still the real
    isolation, since a test id 404s on a live key).
    """
    if not isinstance(live_flag, bool):
        return True
    mode = moyasar_mode()
    if mode is None:
        return True
    return (mode == "live") == live_flag


# ═══════════════════════════════════════════════════════════════════════════
# 4. DB access — sync helpers, always run through run_db()
#
# Every write goes through the SERVICE-ROLE client (RLS allows the user only a
# self SELECT) with an explicit user_id filter in the query, exactly like every
# other route in this backend. The filter is the authorization, not RLS.
# ═══════════════════════════════════════════════════════════════════════════

_TXN_COLUMNS = (
    "payment_id, user_id, plan_id, amount_sar, currency, status, provider, "
    "provider_ref, paid_at, fulfilled_at, created_at, updated_at, "
    "vat_amount_sar, net_amount_sar, upgrade_credit_sar, refund_fee_sar, "
    # raw_payload is REQUIRED, not optional: _refund_fee_halalas reads the
    # provider's own `fee` out of it. Omitting it silently made every refund
    # fall back to the flat figure (caught on prod 2026-08-05 — a refund
    # charged 3.40 where the payload said 3.38). It never reaches the client:
    # transaction_summary whitelists its output fields.
    "raw_payload, "
    # revoked_at is REQUIRED too: _is_superseded has to tell an upgrade that is
    # still standing from one whose refund already unwound it, and a row that
    # reads as standing when it isn't would block a refund the user is owed.
    "revoked_at, "
    "refunded_amount_sar, "
    # عرض الشهر الأول (migration 183). REQUIRED on every read path: the refund
    # guard keys on the group, and capture_payment_method rebuilds the v3-intro
    # disclosure hash from the terms. ⚠ Selecting them before 183 is applied
    # 42703s history, verify and refund alike — 183 strictly before the deploy.
    "intro_offer_group, intro_offer_terms, "
    # The seat batch checkout quoted (migration 192, pricing_campaigns_v2.md
    # §1.4-5). REQUIRED: the paid path reads it to raise the batch-fill alert,
    # and the claim RPC reads it from the row. ⚠ Same rule as 183: selecting it
    # before 192 is applied 42703s checkout, /history, verify and refund —
    # 192 strictly before the deploy.
    "promo_batch_id, "
    # The basis this row's upgrade credit was computed on (192): the fulfilment
    # re-derivation reads it instead of the live flag. REQUIRED for the same
    # reason and under the same "192 first" rule.
    "credit_basis, "
    # 239 (yearly_and_extra_usage.md §2): the term this payment bought and how
    # it refunds. REQUIRED on every read path — refund_payment / the history
    # quote read refund_policy, the paid path reads billing_term to skip the
    # seat machinery and grant the extra usage. ⚠ 239 strictly before deploy.
    "billing_term, term_days, yearly_offer, refund_policy, "
    # 132's column. It was missing from this list, so a row settled through
    # the WEBHOOK (re-read here) always read as 'user' — a renewal settled that
    # way would try to claim a seat and clear a pending plan change. The
    # full-refund rule needs it too (a renewal is always fully refundable).
    "initiated_by, "
    # 255 (owner 2026-12-19): the promised start of a web plan bought during
    # an App Store / Google Play plan. REQUIRED: the paid path reads it to
    # leave the plan waiting instead of granting it. ⚠ 255 strictly before
    # the deploy, like every column above.
    "deferred_until"
)


def _is_moyasar_row(row: Optional[dict]) -> bool:
    """Was this payment taken by MOYASAR? Strict on purpose — a NULL provider is
    not Moyasar's. Gates what only a card payment has: the Moyasar lookup by
    ``provider_ref`` and the card token."""
    return bool(row) and (row or {}).get("provider") == PROVIDER


def _is_own_row(row: Optional[dict]) -> bool:
    """Is this OUR payment — Moyasar or Tamara (247)? Store rows (apple /
    google / test_store, migration 194) belong to the store: no receipt, no
    refund, no grant from this module (Phase 4b). Every row this backend
    inserts names its provider, so a NULL provider is not one of ours either."""
    return bool(row) and (row or {}).get("provider") in OWN_PROVIDERS


def _is_tamara_row(row: Optional[dict]) -> bool:
    return bool(row) and (row or {}).get("provider") == PROVIDER_TAMARA


async def _send_payment_receipt(supabase: SupabaseClient, row: dict) -> None:
    """``send_payment_receipt`` for one of OUR rows only. The store is merchant
    of record for its own rows and issues their receipts (Phase 4b)."""
    if not _is_own_row(row):
        logger.warning("payment receipt skipped: payment=%s provider=%r is not ours",
                       row.get("payment_id"), row.get("provider"))
        return
    await send_payment_receipt(supabase, row)


async def _send_refund_receipt(supabase: SupabaseClient, row: dict) -> None:
    """``send_refund_receipt`` for one of OUR rows only (see above)."""
    if not _is_own_row(row):
        logger.warning("refund receipt skipped: payment=%s provider=%r is not ours",
                       row.get("payment_id"), row.get("provider"))
        return
    await send_refund_receipt(supabase, row)


def _fetch_plans(supabase: SupabaseClient, plan_ids: list[str]) -> dict[str, dict]:
    ids = [p for p in plan_ids if p]
    if not ids:
        return {}
    res = (
        supabase.table("plans")
        .select("plan_id, name_ar, price_sar, duration_days, billing_cycle")
        .in_("plan_id", ids)
        .execute()
    )
    return {row["plan_id"]: row for row in (res.data or [])}


# ── المشتركون الأوائل — the ONE price definition (early_adopters.md §2, §3.4) ─
#
# ``plans.price_sar`` is the LIST price. What a given user pays for a given plan
# right now is ``effective_plan_price(user, plan, context)``, defined once in SQL
# (migration 138) and consumed by all three readers that used to quote the
# column: checkout, the upgrade credit, and the renewal job.
#
# THE CONTEXT IS THE WHOLE DESIGN, so it is spelled out here once:
#
#   'purchase' — the BUY-NOW price. A live seat, or an open campaign and no
#                forfeiture. This is the price of a decision someone is making
#                right now, and it is the only context that can enrol anybody.
#   'current'  — what this user's RUNNING TERM costs. The live-seat branch only,
#                never the open-campaign branch. Used where the question is "what
#                is this user already paying?" rather than "what may they buy
#                for?": the renewal job, and the OLD plan in an upgrade credit.
#
# Getting that split wrong is not a rounding error. 'purchase' on the renewal
# path would hand every renewing non-member an automatic discount they never
# chose (and, if a seat followed it, enrol them by a charge they did not make);
# 'purchase' on the old plan of an upgrade would credit a full-price holder
# against the promo price they never paid.
#
# FORFEITURE (§1.6) is enforced inside 138, not here: one predicate — the user
# holds any seat row released with reason 'cancelled' — shared byte-for-byte by
# effective_plan_price, claim_early_adopter_seat and early_adopter_status, and it
# beats BOTH a live seat and an open campaign, in BOTH contexts. So a user who
# cancelled and let it stand is quoted the list price everywhere, by one rule in
# one place, and no call site has to remember it. An undo restores the seat AND
# clears the reason, so it leaves no forfeiture behind.
#
# Passing an unknown context RAISES in SQL (22023) rather than returning a price
# — the return value IS the amount charged, so guessing is not an option. Here
# that lands in the except below and degrades to the catalog price, which is why
# the two literals are constants and never string arguments at the call site.
#
# FALLBACK DIRECTION, deliberately: every failure — the function missing because
# 138 is not applied yet, an unknown ``p_context``, a NULL, a non-numeric answer,
# a non-positive value — returns the CATALOG price. That is precisely the
# pre-campaign behaviour, so a backend that lands ahead of its migration keeps
# selling at list price instead of 503-ing every checkout and every renewal. It
# is also the only safe direction: quoting the promo price on a failed read
# would discount everybody, forever, invisibly.
#
# Sync, like every other DB helper here, and therefore always called through
# ``run_db`` from async callers — or directly from code already inside one
# (``_upgrade_credit`` under ``_revalidate_credited_charge``).
PRICE_CONTEXT_PURCHASE = "purchase"
PRICE_CONTEXT_CURRENT = "current"


def _effective_price(
    supabase: SupabaseClient,
    user_id: Optional[str],
    plan_id: Optional[str],
    catalog_price_sar: Any,
    *,
    context: str = PRICE_CONTEXT_PURCHASE,
    at: Optional[datetime] = None,
) -> Decimal:
    """What THIS user pays for THIS plan right now, quantized to 2dp.

    ``context`` is passed explicitly on every call even though the SQL defaults
    it: a default that is only ever right for two of the four call sites is a
    trap, and the wire call is the place the choice should be readable.

    ``at`` (migration 182) moves the live-seat test off ``now()``. Only the
    renewal job passes it — the START of the period being charged for. It
    charges up to 24h before that boundary, so testing the seat at ``now()``
    priced the period that BEGINS on day 90 at the promo rate: four promo
    charges instead of the three §1.3 promises. Every other caller prices the
    term running now and leaves it unset, so its wire call is byte-identical to
    the pre-182 one.
    """
    catalog = q2(catalog_price_sar)
    if not user_id or not plan_id:
        # A purged buyer (117) or an unbound row has no promotional identity to
        # resolve against; the catalog is the only honest answer.
        return catalog
    params: dict[str, Any] = {
        "p_user_id": str(user_id),
        "p_plan_id": str(plan_id),
        "p_context": context,
    }
    if at is not None:
        params["p_at"] = at.isoformat()
    try:
        res = supabase.rpc("effective_plan_price", params).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):                     # RETURNS TABLE shape, defensively
            data = next(iter(data.values()), None)
    except Exception as exc:  # noqa: BLE001 — includes "function does not exist"
        logger.warning(
            "effective_plan_price(context=%s) unavailable for user=%s plan=%s — "
            "falling back to the catalog price %s (pre-campaign behaviour): %s",
            context, user_id, plan_id, catalog, exc,
        )
        return catalog

    price = _dec(data, default="0")
    if data is None or price <= 0:
        logger.error(
            "effective_plan_price(context=%s) returned %r for user=%s plan=%s — "
            "using the catalog price %s instead",
            context, data, user_id, plan_id, catalog,
        )
        return catalog
    return q2(price)


# ── the public campaign flag (GET /payments/early-adopter) ───────────────────
#
# The ONLY thing about the campaign that ever leaves the server: is it open, and
# what are the promo prices. Never a remaining count, never a seat total, never
# a closing date (§1.10, §7). After the campaign closes a visitor simply sees
# the list price, with no explanation.
#
# `pro_plus` (pro_plus_tier_and_downgrade.md §3.1): promo_public_quote() gains a
# pro_plus row once `pro_plus_t1_a` is enabled, and this whitelist is what lets
# it through to the public `promo` / `months` maps. Until then it simply has no
# row and no key appears.
PROMO_PLAN_IDS: tuple[str, ...] = ("basic", "pro", "pro_plus", "max")

# An anonymous marketing page polls this. 30s is short enough that the window in
# which /pricing can show a stale promo is bounded by the frontend's own
# revalidate (60s), and long enough that a crawler cannot turn a public endpoint
# into a query per request.
EARLY_ADOPTER_CACHE_TTL_S = 30.0
_CAMPAIGN_CACHE: Optional[tuple[float, dict]] = None


def _campaign_closed() -> dict:
    """The shape a closed, disabled, or unreadable campaign answers with. It is
    indistinguishable from "there has never been a campaign", which is the
    point."""
    return {"open": False, "promo": {}, "months": {}}


# ── pricing campaigns v2 (migration 192, pricing_campaigns_v2.md) ────────────
#
# ONE READ PRICES A CHECKOUT. ``promo_checkout_price(user, plan)`` answers, in a
# single statement, whether ``early_adopter_campaign.ladder_v2`` is on and — if
# it is — the price to charge, the batch it comes from, its tier and months, and
# the profession group when it is the Pro Tier 1 offer. Checkout calls it ONCE
# and branches on the ``ladder_v2`` it returns, so the flag, the price and the
# batch can never come from three different moments (a batch filling, or the
# flag flipping, between separate reads would otherwise produce a promo-priced
# row with no batch, or a batch stamped on a list-priced row).
#
# FAIL-CLOSED TO A 503, never to the catalog: an unreadable answer may be a v2
# price we cannot see, and charging the list price for it would be wrong in a
# way the customer cannot undo (and charging less would mint nothing). The page
# retries; nothing is written.
class PricingUnavailable(Exception):
    """``promo_checkout_price`` errored or answered something unusable."""


PRICING_UNAVAILABLE_AR = "تعذّر تجهيز الدفع الآن، حاول مرة أخرى بعد قليل"


def _quote_months(value: Any) -> Optional[int]:
    """A batch's ``months`` as a positive int, or None. PostgREST may hand an
    integer column back as ``2`` or a numeric as ``"2.0000"``."""
    if isinstance(value, bool) or value is None:
        return None
    months = _dec(value, default="0")
    if months != months.to_integral_value() or months < 1:
        return None
    return int(months)


def _checkout_price(
    supabase: SupabaseClient,
    user_id: Optional[str],
    plan_id: str,
    *,
    as_new: bool = False,
) -> dict:
    """``promo_checkout_price(user, plan)`` → ``{"ladder_v2": bool, "price_sar":
    Decimal | None, "batch": {batch_id, price_tier, price_sar, months} | None,
    "intro_group": str | None}``. Sync — call through ``run_db``.

    With ``ladder_v2`` false nothing else is read: the caller runs today's path.
    With it true the row IS the sale — the price is charged as-is, the batch and
    the group are stamped as-is. Raises ``PricingUnavailable`` on an RPC error
    or on a row that cannot be charged (no price, a batch without months, …).

    ``as_new`` (migration 226, pro_plus_tier_and_downgrade.md §8 item 2) asks
    for the price this user would pay as a FRESH buyer once the running term
    ends: ``p_as_new => true`` skips promo_quote's "on this plan now" / "lower
    than the current plan" guard and its live-seat block. Only the scheduled
    downgrade passes it (``fresh_purchase_quote``); every checkout leaves it
    off, so the checkout's wire call is byte-identical to the pre-226 one.
    """
    params: dict[str, Any] = {
        "p_user_id": str(user_id) if user_id else None,
        "p_plan_id": str(plan_id),
    }
    if as_new:
        params["p_as_new"] = True
    try:
        res = supabase.rpc("promo_checkout_price", params).execute()
        data = getattr(res, "data", None)
    except Exception as exc:  # noqa: BLE001 — includes 192 not being applied
        raise PricingUnavailable(f"promo_checkout_price failed: {exc}") from exc
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict) or not isinstance(data.get("ladder_v2"), bool):
        raise PricingUnavailable(f"promo_checkout_price returned {data!r}")
    if data["ladder_v2"] is False:
        return {"ladder_v2": False, "price_sar": None, "batch": None, "intro_group": None}

    price = _dec(data.get("price_sar"), default="0")
    if data.get("price_sar") is None or price < MIN_CHARGE_SAR:
        raise PricingUnavailable(f"promo_checkout_price: unusable price in {data!r}")
    batch = None
    if data.get("batch_id"):
        months = _quote_months(data.get("months"))
        try:
            tier = int(data.get("price_tier"))
        except (TypeError, ValueError):
            tier = None
        if months is None or tier not in (1, 2):
            raise PricingUnavailable(f"promo_checkout_price: unusable batch in {data!r}")
        batch = {"batch_id": str(data["batch_id"]), "price_tier": tier,
                 "price_sar": q2(price), "months": months}
    intro_group = data.get("intro_group") or None
    return {"ladder_v2": True, "price_sar": q2(price), "batch": batch,
            "intro_group": str(intro_group) if intro_group else None}


def fresh_purchase_quote(
    supabase: SupabaseClient, user_id: Optional[str], plan: Optional[dict]
) -> dict:
    """What a SCHEDULED DOWNGRADE to ``plan`` charges: the price of buying that
    plan fresh on the day the current term ends (D7,
    pro_plus_tier_and_downgrade.md §1). Sync — call through ``run_db``.

    → ``{"price_sar": Decimal, "list_sar": Decimal, "batch": dict | None,
    "intro_group": str | None}`` — ``batch`` / ``intro_group`` exactly as
    ``_checkout_price`` parses them, so the renewal job stamps a downgrade's
    ledger row the way checkout stamps a purchase (the batch claim then seats
    it, and a Pro Tier 1 offer stays non-refundable).

    ONE helper for every reader on purpose: the settings dialog prices the
    options with it, ``schedule_downgrade`` stores its answer as the PROMISE,
    and the renewal job asks it again at the charge and takes the lower of the
    two (owner 2026-11-20) — so the number the user confirmed is a ceiling.

    * ``ladder_v2`` ON → ``promo_checkout_price(user, plan, p_as_new => true)``:
      the offer if they are eligible for it as a fresh buyer, else list.
    * ``ladder_v2`` OFF (a rollback state) → the LIST price. The flag-off
      purchase price can be a legacy campaign price, and a renewal charge never
      claims a legacy seat — so it would buy one discounted month and then step
      up unannounced. List is the conservative answer, and it is what a fresh
      buyer gets once the legacy campaign is closed (it is, since 192).

    Raises ``PricingUnavailable`` when the plan is not purchasable
    (``price_sar`` NULL — e.g. pro_plus while it ships dark) or the RPC cannot
    price it. Scheduling then answers 503 (no promise it cannot state); the
    renewal job charges the stored promise instead. Neither ever falls back to
    the CURRENT plan's price, which is the one the user asked to stop paying.
    """
    if not plan or plan.get("price_sar") is None or not plan.get("plan_id"):
        raise PricingUnavailable(f"plan not purchasable: {(plan or {}).get('plan_id')!r}")
    list_price = q2(plan["price_sar"])
    pricing = _checkout_price(supabase, user_id, str(plan["plan_id"]), as_new=True)
    if not pricing["ladder_v2"]:
        return {"price_sar": list_price, "list_sar": list_price, "batch": None,
                "intro_group": None}
    return {"price_sar": pricing["price_sar"], "list_sar": list_price,
            "batch": pricing["batch"], "intro_group": pricing["intro_group"]}


# ── yearly pricing + refund rules (239) ──────────────────────────────────────


def normalize_billing_term(value: Any) -> Optional[str]:
    """The requested term: ``'standard'`` for an omitted / empty value (every
    old client), the term itself when known, None for anything else (the caller
    refuses it with the Arabic envelope)."""
    if value is None:
        return BILLING_TERM_STANDARD
    text = str(value).strip().lower()
    if not text:
        return BILLING_TERM_STANDARD
    return text if text in BILLING_TERMS else None


def _is_yearly(row: Optional[dict]) -> bool:
    """A payment row, or a subscription row, on the yearly term. NULL / a
    pre-239 row reads 'standard' — exactly what 239's column DEFAULT says."""
    return str((row or {}).get("billing_term") or BILLING_TERM_STANDARD) == BILLING_TERM_YEARLY


def _is_renewal_row(row: Optional[dict]) -> bool:
    return str((row or {}).get("initiated_by") or INITIATED_BY_USER) == INITIATED_BY_RENEWAL


def yearly_sale_enabled(user_id: Optional[str]) -> bool:
    """Is a NEW yearly term sold to this user (``YEARLY_ENABLED`` +
    ``YEARLY_USERS``)? Off by default; on with an allowlist = those
    ``users.user_id`` only (the test accounts); on with none = everyone.
    Gates the sale only (checkout + ``GET /payments/yearly`` via
    ``_yearly_checkout_price``) — never a renewal of a term already sold.
    Never raises; off on error."""
    try:
        settings = get_settings()
        if not getattr(settings, "YEARLY_ENABLED", False):
            return False
        allowed = {
            u.strip() for u in str(getattr(settings, "YEARLY_USERS", None) or "").split(",")
            if u.strip()
        }
        return not allowed or str(user_id or "") in allowed
    except Exception:  # noqa: BLE001
        return False


def _yearly_checkout_price(
    supabase: SupabaseClient, user_id: Optional[str], plan_id: Optional[str]
) -> Optional[dict]:
    """``yearly_checkout_price(user, plan)`` (239) → ``{"price_sar": Decimal,
    "list_sar": Decimal, "offer": bool, "refund_policy": 'full_30d' | None}``,
    or None when yearly is not on sale for ``plan_id`` (the RPC answers no row:
    ``yearly_price_sar`` NULL, or a plan that has no yearly term). Sync — call
    through ``run_db``.

    The price BEFORE any upgrade credit: the offer while this person has never
    paid (or refunded) an offer purchase of this plan, else the yearly list
    price. ``refund_policy`` is 'full_30d' for an OFFER sale while their
    once-per-person 30-day full refund is unused (242), else None (30 days + fee).

    FAIL-CLOSED, like ``_checkout_price``: an RPC error or an unchargeable
    answer raises ``PricingUnavailable`` (checkout answers 503). Never falls
    back to a catalog price — a yearly sale has no monthly fallback.
    """
    if not plan_id or str(plan_id) not in YEARLY_PLAN_IDS:
        return None
    # Not sold to this user (flag off, or not on the test allowlist): exactly
    # the answer of a plan that is not on sale yearly.
    if not yearly_sale_enabled(user_id):
        return None
    try:
        res = supabase.rpc(
            "yearly_checkout_price",
            {"p_user_id": str(user_id) if user_id else None, "p_plan_id": str(plan_id)},
        ).execute()
        data = getattr(res, "data", None)
    except Exception as exc:  # noqa: BLE001 — includes 239 not being applied
        raise PricingUnavailable(f"yearly_checkout_price failed: {exc}") from exc
    if isinstance(data, list):
        data = data[0] if data else None
    if data is None:
        return None
    if not isinstance(data, dict):
        raise PricingUnavailable(f"yearly_checkout_price returned {data!r}")
    price = _dec(data.get("price_sar"), default="0")
    list_sar = _dec(data.get("list_sar"), default="0")
    if (
        data.get("price_sar") is None
        or data.get("list_sar") is None
        or price < MIN_CHARGE_SAR
        or list_sar < price
    ):
        raise PricingUnavailable(f"yearly_checkout_price: unusable price in {data!r}")
    policy = data.get("refund_policy") or None
    if policy not in (None, REFUND_POLICY_FULL_30D):
        raise PricingUnavailable(f"yearly_checkout_price: unknown refund_policy in {data!r}")
    offer = data.get("offer") is True
    return {
        "price_sar": q2(price),
        "list_sar": q2(list_sar),
        "offer": offer,
        # The full refund is the offer's alone (owner 2026-12-09, 242) — held
        # here too, so a list-price sale can never be stamped full_30d.
        "refund_policy": policy if offer else None,
    }


def normalize_offer_slug(offer: Optional[str]) -> Optional[str]:
    """The ``?offer=`` slug as the campaign table spells it, or None.

    A malformed value is not an error (a hand-edited link must not break the
    checkout): it simply names no campaign and the sale is the ordinary one."""
    if not isinstance(offer, str):
        return None
    slug = offer.strip().lower()
    return slug if OFFER_SLUG_RE.match(slug) else None


def _yearly_campaign_price(
    supabase: SupabaseClient,
    user_id: Optional[str],
    plan_id: Optional[str],
    slug: str,
) -> Optional[dict]:
    """``yearly_campaign_price(user, plan, slug)`` (245) →
    ``{"status": str, "title_ar": str | None, "campaign_id": str | None,
    "quote": dict | None}``, or None when yearly is not sold to this user /
    plan at all (the same gate as ``_yearly_checkout_price``). Sync — call
    through ``run_db``.

    ``quote`` is set only for status "ok" and has ``_yearly_checkout_price``'s
    shape (offer is always true: a campaign sale IS the first-year offer).

    FAIL-CLOSED like the other price reads: an RPC error or an unusable "ok"
    row raises ``PricingUnavailable`` (checkout answers 503) — a recipient who
    opened the message's link is never silently charged the ordinary price.
    """
    if not plan_id or str(plan_id) not in YEARLY_PLAN_IDS:
        return None
    if not yearly_sale_enabled(user_id):
        return None
    try:
        res = supabase.rpc(
            "yearly_campaign_price",
            {
                "p_user_id": str(user_id) if user_id else None,
                "p_plan_id": str(plan_id),
                "p_slug": slug,
            },
        ).execute()
        data = getattr(res, "data", None)
    except Exception as exc:  # noqa: BLE001 — includes 245 not being applied
        raise PricingUnavailable(f"yearly_campaign_price failed: {exc}") from exc
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        raise PricingUnavailable(f"yearly_campaign_price returned {data!r}")
    status = data.get("status")
    if status not in OFFER_CAMPAIGN_STATUSES:
        raise PricingUnavailable(f"yearly_campaign_price: unknown status in {data!r}")
    title = data.get("title_ar") or None
    out: dict = {
        "status": status,
        "title_ar": str(title) if title else None,
        "campaign_id": data.get("campaign_id") or None,
        "quote": None,
    }
    if status != OFFER_CAMPAIGN_OK:
        return out
    price = _dec(data.get("price_sar"), default="0")
    list_sar = _dec(data.get("list_sar"), default="0")
    if (
        data.get("price_sar") is None
        or data.get("list_sar") is None
        or not out["campaign_id"]
        or price < MIN_CHARGE_SAR
        or list_sar < price
        or data.get("offer") is not True
    ):
        raise PricingUnavailable(f"yearly_campaign_price: unusable ok row {data!r}")
    policy = data.get("refund_policy") or None
    if policy not in (None, REFUND_POLICY_FULL_30D):
        raise PricingUnavailable(f"yearly_campaign_price: unknown refund_policy in {data!r}")
    out["quote"] = {
        "price_sar": q2(price),
        "list_sar": q2(list_sar),
        "offer": True,
        "refund_policy": policy,
    }
    return out


def _yearly_full_refund_available(
    supabase: SupabaseClient, user_id: str, exclude_payment_id: Optional[str] = None
) -> bool:
    """``yearly_full_refund_available(user, exclude)`` (239): is this person's
    once-only 30-day full refund on a NEW yearly purchase still unused? Sync.
    RAISES on an unreadable answer — the caller decides what that means (the
    refund route answers 503; the receipts list quotes the standard rule)."""
    params: dict[str, Any] = {"p_user_id": str(user_id)}
    if exclude_payment_id:
        params["p_exclude_payment_id"] = str(exclude_payment_id)
    res = supabase.rpc("yearly_full_refund_available", params).execute()
    data = getattr(res, "data", None)
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict):
        data = next(iter(data.values()), None)
    if not isinstance(data, bool):
        raise ValueError(f"yearly_full_refund_available returned {data!r}")
    return data


def _full_refund_applies(row: Optional[dict], full_refund_available: Optional[bool]) -> bool:
    """Does ``row`` refund at 100 % within 30 days?

    Owner 2026-12-09: the full refund is for the FIRST-YEAR OFFER only. Only a
    NEW purchase (``initiated_by='user'``) stamped ``refund_policy='full_30d'``
    (checkout stamps it on an offer sale, 242) does, and only while the
    person's one full refund is unused — ``full_refund_available`` is
    ``yearly_full_refund_available(user, exclude=this row)``; None (unknown /
    not read) falls back to the fee rule, never to a free one. A RENEWAL never
    does, whatever it is stamped with: it charges the list price."""
    if (row or {}).get("refund_policy") != REFUND_POLICY_FULL_30D:
        return False
    if _is_renewal_row(row):
        return False
    return full_refund_available is True


def _refund_window(row: Optional[dict], full_refund: bool) -> tuple[timedelta, str]:
    """How long ``row`` stays refundable, and the answer once that has passed:
    30 days for a full refund; 30 days too, fee deducted, for any other
    YEARLY charge (owner 2026-12-13, was 7); 24 h for everything else."""
    if full_refund:
        return FULL_REFUND_WINDOW, FULL_REFUND_WINDOW_CLOSED_AR
    if (row or {}).get("billing_term") == BILLING_TERM_YEARLY:
        return YEARLY_REFUND_WINDOW, YEARLY_REFUND_WINDOW_CLOSED_AR
    return REFUND_WINDOW, REFUND_WINDOW_CLOSED_AR


def _needs_full_refund_check(row: Optional[dict]) -> bool:
    """Whether ``_full_refund_applies`` turns on the once-per-person read."""
    return (row or {}).get("refund_policy") == REFUND_POLICY_FULL_30D and not _is_renewal_row(row)


def _extra_points_catalog(supabase: SupabaseClient) -> dict[str, int]:
    """The extra usage a NEW yearly subscription grants per plan — 244's rule,
    ``floor(plans.points_weekly)`` = the weekly limit (pro 100, pro_plus 250,
    max 500; 240 granted half). Display only (GET /payments/yearly); the grant
    itself is decided in SQL. Never raises: an unreadable catalog shows the
    fallback figures."""
    try:
        res = (
            supabase.table("plans")
            .select("plan_id, points_weekly")
            .in_("plan_id", list(YEARLY_PLAN_IDS))
            .execute()
        )
        rows = getattr(res, "data", None) or []
    except Exception as exc:  # noqa: BLE001
        logger.warning("extra points catalog unreadable — showing the launch figures: %s", exc)
        return dict(EXTRA_POINTS_FALLBACK)
    out: dict[str, int] = {}
    for r in rows:
        if not isinstance(r, dict) or r.get("plan_id") not in YEARLY_PLAN_IDS:
            continue
        weekly = _dec(r.get("points_weekly"), default="0")
        if weekly > 0:
            out[str(r["plan_id"])] = int(weekly // 1)
    return {pid: out.get(pid, EXTRA_POINTS_FALLBACK[pid]) for pid in YEARLY_PLAN_IDS}


def _grant_extra_usage(supabase: SupabaseClient, payment_id: str) -> Optional[Decimal]:
    """``grant_extra_usage_for_payment(payment_id)`` (240) → points granted
    (0 = not applicable / already topped up), or None on failure. Sync.

    Idempotent in SQL (one grant per payment), so the verify + webhook double
    run is safe. NEVER raises: the plan is granted and the money is in — a lost
    extra-usage grant is an ops fix (re-run the RPC), never a failed purchase."""
    try:
        res = supabase.rpc(
            "grant_extra_usage_for_payment", {"p_payment_id": str(payment_id)}
        ).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            data = next(iter(data.values()), None)
        points = q2(_dec(data, default="0"))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "grant_extra_usage_for_payment failed for payment=%s (the plan IS "
            "granted; re-run the RPC to grant the extra usage): %s", payment_id, exc,
        )
        try:
            _logfire.error("payment.extra_usage_grant_failed", payment_id=str(payment_id))
        except Exception:  # noqa: BLE001 — telemetry must never touch the money path
            pass
        return None
    logger.info("extra usage granted: payment=%s points=%s", payment_id, points)
    return points


def _void_extra_usage(supabase: SupabaseClient, payment_id: str) -> Optional[int]:
    """``void_extra_usage_for_payment(payment_id)`` (240) → grants voided, or
    None on failure. Sync, idempotent, NEVER raises: the money is already back
    with the customer. A failure is logged loudly — the grant stays spendable
    until an operator re-runs the RPC."""
    try:
        res = supabase.rpc(
            "void_extra_usage_for_payment", {"p_payment_id": str(payment_id)}
        ).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            data = next(iter(data.values()), None)
        voided = int(_dec(data, default="0"))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "void_extra_usage_for_payment failed for payment=%s (refund stands; "
            "the extra-usage grant is NOT voided — re-run the RPC): %s", payment_id, exc,
        )
        try:
            _logfire.error("payment.extra_usage_void_failed", payment_id=str(payment_id))
        except Exception:  # noqa: BLE001
            pass
        return None
    logger.info("extra usage voided on refund: payment=%s grants=%s", payment_id, voided)
    return voided


async def yearly_state(supabase: SupabaseClient, user_id: str) -> dict:
    """``GET /payments/yearly`` — what THIS user would pay for a year, per plan.

    ``plans`` names only the plans on sale yearly (a missing key = not on
    sale, or unreadable right now — the page then shows its static figures and
    checkout re-decides). ``offer`` is false once this person has used the
    first-year offer for that plan (a refunded offer counts as used).
    ``full_refund_available`` is the once-per-person 30-day full refund on a
    new yearly purchase. ``extra_points`` is what a new yearly subscription
    grants (240). Never raises.
    """
    plans_out: dict[str, dict] = {}
    for plan_id in YEARLY_PLAN_IDS:
        try:
            quote = await run_db(_yearly_checkout_price, supabase, user_id, plan_id)
        except PricingUnavailable as exc:
            logger.warning("yearly price unreadable for user=%s plan=%s: %s", user_id, plan_id, exc)
            quote = None
        if quote is not None:
            plans_out[plan_id] = {
                "price_sar": _money(quote["price_sar"]),
                "list_sar": _money(quote["list_sar"]),
                "offer": bool(quote["offer"]),
            }
    try:
        full = await run_db(_yearly_full_refund_available, supabase, user_id, None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("full-refund availability unreadable for user=%s: %s", user_id, exc)
        full = False
    extra_points = await run_db(_extra_points_catalog, supabase)
    return {"plans": plans_out, "full_refund_available": bool(full), "extra_points": extra_points}


def _fetch_public_quote(supabase: SupabaseClient) -> tuple[dict[str, str], dict[str, int]]:
    """``promo_public_quote()`` → ``({plan: "59.90"}, {plan: 2})``.

    Flag-aware in SQL: with ``ladder_v2`` it is the GENERAL quote per plan (Pro
    Tier 2 — Tier 1 is personal — Max's open tier, and Basic's one-time offer
    while it sells); without it, today's
    ``plans.promo_price_sar`` with ``months = promo_days / 30``.

    WHITELISTED, never passed through: only ``plan_id`` / ``price_sar`` /
    ``months`` are read, so a batch id, tier number or seat count the function
    might ever return cannot reach the anonymous page (§1.4-10). Raises on an
    RPC failure; the caller fails closed.
    """
    res = supabase.rpc("promo_public_quote", {}).execute()
    rows = getattr(res, "data", None) or []
    if isinstance(rows, dict):
        rows = [rows]
    promo: dict[str, str] = {}
    months: dict[str, int] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        plan_id = str(row.get("plan_id") or "")
        if plan_id not in PROMO_PLAN_IDS:
            continue
        price = _dec(row.get("price_sar"), default="0")
        n = _quote_months(row.get("months"))
        if price <= 0 or n is None:
            continue                                   # a malformed row says nothing
        promo[plan_id] = f"{q2(price):.2f}"
        months[plan_id] = n
    return promo, months


def _fetch_promo_prices(supabase: SupabaseClient) -> dict[str, str]:
    """``plans.promo_price_sar`` for the three purchasable plans, as 2-dp strings.

    Read through its OWN query rather than widened into ``_fetch_plans``: that
    one is on the live checkout path, and selecting a column that does not exist
    yet answers 42703 for the whole purchase. Here a failure only costs a badge
    on a marketing page.
    """
    res = (
        supabase.table("plans")
        .select("plan_id, promo_price_sar")
        .in_("plan_id", list(PROMO_PLAN_IDS))
        .execute()
    )
    out: dict[str, str] = {}
    for row in getattr(res, "data", None) or []:
        promo = row.get("promo_price_sar")
        if promo is None:
            continue                                   # this plan has no promo
        out[str(row.get("plan_id"))] = f"{q2(promo):.2f}"
    return out


def _read_campaign_state(supabase: SupabaseClient) -> dict:
    """``early_adopter_open()`` + ``promo_public_quote()``, or a closed campaign.

    Fail-CLOSED, the opposite of ``_effective_price``: an unreadable campaign
    shows list prices on a public page, which is always safe, whereas claiming
    a promo we cannot price would advertise a discount the checkout then refuses.

    ``early_adopter_open()`` stays the gate (with ``ladder_v2`` it means "some
    batch is open"), so a closed campaign answers exactly as it always did
    whatever ``promo_public_quote`` would have listed.
    """
    try:
        res = supabase.rpc("early_adopter_open", {}).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            data = next(iter(data.values()), None)
        if not bool(data):
            return _campaign_closed()
        promo, months = _fetch_public_quote(supabase)
    except Exception as exc:  # noqa: BLE001 — includes 138/192 not being applied
        logger.warning(
            "early-adopter campaign state unreadable — answering 'closed': %s", exc
        )
        return _campaign_closed()
    if not promo:
        return _campaign_closed()
    return {"open": True, "promo": promo, "months": months}


async def early_adopter_campaign_state(supabase: SupabaseClient) -> dict:
    """Cached ``{"open", "promo": {plan: "59.90"}, "months": {plan: 2}}`` for the
    public route.

    No count, no batch id, no tier number, no end date — ever (§1.4-10).

    The cache is a module-level tuple with no lock: two concurrent refreshes
    cost one extra query and produce the same answer, and a lock on an anon
    endpoint is a queue waiting to happen. Both branches return a fresh dict —
    a caller must never be able to mutate what the next visitor is served.
    """
    global _CAMPAIGN_CACHE
    now = time.monotonic()
    cached = _CAMPAIGN_CACHE
    if cached is not None and now - cached[0] < EARLY_ADOPTER_CACHE_TTL_S:
        state = cached[1]
    else:
        state = await run_db(_read_campaign_state, supabase)
        _CAMPAIGN_CACHE = (now, state)
    return {
        "open": bool(state.get("open")),
        "promo": dict(state.get("promo") or {}),
        "months": dict(state.get("months") or {}),
    }


# ── عرض الشهر الأول — profession intro offer (profession_intro_offer.md) ─────
#
# Pro at a first-month price set by the user's declared profession (legal 1.99,
# specialist/entrepreneur 9.90 — rows in ``intro_offer_prices``), then the
# early-adopter seat's own 49.90 for months 2–3, then list. Eligibility lives
# ONCE, in SQL (``intro_offer_quote``, migration 183); this module only asks.
#
# Nothing here prices months 2–3: an offer purchase is an ordinary seat-claiming
# pro purchase (``claim_early_adopter_seat`` accepts any amount at or below the
# promo price), so the renewal job's 'current' price already says 49.90 for the
# seat's 90 days. That is also why the offer requires a pro promo price to exist
# at all — no seat price, no months 2–3, no offer.
#
# FAIL-CLOSED, the opposite of ``_effective_price``: an unreadable quote means
# "no offer", and the user is quoted the ordinary price. Advertising 1.99 that
# checkout then cannot honour is the failure to avoid.
#
# The wire never carries the end date or the seat count (§1 rule 9).
#
# With ``ladder_v2`` (192) the offer IS Pro Tier 1 of pricing_campaigns_v2.md:
# one price (19.90) for the batch's months (2, then 1), from the same
# ``promo_checkout_price`` row checkout charges. ``offer_sar`` / ``offer_months``
# state it (NULL with the flag off, so the web keeps today's rendering); the old
# keys stay truthful for old clients (``first_month_sar = then_sar =
# offer_sar``, ``then_months = offer_months − 1``). ``INTRO_OFFER_THEN_MONTHS``
# is the flag-off value only.
INTRO_OFFER_PLAN_ID = "pro"
INTRO_OFFER_THEN_MONTHS = 2


def _intro_offer_quote(
    supabase: SupabaseClient, user_id: Optional[str]
) -> Optional[tuple[str, Decimal]]:
    """``(profession_group, first_month_sar)`` when this user may buy the offer
    right now, else None. Sync — call through ``run_db``."""
    if not user_id:
        return None
    try:
        res = supabase.rpc("intro_offer_quote", {"p_user_id": str(user_id)}).execute()
        rows = getattr(res, "data", None)
    except Exception as exc:  # noqa: BLE001 — includes 183 not being applied
        logger.warning("intro_offer_quote unavailable for user=%s — no offer: %s", user_id, exc)
        return None
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None                                    # zero rows = not eligible
    group = rows[0].get("profession_group")
    price = _dec(rows[0].get("first_month_sar"), default="0")
    if not group:
        return None
    if price < MIN_CHARGE_SAR:
        # 183's CHECK forbids it; a row that slipped past would be a charge
        # Moyasar refuses, so it is no offer rather than a broken checkout.
        logger.error(
            "intro_offer_quote returned %s for group=%s — below the %s minimum, no offer",
            price, group, MIN_CHARGE_SAR,
        )
        return None
    return str(group), q2(price)


def _intro_offer_terms(
    supabase: SupabaseClient, user_id: Optional[str], plan: Optional[dict]
) -> Optional[dict]:
    """TODAY's offer (``ladder_v2`` off) as checkout stamps it and ``GET
    /intro-offer`` states it.

    ``plan`` is the pro catalog row (its ``price_sar`` is the month-4 list
    price). Returns None — never a partial offer — when the user is not
    eligible, when pro has no promo price (no seat ⇒ no months 2–3), or when the
    numbers do not step UP (a misconfigured price row must not be sold).

    ``offer_sar`` / ``offer_months`` are present and NULL: the web treats a
    missing/null ``offer_*`` as the pre-192 backend and keeps today's rendering,
    so the flag-off answer must not look like a v2 one.
    """
    if not plan or plan.get("price_sar") is None:
        return None
    quote = _intro_offer_quote(supabase, user_id)
    if quote is None:
        return None
    group, first = quote
    try:
        then_raw = _fetch_promo_prices(supabase).get(INTRO_OFFER_PLAN_ID)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pro promo price unreadable — no intro offer for user=%s: %s", user_id, exc)
        return None
    if not then_raw:
        return None
    then, list_price = q2(then_raw), q2(plan["price_sar"])
    if not (first < then <= list_price):
        logger.error(
            "intro offer prices do not step up (first=%s then=%s list=%s) for "
            "group=%s — not offering it",
            first, then, list_price, group,
        )
        return None
    return {
        "profession_group": group,
        "first_month_sar": _money(first),
        "then_sar": _money(then),
        "then_months": INTRO_OFFER_THEN_MONTHS,
        "list_sar": _money(list_price),
        "offer_sar": None,
        "offer_months": None,
    }


def _batch_terms(batch: dict, plan: dict) -> dict:
    """A v2 batch sale's schedule, in the shape stamped as ``intro_offer_terms``
    (the v4-tiers disclosure and the claim's frozen terms are read from it).

    The old keys stay TRUTHFUL for clients that predate ``offer_*``: every
    discounted month costs the batch price, so ``first_month_sar = then_sar =
    offer_sar`` and ``then_months = offer_months − 1``.
    """
    price = _money(batch["price_sar"])
    return {
        "first_month_sar": price,
        "then_sar": price,
        "then_months": batch["months"] - 1,
        "list_sar": _money(plan["price_sar"]),
        "offer_sar": price,
        "offer_months": batch["months"],
    }


def _v2_offer(pricing: dict, plan: Optional[dict]) -> Optional[dict]:
    """The Pro Tier 1 offer from ONE ``promo_checkout_price`` row, or None.

    It is the offer exactly when the row names a profession group AND a batch
    (192 sets ``intro_group`` only for Pro Tier 1) — the same row checkout
    charges and stamps, so the popup cannot advertise what checkout would not
    sell.
    """
    if not pricing.get("intro_group") or not pricing.get("batch") or not plan             or plan.get("price_sar") is None:
        return None
    terms = _batch_terms(pricing["batch"], plan)
    if not pricing["batch"]["price_sar"] < q2(plan["price_sar"]):
        logger.error(
            "Pro Tier 1 price %s is not below the list price %s (batch %s)",
            pricing["batch"]["price_sar"], plan["price_sar"], pricing["batch"]["batch_id"],
        )
    return {"profession_group": pricing["intro_group"], **terms}


# ``GET /intro-offer``'s ``reason`` (192 rollout, pricing_campaigns_v2.md §1.3-2):
# a Basic user is never offered Pro Tier 1 while Basic runs; the moment the
# term ends the offer is shown, and the existing popup trigger keys on this.
INTRO_OFFER_REASON_BASIC_ENDED = "basic_ended"


def _basic_ended(subscription: Optional[dict]) -> tuple[Optional[str], Optional[str]]:
    """``("basic_ended", expires_at)`` when the user's most recent plan was
    ``basic`` and it has expired (so nothing is active now), else ``(None, None)``.

    The subscription row keeps the last plan after expiry (the view folds it to
    free at read time), so the raw row IS "the most recent plan".
    """
    if not subscription or subscription.get("plan_id") != "basic":
        return None, None
    expires_at = _parse_ts(subscription.get("expires_at"))
    if expires_at is None or expires_at > _now():
        return None, None
    return INTRO_OFFER_REASON_BASIC_ENDED, expires_at.isoformat()


def _with_offer_reason(terms: dict, subscription: Optional[dict], ladder: bool) -> dict:
    """``terms`` plus ``reason`` / ``basic_ended_at``. Flag off both are null —
    the Basic-ended trigger is a v2 behaviour."""
    reason, ended_at = _basic_ended(subscription) if ladder else (None, None)
    return {**terms, "reason": reason, "basic_ended_at": ended_at}


def _intro_offer_closed() -> dict:
    return {
        "eligible": False,
        "profession_group": None,
        "first_month_sar": None,
        "then_sar": None,
        "then_months": INTRO_OFFER_THEN_MONTHS,
        "list_sar": None,
        "offer_sar": None,
        "offer_months": None,
        "reason": None,
        "basic_ended_at": None,
    }


async def intro_offer_state(supabase: SupabaseClient, user_id: str) -> dict:
    """``GET /payments/intro-offer`` — may THIS user buy the offer, and at what.

    Asks ``promo_checkout_price(user, 'pro')`` — the very read checkout prices
    from — and branches on its ``ladder_v2``: off, today's 183 offer; on, the
    Pro Tier 1 row.

    Never raises: any failure answers "not eligible", which is indistinguishable
    from "the campaign is over" on purpose.
    """
    try:
        pricing = await run_db(_checkout_price, supabase, user_id, INTRO_OFFER_PLAN_ID)
        plans = await run_db(_fetch_plans, supabase, [INTRO_OFFER_PLAN_ID])
        plan = plans.get(INTRO_OFFER_PLAN_ID)
        if pricing["ladder_v2"]:
            terms = _v2_offer(pricing, plan)
            subscription = (
                await run_db(_fetch_subscription, supabase, user_id) if terms else None
            )
        else:
            terms = await run_db(_intro_offer_terms, supabase, user_id, plan)
            subscription = None
    except Exception as exc:  # noqa: BLE001 — PricingUnavailable included
        logger.warning("intro offer state unreadable for user=%s: %s", user_id, exc)
        return _intro_offer_closed()
    if terms is None:
        return _intro_offer_closed()
    return {"eligible": True, **_with_offer_reason(terms, subscription, pricing["ladder_v2"])}


def _fetch_subscription(supabase: SupabaseClient, user_id: str) -> Optional[dict]:
    # limit(1) rather than maybe_single(): PostgREST answers 406 for a
    # single-object request that matches no row, and postgrest-py surfaces that
    # as an exception in some versions. A user with no subscription row must
    # read as "no plan", not as a 500 on the checkout page.
    res = (
        supabase.table("user_subscriptions")
        # NO `status` here: migration 091 DROPPED user_subscriptions.status —
        # it exists only on the user_subscriptions_live VIEW, derived at read
        # time. This code derives `active` from expires_at itself (below) and
        # never needed it; selecting it 42703s the whole checkout.
        # billing_term (239): the yearly-active guard and the yearly upgrade
        # credit read it. ⚠ 239 strictly before deploy.
        # renewal_cancelled_at (255): a store plan's renewal must be OFF before
        # the web sells over it (_app_to_web_start). The column predates 194.
        .select("plan_id, source, started_at, expires_at, billing_term, renewal_cancelled_at")
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _fetch_customer_identity(supabase: SupabaseClient, user_id: str) -> dict:
    """Name + email to stamp onto the payment row at initiation (migration 117).

    Read here rather than resolved at display time because the snapshot must be
    what was true when the money moved: `payment_transactions.user_id` is ON
    DELETE SET NULL, so once a deleted account is purged this row is the only
    thing left that can say whose payment it was. Same stamp-once discipline as
    the VAT split — a later profile edit must not rewrite a settled record.

    limit(1) rather than maybe_single(), for the reason spelled out in
    _fetch_subscription. Returns {} when the row is somehow missing: an
    unidentified receipt is bad, a checkout that 500s on a caller who is already
    authenticated is worse.
    """
    res = (
        supabase.table("users")
        .select("full_name_ar, email")
        .eq("user_id", user_id)
        .limit(1)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else {}


def _insert_transaction(supabase: SupabaseClient, payload: dict) -> dict:
    res = supabase.table("payment_transactions").insert(payload).execute()
    rows = getattr(res, "data", None) or []
    if not rows:
        raise RuntimeError("payment_transactions insert returned no row")
    return rows[0]


def _is_unique_violation(exc: Exception) -> bool:
    """Did this write lose a race on 119's one-open-credited-checkout index?

    postgrest-py raises a generic APIError, so the SQLSTATE is only available as
    text. Matched on both the code and the message because PostgREST's error
    shape has changed between versions and a missed match would turn a
    retryable race into a 503 the user cannot get past.
    """
    text = str(exc).lower()
    return "23505" in text or "duplicate key" in text or "already exists" in text


def _is_undefined_column(exc: Exception) -> bool:
    """Is this "migration 132 is not applied yet" rather than a real failure?

    Only used by ``_expire_open_checkouts``, whose new ``initiated_by`` filter is
    on the LIVE checkout path: a backend deployed ahead of 132 must degrade to
    its pre-132 behaviour, not 503 every purchase. (That degradation is exactly
    correct pre-132, because without the column there are no renewal rows to
    protect.)
    """
    text = str(exc).lower()
    return "42703" in text or "pgrst204" in text or "does not exist" in text


# ``payment_transactions.initiated_by`` (migration 132) — 'user' for a browser
# purchase, 'renewal' for a job-created charge. Named here because BOTH the
# sweep below and renewal_service key on it.
INITIATED_BY_USER = "user"
INITIATED_BY_RENEWAL = "renewal"


def _expire_open_checkouts(supabase: SupabaseClient, user_id: str) -> int:
    """Supersede every open ``initiated`` row of this user (H-4, layer 2).

    Called immediately before a new checkout inserts. One open quote per user is
    the whole point: a discounted row that stays payable while a newer one is
    created is exactly the stockpile primitive — each was priced against the
    same untouched subscription and each would apply the full credit.

    Superseding is SAFE for a payment already in flight: ``_mark_paid_and_grant``
    gates only on ``refunded``, so if money does land on an expired row it is
    still marked paid and still fulfils (subject to the re-derivation below).
    The status is bookkeeping about the QUOTE, never about the money.

    It also costs no receipt number, which matters: 114's trigger is
    ``BEFORE UPDATE OF status`` and this writes ``status``. Its body was read
    live before this was written — it assigns only when ``NEW.status = 'paid'``,
    so the sequential series 117 must keep hole-free is untouched. Anything that
    widens that trigger has to revisit this call.

    ⚠ **RENEWAL ROWS ARE EXCLUDED** (auto-renewal plan §7). A renewal charge
    opens an ``initiated`` row too, and it is emphatically NOT a competing quote
    — nobody is looking at a page, there is no credit to stockpile, and the row
    is mid-flight against Moyasar. Without the ``initiated_by = 'user'`` filter,
    a subscriber who happens to open ``/pay`` during their renewal window
    silently supersedes their own renewal row; the charge then lands on an
    ``expired`` row and the DB-level idempotency key is spent, so the next tick
    skips them and the subscription lapses despite a working card. The user
    would have caused it and could never explain it.

    The filter degrades safely if this backend is somehow deployed ahead of 132:
    an undefined column falls back to the pre-132 unfiltered sweep, which is
    correct then — no ``initiated_by`` column means no renewal rows exist.
    """
    patch = {"status": STATUS_EXPIRED, "updated_at": _now_iso()}
    try:
        res = (
            supabase.table("payment_transactions")
            .update(patch)
            .eq("user_id", user_id)
            .eq("status", "initiated")
            .eq("initiated_by", INITIATED_BY_USER)
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        if not _is_undefined_column(exc):
            raise
        logger.warning(
            "supersede: payment_transactions.initiated_by is missing (migration "
            "132 unapplied) — falling back to the pre-132 unfiltered sweep. That "
            "is safe only because no renewal rows can exist without the column."
        )
        res = (
            supabase.table("payment_transactions")
            .update(patch)
            .eq("user_id", user_id)
            .eq("status", "initiated")
            .execute()
        )
    return len(getattr(res, "data", None) or [])


def _get_transaction(supabase: SupabaseClient, payment_id: str) -> Optional[dict]:
    res = (
        supabase.table("payment_transactions")
        .select(_TXN_COLUMNS)
        .eq("payment_id", payment_id)
        .limit(1)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _get_transaction_by_ref(supabase: SupabaseClient, provider_ref: str) -> Optional[dict]:
    res = (
        supabase.table("payment_transactions")
        .select(_TXN_COLUMNS)
        .eq("provider", PROVIDER)
        .eq("provider_ref", provider_ref)
        .limit(1)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _locate_transaction(supabase: SupabaseClient, fetched: dict) -> Optional[dict]:
    """Our row for a fetched Moyasar payment.

    ``metadata.payment_id`` first (what the form was told to carry), falling
    back to ``UNIQUE(provider, provider_ref)`` for a payment we already stamped.
    Both are our own identifiers — the caller-supplied ``?id=`` never selects a
    row on its own.
    """
    metadata = fetched.get("metadata")
    if isinstance(metadata, dict):
        candidate = metadata.get("payment_id")
        if candidate and _is_uuid(candidate):
            row = _get_transaction(supabase, str(candidate))
            if row and _is_moyasar_row(row):
                return row
            if row:
                # A Moyasar payment naming a store row (Phase 4b) must never
                # settle it: that would mark it paid (a receipt_no) and grant.
                logger.warning(
                    "Moyasar payment %s names payment=%s, a %r row — not ours",
                    fetched.get("id"), candidate, row.get("provider"),
                )
    ref = fetched.get("id")
    if ref and _is_uuid(ref):
        return _get_transaction_by_ref(supabase, str(ref))
    return None


def _update_transaction(supabase: SupabaseClient, payment_id: str, patch: dict) -> Optional[dict]:
    patch = {**patch, "updated_at": _now_iso()}
    res = (
        supabase.table("payment_transactions")
        .update(patch)
        .eq("payment_id", payment_id)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _grant_plan(supabase: SupabaseClient, user_id: str, plan_id: str, payment_id: str) -> Optional[dict]:
    """``grant_plan(user, plan, 'payment', payment_id)`` — the ONE grant path.

    Idempotent by construction: the RPC returns early when ``fulfilled_at`` is
    already stamped, so the second confirmation path is a no-op.
    """
    res = supabase.rpc(
        "grant_plan",
        {
            "p_user_id": user_id,
            "p_plan_id": plan_id,
            "p_source": "payment",
            "p_payment_id": payment_id,
        },
    ).execute()
    rows = getattr(res, "data", None) or []
    return rows[0] if rows else None


def _stamp_prior_snapshot(supabase: SupabaseClient, payment_id: str) -> Optional[str]:
    """``stamp_payment_prior_snapshot(payment_id)`` (migration 113).

    Records the subscription this payment is about to replace
    (``prior_plan_id`` / ``prior_expires_at``) so an upgrade refund can RESTORE
    the old plan instead of leaving the user with nothing. **Must run before
    ``grant_plan``** — grant_plan overwrites the very row being snapshotted.

    Called unconditionally on every paid path: the RPC self-guards (no-op once
    ``fulfilled_at`` is set or the snapshot already exists, NULL prior for
    same-plan / locked / no-subscription cases), so there is no condition for
    this module to get wrong.

    Never raises into the caller. A failed snapshot costs the ability to restore
    on refund; failing the GRANT over it would cost the user the plan they just
    paid for. Logged at ERROR so it is visible.
    """
    try:
        res = supabase.rpc(
            "stamp_payment_prior_snapshot", {"p_payment_id": payment_id}
        ).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        if isinstance(data, dict):
            return str(data.get("prior_plan_id") or "") or None
        return None
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "stamp_payment_prior_snapshot failed for payment=%s (grant proceeds; "
            "an upgrade refund will revoke instead of restore): %s",
            payment_id, exc,
        )
        return None


def _stamp_usage_reset(supabase: SupabaseClient, payment_id: str) -> None:
    """``stamp_usage_reset(payment_id)`` (migration 131, widened by 137).

    Zeroes everything the user has already consumed this cycle — points, OCR
    pages AND library unlocks — by stamping ``user_subscriptions.usage_reset_at``
    from the payment's ``paid_at``. The windows then count only what happened
    after it. The clocks are untouched: the session still expires at its original
    boundary, the user just walks in with 0 spent.

    **Runs AFTER ``grant_plan``**, deliberately: a reset that fails must never
    cost the customer the plan they paid for. The reverse order would put a
    convenience feature in front of the money path.

    **ANY paid purchase resets** — upgrade, renewal, or re-purchase after a
    lapse. 131 originally fired only on a rank increase; on 2026-08-16 that left
    a customer who paid twice in eight minutes still blocked, because a lapsed
    subscription made her purchase read as a downgrade and a plain renewal never
    qualified at all. 137 removed the price comparison, so there is no longer any
    decision for Python to duplicate — this call is unconditional and the RPC
    self-guards on ``paid_at``.

    Never raises into the caller, and tolerates the RPC not existing yet: the
    worst case is a user who keeps their pre-purchase usage until the window
    rolls off on its own, which is simply the pre-131 behaviour.
    """
    try:
        supabase.rpc("stamp_usage_reset", {"p_payment_id": payment_id}).execute()
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "stamp_usage_reset failed for payment=%s (plan IS granted; the user "
            "keeps their pre-upgrade usage until the window rolls off): %s",
            payment_id, exc,
        )


# Every `action` revoke_plan_grant can return where the term WAS dealt with.
# Anything else (payment_not_found, or an exception) means it was not.
REVOKE_ACTIONS_OK = frozenset(
    {
        "already_revoked",   # webhook retry after the self-serve refund
        "not_fulfilled",     # paid but never granted — nothing to take back
        "no_subscription",
        "restored",          # prorated upgrade rolled back to the prior plan
        "subtracted",
        "no_expiry",
    }
)

# `plan_switched` used to sit in the set above and log at INFO. It is not an
# error — the RPC is right to leave a plan the user still pays for alone — but
# it is not a success either: money went back and the entitlement STANDS. That
# silence is half of M-1. Self-serve refunds can no longer reach it (the LIFO
# guard in refund_payment refuses first), so anything landing here now is a
# dashboard-side or provider-side refund that needs a human.
REVOKE_ACTIONS_ATTENTION = frozenset({"plan_switched"})


def _revoke_plan_grant(supabase: SupabaseClient, payment_id: str) -> str:
    """``revoke_plan_grant(payment_id)`` (migration 113) — the mirror of grant_plan.

    Returns the RPC's ``action`` (see ``REVOKE_ACTIONS_OK``), or ``'error'``.
    The row MUST already be ``status='refunded'`` — the RPC raises
    ``payment_not_refunded`` otherwise — so every caller stamps the status
    first. Best-effort: the money is already back with the customer, so a
    failure here is an ops incident to log loudly, not a reason to fail the
    user's request.
    """
    try:
        res = supabase.rpc("revoke_plan_grant", {"p_payment_id": payment_id}).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        action = str((data or {}).get("action") or "unknown") if isinstance(data, dict) else "unknown"
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "revoke_plan_grant failed for payment=%s (refund stands, plan NOT "
            "revoked — manual fix required): %s",
            payment_id, exc,
        )
        return "error"

    if action in REVOKE_ACTIONS_ATTENTION:
        logger.error(
            "revoke_plan_grant: payment=%s action=%s — MONEY RETURNED AND THE "
            "ENTITLEMENT STANDS. The refunded payment's plan was superseded by a "
            "later purchase, so the RPC correctly left the current plan alone; the "
            "credit that purchase consumed is NOT clawed back automatically. "
            "Reconcile by hand (M-1).",
            payment_id, action,
        )
    elif action not in REVOKE_ACTIONS_OK:
        logger.error(
            "revoke_plan_grant returned action=%s for payment=%s — term not revoked",
            action, payment_id,
        )
    else:
        logger.info("revoke_plan_grant: payment=%s action=%s", payment_id, action)
    return action


def _list_transactions(supabase: SupabaseClient, user_id: str) -> list[dict]:
    # OUR rows only — Moyasar and Tamara (247). /history is our receipts list,
    # and the store owns its own receipts and refunds (Phase 4b). The M-1
    # sibling scan reads the same window, which is right — a store row never
    # carries an upgrade credit, and a Tamara row can be superseded like any.
    res = (
        supabase.table("payment_transactions")
        .select(_TXN_COLUMNS)
        .eq("user_id", user_id)
        .in_("provider", list(OWN_PROVIDERS))
        .order("created_at", desc=True)
        .limit(HISTORY_LIMIT)
        .execute()
    )
    return getattr(res, "data", None) or []


def _is_superseded(row: dict, siblings: list[dict]) -> bool:
    """Has a LATER purchase already spent this payment's value as a credit? (M-1)

    ``revoke_plan_grant`` deliberately no-ops (``plan_switched``) when the
    subscription no longer holds the refunded payment's plan — subtracting days
    there would eat a plan the user still pays for. Correct in isolation, and
    the whole exploit: buy basic → upgrade pro (credit 49.90) → upgrade max
    (credit 89.90) = 289.90 paid, then refund the basic and the pro. Both
    no-op, 85.90 comes back, and a 289.90 `max` term stands for 204.00. (The
    2026-08 catalog — basic 49.90, pro 89.90, max 289.90 — kept as found.)

    The credit only ever came from a term an EARLIER payment funded, so the
    ladder is a stack and it has to unwind from the top. This predicate names
    the rung that is not on top yet: some later payment of the caller's is
    still standing (paid, granted, not revoked) and carries a credit.

    Pure and sibling-driven so /history and /refund cannot disagree about which
    button they show and which one they honour.
    """
    anchor = _parse_ts(row.get("created_at"))
    if anchor is None:
        return False
    for other in siblings:
        if other.get("payment_id") == row.get("payment_id"):
            continue
        if other.get("status") != "paid":
            continue                                   # refunded/failed: spent nothing
        if _dec(other.get("upgrade_credit_sar")) <= 0:
            continue                                   # full price — consumed no credit
        if not other.get("fulfilled_at") or other.get("revoked_at"):
            continue                                   # never granted, or already unwound
        created = _parse_ts(other.get("created_at"))
        if created is not None and created > anchor:
            return True
    return False


def _find_superseding_payment(
    supabase: SupabaseClient, user_id: str, row: dict
) -> Optional[dict]:
    """The caller's later credited payment that consumed ``row``, if any (M-1).

    Filtered in Python off the same 50-row window /history reads rather than as
    a PostgREST numeric predicate — one query, one predicate, no chance of the
    refund guard and the ``refundable`` flag drifting apart.
    """
    siblings = _list_transactions(supabase, user_id)
    if not _is_superseded(row, siblings):
        return None
    anchor = _parse_ts(row.get("created_at"))
    for other in siblings:                             # newest first
        if other.get("payment_id") == row.get("payment_id"):
            continue
        if (
            other.get("status") == "paid"
            and _dec(other.get("upgrade_credit_sar")) > 0
            and other.get("fulfilled_at")
            and not other.get("revoked_at")
        ):
            created = _parse_ts(other.get("created_at"))
            if anchor is not None and created is not None and created > anchor:
                return other
    return None


# ═══════════════════════════════════════════════════════════════════════════
# 5. Serialization
# ═══════════════════════════════════════════════════════════════════════════


def _is_basic_offer_sale(row: dict) -> bool:
    """A Basic purchase at the offer price (204). Only a batch sale stamps
    ``promo_batch_id``, so a list-priced Basic purchase is not one and keeps the
    24h refund."""
    return (
        row.get("plan_id") == subscription_service.BASIC_OFFER_PLAN_ID
        and bool(row.get("promo_batch_id"))
    )


def _is_non_refundable(row: dict) -> bool:
    """The self-serve refund is off for the profession offer's first month and
    for a Basic offer sale. Both are decided from what is stamped on the row."""
    return bool(row.get("intro_offer_group")) or _is_basic_offer_sale(row)


def transaction_summary(
    row: dict,
    plan_name_ar: Optional[str] = None,
    *,
    superseded: bool = False,
    full_refund_available: Optional[bool] = None,
) -> dict:
    """The receipt shape returned by /history and /{id}/refund.

    ``refundable`` is computed here so the Settings receipts list has one
    boolean to render a button from, instead of re-deriving the 24h rule in the
    browser (where the clock is the user's).

    ``superseded`` (M-1) is passed in rather than derived, because it is the one
    input this row cannot see: it depends on the caller's OTHER payments. It
    only ever turns ``refundable`` off — /history and /refund must agree, and a
    button that always 409s is worse than no button.

    ``full_refund_available`` (239) — ``yearly_full_refund_available`` for the
    caller, read once by the caller. A ``refund_policy='full_30d'`` row (a
    first-year offer purchase) is refundable for 30 days at the FULL amount
    with no fee while that is true; None (not read) quotes the fee rule
    (``_full_refund_applies``). Any other yearly row: 30 days, fee deducted.
    """
    paid_at = _parse_ts(row.get("paid_at"))
    full_refund = _full_refund_applies(row, full_refund_available)
    window, _closed = _refund_window(row, full_refund)
    deadline = paid_at + window if paid_at else None
    # عرض الشهر الأول: the first month is non-refundable (owner, 2026-10-21) —
    # and at 1.99 the refund fee alone exceeds the charge. Renewals of the same
    # subscription never carry the group, so they keep the normal 24h refund.
    # Basic's offer price is non-refundable too (owner, 2026-11-01).
    non_refundable = _is_non_refundable(row)
    refundable = bool(
        row.get("status") == "paid"
        and deadline
        and _now() <= deadline
        and row.get("provider_ref")
        and not superseded
        and not non_refundable
    )
    fee_halalas = 0 if full_refund else _refund_fee_halalas(row)
    return {
        "payment_id": row.get("payment_id"),
        "plan_id": row.get("plan_id"),
        "plan_name_ar": plan_name_ar,
        "status": row.get("status"),
        "currency": row.get("currency") or CURRENCY,
        "amount_sar": _money(row.get("amount_sar")),
        "amount_halalas": to_halalas(row.get("amount_sar")),
        "vat_amount_sar": _money(row.get("vat_amount_sar")),
        "net_amount_sar": _money(row.get("net_amount_sar")),
        "upgrade_credit_sar": _money(row.get("upgrade_credit_sar") or 0),
        "refund_fee_sar": _money(row.get("refund_fee_sar")),
        "refunded_amount_sar": _money(row.get("refunded_amount_sar")),
        "provider": row.get("provider"),
        "created_at": row.get("created_at"),
        "paid_at": row.get("paid_at"),
        "fulfilled_at": row.get("fulfilled_at"),
        "updated_at": row.get("updated_at"),
        "refundable": refundable,
        # Why the button is missing on a row that is otherwise inside its
        # window: a later upgrade already spent this payment's value, so the
        # stack has to unwind from the top first (M-1).
        "superseded": superseded,
        # The third reason `refundable` is false: an offer-priced purchase.
        # Its own field so the receipts list can say WHY, not just hide a button.
        "non_refundable": non_refundable,
        "refund_deadline": deadline.isoformat() if deadline else None,
        # What a refund WOULD cost and return, quoted per-payment so the
        # confirm dialog shows the true numbers instead of a guessed flat fee
        # (the deduction is provider-fee-dependent — see _refund_fee_halalas).
        # Only meaningful while `refundable`; null afterwards so the UI cannot
        # display a stale quote next to an already-refunded row.
        "refund_quote_fee_sar": (
            _money(Decimal(fee_halalas) / Decimal(100)) if refundable else None
        ),
        "refund_quote_amount_sar": (
            _money(
                (Decimal(to_halalas(row.get("amount_sar")) - fee_halalas))
                / Decimal(100)
            )
            if refundable
            else None
        ),
        # 239 — ADDITIVE. The term this payment bought ('standard' | 'yearly'),
        # its stamped refund policy ('full_30d' | null), and whether THIS row
        # refunds in full (30 days, no fee) — false for a full_30d purchase once
        # the person's one full refund is used, and for every renewal (242: a
        # yearly row that is not full refunds for 30 days, fee deducted).
        "billing_term": row.get("billing_term") or BILLING_TERM_STANDARD,
        "refund_policy": row.get("refund_policy"),
        "full_refund": full_refund,
        # 255 — ADDITIVE. Set while this paid plan waits for an App Store /
        # Google Play plan to end: when it starts. Null once it has started.
        "starts_at": (
            row.get("deferred_until")
            if row.get("status") == "paid" and not row.get("fulfilled_at")
            else None
        ),
    }


# ═══════════════════════════════════════════════════════════════════════════
# 6. Checkout
# ═══════════════════════════════════════════════════════════════════════════


def _plan_rank(plan_id: Optional[str]) -> Optional[int]:
    return PLAN_RANK.get(plan_id or "")


# ``payment_transactions.credit_basis`` (192 V6): what the old term was valued
# at when THIS row's credit was computed. Stamped at checkout on every credited
# row and read back by ``_revalidate_credited_charge`` — never the live flag, so
# a flip between quote and settlement cannot change the arithmetic the customer
# was quoted. NULL (every pre-192 row) = 'price'.
CREDIT_BASIS_PRICE = "price"   # the old term's effective 'current' price (pre-v2)
CREDIT_BASIS_CASH = "cash"     # the cash of the payment funding it (§1.4-8)


# How many of the user's newest paid rows for the running plan are inspected for
# the one funding the term. Renewals, re-purchases and refunds of that plan are
# all a handful of rows; the first standing one wins.
FUNDING_LOOKBACK = 10


def _funding_payment_cash(
    supabase: SupabaseClient,
    user_id: Optional[str],
    plan_id: Optional[str],
    *,
    billing_term: Optional[str] = None,
) -> Optional[Decimal]:
    """The CASH (``amount_sar``) of the payment funding the user's running
    ``plan_id`` term, or None when it cannot be found. Sync.

    "Funding" = the newest row of that plan that is ``paid``, was GRANTED
    (``fulfilled_at``) and was never unwound (``revoked_at`` NULL). That is the
    purchase or renewal whose grant the current term stands on: a same-plan
    re-purchase stacks onto it (and is newer), a refund revokes it (and the
    restored term stands on an older row again), a held grant never fulfilled.

    Cash, not price, deliberately (pricing_campaigns_v2.md §1.4-8): someone who
    paid 19.90 is credited a share of 19.90; someone whose own purchase was
    already discounted by a credit is credited a share of what they actually
    paid for that term, which is what makes credits impossible to chain.

    Our rows only — Moyasar and Tamara (Phase 4b, 247): this values a WEB term
    for the upgrade credit. A store row's cash was never ours to credit. (The
    store side's web → app crossover reads its own, Moyasar-only query.)

    ``billing_term`` (239): only rows of that term count. A YEARLY running term
    is valued at the yearly payment funding it — never at a monthly row of the
    same plan that it stacked onto. Unset (every pre-239 caller) = any row,
    and the query is byte-identical to the pre-239 one.
    """
    if not user_id or not plan_id:
        return None
    columns = "payment_id, amount_sar, status, paid_at, fulfilled_at, revoked_at"
    if billing_term:
        columns += ", billing_term"
    res = (
        supabase.table("payment_transactions")
        .select(columns)
        .eq("user_id", str(user_id))
        .eq("plan_id", str(plan_id))
        # Ours: Moyasar and Tamara (247) — a yearly term bought through Tamara
        # is valued at the cash it was sold for, like a card purchase.
        .in_("provider", list(OWN_PROVIDERS))
        .eq("status", "paid")
        .order("paid_at", desc=True)
        .limit(FUNDING_LOOKBACK)
        .execute()
    )
    rows = [
        r for r in (getattr(res, "data", None) or [])
        if isinstance(r, dict)
        and r.get("fulfilled_at")
        and not r.get("revoked_at")
        and r.get("amount_sar") is not None
        and (
            not billing_term
            or str(r.get("billing_term") or BILLING_TERM_STANDARD) == billing_term
        )
    ]
    if not rows:
        return None
    # Newest by paid_at, decided here rather than trusted to the ORDER BY:
    # PostgreSQL sorts NULLs FIRST on DESC.
    newest = max(rows, key=lambda r: _parse_ts(r.get("paid_at")) or datetime.min.replace(tzinfo=timezone.utc))
    return q2(newest["amount_sar"])


def _upgrade_credit(
    supabase: SupabaseClient,
    user_id: Optional[str],
    *,
    new_plan_id: str,
    new_price: Decimal,
    subscription: Optional[dict],
    plans: dict[str, dict],
    at: datetime,
    basis: str = CREDIT_BASIS_PRICE,
    new_term: Optional[str] = None,
) -> Decimal:
    """Prorated credit owed for replacing ``subscription`` with ``new_plan_id``.

    ONE implementation, deliberately, because it is called TWICE with different
    clocks: once by ``create_checkout`` to price the row, and once by
    ``_revalidate_credited_charge`` to re-derive that same price from live state
    before the plan is granted. Two copies of this arithmetic would drift, and
    the drift would be a discount. That is also why the old plan's price is
    resolved HERE and not by either caller.

    Credit is owed ONLY for a still-running plan the user actually PAID for. A
    code/marketing/manual grant earns nothing — otherwise a promo code becomes a
    cash discount. A same-plan re-purchase earns nothing either: ``grant_plan``
    stacks the days, so the user keeps that value rather than being refunded it.

    ``at`` is the moment the credit is measured from. Passing the quote's
    ``created_at`` at fulfilment is what keeps ordinary time decay between
    checkout and payment from reading as a state change.

    SYNC and DB-touching (``_effective_price``), so async callers must reach it
    through ``run_db``.

    ``basis`` (192, pricing_campaigns_v2.md §1.4-8): ``'cash'`` values the old
    term at the CASH of the payment that funded it (``_funding_payment_cash``)
    instead of its effective 'current' price (``'price'``, the pre-v2 rule).
    The ratio, the one-period clamp and the 1.00 floor are unchanged. Checkout
    chooses it and STAMPS it on the row; the fulfilment re-derivation reads the
    stamp, so both ends always use one basis.

    A YEARLY running term (239, ``subscription['billing_term'] == 'yearly'``)
    is measured against ITS term: the period is 365 days (not the plan's
    ``duration_days``) and the old price is ALWAYS the cash of the yearly
    payment funding it — whatever ``basis`` says, because the monthly
    'current' price over 365 days would be a fraction of what was paid. No
    yearly funding row (unreachable: yearly is only ever bought here) credits
    NOTHING rather than guess — the 30-day full refund covers the customer.

    ``new_term`` (243, owner 2026-12-09): a YEARLY purchase over a running
    MONTHLY term is credited on the SAME plan too. The year starts the day it
    is paid — grant_plan switches instead of stacking exactly when the row
    carries this credit — so the unused part of the month comes off its
    price. Unset / standard = the pre-243 rule (same plan earns nothing, the
    days stack).
    """
    current_plan_id = (subscription or {}).get("plan_id")
    expires_at = _parse_ts((subscription or {}).get("expires_at"))
    yearly_term = _is_yearly(subscription)
    # 243 (owner 2026-12-09): month → year is credited on the SAME plan too.
    month_to_year = normalize_billing_term(new_term) == BILLING_TERM_YEARLY and not yearly_term
    if not (
        subscription
        and current_plan_id
        and (subscription or {}).get("source") == "payment"
        and (current_plan_id != new_plan_id or month_to_year)
        and expires_at is not None
        and expires_at > at
    ):
        return Decimal("0.00")

    old_plan = plans.get(current_plan_id) or {}
    if yearly_term:
        duration_days: Any = YEARLY_TERM_DAYS
        basis = CREDIT_BASIS_CASH
    else:
        duration_days = old_plan.get("duration_days")
        if not duration_days or old_plan.get("price_sar") is None:
            return Decimal("0.00")

    # THE OLD PLAN IS CREDITED AT WHAT THIS USER IS PAYING FOR IT — context
    # 'current', never 'purchase' (early_adopters.md §4, "the two traps").
    #
    # Reading ``price_sar`` credits an early adopter who paid 49.90 for pro with
    # the 89.90 LIST price when they upgrade to max: more than they ever paid,
    # which is the H-4 class of bug arriving through a new door. Reading
    # 'purchase' would produce the mirror of it — a FULL-price holder upgrading
    # while the campaign is open would be credited against a promo price they
    # never paid, and be short-changed.
    #
    # 'current' answers both by construction, because it asks the only question
    # that matters here: what does this user's RUNNING TERM cost? A seat holder
    # inside their window → 49.90. Everyone else, campaign open or not → 89.90.
    # It also self-corrects after day 90, when the seat holder genuinely is
    # paying 89.90.
    #
    # The plan being BOUGHT keeps 'purchase' (the caller resolved it) — that one
    # is a decision being made now, and it is the purchase that may claim a seat.
    #
    # basis 'cash' (v2): what the user ACTUALLY PAID for the running term. A
    # missing funding row (purged ledger, hand-made grant) falls back to the
    # 'current' price — today's rule, so the fallback can never credit more
    # than the pre-v2 code did. Both ends fall back identically.
    old_price: Optional[Decimal] = None
    if basis == CREDIT_BASIS_CASH:
        try:
            old_price = _funding_payment_cash(
                supabase, user_id, current_plan_id,
                billing_term=BILLING_TERM_YEARLY if yearly_term else None,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "funding payment unreadable for user=%s plan=%s — crediting at the "
                "'current' price instead: %s", user_id, current_plan_id, exc,
            )
            old_price = None
        if old_price is None and yearly_term:
            logger.error(
                "no yearly funding payment found for user=%s plan=%s — the yearly "
                "term earns NO credit (never guessed from the monthly price)",
                user_id, current_plan_id,
            )
            return Decimal("0.00")
        if old_price is None:
            logger.warning(
                "no funding payment found for user=%s plan=%s — crediting at the "
                "'current' price (pre-v2 rule)", user_id, current_plan_id,
            )
    if old_price is None:
        old_price = _effective_price(
            supabase,
            user_id,
            current_plan_id,
            old_plan.get("price_sar"),
            context=PRICE_CONTEXT_CURRENT,
        )

    remaining_days = Decimal(str((expires_at - at).total_seconds())) / Decimal(86400)
    # CLAMP TO ONE PERIOD (H-4). Same-plan purchases STACK — grant_plan adds
    # duration_days onto a live expiry — so remaining_days is unbounded: pro
    # bought 3× left 90 days against a 30-day period, a ratio of 3, a credit of
    # 269.70 for a plan that costs 89.90, and a 1.00 SAR `max`. A term is only
    # ever worth what one period of it costs.
    ratio = min(remaining_days / Decimal(str(duration_days)), Decimal("1"))
    credit = q2(ratio * _dec(old_price))

    # Never negative, and never so large that the charge falls under Moyasar's
    # 1.00 SAR minimum. With the ratio clamped and downgrades blocked the
    # ceiling cannot bind on today's catalog (the largest credit is one period
    # of the plan just below: pro 94.90 < pro_plus 149.90, pro_plus 149.90 <
    # max 219.90; and the one downgrade sold, month → a lower YEAR (243), is
    # at most one month of max against a year of pro) — but it BOUND before
    # the clamp existed (that is the 1.00 SAR
    # `max` above), so it stays as the second wall rather than as a comment
    # claiming it is idle.
    ceiling = new_price - MIN_CHARGE_SAR
    return max(Decimal("0.00"), min(credit, ceiling if ceiling > 0 else Decimal("0.00")))


# ═══════════════════════════════════════════════════════════════════════════
# 6a. App → web switch (255, owner 2026-12-19)
#
# An App Store / Google Play subscriber may buy on the web once THEY have
# turned the store renewal off: Apple gives developers no way to stop a
# renewal, so only the user can. Nothing is refunded on either side. The web
# plan waits — ``paid`` + ``fulfilled_at`` NULL + ``deferred_until`` = the
# store plan's end as quoted — and starts then (``activate_due_deferred_
# payments``, every 5 minutes, and the store reconcile when the app plan
# ends), at once if the app plan ends earlier (a store refund), or at payment
# when that lands after the date. If the user turns the store renewal back on
# after paying, the web plan STILL starts on the promised date and an app push
# tells them they are paying twice. One waiting plan per user.
# ═══════════════════════════════════════════════════════════════════════════


def _deferred_start(row: Optional[dict]) -> Optional[datetime]:
    """The promised start stamped at checkout (255), or None."""
    return _parse_ts((row or {}).get("deferred_until"))


def _plan_running(sub: Optional[dict]) -> bool:
    """A paid / granted plan with an end date still ahead."""
    if not sub or not sub.get("plan_id") or sub.get("plan_id") == "free":
        return False
    expires = _parse_ts(sub.get("expires_at"))
    return expires is not None and expires > _now()


def _should_wait(starts: datetime, current: Optional[dict]) -> bool:
    """Does a waiting web plan keep waiting? Only while BOTH hold: the promised
    date is still ahead and the plan it follows still runs. Either one false →
    it starts now (the app plan ended early, or the date has come — even if the
    store renewed it after all: the promised date wins, owner 2026-12-19)."""
    return _now() < starts and _plan_running(current)


def _waiting_rows(supabase: SupabaseClient, user_id: Optional[str] = None) -> list[dict]:
    """Our own paid, unfulfilled rows that carry ``deferred_until`` — the web
    plans waiting to start. 119's ``idx_payment_paid_unfulfilled`` keeps the
    base query to a handful of rows; the deferred filter runs here."""
    query = (
        supabase.table("payment_transactions")
        .select(_TXN_COLUMNS)
        .eq("status", "paid")
        .is_("fulfilled_at", "null")
    )
    if user_id is not None:
        query = query.eq("user_id", user_id)
    res = query.limit(500).execute()
    rows = getattr(res, "data", None) or []
    return [
        r for r in rows
        if r.get("deferred_until") and r.get("user_id") and r.get("provider") in OWN_PROVIDERS
    ]


def fetch_upcoming_payment(supabase: SupabaseClient, user_id: str) -> Optional[dict]:
    """The user's web plan waiting to start (255), earliest first, or None.
    SYNC — run through ``run_db``. ``GET /subscription`` shows it."""
    rows = _waiting_rows(supabase, user_id)
    rows.sort(key=lambda r: str(r.get("deferred_until") or ""))
    return rows[0] if rows else None


def has_moved_to_web(supabase: SupabaseClient, user_id: str) -> bool:
    """Did this user buy a web plan during an app plan (a paid row with
    ``deferred_until``, waiting or started)? The store reconcile asks before
    letting a store sale replace a running web plan (255). SYNC — run_db."""
    res = (
        supabase.table("payment_transactions")
        .select("payment_id, provider, deferred_until")
        .eq("user_id", user_id)
        .eq("status", "paid")
        .limit(500)
        .execute()
    )
    rows = getattr(res, "data", None) or []
    return any(r.get("deferred_until") and r.get("provider") in OWN_PROVIDERS for r in rows)


async def _refresh_store_state(supabase: SupabaseClient, user_id: str) -> None:
    """Best effort: reconcile the store's live truth (RevenueCat REST) before
    the checkout decides, so a renewal turned back on a moment ago — whose
    webhook has not landed yet — is not sold over. Any failure leaves the
    stored state as the answer; the UNCANCELLATION webhook still sends the
    paying-twice push when it lands. Never raises."""
    # Imported here: store_purchase_service imports this module at load time.
    from backend.app.services import store_purchase_service

    try:
        await store_purchase_service.refresh_for_checkout(supabase, user_id)
    except Exception as exc:  # noqa: BLE001 — the stored state still answers
        logger.warning("checkout: store refresh failed for user=%s (%s)",
                       user_id, type(exc).__name__)


async def _app_to_web_start(
    supabase: SupabaseClient, user_id: str, subscription: Optional[dict]
) -> tuple[Optional[datetime], Optional[dict]]:
    """``(deferred_until, subscription)`` for a checkout (255).

    ``deferred_until`` is None for an ordinary checkout (no store plan runs).
    For an app subscriber it is the store plan's end — where the plan bought
    now will start — once the store renewal is off. Refuses with 409:
      * PAYMENT_UPCOMING_PLAN_PENDING — a web plan is already waiting (asked
        on EVERY checkout: in the minutes between the app plan's end and the
        activation job, a second purchase would buy the same period twice);
      * SUBSCRIPTION_MANAGED_BY_STORE — the store renewal is still on.
    ``subscription`` comes back re-read when the store state was refreshed.
    """
    if await run_db(fetch_upcoming_payment, supabase, user_id) is not None:
        logger.info("checkout refused: user=%s already has a web plan waiting to start", user_id)
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_UPCOMING_PLAN_PENDING,
            detail=MSG_UPCOMING_PLAN_PENDING,
        )
    if not subscription_service.is_store_managed(subscription):
        return None, subscription
    await _refresh_store_state(supabase, user_id)
    subscription = await run_db(_fetch_subscription, supabase, user_id)
    if not subscription_service.is_store_managed(subscription):
        return None, subscription      # the app plan ended (or was refunded) meanwhile
    if not (subscription or {}).get("renewal_cancelled_at"):
        logger.info("checkout refused: user=%s plan is billed by %s and still renews",
                    user_id, (subscription or {}).get("source"))
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE,
            detail=MSG_STORE_RENEWAL_STILL_ON,
        )
    return _parse_ts((subscription or {}).get("expires_at")), subscription


async def _warn_paying_twice(supabase: SupabaseClient, user_id: str, where: str) -> None:
    """The store renewal is on while a web plan waits (or has started): the
    user would pay both. An app push says so in fixed words (never the web,
    never a link — Apple / Google anti-steering); the warning is what an
    operator searches for. Never raises."""
    logger.warning("payment.paying_twice: user=%s where=%s", user_id, where)
    try:
        _logfire.warning("payment.paying_twice", user_id=str(user_id), where=where)
    except Exception:  # noqa: BLE001 — telemetry never touches the money path
        pass
    from backend.app.services import app_push_service

    await app_push_service.notify_store_renewal_on_app(user_id, supabase=supabase)


def _deferred_result(row: dict, starts: datetime, plan_name_ar: Optional[str]) -> dict:
    """What /verify and the webhook answer for a paid plan that waits (255).
    ``granted`` stays False (nothing is granted yet); ``deferred`` says why."""
    return {
        "status": "paid",
        "payment_id": row["payment_id"],
        "granted": False,
        "deferred": True,
        "starts_at": starts.isoformat(),
        "plan_id": row.get("plan_id"),
        "plan_name_ar": plan_name_ar,
        "expires_at": None,
        "amount_sar": _money(row.get("amount_sar")),
    }


async def _settle_deferred(
    supabase: SupabaseClient,
    row: dict,
    state: dict,
    updated: dict,
    fetched: dict,
    current: Optional[dict],
    starts: datetime,
) -> dict:
    """The paid half of a sale that waits (255): everything a purchase does at
    payment EXCEPT the grant — the card is kept for the renewals the web plan
    will have, the receipt goes out (there IS a charge), X hears of it. The
    grant half runs at ``starts`` (``activate_deferred_payment``). Both
    confirmation paths (verify + webhook) arrive here; the audit row and the
    push are written on the first only."""
    payment_id = row["payment_id"]
    first = row.get("status") != "paid"
    if _is_moyasar_row(row):
        await payment_method_service.capture_payment_method(supabase, state, fetched)
    if first:
        await run_db(
            write_audit_log,
            supabase,
            user_id=row["user_id"],
            action="update",
            resource_type="payment_transaction",
            resource_id=payment_id,
            metadata={
                "event": "payment_paid_deferred",
                "plan_id": row.get("plan_id"),
                "amount_sar": _money(row.get("amount_sar")),
                "provider_ref": fetched.get("id"),
                "deferred_until": starts.isoformat(),
                "store_source": (current or {}).get("source"),
                **({"billing_term": BILLING_TERM_YEARLY} if _is_yearly(state) else {}),
            },
        )
        logger.info(
            "payment paid, plan waits: payment=%s user=%s plan=%s starts=%s store=%s",
            payment_id, row["user_id"], row.get("plan_id"), starts.isoformat(),
            (current or {}).get("source"),
        )
    await _send_payment_receipt(supabase, updated)
    await x_conversions_service.on_payment_paid(supabase, state)
    if (first and subscription_service.is_store_managed(current)
            and not (current or {}).get("renewal_cancelled_at")):
        # Turned back on between the checkout and the payment.
        await _warn_paying_twice(supabase, str(row["user_id"]), "settlement")
    plans = await run_db(_fetch_plans, supabase, [row.get("plan_id")])
    return _deferred_result(state, starts, (plans.get(row.get("plan_id")) or {}).get("name_ar"))


async def activate_deferred_payment(
    supabase: SupabaseClient, row: dict, *, via: str
) -> Optional[dict]:
    """Start ONE waiting web plan if it is due (255). Returns the grant
    result, or None when it keeps waiting / is no longer waiting (refunded,
    already started). Re-reads the row first: the sweep's copy can be minutes
    old. Idempotent — grant_plan no-ops on a fulfilled row."""
    fresh = await run_db(_get_transaction, supabase, row["payment_id"])
    starts = _deferred_start(fresh)
    if (not fresh or starts is None or fresh.get("status") != "paid"
            or fresh.get("fulfilled_at") or not fresh.get("user_id")
            or fresh.get("provider") not in OWN_PROVIDERS):
        return None
    current = await run_db(_fetch_subscription, supabase, str(fresh["user_id"]))
    if _should_wait(starts, current):
        return None
    if subscription_service.is_store_managed(current):
        # The date has come and the store plan runs on: its renewal was turned
        # back on and it renewed (the user was told at UNCANCELLATION). The
        # web plan starts anyway — the promised date wins.
        logger.warning(
            "deferred plan starts over a running %s plan: payment=%s user=%s",
            (current or {}).get("source"), fresh["payment_id"], fresh["user_id"],
        )
    logger.info("deferred plan due: payment=%s user=%s via=%s",
                fresh["payment_id"], fresh["user_id"], via)
    return await _grant_paid_row(
        supabase, fresh, fresh, fresh, fresh.get("raw_payload") or {}, activation=True
    )


async def activate_due_deferred_payments(
    supabase: SupabaseClient, *, user_id: Optional[str] = None
) -> dict:
    """The activation job (255): start every waiting web plan that is due —
    all users (the scheduler, every 5 minutes) or one (the store reconcile,
    right after the app plan ends). One failure never stops the others; the
    next run retries it. Never raises."""
    stats = {"waiting": 0, "started": 0, "failed": 0}
    try:
        rows = await run_db(_waiting_rows, supabase, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.error("deferred activation: waiting rows unreadable: %s", exc)
        stats["failed"] += 1
        return stats
    for row in rows:
        try:
            result = await activate_deferred_payment(
                supabase, row, via="store" if user_id else "sweep"
            )
            stats["started" if result else "waiting"] += 1
        except Exception as exc:  # noqa: BLE001 — the money is in; the next run retries
            stats["failed"] += 1
            logger.exception("deferred activation failed for payment=%s: %s",
                             row.get("payment_id"), exc)
    if stats["started"] or stats["failed"]:
        logger.info("deferred activation: %s", stats)
    return stats


async def create_checkout(
    supabase: SupabaseClient,
    user_id: str,
    plan_id: str,
    billing_term: Optional[str] = None,
    offer: Optional[str] = None,
    *,
    provider: str = PROVIDER,
) -> dict:
    """Price a purchase and open an ``initiated`` ledger row.

    No Moyasar call happens here — the browser's form creates the payment. What
    this returns is exactly what the form needs, plus the credit line the page
    shows the user.

    ``billing_term`` (239, yearly_and_extra_usage.md §3) — omitted / None /
    "standard" is today's checkout, byte for byte. "yearly" sells 365 days of
    pro / pro_plus / max at ``yearly_checkout_price`` (the first-year offer,
    once per person per plan, else the yearly list price), never through the
    monthly ladder: no batch, no seat, no intro offer. Not on sale → 400
    PAYMENT_PLAN_NOT_PURCHASABLE; unreadable → 503 PAYMENT_PRICING_UNAVAILABLE.

    While a paid YEARLY term runs, only a yearly purchase of a strictly higher
    plan is sold (credited on the yearly term); anything else is 409
    PAYMENT_YEARLY_ACTIVE — the move to monthly is scheduled from the settings.

    A MONTHLY subscriber may buy ANY yearly plan — the same, a higher or a
    lower one (243, owner 2026-12-09): the year starts the day it is paid and
    the unused part of the month is credited (cash basis). Monthly → a lower
    monthly plan is still 409 PAYMENT_DOWNGRADE_BLOCKED (scheduled instead).

    ``offer`` (245, new_year_offer.md §2) — the slug of a message-only yearly
    offer campaign. With a yearly term it asks ``yearly_campaign_price``
    FIRST: "ok" prices the sale at the campaign price, stamped on the row
    (``offer_campaign_id``, ``yearly_offer`` = true); any other status prices
    it the ordinary yearly way. Either way the response's ``offer_campaign``
    says which, so the page can explain. Ignored on a standard checkout.

    ``provider`` (247, tamara_bnpl.md) — "moyasar" (the default: the card form)
    or "tamara", which only ``tamara_service.create_checkout`` passes. The
    price, the credit, every guard and the row are IDENTICAL; only the row's
    ``provider`` differs, and a Tamara row is yearly or nothing. No Moyasar key
    is needed to open one.
    """
    if provider not in OWN_PROVIDERS:
        raise ValueError(f"unknown provider {provider!r}")
    publishable: Optional[str] = None
    if provider == PROVIDER:
        _secret, publishable = _require_keys()
    settings = get_settings()

    term = normalize_billing_term(billing_term)
    if term is None:
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.VALIDATION_ERROR,
            detail=BILLING_TERM_INVALID_AR,
        )
    yearly = term == BILLING_TERM_YEARLY
    if provider == PROVIDER_TAMARA and not yearly:
        # Owner 2026-12-12: buy-now-pay-later on yearly plans ONLY.
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.PAYMENT_PLAN_NOT_PURCHASABLE,
            detail=TAMARA_YEARLY_ONLY_AR,
        )

    subscription = await run_db(_fetch_subscription, supabase, user_id)
    # App Store / Google Play bill the running plan (Phase 4b, B6). Since 255
    # (owner 2026-12-19) the web sells over it ONLY once the store renewal is
    # off, and the plan bought here then WAITS for the store plan to end
    # (``deferred_until``): no overlap, no refund, never two bills for one
    # period. Renewal still on → 409 SUBSCRIPTION_MANAGED_BY_STORE; a plan
    # already waiting → 409 PAYMENT_UPCOMING_PLAN_PENDING. Both refused before
    # anything is priced or written; a lapsed store plan no longer blocks.
    deferred_until, subscription = await _app_to_web_start(supabase, user_id, subscription)
    current_plan_id = (subscription or {}).get("plan_id")
    plans = await run_db(_fetch_plans, supabase, [plan_id, current_plan_id])
    customer = await run_db(_fetch_customer_identity, supabase, user_id)

    plan = plans.get(plan_id)
    if plan is None or (not yearly and plan.get("price_sar") is None):
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.PAYMENT_PLAN_NOT_PURCHASABLE,
            detail=PLAN_NOT_PURCHASABLE_AR,
        )

    # THE price, not the catalog's (early_adopters.md §2). Everything downstream
    # — the charge, the VAT split, the halalas the form is handed, the ledger row
    # — follows from this one number and is unchanged.
    #
    # عرض الشهر الأول replaces it for pro when the user qualifies RIGHT NOW. The
    # quote is taken here and stamped on the row, so the row — not a second
    # read at settlement — is the record of what was offered. A quote issued at
    # 23:59 on the last day is honoured like any other quote (the seat claim and
    # _assert_matches both read the row).
    #
    # v2 (192): ONE read, ``promo_checkout_price``, answers both "is the ladder
    # on?" and — if it is — the whole sale: price, batch, months, and the
    # profession group of the Pro Tier 1 offer. Every v2 decision below comes
    # from that one row; nothing re-asks promo_quote / intro_offer_quote /
    # effective_plan_price. With ladder_v2 off the row says only that, and the
    # pre-192 path below runs unchanged. An unreadable row is a 503 — never a
    # silent fall back to the catalog price (PricingUnavailable).
    #
    # YEARLY (239) is priced by its own ONE read and nothing else: the monthly
    # ladder, the intro offer and effective_plan_price are never asked.
    #
    # A CAMPAIGN (245) is asked first when the link carried ``offer``: its "ok"
    # replaces the ordinary yearly quote; anything else leaves the ordinary
    # quote in place and only travels to the response as ``offer_campaign``.
    yearly_quote: Optional[dict] = None
    offer_slug = normalize_offer_slug(offer) if yearly else None
    campaign: Optional[dict] = None
    try:
        if yearly:
            if offer_slug is not None:
                campaign = await run_db(
                    _yearly_campaign_price, supabase, user_id, plan_id, offer_slug
                )
            if campaign is not None and campaign["quote"] is not None:
                yearly_quote = campaign["quote"]
            else:
                yearly_quote = await run_db(_yearly_checkout_price, supabase, user_id, plan_id)
            pricing = {"ladder_v2": False, "price_sar": None, "batch": None, "intro_group": None}
        else:
            pricing = await run_db(_checkout_price, supabase, user_id, plan_id)
    except PricingUnavailable as exc:
        logger.error("checkout user=%s plan=%s term=%s refused — %s", user_id, plan_id, term, exc)
        raise LunaHTTPException(
            status_code=503,
            code=ErrorCode.PAYMENT_PRICING_UNAVAILABLE,
            detail=PRICING_UNAVAILABLE_AR,
            headers={"Retry-After": "5"},
        )
    if yearly and yearly_quote is None:
        # Not on sale yearly (yearly_price_sar NULL — the dark state 239 ships
        # in — or a plan with no yearly term at all).
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.PAYMENT_PLAN_NOT_PURCHASABLE,
            detail=PLAN_NOT_PURCHASABLE_AR,
        )
    ladder = pricing["ladder_v2"]
    intro = None
    batch: Optional[dict] = None
    if yearly_quote is not None:
        price = yearly_quote["price_sar"]
    elif ladder:
        price = pricing["price_sar"]
        batch = pricing["batch"]
        intro = _v2_offer(pricing, plan)
        if pricing["intro_group"] and batch is None:
            logger.error(
                "promo_checkout_price named group=%s with no batch for user=%s plan=%s",
                pricing["intro_group"], user_id, plan_id,
            )
    else:
        if plan_id == INTRO_OFFER_PLAN_ID:
            intro = await run_db(_intro_offer_terms, supabase, user_id, plan)
        if intro is not None:
            price = q2(intro["first_month_sar"])
        else:
            price = await run_db(
                _effective_price, supabase, user_id, plan_id, plan["price_sar"]
            )
    if intro is not None:
        intro = _with_offer_reason(intro, subscription, ladder)
    expires_at = _parse_ts((subscription or {}).get("expires_at"))
    # NULL expires_at = non-expiring grant (dev/manual) — active, not expired.
    active = bool(subscription and current_plan_id and (expires_at is None or expires_at > _now()))

    # ── downgrade guard (mirrors redeem_plan_code's "plan already active") ──
    # 243 (owner 2026-12-09): a MONTHLY subscriber may move to a LOWER plan
    # when the move is to a yearly term — the year starts the day it is paid
    # and the unused part of the month comes off its price, like an upgrade.
    # Monthly → lower monthly stays a change scheduled at the renewal, and a
    # running yearly term keeps its own rule below.
    new_rank, current_rank = _plan_rank(plan_id), _plan_rank(current_plan_id)
    month_to_year = yearly and not _is_yearly(subscription)
    # 255: a plan that starts when the app plan ENDS replaces nothing that is
    # running, so neither guard below has anything to protect.
    if (
        deferred_until is None
        and active
        and not month_to_year
        and new_rank is not None
        and current_rank is not None
        and new_rank < current_rank
    ):
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_DOWNGRADE_BLOCKED,
            detail=DOWNGRADE_BLOCKED_AR,
        )

    # ── yearly-active guard (239, yearly_and_extra_usage.md §3) ────────────
    # A paid yearly term still running sells ONE thing: a yearly term of a
    # strictly higher plan (an upgrade, credited on the yearly term below).
    # Monthly, the same plan, or anything lower is refused — the move to
    # monthly is a change scheduled at the renewal (settings), never a second
    # term bought over the first.
    if (
        deferred_until is None
        and active
        and _is_yearly(subscription)
        and (subscription or {}).get("source") == "payment"
        and not (
            yearly
            and new_rank is not None
            and current_rank is not None
            and new_rank > current_rank
        )
    ):
        logger.info(
            "checkout refused: user=%s holds a yearly %s term (asked %s, term=%s)",
            user_id, current_plan_id, plan_id, term,
        )
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_YEARLY_ACTIVE,
            detail=YEARLY_ACTIVE_AR,
        )

    # ── upgrade proration ──────────────────────────────────────────────────
    # The whole rule lives in _upgrade_credit, because fulfilment re-runs it.
    # Through run_db now: it prices the OLD plan through effective_plan_price,
    # so it is a DB-touching call and must not run on the event loop.
    #
    # A yearly purchase is always credited on the CASH basis (owner
    # 2026-12-08: "credited like today's upgrades (cash basis)"), and a yearly
    # running term is valued on cash inside _upgrade_credit whatever the basis.
    # 243: month → year is credited on the same plan and on a lower one too.
    credit_basis = CREDIT_BASIS_CASH if (ladder or yearly or _is_yearly(subscription)) else CREDIT_BASIS_PRICE
    # 255: nothing is credited against the app plan — it runs to its end
    # (billed and refundable by the store only) and this plan starts after it.
    credit = Decimal("0.00") if deferred_until is not None else await run_db(
        _upgrade_credit,
        supabase,
        user_id,
        new_plan_id=plan_id,
        new_price=price,
        subscription=subscription,
        plans=plans,
        at=_now(),
        basis=credit_basis,
        new_term=term,
    )

    charge = q2(price - credit)
    net, vat = vat_split(charge)
    amount_halalas = to_halalas(charge)

    plan_name = plan.get("name_ar") or plan_id
    # «(ترقية)» names a move UP only; a credited month → year switch on the
    # same or a lower plan is labelled by its «(اشتراك سنوي)» suffix alone.
    upgrade = credit > 0 and not (
        month_to_year
        and (new_rank is None or current_rank is None or new_rank <= current_rank)
    )
    description = f"ريحان — {plan_name}" + (" (ترقية)" if upgrade else "")
    if yearly:
        description += " (اشتراك سنوي)"
    campaign_sale = bool(campaign and campaign["quote"] is not None)
    if campaign_sale and campaign.get("title_ar"):
        description += f" ({campaign['title_ar']})"
    if batch is not None:
        description += " (سعر العرض)"
    elif intro is not None:
        description += " (عرض الشهر الأول)"

    # vat/net/upgrade_credit are stamped HERE, once (migration 113 columns).
    # prior_plan_id / prior_expires_at are NOT: the stamp_payment_prior_snapshot
    # RPC writes them at fulfilment, because the snapshot must reflect the
    # subscription at the moment the grant replaces it — which can be many
    # minutes after checkout, or never (abandoned payment).
    #
    # customer_name/email_snapshot are stamped here too (migration 117), and for
    # the opposite reason to the prior-plan snapshot: they must be captured at
    # the START because the users row they come from can legitimately disappear.
    # user_id is ON DELETE SET NULL, so a purged account leaves this row standing
    # with its money intact — these two columns are then all that identifies it.
    payload = {
        "user_id": user_id,
        "plan_id": plan_id,
        "amount_sar": _money(charge),
        "currency": CURRENCY,
        "status": "initiated",
        "provider": provider,
        "vat_amount_sar": _money(vat),
        "net_amount_sar": _money(net),
        "upgrade_credit_sar": _money(credit),
        "customer_name_snapshot": customer.get("full_name_ar"),
        "customer_email_snapshot": customer.get("email"),
    }
    # A Tamara SANDBOX order moves no money: livemode = FALSE (194's meaning)
    # keeps it out of revenue sums and batch counters. Only that case names the
    # column, so a Moyasar or live Tamara INSERT keeps the default (TRUE).
    if provider == PROVIDER_TAMARA and not tamara_client.is_live():
        payload["livemode"] = False
    # Only an offer row names the 183 columns, so an ordinary checkout's INSERT
    # is byte-identical to the pre-183 one. The group marks the first month
    # non-refundable; the terms are what the v3-intro disclosure is built from,
    # frozen BEFORE the page shows them (payment_method_service.disclosure_text).
    if not ladder and intro is not None:
        payload["intro_offer_group"] = intro["profession_group"]
        payload["intro_offer_terms"] = {
            "first_month_sar": intro["first_month_sar"],
            "then_sar": intro["then_sar"],
            "then_months": intro["then_months"],
            "list_sar": intro["list_sar"],
        }
    # v2 (192), all from the ONE promo_checkout_price row:
    #   * promo_batch_id — the claim seats the payment there even if the batch
    #     fills before settlement (§1.4-5);
    #   * intro_offer_terms — the QUOTED schedule: the v4-tiers disclosure is
    #     rebuilt from it at consent and capture, and the claim freezes the
    #     seat's price and months from it (an operator editing the batch between
    #     checkout and claim must not re-price this sale);
    #   * intro_offer_group — Pro Tier 1 only (the non-refundable first payment).
    # Flag off, none of these is written.
    #
    # credit_basis (192 V6) is stamped on EVERY credited row, either regime —
    # 'cash' on v2, 'price' otherwise — and re-read at settlement instead of the
    # live flag. (NULL, on every pre-192 row, also reads as 'price'.)
    promo: Optional[dict] = None
    if ladder:
        if pricing["intro_group"]:
            payload["intro_offer_group"] = pricing["intro_group"]
        if batch is not None:
            terms = _batch_terms(batch, plan)
            payload["promo_batch_id"] = batch["batch_id"]
            payload["intro_offer_terms"] = terms
            promo = {
                "price_sar": terms["offer_sar"],
                "months": batch["months"],
                "list_sar": terms["list_sar"],
            }
    if credit > 0:
        payload["credit_basis"] = credit_basis
    # 255 — only a sale made during an app plan names the column, so every
    # other INSERT is byte-identical to the pre-255 one.
    if deferred_until is not None:
        payload["deferred_until"] = deferred_until.isoformat()
    # 239 — only a YEARLY row names the term columns, so a standard checkout's
    # INSERT is byte-identical to the pre-239 one (billing_term defaults to
    # 'standard', term_days NULL = the plan's duration_days). grant_plan reads
    # term_days to grant 365 days and sets user_subscriptions.billing_term from
    # this row; Python never writes either on the subscription.
    yearly_out: Optional[dict] = None
    if yearly_quote is not None:
        payload["billing_term"] = BILLING_TERM_YEARLY
        payload["term_days"] = YEARLY_TERM_DAYS
        payload["yearly_offer"] = bool(yearly_quote["offer"])
        if yearly_quote["refund_policy"]:
            payload["refund_policy"] = yearly_quote["refund_policy"]
        # 245 — only a campaign sale names the column, so every other yearly
        # INSERT is byte-identical to the pre-245 one. The row is the record of
        # the campaign price (settlement keeps the quote: min(now, quoted)).
        if campaign_sale:
            payload["offer_campaign_id"] = campaign["campaign_id"]
        yearly_out = {
            "offer": bool(yearly_quote["offer"]),
            "list_sar": _money(yearly_quote["list_sar"]),
            # Renewals charge the yearly LIST price (renewal_service).
            "renews_sar": _money(yearly_quote["list_sar"]),
            "refund_policy": yearly_quote["refund_policy"],
        }

    # SUPERSEDE THEN INSERT (H-4, layer 2), and in that order: the caller may
    # hold only one open quote, so the previous one stops being payable at the
    # instant a new price is quoted. Everything above this line can still refuse
    # the checkout (unknown plan, downgrade) and must not expire anything on its
    # way out — hence this sits here and not at the top of the function.
    #
    # The retry is for the concurrent case ONLY: two simultaneous checkouts both
    # find nothing to supersede, both insert, and 119's partial unique index
    # rejects the loser. Re-running supersede+insert makes that loser the newest
    # quote instead of a 503 the user cannot get past. One retry, never a loop.
    row = None
    for attempt in (0, 1):
        await run_db(_expire_open_checkouts, supabase, user_id)
        try:
            row = await run_db(_insert_transaction, supabase, payload)
            break
        except Exception as exc:  # noqa: BLE001
            if attempt == 0 and _is_unique_violation(exc):
                logger.warning(
                    "checkout for user=%s plan=%s lost the open-quote race — retrying",
                    user_id, plan_id,
                )
                continue
            # Includes "column does not exist" if this backend is ever deployed
            # ahead of migration 113, 117 or 119. A dependency failure is a 503,
            # not a user error — and the page must not mount a form for a row
            # that isn't there.
            logger.exception(
                "checkout insert failed for user=%s plan=%s: %s", user_id, plan_id, exc
            )
            raise LunaHTTPException(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                detail=MSG_SERVICE_UNAVAILABLE,
                headers={"Retry-After": "5"},
            )
    payment_id = row["payment_id"]

    await run_db(
        write_audit_log,
        supabase,
        user_id=user_id,
        action="create",
        resource_type="payment_transaction",
        resource_id=payment_id,
        metadata={
            "event": "checkout_initiated",
            "plan_id": plan_id,
            "amount_sar": _money(charge),
            "upgrade_credit_sar": _money(credit),
            "from_plan_id": current_plan_id,
            "provider": provider,
            "intro_offer_group": payload.get("intro_offer_group"),
            # v2: present only on a batch sale, so a flag-off audit row is
            # byte-identical to the pre-192 one.
            **({"promo_batch_id": batch["batch_id"]} if batch is not None else {}),
            # 239: present only on a yearly sale, for the same reason.
            **({"billing_term": BILLING_TERM_YEARLY,
                "yearly_offer": payload.get("yearly_offer"),
                "refund_policy": payload.get("refund_policy")} if yearly else {}),
            # 245: present only when the link asked for a campaign.
            **({"offer_slug": offer_slug,
                "offer_campaign_status": campaign["status"] if campaign else None,
                "offer_campaign_id": payload.get("offer_campaign_id")}
               if offer_slug is not None else {}),
            # 255: present only on a sale made during an app plan.
            **({"deferred_until": payload["deferred_until"],
                "store_source": (subscription or {}).get("source")}
               if deferred_until is not None else {}),
        },
    )

    logger.info(
        "checkout initiated: user=%s plan=%s charge=%s credit=%s payment=%s intro=%s batch=%s",
        user_id, plan_id, charge, credit, payment_id,
        payload.get("intro_offer_group"),
        batch["batch_id"] if batch is not None else None,
    )

    # The disclosure is built from the row as stamped — the same input the
    # consent route and capture_payment_method will hash later.
    stamped = {**payload, **(row or {})}
    tamara_offered = bool(yearly and provider == PROVIDER and tamara_client.sale_enabled(user_id))

    return {
        "payment_id": payment_id,
        "plan_id": plan_id,
        "plan_name_ar": plan_name,
        "amount_halalas": amount_halalas,
        "amount_sar": _money(charge),
        "credit_sar": _money(credit),
        "vat_amount_sar": _money(vat),
        "currency": CURRENCY,
        "description": description,
        "publishable_key": publishable,
        "callback_url": f"{settings.PUBLIC_WEB_URL}/pay/callback",
        "applepay_enabled": settings.MOYASAR_APPLEPAY_ENABLED,
        # ── recurring consent (auto-renewal plan §6 + §9) ──────────────────
        # The SERVER owns the disclosure text: the page renders this string
        # verbatim next to the checkbox, and POST /payments/{id}/consent hashes
        # the very same string, rebuilt here from `plans`. The browser never
        # supplies it, so a client cannot claim it was shown different words.
        #
        # Both fields are inert (false / null) whenever
        # SUBSCRIPTION_AUTO_RENEWAL_ENABLED is off, and always for `basic` —
        # which does not renew, so tokenizing its card would collect a
        # credential with no purpose.
        #
        # TODO(early-adopters §5): a promotional price STEPS UP — someone consents
        # at a screen showing 49.90 and is charged 89.90 on day 91, on a saved
        # card, and today's hashed disclosure (v2) does not contain the fact that
        # a step-up is coming. Whether to bump DISCLOSURE_VERSION to v3 for
        # seat-holding pro/max purchases is an OPEN OWNER DECISION; nothing here
        # touches DISCLOSURE_VERSION or recurring_disclosure_ar until it is made.
        #
        # عرض الشهر الأول rows resolve that TODO for themselves only: their
        # disclosure carries the price schedule (v3-intro, built from the
        # stamped `intro_offer_terms`). Ordinary seat purchases stay on v2.
        # With ladder_v2 EVERY batch sale (pro or max) carries its schedule
        # instead (v4-tiers, from the same stamped terms — see
        # payment_method_service.disclosure_text).
        "requires_recurring_consent": payment_method_service.requires_recurring_consent(plan),
        "recurring_disclosure_ar": (
            payment_method_service.recurring_disclosure_ar(plan, stamped)
            if payment_method_service.requires_recurring_consent(plan)
            else None
        ),
        # The offer the page must spell out (schedule + non-refundable line),
        # or null for an ordinary purchase. Never an end date or a seat count.
        # Carries offer_sar / offer_months and, with ladder_v2, the
        # Basic-ended reason (same keys as GET /intro-offer).
        "intro_offer": intro,
        # The ROW's truth: the stamped group is what refund_payment refuses on.
        "non_refundable": _is_non_refundable(payload),
        # v2 (192): the batch price this checkout charges before any credit,
        # for how many months, and the list price after — or null when no
        # batch applies (always null with ladder_v2 off). Never a batch id, a
        # tier number or a seat count (§1.4-10).
        "promo": promo,
        # 239 — ADDITIVE (the app never sends billing_term and ignores these).
        # What the order summary states above the consent box: the term, its
        # length, and for a yearly sale the offer flag, the list price, what it
        # renews at, and whether this purchase carries the 30-day full refund.
        "billing_term": term,
        "term_days": YEARLY_TERM_DAYS if yearly else plan.get("duration_days"),
        "yearly": yearly_out,
        # 245 — ADDITIVE. Null unless a yearly checkout carried ``offer``. The
        # status lets the page say why a campaign did not apply ("ended", "not
        # for this account"); never an end date, a seat count or a campaign id.
        "offer_campaign": (
            {"status": campaign["status"], "title_ar": campaign.get("title_ar")}
            if campaign is not None
            else ({"status": "not_on_sale", "title_ar": None} if offer_slug is not None else None)
        ),
        # 247 — ADDITIVE. May the page offer «ادفع بالتقسيط مع تمارا» under the
        # card form? Yearly checkouts only, and only to the users
        # TAMARA_ENABLED / TAMARA_USERS name. The app ignores it.
        "tamara_available": tamara_offered,
        # ADDITIVE — Tamara's official widget on the Tamara box (KSA widget
        # guidelines): the PUBLIC key + which Tamara environment it belongs to.
        # Only when the box is shown at all; null = the page keeps its own text.
        "tamara_widget": tamara_client.widget_config() if tamara_offered else None,
        # 255 — ADDITIVE. When the plan bought here starts: the end of the
        # running App Store / Google Play plan, or null = the day it is paid.
        # The page says «يبدأ اشتراكك في …» next to the price.
        "starts_at": deferred_until.isoformat() if deferred_until is not None else None,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 6b. Recurring consent (auto-renewal plan §6) — stamped BEFORE the money moves
# ═══════════════════════════════════════════════════════════════════════════


async def record_recurring_consent(
    supabase: SupabaseClient, user_id: str, payment_id: str, *, accepted: bool
) -> dict:
    """Record the caller's consent to auto-renewal for ONE open checkout row.

    Called from ``POST /payments/{payment_id}/consent`` after the user ticks the
    disclosure checkbox and BEFORE the Moyasar form is mounted. The artefact
    (hash of the SERVER's disclosure text + the timestamp) is written by
    ``payment_method_service``; this function owns only the payment-row guards,
    because it is the module that knows how to bind a payment to its caller.

    Guard order — refuse before writing anything:
      1. the feature flag is off → a clean, non-error "not enabled" answer. The
         page must be able to call this unconditionally and get a shape it can
         branch on rather than an exception to swallow;
      2. ``accepted`` is not literally True → 400. There is no "consent by
         omission" here;
      3. the row is not the caller's → 404 (never an existence oracle);
      4. the row is not still open (``initiated``) → 409. Consent stamped after
         the money moved is not consent, it is paperwork;
      5. the plan does not renew → 409. Nothing to consent to, and storing a
         `basic` card would be a credential with no purpose.

    Idempotent: a page reload re-posts and gets the FIRST artefact back, with
    its original timestamp. Rewriting it would quietly change when the user
    agreed.
    """
    if not payment_method_service.auto_renewal_enabled():
        return {
            "enabled": False,
            "accepted": False,
            "payment_id": payment_id,
            "consent_given_at": None,
        }

    if accepted is not True:
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.VALIDATION_ERROR,
            detail=payment_method_service.CONSENT_REQUIRED_AR,
        )

    row = await run_db(_get_transaction, supabase, payment_id)
    if row is None or row.get("user_id") != user_id:
        raise LunaHTTPException(
            status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND, detail=PAYMENT_NOT_FOUND_AR
        )

    if row.get("status") != "initiated":
        logger.warning(
            "recurring consent refused: payment=%s is '%s', not an open checkout",
            payment_id, row.get("status"),
        )
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_CONSENT_INVALID,
            detail=payment_method_service.CONSENT_NOT_OPEN_AR,
        )

    plans = await run_db(_fetch_plans, supabase, [row.get("plan_id")])
    plan = plans.get(str(row.get("plan_id")))
    if not payment_method_service.plan_renews(plan):
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_CONSENT_INVALID,
            detail=payment_method_service.CONSENT_NOT_APPLICABLE_AR,
        )

    try:
        consent = await payment_method_service.record_consent(
            supabase, user_id=user_id, payment_row=row, plan=plan
        )
    except Exception as exc:  # noqa: BLE001
        # A consent we cannot prove is a consent we do not have. Unlike an audit
        # row, this one refuses the request rather than swallowing the failure.
        logger.exception(
            "recurring consent write failed for payment=%s user=%s: %s",
            payment_id, user_id, exc,
        )
        raise LunaHTTPException(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            detail=payment_method_service.CONSENT_STORE_FAILED_AR,
            headers={"Retry-After": "5"},
        )

    return {
        "enabled": True,
        # `accepted`, echoing the request field, is the name the frontend's
        # PaymentConsentResponse already reads. One name for one fact.
        "accepted": True,
        "payment_id": payment_id,
        "plan_id": row.get("plan_id"),
        "consent_given_at": consent.get("consent_given_at"),
        "disclosure_version": consent.get("disclosure_version"),
        # The exact text that was hashed, echoed back so the page can render the
        # confirmed wording without re-fetching the checkout session.
        "recurring_disclosure_ar": payment_method_service.recurring_disclosure_ar(plan, row),
    }


# ═══════════════════════════════════════════════════════════════════════════
# 7. The shared confirmation core (used by BOTH /verify and the webhook)
# ═══════════════════════════════════════════════════════════════════════════


def _assert_matches(row: dict, fetched: dict) -> None:
    """The payment Moyasar reports must be the one we priced.

    Amount + currency are checked against OUR row, so a client that tampered
    with the form's amount (or a forged webhook naming a real payment) grants
    nothing. Raises ``MoyasarError`` — callers map it per-path.
    """
    expected_halalas = to_halalas(row.get("amount_sar"))
    actual_halalas = fetched.get("amount")
    actual_currency = (fetched.get("currency") or "").upper()

    if not isinstance(actual_halalas, int) or actual_halalas != expected_halalas:
        raise MoyasarError(
            f"amount mismatch: provider={actual_halalas} expected={expected_halalas}"
        )
    if actual_currency != CURRENCY:
        raise MoyasarError(f"currency mismatch: provider={actual_currency!r}")


def _revalidate_credited_charge(supabase: SupabaseClient, row: dict) -> dict:
    """Is the discount stamped on this row still owed, RIGHT NOW? (H-4, layer 3)

    ``_assert_matches`` proves the provider charged what OUR ROW says. It cannot
    prove the row is right: the row was priced minutes — or, before 119, days —
    ago against a subscription that may since have been replaced, refunded, or
    already credited once. Re-pricing here is the only thing that makes a credit
    *consumed* rather than merely *quoted*.

    The test is ONE inequality, deliberately:

        amount actually paid  >=  catalog price NOW − credit owed NOW

    ``>=`` and not ``==`` because overpaying is the customer's problem to be
    refunded, never a reason to withhold a plan — a catalog price CUT between
    checkout and payment must not hold up a grant. Only underpaying, which is
    what every variant of the stockpile produces, fails.

    Runs sync inside one ``run_db`` because it is two reads that belong to the
    same decision. Returns the numbers as well as the verdict so the audit row
    an operator reads later says what was expected and what arrived.
    """
    credit = _dec(row.get("upgrade_credit_sar"))
    verdict = {
        "ok": True,
        "reason": "no_credit",
        "paid_sar": _money(row.get("amount_sar")),
        "expected_sar": None,
        "credit_owed_sar": None,
    }
    if credit <= 0:
        return verdict                       # full-price purchase: nothing to re-derive

    if row.get("fulfilled_at"):
        # ALREADY GRANTED — the same anchor grant_plan itself uses. The second
        # confirmation path (webhook after /verify, or vice versa) arrives to a
        # subscription this very payment has already rewritten, so re-deriving
        # would compare the credit against its own result and hold a purchase
        # that completed correctly minutes ago.
        return {**verdict, "reason": "already_fulfilled"}

    created_at = _parse_ts(row.get("created_at"))
    if created_at is None or _now() - created_at > CREDIT_QUOTE_TTL:
        # The TTL (H-4, layer 2). A quote this old cannot be honoured on its own
        # word — prod held a payable 100.00 SAR `max` for three days.
        return {**verdict, "ok": False, "reason": "quote_expired"}

    user_id, plan_id = row.get("user_id"), row.get("plan_id")
    if not user_id or not plan_id:
        # A purged buyer (117) cannot have a live subscription to justify a
        # discount against, so there is nothing to re-derive from.
        return {**verdict, "ok": False, "reason": "unbound_row"}

    # v2 (192): the credit basis is the one STAMPED at checkout — never the live
    # flag — so a quote opened on one side of a flip and settled on the other is
    # re-derived exactly as it was quoted. NULL (pre-192, flag off) = 'price'.
    basis = (
        CREDIT_BASIS_CASH
        if row.get("credit_basis") == CREDIT_BASIS_CASH
        else CREDIT_BASIS_PRICE
    )
    subscription = _fetch_subscription(supabase, str(user_id))
    current_plan_id = (subscription or {}).get("plan_id")
    plans = _fetch_plans(supabase, [str(plan_id), current_plan_id])
    plan = plans.get(str(plan_id)) or {}
    yearly_row = _is_yearly(row)
    # A yearly row is priced by yearly_checkout_price, not plans.price_sar (a
    # plan may sell yearly while its monthly price is NULL); it needs the plan
    # row only to exist.
    unpurchasable = (not plan) if yearly_row else (plan.get("price_sar") is None)
    if unpurchasable:
        return {**verdict, "ok": False, "reason": "plan_not_purchasable"}

    # The EFFECTIVE price, on both sides of the inequality — the row was quoted
    # from it, so re-deriving from the list price would hold every promotional
    # upgrade for review (early_adopters.md §2).
    #
    # …and never ABOVE what we quoted. A PRICE RISE between quote and settlement
    # is not the customer's problem and never was: the docstring above already
    # says a price CUT must not hold a grant, and the promotional case simply
    # made the opposite movement possible for the first time. The only two ways
    # `effective_now > quoted` are the campaign closing and a day-90 crossing —
    # both time-based, neither user-controllable — and §3.5 has already decided
    # that outcome: a quote priced while seats were open is HONOURED, the seat is
    # granted anyway and stamped `over_capacity`. Holding the payment instead
    # would contradict that decision in the worst possible way (money in, plan
    # pending, the customer shown nothing).
    #
    # This does not weaken H-4. The exploit was an oversized CREDIT, which is
    # still re-derived below at the quote's own clock, and 119's one-open-quote
    # index still stands. `quoted` is server-stamped at checkout, TTL'd to 24h,
    # and unreachable by a client.
    quoted = q2(_dec(row.get("amount_sar")) + credit)
    if yearly_row:
        # 239: re-derived from yearly_checkout_price, under the same "never
        # above what we quoted" rule. By now this very row is 'paid', so the
        # offer reads as used and the RPC answers the list price — min() keeps
        # the quote. Off sale / unreadable since the quote → the quote stands
        # (a price movement is never the customer's problem); the CREDIT is
        # still re-derived below, which is the part H-4 is about.
        try:
            yearly_now = _yearly_checkout_price(supabase, str(user_id), str(plan_id))
        except PricingUnavailable as exc:
            logger.warning(
                "yearly re-derivation: price unreadable for payment=%s — keeping "
                "the quoted %s: %s", row.get("payment_id"), quoted, exc,
            )
            yearly_now = None
        price = min(yearly_now["price_sar"], quoted) if yearly_now else quoted
    else:
        price = min(
            _effective_price(
                supabase,
                str(user_id),
                str(plan_id),
                plan["price_sar"],
                context=PRICE_CONTEXT_PURCHASE,
            ),
            quoted,
        )
    # Anchored at the quote's own timestamp, NOT at now: between checkout and
    # payment the remaining term shrinks by the minutes the user spent typing a
    # card number, and that decay is not a state change. Anything that IS a
    # state change — plan switched, term refunded, source changed, this very
    # credit already spent by a sibling checkout — still collapses the credit.
    owed = _upgrade_credit(
        supabase,
        str(user_id),
        new_plan_id=str(plan_id),
        new_price=price,
        subscription=subscription,
        plans=plans,
        at=created_at,
        basis=basis,
        # 243: the row's own term — a credited month → year switch on the same
        # plan is re-derived exactly as it was quoted.
        new_term=BILLING_TERM_YEARLY if yearly_row else BILLING_TERM_STANDARD,
    )
    expected = q2(price - owed)
    paid = q2(row.get("amount_sar"))
    verdict = {
        **verdict,
        "reason": "ok",
        "expected_sar": _money(expected),
        "credit_owed_sar": _money(owed),
    }
    if paid + CREDIT_EPSILON_SAR < expected:
        return {**verdict, "ok": False, "reason": "credit_no_longer_owed"}
    return verdict


# Phase 4b (B6): a Moyasar payment that settles while App Store / Google Play
# bill the running plan — the checkout opened before the store purchase landed.
# Granting would write source='payment' over the store's plan and bill the user
# twice, so the money is held exactly like a stale credit (below).
HOLD_REASON_STORE_MANAGED = "store_managed_at_settlement"


def _warn_store_managed_at_settlement(
    payment_id: Any, user_id: Any, plan_id: Any, store: Any, path: str
) -> None:
    """The owner's signal to refund or decide. Ids only; never raises."""
    logger.warning(
        "payment.store_managed_at_settlement: payment=%s user=%s plan=%s store=%s path=%s",
        payment_id, user_id, plan_id, store, path,
    )
    try:
        _logfire.warning(
            "payment.store_managed_at_settlement",
            payment_id=str(payment_id), user_id=str(user_id), plan_id=plan_id,
            store=store, path=path,
        )
    except Exception:  # noqa: BLE001 — telemetry must never touch the money path
        pass


async def _hold_for_review(supabase: SupabaseClient, row: dict, verdict: dict) -> dict:
    """Money is in and the discount is not owed: hold the grant for an operator.

    Also the hold for ``HOLD_REASON_STORE_MANAGED`` (Phase 4b): money is in and
    a store bills the plan. Same state, same 24h self-refund, its own audit
    event (``grant_held_store_managed``).

    WHY HOLD RATHER THAN GRANT SOMETHING (the decision this function is):

    * Granting the purchased plan anyway is the exploit — that is the branch
      being closed.
    * Granting instead "the plan this amount does cover at catalog price" was
      the tempting alternative and is rejected: it rewrites ``plan_id`` on a
      settled financial record, sends a receipt for a product the customer did
      not choose, and makes ``prior_plan_id``/restore semantics on a later
      refund answer for a purchase that never happened. It also cannot be
      undone by the customer.
    * Holding costs the customer nothing they cannot immediately undo. The row
      stays ``status='paid'`` with ``provider_ref`` and ``paid_at`` set, so it
      is REFUNDABLE from the receipts list for the next 24 hours by one click,
      and ``revoke_plan_grant`` answers ``not_fulfilled`` cleanly on it.

    ``paid`` + ``fulfilled_at IS NULL`` is not a new state either — it is the
    one the schema already models for "money taken, plan never applied", the
    same state a grant crash leaves behind, and 119 indexes it as the operator
    alert surface.

    Never raises and never asks for a webhook retry: retrying re-runs the same
    re-derivation against the same state and reaches the same verdict, so it
    would only burn Moyasar's 5 attempts.
    """
    payment_id = row["payment_id"]
    store_hold = verdict.get("reason") == HOLD_REASON_STORE_MANAGED

    if store_hold:
        logger.error(
            "GRANT HELD — a store bills this user's plan: payment=%s user=%s plan=%s "
            "paid=%s store=%s. Granting would move the plan back to the web and bill "
            "the user twice. Money IS in; the row stays paid + unfulfilled and the "
            "customer can self-serve refund it inside 24h.",
            payment_id, row.get("user_id"), row.get("plan_id"),
            _money(row.get("amount_sar")), verdict.get("store_source"),
        )
    else:
        logger.error(
            "GRANT HELD — upgrade credit no longer owed: payment=%s user=%s plan=%s "
            "paid=%s expected_now=%s credit_stamped=%s credit_owed_now=%s reason=%s. "
            "Money IS in; the row stays paid + unfulfilled for reconciliation and the "
            "customer can self-serve refund it inside 24h.",
            payment_id, row.get("user_id"), row.get("plan_id"), verdict.get("paid_sar"),
            verdict.get("expected_sar"), _money(row.get("upgrade_credit_sar") or 0),
            verdict.get("credit_owed_sar"), verdict.get("reason"),
        )

    await run_db(
        write_audit_log,
        supabase,
        user_id=row.get("user_id"),
        action="update",
        resource_type="payment_transaction",
        resource_id=payment_id,
        metadata={
            "event": "grant_held_store_managed" if store_hold else "grant_held_credit_stale",
            "plan_id": row.get("plan_id"),
            "amount_sar": _money(row.get("amount_sar")),
            "expected_sar": verdict.get("expected_sar"),
            "upgrade_credit_sar": _money(row.get("upgrade_credit_sar") or 0),
            "credit_owed_sar": verdict.get("credit_owed_sar"),
            "reason": verdict.get("reason"),
            "provider_ref": row.get("provider_ref"),
            **({"store_source": verdict.get("store_source")} if store_hold else {}),
        },
    )

    # The receipt still goes out: there is a charge on the customer's card, and
    # a charge with no receipt is worse than one whose plan is pending. It says
    # only "we received this amount" — receipt_service claims no entitlement.
    await _send_payment_receipt(supabase, row)

    return {
        "status": "paid",
        "payment_id": payment_id,
        "granted": False,
        "plan_id": row.get("plan_id"),
        "expires_at": None,
        "review_reason": verdict.get("reason"),
    }


# ── promo.batch_near_full (pricing_campaigns_v2.md §3 "Alert") ───────────────
#
# A batch rolling over silently changes the price the next buyer is quoted, and
# store offers (Phase 4) are swapped BY HAND — so an operator needs notice
# before a batch fills, not after. One Logfire warning per batch per process:
# a restart may repeat it, which is noise worth having over a missed rollover.
#
# The event carries the batch id and a percentage and NOTHING about the buyer.
# It is operator telemetry — the seat count it is derived from never leaves the
# server (§1.4-10), and nothing here is returned to any caller.
BATCH_NEAR_FULL_PERCENT = 90
_BATCH_NEAR_FULL_ALERTED: set[str] = set()


def _alert_if_batch_near_full(supabase: SupabaseClient, batch_id: Optional[str]) -> None:
    """After a seat was CLAIMED in ``batch_id``: warn once at ≥ 90% full.

    Sync, run through ``run_db``. Never raises — it runs on the paid path, after
    the plan is granted and the seat is claimed.
    """
    if not batch_id or batch_id in _BATCH_NEAR_FULL_ALERTED:
        return
    try:
        res = (
            supabase.table("promo_batches")
            .select("seat_limit, plan_id")
            .eq("batch_id", str(batch_id))
            .limit(1)
            .execute()
        )
        rows = getattr(res, "data", None) or []
        batch = (rows[0] or {}) if rows else {}
        seat_limit = int(batch.get("seat_limit") or 0)
        if seat_limit <= 0:
            return
        # count='exact' + limit(1): the cheap COUNT(*) PostgREST offers. Basic's
        # seats are in their own ledger and are never released (204).
        if batch.get("plan_id") == subscription_service.BASIC_OFFER_PLAN_ID:
            seats = supabase.table("basic_offer_seats").select("seat_id", count="exact")
            seats = seats.eq("batch_id", str(batch_id))
        else:
            seats = supabase.table("early_adopter_seats").select("seat_id", count="exact")
            seats = seats.eq("batch_id", str(batch_id)).is_("released_at", "null")
        counted = seats.limit(1).execute()
        live = getattr(counted, "count", None)
        if live is None:
            return
        live = int(live)
    except Exception as exc:  # noqa: BLE001
        logger.warning("batch fill check failed for batch=%s: %s", batch_id, exc)
        return
    percent = (live * 100) // seat_limit
    if percent < BATCH_NEAR_FULL_PERCENT:
        return
    _BATCH_NEAR_FULL_ALERTED.add(str(batch_id))
    logger.warning("promo.batch_near_full: batch=%s percent=%s", batch_id, percent)
    try:
        _logfire.warning("promo.batch_near_full", batch_id=str(batch_id), percent=percent)
    except Exception:  # noqa: BLE001 — telemetry must never touch the money path
        pass


async def _mark_paid_and_grant(supabase: SupabaseClient, row: dict, fetched: dict) -> dict:
    """Mark the row paid, then grant the plan. The one path both callers share.

    Idempotent end to end: re-running on an already-fulfilled row leaves
    ``paid_at`` alone and ``grant_plan`` returns the current state untouched.
    A row already ``refunded`` is NEVER flipped back to paid — a late
    ``payment_paid`` retry arriving after a refund must not resurrect the grant.
    """
    payment_id = row["payment_id"]

    if not _is_own_row(row):
        # A store row (Phase 4b) is the store's: writing status='paid' here
        # would also draw a receipt_no (114's trigger). Nothing is written.
        logger.error("paid path refused for payment=%s: provider=%r is not ours",
                     payment_id, row.get("provider"))
        return {
            "status": row.get("status"),
            "payment_id": payment_id,
            "granted": False,
            "plan_id": row.get("plan_id"),
            "expires_at": None,
        }

    if row.get("status") == "refunded":
        logger.warning("paid event for an already-refunded payment=%s — ignored", payment_id)
        return {
            "status": "refunded",
            "payment_id": payment_id,
            "granted": False,
            "plan_id": row.get("plan_id"),
            "expires_at": None,
        }

    patch: dict[str, Any] = {
        "status": "paid",
        "provider_ref": fetched.get("id"),
        "raw_payload": fetched,
    }
    if not row.get("paid_at"):
        patch["paid_at"] = _now_iso()

    updated = await run_db(_update_transaction, supabase, payment_id, patch) or {**row, **patch}
    state = {**row, **(updated or {})}

    # A store started billing this user after the checkout opened (Phase 4b,
    # B6): hold, never grant. A row already fulfilled is a replay of a grant
    # made before the store took over — grant_plan no-ops on it, so it passes.
    #
    # 255: a sale made DURING an app plan (``deferred_until`` stamped at
    # checkout) is the exception the user chose — it waits for that plan to
    # end instead of being held, and is granted at once if it is already due.
    if not row.get("fulfilled_at") and row.get("user_id"):
        current = await run_db(_fetch_subscription, supabase, str(row["user_id"]))
        starts = _deferred_start(row)
        if starts is not None:
            if _should_wait(starts, current):
                return await _settle_deferred(
                    supabase, row, state, updated, fetched, current, starts
                )
        elif subscription_service.is_store_managed(current):
            store = (current or {}).get("source")
            _warn_store_managed_at_settlement(
                payment_id, row.get("user_id"), row.get("plan_id"), store, "paid"
            )
            return await _hold_for_review(supabase, state, {
                "ok": False,
                "reason": HOLD_REASON_STORE_MANAGED,
                "paid_sar": _money(row.get("amount_sar")),
                "expected_sar": None,
                "credit_owed_sar": None,
                "store_source": store,
            })

    return await _grant_paid_row(supabase, row, state, updated, fetched)


async def _grant_paid_row(
    supabase: SupabaseClient,
    row: dict,
    state: dict,
    updated: dict,
    fetched: dict,
    *,
    activation: bool = False,
) -> dict:
    """The grant half of ``_mark_paid_and_grant``: revalidate → snapshot →
    grant → usage reset → flags → seats → card → extra usage → audit →
    receipt → X. ``activation`` (255) = a waiting web plan starting now: its
    payment half (card, receipt, X) already ran at payment, so only the grant
    half runs and the audit row says ``deferred_plan_started``."""
    payment_id = row["payment_id"]

    # The money is recorded BEFORE this check and the check never unrecords it:
    # a discount that stopped being owed is a fulfilment problem, never a reason
    # to pretend the charge did not happen.
    verdict = await run_db(_revalidate_credited_charge, supabase, state)
    if not verdict["ok"]:
        return await _hold_for_review(supabase, state, verdict)

    # The scheduled plan change (226), read BEFORE the grant rewrites plan_id:
    # whether this payment IS that change decides the seat release below.
    # Never raises; None in the common case (nothing pending).
    pending = await run_db(
        subscription_service.read_pending_downgrade, supabase, row["user_id"]
    )
    is_renewal = str(row.get("initiated_by") or INITIATED_BY_USER) == INITIATED_BY_RENEWAL
    is_scheduled_downgrade = bool(
        pending
        and pending.get("renewal_plan_id") == row.get("plan_id")
        and pending.get("plan_id") != row.get("plan_id")
    )
    # 239: a yearly row skips every seat / batch / intro step below, and a NEW
    # yearly subscription is granted its extra usage (240) after the grant.
    is_yearly = _is_yearly(state)
    # 239: the scheduled TERM change on the same plan (yearly → monthly at the
    # renewal) is the renewal that applies it when this row is that term.
    is_scheduled_term_change = bool(
        pending
        and pending.get("renewal_billing_term")
        and pending.get("renewal_plan_id") == row.get("plan_id")
        and pending.get("plan_id") == row.get("plan_id")
        and str(pending.get("renewal_billing_term"))
        == str(state.get("billing_term") or BILLING_TERM_STANDARD)
        and str(pending.get("billing_term") or BILLING_TERM_STANDARD)
        != str(pending.get("renewal_billing_term"))
    )

    # ORDER IS LOAD-BEARING: paid → snapshot → grant → usage reset. grant_plan
    # overwrites the subscription row, so the "what were they on before" snapshot
    # has to be taken while it still exists (migration 113 owns that write; we
    # never set prior_plan_id/prior_expires_at from Python).
    prior_plan_id = await run_db(_stamp_prior_snapshot, supabase, payment_id)

    granted = await run_db(
        _grant_plan, supabase, row["user_id"], row["plan_id"], payment_id
    )

    # …and LAST: the purchase zeroes points, OCR pages and library unlocks (137),
    # so the user is unblocked the moment they pay instead of buying a bigger cap
    # they are still sitting on top of. Fires on EVERY paid purchase, renewals
    # included. Non-fatal by design and self-guarding inside the RPC — see
    # _stamp_usage_reset.
    await run_db(_stamp_usage_reset, supabase, payment_id)

    # Buying again IS re-opting in. grant_plan's ON CONFLICT DO UPDATE lists its
    # columns explicitly, so it leaves a standing renewal opt-out alone — and a
    # user who cancelled in June and buys again in July must not be on the Wave 2
    # renewal job's skip list. Done HERE in Python and never inside grant_plan
    # (113's rule: the live money-path RPC is not edited for a side concern).
    # The call never raises: the plan is granted and the money is in.
    await run_db(
        subscription_service.clear_renewal_cancellation, supabase, row["user_id"]
    )
    # …and a new paid grant restarts the dunning ladder, or a declined renewal
    # still mid-ladder reads the NEW term as a due retry and charges the period
    # after it a month early. Same placement rules, same never-raises contract.
    await run_db(
        subscription_service.reset_renewal_ladder, supabase, row["user_id"]
    )

    # ── the scheduled downgrade (pro_plus_tier_and_downgrade.md §4) ────────
    # `renewal_plan_id` is cleared HERE, in Python, never inside grant_plan —
    # the same rule as renewal_cancelled_at above. Two payments clear it:
    #   * any USER-initiated purchase — an upgrade or a re-purchase is a newer
    #     decision than the pending change, and supersedes it (§4.1);
    #   * the downgrade renewal itself — the change has now happened.
    # An ordinary same-plan renewal does NOT: a change scheduled while that
    # charge was in flight is still wanted for the NEXT renewal.
    #   * (239) the renewal that applies a scheduled TERM change on the same
    #     plan — clearing renewal_billing_term with the rest of the change.
    if pending and (not is_renewal or is_scheduled_downgrade or is_scheduled_term_change):
        await run_db(
            subscription_service.clear_scheduled_downgrade, supabase, row["user_id"]
        )

    # ── المشتركون الأوائل: claim the seat (early_adopters.md §1.1, §4) ─────
    # BESIDE grant_plan, never inside it — 113/119/120's rule, the same one the
    # call above is written to — and after the usage reset, because a side
    # concern does not stand in front of the thing that unblocks the customer.
    # Never raises, and carries no guard of its own: idempotency is
    # early_adopter_seats.payment_id UNIQUE, which is exactly what makes the
    # webhook + /verify double-run safe. The wrapper self-guards on pro/max.
    #
    # A RENEWAL NEVER CLAIMS. «المشتركون الأوائل» is the first 100 to PAY, and an
    # automatic charge on a saved card is not a decision the subscriber made
    # today — enrolling them by it would silently sign up existing full-price
    # subscribers (plan §1.2 says the current payers are not enrolled) and burn
    # capacity that belongs to real purchases. There is no discount to cap here
    # either: renewal_service prices with context 'current', so a non-member's
    # renewal is charged the LIST price, and a seat holder's is already covered
    # by the seat they hold. They can still join — by making a real purchase
    # (an upgrade, or a re-buy after a lapse), which is a decision.
    #
    # `initiated_by` is 132's column; a row from before it (or any browser
    # purchase) reads as 'user', which is the branch that claims.
    #
    # ONE renewal does claim: a scheduled downgrade priced from a batch
    # (`promo_batch_id` stamped by renewal_service). It is a decision the user
    # made — they picked the plan and were shown the offer price — and it was
    # charged that offer, so without the seat the next month would step up to
    # list and the tier would read as unused. An ordinary renewal never carries
    # a batch, so it still never claims.
    #
    # A YEARLY row never claims (239, owner 2026-12-08): yearly is priced by
    # its own offer, and a seat would price a later MONTHLY renewal.
    if not is_yearly and (not is_renewal or state.get("promo_batch_id")):
        claim = await run_db(
            subscription_service.claim_early_adopter_seat,
            supabase,
            row["user_id"],
            payment_id,
            plan_id=row.get("plan_id"),
        )
        # Basic's offer has its own ledger (204); the wrapper above is a no-op on
        # basic. A list-priced Basic purchase has no batch and claims nothing.
        if _is_basic_offer_sale(state):
            claim = await run_db(
                subscription_service.claim_basic_offer_seat,
                supabase,
                row["user_id"],
                payment_id,
            )
        # v2 (192): a NEW seat in a batch may have taken it to 90%. Keyed on the
        # row's own promo_batch_id (stamped only while ladder_v2 was on), so a
        # flag-off purchase never reaches it.
        batch_id = state.get("promo_batch_id")
        if batch_id and (claim or {}).get("action") == subscription_service.CLAIM_ACTION_CLAIMED:
            await run_db(_alert_if_batch_near_full, supabase, batch_id)

    if is_scheduled_downgrade:
        # The seat on the plan being LEFT ends at the switch, released
        # 'downgraded' (that tier counts as used, D12). AFTER grant_plan and the
        # claim — 226's order (S2): a promo-priced downgrade's claim has already
        # released the old seat 'downgraded' WITH this payment's id (so a refund
        # gives it back, V5), and the live seat left is the new term's own,
        # which the wrapper and the RPC both leave alone. A list-priced
        # downgrade claims nothing, so this is what ends the old seat. Never
        # raises.
        await run_db(
            subscription_service.release_seat_for_downgrade,
            supabase,
            row["user_id"],
            from_plan_id=pending.get("plan_id"),
            to_plan_id=row.get("plan_id"),
            payment_id=payment_id,
        )

    # ── tokenize (auto-renewal plan §6) ────────────────────────────────────
    # BOTH confirmation paths run this function, which is precisely why the
    # capture lives here and not in verify_payment: 3DS destroys the page, so
    # the callback alone is not sufficient (that is why `on_completed` and the
    # webhook exist at all). The call is idempotent, never raises, and returns
    # immediately when SUBSCRIPTION_AUTO_RENEWAL_ENABLED is off — with the flag
    # down no token is ever extracted, let alone stored.
    #
    # A Tamara row (247) has no card: the customer pays Tamara, never us, so
    # there is nothing to tokenize — and a term bought that way never renews
    # on a stored card (renewal_service refuses a term it did not fund).
    if not activation and _is_moyasar_row(row):
        await payment_method_service.capture_payment_method(supabase, state, fetched)

    # ── الاستخدام الإضافي (240) — a NEW yearly subscription only ──────────
    # After the grant, the usage reset and the card capture: a side concern
    # never stands in front of the plan. Renewals grant nothing (owner
    # 2026-12-08); the RPC re-checks every condition itself (yearly, 'user',
    # moyasar, paid), tops the balance up to the plan's amount, and is
    # idempotent per payment — the verify + webhook double run is safe. Never
    # raises.
    extra_points: Optional[Decimal] = None
    if is_yearly and not is_renewal:
        extra_points = await run_db(_grant_extra_usage, supabase, payment_id)

    await run_db(
        write_audit_log,
        supabase,
        user_id=row["user_id"],
        action="update",
        resource_type="payment_transaction",
        resource_id=payment_id,
        metadata={
            # 255: a waiting plan starting is not a second payment.
            "event": "deferred_plan_started" if activation else "payment_paid",
            "plan_id": row.get("plan_id"),
            "amount_sar": _money(row.get("amount_sar")),
            "provider_ref": (fetched or {}).get("id") or row.get("provider_ref"),
            "prior_plan_id": prior_plan_id,
            # 239/240: present only on a yearly row, so a standard audit row is
            # byte-identical to the pre-239 one.
            **({"billing_term": BILLING_TERM_YEARLY,
                "extra_usage_points": _money(extra_points) if extra_points is not None else None}
               if is_yearly else {}),
        },
    )

    logger.info(
        "payment paid + granted: payment=%s user=%s plan=%s prior=%s expires=%s",
        payment_id, row["user_id"], row.get("plan_id"), prior_plan_id,
        (granted or {}).get("expires_at"),
    )

    # إيصال دفع — plain receipt email, NO tax language (receipt_service owns
    # the rules). Self-claiming (at-most-once across verify/webhook races) and
    # never raises — a lost email must not fail a payment.
    #
    # X Conversions API — Purchase for an X-ad signup (migration 172, X6).
    # FIRST purchase only (claim_x_first_purchase), renewals never; the send is
    # a background task and nothing here waits on X. Never raises.
    #
    # 255: both already ran when a waiting plan was paid (_settle_deferred).
    if not activation:
        await _send_payment_receipt(supabase, updated)
        await x_conversions_service.on_payment_paid(supabase, state)

    return {
        "status": "paid",
        "payment_id": payment_id,
        "granted": True,
        "plan_id": (granted or {}).get("plan_id") or row.get("plan_id"),
        "plan_name_ar": (granted or {}).get("name_ar"),
        "expires_at": (granted or {}).get("expires_at"),
        "amount_sar": _money(updated.get("amount_sar") if updated else row.get("amount_sar")),
    }


async def _mark_failed(supabase: SupabaseClient, row: dict, fetched: dict) -> dict:
    """Terminal failure. Never touches a paid/refunded row — a stale
    ``payment_failed`` retry must not erase a successful payment."""
    payment_id = row["payment_id"]
    if row.get("status") in ("paid", "refunded"):
        logger.warning(
            "failed event for a %s payment=%s — ignored", row.get("status"), payment_id
        )
        return {"status": row.get("status"), "payment_id": payment_id, "granted": False}

    source = fetched.get("source") or {}
    message = source.get("message") if isinstance(source, dict) else None

    # `decline_reason` (migration 133) — the provider's own words, promoted out of
    # raw_payload so declines can be GROUPed BY. Truncated because a provider is
    # free to return an essay, and this column exists to be aggregated, not read
    # as a document; the untruncated original stays in raw_payload.
    #
    # Written through the same tolerant update as everything else here: if 133 has
    # not been applied yet, the column is simply absent and the write must not
    # take a payment row down with it — a lost reason string is a reporting gap,
    # while a failed _mark_failed would leave a dead payment marked live.
    update: dict[str, Any] = {
        "status": "failed",
        "provider_ref": fetched.get("id"),
        "raw_payload": fetched,
    }
    if isinstance(message, str) and message.strip():
        update["decline_reason"] = message.strip()[:500]

    try:
        await run_db(_update_transaction, supabase, payment_id, update)
    except Exception as exc:  # noqa: BLE001
        if "decline_reason" not in update:
            raise
        logger.warning(
            "payment=%s: failure update rejected (%s) — retrying without "
            "decline_reason; apply migration 133 to record it",
            payment_id, exc,
        )
        update.pop("decline_reason")
        await run_db(_update_transaction, supabase, payment_id, update)

    logger.info("payment failed: payment=%s message=%s", payment_id, message)
    return {
        "status": "failed",
        "payment_id": payment_id,
        "granted": False,
        "provider_message": (source.get("message") if isinstance(source, dict) else None),
    }


# ── B5 web → app crossover (Phase 4b, spec §2.2 step 7) ─────────────────────
#
# A web payment refunded AFTER a store took the subscription over: the
# crossover refund of the unused web value (automatic, or the owner's by hand
# in the Moyasar dashboard), or any other refund of a web payment while a store
# bills the plan. The refund is recorded as always (row, receipt), but
# revoke_plan_grant and the seat release are SKIPPED — they would subtract days
# from, or restore a plan over, the store subscription, and release the seat
# the store purchase now holds.
EVENT_REFUND_AFTER_STORE_CROSSOVER = "payment.refund_after_store_crossover"
REVOKE_ACTION_STORE_CROSSOVER = "skipped_store_crossover"


def _crossover_rows(supabase: SupabaseClient, payment_id: str) -> list[dict]:
    """``store_crossover_refunds`` rows naming this web payment. Sync, never
    raises: the table only exists after 194, and before it there are none."""
    try:
        res = (
            supabase.table("store_crossover_refunds")
            .select("id, status, decided_at")
            .eq("web_payment_id", str(payment_id))
            .execute()
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("store_crossover_refunds unreadable for payment=%s (reading none): %s",
                       payment_id, exc)
        return []
    return [r for r in (getattr(res, "data", None) or []) if isinstance(r, dict)]


def _store_crossover(supabase: SupabaseClient, row: dict) -> Optional[dict]:
    """Has a store taken this payment's subscription over? Sync.

    None = no: the refund unwinds the grant exactly as before. Otherwise
    ``{"store": <running store source or None>, "crossovers": [...]}`` — a
    running store plan, OR a crossover row for this payment, is enough.
    """
    crossovers = _crossover_rows(supabase, row["payment_id"])
    user_id = row.get("user_id")
    current = _fetch_subscription(supabase, str(user_id)) if user_id else None
    store_managed = subscription_service.is_store_managed(current)
    if not crossovers and not store_managed:
        return None
    return {
        "store": (current or {}).get("source") if store_managed else None,
        "crossovers": crossovers,
    }


def _settle_crossovers(supabase: SupabaseClient, crossovers: list[dict], provider_ref: Any) -> int:
    """``pending`` → ``refunded`` for the crossover rows this refund settles.
    Conditional on ``status='pending'`` so a decided row is never rewritten.
    Sync, never raises (a missing table is a no-op). Returns rows settled."""
    settled = 0
    for c in crossovers:
        if c.get("status") != "pending" or not c.get("id"):
            continue
        try:
            res = (
                supabase.table("store_crossover_refunds")
                .update({"status": "refunded", "decided_at": _now_iso(),
                         "provider_ref": provider_ref})
                .eq("id", c["id"])
                .eq("status", "pending")
                .execute()
            )
            settled += len(getattr(res, "data", None) or [])
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not settle crossover=%s: %s", c.get("id"), exc)
    return settled


def _log_refund_after_crossover(
    payment_id: Any, user_id: Any, crossover: dict, path: str, settled: int = 0
) -> None:
    """Operator signal; ids only, never raises."""
    logger.warning(
        "%s: payment=%s user=%s store=%s crossover_rows=%d settled=%d path=%s — "
        "refund recorded; grant revoke and seat release SKIPPED",
        EVENT_REFUND_AFTER_STORE_CROSSOVER, payment_id, user_id, crossover.get("store"),
        len(crossover.get("crossovers") or []), settled, path,
    )
    try:
        _logfire.warning(
            EVENT_REFUND_AFTER_STORE_CROSSOVER,
            payment_id=str(payment_id), user_id=str(user_id), store=crossover.get("store"),
            crossover_rows=len(crossover.get("crossovers") or []), settled=settled, path=path,
        )
    except Exception:  # noqa: BLE001
        pass


def _provider_refunded_sar(fetched: dict) -> Optional[str]:
    """Moyasar's own cumulative ``refunded`` (halalas) as a SAR string, or None."""
    value = fetched.get("refunded") if isinstance(fetched, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return _money(Decimal(value) / Decimal(100))


async def _mark_refunded(supabase: SupabaseClient, row: dict, fetched: dict) -> dict:
    """Provider-side refund (webhook path — the self-serve route stamps its own
    fee columns first, so this then finds the row already refunded)."""
    payment_id = row["payment_id"]
    crossover = await run_db(_store_crossover, supabase, row)
    # Already 'refunded' on arrival = the self-serve route (refund_payment) got
    # here first and has ALREADY released the seat — or this is a webhook retry
    # after the first delivery did. Read before the stamp below rewrites it.
    already_refunded = row.get("status") == "refunded"
    # status='refunded' MUST be stamped before the RPC — revoke_plan_grant
    # raises 'payment_not_refunded' on a row that still says paid.
    patch: dict[str, Any] = {}
    if not already_refunded:
        patch = {"status": "refunded", "raw_payload": fetched}
        # A crossover refund is PARTIAL (the unused value): record how much from
        # the provider's own figure, so the receipt and the store side's
        # "remaining" read are right.
        refunded_sar = _provider_refunded_sar(fetched) if crossover is not None else None
        if refunded_sar is not None and row.get("refunded_amount_sar") is None:
            patch["refunded_amount_sar"] = refunded_sar
        await run_db(_update_transaction, supabase, payment_id, patch)

    if crossover is not None:
        # A store bills the plan now (Phase 4b): no grant revoke and no seat
        # release — so the once-per-refund seat rule below never comes into it.
        settled = await run_db(
            _settle_crossovers, supabase, crossover["crossovers"], fetched.get("id")
        )
        _log_refund_after_crossover(payment_id, row.get("user_id"), crossover, "provider", settled)
        # 240: the yearly perk goes with the yearly money, crossover or not.
        if _is_yearly(row):
            await run_db(_void_extra_usage, supabase, payment_id)
        await _send_refund_receipt(supabase, {**row, **patch, "status": "refunded"})
        return {
            "status": "refunded",
            "payment_id": payment_id,
            "revoked": False,
            "revoke_action": REVOKE_ACTION_STORE_CROSSOVER,
        }

    action = await run_db(_revoke_plan_grant, supabase, payment_id)
    logger.info("payment refunded: payment=%s revoke_action=%s", payment_id, action)

    # 240: a refunded yearly payment takes its extra-usage grant back. Here as
    # well as in refund_payment because a dashboard refund only ever reaches us
    # as this event. Idempotent in SQL, so the self-serve route having voided
    # it first makes this a no-op. Never raises.
    if _is_yearly(row):
        await run_db(_void_extra_usage, supabase, payment_id)

    # A refund voids the early-adopter status (§1.5). Handled here as well as in
    # refund_payment because a refund issued from the Moyasar dashboard only ever
    # reaches us as this event, and a refunded buyer who kept the seat would keep
    # the promo price and hold capacity nobody can see.
    #
    # ONCE per refund, never twice: the release is not idempotent. Refunding a
    # switch releases the switch's seat AND gives back the seat it superseded
    # (192 V5); a second release would then take THAT seat — live again, its own
    # purchase still 'paid', so no give-back follows and its tier reads as used.
    # So it runs only when this event is the first to see the refund (a refund
    # from the Moyasar dashboard); after the self-serve route it is skipped.
    if already_refunded:
        logger.info(
            "payment_refunded for an already-refunded payment=%s — seat release "
            "skipped (the self-serve refund already ran it)", payment_id,
        )
    elif _is_yearly(row):
        # 239: a yearly purchase never claimed a seat, so its refund releases
        # none — a seat held from an earlier MONTHLY purchase is not its own.
        logger.info("yearly payment=%s refunded — no seat release (yearly never claims)", payment_id)
    else:
        await run_db(
            subscription_service.release_early_adopter_seat,
            supabase,
            row.get("user_id"),
            reason=subscription_service.RELEASE_REASON_REFUND,
            plan_id=row.get("plan_id"),
        )

    # إيصال استرداد — self-claiming, so if the self-serve route already sent
    # it this is a no-op. Never raises.
    await _send_refund_receipt(supabase, {**row, "status": "refunded"})

    return {
        "status": "refunded",
        "payment_id": payment_id,
        "revoked": action in REVOKE_ACTIONS_OK,
        "revoke_action": action,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 8. /verify — the browser-side sync (called twice per purchase)
# ═══════════════════════════════════════════════════════════════════════════


async def verify_payment(supabase: SupabaseClient, user_id: str, moyasar_id: str) -> dict:
    """Sync our row with Moyasar's truth for ``moyasar_id``.

    Called from two moments, so it is a SYNC, not a paid-assert:
      * ``on_completed``, before the 3DS redirect — status ``initiated``: we
        store the provider id so an abandoned redirect is still recoverable;
      * the callback page — status ``paid`` (grant) or ``failed`` (offer retry).

    Binding: ``metadata.payment_id`` → our row → ``row.user_id == caller``. The
    ``?id=`` in the URL is attacker-controllable and never selects a row alone
    (plan trap 6). Everything unresolvable answers 404 PAYMENT_NOT_FOUND —
    including another user's payment, so this cannot be used as an oracle.
    """
    try:
        fetched = await fetch_payment(moyasar_id)
    except MoyasarUnconfigured:
        raise LunaHTTPException(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            detail=PAYMENTS_UNAVAILABLE_AR,
            headers={"Retry-After": "60"},
        )
    except MoyasarNotFound:
        # Also the test↔live isolation: an id from the other mode is not
        # fetchable with our key, so it can never grant.
        raise LunaHTTPException(
            status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND, detail=PAYMENT_NOT_FOUND_AR
        )
    except MoyasarUnavailable as exc:
        logger.warning("Moyasar unreachable during verify: %s", exc)
        raise LunaHTTPException(
            status_code=503,
            code=ErrorCode.SERVICE_UNAVAILABLE,
            detail=MSG_SERVICE_UNAVAILABLE,
            headers={"Retry-After": "5"},
        )
    except MoyasarError as exc:
        logger.warning("Moyasar error during verify: %s", exc)
        raise LunaHTTPException(
            status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=PROVIDER_ERROR_AR
        )

    if not event_mode_matches(fetched.get("live")):
        logger.error("verify: payment %s mode disagrees with our key — refused", moyasar_id)
        raise LunaHTTPException(
            status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND, detail=PAYMENT_NOT_FOUND_AR
        )

    row = await run_db(_locate_transaction, supabase, fetched)
    if row is None or row.get("user_id") != user_id:
        if row is not None:
            logger.warning(
                "verify: user=%s tried to verify payment=%s owned by %s",
                user_id, row.get("payment_id"), row.get("user_id"),
            )
        raise LunaHTTPException(
            status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND, detail=PAYMENT_NOT_FOUND_AR
        )

    try:
        _assert_matches(row, fetched)
    except MoyasarError as exc:
        logger.error("verify: %s for payment=%s — no grant", exc, row.get("payment_id"))
        raise LunaHTTPException(
            status_code=400, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=PAYMENT_MISMATCH_AR
        )

    provider_status = str(fetched.get("status") or "").lower()

    if provider_status == "paid":
        try:
            return await _mark_paid_and_grant(supabase, row, fetched)
        except Exception as exc:  # noqa: BLE001
            # Money is in and the row says paid; only the grant failed. Do NOT
            # 500 the callback page — report paid+ungranted and let the webhook
            # (or a later /verify) finish the job.
            logger.exception(
                "verify: grant failed after payment=%s was marked paid: %s",
                row.get("payment_id"), exc,
            )
            return {
                "status": "paid",
                "payment_id": row["payment_id"],
                "granted": False,
                "plan_id": row.get("plan_id"),
                "expires_at": None,
            }

    if provider_status == "failed":
        return await _mark_failed(supabase, row, fetched)

    if provider_status == "refunded":
        return await _mark_refunded(supabase, row, fetched)

    # 'initiated' (the pre-3DS on_completed call) and anything else we don't
    # act on: persist the provider id so the payment stays recoverable, grant
    # nothing.
    await run_db(
        _update_transaction,
        supabase,
        row["payment_id"],
        {"provider_ref": fetched.get("id"), "raw_payload": fetched},
    )
    return {
        "status": "pending",
        "payment_id": row["payment_id"],
        "granted": False,
        "provider_status": provider_status or None,
    }


# ═══════════════════════════════════════════════════════════════════════════
# 9. Webhook
# ═══════════════════════════════════════════════════════════════════════════


async def handle_webhook_event(supabase: SupabaseClient, body: dict) -> dict:
    """Process an ALREADY-AUTHENTICATED Moyasar webhook body.

    The body is a trigger, not evidence: the only fields read from it are the
    event ``type``, the ``live`` flag, and the payment ``id``. Everything else
    comes from a fresh ``GET /v1/payments/{id}``.

    Returns a small dict; the route answers 200 for every one of them. The only
    escape hatch is ``WebhookRetryable`` (→ 503) for a transient provider/DB
    failure, where another attempt genuinely helps.
    """
    event = str(body.get("type") or "").strip()
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    moyasar_id = data.get("id") or body.get("id")

    if not event_mode_matches(body.get("live")):
        logger.error(
            "webhook %s ignored: live=%r disagrees with key mode=%r",
            event, body.get("live"), moyasar_mode(),
        )
        return {"status": "ignored", "reason": "mode_mismatch"}

    if event not in HANDLED_EVENTS:
        logger.info("webhook %s ignored (not a handled event)", event or "<none>")
        return {"status": "ignored", "reason": "unhandled_event", "event": event}

    if not moyasar_id or not _is_uuid(moyasar_id):
        logger.warning("webhook %s ignored: no usable payment id", event)
        return {"status": "ignored", "reason": "no_payment_id"}

    try:
        fetched = await fetch_payment(str(moyasar_id))
    except MoyasarNotFound:
        # Unknown to our key (other mode / forged id) — 200 + log, never 5xx.
        logger.warning("webhook %s: payment %s not found for our key", event, moyasar_id)
        return {"status": "ignored", "reason": "provider_not_found"}
    except (MoyasarUnavailable, MoyasarUnconfigured) as exc:
        logger.error("webhook %s: re-fetch failed (%s) — asking for a retry", event, exc)
        raise WebhookRetryable(str(exc))
    except MoyasarError as exc:
        logger.error("webhook %s: re-fetch rejected (%s)", event, exc)
        return {"status": "ignored", "reason": "provider_error"}

    if not event_mode_matches(fetched.get("live")):
        logger.error("webhook %s: fetched payment mode disagrees with our key", event)
        return {"status": "ignored", "reason": "mode_mismatch"}

    try:
        row = await run_db(_locate_transaction, supabase, fetched)
    except Exception as exc:  # noqa: BLE001
        logger.exception("webhook %s: row lookup failed: %s", event, exc)
        raise WebhookRetryable(str(exc))

    if row is None:
        # A replay for a payment we never created (or one already purged).
        logger.warning("webhook %s: no matching payment_transactions row for %s", event, moyasar_id)
        return {"status": "ignored", "reason": "unknown_payment"}

    try:
        _assert_matches(row, fetched)
    except MoyasarError as exc:
        logger.error(
            "webhook %s: %s for payment=%s — no DB write", event, exc, row.get("payment_id")
        )
        return {"status": "ignored", "reason": "amount_mismatch"}

    try:
        if event == EVENT_PAID:
            # Trust the FETCHED status, not the event name.
            if str(fetched.get("status") or "").lower() != "paid":
                logger.warning(
                    "webhook payment_paid but provider status=%r for payment=%s",
                    fetched.get("status"), row.get("payment_id"),
                )
                return {"status": "ignored", "reason": "status_disagrees"}
            result = await _mark_paid_and_grant(supabase, row, fetched)
        elif event in (EVENT_FAILED, EVENT_ABANDONED):
            result = await _mark_failed(supabase, row, fetched)
        elif event == EVENT_REFUNDED:
            result = await _mark_refunded(supabase, row, fetched)
        else:  # pragma: no cover — HANDLED_EVENTS is checked above
            return {"status": "ignored", "reason": "unhandled_event"}
    except Exception as exc:  # noqa: BLE001
        # DB/RPC failure on a verified event: money moved, our books didn't.
        # Ask for a retry rather than silently dropping it.
        logger.exception("webhook %s: processing failed for %s: %s", event, moyasar_id, exc)
        raise WebhookRetryable(str(exc))

    return {"status": "ok", "event": event, **result}


# ═══════════════════════════════════════════════════════════════════════════
# 10. Refund (self-serve, inside 24h)
# ═══════════════════════════════════════════════════════════════════════════


async def refund_payment(supabase: SupabaseClient, user_id: str, payment_id: str) -> dict:
    """Refund ``payment_id`` minus the 2 SAR processing fee, then revoke the term.

    Every guard is server-side: ownership, ``status='paid'``, and the 24h window
    measured from ``paid_at`` (the same clock the copy promises). The fee is a
    module constant — it never arrives from the client — and both the fee and
    the net refunded amount are STAMPED on the row, so a later fee change cannot
    rewrite this refund's history.

    A first-year OFFER purchase stamped ``refund_policy='full_30d'`` (239/242)
    refunds the FULL amount, fee 0.00, for 30 days from ``paid_at`` — only
    while ``yearly_full_refund_available(user, exclude=this row)`` (one per
    person). Every other YEARLY charge (list price, renewal, or the full refund
    already used) refunds for 30 days with the fee deducted (owner 2026-12-13;
    7 days before).
    The term revoke subtracts the 365 days it bought (239's revoke_plan_grant),
    and its extra-usage grant is voided (240).
    """
    row = await run_db(_get_transaction, supabase, payment_id)
    if row is None or row.get("user_id") != user_id:
        raise LunaHTTPException(
            status_code=404, code=ErrorCode.PAYMENT_NOT_FOUND, detail=PAYMENT_NOT_FOUND_AR
        )

    # An App Store / Google Play payment is refunded by the store, never through
    # Moyasar (Phase 4b). Before the status checks, so the answer is the reason.
    # A Tamara row (247) is ours: refunded through Tamara below.
    if not _is_own_row(row):
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_NOT_REFUNDABLE,
            detail=REFUND_STORE_PAYMENT_AR,
        )

    status = row.get("status")
    if status == "refunded":
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_REFUND_WINDOW_CLOSED,
            detail=REFUND_ALREADY_AR,
        )
    if status != "paid":
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_REFUND_WINDOW_CLOSED,
            detail=REFUND_NOT_PAID_AR,
        )

    # عرض الشهر الأول — before the window check, so the answer is the true
    # reason rather than "the window closed". Self-serve only: a refund an
    # operator issues from Moyasar's dashboard arrives as a webhook and is
    # processed by _mark_refunded like any other.
    if _is_non_refundable(row):
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_NOT_REFUNDABLE,
            detail=(
                REFUND_BASIC_OFFER_NOT_REFUNDABLE_AR
                if _is_basic_offer_sale(row)
                else REFUND_NOT_REFUNDABLE_AR
            ),
        )

    # ── the 30-day full refund (239) — read BEFORE the window check ────────
    # The once-per-person rule is asked of the DB (exclude = this row). An
    # unreadable answer is a 503, never a guess either way: guessing "used"
    # could refuse a refund the customer is owed, guessing "unused" could pay
    # out a second full refund.
    full_refund_available: Optional[bool] = None
    if _needs_full_refund_check(row):
        try:
            full_refund_available = await run_db(
                _yearly_full_refund_available, supabase, user_id, payment_id
            )
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "refund: full-refund availability unreadable for payment=%s user=%s: %s",
                payment_id, user_id, exc,
            )
            raise LunaHTTPException(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                detail=MSG_SERVICE_UNAVAILABLE,
                headers={"Retry-After": "5"},
            )
    full_refund = _full_refund_applies(row, full_refund_available)

    paid_at = _parse_ts(row.get("paid_at"))
    window, closed_ar = _refund_window(row, full_refund)
    if paid_at is None or _now() - paid_at > window:
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_REFUND_WINDOW_CLOSED,
            detail=closed_ar,
        )

    # ── refunds unwind NEWEST-FIRST (M-1) ──────────────────────────────────
    # Refunding a rung a later upgrade has already stood on returns the money
    # and keeps the plan: revoke_plan_grant answers `plan_switched` and — quite
    # rightly — refuses to eat days of a plan the user currently pays for.
    # Blocking is chosen over clawing the credit back out of the standing term:
    # that claw-back means converting SAR into days on a plan the customer is
    # still using, from an estimate, destructively, at refund time, with no
    # undo. Refusing moves no money, loses no entitlement, and leaves the
    # customer a working path — refund the newest purchase first, which
    # RESTORES the plan underneath it and un-blocks this one automatically.
    superseding = await run_db(_find_superseding_payment, supabase, user_id, row)
    if superseding is not None:
        logger.warning(
            "refund refused: payment=%s (user=%s plan=%s) was superseded by "
            "payment=%s plan=%s credit=%s — refunds must unwind newest-first",
            payment_id, user_id, row.get("plan_id"), superseding.get("payment_id"),
            superseding.get("plan_id"), _money(superseding.get("upgrade_credit_sar")),
        )
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_REFUND_WINDOW_CLOSED,
            detail=REFUND_SUPERSEDED_AR,
        )

    # ── B5 crossover (Phase 4b), decided BEFORE any money moves ────────────
    # A live crossover row means the unused value is being returned already; a
    # self-serve refund on top would pay it out twice. Otherwise, if a store
    # bills the plan now, the refund proceeds but must not touch the store's
    # subscription or seat (see _mark_refunded).
    crossover = await run_db(_store_crossover, supabase, row)
    if crossover is not None and any(
        c.get("status") != "skipped" for c in crossover["crossovers"]
    ):
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_NOT_REFUNDABLE,
            detail=REFUND_CROSSOVER_AR,
        )

    provider_ref = row.get("provider_ref")
    if not provider_ref:
        logger.error("refund: payment=%s is paid but has no provider_ref", payment_id)
        raise LunaHTTPException(
            status_code=409,
            code=ErrorCode.PAYMENT_REFUND_WINDOW_CLOSED,
            detail=REFUND_NOT_PAID_AR,
        )

    charged_halalas = to_halalas(row.get("amount_sar"))
    # A full refund deducts nothing: Rayhan absorbs the gateway fee (owner
    # 2026-12-08). The explicit amount is still passed to Moyasar below.
    fee_halalas = 0 if full_refund else _refund_fee_halalas(row)
    refund_halalas = charged_halalas - fee_halalas
    if refund_halalas < MIN_HALALAS:
        # Impossible with today's catalog (min charge 49.90); a future cheap
        # plan must not be able to produce a zero/negative refund.
        logger.error(
            "refund: computed %d halalas for payment=%s — below Moyasar's minimum",
            refund_halalas, payment_id,
        )
        raise LunaHTTPException(
            status_code=400, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=REFUND_FAILED_AR
        )

    if _is_tamara_row(row):
        # 247 — the money goes back through Tamara (simplified refund, an
        # EXPLICIT amount: partial when a fee is kept). Tamara takes it off the
        # customer's remaining instalments / returns what they already paid.
        try:
            provider_response = {
                "id": str(provider_ref),
                "provider": PROVIDER_TAMARA,
                "tamara_refund": await tamara_client.refund_order(
                    str(provider_ref),
                    q2(Decimal(refund_halalas) / Decimal(100)),
                    f"Rayhan refund {payment_id}",
                ),
            }
        except tamara_client.TamaraUnconfigured:
            raise LunaHTTPException(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                detail=PAYMENTS_UNAVAILABLE_AR,
                headers={"Retry-After": "60"},
            )
        except tamara_client.TamaraError as exc:
            logger.error("refund: Tamara refused payment=%s: %s payload=%r",
                         payment_id, exc, exc.payload)
            raise LunaHTTPException(
                status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=PROVIDER_ERROR_AR
            )
    else:
        try:
            provider_response = await refund_at_provider(str(provider_ref), refund_halalas)
        except MoyasarUnconfigured:
            raise LunaHTTPException(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                detail=PAYMENTS_UNAVAILABLE_AR,
                headers={"Retry-After": "60"},
            )
        except MoyasarError as exc:
            logger.error("refund: Moyasar refused payment=%s: %s", payment_id, exc)
            raise LunaHTTPException(
                status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=PROVIDER_ERROR_AR
            )

    refunded_sar = q2(Decimal(refund_halalas) / Decimal(100))
    fee_sar = q2(Decimal(fee_halalas) / Decimal(100))

    # Provider-side refund SUCCEEDED past this point. Any failure below leaves
    # money returned with our row still 'paid' — recoverable, because the
    # payment_refunded webhook lands next and runs _mark_refunded.
    updated = await run_db(
        _update_transaction,
        supabase,
        payment_id,
        {
            "status": "refunded",
            "refund_fee_sar": _money(fee_sar),
            "refunded_amount_sar": _money(refunded_sar),
            "raw_payload": provider_response,
        },
    ) or {**row, "status": "refunded"}

    if crossover is not None:
        # A store bills the plan now (Phase 4b): the money is back, and the
        # store's subscription and seat are left alone.
        revoke_action = REVOKE_ACTION_STORE_CROSSOVER
        _log_refund_after_crossover(payment_id, user_id, crossover, "self_serve")
    else:
        # Only now — the RPC refuses a row that is not yet 'refunded'.
        revoke_action = await run_db(_revoke_plan_grant, supabase, payment_id)

        # A refund releases the seat and voids the status (early_adopters.md
        # §1.5) — they may buy back in while seats remain. Same never-raises
        # posture as the revoke above: the money is already back with the
        # customer, so nothing here may turn a completed refund into an error.
        # A YEARLY payment never claimed one (239), so it releases none.
        if not _is_yearly(row):
            await run_db(
                subscription_service.release_early_adopter_seat,
                supabase,
                user_id,
                reason=subscription_service.RELEASE_REASON_REFUND,
                plan_id=row.get("plan_id"),
            )

    # 240: the refunded yearly payment's extra usage goes with it (idempotent;
    # the webhook's _mark_refunded voids again harmlessly). Never raises.
    if _is_yearly(row):
        await run_db(_void_extra_usage, supabase, payment_id)

    await run_db(
        write_audit_log,
        supabase,
        user_id=user_id,
        action="update",
        resource_type="payment_transaction",
        resource_id=payment_id,
        metadata={
            "event": "refunded",
            "plan_id": row.get("plan_id"),
            "refunded_amount_sar": _money(refunded_sar),
            "refund_fee_sar": _money(fee_sar),
            "revoke_action": revoke_action,
            # 239: present only on a yearly row (a standard audit row is
            # byte-identical to the pre-239 one).
            **({"billing_term": BILLING_TERM_YEARLY, "full_refund": full_refund}
               if _is_yearly(row) else {}),
        },
    )

    logger.info(
        "refund complete: payment=%s user=%s refunded=%s fee=%s revoke_action=%s",
        payment_id, user_id, refunded_sar, fee_sar, revoke_action,
    )

    # إيصال استرداد — self-claiming + never raises (see receipt_service).
    await _send_refund_receipt(supabase, updated)

    summary = transaction_summary(updated, full_refund_available=full_refund_available)
    summary["revoked"] = revoke_action in REVOKE_ACTIONS_OK
    summary["revoke_action"] = revoke_action
    return summary


# ═══════════════════════════════════════════════════════════════════════════
# 11. History
# ═══════════════════════════════════════════════════════════════════════════


async def list_history(supabase: SupabaseClient, user_id: str) -> list[dict]:
    """The caller's own receipts, newest first, capped at 50.

    Supersession (M-1) is resolved here rather than per-row because this is the
    only place that holds all of the caller's payments at once — and it must be
    the same predicate ``refund_payment`` enforces, or the list offers a button
    the refund route then 409s.
    """
    rows = await run_db(_list_transactions, supabase, user_id)
    plan_ids = sorted({r.get("plan_id") for r in rows if r.get("plan_id")})
    plans = await run_db(_fetch_plans, supabase, list(plan_ids)) if plan_ids else {}
    # 239: the once-per-person full refund is read ONCE, and only when a paid
    # full_30d purchase is listed. Excluding a row only matters for a REFUNDED
    # one, which is never refundable, so one read with no exclusion is right
    # for every row. Unreadable → the standard rule is quoted (refund_payment
    # re-asks and decides).
    full_refund_available: Optional[bool] = None
    if any(r.get("status") == "paid" and _needs_full_refund_check(r) for r in rows):
        try:
            full_refund_available = await run_db(
                _yearly_full_refund_available, supabase, user_id, None
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("history: full-refund availability unreadable for user=%s: %s",
                           user_id, exc)
            full_refund_available = None
    return [
        transaction_summary(
            row,
            (plans.get(row.get("plan_id")) or {}).get("name_ar"),
            superseded=_is_superseded(row, rows),
            full_refund_available=full_refund_available,
        )
        for row in rows
    ]


# ═══════════════════════════════════════════════════════════════════════════
# 12. Apple Pay merchant validation
# ═══════════════════════════════════════════════════════════════════════════


def _validate_apple_validation_url(validation_url: str) -> str:
    """Apple's session URL, sanity-checked before we hand it to Moyasar.

    The value comes from the browser's ``onvalidatemerchant`` event, so it is
    client-controlled. Restricting it to ``https://*.apple.com`` keeps this
    endpoint from being turned into a request-forwarder aimed at arbitrary hosts.
    """
    url = (validation_url or "").strip()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "apple.com" or host.endswith(".apple.com")):
        raise LunaHTTPException(
            status_code=400,
            code=ErrorCode.PAYMENT_PROVIDER_ERROR,
            detail=APPLEPAY_URL_INVALID_AR,
        )
    return url


async def applepay_session(validation_url: str) -> dict:
    """Proxy ``GET /v1/applepay/initiate`` and return Moyasar's JSON as-is.

    Best-effort by design: the frontend falls back to cards-only when this
    fails, so every failure surfaces as PAYMENT_PROVIDER_ERROR rather than
    taking the checkout page down.
    """
    _secret, publishable = _require_keys()
    settings = get_settings()
    # Belt-and-braces behind the checkout session's `applepay_enabled` flag —
    # the form never calls this while disabled, but the route is authed-public.
    if not settings.MOYASAR_APPLEPAY_ENABLED:
        raise LunaHTTPException(
            status_code=502,
            code=ErrorCode.PAYMENT_PROVIDER_ERROR,
            detail=APPLEPAY_DISABLED_AR,
        )
    url = _validate_apple_validation_url(validation_url)

    try:
        return await _moyasar_request(
            "GET",
            "/applepay/initiate",
            params={
                "validation_url": url,
                "display_name": "ريحان",
                "domain_name": settings.MOYASAR_APPLEPAY_DOMAIN,
                "publishable_api_key": publishable,
            },
            authed=False,          # this endpoint authenticates by publishable key
            retries=1,             # idempotent GET
        )
    except MoyasarError as exc:
        logger.warning("Apple Pay merchant validation failed: %s", exc)
        raise LunaHTTPException(
            status_code=502, code=ErrorCode.PAYMENT_PROVIDER_ERROR, detail=PROVIDER_ERROR_AR
        )
