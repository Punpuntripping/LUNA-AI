"""Shared helpers for the Phase 4b store scripts (scripts/store/*.py).

- Catalog: scripts/store/catalog.json (product ids, copy, the spec 08 section 1.3 offer mapping)
  plus prices from either the dated snapshot in that file or, with --from-db, the live
  promo_batches / plans / store_offer_batches tables (read-only transaction).
- Runner: prints the exact plan of API calls; executes writes only with --apply.
- Small HTTP wrapper with retry on 429/5xx, and redaction so secrets never reach the terminal.

Nothing here talks to a store by itself. Python 3.11+, stdlib + httpx + PyJWT[crypto] (+ psycopg for
--from-db / --apply-db).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable, Iterable

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CATALOG_PATH = HERE / "catalog.json"
SPEC_PATH = REPO / ".claude" / "plans" / "mobile" / "08_phase4b_build_spec.md"
MIGRATION_194_GLOB = "194_*.sql"
MIGRATIONS_DIR = REPO / "shared" / "db" / "migrations"

ID_RE = re.compile(r"^[a-z0-9_:\-]+$")
BATCH_RE = re.compile(r"^[a-z0-9_]+$")


# ─────────────────────────────────────────────────────────────── terminal / errors
def setup_stdout() -> None:
    """Arabic copy is printed; the Windows console defaults to cp1252."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


class StoreScriptError(RuntimeError):
    """A clean, operator-facing failure (no traceback needed)."""


def die(msg: str, code: int = 1) -> None:
    print(f"\nERROR: {msg}", file=sys.stderr)
    raise SystemExit(code)


# ─────────────────────────────────────────────────────────────── money
def dec(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def money_str(value: Any) -> str:
    return f"{dec(value):.2f}"


def google_money(value: Any, currency: str) -> dict[str, Any]:
    """Play `Money`: whole units as a string + nanos (10^-9). 19.90 -> units '19', nanos 900000000."""
    d = dec(value)
    units = int(d)
    nanos = int(((d - units) * Decimal(1_000_000_000)).to_integral_value())
    return {"currencyCode": currency, "units": str(units), "nanos": nanos}


def money_from_google(m: dict[str, Any] | None) -> Decimal | None:
    if not m:
        return None
    return dec(Decimal(str(m.get("units", "0"))) + Decimal(int(m.get("nanos", 0))) / Decimal(1_000_000_000))


# ─────────────────────────────────────────────────────────────── redaction
_SECRET_KEY_RE = re.compile(r"(secret|private|password|token|credential|authorization|api_key|apikey)", re.I)


def redact(obj: Any) -> Any:
    """Deep copy with secret-looking values replaced. Used for every printed body."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            is_placeholder_value = isinstance(v, str) and v.startswith("<") and v.endswith(">")
            if isinstance(k, str) and _SECRET_KEY_RE.search(k) and v not in (None, "") and not is_placeholder_value:
                out[k] = f"<redacted {len(str(v))} chars>"
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(x) for x in obj]
    return obj


def describe_secret(value: str | None) -> str:
    if not value:
        return "<missing>"
    return f"<set, {len(value)} chars>"


# ─────────────────────────────────────────────────────────────── catalog model
@dataclass(frozen=True)
class Batch:
    batch_id: str
    plan_id: str
    price_tier: int
    batch_order: int
    price_sar: Decimal
    months: int
    seat_limit: int | None = None
    enabled: bool = True
    seats_live: int | None = None  # only with --from-db


@dataclass(frozen=True)
class OfferRow:
    store: str          # apple | google
    product_id: str     # rayhan_pro_monthly | pro:monthly
    offer_kind: str     # intro | promotional | developer_offer
    offer_ref: str      # 'intro' | batch id | hyphenated batch id
    batch_id: str

    def key(self) -> tuple[str, str, str, str]:
        return (self.store, self.product_id, self.offer_kind, self.offer_ref)


@dataclass
class Catalog:
    raw: dict[str, Any]
    batches: dict[str, Batch]
    plan_prices: dict[str, Decimal]
    offer_rows: list[OfferRow]
    price_source: str
    mapping_source: str
    prices_live: bool = False
    mapping_live: bool = False
    seed_rows: list[OfferRow] = field(default_factory=list)

    # ---- convenience
    @property
    def bundle_id(self) -> str:
        return self.raw["app"]["bundle_id"]

    @property
    def package_name(self) -> str:
        return self.raw["app"]["package_name"]

    @property
    def apple(self) -> dict[str, Any]:
        return self.raw["apple"]

    @property
    def google(self) -> dict[str, Any]:
        return self.raw["google"]

    @property
    def rc(self) -> dict[str, Any]:
        return self.raw["revenuecat"]

    def batch(self, batch_id: str) -> Batch:
        if batch_id not in self.batches:
            raise StoreScriptError(f"unknown batch '{batch_id}' (known: {', '.join(sorted(self.batches))})")
        return self.batches[batch_id]

    def apple_product_for(self, plan_id: str, tier: int) -> str:
        for sub in self.apple["subscriptions"]:
            if sub["plan_id"] == plan_id and tier in sub["price_tiers"]:
                return sub["product_id"]
        raise StoreScriptError(f"no Apple subscription in catalog.json for plan={plan_id} tier={tier}")

    def google_subscription_for(self, plan_id: str) -> str:
        for sub in self.google["subscriptions"]:
            if sub["plan_id"] == plan_id:
                return sub["product_id"]
        raise StoreScriptError(f"no Google subscription in catalog.json for plan={plan_id}")

    def google_product_for(self, plan_id: str) -> str:
        """RevenueCat / webhook product id for a Play subscription: '<subscription>:<base plan>'."""
        return f"{self.google_subscription_for(plan_id)}:{self.google['base_plan_id']}"

    @staticmethod
    def google_offer_id(batch_id: str) -> str:
        return batch_id.replace("_", "-")

    def live_rows(self, store: str | None = None, product_id: str | None = None) -> list[OfferRow]:
        return [r for r in self.offer_rows
                if (store is None or r.store == store) and (product_id is None or r.product_id == product_id)]

    def offered_batches(self) -> list[Batch]:
        """The batches a store offer sells (the live mapping), not every web batch: the
        profession tier-1 batches are web-only (owner 2026-12-02)."""
        ids = sorted({r.batch_id for r in self.offer_rows if r.batch_id in self.batches})
        return [self.batches[i] for i in ids]

    def target_prices(self) -> list[Decimal]:
        """Every distinct web SAR price the stores must carry: offered batch prices + regular plan prices."""
        prices = {b.price_sar for b in self.offered_batches()}
        prices |= set(self.plan_prices.values())
        return sorted(prices)

    def apple_price(self, web_price: Decimal) -> Decimal:
        """The Apple SAR customerPrice for a web SAR price (catalog apple.price_points, the
        owner's .99 rule). A price the map does not name is used as is (it must then be an
        exact Apple point)."""
        mapped = (self.apple.get("price_points") or {}).get(money_str(web_price))
        return dec(mapped) if mapped is not None else dec(web_price)


def _load_raw() -> dict[str, Any]:
    with CATALOG_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def _seed_rows(raw: dict[str, Any]) -> list[OfferRow]:
    return [OfferRow(**r) for r in raw["store_offer_batches_seed"]]


def _snapshot_batches(raw: dict[str, Any]) -> dict[str, Batch]:
    out = {}
    for bid, b in raw["price_snapshot"]["batches"].items():
        out[bid] = Batch(batch_id=bid, plan_id=b["plan_id"], price_tier=int(b["price_tier"]),
                         batch_order=int(b["batch_order"]), price_sar=dec(b["price_sar"]),
                         months=int(b["months"]), seat_limit=b.get("seat_limit"),
                         enabled=bool(b.get("enabled", True)))
    return out


def load_catalog(from_db: bool = False) -> Catalog:
    raw = _load_raw()
    seed = _seed_rows(raw)
    snap = raw["price_snapshot"]
    cat = Catalog(
        raw=raw,
        batches=_snapshot_batches(raw),
        plan_prices={k: dec(v) for k, v in snap["plans"].items()},
        offer_rows=list(seed),
        price_source=f"catalog.json snapshot ({snap['read_at']})",
        mapping_source="catalog.json seed (= spec 08 section 1.3)",
        seed_rows=seed,
    )
    if from_db:
        live = read_db_state(plan_ids=sorted(cat.plan_prices))
        cat.batches = live["batches"]
        cat.plan_prices = live["plan_prices"]
        cat.price_source = "live DB (promo_batches + plans)"
        cat.prices_live = True
        if live["offer_rows"] is not None:
            cat.offer_rows = live["offer_rows"]
            cat.mapping_source = "live DB (store_offer_batches, valid_to IS NULL)"
            cat.mapping_live = True
        else:
            cat.mapping_source += " — store_offer_batches does not exist yet (migration 194 not applied)"
    return cat


# ─────────────────────────────────────────────────────────────── rule checks
def rule_errors(cat: Catalog, rows: Iterable[OfferRow] | None = None) -> list[str]:
    """Naming + consistency rules of spec 08 section 1.3 for a set of offer rows."""
    rows = list(cat.offer_rows if rows is None else rows)
    errs: list[str] = []
    apple_products = {s["product_id"]: s for s in cat.apple["subscriptions"]}
    google_products = {cat.google_product_for(s["plan_id"]): s for s in cat.google["subscriptions"]}
    seen: set[tuple] = set()
    intro_per_product: dict[tuple[str, str], int] = {}
    for r in rows:
        where = f"{r.store}/{r.product_id}/{r.offer_kind}/{r.offer_ref}"
        if r.key() in seen:
            errs.append(f"duplicate live row {where}")
        seen.add(r.key())
        if not BATCH_RE.match(r.batch_id) or not ID_RE.match(r.offer_ref) or not ID_RE.match(r.product_id):
            errs.append(f"bad characters in {where} -> {r.batch_id}")
            continue
        if r.batch_id not in cat.batches:
            errs.append(f"{where}: batch {r.batch_id} not in promo_batches")
            continue
        b = cat.batches[r.batch_id]
        if r.store == "apple":
            sub = apple_products.get(r.product_id)
            if sub is None:
                errs.append(f"{where}: Apple product not in catalog.json")
                continue
            if b.plan_id != sub["plan_id"] or b.price_tier not in sub["price_tiers"]:
                errs.append(f"{where}: batch {r.batch_id} (plan {b.plan_id}, tier {b.price_tier}) "
                            f"does not belong on {r.product_id}")
            if r.offer_kind == "intro":
                if r.offer_ref != "intro":
                    errs.append(f"{where}: an Apple intro row must have offer_ref 'intro'")
                intro_per_product[(r.store, r.product_id)] = intro_per_product.get((r.store, r.product_id), 0) + 1
            elif r.offer_kind == "promotional":
                if r.offer_ref != r.batch_id:
                    errs.append(f"{where}: Apple promotional offer code must equal the batch id ({r.batch_id})")
            else:
                errs.append(f"{where}: Apple offer_kind must be intro|promotional")
        elif r.store == "google":
            if r.product_id not in google_products:
                errs.append(f"{where}: Google product not in catalog.json")
                continue
            if google_products[r.product_id]["plan_id"] != b.plan_id:
                errs.append(f"{where}: batch {r.batch_id} is plan {b.plan_id}")
            if r.offer_kind != "developer_offer":
                errs.append(f"{where}: Google offer_kind must be developer_offer")
            if r.offer_ref != Catalog.google_offer_id(r.batch_id):
                errs.append(f"{where}: Google offer id must be {Catalog.google_offer_id(r.batch_id)}")
        else:
            errs.append(f"{where}: store must be apple|google")
    for (store, product), n in intro_per_product.items():
        if n > 1:
            errs.append(f"{store}/{product}: {n} live intro rows (max 1)")
    return errs


def require_clean_rules(cat: Catalog) -> None:
    errs = rule_errors(cat)
    if errs:
        die("catalog / mapping rule violations:\n  - " + "\n  - ".join(errs))


def check_apply_prices(cat: Catalog, apply: bool, use_snapshot: bool) -> None:
    if apply and not cat.prices_live and not use_snapshot:
        die("--apply uses prices; pass --from-db to read live promo_batches/plans "
            "(or --use-snapshot to accept the catalog.json snapshot knowingly).")


# ─────────────────────────────────────────────────────────────── database (read-only)
def read_db_url() -> str:
    """SUPABASE_DB_URL from the environment, else from the repo's .env. NEVER printed."""
    url = os.environ.get("SUPABASE_DB_URL", "").strip()
    if not url:
        env_path = REPO / ".env"
        if env_path.exists():
            m = re.search(r'^\s*SUPABASE_DB_URL\s*=\s*["\']?([^"\'\r\n]+)["\']?', env_path.read_text(encoding="utf-8"), re.M)
            if m:
                url = m.group(1).strip()
    if not url:
        raise StoreScriptError("SUPABASE_DB_URL is not set (env or repo .env)")
    return url


def db_connect(read_only: bool = True):
    try:
        import psycopg  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise StoreScriptError("psycopg is not installed: pip install 'psycopg[binary]'") from exc
    try:
        conn = psycopg.connect(read_db_url(), connect_timeout=15)
    except Exception as exc:  # the message can echo the host; never the password, but keep it short
        raise StoreScriptError(f"DB connection failed: {type(exc).__name__}") from None
    # The Supabase session pooler ignores startup `options`, so read-only is enforced per transaction
    # (BEGIN READ ONLY) and verified below.
    conn.read_only = read_only
    return conn


def assert_read_only(cur) -> None:
    cur.execute("SHOW transaction_read_only")
    if cur.fetchone()[0] != "on":
        raise StoreScriptError("refusing to continue: the DB transaction is not read-only")


def read_db_state(plan_ids: list[str]) -> dict[str, Any]:
    conn = db_connect(read_only=True)
    try:
        with conn.cursor() as cur:
            assert_read_only(cur)
            cur.execute(
                """SELECT b.batch_id, b.plan_id, b.price_tier, b.batch_order, b.price_sar, b.months,
                          b.seat_limit, b.enabled,
                          (SELECT count(*) FROM public.early_adopter_seats s
                            WHERE s.released_at IS NULL AND s.batch_id = b.batch_id) AS seats_live
                     FROM public.promo_batches b
                    ORDER BY b.plan_id, b.price_tier, b.batch_order""")
            batches = {r[0]: Batch(batch_id=r[0], plan_id=r[1], price_tier=int(r[2]), batch_order=int(r[3]),
                                   price_sar=dec(r[4]), months=int(r[5]), seat_limit=int(r[6]),
                                   enabled=bool(r[7]), seats_live=int(r[8])) for r in cur.fetchall()}
            cur.execute("SELECT plan_id, price_sar FROM public.plans WHERE plan_id = ANY(%s)", (plan_ids,))
            plan_prices = {r[0]: dec(r[1]) for r in cur.fetchall() if r[1] is not None}
            missing = set(plan_ids) - set(plan_prices)
            if missing:
                raise StoreScriptError(f"plans.price_sar is NULL/missing for {sorted(missing)}")
            cur.execute("SELECT to_regclass('public.store_offer_batches') IS NOT NULL")
            offer_rows = None
            if cur.fetchone()[0]:
                cur.execute(
                    """SELECT store, product_id, offer_kind, offer_ref, batch_id
                         FROM public.store_offer_batches
                        WHERE valid_to IS NULL
                        ORDER BY store, product_id, offer_kind, offer_ref""")
                offer_rows = [OfferRow(*r) for r in cur.fetchall()]
        conn.rollback()
    finally:
        conn.close()
    return {"batches": batches, "plan_prices": plan_prices, "offer_rows": offer_rows}


# ─────────────────────────────────────────────────────────────── plan runner
class Runner:
    """Prints every write as an exact request; performs it only when apply=True.

    Reads (listing what exists) are done in both modes when credentials are present; that is what
    makes the scripts idempotent and lets a dry-run show the real diff.
    """

    def __init__(self, apply: bool, online: bool):
        self.apply = apply
        self.online = online
        self.n = 0
        self.counts = {"write": 0, "skip": 0, "drift": 0, "warn": 0}

    def section(self, title: str) -> None:
        print(f"\n== {title}")

    def write(self, label: str, method: str, url: str, body: Any = None,
              fn: Callable[[], Any] | None = None, placeholder: Any = None) -> Any:
        self.n += 1
        self.counts["write"] += 1
        tag = "APPLY" if self.apply else "PLAN "
        print(f"[{self.n:>2}] {tag} {method} {url}")
        print(f"      # {label}")
        if body is not None:
            print("      " + json.dumps(redact(body), ensure_ascii=False, separators=(",", ":")))
        if self.apply:
            if fn is None:
                raise StoreScriptError(f"internal: no executor for '{label}'")
            return fn()
        return placeholder

    def skip(self, label: str, why: str = "exists") -> None:
        self.counts["skip"] += 1
        print(f"  ok    {label}: {why}")

    def drift(self, label: str, detail: str) -> None:
        self.counts["drift"] += 1
        print(f"  DRIFT {label}: {detail}")

    def check(self, label: str, ok: bool, ok_msg: str, drift_msg: str) -> None:
        if ok:
            self.skip(label, ok_msg)
        else:
            self.drift(label, drift_msg)

    def warn(self, msg: str) -> None:
        self.counts["warn"] += 1
        print(f"  WARN  {msg}")

    def note(self, msg: str) -> None:
        print(f"  note  {msg}")

    def summary(self) -> None:
        mode = "APPLIED" if self.apply else "DRY-RUN (nothing written)"
        listing = "listed live state" if self.online else "OFFLINE: no credentials, nothing listed, every create shown"
        c = self.counts
        print(f"\n-- {mode}; {listing}. writes={c['write']} unchanged={c['skip']} drift={c['drift']} warnings={c['warn']}")
        if not self.apply and c["write"]:
            print("-- re-run with --apply to perform the writes above.")


def placeholder(kind: str, name: str) -> str:
    return f"<new {kind} {name}>"


def is_placeholder(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("<")


# ─────────────────────────────────────────────────────────────── HTTP
class HttpError(StoreScriptError):
    def __init__(self, method: str, url: str, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"{method} {url} -> HTTP {status}: {body[:1500]}")


def http_request(client, method: str, url: str, *, headers: dict[str, str], json_body: Any = None,
                 params: dict[str, Any] | None = None, data: dict[str, str] | None = None,
                 retries: int = 3, ok_404: bool = False) -> Any:
    """httpx call with retry on 429/5xx (honours Retry-After). Returns parsed JSON (or None)."""
    attempt = 0
    while True:
        attempt += 1
        resp = client.request(method, url, headers=headers, json=json_body, params=params, data=data)
        if resp.status_code == 404 and ok_404:
            return None
        if resp.status_code in (429, 500, 502, 503, 504) and attempt <= retries:
            wait = resp.headers.get("Retry-After")
            delay = float(wait) if wait and wait.replace(".", "", 1).isdigit() else 2.0 * attempt
            time.sleep(min(delay, 30.0))
            continue
        if resp.status_code >= 400:
            raise HttpError(method, url, resp.status_code, resp.text)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text


def env_or(value: str | None, *names: str) -> str | None:
    if value:
        return value
    for n in names:
        v = os.environ.get(n, "").strip()
        if v:
            return v
    return None


def print_header(script: str, cat: Catalog, apply: bool, online: bool, extra: list[str] | None = None) -> None:
    print(f"{script} — {'APPLY' if apply else 'dry-run'} ({'online' if online else 'offline'})")
    print(f"  prices : {cat.price_source}")
    print(f"  mapping: {cat.mapping_source}")
    for line in extra or []:
        print(f"  {line}")
