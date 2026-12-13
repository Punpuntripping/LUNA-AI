"""Subscription auto-renewal — consent, tokenization, the job, dunning.

Plan: `.claude/plans/subscription_auto_renewal.md` §6 (tokenize), §7 (the job),
§8 (dunning). Covers ``payment_method_service`` and ``renewal_service`` plus the
three edits auto-renewal makes to ``payment_service``.

Same shape as ``test_payments.py``: no live DB and no network. Supabase is an
in-memory PostgREST stand-in that holds real rows and applies the filters, so
the REAL selection/insert/update code runs; Moyasar is monkeypatched at
``charge_saved_card`` / ``revoke_token_at_provider``.

⚠ This fake is a STRICTER stand-in than the one in ``test_payments.py``, in two
ways that are the point of the file:

  * ``grant_plan`` mirrors migration 092's REAL branch logic (same-plan renewal
    of a live term stacks onto ``expires_at``; anything else opens a window from
    ``now()``). A fake that always answered ``now() + 30d`` would let the term
    arithmetic regress silently — and shaving hours off every cycle is a bug
    nobody notices for months.
  * ``payment_transactions`` enforces migration 132's real constraints:
    ``uniq_payment_renewal_period`` — unique on ``(user_id, plan_id,
    period_start)`` where ``initiated_by='renewal' AND status <> 'failed'`` —
    plus the two CHECKs that make that index total. That index IS the
    double-charge guard; a fake without it would let a Python-only
    "idempotency" pass its own test. Note the predicate: only a ``failed`` row
    releases a period's slot, which is exactly what lets the dunning ladder
    retry while nothing can charge a period twice.

The load-bearing assertions:
  * ``test_two_sweeps_charge_exactly_once`` — the whole job in one line.
  * ``test_a_cancelled_subscriber_is_never_charged`` — the promise 120's UI has
    been making since before an engine existed.
  * ``test_a_code_grant_is_never_charged`` — no card behind it, ever.
  * ``test_term_extends_from_expires_at_not_now`` — plan trap 3.
  * ``test_flag_off_*`` — merging this with the flag down changes nothing.
  * ``test_a_renewal_row_survives_a_new_checkout`` — plan §7's ⚠, the bug that
    would otherwise be caused BY the user and be unexplainable TO them.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from backend.app.errors import ErrorCode, LunaHTTPException
from backend.app.services import payment_method_service as pm
from backend.app.services import payment_service as ps
from backend.app.services import receipt_service
from backend.app.services import renewal_service as rs
from backend.app.services import subscription_service as ss
from backend.tests.promo_ladder_model import NOT_MINE, PromoLadderModel
from backend.tests.yearly_model import YearlyModel, launch_yearly
from shared.config import get_settings

USER = "11111111-1111-1111-1111-111111111111"
OTHER_USER = "99999999-9999-9999-9999-999999999999"
TOKEN = "token_live_abc123"
CUSTOMER_NAME = "محمد الفلاتة"
CUSTOMER_EMAIL = "buyer@example.com"
# 132 CHECK-enforces lowercase hex sha256 on consent_text_hash, so fixtures use
# a real digest rather than a readable placeholder — the constraint is modelled
# in the fake and a placeholder would fail it (which is the point).
FAKE_HASH = pm.consent_text_hash("a disclosure")


def run(coro):
    return asyncio.run(coro)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse(value) -> Optional[datetime]:
    return rs._parse_ts(value)


# ---------------------------------------------------------------------------
# In-memory PostgREST + RPC stand-in
# ---------------------------------------------------------------------------

# The live catalog (2026-11-20): pro 94.90, max 219.90 (224), basic 39.90 flat with no
# promo (191, pricing_campaigns_v2.md §8). `promo_price_sar` is migration 138
# (المشتركون الأوائل), frozen for the legacy seats. The renewal job reads
# the EFFECTIVE price at every charge, which is the line that keeps an early
# adopter's 90-day promise — see FakeSupabase's `effective_plan_price` branch.
PLAN_ROWS = [
    {"plan_id": "free", "name_ar": "المجانية", "price_sar": None, "duration_days": None,
     "billing_cycle": None, "promo_price_sar": None},
    # basic stays one_time — it says «بدون تجديد تلقائي» on the card and must
    # never be picked up by the job.
    {"plan_id": "basic", "points_weekly": 75, "name_ar": "الأساسية", "price_sar": "39.90", "duration_days": 7,
     "billing_cycle": "one_time", "promo_price_sar": None},
    {"plan_id": "pro", "points_weekly": 100, "name_ar": "الاحترافية", "price_sar": "94.90", "duration_days": 30,
     "billing_cycle": "recurring_30d", "promo_price_sar": "49.90"},
    # 225 — the LAUNCHED row (the dark NULL price is pinned in its own tests).
    {"plan_id": "pro_plus", "points_weekly": 250, "name_ar": "الاحترافية بلس", "price_sar": "149.90",
     "duration_days": 30, "billing_cycle": "recurring_30d", "promo_price_sar": None},
    {"plan_id": "max", "points_weekly": 500, "name_ar": "القصوى", "price_sar": "219.90", "duration_days": 30,
     "billing_cycle": "recurring_30d", "promo_price_sar": "99.90"},
]


def _project(rows, cols):
    """PostgREST returns ONLY the columns a select() names (NULL for a set
    column that holds no value). Without this the fake handed back whole rows,
    so a column missing from a production select list passed every test —
    which is exactly how the renewal job shipped without the promise columns.
    ``"*"`` (or no list) returns everything."""
    if not isinstance(cols, str) or cols.strip() in ("", "*"):
        return rows
    wanted = [c.strip() for c in cols.split(",") if c.strip()]
    return [{c: r.get(c) for c in wanted} for r in rows]


class _Result:
    def __init__(self, data: Any, count: Optional[int] = None):
        self.data = data
        self.count = count          # select(..., count="exact"), before limit


class _Query:
    def __init__(self, db: "FakeSupabase", table: str):
        self.db, self.table = db, table
        self._op = "select"
        self._payload: Optional[dict] = None
        self._eq: list[tuple[str, Any]] = []
        self._in: list[tuple[str, list]] = []
        self._is_null: list[str] = []
        self._cmp: list[tuple[str, str, Any]] = []
        self._limit: Optional[int] = None
        self._order: Optional[str] = None
        self._desc = False
        self._count: Optional[str] = None

    # builder ------------------------------------------------------------
    def select(self, *_a, count: Optional[str] = None, **_k):
        self._op = "select"
        self._count = count
        self._cols = _a[0] if _a else "*"
        return self

    def insert(self, payload):
        self._op, self._payload = "insert", payload
        return self

    def update(self, payload):
        self._op, self._payload = "update", payload
        return self

    def eq(self, col, val):
        self._eq.append((col, val))
        return self

    def in_(self, col, vals):
        self._in.append((col, list(vals)))
        return self

    def is_(self, col, val):
        assert val == "null", f"unsupported is_ value {val!r}"
        self._is_null.append(col)
        return self

    def gt(self, col, val):
        self._cmp.append((col, ">", val))
        return self

    def gte(self, col, val):
        self._cmp.append((col, ">=", val))
        return self

    def lt(self, col, val):
        self._cmp.append((col, "<", val))
        return self

    def lte(self, col, val):
        self._cmp.append((col, "<=", val))
        return self

    def order(self, col, desc=False):
        self._order, self._desc = col, desc
        return self

    def limit(self, n):
        self._limit = n
        return self

    # execution ----------------------------------------------------------
    @staticmethod
    def _compare(actual, op, expected) -> bool:
        if actual is None:
            return False
        # Timestamps arrive as ISO strings; compare them as datetimes so
        # offsets/precision differences don't decide a money question.
        a, b = actual, expected
        if isinstance(a, str) and isinstance(b, str):
            pa, pb = _parse(a), _parse(b)
            if pa is not None and pb is not None:
                a, b = pa, pb
        try:
            if op == ">":
                return a > b
            if op == ">=":
                return a >= b
            if op == "<":
                return a < b
            return a <= b
        except TypeError:
            return False

    def _matches(self, row: dict) -> bool:
        return (
            all(row.get(c) == v for c, v in self._eq)
            and all(row.get(c) in vals for c, vals in self._in)
            and all(row.get(c) is None for c in self._is_null)
            and all(self._compare(row.get(c), op, v) for c, op, v in self._cmp)
        )

    def _guard_missing_columns(self) -> None:
        """Simulate a backend running ahead of migration 132 (42703)."""
        missing = getattr(self.db, "missing_columns", set())
        if not missing:
            return
        touched = {c for c, _ in self._eq} | {c for c, _, _ in self._cmp}
        touched |= set(self._is_null) | {c for c, _ in self._in}
        if isinstance(self._payload, dict):
            touched |= set(self._payload)
        clash = touched & missing
        if clash:
            raise RuntimeError(
                f"column {self.table}.{sorted(clash)[0]} does not exist (42703)"
            )

    def _enforce_constraints(self, row: dict, rows: list[dict]) -> None:
        """Migration 132's real guards — the indexes AND the CHECKs they need.

        Transcribed from ``132_subscription_auto_renewal.sql``. The predicate of
        ``uniq_payment_renewal_period`` is the whole design: only a ``failed``
        row releases a period's slot, which is what lets the dunning ladder
        retry while nothing can charge a period twice.
        """
        if self.table == "payment_transactions":
            is_renewal = row.get("initiated_by") == "renewal"
            # payment_transactions_renewal_period_check — makes the partial
            # index total (a renewal with a NULL period would fall out of it).
            if is_renewal != (row.get("period_start") is not None):
                raise RuntimeError(
                    "new row violates check constraint "
                    '"payment_transactions_renewal_period_check" (23514)'
                )
            # payment_transactions_renewal_attempt_check
            if not is_renewal and int(row.get("renewal_attempt") or 0) != 0:
                raise RuntimeError(
                    "new row violates check constraint "
                    '"payment_transactions_renewal_attempt_check" (23514)'
                )
            if is_renewal and row.get("status") != "failed" and row.get("user_id"):
                key = (row.get("user_id"), row.get("plan_id"), row.get("period_start"))
                for other in rows:
                    if (
                        other.get("initiated_by") == "renewal"
                        and other.get("status") != "failed"
                        and (other.get("user_id"), other.get("plan_id"),
                             other.get("period_start")) == key
                    ):
                        raise RuntimeError(
                            "duplicate key value violates unique constraint "
                            '"uniq_payment_renewal_period" (23505)'
                        )
                # 226 — the CROSS-PLAN guard: (user_id, period_start) WHERE
                # renewal AND status <> 'failed'. A scheduled downgrade can try
                # one period under two plans; this stops the second charge.
                for other in rows:
                    if (
                        other.get("initiated_by") == "renewal"
                        and other.get("status") != "failed"
                        and (other.get("user_id"), other.get("period_start"))
                        == (row.get("user_id"), row.get("period_start"))
                    ):
                        raise RuntimeError(
                            "duplicate key value violates unique constraint "
                            '"uniq_payment_renewal_period_any_plan" (23505)'
                        )

        if self.table == "payment_methods":
            # payment_methods_consent_hash_check + the NOT NULLs. A row that
            # cannot be stored without consent is the schema doing the job the
            # renewal job would otherwise have to be trusted to do.
            digest = row.get("consent_text_hash")
            if not row.get("consent_given_at"):
                raise RuntimeError("null value in column consent_given_at (23502)")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise RuntimeError(
                    "new row violates check constraint "
                    '"payment_methods_consent_hash_check" (23514)'
                )
            last4 = row.get("last4")
            if last4 is not None and not re.fullmatch(r"[0-9]{4}", str(last4)):
                raise RuntimeError(
                    "new row violates check constraint "
                    '"payment_methods_last4_check" (23514)'
                )
            if row.get("revoked_at") is None:
                for other in rows:
                    if other.get("user_id") == row.get("user_id") and not other.get("revoked_at"):
                        raise RuntimeError(
                            "duplicate key value violates unique constraint "
                            '"uniq_payment_method_active_per_user" (23505)'
                        )

    def execute(self):
        self._guard_missing_columns()
        rows = self.db.tables.setdefault(self.table, [])

        if self._op == "insert":
            row = dict(self._payload)
            if self.table == "payment_transactions":
                row.setdefault("payment_id", str(uuid.uuid4()))
                row.setdefault("initiated_by", "user")   # the column DEFAULT
                row.setdefault("renewal_attempt", 0)
            self._enforce_constraints(row, rows)
            if self.table == "payment_methods":
                row.setdefault("payment_method_id", str(uuid.uuid4()))
            elif self.table != "payment_transactions":
                row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("created_at", _iso(_now()))
            rows.append(row)
            self.db.writes.append((self.table, "insert"))
            return _Result([dict(row)])

        matched = [r for r in rows if self._matches(r)]

        if self._op == "update":
            for r in matched:
                r.update(self._payload)
            self.db.writes.append((self.table, "update", dict(self._payload)))
            return _Result([dict(r) for r in matched])

        if self._order:
            matched.sort(key=lambda r: str(r.get(self._order) or ""), reverse=self._desc)
        total = len(matched) if self._count == "exact" else None
        if self._limit is not None:
            matched = matched[: self._limit]
        return _Result(_project([dict(r) for r in matched], getattr(self, "_cols", "*")), total)


class _Rpc:
    def __init__(self, data):
        self._data = data

    def execute(self):
        return _Result(self._data)


class FakeSupabase(PromoLadderModel, YearlyModel):
    """The seat + price functions (138/182/183/192) are the shared MODEL in
    ``backend/tests/promo_ladder_model.py`` — the same transcription the
    payments suite's fake uses, switched by ``db.ladder_v2``."""

    def __init__(self, subscription: Optional[dict] = None):
        self.tables: dict[str, list[dict]] = {
            "plans": [dict(p) for p in PLAN_ROWS],
            "user_subscriptions": [dict(subscription)] if subscription else [],
            "payment_transactions": [],
            "payment_methods": [],
            "audit_logs": [],
            "users": [{"user_id": USER, "full_name_ar": CUSTOMER_NAME,
                       "email": CUSTOMER_EMAIL}],
        }
        self.calls: list[str] = []
        self.writes: list[tuple] = []
        self.rpc_params: list[tuple[str, dict]] = []
        self.missing_columns: set[str] = set()

        # ── المشتركون الأوائل (migration 138) ───────────────────────────────
        # 138 ships `early_adopter_campaign.enabled = false`, so the default is
        # deploy-day production: the effective price IS the list price and every
        # assertion in this suite is unchanged. Set `db.campaign_enabled = True`
        # and append to `db.early_adopter_seats` to charge a seat holder.
        self.campaign_enabled = False
        self.campaign_seat_limit = 100
        self.campaign_promo_days = 90
        self.early_adopter_seats: list[dict] = []
        # The singleton row's existence — what `campaign_disabled` means now.
        self.campaign_row_present = True
        # pricing campaigns v2 (192): `db.ladder_v2`, `db.promo_batches`.
        self._init_promo_model()
        # 239 / 240: yearly prices (dark until `launch_yearly(db)`) + the
        # extra-usage ledger — the shared model in yearly_model.py.
        self._init_yearly_model()

        # The paid row behind a source='payment' term (Phase 4b, B4). The job
        # refuses a term whose newest paid row is not a Moyasar one, and in
        # production every such term was granted FROM one. `fund()` seeds it
        # for a subscription appended later.
        if subscription and subscription.get("source") == "payment" \
                and subscription.get("plan_id") in ("pro", "pro_plus", "max"):
            fund(self, user_id=subscription.get("user_id") or USER,
                 plan_id=subscription["plan_id"])

    def table(self, name: str) -> _Query:
        self._sync_promo_table(name)
        return _Query(self, name)

    def _sub(self, user_id):
        return next(
            (s for s in self.tables["user_subscriptions"] if s.get("user_id") == user_id),
            None,
        )

    def rpc(self, name: str, params: dict):
        self.calls.append(name)
        # Every RPC's params — the renewal job's `p_at` (182) is asserted on.
        self.rpc_params.append((name, dict(params)))
        payment_id = params.get("p_payment_id")
        row = next(
            (r for r in self.tables["payment_transactions"]
             if r.get("payment_id") == payment_id),
            None,
        )

        if name == "stamp_payment_prior_snapshot":
            prior = None
            if row is not None and not row.get("fulfilled_at"):
                sub = self._sub(row.get("user_id"))
                if sub and sub.get("plan_id") != row.get("plan_id"):
                    prior = sub.get("plan_id")
                    row["prior_plan_id"] = prior
                    row["prior_expires_at"] = sub.get("expires_at")
            return _Rpc([{"prior_plan_id": prior}])

        if name == "grant_plan":
            # MIRRORS MIGRATION 092 EXACTLY — see the module docstring. The
            # renewal path's whole term arithmetic is this branch.
            if row is None:
                raise RuntimeError("payment_not_found")
            if row.get("user_id") != params.get("p_user_id") or row.get("plan_id") != params.get("p_plan_id"):
                raise RuntimeError("payment_mismatch")
            if row.get("status") != "paid":
                raise RuntimeError("payment_not_paid")

            sub = self._sub(row["user_id"])
            if row.get("fulfilled_at"):
                return _Rpc([{  # retry — current state, unchanged
                    "plan_id": (sub or {}).get("plan_id"),
                    "name_ar": "x",
                    "expires_at": (sub or {}).get("expires_at"),
                }])

            plan = self._plan(row["plan_id"]) or {}
            # 239: the payment's own term_days (365 for yearly) beats the plan's.
            dur = row.get("term_days") or plan.get("duration_days")
            cur_expires = _parse((sub or {}).get("expires_at"))
            if dur is None:
                new_expires = None
            elif (
                sub and sub.get("plan_id") == row["plan_id"]
                and cur_expires is not None and cur_expires > _now()
            ):
                # Same plan, still live → STACK on the remaining term.
                new_expires = _iso(cur_expires + timedelta(days=int(dur)))
            else:
                new_expires = _iso(_now() + timedelta(days=int(dur)))

            row["fulfilled_at"] = _iso(_now())
            patch = {"user_id": row["user_id"], "plan_id": row["plan_id"],
                     "source": params.get("p_source") or "payment",
                     "expires_at": new_expires,
                     # 239: the subscription's term comes from the payment.
                     "billing_term": row.get("billing_term") or "standard"}
            if sub is None:
                self.tables["user_subscriptions"].append(patch)
            else:
                sub.update(patch)          # MERGE, never replace
            return _Rpc([{"plan_id": row["plan_id"], "name_ar": plan.get("name_ar"),
                          "expires_at": new_expires}])

        if name == "stamp_usage_reset":
            # 137: a renewal charge resets like any other paid purchase. This
            # suite asserts on the renewal's plan/expiry bookkeeping, not on the
            # meters, so the fake reports the branch without mutating anything.
            return _Rpc([{"action": "reset"}])

        if name == "revoke_plan_grant":
            # 239's 'subtracted' branch for a TERMED (yearly) payment: take back
            # the term_days it bought and stamp revoked_at. Rows without
            # term_days keep the pre-239 stub this suite was written against.
            if row is not None and row.get("term_days") and not row.get("revoked_at"):
                sub = self._sub(row.get("user_id"))
                exp = _parse((sub or {}).get("expires_at"))
                if sub is not None and exp is not None and sub.get("plan_id") == row.get("plan_id"):
                    sub["expires_at"] = _iso(exp - timedelta(days=int(row["term_days"])))
                    sub["billing_term"] = row.get("prior_billing_term") or sub.get("billing_term")
                row["revoked_at"] = _iso(_now())
            return _Rpc([{"action": "subtracted"}])

        # ── migrations 138/182/183/192 — seats, prices, the quote ─────────
        # The shared MODEL (promo_ladder_model.py). The renewal-side rules it
        # exists to exercise, both load-bearing:
        #   * the job charges with context 'current', so a live seat inside its
        #     window pays ITS price — including after the campaign closes and
        #     whatever `enabled` says, because the promise travels with the
        #     subscription (§1.4) — and the first period that begins after the
        #     window (or after a release) pays the list price;
        #   * an open campaign does NOT reach 'current', so a renewing non-member
        #     is charged the list price and is never enrolled by a charge they
        #     did not choose to make (§1.2).
        answer = self.yearly_rpc(name, params, row)
        if answer is not NOT_MINE:
            return _Rpc(answer)
        answer = self.promo_rpc(name, params, row)
        if answer is not NOT_MINE:
            return _Rpc(answer)

        raise AssertionError(f"unexpected rpc {name}")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _env(monkeypatch, *, renewal: str):
    monkeypatch.setenv("MOYASAR_SECRET_KEY", "sk_test_abc")
    monkeypatch.setenv("MOYASAR_PUBLISHABLE_KEY", "pk_test_abc")
    # Empty, not unset: the repo .env carries a real app password on dev
    # machines and no test may open an SMTP socket.
    monkeypatch.setenv("RECEIPTS_SMTP_PASSWORD", "")
    monkeypatch.setenv("SUBSCRIPTION_AUTO_RENEWAL_ENABLED", renewal)
    get_settings.cache_clear()


@pytest.fixture
def flag_off(monkeypatch):
    _env(monkeypatch, renewal="false")
    yield
    get_settings.cache_clear()


@pytest.fixture
def flag_on(monkeypatch):
    _env(monkeypatch, renewal="true")
    yield
    get_settings.cache_clear()


@pytest.fixture
def no_smtp(monkeypatch):
    """Belt to the RECEIPTS_SMTP_PASSWORD braces — never touch a real socket."""
    sent: list[tuple] = []
    monkeypatch.setattr(
        receipt_service, "_smtp_send_sync",
        lambda to, subject, html: sent.append((to, subject)),
    )
    return sent


class _Charges(list):
    """A recording list that also carries the scripted provider outcome."""

    script: dict


@pytest.fixture
def charges(monkeypatch):
    """Record every token charge and script its outcome."""
    calls = _Charges()
    # `response_code`: the bank's code in source.response_code — 51 (insufficient
    # funds, SOFT) unless a test scripts a hard one.
    script: dict[str, Any] = {"status": "paid", "exc": None, "response_code": "51"}

    async def _charge(*, token, amount_halalas, description, payment_id, metadata=None):
        calls.append({"token": token, "amount": amount_halalas,
                      "payment_id": payment_id, "description": description})
        if script["exc"] is not None:
            raise script["exc"]
        return {
            "id": str(uuid.uuid4()),
            "status": script["status"],
            "amount": amount_halalas,
            "currency": "SAR",
            "live": False,
            "metadata": {"payment_id": payment_id},
            "source": {"type": "creditcard", "company": "mada",
                       "number": "4111-11XX-XXXX-1111", "token": token,
                       "message": "Insufficient funds",
                       "response_code": script["response_code"]},
        }

    monkeypatch.setattr(ps, "charge_saved_card", _charge)
    calls.script = script
    return calls


@pytest.fixture
def provider_revokes(monkeypatch):
    revoked: list[str] = []
    monkeypatch.setattr(
        pm, "revoke_token_at_provider", lambda token: (revoked.append(token), True)[1]
    )
    return revoked


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


# "Due at the next tick": 6 minutes out, inside the job's 15-minute horizon
# (renewal_retry_grace.md §4 — the job charges AT expiry, not a day early).
DUE_HOURS = 0.1


def sub(
    plan_id="pro",
    *,
    source="payment",
    hours_left: Optional[float] = DUE_HOURS,
    cancelled_at=None,
    failed_count=0,
    attempt_at=None,
    grace_until=None,
    user_id=USER,
):
    expires = _iso(_now() + timedelta(hours=hours_left)) if hours_left is not None else None
    return {
        "user_id": user_id, "plan_id": plan_id, "source": source,
        "started_at": _iso(_now() - timedelta(days=30)), "expires_at": expires,
        "renewal_cancelled_at": cancelled_at,
        "renewal_attempt_at": attempt_at,
        "renewal_failed_count": failed_count,
        "renewal_grace_until": grace_until,
    }


def fund(db, *, user_id=USER, plan_id="pro", provider="moyasar", days_ago=30, **over):
    """The purchase a running term stands on: paid, granted, never revoked.
    ``provider`` = apple / google / test_store models a store-billed term."""
    price = next(p["price_sar"] for p in PLAN_ROWS if p["plan_id"] == plan_id)
    at = _iso(_now() - timedelta(days=days_ago))
    row = {
        "payment_id": str(uuid.uuid4()), "user_id": user_id, "plan_id": plan_id,
        "amount_sar": price, "currency": "SAR", "status": "paid", "provider": provider,
        "initiated_by": "user", "renewal_attempt": 0, "upgrade_credit_sar": "0.00",
        "paid_at": at, "fulfilled_at": at, "created_at": at,
    }
    row.update(over)
    db.tables["payment_transactions"].append(row)
    return row


def store_method(db, *, user_id=USER, token=TOKEN, consent=True, revoked=False):
    row = {
        "payment_method_id": str(uuid.uuid4()),
        "user_id": user_id,
        "provider": "moyasar",
        "provider_token": token,
        "brand": "mada",
        "last4": "1111",
        "exp_month": 12,
        "exp_year": 2030,
        "consent_given_at": _iso(_now() - timedelta(days=30)) if consent else None,
        "consent_text_hash": FAKE_HASH if consent else None,
        "revoked_at": _iso(_now()) if revoked else None,
        "created_at": _iso(_now() - timedelta(days=30)),
    }
    db.tables["payment_methods"].append(row)
    return row


def renewal_rows(db):
    return [r for r in db.tables["payment_transactions"]
            if r.get("initiated_by") == "renewal"]


def sweep(db):
    return run(rs.run_due_renewals(db))


_TS_FIELDS = {
    "user_subscriptions": ("started_at", "expires_at", "renewal_attempt_at",
                           "renewal_grace_until", "renewal_cancelled_at"),
    "payment_transactions": ("period_start", "created_at", "paid_at", "fulfilled_at"),
}


def travel(db, *, hours: float) -> None:
    """Let ``hours`` pass. The fake's now() is the wall clock, so time moves the
    other way: every stored timestamp slides into the past — the subscription
    AND the ledger's period_start, so a retry still keys the same period."""
    for table, fields in _TS_FIELDS.items():
        for row in db.tables.get(table, []):
            for field in fields:
                ts = _parse(row.get(field))
                if ts is not None:
                    row[field] = _iso(ts - timedelta(hours=hours))


def the_sub(db) -> dict:
    return db.tables["user_subscriptions"][0]


# ═══════════════════════════════════════════════════════════════════════════
# THE FLAG — merging this with it off must change behaviour for zero users
# ═══════════════════════════════════════════════════════════════════════════


def test_flag_defaults_to_off():
    """The single most important line in this feature."""
    get_settings.cache_clear()
    try:
        from shared.config import Settings

        assert Settings.model_fields["SUBSCRIPTION_AUTO_RENEWAL_ENABLED"].default is False
    finally:
        get_settings.cache_clear()


def test_flag_off_sweep_does_nothing(flag_off, charges):
    db = FakeSupabase(sub())
    store_method(db)
    assert sweep(db) == {"scanned": 0, "disabled": 1}
    assert charges == []
    assert db.writes == [] and db.calls == []


def test_flag_off_checkout_advertises_no_recurring_consent(flag_off):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    result = run(ps.create_checkout(db, USER, "pro"))
    assert result["requires_recurring_consent"] is False
    assert result["recurring_disclosure_ar"] is None


def test_flag_off_consent_endpoint_answers_cleanly(flag_off):
    """A clean "not enabled" shape, not an exception the page has to swallow."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    result = run(ps.record_recurring_consent(db, USER, pid, accepted=True))
    assert result == {"enabled": False, "accepted": False,
                      "payment_id": pid, "consent_given_at": None}
    assert db.tables["audit_logs"] == [] or all(
        (r.get("metadata") or {}).get("event") != pm.CONSENT_EVENT
        for r in db.tables["audit_logs"]
    )


def test_flag_off_never_stores_a_card(flag_off):
    """Even handed a payload with a token in it, nothing is written."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    row = {"payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro"}
    fetched = {"id": "x", "source": {"type": "creditcard", "token": TOKEN}}
    assert run(pm.capture_payment_method(db, row, fetched)) is None
    assert db.tables["payment_methods"] == []


def test_flag_off_method_endpoint_is_inert(flag_off):
    """The route short-circuits before touching a table 132 may not have created,
    and "feature off" is indistinguishable from "no card" to the caller."""
    assert pm.auto_renewal_enabled() is False
    empty = pm.describe_method(None)
    assert empty["has_method"] is False
    assert all(v is None for k, v in empty.items() if k != "has_method")


def test_the_method_shape_is_flat_and_tokenless():
    """The contract إعدادات الحساب reads. `has_method` is the only field it may
    branch on — everything else is display."""
    row = {"payment_method_id": "m", "provider_token": TOKEN, "provider": "moyasar",
           "brand": "mada", "last4": "1111", "exp_month": 12, "exp_year": 2030,
           "source_type": "creditcard",
           "consent_given_at": "2026-08-11T00:00:00+00:00", "created_at": "x"}
    described = pm.describe_method(row)
    assert set(described) == {
        "has_method", "payment_method_id", "provider", "brand", "last4",
        "exp_month", "exp_year", "source_type", "consent_given_at", "created_at",
    }
    assert described["has_method"] is True and described["last4"] == "1111"
    assert described["source_type"] == "creditcard"


def test_the_method_shape_carries_wallet_provenance_and_the_funding_card():
    """`source_type` is provenance, NOT a second brand (163).

    A wallet credential is a device PAN behind a funding card, so «Apple Pay» and
    «فيزا ••2796» are both true of the same row and the dialog renders BOTH. The
    frontend brand map falls back to the raw string, so a row that said only
    `brand: "applepay"` would put bare Latin text inside an RTL panel — which is
    exactly why this is a separate field rather than an overloaded `brand`.
    """
    described = pm.describe_method(
        {"payment_method_id": "m", "brand": "visa", "last4": "2796",
         "source_type": "applepay", "consent_given_at": "x", "created_at": "x"}
    )
    assert described["source_type"] == "applepay"
    assert (described["brand"], described["last4"]) == ("visa", "2796")


def test_a_pre_163_row_reads_as_unknown_provenance_not_as_a_broken_row():
    """Every row that existed when 163 landed is NULL and was deliberately never
    back-labelled — provenance cannot be reconstructed after the fact. The key
    must still be PRESENT so the settings dialog can branch on it rather than
    crash on a missing field, and null must mean "unknown", never "not a card"."""
    described = pm.describe_method(
        {"payment_method_id": "m", "brand": "mada", "last4": "1111",
         "consent_given_at": "x", "created_at": "x"}
    )
    assert "source_type" in described and described["source_type"] is None
    assert described["has_method"] is True
    # …and the same key exists on the empty shape, so "no card" and "old card"
    # do not differ in SHAPE, only in value.
    assert "source_type" in pm.describe_method(None)


def test_the_renewal_job_is_registered_only_behind_the_flag():
    """A source-level guard, because the alternative is running the lifespan.

    If somebody ever lifts ``scheduler.add_job(id="subscription_renewals")`` out
    of its ``if settings.SUBSCRIPTION_AUTO_RENEWAL_ENABLED:`` block, a deploy
    starts charging cards. That is worth one ugly test.
    """
    source = Path(__file__).resolve().parents[1].joinpath("app", "main.py").read_text(
        encoding="utf-8"
    )
    guard = "if settings.SUBSCRIPTION_AUTO_RENEWAL_ENABLED:"
    assert guard in source
    lines = source.splitlines()
    guard_line = next(i for i, l in enumerate(lines) if l.strip() == guard)
    guard_indent = len(lines[guard_line]) - len(lines[guard_line].lstrip())
    job_line = next(i for i, l in enumerate(lines) if 'id="subscription_renewals"' in l)
    assert job_line > guard_line
    # Every line between the guard and the job registration stays INSIDE the
    # guard's block (deeper indentation, or blank).
    for line in lines[guard_line + 1: job_line + 1]:
        if line.strip():
            assert len(line) - len(line.lstrip()) > guard_indent


# ═══════════════════════════════════════════════════════════════════════════
# The disclosure + consent artefact (§6)
# ═══════════════════════════════════════════════════════════════════════════


def test_only_recurring_plans_get_a_disclosure(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    for plan_id, expected in (("pro", True), ("max", True), ("basic", False)):
        result = run(ps.create_checkout(db, USER, plan_id))
        assert result["requires_recurring_consent"] is expected, plan_id
        assert (result["recurring_disclosure_ar"] is not None) is expected, plan_id


def test_the_disclosure_states_that_renewal_is_on_and_how_to_stop(flag_on):
    """v2 (owner, 2026-08-12): the disclosure says renewal is on and where to
    stop it — nothing else.

    ⚠ The amount and cadence assertions this test used to carry were REMOVED
    deliberately, not because they stopped mattering. They are now disclosed by
    the /pay layout (order summary + billingNote) instead of by the hashed text,
    which no backend test can see. If that layout ever drops either number, this
    string becomes the only disclosure left and must take them back — so treat a
    /pay redesign as a change to this contract too.
    """
    text = pm.recurring_disclosure_ar(
        {"plan_id": "pro", "name_ar": "الاحترافية", "price_sar": "89.90",
         "duration_days": 30, "billing_cycle": "recurring_30d"}
    )
    assert "التجديد التلقائي" in text          # renewal is on
    assert "إيقاف التجديد" in text             # how to stop
    assert "إعدادات الحساب" in text            # where


def test_the_disclosure_version_tracks_the_text(flag_on):
    """A wording change that does not bump the version silently makes every
    older audit row claim the new words — which is the one thing the hash exists
    to prevent."""
    assert pm.DISCLOSURE_VERSION == "v2"


def test_a_one_time_billing_cycle_never_renews(flag_on):
    """Trap 6: `plans.billing_cycle` is finally READ, and it is a gate."""
    assert pm.plan_renews({"plan_id": "pro", "billing_cycle": "one_time"}) is False
    assert pm.plan_renews({"plan_id": "basic", "billing_cycle": "recurring_30d"}) is False
    assert pm.plan_renews({"plan_id": "pro", "billing_cycle": "recurring_30d"}) is True


def test_consent_hashes_the_servers_own_text(flag_on):
    """The client posts {"accepted": true} and NOTHING else, so it cannot claim
    it was shown different words."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    session = run(ps.create_checkout(db, USER, "pro"))
    result = run(ps.record_recurring_consent(db, USER, session["payment_id"], accepted=True))

    assert result["accepted"] is True and result["consent_given_at"]
    assert result["recurring_disclosure_ar"] == session["recurring_disclosure_ar"]

    stored = [r for r in db.tables["audit_logs"]
              if (r.get("metadata") or {}).get("event") == pm.CONSENT_EVENT]
    assert len(stored) == 1
    meta = stored[0]["metadata"]
    assert meta["consent_text_hash"] == pm.consent_text_hash(session["recurring_disclosure_ar"])
    assert meta["disclosure_version"] == pm.DISCLOSURE_VERSION
    assert stored[0]["resource_id"] == session["payment_id"]


def test_consent_is_idempotent_and_keeps_the_first_timestamp(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    first = run(ps.record_recurring_consent(db, USER, pid, accepted=True))
    second = run(ps.record_recurring_consent(db, USER, pid, accepted=True))
    assert second["consent_given_at"] == first["consent_given_at"]
    assert len([r for r in db.tables["audit_logs"]
                if (r.get("metadata") or {}).get("event") == pm.CONSENT_EVENT]) == 1


def test_consent_refused_without_an_explicit_yes(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    with pytest.raises(LunaHTTPException) as exc:
        run(ps.record_recurring_consent(db, USER, pid, accepted=False))
    assert exc.value.status_code == 400
    assert exc.value.detail == pm.CONSENT_REQUIRED_AR


def test_consent_refused_for_a_plan_that_does_not_renew(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "basic"))["payment_id"]
    with pytest.raises(LunaHTTPException) as exc:
        run(ps.record_recurring_consent(db, USER, pid, accepted=True))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.PAYMENT_CONSENT_INVALID


def test_consent_refused_on_another_users_payment(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    with pytest.raises(LunaHTTPException) as exc:
        run(ps.record_recurring_consent(db, OTHER_USER, pid, accepted=True))
    assert exc.value.status_code == 404
    assert exc.value.code is ErrorCode.PAYMENT_NOT_FOUND


def test_consent_refused_once_the_money_has_moved(flag_on):
    """Consent stamped after the charge is paperwork, not consent."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    db.tables["payment_transactions"][0]["status"] = "paid"
    with pytest.raises(LunaHTTPException) as exc:
        run(ps.record_recurring_consent(db, USER, pid, accepted=True))
    assert exc.value.status_code == 409
    assert exc.value.detail == pm.CONSENT_NOT_OPEN_AR


# ═══════════════════════════════════════════════════════════════════════════
# Tokenization (§6) — the capture, from BOTH confirmation paths
# ═══════════════════════════════════════════════════════════════════════════


def _paid_payload(pid, *, token=TOKEN):
    return {
        "id": str(uuid.uuid4()), "status": "paid", "amount": 8990, "currency": "SAR",
        "live": False, "metadata": {"payment_id": pid},
        "source": {"type": "creditcard", "company": "mada",
                   "number": "4111-11XX-XXXX-1111", "token": token,
                   "month": "12", "year": "2030"},
    }


def _applepay_payload(pid, *, token=None):
    """The REAL Apple Pay source, transcribed from a production payment
    (2026-09-20) and confirmed by Moyasar in writing 2026-09-22.

    Two fields matter and they are easy to swap by mistake:
      * ``number`` (…2796) is the FUNDING card — what the customer sees on their
        bank statement, and therefore what «فيزا ••2796» must show;
      * ``dpan`` (…2764) is the DEVICE PAN — what actually processes, and what no
        customer has ever seen.

    ``token`` defaults to None because that is the shape every Apple Pay buyer
    produced for a month: the source carries the ``token`` KEY, populated with
    null, because ``apple_pay.save_card`` was never passed.
    """
    return {
        "id": str(uuid.uuid4()), "status": "paid", "amount": 8990, "currency": "SAR",
        "live": True, "metadata": {"payment_id": pid},
        "source": {"type": "applepay", "company": "visa",
                   "number": "XXXX-XXXX-XXXX-2796",
                   "dpan": "4326-9974-XXXX-2764",
                   "name": "MOHAMMED", "message": None, "token": token},
    }


def test_token_extraction_reads_brand_last4_and_expiry():
    card = pm.extract_card_token(_paid_payload("x"))
    assert card == {"provider_token": TOKEN, "brand": "mada", "last4": "1111",
                    "exp_month": 12, "exp_year": 2030, "source_type": "creditcard"}


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"source": None}, {"source": {}}, {"source": {"type": "creditcard"}},
     {"source": {"token": "   "}},
     # The shape that cost a month of Apple Pay buyers their auto-renewal: a
     # complete, successful, LIVE applepay source whose `token` key exists and is
     # null. It must read as "no token" exactly like the others — the defect was
     # never that this crashed, it was that it was indistinguishable from them.
     {"source": {"type": "applepay", "company": "visa",
                 "number": "XXXX-XXXX-XXXX-2796",
                 "dpan": "4326-9974-XXXX-2764", "token": None}}],
)
def test_token_extraction_is_silent_when_there_is_no_token(payload):
    """The ordinary case today (save_card is never requested) and the failure
    mode if the UNVERIFIED field names are wrong: nothing, never a crash."""
    assert pm.extract_card_token(payload) is None


def test_an_applepay_token_reads_the_funding_card_not_the_dpan():
    """Once `apple_pay.save_card` ships, THIS is what arrives — and the parse has
    to get two things right at once.

    1. ``source_type`` must come out as ``applepay``. Capture is a pure duck-type
       on ``source.token``, so without this the wallet population and the card
       population become indistinguishable in our own database, permanently.
    2. ``brand``/``last4`` must come from ``company``/``number`` — visa/2796, the
       FUNDING card — and NOT from the ``dpan`` (…2764). Moyasar confirmed the
       split in writing; 2796 is the number on the customer's statement, 2764 is
       a number they have never seen. A "fix" that reads the dpan would replace a
       recognisable card with an unrecognisable one and look like a bug to them.
    """
    card = pm.extract_card_token(_applepay_payload("x", token=TOKEN))
    assert card == {"provider_token": TOKEN, "brand": "visa", "last4": "2796",
                    "exp_month": None, "exp_year": None, "source_type": "applepay"}
    assert "2764" not in str(card)          # the dpan never leaks into display


def test_token_object_spellings_are_understood():
    """The TOKEN object names things differently from a payment source — `brand`
    not `company`, `last_four` not `number` — and carries the expiry the payment
    response omits entirely. Production feeds it through this same parser with
    `token` injected from `id`, which is what this asserts.

    ``source_type`` is None here and that is correct: a token object carries no
    `type`, provenance is a fact about the PAYMENT, and the enrichment in
    ``capture_payment_method`` deliberately never overwrites it.
    """
    token_obj = {
        "id": TOKEN, "status": "active", "brand": "visa", "funding": "credit",
        "country": "SA", "month": "9", "year": "2029", "last_four": "4242",
    }
    card = pm.extract_card_token({"source": {**token_obj, "token": token_obj["id"]}})
    assert card == {"provider_token": TOKEN, "brand": "visa", "last4": "4242",
                    "exp_month": 9, "exp_year": 2029, "source_type": None}


@pytest.fixture(autouse=True)
def provider_token_object(monkeypatch):
    """Stub ``GET /v1/tokens/{id}``. ``box[0]`` is what the provider answers;
    None models any failure (transport, 404, non-JSON).

    ⚠ AUTOUSE ON PURPOSE. Without it, any test that reaches
    ``capture_payment_method`` makes a REAL HTTPS call to Moyasar — observed
    once (a live 401 in the suite output) before this was made autouse. A unit
    suite must never touch a payment provider: it is slow, flaky, offline-hostile,
    and one bad refactor away from hitting a live endpoint with a real key.
    Tests wanting a specific token object just request this fixture and set
    ``box[0]``; everyone else silently gets the None default.
    """
    box: list = [None]
    monkeypatch.setattr(pm, "fetch_token_at_provider", lambda token: box[0])
    return box


def _consent_row(db, pid):
    db.tables["audit_logs"].append({
        "resource_type": "payment_transaction", "resource_id": pid,
        "created_at": _iso(_now()),
        "metadata": {"event": pm.CONSENT_EVENT, "consent_text_hash": FAKE_HASH,
                     "consented_at": _iso(_now())},
    })


def _payload_no_expiry(pid, *, token=TOKEN):
    """What ``save_card`` ACTUALLY returns: no month/year in the payment source
    (verified against docs.moyasar.com). The expiry exists only on the token."""
    payload = _paid_payload(pid, token=token)
    payload["source"].pop("month", None)
    payload["source"].pop("year", None)
    return payload


def test_token_object_supplies_the_expiry_the_payment_omits(flag_on, provider_token_object):
    provider_token_object[0] = {
        "id": TOKEN, "status": "active", "brand": "mada",
        "last_four": "1111", "month": "7", "year": "2028",
    }
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _payload_no_expiry(pid)))
    stored = db.tables["payment_methods"][0]
    assert (stored["exp_month"], stored["exp_year"]) == (7, 2028)


def test_a_token_the_provider_will_not_charge_is_never_stored(flag_on, provider_token_object):
    """Only `active` is chargeable. Storing an inactive token would put
    «مدى ••1111» in إعدادات الحساب — telling the user renewal is set up while
    every renewal silently declines."""
    provider_token_object[0] = {"id": TOKEN, "status": "inactive",
                                "brand": "mada", "last_four": "1111"}
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _paid_payload(pid))) is None
    assert db.tables["payment_methods"] == []


def test_an_unreachable_token_fetch_does_not_block_the_capture(flag_on, provider_token_object):
    """The fetch is an enrichment, never a gate: unknown status must PROCEED, or
    one Moyasar hiccup stops every card on the platform from being saved."""
    provider_token_object[0] = None
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _paid_payload(pid)))
    assert db.tables["payment_methods"][0]["provider_token"] == TOKEN


def test_a_purchase_with_no_explicit_consent_row_is_still_consented(flag_on):
    """v2 (owner, 2026-08-12): the consent CHECKBOX is gone. The disclosure is a
    plain reminder on /pay and the affirmative act is completing the purchase,
    so a paid renewing plan carries consent even with no audit row.

    ⚠ This test asserted the OPPOSITE until 2026-08-12, and the inversion is the
    point: under the old model a missing consent row meant "refuse to store".
    Keeping that behaviour after the checkbox was deleted would have disabled
    tokenization entirely — silently, since capture never raises.
    """
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro",
           "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _paid_payload(pid)))
    stored = db.tables["payment_methods"][0]
    assert stored["provider_token"] == TOKEN
    # The artefact is still real and still provable — hashed from the server's
    # own constant, not from anything the client sent.
    assert stored["consent_text_hash"] == pm.consent_text_hash(
        pm.RECURRING_DISCLOSURE_AR
    )
    assert stored["consent_given_at"]


def test_an_explicit_consent_row_still_wins(flag_on):
    """A user who ticked the v1 checkbox keeps v1's hash — evidence of the
    longer text THEY saw, not the shorter text we show today."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    db.tables["audit_logs"].append({
        "resource_type": "payment_transaction", "resource_id": pid,
        "created_at": _iso(_now()),
        "metadata": {"event": pm.CONSENT_EVENT, "consent_text_hash": FAKE_HASH,
                     "consented_at": _iso(_now())},
    })
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _paid_payload(pid)))
    assert db.tables["payment_methods"][0]["consent_text_hash"] == FAKE_HASH


def test_basic_never_tokenizes(flag_on):
    """Storing a card for a plan that cannot renew is a credential with no
    purpose — which PDPL does not love."""
    db = FakeSupabase(sub("basic", hours_left=48))
    row = {"payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "basic"}
    db.tables["audit_logs"].append({
        "resource_type": "payment_transaction", "resource_id": row["payment_id"],
        "created_at": _iso(_now()),
        "metadata": {"event": pm.CONSENT_EVENT, "consent_text_hash": FAKE_HASH,
                     "consented_at": _iso(_now())},
    })
    assert run(pm.capture_payment_method(db, row, _paid_payload(row["payment_id"]))) is None
    assert db.tables["payment_methods"] == []


def test_capture_is_idempotent_across_both_confirmation_paths(flag_on):
    """3DS destroys the callback page, so /verify AND the webhook both run the
    capture. The second must find the first's row, not make another."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}
    db.tables["audit_logs"].append({
        "resource_type": "payment_transaction", "resource_id": pid,
        "created_at": _iso(_now()),
        "metadata": {"event": pm.CONSENT_EVENT, "consent_text_hash": FAKE_HASH,
                     "consented_at": _iso(_now())},
    })

    first = run(pm.capture_payment_method(db, row, _paid_payload(pid)))
    second = run(pm.capture_payment_method(db, row, _paid_payload(pid)))

    assert first and first == second
    assert len(db.tables["payment_methods"]) == 1
    stored = db.tables["payment_methods"][0]
    assert stored["provider_token"] == TOKEN
    assert stored["consent_text_hash"] == FAKE_HASH


def test_a_second_card_replaces_and_revokes_the_first(flag_on, provider_revokes):
    """One active method per user (132's partial index) — and the displaced
    token dies at the provider, not just in our table."""
    db = FakeSupabase(sub("pro", hours_left=720))
    store_method(db, token="token_old")
    pid = str(uuid.uuid4())
    db.tables["audit_logs"].append({
        "resource_type": "payment_transaction", "resource_id": pid,
        "created_at": _iso(_now()),
        "metadata": {"event": pm.CONSENT_EVENT, "consent_text_hash": FAKE_HASH,
                     "consented_at": _iso(_now())},
    })

    run(pm.capture_payment_method(
        db, {"payment_id": pid, "user_id": USER, "plan_id": "pro"},
        _paid_payload(pid, token="token_new"),
    ))

    active = [m for m in db.tables["payment_methods"] if not m.get("revoked_at")]
    assert len(active) == 1 and active[0]["provider_token"] == "token_new"
    assert provider_revokes == ["token_old"]


# ═══════════════════════════════════════════════════════════════════════════
# Apple Pay — provenance (163) and the loud failure (Phase 0)
#
# Context: `pro`/`max` renew by charging a stored token, and that token only
# exists if `save_card` was passed at checkout. We passed it inside
# `credit_card` and never inside `apple_pay`, so for a month every Apple Pay
# buyer got a normal grant and was silently never enrolled — 3 of the first 10
# paid purchases. Nothing in the backend branched on `source.type`, so the two
# populations would have stayed indistinguishable even after the token arrived.
# ═══════════════════════════════════════════════════════════════════════════


def test_a_renewable_purchase_that_stores_no_token_is_loud_and_queryable(
    flag_on, caplog
):
    """The line that let this run for a month, and the two things wrong with it.

    It was **INFO**, which is indistinguishable from a `basic` purchase or a
    flag-off deploy — so a renewable purchase silently storing nothing looked
    exactly like the two cases where storing nothing is correct. And it asserted
    a CAUSE ("save_card not requested") that this function cannot know: from
    there, a wallet payment we never asked to tokenize, a `save_card` the
    provider refused, and a payload whose field names moved are the same event.

    So: WARNING, carrying `source.type` — the one field that separates the
    populations — plus an `audit_logs` row, because "grep the logs" is not a way
    to find out how many customers this has happened to.
    """
    caplog.set_level(logging.INFO, logger="backend.app.services.payment_method_service")
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro",
           "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _applepay_payload(pid))) is None
    assert db.tables["payment_methods"] == []

    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING
                and "no card token" in r.getMessage()]
    assert len(warnings) == 1, "a renewable purchase storing nothing must not be INFO"
    assert "applepay" in warnings[0].getMessage()
    assert "save_card" not in warnings[0].getMessage(), (
        "the message must not assert a cause this function cannot know"
    )

    audited = [r for r in db.tables["audit_logs"]
               if (r.get("metadata") or {}).get("event") == pm.NO_TOKEN_EVENT]
    assert len(audited) == 1
    assert audited[0]["resource_type"] == "payment_transaction"
    assert audited[0]["resource_id"] == pid
    assert audited[0]["metadata"]["source_type"] == "applepay"
    assert audited[0]["metadata"]["plan_id"] == "pro"


def test_a_successful_renewal_never_reports_a_missing_token(flag_on, caplog):
    """The alarm must not fire on the thing working.

    OBSERVED LIVE on the first real renewal (2026-09-23, payment 9a37f744, a mada
    card tokenized through Apple Pay and charged merchant-initiated): the provider
    APPROVED it, the term extended — and capture wrote TWO `card_token_missing`
    audit rows saying the subscription would not auto-renew. A renewal is charged
    against the already-stored card, and Moyasar's response to a token charge
    carries no `source.token` — it echoes the ORIGINAL instrument's type
    (`applepay`) instead. So the no-token branch read a success as a failure.

    An alarm that fires on every success buries the one real case, which is the
    entire reason this event exists.
    """
    caplog.set_level(logging.INFO, logger="backend.app.services.payment_method_service")
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro",
           "initiated_by": "renewal", "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _applepay_payload(pid))) is None

    assert [r for r in db.tables["audit_logs"]
            if (r.get("metadata") or {}).get("event") == pm.NO_TOKEN_EVENT] == [], (
        "a renewal has nothing to capture and must not be audited as a failure"
    )
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING
                and "no card token" in r.getMessage()]


def test_a_missing_token_on_a_card_purchase_is_audited_too(flag_on):
    """Not an Apple-Pay-only tripwire. A `creditcard` source that yields no token
    is a DIFFERENT and more alarming failure — we did ask for `save_card` there —
    so it must be just as visible, and the audit row must say which it was."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro",
           "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _paid_payload(pid, token=None))) is None
    audited = [r for r in db.tables["audit_logs"]
               if (r.get("metadata") or {}).get("event") == pm.NO_TOKEN_EVENT]
    assert len(audited) == 1 and audited[0]["metadata"]["source_type"] == "creditcard"


def test_capture_records_that_the_credential_came_from_a_wallet(flag_on):
    """The state the frontend fix creates: an Apple Pay payment that DOES carry a
    token. The row must record `applepay` while still displaying the FUNDING card
    — «Apple Pay» and «فيزا ••2796» are both true of it, and 2764 (the device PAN)
    is not a number the customer has ever seen."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _applepay_payload(pid, token=TOKEN)))
    stored = db.tables["payment_methods"][0]
    assert stored["source_type"] == "applepay"
    assert (stored["brand"], stored["last4"]) == ("visa", "2796")
    assert "2764" not in str(stored)


def test_capture_records_a_card_purchase_as_a_card(flag_on):
    """The other half of the same contract — provenance is recorded on BOTH
    paths, or a NULL would be ambiguous between "old row" and "wallet"."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    assert run(pm.capture_payment_method(
        db, {"payment_id": pid, "user_id": USER, "plan_id": "pro"}, _paid_payload(pid)
    ))
    assert db.tables["payment_methods"][0]["source_type"] == "creditcard"


def test_the_card_is_still_stored_when_163_is_not_applied(flag_on):
    """`source_type` is a label; the row is the whole feature.

    Migration 163 may land after the deploy that writes it (unlike 132, which
    must land first). If the INSERT went down with the column, a backend running
    ahead of the migration would store NO credential at all — reintroducing, in a
    new costume, the exact bug the column exists to make visible. Same tolerance,
    for the same reason, as `_mark_failed`'s `decline_reason` retry (133).
    """
    db = FakeSupabase(sub("pro", hours_left=720))
    db.missing_columns = {"source_type"}
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    row = {"payment_id": pid, "user_id": USER, "plan_id": "pro"}

    assert run(pm.capture_payment_method(db, row, _applepay_payload(pid, token=TOKEN)))
    stored = db.tables["payment_methods"][0]
    assert stored["provider_token"] == TOKEN
    assert "source_type" not in stored
    # The credential is complete in every way that can actually charge it.
    assert stored["consent_given_at"] and stored["consent_text_hash"]


def test_an_unknown_source_type_never_costs_us_the_credential(flag_on):
    """163's CHECK admits exactly three values, and `source_type` rides the SAME
    insert as the token. If Moyasar invents a fourth instrument, sending it would
    fail the INSERT WHOLE — trading a stored card, and therefore a renewal, for a
    label. The backend mirrors the CHECK domain and stores NULL instead."""
    db = FakeSupabase(sub("pro", hours_left=720))
    pid = str(uuid.uuid4())
    _consent_row(db, pid)
    payload = _paid_payload(pid)
    payload["source"]["type"] = "stcpay"          # not in KNOWN_SOURCE_TYPES

    assert run(pm.capture_payment_method(
        db, {"payment_id": pid, "user_id": USER, "plan_id": "pro"}, payload
    ))
    stored = db.tables["payment_methods"][0]
    assert stored["provider_token"] == TOKEN
    assert stored.get("source_type") is None
    # The parse still tells the truth; only the WRITE is filtered.
    assert pm.extract_card_token(payload)["source_type"] == "stcpay"


def test_the_backend_domain_matches_163s_check_constraint():
    """The frozenset and the CHECK are two copies of one fact, in two languages.
    If they drift, the safe-looking one (Python) starts sending values the other
    rejects — on the insert that stores a payment credential."""
    sql = (
        Path(__file__).resolve().parents[2]
        .joinpath("shared", "db", "migrations", "163_payment_method_source_type.sql")
        .read_text(encoding="utf-8")
    )
    assert pm.KNOWN_SOURCE_TYPES == {"creditcard", "applepay", "samsungpay"}
    for value in pm.KNOWN_SOURCE_TYPES:
        assert f"'{value}'" in sql, f"163's CHECK does not admit {value!r}"


def test_a_backend_ahead_of_163_still_shows_the_user_their_card():
    """The read fallback, and why it is not tidiness.

    `_select_active` asks for `source_type`. Without the retry, a 42703 from a
    database without the column would reach `get_active_method`'s missing-relation
    handler — which answers "no stored card". A user with a perfectly good card
    would be told, in إعدادات الحساب, that they have none, and would be invited to
    buy again to fix it.

    Stubbed rather than driven through FakeSupabase because that fake models a
    missing column only on the FILTER and the PAYLOAD, never on the selected
    column list — so it cannot see this failure at all.
    """
    calls: list[str] = []

    class _Res:
        data = [{"payment_method_id": "m", "brand": "mada", "last4": "1111"}]

    class _Q:
        def select(self, columns):
            calls.append(columns)
            if "source_type" in columns:
                raise RuntimeError(
                    'column payment_methods.source_type does not exist (42703)'
                )
            return self

        def eq(self, *_a):
            return self

        def is_(self, *_a):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            return _Res()

    class _DB:
        def table(self, _name):
            return _Q()

    row = pm.get_active_method(_DB(), USER)
    assert row is not None and row["last4"] == "1111"
    assert len(calls) == 2 and "source_type" not in calls[1]
    assert pm.describe_method(row)["source_type"] is None


def test_the_public_shape_never_carries_the_token():
    row = {"payment_method_id": "m", "provider_token": TOKEN, "brand": "mada",
           "last4": "1111", "consent_text_hash": FAKE_HASH, "user_id": USER}
    described = pm.describe_method(row)
    assert "provider_token" not in described
    assert TOKEN not in str(described)
    # The credential is not even SELECTED on the read path.
    assert "provider_token" not in pm._METHOD_PUBLIC_COLUMNS


def test_revoke_marks_the_row_and_kills_the_token(flag_on, provider_revokes):
    db = FakeSupabase(sub("pro", hours_left=720))
    store_method(db)
    result = run(pm.revoke_active_method(db, USER))
    assert result["revoked"] is True and result["provider_confirmed"] is True
    # The emptied card shape rides along so the caller can cache it directly.
    assert result["has_method"] is False and result["last4"] is None
    assert db.tables["payment_methods"][0]["revoked_at"]
    assert provider_revokes == [TOKEN]
    # …and it is idempotent.
    assert run(pm.revoke_active_method(db, USER))["revoked"] is False


def test_account_purge_revokes_the_token_at_the_provider(flag_on, provider_revokes):
    """Plan §10: a live token on a deleted account is the worst version of this
    bug — the row is about to be cascaded away, taking the token with it."""
    db = FakeSupabase(sub("pro", hours_left=720))
    store_method(db)
    assert pm.revoke_all_for_user_sync(db, USER, reason="account_purge") == 1
    assert provider_revokes == [TOKEN]
    assert db.tables["payment_methods"][0]["revoked_at"]


def test_purge_revoke_never_raises_when_the_table_is_missing(flag_on):
    """A purge that failed over a card token would miss a PDPL deadline."""
    db = FakeSupabase(sub("pro", hours_left=720))
    db.missing_columns = {"provider_token"}
    assert pm.revoke_all_for_user_sync(db, USER, reason="account_purge") == 0


# ═══════════════════════════════════════════════════════════════════════════
# THE JOB (§7)
# ═══════════════════════════════════════════════════════════════════════════


def test_a_due_term_is_charged_from_the_catalog_price(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)

    stats = sweep(db)

    assert stats["renewed"] == 1
    assert len(charges) == 1
    assert charges[0]["token"] == TOKEN
    assert charges[0]["amount"] == 9490           # plans.price_sar, nothing else
    row = renewal_rows(db)[0]
    assert row["status"] == "paid" and row["fulfilled_at"]
    assert row["amount_sar"] == "94.90"
    assert row["renewal_attempt"] == 0
    assert row["upgrade_credit_sar"] == "0.00"    # a renewal is never prorated


def test_the_amount_is_never_the_last_payments_amount(flag_on, charges, no_smtp):
    """A prorated upgrade paid 200.00 for `max`; the RENEWAL is 219.90."""
    db = FakeSupabase(sub("max", hours_left=DUE_HOURS))
    store_method(db)
    db.tables["payment_transactions"].append({
        "payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "max",
        "amount_sar": "200.00", "status": "paid", "initiated_by": "user",
        "upgrade_credit_sar": "89.90", "created_at": _iso(_now() - timedelta(days=30)),
    })

    sweep(db)
    assert charges[0]["amount"] == 21990


def test_term_extends_from_expires_at_not_now(flag_on, charges, no_smtp):
    """Plan trap 3. The job runs up to 15 minutes before expiry; a term that
    renewed from now() would shave that off EVERY cycle, and nobody would
    notice for months."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    old_expiry = _parse(db.tables["user_subscriptions"][0]["expires_at"])

    sweep(db)

    new_expiry = _parse(db.tables["user_subscriptions"][0]["expires_at"])
    assert new_expiry == old_expiry + timedelta(days=30)
    # …and emphatically not now() + 30d, which would be ~6 minutes earlier.
    assert new_expiry > _now() + timedelta(days=30, minutes=5)


def test_two_sweeps_charge_exactly_once(flag_on, charges, no_smtp):
    """THE test. Two ticks, a retry, or a redeploy mid-run must not double-charge
    — and the guard that stops it is the DB unique index, not Python."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)

    first = sweep(db)
    second = sweep(db)

    assert first["renewed"] == 1
    assert second.get("renewed") is None
    assert len(charges) == 1
    assert len(renewal_rows(db)) == 1


def test_a_racing_insert_loses_at_the_database(flag_on, charges, no_smtp):
    """The pre-filter is a convenience; the constraint is the guard. Strip the
    pre-filter and the DB must still refuse the second row."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    subscription = dict(db.tables["user_subscriptions"][0])

    import backend.app.services.renewal_service as module

    original = module._existing_renewal_rows
    module._existing_renewal_rows = lambda *_a, **_k: []
    try:
        assert run(module._renew_one(db, subscription)) == "renewed"
        # The subscription row the second caller holds is the STALE one — the
        # exact shape a concurrent tick would have read.
        assert run(module._renew_one(db, subscription)) == "skipped_already_renewed"
    finally:
        module._existing_renewal_rows = original

    assert len(charges) == 1


def test_a_cancelled_subscriber_is_never_charged(flag_on, charges, no_smtp):
    """The promise «لن يُجدَّد اشتراكك» that 120's UI has been making since
    before an engine existed. This filter is what finally makes it true."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS, cancelled_at=_iso(_now())))
    store_method(db)
    assert sweep(db) == {"scanned": 0}
    assert charges == [] and renewal_rows(db) == []


@pytest.mark.parametrize("source", ["code", "manual", "signup", "marketing"])
def test_a_non_payment_grant_is_never_charged(flag_on, charges, no_smtp, source):
    """A code / marketing / manual / signup grant has no card behind it. Even
    with a stored token on the account, it must not be touched."""
    db = FakeSupabase(sub("pro", source=source, hours_left=DUE_HOURS))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_basic_is_never_renewed(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("basic", hours_left=DUE_HOURS))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_a_one_time_billing_cycle_stops_the_job(flag_on, charges, no_smtp):
    """Second wall: even a pro row is refused if the catalog says one_time."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    for plan in db.tables["plans"]:
        if plan["plan_id"] == "pro":
            plan["billing_cycle"] = "one_time"
    assert sweep(db)["skipped_plan_not_recurring"] == 1
    assert charges == [] and renewal_rows(db) == []


@pytest.mark.parametrize("hours_left", [48, 6, 0.5])
def test_a_term_outside_the_horizon_waits(flag_on, charges, no_smtp, hours_left):
    """Charge AT expiry (renewal_retry_grace.md §0.1): a term 6h out used to be
    charged by the daily job; now it waits for the last tick before it lapses."""
    db = FakeSupabase(sub("pro", hours_left=hours_left))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_the_horizon_is_one_tick():
    assert rs.DUE_HORIZON == timedelta(minutes=15)


def test_a_missed_tick_still_charges_a_term_that_just_lapsed(flag_on, charges, no_smtp):
    """The tick before expiry was missed (a restart): the next one still renews
    — a lower bound of `now` would have let the term lapse with no attempt."""
    db = FakeSupabase(sub("pro", hours_left=-1))
    store_method(db)
    assert sweep(db)["renewed"] == 1
    assert len(charges) == 1


def test_a_term_lapsed_past_the_retry_grace_is_never_charged(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=-3))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_no_stored_card_means_no_charge_and_no_row(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    assert sweep(db)["skipped_no_method"] == 1
    assert charges == [] and renewal_rows(db) == []


def test_a_card_without_consent_is_not_chargeable(flag_on, charges, no_smtp):
    """A token with no consent artefact is a credential we hold with no right to
    use it (plan §5.1)."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db, consent=False)
    assert sweep(db)["skipped_no_method"] == 1
    assert charges == []


def test_a_revoked_card_is_not_chargeable(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db, revoked=True)
    assert sweep(db)["skipped_no_method"] == 1
    assert charges == []


def test_the_ledger_row_exists_before_the_provider_is_called(flag_on, no_smtp, monkeypatch):
    """Crash-safe ordering — the same rule as "the user's message is saved
    before the AI call". If the process dies at the charge, the row is there."""
    seen: dict[str, Any] = {}

    async def _charge(*, token, amount_halalas, description, payment_id, metadata=None):
        seen["rows"] = [dict(r) for r in renewal_rows(db)]
        raise ps.MoyasarUnavailable("boom")

    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    monkeypatch.setattr(ps, "charge_saved_card", _charge)

    sweep(db)
    assert len(seen["rows"]) == 1
    assert seen["rows"][0]["status"] == "initiated"


def test_the_renewal_never_touches_plan_id(flag_on, charges, no_smtp):
    """⚠ `trg_user_subscriptions_assignment` is BEFORE UPDATE **OF plan_id** and
    re-derives expires_at. A bookkeeping write that named plan_id would re-stamp
    the very term this job just paid to extend."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    sweep(db)

    bookkeeping = [
        w for w in db.writes
        if w[0] == "user_subscriptions" and w[1] == "update"
        and "renewal_attempt_at" in w[2]
    ]
    assert bookkeeping
    for _table, _op, payload in bookkeeping:
        assert "plan_id" not in payload
        assert "expires_at" not in payload      # grant_plan owns the term


def test_a_successful_renewal_resets_the_ladder(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(hours=13)),
                          grace_until=_iso(_now() + timedelta(hours=12))))
    store_method(db)
    sweep(db)
    row = db.tables["user_subscriptions"][0]
    assert row["renewal_failed_count"] == 0 and row["renewal_attempt_at"]
    assert row["renewal_grace_until"] is None


# ═══════════════════════════════════════════════════════════════════════════
# Ambiguity is fail-closed (rule 3)
# ═══════════════════════════════════════════════════════════════════════════


def test_a_transport_failure_blocks_the_period_instead_of_retrying(flag_on, charges, no_smtp):
    """We never saw an answer, so the money may well have moved. Retrying blind
    is the double charge; blocking is a support ticket."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarUnavailable("timeout")   # type: ignore[attr-defined]

    assert sweep(db)["ambiguous"] == 1
    row = renewal_rows(db)[0]
    assert row["status"] == "initiated"                 # NOT failed
    # The ladder did not advance, so nothing schedules a retry…
    assert db.tables["user_subscriptions"][0]["renewal_failed_count"] == 0
    # …and the next tick refuses to charge again.
    charges.script["exc"] = None                        # type: ignore[attr-defined]
    assert sweep(db)["ambiguous"] == 1
    assert len(charges) == 1
    assert len(renewal_rows(db)) == 1


def test_an_unresolved_row_blocks_at_the_database_too(flag_on, charges, no_smtp):
    """Belt AND braces. Strip the Python pre-filter and 132's index still
    refuses: its predicate is `status <> 'failed'`, so an `initiated` row keeps
    the period closed at ANY attempt number."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarUnavailable("timeout")

    assert sweep(db)["ambiguous"] == 1
    charges.script["exc"] = None

    import backend.app.services.renewal_service as module

    original = module._existing_renewal_rows
    module._existing_renewal_rows = lambda *_a, **_k: []
    try:
        # Also pretend the ladder advanced, so this is attempt 1, not 0.
        stale = dict(db.tables["user_subscriptions"][0])
        stale["renewal_failed_count"] = 1
        assert run(module._renew_one(db, stale)) == "skipped_already_renewed"
    finally:
        module._existing_renewal_rows = original

    # Only the first (unresolved) attempt ever reached the provider.
    assert len(charges) == 1
    assert len(renewal_rows(db)) == 1


def test_an_upgrade_mid_charge_holds_the_grant_instead_of_downgrading(
    flag_on, charges, no_smtp, monkeypatch
):
    """The narrow race with the ugliest outcome: the user upgrades pro→max while
    their pro renewal is in flight. grant_plan writes plan_id unconditionally, so
    granting would silently downgrade somebody who just paid 219.90 — and neither
    they nor support would ever work out why."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)

    original = ps.charge_saved_card

    async def _charge_then_upgrade(**kwargs):
        result = await original(**kwargs)
        # …the upgrade lands between the charge and the grant.
        db.tables["user_subscriptions"][0]["plan_id"] = "max"
        return result

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_upgrade)

    assert sweep(db)["held"] == 1
    assert db.tables["user_subscriptions"][0]["plan_id"] == "max"   # untouched
    row = renewal_rows(db)[0]
    # Money IS recorded — a charge with an `initiated` row and no receipt is the
    # worse failure — and the customer can refund it for 24h.
    assert row["status"] == "paid" and row["paid_at"]
    assert not row.get("fulfilled_at")
    assert "grant_plan" not in db.calls
    assert ps.transaction_summary(row)["refundable"] is True


def test_a_provider_refusal_is_an_ordinary_decline(flag_on, charges, no_smtp):
    """A 4xx is Moyasar saying "no" BEFORE taking money — provable no-charge, so
    the ladder may advance."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarError("bad token", status=400)  # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1
    assert renewal_rows(db)[0]["status"] == "failed"
    assert db.tables["user_subscriptions"][0]["renewal_failed_count"] == 1


def test_a_decline_records_the_providers_reason(flag_on, charges, no_smtp):
    """`decline_reason` (migration 133) is what makes "expired card vs empty
    balance" a GROUP BY instead of a JSON dig. The full response still lands in
    raw_payload; this is the aggregatable copy."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarError("card expired", status=402)  # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1
    failed = renewal_rows(db)[0]
    assert failed["status"] == "failed"
    assert "card expired" in (failed.get("decline_reason") or "")
    assert failed.get("raw_payload")          # the untruncated original survives too


def test_a_decline_reason_is_truncated_not_stored_whole(flag_on, charges, no_smtp):
    """A provider is free to return an essay; this column exists to be grouped,
    not read as a document."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarError("x" * 4000, status=402)  # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1
    assert len(renewal_rows(db)[0]["decline_reason"]) <= 500


@pytest.mark.parametrize(
    "exc,provable",
    [(ps.MoyasarError("x", status=400), True),
     (ps.MoyasarError("x", status=402), True),
     (ps.MoyasarNotFound("x", status=404), True),
     (ps.MoyasarError("x", status=408), False),
     (ps.MoyasarError("x", status=429), False),
     (ps.MoyasarError("x", status=500), False),
     (ps.MoyasarError("no json body"), False),
     (ps.MoyasarUnavailable("timeout"), False)],
)
def test_only_a_provable_no_charge_advances_the_ladder(exc, provable):
    assert rs._charge_definitely_did_not_happen(exc) is provable


def test_an_unconfigured_provider_burns_no_rung(flag_on, monkeypatch, no_smtp):
    """Our misconfiguration must not cost the customer a retry, or leave an
    unresolvable row behind."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    settings = get_settings()
    monkeypatch.setattr(settings, "MOYASAR_SECRET_KEY", None)

    assert sweep(db)["skipped_unconfigured"] == 1
    assert renewal_rows(db) == []
    assert db.tables["user_subscriptions"][0]["renewal_failed_count"] == 0


# ═══════════════════════════════════════════════════════════════════════════
# Dunning (renewal_retry_grace.md) — 0, +12h, +24h inside a 24h grace, then lapse
# ═══════════════════════════════════════════════════════════════════════════


def test_the_ladder_is_zero_twelve_twentyfour():
    assert rs.LADDER_HOURS == (0, 12, 24) and rs.MAX_ATTEMPTS == 3
    assert rs.GRACE_PERIOD == timedelta(hours=24, minutes=30)


def test_a_retry_waits_for_its_rung(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=-2, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(hours=3)),
                          grace_until=_iso(_now() + timedelta(hours=22))))
    store_method(db)
    assert sweep(db)["scanned"] == 0            # +12h has not passed
    assert charges == []


def test_the_rung_fires_on_the_tick_it_is_due_on():
    """Prod 2026-10-28/29: renewal_attempt_at is stamped seconds AFTER the tick
    (03:30:11), so "12h since" is first true seconds after the tick 12h later —
    and without slack the rung slipped a whole tick (the daily job: a day)."""
    now = _now()
    row = sub("pro", hours_left=-12, failed_count=1,
              grace_until=_iso(now + timedelta(hours=12)))
    row["renewal_attempt_at"] = _iso(now - timedelta(hours=12) + timedelta(seconds=11))
    assert rs._retry_is_due(row, now) is True
    row["renewal_attempt_at"] = _iso(now - timedelta(hours=11, minutes=45))
    assert rs._retry_is_due(row, now) is False   # one tick early is still early


def test_each_attempt_is_its_own_row_with_an_incremented_number(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1           # attempt 0, at expiry
    travel(db, hours=12)
    assert sweep(db)["declined"] == 1           # +12h
    travel(db, hours=12)
    assert sweep(db)["lapsed"] == 1             # +24h — the last rung

    rows = sorted(renewal_rows(db), key=lambda r: r["renewal_attempt"])
    assert [r["renewal_attempt"] for r in rows] == [0, 1, 2]
    assert all(r["status"] == "failed" for r in rows)
    # Every attempt keyed the SAME period — that is what makes the unique index
    # able to tell a retry from a duplicate.
    assert len({r["period_start"] for r in rows}) == 1
    assert len(charges) == 3

    travel(db, hours=12)
    assert sweep(db)["scanned"] == 0            # the ladder is over
    assert len(charges) == 3


def test_a_soft_decline_opens_the_grace(flag_on, charges, no_smtp):
    """§0.1: on a soft decline the user keeps Pro/Max while the card is
    retried — access until expires_at + 24h (+30 min for the last attempt)."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    expires = _parse(the_sub(db)["expires_at"])
    charges.script["status"] = "failed"          # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1
    row = the_sub(db)
    assert row["renewal_failed_count"] == 1
    assert _parse(row["renewal_grace_until"]) == expires + rs.GRACE_PERIOD
    assert row["expires_at"] == _iso(expires)    # the period key never moves


def test_a_late_first_attempt_still_gets_its_whole_ladder(flag_on, charges, no_smtp):
    """A first attempt after a missed tick anchors the grace on NOW, so the
    +24h rung still lands inside it."""
    db = FakeSupabase(sub("pro", hours_left=-1))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]

    before = _now()
    assert sweep(db)["declined"] == 1
    assert _parse(the_sub(db)["renewal_grace_until"]) >= before + rs.GRACE_PERIOD


def test_the_middle_rung_keeps_the_grace(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    sweep(db)
    travel(db, hours=12)
    grace = the_sub(db)["renewal_grace_until"]

    assert sweep(db)["declined"] == 1
    assert the_sub(db)["renewal_grace_until"] == grace
    assert the_sub(db)["renewal_failed_count"] == 2


def test_the_last_rung_lapses_now(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    sweep(db)
    travel(db, hours=12)
    sweep(db)
    travel(db, hours=12)

    assert sweep(db)["lapsed"] == 1
    row = the_sub(db)
    assert row["renewal_failed_count"] == rs.MAX_ATTEMPTS
    # grace = now(): the term ended a day ago, so access ends with this tick
    assert _parse(row["renewal_grace_until"]) <= _now()
    assert _parse(row["expires_at"]) < _now()


@pytest.mark.parametrize("code", sorted(rs.HARD_DECLINE_CODES))
def test_a_hard_decline_gives_up_at_once(flag_on, charges, monkeypatch, code):
    """§0.3: a lost / stolen / expired card cannot be fixed by retrying — no
    ladder, no grace, the final email."""
    notices: list[dict] = []

    async def _notice(_db, *, payment_row, plan_name_ar, expires_at=None, final=False):
        notices.append({"final": final, "expires_at": expires_at})

    monkeypatch.setattr(rs, "send_renewal_failed_notice", _notice)
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script.update(status="failed", response_code=code)  # type: ignore[attr-defined]

    assert sweep(db)["lapsed"] == 1
    row = the_sub(db)
    assert row["renewal_failed_count"] == rs.MAX_ATTEMPTS
    # "now" is before this term's own end: paid time stands, no grace past it
    assert _parse(row["renewal_grace_until"]) <= _parse(row["expires_at"])
    assert notices == [{"final": True, "expires_at": None}]

    travel(db, hours=12)
    assert sweep(db)["scanned"] == 0             # nothing retries
    assert len(charges) == 1


@pytest.mark.parametrize(
    "raw,code,hard",
    [("51", "51", False),           # insufficient funds — the ladder exists for it
     ("05", "05", False),           # do not honour — soft by owner decision
     (5, "05", False),
     ("57", "57", True), (12, "12", True), ("54", "54", True),
     (None, None, False),           # no code at all → soft
     ("XYZ", "XYZ", False)],        # unknown → soft
)
def test_decline_codes_are_read_and_classified(raw, code, hard):
    fetched = {"status": "failed", "source": {"response_code": raw}}
    assert rs._decline_code(fetched) == code
    assert (rs._decline_code(fetched) in rs.HARD_DECLINE_CODES) is hard


def test_a_provider_refusal_without_a_code_is_soft(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["exc"] = ps.MoyasarError("declined", status=402)  # type: ignore[attr-defined]
    assert sweep(db)["declined"] == 1
    assert the_sub(db)["renewal_failed_count"] == 1
    assert the_sub(db)["renewal_grace_until"]


def test_no_retry_runs_long_after_the_grace_ended(flag_on, charges, no_smtp):
    """An outage ate the last rung: the user has been on the free plan since
    the grace ended. A late tick within RETRY_GRACE may still try; past it,
    never — a surprise charge is a chargeback."""
    late = FakeSupabase(sub("pro", hours_left=-25, failed_count=2,
                            attempt_at=_iso(_now() - timedelta(hours=13)),
                            grace_until=_iso(_now() - timedelta(hours=1))))
    store_method(late)
    assert sweep(late)["renewed"] == 1           # 1h past the grace: tolerated

    gone = FakeSupabase(sub("pro", hours_left=-27, failed_count=2,
                            attempt_at=_iso(_now() - timedelta(hours=15)),
                            grace_until=_iso(_now() - timedelta(hours=3))))
    store_method(gone)
    assert sweep(gone)["scanned"] == 0           # 3h past: never


def test_a_ladder_with_no_grace_column_still_finishes(flag_on, charges, no_smtp):
    """A row declined by the pre-196 backend has failed_count but no grace:
    its ladder is bounded as if the grace had been written."""
    db = FakeSupabase(sub("pro", hours_left=-20, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(hours=13))))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    assert sweep(db)["declined"] == 1


def test_a_success_inside_the_grace_stacks_onto_the_old_expiry(flag_on, charges, no_smtp):
    """§3 B2. grant_plan stacks only onto a LIVE term, so the +12h retry would
    open a fresh window from now() and slip the billing date by 12h. The job
    puts the term back at period_start + 30 days — in a write that never names
    plan_id (the assignment trigger is BEFORE UPDATE OF plan_id)."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    sweep(db)                                     # attempt 0 declines at expiry
    travel(db, hours=12)
    old_expiry = _parse(the_sub(db)["expires_at"])
    assert old_expiry < _now()                    # in the grace now
    started = the_sub(db)["started_at"]

    charges.script["status"] = "paid"            # type: ignore[attr-defined]
    assert sweep(db)["renewed"] == 1

    row = the_sub(db)
    assert _parse(row["expires_at"]) == old_expiry + timedelta(days=30)
    assert row["started_at"] == started           # one continuous subscription
    assert row["renewal_grace_until"] is None and row["renewal_failed_count"] == 0
    paid = [r for r in renewal_rows(db) if r["status"] == "paid"]
    assert len(paid) == 1 and paid[0]["renewal_attempt"] == 1
    assert _parse(paid[0]["period_start"]) == old_expiry
    restack = [w for w in db.writes
               if w[0] == "user_subscriptions" and w[1] == "update"
               and "expires_at" in w[2]]
    assert restack and all("plan_id" not in w[2] for w in restack)


def test_an_on_time_renewal_writes_no_restack(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    sweep(db)
    assert not [w for w in db.writes
                if w[0] == "user_subscriptions" and w[1] == "update"
                and "expires_at" in w[2]]


def test_the_restack_yields_to_a_row_that_moved(flag_on):
    """Compare-and-set: if anything rewrote the term between the grant and the
    restack (an upgrade, a stacked purchase), that newer state stands."""
    old = _now() - timedelta(hours=12)
    db = FakeSupabase({**sub("pro", hours_left=None), "expires_at": _iso(_now() + timedelta(days=45))})
    subscription = {**the_sub(db), "expires_at": _iso(old)}
    granted = _iso(_now() + timedelta(days=30))  # not what the row holds now

    kept = run(rs._keep_the_billing_date(
        db, subscription=subscription, plan={"duration_days": 30},
        granted_expires_at=granted,
    ))
    assert kept == granted
    assert _parse(the_sub(db)["expires_at"]) > _now() + timedelta(days=44)


def test_the_ladder_stops_and_lets_the_term_lapse(flag_on, charges, no_smtp):
    """No new mechanism: the existing expired→free fallback takes it from here."""
    db = FakeSupabase(sub("pro", hours_left=-1, failed_count=3,
                          attempt_at=_iso(_now() - timedelta(days=5))))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_an_ancient_lapsed_term_is_not_resurrected(flag_on, charges, no_smtp):
    """A silent charge a fortnight after the plan ended is a chargeback."""
    db = FakeSupabase(sub("pro", hours_left=-24 * 20, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(days=19))))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_a_rebuy_mid_ladder_is_not_charged_a_month_early(flag_on, charges, no_smtp):
    """Prod 2026-10-30: a declined renewal left failed_count=1; the user bought
    again at checkout (new term ~30 days out) and the next sweep read that NEW
    term as a due retry — billing the period after it a month early."""
    db = FakeSupabase(sub("pro", hours_left=24 * 30, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(days=2))))
    store_method(db)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_a_decline_emails_the_customer(flag_on, charges, monkeypatch):
    """§8: a declined card must not silently end a subscription the user
    believes is running."""
    notices: list[dict] = []

    async def _notice(_db, *, payment_row, plan_name_ar, expires_at=None, final=False):
        notices.append({"plan": plan_name_ar, "final": final, "expires_at": expires_at})

    monkeypatch.setattr(rs, "send_renewal_failed_notice", _notice)

    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    charges.script["status"] = "failed"          # type: ignore[attr-defined]

    sweep(db)                                     # attempt 0 → email
    grace = the_sub(db)["renewal_grace_until"]
    travel(db, hours=12)
    sweep(db)                                     # attempt 1 → silent
    travel(db, hours=12)
    sweep(db)                                     # attempt 2 → final email

    assert [n["final"] for n in notices] == [False, True]
    assert notices[0]["plan"] == "الاحترافية"
    # The first email's «فعّال حتى» is the GRACE's end — the term's own expiry
    # is minutes away and would read as "already over". The final one has none.
    assert notices[0]["expires_at"] == grace
    assert notices[1]["expires_at"] is None


def test_the_dunning_email_never_raises_with_the_transport_down(flag_on, no_smtp):
    """Receipts are parked on the 465/SSL issue; the call is wired anyway so it
    starts working the day the transport does."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    run(receipt_service.send_renewal_failed_notice(
        db,
        payment_row={"payment_id": str(uuid.uuid4()), "user_id": USER,
                     "amount_sar": "89.90"},
        plan_name_ar="الاحترافية",
        expires_at=_iso(_now() + timedelta(days=1)),
        final=False,
    ))
    assert no_smtp == []          # nothing sent, nothing raised


def test_the_dunning_templates_render_both_shapes():
    for final in (False, True):
        subject, html = receipt_service.render_renewal_failed_notice(
            customer_name=CUSTOMER_NAME, plan_name_ar="الاحترافية",
            amount_sar="89.90", expires_at=_now(), final=final,
        )
        assert "تعذّر تجديد اشتراكك" in subject or "انتهى اشتراكك" in subject
        assert "الاحترافية" in html and "ريحان" in html


def test_the_dunning_copy_matches_the_24h_ladder():
    """§5: the retry is within 24 hours and the plan keeps running meanwhile;
    the final email neither claims several attempts (a hard decline is the
    first) nor a paid period still to come (it ended a day ago)."""
    _, first = receipt_service.render_renewal_failed_notice(
        customer_name=CUSTOMER_NAME, plan_name_ar="الاحترافية", amount_sar="94.90",
        expires_at=_now() + timedelta(hours=24), final=False,
    )
    assert "خلال 24 ساعة" in first and "الأيام القادمة" not in first
    assert "اشتراكك فعّال حتى" in first

    _, final = receipt_service.render_renewal_failed_notice(
        customer_name=CUSTOMER_NAME, plan_name_ar="الاحترافية", amount_sar="94.90",
        expires_at=None, final=True,
    )
    assert "أكثر من مرة" not in final and "سينتهي" not in final
    assert "الباقة المجانية" in final
    assert "اشتراكك فعّال حتى" not in final


def test_the_job_ticks_every_fifteen_minutes():
    """The ladder's clock is the tick: a daily 03:30 cron put the first attempt
    up to a day early and slipped every retry by a day."""
    source = Path(__file__).resolve().parents[1].joinpath("app", "main.py").read_text(
        encoding="utf-8"
    )
    lines = source.splitlines()
    job = next(i for i, l in enumerate(lines) if 'id="subscription_renewals"' in l)
    trigger = lines[job - 1]
    assert 'CronTrigger(minute="*/15")' in trigger
    block = "\n".join(lines[job - 3: job + 12])
    assert "max_instances=1" in block and "coalesce=True" in block


def test_a_skip_is_logged_once_not_every_tick(flag_on, charges, no_smtp, caplog):
    """A card-less term is re-selected on every tick of its window; the line
    that says so is written once."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    with caplog.at_level(logging.INFO, logger=rs.logger.name):
        for _ in range(3):
            assert sweep(db)["skipped_no_method"] == 1
    lines = [r for r in caplog.records
             if r.levelno == logging.INFO and "no chargeable stored card" in r.getMessage()]
    assert len(lines) == 1


# ═══════════════════════════════════════════════════════════════════════════
# The grace on the settings surface (subscription_service, §4/§5)
# ═══════════════════════════════════════════════════════════════════════════


def _in_grace_db():
    return FakeSupabase(sub("pro", hours_left=-1, failed_count=1,
                            attempt_at=_iso(_now() - timedelta(hours=1)),
                            grace_until=_iso(_now() + timedelta(hours=23))))


def test_the_grace_counts_as_a_running_plan(flag_on):
    """No "ended" state while the user still has Pro/Max; cancel stays possible
    — it is how they stop the retries."""
    from backend.app.services import subscription_service as ss

    state = run(ss.get_subscription(_in_grace_db(), USER))
    assert state["cancellable"] is True
    assert _parse(state["renewal_grace_until"]) > _now() + timedelta(hours=22)


@pytest.mark.parametrize(
    "overrides",
    [{"source": "code"},                                            # another grant took over
     {"renewal_grace_until": _iso(_now() - timedelta(hours=2))}],   # earlier than the term
)
def test_a_grace_that_extends_nothing_is_not_reported(flag_on, overrides):
    from backend.app.services import subscription_service as ss

    db = FakeSupabase({**sub("pro", hours_left=-1), "renewal_grace_until":
                       _iso(_now() + timedelta(hours=23)), **overrides})
    state = run(ss.get_subscription(db, USER))
    assert state["renewal_grace_until"] is None
    assert state["cancellable"] is False


def test_cancel_during_the_grace_lapses_now(flag_on, charges, no_smtp):
    """§4: an opt-out mid-ladder stops the retries AND ends the grace in the
    same write. The paid term already ended, so /terms §3 holds."""
    from backend.app.services import subscription_service as ss

    db = _in_grace_db()
    store_method(db)
    state = run(ss.cancel_renewal(db, USER, reason="expensive"))

    row = the_sub(db)
    assert row["renewal_cancelled_at"]
    assert row["renewal_grace_until"] == row["renewal_cancelled_at"]
    assert state["cancellable"] is False         # the section closes
    flag_writes = [w for w in db.writes
                   if w[0] == "user_subscriptions" and w[1] == "update"
                   and "renewal_cancelled_at" in w[2]]
    assert len(flag_writes) == 1 and "renewal_grace_until" in flag_writes[0][2]
    assert "plan_id" not in flag_writes[0][2]

    travel(db, hours=12)
    assert sweep(db)["scanned"] == 0
    assert charges == []


def test_cancel_before_expiry_never_touches_a_grace(flag_on):
    from backend.app.services import subscription_service as ss

    db = FakeSupabase(sub("pro", hours_left=24 * 10))
    run(ss.cancel_renewal(db, USER, reason="other"))
    flag_writes = [w for w in db.writes
                   if w[0] == "user_subscriptions" and w[1] == "update"]
    assert flag_writes and all("renewal_grace_until" not in w[2] for w in flag_writes)


# ═══════════════════════════════════════════════════════════════════════════
# §7's ⚠ — a renewal row must survive the open-checkout sweep
# ═══════════════════════════════════════════════════════════════════════════


def test_a_renewal_row_survives_a_new_checkout(flag_on):
    """The bug the user causes and can never explain: open /pay during your own
    renewal window and _expire_open_checkouts supersedes the renewal row, the
    charge lands on an `expired` row, the period key is spent, and the
    subscription lapses despite a working card."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    renewal = {
        "payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
        "amount_sar": "89.90", "status": "initiated", "provider": "moyasar",
        "initiated_by": "renewal", "renewal_attempt": 0,
        "period_start": db.tables["user_subscriptions"][0]["expires_at"],
        "created_at": _iso(_now()),
    }
    stale_user_row = {
        "payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
        "amount_sar": "89.90", "status": "initiated", "provider": "moyasar",
        "initiated_by": "user", "created_at": _iso(_now()),
    }
    db.tables["payment_transactions"] += [renewal, stale_user_row]

    run(ps.create_checkout(db, USER, "pro"))

    by_id = {r["payment_id"]: r for r in db.tables["payment_transactions"]}
    assert by_id[renewal["payment_id"]]["status"] == "initiated"       # untouched
    assert by_id[stale_user_row["payment_id"]]["status"] == ps.STATUS_EXPIRED


def test_the_supersede_falls_back_when_132_is_unapplied(flag_off):
    """Zero behaviour change on a flag-off deploy that lands ahead of the
    migration: no initiated_by column means no renewal rows exist, so the
    pre-132 unfiltered sweep is exactly right."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    db.missing_columns = {"initiated_by", "renewal_attempt", "period_start",
                          "payment_method_id"}
    stale = {
        "payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
        "amount_sar": "89.90", "status": "initiated", "provider": "moyasar",
        "created_at": _iso(_now()),
    }
    db.tables["payment_transactions"].append(stale)

    result = run(ps.create_checkout(db, USER, "pro"))

    assert result["payment_id"]
    by_id = {r["payment_id"]: r for r in db.tables["payment_transactions"]}
    assert by_id[stale["payment_id"]]["status"] == ps.STATUS_EXPIRED


# ═══════════════════════════════════════════════════════════════════════════
# Sweep hygiene
# ═══════════════════════════════════════════════════════════════════════════


def test_one_bad_subscription_never_stops_the_sweep(flag_on, charges, no_smtp, monkeypatch):
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    store_method(db)
    db.tables["user_subscriptions"].append(
        sub("pro", hours_left=DUE_HOURS, user_id=OTHER_USER)
    )
    fund(db, user_id=OTHER_USER)
    store_method(db, user_id=OTHER_USER, token="token_other")

    calls = {"n": 0}
    original = rs._renew_one

    async def _flaky(supabase, subscription):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("postgrest exploded")
        return await original(supabase, subscription)

    monkeypatch.setattr(rs, "_renew_one", _flaky)

    stats = sweep(db)
    assert stats["scanned"] == 2
    assert stats["error"] == 1 and stats["renewed"] == 1


def test_a_broken_selection_query_returns_cleanly(flag_on, charges, no_smtp):
    """42703 when the backend runs ahead of 132: log and return, never crash the
    scheduler tick."""
    db = FakeSupabase(sub("pro", hours_left=DUE_HOURS))
    db.missing_columns = {"renewal_failed_count"}
    assert sweep(db) == {"scanned": 0, "error": 1}
    assert charges == []


# ═══════════════════════════════════════════════════════════════════════════
# 182 — the seat is tested at the START of the period being charged
# (profession_intro_offer.md §2.1)
#
# The job charged up to 24h BEFORE expiry (up to 15 min since 196, and a retry
# runs AFTER it). Testing the seat at now() billed the period that BEGINS on day
# 90 at the promo price: four promo charges for every seat holder instead of the
# three §1.3 promises.
# ═══════════════════════════════════════════════════════════════════════════


def _seat_db(promo_ends_at):
    db = FakeSupabase(sub("pro"))                  # expires in 6 min — due now
    store_method(db)
    db.campaign_enabled = True
    db.early_adopter_seats.append({
        "seat_id": "s", "user_id": USER, "payment_id": "p",
        "promo_ends_at": _iso(promo_ends_at),
        "released_at": None, "release_reason": None, "over_capacity": False,
    })
    return db


def test_the_renewal_prices_the_seat_at_the_period_start(flag_on, charges, no_smtp):
    """The wire call carries `p_at` = the term boundary being renewed — the
    same value the job keys the period on."""
    db = _seat_db(_now() + timedelta(days=40))
    expires_at = db.tables["user_subscriptions"][0]["expires_at"]

    sweep(db)

    asked = [p for n, p in db.rpc_params if n == "effective_plan_price"]
    assert len(asked) == 1
    assert asked[0]["p_context"] == "current"
    assert ps._parse_ts(asked[0]["p_at"]) == ps._parse_ts(expires_at)


@pytest.mark.parametrize(
    "promo_ends_after_expiry, expected_halalas",
    [
        (timedelta(days=60), 4990),     # renewal 1: the period starting on day 30
        (timedelta(days=30), 4990),     # renewal 2: the period starting on day 60
        # renewal 3: the period starting on day 90. The seat window is anchored at
        # the payment's paid_at, and grant_plan runs AFTER paid_at is stamped, so
        # the day-90 boundary sits a moment past promo_ends_at — full price.
        (timedelta(seconds=-1), 9490),
    ],
)
def test_a_seat_holder_gets_exactly_three_promo_charges(
    flag_on, charges, no_smtp, promo_ends_after_expiry, expected_halalas
):
    """Day 0 at the offer/promo price, day 30 and day 60 at 49.90, day 90 at
    list. Before 182 the day-90 renewal (charged ~day 89, inside the window by
    now()) was a fourth promo charge."""
    expires = ps._parse_ts(sub("pro")["expires_at"])
    db = _seat_db(expires + promo_ends_after_expiry)
    # Pin the term boundary to the value the seat was computed against.
    db.tables["user_subscriptions"][0]["expires_at"] = _iso(expires)

    sweep(db)

    assert [c["amount"] for c in charges] == [expected_halalas]


def test_the_seat_is_still_live_at_charge_time_but_the_period_is_not(flag_on, charges, no_smtp):
    """The exact pre-182 bug, stated directly: the seat is LIVE right now (ends
    in 3 min) but the period being bought starts in 6 min, after it. List price."""
    db = _seat_db(_now() + timedelta(minutes=3))

    sweep(db)

    assert [c["amount"] for c in charges] == [9490]


# ═══════════════════════════════════════════════════════════════════════════
# v3-intro — the disclosure carries the price schedule on an offer row
# (profession_intro_offer.md §3.3)
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture
def intro_quote(monkeypatch):
    """An eligible lawyer, without modelling 183 in this suite's fake."""
    from decimal import Decimal

    monkeypatch.setattr(ps, "_intro_offer_quote",
                        lambda _sb, _uid: ("legal", Decimal("1.99")))


def test_an_offer_checkout_discloses_the_schedule(flag_on, intro_quote):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    session = run(ps.create_checkout(db, USER, "pro"))

    text = session["recurring_disclosure_ar"]
    assert session["amount_sar"] == "1.99"
    assert text.startswith(pm.RECURRING_DISCLOSURE_AR)
    for amount in ("1.99", "49.90", "94.90"):
        assert amount in text, amount
    assert "الشهرين الثاني والثالث" in text


def test_an_ordinary_checkout_keeps_the_v2_text_byte_for_byte(flag_on):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    session = run(ps.create_checkout(db, USER, "pro"))
    assert session["recurring_disclosure_ar"] == pm.RECURRING_DISCLOSURE_AR
    assert session["intro_offer"] is None


def test_offer_consent_hashes_the_schedule_it_showed(flag_on, intro_quote):
    """The consent route rebuilds the text from the ROW's frozen terms, so the
    hash is of the exact characters the page rendered — and is versioned
    v3-intro so an audit row says which wording it was."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    session = run(ps.create_checkout(db, USER, "pro"))
    result = run(ps.record_recurring_consent(db, USER, session["payment_id"], accepted=True))

    assert result["recurring_disclosure_ar"] == session["recurring_disclosure_ar"]
    assert result["disclosure_version"] == pm.INTRO_DISCLOSURE_VERSION == "v3-intro"
    meta = next(r["metadata"] for r in db.tables["audit_logs"]
                if (r.get("metadata") or {}).get("event") == pm.CONSENT_EVENT)
    assert meta["consent_text_hash"] == pm.consent_text_hash(session["recurring_disclosure_ar"])
    assert meta["disclosure_version"] == "v3-intro"


def test_offer_capture_without_a_consent_row_hashes_the_same_schedule(flag_on, intro_quote):
    """The completed purchase IS the consent (v2 model). For an offer row the
    fallback hash must be of the v3-intro text the page showed, not of the bare
    v2 constant."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    session = run(ps.create_checkout(db, USER, "pro"))
    row = next(r for r in db.tables["payment_transactions"]
               if r["payment_id"] == session["payment_id"])
    row = {**row, "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _paid_payload(row["payment_id"])))
    stored = db.tables["payment_methods"][0]
    assert stored["consent_text_hash"] == pm.consent_text_hash(
        session["recurring_disclosure_ar"]
    )
    assert stored["consent_text_hash"] != pm.consent_text_hash(pm.RECURRING_DISCLOSURE_AR)


def test_unusable_offer_terms_fall_back_to_v2(flag_on):
    """A bug, not a state: an offer row whose terms cannot be read still gets a
    valid disclosure rather than a crash on the money path."""
    row = {"payment_id": "x", "intro_offer_group": "legal", "intro_offer_terms": None}
    assert pm.disclosure_text(row) == pm.RECURRING_DISCLOSURE_AR
    assert pm.disclosure_version(row) == pm.DISCLOSURE_VERSION



# ═══════════════════════════════════════════════════════════════════════════
# v4-tiers — every seat-batch purchase discloses its schedule
# (pricing_campaigns_v2.md §3 "Consent disclosure"; migration 192)
#
# Built from the batch's MONTHS, frozen into the row's intro_offer_terms at
# checkout (offer_sar / offer_months / list_sar) plus the row's own amount_sar.
# Recognised from the row alone, so a flag flip between checkout and capture
# can never change which text a purchase is hashed against. v3-intro rows keep
# their v3 text and hash.
# ═══════════════════════════════════════════════════════════════════════════

V4_TWO_MONTHS = ("يُخصم 19.90 ر.س اليوم، ثم 19.90 ر.س للشهر الثاني، "
                 "ثم 94.90 ر.س كل 30 يوماً.")


def _tiers_row(price, months, list_price, *, amount=None):
    return {
        "payment_id": "x", "amount_sar": amount if amount is not None else price,
        "intro_offer_terms": {
            "first_month_sar": price, "then_sar": price, "then_months": months - 1,
            "list_sar": list_price, "offer_sar": price, "offer_months": months,
        },
    }


@pytest.mark.parametrize(
    "price, months, list_price, schedule",
    [
        ("19.90", 1, "94.90", "يُخصم 19.90 ر.س اليوم، ثم 94.90 ر.س كل 30 يوماً."),
        ("19.90", 2, "94.90", V4_TWO_MONTHS),
        ("189.90", 3, "289.90", "يُخصم 189.90 ر.س اليوم، ثم 189.90 ر.س لكلٍّ من "
                                "الأشهر 2 التالية، ثم 289.90 ر.س كل 30 يوماً."),
        ("149.90", 4, "289.90", "يُخصم 149.90 ر.س اليوم، ثم 149.90 ر.س لكلٍّ من "
                                "الأشهر 3 التالية، ثم 289.90 ر.س كل 30 يوماً."),
    ],
    ids=["one_month", "two_months", "three_months", "four_months"],
)
def test_v4_the_schedule_is_built_from_the_months(price, months, list_price, schedule):
    row = _tiers_row(price, months, list_price)
    assert pm.disclosure_text(row) == f"{pm.RECURRING_DISCLOSURE_AR} {schedule}"
    assert pm.disclosure_version(row) == pm.TIERS_DISCLOSURE_VERSION == "v4-tiers"


def test_v4_today_is_what_is_debited_today():
    """An upgrade's credit has already come off: the first figure is the row's
    charge, the later months are the batch price."""
    row = _tiers_row("149.90", 4, "289.90", amount="132.65")
    assert pm.disclosure_text(row).endswith(
        "يُخصم 132.65 ر.س اليوم، ثم 149.90 ر.س لكلٍّ من الأشهر 3 التالية، "
        "ثم 289.90 ر.س كل 30 يوماً."
    )


@pytest.mark.parametrize("months", [0, -1, 2.5, "two", True, None])
def test_v4_unusable_terms_fall_back_to_v2_never_to_v3(months):
    """A v4 row's legacy keys would build a v3 sentence promising «الشهرين
    الثاني والثالث» for a batch of a different length — so it is v4 or v2."""
    row = _tiers_row("19.90", 2, "94.90")
    row["intro_offer_terms"]["offer_months"] = months
    assert pm.disclosure_text(row) == pm.RECURRING_DISCLOSURE_AR
    assert pm.disclosure_version(row) == pm.DISCLOSURE_VERSION


def test_v4_a_v3_row_keeps_its_v3_text():
    """Payments already checked out keep their v3 hash (§3)."""
    row = {"payment_id": "x", "amount_sar": "1.99", "intro_offer_group": "legal",
           "intro_offer_terms": {"first_month_sar": "1.99", "then_sar": "49.90",
                                 "then_months": 2, "list_sar": "94.90"}}
    assert pm.disclosure_version(row) == pm.INTRO_DISCLOSURE_VERSION
    assert "الشهرين الثاني والثالث" in pm.disclosure_text(row)


def _ladder_db(profession="legal"):
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    db.campaign_enabled = True
    db.intro_offer_enabled = True
    db.ladder_v2 = True
    db.tables["users"][0]["profession_first_group"] = profession
    return db


def test_v4_a_tier1_checkout_discloses_its_two_months(flag_on):
    db = _ladder_db("legal")
    session = run(ps.create_checkout(db, USER, "pro"))
    assert session["amount_sar"] == "19.90"
    assert session["recurring_disclosure_ar"] == f"{pm.RECURRING_DISCLOSURE_AR} {V4_TWO_MONTHS}"


def test_v4_a_max_batch_checkout_discloses_its_months_too(flag_on):
    """Applied to every batch purchase, not only the profession offer."""
    db = _ladder_db("individual")
    session = run(ps.create_checkout(db, USER, "max"))
    assert session["recurring_disclosure_ar"].endswith(
        "يُخصم 149.90 ر.س اليوم، ثم 149.90 ر.س لكلٍّ من الأشهر 3 التالية، "
        "ثم 219.90 ر.س كل 30 يوماً."
    )


def test_v4_consent_hashes_the_schedule_it_showed(flag_on):
    db = _ladder_db("legal")
    session = run(ps.create_checkout(db, USER, "pro"))
    result = run(ps.record_recurring_consent(db, USER, session["payment_id"], accepted=True))

    assert result["recurring_disclosure_ar"] == session["recurring_disclosure_ar"]
    assert result["disclosure_version"] == "v4-tiers"
    meta = next(r["metadata"] for r in db.tables["audit_logs"]
                if (r.get("metadata") or {}).get("event") == pm.CONSENT_EVENT)
    assert meta["consent_text_hash"] == pm.consent_text_hash(session["recurring_disclosure_ar"])
    assert meta["disclosure_version"] == "v4-tiers"


def test_v4_capture_without_a_consent_row_hashes_the_same_schedule(flag_on):
    """The completed purchase is the consent: the fallback hash is of the v4
    text the page showed — and it does not care that the flag went down
    between checkout and capture."""
    db = _ladder_db("legal")
    session = run(ps.create_checkout(db, USER, "pro"))
    db.ladder_v2 = False
    row = next(r for r in db.tables["payment_transactions"]
               if r["payment_id"] == session["payment_id"])
    row = {**row, "paid_at": _iso(_now())}

    assert run(pm.capture_payment_method(db, row, _paid_payload(row["payment_id"])))
    stored = db.tables["payment_methods"][0]
    assert stored["consent_text_hash"] == pm.consent_text_hash(session["recurring_disclosure_ar"])


def test_v4_flag_off_checkout_still_discloses_v2(flag_on):
    """Byte-identical with the ladder down."""
    db = FakeSupabase(sub("free", source="signup", hours_left=None))
    db.tables["users"][0]["profession_first_group"] = "legal"
    session = run(ps.create_checkout(db, USER, "pro"))
    assert session["recurring_disclosure_ar"] == pm.RECURRING_DISCLOSURE_AR
    assert session["promo"] is None


@pytest.mark.parametrize(
    "window_after_expiry, expected_halalas",
    [
        # renewal 1: the period starting on day 30, inside a 2-month window
        (timedelta(days=30), 1990),
        # renewal 2: the period starting on day 60 — the window (paid_at + 60d)
        # ended a moment before it, exactly like 182's day-90 boundary
        (timedelta(seconds=-1), 9490),
    ],
)
def test_v4_a_two_month_batch_gets_exactly_two_promo_charges(
    flag_on, charges, no_smtp, window_after_expiry, expected_halalas
):
    """Months per batch (§1.4-3): promo_ends_at = paid_at + 30 × months, and
    the job's p_at = expires_at does the rest — renewal_service unchanged."""
    expires = ps._parse_ts(sub("pro")["expires_at"])
    db = FakeSupabase(sub("pro"))
    db.tables["user_subscriptions"][0]["expires_at"] = _iso(expires)
    store_method(db)
    db.ladder_v2 = True
    db.early_adopter_seats.append({
        "seat_id": "s", "user_id": USER, "payment_id": "p",
        "promo_ends_at": _iso(expires + window_after_expiry),
        "released_at": None, "release_reason": None, "over_capacity": False,
        "batch_id": "pro_t1_a", "plan_id": "pro", "price_tier": 1, "price_sar": "19.90",
    })

    sweep(db)

    assert [c["amount"] for c in charges] == [expected_halalas]
    asked = [p for n, p in db.rpc_params if n == "effective_plan_price"]
    assert asked[0]["p_context"] == "current"
    assert ps._parse_ts(asked[0]["p_at"]) == expires


# ═══════════════════════════════════════════════════════════════════════════
# تغيير الباقة — THE SCHEDULED DOWNGRADE (migration 226,
# `.claude/plans/pro_plus_tier_and_downgrade.md` §4 + §8)
#
# A paying user picks a LOWER renewable plan; the current term runs out
# untouched; the renewal charges the target's FRESH-PURCHASE price (D7), grants
# it, seats a batch offer, releases the left plan's seat 'downgraded', and
# clears the column. This suite's catalog says recurring_30d, so the renewable
# rule is live here (the payments suite's predates 132).
# ═══════════════════════════════════════════════════════════════════════════


def _running(plan_id="max", *, days=10, card=True, **kw):
    """A paid term with `days` left (not due) — and, unless `card=False`, the
    chargeable stored card a scheduled change needs."""
    db = FakeSupabase(sub(plan_id, hours_left=24 * days, **kw))
    if card:
        store_method(db)
    return db


def _schedule(db, plan_id, expected=None, months=None):
    """POST /subscription/downgrade as the dialog sends it: the plan and the
    price + months it SHOWED (the list price and null unless told otherwise)."""
    return ss.schedule_downgrade(
        db, USER, plan_id, expected or _LIST.get(plan_id, "1.00"), months
    )


_LIST = {"pro": "94.90", "pro_plus": "149.90", "max": "219.90"}
_PENDING = ("renewal_plan_id", "renewal_plan_set_at", "renewal_plan_price_sar",
            "renewal_plan_batch_id", "renewal_plan_promo_months",
            # 239 — the scheduled TERM change is set and cleared with the rest
            # (Python owns it, like renewal_plan_id).
            "renewal_billing_term")


def _with_pending(db, plan_id, *, set_days_ago=1, price=None, batch_id=None, months=None):
    """A change scheduled `set_days_ago` days ago (sub() started the term 30
    days ago, so the default is a CURRENT change, not a stale one), with the
    PROMISE stored as schedule_downgrade stores it — the target's list price
    unless told otherwise."""
    row = the_sub(db)
    row["renewal_plan_id"] = plan_id
    row["renewal_plan_set_at"] = _iso(_now() - timedelta(days=set_days_ago))
    row["renewal_plan_price_sar"] = price or _LIST[plan_id]
    row["renewal_plan_batch_id"] = batch_id
    row["renewal_plan_promo_months"] = months
    return row


def _pending_cleared(db) -> bool:
    return all(the_sub(db).get(col) is None for col in _PENDING)


def _ladder_on(db, profession="individual"):
    db.campaign_enabled = True
    db.intro_offer_enabled = True
    db.ladder_v2 = True
    db.tables["users"][0]["profession_first_group"] = profession
    return db


def _held_seat(db, batch_id, *, claimed_days_ago=30, days_left=30):
    b = db._batch(batch_id)
    seat = {
        "seat_id": str(uuid.uuid4()), "user_id": USER, "payment_id": str(uuid.uuid4()),
        "claimed_at": _iso(_now() - timedelta(days=claimed_days_ago)),
        "promo_ends_at": _iso(_now() + timedelta(days=days_left)),
        "released_at": None, "release_reason": None, "over_capacity": False,
        "batch_id": batch_id, "plan_id": b["plan_id"],
        "price_tier": b["price_tier"], "price_sar": b["price_sar"],
    }
    db.early_adopter_seats.append(seat)
    return seat


def _set_price(db, plan_id, price):
    next(p for p in db.tables["plans"] if p["plan_id"] == plan_id)["price_sar"] = price


def _sub_writes(db):
    return [w[2] for w in db.writes if w[0] == "user_subscriptions" and w[1] == "update"]


def _audit(db, event):
    return [r["metadata"] for r in db.tables["audit_logs"]
            if (r.get("metadata") or {}).get("event") == event]


PRO_PLUS_OPTION = {"plan_id": "pro_plus", "name_ar": "الاحترافية بلس", "price_sar": "149.90",
                   "promo_price_sar": None, "promo_months": None}
PRO_OPTION = {"plan_id": "pro", "name_ar": "الاحترافية", "price_sar": "94.90",
              "promo_price_sar": None, "promo_months": None}


# ── GET /subscription: what may be scheduled, and what is ────────────────────


def test_a_max_subscriber_is_offered_pro_plus_then_pro(flag_on):
    state = run(ss.get_subscription(_running("max"), USER))
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]
    assert (state["pending_plan_id"], state["pending_plan_name_ar"],
            state["pending_price_sar"], state["pending_promo_months"]) == (None,) * 4


@pytest.mark.parametrize("plan_id, expected", [("pro_plus", [PRO_OPTION]), ("pro", []),
                                               ("basic", [])])
def test_only_lower_renewable_plans_are_offered(flag_on, plan_id, expected):
    """D8: basic / free are never targets — and basic is never a source."""
    state = run(ss.get_subscription(_running(plan_id), USER))
    assert state["downgrade_options"] == expected


@pytest.mark.parametrize(
    "overrides",
    [{"source": "code"}, {"source": "manual"},
     {"renewal_cancelled_at": _iso(_now() - timedelta(days=1))},
     {"expires_at": _iso(_now() - timedelta(days=1))}],
    ids=["code", "manual", "cancelled", "expired"],
)
def test_no_options_without_a_changeable_paid_term(flag_on, overrides):
    db = FakeSupabase({**sub("max", hours_left=240), **overrides})
    state = run(ss.get_subscription(db, USER))
    assert state["downgrade_options"] == [] and state["pending_plan_id"] is None


def test_a_dark_pro_plus_is_never_offered(flag_on):
    """225 ships price_sar NULL: not purchasable, so not a target."""
    db = _running("max")
    _set_price(db, "pro_plus", None)
    assert run(ss.get_subscription(db, USER))["downgrade_options"] == [PRO_OPTION]


def test_options_quote_the_offer_a_fresh_buyer_would_get(flag_on):
    """D7: each option is quoted as if the user had no plan — Pro Plus's 99.90 × 2
    and Pro's Tier 2 59.90 × 2 for an individual who never used either."""
    db = _ladder_on(_running("max"))
    db._batch("pro_plus_t1_a")["enabled"] = True
    state = run(ss.get_subscription(db, USER))
    assert state["downgrade_options"] == [
        {**PRO_PLUS_OPTION, "promo_price_sar": "99.90", "promo_months": 2},
        {**PRO_OPTION, "promo_price_sar": "59.90", "promo_months": 2},
    ]
    asked = [p for n, p in db.rpc_params if n == "promo_checkout_price"]
    assert asked and all(p.get("p_as_new") is True for p in asked)


def test_an_unreadable_quote_shows_the_list_price(flag_on, monkeypatch):
    db = _running("max")

    def _boom(*_a, **_k):
        raise ps.PricingUnavailable("rpc down")

    monkeypatch.setattr(ps, "fresh_purchase_quote", _boom)
    assert run(ss.get_subscription(db, USER))["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]


# ── schedule / undo ─────────────────────────────────────────────────────────


def test_scheduling_a_downgrade(flag_on):
    db = _running("max")
    before = dict(the_sub(db))
    state = run(_schedule(db, "pro_plus"))

    row = the_sub(db)
    assert row["renewal_plan_id"] == "pro_plus" and row["renewal_plan_set_at"]
    # The current term is untouched (D6), and the write named neither column
    # the assignment trigger or grant_plan own.
    assert (row["plan_id"], row["expires_at"]) == (before["plan_id"], before["expires_at"])
    writes = _sub_writes(db)
    assert len(writes) == 1
    assert set(writes[0]) == {*_PENDING, "updated_at"}
    # THE PROMISE, stored with the change: the list price here (no offer).
    assert row["renewal_plan_price_sar"] == "149.90"
    assert row["renewal_plan_batch_id"] is None and row["renewal_plan_promo_months"] is None

    assert state["plan_id"] == "max"
    assert state["pending_plan_id"] == "pro_plus"
    assert state["pending_plan_name_ar"] == "الاحترافية بلس"
    assert state["pending_price_sar"] == "149.90" and state["pending_promo_months"] is None
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]
    audit = _audit(db, "downgrade_scheduled")[0]
    assert audit["renewal_plan_id"] == "pro_plus" and audit["promised_price_sar"] == "149.90"


def test_the_pending_price_is_the_offer_when_one_applies(flag_on):
    db = _ladder_on(_running("max"))
    db._batch("pro_plus_t1_a")["enabled"] = True
    state = run(_schedule(db, "pro_plus", "99.90", 2))
    assert (state["pending_price_sar"], state["pending_promo_months"]) == ("99.90", 2)
    row = the_sub(db)
    assert (row["renewal_plan_price_sar"], row["renewal_plan_batch_id"],
            row["renewal_plan_promo_months"]) == ("99.90", "pro_plus_t1_a", 2)


def test_scheduling_refuses_when_the_promise_cannot_be_priced(flag_on, monkeypatch):
    """No promise that cannot be stated: 503, nothing written."""
    db = _running("max")

    def _boom(*_a, **_k):
        raise ps.PricingUnavailable("rpc down")

    monkeypatch.setattr(ps, "fresh_purchase_quote", _boom)
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro_plus"))
    assert exc.value.status_code == 503
    assert _sub_writes(db) == []


def test_get_returns_the_stored_promise_not_a_fresh_quote(flag_on):
    """pending_* come from the row, never re-quoted on read — even when today's
    quote differs and even when the target has since lost its list price."""
    db = _ladder_on(_running("max"))
    db._batch("pro_plus_t1_a")["enabled"] = True          # today: 99.90 × 2
    _with_pending(db, "pro_plus", price="123.45", batch_id="pro_plus_t1_a", months=3)
    state = run(ss.get_subscription(db, USER))
    assert (state["pending_plan_id"], state["pending_price_sar"],
            state["pending_promo_months"]) == ("pro_plus", "123.45", 3)

    _set_price(db, "pro_plus", None)                      # rolled back to dark
    state = run(ss.get_subscription(db, USER))
    assert (state["pending_plan_name_ar"], state["pending_price_sar"],
            state["pending_promo_months"]) == ("الاحترافية بلس", "123.45", 3)
    assert [o["plan_id"] for o in state["downgrade_options"]] == ["pro"]


def test_scheduling_the_same_plan_twice_is_a_noop(flag_on):
    db = _running("max")
    run(_schedule(db, "pro"))
    first = the_sub(db)["renewal_plan_set_at"]
    state = run(_schedule(db, "pro"))
    assert the_sub(db)["renewal_plan_set_at"] == first
    assert len(_sub_writes(db)) == 1 and state["pending_plan_id"] == "pro"


def test_scheduling_another_lower_plan_replaces_the_first(flag_on):
    db = _running("max")
    run(_schedule(db, "pro_plus"))
    state = run(_schedule(db, "pro"))
    assert the_sub(db)["renewal_plan_id"] == "pro" and state["pending_plan_id"] == "pro"


@pytest.mark.parametrize(
    "current, target",
    [("max", "max"), ("max", "basic"), ("max", "free"), ("max", "dev"), ("max", "platinum"),
     ("max", ""), ("pro_plus", "pro_plus"), ("pro_plus", "max"), ("pro", "pro_plus"),
     ("pro", "basic"), ("basic", "pro")],
)
def test_an_invalid_target_is_refused_in_arabic(flag_on, current, target):
    db = _running(current)
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, target))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_INVALID
    assert exc.value.detail == ss.DOWNGRADE_INVALID_AR
    assert _sub_writes(db) == []


def test_a_dark_pro_plus_cannot_be_scheduled(flag_on):
    db = _running("max")
    _set_price(db, "pro_plus", None)
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro_plus"))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_INVALID


@pytest.mark.parametrize(
    "overrides",
    [{"source": "code"}, {"source": "manual"}, {"plan_id": None},
     {"expires_at": _iso(_now() - timedelta(days=1))}],
    ids=["code", "manual", "locked", "expired"],
)
def test_no_running_paid_term_is_refused(flag_on, overrides):
    db = FakeSupabase({**sub("max", hours_left=240), **overrides})
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro"))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.SUBSCRIPTION_NOT_CANCELLABLE
    assert exc.value.detail == ss.NO_PAID_SUBSCRIPTION_TO_CHANGE_AR


def test_no_subscription_row_at_all_is_refused(flag_on):
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(FakeSupabase(), "pro"))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_NOT_CANCELLABLE


def test_a_cancelled_renewal_must_be_undone_first(flag_on):
    db = FakeSupabase(sub("max", hours_left=240, cancelled_at=_iso(_now() - timedelta(days=1))))
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro"))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.SUBSCRIPTION_ALREADY_CANCELLED
    assert exc.value.detail == ss.CHANGE_AFTER_CANCEL_AR


def test_every_new_message_is_arabic():
    arabic = re.compile(r"[؀-ۿ]")
    for text in (ss.DOWNGRADE_INVALID_AR, ss.NO_PAID_SUBSCRIPTION_TO_CHANGE_AR,
                 ss.CHANGE_AFTER_CANCEL_AR, ps.DOWNGRADE_BLOCKED_AR):
        assert arabic.search(text) and not re.search(r"[A-Za-z]", text)
    assert ErrorCode.SUBSCRIPTION_DOWNGRADE_INVALID.value == "SUBSCRIPTION_DOWNGRADE_INVALID"


def test_a_downgrade_can_be_scheduled_inside_the_grace(flag_on):
    """The grace counts as a running term (196): a declined Max card can be
    retried at the lower price."""
    db = FakeSupabase(sub("max", hours_left=-1, failed_count=1,
                          attempt_at=_iso(_now() - timedelta(hours=1)),
                          grace_until=_iso(_now() + timedelta(hours=23))))
    store_method(db)
    assert run(_schedule(db, "pro_plus"))["pending_plan_id"] == "pro_plus"


def test_undoing_a_downgrade(flag_on):
    db = _running("max")
    run(_schedule(db, "pro_plus"))
    state = run(ss.cancel_scheduled_downgrade(db, USER))
    assert _pending_cleared(db)                        # all five, promise included
    assert set(_sub_writes(db)[-1]) == {*_PENDING, "updated_at"}
    assert state["pending_plan_id"] is None and state["pending_price_sar"] is None
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]
    assert _audit(db, "downgrade_cancelled")[0]["renewal_plan_id"] == "pro_plus"


def test_undoing_with_nothing_pending_is_a_noop(flag_on):
    db = _running("max")
    state = run(ss.cancel_scheduled_downgrade(db, USER))
    assert _sub_writes(db) == [] and state["pending_plan_id"] is None
    assert run(ss.cancel_scheduled_downgrade(FakeSupabase(), USER))["plan_id"] is None


def test_a_stale_pending_change_is_not_shown(flag_on):
    """Set before the current plan started → scheduled from a plan they left."""
    db = _running("max")
    _with_pending(db, "pro", set_days_ago=40)
    assert run(ss.get_subscription(db, USER))["pending_plan_id"] is None


# ── interactions: cancel wins, undo does not restore, purchases clear ───────


def test_cancel_drops_the_pending_change_and_undo_does_not_bring_it_back(flag_on):
    db = _running("max")
    run(_schedule(db, "pro_plus"))

    state = run(ss.cancel_renewal(db, USER, reason="expensive"))
    assert _pending_cleared(db)
    flag = [w for w in _sub_writes(db) if "renewal_cancelled_at" in w][0]
    assert all(col in flag and flag[col] is None for col in _PENDING)   # the SAME write
    assert "plan_id" not in flag
    assert state["pending_plan_id"] is None and state["downgrade_options"] == []
    assert _audit(db, "renewal_cancelled")[0]["scheduled_downgrade_cleared"] == "pro_plus"

    state = run(ss.reactivate_renewal(db, USER))
    assert _pending_cleared(db)
    assert state["pending_plan_id"] is None
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]


def test_reactivate_clears_a_stray_pending_change(flag_on):
    """Cancel already dropped it; a hand-made row that still carries one is
    cleared by the undo too — all five columns."""
    db = FakeSupabase(sub("max", hours_left=240, cancelled_at=_iso(_now() - timedelta(days=1))))
    _with_pending(db, "pro_plus")
    state = run(ss.reactivate_renewal(db, USER))
    assert _pending_cleared(db) and state["pending_plan_id"] is None


def test_a_cancel_with_nothing_pending_writes_no_226_column(flag_on):
    db = _running("max")
    run(ss.cancel_renewal(db, USER, reason="other"))
    flag = [w for w in _sub_writes(db) if "renewal_cancelled_at" in w][0]
    assert "renewal_plan_id" not in flag


def _buy(db, plan_id):
    """Checkout + settle through the ONE fulfilment path."""
    quote = run(ps.create_checkout(db, USER, plan_id))
    row = next(r for r in db.tables["payment_transactions"]
               if r["payment_id"] == quote["payment_id"])
    fetched = {"id": str(uuid.uuid4()), "status": "paid", "amount": quote["amount_halalas"],
               "currency": "SAR", "live": False,
               "metadata": {"payment_id": quote["payment_id"]}}
    return run(ps._mark_paid_and_grant(db, row, fetched))


def test_an_upgrade_clears_the_pending_change(flag_off):
    db = _running("pro_plus")
    _with_pending(db, "pro")
    assert _buy(db, "max")["granted"] is True
    assert the_sub(db)["plan_id"] == "max"
    assert _pending_cleared(db)
    assert "release_early_adopter_seat" not in db.calls     # not a downgrade


def test_a_same_plan_repurchase_clears_it_too(flag_off):
    db = _running("max")
    _with_pending(db, "pro_plus")
    assert _buy(db, "max")["granted"] is True
    assert _pending_cleared(db)


def test_a_purchase_with_nothing_pending_writes_nothing_new(flag_off):
    db = _running("pro")
    _buy(db, "max")
    assert not [w for w in _sub_writes(db) if "renewal_plan_id" in w]


def test_an_ordinary_renewal_keeps_a_change_scheduled_mid_flight(
    flag_on, charges, no_smtp, monkeypatch
):
    """A change scheduled while a same-plan renewal is in flight is for the
    NEXT renewal — the renewal's fulfilment must not wipe it."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    original = ps.charge_saved_card

    async def _charge_then_schedule(**kwargs):
        result = await original(**kwargs)
        _with_pending(db, "pro_plus", set_days_ago=0)
        return result

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_schedule)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 21990
    assert the_sub(db)["plan_id"] == "max"
    assert the_sub(db)["renewal_plan_id"] == "pro_plus"


# ── the renewal itself ───────────────────────────────────────────────────────


def test_a_scheduled_downgrade_renews_into_the_target_at_its_price(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    old_expiry = _parse(the_sub(db)["expires_at"])

    assert sweep(db) == {"scanned": 1, "renewed": 1}   # never "held"
    assert charges[0]["amount"] == 14990
    assert "الاحترافية بلس" in charges[0]["description"]

    row = renewal_rows(db)[0]
    assert row["plan_id"] == "pro_plus" and row["amount_sar"] == "149.90"
    assert row["status"] == "paid" and row["fulfilled_at"]
    assert "promo_batch_id" not in row and "intro_offer_group" not in row

    s = the_sub(db)
    assert s["plan_id"] == "pro_plus"
    assert _pending_cleared(db)
    # grant_plan opened the new plan from now(); the period bought starts at
    # the OLD expiry, so the billing date is kept.
    assert _parse(s["expires_at"]) == old_expiry + timedelta(days=30)
    audit = _audit(db, "renewal_charged")[0]
    # Promised 149.90 (list) and quoted 149.90 today: a TIE keeps the promise.
    assert audit["downgraded_from"] == "max" and audit["pricing"] == "promise"


def test_the_selection_renews_pro_plus_terms(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("pro_plus"))
    store_method(db)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 14990
    assert the_sub(db)["plan_id"] == "pro_plus"


def test_a_downgrade_to_an_offer_stamps_the_batch_and_seats_it(flag_on, charges, no_smtp):
    """The quote came from a batch: the row carries it and the quoted terms, the
    shared fulfilment claims the Pro Plus seat (a renewal that IS a decision),
    and the Max seat being left is released 'downgraded' (D12: used)."""
    db = _ladder_on(FakeSupabase(sub("max")))
    db._batch("pro_plus_t1_a")["enabled"] = True
    store_method(db)
    max_seat = _held_seat(db, "max_t2_c")
    _with_pending(db, "pro_plus")

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990
    row = renewal_rows(db)[0]
    assert row["promo_batch_id"] == "pro_plus_t1_a"
    assert row["intro_offer_terms"]["offer_sar"] == "99.90"
    assert row["intro_offer_terms"]["offer_months"] == 2
    # 226 (S1): the CLAIM supersedes the Max seat — 'downgraded', carrying this
    # payment's id, so refunding the downgrade gives the Max seat back (V5).
    assert max_seat["release_reason"] == "downgraded"
    assert max_seat["released_by_payment_id"] == row["payment_id"]
    live = [s for s in db.early_adopter_seats if not s.get("released_at")]
    assert len(live) == 1 and live[0]["batch_id"] == "pro_plus_t1_a"
    assert live[0]["payment_id"] == row["payment_id"]
    # …and the post-claim release leaves the new term's own seat alone (S2).
    assert [p.get("p_reason") for n, p in db.rpc_params
            if n == "release_early_adopter_seat"] == []


def test_a_list_priced_downgrade_still_releases_the_seat_it_leaves(flag_on, charges, no_smtp):
    db = _ladder_on(FakeSupabase(sub("max")))
    store_method(db)
    max_seat = _held_seat(db, "max_t2_c")
    _with_pending(db, "pro_plus")                   # pro_plus_t1_a still dark

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 14990
    # No claim to supersede it, so the release RPC ends it — after grant_plan,
    # and (review fix) with the downgrade payment's id, so a refund of that
    # payment can give it back exactly as for a promo-priced switch.
    payment_id = renewal_rows(db)[0]["payment_id"]
    assert max_seat["release_reason"] == "downgraded"
    assert max_seat["released_by_payment_id"] == payment_id
    asked = [p for n, p in db.rpc_params if n == "release_early_adopter_seat"]
    assert asked == [{"p_user_id": USER, "p_reason": "downgraded", "p_payment_id": payment_id}]
    assert not [s for s in db.early_adopter_seats if not s.get("released_at")]
    assert "claim_early_adopter_seat" not in db.calls      # no batch → no claim
    assert db.calls.index("release_early_adopter_seat") > db.calls.index("grant_plan")


def test_a_seat_on_the_target_plan_keeps_pricing_it(flag_on, charges, no_smtp):
    """A live Pro batch seat while on Pro Plus (an upgrade at list left it
    standing): moving back to Pro is priced by that seat, as a fresh Pro
    purchase would be, and the seat is NOT released."""
    db = _ladder_on(FakeSupabase(sub("pro_plus")))
    store_method(db)
    pro_seat = _held_seat(db, "pro_t2_a", claimed_days_ago=20, days_left=40)
    _with_pending(db, "pro")

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 5990
    assert pro_seat["released_at"] is None
    assert the_sub(db)["plan_id"] == "pro"


def test_the_grace_ladder_retries_the_target_price(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    charges.script["status"] = "failed"          # type: ignore[attr-defined]

    assert sweep(db)["declined"] == 1
    assert charges[0]["amount"] == 14990
    assert renewal_rows(db)[0]["plan_id"] == "pro_plus"
    assert the_sub(db)["plan_id"] == "max"                  # nothing moved yet
    assert the_sub(db)["renewal_plan_id"] == "pro_plus"     # a decline clears nothing
    assert the_sub(db)["renewal_grace_until"]

    travel(db, hours=12)
    old_expiry = _parse(the_sub(db)["expires_at"])
    charges.script["status"] = "paid"            # type: ignore[attr-defined]
    assert sweep(db)["renewed"] == 1
    assert charges[1]["amount"] == 14990
    s = the_sub(db)
    assert s["plan_id"] == "pro_plus" and s["renewal_plan_id"] is None
    assert _parse(s["expires_at"]) == old_expiry + timedelta(days=30)


def test_the_dunning_email_names_the_target_plan(flag_on, charges, monkeypatch):
    notices: list[dict] = []

    async def _notice(_db, *, payment_row, plan_name_ar, expires_at=None, final=False):
        notices.append({"plan": plan_name_ar, "amount": payment_row.get("amount_sar")})

    monkeypatch.setattr(rs, "send_renewal_failed_notice", _notice)
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    sweep(db)
    assert notices == [{"plan": "الاحترافية بلس", "amount": "149.90"}]
    assert _audit(db, "renewal_declined")[0]["charged_plan_id"] == "pro_plus"


def test_an_undo_after_a_decline_retries_the_current_plan_once(flag_on, charges, no_smtp):
    """The ladder continues across the undo: rung 1 charges Max, never a second
    rung-0 row, and the declined Pro Plus row keeps nothing open."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    sweep(db)
    run(ss.cancel_scheduled_downgrade(db, USER))

    travel(db, hours=12)
    charges.script["status"] = "paid"            # type: ignore[attr-defined]
    assert sweep(db)["renewed"] == 1
    assert [c["amount"] for c in charges] == [14990, 21990]
    assert [(r["plan_id"], r["renewal_attempt"]) for r in renewal_rows(db)] == [
        ("pro_plus", 0), ("max", 1)]
    assert the_sub(db)["plan_id"] == "max"


def test_an_ambiguous_row_under_either_plan_blocks_the_period(flag_on, charges, no_smtp):
    """The unique index is per (user, PLAN, period): an unresolved Max charge
    must still block the period after a downgrade to Pro Plus is scheduled, or
    the card is charged twice for one month."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    charges.script["exc"] = ps.MoyasarUnavailable("timeout")  # type: ignore[attr-defined]
    assert sweep(db)["ambiguous"] == 1

    run(_schedule(db, "pro_plus"))
    charges.script["exc"] = None                 # type: ignore[attr-defined]
    assert sweep(db)["ambiguous"] == 1
    assert len(charges) == 1
    assert [r["plan_id"] for r in renewal_rows(db)] == ["max"]


def test_plan_changed_mid_charge_still_holds_against_the_original_plan(
    flag_on, charges, no_smtp, monkeypatch
):
    """The guard compares with the plan the term was ON at selection (max), not
    the target (pro_plus): a downgrade renewal is NOT held for its own target —
    see the test above — but a real mid-flight change still is."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    original = ps.charge_saved_card

    async def _charge_then_move(**kwargs):
        result = await original(**kwargs)
        the_sub(db)["plan_id"] = "pro"            # something else moved the row
        return result

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_move)
    assert sweep(db)["held"] == 1
    assert the_sub(db)["plan_id"] == "pro"
    assert "grant_plan" not in db.calls
    assert renewal_rows(db)[0]["status"] == "paid"


def test_an_undo_mid_charge_grants_what_was_paid_for(flag_on, charges, no_smtp, monkeypatch, caplog):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    original = ps.charge_saved_card

    async def _charge_then_undo(**kwargs):
        result = await original(**kwargs)
        the_sub(db)["renewal_plan_id"] = None
        return result

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_undo)
    with caplog.at_level(logging.ERROR, logger=rs.logger.name):
        assert sweep(db)["renewed"] == 1
    assert the_sub(db)["plan_id"] == "pro_plus"
    assert any("changed mid-flight" in r.getMessage() for r in caplog.records)


def test_a_stale_pending_change_never_moves_the_renewal(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus", set_days_ago=40)          # before started_at
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 21990
    assert the_sub(db)["plan_id"] == "max"


def test_the_promise_is_honoured_when_the_target_lost_its_list_price(flag_on, charges, no_smtp):
    """Owner 2026-11-20: pro_plus rolled back to price_sar NULL after the change
    was scheduled at 99.90 × 2 — the renewal still charges the PROMISE, stamps
    the promised batch (so the seat is claimed) and grants pro_plus. Never
    skipped, never swapped for the current plan's price."""
    db = _ladder_on(FakeSupabase(sub("max")))
    store_method(db)
    max_seat = _held_seat(db, "max_t2_c")
    _with_pending(db, "pro_plus", price="99.90", batch_id="pro_plus_t1_a", months=2)
    _set_price(db, "pro_plus", None)

    assert sweep(db) == {"scanned": 1, "renewed": 1}
    # 226: with pro_plus off sale the claim ranks by points_weekly (max 500 >
    # pro_plus 250), so the Max seat it supersedes is 'downgraded', not
    # 'upgraded' — carrying this payment's id (a refund gives it back).
    assert max_seat["release_reason"] == "downgraded"
    assert charges[0]["amount"] == 9990
    row = renewal_rows(db)[0]
    assert row["plan_id"] == "pro_plus" and row["promo_batch_id"] == "pro_plus_t1_a"
    assert row["intro_offer_terms"]["offer_sar"] == "99.90"
    assert row["intro_offer_terms"]["offer_months"] == 2
    assert row["intro_offer_terms"]["list_sar"] is None      # no list price today
    assert the_sub(db)["plan_id"] == "pro_plus" and _pending_cleared(db)
    seat = next(s for s in db.early_adopter_seats if not s.get("released_at"))
    assert seat["batch_id"] == "pro_plus_t1_a" and seat["payment_id"] == row["payment_id"]
    assert _audit(db, "renewal_charged")[0]["pricing"] == "promise"


def test_a_list_price_promise_is_honoured_with_no_batch(flag_on, charges, no_smtp):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")                       # promised 149.90, no batch
    _set_price(db, "pro_plus", None)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 14990
    assert "promo_batch_id" not in renewal_rows(db)[0]
    assert the_sub(db)["plan_id"] == "pro_plus"


@pytest.mark.parametrize("closed", ["full", "disabled"])
def test_the_promised_batch_is_seated_even_if_it_filled_or_closed(
    flag_on, charges, no_smtp, closed
):
    """Today's fresh quote is the list price (the batch is gone), which is above
    the 99.90 promise — so the promise is charged, stamped with the promised
    batch, and the claim seats it anyway (over capacity when full)."""
    db = _ladder_on(FakeSupabase(sub("max")))
    store_method(db)
    batch = db._batch("pro_plus_t1_a")
    batch["enabled"] = closed == "full"
    if closed == "full":
        batch["seat_limit"] = 1
        db.early_adopter_seats.append({
            "seat_id": "other", "user_id": str(uuid.uuid4()), "payment_id": "p-other",
            "claimed_at": _iso(_now()), "promo_ends_at": _iso(_now() + timedelta(days=60)),
            "released_at": None, "release_reason": None, "over_capacity": False,
            "batch_id": "pro_plus_t1_a", "plan_id": "pro_plus", "price_tier": 1,
            "price_sar": "99.90",
        })
    _with_pending(db, "pro_plus", price="99.90", batch_id="pro_plus_t1_a", months=2)

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990
    row = renewal_rows(db)[0]
    assert row["promo_batch_id"] == "pro_plus_t1_a"
    mine = next(s for s in db.early_adopter_seats
                if s.get("user_id") == USER and not s.get("released_at"))
    assert mine["batch_id"] == "pro_plus_t1_a" and mine["payment_id"] == row["payment_id"]
    assert mine["over_capacity"] is (closed == "full")


def test_a_lower_fresh_price_beats_the_promise(flag_on, charges, no_smtp):
    """Promised the 149.90 list price; by the renewal Pro Plus has a 99.90 × 2
    offer the user can take as a fresh buyer — the lower price wins, with ITS
    batch."""
    db = _ladder_on(FakeSupabase(sub("max")))
    db._batch("pro_plus_t1_a")["enabled"] = True
    store_method(db)
    _with_pending(db, "pro_plus")                        # promised 149.90

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990
    assert renewal_rows(db)[0]["promo_batch_id"] == "pro_plus_t1_a"
    assert _audit(db, "renewal_charged")[0]["pricing"] == "fresh"


def test_a_higher_fresh_price_never_beats_the_promise(flag_on, charges, no_smtp):
    """Promised 99.90 from a batch that has since been switched off; today's
    fresh quote (149.90 list) is higher, so the promise holds."""
    db = _ladder_on(FakeSupabase(sub("max")))
    store_method(db)
    _with_pending(db, "pro_plus", price="99.90", batch_id="pro_plus_t1_a", months=2)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990


def test_a_failed_fresh_quote_charges_the_promise(flag_on, charges, no_smtp, monkeypatch):
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")

    def _boom(*_a, **_k):
        raise ps.PricingUnavailable("rpc down")

    monkeypatch.setattr(ps, "fresh_purchase_quote", _boom)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 14990


def test_no_promise_and_no_fresh_quote_burns_no_rung(flag_on, charges, no_smtp):
    """Defensive only (226's CHECK makes a promise-less pending row impossible):
    nothing to charge → skip before the ledger row, the next tick re-asks."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    the_sub(db)["renewal_plan_price_sar"] = None
    _set_price(db, "pro_plus", None)
    assert sweep(db) == {"scanned": 1, "skipped_pricing_unavailable": 1}
    assert charges == [] and renewal_rows(db) == []
    assert the_sub(db)["renewal_failed_count"] == 0


def test_a_retry_rung_charges_what_rung_zero_chose(flag_on, charges, no_smtp):
    """Rung 0 took the lower fresh offer (99.90, batch) and was declined; the
    offer then closed. Rung 1 charges 99.90 with the same batch — the price the
    first dunning email named — never the 149.90 a re-decision would give."""
    db = _ladder_on(FakeSupabase(sub("max")))
    db._batch("pro_plus_t1_a")["enabled"] = True
    store_method(db)
    _with_pending(db, "pro_plus")                        # promised 149.90
    charges.script["status"] = "failed"          # type: ignore[attr-defined]
    assert sweep(db)["declined"] == 1
    assert charges[0]["amount"] == 9990

    db._batch("pro_plus_t1_a")["enabled"] = False
    travel(db, hours=12)
    charges.script["status"] = "paid"            # type: ignore[attr-defined]
    assert sweep(db)["renewed"] == 1
    assert charges[1]["amount"] == 9990
    rows = renewal_rows(db)
    assert [r["renewal_attempt"] for r in rows] == [0, 1]
    assert rows[1]["promo_batch_id"] == "pro_plus_t1_a"
    assert rows[1]["intro_offer_terms"] == rows[0]["intro_offer_terms"]
    assert _audit(db, "renewal_charged")[0]["pricing"] == "first_rung"


def test_month_two_of_a_promised_offer_renews_at_the_seat_price_off_sale(flag_on, charges, no_smtp):
    """After the promised switch, the NEW plan renews by the ordinary rule
    ('current' price). 226 redefines effective_plan_price so a live batch seat
    keeps its frozen price inside its window even with price_sar NULL: month 2
    of a promised 99.90 × 2 is charged 99.90 although pro_plus is off sale."""
    db = _ladder_on(FakeSupabase(sub("pro_plus")))
    store_method(db)
    _held_seat(db, "pro_plus_t1_a", claimed_days_ago=30, days_left=30)
    _set_price(db, "pro_plus", None)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990


def test_the_next_renewal_of_an_unpriced_plan_follows_the_normal_rule(flag_on, charges, no_smtp):
    """…and past the seat window (or with no seat) a NULL list price still
    answers NULL. Existing behaviour, pinned: the job reads 0.00 and skips the
    term (`skipped_bad_price`, ERROR, once per period) — it lapses into the
    free fallback with no charge."""
    db = FakeSupabase(sub("pro_plus"))
    store_method(db)
    _set_price(db, "pro_plus", None)
    assert sweep(db) == {"scanned": 1, "skipped_bad_price": 1}
    assert charges == []


# ── the routes ───────────────────────────────────────────────────────────────


def test_the_downgrade_routes_answer_the_subscription_shape_uncached(flag_on, monkeypatch):
    from backend.app.api import payments as api
    from backend.app.models.requests import DowngradeSubscriptionRequest

    db = _running("max")
    monkeypatch.setattr(api, "get_user_id", lambda _sb, _auth: USER)

    class _Resp:
        def __init__(self):
            self.headers: dict = {}

    user = type("U", (), {"auth_id": "auth-1"})()
    resp = _Resp()
    scheduled = run(api.schedule_subscription_downgrade(
        DowngradeSubscriptionRequest(plan_id="pro", expected_price_sar="94.90",
                                     expected_promo_months=None), resp, current_user=user, supabase=db))
    assert resp.headers["Cache-Control"] == "private, no-store"
    assert scheduled["pending_plan_id"] == "pro"
    assert set(scheduled) == set(run(ss.get_subscription(db, USER)))
    assert {"pending_plan_id", "pending_plan_name_ar", "pending_price_sar",
            "pending_promo_months", "downgrade_options"} <= set(scheduled)

    resp = _Resp()
    undone = run(api.cancel_subscription_downgrade(resp, current_user=user, supabase=db))
    assert resp.headers["Cache-Control"] == "private, no-store"
    assert undone["pending_plan_id"] is None


# ── independent review fixes (2026-11-20) ────────────────────────────────────


def test_every_pending_column_is_selected_where_it_is_read():
    """Review #1 (CRITICAL): the renewal job's select did not name the promise
    columns, so promise_of() always read None there. The fakes now project
    select() lists like PostgREST; this pins the lists themselves too."""
    for col in ss._PENDING_COLUMNS:
        assert col in rs._SUBSCRIPTION_COLUMNS
        assert col in ss._SUBSCRIPTION_COLUMNS


def test_the_fake_returns_only_the_selected_columns():
    """The projection the review asked for: a column a production select does
    not name is simply absent from what the code receives."""
    db = FakeSupabase(sub("max"))
    _with_pending(db, "pro_plus")
    rows = db.table("user_subscriptions").select("plan_id, expires_at").execute().data
    assert set(rows[0]) == {"plan_id", "expires_at"}


def test_the_job_honours_a_promise_it_has_to_read_from_the_row(flag_on, charges, no_smtp):
    """End to end through the projected select: the promise (99.90, a batch that
    has since been switched off) is read by the JOB and beats today's 149.90."""
    db = _ladder_on(FakeSupabase(sub("max")))
    store_method(db)
    _with_pending(db, "pro_plus", price="99.90", batch_id="pro_plus_t1_a", months=2)
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990


@pytest.mark.parametrize(
    "fresh, promise, fresh_wins",
    [
        # (price, months) — list 94.90 for pro
        (("19.90", 1), ("19.90", 2), False),    # same first charge, a month fewer
        (("19.90", 2), ("19.90", 1), True),     # a month MORE at the offer
        (("59.90", 2), ("19.90", 2), False),    # dearer offer
        (("19.90", 2), ("59.90", 2), True),     # cheaper offer
        (("19.90", 2), ("19.90", 2), False),    # a tie keeps the promise
        (("94.90", None), ("94.90", None), False),
        (("59.90", 2), ("94.90", None), True),  # an offer beats a list promise
    ],
)
def test_the_promise_and_the_fresh_quote_are_compared_over_the_horizon(fresh, promise, fresh_wins):
    """Review #2: total = price × months + list × (H − months) over the longer
    offer; the fresh quote wins only when STRICTLY cheaper."""
    plan = {"plan_id": "pro", "price_sar": "94.90"}
    f = {"price_sar": ps.q2(fresh[0]),
         "batch": {"batch_id": "x", "months": fresh[1]} if fresh[1] else None}
    p = {"price_sar": ps.q2(promise[0]), "batch_id": "y" if promise[1] else None,
         "months": promise[1]}
    assert rs._fresh_beats_promise(f, p, plan) is fresh_wins
    assert rs._fresh_beats_promise(f, p, {**plan, "price_sar": None}) is False


def test_a_promised_two_month_offer_beats_a_one_month_fresh_one(flag_on, charges, no_smtp):
    """Review #2 end to end: promised pro_plus_t1_a 99.90 × 2; at the renewal only
    a one-month 99.90 batch is open. Same first charge — but the promise is 50.00
    cheaper over two months, so the PROMISED batch is charged and seated for two
    months."""
    db = _ladder_on(FakeSupabase(sub("max")))
    db._batch("pro_plus_t1_a")["enabled"] = False
    db.promo_batches.append({
        "batch_id": "pro_plus_t1_b", "plan_id": "pro_plus", "price_tier": 1,
        "batch_order": 2, "price_sar": "99.90", "months": 1, "seat_limit": 500,
        "profession_only": False, "enabled": True,
    })
    store_method(db)
    _with_pending(db, "pro_plus", price="99.90", batch_id="pro_plus_t1_a", months=2)

    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 9990
    row = renewal_rows(db)[0]
    assert row["promo_batch_id"] == "pro_plus_t1_a"
    assert row["intro_offer_terms"]["offer_months"] == 2
    assert "intro_offer_group" not in row
    seat = next(s for s in db.early_adopter_seats if not s.get("released_at"))
    assert seat["batch_id"] == "pro_plus_t1_a"
    # 226: a renewal-claimed seat's window is anchored on the period it pays for.
    assert seat["claimed_at"] == _iso(_parse(row["period_start"]))
    assert _parse(seat["promo_ends_at"]) == _parse(row["period_start"]) + timedelta(days=60)
    assert _audit(db, "renewal_charged")[0]["pricing"] == "promise"


def test_the_as_new_pro_quote_never_includes_tier_1():
    """225 (owner 2026-11-20, review #7 option b), model level: a lawyer buying
    Pro at checkout is quoted Tier 1 (19.90 × 2); the SAME lawyer quoted as a
    fresh buyer for a scheduled downgrade gets Tier 2 (59.90 × 2)."""
    db = _ladder_on(FakeSupabase(sub("free", source="signup", hours_left=None)), "legal")
    assert db._quote(USER, "pro")["batch_id"] == "pro_t1_a"
    assert db._quote(USER, "pro", as_new=True)["batch_id"] == "pro_t2_a"


def test_a_downgrade_to_pro_never_gets_the_profession_offer(flag_on, charges, no_smtp):
    """A lawyer on Max schedules a downgrade to Pro: the dialog offers 59.90 × 2,
    the stored promise is 59.90 × 2 (pro_t2_a), 19.90 is refused as a changed
    price, and the renewal charges exactly the promise — an ordinary, refundable
    Tier 2 sale (no profession group on the row)."""
    db = _ladder_on(FakeSupabase(sub("max", hours_left=240)), "legal")
    store_method(db)

    pro = next(o for o in run(ss.get_subscription(db, USER))["downgrade_options"]
               if o["plan_id"] == "pro")
    assert (pro["promo_price_sar"], pro["promo_months"]) == ("59.90", 2)

    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro", "19.90"))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED

    state = run(_schedule(db, "pro", "59.90", 2))
    assert (state["pending_price_sar"], state["pending_promo_months"]) == ("59.90", 2)
    s = the_sub(db)
    assert (s["renewal_plan_price_sar"], s["renewal_plan_batch_id"],
            s["renewal_plan_promo_months"]) == ("59.90", "pro_t2_a", 2)

    s["expires_at"] = _iso(_now() + timedelta(hours=DUE_HOURS))     # the term comes due
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 5990                            # the promise, exactly
    row = renewal_rows(db)[0]
    assert row["promo_batch_id"] == "pro_t2_a"
    assert row["intro_offer_terms"]["offer_sar"] == "59.90"
    assert not row.get("intro_offer_group")
    assert ps.transaction_summary(row)["non_refundable"] is False
    assert the_sub(db)["plan_id"] == "pro"


def test_a_downgrade_to_pro_with_tier_2_used_is_promised_the_list_price(flag_on):
    """…and with Tier 2 already used there is no offer for the downgrade at all
    (Tier 1 is never an option for it): list price, promised as such."""
    db = _ladder_on(FakeSupabase(sub("max", hours_left=240)), "legal")
    store_method(db)
    _held_seat(db, "pro_t2_a", claimed_days_ago=60, days_left=-1)
    db.early_adopter_seats[-1].update(released_at=_iso(_now() - timedelta(days=1)),
                                      release_reason="cancelled")
    pro = next(o for o in run(ss.get_subscription(db, USER))["downgrade_options"]
               if o["plan_id"] == "pro")
    assert pro["promo_price_sar"] is None
    state = run(_schedule(db, "pro", "94.90"))
    assert (state["pending_price_sar"], state["pending_promo_months"]) == ("94.90", None)
    assert the_sub(db)["renewal_plan_batch_id"] is None


def test_a_changed_price_is_refused_before_anything_is_promised(flag_on):
    """Review #3: the dialog showed 149.90, the quote is now 99.90 (an offer
    opened) — 409, Arabic, nothing written; confirming the new price works."""
    db = _ladder_on(_running("max"))
    db._batch("pro_plus_t1_a")["enabled"] = True
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro_plus", "149.90"))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED
    assert exc.value.detail == "تغيّر سعر هذه الباقة قبل التأكيد. راجع السعر الجديد ثم أكّد مرة أخرى."
    assert _sub_writes(db) == [] and the_sub(db).get("renewal_plan_id") is None

    assert run(_schedule(db, "pro_plus", "99.9", 2))["pending_price_sar"] == "99.90"   # 99.9 == 99.90


@pytest.mark.parametrize("expected", ["abc", "", "-1", "0"])
def test_an_unreadable_expected_price_is_a_changed_price(flag_on, expected):
    db = _running("max")
    with pytest.raises(LunaHTTPException) as exc:
        run(ss.schedule_downgrade(db, USER, "pro", expected, None))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED


def test_re_picking_the_pending_plan_keeps_the_stored_promise(flag_on):
    db = _running("max")
    _with_pending(db, "pro_plus", price="123.45")
    state = run(_schedule(db, "pro_plus", "149.90"))      # not compared on a re-pick
    assert state["pending_price_sar"] == "123.45" and _sub_writes(db) == []


def test_the_request_requires_and_normalises_the_expected_price():
    from pydantic import ValidationError

    from backend.app.models.requests import DowngradeSubscriptionRequest

    req = DowngradeSubscriptionRequest(plan_id="pro", expected_price_sar=94.9,
                                       expected_promo_months=None)
    assert (req.expected_price_sar, req.expected_promo_months) == ("94.9", None)
    assert DowngradeSubscriptionRequest(plan_id="pro", expected_price_sar="59.90",
                                        expected_promo_months=2).expected_promo_months == 2
    with pytest.raises(ValidationError):
        DowngradeSubscriptionRequest(plan_id="pro", expected_promo_months=None)
    with pytest.raises(ValidationError):                  # the key is required (null is fine)
        DowngradeSubscriptionRequest(plan_id="pro", expected_price_sar="94.90")


def test_a_webhook_that_settles_the_downgrade_first_is_not_a_hold(
    flag_on, charges, no_smtp, monkeypatch
):
    """Review #4: Moyasar's payment_paid webhook fulfils the downgrade renewal
    (granting the TARGET) before the job reads the result. That is the job's
    own success — no hold, the webhook's paid_at is kept, and the billing date
    is fixed exactly once."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    _with_pending(db, "pro_plus")
    old_expiry = _parse(the_sub(db)["expires_at"])
    original = ps.charge_saved_card
    seen: dict = {}

    async def _charge_then_webhook(**kwargs):
        fetched = await original(**kwargs)
        row = next(r for r in db.tables["payment_transactions"]
                   if r["payment_id"] == kwargs["payment_id"])
        await ps._mark_paid_and_grant(db, dict(row), fetched)        # the webhook
        seen["paid_at"] = row["paid_at"]
        return fetched

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_webhook)
    assert sweep(db) == {"scanned": 1, "renewed": 1}
    assert the_sub(db)["plan_id"] == "pro_plus"
    assert _parse(the_sub(db)["expires_at"]) == old_expiry + timedelta(days=30)
    assert renewal_rows(db)[0]["paid_at"] == seen["paid_at"]       # not overwritten
    assert _audit(db, "renewal_held") == []
    restacks = [w for w in _sub_writes(db) if "expires_at" in w and "renewal_attempt_at" not in w]
    assert len(restacks) == 1

    # …and a second pass over the same state changes nothing (idempotent).
    kept = run(rs._keep_the_billing_date(
        db, subscription={**sub("max"), "expires_at": _iso(old_expiry)},
        plan=db._plan("pro_plus"), granted_expires_at=the_sub(db)["expires_at"],
        plan_id="pro_plus"))
    assert _parse(kept) == old_expiry + timedelta(days=30)
    assert len([w for w in _sub_writes(db) if "expires_at" in w
                and "renewal_attempt_at" not in w]) == 1


def test_no_card_blocks_scheduling_but_keeps_the_options_visible(flag_on):
    """Review #6: without a chargeable card the renewal that applies the change
    cannot run (skipped_no_method → the term lapses). GET still lists the
    options and says why; POST is refused in Arabic."""
    db = _running("max", card=False)
    state = run(ss.get_subscription(db, USER))
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]
    assert state["downgrade_blocked_reason"] == "no_payment_method"

    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro"))
    assert exc.value.status_code == 409
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_NO_METHOD
    assert exc.value.detail == "أضف بطاقة دفع أولاً حتى نتمكن من تحويل باقتك عند التجديد."
    assert _sub_writes(db) == []

    store_method(db)
    state = run(ss.get_subscription(db, USER))
    assert state["downgrade_blocked_reason"] is None


@pytest.mark.parametrize("card", [True, False])
def test_no_block_reason_when_there_is_nothing_to_pick(flag_on, card):
    state = run(ss.get_subscription(_running("pro", card=card), USER))
    assert state["downgrade_options"] == [] and state["downgrade_blocked_reason"] is None


def test_the_cross_plan_index_stops_a_second_charge_for_one_period(
    flag_on, charges, no_smtp, monkeypatch
):
    """Review #7: 226's (user, period) index. Even if the pre-filter missed the
    Max row already charging this period, inserting the Pro Plus row loses at
    the database and the job treats it as "already being charged"."""
    db = FakeSupabase(sub("max"))
    store_method(db)
    period = the_sub(db)["expires_at"]
    db.tables["payment_transactions"].append({
        "payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "max",
        "amount_sar": "219.90", "status": "initiated", "initiated_by": "renewal",
        "renewal_attempt": 0, "period_start": _iso(_parse(period)),
        "created_at": _iso(_now()),
    })
    _with_pending(db, "pro_plus")
    monkeypatch.setattr(rs, "_existing_renewal_rows", lambda *_a, **_k: [])
    assert sweep(db) == {"scanned": 1, "skipped_already_renewed": 1}
    assert charges == []


# ── second review (2026-11-21) ───────────────────────────────────────────────


@pytest.mark.parametrize("months", [None, 1, 3, "2", True])
def test_changed_offer_months_are_refused_before_anything_is_promised(flag_on, months):
    """Review B: the dialog showed 99.90 for a number of months; a promise of
    the same price for different months (or an unreadable months value) is a
    changed price — 409, nothing written."""
    db = _ladder_on(_running("max"))
    db._batch("pro_plus_t1_a")["enabled"] = True            # today: 99.90 × 2
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro_plus", "99.90", months))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED
    assert _sub_writes(db) == []

    state = run(_schedule(db, "pro_plus", "99.90", 2))
    assert (state["pending_price_sar"], state["pending_promo_months"]) == ("99.90", 2)


def test_a_list_price_confirmed_with_months_is_refused(flag_on):
    db = _running("max")
    with pytest.raises(LunaHTTPException) as exc:
        run(_schedule(db, "pro_plus", "149.90", 2))
    assert exc.value.code is ErrorCode.SUBSCRIPTION_DOWNGRADE_PRICE_CHANGED
    assert run(_schedule(db, "pro_plus", "149.90", None))["pending_promo_months"] is None


def test_a_batch_priced_at_list_is_promised_as_the_list_price(flag_on):
    """Shown as no offer (price_sar only, months null), so promised as exactly
    that — otherwise the months the server would store could never match what
    the dialog sends, and the confirm would 409 forever."""
    db = _ladder_on(_running("max"))
    batch = db._batch("pro_plus_t1_a")
    batch.update(enabled=True, price_sar="149.90")
    option = run(ss.get_subscription(db, USER))["downgrade_options"][0]
    assert (option["promo_price_sar"], option["promo_months"]) == (None, None)
    state = run(_schedule(db, "pro_plus", "149.90", None))
    assert (state["pending_price_sar"], state["pending_promo_months"]) == ("149.90", None)
    assert the_sub(db)["renewal_plan_batch_id"] is None


def test_a_fresh_quote_never_charges_more_than_the_promise_up_front():
    """Review C, the reviewer's case: promise 79.90 × 1, fresh 99.90 × 2 (list
    149.90). Over two months the offer is cheaper (199.80 vs 229.80), but its
    first charge is above the promised one — the promise wins."""
    plan = {"plan_id": "pro_plus", "price_sar": "149.90"}
    fresh = {"price_sar": ps.q2("99.90"), "batch": {"batch_id": "pro_plus_t1_a", "months": 2}}
    promise = {"price_sar": ps.q2("79.90"), "batch_id": None, "months": None}
    assert rs._fresh_beats_promise(fresh, promise, plan) is False
    # …and with the first charge at or below the promise, the horizon decides.
    cheaper = {**fresh, "price_sar": ps.q2("79.90")}
    assert rs._fresh_beats_promise(cheaper, promise, plan) is True


def test_the_renewal_never_charges_above_the_promised_price(flag_on, charges, no_smtp):
    db = _ladder_on(FakeSupabase(sub("max")))
    db._batch("pro_plus_t1_a")["enabled"] = True            # fresh: 99.90 × 2
    store_method(db)
    _with_pending(db, "pro_plus", price="79.90")            # promised 79.90, no batch
    assert sweep(db)["renewed"] == 1
    assert charges[0]["amount"] == 7990
    assert "promo_batch_id" not in renewal_rows(db)[0]
    assert _audit(db, "renewal_charged")[0]["pricing"] == "promise"


# ═══════════════════════════════════════════════════════════════════════════
# Yearly term (migration 239, .claude/plans/yearly_and_extra_usage.md §3)
# ═══════════════════════════════════════════════════════════════════════════


def yearly_db(plan_id="pro", *, hours_left=DUE_HOURS, launched=True, card=True, **kw) -> FakeSupabase:
    """A YEARLY term funded by a yearly web payment a year ago."""
    db = FakeSupabase()
    db.tables["user_subscriptions"].append(
        {**sub(plan_id, hours_left=hours_left, **kw), "billing_term": "yearly"})
    fund(db, plan_id=plan_id, days_ago=365, amount_sar="790.90", billing_term="yearly",
         term_days=365, yearly_offer=True, refund_policy="full_30d")
    if launched:
        launch_yearly(db)
    if card:
        store_method(db)
    return db


def _term_change(db, plan_id, price=None):
    row = _with_pending(db, plan_id, price=price)
    row["renewal_billing_term"] = "standard"
    return row


def test_a_yearly_term_renews_yearly_at_the_list_price(flag_on, charges, no_smtp):
    db = yearly_db("pro")
    old_expiry = _parse(the_sub(db)["expires_at"])

    assert sweep(db) == {"scanned": 1, "renewed": 1}
    assert charges[0]["amount"] == 99090                  # the LIST price, never the offer
    row = renewal_rows(db)[0]
    assert (row["billing_term"], row["term_days"]) == ("yearly", 365)
    # 242: no full refund on a renewal (offer only) — it refunds for 30 days + fee.
    assert row.get("refund_policy") is None
    assert not row.get("yearly_offer")
    for col in ("promo_batch_id", "intro_offer_terms", "intro_offer_group"):
        assert col not in row
    s = the_sub(db)
    assert s["billing_term"] == "yearly"
    assert _parse(s["expires_at"]) == old_expiry + timedelta(days=365)
    # Renewals never grant extra usage, and never touch a seat.
    assert "grant_extra_usage_for_payment" not in db.calls
    assert "claim_early_adopter_seat" not in db.calls
    assert db.extra_usage_grants == []
    assert _audit(db, "renewal_charged")[0]["billing_term"] == "yearly"


def test_a_yearly_term_off_sale_lapses_uncharged(flag_on, charges, no_smtp):
    db = yearly_db("pro", launched=False)                 # yearly_price_sar NULL
    assert sweep(db) == {"scanned": 1, "skipped_yearly_unpriced": 1}
    assert charges == [] and renewal_rows(db) == []


def test_a_late_yearly_renewal_keeps_the_billing_date(flag_on):
    """_keep_the_billing_date puts a grace-time yearly grant at old expiry +
    365, not now() + 365."""
    db = yearly_db("pro", hours_left=-3)
    s = the_sub(db)
    old_expiry = _parse(s["expires_at"])
    granted = _iso(_now() + timedelta(days=365))
    s["expires_at"] = granted                              # what grant_plan wrote
    plan = next(p for p in PLAN_ROWS if p["plan_id"] == "pro")
    kept = run(rs._keep_the_billing_date(
        db, subscription={**s, "expires_at": _iso(old_expiry)}, plan=plan,
        granted_expires_at=granted, plan_id="pro", term_days=365,
    ))
    assert _parse(kept) == old_expiry + timedelta(days=365)
    assert _parse(the_sub(db)["expires_at"]) == old_expiry + timedelta(days=365)


def test_a_scheduled_move_to_monthly_renews_the_same_plan_monthly(flag_on, charges, no_smtp):
    db = yearly_db("pro")
    _term_change(db, "pro")
    old_expiry = _parse(the_sub(db)["expires_at"])

    assert sweep(db) == {"scanned": 1, "renewed": 1}
    assert charges[0]["amount"] == 9490                   # the promised monthly price
    row = renewal_rows(db)[0]
    assert row["plan_id"] == "pro"
    assert "billing_term" not in row and "term_days" not in row and "refund_policy" not in row
    s = the_sub(db)
    assert (s["plan_id"], s["billing_term"]) == ("pro", "standard")
    assert _parse(s["expires_at"]) == old_expiry + timedelta(days=30)
    assert _pending_cleared(db)                            # renewal_billing_term too
    assert _audit(db, "renewal_charged")[0]["term_changed_from"] == "yearly"


def test_a_scheduled_move_to_a_lower_monthly_plan(flag_on, charges, no_smtp):
    db = yearly_db("max")
    _term_change(db, "pro")
    assert sweep(db) == {"scanned": 1, "renewed": 1}
    assert charges[0]["amount"] == 9490
    s = the_sub(db)
    assert (s["plan_id"], s["billing_term"]) == ("pro", "standard")
    assert _pending_cleared(db)


def test_a_refunded_yearly_renewal_is_never_charged_again(flag_on, charges, no_smtp, monkeypatch):
    """The refund takes the 365 days back (expires_at returns to the period
    start), but the refunded row keeps that period closed: the sweep finds it
    and skips, on this tick and every later one."""
    refunds: list[tuple[str, int]] = []

    async def _refund(ref, amount):
        refunds.append((ref, amount))
        return {"id": ref, "status": "refunded", "refunded": amount}

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    db = yearly_db("pro")
    period_start = the_sub(db)["expires_at"]
    assert sweep(db)["renewed"] == 1
    renewal = renewal_rows(db)[0]

    result = run(ps.refund_payment(db, USER, renewal["payment_id"]))
    # 242: a renewal refunds for 30 days with the fee deducted (offer-only full refund)
    fee = ps.to_halalas(result["refund_fee_sar"])
    assert fee > 0 and result["full_refund"] is False
    assert refunds == [(renewal["provider_ref"], 99090 - fee)]
    assert the_sub(db)["expires_at"] == period_start      # the year is taken back

    assert sweep(db) == {"scanned": 1, "skipped_already_renewed": 1}
    travel(db, hours=1)                                    # into the grace hour
    out = sweep(db)
    assert out.get("renewed") is None
    assert len(charges) == 1


# ── subscription settings ───────────────────────────────────────────────────


def _yearly_running(plan_id="max", *, days=100):
    return yearly_db(plan_id, hours_left=24 * days)


def test_settings_show_the_yearly_term_and_its_renewal_price(flag_on):
    db = _yearly_running("max")
    state = run(ss.get_subscription(db, USER))
    assert state["billing_term"] == "yearly"
    assert state["yearly_renewal_price_sar"] == "1990.90"
    assert state["renewal_billing_term"] is None
    # «التحويل إلى الشهري عند التجديد»: the same plan and every lower one.
    assert [(o["plan_id"], o["billing_term"]) for o in state["downgrade_options"]] == [
        ("max", "standard"), ("pro_plus", "standard"), ("pro", "standard")]
    assert state["downgrade_options"][2] == {**PRO_OPTION, "billing_term": "standard"}


def test_a_monthly_subscribers_settings_are_unchanged(flag_on):
    db = _running("max")
    state = run(ss.get_subscription(db, USER))
    assert (state["billing_term"], state["renewal_billing_term"],
            state["yearly_renewal_price_sar"]) == ("standard", None, None)
    assert state["downgrade_options"] == [PRO_PLUS_OPTION, PRO_OPTION]


def test_a_yearly_subscriber_schedules_the_same_plan_monthly(flag_on):
    db = _yearly_running("pro")
    state = run(ss.schedule_downgrade(db, USER, "pro", "94.90", None, billing_term="standard"))
    row = the_sub(db)
    assert (row["renewal_plan_id"], row["renewal_billing_term"], row["renewal_plan_price_sar"]) == (
        "pro", "standard", "94.90")
    assert (state["pending_plan_id"], state["renewal_billing_term"], state["pending_price_sar"]) == (
        "pro", "standard", "94.90")
    assert set(_sub_writes(db)[-1]) == {*_PENDING, "updated_at"}
    audit = _audit(db, "downgrade_scheduled")[0]
    assert audit["renewal_billing_term"] == "standard" and audit["from_billing_term"] == "yearly"

    # Choosing it again is a no-op; omitting billing_term means "standard".
    writes = len(_sub_writes(db))
    run(ss.schedule_downgrade(db, USER, "pro", "94.90", None))
    assert len(_sub_writes(db)) == writes

    undone = run(ss.cancel_scheduled_downgrade(db, USER))
    assert undone["renewal_billing_term"] is None and undone["pending_plan_id"] is None
    assert _pending_cleared(db)


@pytest.mark.parametrize("current, target, term", [
    ("pro", "max", "standard"),         # higher = an upgrade, bought at checkout
    ("pro", "pro", "yearly"),           # only the move to monthly is schedulable
])
def test_a_yearly_subscriber_cannot_schedule_anything_else(flag_on, current, target, term):
    db = _yearly_running(current)
    with pytest.raises(LunaHTTPException) as ei:
        run(ss.schedule_downgrade(db, USER, target, _LIST[target], None, billing_term=term))
    assert ei.value.code == ErrorCode.SUBSCRIPTION_DOWNGRADE_INVALID
    assert ei.value.detail == ss.TERM_CHANGE_INVALID_AR
    assert the_sub(db).get("renewal_plan_id") is None


def test_a_monthly_subscriber_still_schedules_lower_plans_only(flag_on):
    db = _running("max")
    with pytest.raises(LunaHTTPException) as ei:
        run(ss.schedule_downgrade(db, USER, "max", "219.90", None, billing_term="standard"))
    assert ei.value.detail == ss.DOWNGRADE_INVALID_AR
    with pytest.raises(LunaHTTPException) as ei:
        run(ss.schedule_downgrade(db, USER, "pro", "94.90", None, billing_term="yearly"))
    assert ei.value.code == ErrorCode.SUBSCRIPTION_DOWNGRADE_INVALID
    state = run(ss.schedule_downgrade(db, USER, "pro", "94.90", None))
    assert state["renewal_billing_term"] is None
    assert the_sub(db)["renewal_billing_term"] is None     # no term change written


def test_cancelling_renewal_drops_a_scheduled_term_change(flag_on):
    db = _yearly_running("pro")
    _term_change(db, "pro")
    run(ss.cancel_renewal(db, USER, reason=next(iter(ss.CANCEL_REASONS))))
    assert _pending_cleared(db)


def test_the_term_columns_are_selected_where_they_are_read():
    for col in ("billing_term", "renewal_billing_term"):
        assert col in rs._SUBSCRIPTION_COLUMNS and col in ss._SUBSCRIPTION_COLUMNS
    for col in ("billing_term", "term_days", "refund_policy", "initiated_by"):
        assert col in ps._TXN_COLUMNS
