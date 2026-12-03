"""RevenueCat project setup for Rayhan (Phase 4b), REST API v2. Dry-run by default.

Idempotent (lists first, skips what exists, reports drift):
  1. apps: finds the App Store app (bundle com.rayhanai.app), the Play Store app (package
     com.rayhanai.app) and the Test Store; creating apps stays a dashboard step (runbook 09);
  2. optional credential upload (only when its flags are given): In-App Purchase key + ASC API key on
     the App Store app, service-account JSON on the Play app (POST /projects/{p}/apps/{a});
  3. entitlements pro / pro_plus / max / basic;
  4. products: store_identifier per app (Play subscriptions as 'pro:monthly'). Test Store products are
     made in the dashboard (their price is fixed at creation and v2 has no price field); this script
     attaches them, and creates them only with --create-test-store-products;
  5. attach products to entitlements;
  6. offering 'default' (current) with packages pro / pro_plus / max / basic. The app buys by product
     id, not by package; the offering exists because the Test Store requires products in an offering;
  7. webhook integration -> backend URL with the Authorization header value REVENUECAT_WEBHOOK_AUTH,
     both environments (production + sandbox), all event types (needs RevenueCat's Pro plan);
  8. prints each app's public SDK keys for EAS.

Endpoints from https://www.revenuecat.com/docs/api-v2 (App, Product, Entitlement, Offering, Package,
Integration pages, read 2026-10-28). Not in v2 (dashboard, runbook 09): project restore behaviour,
creating apps and the Test Store, Test Store product prices, RevenueCat Pro plan.

  python scripts/store/revenuecat_setup.py                 # dry-run
  python scripts/store/revenuecat_setup.py --apply

Credentials: --project-id / REVENUECAT_PROJECT_ID, --key / REVENUECAT_V2_SECRET_KEY (a V2 secret key with
project_configuration read+write). Webhook auth value: env REVENUECAT_WEBHOOK_AUTH (same exact string as the
Railway variable of that name).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

import store_common as sc

RC_BASE = "https://api.revenuecat.com"


class RcApi:
    def __init__(self, key: str, project_id: str):
        import httpx
        self.key, self.pid = key, project_id
        self.client = httpx.Client(timeout=60)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, *, params: dict | None = None, body: Any = None, ok_404: bool = False) -> Any:
        url = path if path.startswith("http") else RC_BASE + path
        return sc.http_request(self.client, method, url, headers=self._headers(), params=params, json_body=body,
                               ok_404=ok_404)

    def list_all(self, path: str, params: dict | None = None) -> list[dict]:
        out: list[dict] = []
        doc = self.call("GET", path, params={"limit": 100, **(params or {})}) or {}
        while True:
            out.extend(doc.get("items") or [])
            nxt = doc.get("next_page")
            if not nxt:
                return out
            doc = self.call("GET", nxt) or {}

    def p(self, suffix: str = "") -> str:
        return f"/v2/projects/{self.pid}{suffix}"


def api_from_args(args) -> RcApi | None:
    key = sc.env_or(args.key, "REVENUECAT_V2_SECRET_KEY")
    pid = sc.env_or(args.project_id, "REVENUECAT_PROJECT_ID")
    if not (key and pid):
        return None
    return RcApi(key, pid)


def proj(api: RcApi | None, args, suffix: str = "") -> str:
    pid = api.pid if api else (sc.env_or(args.project_id, "REVENUECAT_PROJECT_ID") or "{project_id}")
    return f"/v2/projects/{pid}{suffix}"


# ─────────────────────────────────────────────────────────────── steps
def find_apps(r: sc.Runner, api: RcApi | None, cat: sc.Catalog) -> dict[str, str]:
    r.section("apps")
    if api is None:
        r.note("offline: apps are looked up by type (app_store / play_store / test_store) and bundle/package")
        return {"app_store": "<app_store app id>", "play_store": "<play_store app id>", "test_store": "<test_store app id>"}
    found: dict[str, str] = {}
    for app in api.list_all(api.p("/apps")):
        t = app.get("type")
        if t == "app_store" and (app.get("app_store") or {}).get("bundle_id") == cat.bundle_id:
            found["app_store"] = app["id"]
        elif t == "play_store" and (app.get("play_store") or {}).get("package_name") == cat.package_name:
            found["play_store"] = app["id"]
        elif t == "test_store":
            found.setdefault("test_store", app["id"])
    for t in ("app_store", "play_store", "test_store"):
        if t in found:
            r.skip(f"{t} app", found[t])
        else:
            r.warn(f"{t} app not found — create it in the dashboard (runbook 09, RevenueCat step); its products are skipped")
    return found


def upload_credentials(r: sc.Runner, api: RcApi | None, args, apps: dict[str, str]) -> None:
    if not (args.apple_iap_key or args.asc_key or args.play_service_account):
        return
    r.section("store credentials (opt-in)")
    if args.apple_iap_key or args.asc_key:
        app_store: dict[str, str] = {}
        if args.apple_iap_key:
            if not (args.apple_iap_key_id and args.apple_issuer_id):
                sc.die("--apple-iap-key needs --apple-iap-key-id and --apple-issuer-id")
            app_store.update({"subscription_private_key": Path(args.apple_iap_key).read_text(encoding="utf-8"),
                              "subscription_key_id": args.apple_iap_key_id,
                              "subscription_key_issuer": args.apple_issuer_id})
        if args.asc_key:
            if not (args.asc_key_id and args.apple_issuer_id):
                sc.die("--asc-key needs --asc-key-id and --apple-issuer-id")
            app_store.update({"app_store_connect_api_key": Path(args.asc_key).read_text(encoding="utf-8"),
                              "app_store_connect_api_key_id": args.asc_key_id,
                              "app_store_connect_api_key_issuer": args.apple_issuer_id})
        aid = apps.get("app_store")
        if aid:
            body = {"app_store": app_store}
            r.write("upload App Store keys to the RevenueCat App Store app", "POST", proj(api, args, f"/apps/{aid}"), body,
                    fn=lambda: api.call("POST", api.p(f"/apps/{aid}"), body=body))
    if args.play_service_account:
        aid = apps.get("play_store")
        if aid:
            body = {"play_store": {"play_service_account_credentials_json":
                                   Path(args.play_service_account).read_text(encoding="utf-8")}}
            r.write("upload the Play service-account JSON (valid after up to 36 h)", "POST",
                    proj(api, args, f"/apps/{aid}"), body, fn=lambda: api.call("POST", api.p(f"/apps/{aid}"), body=body))


def ensure_entitlements(r: sc.Runner, api: RcApi | None, cat: sc.Catalog, args) -> dict[str, str]:
    r.section("entitlements")
    existing = {e["lookup_key"]: e["id"] for e in api.list_all(api.p("/entitlements"))} if api else {}
    out: dict[str, str] = {}
    for e in cat.rc["entitlements"]:
        if e["lookup_key"] in existing:
            out[e["lookup_key"]] = existing[e["lookup_key"]]
            r.skip(f"entitlement {e['lookup_key']}", out[e["lookup_key"]])
            continue
        body = {"lookup_key": e["lookup_key"], "display_name": e["display_name"]}
        out[e["lookup_key"]] = r.write(f"create entitlement {e['lookup_key']}", "POST", proj(api, args, "/entitlements"), body,
                                       fn=lambda b=body: api.call("POST", api.p("/entitlements"), body=b)["id"],
                                       placeholder=sc.placeholder("entitlement", e["lookup_key"]))
    return out


def wanted_products(cat: sc.Catalog, apps: dict[str, str], include_test_store: bool) -> list[dict]:
    out = []
    for p in cat.rc["products"]:
        if p["app"] in apps:
            out.append({**p, "app_id": apps[p["app"]]})
    if include_test_store and "test_store" in apps:
        for p in cat.rc["test_store_products"]:
            out.append({**p, "app": "test_store", "app_id": apps["test_store"]})
    return out


def ensure_products(r: sc.Runner, api: RcApi | None, cat: sc.Catalog, apps: dict[str, str], args) -> list[dict]:
    r.section("products")
    want = wanted_products(cat, apps, not args.skip_test_store)
    existing: dict[tuple[str, str], dict] = {}
    if api:
        for aid in {w["app_id"] for w in want}:
            for prod in api.list_all(api.p("/products"), {"app_id": aid}):
                existing[(aid, prod["store_identifier"])] = prod
    for w in want:
        key = (w["app_id"], w["store_identifier"])
        label = f"{w['app']} product {w['store_identifier']}"
        if key in existing:
            prod = existing[key]
            w["rc_id"] = prod["id"]
            r.check(label, prod.get("type") == w["type"], f"exists ({prod['id']})",
                    f"type {prod.get('type')} != {w['type']} (POST {proj(api, args, '/products/' + prod['id'])} {{type}} changes only RevenueCat's view)")
            continue
        if w["app"] == "test_store" and not args.create_test_store_products:
            w["rc_id"] = None
            r.warn(f"{label} missing — create it in the dashboard WITH its price (Product catalog → Products → "
                   "+ New, Test Store); the price can't be edited later and API v2 has no price field. "
                   "Re-run this script afterwards to attach it.")
            continue
        body: dict[str, Any] = {"store_identifier": w["store_identifier"], "app_id": w["app_id"], "type": w["type"],
                                "display_name": w.get("title") or w["store_identifier"]}
        if w["app"] == "test_store":
            body["title"] = w["title"]
            if w.get("duration"):
                body["subscription"] = {"duration": w["duration"]}
        w["rc_id"] = r.write(f"create {label} ({w['type']})", "POST", proj(api, args, "/products"), body,
                             fn=lambda b=body: api.call("POST", api.p("/products"), body=b)["id"],
                             placeholder=sc.placeholder("product", f"{w['app']}:{w['store_identifier']}"))
    return [w for w in want if w.get("rc_id")]


def ensure_attachments(r: sc.Runner, api: RcApi | None, ents: dict[str, str], products: list[dict], args) -> None:
    r.section("entitlement ↔ product attachments")
    for lookup, eid in ents.items():
        mine = [p for p in products if p["entitlement"] == lookup]
        have: set[str] = set()
        if api and not sc.is_placeholder(eid):
            have = {x["id"] for x in api.list_all(api.p(f"/entitlements/{eid}/products"))}
        missing = [p["rc_id"] for p in mine if p["rc_id"] not in have]
        if not missing:
            r.skip(f"entitlement {lookup}", f"{len(mine)} product(s) attached")
            continue
        body = {"product_ids": missing}
        r.write(f"attach {len(missing)} product(s) to entitlement {lookup}: "
                + ", ".join(f"{p['app']}:{p['store_identifier']}" for p in mine if p["rc_id"] in missing),
                "POST", proj(api, args, f"/entitlements/{eid}/actions/attach_products"), body,
                fn=lambda e=eid, b=body: api.call("POST", api.p(f"/entitlements/{e}/actions/attach_products"), body=b))


def ensure_offering(r: sc.Runner, api: RcApi | None, cat: sc.Catalog, products: list[dict], args) -> None:
    cfg = cat.rc["offering"]
    r.section(f"offering '{cfg['lookup_key']}'")
    off = None
    if api:
        off = next((o for o in api.list_all(api.p("/offerings")) if o.get("lookup_key") == cfg["lookup_key"]), None)
    if off:
        oid = off["id"]
        r.check(f"offering {cfg['lookup_key']}", bool(off.get("is_current")), f"exists ({oid}, current)",
                f"exists ({oid}) but is not the current offering (dashboard → Offerings → make current)")
    else:
        body = {"lookup_key": cfg["lookup_key"], "display_name": cfg["display_name"]}
        oid = r.write(f"create offering {cfg['lookup_key']}", "POST", proj(api, args, "/offerings"), body,
                      fn=lambda: api.call("POST", api.p("/offerings"), body=body)["id"],
                      placeholder=sc.placeholder("offering", cfg["lookup_key"]))
        body2 = {"is_current": True}
        r.write(f"make offering {cfg['lookup_key']} current", "POST", proj(api, args, f"/offerings/{oid}"), body2,
                fn=lambda: api.call("POST", api.p(f"/offerings/{oid}"), body=body2))
    pkgs = {}
    if api and not sc.is_placeholder(oid):
        pkgs = {x["lookup_key"]: x for x in api.list_all(api.p(f"/offerings/{oid}/packages"))}
    for pk in cfg["packages"]:
        if pk["lookup_key"] in pkgs:
            pkg_id = pkgs[pk["lookup_key"]]["id"]
            r.skip(f"package {pk['lookup_key']}", pkg_id)
        else:
            body = {"lookup_key": pk["lookup_key"], "display_name": pk["display_name"], "position": pk["position"]}
            pkg_id = r.write(f"create package {pk['lookup_key']}", "POST", proj(api, args, f"/offerings/{oid}/packages"), body,
                             fn=lambda b=body: api.call("POST", api.p(f"/offerings/{oid}/packages"), body=b)["id"],
                             placeholder=sc.placeholder("package", pk["lookup_key"]))
        have: set[str] = set()
        if api and not sc.is_placeholder(pkg_id):
            # items are {"product": {...}, "eligibility_criteria": ...} (live API, 2026-12-02)
            have = {(x.get("product") or x)["id"] for x in api.list_all(api.p(f"/packages/{pkg_id}/products"))}
        mine = [p for p in products if p["store_identifier"] in pk["products"] and p["rc_id"] not in have]
        if not mine:
            r.skip(f"package {pk['lookup_key']} products", "attached")
            continue
        body = {"products": [{"product_id": p["rc_id"], "eligibility_criteria": "all"} for p in mine]}
        r.write(f"attach to package {pk['lookup_key']}: " + ", ".join(f"{p['app']}:{p['store_identifier']}" for p in mine),
                "POST", proj(api, args, f"/packages/{pkg_id}/actions/attach_products"), body,
                fn=lambda pid=pkg_id, b=body: api.call("POST", api.p(f"/packages/{pid}/actions/attach_products"), body=b))


def ensure_webhook(r: sc.Runner, api: RcApi | None, cat: sc.Catalog, args) -> None:
    cfg = cat.rc["webhook"]
    r.section("webhook integration")
    auth = os.environ.get("REVENUECAT_WEBHOOK_AUTH", "").strip()
    print(f"  REVENUECAT_WEBHOOK_AUTH: {sc.describe_secret(auth)}")
    hooks = api.list_all(api.p("/integrations/webhooks")) if api else []
    hook = next((h for h in hooks if h.get("url") == cfg["url"]), None)
    if hook:
        r.check(f"webhook {hook.get('id')}", hook.get("environment") == cfg["environment"] and not hook.get("event_types"),
                f"exists → {cfg['url']} (all events, both environments)",
                f"environment={hook.get('environment')} event_types={hook.get('event_types')}; want both environments, all events")
        if args.rotate_webhook_auth:
            if not auth:
                sc.die("--rotate-webhook-auth needs REVENUECAT_WEBHOOK_AUTH in the environment")
            body = {"authorization_header": auth}
            r.write("set the webhook Authorization header to REVENUECAT_WEBHOOK_AUTH", "POST",
                    proj(api, args, f"/integrations/webhooks/{hook['id']}"), body,
                    fn=lambda: api.call("POST", api.p(f"/integrations/webhooks/{hook['id']}"), body=body))
        else:
            r.note("the stored Authorization header can't be read back; --rotate-webhook-auth re-sets it from the env")
        return
    if args.apply and not auth:
        sc.die("creating the webhook needs REVENUECAT_WEBHOOK_AUTH in the environment (the same value as on Railway)")
    body = {"name": cfg["name"], "url": cfg["url"], "authorization_header": auth or "<REVENUECAT_WEBHOOK_AUTH>",
            "environment": cfg["environment"], "event_types": None}
    r.write("create webhook integration (requires the RevenueCat Pro plan)", "POST",
            proj(api, args, "/integrations/webhooks"), body,
            fn=lambda: api.call("POST", api.p("/integrations/webhooks"), body=body))


def show_public_keys(api: RcApi | None, apps: dict[str, str]) -> None:
    print("\n== public SDK keys (for EAS env; public by design)")
    if api is None:
        print("  offline: GET /v2/projects/{project_id}/apps/{app_id}/public_api_keys per app")
        return
    names = {"app_store": "EXPO_PUBLIC_REVENUECAT_IOS_KEY (preview + production)",
             "play_store": "EXPO_PUBLIC_REVENUECAT_ANDROID_KEY (preview + production)",
             "test_store": "EXPO_PUBLIC_REVENUECAT_TEST_KEY (development ONLY)"}
    for t, aid in apps.items():
        for k in api.list_all(api.p(f"/apps/{aid}/public_api_keys")):
            print(f"  {t:<10} {k.get('environment', ''):<10} {k.get('key')}   → {names.get(t, '')}")


# ─────────────────────────────────────────────────────────────── main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="RevenueCat (API v2): entitlements, products, offering, webhook. "
                                "Dry-run unless --apply.")
    p.add_argument("--apply", action="store_true", help="perform the writes (default: print the plan)")
    p.add_argument("--project-id", help="RevenueCat project id (env REVENUECAT_PROJECT_ID)")
    p.add_argument("--key", help="V2 secret API key (env REVENUECAT_V2_SECRET_KEY)")
    p.add_argument("--skip-webhook", action="store_true", help="don't touch the webhook integration")
    p.add_argument("--rotate-webhook-auth", action="store_true", help="re-set the webhook Authorization header from the env")
    p.add_argument("--skip-test-store", action="store_true", help="ignore Test Store products entirely")
    p.add_argument("--create-test-store-products", action="store_true",
                   help="create missing Test Store products by API (no price field in v2; prefer the dashboard)")
    p.add_argument("--skip-offering", action="store_true", help="don't create the 'default' offering / packages")
    g = p.add_argument_group("optional credential upload (instead of the dashboard)")
    g.add_argument("--apple-iap-key", help="path to the In-App Purchase key .p8 (SubscriptionKey_XXXX.p8)")
    g.add_argument("--apple-iap-key-id", help="In-App Purchase key id")
    g.add_argument("--apple-issuer-id", help="App Store Connect issuer id")
    g.add_argument("--asc-key", help="path to an App Store Connect API key .p8 (lets RevenueCat import products/prices)")
    g.add_argument("--asc-key-id", help="App Store Connect API key id")
    g.add_argument("--play-service-account", help="path to the Play service-account JSON")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sc.setup_stdout()
    args = parse_args(argv)
    cat = sc.load_catalog(from_db=False)
    sc.require_clean_rules(cat)
    api = api_from_args(args)
    if args.apply and api is None:
        sc.die("--apply needs --project-id/--key or REVENUECAT_PROJECT_ID + REVENUECAT_V2_SECRET_KEY")
    sc.print_header("revenuecat_setup.py", cat, args.apply, api is not None,
                    [f"project: {api.pid if api else sc.env_or(args.project_id, 'REVENUECAT_PROJECT_ID') or '<REVENUECAT_PROJECT_ID>'}"])
    r = sc.Runner(apply=args.apply, online=api is not None)
    try:
        apps = find_apps(r, api, cat)
        upload_credentials(r, api, args, apps)
        ents = ensure_entitlements(r, api, cat, args)
        products = ensure_products(r, api, cat, apps, args)
        ensure_attachments(r, api, ents, products, args)
        if not args.skip_offering:
            ensure_offering(r, api, cat, products, args)
        if not args.skip_webhook:
            ensure_webhook(r, api, cat, args)
        show_public_keys(api, apps)
    except sc.StoreScriptError as exc:
        r.summary()
        sc.die(str(exc))
    r.summary()
    print("\nDashboard-only (runbook 09): Project settings → General → Restore behavior = «Keep with original App User ID»; "
          "Test Store creation + prices; the Pro plan for webhooks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
