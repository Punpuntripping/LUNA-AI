"""Per-user usage quota gate — subscription-plan + points based.

Currency: 1 USD = 100 points. LLM spend is tracked internally in USD
(llm_calls.cost_usd); limits are defined in points on the ``plans`` catalog
(migration 068/076) and converted at the gate.

Single source of truth — the ``get_user_quota_state`` RPC (migration 093).
One call returns the whole quota picture, computed server-side:

  * IDENTITY  → the ``user_subscriptions`` row: plan_id, expires_at, and the
    per-user *_override columns. plan_id NULL (or no row) = LOCKED. An expired
    time-boxed plan falls back to the ``free`` plan's limits — the fallback and
    the override resolution happen inside the RPC, so there is exactly one
    definition of "effective limits" (SQL), shared with the operator view
    ``user_subscriptions_live``.
  * USAGE     → the ``llm_calls`` ledger. Every window is derived at read time
    (never materialized — stored counters drift; that was the pre-079 Redis
    bug), so the gate, the dialog, and the operator view always agree. Redis
    is no longer on the quota path.
  * RESET     → ``user_subscriptions.usage_reset_at``, stamped by any paid
    purchase (137). Points and OCR windows count only calls after it; the
    library period is anchored at GREATEST(started_at, usage_reset_at) so a new
    ``period_key`` is minted and the spent unlocks stop matching. The clocks are
    never moved — a purchase buys back the allowance, not a fresh calendar.

Meters and windows:

    ord (الاستخدام)  — fixed 5h *session* block anchored at the first message
                       (migration 083; points) + rolling last-7d *weekly* (points)
    ocr (الاستخراج)  — rolling last-30d (pages)
    library (فتح المصادر)
                     — per-period allowance, counted as SUM(library_unlocks.cost)
                       for the CURRENT period_key. Both the key and its reset
                       instant come from the RPC (migration 105) — never
                       re-derived in Python. Read via ``library_state()``;
                       enforced by backend.app.services.library_service
                       (Layer B), not by ``check()``.

A NULL limit = unlimited (window not enforced); 0 = feature not included.

The gate fires once per message, before OCR + router, from
backend.app.services.message_service. The same module exposes a read-only
report consumed by GET /api/v1/usage → the frontend Usage limits dialog. Both
read the SAME RPC row, so what's shown is exactly what's enforced.

Deep-search plan gate (migration 197, .claude/plans/deep_search_plan_gate.md):
a passing ``check()`` returns a ``DeepSearchGate`` — the same RPC row plus the
plan's ``deep_search_min_points`` / ``deep_search_per_window`` — which rides a
ContextVar into the orchestrator. Every deep_search dispatch (router, the
simple_search fallback, a paused-run resume) asks ``deep_search_block()``
before it starts. No ContextVar (headless editorial) = no gate.

resets_at for a window = oldest-call/anchor + window-length (the soonest the
used figure drops), not a calendar boundary. EXCEPTION (migration 252): a
SPENT rolling points window (weekly, free 30-day) reports when it is back
UNDER its limit (``<period>_frees_at``, see ``_window_reset``). The oldest
call ageing out can free too little, so its time was a promise that broke.

Public API:
    check(redis, supabase, user_id, *, needs_ocr=..., est_ocr_pages=...,
          inflight_runs=..., ...)
        Raises PlanInactive (no plan assigned) or QuotaExceeded on a failing
        (meter, period). When more than one ord window is blown it reports the
        one that binds LONGEST, and every block carries the upgrade ladder that
        would clear that specific window. ``inflight_runs`` > 0 (parallel
        conversations) switches the ord windows to the points-reserve rule.
        Returns the turn's ``DeepSearchGate`` (None when the catalog is
        unreadable — that gate fails OPEN, see ``_deep_search_gate``).
    parallel_cap(supabase, user_id) -> (cap, effective_plan_id)
        plans.max_parallel_runs for the user's EFFECTIVE plan (migration 171).
    deep_search_block(supabase, user_id, gate) -> DeepSearchGated | None
        Whether a NEW deep search may start under ``gate`` (migration 197).
    set_deep_search_gate / reset_deep_search_gate / active_deep_search_gate
        The per-turn ContextVar ``handle_message`` publishes the gate on.
    current_usage_report(redis, supabase, user_id) -> dict
        Read-only snapshot: plan block + every meter+period the UI renders.
    settle_ord / settle_ocr / settle_web (async + _sync variants)
        Retained no-op shims — the llm_calls ledger is authoritative for
        usage, so there is no Redis counter to settle. Kept so existing
        callers (agents.utils.usage_sink) need no import changes.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from redis.asyncio import Redis as AsyncRedis
from supabase import Client as SupabaseClient

from shared.quota.ocr_budget import FREE_MAX_FILE_PAGES, OcrBudget, budget_from_state
from shared.quota.redis_store import Meter

logger = logging.getLogger(__name__)

POINTS_PER_USD = 100.0

# Window lengths. Usage comes from the llm_calls ledger via the
# get_user_quota_state RPC (one row: identity + effective limits + windows).
# The session is a FIXED 5h block anchored at the first message (migration
# 083 — session_oldest carries the active anchor); weekly + ocr are plain
# rolling SUMs over their trailing interval. ``resets_at`` = oldest/anchor +
# window in either case, except a SPENT rolling points window, which reports
# when it is back under its limit (migration 252, ``_window_reset``).
SESSION_WINDOW_S = 5 * 3_600      # fixed 5h session block (anchor + 5h)
WEEK_WINDOW_S = 86_400 * 7        # rolling last 7 days
MONTH_WINDOW_S = 86_400 * 30      # rolling last 30 days (ocr meter)

# Parallel conversations (migration 171, .claude/plans/parallel_conversations.md).
# The ord meter settles AFTER a run, so N sends fired together would all pass a
# near-empty window and overshoot it N-fold. Owner rule 2026-10-04: assume one
# message costs at most 5 points (ledger p95 4.63, p99 6.02) and, while k other
# runs of the same user are in flight, require 5 × (k + 1) points left in every
# limited window. k = 0 keeps the plain `used >= limit` rule untouched.
PARALLEL_RESERVE_POINTS = 5
# A plan missing from the catalog gets the column's DEFAULT — one run at a
# time, the behaviour every plan had before 171.
DEFAULT_MAX_PARALLEL_RUNS = 1
_PARALLEL_CAPS_TTL_S = 60.0

PARALLEL_RESERVE_AR = (
    "لا يكفي رصيدك لتشغيل محادثة إضافية بالتوازي — انتظر انتهاء إحدى المحادثات الجارية"
)


# ── exceptions ──────────────────────────────────────────────────────────────

Period = str  # "session" | "weekly" | "monthly"


@dataclass
class QuotaExceeded(Exception):
    meter: Meter
    period: Period
    used: float    # ord: points; ocr: pages; web: calls
    limit: float
    resets_at: datetime
    # The plan the block was enforced against — the EFFECTIVE one, so an expired
    # paid subscription that fell back to `free` reports "free". The frontend
    # keys the upgrade dialog off this: only a free-plan block offers plans to
    # buy; a paid user who ran their window down gets the reset banner instead.
    plan_id: str | None = None
    # The purchasable plans that would ACTUALLY clear *this* block, cheapest
    # first — see _upgrade_options(). Empty means "waiting is the only option"
    # (a blocked `max`, or the ladder could not be computed), and the frontend
    # renders the banner with no upgrade button. Never a mutable default: a
    # shared list on the class would leak one block's ladder into the next.
    upgrade_options: list[str] = field(default_factory=list)
    # "limit" — the window is genuinely spent (used >= limit).
    # "parallel_reserve" — the window still has points, just not the
    # PARALLEL_RESERVE_POINTS × (k + 1) a send next to k in-flight runs needs.
    # The user is NOT out of points, so the client must not say they are.
    reason: str = "limit"

    def __post_init__(self) -> None:
        super().__init__(
            f"quota_exceeded: {self.meter} {self.period} "
            f"({self.used:.4f}/{self.limit:.4f}) reason={self.reason}"
        )

    def to_event_payload(self) -> dict:
        return {
            "meter": self.meter,
            "period": self.period,
            "used": round(float(self.used), 6),
            "limit": round(float(self.limit), 6),
            "resets_at": self.resets_at.isoformat(),
            "message_ar": (
                PARALLEL_RESERVE_AR if self.reason == "parallel_reserve"
                else _arabic_message(self.meter, self.period, self.limit)
            ),
            "plan_id": self.plan_id,
            "upgrade_options": list(self.upgrade_options or []),
            "reason": self.reason,
        }


PLAN_INACTIVE_AR = "حسابك غير مفعّل بعد. تواصل معنا لتفعيل اشتراكك."


@dataclass
class PlanInactive(Exception):
    """User has no plan assigned (no subscription row, plan_id NULL, or the
    assigned plan is missing from the catalog) — the account is locked until
    the operator assigns a plan. Emitted on the same ``quota_exceeded`` SSE
    event as QuotaExceeded so the frontend banner renders it without a new
    code path."""

    def __post_init__(self) -> None:  # dataclass for symmetry with the others
        super().__init__("plan_inactive")

    def to_event_payload(self) -> dict:
        return {
            "meter": "plan",
            "period": "none",
            "used": 0,
            "limit": 0,
            "resets_at": "",
            "message_ar": PLAN_INACTIVE_AR,
            # No plan assigned at all — deliberately NOT "free". An unactivated
            # account is an operator problem, not something buying a plan fixes,
            # so this must never open the upgrade dialog.
            "plan_id": None,
            # Same reason: there is no plan to sell here. An empty ladder is the
            # honest answer — buying anything leaves the account just as locked.
            "upgrade_options": [],
        }


_AR_METER = {
    "ocr": "استخراج النص",
    "ord": "الاستخدام",
    "web": "البحث على الإنترنت",
    "library": "فتح المصادر",
}
_AR_MONTHLY = {
    "ord": "تم تجاوز الحدّ الشهري للاستخدام.",
    "ocr": "تم تجاوز الحدّ الشهري لاستخراج النص.",
    "web": "تم تجاوز الحدّ الشهري للبحث على الإنترنت.",
}

# The library meter's single period is the subscription/calendar window carried
# on library_unlocks.period_key (D8/D9) — one label, hence period == "period".
LIBRARY_QUOTA_EXHAUSTED_AR = "تم استهلاك رصيد فتح المصادر لهذه الفترة."


def _arabic_message(meter: Meter, period: Period, limit: float) -> str:
    if limit <= 0:
        return f"باقتك الحالية لا تشمل {_AR_METER.get(meter, meter)}."
    if meter == "library":
        return LIBRARY_QUOTA_EXHAUSTED_AR
    if period == "session":
        return "تم تجاوز حدّ الاستخدام لكل 5 ساعات."
    if period == "weekly":
        return "تم تجاوز حدّ الاستخدام الأسبوعي (7 أيام)."
    if period == "monthly":
        return _AR_MONTHLY.get(meter, _AR_MONTHLY["ord"])
    return f"تم تجاوز حدّ {_AR_METER.get(meter, meter)}."


# ── fail-closed "unknown" exception ──────────────────────────────────────────

QUOTA_UNAVAILABLE_AR = (
    "تعذّر التحقق من حدود الاستخدام مؤقتًا. الرجاء المحاولة مرة أخرى بعد قليل."
)


@dataclass
class QuotaUnavailable(Exception):
    """Raised by ``check`` when the quota state is genuinely unknowable — the
    get_user_quota_state RPC failed. The gate fails CLOSED here: blocking new
    spend on an unknowable answer is the gate's entire job.
    """

    meter: Meter
    period: Period

    def __post_init__(self) -> None:
        super().__init__(f"quota_unavailable: {self.meter} {self.period}")

    def to_event_payload(self) -> dict:
        return {
            "meter": self.meter,
            "period": self.period,
            "message_ar": QUOTA_UNAVAILABLE_AR,
        }


# ── the single quota-state read (RPC, migration 093) ─────────────────────────

async def _quota_state(supabase: SupabaseClient, user_id: str) -> dict[str, Any] | None:
    """One read shared by the gate and the report (and, server-side, the
    ``user_subscriptions_live`` operator view): the get_user_quota_state RPC
    returns plan identity, EFFECTIVE limits (expired→free fallback + overrides
    already applied), and the rolling usage windows in a single row. Returns
    None when the user has no subscription row (treated as locked). Raises on
    DB failure — callers decide fail-closed (gate) vs propagate (report →
    dialog error state).

    A spent rolling points window also gets its ``<period>_frees_at`` here
    (``_attach_frees_at``), so every reader of the row tells the same time."""
    def _call() -> dict[str, Any] | None:
        res = supabase.rpc("get_user_quota_state", {"p_user_id": user_id}).execute()
        rows = getattr(res, "data", None) or []
        row = rows[0] if rows else None
        if row is not None:
            _attach_frees_at(supabase, user_id, row)
        return row
    return await asyncio.to_thread(_call)


# ── when a spent rolling window is usable again (migration 252) ──────────────
#
# Owner report 2026-12-16: blocked weekly, told "29 minutes", then "one day".
# The countdown was the oldest call + 7 days. That is when the used figure
# first DROPS: a tiny oldest call aged out, the user was still over, and the
# next time showed up. For a spent window the true time is when enough has
# aged out to leave less than the limit. Only the database can walk the
# calls, so get_user_window_frees_at does it, given the EFFECTIVE limits this
# row already resolved.
#
# Only the two ROLLING point windows need it. The session is a fixed 5h block
# that empties at anchor + 5h, so its countdown was already true.
# Asked only when a window is spent, which is rare, so a send under its
# limits pays no second read. Best-effort: a failed read logs and the old
# countdown stands. It never blocks or passes a send: enforcement is
# used >= limit on the row itself, untouched.

#: period → (limit column, cost column, RPC limit argument)
_ROLLING_POINT_WINDOWS: dict[str, tuple[str, str, str]] = {
    "weekly": ("points_weekly", "weekly_cost", "p_weekly_limit_usd"),
    "monthly": ("points_monthly", "monthly_cost", "p_monthly_limit_usd"),
}


def _window_spent(st: dict[str, Any], limit_key: str, cost_key: str) -> bool:
    return (
        st.get(limit_key) is not None
        and float(st.get(cost_key) or 0.0) * POINTS_PER_USD >= float(st[limit_key])
    )


def _attach_frees_at(supabase: SupabaseClient, user_id: str, st: dict[str, Any]) -> None:
    """Set ``st["<period>_frees_at"]`` for each spent rolling points window.
    Sync (runs inside _quota_state's thread). Never raises."""
    args: dict[str, Any] = {"p_user_id": user_id, "p_weekly_limit_usd": None,
                            "p_monthly_limit_usd": None}
    spent: list[str] = []
    for period, (limit_key, cost_key, arg) in _ROLLING_POINT_WINDOWS.items():
        if _window_spent(st, limit_key, cost_key):
            spent.append(period)
            args[arg] = float(st[limit_key]) / POINTS_PER_USD
    if not spent:
        return
    try:
        res = supabase.rpc("get_user_window_frees_at", args).execute()
        rows = getattr(res, "data", None) or []
        got = rows[0] if rows and isinstance(rows[0], dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("quota: get_user_window_frees_at failed — oldest-call countdown stands: %s", exc)
        return
    for period in spent:
        frees = _parse_ts(got.get(f"{period}_frees_at"))
        if frees is not None:
            st[f"{period}_frees_at"] = frees.isoformat()


def _window_reset(st: dict[str, Any], period: str, oldest_key: str, window_s: int) -> datetime:
    """The countdown for an ord window of the row. A spent rolling window
    reports when it is back under its limit (``<period>_frees_at``). Every
    other case, and a missing or already-past value, falls back to
    ``_rolling_reset``: oldest call or anchor + window."""
    frees = _parse_ts(st.get(f"{period}_frees_at")) if period in _ROLLING_POINT_WINDOWS else None
    if frees is not None and frees.tzinfo is None:
        frees = frees.replace(tzinfo=timezone.utc)
    if frees is not None and frees > datetime.now(timezone.utc):
        return frees
    return _rolling_reset(st.get(oldest_key), window_s)


async def ocr_budget(supabase: SupabaseClient, user_id: str) -> "OcrBudget":
    """The user's OCR page budget for the OCR runner (plan ocr_page_budget.md).

    The same RPC row the gate reads, so the runner plans against exactly what
    the gate enforced a moment earlier. A user with no plan (locked) gets a zero
    budget and the free plan's per-file page cap. Raises on DB failure — the runner then leaves its files unread for
    the next turn instead of spending pages it cannot count.
    """
    st = await _quota_state(supabase, user_id)
    if st is None or st.get("locked"):
        return OcrBudget(
            total=0, used=0, per_file_cap=1, max_file_pages=FREE_MAX_FILE_PAGES,
        )
    return budget_from_state(st)


def _rolling_reset(oldest_iso: Any, window_seconds: int) -> datetime:
    """When the used figure first drops for a window: the oldest call in the
    window (or the session anchor) ages out at ``oldest + window_length``.
    Falls back to ``now + window_length`` when the window is empty / the
    timestamp is unknown."""
    now = datetime.now(timezone.utc)
    if oldest_iso:
        try:
            o = datetime.fromisoformat(str(oldest_iso).replace("Z", "+00:00"))
            r = o + timedelta(seconds=window_seconds)
            if r > now:
                return r
        except Exception:
            pass
    return now + timedelta(seconds=window_seconds)


def _parse_ts(value: Any) -> datetime | None:
    """Parse a PostgREST timestamptz string into an aware datetime, or None."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:  # noqa: BLE001
        return None


# ── the library meter (فتح المصادر) ──────────────────────────────────────────
#
# Unlike ord/ocr this meter is NOT a rolling window over llm_calls: it is a
# per-period allowance counted as SUM(library_unlocks.cost) for the CURRENT
# period_key. Both the key and its reset instant are derived in SQL (migration
# 105) precisely so Python never re-derives a period boundary and drifts from
# what the ledger rows were stamped with. Read them off the RPC row; never
# recompute them here.


@dataclass
class LibraryQuotaState:
    """The library allowance for one user, as of one RPC read.

    ``limit``      — None = unlimited (dev); 0 = the account is locked/not
                     entitled. Never negative.
    ``used``       — SUM(cost) already charged to ``period_key``.
    ``period_key`` — the period a NEW unlock would be stamped with. None means
                     there is no chargeable period (locked account) — a ledger
                     row cannot even be written (period_key is NOT NULL).
    ``is_paid``    — the §1.2 access predicate's first clause: the EFFECTIVE
                     plan (post expired→free fallback) is not free/None.
    """

    limit: Optional[int]
    used: int
    period_key: Optional[str]
    resets_at: Optional[datetime]
    effective_plan_id: Optional[str]
    locked: bool
    is_paid: bool

    @property
    def remaining(self) -> Optional[int]:
        """Unlocks left this period; ``None`` when unlimited."""
        if self.limit is None:
            return None
        return max(0, int(self.limit) - int(self.used))

    def has_room(self, cost: int) -> bool:
        """Whether a charge of ``cost`` fits in the current period.

        Unlimited (``limit is None``) always fits. A locked account never does
        — it has no period_key to stamp a row with.
        """
        if self.locked or self.period_key is None:
            return False
        if self.limit is None:
            return True
        return int(self.used) + max(0, int(cost)) <= int(self.limit)


def _library_state_from_row(st: dict[str, Any] | None) -> LibraryQuotaState:
    """Project a get_user_quota_state row onto the library meter. Pure."""
    if st is None or st.get("locked"):
        return LibraryQuotaState(
            limit=0, used=0, period_key=None, resets_at=None,
            effective_plan_id=None, locked=True, is_paid=False,
        )
    raw_limit = st.get("library_unlocks_limit")
    limit = None if raw_limit is None else max(0, int(raw_limit))
    period_key = st.get("library_period_key") or None
    effective_plan_id = st.get("effective_plan_id") or None
    return LibraryQuotaState(
        limit=limit,
        used=int(st.get("library_unlocks_used") or 0),
        period_key=period_key,
        resets_at=_parse_ts(st.get("library_period_resets_at")),
        effective_plan_id=effective_plan_id,
        # No period_key => nothing can be charged; treat it as locked rather
        # than as "unlimited free unlocks".
        locked=period_key is None,
        is_paid=effective_plan_id not in (None, "free"),
    )


async def library_state(supabase: SupabaseClient, user_id: str) -> LibraryQuotaState:
    """The user's current library allowance — ONE read of the same RPC row the
    points/OCR gate and the usage dialog use. Raises on DB failure (the caller
    decides: Layer B refuses the reveal rather than granting it for free)."""
    return _library_state_from_row(await _quota_state(supabase, user_id))


# ── the upgrade ladder (block path only) ────────────────────────────────────
#
# Usage is a rolling SUM over llm_calls, not a balance: re-buying the same plan
# leaves the same spend sitting in the same window against the same cap. Only a
# HIGHER limit on the window that blocked you clears the block, so the ladder is
# not a generic upsell list — it is "the plans that would actually unblock you".

# (meter, period) → the plans column that governs that window. A block on a
# window with no column here yields an empty ladder rather than a guess.
_LIMIT_COLUMN: dict[tuple[str, str], str] = {
    ("ord", "session"): "points_session",
    ("ord", "weekly"): "points_weekly",
    ("ord", "monthly"): "points_monthly",
    ("ocr", "monthly"): "ocr_pages_monthly",
    ("web", "monthly"): "web_calls_monthly",
    # The deep-search plan gate's count block (migration 197). NULL = no cap, so
    # every paid plan beats free's 1 — the same NULL-is-unlimited rule.
    ("deep_search", "window"): "deep_search_per_window",
}


def _price(value: Any) -> float | None:
    """plans.price_sar as a float. numeric(10,2) arrives from PostgREST as a
    float or a string depending on the client version; NULL = not purchasable."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _upgrade_options(
    supabase: SupabaseClient,
    plan_id: str | None,
    meter: Meter,
    period: Period,
) -> list[str]:
    """The plans a blocked user could buy that would clear THIS block, ordered
    cheapest first. Empty = waiting is the only option (a blocked ``max``).

    ONE read of the small ``plans`` catalog; every comparison is then done in
    Python because both sides of both filters live in that same table (PostgREST
    cannot compare a column to another row's value). Called only on the block
    path — blocks are rare, so the extra round trip is free.

    Two filters, both load-bearing:

    * **price** — only plans priced strictly ABOVE the current one. This mirrors
      the ``PLAN_RANK`` downgrade guard in payment_service, so the dialog can
      never offer something checkout would refuse. A current plan with a NULL
      price (free / marketing_* / dev) is below every priced plan, so all of
      them qualify.
    * **strictly greater limit on the BLOCKING window** — offering a plan that
      does not raise the limit that blocked you is the same error as offering a
      downgrade. This is what makes ``marketing_lawyer`` fall out for free: on a
      *session* block their 15 ties ``pro``'s 15, so only ``max`` (75) is
      offered; on a *weekly* block both ``pro`` and ``max`` clear it.

    NULL limits follow the module-wide convention — NULL = unlimited, so a
    candidate's NULL beats any number (this is what offers all three paid plans
    to a free user blocked on the 30-day window they alone carry, since paid
    plans keep ``points_monthly`` NULL after 129), while a NULL on the CURRENT
    plan means the window is unenforceable and nothing can beat it.
    """
    column = _LIMIT_COLUMN.get((str(meter), str(period)))
    if column is None:
        return []

    def _call() -> list[dict[str, Any]]:
        res = supabase.table("plans").select(f"plan_id, price_sar, {column}").execute()
        return list(getattr(res, "data", None) or [])

    rows = await asyncio.to_thread(_call)

    current = next((r for r in rows if r.get("plan_id") == plan_id), None)
    if current is None:
        # The enforced plan is not in the catalog (or there is none). Without its
        # price and limit there is no honest comparison to make, so offer
        # nothing — failing towards "wait" never sells a plan that would not
        # help.
        logger.warning("upgrade ladder: plan %r not in the catalog", plan_id)
        return []

    # A current limit of 0 is "the plan does not include this" (free + OCR), NOT
    # "no allowance to beat": every priced plan carrying a positive limit clears
    # it, so plain `>` is exactly right and must not be guarded away.
    current_limit = current.get(column)
    if current_limit is None:
        # Unlimited on the blocking window — an unlimited window cannot block, so
        # this is unreachable in practice. Fail quiet (nothing beats unlimited)
        # rather than falling through to "offer the whole catalog".
        return []
    current_price = _price(current.get("price_sar"))

    ladder: list[tuple[float, str]] = []
    for row in rows:
        pid = row.get("plan_id")
        if not pid or pid == plan_id:
            continue                      # re-buying the same plan clears nothing
        price = _price(row.get("price_sar"))
        if price is None:
            continue                      # not purchasable (free / marketing_* / dev)
        if current_price is not None and price <= current_price:
            continue                      # downgrade or sidestep — checkout refuses it
        limit = row.get(column)
        # `limit is None` is UNLIMITED and therefore beats every finite number —
        # it must not poison the comparison the way SQL's `NULL > 5` would. This
        # single condition is what keeps the flagship path working: after 129 the
        # paid plans all carry points_monthly = NULL, so a free user blocked on
        # the 30-day window would otherwise be offered nothing at all.
        if limit is not None and float(limit) <= float(current_limit):
            continue                      # would not raise the limit that blocked them
        ladder.append((price, str(pid)))

    ladder.sort(key=lambda item: (item[0], item[1]))
    return [pid for _, pid in ladder]


async def _quota_block(
    supabase: SupabaseClient,
    plan: str | None,
    meter: Meter,
    period: Period,
    used: float,
    limit: float,
    resets_at: datetime,
    reason: str = "limit",
) -> QuotaExceeded:
    """Build the QuotaExceeded for a confirmed block, ladder included.

    The ladder is best-effort by construction: a failure computing an upsell
    must never turn a clean quota block into a 500, so any exception degrades to
    an empty list (banner, no upgrade button) and is logged.
    """
    try:
        options = await _upgrade_options(supabase, plan, meter, period)
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "upgrade ladder failed for plan=%s %s/%s (block stands, no options "
            "offered): %s", plan, meter, period, exc,
        )
        options = []
    return QuotaExceeded(meter, period, used, limit, resets_at, plan, options, reason)


# ── per-plan rules from the catalog (migrations 171 + 197) ──────────────────
#
# plans.max_parallel_runs and the deep-search gate columns are deliberately NOT
# get_user_quota_state columns: widening that RETURNS TABLE forces a DROP +
# rebuild of user_subscriptions_live (137 keeps the signature byte-identical for
# exactly that reason; 129/129a lost security_invoker that way). So they are a
# separate read of the tiny plans catalog, keyed by the EFFECTIVE plan the RPC
# resolves, and cached in-process — tunable by an UPDATE, live within a minute.


@dataclass(frozen=True)
class _PlanRules:
    """The catalog columns enforced outside the RPC, for one plan.

    ``max_parallel_runs`` None = the column is NULL (the caller's default).
    ``deep_search_min_points`` — a NEW deep search needs ``remaining >=`` it
    (block when ``remaining < value``); None = no floor.
    ``deep_search_per_window`` — deep searches allowed per rolling 30 days
    (>= 1, a CHECK in 197); None = no cap.
    """

    max_parallel_runs: Optional[int] = None
    deep_search_min_points: Optional[float] = None
    deep_search_per_window: Optional[int] = None
    # plans.price_sar — None = not purchasable (free / marketing_* / dev).
    price_sar: Optional[float] = None


_plan_rules_cache: dict[str, _PlanRules] | None = None
_plan_rules_at: float = 0.0


def _opt_int(value: Any, *, floor: int) -> Optional[int]:
    if value is None:
        return None
    try:
        return max(floor, int(value))
    except (TypeError, ValueError):
        return None


def _opt_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _load_plan_rules(supabase: SupabaseClient) -> dict[str, _PlanRules]:
    # `*`, not a column list: a backend that ships ahead of migration 197 then
    # reads rows WITHOUT the deep_search_* keys (= no gate) instead of 400ing the
    # parallel-cap read — which fails closed — for every user with a run live.
    res = supabase.table("plans").select("*").execute()
    rules: dict[str, _PlanRules] = {}
    for row in getattr(res, "data", None) or []:
        pid = row.get("plan_id")
        if not pid:
            continue
        rules[str(pid)] = _PlanRules(
            max_parallel_runs=_opt_int(row.get("max_parallel_runs"), floor=1),
            deep_search_min_points=_opt_float(row.get("deep_search_min_points")),
            deep_search_per_window=_opt_int(row.get("deep_search_per_window"), floor=1),
            price_sar=_price(row.get("price_sar")),
        )
    return rules


async def _plan_rules(supabase: SupabaseClient) -> dict[str, _PlanRules]:
    """plan_id → _PlanRules, cached ~60s. On a failed read a stale cache is
    served (logged); with nothing cached the error propagates and the caller
    decides (parallel cap: fail closed; usage report: the default; deep-search
    gate: open)."""
    global _plan_rules_cache, _plan_rules_at
    now = time.monotonic()
    if _plan_rules_cache is not None and now - _plan_rules_at < _PARALLEL_CAPS_TTL_S:
        return _plan_rules_cache
    try:
        rules = await asyncio.to_thread(_load_plan_rules, supabase)
    except Exception as exc:  # noqa: BLE001
        if _plan_rules_cache is not None:
            logger.warning("plans catalog read failed, serving stale cache: %s", exc)
            return _plan_rules_cache
        raise
    _plan_rules_cache, _plan_rules_at = rules, now
    return rules


async def _parallel_caps(supabase: SupabaseClient) -> dict[str, int]:
    """plan_id → max_parallel_runs (plans with a NULL cap omitted — the caller
    applies DEFAULT_MAX_PARALLEL_RUNS). Same cache and failure rules as
    ``_plan_rules``."""
    rules = await _plan_rules(supabase)
    return {
        pid: r.max_parallel_runs
        for pid, r in rules.items()
        if r.max_parallel_runs is not None
    }


def _reset_parallel_caps_cache() -> None:
    """Test hook — drop the in-process plan-rules cache (caps + gate columns)."""
    global _plan_rules_cache, _plan_rules_at
    _plan_rules_cache, _plan_rules_at = None, 0.0


def _row_plan(st: dict[str, Any]) -> str | None:
    """The plan actually being enforced — post expiry fallback (RPC-resolved)."""
    return st.get("effective_plan_id") or st.get("plan_id")


async def parallel_cap(supabase: SupabaseClient, user_id: str) -> tuple[int, str | None]:
    """(max_parallel_runs, effective_plan_id) for the user.

    Reads the SAME get_user_quota_state row the gate does, so the expired→free
    fallback is the RPC's, never re-derived here. Fails closed like ``check``:
    an unreadable state or catalog raises ``QuotaUnavailable``; a locked
    account raises ``PlanInactive``. Called only when the user already has a
    run in flight — a lone send never pays for this read.
    """
    try:
        st = await _quota_state(supabase, user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("quota state RPC failed in parallel cap (fail closed): %s", e)
        raise QuotaUnavailable("ord", "weekly")
    if st is None or st.get("locked"):
        raise PlanInactive()
    plan = _row_plan(st)
    try:
        caps = await _parallel_caps(supabase)
    except Exception as e:  # noqa: BLE001
        logger.warning("plans.max_parallel_runs read failed (fail closed): %s", e)
        raise QuotaUnavailable("ord", "weekly")
    return caps.get(str(plan), DEFAULT_MAX_PARALLEL_RUNS), plan


# ── paid-only features (owner 2026-11-25) ───────────────────────────────────
#
# Three features belong to the PAID plans only — the ones with a price:
# the writer (a drafted document; its plan may still be shown), the sources
# behind an answer, and saving a document as PDF / Word (copy stays open).
# Every plan without a price is refused: free AND every marketing_* trial,
# including trials already running. ``dev`` (the internal test grant) keeps
# them. The plan is the EFFECTIVE one (an expired pro is free here).
#
# Fails OPEN (logged) on an unreadable state or catalog: refusing a paying
# customer the feature they bought is worse than a trial user getting one
# document through during an outage.

PAID_FEATURE_GRANTS: frozenset[str] = frozenset({"dev"})

PaidFeature = Literal["writer", "export"]

PAID_FEATURE_MESSAGE_AR: dict[str, str] = {
    "writer": "كتابة المستندات متاحة في الباقات المدفوعة.",
    "export": "حفظ المستندات بصيغة PDF أو Word متاح في الباقات المدفوعة. يمكنك نسخ النص.",
}


@dataclass(frozen=True)
class PaidFeatureAccess:
    """Whether the user's EFFECTIVE plan carries the paid-only features.

    ``upgrade_options`` — the priced plans, cheapest first (empty when
    ``allowed``). Same contract as ``QuotaExceeded.upgrade_options``.
    """

    allowed: bool
    plan_id: Optional[str]
    upgrade_options: tuple[str, ...] = ()

    def event_payload(self, feature: PaidFeature) -> dict:
        """The ``paid_feature_gated`` SSE payload / 403 body extras."""
        return {
            "feature": feature,
            "plan_id": self.plan_id,
            "upgrade_options": list(self.upgrade_options),
            "message_ar": PAID_FEATURE_MESSAGE_AR[feature],
        }


def _paid_access_from(
    plan: Optional[str], rules: dict[str, _PlanRules]
) -> PaidFeatureAccess:
    """Pure: the access verdict for ``plan`` against the catalog."""
    r = rules.get(str(plan)) if plan else None
    allowed = bool(plan) and (
        str(plan) in PAID_FEATURE_GRANTS or (r is not None and r.price_sar is not None)
    )
    if allowed:
        return PaidFeatureAccess(allowed=True, plan_id=plan)
    ladder = sorted(
        (r2.price_sar, pid) for pid, r2 in rules.items() if r2.price_sar is not None
    )
    return PaidFeatureAccess(
        allowed=False, plan_id=plan, upgrade_options=tuple(pid for _, pid in ladder),
    )


async def paid_feature_access(
    supabase: SupabaseClient, user_id: str
) -> PaidFeatureAccess:
    """The user's access to the paid-only features. Never raises (fails open)."""
    try:
        st = await _quota_state(supabase, user_id)
        rules = await _plan_rules(supabase)
    except Exception as exc:  # noqa: BLE001
        logger.warning("paid-feature check failed — open for this request: %s", exc)
        return PaidFeatureAccess(allowed=True, plan_id=None)
    plan = None if (st is None or st.get("locked")) else _row_plan(st)
    return _paid_access_from(plan, rules)


# ── the deep-search plan gate (migration 197) ───────────────────────────────
#
# The points gate stops a send whose window is SPENT; it cannot stop a deep
# search — the heaviest thing a turn does (cheapest real run 2.68 pts, median
# 5.14, p90 9.16) — from STARTING on a near-empty window, and it has no notion
# of "how many". Owner rules 2026-10-30:
#
#   free  — 1 deep search per rolling 30 days, and none with < 2 points left;
#   basic — none with ≤ 1 point left (min 1.01 under the `remaining < min` rule);
#   pro / max / dev / marketing_* — no gate (NULL columns).
#
# Neither threshold prevents an overrun; the gate only stops a NEW search from
# starting. Both values are plans columns, tunable with an UPDATE.
#
# Evaluated per DISPATCH, not per send: whether a turn becomes a deep search is
# the router's (or simple_search's) call, made after check() ran. check()
# packages what it already read into a DeepSearchGate, message_service hands it
# to handle_message (ContextVar), and the orchestrator asks deep_search_block()
# at each deep_search entry point. Points spent earlier in the SAME turn (the
# router, a simple_search run before its fallback) are not in the snapshot —
# accepted (≤ ~0.5 pt).

DEEP_SEARCH_WINDOW_S = MONTH_WINDOW_S  # free's count window = its points window

# (period, limit, used cost, oldest, length) for the three ord windows of the
# RPC row, in check()'s tie order — shorter window first.
_ORD_WINDOWS: tuple[tuple[Period, str, str, str, int], ...] = (
    ("session", "points_session", "session_cost", "session_oldest", SESSION_WINDOW_S),
    ("weekly", "points_weekly", "weekly_cost", "weekly_oldest", WEEK_WINDOW_S),
    ("monthly", "points_monthly", "monthly_cost", "monthly_oldest", MONTH_WINDOW_S),
)


def spent_ord_window(st: dict[str, Any]) -> tuple[Period, datetime] | None:
    """The ord window a user is stuck behind right now: among the limited
    windows with ``used >= limit``, the one with the FURTHEST reset (ties keep
    the shorter window) — check()'s binding rule. None = every limited window
    still has points. Ignores extra usage and the parallel reserve: it answers
    "is this user out of points", not "would this send pass"."""
    spent = [
        (period, _window_reset(st, period, oldest_key, window_s))
        for period, limit_key, cost_key, oldest_key, window_s in _ORD_WINDOWS
        if st.get(limit_key) is not None
        and float(st.get(cost_key) or 0.0) * POINTS_PER_USD >= float(st[limit_key])
    ]
    return max(spent, key=lambda w: w[1]) if spent else None


@dataclass(frozen=True)
class OrdStanding:
    """Where a user stands on points now (the «تجدّد رصيدك» push asks this)."""
    locked: bool                     # no plan row / locked: never "back"
    period: Period | None = None     # the binding spent window; None = points left
    resets_at: datetime | None = None


async def ord_standing(supabase: SupabaseClient, user_id: str) -> OrdStanding:
    """One get_user_quota_state read → ``OrdStanding``. Raises on DB failure."""
    st = await _quota_state(supabase, user_id)
    if st is None or st.get("locked"):
        return OrdStanding(locked=True)
    spent = spent_ord_window(st)
    if spent is None:
        return OrdStanding(locked=False)
    return OrdStanding(locked=False, period=spent[0], resets_at=spent[1])

# Copy owner-approved 2026-10-30 (deep_search_plan_gate.md §7). This
# is the ONE place the gate's Arabic lives on the backend. Latin digits only.
#
# The REPLY is the turn's assistant message: streamed as `token`s and persisted
# like any reply, so a shipped app build that drops the unknown
# `deep_search_gated` event still shows it, and the router reads it next turn.
# No date in it — the saved row outlives any countdown; clients render
# `resets_at` live instead.
DEEP_SEARCH_GATED_REPLY_AR = {
    "free_limit": (
        "يحتاج هذا الطلب إلى بحث عميق، وقد استخدمت البحث العميق المتاح في "
        "باقتك لهذه الفترة ({limit} بحث عميق كل 30 يوماً). يمكنك طرح سؤال "
        "مباشر لا يحتاج إلى بحث عميق، أو {upgrade} للمتابعة فوراً."
    ),
    "low_points": (
        "يحتاج هذا الطلب إلى بحث عميق، ورصيدك المتبقي من النقاط لا يكفي لبدء "
        "بحث عميق جديد. يمكنك طرح سؤال مباشر لا يحتاج إلى بحث عميق، أو انتظار "
        "تجدّد نقاطك، أو {upgrade} للمتابعة فوراً."
    ),
}
_UPGRADE_FREE_AR = "الاشتراك في إحدى الباقات المدفوعة"
_UPGRADE_PAID_AR = "ترقية باقتك"
# The banner line beside the upgrade button (the SSE event's `message_ar`).
DEEP_SEARCH_GATED_MESSAGE_AR = {
    "free_limit": "استخدمت البحث العميق المتاح في باقتك لهذه الفترة.",
    "low_points": "رصيدك المتبقي لا يكفي لبدء بحث عميق جديد.",
}


# ── الاستخدام الإضافي — extra usage (migration 240, yearly_and_extra_usage.md) ─
#
# A YEARLY subscriber holds an extra-usage balance (grants with their own
# expiry, spend derived from the llm_calls of tagged messages — never a stored
# counter). It is spent AUTOMATICALLY: when the 5-hour session or the weekly
# limit is genuinely USED UP (used >= limit), ``check`` reads the balance and,
# if points remain, ADMITS the send on extra instead of raising. A reserve-only
# shortfall (the window still has points, just not the parallel reserve) never
# draws on extra: it blocks with ``parallel_reserve`` exactly as before — the
# composer's «انتهى حدّ …» notice must never show while points remain.
# message_service then tags the user message in ``extra_usage_messages`` and
# 240's ``get_user_usage_windows`` bills its calls to the balance instead of
# the windows. Read ONLY on the breach path — a send within limits never pays
# for the read.
EXTRA_USAGE_PLAN_IDS: frozenset[str] = frozenset({"pro", "pro_plus", "max"})
# 240's CHECK on extra_usage_messages.period — the windows extra usage covers.
EXTRA_USAGE_PERIODS: tuple[str, ...] = ("session", "weekly")


@dataclass(frozen=True)
class ExtraUsageAdmission:
    """A send admitted on the extra-usage balance. ``period`` is the binding
    window that was used up (the one the block would have reported);
    ``resets_at`` is when it frees up; ``expires_at`` is the balance's nearest
    grant expiry with points left. Points are as read BEFORE this send.
    ``reason`` is always "limit" — only a genuinely spent window admits."""

    period: Period
    remaining_points: float
    granted_points: float
    expires_at: Optional[datetime]
    resets_at: Optional[datetime]
    reason: str = "limit"          # always "limit" (a spent window); kept for the log

    def to_event_payload(self) -> dict:
        """The SSE ``extra_usage`` payload (yearly_and_extra_usage.md §3)."""
        return {
            "period": self.period,
            "remaining_points": self.remaining_points,
            "granted_points": self.granted_points,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "resets_at": self.resets_at.isoformat() if self.resets_at else None,
        }


def _num(value: Any) -> float:
    """A numeric RPC field (PostgREST may send a number or a string) as float;
    anything unparseable reads 0."""
    try:
        return float(str(value)) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


async def _extra_usage_state(supabase: SupabaseClient, user_id: str) -> dict[str, Any] | None:
    """``extra_usage_state(user)`` (240) — always one row (zeros + NULL expiry
    when there is nothing). Raises on DB failure; callers decide."""
    def _call() -> dict[str, Any] | None:
        res = supabase.rpc("extra_usage_state", {"p_user_id": user_id}).execute()
        data = getattr(res, "data", None)
        if isinstance(data, list):
            data = data[0] if data else None
        return data if isinstance(data, dict) else None
    return await asyncio.to_thread(_call)


async def _extra_usage_admission(
    supabase: SupabaseClient,
    user_id: str,
    plan: Optional[str],
    period: Period,
    resets_at: Optional[datetime],
    *,
    need: float,
    reason: str,
) -> "ExtraUsageAdmission | None":
    """Admit a breached send on extra usage, or None (block as today).

    Only the EFFECTIVE paid plans that can hold a balance (pro / pro_plus /
    max — an expired plan reads free and is blocked). Points must remain, and
    at least ``need`` of them when other runs are in flight (the parallel
    reserve, 5 × (k + 1)). An unreadable balance is the normal block — never
    an admission we cannot bill."""
    if str(plan or "") not in EXTRA_USAGE_PLAN_IDS:
        return None
    try:
        row = await _extra_usage_state(supabase, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("extra_usage_state failed for user=%s — blocking as usual: %s", user_id, exc)
        return None
    if not row:
        return None
    remaining = round(_num(row.get("remaining_points")), 2)
    if remaining <= 0 or (need > 0 and remaining < need):
        return None
    return ExtraUsageAdmission(
        period=period,
        remaining_points=remaining,
        granted_points=round(_num(row.get("granted_points")), 2),
        expires_at=_parse_ts(row.get("next_expires_at")),
        resets_at=resets_at,
        reason=reason,
    )


@dataclass(frozen=True)
class DeepSearchGate:
    """What the deep-search gate knows about one send — built by ``check`` from
    the RPC row it already read plus the plan's catalog columns.

    ``windows`` — (period, points left, resets_at) for every LIMITED ord window
    of the EFFECTIVE plan (an expired basic is free here, as in the RPC); empty =
    unlimited. ``window_start`` = now − 30d, the floor of the count window — the
    RPC raises it to ``usage_reset_at`` itself, exactly as the points window does.
    """

    plan_id: Optional[str]
    min_points: Optional[float]
    per_window: Optional[int]
    windows: tuple[tuple[Period, float, datetime], ...]
    window_start: datetime
    # 240: set when ``check`` admitted this send on the extra-usage balance
    # (a session / weekly limit was used up). message_service tags the user
    # message and emits the SSE ``extra_usage`` event from it. None = an
    # ordinary send (every caller that ignores it keeps today's behaviour).
    extra_usage: Optional[ExtraUsageAdmission] = None

    @property
    def active(self) -> bool:
        return self.min_points is not None or self.per_window is not None

    @property
    def remaining(self) -> Optional[float]:
        """Points left in the TIGHTEST limited window; None = unlimited."""
        return min((w[1] for w in self.windows), default=None)


@dataclass
class DeepSearchGated:
    """A refused deep search: the reply to stream + the ``deep_search_gated``
    SSE payload. Never ``quota_exceeded`` — web and mobile treat that event as
    "nothing was saved" and delete the optimistic message, while here the turn
    IS saved (the reply is the assistant message)."""

    reason: str  # "free_limit" | "low_points"
    plan_id: Optional[str]
    resets_at: Optional[datetime]
    remaining: Optional[float]
    used: Optional[int] = None    # free_limit: deep searches counted in the window
    limit: Optional[int] = None   # free_limit: the plan's per-window cap
    # Same contract as QuotaExceeded.upgrade_options — the plans that would
    # clear THIS block, cheapest first; never a shared mutable default.
    upgrade_options: list[str] = field(default_factory=list)

    @property
    def reply_ar(self) -> str:
        upgrade = _UPGRADE_FREE_AR if self.plan_id == "free" else _UPGRADE_PAID_AR
        return DEEP_SEARCH_GATED_REPLY_AR[self.reason].format(
            limit=self.limit if self.limit is not None else 1, upgrade=upgrade,
        )

    @property
    def message_ar(self) -> str:
        return DEEP_SEARCH_GATED_MESSAGE_AR[self.reason]

    def to_event_payload(self) -> dict:
        return {
            "reason": self.reason,
            "plan_id": self.plan_id,
            "upgrade_options": list(self.upgrade_options or []),
            "resets_at": self.resets_at.isoformat() if self.resets_at else None,
            "message_ar": self.message_ar,
        }


async def _deep_search_gate(
    supabase: SupabaseClient, st: dict[str, Any]
) -> DeepSearchGate | None:
    """The send's DeepSearchGate, from the RPC row ``check`` already holds.

    Fails OPEN (None, logged) when the catalog is unreadable: the points gate has
    already admitted the send, and a refusal here would tell a user they spent a
    search they never ran. ``check``'s own reads stay fail-closed."""
    plan = _row_plan(st)
    try:
        rules = await _plan_rules(supabase)
    except Exception as exc:  # noqa: BLE001
        logger.warning("plans catalog read failed — deep-search gate open for this send: %s", exc)
        return None
    r = rules.get(str(plan)) or _PlanRules()
    return DeepSearchGate(
        plan_id=plan,
        min_points=r.deep_search_min_points,
        per_window=r.deep_search_per_window,
        windows=_gate_windows(st),
        window_start=datetime.now(timezone.utc) - timedelta(seconds=DEEP_SEARCH_WINDOW_S),
    )


async def refresh_deep_search_gate(
    supabase: SupabaseClient, user_id: str, gate: DeepSearchGate | None
) -> DeepSearchGate | None:
    """``gate`` with its points windows read again NOW; everything else kept.

    The send's gate is read before the turn runs. The file helpers that run
    before the router (OCR, summaries, sections, threads) then spend points of
    their own: each settles its ``llm_calls`` rows when it ends. A planner that
    offers a plan from the send-time figure offers points that are already gone
    (convo 71f57f5c, 2026-12-10: a 17-point plan offered with ~6 left, refused at
    the click). The orchestrator calls this after the helpers' wait.

    Returns ``gate`` itself when there is nothing to refresh (no gate, unlimited)
    or the read fails or finds no row — never raises, never tightens on a guess.
    """
    if gate is None or not gate.windows:
        return gate
    try:
        st = await _quota_state(supabase, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("deep-search gate refresh failed — the send-time figure stands: %s", exc)
        return gate
    if not st:
        return gate
    windows = _gate_windows(st)
    if not windows:
        return gate
    return replace(gate, windows=windows)


def _gate_windows(st: dict[str, Any]) -> tuple[tuple[Period, float, datetime], ...]:
    """(period, points left, resets_at) for every LIMITED ord window of the row."""
    windows: list[tuple[Period, float, datetime]] = []
    for period, limit_key, cost_key, oldest_key, window_s in _ORD_WINDOWS:
        if st.get(limit_key) is None:
            continue
        left = float(st[limit_key]) - float(st.get(cost_key) or 0.0) * POINTS_PER_USD
        # 6 dp: the ledger stores cost_usd to 6 dp, and float noise (0.1399 × 100
        # = 13.990000000000002) must not flip the 1.01 boundary.
        windows.append((period, round(left, 6), _window_reset(st, period, oldest_key, window_s)))
    return tuple(windows)


async def count_deep_searches(
    supabase: SupabaseClient, user_id: str, since: datetime
) -> tuple[int, list[datetime]]:
    """(runs, start instants oldest first) of the user's deep searches that
    REACHED RETRIEVAL since GREATEST(since, usage_reset_at) — the
    ``count_user_deep_searches`` RPC (migration 197). A run counts once however
    many legs it had (pause/resume keep the run_id; the simple_search fallback
    rides simple_search's). Raises on DB failure."""
    def _call() -> dict[str, Any] | None:
        res = supabase.rpc(
            "count_user_deep_searches",
            {"p_user_id": user_id, "p_since": since.isoformat()},
        ).execute()
        rows = getattr(res, "data", None) or []
        return rows[0] if rows else None

    row = await asyncio.to_thread(_call)
    if not row:
        return 0, []
    starts = sorted(
        t for t in (_parse_ts(v) for v in (row.get("run_starts") or [])) if t is not None
    )
    return int(row.get("runs") or 0), starts


async def _deep_search_gated(
    supabase: SupabaseClient,
    gate: DeepSearchGate,
    reason: str,
    *,
    resets_at: Optional[datetime],
    ladder: tuple[str, str],
    used: Optional[int] = None,
    limit: Optional[int] = None,
) -> DeepSearchGated:
    """Build a confirmed block, ladder included — best-effort like
    ``_quota_block``: a failed upsell read never turns the block into an error."""
    try:
        options = await _upgrade_options(supabase, gate.plan_id, ladder[0], ladder[1])  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "upgrade ladder failed for deep-search gate plan=%s %s (block stands): %s",
            gate.plan_id, reason, exc,
        )
        options = []
    return DeepSearchGated(
        reason=reason,
        plan_id=gate.plan_id,
        resets_at=resets_at,
        remaining=gate.remaining,
        used=used,
        limit=limit,
        upgrade_options=options,
    )


async def deep_search_block(
    supabase: SupabaseClient, user_id: str, gate: DeepSearchGate | None
) -> DeepSearchGated | None:
    """None = a NEW deep search may start. Otherwise the block.

    The count is read only when the plan caps it (free), once per gated
    dispatch. It fails OPEN (logged), for the same reason as the gate itself.
    The count block is checked first: when both apply, "you used your search" is
    the truth that more points would not change.

    The low-points block reports the window that binds LONGEST among those under
    the floor — check()'s rule: telling someone their search is back when the
    5-hour session resets is wrong if the week is also under it.
    """
    if gate is None or not gate.active:
        return None

    if gate.per_window is not None:
        try:
            runs, starts = await count_deep_searches(supabase, user_id, gate.window_start)
        except Exception as exc:  # noqa: BLE001
            logger.warning("count_user_deep_searches failed — deep-search gate open: %s", exc)
            runs, starts = 0, []
        if runs >= gate.per_window:
            # The count drops under the cap when the (runs − cap + 1)-th oldest
            # counted run ages out of the 30-day window.
            idx = runs - gate.per_window
            frees_at = starts[idx] if 0 <= idx < len(starts) else None
            return await _deep_search_gated(
                supabase, gate, "free_limit",
                resets_at=(
                    frees_at + timedelta(seconds=DEEP_SEARCH_WINDOW_S)
                    if frees_at else _rolling_reset(None, DEEP_SEARCH_WINDOW_S)
                ),
                ladder=("deep_search", "window"),
                used=runs,
                limit=gate.per_window,
            )

    if gate.min_points is not None:
        below = [w for w in gate.windows if w[1] < gate.min_points]
        if below:
            period, _left, resets = max(below, key=lambda w: w[2])
            return await _deep_search_gated(
                supabase, gate, "low_points", resets_at=resets, ladder=("ord", period),
            )
    return None


# The send's gate, published by agents.orchestrator.handle_message for the whole
# turn (same pattern as masking_service.active_codec). Unset — the headless
# editorial front door, CLI, tests — means NO gate.
_ACTIVE_DEEP_SEARCH_GATE: contextvars.ContextVar[Optional[DeepSearchGate]] = (
    contextvars.ContextVar("luna_deep_search_gate", default=None)
)


def set_deep_search_gate(gate: Optional[DeepSearchGate]) -> contextvars.Token:
    return _ACTIVE_DEEP_SEARCH_GATE.set(gate)


def reset_deep_search_gate(token: contextvars.Token) -> None:
    try:
        _ACTIVE_DEEP_SEARCH_GATE.reset(token)
    except Exception:  # noqa: BLE001 — a cross-context reset must not kill the turn
        logger.debug("reset_deep_search_gate: token reset failed", exc_info=True)


def active_deep_search_gate() -> Optional[DeepSearchGate]:
    return _ACTIVE_DEEP_SEARCH_GATE.get()


# ── the gate ────────────────────────────────────────────────────────────────

async def check(
    redis: AsyncRedis | None,
    supabase: SupabaseClient,
    user_id: str,
    *,
    needs_ocr: bool = False,
    est_ocr_pages: int = 0,
    ocr_page_counts: list[int] | None = None,
    needs_ord: bool = True,
    needs_web: bool = False,
    est_web_calls: int = 0,
    inflight_runs: int = 0,
) -> DeepSearchGate | None:
    """Raises ``PlanInactive`` (no plan assigned), ``QuotaExceeded`` on a failing
    (meter, period), or ``QuotaUnavailable`` when the quota-state RPC is
    unreachable (fail closed — blocking unknowable spend is the gate's job).

    A send that passes returns its ``DeepSearchGate`` (migration 197) — built
    from the SAME RPC row, so the deep-search gate costs no second state read.
    ``None`` = the catalog was unreadable and the deep-search gate is open for
    this send (see ``_deep_search_gate``); callers that ignore the return value
    keep today's behaviour exactly.

    **Ord windows are ALL evaluated, and the block reported is the one with the
    FURTHEST ``resets_at``** — i.e. the window that actually binds. The gate used
    to raise on the first (shortest) breach on the theory that the user should
    see the soonest-to-recover limit; with two windows blown that told someone
    stuck for five days that they were back in four hours. The soonest limit is
    only the one that matters when it is also the last one to clear. A single
    breach behaves exactly as before, and ties keep the shorter window (the
    message differs, the countdown does not).

    OCR and web keep raising immediately: they are independent meters, not
    competing windows over the same resource, so there is nothing to compare.

    A NULL limit skips the window entirely (unlimited) — which is how the plans
    differ after migration 129: `free` has ONLY the 30-day window, paid plans
    have only session + weekly. OCR is *projected* (``current + est > limit``);
    the ord meter is checked against current spend only — LLM token cost can't be
    forecast before the call. Every block carries the upgrade ladder for its own
    window (see ``_upgrade_options``). ``redis``/``est_web_calls`` are kept for
    call-site compatibility but unused: the gate and the dialog read the SAME RPC
    row, so a block is always what's shown.

    ``inflight_runs`` = how many OTHER runs of this user are in flight right now
    (parallel conversations). With k > 0 each limited ord window must still hold
    ``PARALLEL_RESERVE_POINTS × (k + 1)`` points — cost settles after a run, so
    without the reserve k + 1 sends would all pass a near-empty window. ``used``
    already includes the partial spend of those runs, so this double-counts a
    little; conservative, accepted. A window that is genuinely spent still
    reports ``reason="limit"``; only a reserve-only shortfall reports
    ``reason="parallel_reserve"`` (the user is not out of points).

    ``ocr_page_counts`` (plan ocr_page_budget.md, D9): one entry per attachment
    this send will OCR. When given it replaces ``needs_ocr``/``est_ocr_pages``:
    a file bigger than the budget is no longer refused — the OCR runner reads
    the pages the budget allows (shared/quota/ocr_budget.py) and says so — so
    the gate blocks only when NOTHING can be read: the plan has no OCR, or no
    page is left. An empty list = nothing to OCR (a blog chip, a file already
    extracted) = no OCR check at all.

    EXTRA USAGE (240): when an ord window is genuinely USED UP (used >= limit)
    — session / weekly only — and the effective plan is pro / pro_plus / max,
    the ``extra_usage_state`` balance is read; points left (and at least the
    parallel reserve 5 × (k + 1) when k > 0) ADMIT the send instead of raising.
    A reserve-only shortfall (no window spent) never reads the balance: it
    raises ``parallel_reserve`` exactly as before. The OCR and web meters are
    still checked after it, and the returned gate carries the
    ``ExtraUsageAdmission`` (``gate.extra_usage``) for message_service to tag
    the message with. An unreadable balance blocks exactly as before.
    """
    extra: ExtraUsageAdmission | None = None
    try:
        st = await _quota_state(supabase, user_id)
    except Exception as e:
        logger.warning("quota state RPC failed (fail closed): %s", e)
        raise QuotaUnavailable("ord", "weekly")

    if st is None or st.get("locked"):
        raise PlanInactive()

    # The plan actually being enforced. `effective_plan_id` is what the RPC
    # resolves after expiry fallback, so an expired `pro` reports `free` — which
    # is exactly what the upgrade dialog needs to key on.
    plan = st.get("effective_plan_id") or st.get("plan_id")

    if needs_ord:
        # EVERY ord window is evaluated before anything is raised. They are
        # competing windows over the SAME resource (points), so the one the user
        # must be told about is the one they are stuck behind longest — not
        # whichever happens to be shortest. (period, used, limit, resets_at):
        breaches: list[tuple[Period, float, float, datetime]] = []
        # Windows that still have points but not the parallel reserve. Only
        # reported when NO window is genuinely spent — a hard block is the
        # truth the user needs; the reserve copy would undersell it.
        reserve_breaches: list[tuple[Period, float, float, datetime]] = []
        k = max(0, int(inflight_runs or 0))
        reserve = float(PARALLEL_RESERVE_POINTS * (k + 1))

        def _eval(period: Period, used: float, limit: float, resets: datetime) -> None:
            if used >= limit:
                breaches.append((period, used, limit, resets))
            elif k > 0 and limit - used < reserve:
                reserve_breaches.append((period, used, limit, resets))

        # Session — fixed 5h block anchored at the first message (migration 083).
        if st.get("points_session") is not None:
            _eval(
                "session",
                float(st.get("session_cost") or 0.0) * POINTS_PER_USD,
                float(st["points_session"]),
                _rolling_reset(st.get("session_oldest"), SESSION_WINDOW_S),
            )

        # Weekly — rolling last 7 days.
        if st.get("points_weekly") is not None:
            _eval(
                "weekly",
                float(st.get("weekly_cost") or 0.0) * POINTS_PER_USD,
                float(st["points_weekly"]),
                _window_reset(st, "weekly", "weekly_oldest", WEEK_WINDOW_S),
            )

        # Monthly — rolling last 30 days (migration 129).
        #
        # This is the ONLY window the free plan has: its session and weekly
        # limits are NULL, so a free user reaches only this one and the block
        # they see counts down in days, not hours. Telling someone their free
        # quota returns in four hours is an argument against paying.
        #
        # Paid plans carry points_monthly = NULL and are unaffected — the
        # window stays retired for them. See migration 129.
        if st.get("points_monthly") is not None:
            _eval(
                "monthly",
                float(st.get("monthly_cost") or 0.0) * POINTS_PER_USD,
                float(st["points_monthly"]),
                _window_reset(st, "monthly", "monthly_oldest", MONTH_WINDOW_S),
            )

        # 240: a session / weekly window that is genuinely USED UP is first
        # offered to the extra-usage balance. ONLY a real breach: a
        # reserve-only shortfall (reserve_breaches with no breach) keeps the
        # window's own points and blocks with parallel_reserve below, as
        # before. Once a window is spent the turn bills to the balance (240
        # excludes tagged calls from every window), so a second window merely
        # short of the reserve does not stop the admission — the balance must
        # carry the reserve itself (need = 5 × (k + 1) when k > 0). The binding
        # window is the one the block below would report; the tag records it.
        if breaches and all(
            b[0] in EXTRA_USAGE_PERIODS for b in breaches + reserve_breaches
        ):
            b_period, _b_used, _b_limit, b_resets = max(breaches, key=lambda b: b[3])
            extra = await _extra_usage_admission(
                supabase, user_id, plan, b_period, b_resets,
                need=reserve if k > 0 else 0.0,
                reason="limit",
            )
            if extra is not None:
                logger.info(
                    "quota: user=%s plan=%s admitted on extra usage (%s %s, %.2f of %.2f left)",
                    user_id, plan, extra.reason, extra.period,
                    extra.remaining_points, extra.granted_points,
                )

        if breaches and extra is None:
            # max() keeps the FIRST maximal element, so equal reset instants fall
            # back to the order above (session → weekly → monthly) — the shorter
            # window wins a tie, which is what the gate did before.
            period, used, limit, resets = max(breaches, key=lambda b: b[3])
            raise await _quota_block(
                supabase, plan, "ord", period, used, limit, resets
            )
        if reserve_breaches and extra is None:
            # Same binding-window rule. The ladder still applies: a higher limit
            # on this window does make room for the extra run. (Never offered
            # to extra usage on its own — see the 240 block above.)
            period, used, limit, resets = max(reserve_breaches, key=lambda b: b[3])
            raise await _quota_block(
                supabase, plan, "ord", period, used, limit, resets,
                reason="parallel_reserve",
            )

    if ocr_page_counts is not None:
        if ocr_page_counts and st.get("ocr_pages_monthly") is not None:
            m_limit = int(st["ocr_pages_monthly"])
            ocr_resets = _rolling_reset(st.get("ocr_oldest"), MONTH_WINDOW_S)
            if m_limit <= 0:
                raise await _quota_block(supabase, plan, "ocr", "monthly", 0, 0, ocr_resets)
            used_pages = int(st.get("ocr_pages") or 0)
            if used_pages >= m_limit:                  # not one page left
                raise await _quota_block(
                    supabase, plan, "ocr", "monthly", used_pages, m_limit, ocr_resets,
                )
    elif needs_ocr and st.get("ocr_pages_monthly") is not None:
        m_limit = int(st["ocr_pages_monthly"])
        ocr_resets = _rolling_reset(st.get("ocr_oldest"), MONTH_WINDOW_S)
        if m_limit <= 0:
            raise await _quota_block(supabase, plan, "ocr", "monthly", 0, 0, ocr_resets)
        used_pages = int(st.get("ocr_pages") or 0)
        if used_pages + est_ocr_pages > m_limit:       # projected overage
            raise await _quota_block(
                supabase, plan, "ocr", "monthly",
                used_pages + est_ocr_pages, m_limit, ocr_resets,
            )

    if needs_web and st.get("web_calls_monthly") is not None and int(st["web_calls_monthly"]) <= 0:
        # Internet search is not a live feature — any plan that lists it is 0.
        raise await _quota_block(
            supabase, plan, "web", "monthly", 0, 0,
            _rolling_reset(None, MONTH_WINDOW_S),
        )

    gate = await _deep_search_gate(supabase, st)
    if extra is not None:
        # The admission must reach message_service even when the catalog read
        # failed (gate None = the deep-search gate is open): without it the
        # message is not tagged and its spend would land in windows that are
        # already used up — unbilled. min_points / per_window None = no gate,
        # exactly what None means.
        if gate is None:
            gate = DeepSearchGate(
                plan_id=_row_plan(st),
                min_points=None,
                per_window=None,
                windows=_gate_windows(st),
                window_start=datetime.now(timezone.utc) - timedelta(seconds=DEEP_SEARCH_WINDOW_S),
                extra_usage=extra,
            )
        else:
            gate = replace(gate, extra_usage=extra)
    return gate


# ── read-only snapshot for the UI ───────────────────────────────────────────

def _pct(used: float, limit: float | None) -> int:
    if not limit or limit <= 0:
        return 0
    p = (used / limit) * 100.0
    if p < 0:
        return 0
    if p > 100:
        return 100
    return int(round(p))


async def current_usage_report(
    redis: AsyncRedis | None,
    supabase: SupabaseClient,
    user_id: str,
) -> dict[str, Any]:
    """Snapshot for the Settings → حدود الاستخدام dialog. Reads the SAME RPC row
    as the gate (get_user_quota_state), so what's shown is exactly what's
    enforced — no hidden binding window.

    A failed read propagates as a 500 (the dialog has an error state). With a
    single source there is no partial "limits without usage" render anymore —
    the old two-read soft path went away with the second read. ``approximate``
    is kept in the payload (always False) for the UsageReport contract.

    Shape::

        {
          "locked": false,
          "plan": {"plan_id", "name_ar", "expires_at", "expired",
                   "effective_plan_id", "effective_name_ar"} | null,
          "points": {                      # ord meter, in points (1$ = 100)
            "session": {"used", "limit"|null, "pct", "resets_at", "approximate"},
            "weekly":  {...},
            "monthly": {...}               # rolling 30 days — the free plan's
                                           # only window (129)
          },
          "ocr": {"monthly": {...}},       # pages
          "web": {"monthly": null},        # retired feature — kept null for contract
          "library": {"period": {...}},    # فتح المصادر — unlocks, weighted cost
          "max_parallel_runs": int,        # concurrent runs allowed (171)
          "extra": {"granted_points", "remaining_points",   # 240 الاستخدام الإضافي —
                    "expires_at", "active",                 # null = no live grant
                    "period": "session"|"weekly"|null,      # the binding spent window
                    "resets_at": iso|null} | null           #   when active, else null
        }

    ``limit: null`` = unlimited; ``limit: 0`` = feature not in the plan.
    ``locked: true`` → plan is null and the bars are omitted (frontend shows the
    activation notice). resets_at = oldest/anchor + window, or null when the
    window has no usage (used == 0 → fully available, no countdown).
    """
    st = await _quota_state(supabase, user_id)

    if st is None or st.get("locked"):
        return {
            "locked": True,
            "plan": None,
            "points": {"session": None, "weekly": None, "monthly": None},
            "ocr": {"monthly": None},
            "web": {"monthly": None},
            "library": {"period": None},
            "max_parallel_runs": DEFAULT_MAX_PARALLEL_RUNS,
            "extra": None,
        }

    def _points_bar(used_cost: Any, limit: int | None, period: str, window_s: int) -> dict:
        used = round(float(used_cost or 0.0) * POINTS_PER_USD, 2)
        return {
            "used": used,
            "limit": limit,
            "pct": _pct(used, limit),
            # Nothing spent in the window → full quota is available now, so there
            # is no recovery time to show. Emitting a bogus ``now + window`` reset
            # here would also be re-diffed against the (untrusted) client clock and
            # can render wildly wrong on a skewed device — so send null and let the
            # UI say "fully available". A spent rolling window shows when it is
            # back under its limit, the gate's own time (252, _window_reset).
            "resets_at": (
                _window_reset(st, period, f"{period}_oldest", window_s).isoformat()
                if used > 0 else None
            ),
            "approximate": False,
        }

    def _count_bar(used_pages: Any, limit: int | None, oldest: Any, window_s: int) -> dict:
        used = int(used_pages or 0)
        return {
            "used": used,
            "limit": limit,
            "pct": _pct(used, limit),
            # See _points_bar: no usage → "fully available", no countdown.
            "resets_at": _rolling_reset(oldest, window_s).isoformat() if used > 0 else None,
            "approximate": False,
        }

    lib = _library_state_from_row(st)
    library_bar = {
        "used": lib.used,
        "limit": lib.limit,
        "pct": _pct(lib.used, lib.limit),
        # DELIBERATELY unlike _points_bar / _count_bar: the library period is a
        # FIXED calendar/subscription window (D8), not a rolling window anchored
        # on first use, so its reset instant is meaningful at zero usage — it is
        # what «يتجدّد رصيدك …» renders before the user has spent anything.
        "resets_at": lib.resets_at.isoformat() if lib.resets_at else None,
        "approximate": False,
    }

    # The frontend pre-gates its composer on this. Best-effort: a failed catalog
    # read must not 500 the usage dialog — the gate still enforces the real cap
    # on send, so falling back to the default only makes the UI more cautious.
    try:
        caps = await _parallel_caps(supabase)
        max_parallel_runs = caps.get(str(_row_plan(st)), DEFAULT_MAX_PARALLEL_RUNS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("usage report: plans.max_parallel_runs read failed: %s", exc)
        max_parallel_runs = DEFAULT_MAX_PARALLEL_RUNS

    return {
        "locked": False,
        "plan": {
            "plan_id": st.get("plan_id"),
            "name_ar": st.get("plan_name_ar"),
            "expires_at": st.get("expires_at"),
            "expired": bool(st.get("is_expired")),
            "effective_plan_id": st.get("effective_plan_id"),
            "effective_name_ar": st.get("effective_name_ar"),
        },
        "points": {
            "session": _points_bar(
                st.get("session_cost"), st.get("points_session"),
                "session", SESSION_WINDOW_S,
            ),
            "weekly": _points_bar(
                st.get("weekly_cost"), st.get("points_weekly"),
                "weekly", WEEK_WINDOW_S,
            ),
            # Un-retired in 129 — this is the free plan's ONLY window, so a free
            # user whose dialog omitted it could not see the limit that actually
            # governs them. Paid plans carry points_monthly = NULL, which
            # _points_bar renders as «بلا حد» and the gate skips.
            "monthly": _points_bar(
                st.get("monthly_cost"), st.get("points_monthly"),
                "monthly", MONTH_WINDOW_S,
            ),
        },
        "ocr": {"monthly": _count_bar(
            st.get("ocr_pages"), st.get("ocr_pages_monthly"), st.get("ocr_oldest"), MONTH_WINDOW_S,
        )},
        "web": {"monthly": None},   # retired feature — kept null for the frontend contract
        "library": {"period": library_bar},
        "max_parallel_runs": max_parallel_runs,
        "extra": await _extra_usage_report(supabase, user_id, st),
    }


async def _extra_usage_report(
    supabase: SupabaseClient, user_id: str, st: dict[str, Any]
) -> dict[str, Any] | None:
    """The «الاستخدام الإضافي» bar (240), or None — hidden.

    Read only for an effective plan that can spend a balance (pro / pro_plus /
    max) and shown only while a grant is live. ``active`` = a session / weekly
    window is at or over its limit AND points remain — the composer notice
    «رسائلك الآن من الاستخدام الإضافي» on load. Best-effort: a failed read hides
    the bar, never 500s the dialog. ``period`` / ``resets_at`` name the binding
    spent window when active (the gate's rule: the furthest reset wins, the
    session on a tie), else null."""
    if str(_row_plan(st) or "") not in EXTRA_USAGE_PLAN_IDS:
        return None
    try:
        row = await _extra_usage_state(supabase, user_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("usage report: extra_usage_state failed for user=%s: %s", user_id, exc)
        return None
    if not row or int(_num(row.get("active_grants"))) <= 0:
        return None
    remaining = round(_num(row.get("remaining_points")), 2)
    expires = _parse_ts(row.get("next_expires_at"))
    # The spent session / weekly windows, in _ORD_WINDOWS order so max() keeps
    # the shorter window on a tied reset — exactly the gate's binding rule.
    spent = [
        (period, _window_reset(st, period, oldest_key, window_s))
        for period, limit_key, cost_key, oldest_key, window_s in _ORD_WINDOWS
        if period in EXTRA_USAGE_PERIODS and st.get(limit_key) is not None
        and float(st.get(cost_key) or 0.0) * POINTS_PER_USD >= float(st[limit_key])
    ]
    active = bool(spent and remaining > 0)
    binding = max(spent, key=lambda w: w[1]) if active else None
    return {
        "granted_points": round(_num(row.get("granted_points")), 2),
        "remaining_points": remaining,
        "expires_at": expires.isoformat() if expires else None,
        "active": active,
        "period": binding[0] if binding else None,
        "resets_at": binding[1].isoformat() if binding else None,
    }


# ── settle hooks (retired no-ops) ─────────────────────────────────────────────
# Usage is read directly from the llm_calls ledger (the SSoT) via the
# get_user_quota_state RPC, so there is no Redis counter to settle. These shims
# are kept — same signatures — so existing callers (agents.utils.usage_sink) and
# any in-flight imports need no change. Remove once all callers drop the calls.

async def settle_ord(redis: AsyncRedis | None, user_id: str, cost_usd: float) -> None:  # noqa: ARG001
    return None


async def settle_ocr(redis: AsyncRedis | None, user_id: str, pages: int) -> None:  # noqa: ARG001
    return None


async def settle_web(redis: AsyncRedis | None, user_id: str, calls: int = 1) -> None:  # noqa: ARG001
    return None


def settle_ord_sync(user_id: str, cost_usd: float) -> None:  # noqa: ARG001
    return None


def settle_ocr_sync(user_id: str, pages: int) -> None:  # noqa: ARG001
    return None


def settle_web_sync(user_id: str, calls: int = 1) -> None:  # noqa: ARG001
    return None


__all__ = [
    "POINTS_PER_USD",
    "PARALLEL_RESERVE_POINTS",
    "PARALLEL_RESERVE_AR",
    "DEFAULT_MAX_PARALLEL_RUNS",
    "parallel_cap",
    "DEEP_SEARCH_GATED_REPLY_AR",
    "DEEP_SEARCH_GATED_MESSAGE_AR",
    "DeepSearchGate",
    "DeepSearchGated",
    "ExtraUsageAdmission",
    "EXTRA_USAGE_PLAN_IDS",
    "count_deep_searches",
    "deep_search_block",
    "refresh_deep_search_gate",
    "set_deep_search_gate",
    "reset_deep_search_gate",
    "active_deep_search_gate",
    "QuotaExceeded",
    "QuotaUnavailable",
    "PlanInactive",
    "PLAN_INACTIVE_AR",
    "QUOTA_UNAVAILABLE_AR",
    "LIBRARY_QUOTA_EXHAUSTED_AR",
    "LibraryQuotaState",
    "library_state",
    "check",
    "current_usage_report",
    "OrdStanding",
    "ord_standing",
    "spent_ord_window",
    "settle_ord",
    "settle_ocr",
    "settle_web",
    "settle_ord_sync",
    "settle_ocr_sync",
    "settle_web_sync",
]
