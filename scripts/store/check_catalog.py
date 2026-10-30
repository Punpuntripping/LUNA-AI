"""Self-check: catalog.json == spec 08 section 1.3 == migration 194 seed (== live DB with --from-db).

  python scripts/store/check_catalog.py            # offline
  python scripts/store/check_catalog.py --from-db  # + live promo_batches / plans / store_offer_batches (read-only)

Exit 0 = consistent, 1 = a mismatch that must be fixed, 0 with INFO lines = expected differences (for example
after a rollover the live mapping legitimately differs from the seed).
"""
from __future__ import annotations

import argparse
import re
import sys

import store_common as sc

ROW_RE = re.compile(r"^\s*\|\s*(apple|google)\s*\|\s*([a-z0-9_:]+)\s*\|\s*(intro|promotional|developer_offer)\s*\|"
                    r"\s*([a-z0-9_\-]+)\s*\|\s*([a-z0-9_]+)\s*\|\s*$")
SQL_ROW_RE = re.compile(r"\(\s*'(apple|google)'\s*,\s*'([a-z0-9_:]+)'\s*,\s*'(intro|promotional|developer_offer)'\s*,"
                        r"\s*'([a-z0-9_\-]+)'\s*,\s*'([a-z0-9_]+)'\s*[,)]")


def spec_rows(text: str) -> set[sc.OfferRow]:
    """The seed table of spec 08 section 1.3 (rows of `| store | product_id | offer_kind | offer_ref | batch |`)."""
    start = text.find("### 1.3")
    end = text.find("### 1.4", start)
    block = text[start:end] if start >= 0 else ""
    return {sc.OfferRow(*m.groups()) for line in block.splitlines() if (m := ROW_RE.match(line))}


def migration_rows(text: str) -> set[sc.OfferRow]:
    """Seed tuples in migration 194: ('store', 'product', 'kind', 'ref', 'batch' ...)."""
    return {sc.OfferRow(*m.groups()) for m in SQL_ROW_RE.finditer(text)}


def diff(name_a: str, a: set, name_b: str, b: set) -> list[str]:
    out = []
    for r in sorted(a - b, key=lambda x: x.key()):
        out.append(f"in {name_a} but not {name_b}: {r}")
    for r in sorted(b - a, key=lambda x: x.key()):
        out.append(f"in {name_b} but not {name_a}: {r}")
    return out


def run(from_db: bool = False) -> int:
    cat = sc.load_catalog(from_db=False)
    seed = set(cat.seed_rows)
    problems: list[str] = []
    infos: list[str] = []

    if len(seed) != len(cat.seed_rows):
        problems.append("catalog.json seed has duplicate rows")
    problems += [f"rule: {e}" for e in sc.rule_errors(cat, cat.seed_rows)]

    spec_text = sc.SPEC_PATH.read_text(encoding="utf-8") if sc.SPEC_PATH.exists() else ""
    spec = spec_rows(spec_text)
    if not spec:
        problems.append(f"could not read the section 1.3 seed table from {sc.SPEC_PATH}")
    else:
        problems += diff("catalog.json", seed, "spec 08 §1.3", spec)
        print(f"spec 08 §1.3 table: {len(spec)} rows")

    migs = sorted(sc.MIGRATIONS_DIR.glob(sc.MIGRATION_194_GLOB))
    if not migs:
        infos.append("migration 194 not written yet: seed comparison skipped")
    else:
        mig = migration_rows(migs[0].read_text(encoding="utf-8"))
        if not mig:
            problems.append(f"{migs[0].name}: no seed tuples found (format changed?)")
        else:
            # the migration may also contain self-test tuples; only the seed set must match exactly
            missing = seed - mig
            extra = {r for r in mig - seed if r.batch_id in cat.batches}
            problems += [f"catalog row missing from {migs[0].name}: {r}" for r in sorted(missing, key=lambda x: x.key())]
            infos += [f"{migs[0].name} has an extra tuple (self-test?): {r}" for r in sorted(extra, key=lambda x: x.key())]
            print(f"{migs[0].name}: {len(mig)} tuples parsed")

    # Apple product ids, Google ids, RevenueCat product list agree with each other
    apple_ids = {s["product_id"] for s in cat.apple["subscriptions"]} | {s["product_id"] for s in cat.apple["non_renewing"]}
    google_ids = {cat.google_product_for(s["plan_id"]) for s in cat.google["subscriptions"]} | \
                 {s["product_id"] for s in cat.google["one_time"]}
    rc_apple = {p["store_identifier"] for p in cat.rc["products"] if p["app"] == "app_store"}
    rc_google = {p["store_identifier"] for p in cat.rc["products"] if p["app"] == "play_store"}
    if apple_ids != rc_apple:
        problems.append(f"revenuecat.products (app_store) {sorted(rc_apple)} != apple ids {sorted(apple_ids)}")
    if google_ids != rc_google:
        problems.append(f"revenuecat.products (play_store) {sorted(rc_google)} != google ids {sorted(google_ids)}")
    ent_keys = {e["lookup_key"] for e in cat.rc["entitlements"]}
    for p in cat.rc["products"] + cat.rc["test_store_products"]:
        if p["entitlement"] not in ent_keys:
            problems.append(f"product {p['store_identifier']} -> unknown entitlement {p['entitlement']}")
    for tag in cat.google["offer_tags"] + list(cat.google["tier_tags"].values()):
        if not re.match(r"^[a-z0-9\-]{1,20}$", tag):
            problems.append(f"Play offer tag '{tag}' breaks RFC-1034 / 20 chars")
    for s in cat.apple["subscriptions"] + cat.apple["non_renewing"]:
        for loc, v in s["localizations"].items():
            if len(v["name"]) > 30 or len(v["description"]) > 45:
                infos.append(f"{s['product_id']} {loc}: name {len(v['name'])} / description {len(v['description'])} chars "
                             "(ASC form limits are about 30 / 45; verify on first --apply)")

    if from_db:
        live = sc.load_catalog(from_db=True)
        snap = cat
        for bid, b in live.batches.items():
            s = snap.batches.get(bid)
            if s is None:
                infos.append(f"DB batch {bid} is not in the catalog snapshot (fine: scripts use --from-db)")
            elif (s.price_sar, s.months, s.plan_id, s.price_tier, s.enabled) != (b.price_sar, b.months, b.plan_id, b.price_tier, b.enabled):
                infos.append(f"snapshot is stale for {bid}: snapshot {s.price_sar} x{s.months} enabled={s.enabled} / "
                             f"DB {b.price_sar} x{b.months} enabled={b.enabled}")
            print(f"  DB {bid}: {sc.money_str(b.price_sar)} x{b.months} seats {b.seats_live}/{b.seat_limit}"
                  f"{'' if b.enabled else ' DISABLED'}")
        for plan, price in live.plan_prices.items():
            if snap.plan_prices.get(plan) != price:
                infos.append(f"snapshot plan price {plan}: {snap.plan_prices.get(plan)} / DB {price}")
        if live.mapping_live:
            problems += [f"live mapping rule: {e}" for e in sc.rule_errors(live)]
            for line in diff("seed", seed, "live store_offer_batches", set(live.offer_rows)):
                infos.append(line + " (expected after a rollover)")
        else:
            infos.append("store_offer_batches does not exist in the DB yet (migration 194 not applied)")

    for i in infos:
        print(f"INFO  {i}")
    for p in problems:
        print(f"FAIL  {p}")
    print(f"\ncatalog check: {'OK' if not problems else f'{len(problems)} problem(s)'} "
          f"({len(seed)} seed rows, {len(cat.batches)} batches in snapshot)")
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    sc.setup_stdout()
    p = argparse.ArgumentParser(description="catalog.json vs spec 08 §1.3 vs migration 194 (vs live DB).")
    p.add_argument("--from-db", action="store_true", help="also compare with the live DB (read-only)")
    args = p.parse_args(argv)
    try:
        return run(from_db=args.from_db)
    except sc.StoreScriptError as exc:
        sc.die(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
