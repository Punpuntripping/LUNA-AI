"""A MODEL of the yearly-term + extra-usage SQL (migrations 239, 240) shared by
the in-memory Supabase stand-ins in ``test_payments.py`` and
``test_subscription_renewal.py`` (yearly_and_extra_usage.md §2).

Not a test module (no ``test_`` prefix), so pytest never collects it.
⚠ ``.gitignore`` blankets ``backend/tests/*``: this file needs ``git add -f``,
or both suites ImportError on a clean checkout.

⚠ IT IS A MODEL, NOT THE SQL. Transcribed from
``shared/db/migrations/239_yearly_subscriptions.sql`` (yearly_offer_available,
yearly_full_refund_available, yearly_checkout_price) and
``240_extra_usage.sql`` (extra_usage_grant_balances → extra_usage_state,
grant_extra_usage_for_payment, void_extra_usage_for_payment), with
``244_extra_usage_full_weekly.sql`` (grant = the weekly limit, not half) and
``245_offer_campaigns.sql`` (yearly_campaign_price). Anything that
turns on locking or the FIFO allocation must be re-verified against those
files before it is believed. grant_plan / revoke_plan_grant stay in each
suite's own fake (each models its own slice of them).

The fakes keep plans / payment_transactions in ``self.tables``; the model reads
them there. Spend is modelled as ``self.extra_spend`` events
(``{"user_id", "at", "points"}``) instead of tagged messages × llm_calls — the
allocation is what this model exists to answer.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from backend.tests.promo_ladder_model import NOT_MINE

#: The launch switch, 239b_yearly_launch.sql (owner prices 2026-12-08).
LAUNCH_PRICES: dict[str, tuple[str, str]] = {
    "pro": ("990.90", "790.90"),
    "pro_plus": ("1490.90", "1290.90"),
    "max": ("1990.90", "1790.90"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def launch_yearly(db: Any, plans: Optional[dict[str, tuple[Optional[str], Optional[str]]]] = None) -> None:
    """Run 239b's launch switch on the fake's catalog (``UPDATE plans SET
    yearly_price_sar / yearly_offer_price_sar``)."""
    for plan_id, (list_sar, offer_sar) in (plans or LAUNCH_PRICES).items():
        for row in db.tables["plans"]:
            if row.get("plan_id") == plan_id:
                row["yearly_price_sar"] = list_sar
                row["yearly_offer_price_sar"] = offer_sar


def open_campaign(
    db: Any,
    recipients: dict[str, str],
    *,
    slug: str = "new-year",
    campaign_id: str = "new_year_2027",
    title_ar: str = "عرض السنة الجديدة",
    prices: Optional[dict[str, str]] = None,
    starts_at: Optional[datetime] = None,
    ends_at: Optional[datetime] = None,
) -> dict:
    """Seed a 245 campaign on the fake (245b/245c's INSERTs). Open now by default."""
    now = _now()
    c = {
        "campaign_id": campaign_id, "title_ar": title_ar,
        "starts_at": starts_at or now - timedelta(hours=1),
        "ends_at": ends_at or now + timedelta(days=20),
        "prices": prices or {"pro": "690.90", "pro_plus": "1190.90", "max": "1690.90"},
        "recipients": dict(recipients),
    }
    db.offer_campaigns[slug] = c
    return c


class YearlyModel:
    """Mixin for the suites' FakeSupabase. Call ``_init_yearly_model()`` in
    ``__init__`` and route ``rpc`` through ``yearly_rpc`` before the promo
    model."""

    def _init_yearly_model(self) -> None:
        self.extra_usage_grants: list[dict] = []
        self.extra_spend: list[dict] = []
        # Names in here raise, like a missing function / a dropped connection.
        self.yearly_rpc_fail: set[str] = set()
        # 245 — offer campaigns by slug: {"campaign_id", "title_ar",
        # "starts_at", "ends_at", "prices": {plan: "690.90"},
        # "recipients": {user_id: plan}}. Seed with ``open_campaign(db, …)``.
        self.offer_campaigns: dict[str, dict] = {}

    # ── 239 ──────────────────────────────────────────────────────────────
    def _y_plan(self, plan_id: Any) -> Optional[dict]:
        return next((p for p in self.tables["plans"] if p.get("plan_id") == plan_id), None)

    def _yearly_offer_available(self, user_id: Any, plan_id: Any) -> bool:
        plan = self._y_plan(plan_id)
        if not plan or plan.get("yearly_price_sar") is None or plan.get("yearly_offer_price_sar") is None:
            return False
        return not any(
            t.get("user_id") == user_id and t.get("plan_id") == plan_id
            and t.get("yearly_offer") and t.get("status") in ("paid", "refunded")
            for t in self.tables["payment_transactions"]
        )

    def _yearly_full_refund_available(self, user_id: Any, exclude: Any = None) -> bool:
        return not any(
            t.get("user_id") == user_id
            and t.get("refund_policy") == "full_30d"
            and (t.get("initiated_by") or "user") == "user"
            and t.get("status") == "refunded"
            and t.get("payment_id") != exclude
            for t in self.tables["payment_transactions"]
        )

    def _yearly_checkout_price(self, user_id: Any, plan_id: Any) -> list[dict]:
        plan = self._y_plan(plan_id)
        if not plan or plan.get("yearly_price_sar") is None:
            return []
        offer = (plan.get("yearly_offer_price_sar") is not None
                 and self._yearly_offer_available(user_id, plan_id))
        return [{
            "price_sar": plan["yearly_offer_price_sar"] if offer else plan["yearly_price_sar"],
            "list_sar": plan["yearly_price_sar"],
            "offer": offer,
            # 242: the full refund is the offer's alone.
            "refund_policy": ("full_30d" if offer and self._yearly_full_refund_available(user_id)
                              else None),
        }]

    # ── 245 ──────────────────────────────────────────────────────────────
    def _yearly_campaign_price(self, user_id: Any, plan_id: Any, slug: Any) -> list[dict]:
        """yearly_campaign_price — always ONE row with a status."""
        def answer(status: str, c: Optional[dict] = None, **price: Any) -> list[dict]:
            return [{
                "price_sar": price.get("price_sar"), "list_sar": price.get("list_sar"),
                "offer": bool(price.get("offer", False)), "refund_policy": price.get("refund_policy"),
                "campaign_id": (c or {}).get("campaign_id"), "title_ar": (c or {}).get("title_ar"),
                "status": status,
            }]
        c = self.offer_campaigns.get(slug)
        if c is None:
            return answer("not_found")
        plan = self._y_plan(plan_id)
        if not plan or plan.get("yearly_price_sar") is None:
            return answer("not_on_sale", c)
        now = _now()
        if now < c["starts_at"]:
            return answer("not_started", c)
        if now >= c["ends_at"]:
            return answer("ended", c)
        if user_id not in c["recipients"]:
            return answer("not_recipient", c)
        price = c["prices"].get(plan_id)
        if c["recipients"][user_id] != plan_id or price is None:
            return answer("wrong_plan", c)
        used = any(
            t.get("user_id") == user_id and t.get("offer_campaign_id") == c["campaign_id"]
            and t.get("status") in ("paid", "refunded")
            for t in self.tables["payment_transactions"]
        )
        if used or not self._yearly_offer_available(user_id, plan_id):
            return answer("used", c)
        list_sar = plan["yearly_price_sar"]
        return answer(
            "ok", c,
            price_sar=f"{min(float(price), float(list_sar)):.2f}", list_sar=list_sar, offer=True,
            refund_policy="full_30d" if self._yearly_full_refund_available(user_id) else None,
        )

    # ── 240 ──────────────────────────────────────────────────────────────
    def extra_balances(self, user_id: Any) -> list[dict]:
        """extra_usage_grant_balances — FIFO by expiry over live, unvoided grants."""
        grants = sorted(
            (dict(g) for g in self.extra_usage_grants
             if g["user_id"] == user_id and g.get("voided_at") is None),
            key=lambda g: (g["expires_at"], g["granted_at"], g["grant_id"]),
        )
        if not grants:
            return []
        used = [0.0] * len(grants)
        v_from = min(g["granted_at"] for g in grants)
        events = sorted(
            (e for e in self.extra_spend if e["user_id"] == user_id and e["at"] >= v_from),
            key=lambda e: e["at"],
        )
        for e in events:
            left = float(e["points"])
            for i, g in enumerate(grants):
                if left <= 0:
                    break
                if g["granted_at"] <= e["at"] < g["expires_at"] and used[i] < g["points"]:
                    take = min(left, g["points"] - used[i])
                    used[i] += take
                    left -= take
        out = []
        for g, u in zip(grants, used):
            out.append({**g, "used": round(u, 2), "remaining": round(max(g["points"] - u, 0.0), 2)})
        return out

    def _extra_usage_state(self, user_id: Any) -> list[dict]:
        now = _now()
        live = [b for b in self.extra_balances(user_id)
                if b["granted_at"] <= now < b["expires_at"]]
        with_left = [b["expires_at"] for b in live if b["remaining"] > 0]
        return [{
            "granted_points": round(sum(b["points"] for b in live), 2),
            "remaining_points": round(sum(b["remaining"] for b in live), 2),
            "spent_points": round(sum(b["used"] for b in live), 2),
            "next_expires_at": _iso(min(with_left)) if with_left else None,
            "active_grants": len(live),
        }]

    def _grant_extra_usage_for_payment(self, payment_id: Any) -> float:
        pay = next((t for t in self.tables["payment_transactions"]
                    if t.get("payment_id") == payment_id), None)
        if pay is None:
            return 0.0
        existing = next((g for g in self.extra_usage_grants if g.get("payment_id") == payment_id), None)
        if existing is not None:
            return existing["points"]
        if (pay.get("user_id") is None or pay.get("status") != "paid"
                or (pay.get("billing_term") or "standard") != "yearly"
                or (pay.get("initiated_by") or "user") != "user"
                # 246: a yearly subscription paid through Tamara is granted too.
                or pay.get("provider") not in ("moyasar", "tamara")):
            return 0.0
        plan = self._y_plan(pay.get("plan_id")) or {}
        weekly = plan.get("points_weekly")
        if weekly is None:
            return 0.0
        # 244: the weekly limit itself (240 granted half).
        amount = float(math.floor(float(weekly)))
        if amount <= 0:
            return 0.0
        now = _now()
        have = sum(b["remaining"] for b in self.extra_balances(pay["user_id"])
                   if b["source"] == "yearly_subscription"
                   and b["granted_at"] <= now < b["expires_at"])
        points = round(amount - have, 2)
        if points <= 0:
            return 0.0
        self.extra_usage_grants.append({
            "grant_id": str(uuid.uuid4()), "user_id": pay["user_id"], "points": points,
            "source": "yearly_subscription", "plan_id": pay.get("plan_id"),
            "payment_id": payment_id, "granted_at": now,
            "expires_at": now + timedelta(days=365), "voided_at": None, "void_reason": None,
        })
        return points

    def _void_extra_usage_for_payment(self, payment_id: Any) -> int:
        n = 0
        for g in self.extra_usage_grants:
            if g.get("payment_id") == payment_id and g.get("voided_at") is None:
                g["voided_at"], g["void_reason"] = _now(), "refund"
                n += 1
        return n

    # ── dispatch ─────────────────────────────────────────────────────────
    def yearly_rpc(self, name: str, params: dict, row: Optional[dict]):
        """The model's answer for ``name``, or ``NOT_MINE``."""
        handled = {
            "yearly_offer_available", "yearly_full_refund_available", "yearly_checkout_price",
            "extra_usage_state", "grant_extra_usage_for_payment", "void_extra_usage_for_payment",
            "yearly_campaign_price",
        }
        if name not in handled:
            return NOT_MINE
        if name in self.yearly_rpc_fail:
            raise RuntimeError(f"simulated {name} failure")
        if name == "yearly_campaign_price":
            return self._yearly_campaign_price(
                params.get("p_user_id"), params.get("p_plan_id"), params.get("p_slug"))
        if name == "yearly_offer_available":
            return self._yearly_offer_available(params.get("p_user_id"), params.get("p_plan_id"))
        if name == "yearly_full_refund_available":
            return self._yearly_full_refund_available(
                params.get("p_user_id"), params.get("p_exclude_payment_id"))
        if name == "yearly_checkout_price":
            return self._yearly_checkout_price(params.get("p_user_id"), params.get("p_plan_id"))
        if name == "extra_usage_state":
            return self._extra_usage_state(params.get("p_user_id"))
        if name == "grant_extra_usage_for_payment":
            return self._grant_extra_usage_for_payment(params.get("p_payment_id"))
        return self._void_extra_usage_for_payment(params.get("p_payment_id"))
