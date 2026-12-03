"""Google Play catalog setup for Rayhan (Phase 4b). Dry-run by default.

Creates, idempotently (lists first, skips what exists, reports drift):
  - subscriptions `pro` / `pro_plus` / `max`, each with auto-renewing base plan `monthly` (P1M), SA price in SAR,
    ar + en-US listings; base plan activated;
  - developer-determined offers per live google row (spec 08 section 1.3): offer id = batch id with
    hyphens, one phase = the batch months at the batch price (then the base plan applies), tags
    `rc-ignore-offer` + `tier1|tier2`, no targeting (= developer determined), activated;
  - one-time product `basic_7d` (one purchase option `buy`, SA price), purchase option activated.
    Play has no consumable flag: RevenueCat consumes it (product type `consumable` in RevenueCat), so
    it can be re-bought.

Endpoints and schemas: Android Publisher API v3 discovery document (revision 20261028).
Auth: service-account JSON -> OAuth JWT-bearer grant (RS256, PyJWT), scope androidpublisher.

  python scripts/store/play_setup.py --check-prices
  python scripts/store/play_setup.py --from-db                 # dry-run (lists live state if creds set)
  python scripts/store/play_setup.py --from-db --apply [--no-activate]

Credentials: --service-account PATH or env PLAY_SERVICE_ACCOUNT_JSON (path to the key file).
Prerequisite: an app bundle with the BILLING permission (react-native-purchases adds it) must already be
uploaded to a test track, or Play refuses product creation (runbook 09).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import store_common as sc

API_ROOT = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"
TOKEN_URI = "https://oauth2.googleapis.com/token"


# ─────────────────────────────────────────────────────────────── auth + client
def make_google_assertion(sa: dict[str, Any], now: int | None = None, scope: str = SCOPE) -> str:
    import jwt  # PyJWT[crypto]
    iat = int(now if now is not None else time.time())
    payload = {"iss": sa["client_email"], "scope": scope, "aud": sa.get("token_uri") or TOKEN_URI,
               "iat": iat, "exp": iat + 3600}
    headers = {"kid": sa["private_key_id"]} if sa.get("private_key_id") else None
    return jwt.encode(payload, sa["private_key"], algorithm="RS256", headers=headers)


class PlayApi:
    def __init__(self, sa: dict[str, Any], package: str):
        import httpx
        self.sa, self.package = sa, package
        self.base = f"{API_ROOT}/{package}"
        self.client = httpx.Client(timeout=60)
        self._token, self._exp = "", 0.0

    def _headers(self) -> dict[str, str]:
        if time.time() > self._exp - 120:
            tok = sc.http_request(self.client, "POST", self.sa.get("token_uri") or TOKEN_URI, headers={},
                                  data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                        "assertion": make_google_assertion(self.sa)})
            self._token, self._exp = tok["access_token"], time.time() + int(tok.get("expires_in", 3600))
        return {"Authorization": f"Bearer {self._token}"}

    def call(self, method: str, path: str, *, params: dict | None = None, body: Any = None, ok_404: bool = False) -> Any:
        return sc.http_request(self.client, method, self.base + path, headers=self._headers(), params=params,
                               json_body=body, ok_404=ok_404)

    def list_all(self, path: str, key: str, params: dict | None = None) -> list[dict]:
        out: list[dict] = []
        params = dict(params or {})
        while True:
            doc = self.call("GET", path, params=params) or {}
            out.extend(doc.get(key) or [])
            tok = doc.get("nextPageToken")
            if not tok:
                return out
            params["pageToken"] = tok


def api_from_args(args, package: str) -> PlayApi | None:
    path = sc.env_or(args.service_account, "PLAY_SERVICE_ACCOUNT_JSON")
    if not path:
        return None
    sa = json.loads(Path(path).read_text(encoding="utf-8"))
    return PlayApi(sa, package)


# ─────────────────────────────────────────────────────────────── bodies
def listings(cfg: dict) -> list[dict]:
    return [{"languageCode": lang, **v} for lang, v in cfg["listings"].items()]


def subscription_body(cat: sc.Catalog, cfg: dict) -> dict:
    g = cat.google
    price = cat.plan_prices[cfg["plan_id"]]
    return {
        "packageName": cat.package_name,
        "productId": cfg["product_id"],
        "listings": listings(cfg),
        "basePlans": [{
            "basePlanId": g["base_plan_id"],
            "autoRenewingBasePlanType": {"billingPeriodDuration": g["billing_period"],
                                         "resubscribeState": "RESUBSCRIBE_STATE_ACTIVE"},
            "regionalConfigs": [{"regionCode": g["region"], "newSubscriberAvailability": True,
                                 "price": sc.google_money(price, g["currency"])}],
        }],
    }


def offer_tags(cat: sc.Catalog, batch: sc.Batch) -> list[dict]:
    tags = list(cat.google["offer_tags"]) + [cat.google["tier_tags"][str(batch.price_tier)]]
    return [{"tag": t} for t in tags]


def offer_body(cat: sc.Catalog, sub_id: str, batch: sc.Batch) -> dict:
    g = cat.google
    return {
        "packageName": cat.package_name,
        "productId": sub_id,
        "basePlanId": g["base_plan_id"],
        "offerId": sc.Catalog.google_offer_id(batch.batch_id),
        "phases": [{"recurrenceCount": batch.months, "duration": g["billing_period"],
                    "regionalConfigs": [{"regionCode": g["region"], "price": sc.google_money(batch.price_sar, g["currency"])}]}],
        "regionalConfigs": [{"regionCode": g["region"], "newSubscriberAvailability": True}],
        "offerTags": offer_tags(cat, batch),
        # no "targeting": Play then applies no acquisition/upgrade rule = developer-determined eligibility
    }


def one_time_body(cat: sc.Catalog, cfg: dict) -> dict:
    g = cat.google
    return {
        "packageName": cat.package_name,
        "productId": cfg["product_id"],
        "listings": listings(cfg),
        "purchaseOptions": [{
            "purchaseOptionId": cfg["purchase_option_id"],
            "buyOption": {"legacyCompatible": True, "multiQuantityEnabled": False},
            "regionalPricingAndAvailabilityConfigs": [{
                "regionCode": g["region"], "availability": "AVAILABLE",
                "price": sc.google_money(cat.plan_prices[cfg["plan_id"]], g["currency"])}],
        }],
    }


def regional_price(configs: list[dict] | None, region: str) -> Decimal | None:
    for c in configs or []:
        if c.get("regionCode") == region:
            return sc.money_from_google(c.get("price"))
    return None


# ─────────────────────────────────────────────────────────────── steps
def ensure_subscription(r: sc.Runner, api: PlayApi | None, cat: sc.Catalog, cfg: dict, existing: dict, args) -> None:
    g = cat.google
    sub_id, bp_id, region = cfg["product_id"], g["base_plan_id"], g["region"]
    price = cat.plan_prices[cfg["plan_id"]]
    rv = {"regionsVersion.version": args.regions_version}
    r.section(f"subscription {sub_id} / base plan {bp_id} ({sc.money_str(price)} SAR)")
    created = False
    bp_state = None
    if sub_id in existing:
        sub = existing[sub_id]
        bp = next((b for b in sub.get("basePlans") or [] if b.get("basePlanId") == bp_id), None)
        if bp is None:
            r.drift(sub_id, f"base plan '{bp_id}' missing — add it in Play Console → Subscriptions → {sub_id}")
        else:
            bp_state = bp.get("state")
            period = (bp.get("autoRenewingBasePlanType") or {}).get("billingPeriodDuration")
            have = regional_price(bp.get("regionalConfigs"), region)
            r.check(f"{sub_id}:{bp_id}", period == g["billing_period"] and have == price,
                    f"exists ({bp_state}, {sc.money_str(have)} SAR)",
                    f"period {period}, {region} price {sc.money_str(have) if have else 'none'}; want {g['billing_period']} "
                    f"{sc.money_str(price)}. Price changes = Play Console price migration (not automated).")
        langs = {x.get("languageCode") for x in sub.get("listings") or []}
        for lang in cfg["listings"]:
            if lang not in langs:
                r.drift(f"{sub_id} listing", f"language {lang} missing (Play Console → {sub_id} → listing)")
    else:
        body = subscription_body(cat, cfg)
        params = {"productId": sub_id, **rv}
        r.write(f"create subscription {sub_id} with base plan {bp_id} (DRAFT)", "POST",
                f"{API_ROOT}/{cat.package_name}/subscriptions?productId={sub_id}&regionsVersion.version={args.regions_version}",
                body, fn=lambda: api.call("POST", "/subscriptions", params=params, body=body))
        created, bp_state = True, "DRAFT"
    if bp_state != "ACTIVE" and (created or bp_state in ("DRAFT", "INACTIVE")):
        if args.no_activate:
            r.note(f"{sub_id}:{bp_id} left {bp_state} (--no-activate)")
        else:
            body = {"packageName": cat.package_name, "productId": sub_id, "basePlanId": bp_id}
            path = f"/subscriptions/{sub_id}/basePlans/{bp_id}:activate"
            r.write(f"activate base plan {sub_id}:{bp_id}", "POST", f"{API_ROOT}/{cat.package_name}{path}", body,
                    fn=lambda: api.call("POST", path, body=body))
    ensure_offers(r, api, cat, cfg, created, args)


def ensure_offers(r: sc.Runner, api: PlayApi | None, cat: sc.Catalog, cfg: dict, sub_created: bool, args) -> None:
    g = cat.google
    sub_id, bp_id, region = cfg["product_id"], g["base_plan_id"], g["region"]
    product = cat.google_product_for(cfg["plan_id"])
    rows = cat.live_rows("google", product)
    existing: dict[str, dict] = {}
    if api is not None and not sub_created:
        existing = {o["offerId"]: o for o in api.list_all(f"/subscriptions/{sub_id}/basePlans/{bp_id}/offers",
                                                           "subscriptionOffers", {"pageSize": 100})}
    for row in rows:
        batch = cat.batch(row.batch_id)
        oid = row.offer_ref
        want = f"{sc.money_str(batch.price_sar)} SAR x {batch.months} then base plan ({batch.batch_id})"
        state = None
        if oid in existing:
            o = existing[oid]
            state = o.get("state")
            phases = o.get("phases") or []
            tags = {t.get("tag") for t in o.get("offerTags") or []}
            ok = (len(phases) == 1 and phases[0].get("recurrenceCount") == batch.months
                  and phases[0].get("duration") == g["billing_period"]
                  and regional_price(phases[0].get("regionalConfigs"), region) == batch.price_sar
                  and set(g["offer_tags"]) <= tags and not o.get("targeting"))
            r.check(f"offer {sub_id}:{bp_id}:{oid}", ok, f"exists ({state}) {want}",
                    f"phases/tags/targeting differ from {want}; fix in Play Console (offer phases are editable there)")
        else:
            body = offer_body(cat, sub_id, batch)
            params = {"offerId": oid, "regionsVersion.version": args.regions_version}
            path = f"/subscriptions/{sub_id}/basePlans/{bp_id}/offers"
            r.write(f"create developer-determined offer {oid}: {want}", "POST",
                    f"{API_ROOT}/{cat.package_name}{path}?offerId={oid}&regionsVersion.version={args.regions_version}",
                    body, fn=lambda b=body, p=params, pa=path: api.call("POST", pa, params=p, body=b))
            state = "DRAFT"
        if state != "ACTIVE":
            if args.no_activate:
                r.note(f"offer {oid} left {state} (--no-activate)")
            else:
                activate_offer(r, api, cat, sub_id, oid)
    live_ids = {x.offer_ref for x in rows}
    for oid, o in existing.items():
        if oid not in live_ids and o.get("state") == "ACTIVE":
            r.warn(f"offer {sub_id}:{bp_id}:{oid} is ACTIVE but not in the live mapping — deactivate it "
                   "(python scripts/store/rollover_batch.py ...) or check store_offer_batches")


def activate_offer(r: sc.Runner, api: PlayApi | None, cat: sc.Catalog, sub_id: str, oid: str) -> None:
    bp_id = cat.google["base_plan_id"]
    body = {"packageName": cat.package_name, "productId": sub_id, "basePlanId": bp_id, "offerId": oid}
    path = f"/subscriptions/{sub_id}/basePlans/{bp_id}/offers/{oid}:activate"
    r.write(f"activate offer {sub_id}:{bp_id}:{oid}", "POST", f"{API_ROOT}/{cat.package_name}{path}", body,
            fn=lambda: api.call("POST", path, body=body))


def deactivate_offer(r: sc.Runner, api: PlayApi | None, cat: sc.Catalog, sub_id: str, oid: str) -> None:
    bp_id = cat.google["base_plan_id"]
    body = {"packageName": cat.package_name, "productId": sub_id, "basePlanId": bp_id, "offerId": oid}
    path = f"/subscriptions/{sub_id}/basePlans/{bp_id}/offers/{oid}:deactivate"
    r.write(f"deactivate offer {sub_id}:{bp_id}:{oid}", "POST", f"{API_ROOT}/{cat.package_name}{path}", body,
            fn=lambda: api.call("POST", path, body=body))


def ensure_one_time(r: sc.Runner, api: PlayApi | None, cat: sc.Catalog, args) -> None:
    cfg = cat.google["one_time"][0]
    pid, po_id, region = cfg["product_id"], cfg["purchase_option_id"], cat.google["region"]
    price = cat.plan_prices[cfg["plan_id"]]
    r.section(f"one-time product {pid} ({sc.money_str(price)} SAR)")
    existing = api.call("GET", f"/oneTimeProducts/{pid}", ok_404=True) if api else None
    state = None
    if existing:
        po = next((p for p in existing.get("purchaseOptions") or [] if p.get("purchaseOptionId") == po_id), None)
        if po is None:
            r.drift(pid, f"purchase option '{po_id}' missing (Play Console → One-time products → {pid})")
            return
        state = po.get("state")
        have = regional_price(po.get("regionalPricingAndAvailabilityConfigs"), region)
        r.check(pid, have == price, f"exists ({state}, {sc.money_str(have)} SAR)",
                f"{region} price {sc.money_str(have) if have else 'none'} != {sc.money_str(price)} (edit in Play Console)")
    else:
        body = one_time_body(cat, cfg)
        params = {"allowMissing": "true", "regionsVersion.version": args.regions_version,
                  "updateMask": "listings,purchaseOptions"}
        path = f"/onetimeproducts/{pid}"
        r.write(f"create one-time product {pid} (purchase option '{po_id}')", "PATCH",
                f"{API_ROOT}/{cat.package_name}{path}?allowMissing=true&regionsVersion.version={args.regions_version}"
                "&updateMask=listings,purchaseOptions", body,
                fn=lambda: api.call("PATCH", path, params=params, body=body))
        state = "DRAFT"
    if state != "ACTIVE":
        if args.no_activate:
            r.note(f"{pid}:{po_id} left {state} (--no-activate)")
            return
        body = {"requests": [{"activatePurchaseOptionRequest": {"packageName": cat.package_name, "productId": pid,
                                                                "purchaseOptionId": po_id}}]}
        path = f"/oneTimeProducts/{pid}/purchaseOptions:batchUpdateStates"
        r.write(f"activate purchase option {pid}:{po_id}", "POST", f"{API_ROOT}/{cat.package_name}{path}", body,
                fn=lambda: api.call("POST", path, body=body))


def check_prices(api: PlayApi | None, cat: sc.Catalog, vat: Decimal) -> int:
    region = cat.google["region"]
    targets = cat.target_prices()
    print(f"\nTarget SAR prices ({cat.price_source}): " + ", ".join(sc.money_str(p) for p in targets))
    print("Play takes a typed local price per region (Money units+nanos), so there is no fixed grid like Apple's.\n"
          "This mode shows Play's own suggestion (convertRegionPrices, 'country-specific pricing patterns') for each\n"
          "target. The binding check is creating the products in DRAFT: python scripts/store/play_setup.py --from-db\n"
          "--apply --no-activate (Play rejects a price it does not accept, e.g. below the SA minimum).")
    if api is None:
        print(f"\nOFFLINE: with credentials this mode calls, per target price:\n"
              f"  POST {API_ROOT}/{cat.package_name}/pricing:convertRegionPrices "
              '{"price": {"currencyCode": "SAR", "units": ..., "nanos": ...}}  (tax-exclusive input)')
        return 0
    print(f"\n  {'target':>8}  {'tax-excl sent':>13}  {'Play SA suggestion (tax-incl)':>30}")
    for t in targets:
        excl = sc.dec(t / (Decimal(1) + vat))
        doc = api.call("POST", "/pricing:convertRegionPrices", body={"price": sc.google_money(excl, "SAR")}) or {}
        conv = (doc.get("convertedRegionPrices") or {}).get(region) or {}
        sugg = sc.money_from_google(conv.get("price"))
        print(f"  {sc.money_str(t):>8}  {sc.money_str(excl):>13}  {sc.money_str(sugg) if sugg else '-':>30}")
    return 0


# ─────────────────────────────────────────────────────────────── main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Google Play: subscriptions pro/max (base plan monthly), developer-determined "
                                "offers per batch, one-time basic_7d. Dry-run unless --apply.")
    p.add_argument("--apply", action="store_true", help="perform the writes (default: print the plan)")
    p.add_argument("--check-prices", action="store_true", help="show Play's SA price suggestion per target (read-only)")
    p.add_argument("--from-db", action="store_true", help="read prices + live offer mapping from the DB (read-only)")
    p.add_argument("--use-snapshot", action="store_true", help="allow --apply with the catalog.json price snapshot")
    p.add_argument("--no-activate", action="store_true", help="create base plans / offers / purchase options but leave them DRAFT")
    p.add_argument("--regions-version", default=None, help="regionsVersion.version (default from catalog.json, '2022/02')")
    p.add_argument("--vat", default="0.15", help="VAT rate used only by --check-prices to send a tax-exclusive price")
    p.add_argument("--service-account", help="path to the service-account JSON (env PLAY_SERVICE_ACCOUNT_JSON)")
    p.add_argument("--only", choices=["subscriptions", "basic"], help="limit to one part")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sc.setup_stdout()
    args = parse_args(argv)
    cat = sc.load_catalog(from_db=args.from_db)
    args.regions_version = args.regions_version or cat.google["regions_version"]
    sc.require_clean_rules(cat)
    api = api_from_args(args, cat.package_name)
    if args.apply and api is None:
        sc.die("--apply needs --service-account or PLAY_SERVICE_ACCOUNT_JSON")
    if not args.check_prices:
        sc.check_apply_prices(cat, args.apply, args.use_snapshot)
    sc.print_header("play_setup.py", cat, args.apply and not args.check_prices, api is not None,
                    [f"app    : {cat.package_name}, region {cat.google['region']}, regionsVersion {args.regions_version}"])
    if args.check_prices:
        return check_prices(api, cat, Decimal(args.vat))
    r = sc.Runner(apply=args.apply, online=api is not None)
    try:
        if args.only in (None, "subscriptions"):
            existing = {s["productId"]: s for s in api.list_all("/subscriptions", "subscriptions", {"pageSize": 100})} if api else {}
            for cfg in cat.google["subscriptions"]:
                ensure_subscription(r, api, cat, cfg, existing, args)
        if args.only in (None, "basic"):
            ensure_one_time(r, api, cat, args)
    except sc.StoreScriptError as exc:
        r.summary()
        sc.die(str(exc))
    r.summary()
    return 0


if __name__ == "__main__":
    sys.exit(main())
