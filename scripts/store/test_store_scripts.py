"""Offline tests for scripts/store (no network, no DB).

  python -m unittest discover -s scripts/store -p "test_*.py" -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import asc_setup as asc  # noqa: E402
import check_catalog  # noqa: E402
import play_setup as play  # noqa: E402
import revenuecat_setup as rcs  # noqa: E402
import rollover_batch as rb  # noqa: E402
import store_common as sc  # noqa: E402

CRED_VARS = ["ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_PRIVATE_KEY_PATH", "PLAY_SERVICE_ACCOUNT_JSON",
             "REVENUECAT_PROJECT_ID", "REVENUECAT_V2_SECRET_KEY", "REVENUECAT_WEBHOOK_AUTH", "SUPABASE_DB_URL"]


def no_creds():
    env = {k: v for k, v in os.environ.items() if k not in CRED_VARS}
    return mock.patch.dict(os.environ, env, clear=True)


def run_main(fn, argv) -> tuple[int, str]:
    buf = io.StringIO()
    with no_creds(), contextlib.redirect_stdout(buf):
        code = fn(argv)
    return code, buf.getvalue()


class TokenTests(unittest.TestCase):
    def test_asc_token_is_es256_with_apple_claims(self):
        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        tok = asc.make_asc_token("ABC123DEFG", "57246542-96fe-1a63-e053-0824d011072a", pem, now=1_700_000_000)
        hdr = jwt.get_unverified_header(tok)
        self.assertEqual((hdr["alg"], hdr["kid"], hdr["typ"]), ("ES256", "ABC123DEFG", "JWT"))
        claims = jwt.decode(tok, key.public_key(), algorithms=["ES256"], audience="appstoreconnect-v1",
                            options={"verify_exp": False})
        self.assertEqual(claims["iss"], "57246542-96fe-1a63-e053-0824d011072a")
        self.assertLessEqual(claims["exp"] - claims["iat"], 1200)
        with self.assertRaises(ValueError):
            asc.make_asc_token("k", "i", pem, lifetime=1500)

    def test_google_assertion_is_rs256_jwt_bearer(self):
        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        sa = {"client_email": "svc@proj.iam.gserviceaccount.com", "private_key": pem, "private_key_id": "kid1",
              "token_uri": "https://oauth2.googleapis.com/token"}
        tok = play.make_google_assertion(sa, now=1_700_000_000)
        self.assertEqual(jwt.get_unverified_header(tok)["kid"], "kid1")
        c = jwt.decode(tok, key.public_key(), algorithms=["RS256"], audience=sa["token_uri"], options={"verify_exp": False})
        self.assertEqual(c["scope"], "https://www.googleapis.com/auth/androidpublisher")
        self.assertEqual(c["exp"] - c["iat"], 3600)


class HelperTests(unittest.TestCase):
    def test_google_money(self):
        self.assertEqual(sc.google_money("19.90", "SAR"), {"currencyCode": "SAR", "units": "19", "nanos": 900000000})
        self.assertEqual(sc.google_money(289.9, "SAR")["nanos"], 900000000)
        self.assertEqual(sc.money_from_google(sc.google_money("149.90", "SAR")), Decimal("149.90"))

    def test_nearest_and_pick(self):
        grid = {Decimal("18.99"): "a", Decimal("19.99"): "b", Decimal("21.99"): "c"}
        self.assertEqual(asc.nearest(sorted(grid), Decimal("19.90")), (False, Decimal("18.99"), Decimal("19.99")))
        self.assertEqual(asc.pick_point(grid, Decimal("19.90"), False), (None, None))
        self.assertEqual(asc.pick_point(grid, Decimal("19.90"), True), ("b", Decimal("19.99")))
        self.assertEqual(asc.pick_point(grid, Decimal("21.99"), False), ("c", Decimal("21.99")))

    def test_redaction(self):
        body = {"authorization_header": "Bearer abc", "app_store": {"subscription_private_key": "-----BEGIN"},
                "x": {"authorization_header": "<REVENUECAT_WEBHOOK_AUTH>"}, "name": "rayhan"}
        red = sc.redact(body)
        self.assertNotIn("abc", json.dumps(red))
        self.assertNotIn("BEGIN", json.dumps(red))
        self.assertEqual(red["x"]["authorization_header"], "<REVENUECAT_WEBHOOK_AUTH>")
        self.assertEqual(red["name"], "rayhan")

    def test_target_prices_come_from_data(self):
        # offered batches (pro_t2_a, pro_plus_t1_a, max_t2_c) + the four plan prices; the web-only
        # tier-1 batches (19.90) are not sold in the app
        cat = sc.load_catalog()
        self.assertEqual([sc.money_str(p) for p in cat.target_prices()],
                         ["39.90", "59.90", "94.90", "99.90", "149.90", "169.90", "219.90"])

    def test_apple_price_is_the_explicit_99_point(self):
        cat = sc.load_catalog()
        self.assertEqual([sc.money_str(cat.apple_price(p)) for p in cat.target_prices()],
                         ["39.99", "59.99", "94.99", "99.99", "149.99", "169.99", "219.99"])
        self.assertEqual(cat.apple_price(Decimal("12.34")), Decimal("12.34"))  # unmapped = exact point needed

    def test_99_point_is_picked_exactly_never_the_nearest(self):
        # nearest to 39.90 is 39.95; the catalog asks for 39.99 and pick_point must take exactly that
        grid = {Decimal("39.95"): "a", Decimal("39.99"): "b", Decimal("40.99"): "c"}
        cat = sc.load_catalog()
        self.assertEqual(asc.pick_point(grid, cat.apple_price(Decimal("39.90")), False), ("b", Decimal("39.99")))
        self.assertEqual(asc.pick_point({Decimal("39.95"): "a"}, Decimal("39.99"), False), (None, None))


class CatalogTests(unittest.TestCase):
    def test_catalog_matches_spec_and_rules(self):
        code, out = run_main(lambda a: check_catalog.run(from_db=False), [])
        self.assertEqual(code, 0, out)
        self.assertIn("spec 08 §1.3 table: 6 rows", out)

    def test_spec_parser_reads_six_rows(self):
        self.assertEqual(len(check_catalog.spec_rows(sc.SPEC_PATH.read_text(encoding="utf-8"))), 6)

    def test_seed_is_one_intro_per_subscription_and_no_promotional(self):
        cat = sc.load_catalog()
        apple = [r for r in cat.offer_rows if r.store == "apple"]
        self.assertEqual(sorted((r.product_id, r.offer_kind, r.batch_id) for r in apple), [
            ("rayhan_max_monthly", "intro", "max_t2_c"),
            ("rayhan_pro_monthly", "intro", "pro_t2_a"),
            ("rayhan_pro_plus_monthly", "intro", "pro_plus_t1_a")])
        google = sorted((r.product_id, r.offer_ref) for r in cat.offer_rows if r.store == "google")
        self.assertEqual(google, [("max:monthly", "max-t2-c"), ("pro:monthly", "pro-t2-a"),
                                  ("pro_plus:monthly", "pro-plus-t1-a")])
        levels = {s["product_id"]: s["group_level"] for s in cat.apple["subscriptions"]}
        self.assertEqual(levels, {"rayhan_max_monthly": 1, "rayhan_pro_plus_monthly": 2, "rayhan_pro_monthly": 3})

    def test_rules_catch_bad_names(self):
        cat = sc.load_catalog()
        bad = [sc.OfferRow("google", "pro:monthly", "developer_offer", "pro_t1_a", "pro_t1_a"),
               sc.OfferRow("apple", "rayhan_pro_monthly", "promotional", "pro_t1_a", "pro_t1_a")]
        errs = sc.rule_errors(cat, bad)
        self.assertTrue(any("must be pro-t1-a" in e for e in errs), errs)
        self.assertTrue(any("does not belong" in e for e in errs), errs)


class RolloverTests(unittest.TestCase):
    def setUp(self):
        self.cat = sc.load_catalog()

    def rows(self, plan, attr):
        return {(r.store, r.product_id, r.offer_kind, r.offer_ref, r.batch_id) for r in getattr(plan, attr)}

    def enable(self, batch_id):
        import dataclasses
        self.cat.batches[batch_id] = dataclasses.replace(self.cat.batches[batch_id], enabled=True)

    def test_swap_moves_the_intro_and_the_google_offer_only(self):
        self.enable("max_t2_b")
        p = rb.compute_rollover(self.cat, "max_t2_c", "max_t2_b")
        self.assertEqual(len(p.close), 2)
        self.assertEqual(self.rows(p, "insert"), {
            ("apple", "rayhan_max_monthly", "intro", "intro", "max_t2_b"),
            ("google", "max:monthly", "developer_offer", "max-t2-b", "max_t2_b")})
        self.assertFalse(any(r.offer_kind == "promotional" for r in p.after))
        self.assertEqual(p.apple_intro_changes(), {"rayhan_max_monthly": ("max_t2_c", "max_t2_b")})
        self.assertEqual(p.errors, [])

    def test_none_closes_the_offer_and_leaves_the_others(self):
        p = rb.compute_rollover(self.cat, "pro_t2_a", None)
        self.assertEqual(p.insert, [])
        self.assertEqual(p.apple_intro_changes(), {"rayhan_pro_monthly": ("pro_t2_a", None)})
        self.assertEqual({r.batch_id for r in p.after}, {"pro_plus_t1_a", "max_t2_c"})

    def test_guards(self):
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t2_a", "max_t2_c")      # other plan
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t2_a", "pro_t2_a")      # same batch
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t2_a", "none_such")
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "max_t2_c", "max_t2_b")      # disabled in promo_batches
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t1_a", None)            # web-only batch, no store rows

    def test_suggest_next(self):
        sug = {b: rb.suggest_next(self.cat, self.cat.batch(b)) for b in ("pro_t2_a", "pro_plus_t1_a", "max_t2_c")}
        self.assertEqual(sug, {"pro_t2_a": None, "pro_plus_t1_a": None, "max_t2_c": None})

    def test_sql_literal(self):
        sql = rb.sql_literal(rb.compute_rollover(self.cat, "pro_t2_a", None))
        self.assertIn("WHERE batch_id = 'pro_t2_a' AND valid_to IS NULL;   -- expect 2 row(s)", sql)
        self.assertTrue(sql.startswith("BEGIN;") and sql.endswith("COMMIT;"))


# ─────────────────────────────────────────────────────────────── idempotency against fake APIs
class FakePlay:
    def __init__(self, cat, price_shift=Decimal("0")):
        g = cat.google
        self.calls = []
        self.subs = []
        for s in g["subscriptions"]:
            price = cat.plan_prices[s["plan_id"]] + price_shift
            self.subs.append({"productId": s["product_id"], "listings": play.listings(s), "basePlans": [{
                "basePlanId": "monthly", "state": "ACTIVE", "autoRenewingBasePlanType": {"billingPeriodDuration": "P1M"},
                "regionalConfigs": [{"regionCode": "SA", "price": sc.google_money(price, "SAR")}]}]})
        self.offers = {}
        for r in cat.live_rows("google"):
            b = cat.batch(r.batch_id)
            body = play.offer_body(cat, r.product_id.split(":")[0], b)
            body["state"] = "ACTIVE"
            self.offers.setdefault(r.product_id.split(":")[0], []).append(body)
        po = play.one_time_body(cat, g["one_time"][0])["purchaseOptions"][0]
        po["state"] = "ACTIVE"
        self.otp = {"productId": "basic_7d", "purchaseOptions": [po]}

    def list_all(self, path, key, params=None):
        if path == "/subscriptions":
            return self.subs
        return self.offers.get(path.split("/")[2], [])

    def call(self, method, path, **kw):
        self.calls.append((method, path))
        if method == "GET" and path.startswith("/oneTimeProducts/"):
            return self.otp
        raise AssertionError(f"unexpected write {method} {path}")


class FakeAsc:
    """Answers the GETs asc_setup makes as if everything already exists with the catalog's terms."""

    def __init__(self, cat):
        self.cat = cat
        self.pp = {}  # price point id -> price
        for p in cat.target_prices():
            self.pp[f"pp-{cat.apple_price(p)}"] = cat.apple_price(p)

    def ppid(self, price):
        return f"pp-{sc.dec(price)}"

    def inc(self, price):
        return [{"type": "subscriptionPricePoints", "id": self.ppid(price), "attributes": {"customerPrice": str(price)}}]

    def get_all(self, path, params=None):
        cat, a = self.cat, self.cat.apple
        subs = {s["product_id"]: s for s in a["subscriptions"]}
        if path == "/v1/apps":
            return [{"id": "app1", "attributes": {"bundleId": cat.bundle_id}}], []
        if path.endswith("/subscriptionGroups"):
            return [{"id": "g1", "attributes": {"referenceName": a["subscription_group"]["reference_name"]}}], []
        if path.endswith("/subscriptionGroupLocalizations"):
            return [{"id": f"gl-{k}", "attributes": {"locale": k, **v}} for k, v in a["subscription_group"]["localizations"].items()], []
        if path.endswith("/subscriptions"):
            return [{"id": f"s-{pid}", "attributes": {"productId": pid, "subscriptionPeriod": s["period"],
                                                       "groupLevel": s["group_level"], "state": "READY_TO_SUBMIT"}}
                    for pid, s in subs.items()], []
        pid = path.split("/")[3][2:] if path.startswith("/v1/subscriptions/s-") else None
        if path.endswith("/subscriptionLocalizations"):
            return [{"id": f"l-{k}", "attributes": {"locale": k, **v}} for k, v in subs[pid]["localizations"].items()], []
        if path.endswith("/planAvailabilities"):
            return [{"attributes": {"planType": "UPFRONT"}, "relationships": {"availableTerritories": {"data": [{"id": "SAU"}]}}}], []
        if path.endswith("/pricePoints"):
            return [{"id": k, "attributes": {"customerPrice": str(v)}} for k, v in self.pp.items()], []
        if path.endswith("/prices") and pid:
            price = cat.apple_price(cat.plan_prices[subs[pid]["plan_id"]])
            return [{"relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(price)}}}}], self.inc(price)
        if path.endswith("/introductoryOffers"):
            rows = [r for r in cat.live_rows("apple", pid) if r.offer_kind == "intro"]
            out, inc = [], []
            for r in rows:
                b = cat.batch(r.batch_id)
                price = cat.apple_price(b.price_sar)
                out.append({"id": f"io-{pid}", "attributes": {"offerMode": "PAY_AS_YOU_GO", "duration": "ONE_MONTH",
                                                              "numberOfPeriods": b.months},
                            "relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(price)}}}})
                inc += self.inc(price)
            return out, inc
        if path.endswith("/promotionalOffers"):
            return [{"id": f"po-{r.offer_ref}", "attributes": {"offerCode": r.offer_ref, "offerMode": "PAY_AS_YOU_GO",
                                                               "duration": "ONE_MONTH", "numberOfPeriods": cat.batch(r.batch_id).months}}
                    for r in cat.live_rows("apple", pid) if r.offer_kind == "promotional"], []
        if path.startswith("/v1/subscriptionPromotionalOffers/po-"):
            price = cat.apple_price(cat.batch(path.split("/")[3][3:]).price_sar)
            return [{"relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(price)}}}}], self.inc(price)
        if path.endswith("/inAppPurchasesV2"):
            return [{"id": "iap1", "attributes": {"productId": "rayhan_basic_7d", "inAppPurchaseType": "NON_RENEWING_SUBSCRIPTION"}}], []
        if path.endswith("/inAppPurchaseLocalizations"):
            return [{"id": f"il-{k}", "attributes": {"locale": k, **v}} for k, v in a["non_renewing"][0]["localizations"].items()], []
        if path.endswith("/manualPrices"):
            price = cat.apple_price(cat.plan_prices["basic"])
            return ([{"relationships": {"inAppPurchasePricePoint": {"data": {"id": "ipp"}}, "territory": {"data": {"id": "SAU"}}}}],
                    [{"type": "inAppPurchasePricePoints", "id": "ipp", "attributes": {"customerPrice": str(price)}}])
        raise AssertionError(f"unexpected GET {path}")

    def get(self, path, params=None, ok_404=False):
        if path.endswith("/inAppPurchaseAvailability"):
            return {"data": {"relationships": {"availableTerritories": {"data": [{"id": "SAU"}]}}}}
        if path.endswith("/iapPriceSchedule"):
            return {"data": {"id": "sched1"}}
        raise AssertionError(f"unexpected GET {path}")

    def post(self, *a, **k):
        raise AssertionError("dry-run must not write")


class IdempotencyTests(unittest.TestCase):
    def test_asc_everything_exists_means_no_writes(self):
        cat = sc.load_catalog()
        api = FakeAsc(cat)
        args = SimpleNamespace(allow_nearest=False, legacy_availability=False)
        r = sc.Runner(apply=False, online=True)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            app = asc.find_app(api, cat.bundle_id)
            gid = asc.ensure_group(r, api, cat, app)
            subs = asc.list_subscriptions(api, gid)
            for cfg in cat.apple["subscriptions"]:
                asc.ensure_subscription(r, api, cat, gid, subs, cfg, args)
            asc.ensure_basic(r, api, cat, app, args)
        self.assertEqual((r.counts["write"], r.counts["drift"]), (0, 0), out.getvalue())

    def test_play_everything_exists_means_no_writes_and_price_drift_is_reported(self):
        cat = sc.load_catalog()
        args = SimpleNamespace(regions_version="2022/02", no_activate=False)
        for shift, drift in ((Decimal("0"), 0), (Decimal("1.00"), 3)):
            api = FakePlay(cat, shift)
            r = sc.Runner(apply=False, online=True)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                existing = {s["productId"]: s for s in api.list_all("/subscriptions", "subscriptions")}
                for cfg in cat.google["subscriptions"]:
                    play.ensure_subscription(r, api, cat, cfg, existing, args)
                play.ensure_one_time(r, api, cat, args)
            self.assertEqual((r.counts["write"], r.counts["drift"]), (0, drift), out.getvalue())


class DryRunSmokeTests(unittest.TestCase):
    def test_every_script_dry_runs_offline(self):
        for fn, argv, expect in (
            (asc.main, [], "writes=26"),
            (asc.main, ["--check-prices"], "OFFLINE"),
            (play.main, [], "writes=14"),
            (play.main, ["--check-prices"], "OFFLINE"),
            (rcs.main, [], "writes=27"),
            (rb.main, ["pro_t2_a", "none"], "writes=2"),
        ):
            code, out = run_main(fn, argv)
            self.assertEqual(code, 0, out)
            self.assertIn(expect, out)
            self.assertNotIn("APPLY", out.replace("--apply", ""))

    def test_argument_errors(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                rb.parse_args(["pro_t2_a"])
            with self.assertRaises(SystemExit):
                asc.parse_args(["--only", "nope"])
        with no_creds(), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                asc.main(["--apply"])
            with self.assertRaises(SystemExit):
                rb.main(["pro_t2_a", "none", "--apply-db"])


if __name__ == "__main__":
    unittest.main()
