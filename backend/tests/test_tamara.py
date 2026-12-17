"""Tamara — buy now, pay later on yearly plans (247, .claude/plans/tamara_bnpl.md).

Same harness as ``test_payments``: the in-memory PostgREST stand-in holds real
rows and runs the payment RPCs with their preconditions, so the REAL checkout,
settle, paid, refund and history code runs. Tamara itself is monkeypatched at
``tamara_client``'s call functions; an ``FakeTamara`` holds one order and moves
it through Tamara's statuses the way the API does (authorise only from
approved, capture only from authorised, 409 otherwise).

The load-bearing assertions:
  * the plan is granted ONLY after Tamara itself reports ``fully_captured``;
  * a webhook body / redirect parameter is never evidence — the order is
    re-fetched and must name OUR payment for OUR amount;
  * a Tamara purchase is never a card token and is yearly or nothing;
  * a refund goes back through Tamara with an explicit amount.
"""
from __future__ import annotations

import time
from types import SimpleNamespace
from datetime import timedelta
from decimal import Decimal
from typing import Any, Optional

import jwt
import pytest

from backend.app.errors import ErrorCode, LunaHTTPException
from backend.app.services import payment_method_service
from backend.app.services import payment_service as ps
from backend.app.services import tamara_client as tc
from backend.app.services import tamara_service as ts
from backend.tests.test_payments import (
    OTHER_USER,
    USER,
    FakeSupabase,
    _now,
    keys,  # noqa: F401 — fixture
    paid_row,
    run,
    sub,
)
from backend.tests.yearly_model import launch_yearly
from shared.config import get_settings

ORDER_ID = "44444444-4444-4444-4444-444444444444"
CHECKOUT_URL = "https://checkout.tamara.co/checkout/abc"
NOTIFY_SECRET = "notify-secret-for-tests"
PHONE = "0501234567"


# ═══════════════════════════════════════════════════════════════════════════
# fixtures
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def on_sale(monkeypatch):
    """AUTOUSE: yearly and Tamara are on sale to everyone here (both default
    off in production code); the gates' own tests opt back out."""
    monkeypatch.setattr(ps, "yearly_sale_enabled", lambda _u: True)
    monkeypatch.setattr(tc, "sale_enabled", lambda _u: True)


class FakeTamara:
    def __init__(self, monkeypatch, *, eligible: Optional[bool] = True):
        self.eligible = eligible
        self.order: Optional[dict] = None
        self.sessions: list[dict] = []
        self.calls: list[str] = []
        self.refunds: list[tuple[str, Decimal, str]] = []
        self.create_exc: list[Exception] = []      # raised in order by create_checkout
        self.capture_exc: Optional[Exception] = None
        self.get_exc: Optional[Exception] = None
        self.auto_approve = False
        monkeypatch.setattr(tc, "check_eligibility", self._eligibility)
        monkeypatch.setattr(tc, "create_checkout", self._create)
        monkeypatch.setattr(tc, "get_order", self._get)
        monkeypatch.setattr(tc, "authorise_order", self._authorise)
        monkeypatch.setattr(tc, "capture_order", self._capture)
        monkeypatch.setattr(tc, "refund_order", self._refund)

    async def _eligibility(self, amount, phone, email, **_k):
        self.calls.append("eligibility")
        return self.eligible

    async def _create(self, payload):
        self.calls.append("create_checkout")
        self.sessions.append(payload)
        if self.create_exc:
            raise self.create_exc.pop(0)
        self.order = {
            "order_id": ORDER_ID,
            "order_reference_id": payload["order_reference_id"],
            "order_number": payload["order_number"],
            "status": "new",
            "total_amount": dict(payload["total_amount"]),
            "items": [dict(i) for i in payload["items"]],
            "consumer": dict(payload["consumer"]),
        }
        return {"order_id": ORDER_ID, "checkout_id": "c-1", "checkout_url": CHECKOUT_URL,
                "status": "new"}

    async def _get(self, order_id):
        self.calls.append("get_order")
        if self.get_exc:
            raise self.get_exc
        if self.order is None or order_id != self.order["order_id"]:
            raise tc.TamaraNotFound("404", status=404)
        return {**self.order, "total_amount": dict(self.order["total_amount"])}

    async def _authorise(self, order_id):
        self.calls.append("authorise")
        if self.order["status"] != "approved":
            raise tc.TamaraConflict("409", status=409)
        self.order["status"] = "authorised"
        return {"order_id": order_id, "status": "authorised"}

    async def _capture(self, order_id, total, items, *, shipped_at, currency="SAR"):
        self.calls.append("capture")
        if self.capture_exc:
            raise self.capture_exc
        if self.order["status"] != "authorised":
            raise tc.TamaraConflict("409", status=409)
        assert Decimal(str(total)) == Decimal(str(self.order["total_amount"]["amount"])).quantize(Decimal("0.01"))
        self.order["status"] = "fully_captured"
        return {"order_id": order_id, "status": "fully_captured"}

    async def _refund(self, order_id, amount, comment, **_k):
        self.calls.append("refund")
        self.refunds.append((order_id, amount, comment))
        self.order and self.order.update(status="partially_refunded")
        return {"order_id": order_id, "status": "partially_refunded",
                "refunded_amount": {"amount": float(amount), "currency": "SAR"}}

    def customer_approves(self):
        self.order["status"] = "approved"


def _raises(coro) -> LunaHTTPException:
    with pytest.raises(LunaHTTPException) as ei:
        run(coro)
    return ei.value


def _open(db, tam, plan_id="pro", **kw) -> dict:
    result = run(ts.create_checkout(db, USER, plan_id, phone=kw.pop("phone", PHONE), **kw))
    db.calls.clear()
    return result


def _row(db, payment_id) -> dict:
    return next(r for r in db.tables["payment_transactions"] if r["payment_id"] == payment_id)


# ═══════════════════════════════════════════════════════════════════════════
# phone + name
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("raw", ["0501234567", "501234567", "966501234567", "+966501234567",
                                 "00966501234567", "050 123 4567", "050-123-4567", "٠٥٠١٢٣٤٥٦٧"])
def test_saudi_mobiles_normalize(raw):
    assert ts.normalize_phone(raw) == "+966501234567"


@pytest.mark.parametrize("raw", ["", "0401234567", "05012345", "+971501234567", "abc", None, "05012345678"])
def test_anything_else_is_not_a_saudi_mobile(raw):
    assert ts.normalize_phone(raw) is None


def test_one_word_names_are_sent_as_both_names():
    assert ts._split_name("محمد") == ("محمد", "محمد")
    assert ts._split_name("محمد عثمان الفلاتة") == ("محمد", "عثمان الفلاتة")
    assert ts._split_name(None) == ("عميل", "ريحان")


# ═══════════════════════════════════════════════════════════════════════════
# checkout
# ═══════════════════════════════════════════════════════════════════════════


def test_checkout_opens_a_tamara_order_for_the_yearly_price(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    result = _open(db, tam)

    assert result["checkout_url"] == CHECKOUT_URL and result["amount_sar"] == "790.90"
    row = _row(db, result["payment_id"])
    assert row["provider"] == "tamara" and row["status"] == "initiated"
    assert row["provider_ref"] == ORDER_ID
    assert (row["billing_term"], row["term_days"], row["yearly_offer"]) == ("yearly", 365, True)

    sent = tam.sessions[0]
    assert sent["order_reference_id"] == result["payment_id"]
    assert sent["total_amount"] == {"amount": 790.9, "currency": "SAR"}
    # No VAT line on a Tamara order: our receipts carry no tax language.
    assert sent["tax_amount"]["amount"] == 0 and sent["items"][0]["tax_amount"]["amount"] == 0
    assert sent["items"][0]["total_amount"] == sent["total_amount"]
    assert sent["consumer"]["phone_number"] == "+966501234567"
    assert sent["locale"] == "ar_SA" and sent["country_code"] == "SA"
    assert result["payment_id"] in sent["merchant_url"]["success"]
    assert sent["merchant_url"]["success"] == sent["merchant_url"]["cancel"] == sent["merchant_url"]["failure"]
    # Single checkout first: the customer picks the plan on Tamara's page.
    assert "payment_type" not in sent
    # The phone goes to Tamara only — never onto our row.
    assert "501234567" not in repr(row)
    # Owner 2026-12-17: Tamara gets only what it needs. risk_assessment must be
    # present (Tamara requires the object) and EMPTY (every field is optional):
    # no account age, no purchase history — privacy-ar.md promises exactly this.
    assert sent["risk_assessment"] == {}
    assert set(sent["consumer"]) <= {"first_name", "last_name", "phone_number", "email"}


@pytest.mark.parametrize("live", [False, True])
def test_a_sandbox_order_is_recorded_as_no_real_money(monkeypatch, live):
    # 2026-12-13: the first sandbox purchase on the live site was stored with
    # livemode = TRUE, i.e. counted as revenue. Sandbox → FALSE; live → default.
    monkeypatch.setattr(tc, "is_live", lambda *_a, **_k: live)
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    row = _row(db, _open(db, tam)["payment_id"])
    if live:
        assert "livemode" not in row or row["livemode"] is True
    else:
        assert row["livemode"] is False


def test_a_monthly_sale_is_never_a_tamara_sale(keys):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    err = _raises(ps.create_checkout(db, USER, "pro", provider="tamara"))
    assert err.status_code == 400 and err.code == ErrorCode.PAYMENT_PLAN_NOT_PURCHASABLE
    assert db.tables["payment_transactions"] == []


def test_a_tamara_checkout_needs_no_moyasar_key(monkeypatch):
    for var in ("MOYASAR_SECRET_KEY", "MOYASAR_PUBLISHABLE_KEY"):
        monkeypatch.delenv(var, raising=False)
    get_settings.cache_clear()
    try:
        db = FakeSupabase(sub("free"))
        launch_yearly(db)
        tam = FakeTamara(monkeypatch)
        assert _open(db, tam)["checkout_url"] == CHECKOUT_URL
    finally:
        get_settings.cache_clear()


def test_not_offered_is_403_and_writes_nothing(monkeypatch):
    monkeypatch.setattr(tc, "sale_enabled", lambda _u: False)
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    err = _raises(ts.create_checkout(db, USER, "pro", phone=PHONE))
    assert err.status_code == 403
    assert db.tables["payment_transactions"] == [] and tam.calls == []


def test_a_bad_phone_is_400_in_arabic_and_writes_nothing(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    err = _raises(ts.create_checkout(db, USER, "pro", phone="12345"))
    assert err.status_code == 400 and err.detail == ts.TAMARA_PHONE_INVALID_AR
    assert db.tables["payment_transactions"] == [] and tam.calls == []


def test_not_eligible_is_409_and_the_quote_is_closed(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch, eligible=False)
    err = _raises(ts.create_checkout(db, USER, "pro", phone=PHONE))
    assert err.status_code == 409 and err.code == ErrorCode.PAYMENT_TAMARA_NOT_ELIGIBLE
    assert "create_checkout" not in tam.calls
    assert db.tables["payment_transactions"][0]["status"] == "expired"


def test_an_unanswered_precheck_still_lets_the_customer_try(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch, eligible=None)
    assert _open(db, tam)["checkout_url"] == CHECKOUT_URL


def test_single_checkout_off_retries_once_as_pay_in_4(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    tam.create_exc = [tc.TamaraError("400", status=400, payload={
        "message": "Your order information is invalid",
        "errors": [{"error_code": "payment_type_is_required"}]})]
    assert _open(db, tam)["checkout_url"] == CHECKOUT_URL
    assert len(tam.sessions) == 2
    assert tam.sessions[1]["payment_type"] == "PAY_BY_INSTALMENTS"
    assert tam.sessions[1]["instalments"] == 4


def test_tamara_refusing_the_session_is_502_and_closes_the_quote(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    tam.create_exc = [tc.TamaraError("400", status=400, payload={"message": "amount too high"})]
    err = _raises(ts.create_checkout(db, USER, "pro", phone=PHONE))
    assert err.status_code == 502 and err.code == ErrorCode.PAYMENT_PROVIDER_ERROR
    row = db.tables["payment_transactions"][0]
    assert row["status"] == "expired" and row.get("provider_ref") is None


def test_the_card_checkout_offers_tamara_on_yearly_only(keys, monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    assert run(ps.create_checkout(db, USER, "pro", billing_term="yearly"))["tamara_available"] is True
    assert run(ps.create_checkout(db, USER, "pro"))["tamara_available"] is False
    monkeypatch.setattr(tc, "sale_enabled", lambda _u: False)
    assert run(ps.create_checkout(db, USER, "pro", billing_term="yearly"))["tamara_available"] is False


def test_the_tamara_box_carries_the_official_widget_key_only_when_offered(keys, monkeypatch):
    widget = {"public_key": "pk-test", "sandbox": True}
    monkeypatch.setattr(tc, "widget_config", lambda: widget)
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    assert run(ps.create_checkout(db, USER, "pro", billing_term="yearly"))["tamara_widget"] == widget
    assert run(ps.create_checkout(db, USER, "pro"))["tamara_widget"] is None          # monthly: no box
    monkeypatch.setattr(tc, "sale_enabled", lambda _u: False)
    assert run(ps.create_checkout(db, USER, "pro", billing_term="yearly"))["tamara_widget"] is None


@pytest.mark.parametrize("host, sandbox", [
    ("https://api-sandbox.tamara.co", True),
    ("https://api.tamara.co", False),
])
def test_the_widget_environment_follows_the_api_host(host, sandbox):
    s = SimpleNamespace(TAMARA_API_URL=host, TAMARA_PUBLIC_KEY=" pk ")
    assert tc.widget_config(s) == {"public_key": "pk", "sandbox": sandbox}
    assert tc.widget_config(SimpleNamespace(TAMARA_API_URL=host, TAMARA_PUBLIC_KEY="")) is None
    assert tc.widget_config(SimpleNamespace(TAMARA_API_URL=host, TAMARA_PUBLIC_KEY=None)) is None


def test_the_sale_gate_reads_the_flag_and_the_allowlist(monkeypatch):
    monkeypatch.undo()  # the real gate, not the autouse stand-in
    monkeypatch.setenv("TAMARA_API_TOKEN", "t")
    monkeypatch.setenv("TAMARA_ENABLED", "false")
    get_settings.cache_clear()
    try:
        assert tc.sale_enabled(USER) is False
        monkeypatch.setenv("TAMARA_ENABLED", "true")
        monkeypatch.setenv("TAMARA_USERS", f" {USER} ,")
        get_settings.cache_clear()
        assert tc.sale_enabled(USER) is True and tc.sale_enabled(OTHER_USER) is False
        monkeypatch.setenv("TAMARA_USERS", "")
        get_settings.cache_clear()
        assert tc.sale_enabled(OTHER_USER) is True
        monkeypatch.delenv("TAMARA_API_TOKEN")
        get_settings.cache_clear()
        assert tc.sale_enabled(USER) is False           # fail-closed without a token
    finally:
        get_settings.cache_clear()


# ═══════════════════════════════════════════════════════════════════════════
# settle — verify (the callback page)
# ═══════════════════════════════════════════════════════════════════════════


def test_approved_is_authorised_captured_then_granted(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    captured = []
    monkeypatch.setattr(payment_method_service, "capture_payment_method",
                        lambda *a, **k: captured.append(a))
    tam.customer_approves()

    result = run(ts.verify_order(db, USER, quote["payment_id"]))
    assert result["status"] == "paid" and result["granted"] is True
    assert [c for c in tam.calls if c in ("authorise", "capture")] == ["authorise", "capture"]
    row = _row(db, quote["payment_id"])
    assert row["status"] == "paid" and row["provider_ref"] == ORDER_ID and row["paid_at"]
    assert row["raw_payload"]["order"]["status"] == "fully_captured"
    s = db.tables["user_subscriptions"][0]
    assert s["plan_id"] == "pro" and s["billing_term"] == "yearly"
    assert ps._parse_ts(s["expires_at"]) > _now() + timedelta(days=364)
    # 247: the yearly extra usage is granted to a Tamara purchase too.
    assert [(g["points"], g["payment_id"]) for g in db.extra_usage_grants] == [(100.0, quote["payment_id"])]
    # No card behind a Tamara purchase — nothing to tokenize, ever.
    assert captured == []


def test_verify_is_idempotent_and_the_webhook_after_it_grants_nothing_new(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    run(ts.verify_order(db, USER, quote["payment_id"]))
    run(ts.verify_order(db, USER, quote["payment_id"]))
    out = run(ts.handle_notification(db, {"order_id": ORDER_ID, "event_type": "order_captured"}))
    # The shared result's own status wins, exactly like the Moyasar webhook's.
    assert out["status"] == "paid" and out["granted"] is True and out["event"] == "order_captured"
    assert tam.calls.count("capture") == 1 and tam.calls.count("authorise") == 1
    assert len(db.extra_usage_grants) == 1
    assert [n for n, _ in db.rpc_params].count("grant_extra_usage_for_payment") >= 1


def test_nothing_is_granted_before_tamara_reports_the_capture(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    tam.capture_exc = tc.TamaraError("400", status=400, payload={"message": "nope"})

    result = run(ts.verify_order(db, USER, quote["payment_id"]))
    assert result == {"status": "pending", "payment_id": quote["payment_id"], "granted": False,
                      "provider_status": "approved"}
    assert _row(db, quote["payment_id"])["status"] == "initiated"
    assert db.tables["user_subscriptions"][0]["plan_id"] == "free"

    # The next sync picks it up where it stands (authorised → capture).
    tam.capture_exc = None
    assert run(ts.verify_order(db, USER, quote["payment_id"]))["granted"] is True


def test_a_new_order_is_pending(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    result = run(ts.verify_order(db, USER, quote["payment_id"]))
    assert result["status"] == "pending" and result["provider_status"] == "new"
    assert "authorise" not in tam.calls


@pytest.mark.parametrize("status", ["declined", "expired", "canceled"])
def test_a_dead_order_marks_the_row_failed(monkeypatch, status):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.order["status"] = status
    result = run(ts.verify_order(db, USER, quote["payment_id"]))
    assert result["status"] == "failed" and result["granted"] is False
    row = _row(db, quote["payment_id"])
    assert row["status"] == "failed" and row["decline_reason"] == f"tamara:{status}"


def test_another_users_payment_is_404(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    err = _raises(ts.verify_order(db, OTHER_USER, quote["payment_id"]))
    assert err.status_code == 404
    assert "authorise" not in tam.calls


def test_a_card_payment_is_not_verifiable_as_tamara(keys, monkeypatch):
    db = FakeSupabase(sub("pro", source="payment", days_left=29))
    row = paid_row(db)
    FakeTamara(monkeypatch)
    assert _raises(ts.verify_order(db, USER, row["payment_id"])).status_code == 404


def test_an_order_for_another_amount_never_grants(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    tam.order["total_amount"] = {"amount": 1.0, "currency": "SAR"}
    err = _raises(ts.verify_order(db, USER, quote["payment_id"]))
    assert err.status_code == 400 and err.code == ErrorCode.PAYMENT_PROVIDER_ERROR
    assert "authorise" not in tam.calls
    assert _row(db, quote["payment_id"])["status"] == "initiated"


def test_an_order_naming_another_payment_never_grants(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    tam.order["order_reference_id"] = "55555555-5555-5555-5555-555555555555"
    assert _raises(ts.verify_order(db, USER, quote["payment_id"])).status_code == 400
    assert "authorise" not in tam.calls


def test_tamara_down_during_verify_is_503(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.get_exc = tc.TamaraUnavailable("down")
    assert _raises(ts.verify_order(db, USER, quote["payment_id"])).status_code == 503


def test_money_on_a_superseded_tamara_quote_is_still_honoured(keys, monkeypatch):
    """The customer opened Tamara, came back, the page opened a card quote
    (superseding the Tamara row), then finished on Tamara in the other tab."""
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    run(ps.create_checkout(db, USER, "pro", billing_term="yearly"))
    assert _row(db, quote["payment_id"])["status"] == "expired"
    tam.customer_approves()
    assert run(ts.verify_order(db, USER, quote["payment_id"]))["granted"] is True


# ═══════════════════════════════════════════════════════════════════════════
# webhook
# ═══════════════════════════════════════════════════════════════════════════


def _token(secret=NOTIFY_SECRET, *, iss="Tamara", exp_in=900):
    now = int(time.time())
    return jwt.encode({"iat": now, "exp": now + exp_in, "iss": iss}, secret, algorithm="HS256")


@pytest.fixture
def notify_secret(monkeypatch):
    monkeypatch.setenv("TAMARA_NOTIFICATION_TOKEN", NOTIFY_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_a_genuine_token_is_accepted(notify_secret):
    assert tc.verify_notification_token(_token())["iss"] == "Tamara"


@pytest.mark.parametrize("bad", [
    lambda: _token("another-secret"),
    lambda: _token(iss="Someone"),
    lambda: _token(exp_in=-3600),
    lambda: "not-a-jwt",
    lambda: "",
    lambda: None,
    lambda: jwt.encode({"iat": int(time.time()), "iss": "Tamara"}, NOTIFY_SECRET, algorithm="HS256"),
])
def test_anything_else_is_refused(notify_secret, bad):
    assert tc.verify_notification_token(bad()) is None


def test_no_notification_secret_refuses_everything(monkeypatch):
    monkeypatch.delenv("TAMARA_NOTIFICATION_TOKEN", raising=False)
    get_settings.cache_clear()
    try:
        assert tc.verify_notification_token(_token()) is None
    finally:
        get_settings.cache_clear()


def test_the_approved_webhook_settles_the_order(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    tam.customer_approves()
    # The body is a trigger: whatever it claims, the order is re-fetched.
    out = run(ts.handle_notification(db, {"order_id": ORDER_ID, "event_type": "order_approved",
                                          "order_reference_id": "forged"}))
    assert out["status"] == "paid" and out["granted"] is True
    assert _row(db, quote["payment_id"])["status"] == "paid"


def test_webhook_for_an_unknown_order_is_200(monkeypatch):
    db = FakeSupabase(sub("free"))
    FakeTamara(monkeypatch)
    out = run(ts.handle_notification(db, {"order_id": ORDER_ID, "event_type": "order_approved"}))
    assert out == {"status": "ignored", "reason": "provider_not_found"}
    out = run(ts.handle_notification(db, {"event_type": "order_approved"}))
    assert out["reason"] == "no_order_id"


def test_webhook_asks_for_a_retry_when_tamara_is_down(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    _open(db, tam)
    tam.get_exc = tc.TamaraUnavailable("down")
    with pytest.raises(ps.WebhookRetryable):
        run(ts.handle_notification(db, {"order_id": ORDER_ID, "event_type": "order_approved"}))


def test_webhook_route_refuses_a_bad_token(notify_secret):
    from fastapi.testclient import TestClient
    from fastapi import FastAPI
    from backend.app.api.payments import router
    from backend.app.deps import get_supabase
    from backend.app.errors import luna_exception_handler

    app = FastAPI()
    app.add_exception_handler(LunaHTTPException, luna_exception_handler)
    app.include_router(router, prefix="/api/v1/payments")
    app.dependency_overrides[get_supabase] = lambda: FakeSupabase(sub("free"))
    client = TestClient(app)
    r = client.post("/api/v1/payments/webhook/tamara", json={"order_id": ORDER_ID})
    assert r.status_code == 401
    r = client.post(f"/api/v1/payments/webhook/tamara?tamaraToken={_token('wrong')}",
                    json={"order_id": ORDER_ID})
    assert r.status_code == 401


# ═══════════════════════════════════════════════════════════════════════════
# refund + history
# ═══════════════════════════════════════════════════════════════════════════


def _paid_tamara(db, monkeypatch, plan_id="pro") -> tuple[FakeTamara, dict]:
    launch_yearly(db)
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam, plan_id)
    tam.customer_approves()
    assert run(ts.verify_order(db, USER, quote["payment_id"]))["granted"] is True
    return tam, quote


def test_a_first_year_offer_refunds_in_full_through_tamara(monkeypatch):
    db = FakeSupabase(sub("free"))
    tam, quote = _paid_tamara(db, monkeypatch)
    db.calls.clear()
    result = run(ps.refund_payment(db, USER, quote["payment_id"]))
    assert tam.refunds == [(ORDER_ID, Decimal("790.90"), f"Rayhan refund {quote['payment_id']}")]
    assert result["status"] == "refunded" and result["refunded_amount_sar"] == "790.90"
    assert result["refund_fee_sar"] == "0.00"
    names = [n for n, _ in db.rpc_params]
    assert "revoke_plan_grant" in names and "void_extra_usage_for_payment" in names
    assert db.extra_usage_grants[0]["voided_at"] is not None

    # Tamara's refund event after it changes nothing more.
    out = run(ts.handle_notification(db, {"order_id": ORDER_ID, "event_type": "order_refunded"}))
    assert out["status"] == "refunded" and out["event"] == "order_refunded"
    assert _row(db, quote["payment_id"])["status"] == "refunded"


def test_a_list_price_yearly_refund_keeps_the_fee(monkeypatch):
    db = FakeSupabase(sub("free"))
    launch_yearly(db)
    # The offer is used → the yearly list price, 30 days, fee deducted.
    used = paid_row(db, "pro", "790.90", billing_term="yearly", term_days=365, yearly_offer=True,
                    status="refunded", refund_policy="full_30d", provider="moyasar")
    assert used
    tam = FakeTamara(monkeypatch)
    quote = _open(db, tam)
    assert quote["amount_sar"] == "990.90"
    tam.customer_approves()
    run(ts.verify_order(db, USER, quote["payment_id"]))
    result = run(ps.refund_payment(db, USER, quote["payment_id"]))
    fee = Decimal(ps.TAMARA_REFUND_FEE_HALALAS) / 100
    assert tam.refunds[0][1] == Decimal("990.90") - fee
    assert result["refund_fee_sar"] == f"{fee:.2f}"


def test_history_lists_tamara_purchases(monkeypatch):
    db = FakeSupabase(sub("free"))
    _tam, quote = _paid_tamara(db, monkeypatch)
    rows = run(ps.list_history(db, USER))
    mine = [r for r in rows if r["payment_id"] == quote["payment_id"]]
    assert mine and mine[0]["provider"] == "tamara" and mine[0]["refundable"] is True


# ─────────────── receipts name Tamara (go-live checklist: "Post-Order") ───────


def test_receipts_name_tamara_as_the_payment_method():
    from datetime import datetime, timezone
    from backend.app.services.receipt_service import (
        TAMARA_METHOD_AR, render_payment_receipt, render_refund_receipt,
    )
    at = datetime(2026, 12, 13, tzinfo=timezone.utc)
    _, paid = render_payment_receipt(
        receipt_no=9, customer_name="x", amount_sar="790.90", paid_at=at, provider="tamara"
    )
    _, refund = render_refund_receipt(
        receipt_no=9, customer_name="x", refunded_amount_sar="790.90",
        refunded_at=at, provider="tamara",
    )
    assert TAMARA_METHOD_AR in paid and TAMARA_METHOD_AR in refund
    assert "تمارا" in refund and "البنك المُصدر" not in refund
    # A card receipt is unchanged: no method line.
    _, card = render_payment_receipt(
        receipt_no=9, customer_name="x", amount_sar="790.90", paid_at=at, provider="moyasar"
    )
    assert TAMARA_METHOD_AR not in card and "طريقة الدفع" not in card
    for blob in (paid, refund):
        for token in ("ضريب", "فاتورة", "VAT"):
            assert token not in blob
