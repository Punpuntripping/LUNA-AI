"""Phase 4b web-side guards — store subscriptions on the Moyasar side.

Spec: `.claude/plans/mobile/08_phase4b_build_spec.md` §3 (B4 + B6). From
migration 194 App Store / Google Play / RevenueCat Test Store purchases live in
the same tables (``payment_transactions.provider`` and ``user_subscriptions.source``
= apple | google | test_store). Everything here proves the Moyasar side keeps
its hands off them:

  * B4 — the renewal job never charges a stored card for a store-billed term
    (``test_a_store_funded_term_is_never_charged`` is the one that matters);
  * B6 — web checkout / cancel / reactivate refuse 409
    ``SUBSCRIPTION_MANAGED_BY_STORE``; ``GET /subscription`` reports
    ``managed_by`` + ``store_billing_issue``; /history, refunds, receipts and
    the paid path ignore or refuse non-Moyasar rows;
  * a backend ahead of 194 never selects a 194 column on an existing route.

No live DB, no network: the two in-memory fakes of the payments and renewal
suites, imported as modules (never their ``test_*`` names, which pytest would
collect twice). Sync tests only — CI has no pytest-asyncio.
"""
from __future__ import annotations

import re
import uuid
from datetime import timedelta
from pathlib import Path

import pytest

from backend.app.errors import (
    MSG_APP_PURCHASES_DISABLED,
    MSG_STORE_RENEWAL_STILL_ON,
    MSG_SUBSCRIPTION_MANAGED_BY_STORE,
    ErrorCode,
    LunaHTTPException,
)
from backend.app.services import payment_method_service as pm
from backend.app.services import payment_service as ps
from backend.app.services import renewal_service as rs
from backend.app.services import subscription_service as ss
from backend.tests import test_payments as pt
from backend.tests import test_subscription_renewal as rt
from shared.config import get_settings

USER = pt.USER
OTHER_USER = pt.OTHER_USER
STORES = ["apple", "google", "test_store"]
run = pt.run


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("MOYASAR_SECRET_KEY", "sk_test_abc")
    monkeypatch.setenv("MOYASAR_PUBLISHABLE_KEY", "pk_test_abc")
    monkeypatch.setenv("MOYASAR_WEBHOOK_SECRET", pt.WEBHOOK_SECRET)
    # Empty, not unset: a dev .env may carry a real app password.
    monkeypatch.setenv("RECEIPTS_SMTP_PASSWORD", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def renewals_on(keys, monkeypatch):
    """The renewal job armed; the provider replaced by a recorder of halalas."""
    monkeypatch.setenv("SUBSCRIPTION_AUTO_RENEWAL_ENABLED", "true")
    get_settings.cache_clear()
    charged: list[int] = []

    async def _charge(*, token, amount_halalas, description, payment_id, metadata=None):
        charged.append(amount_halalas)
        return {
            "id": str(uuid.uuid4()), "status": "paid", "amount": amount_halalas,
            "currency": "SAR", "live": False, "metadata": {"payment_id": payment_id},
            "source": {"type": "creditcard", "company": "mada", "token": token},
        }

    monkeypatch.setattr(ps, "charge_saved_card", _charge)
    return charged


@pytest.fixture(autouse=True)
def no_provider_calls(monkeypatch):
    """AUTOUSE: a renewal that succeeds reaches capture_payment_method, which
    would otherwise fetch the token object from Moyasar for real."""
    monkeypatch.setattr(pm, "fetch_token_at_provider", lambda token: None)


@pytest.fixture
def receipts(monkeypatch):
    """Record every receipt the payment module hands to receipt_service."""
    sent: list[tuple[str, str]] = []

    async def _paid(_db, row):
        sent.append(("payment", row.get("payment_id")))

    async def _refund(_db, row):
        sent.append(("refund", row.get("payment_id")))

    monkeypatch.setattr(ps, "send_payment_receipt", _paid)
    monkeypatch.setattr(ps, "send_refund_receipt", _refund)
    return sent


def store_sub(source="apple", days_left=20, **over):
    """A running plan billed by a store (the payments-suite fake's shape)."""
    row = pt.sub("pro", source=source, days_left=days_left)
    row.update(over)
    return row


def raises(coro) -> LunaHTTPException:
    with pytest.raises(LunaHTTPException) as exc:
        run(coro)
    return exc.value


# ═══════════════════════════════════════════════════════════════════════════
# Errors
# ═══════════════════════════════════════════════════════════════════════════


def test_the_two_new_codes_and_their_arabic_messages():
    assert ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE.value == "SUBSCRIPTION_MANAGED_BY_STORE"
    assert ErrorCode.APP_PURCHASES_DISABLED.value == "APP_PURCHASES_DISABLED"
    assert MSG_APP_PURCHASES_DISABLED == "الاشتراك من التطبيق غير متاح حالياً"
    assert "App Store" in MSG_SUBSCRIPTION_MANAGED_BY_STORE
    assert "Google Play" in MSG_SUBSCRIPTION_MANAGED_BY_STORE
    assert re.search(r"[؀-ۿ]", MSG_SUBSCRIPTION_MANAGED_BY_STORE)


def test_the_codes_match_the_ts_contract():
    """frontend/lib/contracts/errors.ts already carries both; one spelling."""
    ts = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "contracts" / "errors.ts"
    if not ts.exists():
        pytest.skip("frontend contracts not in this checkout")
    text = ts.read_text(encoding="utf-8")
    assert '"SUBSCRIPTION_MANAGED_BY_STORE"' in text
    assert '"APP_PURCHASES_DISABLED"' in text


# ═══════════════════════════════════════════════════════════════════════════
# B4 — the renewal job never charges a store-billed term
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("store", STORES)
def test_a_store_sourced_subscription_is_never_selected(renewals_on, store):
    """Wall 1: selection keeps `source = 'payment'`. A stored card on the account
    changes nothing."""
    db = rt.FakeSupabase(rt.sub("pro", source=store))
    rt.fund(db, provider=store)
    rt.store_method(db)

    assert rt.sweep(db) == {"scanned": 0}
    assert renewals_on == []
    assert rt.renewal_rows(db) == []


@pytest.mark.parametrize("store", STORES)
def test_a_store_funded_term_is_never_charged(renewals_on, store):
    """Wall 2: the row still says 'payment' (a grant that forgot to set the
    store source), but the newest paid row of the plan is the store's. No
    ledger row, no charge, its own outcome."""
    db = rt.FakeSupabase(rt.sub("pro"))         # seeds a Moyasar row 30 days ago
    rt.fund(db, provider=store, days_ago=1)       # …and the store billed since
    rt.store_method(db)

    assert rt.sweep(db) == {"scanned": 1, rs.OUTCOME_NOT_MOYASAR: 1}
    assert renewals_on == []
    assert rt.renewal_rows(db) == []
    assert rs.OUTCOME_NOT_MOYASAR == "skipped_not_moyasar"


@pytest.mark.parametrize("store", STORES)
def test_a_store_purchase_landing_mid_sweep_is_never_charged(renewals_on, monkeypatch, store):
    """The race wall 2 exists for: selection read source='payment', then the
    store webhook switched the row to the store before the charge."""
    db = rt.FakeSupabase(rt.sub("pro"))
    rt.store_method(db)
    original = pm.get_chargeable_method

    def _method_then_store_purchase(supabase, user_id):
        db.tables["user_subscriptions"][0]["source"] = store
        rt.fund(db, provider=store, days_ago=0)
        return original(supabase, user_id)

    monkeypatch.setattr(pm, "get_chargeable_method", _method_then_store_purchase)

    assert rt.sweep(db)[rs.OUTCOME_NOT_MOYASAR] == 1
    assert renewals_on == []
    assert rt.renewal_rows(db) == []


def test_a_term_with_no_funding_payment_is_not_charged(renewals_on):
    """Fail-closed: a 'payment' term no paid row stands behind (e.g. a refund
    restored a code-granted plan and kept the source) has no card we may use."""
    db = rt.FakeSupabase(rt.sub("pro"))
    db.tables["payment_transactions"].clear()
    rt.store_method(db)

    assert rt.sweep(db)[rs.OUTCOME_NOT_MOYASAR] == 1
    assert renewals_on == []


def test_a_web_term_after_an_old_store_one_still_renews(renewals_on):
    """Not over-broad: a lapsed store plan followed by a web purchase is ours."""
    db = rt.FakeSupabase(rt.sub("pro"))          # Moyasar row 30 days ago
    rt.fund(db, provider="apple", days_ago=70)
    rt.store_method(db)

    assert rt.sweep(db) == {"scanned": 1, "renewed": 1}
    assert renewals_on == [9490]


def test_renewal_row_lookups_ignore_store_renewals():
    """A store RENEWAL is an initiated_by='renewal' row too; it must never read
    as an attempt of ours on the same period."""
    db = rt.FakeSupabase(rt.sub("pro"))
    period = db.tables["user_subscriptions"][0]["expires_at"]
    base = {"user_id": USER, "plan_id": "pro", "initiated_by": "renewal",
            "renewal_attempt": 0, "period_start": period, "status": "paid"}
    store_row = {**base, "payment_id": str(uuid.uuid4()), "provider": "apple"}
    ours = {**base, "payment_id": str(uuid.uuid4()), "provider": "moyasar"}
    db.tables["payment_transactions"] += [store_row]

    assert rs._existing_renewal_rows(db, USER, "pro", period) == []
    db.tables["payment_transactions"] += [ours]
    found = rs._existing_renewal_rows(db, USER, "pro", period)
    assert [r["payment_id"] for r in found] == [ours["payment_id"]]


# ═══════════════════════════════════════════════════════════════════════════
# B6 — web checkout, cancel and reactivate refuse a store-billed plan
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("store", STORES)
@pytest.mark.parametrize("plan_id", ["basic", "pro", "max"])
def test_checkout_is_refused_while_a_store_bills_the_plan(keys, store, plan_id):
    """While the store RENEWAL is on (255: once it is off, the web sells a plan
    that starts when the app plan ends — test_app_to_web_switch.py)."""
    db = pt.FakeSupabase(store_sub(store))
    exc = raises(ps.create_checkout(db, USER, plan_id))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE
    assert exc.detail == MSG_STORE_RENEWAL_STILL_ON
    assert db.tables["payment_transactions"] == []        # nothing priced, nothing written
    assert db.calls == []


def test_a_lapsed_store_plan_does_not_block_checkout(keys):
    db = pt.FakeSupabase(store_sub("apple", days_left=-1))
    assert run(ps.create_checkout(db, USER, "pro"))["amount_sar"] == "94.90"


def test_a_web_plan_still_checks_out(keys):
    db = pt.FakeSupabase(pt.sub("pro", source="payment", days_left=20))
    assert run(ps.create_checkout(db, USER, "max"))["payment_id"]


@pytest.mark.parametrize("store", STORES)
def test_cancel_is_refused_for_a_store_plan(store):
    db = pt.FakeSupabase(store_sub(store))
    exc = raises(ss.cancel_renewal(db, USER, reason="expensive"))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE
    assert db.tables["user_subscriptions"][0]["renewal_cancelled_at"] is None
    assert db.tables["subscription_cancellations"] == []


@pytest.mark.parametrize("store", STORES)
def test_reactivate_is_refused_for_a_store_plan(store):
    """The store's own CANCELLATION set the flag; only its UNCANCELLATION may
    clear it."""
    stamped = pt._iso(pt._now())
    db = pt.FakeSupabase(store_sub(store, renewal_cancelled_at=stamped))
    exc = raises(ss.reactivate_renewal(db, USER))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.SUBSCRIPTION_MANAGED_BY_STORE
    assert db.tables["user_subscriptions"][0]["renewal_cancelled_at"] == stamped


# ═══════════════════════════════════════════════════════════════════════════
# GET /subscription — managed_by + store_billing_issue (additive)
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "subscription,expected",
    [
        (pt.sub("pro", source="payment", days_left=20), "moyasar"),
        (pt.sub("basic", source="payment", days_left=3), "moyasar"),
        (store_sub("apple"), "apple"),
        (store_sub("google"), "google"),
        (store_sub("test_store"), None),                  # not in the contract
        (pt.sub("pro", source="code", days_left=20), None),
        (pt.sub("pro", source="payment", days_left=-1), None),   # lapsed
        (store_sub("apple", days_left=-1), None),
        (pt.sub("free"), None),
        (None, None),
    ],
)
def test_managed_by(subscription, expected):
    state = run(ss.get_subscription(pt.FakeSupabase(subscription), USER))
    assert state["managed_by"] == expected
    assert state["store_billing_issue"] is False


@pytest.mark.parametrize("store", STORES)
def test_a_store_row_is_never_cancellable(store):
    state = run(ss.get_subscription(pt.FakeSupabase(store_sub(store)), USER))
    assert state["cancellable"] is False


@pytest.mark.parametrize(
    "subscription,expected",
    [
        (store_sub("apple", store_billing_issue_at="2026-10-28T00:00:00+00:00"), True),
        (store_sub("google", store_billing_issue_at="2026-10-28T00:00:00+00:00"), True),
        (store_sub("apple", store_billing_issue_at=None), False),
        # lapsed: nothing to fix any more
        (store_sub("apple", days_left=-1, store_billing_issue_at="2026-10-28T00:00:00+00:00"), False),
        # a web row never reads the store's column
        (pt.sub("pro", source="payment", days_left=20) | {"store_billing_issue_at": "x"}, False),
    ],
)
def test_store_billing_issue(subscription, expected):
    state = run(ss.get_subscription(pt.FakeSupabase(subscription), USER))
    assert state["store_billing_issue"] is expected


class _Pre194(pt.FakeSupabase):
    """A database without migration 194: selecting a 194 column is a 42703."""

    NEW_COLUMNS = ("store_billing_issue_at", "store_product_id",
                   "store_original_transaction_id", "livemode", "store_transaction_id")

    def __init__(self, subscription=None):
        super().__init__(subscription)
        self.selected: list[str] = []

    def table(self, name):
        query = super().table(name)
        original = query.select

        def select(*cols, **kw):
            text = " ".join(str(c) for c in cols)
            self.selected.append(text)
            if any(c in text for c in self.NEW_COLUMNS):
                raise RuntimeError(f'column {name}.{text} does not exist (42703)')
            return original(*cols, **kw)

        query.select = select
        return query


def test_pre_194_a_web_subscriber_never_selects_a_194_column():
    db = _Pre194(pt.sub("pro", source="payment", days_left=20))
    state = run(ss.get_subscription(db, USER))
    assert state["managed_by"] == "moyasar"
    assert not any(c in s for s in db.selected for c in _Pre194.NEW_COLUMNS)


def test_pre_194_the_billing_issue_read_degrades_to_false():
    """Only a store row asks for the column, and even then a 42703 is a missing
    line on the settings screen, never a 500."""
    state = run(ss.get_subscription(_Pre194(store_sub("apple")), USER))
    assert state["managed_by"] == "apple"
    assert state["store_billing_issue"] is False


def test_pre_194_history_and_checkout_select_no_194_column(keys):
    db = _Pre194(pt.sub("free"))
    run(ps.create_checkout(db, USER, "pro"))
    run(ps.list_history(db, USER))
    assert not any(c in s for s in db.selected for c in _Pre194.NEW_COLUMNS)


# ═══════════════════════════════════════════════════════════════════════════
# resolve_paid_activated_at — Apple / Google are paid, the Test Store is not
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "source,paid", [("payment", True), ("apple", True), ("google", True),
                    ("test_store", False), ("code", False)],
)
def test_paid_activation_by_source(source, paid):
    row = {"plan_id": "pro", "source": source,
           "started_at": pt._iso(pt._now() - timedelta(days=2)),
           "expires_at": pt._iso(pt._now() + timedelta(days=20))}
    assert (ss.resolve_paid_activated_at(row) is not None) is paid


def test_a_lapsed_store_plan_is_not_paid():
    row = {"plan_id": "pro", "source": "apple",
           "started_at": pt._iso(pt._now() - timedelta(days=40)),
           "expires_at": pt._iso(pt._now() - timedelta(days=1))}
    assert ss.resolve_paid_activated_at(row) is None


# ═══════════════════════════════════════════════════════════════════════════
# /history, refunds, receipts, the paid path — Moyasar rows only
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("store", STORES)
def test_history_lists_moyasar_rows_only(store):
    db = pt.FakeSupabase(pt.sub("pro", source="payment", days_left=20))
    ours = pt.paid_row(db)
    pt.paid_row(db, provider=store, provider_ref=None, receipt_no=None)
    history = run(ps.list_history(db, USER))
    assert [p["payment_id"] for p in history] == [ours["payment_id"]]


@pytest.mark.parametrize("store", STORES)
def test_a_store_payment_is_never_refunded_through_moyasar(keys, monkeypatch, receipts, store):
    async def _never(*_a, **_k):
        raise AssertionError("Moyasar must not be asked to refund a store payment")

    monkeypatch.setattr(ps, "refund_at_provider", _never)
    db = pt.FakeSupabase(store_sub(store))
    row = pt.paid_row(db, provider=store, paid_at=pt._iso(pt._now()))

    exc = raises(ps.refund_payment(db, USER, row["payment_id"]))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.PAYMENT_NOT_REFUNDABLE
    assert exc.detail == ps.REFUND_STORE_PAYMENT_AR
    assert row["status"] == "paid"
    assert receipts == []
    assert "revoke_plan_grant" not in db.calls


def test_another_users_store_payment_is_still_a_404(keys):
    db = pt.FakeSupabase(store_sub("apple"))
    row = pt.paid_row(db, provider="apple", user_id=OTHER_USER)
    exc = raises(ps.refund_payment(db, USER, row["payment_id"]))
    assert exc.status_code == 404


@pytest.mark.parametrize("store", STORES)
def test_receipts_are_never_sent_for_a_store_row(receipts, store):
    db = pt.FakeSupabase()
    store_row = {"payment_id": "s", "provider": store, "user_id": USER}
    run(ps._send_payment_receipt(db, store_row))
    run(ps._send_refund_receipt(db, store_row))
    assert receipts == []

    ours = {"payment_id": "m", "provider": "moyasar", "user_id": USER}
    run(ps._send_payment_receipt(db, ours))
    run(ps._send_refund_receipt(db, ours))
    assert receipts == [("payment", "m"), ("refund", "m")]


@pytest.mark.parametrize("store", STORES)
def test_the_paid_path_writes_nothing_on_a_store_row(receipts, store):
    """status='paid' written here would draw a receipt_no (114's trigger) and
    grant_plan would stamp source='payment' over the store's."""
    db = pt.FakeSupabase(store_sub(store))
    row = pt.paid_row(db, provider=store, fulfilled_at=None)
    before = dict(row)

    result = run(ps._mark_paid_and_grant(db, row, {"id": pt.MOYASAR_ID, "status": "paid"}))

    assert result["granted"] is False
    assert row == before
    assert db.calls == [] and receipts == []
    assert ("payment_transactions", "update") not in db.writes


@pytest.mark.parametrize("store", STORES)
def test_a_moyasar_payment_naming_a_store_row_settles_nothing(keys, monkeypatch, receipts, store):
    """metadata.payment_id is ours to set, but a Moyasar payment that names a
    store row (same amount) must find no row: verify 404s, the webhook ignores."""
    db = pt.FakeSupabase(store_sub(store))
    row = pt.paid_row(db, provider=store, provider_ref=None, fulfilled_at=None)
    before = dict(row)
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(row["payment_id"], amount=9490))

    exc = raises(ps.verify_payment(db, USER, pt.MOYASAR_ID))
    assert exc.status_code == 404
    result = run(ps.handle_webhook_event(db, pt._event(row["payment_id"])))
    assert result == {"status": "ignored", "reason": "unknown_payment"}

    assert row == before
    assert "grant_plan" not in db.calls and receipts == []


# ═══════════════════════════════════════════════════════════════════════════
# In-flight checkout — a web payment settling AFTER a store purchase is held
# ═══════════════════════════════════════════════════════════════════════════


class _Logfire:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def warning(self, msg, **attrs):
        self.events.append((msg, attrs))

    def info(self, msg, **attrs):          # anything else the paid path emits
        pass


@pytest.fixture
def logfire(monkeypatch):
    rec = _Logfire()
    monkeypatch.setattr(ps, "_logfire", rec)
    return rec


def _store_lands(db, store, plan_id="pro", **over):
    """The store webhook's grant, as it leaves user_subscriptions."""
    db.tables["user_subscriptions"][0].update({
        "plan_id": plan_id, "source": store,
        "expires_at": pt._iso(pt._now() + timedelta(days=30)), **over,
    })


def _audit_events(db):
    return [(r.get("metadata") or {}).get("event") for r in db.tables["audit_logs"]]


@pytest.mark.parametrize("store", STORES)
@pytest.mark.parametrize("path", ["verify", "webhook"])
def test_a_web_payment_settling_after_a_store_purchase_is_held(
    keys, monkeypatch, receipts, logfire, store, path
):
    db = pt.FakeSupabase(pt.sub("free"))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    _store_lands(db, store)                                # …while the card form was open
    before = dict(db.tables["user_subscriptions"][0])
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(pid, amount=9490))
    db.calls.clear()

    if path == "verify":
        result = run(ps.verify_payment(db, USER, pt.MOYASAR_ID))
    else:
        result = run(ps.handle_webhook_event(db, pt._event(pid)))

    assert result["status"] in ("paid", "ok") and result["granted"] is False
    assert result["review_reason"] == ps.HOLD_REASON_STORE_MANAGED == "store_managed_at_settlement"
    row = pt._row(db, pid)
    assert row["status"] == "paid" and row["provider_ref"] == pt.MOYASAR_ID   # money recorded
    assert not row.get("fulfilled_at")                                       # never granted
    assert db.tables["user_subscriptions"][0] == before                      # the store's plan stands
    assert "grant_plan" not in db.calls
    assert "stamp_payment_prior_snapshot" not in db.calls
    assert "claim_early_adopter_seat" not in db.calls
    assert receipts == [("payment", pid)]          # a real Moyasar charge still gets its receipt
    assert "grant_held_store_managed" in _audit_events(db)
    assert [m for m, _ in logfire.events] == ["payment.store_managed_at_settlement"]
    assert logfire.events[0][1]["store"] == store
    # …and it stays self-refundable for 24h, like any held payment.
    assert ps.transaction_summary(row)["refundable"] is True


def test_a_normal_web_payment_is_unchanged(keys, monkeypatch, receipts, logfire):
    db = pt.FakeSupabase(pt.sub("free"))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(pid, amount=9490))
    db.calls.clear()

    result = run(ps.verify_payment(db, USER, pt.MOYASAR_ID))

    assert result["granted"] is True and result.get("review_reason") is None
    assert "grant_plan" in db.calls
    assert db.tables["user_subscriptions"][0]["source"] == "payment"
    assert pt._row(db, pid)["fulfilled_at"]
    assert "grant_held_store_managed" not in _audit_events(db)
    assert logfire.events == []


def test_a_lapsed_store_plan_does_not_hold_a_web_payment(keys, monkeypatch, receipts, logfire):
    db = pt.FakeSupabase(store_sub("apple", days_left=-1))
    pid = run(ps.create_checkout(db, USER, "pro"))["payment_id"]
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(pid, amount=9490))
    assert run(ps.verify_payment(db, USER, pt.MOYASAR_ID))["granted"] is True
    assert logfire.events == []


def test_a_replay_of_an_already_granted_payment_leaves_the_store_plan_alone(
    keys, monkeypatch, receipts, logfire
):
    """Granted on the web, THEN the user moved to the store, THEN Moyasar
    replays payment_paid: no hold (nothing to hold), no grant, and the store's
    own renewal opt-out is not cleared by our paid path."""
    stamped = pt._iso(pt._now())
    db = pt.FakeSupabase(store_sub("apple", renewal_cancelled_at=stamped))
    row = pt.paid_row(db)                                  # fulfilled 2h ago
    pt.patch_fetch(monkeypatch, pt.moyasar_payment(row["payment_id"], amount=9490))

    result = run(ps.handle_webhook_event(db, pt._event(row["payment_id"])))

    assert result.get("review_reason") is None
    current = db.tables["user_subscriptions"][0]
    assert current["source"] == "apple" and current["renewal_cancelled_at"] == stamped
    assert logfire.events == []


def test_the_web_paid_path_never_clears_a_store_rows_opt_out():
    stamped = pt._iso(pt._now())
    db = pt.FakeSupabase(store_sub("google", renewal_cancelled_at=stamped))
    assert ss.clear_renewal_cancellation(db, USER) is False
    assert db.tables["user_subscriptions"][0]["renewal_cancelled_at"] == stamped


@pytest.mark.parametrize("store", STORES)
def test_a_store_purchase_landing_during_a_renewal_charge_is_held(
    renewals_on, monkeypatch, logfire, store
):
    """The store wall ran before the charge; the store purchase landed during
    it. The post-charge re-read holds the money — no grant, outcome 'held'."""
    db = rt.FakeSupabase(rt.sub("pro"))
    rt.store_method(db)
    recorder = ps.charge_saved_card

    async def _charge_then_store_purchase(**kwargs):
        result = await recorder(**kwargs)
        db.tables["user_subscriptions"][0]["source"] = store
        return result

    monkeypatch.setattr(ps, "charge_saved_card", _charge_then_store_purchase)
    before_expiry = db.tables["user_subscriptions"][0]["expires_at"]

    assert rt.sweep(db) == {"scanned": 1, "held": 1}
    assert renewals_on == [9490]                           # the charge did happen…
    row = rt.renewal_rows(db)[0]
    assert row["status"] == "paid" and not row.get("fulfilled_at")   # …and is held
    assert "grant_plan" not in db.calls
    current = db.tables["user_subscriptions"][0]
    assert current["source"] == store and current["expires_at"] == before_expiry
    assert [m for m, _ in logfire.events] == ["payment.store_managed_at_settlement"]
    assert logfire.events[0][1]["path"] == "renewal"
    held = [r["metadata"] for r in db.tables["audit_logs"]
            if (r.get("metadata") or {}).get("event") == "renewal_held"]
    assert held and held[0]["reason"] == ps.HOLD_REASON_STORE_MANAGED


# ═══════════════════════════════════════════════════════════════════════════
# B5 crossover — a web refund after a store took over never touches the store's
# subscription or seat
# ═══════════════════════════════════════════════════════════════════════════


def _crossover_db(*, store="apple", days_left=30, crossover_status="pending"):
    """Web Pro paid, then the user bought in the app: the store plan runs, the
    store purchase holds a live seat, and a crossover row names the web payment."""
    db = pt.FakeSupabase(store_sub(store, days_left=days_left))
    web = pt.paid_row(db, plan_id="pro")
    db.early_adopter_seats.append({
        "seat_id": "store-seat", "user_id": USER, "payment_id": "store-pay",
        "promo_ends_at": pt._iso(pt._now() + timedelta(days=60)),
        "released_at": None, "release_reason": None, "over_capacity": False,
        "batch_id": "pro_t2_a", "plan_id": "pro", "price_tier": 2, "price_sar": "59.90",
    })
    if crossover_status is not None:
        db.tables["store_crossover_refunds"] = [{
            "id": "xo-1", "user_id": USER, "store_payment_id": "store-pay",
            "web_payment_id": web["payment_id"], "amount_sar": "40.00",
            "status": crossover_status, "decided_at": None, "provider_ref": None,
        }]
    return db, web


def _refunded_payload(pid, refunded=4000):
    return {**pt.moyasar_payment(pid, status="refunded", amount=9490), "refunded": refunded}


@pytest.mark.parametrize("path", ["webhook", "verify"])
def test_a_crossover_refund_records_the_money_and_leaves_the_store_alone(
    keys, monkeypatch, receipts, logfire, path
):
    db, web = _crossover_db()
    sub_before = dict(db.tables["user_subscriptions"][0])
    seats_before = [dict(s) for s in db.early_adopter_seats]
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"]))

    if path == "webhook":
        result = run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))
    else:
        result = run(ps.verify_payment(db, USER, pt.MOYASAR_ID))

    assert result["revoke_action"] == ps.REVOKE_ACTION_STORE_CROSSOVER
    row = pt._row(db, web["payment_id"])
    assert row["status"] == "refunded"
    assert row["refunded_amount_sar"] == "40.00"          # the partial amount, from Moyasar
    assert db.tables["user_subscriptions"][0] == sub_before      # store plan untouched
    assert db.early_adopter_seats == seats_before                # store seat untouched
    assert "revoke_plan_grant" not in db.calls
    assert "release_early_adopter_seat" not in db.calls
    xo = db.tables["store_crossover_refunds"][0]
    assert xo["status"] == "refunded" and xo["decided_at"] and xo["provider_ref"] == pt.MOYASAR_ID
    assert receipts == [("refund", web["payment_id"])]
    assert [m for m, _ in logfire.events] == ["payment.refund_after_store_crossover"]


@pytest.mark.parametrize("status", ["refunded", "failed", "skipped"])
def test_a_decided_crossover_row_is_never_rewritten(keys, monkeypatch, receipts, logfire, status):
    db, web = _crossover_db(crossover_status=status)
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"]))
    run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))
    assert db.tables["store_crossover_refunds"][0]["status"] == status
    assert "revoke_plan_grant" not in db.calls


def test_a_crossover_row_alone_is_enough_after_the_store_plan_lapsed(
    keys, monkeypatch, receipts, logfire
):
    """The owner refunds the pending crossover by hand after the store term
    ended: still no revoke and no seat release."""
    db, web = _crossover_db(days_left=-1)
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"]))
    run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))
    assert "revoke_plan_grant" not in db.calls
    assert "release_early_adopter_seat" not in db.calls
    assert db.tables["store_crossover_refunds"][0]["status"] == "refunded"


def test_a_store_plan_alone_is_enough_without_a_crossover_row(keys, monkeypatch, receipts, logfire):
    """An old web payment refunded from the dashboard while the store bills."""
    db, web = _crossover_db(crossover_status=None)
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"]))
    result = run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))
    assert result["revoke_action"] == ps.REVOKE_ACTION_STORE_CROSSOVER
    assert "revoke_plan_grant" not in db.calls
    assert db.tables["user_subscriptions"][0]["source"] == "apple"


class _NoCrossoverTable(pt.FakeSupabase):
    """A database without migration 194's store_crossover_refunds."""

    def table(self, name):
        if name == "store_crossover_refunds":
            raise RuntimeError('relation "public.store_crossover_refunds" does not exist (42P01)')
        return super().table(name)


def test_pre_194_the_missing_table_reads_as_no_crossover(keys, monkeypatch, receipts, logfire):
    db = _NoCrossoverTable(store_sub("apple"))
    web = pt.paid_row(db, plan_id="pro")
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"]))
    result = run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))
    # still skipped — the running store plan is enough on its own
    assert result["revoke_action"] == ps.REVOKE_ACTION_STORE_CROSSOVER
    assert "revoke_plan_grant" not in db.calls


@pytest.mark.parametrize("fake", [pt.FakeSupabase, _NoCrossoverTable])
def test_a_normal_web_refund_is_unchanged(keys, monkeypatch, receipts, logfire, fake):
    db = fake(pt.sub("pro", source="payment", days_left=30))
    web = pt.paid_row(db, plan_id="pro")
    pt.patch_fetch(monkeypatch, _refunded_payload(web["payment_id"], refunded=9490))

    result = run(ps.handle_webhook_event(db, pt._event(web["payment_id"], event="payment_refunded")))

    assert result["revoke_action"] != ps.REVOKE_ACTION_STORE_CROSSOVER
    assert "revoke_plan_grant" in db.calls
    assert "release_early_adopter_seat" in db.calls
    row = pt._row(db, web["payment_id"])
    assert row["status"] == "refunded"
    assert row.get("refunded_amount_sar") is None      # exactly today's write: status + payload
    assert receipts == [("refund", web["payment_id"])]
    assert logfire.events == []


def _patch_provider_refund(monkeypatch):
    called: list[tuple] = []

    async def _refund(provider_ref, amount_halalas):
        called.append((provider_ref, amount_halalas))
        return {"id": provider_ref, "status": "refunded", "refunded": amount_halalas}

    monkeypatch.setattr(ps, "refund_at_provider", _refund)
    return called


@pytest.mark.parametrize("status", ["pending", "refunded", "failed"])
def test_self_serve_refund_is_refused_while_a_crossover_is_live(keys, monkeypatch, receipts, status):
    """The unused value is (being) returned through the crossover; a self-serve
    refund on top would pay it out twice. Nothing moves."""
    db, web = _crossover_db(crossover_status=status)
    called = _patch_provider_refund(monkeypatch)
    exc = raises(ps.refund_payment(db, USER, web["payment_id"]))
    assert exc.status_code == 409
    assert exc.code is ErrorCode.PAYMENT_NOT_REFUNDABLE
    assert exc.detail == ps.REFUND_CROSSOVER_AR
    assert called == [] and receipts == []
    assert pt._row(db, web["payment_id"])["status"] == "paid"


@pytest.mark.parametrize("crossover_status", [None, "skipped"])
def test_self_serve_refund_under_a_store_plan_leaves_the_store_alone(
    keys, monkeypatch, receipts, logfire, crossover_status
):
    db, web = _crossover_db(crossover_status=crossover_status)
    sub_before = dict(db.tables["user_subscriptions"][0])
    called = _patch_provider_refund(monkeypatch)

    result = run(ps.refund_payment(db, USER, web["payment_id"]))

    assert len(called) == 1                                  # the money does go back
    assert result["status"] == "refunded"
    assert result["revoke_action"] == ps.REVOKE_ACTION_STORE_CROSSOVER
    assert db.tables["user_subscriptions"][0] == sub_before
    assert db.early_adopter_seats[0]["released_at"] is None
    assert "revoke_plan_grant" not in db.calls
    assert "release_early_adopter_seat" not in db.calls
    assert [m for m, _ in logfire.events] == ["payment.refund_after_store_crossover"]


def test_the_funding_cash_is_the_web_payment_not_a_newer_store_one():
    """The upgrade credit — and the store side's web → app crossover refund,
    which may run after the store row for the same plan is granted — value the
    WEB term at what the web customer paid."""
    db = pt.FakeSupabase(pt.sub("pro", source="payment", days_left=20))
    pt.paid_row(db, plan_id="pro", amount="59.90",
                paid_at=pt._iso(pt._now() - timedelta(days=10)))
    pt.paid_row(db, plan_id="pro", amount="94.90", provider="apple",
                paid_at=pt._iso(pt._now()))
    assert ps._funding_payment_cash(db, USER, "pro") == ps.q2("59.90")
