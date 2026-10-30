"""In-app purchases — RevenueCat webhook, app-offers, app-sync (mobile Phase 4b).

Spec: ``.claude/plans/mobile/08_phase4b_build_spec.md`` §2. Covers
``backend.app.services.store_purchase_service`` (the ONE reconcile both doors
share), ``backend.app.services.revenuecat_client`` and the routes in
``backend.app.api.store_payments``.

No live DB, no network, sync only (CI has no pytest-asyncio — ``asyncio.run``
and FastAPI's ``TestClient``):

* Supabase is an in-memory PostgREST stand-in holding real rows, with 194's
  constraints that matter here modelled as REAL failures: the store
  idempotency key ``(provider, store_transaction_id)``, the store-provider ⇔
  transaction-id CHECK, 132's renewal ⇔ period_start CHECK, and the receipt
  trigger (an UPDATE of a payment row INTO ``paid`` is recorded as a receipt
  number burnt — a store row must never do that).
* ``grant_store_plan`` is modelled from 194 §6 (store expiry, chain columns,
  flags cleared, ``store_expiry_invalid`` / ``payment_mismatch``).
* Seats / quotes / tiers are the SHARED model in ``promo_ladder_model.py``
  (192), plus 194's "a non-live payment never takes a seat" claim guard.
* RevenueCat REST is ``revenuecat_client.get_subscriber`` monkeypatched to a
  scripted subscriber; Moyasar is ``payment_service.refund_at_provider``.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac as hmac_module
import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from backend.app.api import store_payments as api
from backend.app.deps import get_supabase
from backend.app.errors import ErrorCode, LunaHTTPException, luna_exception_handler
from backend.app.services import payment_service as ps
from backend.app.services import revenuecat_client as rc
from backend.app.services import store_purchase_service as sps
from backend.tests.promo_ladder_model import NOT_MINE, PromoLadderModel
from shared.auth.jwt import AuthUser
from shared.config import Settings, get_settings

USER = "11111111-1111-1111-1111-111111111111"
AUTH_ID = "aaaaaaaa-1111-1111-1111-111111111111"
# users.purchases_user_id (194 A4) — the ONLY id RevenueCat knows the user by (M1).
PURCHASES_ID = "cccccccc-3333-3333-3333-333333333333"
OTHER_USER = "22222222-2222-2222-2222-222222222222"
WEBHOOK_AUTH = "Bearer rc_whsec_test"
RC_KEY = "sk_test_revenuecat_secret"


def run(coro):
    return asyncio.run(coro)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _z(dt: datetime) -> str:
    """REST v1 date format."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# In-memory PostgREST + RPC stand-in
# ---------------------------------------------------------------------------

PLAN_ROWS = [
    {"plan_id": "free", "name_ar": "المجانية", "price_sar": None, "duration_days": None,
     "billing_cycle": None, "promo_price_sar": None},
    {"plan_id": "basic", "name_ar": "الأساسية", "price_sar": "39.90", "duration_days": 7,
     "billing_cycle": "one_time", "promo_price_sar": None},
    {"plan_id": "pro", "name_ar": "الاحترافية", "price_sar": "94.90", "duration_days": 30,
     "billing_cycle": "recurring_30d", "promo_price_sar": "49.90"},
    {"plan_id": "max", "name_ar": "القصوى", "price_sar": "289.90", "duration_days": 30,
     "billing_cycle": "recurring_30d", "promo_price_sar": "99.90"},
]

# 194 §1.3 seed — every row on sale since yesterday.
OFFER_SEED = [
    ("apple", "rayhan_pro_monthly", "intro", "intro", "pro_t2_a"),
    ("apple", "rayhan_pro_monthly", "promotional", "pro_t2_a", "pro_t2_a"),
    ("apple", "rayhan_pro_monthly_offer", "intro", "intro", "pro_t1_a"),
    ("apple", "rayhan_pro_monthly_offer", "promotional", "pro_t1_a", "pro_t1_a"),
    ("apple", "rayhan_max_monthly", "intro", "intro", "max_t1_a"),
    ("apple", "rayhan_max_monthly", "promotional", "max_t1_a", "max_t1_a"),
    ("apple", "rayhan_max_monthly", "promotional", "max_t2_a", "max_t2_a"),
    ("google", "pro:monthly", "developer_offer", "pro-t1-a", "pro_t1_a"),
    ("google", "pro:monthly", "developer_offer", "pro-t2-a", "pro_t2_a"),
    ("google", "max:monthly", "developer_offer", "max-t1-a", "max_t1_a"),
    ("google", "max:monthly", "developer_offer", "max-t2-a", "max_t2_a"),
]

# Columns 132 / 194 add with a default, so an INSERT that omits them still
# reads back like the real row.
TXN_DEFAULTS = {"initiated_by": "user", "livemode": True, "fulfilled_at": None,
                "revoked_at": None, "promo_batch_id": None, "period_start": None,
                "refunded_amount_sar": None, "intro_offer_terms": None}


class UniqueViolation(Exception):
    def __init__(self, what: str):
        super().__init__(f"23505 duplicate key value violates unique constraint {what}")


class CheckViolation(Exception):
    def __init__(self, what: str):
        super().__init__(f"23514 new row violates check constraint {what}")


class _Result:
    def __init__(self, data: Any, count: Optional[int] = None):
        self.data = data
        self.count = count


class _Query:
    def __init__(self, db: "FakeSupabase", table: str):
        self.db, self.table = db, table
        self._op = "select"
        self._payload: Any = None
        self._eq: list[tuple[str, Any]] = []
        self._in: list[tuple[str, list]] = []
        self._is_null: list[str] = []
        self._limit: Optional[int] = None
        self._order: Optional[str] = None
        self._desc = False
        self._single = False
        self._count: Optional[str] = None
        self._on_conflict = ""
        self._ignore_dup = False

    def select(self, *_a, count: Optional[str] = None, **_k):
        self._op, self._count = "select", count
        return self

    def insert(self, payload):
        self._op, self._payload = "insert", payload
        return self

    def upsert(self, payload, on_conflict: str = "", ignore_duplicates: bool = False, **_k):
        self._op, self._payload = "upsert", payload
        self._on_conflict, self._ignore_dup = on_conflict, ignore_duplicates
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
        assert val == "null"
        self._is_null.append(col)
        return self

    def order(self, col, desc=False, **_k):
        self._order, self._desc = col, desc
        return self

    def limit(self, n):
        self._limit = n
        return self

    def maybe_single(self):
        self._single = True
        return self

    def _matches(self, row: dict) -> bool:
        return (all(row.get(c) == v for c, v in self._eq)
                and all(row.get(c) in vals for c, vals in self._in)
                and all(row.get(c) is None for c in self._is_null))

    def execute(self):
        rows = self.db.tables.setdefault(self.table, [])
        if self._op in ("insert", "upsert"):
            row = dict(self._payload)
            if self._op == "upsert" and self._on_conflict:
                key = self._on_conflict
                hit = next((r for r in rows if r.get(key) == row.get(key)), None)
                if hit is not None:
                    if self._ignore_dup:
                        return _Result([])
                    hit.update(row)
                    return _Result([dict(hit)])
            row = self.db.before_insert(self.table, row)
            rows.append(row)
            self.db.writes.append((self.table, "insert"))
            return _Result([dict(row)])

        matched = [r for r in rows if self._matches(r)]
        if self._op == "update":
            if self.table == "payment_transactions" and self._payload.get("status") == "paid":
                # 194 (A1): trg_payment_receipt_no numbers a row moved into
                # 'paid' only when COALESCE(provider, 'moyasar') = 'moyasar'.
                for r in matched:
                    if r.get("status") != "paid" and (r.get("provider") or "moyasar") == "moyasar":
                        self.db.receipt_numbers_burnt.append(r.get("payment_id"))
            for r in matched:
                r.update(self._payload)
            self.db.writes.append((self.table, "update"))
            return _Result([dict(r) for r in matched])

        if self._order:
            matched.sort(key=lambda r: str(r.get(self._order) or ""), reverse=self._desc)
        total = len(matched) if self._count == "exact" else None
        if self._limit is not None:
            matched = matched[: self._limit]
        if self._single:
            return _Result(dict(matched[0]) if matched else None, total)
        return _Result([dict(r) for r in matched], total)


class _Rpc:
    def __init__(self, data):
        self._data = data

    def execute(self):
        return _Result(self._data)


class FakeSupabase(PromoLadderModel):
    def __init__(self):
        yesterday = _iso(_now() - timedelta(days=1))
        self.tables: dict[str, list[dict]] = {
            "plans": [dict(p) for p in PLAN_ROWS],
            "users": [
                {"user_id": USER, "auth_id": AUTH_ID, "purchases_user_id": PURCHASES_ID,
                 "full_name_ar": "مستخدم",
                 "email": "buyer@example.com", "profession_group": "legal",
                 "profession_first_group": "legal"},
                {"user_id": OTHER_USER, "auth_id": str(uuid.uuid4()),
                 "purchases_user_id": str(uuid.uuid4()), "full_name_ar": "آخر",
                 "email": "other@example.com", "profession_group": "individual",
                 "profession_first_group": "individual"},
            ],
            "user_subscriptions": [],
            "payment_transactions": [],
            "audit_logs": [],
            "subscription_cancellations": [],
            "revenuecat_events": [],
            "store_crossover_refunds": [],
            "store_offer_batches": [
                {"id": i + 1, "store": s, "product_id": p, "offer_kind": k, "offer_ref": r,
                 "batch_id": b, "valid_from": yesterday, "valid_to": None}
                for i, (s, p, k, r, b) in enumerate(OFFER_SEED)
            ],
        }
        self.writes: list[tuple] = []
        self.calls: list[str] = []
        self.receipt_numbers_burnt: list[Any] = []
        # A live v2 ladder: 192 flipped, campaign on, Pro Tier 1 window open.
        self.campaign_enabled = True
        self.campaign_seat_limit = 100
        self.campaign_promo_days = 90
        self.campaign_row_present = True
        self.early_adopter_seats: list[dict] = []
        self.intro_offer_enabled = True
        self.intro_offer_ends_at = _now() + timedelta(days=60)
        self._init_promo_model()
        self.ladder_v2 = True

    # -- constraints ----------------------------------------------------
    def before_insert(self, table: str, row: dict) -> dict:
        rows = self.tables[table]
        if table == "payment_transactions":
            row.setdefault("payment_id", str(uuid.uuid4()))
            for k, v in TXN_DEFAULTS.items():
                row.setdefault(k, v)
            row.setdefault("created_at", _iso(_now()))
            store = row.get("provider") in ("apple", "google", "test_store")
            if store != (row.get("store_transaction_id") is not None):
                raise CheckViolation("payment_transactions_store_txn_check")
            if (row.get("initiated_by") == "renewal") != (row.get("period_start") is not None):
                raise CheckViolation("payment_transactions_renewal_period_check")
            if row.get("store_transaction_id") is not None and any(
                    r.get("provider") == row.get("provider")
                    and r.get("store_transaction_id") == row.get("store_transaction_id")
                    for r in rows):
                raise UniqueViolation("uniq_payment_store_txn")
        elif table == "store_crossover_refunds":
            row.setdefault("id", str(uuid.uuid4()))
            row.setdefault("decided_at", None)
            row.setdefault("reason", None)
            row.setdefault("provider_ref", None)
            if any(r.get("store_payment_id") == row.get("store_payment_id") for r in rows):
                raise UniqueViolation("store_crossover_refunds_store_payment_id_key")
        elif table == "revenuecat_events":
            row.setdefault("processed_at", None)
            row.setdefault("received_at", _iso(_now()))
            if any(r.get("event_id") == row.get("event_id") for r in rows):
                raise UniqueViolation("revenuecat_events_pkey")
        else:
            row.setdefault("id", str(uuid.uuid4()))
        return row

    def table(self, name: str) -> _Query:
        self._sync_promo_table(name)
        return _Query(self, name)

    # -- helpers for assertions -----------------------------------------
    def sub(self, user_id: str = USER) -> Optional[dict]:
        return next((s for s in self.tables["user_subscriptions"] if s.get("user_id") == user_id), None)

    def store_rows(self) -> list[dict]:
        return [r for r in self.tables["payment_transactions"] if r.get("provider") != "moyasar"]

    def live_seats(self, user_id: str = USER) -> list[dict]:
        return [s for s in self.early_adopter_seats
                if s.get("user_id") == user_id and not s.get("released_at")]

    # -- RPCs ------------------------------------------------------------
    def rpc(self, name: str, params: dict):
        self.calls.append(name)
        payment_id = params.get("p_payment_id")
        row = next((r for r in self.tables["payment_transactions"]
                    if r.get("payment_id") == payment_id), None)

        if name == "grant_store_plan":
            return _Rpc(self._grant_store_plan(params, row))
        if name == "grant_plan":
            return _Rpc(self._grant_plan(params, row))
        if name == "stamp_payment_prior_snapshot":
            prior = None
            current = self.sub(row.get("user_id")) if row else None
            if row is not None and not row.get("fulfilled_at") and current \
                    and current.get("plan_id") != row.get("plan_id"):
                prior = current.get("plan_id")
                row["prior_plan_id"] = prior
                row["prior_expires_at"] = current.get("expires_at")
            return _Rpc([{"prior_plan_id": prior}])
        if name == "stamp_usage_reset":
            current = self.sub(row.get("user_id")) if row else None
            if row is not None and row.get("paid_at") and current is not None:
                prev = current.get("usage_reset_at")
                if prev is None or row["paid_at"] > prev:
                    current["usage_reset_at"] = row["paid_at"]
            return _Rpc([{"action": "reset"}])
        if name == "promo_tier_used":
            return _Rpc(self._tier_used(params.get("p_user_id"), params.get("p_plan_id"),
                                        int(params.get("p_tier"))))
        if name == "claim_early_adopter_seat" and row is not None and row.get("livemode") is False:
            # 194: a non-live payment never takes a seat.
            return _Rpc([{"seat_id": None, "promo_ends_at": None, "over_capacity": False,
                          "action": "plan_not_eligible"}])
        answer = self.promo_rpc(name, params, row)
        if answer is not NOT_MINE:
            return _Rpc(answer)
        raise AssertionError(f"unexpected rpc {name}")

    def _upsert_sub(self, user_id: str, patch: dict) -> dict:
        subs = self.tables["user_subscriptions"]
        current = self.sub(user_id)
        if current is None:
            current = {"user_id": user_id}
            subs.append(current)
        current.update(patch)
        return current

    def _grant_store_plan(self, params: dict, row: Optional[dict]) -> list[dict]:
        """194 §6, in its check order (I4)."""
        source = params.get("p_source")
        if source not in ("apple", "google", "test_store"):
            raise RuntimeError("store_source_invalid")
        plan = self._plan(params.get("p_plan_id"))
        if plan is None:
            raise RuntimeError("plan_unknown")
        if row is None:
            raise RuntimeError("payment_not_found")
        if row.get("user_id") != params["p_user_id"] or row.get("plan_id") != params["p_plan_id"] \
                or row.get("provider") != source:
            raise RuntimeError("payment_mismatch")
        if row.get("status") != "paid":
            raise RuntimeError("payment_not_paid")
        current = self.sub(params["p_user_id"])
        if row.get("fulfilled_at"):
            return [{"plan_id": (current or {}).get("plan_id"), "name_ar": "x",
                     "expires_at": (current or {}).get("expires_at")}]
        expires = ps._parse_ts(params.get("p_expires_at"))
        if expires is None or expires <= _now() - timedelta(days=1):
            raise RuntimeError("store_expiry_invalid")
        started = _iso(_now())
        if current and current.get("plan_id") == params["p_plan_id"] and current.get("source") == source \
                and ps._parse_ts(current.get("expires_at")) and ps._parse_ts(current["expires_at"]) > _now() \
                and row.get("store_original_transaction_id") \
                and current.get("store_original_transaction_id") == row.get("store_original_transaction_id"):
            started = current.get("started_at")
        self._upsert_sub(params["p_user_id"], {
            "plan_id": params["p_plan_id"], "source": source, "started_at": started,
            "expires_at": _iso(expires), "redeemed_code": None,
            "store_product_id": row.get("store_product_id"),
            "store_original_transaction_id": row.get("store_original_transaction_id"),
            "store_billing_issue_at": None, "renewal_cancelled_at": None,
            "renewal_failed_count": 0,
        })
        row["fulfilled_at"] = _iso(_now())
        return [{"plan_id": params["p_plan_id"], "name_ar": plan["name_ar"],
                 "expires_at": _iso(expires)}]

    def _grant_plan(self, params: dict, row: Optional[dict]) -> list[dict]:
        """092: payment-backed, same-plan stacking, columns named (store cols untouched)."""
        plan = self._plan(params.get("p_plan_id"))
        if plan is None:
            raise RuntimeError("plan_unknown")
        if row is None:
            raise RuntimeError("payment_not_found")
        if row.get("user_id") != params["p_user_id"] or row.get("plan_id") != params["p_plan_id"]:
            raise RuntimeError("payment_mismatch")
        if row.get("status") != "paid":
            raise RuntimeError("payment_not_paid")
        current = self.sub(params["p_user_id"])
        if row.get("fulfilled_at"):
            return [{"plan_id": (current or {}).get("plan_id"), "name_ar": "x",
                     "expires_at": (current or {}).get("expires_at")}]
        days = int(plan["duration_days"])
        cur_exp = ps._parse_ts((current or {}).get("expires_at"))
        if current and current.get("plan_id") == params["p_plan_id"] and cur_exp and cur_exp > _now():
            new_exp = cur_exp + timedelta(days=days)
        else:
            new_exp = _now() + timedelta(days=days)
        self._upsert_sub(params["p_user_id"], {
            "plan_id": params["p_plan_id"], "source": params.get("p_source"),
            "started_at": _iso(_now()), "expires_at": _iso(new_exp), "redeemed_code": None,
        })
        row["fulfilled_at"] = _iso(_now())
        return [{"plan_id": params["p_plan_id"], "name_ar": plan["name_ar"],
                 "expires_at": _iso(new_exp)}]


# ---------------------------------------------------------------------------
# RevenueCat fixtures
# ---------------------------------------------------------------------------


class RestScript:
    """``revenuecat_client.get_subscriber`` stand-in: returns ``self.body`` and
    counts calls; ``self.error`` raises instead."""

    def __init__(self):
        self.body: dict = rest_body()
        self.calls: list[str] = []
        self.error: Optional[Exception] = None

    async def __call__(self, app_user_id: str) -> dict:
        self.calls.append(app_user_id)
        if self.error is not None:
            raise self.error
        return json.loads(json.dumps(self.body))


def rest_body(subscriptions: Optional[dict] = None, non_subscriptions: Optional[dict] = None) -> dict:
    return {"request_date": _z(_now()), "request_date_ms": _ms(_now()),
            "subscriber": {"entitlements": {}, "subscriptions": subscriptions or {},
                           "non_subscriptions": non_subscriptions or {},
                           "original_app_user_id": USER}}


def rest_sub(*, txn: str, purchased: datetime, expires: datetime, store: str = "app_store",
             period: str = "normal", sandbox: bool = False, refunded: Optional[datetime] = None,
             unsubscribed: Optional[datetime] = None, billing: Optional[datetime] = None,
             plan_identifier: Optional[str] = None) -> dict:
    entry = {
        "auto_resume_date": None,
        "billing_issues_detected_at": _z(billing) if billing else None,
        "expires_date": _z(expires),
        "grace_period_expires_date": None,
        "is_sandbox": sandbox,
        "original_purchase_date": _z(purchased),
        "ownership_type": "PURCHASED",
        "period_type": period,
        "purchase_date": _z(purchased),
        "refunded_at": _z(refunded) if refunded else None,
        "store": store,
        "store_transaction_id": txn,
        "unsubscribe_detected_at": _z(unsubscribed) if unsubscribed else None,
    }
    if plan_identifier:
        entry["product_plan_identifier"] = plan_identifier
    return entry


def rc_event(event_type: str, *, txn: Optional[str] = "1000001", otid: Optional[str] = None,
             product: str = "rayhan_pro_monthly", store: str = "APP_STORE",
             env: str = "PRODUCTION", period: str = "NORMAL", user: str = PURCHASES_ID,
             purchased: Optional[datetime] = None, expires: Optional[datetime] = None,
             price_local: Optional[float] = 94.9, currency: str = "SAR",
             price_usd: Optional[float] = 25.31, event_id: Optional[str] = None,
             **extra) -> dict:
    purchased = purchased or _now() - timedelta(minutes=1)
    expires = expires or purchased + timedelta(days=30)
    otid = otid or txn            # a first purchase's original id is its own id
    event = {
        "id": event_id or str(uuid.uuid4()),
        "type": event_type,
        "event_timestamp_ms": _ms(_now()),
        "app_id": "app_test",
        "app_user_id": user,
        "original_app_user_id": user,
        "aliases": [user],
        "product_id": product,
        "period_type": period,
        "purchased_at_ms": _ms(purchased),
        "expiration_at_ms": _ms(expires),
        "environment": env,
        "store": store,
        "transaction_id": txn,
        "original_transaction_id": otid,
        "price": price_usd,
        "price_in_purchased_currency": price_local,
        "currency": currency,
        "is_family_share": False,
        "country_code": "SA",
    }
    event.update(extra)
    return {"api_version": "1.0", "event": event}


class _Recorder:
    """Logfire stand-in: records (level, name, fields)."""

    def __init__(self):
        self.events: list[tuple[str, str, dict]] = []

    def _rec(self, level):
        def _f(name, **fields):
            self.events.append((level, name, fields))
        return _f

    def __getattr__(self, level):
        if level in ("info", "warning", "error", "warn"):
            return self._rec(level)
        raise AttributeError(level)

    def span(self, *_a, **_k):
        class _S:
            def __enter__(self_inner):
                return self_inner

            def __exit__(self_inner, *_):
                return None
        return _S()

    def names(self) -> list[str]:
        return [name for _lvl, name, _f in self.events]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("REVENUECAT_WEBHOOK_AUTH", WEBHOOK_AUTH)
    monkeypatch.setenv("REVENUECAT_SECRET_API_KEY", RC_KEY)
    monkeypatch.setenv("APP_IAP_ENABLED", "true")
    monkeypatch.delenv("REVENUECAT_WEBHOOK_HMAC_SECRET", raising=False)
    monkeypatch.delenv("IAP_TEST_USER_IDS", raising=False)
    monkeypatch.delenv("STORE_CROSSOVER_AUTO_REFUND", raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def db() -> FakeSupabase:
    return FakeSupabase()


@pytest.fixture
def rest(monkeypatch) -> RestScript:
    script = RestScript()
    monkeypatch.setattr(rc, "get_subscriber", script)
    return script


@pytest.fixture
def tel(monkeypatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr(sps, "_logfire", rec)
    return rec


def _set_env(monkeypatch, **values):
    for k, v in values.items():
        if v is None:
            monkeypatch.delenv(k, raising=False)
        else:
            monkeypatch.setenv(k, v)
    get_settings.cache_clear()


def webhook(db, body):
    return run(sps.handle_webhook(db, body))


def make_client(db) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(LunaHTTPException, luna_exception_handler)
    app.include_router(api.router, prefix="/api/v1/payments")
    app.dependency_overrides[get_supabase] = lambda: db
    return TestClient(app)


def apple_pro_offer_purchase(db, rest, *, txn="2000001", sandbox=False, env_name="PRODUCTION",
                             store="APP_STORE", rest_store="app_store"):
    """An Apple Pro Tier 1 intro (19.90 × 2) bought on rayhan_pro_monthly_offer."""
    purchased = _now() - timedelta(minutes=2)
    expires = purchased + timedelta(days=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn=txn, purchased=purchased, expires=expires, period="intro", sandbox=sandbox,
        store=rest_store)})
    body = rc_event("INITIAL_PURCHASE", txn=txn, otid=txn, product="rayhan_pro_monthly_offer",
                    period="INTRO", env=env_name, store=store, purchased=purchased,
                    expires=expires, price_local=19.9, price_usd=5.31)
    return webhook(db, body), expires


# ═══════════════════════════════════════════════════════════════════════════
# Settings (spec §2.1) — the alias trap
# ═══════════════════════════════════════════════════════════════════════════

IAP_FIELDS = ("APP_IAP_ENABLED", "REVENUECAT_WEBHOOK_AUTH", "REVENUECAT_WEBHOOK_HMAC_SECRET",
              "REVENUECAT_SECRET_API_KEY", "REVENUECAT_PROJECT_ID", "IAP_TEST_USER_IDS",
              "STORE_CROSSOVER_AUTO_REFUND", "APPLE_IAP_KEY_ID", "APPLE_IAP_ISSUER_ID",
              "APPLE_IAP_PRIVATE_KEY", "APPLE_BUNDLE_ID")


def test_settings_env_names_equal_field_names(monkeypatch):
    fields = Settings.model_fields
    for name in IAP_FIELDS:
        assert name in fields, name
        assert fields[name].alias is None and fields[name].validation_alias is None, name
    assert fields["APP_IAP_ENABLED"].default is False
    assert fields["STORE_CROSSOVER_AUTO_REFUND"].default is False
    assert fields["APPLE_BUNDLE_ID"].default == "com.rayhanai.app"
    monkeypatch.setenv("APP_IAP_ENABLED", "true")
    monkeypatch.setenv("IAP_TEST_USER_IDS", f" {USER.upper()} , ,{OTHER_USER}")
    s = Settings(SUPABASE_URL="https://x.supabase.co", SUPABASE_ANON_KEY="a",
                 SUPABASE_SERVICE_KEY="s", SUPABASE_JWT_SECRET="j", _env_file=None)
    assert s.APP_IAP_ENABLED is True
    assert s.iap_test_user_ids == frozenset({USER, OTHER_USER})


# ═══════════════════════════════════════════════════════════════════════════
# Webhook auth + routing
# ═══════════════════════════════════════════════════════════════════════════


def test_webhook_auth_missing_secret_is_503(env, db, rest):
    _set_env(env, REVENUECAT_WEBHOOK_AUTH=None)
    res = make_client(db).post("/api/v1/payments/revenuecat/webhook", json=rc_event("TEST"),
                               headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 503
    assert db.tables["revenuecat_events"] == []


@pytest.mark.parametrize("header", [None, b"", b"Bearer wrong", b"Bearer rc_whsec_test_",
                                    b"rc_whsec_test", "Bearer rc_whsec_tesť".encode("utf-8")])
def test_webhook_auth_wrong_is_401(env, db, rest, header):
    # Non-ASCII bytes too: a junk header must be a clean 401, never a 500.
    headers = {"Authorization": header} if header is not None else {}
    res = make_client(db).post("/api/v1/payments/revenuecat/webhook", json=rc_event("TEST"),
                               headers=headers)
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "AUTH_INVALID"
    assert db.tables["revenuecat_events"] == [] and rest.calls == []


def test_webhook_auth_right_is_200(env, db, rest):
    res = make_client(db).post("/api/v1/payments/revenuecat/webhook", json=rc_event("TEST"),
                               headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 200
    assert res.json()["outcome"] == "test"
    (ev,) = db.tables["revenuecat_events"]
    assert ev["processed_at"] and ev["outcome"] == "test" and rest.calls == []


def test_webhook_optional_hmac(env, db, rest):
    _set_env(env, REVENUECAT_WEBHOOK_HMAC_SECRET="hmac_secret")
    raw = json.dumps(rc_event("TEST")).encode()
    t = str(int(time.time()))
    good = hmac_module.new(b"hmac_secret", t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    client = make_client(db)
    headers = {"Authorization": WEBHOOK_AUTH, "Content-Type": "application/json"}
    bad = client.post("/api/v1/payments/revenuecat/webhook", content=raw,
                      headers={**headers, "X-RevenueCat-Webhook-Signature": f"t={t},v1={'0' * 64}"})
    assert bad.status_code == 401
    stale_t = str(int(time.time()) - 600)
    stale = hmac_module.new(b"hmac_secret", stale_t.encode() + b"." + raw, hashlib.sha256).hexdigest()
    old = client.post("/api/v1/payments/revenuecat/webhook", content=raw,
                      headers={**headers, "X-RevenueCat-Webhook-Signature": f"t={stale_t},v1={stale}"})
    assert old.status_code == 401
    ok = client.post("/api/v1/payments/revenuecat/webhook", content=raw,
                     headers={**headers, "X-RevenueCat-Webhook-Signature": f"t={t},v1={good}"})
    assert ok.status_code == 200


def test_webhook_checks_the_header_before_the_body_and_caps_the_size(env, db, rest, monkeypatch):
    """L1: no body is read for an unauthenticated caller, and an
    authenticated one over 64 KB is refused (413) — declared or streamed."""
    reads = []
    real_read = api._read_capped_body

    async def _spy(request):
        reads.append(1)
        return await real_read(request)

    monkeypatch.setattr(api, "_read_capped_body", _spy)
    client = make_client(db)
    big = b"{" + b" " * (70 * 1024) + b"}"
    res = client.post("/api/v1/payments/revenuecat/webhook", content=big,
                      headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"})
    assert res.status_code == 401 and reads == []

    res = client.post("/api/v1/payments/revenuecat/webhook", content=big,
                      headers={"Authorization": WEBHOOK_AUTH, "Content-Type": "application/json"})
    assert res.status_code == 413

    def _chunks():
        for _ in range(70):
            yield b" " * 1024

    res = client.post("/api/v1/payments/revenuecat/webhook", content=_chunks(),
                      headers={"Authorization": WEBHOOK_AUTH, "Content-Type": "application/json"})
    assert res.status_code == 413
    assert db.tables["revenuecat_events"] == []


def test_webhook_malformed_body_is_400(env, db, rest):
    client = make_client(db)
    res = client.post("/api/v1/payments/revenuecat/webhook", content=b"not json",
                      headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 400
    res = client.post("/api/v1/payments/revenuecat/webhook", json={"event": {"type": "TEST"}},
                      headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 400


def test_webhook_rest_outage_is_503_and_reprocessed(env, db, rest):
    rest.error = rc.RevenueCatUnavailable("HTTP 502")
    body = rc_event("INITIAL_PURCHASE")
    client = make_client(db)
    res = client.post("/api/v1/payments/revenuecat/webhook", json=body,
                      headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 503
    (ev,) = db.tables["revenuecat_events"]
    assert ev["processed_at"] is None and ev["outcome"].startswith("retry")
    assert db.store_rows() == []
    # RevenueCat redelivers the SAME event id: processed_at NULL ⇒ processed again.
    rest.error = None
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    res = client.post("/api/v1/payments/revenuecat/webhook", json=body,
                      headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 200 and "granted" in res.json()["outcome"]
    assert len(db.store_rows()) == 1 and db.tables["revenuecat_events"][0]["processed_at"]


def test_store_routes_resolve_to_this_router():
    """The new paths sit under /api/v1/payments next to payments.py's
    /{payment_id}/refund and /{payment_id}/consent templates: the FIRST route
    the real app matches must be ours."""
    from starlette.routing import Match

    from backend.app.main import create_app

    app = create_app()

    def first_match(method: str, path: str):
        scope = {"type": "http", "path": path, "method": method, "root_path": ""}
        for route in app.router.routes:
            match, _ = route.matches(scope)
            if match == Match.FULL:
                return route.endpoint
        return None

    assert first_match("POST", "/api/v1/payments/revenuecat/webhook") is api.revenuecat_webhook
    assert first_match("GET", "/api/v1/payments/app-offers") is api.app_offers
    assert first_match("POST", "/api/v1/payments/app-sync") is api.app_sync
    # …and payments.py's own routes still resolve to payments.py.
    from backend.app.api import payments as payments_api
    pid = str(uuid.uuid4())
    assert first_match("POST", f"/api/v1/payments/{pid}/refund") is payments_api.refund
    assert first_match("POST", "/api/v1/payments/webhook/moyasar") is payments_api.moyasar_webhook


class _ZsetRedis:
    """Just enough async Redis for the global limiter's pipeline."""

    def __init__(self):
        self.zsets: dict[str, dict[str, float]] = {}

    def pipeline(self):
        store, ops = self, []

        class _Pipe:
            def zremrangebyscore(self, key, lo, hi):
                ops.append(("zrem", key, lo, hi))
                return self

            def zadd(self, key, mapping):
                ops.append(("zadd", key, mapping))
                return self

            def zcard(self, key):
                ops.append(("zcard", key))
                return self

            def expire(self, key, seconds):
                ops.append(("expire", key))
                return self

            async def execute(self):
                out = []
                for op in ops:
                    bucket = store.zsets.setdefault(op[1], {})
                    if op[0] == "zrem":
                        for m in [m for m, s in bucket.items() if op[2] <= s <= op[3]]:
                            bucket.pop(m)
                        out.append(0)
                    elif op[0] == "zadd":
                        bucket.update(op[2])
                        out.append(1)
                    elif op[0] == "zcard":
                        out.append(len(bucket))
                    else:
                        out.append(True)
                return out

        return _Pipe()


def test_revenuecat_webhook_skips_the_global_per_ip_limiter():
    """The shared secret is the boundary; RevenueCat delivers from a few IPs.
    Exact path + POST only: the payments routes beside it stay metered."""
    from backend.app.middleware.rate_limit import (
        DEFAULT_RATE_LIMIT,
        SHARED_SECRET_WEBHOOK_PATHS,
        RateLimitMiddleware,
    )

    assert SHARED_SECRET_WEBHOOK_PATHS == frozenset({"/api/v1/payments/revenuecat/webhook"})
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)
    app.state.redis = _ZsetRedis()

    @app.post("/api/v1/payments/revenuecat/webhook")
    async def _hook():
        return {"ok": True}

    @app.get("/api/v1/payments/revenuecat/webhook")
    async def _hook_get():
        return {"ok": True}

    @app.post("/api/v1/payments/app-sync")
    async def _sync_route():
        return {"ok": True}

    client = TestClient(app)
    hook = [client.post("/api/v1/payments/revenuecat/webhook").status_code
            for _ in range(DEFAULT_RATE_LIMIT + 5)]
    assert set(hook) == {200}
    other = [client.post("/api/v1/payments/app-sync").status_code
             for _ in range(DEFAULT_RATE_LIMIT + 1)]
    assert other[-1] == 429
    gets = [client.get("/api/v1/payments/revenuecat/webhook").status_code
            for _ in range(DEFAULT_RATE_LIMIT + 1)]
    assert gets[-1] == 429


# ═══════════════════════════════════════════════════════════════════════════
# Dedupe + routing outcomes
# ═══════════════════════════════════════════════════════════════════════════


def test_duplicate_event_is_processed_once(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    body = rc_event("INITIAL_PURCHASE", purchased=purchased)
    first = webhook(db, body)
    second = webhook(db, body)
    assert first["status"] == "ok" and second == {"status": "duplicate",
                                                  "event_id": body["event"]["id"]}
    assert len(db.store_rows()) == 1 and len(rest.calls) == 1


def test_same_transaction_in_two_events_books_one_row(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    webhook(db, rc_event("INITIAL_PURCHASE", purchased=purchased))
    webhook(db, rc_event("INITIAL_PURCHASE", purchased=purchased))     # new event id, same txn
    assert len(db.store_rows()) == 1


def test_unknown_user_is_200_and_touches_nothing(env, db, rest):
    for user in ("$RCAnonymousID:abc", str(uuid.uuid4())):
        out = webhook(db, rc_event("INITIAL_PURCHASE", user=user))
        assert out["outcome"] == "unknown_user"
    assert rest.calls == [] and db.store_rows() == []


def test_user_resolved_only_by_the_opaque_purchases_id(env, db, rest):
    """M1: RevenueCat knows the user ONLY by users.purchases_user_id. The REST
    re-read uses that id, and the grant lands on the matching account."""
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    out = webhook(db, rc_event("INITIAL_PURCHASE", user=PURCHASES_ID, purchased=purchased))
    assert "granted" in out["outcome"]
    assert rest.calls == [PURCHASES_ID]
    assert db.sub()["plan_id"] == "pro" and db.store_rows()[0]["user_id"] == USER


@pytest.mark.parametrize("spoofed", [USER, AUTH_ID])
def test_user_id_and_auth_id_never_resolve(env, db, rest, spoofed):
    """M1: users.user_id is semi-public (unsubscribe links) and auth_id is in
    every JWT — someone who logs in to RevenueCat with either must never credit
    or damage that account."""
    out = webhook(db, rc_event("INITIAL_PURCHASE", user=spoofed))
    assert out["outcome"] == "unknown_user"
    body = rc_event("INITIAL_PURCHASE")
    body["event"].update({"app_user_id": "$RCAnonymousID:x", "original_app_user_id": spoofed,
                          "aliases": [spoofed, "$RCAnonymousID:x"]})
    assert webhook(db, body)["outcome"] == "unknown_user"
    assert rest.calls == [] and db.store_rows() == [] and db.sub() is None


def test_user_resolved_from_aliases(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    body = rc_event("INITIAL_PURCHASE", purchased=purchased)
    body["event"]["app_user_id"] = "$RCAnonymousID:x"
    body["event"]["original_app_user_id"] = "$RCAnonymousID:x"
    body["event"]["aliases"] = ["$RCAnonymousID:x", PURCHASES_ID]
    assert "granted" in webhook(db, body)["outcome"]
    assert rest.calls == [PURCHASES_ID]


def test_unknown_product_is_200_with_a_warning(env, db, rest, tel):
    out = webhook(db, rc_event("INITIAL_PURCHASE", product="rayhan_gold_yearly"))
    assert out["outcome"] == "unknown_product"
    assert "store.unknown_product" in tel.names()
    assert rest.calls == [] and db.store_rows() == []


@pytest.mark.parametrize("store", ["AMAZON", "STRIPE", "PROMOTIONAL", "RC_BILLING", None])
def test_unknown_store_is_ignored(env, db, rest, store):
    out = webhook(db, rc_event("INITIAL_PURCHASE", store=store))
    assert out["outcome"] == "ignored_store"
    assert rest.calls == [] and db.store_rows() == []


def test_noop_event_types_change_nothing(env, db, rest, tel):
    for event_type in ("TRANSFER", "SUBSCRIPTION_PAUSED",
                       "TEMPORARY_ENTITLEMENT_GRANT", "SUBSCRIPTION_EXTENDED"):
        assert webhook(db, rc_event(event_type))["outcome"] == "no_action"
    assert rest.calls == [] and db.store_rows() == [] and db.sub() is None
    assert "store.transfer" in tel.names()


def test_test_store_only_for_allowlisted_users(env, db, rest):
    out, _ = apple_pro_offer_purchase(db, rest, store="TEST_STORE", env_name="SANDBOX",
                                      rest_store="test_store")
    assert out["outcome"] == "sandbox_ignored" and db.store_rows() == []
    assert rest.calls == []

    _set_env(env, IAP_TEST_USER_IDS=f"{OTHER_USER},{USER}")
    out, expires = apple_pro_offer_purchase(db, rest, txn="2000002", store="TEST_STORE",
                                            env_name="SANDBOX", rest_store="test_store")
    assert "granted" in out["outcome"]
    (row,) = db.store_rows()
    assert row["provider"] == "test_store" and row["livemode"] is False
    sub = db.sub()
    assert sub["source"] == "test_store" and sub["plan_id"] == "pro"
    assert db.live_seats() == []                   # never a seat for a Test Store sale


# ═══════════════════════════════════════════════════════════════════════════
# Purchases
# ═══════════════════════════════════════════════════════════════════════════


def test_initial_purchase_intro_books_grants_and_seats_in_the_mapped_batch(env, db, rest, tel):
    out, expires = apple_pro_offer_purchase(db, rest)
    assert "granted" in out["outcome"] and "seat_claimed" in out["outcome"]
    (row,) = db.store_rows()
    assert row["provider"] == "apple" and row["status"] == "paid" and row["livemode"] is True
    assert row["amount_sar"] == "19.90" and row["currency"] == "SAR"
    assert row["store_transaction_id"] == "2000001"
    assert row["store_original_transaction_id"] == "2000001"
    assert row["store_product_id"] == "rayhan_pro_monthly_offer"
    assert row["store_offer_ref"] == "intro" and row["store_period_type"] == "INTRO"
    assert row["store_currency"] == "SAR" and Decimal(row["store_price_local"]) == Decimal("19.9")
    assert row["initiated_by"] == "user" and row["period_start"] is None
    assert row["promo_batch_id"] == "pro_t1_a"
    assert row["intro_offer_terms"] == {"offer_sar": "19.90", "offer_months": 2, "store": True}
    assert row["fulfilled_at"]
    # never a receipt, never a VAT split
    assert db.receipt_numbers_burnt == []
    assert row.get("vat_amount_sar") is None and row.get("receipt_no") is None
    raw = json.dumps(row["raw_payload"])
    assert "receipt" not in raw and "buyer@example.com" not in raw
    # L3: Apple / Google are merchant of record — no name / email snapshot
    assert "customer_email_snapshot" not in row and "customer_name_snapshot" not in row
    assert "buyer@example.com" not in json.dumps(row, default=str)
    # the grant: the STORE's expiry, the chain on the subscription
    sub = db.sub()
    assert sub["plan_id"] == "pro" and sub["source"] == "apple"
    assert abs(ps._parse_ts(sub["expires_at"]) - expires.replace(microsecond=0)) < timedelta(seconds=2)
    assert sub["store_product_id"] == "rayhan_pro_monthly_offer"
    assert sub["store_original_transaction_id"] == "2000001"
    assert sub["usage_reset_at"] == row["paid_at"]
    # the seat, in the batch the store offer sells
    (seat,) = db.live_seats()
    assert seat["batch_id"] == "pro_t1_a" and seat["payment_id"] == row["payment_id"]
    assert seat["price_sar"] == "19.90"
    # call order: snapshot → grant → usage reset → claim
    order = [c for c in db.calls if c in ("stamp_payment_prior_snapshot", "grant_store_plan",
                                          "stamp_usage_reset", "claim_early_adopter_seat")]
    assert order == ["stamp_payment_prior_snapshot", "grant_store_plan", "stamp_usage_reset",
                     "claim_early_adopter_seat"]
    (ev,) = db.tables["revenuecat_events"]
    assert ev["user_id"] == USER and ev["payment_id"] == row["payment_id"] and ev["processed_at"]
    assert "store.offer_ineligible" not in tel.names()


def test_usd_price_is_booked_at_the_peg(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))})
    webhook(db, rc_event("INITIAL_PURCHASE", purchased=purchased, price_local=24.99,
                         currency="USD", price_usd=24.99))
    (row,) = db.store_rows()
    assert row["amount_sar"] == "93.71"            # 24.99 × 3.75 = 93.7125 → half-up
    assert row["store_currency"] == "USD"


def test_renewal_books_a_new_row_moves_expiry_no_new_seat(env, db, rest):
    _, first_expiry = apple_pro_offer_purchase(db, rest)
    seats_before = [dict(s) for s in db.early_adopter_seats]
    renewed_at = first_expiry - timedelta(hours=1)
    new_expiry = first_expiry + timedelta(days=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000002", purchased=renewed_at, expires=new_expiry, period="intro")})
    out = webhook(db, rc_event("RENEWAL", txn="2000002", otid="2000001",
                               product="rayhan_pro_monthly_offer", period="INTRO",
                               purchased=renewed_at, expires=new_expiry, price_local=19.9))
    assert "renewed" in out["outcome"]
    rows = sorted(db.store_rows(), key=lambda r: r["paid_at"])
    assert len(rows) == 2
    renewal = rows[1]
    assert renewal["initiated_by"] == "renewal"
    assert ps._parse_ts(renewal["period_start"]) == renewal_at_seconds(renewed_at)
    assert renewal["promo_batch_id"] is None       # renewals never stamp / claim (web parity)
    assert abs(ps._parse_ts(db.sub()["expires_at"]) - new_expiry.replace(microsecond=0)) < timedelta(seconds=2)
    assert db.early_adopter_seats == seats_before   # no new seat
    assert db.receipt_numbers_burnt == []


def renewal_at_seconds(dt: datetime) -> datetime:
    return datetime.fromtimestamp(_ms(dt) / 1000.0, tz=timezone.utc)


def test_sandbox_purchase_is_ignored_outside_the_nonlive_allowlist(env, db, rest, tel):
    """M2: TestFlight / App Review / license-tester sales move no money and
    must not grant real production plans."""
    out, _ = apple_pro_offer_purchase(db, rest, sandbox=True, env_name="SANDBOX")
    assert out["outcome"] == "sandbox_ignored"
    assert rest.calls == [] and db.store_rows() == [] and db.sub() is None
    # …and app-sync skips the same sandbox entry for the same reason
    assert "sandbox_ignored" in run(sps.reconcile(db, user_id=USER, subscriber=rest.body,
                                                  via="app_sync"))["actions"]
    assert db.store_rows() == [] and db.sub() is None


def test_sandbox_purchase_grants_without_a_seat_for_the_allowlist(env, db, rest):
    _set_env(env, IAP_TEST_USER_IDS=USER)
    out, _ = apple_pro_offer_purchase(db, rest, sandbox=True, env_name="SANDBOX")
    assert "granted" in out["outcome"]
    (row,) = db.store_rows()
    assert row["livemode"] is False
    assert row["promo_batch_id"] == "pro_t1_a"     # mapped for QA visibility…
    assert db.live_seats() == []                   # …but a non-live sale never takes a seat
    assert db.sub()["plan_id"] == "pro"


def test_ineligible_offer_grants_without_a_seat_and_alerts(env, db, rest, tel):
    # This user already used Pro Tier 1 (a released pro_t1_a seat from a web purchase).
    web = {"payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
           "amount_sar": "19.90", "status": "paid", "provider": "moyasar"}
    db.tables["payment_transactions"].append(web)
    db.early_adopter_seats.append({
        "seat_id": str(uuid.uuid4()), "user_id": USER, "payment_id": web["payment_id"],
        "claimed_at": _iso(_now() - timedelta(days=90)),
        "promo_ends_at": _iso(_now() - timedelta(days=30)),
        "released_at": _iso(_now() - timedelta(days=40)), "release_reason": "cancelled",
        "over_capacity": False, "batch_id": "pro_t1_a", "plan_id": "pro",
        "price_tier": 1, "price_sar": "19.90"})
    out, _ = apple_pro_offer_purchase(db, rest)
    assert "granted" in out["outcome"] and "offer_ineligible" in out["outcome"]
    row = db.store_rows()[0]
    assert row["intro_offer_terms"]["offer_ineligible"] is True
    assert db.live_seats() == [] and "claim_early_adopter_seat" not in db.calls
    assert db.sub()["plan_id"] == "pro"            # they paid: the plan stands
    warn = [f for lvl, name, f in tel.events if name == "store.offer_ineligible"]
    # M3: ERROR, ids only — an alert keys on it
    assert warn and warn[0]["payment_id"] == row["payment_id"]
    assert lvl_of(tel, "store.offer_ineligible") == "error"
    assert set(warn[0]) <= {"payment_id", "user_id", "batch_id", "provider"}
    # a retry must not suddenly seat it
    webhook(db, rc_event("INITIAL_PURCHASE", txn="2000001", product="rayhan_pro_monthly_offer",
                         period="INTRO", price_local=19.9))
    assert db.live_seats() == []


def lvl_of(tel: _Recorder, name: str) -> Optional[str]:
    return next((lvl for lvl, n, _f in tel.events if n == name), None)


def test_google_developer_offer_maps_by_offer_id(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    expires = purchased + timedelta(days=30)
    rest.body = rest_body({"pro": rest_sub(txn="GPA.1111-2222-3333-44444", store="play_store",
                                           purchased=purchased, expires=expires, period="intro",
                                           plan_identifier="monthly")})
    out = webhook(db, rc_event("INITIAL_PURCHASE", txn="GPA.1111-2222-3333-44444",
                               otid="GPA.1111-2222-3333-44444", product="pro:monthly",
                               store="PLAY_STORE", period="INTRO", purchased=purchased,
                               expires=expires, price_local=19.9,
                               offer_code="monthly:pro-t1-a"))
    assert "seat_claimed" in out["outcome"]
    (row,) = db.store_rows()
    assert row["store_product_id"] == "pro:monthly" and row["promo_batch_id"] == "pro_t1_a"
    assert row["store_offer_ref"] == "pro-t1-a"
    assert db.sub()["source"] == "google" and db.live_seats()[0]["batch_id"] == "pro_t1_a"


def test_apple_promotional_without_an_offer_id_uses_the_quote(env, db, rest):
    """Two live promotional offers on rayhan_max_monthly and no id in the event:
    the batch the backend quoted this user (taken before the grant) wins."""
    purchased = _now() - timedelta(minutes=1)
    expires = purchased + timedelta(days=30)
    # Max Tier 1 is used → the quote is max_t2_a.
    db.early_adopter_seats.append({
        "seat_id": str(uuid.uuid4()), "user_id": USER, "payment_id": None,
        "claimed_at": _iso(_now() - timedelta(days=200)),
        "promo_ends_at": _iso(_now() - timedelta(days=80)),
        "released_at": _iso(_now() - timedelta(days=90)), "release_reason": "cancelled",
        "over_capacity": False, "batch_id": "max_t1_a", "plan_id": "max",
        "price_tier": 1, "price_sar": "149.90"})
    rest.body = rest_body({"rayhan_max_monthly": rest_sub(
        txn="3000001", purchased=purchased, expires=expires, period="promotional")})
    webhook(db, rc_event("INITIAL_PURCHASE", txn="3000001", otid="3000001",
                         product="rayhan_max_monthly", period="PROMOTIONAL",
                         purchased=purchased, expires=expires, price_local=189.9))
    (row,) = db.store_rows()
    assert row["promo_batch_id"] == "max_t2_a" and row["store_offer_ref"] == "max_t2_a"
    assert db.live_seats()[0]["batch_id"] == "max_t2_a"


def test_late_webhook_maps_to_the_batch_on_sale_at_purchase_time(env, db, rest):
    """Rollover (O4): pro_t1_a's rows retired an hour ago, pro_t1_b live now. A
    purchase made before the rollover still maps to pro_t1_a."""
    rollover = _now() - timedelta(hours=1)
    for r in db.tables["store_offer_batches"]:
        if r["batch_id"] == "pro_t1_a" and r["store"] == "apple":
            r["valid_to"] = _iso(rollover)
    db.tables["store_offer_batches"].append(
        {"id": 99, "store": "apple", "product_id": "rayhan_pro_monthly_offer",
         "offer_kind": "intro", "offer_ref": "intro", "batch_id": "pro_t1_b",
         "valid_from": _iso(rollover), "valid_to": None})
    purchased = _now() - timedelta(hours=2)
    expires = purchased + timedelta(days=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro")})
    webhook(db, rc_event("INITIAL_PURCHASE", txn="2000001", product="rayhan_pro_monthly_offer",
                         period="INTRO", purchased=purchased, expires=expires, price_local=19.9))
    assert db.store_rows()[0]["promo_batch_id"] == "pro_t1_a"


def test_basic_non_renewing_purchase_uses_grant_plan_with_the_store_source(env, db, rest):
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body(non_subscriptions={"rayhan_basic_7d": [
        {"id": "rc_internal_1", "is_sandbox": False, "purchase_date": _z(purchased),
         "store": "app_store"}]})
    out = webhook(db, rc_event("NON_RENEWING_PURCHASE", txn="5000001", otid="5000001",
                               product="rayhan_basic_7d", purchased=purchased,
                               price_local=39.9, expiration_at_ms=None))
    assert "granted" in out["outcome"]
    rows = db.store_rows()
    assert len(rows) == 1                           # REST's own id never books a second row
    assert rows[0]["amount_sar"] == "39.90" and rows[0]["promo_batch_id"] is None
    assert "grant_plan" in db.calls and "grant_store_plan" not in db.calls
    sub = db.sub()
    assert sub["plan_id"] == "basic" and sub["source"] == "apple"
    assert sub["store_product_id"] == "rayhan_basic_7d"
    assert ps._parse_ts(sub["expires_at"]) > _now() + timedelta(days=6)
    assert db.live_seats() == []


def test_store_purchase_never_downgrades_a_running_higher_plan(env, db, rest, tel):
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "max", "source": "apple",
        "expires_at": _iso(_now() + timedelta(days=20)), "store_product_id": "rayhan_max_monthly",
        "store_original_transaction_id": "9000001", "renewal_cancelled_at": None})
    purchased = _now() - timedelta(minutes=1)
    rest.body = rest_body({
        "rayhan_pro_monthly": rest_sub(txn="1000009", purchased=purchased,
                                       expires=purchased + timedelta(days=30)),
        "rayhan_max_monthly": rest_sub(txn="9000002", purchased=_now() - timedelta(days=10),
                                       expires=_now() + timedelta(days=20))})
    out = webhook(db, rc_event("RENEWAL", txn="1000009", otid="1000001", purchased=purchased))
    assert "lower_than_running" in out["outcome"]
    assert db.sub()["plan_id"] == "max"
    pro_row = next(r for r in db.store_rows() if r["store_transaction_id"] == "1000009")
    assert pro_row["fulfilled_at"] is None and "store.grant_deferred" in tel.names()


# ═══════════════════════════════════════════════════════════════════════════
# Cancellation, refund, expiration, billing issue
# ═══════════════════════════════════════════════════════════════════════════


def test_refund_marks_refunded_ends_the_plan_and_releases_the_seat(env, db, rest):
    _, expires = apple_pro_offer_purchase(db, rest)
    assert len(db.live_seats()) == 1
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro",
        refunded=_now())})
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               period="INTRO", purchased=purchased, expires=expires,
                               price_local=-19.9, price_usd=-5.31,
                               cancel_reason="CUSTOMER_SUPPORT"))
    assert "refunded" in out["outcome"]
    (row,) = db.store_rows()
    assert row["status"] == "refunded" and row["refunded_amount_sar"] == "19.90" and row["revoked_at"]
    assert ps._parse_ts(db.sub()["expires_at"]) <= _now()
    assert db.live_seats() == []
    released = [s for s in db.early_adopter_seats if s["payment_id"] == row["payment_id"]]
    assert released[0]["release_reason"] == "refund"
    # pricing v2 §1.4-7: a refunded purchase never used its tier
    assert db._tier_used(USER, "pro", 1) is False
    assert db.receipt_numbers_burnt == []
    # a redelivery changes nothing
    webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                         price_local=-19.9, cancel_reason="CUSTOMER_SUPPORT"))
    assert [s["release_reason"] for s in db.early_adopter_seats] == ["refund"]


def test_refund_without_rest_confirmation_changes_nothing(env, db, rest, tel):
    """M4: a refund hint REST does not (yet) confirm moves no state. 200, so
    RevenueCat stops; the next reconcile applies it once REST shows it."""
    _, expires = apple_pro_offer_purchase(db, rest)
    before = (dict(db.store_rows()[0]), dict(db.sub()), [dict(x) for x in db.early_adopter_seats])
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               price_local=-19.9, price_usd=-5.31,
                               cancel_reason="CUSTOMER_SUPPORT"))
    assert out["status"] == "ok" and out["outcome"] == "refund_unconfirmed"
    assert (db.store_rows()[0], db.sub(), db.early_adopter_seats) == before
    assert lvl_of(tel, "store.refund_unconfirmed") == "warning"
    # REST catches up → the next reconcile (here app-sync's) applies it
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro", refunded=_now())})
    run(sps.reconcile(db, user_id=USER, subscriber=rest.body, via="app_sync"))
    assert db.store_rows()[0]["status"] == "refunded"
    assert ps._parse_ts(db.sub()["expires_at"]) <= _now()


def test_refund_reversed_regrants_from_rest(env, db, rest, tel):
    """M4: REFUND_REVERSED (App Store) runs the ordinary reconcile — REST shows
    the product active again, so the row is paid again and the plan re-granted."""
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro", refunded=_now())})
    webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                         price_local=-19.9, cancel_reason="CUSTOMER_SUPPORT"))
    assert db.store_rows()[0]["status"] == "refunded"
    assert ps._parse_ts(db.sub()["expires_at"]) <= _now()

    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro")})
    out = webhook(db, rc_event("REFUND_REVERSED", txn="2000001", product="rayhan_pro_monthly_offer"))
    assert "refund_reversed" in out["outcome"] and "granted" in out["outcome"]
    (row,) = db.store_rows()
    assert row["status"] == "paid" and row["refunded_amount_sar"] is None and row["revoked_at"] is None
    assert row["fulfilled_at"]
    sub = db.sub()
    assert sub["plan_id"] == "pro" and sub["source"] == "apple"
    assert abs(ps._parse_ts(sub["expires_at"]) - expires.replace(microsecond=0)) < timedelta(seconds=2)
    assert db.receipt_numbers_burnt == []          # 194 A1: store rows take no receipt number
    assert lvl_of(tel, "store.refund_reversed") == "warning"


def _basic_purchase(db, rest, *, refunded: Optional[datetime] = None):
    purchased = _now() - timedelta(minutes=5)
    rest.body = rest_body(non_subscriptions={"rayhan_basic_7d": [
        {"id": "rc_internal_1", "is_sandbox": False, "purchase_date": _z(purchased),
         "store": "app_store", "refunded_at": _z(refunded) if refunded else None}]})
    webhook(db, rc_event("NON_RENEWING_PURCHASE", txn="5000001", product="rayhan_basic_7d",
                         purchased=purchased, price_local=39.9, expiration_at_ms=None))
    return purchased


def test_basic_refund_needs_the_non_subscriptions_refunded_at(env, db, rest):
    """L5: a Basic refund is confirmed by `refunded_at` on its
    non_subscriptions purchase — without it, nothing changes."""
    purchased = _basic_purchase(db, rest)
    assert db.sub()["plan_id"] == "basic"
    cancel = dict(txn="5000001", product="rayhan_basic_7d", purchased=purchased,
                  price_local=-39.9, cancel_reason="CUSTOMER_SUPPORT")
    assert webhook(db, rc_event("CANCELLATION", **cancel))["outcome"] == "refund_unconfirmed"
    assert db.store_rows()[0]["status"] == "paid"

    rest.body["subscriber"]["non_subscriptions"]["rayhan_basic_7d"][0]["refunded_at"] = _z(_now())
    out = webhook(db, rc_event("CANCELLATION", **cancel))
    assert "refunded" in out["outcome"]
    (row,) = db.store_rows()
    assert row["status"] == "refunded" and row["refunded_amount_sar"] == "39.90"
    assert ps._parse_ts(db.sub()["expires_at"]) <= _now()


def test_auto_renew_off_releases_cancelled_and_uncancellation_restores(env, db, rest):
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    off_at = _now() - timedelta(seconds=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro",
        unsubscribed=off_at)})
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               cancel_reason="UNSUBSCRIBE", purchased=purchased, expires=expires))
    assert "renewal_cancelled" in out["outcome"]
    sub = db.sub()
    assert sub["renewal_cancelled_at"] and ps._parse_ts(sub["expires_at"]) > _now()   # access stays
    assert db.live_seats() == []
    assert db.early_adopter_seats[0]["release_reason"] == "cancelled"
    assert db.store_rows()[0]["status"] == "paid"

    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro")})
    out = webhook(db, rc_event("UNCANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               purchased=purchased, expires=expires))
    assert "renewal_restored" in out["outcome"]
    assert db.sub()["renewal_cancelled_at"] is None
    (seat,) = db.live_seats()
    assert seat["batch_id"] == "pro_t1_a"


def test_out_of_order_cancellation_after_uncancellation_follows_rest(env, db, rest):
    """A stale CANCELLATION delivered after the UNCANCELLATION: REST says
    auto-renew is ON, so nothing is cancelled (research §D4: no order)."""
    _, expires = apple_pro_offer_purchase(db, rest)
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               cancel_reason="UNSUBSCRIBE"))
    assert "renewal_cancelled" not in out["outcome"]
    assert db.sub()["renewal_cancelled_at"] is None and len(db.live_seats()) == 1


def test_billing_error_cancellation_is_not_an_opt_out(env, db, rest):
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro",
        unsubscribed=_now(), billing=_now())})
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               cancel_reason="BILLING_ERROR"))
    assert "renewal_cancelled" not in out["outcome"] and "billing_issue" in out["outcome"]
    assert db.sub()["renewal_cancelled_at"] is None and len(db.live_seats()) == 1


def test_billing_issue_sets_the_flag_and_a_renewal_clears_it(env, db, rest):
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro", billing=_now())})
    out = webhook(db, rc_event("BILLING_ISSUE", txn="2000001", product="rayhan_pro_monthly_offer"))
    assert "billing_issue" in out["outcome"]
    assert db.sub()["store_billing_issue_at"]
    state = run(sps.subscription_service.get_subscription(db, USER))
    assert state["store_billing_issue"] is True and state["managed_by"] == "apple"

    renewed_at = expires - timedelta(hours=1)
    new_expiry = expires + timedelta(days=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000002", purchased=renewed_at, expires=new_expiry)})
    webhook(db, rc_event("RENEWAL", txn="2000002", otid="2000001",
                         product="rayhan_pro_monthly_offer", purchased=renewed_at,
                         expires=new_expiry))
    assert db.sub()["store_billing_issue_at"] is None


def test_expiration_shortens_only_the_matching_chain(env, db, rest):
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    ended = _now() - timedelta(minutes=5)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=ended, period="intro")})
    out = webhook(db, rc_event("EXPIRATION", txn="2000001", product="rayhan_pro_monthly_offer",
                               expiration_reason="UNSUBSCRIBE"))
    assert "expired" in out["outcome"]
    assert ps._parse_ts(db.sub()["expires_at"]) <= _now()

    # A stale chain (the user since bought on the WEB): an EXPIRATION for the
    # old store chain must not touch the web plan.
    web_expiry = _iso(_now() + timedelta(days=25))
    db.sub().update({"plan_id": "pro", "source": "payment", "expires_at": web_expiry})
    webhook(db, rc_event("EXPIRATION", txn="2000001", product="rayhan_pro_monthly_offer"))
    assert db.sub()["expires_at"] == web_expiry


def test_state_event_for_another_chain_changes_nothing(env, db, rest):
    """194: grant_plan never clears the store columns, so every handler matches
    source + plan + chain. A CANCELLATION naming another original transaction
    must not cancel the running chain."""
    _, expires = apple_pro_offer_purchase(db, rest)
    purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro",
        unsubscribed=_now())})
    out = webhook(db, rc_event("CANCELLATION", txn="2000001", otid="OTHER-CHAIN",
                               product="rayhan_pro_monthly_offer", cancel_reason="UNSUBSCRIBE"))
    assert "renewal_cancelled" not in out["outcome"]
    assert db.sub()["renewal_cancelled_at"] is None and len(db.live_seats()) == 1


# ═══════════════════════════════════════════════════════════════════════════
# B5 — web → app crossover
# ═══════════════════════════════════════════════════════════════════════════


def _web_pro(db, days_left: float = 15.0) -> dict:
    web = {"payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
           "amount_sar": "94.90", "currency": "SAR", "status": "paid", "provider": "moyasar",
           "provider_ref": str(uuid.uuid4()),
           "paid_at": _iso(_now() - timedelta(days=30 - days_left)),
           "fulfilled_at": _iso(_now() - timedelta(days=30 - days_left)), "revoked_at": None,
           "refunded_amount_sar": None, "livemode": True}
    db.tables["payment_transactions"].append(web)
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "payment",
        "started_at": web["paid_at"], "expires_at": _iso(_now() + timedelta(days=days_left)),
        "renewal_cancelled_at": None})
    return web


def _apple_max_purchase(db, rest, *, txn="7000001", sandbox=False):
    purchased = _now() - timedelta(minutes=1)
    expires = purchased + timedelta(days=30)
    rest.body = rest_body({"rayhan_max_monthly": rest_sub(
        txn=txn, purchased=purchased, expires=expires, period="intro", sandbox=sandbox)})
    return webhook(db, rc_event("INITIAL_PURCHASE", txn=txn, otid=txn, product="rayhan_max_monthly",
                                period="INTRO", purchased=purchased, expires=expires,
                                price_local=149.9, env="SANDBOX" if sandbox else "PRODUCTION"))


def _web_payment(db, *, paid_days_ago: float, amount: str = "94.90") -> dict:
    web = {"payment_id": str(uuid.uuid4()), "user_id": USER, "plan_id": "pro",
           "amount_sar": amount, "currency": "SAR", "status": "paid", "provider": "moyasar",
           "provider_ref": str(uuid.uuid4()),
           "paid_at": _iso(_now() - timedelta(days=paid_days_ago)),
           "fulfilled_at": _iso(_now() - timedelta(days=paid_days_ago)), "revoked_at": None,
           "refunded_amount_sar": None, "livemode": True}
    db.tables["payment_transactions"].append(web)
    return web


def test_crossover_records_a_pending_refund_without_the_flag(env, db, rest, monkeypatch, tel):
    web = _web_pro(db)
    calls = []

    async def _refund(ref, halalas):
        calls.append((ref, halalas))
        return {"id": ref}

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    out = _apple_max_purchase(db, rest)
    assert "crossover_recorded" in out["outcome"]
    (cx,) = db.tables["store_crossover_refunds"]
    store_row = db.store_rows()[0]
    assert cx["status"] == "pending" and cx["store_payment_id"] == store_row["payment_id"]
    assert cx["web_payment_id"] == web["payment_id"] and cx["user_id"] == USER
    # ≈ 15/30 × 94.90 of the cash actually paid
    assert Decimal("47.40") <= Decimal(cx["amount_sar"]) <= Decimal("47.45")
    assert cx["reason"] == f"split:{web['payment_id']}={cx['amount_sar']}"
    assert calls == []                              # no Moyasar call without the flag
    # M5: money owed to a customer while pending → WARNING
    assert lvl_of(tel, "store.crossover_refund") == "warning"
    sub = db.sub()
    assert sub["plan_id"] == "max" and sub["source"] == "apple"    # renewal can no longer fire
    assert db.tables["payment_transactions"][0]["status"] == "paid"


def test_crossover_refunds_through_moyasar_only_with_the_flag(env, db, rest, monkeypatch):
    _set_env(env, STORE_CROSSOVER_AUTO_REFUND="true")
    web = _web_pro(db)
    calls = []

    async def _refund(ref, halalas):
        calls.append((ref, halalas))
        return {"id": ref, "status": "refunded"}

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    out = _apple_max_purchase(db, rest)
    assert "crossover_refunded" in out["outcome"]
    (cx,) = db.tables["store_crossover_refunds"]
    assert cx["status"] == "refunded" and cx["decided_at"] and cx["provider_ref"] == web["provider_ref"]
    assert calls == [(web["provider_ref"], ps.to_halalas(cx["amount_sar"]))]
    # redelivery / app-sync: never a second refund
    _apple_max_purchase(db, rest)
    run(sps.reconcile(db, user_id=USER, subscriber=rest.body, via="app_sync"))
    assert len(calls) == 1 and len(db.tables["store_crossover_refunds"]) == 1


def test_crossover_covers_the_whole_stacked_web_term(env, db, rest, monkeypatch):
    """M5: two stacked web Pro purchases leave 45 days. The unused value is the
    newest payment in full (its 30 days are all ahead) + half the older one —
    no one-period clamp — and each part is refunded against its own payment."""
    _set_env(env, STORE_CROSSOVER_AUTO_REFUND="true")
    older = _web_payment(db, paid_days_ago=15)      # funds [now-15d, now+15d)
    newer = _web_payment(db, paid_days_ago=1)       # stacked: funds [now+15d, now+45d)
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "payment", "started_at": older["paid_at"],
        "expires_at": _iso(_now() + timedelta(days=45)), "renewal_cancelled_at": None})
    calls = []

    async def _refund(ref, halalas):
        calls.append((ref, halalas))
        return {"id": ref}

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    _apple_max_purchase(db, rest)
    (cx,) = db.tables["store_crossover_refunds"]
    assert Decimal("142.30") <= Decimal(cx["amount_sar"]) <= Decimal("142.35")
    assert Decimal(cx["amount_sar"]) <= Decimal("189.80")      # never more than was paid
    assert cx["status"] == "refunded" and cx["web_payment_id"] == newer["payment_id"]
    by_ref = dict(calls)
    assert by_ref[newer["provider_ref"]] == 9490
    assert 4740 <= by_ref[older["provider_ref"]] <= 4745
    assert sum(by_ref.values()) == ps.to_halalas(cx["amount_sar"])


def test_crossover_ignores_payments_of_an_earlier_term(env, db, rest):
    """A web Pro bought months ago (an earlier, lapsed term) funded nothing of
    the running one, and a code grant's window is owed nothing."""
    _web_payment(db, paid_days_ago=200)
    web = _web_pro(db, days_left=10)
    _apple_max_purchase(db, rest)
    (cx,) = db.tables["store_crossover_refunds"]
    assert cx["web_payment_id"] == web["payment_id"]
    assert Decimal("31.60") <= Decimal(cx["amount_sar"]) <= Decimal("31.64")    # 10/30 × 94.90


def test_crossover_failed_refund_is_recorded(env, db, rest, monkeypatch):
    _set_env(env, STORE_CROSSOVER_AUTO_REFUND="true")
    _web_pro(db)

    async def _refund(ref, halalas):
        raise ps.MoyasarError("HTTP 400")

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    _apple_max_purchase(db, rest)
    (cx,) = db.tables["store_crossover_refunds"]
    assert cx["status"] == "failed" and cx["reason"].startswith("failed 1/1")


def test_no_crossover_for_a_sandbox_purchase_or_a_store_to_store_switch(env, db, rest, tel):
    _web_pro(db)
    # not on the non-live allowlist: ignored outright (M2)
    assert _apple_max_purchase(db, rest, sandbox=True)["outcome"] == "sandbox_ignored"
    # allowlisted: still never replaces the running web plan (M2)
    _set_env(env, IAP_TEST_USER_IDS=USER)
    out = _apple_max_purchase(db, rest, sandbox=True)
    assert "sandbox_would_replace_web_plan" in out["outcome"]
    assert db.sub()["plan_id"] == "pro" and db.sub()["source"] == "payment"
    assert lvl_of(tel, "store.sandbox_would_replace_web_plan") == "warning"
    assert db.tables["store_crossover_refunds"] == []
    # store → store (Apple Pro → Apple Max) is never a crossover either
    db2 = FakeSupabase()
    apple_pro_offer_purchase(db2, rest)
    _apple_max_purchase(db2, rest)
    assert db2.tables["store_crossover_refunds"] == []
    assert db2.sub()["plan_id"] == "max"


# ═══════════════════════════════════════════════════════════════════════════
# app-offers (spec §2.3)
# ═══════════════════════════════════════════════════════════════════════════

FORBIDDEN_KEYS = {"batch_id", "price_tier", "tier", "seat_limit", "seats", "count", "remaining",
                  "price", "price_sar", "amount_sar", "months"}


def _all_keys(obj) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(k)
            keys |= _all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            keys |= _all_keys(v)
    return keys


def offers(db, monkeypatch, store="apple", intro_eligible: Optional[str] = None) -> dict:
    monkeypatch.setattr(api, "get_user_id", lambda _s, _a: USER)
    model = run(api.app_offers(response=Response(), store_name=store, intro_eligible=intro_eligible,
                               current_user=AuthUser(auth_id=AUTH_ID, email="x", role="authenticated"),
                               supabase=db))
    payload = json.loads(model.model_dump_json())
    assert not (_all_keys(payload) & FORBIDDEN_KEYS), _all_keys(payload) & FORBIDDEN_KEYS
    assert set(payload) == {"enabled", "managed_by", "current_plan", "pro", "max", "basic",
                            "prompt", "ends_web_plan"}
    return payload


ALL_APPLE_SUBS = "rayhan_pro_monthly,rayhan_pro_monthly_offer,rayhan_max_monthly"


def test_offers_apple_intro_eligible_lawyer_gets_the_offer_product_intro(env, db, monkeypatch):
    out = offers(db, monkeypatch, "apple", ALL_APPLE_SUBS)
    assert out["enabled"] is True and out["managed_by"] is None and out["current_plan"] is None
    assert out["pro"] == {"product_id": "rayhan_pro_monthly_offer", "purchase": "intro",
                          "offer_ref": None, "intro_eligibility_jws": None, "offer_months": 2,
                          "limited_seats": True}
    # Max Tier 1 is rayhan_max_monthly's own intro
    assert out["max"] == {"product_id": "rayhan_max_monthly", "purchase": "intro",
                          "offer_ref": None, "intro_eligibility_jws": None,
                          "offer_months": 4, "limited_seats": True}
    assert out["basic"] == {"product_id": "rayhan_basic_7d", "purchase": "regular",
                            "offer_ref": None, "intro_eligibility_jws": None,
                            "offer_months": None, "limited_seats": False}
    assert out["prompt"] is None and out["ends_web_plan"] is False


def test_offers_apple_not_intro_eligible_gets_the_promotional_offer(env, db, monkeypatch):
    out = offers(db, monkeypatch, "apple", None)
    assert out["pro"]["purchase"] == "promotional"
    assert out["pro"]["product_id"] == "rayhan_pro_monthly_offer"
    assert out["pro"]["offer_ref"] == "pro_t1_a" and out["pro"]["limited_seats"] is True
    assert out["max"] == {"product_id": "rayhan_max_monthly", "purchase": "promotional",
                          "offer_ref": "max_t1_a", "intro_eligibility_jws": None,
                          "offer_months": 4, "limited_seats": True}


def _used_max_tier_1(db) -> None:
    """Max Tier 1 already used (e.g. on the web) → promo_quote(max) = max_t2_a."""
    db.early_adopter_seats.append({
        "seat_id": str(uuid.uuid4()), "user_id": USER, "payment_id": None,
        "claimed_at": _iso(_now() - timedelta(days=200)),
        "promo_ends_at": _iso(_now() - timedelta(days=80)),
        "released_at": _iso(_now() - timedelta(days=90)), "release_reason": "cancelled",
        "over_capacity": False, "batch_id": "max_t1_a", "plan_id": "max",
        "price_tier": 1, "price_sar": "149.90"})


def test_offers_apple_new_user_with_a_quote_lacking_an_intro_gets_the_product_intro(
        env, db, monkeypatch, tel):
    """New to the group + Max Tier 2 quote (no intro of its own): Apple would
    refuse a promotional offer (no prior subscription), and a plain buy gets
    rayhan_max_monthly's intro (Max Tier 1) anyway — say so, and log the leak."""
    _used_max_tier_1(db)
    out = offers(db, monkeypatch, "apple", ALL_APPLE_SUBS)
    assert out["max"] == {"product_id": "rayhan_max_monthly", "purchase": "intro",
                          "offer_ref": None, "intro_eligibility_jws": None,
                          "offer_months": 4, "limited_seats": True}
    leak = [f for _lvl, name, f in tel.events if name == "store.intro_leak_possible"]
    assert leak and leak[0]["plan_id"] == "max" and leak[0]["product_id"] == "rayhan_max_monthly"


def test_offers_apple_returning_user_with_the_same_quote_gets_promotional(env, db, monkeypatch, tel):
    _used_max_tier_1(db)
    out = offers(db, monkeypatch, "apple", None)
    assert out["max"] == {"product_id": "rayhan_max_monthly", "purchase": "promotional",
                          "offer_ref": "max_t2_a", "intro_eligibility_jws": None,
                          "offer_months": 3, "limited_seats": True}
    assert "store.intro_leak_possible" not in tel.names()


def test_offers_apple_new_user_intro_without_a_mapping_says_nothing_about_seats(env, db, monkeypatch):
    """The main product has no live intro mapping (retired by a rollover):
    still `intro` (Apple decides), but no months and no «المقاعد محدودة»."""
    _used_max_tier_1(db)
    for r in db.tables["store_offer_batches"]:
        if r["store"] == "apple" and r["product_id"] == "rayhan_max_monthly" and r["offer_kind"] == "intro":
            r["valid_to"] = _iso(_now() - timedelta(minutes=1))
    out = offers(db, monkeypatch, "apple", ALL_APPLE_SUBS)
    assert out["max"] == {"product_id": "rayhan_max_monthly", "purchase": "intro",
                          "offer_ref": None, "intro_eligibility_jws": None,
                          "offer_months": None, "limited_seats": False}


def test_offers_google_gets_the_developer_offer(env, db, monkeypatch):
    out = offers(db, monkeypatch, "google", "rayhan_pro_monthly_offer")   # ignored on Android
    assert out["pro"] == {"product_id": "pro:monthly", "purchase": "developer_offer",
                          "offer_ref": "pro-t1-a", "intro_eligibility_jws": None,
                          "offer_months": 2, "limited_seats": True}
    assert out["max"]["offer_ref"] == "max-t1-a"
    assert out["basic"]["product_id"] == "basic_7d"


def _no_pro_quote(db) -> None:
    """An individual who already used Pro Tier 2 → promo_quote(pro) is empty."""
    db.tables["users"][0]["profession_first_group"] = "individual"
    db.early_adopter_seats.append({
        "seat_id": str(uuid.uuid4()), "user_id": USER, "payment_id": None,
        "claimed_at": _iso(_now() - timedelta(days=200)),
        "promo_ends_at": _iso(_now() - timedelta(days=140)),
        "released_at": _iso(_now() - timedelta(days=150)), "release_reason": "cancelled",
        "over_capacity": False, "batch_id": "pro_t2_a", "plan_id": "pro",
        "price_tier": 2, "price_sar": "59.90"})


def test_offers_no_quote_new_apple_user_gets_the_product_intro_and_logs_the_leak(
        env, db, monkeypatch, tel):
    """No quote, but the device is new to the group: Apple will charge
    rayhan_pro_monthly's intro (Pro Tier 2, 2 months) on a plain buy — the
    screen says so (the accepted leak, spec §2.4)."""
    _no_pro_quote(db)
    out = offers(db, monkeypatch, "apple", ALL_APPLE_SUBS)
    assert out["pro"] == {"product_id": "rayhan_pro_monthly", "purchase": "intro",
                          "offer_ref": None, "intro_eligibility_jws": None, "offer_months": 2,
                          "limited_seats": True}
    leak = [f for _lvl, name, f in tel.events if name == "store.intro_leak_possible"]
    assert leak and leak[0]["plan_id"] == "pro" and leak[0]["product_id"] == "rayhan_pro_monthly"


def test_offers_no_quote_returning_apple_user_gets_regular(env, db, monkeypatch, tel):
    _no_pro_quote(db)
    out = offers(db, monkeypatch, "apple", None)
    assert out["pro"] == {"product_id": "rayhan_pro_monthly", "purchase": "regular",
                          "offer_ref": None, "intro_eligibility_jws": None, "offer_months": None,
                          "limited_seats": False}
    assert "store.intro_leak_possible" not in tel.names()


def test_offers_no_quote_new_apple_user_without_a_live_intro_gets_regular(env, db, monkeypatch, tel):
    _no_pro_quote(db)
    for r in db.tables["store_offer_batches"]:
        if r["store"] == "apple" and r["product_id"] == "rayhan_pro_monthly" and r["offer_kind"] == "intro":
            r["valid_to"] = _iso(_now() - timedelta(minutes=1))
    out = offers(db, monkeypatch, "apple", ALL_APPLE_SUBS)
    assert out["pro"]["purchase"] == "regular" and out["pro"]["offer_months"] is None
    assert out["pro"]["limited_seats"] is False
    assert "store.intro_leak_possible" not in tel.names()


def test_offers_billed_by_the_other_store_are_all_null(env, db, monkeypatch):
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "google",
        "expires_at": _iso(_now() + timedelta(days=10)), "renewal_cancelled_at": None})
    out = offers(db, monkeypatch, "apple", "rayhan_pro_monthly_offer")
    assert out["enabled"] is True and out["managed_by"] == "google" and out["current_plan"] == "pro"
    assert out["pro"] is None and out["max"] is None and out["basic"] is None
    assert out["ends_web_plan"] is False


def test_offers_disabled_flag(env, db, monkeypatch):
    _set_env(env, APP_IAP_ENABLED="false")
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "payment",
        "expires_at": _iso(_now() + timedelta(days=10)), "renewal_cancelled_at": None})
    out = offers(db, monkeypatch, "apple", "rayhan_pro_monthly_offer")
    assert out == {"enabled": False, "managed_by": "moyasar", "current_plan": "pro",
                   "pro": None, "max": None, "basic": None, "prompt": None,
                   "ends_web_plan": False}


def test_offers_same_store_plan_and_downgrades_are_not_offered(env, db, monkeypatch):
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "apple",
        "expires_at": _iso(_now() + timedelta(days=10)), "renewal_cancelled_at": None})
    out = offers(db, monkeypatch, "apple", None)
    assert out["managed_by"] == "apple"
    assert out["pro"] is None and out["basic"] is None     # on it / a downgrade
    assert out["max"]["product_id"] == "rayhan_max_monthly"


def test_offers_web_subscriber_sees_ends_web_plan(env, db, monkeypatch):
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "pro", "source": "payment",
        "expires_at": _iso(_now() + timedelta(days=10)), "renewal_cancelled_at": None})
    out = offers(db, monkeypatch, "apple", None)
    assert out["managed_by"] == "moyasar" and out["ends_web_plan"] is True
    assert out["pro"]["purchase"] == "regular"     # promo_quote: already on pro → no quote
    assert out["max"] is not None and out["basic"] is None


def test_offers_basic_ended_prompt(env, db, monkeypatch):
    db.tables["user_subscriptions"].append({
        "user_id": USER, "plan_id": "basic", "source": "payment",
        "expires_at": _iso(_now() - timedelta(hours=3)), "renewal_cancelled_at": None})
    out = offers(db, monkeypatch, "apple", "rayhan_pro_monthly_offer")
    assert out["prompt"] == "basic_ended" and out["current_plan"] is None
    assert out["pro"]["purchase"] == "intro"


def test_offers_reject_an_unknown_store(env, db, monkeypatch):
    monkeypatch.setattr(api, "get_user_id", lambda _s, _a: USER)
    with pytest.raises(LunaHTTPException) as ei:
        run(api.app_offers(response=Response(), store_name="amazon", intro_eligible=None,
                           current_user=AuthUser(auth_id=AUTH_ID, email="x", role="authenticated"),
                           supabase=db))
    assert ei.value.status_code == 400 and ei.value.code == ErrorCode.VALIDATION_ERROR


# ═══════════════════════════════════════════════════════════════════════════
# app-sync (spec §2.5)
# ═══════════════════════════════════════════════════════════════════════════


def _sync(db, monkeypatch, redis=None):
    monkeypatch.setattr(api, "get_user_id", lambda _s, _a: USER)
    return run(api.app_sync(response=Response(),
                            current_user=AuthUser(auth_id=AUTH_ID, email="x", role="authenticated"),
                            supabase=db, redis=redis, _rl=None))


# ═══════════════════════════════════════════════════════════════════════════
# L2 — one reconcile per user at a time
# ═══════════════════════════════════════════════════════════════════════════


class _LockRedis:
    """SET NX EX + the compare-and-delete EVAL, nothing more."""

    def __init__(self, fail: bool = False):
        self.store: dict[str, str] = {}
        self.fail = fail
        self.sets: list[str] = []

    async def set(self, key, value, nx=False, ex=None):
        if self.fail:
            raise ConnectionError("redis down")
        self.sets.append(key)
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    async def eval(self, script, numkeys, key, token):
        if self.store.get(key) == token:
            del self.store[key]
            return 1
        return 0


def _purchase_body():
    purchased = _now() - timedelta(minutes=1)
    rest_entry = rest_sub(txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))
    return rest_body({"rayhan_pro_monthly": rest_entry}), rc_event("INITIAL_PURCHASE", purchased=purchased)


def test_lock_is_taken_and_released_around_a_webhook_reconcile(env, db, rest):
    redis = _LockRedis()
    rest.body, body = _purchase_body()
    out = run(sps.handle_webhook(db, body, redis=redis))
    assert "granted" in out["outcome"]
    assert redis.sets == [f"store:reconcile:{USER}"] and redis.store == {}   # released


def test_webhook_answers_503_while_another_reconcile_holds_the_lock(env, db, rest, monkeypatch):
    monkeypatch.setattr(sps, "WEBHOOK_LOCK_WAIT_S", 0.05)
    redis = _LockRedis()
    redis.store[f"store:reconcile:{USER}"] = "someone-else"
    rest.body, body = _purchase_body()
    client = make_client(db)
    client.app.dependency_overrides[api.get_redis] = lambda: redis
    res = client.post("/api/v1/payments/revenuecat/webhook", json=body,
                      headers={"Authorization": WEBHOOK_AUTH})
    assert res.status_code == 503
    assert rest.calls == [] and db.store_rows() == []
    (ev,) = db.tables["revenuecat_events"]
    assert ev["processed_at"] is None               # the redelivery processes it


def test_app_sync_returns_the_current_state_while_locked(env, db, rest, monkeypatch):
    monkeypatch.setattr(sps, "APP_SYNC_LOCK_WAIT_S", 0.05)
    redis = _LockRedis()
    redis.store[f"store:reconcile:{USER}"] = "a-webhook"
    rest.body, _body = _purchase_body()
    state = _sync(db, monkeypatch, redis=redis)
    assert rest.calls == [] and db.store_rows() == []
    assert state["plan_id"] is None and "managed_by" in state


def test_redis_down_proceeds_unlocked(env, db, rest, caplog):
    rest.body, body = _purchase_body()
    caplog.set_level(logging.WARNING)
    out = run(sps.handle_webhook(db, body, redis=_LockRedis(fail=True)))
    assert "granted" in out["outcome"]
    assert "proceeding unlocked" in caplog.text


def test_app_sync_books_and_grants_from_rest(env, db, rest, monkeypatch):
    purchased = _now() - timedelta(minutes=3)
    expires = purchased + timedelta(days=30)
    rest.body = rest_body({"rayhan_pro_monthly_offer": rest_sub(
        txn="2000001", purchased=purchased, expires=expires, period="intro")})
    state = _sync(db, monkeypatch)
    assert rest.calls == [PURCHASES_ID]           # the caller's OWN opaque id (M1)
    assert state["plan_id"] == "pro" and state["source"] == "apple"
    assert state["managed_by"] == "apple" and state["store_billing_issue"] is False
    assert state["cancellable"] is False
    (row,) = db.store_rows()
    assert row["raw_payload"]["amount_source"] == "rest_estimate"
    assert row["amount_sar"] == "19.90"            # the mapped batch's price (no REST price)
    assert row["intro_offer_terms"]["amount_source"] == "rest_estimate"
    assert row["promo_batch_id"] == "pro_t1_a" and len(db.live_seats()) == 1
    # idempotent: a second sync books nothing more
    _sync(db, monkeypatch)
    assert len(db.store_rows()) == 1 and len(db.live_seats()) == 1
    # a later webhook for the SAME transaction corrects the amount
    webhook(db, rc_event("INITIAL_PURCHASE", txn="2000001", product="rayhan_pro_monthly_offer",
                         period="INTRO", purchased=purchased, expires=expires,
                         price_local=19.9))
    (row,) = db.store_rows()
    assert row["raw_payload"]["amount_source"] == "event" and row["amount_sar"] == "19.90"
    assert "amount_source" not in row["intro_offer_terms"]


def test_app_sync_uses_the_rest_price_when_present(env, db, rest, monkeypatch):
    purchased = _now() - timedelta(minutes=3)
    entry = rest_sub(txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30))
    entry["price"] = {"amount": 94.9, "currency": "SAR"}
    rest.body = rest_body({"rayhan_pro_monthly": entry})
    _sync(db, monkeypatch)
    (row,) = db.store_rows()
    assert row["amount_sar"] == "94.90" and row["raw_payload"]["amount_source"] == "rest_price"


def test_app_sync_without_a_purchases_id_is_503(env, db, rest, monkeypatch):
    db.tables["users"][0]["purchases_user_id"] = None        # 194 not applied
    with pytest.raises(LunaHTTPException) as ei:
        _sync(db, monkeypatch)
    assert ei.value.status_code == 503 and rest.calls == []


def test_app_sync_disabled_is_403(env, db, rest, monkeypatch):
    _set_env(env, APP_IAP_ENABLED="false")
    with pytest.raises(LunaHTTPException) as ei:
        _sync(db, monkeypatch)
    assert ei.value.status_code == 403
    assert ei.value.code.value == "APP_PURCHASES_DISABLED"
    assert ei.value.detail == "الاشتراك من التطبيق غير متاح حالياً"
    assert rest.calls == []


def test_app_sync_without_a_key_is_503(env, db, rest, monkeypatch):
    _set_env(env, REVENUECAT_SECRET_API_KEY=None)
    with pytest.raises(LunaHTTPException) as ei:
        _sync(db, monkeypatch)
    assert ei.value.status_code == 503 and rest.calls == []


def test_app_sync_rest_outage_is_503(env, db, rest, monkeypatch):
    rest.error = rc.RevenueCatUnavailable("timeout")
    with pytest.raises(LunaHTTPException) as ei:
        _sync(db, monkeypatch)
    assert ei.value.status_code == 503


def test_app_sync_ignores_test_store_for_other_users(env, db, rest, monkeypatch):
    purchased = _now() - timedelta(minutes=3)
    rest.body = rest_body({"rayhan_pro_monthly": rest_sub(
        txn="1000001", purchased=purchased, expires=purchased + timedelta(days=30),
        store="test_store", sandbox=True)})
    state = _sync(db, monkeypatch)
    assert db.store_rows() == [] and state["plan_id"] is None


# ═══════════════════════════════════════════════════════════════════════════
# revenuecat_client — REST v1, one retry, never the key in a log
# ═══════════════════════════════════════════════════════════════════════════


def _mock_client(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(rc, "_new_http_client",
                        lambda: httpx.AsyncClient(transport=transport, timeout=rc.HTTP_TIMEOUT_S))
    monkeypatch.setattr(rc, "RETRY_BACKOFF_S", 0.0)


def test_client_retries_once_on_5xx_then_succeeds(env, monkeypatch, caplog):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(503, text="upstream down")
        return httpx.Response(200, json={"subscriber": {"subscriptions": {}}})

    _mock_client(monkeypatch, handler)
    caplog.set_level(logging.DEBUG)
    body = run(rc.get_subscriber(USER))
    assert body["subscriber"] == {"subscriptions": {}}
    assert len(seen) == 2
    assert str(seen[0].url) == f"https://api.revenuecat.com/v1/subscribers/{USER}"
    assert seen[0].headers["authorization"] == f"Bearer {RC_KEY}"
    assert RC_KEY not in caplog.text and "upstream down" not in caplog.text


def test_client_gives_up_after_one_retry(env, monkeypatch):
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    _mock_client(monkeypatch, handler)
    with pytest.raises(rc.RevenueCatUnavailable):
        run(rc.get_subscriber(USER))
    assert len(calls) == 2


def test_client_does_not_retry_4xx(env, monkeypatch, caplog):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, json={"message": "bad key"})

    _mock_client(monkeypatch, handler)
    with pytest.raises(rc.RevenueCatError) as ei:
        run(rc.get_subscriber(USER))
    assert not isinstance(ei.value, rc.RevenueCatUnavailable) and len(calls) == 1
    assert RC_KEY not in caplog.text


def test_client_unconfigured_and_bad_ids(env, monkeypatch):
    with pytest.raises(rc.RevenueCatError):
        run(rc.get_subscriber("has space"))
    _set_env(env, REVENUECAT_SECRET_API_KEY=None)
    with pytest.raises(rc.RevenueCatUnconfigured):
        run(rc.get_subscriber(USER))


# ═══════════════════════════════════════════════════════════════════════════
# Parsing
# ═══════════════════════════════════════════════════════════════════════════


def test_rest_play_keys_are_canonicalised_and_unknown_stores_dropped():
    now = _now()
    body = rest_body({
        "pro": rest_sub(txn="GPA.1", store="play_store", purchased=now, expires=now + timedelta(days=30)),
        "max": rest_sub(txn="GPA.2", store="play_store", purchased=now, expires=now + timedelta(days=30),
                        plan_identifier="monthly"),
        "rayhan_pro_monthly": rest_sub(txn="1", store="promotional", purchased=now,
                                       expires=now + timedelta(days=30)),
        "gold": rest_sub(txn="3", purchased=now, expires=now + timedelta(days=30)),
    })
    entries = sps.parse_subscriber(body)
    assert sorted((e.product_id, e.provider) for e in entries) == [
        ("max:monthly", "google"), ("pro:monthly", "google")]
    assert all(e.period_type == "NORMAL" for e in entries)


def test_event_parsing_is_defensive():
    facts = sps.parse_event({"id": "e1", "type": "cancellation", "transaction_id": 1000000123,
                             "price": -5.31, "aliases": "not-a-list", "store": "app_store"})
    assert facts.type == "CANCELLATION" and facts.transaction_id == "1000000123"
    assert facts.is_refund and facts.aliases == [] and facts.provider == "apple"
    assert facts.livemode is False                 # no environment → never live
    with pytest.raises(sps.StoreBadRequest):
        sps.parse_event({"type": "TEST"})


# ═══════════════════════════════════════════════════════════════════════════
# /auth/me — the opaque RevenueCat id (M1)
# ═══════════════════════════════════════════════════════════════════════════


class _MeDb:
    """Just the users read /auth/me makes. ``missing_column`` = before 194."""

    def __init__(self, *, missing_column: bool = False, broken: bool = False):
        self.missing_column = missing_column
        self.broken = broken
        self.selects: list[str] = []
        self.row = {"user_id": USER, "auth_id": AUTH_ID, "purchases_user_id": PURCHASES_ID,
                    "email": "buyer@example.com", "full_name_ar": "مستخدم",
                    "preferred_name": None, "created_at": None, "deletion_requested_at": None,
                    "profession_group": "legal", "profession_label": None,
                    "user_subscriptions": None}

    def table(self, _name):
        db = self

        class _Q:
            cols = ""

            def select(self, cols):
                self.cols = cols
                return self

            def eq(self, *_a):
                return self

            def maybe_single(self):
                return self

            def execute(self):
                db.selects.append(self.cols)
                if db.broken:
                    raise ConnectionError("db down")
                if db.missing_column and "purchases_user_id" in self.cols:
                    raise Exception('{"code":"42703","message":"column users.purchases_user_id '
                                    'does not exist"}')
                row = dict(db.row)
                if "purchases_user_id" not in self.cols:
                    row.pop("purchases_user_id")
                return type("R", (), {"data": row})()

        return _Q()


def _me(monkeypatch, db):
    from backend.app.api import auth as auth_api

    monkeypatch.setattr(auth_api, "has_password", lambda _s, _a: True)
    return run(auth_api.me(current_user=AuthUser(auth_id=AUTH_ID, email="x", role="authenticated"),
                           supabase=db))


def test_auth_me_returns_the_purchases_id(monkeypatch):
    db = _MeDb()
    out = _me(monkeypatch, db)
    assert out.purchases_user_id == PURCHASES_ID and out.user_id == USER
    assert len(db.selects) == 1 and "purchases_user_id" in db.selects[0]


def test_auth_me_answers_null_before_migration_194(monkeypatch):
    db = _MeDb(missing_column=True)
    out = _me(monkeypatch, db)
    assert out.purchases_user_id is None and out.user_id == USER and out.email
    assert len(db.selects) == 2 and "purchases_user_id" not in db.selects[1]


def test_auth_me_other_failures_still_500(monkeypatch):
    with pytest.raises(LunaHTTPException) as ei:
        _me(monkeypatch, _MeDb(broken=True))
    assert ei.value.status_code == 500


def test_only_the_me_payload_carries_the_purchases_id():
    from backend.app.models import responses

    assert "purchases_user_id" in responses.UserProfileResponse.model_fields
    for name, model in vars(responses).items():
        fields = getattr(model, "model_fields", None)
        if name != "UserProfileResponse" and isinstance(fields, dict):
            assert "purchases_user_id" not in fields, name
