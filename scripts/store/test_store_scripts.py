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
        cat = sc.load_catalog()
        self.assertEqual([sc.money_str(p) for p in cat.target_prices()],
                         ["19.90", "39.90", "59.90", "94.90", "149.90", "189.90", "289.90"])


class CatalogTests(unittest.TestCase):
    def test_catalog_matches_spec_and_rules(self):
        code, out = run_main(lambda a: check_catalog.run(from_db=False), [])
        self.assertEqual(code, 0, out)
        self.assertIn("spec 08 §1.3 table: 11 rows", out)

    def test_spec_parser_reads_eleven_rows(self):
        self.assertEqual(len(check_catalog.spec_rows(sc.SPEC_PATH.read_text(encoding="utf-8"))), 11)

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

    def test_max_t1_to_t2_moves_only_the_intro(self):
        p = rb.compute_rollover(self.cat, "max_t1_a", "max_t2_a")
        self.assertEqual(len(p.close), 3)
        self.assertEqual(self.rows(p, "insert"), {("apple", "rayhan_max_monthly", "intro", "intro", "max_t2_a")})
        self.assertEqual(p.apple_intro_changes(), {"rayhan_max_monthly": ("max_t1_a", "max_t2_a")})
        self.assertEqual(p.errors, [])

    def test_pro_t1_a_to_b_matches_migration_194_example(self):
        p = rb.compute_rollover(self.cat, "pro_t1_a", "pro_t1_b")
        self.assertEqual(self.rows(p, "insert"), {
            ("apple", "rayhan_pro_monthly_offer", "intro", "intro", "pro_t1_b"),
            ("apple", "rayhan_pro_monthly_offer", "promotional", "pro_t1_b", "pro_t1_b"),
            ("google", "pro:monthly", "developer_offer", "pro-t1-b", "pro_t1_b")})
        # chain: then pro_t1_b fills, Tier 1 ends
        self.cat.offer_rows = p.after
        p2 = rb.compute_rollover(self.cat, "pro_t1_b", None)
        self.assertEqual(p2.insert, [])
        self.assertEqual(p2.apple_intro_changes(), {"rayhan_pro_monthly_offer": ("pro_t1_b", None)})
        self.assertFalse(any(r.batch_id.startswith("pro_t1") for r in p2.after))

    def test_max_t2_a_to_b_keeps_the_t1_intro(self):
        p = rb.compute_rollover(self.cat, "max_t2_a", "max_t2_b")
        self.assertEqual(p.apple_intro_changes(), {})
        self.assertIn(("apple", "rayhan_max_monthly", "intro", "intro", "max_t1_a"), self.rows(p, "after"))

    def test_guards(self):
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t1_a", "max_t2_a")
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t1_a", "pro_t1_a")
        with self.assertRaises(sc.StoreScriptError):
            rb.compute_rollover(self.cat, "pro_t1_b", "none_such")

    def test_suggest_next(self):
        sug = {b: rb.suggest_next(self.cat, self.cat.batch(b)) for b in self.cat.batches}
        self.assertEqual(sug, {"pro_t1_a": "pro_t1_b", "pro_t1_b": None, "pro_t2_a": None,
                               "max_t1_a": "max_t2_a", "max_t2_a": "max_t2_b", "max_t2_b": None})

    def test_sql_literal(self):
        sql = rb.sql_literal(rb.compute_rollover(self.cat, "pro_t1_a", "pro_t1_b"))
        self.assertIn("WHERE batch_id = 'pro_t1_a' AND valid_to IS NULL;   -- expect 3 row(s)", sql)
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
            self.pp[f"pp-{p}"] = p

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
            price = cat.plan_prices[subs[pid]["plan_id"]]
            return [{"relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(price)}}}}], self.inc(price)
        if path.endswith("/introductoryOffers"):
            rows = [r for r in cat.live_rows("apple", pid) if r.offer_kind == "intro"]
            out, inc = [], []
            for r in rows:
                b = cat.batch(r.batch_id)
                out.append({"id": f"io-{pid}", "attributes": {"offerMode": "PAY_AS_YOU_GO", "duration": "ONE_MONTH",
                                                              "numberOfPeriods": b.months},
                            "relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(b.price_sar)}}}})
                inc += self.inc(b.price_sar)
            return out, inc
        if path.endswith("/promotionalOffers"):
            return [{"id": f"po-{r.offer_ref}", "attributes": {"offerCode": r.offer_ref, "offerMode": "PAY_AS_YOU_GO",
                                                               "duration": "ONE_MONTH", "numberOfPeriods": cat.batch(r.batch_id).months}}
                    for r in cat.live_rows("apple", pid) if r.offer_kind == "promotional"], []
        if path.startswith("/v1/subscriptionPromotionalOffers/po-"):
            b = cat.batch(path.split("/")[3][3:])
            return [{"relationships": {"subscriptionPricePoint": {"data": {"id": self.ppid(b.price_sar)}}}}], self.inc(b.price_sar)
        if path.endswith("/inAppPurchasesV2"):
            return [{"id": "iap1", "attributes": {"productId": "rayhan_basic_7d", "inAppPurchaseType": "NON_RENEWING_SUBSCRIPTION"}}], []
        if path.endswith("/inAppPurchaseLocalizations"):
            return [{"id": f"il-{k}", "attributes": {"locale": k, **v}} for k, v in a["non_renewing"][0]["localizations"].items()], []
        if path.endswith("/manualPrices"):
            price = cat.plan_prices["basic"]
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
        for shift, drift in ((Decimal("0"), 0), (Decimal("1.00"), 2)):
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
            (asc.main, [], "writes=30"),
            (asc.main, ["--check-prices"], "OFFLINE"),
            (play.main, [], "writes=14"),
            (play.main, ["--check-prices"], "OFFLINE"),
            (rcs.main, [], "writes=24"),
            (rb.main, ["pro_t1_a", "pro_t1_b"], "writes=6"),
        ):
            code, out = run_main(fn, argv)
            self.assertEqual(code, 0, out)
            self.assertIn(expect, out)
            self.assertNotIn("APPLY", out.replace("--apply", ""))

    def test_argument_errors(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                rb.parse_args(["pro_t1_a"])
            with self.assertRaises(SystemExit):
                asc.parse_args(["--only", "nope"])
        with no_creds(), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                asc.main(["--apply"])
            with self.assertRaises(SystemExit):
                rb.main(["pro_t1_a", "pro_t1_b", "--apply-db"])


if __name__ == "__main__":
    unittest.main()
