"""App Store Connect catalog setup for Rayhan (Phase 4b). Dry-run by default.

Creates, idempotently (lists first, skips what exists, reports drift):
  - subscription group «ريحان» + ar-SA / en-US group localizations;
  - auto-renewable rayhan_pro_monthly, rayhan_pro_plus_monthly, rayhan_max_monthly (ONE_MONTH),
    ar-SA + en-US localizations, availability in SAU, SAR price;
  - intro offers (PAY_AS_YOU_GO, ONE_MONTH x batch months) per the live intro rows (spec 08 section 1.3);
  - promotional offers, offer code = batch id, per the live promotional rows (none since 2026-12-02);
  - non-renewing rayhan_basic_7d (In-App Purchases v2, NON_RENEWING_SUBSCRIPTION), localizations,
    availability, SAR price schedule.

Endpoints and request schemas were checked against Apple's App Store Connect OpenAPI spec 4.5.1
(downloaded 2026-10-28). Auth: ES256 JWT from a team API key (role App Manager), aud appstoreconnect-v1,
lifetime <= 20 min (Apple "Generating Tokens for API Requests").

  python scripts/store/asc_setup.py --check-prices          # first: which SAR points exist?
  python scripts/store/asc_setup.py --from-db               # dry-run plan (lists live state if creds set)
  python scripts/store/asc_setup.py --from-db --apply       # perform it

Prices: every web SAR price goes through catalog.json apple.price_points (the owner's .99 rule,
2026-12-02: Apple has no SAR point ending in .90), so 94.90 on the web is exactly 94.99 on Apple.

Credentials (args or env): --key-id/ASC_KEY_ID, --issuer-id/ASC_ISSUER_ID,
--p8/ASC_PRIVATE_KEY_PATH (path to AuthKey_XXXX.p8). Without them the script prints the full plan offline.
"""
from __future__ import annotations

import argparse
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import store_common as sc

ASC_BASE = "https://api.appstoreconnect.apple.com"
OFFER_DURATION = "ONE_MONTH"       # every batch month is one monthly period
OFFER_MODE = "PAY_AS_YOU_GO"
PLAN_TYPE = "UPFRONT"              # standard billing; MONTHLY = Apple's 12-month-commitment plan (not used)


# ─────────────────────────────────────────────────────────────── auth + client
def make_asc_token(key_id: str, issuer_id: str, private_key_pem: str, now: int | None = None,
                   lifetime: int = 900) -> str:
    import jwt  # PyJWT[crypto]
    if lifetime > 1200:
        raise ValueError("App Store Connect rejects tokens living more than 20 minutes")
    iat = int(now if now is not None else time.time())
    payload = {"iss": issuer_id, "iat": iat, "exp": iat + lifetime, "aud": "appstoreconnect-v1"}
    return jwt.encode(payload, private_key_pem, algorithm="ES256", headers={"kid": key_id, "typ": "JWT"})


class AscApi:
    def __init__(self, key_id: str, issuer_id: str, private_key_pem: str):
        import httpx
        self.key_id, self.issuer_id, self._pem = key_id, issuer_id, private_key_pem
        self._token, self._exp = "", 0.0
        self.client = httpx.Client(base_url=ASC_BASE, timeout=60)

    def _headers(self) -> dict[str, str]:
        if time.time() > self._exp - 60:
            self._token = make_asc_token(self.key_id, self.issuer_id, self._pem)
            self._exp = time.time() + 900
        return {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}

    def get(self, path: str, params: dict[str, Any] | None = None, ok_404: bool = False) -> Any:
        return sc.http_request(self.client, "GET", path, headers=self._headers(), params=params, ok_404=ok_404)

    def get_all(self, path: str, params: dict[str, Any] | None = None) -> tuple[list[dict], list[dict]]:
        data: list[dict] = []
        included: list[dict] = []
        doc = self.get(path, params)
        while True:
            chunk = doc.get("data") or []
            data.extend(chunk if isinstance(chunk, list) else [chunk])
            included.extend(doc.get("included") or [])
            nxt = (doc.get("links") or {}).get("next")
            if not nxt:
                return data, included
            doc = self.get(nxt)

    def post(self, path: str, body: Any) -> Any:
        return sc.http_request(self.client, "POST", path, headers=self._headers(), json_body=body)

    def patch(self, path: str, body: Any) -> Any:
        return sc.http_request(self.client, "PATCH", path, headers=self._headers(), json_body=body)

    def delete(self, path: str) -> Any:
        return sc.http_request(self.client, "DELETE", path, headers=self._headers())


def api_from_args(args) -> AscApi | None:
    key_id = sc.env_or(args.key_id, "ASC_KEY_ID")
    issuer = sc.env_or(args.issuer_id, "ASC_ISSUER_ID")
    p8 = sc.env_or(args.p8, "ASC_PRIVATE_KEY_PATH")
    if not (key_id and issuer and p8):
        return None
    pem = Path(p8).read_text(encoding="utf-8")
    return AscApi(key_id, issuer, pem)


def rel(type_: str, id_: str) -> dict[str, Any]:
    return {"data": {"type": type_, "id": id_}}


# ─────────────────────────────────────────────────────────────── price points
def price_grid(api: AscApi | None, kind: str, owner_id: str, territory: str) -> dict[Decimal, str]:
    """customerPrice (SAR) -> price point id, for one territory."""
    if api is None or sc.is_placeholder(owner_id):
        return {}
    if kind == "subscription":
        data, _ = api.get_all(f"/v1/subscriptions/{owner_id}/pricePoints",
                              {"filter[territory]": territory, "limit": 8000})
    elif kind == "iap":
        data, _ = api.get_all(f"/v2/inAppPurchases/{owner_id}/pricePoints",
                              {"filter[territory]": territory, "limit": 8000})
    elif kind == "app":
        data, _ = api.get_all(f"/v1/apps/{owner_id}/appPricePoints", {"filter[territory]": territory, "limit": 200})
    else:
        raise ValueError(kind)
    grid: dict[Decimal, str] = {}
    for pp in data:
        cp = (pp.get("attributes") or {}).get("customerPrice")
        if cp is not None:
            grid.setdefault(sc.dec(cp), pp["id"])
    return grid


def nearest(grid_prices: list[Decimal], target: Decimal) -> tuple[bool, Decimal | None, Decimal | None]:
    """(exact?, nearest below, nearest above) for a sorted price list."""
    below = max((p for p in grid_prices if p < target), default=None)
    above = min((p for p in grid_prices if p > target), default=None)
    return (target in grid_prices, below, above)


def pick_point(grid: dict[Decimal, str], target: Decimal, allow_nearest: bool) -> tuple[str | None, Decimal | None]:
    if target in grid:
        return grid[target], target
    if not grid or not allow_nearest:
        return None, None
    best = min(grid, key=lambda p: (abs(p - target), p))
    return grid[best], best


# ─────────────────────────────────────────────────────────────── lookups
def find_app(api: AscApi | None, bundle_id: str) -> str:
    if api is None:
        return f"<app id of {bundle_id}>"
    data, _ = api.get_all("/v1/apps", {"filter[bundleId]": bundle_id, "limit": 200})
    for app in data:
        if (app.get("attributes") or {}).get("bundleId") == bundle_id:
            return app["id"]
    sc.die(f"no app record with bundle id {bundle_id} in App Store Connect. Create it first "
           "(runbook 09, Apple step 'app record').")
    return ""


def find_group(api: AscApi | None, app_id: str, reference_name: str) -> str | None:
    if api is None or sc.is_placeholder(app_id):
        return None
    data, _ = api.get_all(f"/v1/apps/{app_id}/subscriptionGroups", {"limit": 200})
    for g in data:
        if (g.get("attributes") or {}).get("referenceName") == reference_name:
            return g["id"]
    return None


def list_subscriptions(api: AscApi | None, group_id: str | None) -> dict[str, dict]:
    if api is None or not group_id or sc.is_placeholder(group_id):
        return {}
    data, _ = api.get_all(f"/v1/subscriptionGroups/{group_id}/subscriptions", {"limit": 200})
    return {s["attributes"]["productId"]: s for s in data}


def find_iap(api: AscApi | None, app_id: str, product_id: str) -> dict | None:
    if api is None or sc.is_placeholder(app_id):
        return None
    data, _ = api.get_all(f"/v1/apps/{app_id}/inAppPurchasesV2", {"filter[productId]": product_id, "limit": 200})
    for iap in data:
        if (iap.get("attributes") or {}).get("productId") == product_id:
            return iap
    return None


def included_price_points(included: list[dict]) -> dict[str, Decimal]:
    return {i["id"]: sc.dec(i["attributes"]["customerPrice"]) for i in included
            if i.get("type") in ("subscriptionPricePoints", "inAppPurchasePricePoints")
            and (i.get("attributes") or {}).get("customerPrice") is not None}


# ─────────────────────────────────────────────────────────────── check prices
def check_prices(api: AscApi | None, cat: sc.Catalog, app_id: str, territory: str) -> int:
    targets = cat.target_prices()
    sub_targets = sorted({cat.apple_price(b.price_sar) for b in cat.offered_batches()}
                         | {cat.apple_price(cat.plan_prices[s["plan_id"]]) for s in cat.apple["subscriptions"]})
    basic_targets = sorted({cat.apple_price(cat.plan_prices[c["plan_id"]]) for c in cat.apple["non_renewing"]})
    print(f"\nTarget SAR prices ({cat.price_source}), web -> Apple: "
          + ", ".join(f"{sc.money_str(p)} -> {sc.money_str(cat.apple_price(p))}" for p in targets))
    if api is None:
        print("\nOFFLINE: no ASC credentials. With them this mode makes only these GET calls:")
        print(f"  GET {ASC_BASE}/v1/apps?filter[bundleId]={cat.bundle_id}")
        print(f"  GET {ASC_BASE}/v1/subscriptions/{{an existing subscription id}}/pricePoints?filter[territory]={territory}&limit=8000")
        print(f"  GET {ASC_BASE}/v2/inAppPurchases/{{rayhan_basic_7d id}}/pricePoints?filter[territory]={territory}&limit=8000")
        print(f"  (fallback, before any product exists) GET {ASC_BASE}/v1/apps/{{app id}}/appPricePoints?filter[territory]={territory}&limit=200")
        return 0
    group_id = find_group(api, app_id, cat.apple["subscription_group"]["reference_name"])
    subs = list_subscriptions(api, group_id)
    sub_grid: dict[Decimal, str] = {}
    sub_src = ""
    if subs:
        pid, s = next(iter(subs.items()))
        sub_grid = price_grid(api, "subscription", s["id"], territory)
        sub_src = f"subscription price points of {pid}"
    basic = find_iap(api, app_id, cat.apple["non_renewing"][0]["product_id"])
    iap_grid = price_grid(api, "iap", basic["id"], territory) if basic else {}
    app_grid: dict[Decimal, str] = {}
    if not sub_grid or not iap_grid:
        app_grid = price_grid(api, "app", app_id, territory)
    if not sub_grid:
        sub_grid, sub_src = app_grid, ("app price points (no subscription exists yet; Apple uses one 800-point "
                                       "grid per currency — re-run after the subscriptions exist to confirm)")
    iap_src = f"in-app purchase price points of {cat.apple['non_renewing'][0]['product_id']}" if iap_grid else "app price points"
    if not iap_grid:
        iap_grid = app_grid
    missing = 0
    for label, grid, src, prices in (
        ("subscriptions + offers", sub_grid, sub_src, sub_targets),
        ("rayhan_basic_7d", iap_grid, iap_src, basic_targets),
    ):
        print(f"\n{label}: {territory} grid from {src} ({len(grid)} points)")
        print(f"  {'target':>8}  {'exact':5}  {'nearest below':>13}  {'nearest above':>13}")
        gp = sorted(grid)
        if not gp:
            print("  0 price points returned: is the Paid Apps agreement Active (runbook 09 A6)?")
        for t in prices:
            exact, below, above = nearest(gp, t)
            missing += 0 if exact else 1
            print(f"  {sc.money_str(t):>8}  {'yes' if exact else 'NO':5}  "
                  f"{sc.money_str(below) if below is not None else '-':>13}  {sc.money_str(above) if above is not None else '-':>13}")
    if missing:
        print(f"\n{missing} target price(s) have no exact SAR point. Owner decision: pick the nearest points and "
              "move the web prices (promo_batches / plans / frontend lib/pricing.ts) to match, or pass "
              "--allow-nearest to asc_setup.py --apply. Exit code 2.")
        return 2
    print("\nEvery target price has an exact SAR point.")
    return 0


# ─────────────────────────────────────────────────────────────── setup steps
def ensure_group(r: sc.Runner, api: AscApi | None, cat: sc.Catalog, app_id: str) -> str:
    cfg = cat.apple["subscription_group"]
    r.section(f"Subscription group «{cfg['reference_name']}»")
    gid = find_group(api, app_id, cfg["reference_name"])
    if gid:
        r.skip("subscription group", f"exists ({gid})")
    else:
        body = {"data": {"type": "subscriptionGroups", "attributes": {"referenceName": cfg["reference_name"]},
                         "relationships": {"app": rel("apps", app_id)}}}
        gid = r.write("create subscription group", "POST", "/v1/subscriptionGroups", body,
                      fn=lambda: api.post("/v1/subscriptionGroups", body)["data"]["id"],
                      placeholder=sc.placeholder("group", cfg["reference_name"]))
    existing: dict[str, dict] = {}
    if api is not None and not sc.is_placeholder(gid):
        data, _ = api.get_all(f"/v1/subscriptionGroups/{gid}/subscriptionGroupLocalizations", {"limit": 200})
        existing = {d["attributes"]["locale"]: d for d in data}
    for locale, loc in cfg["localizations"].items():
        if locale in existing:
            have = existing[locale]["attributes"].get("name")
            r.check(f"group localization {locale}", have == loc["name"], "exists",
                    f"name is «{have}», catalog says «{loc['name']}»")
            continue
        body = {"data": {"type": "subscriptionGroupLocalizations", "attributes": {"name": loc["name"], "locale": locale},
                         "relationships": {"subscriptionGroup": rel("subscriptionGroups", gid)}}}
        r.write(f"group localization {locale}", "POST", "/v1/subscriptionGroupLocalizations", body,
                fn=lambda b=body: api.post("/v1/subscriptionGroupLocalizations", b))
    return gid


def ensure_localizations(r: sc.Runner, api: AscApi | None, sid: str, locs: dict, *, list_path: str,
                         create_path: str, type_: str, rel_name: str, rel_type: str, label: str) -> None:
    existing: dict[str, dict] = {}
    if api is not None and not sc.is_placeholder(sid):
        data, _ = api.get_all(list_path.format(id=sid), {"limit": 200})
        existing = {d["attributes"]["locale"]: d for d in data}
    for locale, loc in locs.items():
        if locale in existing:
            a = existing[locale]["attributes"]
            if a.get("name") == loc["name"] and (a.get("description") or "") == loc["description"]:
                r.skip(f"{label} localization {locale}")
            else:
                r.drift(f"{label} localization {locale}",
                        f"store has «{a.get('name')}» / «{a.get('description')}»; edit in ASC or PATCH {create_path}/{existing[locale]['id']}")
            continue
        body = {"data": {"type": type_, "attributes": {"name": loc["name"], "locale": locale, "description": loc["description"]},
                         "relationships": {rel_name: rel(rel_type, sid)}}}
        r.write(f"{label} localization {locale}", "POST", create_path, body, fn=lambda b=body: api.post(create_path, b))


def ensure_subscription_availability(r: sc.Runner, api: AscApi | None, sid: str, territory: str, label: str,
                                     legacy: bool) -> None:
    if api is not None and not sc.is_placeholder(sid):
        data, _ = api.get_all(f"/v1/subscriptions/{sid}/planAvailabilities",
                              {"include": "availableTerritories", "limit[availableTerritories]": 50})
        for pa in data:
            if (pa.get("attributes") or {}).get("planType", PLAN_TYPE) != PLAN_TYPE:
                continue
            terr = {t["id"] for t in ((pa.get("relationships") or {}).get("availableTerritories") or {}).get("data") or []}
            if territory in terr:
                r.skip(f"{label} availability", f"{territory} available")
            else:
                r.drift(f"{label} availability", f"{territory} missing (has {sorted(terr)[:8]}…); add it in ASC → Availability")
            return
    if legacy:
        body = {"data": {"type": "subscriptionAvailabilities", "attributes": {"availableInNewTerritories": False},
                         "relationships": {"subscription": rel("subscriptions", sid),
                                           "availableTerritories": {"data": [{"type": "territories", "id": territory}]}}}}
        path = "/v1/subscriptionAvailabilities"
    else:
        body = {"data": {"type": "subscriptionPlanAvailabilities",
                         "attributes": {"availableInNewTerritories": False, "planType": PLAN_TYPE},
                         "relationships": {"subscription": rel("subscriptions", sid),
                                           "availableTerritories": {"data": [{"type": "territories", "id": territory}]}}}}
        path = "/v1/subscriptionPlanAvailabilities"
    r.write(f"{label} availability: {territory} only", "POST", path, body, fn=lambda: api.post(path, body))


def resolve_point(r: sc.Runner, grid: dict[Decimal, str], target: Decimal, sid_or_iap: str, what: str,
                  allow_nearest: bool) -> str:
    if not grid:
        return f"<pricePoint {sc.money_str(target)} SAR of {sid_or_iap} (resolved at run time)>"
    pid, used = pick_point(grid, target, allow_nearest)
    if pid is None:
        raise sc.StoreScriptError(f"{what}: no exact SAR {sc.money_str(target)} price point. Run --check-prices; "
                                  "decide with the owner; then --allow-nearest or move the web price.")
    if used != target:
        r.warn(f"{what}: using nearest point {sc.money_str(used)} instead of {sc.money_str(target)} — the web price must move to match")
    return pid


def ensure_subscription(r: sc.Runner, api: AscApi | None, cat: sc.Catalog, gid: str, subs: dict[str, dict],
                        cfg: dict, args) -> None:
    pid = cfg["product_id"]
    territory = cat.apple["territory"]
    plan_price = cat.apple_price(cat.plan_prices[cfg["plan_id"]])
    r.section(f"{pid} (plan {cfg['plan_id']}, regular {sc.money_str(plan_price)} SAR on Apple, "
              f"web {sc.money_str(cat.plan_prices[cfg['plan_id']])})")
    if pid in subs:
        sid = subs[pid]["id"]
        a = subs[pid]["attributes"]
        r.skip(pid, f"exists ({sid}, state {a.get('state')})")
        if a.get("subscriptionPeriod") != cfg["period"]:
            r.drift(pid, f"period {a.get('subscriptionPeriod')} != {cfg['period']} (immutable after approval)")
        if a.get("groupLevel") not in (None, cfg["group_level"]):
            r.drift(pid, f"group level {a.get('groupLevel')} != {cfg['group_level']} (ASC → group → reorder levels)")
    else:
        body = {"data": {"type": "subscriptions",
                         "attributes": {"name": cfg["reference_name"], "productId": pid, "familySharable": False,
                                        "subscriptionPeriod": cfg["period"], "reviewNote": cfg["review_note"],
                                        "groupLevel": cfg["group_level"]},
                         "relationships": {"group": rel("subscriptionGroups", gid)}}}
        sid = r.write(f"create auto-renewable {pid}", "POST", "/v1/subscriptions", body,
                      fn=lambda: api.post("/v1/subscriptions", body)["data"]["id"],
                      placeholder=sc.placeholder("subscription", pid))

    ensure_localizations(r, api, sid, cfg["localizations"], list_path="/v1/subscriptions/{id}/subscriptionLocalizations",
                         create_path="/v1/subscriptionLocalizations", type_="subscriptionLocalizations",
                         rel_name="subscription", rel_type="subscriptions", label=pid)
    ensure_subscription_availability(r, api, sid, territory, pid, args.legacy_availability)

    online = api is not None and not sc.is_placeholder(sid)
    grid = price_grid(api, "subscription", sid, territory) if online else {}
    if online and not grid:
        r.warn(f"{pid}: no {territory} price points returned (is the Paid Apps agreement active?)")

    # ---- regular price
    current: list[Decimal] = []
    if online:
        data, inc = api.get_all(f"/v1/subscriptions/{sid}/prices",
                                {"filter[territory]": territory, "include": "subscriptionPricePoint", "limit": 200})
        pts = included_price_points(inc)
        current = [pts.get(((p.get("relationships") or {}).get("subscriptionPricePoint") or {}).get("data", {}).get("id"))
                   for p in data]
        current = [c for c in current if c is not None]
    if plan_price in current:
        r.skip(f"{pid} price", f"{sc.money_str(plan_price)} SAR in {territory}")
    elif current:
        r.drift(f"{pid} price", f"{territory} has {', '.join(sc.money_str(c) for c in current)}; catalog/DB says "
                f"{sc.money_str(plan_price)}. A change is a scheduled price change in ASC (decide preserveCurrentPrice) — not automated.")
    else:
        ppid = resolve_point(r, grid, plan_price, sid, f"{pid} price", args.allow_nearest)
        body = {"data": {"type": "subscriptionPrices", "attributes": {"preserveCurrentPrice": False},
                         "relationships": {"subscription": rel("subscriptions", sid), "territory": rel("territories", territory),
                                           "subscriptionPricePoint": rel("subscriptionPricePoints", ppid)}}}
        r.write(f"{pid} price {sc.money_str(plan_price)} SAR ({territory})", "POST", "/v1/subscriptionPrices", body,
                fn=lambda: api.post("/v1/subscriptionPrices", body))

    ensure_intro(r, api, cat, sid, pid, grid, args)
    ensure_promotional(r, api, cat, sid, pid, grid, args)


def intro_body(sid: str, territory: str, months: int, ppid: str) -> dict:
    return {"data": {"type": "subscriptionIntroductoryOffers",
                     "attributes": {"duration": OFFER_DURATION, "offerMode": OFFER_MODE, "numberOfPeriods": months},
                     "relationships": {"subscription": rel("subscriptions", sid), "territory": rel("territories", territory),
                                       "subscriptionPricePoint": rel("subscriptionPricePoints", ppid)}}}


def promo_body(sid: str, territory: str, batch: sc.Batch, ppid: str, price: Decimal | None = None) -> dict:
    local_id = "${price-" + territory.lower() + "}"
    shown = batch.price_sar if price is None else price
    return {"data": {"type": "subscriptionPromotionalOffers",
                     "attributes": {"name": f"{batch.batch_id} {sc.money_str(shown)} x{batch.months}",
                                    "offerCode": batch.batch_id, "duration": OFFER_DURATION, "offerMode": OFFER_MODE,
                                    "numberOfPeriods": batch.months},
                     "relationships": {"subscription": rel("subscriptions", sid),
                                       "prices": {"data": [{"type": "subscriptionPromotionalOfferPrices", "id": local_id}]}}},
            "included": [{"type": "subscriptionPromotionalOfferPrices", "id": local_id,
                          "relationships": {"territory": rel("territories", territory),
                                            "subscriptionPricePoint": rel("subscriptionPricePoints", ppid)}}]}


def list_intros(api: AscApi | None, sid: str, territory: str) -> list[tuple[dict, Decimal | None]]:
    if api is None or sc.is_placeholder(sid):
        return []
    data, inc = api.get_all(f"/v1/subscriptions/{sid}/introductoryOffers",
                            {"filter[territory]": territory, "include": "subscriptionPricePoint", "limit": 200})
    pts = included_price_points(inc)
    return [(o, pts.get(((o.get("relationships") or {}).get("subscriptionPricePoint") or {}).get("data", {}).get("id")))
            for o in data]


def intro_matches(offer: dict, price: Decimal | None, batch: sc.Batch, apple_price: Decimal | None = None) -> bool:
    a = offer.get("attributes") or {}
    want = batch.price_sar if apple_price is None else apple_price
    return (a.get("offerMode") == OFFER_MODE and a.get("duration") == OFFER_DURATION
            and a.get("numberOfPeriods") == batch.months and price == want)


def ensure_intro(r, api, cat, sid, pid, grid, args) -> None:
    territory = cat.apple["territory"]
    rows = [x for x in cat.live_rows("apple", pid) if x.offer_kind == "intro"]
    existing = list_intros(api, sid, territory)
    if not rows:
        if existing:
            r.warn(f"{pid}: Apple has an intro offer but no live store_offer_batches intro row maps it")
        else:
            r.skip(f"{pid} intro offer", "none mapped, none on Apple")
        return
    batch = cat.batch(rows[0].batch_id)
    price_apple = cat.apple_price(batch.price_sar)
    want = (f"{sc.money_str(price_apple)} SAR x {batch.months} month(s) "
            f"({batch.batch_id}, web {sc.money_str(batch.price_sar)})")
    if existing:
        for offer, price in existing:
            if intro_matches(offer, price, batch, price_apple):
                r.skip(f"{pid} intro offer", want)
            else:
                a = offer.get("attributes") or {}
                r.drift(f"{pid} intro offer", f"Apple has {a.get('offerMode')} {sc.money_str(price) if price else '?'} x "
                        f"{a.get('numberOfPeriods')}, want {want}. Intro offers can't be edited: "
                        f"python scripts/store/rollover_batch.py <old batch> {batch.batch_id}")
        return
    ppid = resolve_point(r, grid, price_apple, sid, f"{pid} intro", args.allow_nearest)
    body = intro_body(sid, territory, batch.months, ppid)
    r.write(f"{pid} intro offer {want}", "POST", "/v1/subscriptionIntroductoryOffers", body,
            fn=lambda: api.post("/v1/subscriptionIntroductoryOffers", body))


def list_promos(api: AscApi | None, sid: str) -> dict[str, dict]:
    if api is None or sc.is_placeholder(sid):
        return {}
    data, _ = api.get_all(f"/v1/subscriptions/{sid}/promotionalOffers", {"limit": 200})
    return {(o.get("attributes") or {}).get("offerCode"): o for o in data}


def promo_price(api: AscApi, offer_id: str, territory: str) -> Decimal | None:
    data, inc = api.get_all(f"/v1/subscriptionPromotionalOffers/{offer_id}/prices",
                            {"filter[territory]": territory, "include": "subscriptionPricePoint", "limit": 200})
    pts = included_price_points(inc)
    for p in data:
        ref = ((p.get("relationships") or {}).get("subscriptionPricePoint") or {}).get("data") or {}
        if ref.get("id") in pts:
            return pts[ref["id"]]
    return None


def ensure_promotional(r, api, cat, sid, pid, grid, args) -> None:
    territory = cat.apple["territory"]
    rows = [x for x in cat.live_rows("apple", pid) if x.offer_kind == "promotional"]
    existing = list_promos(api, sid)
    if len(existing) + sum(1 for x in rows if x.offer_ref not in existing) > 10:
        r.warn(f"{pid}: Apple allows at most 10 active promotional offers per subscription")
    for row in rows:
        batch = cat.batch(row.batch_id)
        price_apple = cat.apple_price(batch.price_sar)
        want = f"code {batch.batch_id}: {sc.money_str(price_apple)} SAR x {batch.months}"
        if row.offer_ref in existing:
            o = existing[row.offer_ref]
            a = o.get("attributes") or {}
            price = promo_price(api, o["id"], territory) if api else None
            if (a.get("offerMode"), a.get("duration"), a.get("numberOfPeriods"), price) == (
                    OFFER_MODE, OFFER_DURATION, batch.months, price_apple):
                r.skip(f"{pid} promotional", want)
            else:
                r.drift(f"{pid} promotional {row.offer_ref}",
                        f"Apple has {a.get('offerMode')} x{a.get('numberOfPeriods')} at {sc.money_str(price) if price else '?'}; "
                        f"want {want}. Only the price can be edited (ASC → subscription → Promotional Offers).")
            continue
        ppid = resolve_point(r, grid, price_apple, sid, f"{pid} promotional {batch.batch_id}", args.allow_nearest)
        body = promo_body(sid, territory, batch, ppid, price_apple)
        r.write(f"{pid} promotional offer {want}", "POST", "/v1/subscriptionPromotionalOffers", body,
                fn=lambda b=body: api.post("/v1/subscriptionPromotionalOffers", b))
    for code in existing:
        if code not in {x.offer_ref for x in rows}:
            r.note(f"{pid}: promotional offer '{code}' exists on Apple but is not live in the mapping (an old batch: fine, never offered)")


def ensure_basic(r: sc.Runner, api: AscApi | None, cat: sc.Catalog, app_id: str, args) -> None:
    cfg = cat.apple["non_renewing"][0]
    pid = cfg["product_id"]
    territory = cat.apple["territory"]
    price = cat.apple_price(cat.plan_prices[cfg["plan_id"]])
    r.section(f"{pid} (non-renewing, {sc.money_str(price)} SAR on Apple, "
              f"web {sc.money_str(cat.plan_prices[cfg['plan_id']])})")
    iap = find_iap(api, app_id, pid)
    if iap:
        iid = iap["id"]
        t = (iap.get("attributes") or {}).get("inAppPurchaseType")
        r.check(pid, t == cfg["type"], f"exists ({iid})", f"type {t} != {cfg['type']} (immutable: needs a new product id)")
    else:
        body = {"data": {"type": "inAppPurchases",
                         "attributes": {"name": cfg["reference_name"], "productId": pid, "inAppPurchaseType": cfg["type"],
                                        "reviewNote": cfg["review_note"], "familySharable": False},
                         "relationships": {"app": rel("apps", app_id)}}}
        iid = r.write(f"create non-renewing {pid}", "POST", "/v2/inAppPurchases", body,
                      fn=lambda: api.post("/v2/inAppPurchases", body)["data"]["id"],
                      placeholder=sc.placeholder("inAppPurchase", pid))
    ensure_localizations(r, api, iid, cfg["localizations"], list_path="/v2/inAppPurchases/{id}/inAppPurchaseLocalizations",
                         create_path="/v1/inAppPurchaseLocalizations", type_="inAppPurchaseLocalizations",
                         rel_name="inAppPurchaseV2", rel_type="inAppPurchases", label=pid)
    online = api is not None and not sc.is_placeholder(iid)
    # availability
    avail = api.get(f"/v2/inAppPurchases/{iid}/inAppPurchaseAvailability",
                    {"include": "availableTerritories", "limit[availableTerritories]": 50}, ok_404=True) if online else None
    if avail and avail.get("data"):
        terr = {t["id"] for t in ((avail["data"].get("relationships") or {}).get("availableTerritories") or {}).get("data") or []}
        r.check(f"{pid} availability", territory in terr, f"{territory} available", f"{territory} missing (ASC → Availability)")
    else:
        body = {"data": {"type": "inAppPurchaseAvailabilities", "attributes": {"availableInNewTerritories": False},
                         "relationships": {"inAppPurchase": rel("inAppPurchases", iid),
                                           "availableTerritories": {"data": [{"type": "territories", "id": territory}]}}}}
        r.write(f"{pid} availability: {territory} only", "POST", "/v1/inAppPurchaseAvailabilities", body,
                fn=lambda: api.post("/v1/inAppPurchaseAvailabilities", body))
    # price schedule
    sched = api.get(f"/v2/inAppPurchases/{iid}/iapPriceSchedule", ok_404=True) if online else None
    if sched and sched.get("data"):
        data, inc = api.get_all(f"/v1/inAppPurchasePriceSchedules/{sched['data']['id']}/manualPrices",
                                {"include": "inAppPurchasePricePoint,territory", "limit": 200})
        pts = included_price_points(inc)
        have = [pts.get(((p.get("relationships") or {}).get("inAppPurchasePricePoint") or {}).get("data", {}).get("id"))
                for p in data if (((p.get("relationships") or {}).get("territory") or {}).get("data") or {}).get("id") == territory]
        have = [h for h in have if h is not None]
        if price in have:
            r.skip(f"{pid} price", f"{sc.money_str(price)} SAR")
        else:
            r.drift(f"{pid} price", f"{territory} manual price(s) {[sc.money_str(h) for h in have]} != {sc.money_str(price)}; "
                    "change it in ASC → In-App Purchases → Price Schedule")
        return
    grid = price_grid(api, "iap", iid, territory) if online else {}
    ppid = resolve_point(r, grid, price, iid, f"{pid} price", args.allow_nearest)
    local_id = "${price-" + territory.lower() + "}"
    body = {"data": {"type": "inAppPurchasePriceSchedules",
                     "relationships": {"inAppPurchase": rel("inAppPurchases", iid), "baseTerritory": rel("territories", territory),
                                       "manualPrices": {"data": [{"type": "inAppPurchasePrices", "id": local_id}]}}},
            "included": [{"type": "inAppPurchasePrices", "id": local_id, "attributes": {"startDate": None},
                          "relationships": {"inAppPurchaseV2": rel("inAppPurchases", iid),
                                            "inAppPurchasePricePoint": rel("inAppPurchasePricePoints", ppid)}}]}
    r.write(f"{pid} price schedule: base {territory} {sc.money_str(price)} SAR", "POST", "/v1/inAppPurchasePriceSchedules", body,
            fn=lambda: api.post("/v1/inAppPurchasePriceSchedules", body))


# ─────────────────────────────────────────────────────────────── main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="App Store Connect: subscription group, subscriptions, SAR prices, "
                                "intro + promotional offers, rayhan_basic_7d. Dry-run unless --apply.")
    p.add_argument("--apply", action="store_true", help="perform the writes (default: print the plan)")
    p.add_argument("--check-prices", action="store_true",
                   help="list the nearest SAU price points for every target SAR price, flag missing exact matches (read-only)")
    p.add_argument("--from-db", action="store_true", help="read prices + live offer mapping from the DB (read-only)")
    p.add_argument("--use-snapshot", action="store_true", help="allow --apply with the catalog.json price snapshot")
    p.add_argument("--allow-nearest", action="store_true",
                   help="when an exact SAR price point is missing, use the nearest one (the web price must then move)")
    p.add_argument("--legacy-availability", action="store_true",
                   help="use the deprecated POST /v1/subscriptionAvailabilities instead of subscriptionPlanAvailabilities")
    p.add_argument("--key-id", help="ASC API key id (env ASC_KEY_ID)")
    p.add_argument("--issuer-id", help="ASC issuer id (env ASC_ISSUER_ID)")
    p.add_argument("--p8", help="path to the AuthKey_XXXX.p8 private key (env ASC_PRIVATE_KEY_PATH)")
    p.add_argument("--only", choices=["group", "subscriptions", "basic"], help="limit to one part")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sc.setup_stdout()
    args = parse_args(argv)
    cat = sc.load_catalog(from_db=args.from_db)
    sc.require_clean_rules(cat)
    api = api_from_args(args)
    if args.apply and api is None:
        sc.die("--apply needs ASC credentials (--key-id/--issuer-id/--p8 or ASC_* env vars)")
    if not args.check_prices:
        sc.check_apply_prices(cat, args.apply, args.use_snapshot)
    sc.print_header("asc_setup.py", cat, args.apply and not args.check_prices, api is not None,
                    [f"app    : {cat.bundle_id}, territory {cat.apple['territory']}"])
    app_id = find_app(api, cat.bundle_id)
    if args.check_prices:
        return check_prices(api, cat, app_id, cat.apple["territory"])

    r = sc.Runner(apply=args.apply, online=api is not None)
    try:
        if args.only in (None, "group", "subscriptions"):
            gid = ensure_group(r, api, cat, app_id)
            if args.only != "group":
                subs = list_subscriptions(api, gid)
                for cfg in cat.apple["subscriptions"]:
                    ensure_subscription(r, api, cat, gid, subs, cfg, args)
        if args.only in (None, "basic"):
            ensure_basic(r, api, cat, app_id, args)
    except sc.StoreScriptError as exc:
        r.summary()
        sc.die(str(exc))
    r.summary()
    if args.apply:
        print("\nNext: each subscription needs a review screenshot + is submitted with the first app version "
              "(runbook 09). Changes can take up to 1 hour to reach the sandbox.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
