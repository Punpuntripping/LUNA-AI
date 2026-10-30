# scripts/store — App Store, Google Play and RevenueCat setup (mobile Phase 4b)

Every script prints the exact API calls and changes nothing unless you pass `--apply` (for the rollover
DB change, `--apply-db`). Without credentials it prints the whole plan offline. With credentials, a dry-run
first lists what already exists and shows only the difference. Re-running is safe: existing objects are
skipped, and differences are printed as `DRIFT`, never overwritten.

Install once: `pip install httpx "PyJWT[crypto]" "psycopg[binary]"` (Python 3.11+; `google-auth` is not needed).
Owner steps, accounts and keys: `.claude/plans/mobile/09_phase4_go_live_runbook.md`.

## Order (run from the repo root)
| # | Command | When |
|---|---|---|
| 0 | `python scripts/store/check_catalog.py --from-db` | catalog.json = spec 08 §1.3 = migration 194 (= live DB) |
| 1 | `python scripts/store/asc_setup.py --check-prices` | first: exit 2 means a SAR price has no Apple point, so the owner decides |
| 2 | `python scripts/store/asc_setup.py --from-db`, then add `--apply` | Apple group, 3 subscriptions, prices, offers, Basic |
| 3 | `python scripts/store/play_setup.py --from-db --apply --no-activate`, then `--apply` | Play validates prices in DRAFT, then activates |
| 4 | `python scripts/store/revenuecat_setup.py`, then add `--apply` | after RevenueCat has the store credentials |
| 5 | `python scripts/store/rollover_batch.py <filled> <next or none> --from-db`, then `--apply`, then `--apply-db` | each time a seat batch fills |

`--from-db` reads `promo_batches`, `plans.price_sar` and the live `store_offer_batches` rows through
`SUPABASE_DB_URL`, in a read-only transaction (the URL is never printed). `--apply` refuses the price snapshot
in catalog.json unless you also pass `--use-snapshot`.

## Credentials (environment variables or the matching flags)
| Variable | Used by |
|---|---|
| `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_PRIVATE_KEY_PATH` (.p8 path) | asc_setup, rollover_batch |
| `PLAY_SERVICE_ACCOUNT_JSON` (path) | play_setup, rollover_batch |
| `REVENUECAT_PROJECT_ID`, `REVENUECAT_V2_SECRET_KEY` | revenuecat_setup |
| `REVENUECAT_WEBHOOK_AUTH` (the same value as on Railway) | revenuecat_setup (webhook) |
| `SUPABASE_DB_URL` (or the repo `.env`) | `--from-db`, `--apply-db` |

## Files
- `catalog.json`: product ids, store copy (Arabic + English), the §1.3 offer mapping, and a dated price snapshot.
- `store_common.py`: catalog loading, rules, plan runner, HTTP with retry, redaction.
- `test_store_scripts.py`: offline tests. Run `python -m unittest discover -s scripts/store -p "test_*.py"`.
