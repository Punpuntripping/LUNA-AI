"""Roll a filled seat batch over to the next one, on the stores and in store_offer_batches. Dry-run by default.

  python scripts/store/rollover_batch.py <filled_batch_id> <next_batch_id|none> --from-db
  python scripts/store/rollover_batch.py max_t1_a max_t2_a --from-db --apply            # stores
  python scripts/store/rollover_batch.py max_t1_a max_t2_a --from-db --apply-db         # DB (one transaction)
  (both flags together: stores first, DB right after)

What it changes (derived from spec 08 section 1.3 naming rules):
  DB    UPDATE store_offer_batches SET valid_to = now() on the filled batch's live rows, and INSERT the next
        batch's rows: Apple promotional (code = batch id) + Google developer offer (batch id with hyphens),
        plus the Apple intro of the next batch's product when that product loses its intro (one intro per
        product). Rows already live are left alone.
  Apple intro offers can't be edited: DELETE the product's current SAU intro, POST the next batch's intro.
        Adds the next batch's promotional offer. The filled batch's promotional offer stays on Apple (never
        offered again once the DB row is closed; Apple allows 10 per subscription).
  Google deactivates the filled batch's offer; creates + activates the next batch's offer (or activates it).

'none' as the next batch = close the filled batch only (e.g. pro_t1_b: Tier 1 is over, the Tier 2 product
already sells). Timing: run it the day the batch FILLS. Before that the web still sells the filled batch while
the app finds no live mapping for it and quotes the regular price (spec 08 section 2.3).
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field

import asc_setup as asc
import play_setup as play
import store_common as sc


@dataclass
class RolloverPlan:
    filled: sc.Batch
    next: sc.Batch | None
    close: list[sc.OfferRow]
    insert: list[sc.OfferRow]
    after: list[sc.OfferRow]
    errors: list[str] = field(default_factory=list)

    def apple_intro_changes(self) -> dict[str, tuple[str | None, str | None]]:
        """product -> (closing intro batch, new intro batch)."""
        out: dict[str, list] = {}
        for r in self.close:
            if r.store == "apple" and r.offer_kind == "intro":
                out.setdefault(r.product_id, [None, None])[0] = r.batch_id
        for r in self.insert:
            if r.store == "apple" and r.offer_kind == "intro":
                out.setdefault(r.product_id, [None, None])[1] = r.batch_id
        return {k: (v[0], v[1]) for k, v in out.items()}


def compute_rollover(cat: sc.Catalog, filled_id: str, next_id: str | None) -> RolloverPlan:
    for b in (filled_id, next_id):
        if b is not None and not sc.BATCH_RE.match(b):
            raise sc.StoreScriptError(f"bad batch id '{b}'")
    filled = cat.batch(filled_id)
    nxt = cat.batch(next_id) if next_id else None
    if nxt is not None:
        if nxt.batch_id == filled.batch_id:
            raise sc.StoreScriptError("the next batch must differ from the filled one")
        if nxt.plan_id != filled.plan_id:
            raise sc.StoreScriptError(f"{nxt.batch_id} is plan {nxt.plan_id}, {filled.batch_id} is plan {filled.plan_id}")
        if not nxt.enabled:
            raise sc.StoreScriptError(f"{nxt.batch_id} is disabled in promo_batches")
    live = list(cat.offer_rows)
    close = [r for r in live if r.batch_id == filled.batch_id]
    if not close:
        raise sc.StoreScriptError(f"{filled.batch_id} has no live store_offer_batches rows ({cat.mapping_source}). "
                                  "Already rolled over?")
    remaining = [r for r in live if r.batch_id != filled.batch_id]
    keys = {r.key() for r in remaining}
    insert: list[sc.OfferRow] = []
    if nxt is not None:
        product = cat.apple_product_for(nxt.plan_id, nxt.price_tier)
        if not any(r.store == "apple" and r.product_id == product and r.offer_kind == "intro" for r in remaining):
            insert.append(sc.OfferRow("apple", product, "intro", "intro", nxt.batch_id))
        for row in (sc.OfferRow("apple", product, "promotional", nxt.batch_id, nxt.batch_id),
                    sc.OfferRow("google", cat.google_product_for(nxt.plan_id), "developer_offer",
                                sc.Catalog.google_offer_id(nxt.batch_id), nxt.batch_id)):
            if row.key() not in keys:
                insert.append(row)
    after = remaining + insert
    return RolloverPlan(filled, nxt, close, insert, after, sc.rule_errors(cat, after))


def suggest_next(cat: sc.Catalog, filled: sc.Batch) -> str | None:
    """What promo_active_batch would sell on the same store product once `filled` is full."""
    def open_(b: sc.Batch) -> bool:
        return b.enabled and (b.seats_live is None or b.seat_limit is None or b.seats_live < b.seat_limit)
    same = sorted((b for b in cat.batches.values() if b.plan_id == filled.plan_id and b.price_tier == filled.price_tier
                   and b.batch_order > filled.batch_order and open_(b)), key=lambda b: b.batch_order)
    if same:
        return same[0].batch_id
    product = cat.apple_product_for(filled.plan_id, filled.price_tier)
    for tier in (1, 2):
        if tier <= filled.price_tier:
            continue
        cands = sorted((b for b in cat.batches.values() if b.plan_id == filled.plan_id and b.price_tier == tier and open_(b)),
                       key=lambda b: b.batch_order)
        if cands and cat.apple_product_for(filled.plan_id, tier) == product:
            return cands[0].batch_id
    return None


def sql_literal(plan: RolloverPlan) -> str:
    lines = ["BEGIN;",
             "UPDATE public.store_offer_batches SET valid_to = now()",
             f" WHERE batch_id = '{plan.filled.batch_id}' AND valid_to IS NULL;   -- expect {len(plan.close)} row(s)"]
    if plan.insert:
        lines.append("INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id) VALUES")
        vals = [f"  ('{r.store}', '{r.product_id}', '{r.offer_kind}', '{r.offer_ref}', '{r.batch_id}')" for r in plan.insert]
        lines.append(",\n".join(vals) + ";")
    lines.append("COMMIT;")
    return "\n".join(lines)


def apply_db(plan: RolloverPlan, cat: sc.Catalog) -> None:
    conn = sc.db_connect(read_only=False)
    try:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("LOCK TABLE public.store_offer_batches IN SHARE ROW EXCLUSIVE MODE")
                cur.execute("SELECT store, product_id, offer_kind, offer_ref, batch_id FROM public.store_offer_batches "
                            "WHERE valid_to IS NULL")
                now_live = {sc.OfferRow(*r) for r in cur.fetchall()}
                if now_live != set(cat.offer_rows):
                    raise sc.StoreScriptError("store_offer_batches changed since it was read; re-run the dry-run")
                cur.execute("UPDATE public.store_offer_batches SET valid_to = now() "
                            "WHERE batch_id = %s AND valid_to IS NULL", (plan.filled.batch_id,))
                if cur.rowcount != len(plan.close):
                    raise sc.StoreScriptError(f"UPDATE touched {cur.rowcount} rows, expected {len(plan.close)}")
                for r in plan.insert:
                    cur.execute("INSERT INTO public.store_offer_batches (store, product_id, offer_kind, offer_ref, batch_id) "
                                "VALUES (%s, %s, %s, %s, %s)", (r.store, r.product_id, r.offer_kind, r.offer_ref, r.batch_id))
                cur.execute("SELECT store, product_id, offer_kind, offer_ref, batch_id FROM public.store_offer_batches "
                            "WHERE valid_to IS NULL")
                final = {sc.OfferRow(*r) for r in cur.fetchall()}
                if final != set(plan.after):
                    raise sc.StoreScriptError("post-check failed: live rows differ from the plan; rolled back")
        print(f"  DB committed: closed {len(plan.close)} row(s), inserted {len(plan.insert)} row(s).")
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────── store sides
def apple_side(r: sc.Runner, api, cat: sc.Catalog, plan: RolloverPlan, args) -> None:
    changes = plan.apple_intro_changes()
    new_promos = [x for x in plan.insert if x.store == "apple" and x.offer_kind == "promotional"]
    if not changes and not new_promos:
        return
    territory = cat.apple["territory"]
    r.section("Apple")
    app_id = asc.find_app(api, cat.bundle_id)
    gid = asc.find_group(api, app_id, cat.apple["subscription_group"]["reference_name"])
    subs = asc.list_subscriptions(api, gid)
    if api is not None and gid is None:
        raise sc.StoreScriptError("subscription group not found; run asc_setup.py first")

    def sid_of(product: str) -> str:
        if api is None:
            return f"<subscription id of {product}>"
        if product not in subs:
            raise sc.StoreScriptError(f"{product} not found in App Store Connect; run asc_setup.py first")
        return subs[product]["id"]

    for product, (old, new) in changes.items():
        sid = sid_of(product)
        current = asc.list_intros(api, sid, territory)
        if api is None:
            r.write(f"{product}: delete the current {territory} intro offer ({old} terms; Apple intro offers can't be edited)",
                    "DELETE", "/v1/subscriptionIntroductoryOffers/{current intro id}")
        for offer, price in current:
            a = offer.get("attributes") or {}
            r.write(f"{product}: delete current intro {a.get('offerMode')} {sc.money_str(price) if price else '?'} x "
                    f"{a.get('numberOfPeriods')} (was {old})", "DELETE", f"/v1/subscriptionIntroductoryOffers/{offer['id']}",
                    fn=lambda o=offer: api.delete(f"/v1/subscriptionIntroductoryOffers/{o['id']}"))
        if api is not None and not current:
            r.note(f"{product}: no current {territory} intro on Apple")
        if new:
            b = cat.batch(new)
            grid = asc.price_grid(api, "subscription", sid, territory)
            ppid = asc.resolve_point(r, grid, b.price_sar, sid, f"{product} intro", args.allow_nearest)
            body = asc.intro_body(sid, territory, b.months, ppid)
            r.write(f"{product}: new intro {sc.money_str(b.price_sar)} SAR x {b.months} ({new})", "POST",
                    "/v1/subscriptionIntroductoryOffers", body, fn=lambda bd=body: api.post("/v1/subscriptionIntroductoryOffers", bd))
        else:
            r.note(f"{product}: no next intro (the product sells at the regular price, or not at all)")
    for row in new_promos:
        sid = sid_of(row.product_id)
        existing = asc.list_promos(api, sid)
        if row.offer_ref in existing:
            r.skip(f"{row.product_id} promotional {row.offer_ref}")
            continue
        b = cat.batch(row.batch_id)
        grid = asc.price_grid(api, "subscription", sid, territory)
        ppid = asc.resolve_point(r, grid, b.price_sar, sid, f"{row.product_id} promotional {b.batch_id}", args.allow_nearest)
        body = asc.promo_body(sid, territory, b, ppid)
        r.write(f"{row.product_id}: promotional offer code {b.batch_id} {sc.money_str(b.price_sar)} SAR x {b.months}",
                "POST", "/v1/subscriptionPromotionalOffers", body, fn=lambda bd=body: api.post("/v1/subscriptionPromotionalOffers", bd))
    for row in plan.close:
        if row.store == "apple" and row.offer_kind == "promotional":
            r.note(f"{row.product_id}: promotional offer {row.offer_ref} stays on Apple (closed in the DB, never offered)")


def google_side(r: sc.Runner, api, cat: sc.Catalog, plan: RolloverPlan, args) -> None:
    closing = [x for x in plan.close if x.store == "google"]
    wanted = [x for x in plan.after if x.store == "google" and plan.next is not None and x.batch_id == plan.next.batch_id]
    if not closing and not wanted:
        return
    r.section("Google Play")
    bp = cat.google["base_plan_id"]

    def offers_of(sub_id: str) -> dict[str, dict]:
        if api is None:
            return {}
        return {o["offerId"]: o for o in api.list_all(f"/subscriptions/{sub_id}/basePlans/{bp}/offers",
                                                       "subscriptionOffers", {"pageSize": 100})}
    for row in closing:
        sub_id = row.product_id.split(":")[0]
        o = offers_of(sub_id).get(row.offer_ref)
        if api is not None and (o is None or o.get("state") != "ACTIVE"):
            r.skip(f"offer {row.offer_ref}", f"not active ({o.get('state') if o else 'missing'})")
            continue
        play.deactivate_offer(r, api, cat, sub_id, row.offer_ref)
    for row in wanted:
        sub_id = row.product_id.split(":")[0]
        if api is None and row not in plan.insert:
            r.skip(f"offer {row.offer_ref}", "already live in the mapping (created by play_setup.py; state checked when online)")
            continue
        o = offers_of(sub_id).get(row.offer_ref)
        if o is None:
            b = cat.batch(row.batch_id)
            body = play.offer_body(cat, sub_id, b)
            params = {"offerId": row.offer_ref, "regionsVersion.version": args.regions_version}
            path = f"/subscriptions/{sub_id}/basePlans/{bp}/offers"
            r.write(f"create developer-determined offer {row.offer_ref}: {sc.money_str(b.price_sar)} SAR x {b.months}",
                    "POST", f"{play.API_ROOT}/{cat.package_name}{path}?offerId={row.offer_ref}"
                    f"&regionsVersion.version={args.regions_version}", body,
                    fn=lambda bd=body, p=params, pa=path: api.call("POST", pa, params=p, body=bd))
            play.activate_offer(r, api, cat, sub_id, row.offer_ref)
        elif o.get("state") != "ACTIVE":
            play.activate_offer(r, api, cat, sub_id, row.offer_ref)
        else:
            r.skip(f"offer {row.offer_ref}", "active")


# ─────────────────────────────────────────────────────────────── main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Swap a filled seat batch for the next one on Apple, Google and in "
                                "store_offer_batches. Dry-run unless --apply / --apply-db.")
    p.add_argument("filled_batch_id", help="the batch that filled, e.g. pro_t1_a")
    p.add_argument("next_batch_id", help="the batch to sell next, e.g. pro_t1_b, or 'none'")
    p.add_argument("--from-db", action="store_true", help="read prices, seats and the live mapping from the DB (read-only)")
    p.add_argument("--apply", action="store_true", help="perform the store-side changes")
    p.add_argument("--apply-db", action="store_true", help="execute the store_offer_batches change in one transaction")
    p.add_argument("--use-snapshot", action="store_true", help="allow --apply with catalog.json snapshot prices")
    p.add_argument("--stores", default="apple,google", help="which store sides to run (default apple,google)")
    p.add_argument("--allow-nearest", action="store_true", help="Apple: use the nearest SAR price point if exact is missing")
    p.add_argument("--key-id", help="ASC API key id (env ASC_KEY_ID)")
    p.add_argument("--issuer-id", help="ASC issuer id (env ASC_ISSUER_ID)")
    p.add_argument("--p8", help="ASC .p8 path (env ASC_PRIVATE_KEY_PATH)")
    p.add_argument("--service-account", help="Play service-account JSON path (env PLAY_SERVICE_ACCOUNT_JSON)")
    p.add_argument("--regions-version", default=None, help="Play regionsVersion.version (default from catalog.json)")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    sc.setup_stdout()
    args = parse_args(argv)
    nxt = None if args.next_batch_id.lower() == "none" else args.next_batch_id
    stores = {s.strip() for s in args.stores.split(",") if s.strip()}
    cat = sc.load_catalog(from_db=args.from_db)
    args.regions_version = args.regions_version or cat.google["regions_version"]
    if args.apply_db and not cat.mapping_live:
        sc.die("--apply-db needs --from-db and migration 194 applied (store_offer_batches must exist)")
    sc.check_apply_prices(cat, args.apply, args.use_snapshot)
    try:
        plan = compute_rollover(cat, args.filled_batch_id, nxt)
    except sc.StoreScriptError as exc:
        sc.die(str(exc))
    if plan.errors:
        sc.die("the mapping after the rollover would break the rules:\n  - " + "\n  - ".join(plan.errors))

    asc_api = asc.api_from_args(args) if "apple" in stores else None
    play_api = play.api_from_args(args, cat.package_name) if "google" in stores else None
    if args.apply and (("apple" in stores and asc_api is None) or ("google" in stores and play_api is None)):
        sc.die("--apply needs credentials for every store in --stores (ASC_* env / PLAY_SERVICE_ACCOUNT_JSON)")
    sc.print_header("rollover_batch.py", cat, args.apply, asc_api is not None or play_api is not None,
                    [f"rollover: {plan.filled.batch_id} -> {plan.next.batch_id if plan.next else 'none'}; stores {sorted(stores)}"])

    f = plan.filled
    print("\n== batches")
    for b in (f, plan.next):
        if b is None:
            continue
        seats = (f"{b.seats_live}/{b.seat_limit} seats live" if b.seats_live is not None else "seats: --from-db to see")
        print(f"  {b.batch_id}: plan {b.plan_id} tier {b.price_tier} order {b.batch_order} — "
              f"{sc.money_str(b.price_sar)} SAR x {b.months}, {seats}{'' if b.enabled else ', DISABLED'}")
    if f.seats_live is not None and f.seat_limit is not None and f.seats_live < f.seat_limit:
        print(f"  WARN  {f.batch_id} is not full yet ({f.seats_live}/{f.seat_limit}). Until it fills the web keeps selling it, "
              "and the app finds no live mapping for it (regular price on that product). Prefer the day it fills.")
    sug = suggest_next(cat, f)
    if (sug or None) != nxt:
        print(f"  WARN  promo_active_batch order suggests next = {sug or 'none'} (you asked {nxt or 'none'})")

    print("\n== store_offer_batches")
    for row in plan.close:
        print(f"  close  {row.store:<6} {row.product_id:<26} {row.offer_kind:<15} {row.offer_ref:<10} {row.batch_id}")
    for row in plan.insert:
        print(f"  insert {row.store:<6} {row.product_id:<26} {row.offer_kind:<15} {row.offer_ref:<10} {row.batch_id}")
    print("\n" + sql_literal(plan))

    r = sc.Runner(apply=args.apply, online=asc_api is not None or play_api is not None)
    try:
        if "apple" in stores:
            apple_side(r, asc_api, cat, plan, args)
        if "google" in stores:
            google_side(r, play_api, cat, plan, args)
    except sc.StoreScriptError as exc:
        r.summary()
        sc.die(f"{exc}\n(the DB was NOT changed)")
    r.summary()
    if args.apply_db:
        print("\n== applying the DB change")
        try:
            apply_db(plan, cat)
        except sc.StoreScriptError as exc:
            sc.die(str(exc))
    else:
        print("-- DB not changed (add --apply-db, after the store side, to run the SQL above in one transaction).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
