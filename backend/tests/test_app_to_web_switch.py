"""255 — an App Store / Google Play subscriber buys on the web (owner 2026-12-19).

The rule, end to end:
  * the web sells to an app subscriber only once the STORE renewal is off
    (409 SUBSCRIPTION_MANAGED_BY_STORE otherwise, with the "turn it off first"
    message); one waiting plan at a time (409 PAYMENT_UPCOMING_PLAN_PENDING);
  * nothing is credited or refunded: the plan bought waits — paid, unfulfilled,
    ``deferred_until`` = the store plan's end — and starts then, or at once if
    the store plan ends earlier, or at payment if that lands after the date;
  * if the user turns the store renewal back on after paying, the web plan
    still starts on the promised date and an app push says they pay twice;
  * a store RENEWAL never replaces a running web plan.

The payments-suite and store-suite fakes are imported as modules (never their
``test_*`` names, which pytest would collect twice). Sync tests only — CI has
no pytest-asyncio.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from backend.app.errors import (
    MSG_STORE_RENEWAL_STILL_ON,
    MSG_UPCOMING_PLAN_PENDING,
    ErrorCode,
    LunaHTTPException,
)
from backend.app.services import app_push_service
from backend.app.services import payment_method_service as pm
from backend.app.services import payment_service as ps
from backend.app.services import store_purchase_service as sps
from backend.app.services import subscription_service as ss
from backend.app.services import x_conversions_service
from backend.tests import test_payments as pt
from backend.tests import test_store_purchases as sp
from backend.tests.yearly_model import launch_yearly
from shared.config import get_settings

USER = pt.USER
run = pt.run


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("MOYASAR_SECRET_KEY", "sk_test_abc")
    monkeypatch.setenv("MOYASAR_PUBLISHABLE_KEY", "pk_test_abc")
    monkeypatch.setenv("MOYASAR_WEBHOOK_SECRET", pt.WEBHOOK_SECRET)
    monkeypatch.setenv("RECEIPTS_SMTP_PASSWORD", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def quiet_side_effects(monkeypatch):
    """No provider, no X, no real push. Records receipts and pushes."""
    sent = {"receipts": [], "pushes": []}

    async def _receipt(_db, row):
        sent["receipts"].append(row.get("payment_id"))

    async def _x(_db, _row):
        return None

    async def _push(user_id, *, supabase=None):
        sent["pushes"].append(user_id)
        return 1

    monkeypatch.setattr(pm, "fetch_token_at_provider", lambda token: None)
    monkeypatch.setattr(ps, "send_payment_receipt", _receipt)
    monkeypatch.setattr(x_conversions_service, "on_payment_paid", _x)
    monkeypatch.setattr(app_push_service, "notify_store_renewal_on_app", _push)
    return sent


def store_sub(source="apple", days_left=20, plan="pro", renewal_off=True):
    row = pt.sub(plan, source=source, days_left=days_left)
    if renewal_off:
        row["renewal_cancelled_at"] = pt._iso(pt._now() - timedelta(hours=1))
    return row


def raises(coro) -> LunaHTTPException:
    with pytest.raises(LunaHTTPException) as exc:
        run(coro)
    return exc.value


def waiting_checkout(db, plan_id="pro", term=None):
    """Open a checkout during an app plan whose renewal is off, then mark the
    row as paid by Moyasar (the provider object that verify fetches)."""
    out = run(ps.create_checkout(db, USER, plan_id, term))
    db.calls.clear()
    return out


def settle(db, monkeypatch, payment_id, amount):
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(payment_id, amount=amount))
    return run(ps.verify_payment(db, USER, pt.MOYASAR_ID))


def row_of(db, payment_id):
    return next(r for r in db.tables["payment_transactions"] if r["payment_id"] == payment_id)


def audit_events(db):
    return [(r.get("metadata") or {}).get("event") for r in db.tables["audit_logs"]]


# ═══════════════════════════════════════════════════════════════════════════
# Checkout
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("store", ["apple", "google", "test_store"])
def test_checkout_refused_while_the_store_renewal_is_on(keys, store):
    db = pt.FakeSupabase(store_sub(store, renewal_off=False))
    exc = raises(ps.create_checkout(db, USER, "pro"))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE
    assert exc.detail == MSG_STORE_RENEWAL_STILL_ON
    assert db.tables["payment_transactions"] == []
    assert db.calls == []


@pytest.mark.parametrize("store", ["apple", "google"])
def test_renewal_off_sells_a_plan_that_starts_when_the_app_plan_ends(keys, store):
    sub = store_sub(store, days_left=12)
    db = pt.FakeSupabase(sub)
    out = run(ps.create_checkout(db, USER, "pro"))
    row = row_of(db, out["payment_id"])
    assert ps._parse_ts(row["deferred_until"]) == ps._parse_ts(sub["expires_at"])
    assert out["starts_at"] == row["deferred_until"]
    assert out["credit_sar"] == "0.00" and out["amount_sar"] == "94.90"   # nothing credited
    assert "(ترقية)" not in out["description"]


def test_a_lower_plan_may_wait_behind_a_higher_app_plan(keys):
    """No downgrade guard: the plan starts after the app plan, replacing nothing."""
    db = pt.FakeSupabase(store_sub("apple", plan="max"))
    out = run(ps.create_checkout(db, USER, "pro"))
    assert out["starts_at"] and out["credit_sar"] == "0.00"


def test_an_ordinary_checkout_is_unchanged(keys):
    db = pt.FakeSupabase(pt.sub("free"))
    out = run(ps.create_checkout(db, USER, "pro"))
    assert out["starts_at"] is None
    assert "deferred_until" not in row_of(db, out["payment_id"])


def test_one_waiting_plan_at_a_time(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    first = waiting_checkout(db)
    settle(db, monkeypatch, first["payment_id"], 9490)
    exc = raises(ps.create_checkout(db, USER, "max"))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.PAYMENT_UPCOMING_PLAN_PENDING
    assert exc.detail == MSG_UPCOMING_PLAN_PENDING


def test_checkout_rereads_the_store_before_deciding(keys, monkeypatch):
    """A renewal turned back on a moment ago (webhook not landed): the live
    reconcile flips the flag, and the sale is refused."""
    db = pt.FakeSupabase(store_sub("apple"))

    async def _refresh(supabase, user_id):
        supabase.tables["user_subscriptions"][0]["renewal_cancelled_at"] = None

    monkeypatch.setattr(sps, "refresh_for_checkout", _refresh)
    exc = raises(ps.create_checkout(db, USER, "pro"))
    assert exc.code is ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE
    assert db.tables["payment_transactions"] == []


def test_a_failing_store_refresh_keeps_the_stored_answer(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))

    async def _boom(supabase, user_id):
        raise RuntimeError("revenuecat down")

    monkeypatch.setattr(sps, "refresh_for_checkout", _boom)
    assert run(ps.create_checkout(db, USER, "pro"))["starts_at"]


# ═══════════════════════════════════════════════════════════════════════════
# Payment — the plan waits
# ═══════════════════════════════════════════════════════════════════════════


def test_payment_waits_and_grants_nothing(keys, monkeypatch, quiet_side_effects):
    sub = store_sub("apple")
    db = pt.FakeSupabase(sub)
    pid = waiting_checkout(db)["payment_id"]
    result = settle(db, monkeypatch, pid, 9490)

    assert result["status"] == "paid" and result["granted"] is False
    assert result["deferred"] is True and result["starts_at"]
    row = row_of(db, pid)
    assert row["status"] == "paid" and row.get("fulfilled_at") is None
    assert db.tables["user_subscriptions"][0]["source"] == "apple"   # the app plan is untouched
    assert "grant_plan" not in db.calls
    assert quiet_side_effects["receipts"] == [pid]                  # there IS a charge
    assert audit_events(db).count("payment_paid_deferred") == 1
    assert quiet_side_effects["pushes"] == []                       # renewal is off


def test_a_replayed_confirmation_writes_nothing_twice(keys, monkeypatch, quiet_side_effects):
    db = pt.FakeSupabase(store_sub("apple", renewal_off=True))
    pid = waiting_checkout(db)["payment_id"]
    settle(db, monkeypatch, pid, 9490)
    again = settle(db, monkeypatch, pid, 9490)                      # webhook after /verify
    assert again["deferred"] is True
    assert audit_events(db).count("payment_paid_deferred") == 1
    assert "grant_plan" not in db.calls


def test_renewal_turned_back_on_before_paying_warns(keys, monkeypatch, quiet_side_effects):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = waiting_checkout(db)["payment_id"]
    db.tables["user_subscriptions"][0]["renewal_cancelled_at"] = None
    settle(db, monkeypatch, pid, 9490)
    assert quiet_side_effects["pushes"] == [USER]


def test_a_payment_after_the_app_plan_ended_starts_at_once(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = waiting_checkout(db)["payment_id"]
    db.tables["user_subscriptions"][0]["expires_at"] = pt._iso(pt._now() - timedelta(minutes=1))
    result = settle(db, monkeypatch, pid, 9490)
    assert result["granted"] is True
    assert db.tables["user_subscriptions"][0]["source"] == "payment"


def test_subscription_state_shows_the_waiting_plan(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = waiting_checkout(db)["payment_id"]
    settle(db, monkeypatch, pid, 9490)
    state = run(ss.get_subscription(db, USER))
    assert state["managed_by"] == "apple"
    assert state["upcoming_plan"]["plan_id"] == "pro"
    assert state["upcoming_plan"]["starts_at"] == row_of(db, pid)["deferred_until"]
    history = run(ps.list_history(db, USER))
    assert history[0]["starts_at"] == row_of(db, pid)["deferred_until"]


# ═══════════════════════════════════════════════════════════════════════════
# Activation
# ═══════════════════════════════════════════════════════════════════════════


def _paid_waiting(db, monkeypatch, plan="pro", amount=9490):
    pid = waiting_checkout(db, plan)["payment_id"]
    settle(db, monkeypatch, pid, amount)
    return pid


def test_not_due_keeps_waiting(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = _paid_waiting(db, monkeypatch)
    assert run(ps.activate_due_deferred_payments(db)) == {"waiting": 1, "started": 0, "failed": 0}
    assert row_of(db, pid).get("fulfilled_at") is None


def test_starts_when_the_app_plan_ends(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = _paid_waiting(db, monkeypatch)
    past = pt._iso(pt._now() - timedelta(minutes=1))
    db.tables["user_subscriptions"][0]["expires_at"] = past
    row_of(db, pid)["deferred_until"] = past

    assert run(ps.activate_due_deferred_payments(db))["started"] == 1
    sub = db.tables["user_subscriptions"][0]
    assert sub["source"] == "payment" and sub["plan_id"] == "pro"
    assert row_of(db, pid)["fulfilled_at"]
    assert "deferred_plan_started" in audit_events(db)
    # idempotent: a second tick finds nothing waiting
    assert run(ps.activate_due_deferred_payments(db)) == {"waiting": 0, "started": 0, "failed": 0}


def test_starts_early_when_the_app_plan_ends_early(keys, monkeypatch):
    """A store refund ended the app plan before the promised date."""
    db = pt.FakeSupabase(store_sub("apple"))
    pid = _paid_waiting(db, monkeypatch)
    db.tables["user_subscriptions"][0]["expires_at"] = pt._iso(pt._now() - timedelta(minutes=1))
    assert run(ps.activate_due_deferred_payments(db))["started"] == 1
    assert row_of(db, pid)["fulfilled_at"]


def test_the_promised_date_wins_over_a_renewed_app_plan(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = _paid_waiting(db, monkeypatch)
    row_of(db, pid)["deferred_until"] = pt._iso(pt._now() - timedelta(minutes=1))
    db.tables["user_subscriptions"][0]["renewal_cancelled_at"] = None   # the store renewed
    assert run(ps.activate_due_deferred_payments(db))["started"] == 1
    assert db.tables["user_subscriptions"][0]["source"] == "payment"


def test_a_yearly_plan_waits_and_starts_yearly(keys, monkeypatch):
    """The owner's main case: a monthly app subscriber buys a year on the web."""
    monkeypatch.setattr(ps, "yearly_sale_enabled", lambda _user_id: True)
    db = pt.FakeSupabase(store_sub("apple"))
    launch_yearly(db)
    out = waiting_checkout(db, "pro", "yearly")
    assert out["starts_at"] and out["credit_sar"] == "0.00"
    settle(db, monkeypatch, out["payment_id"], ps.to_halalas(out["amount_sar"]))
    row = row_of(db, out["payment_id"])
    assert row["billing_term"] == "yearly" and row.get("fulfilled_at") is None
    past = pt._iso(pt._now() - timedelta(minutes=1))
    db.tables["user_subscriptions"][0]["expires_at"] = past
    assert run(ps.activate_due_deferred_payments(db))["started"] == 1
    assert db.tables["user_subscriptions"][0]["billing_term"] == "yearly"


def test_a_refunded_waiting_plan_never_starts(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    pid = _paid_waiting(db, monkeypatch)
    row_of(db, pid)["status"] = "refunded"
    db.tables["user_subscriptions"][0]["expires_at"] = pt._iso(pt._now() - timedelta(minutes=1))
    assert run(ps.activate_due_deferred_payments(db)) == {"waiting": 0, "started": 0, "failed": 0}
    assert db.tables["user_subscriptions"][0]["source"] == "apple"


def test_one_failure_does_not_stop_the_job(keys, monkeypatch):
    db = pt.FakeSupabase(store_sub("apple"))
    _paid_waiting(db, monkeypatch)

    async def _boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ps, "activate_deferred_payment", _boom)
    assert run(ps.activate_due_deferred_payments(db))["failed"] == 1


# ═══════════════════════════════════════════════════════════════════════════
# Store side
# ═══════════════════════════════════════════════════════════════════════════


def test_a_store_renewal_never_replaces_a_running_web_plan(monkeypatch):
    """The user moved to the web, then turned the store renewal back on: the
    store renews, the web plan keeps running, the renewal row waits."""
    monkeypatch.setenv("REVENUECAT_WEBHOOK_AUTH", sp.WEBHOOK_AUTH)
    monkeypatch.setenv("REVENUECAT_SECRET_API_KEY", sp.RC_KEY)
    monkeypatch.setenv("APP_IAP_ENABLED", "true")
    get_settings.cache_clear()
    try:
        db = sp.FakeSupabase()
        rest = sp.RestScript()
        monkeypatch.setattr(sp.rc, "get_subscriber", rest)
        db.tables["user_subscriptions"].append({
            "user_id": sp.USER, "plan_id": "pro", "source": "payment",
            "expires_at": sp._iso(sp._now() + timedelta(days=300)),
            "store_product_id": "rayhan_pro_monthly", "store_original_transaction_id": "1000001",
            "renewal_cancelled_at": None})
        # the web year that replaced the app plan (255): paid, started
        db.tables["payment_transactions"].append({
            "payment_id": "88888888-8888-8888-8888-888888888888", "user_id": sp.USER,
            "plan_id": "pro", "status": "paid", "provider": "moyasar", "amount_sar": "949.00",
            "fulfilled_at": sp._iso(sp._now() - timedelta(days=65)),
            "deferred_until": sp._iso(sp._now() - timedelta(days=65))})
        purchased = sp._now() - timedelta(minutes=1)
        rest.body = sp.rest_body({"rayhan_pro_monthly": sp.rest_sub(
            txn="1000009", purchased=purchased, expires=purchased + timedelta(days=30))})
        out = sp.webhook(db, sp.rc_event("RENEWAL", txn="1000009", otid="1000001",
                                         purchased=purchased))
        assert sps.OUTCOME_WEB_PLAN_RUNNING in out["outcome"]
        assert "crossover_recorded" not in out["outcome"]          # no B5 refund
        assert db.sub()["source"] == "payment"
        row = next(r for r in db.store_rows() if r["store_transaction_id"] == "1000009")
        assert row.get("fulfilled_at") is None
        assert not db.tables.get("store_crossover_refunds")
    finally:
        get_settings.cache_clear()


def test_b5_crossover_is_unchanged_for_a_user_who_never_moved(monkeypatch):
    """Not over-broad: without a 255 sale on the account, a store purchase
    over a running web plan is still B5's crossover."""
    monkeypatch.setenv("REVENUECAT_WEBHOOK_AUTH", sp.WEBHOOK_AUTH)
    monkeypatch.setenv("REVENUECAT_SECRET_API_KEY", sp.RC_KEY)
    monkeypatch.setenv("APP_IAP_ENABLED", "true")
    get_settings.cache_clear()
    try:
        db = sp.FakeSupabase()
        rest = sp.RestScript()
        monkeypatch.setattr(sp.rc, "get_subscriber", rest)
        db.tables["user_subscriptions"].append({
            "user_id": sp.USER, "plan_id": "pro", "source": "payment",
            "expires_at": sp._iso(sp._now() + timedelta(days=20)),
            "renewal_cancelled_at": None})
        purchased = sp._now() - timedelta(minutes=1)
        rest.body = sp.rest_body({"rayhan_pro_monthly": sp.rest_sub(
            txn="1000009", purchased=purchased, expires=purchased + timedelta(days=30))})
        out = sp.webhook(db, sp.rc_event("INITIAL_PURCHASE", txn="1000009", otid="1000009",
                                         purchased=purchased))
        assert sps.OUTCOME_WEB_PLAN_RUNNING not in out["outcome"]
        assert "granted" in out["outcome"]
    finally:
        get_settings.cache_clear()


def test_uncancellation_with_a_waiting_plan_sends_the_push(monkeypatch, quiet_side_effects):
    monkeypatch.setenv("REVENUECAT_WEBHOOK_AUTH", sp.WEBHOOK_AUTH)
    monkeypatch.setenv("REVENUECAT_SECRET_API_KEY", sp.RC_KEY)
    monkeypatch.setenv("APP_IAP_ENABLED", "true")
    get_settings.cache_clear()
    try:
        db = sp.FakeSupabase()
        rest = sp.RestScript()
        monkeypatch.setattr(sp.rc, "get_subscriber", rest)
        _, expires = sp.apple_pro_offer_purchase(db, rest)
        purchased = ps._parse_ts(db.store_rows()[0]["paid_at"])
        rest.body = sp.rest_body({"rayhan_pro_monthly": sp.rest_sub(
            txn="2000001", purchased=purchased, expires=expires, period="intro",
            unsubscribed=sp._now() - timedelta(seconds=30))})
        sp.webhook(db, sp.rc_event("CANCELLATION", txn="2000001", product="rayhan_pro_monthly",
                                   cancel_reason="UNSUBSCRIBE", purchased=purchased,
                                   expires=expires))
        # a web plan is paid and waiting
        db.tables["payment_transactions"].append({
            "payment_id": "77777777-7777-7777-7777-777777777777", "user_id": sp.USER,
            "plan_id": "pro", "status": "paid", "provider": "moyasar", "fulfilled_at": None,
            "deferred_until": sp._iso(expires), "amount_sar": "94.90"})
        assert quiet_side_effects["pushes"] == []

        rest.body = sp.rest_body({"rayhan_pro_monthly": sp.rest_sub(
            txn="2000001", purchased=purchased, expires=expires, period="intro")})
        out = sp.webhook(db, sp.rc_event("UNCANCELLATION", txn="2000001",
                                         product="rayhan_pro_monthly", purchased=purchased,
                                         expires=expires))
        assert "renewal_restored" in out["outcome"]
        assert quiet_side_effects["pushes"] == [sp.USER]
    finally:
        get_settings.cache_clear()


def test_the_push_text_never_names_the_web():
    body = app_push_service.PUSH_BODY_STORE_RENEWAL_ON_AR
    for word in ("الموقع", "rayhanai", "http", "www", "رابط"):
        assert word not in body
    msg = app_push_service.build_store_renewal_on_message("ExponentPushToken[x]")
    assert msg["data"] == {"kind": "store_renewal_on"}
