# Mobile Phase 4b — build spec (in-app purchases, built before the store accounts exist)

**Status:** BUILT 2026-10-28/30, uncommitted. Code only: nothing applied, deployed, pushed or built natively
without the owner's separate go. Security-review fixes (M1 opaque `purchases_user_id`, M2, M4, M5, L1–L5) folded in.
**Parent plan:** `07_phase4_purchases.md`. Read §1–§4 there first. This file turns it into one exact contract
for every agent.
**Research:** `agents_reports/phase4_iap_research_2026-10-28.md` holds the verified store / RevenueCat
facts: webhook fields, SDK API, JWS formats. Where this spec says "per research", follow that report and cite it in
code comments.
**Contracts (already written; don't rename, only add):** `frontend/lib/contracts/payments.ts`,
`app-config.ts` (`iap_enabled`), `errors.ts` (`SUBSCRIPTION_MANAGED_BY_STORE`, `APP_PURCHASES_DISABLED`).
**App helpers (already written):** `mobile/src/api/payments.ts`, `mobile/src/purchases/open-paywall.ts`,
`mobile/src/purchases/availability.ts`.

## 0. Owner decisions (2026-10-28, "go with your recommendation")
- **O1 ✅ → superseded 2026-12-02** ~~New permanent Apple product `rayhan_pro_monthly_offer` (Pro Tier 1 intro).~~
  Never created on Apple, so dropped. See O7.
- **O7 ✅ (owner, 2026-12-02) — final app catalog:**
  - Apple prices use the **.99** point (Apple has no SAR price ending in .90). `scripts/store/catalog.json`
    `apple.price_points` maps each web price exactly; never `--allow-nearest`.
  - `rayhan_basic_7d` non-renewing **39.99**.
  - `rayhan_pro_monthly` **94.99**, intro PAY_AS_YOU_GO **59.99 × 2 months**.
  - `rayhan_pro_plus_monthly` (new) **149.99**, intro **99.99 × 2**.
  - `rayhan_max_monthly` **219.99**, intro **169.99 × 2**.
  - Group levels: max 1, pro_plus 2, pro 3. Google mirrors this (`pro_plus` subscription, the same three
    offers as developer offers).
  - No Apple promotional offers and no profession (tier-1) offer in the app.
  - **App intro offers are uncapped.** Every new subscriber gets them (Apple/Play decide eligibility). Store
    purchases never claim, release or get blocked by web seats; the batch link is kept for records only.
  - The web keeps its own prices. The store's actual price is what gets recorded (`amount_sar`); a .99
    amount is never rejected or flagged.
- **O3 ✅** Paywall entry points: quota notice, parallel-limit notice, Basic-ended prompt, settings «الاشتراك».
- **O4 ✅ (revised by O7)** Store offer changes are manual: one data change in `store_offer_batches` (§1.3)
  plus the store side, via `scripts/store/rollover_batch.py` (§6). Since O7 they follow a change of the web
  offer the app mirrors, never a seat count.
- **O5 ✅** A web subscriber sees the plan and «اشتراكك مُدار من موقع ريحان» in the app, **with no link**.
- **O6 ✅** Build against the RevenueCat **Test Store** first; real store testing waits for the accounts.

## 1. Database — `shared/db/migrations/194_store_purchases.sql` (`@sql-migration`, written NOT applied)
Idempotent and additive only. RLS on for every new table, with no client policies (service_role only, like
`promo_batches`). Self-tests run inside the migration (like 192). Latest applied migration is 193.

### 1.1 `payment_transactions` (additive)
- `livemode boolean NOT NULL DEFAULT true`: false for Apple/Google **sandbox** and the RevenueCat **Test
  Store**. Finance ignores non-live rows. (Seat logic never sees a store row at all — O7; 194 no longer
  touches `claim_early_adopter_seat`.)
- `store_transaction_id text NULL`, `store_original_transaction_id text NULL`, `store_product_id text NULL`,
  `store_offer_ref text NULL`, `store_period_type text NULL` (RevenueCat `period_type` verbatim:
  NORMAL/INTRO/PROMOTIONAL/TRIAL/PREPAID), `store_currency text NULL`, `store_price_local numeric NULL`
  (`price_in_purchased_currency`).
- `UNIQUE (provider, store_transaction_id) WHERE store_transaction_id IS NOT NULL`: the idempotency key.
- `provider` values are now `moyasar | apple | google | test_store`. The column has no CHECK today. Add
  `CHECK (provider IS NULL OR provider IN ('moyasar','apple','google','test_store'))` only if no live row
  violates it; the migration checks first.
- `amount_sar` for a store row = the local price when the currency is SAR. Otherwise it's RevenueCat's USD
  `price` × 3.75 (the SAR peg), rounded half-up to 2 decimals. Store rows have no VAT split, no receipt_no
  and no consent. Apple/Google are merchant of record.

### 1.2 `user_subscriptions` (additive)
- `source` gains the values `apple | google | test_store`. There's no CHECK today; don't add one.
  `renewal_service` already selects `source = 'payment'` only.
- `store_product_id text NULL`, `store_original_transaction_id text NULL` (the store chain the running plan
  belongs to), `store_billing_issue_at timestamptz NULL`.

### 1.3 `store_offer_batches` (new): which store offer sells which seat batch, with history
`id bigint generated always as identity PK`, `store text CHECK in ('apple','google')`, `product_id text NOT
NULL`, `offer_kind text CHECK in ('intro','promotional','developer_offer')`, `offer_ref text NOT NULL` (the
literal `'intro'` for an Apple intro), `batch_id text NOT NULL → promo_batches`, `valid_from timestamptz NOT
NULL DEFAULT now()`, `valid_to timestamptz NULL`, `CHECK (valid_to IS NULL OR valid_to > valid_from)`.
- Partial unique index on `(store, product_id, offer_kind, offer_ref) WHERE valid_to IS NULL`.
- Partial unique index on `(store, product_id) WHERE offer_kind = 'intro' AND valid_to IS NULL`: one intro
  per product.
- **Seed** (O7, 2026-12-02: one intro per subscription, no promotional rows; Google offer ids = batch ids
  with hyphens). The batch says which web offer the store offer mirrors (price, months); it is a record,
  never a seat:

  | store | product_id | offer_kind | offer_ref | batch |
  |---|---|---|---|---|
  | apple | rayhan_pro_monthly | intro | intro | pro_t2_a |
  | apple | rayhan_pro_plus_monthly | intro | intro | pro_plus_t1_a |
  | apple | rayhan_max_monthly | intro | intro | max_t2_c |
  | google | pro:monthly | developer_offer | pro-t2-a | pro_t2_a |
  | google | pro_plus:monthly | developer_offer | pro-plus-t1-a | pro_plus_t1_a |
  | google | max:monthly | developer_offer | max-t2-c | max_t2_c |

  Google product id format = RevenueCat's `subscriptionId:basePlanId`; confirm per research.
- **Rollover** = `UPDATE … SET valid_to = now()` on the filled batch's rows + `INSERT` the next batch's rows.
  A webhook maps a purchase by `purchased_at` inside `[valid_from, valid_to)`, so a late webhook still finds
  the batch that was on sale.

### 1.4 `revenuecat_events` (new): idempotency + audit, no raw body
`event_id text PK`, `event_type text NOT NULL`, `app_user_id text NULL`, `user_id uuid NULL → users ON DELETE
SET NULL`, `store text NULL`, `environment text NULL`, `product_id text NULL`, `received_at timestamptz NOT
NULL DEFAULT now()`, `processed_at timestamptz NULL`, `outcome text NULL`, `payment_id uuid NULL →
payment_transactions`. Never store the body, receipts, tokens or subscriber attributes.

### 1.5 `store_crossover_refunds` (new): web → app refunds (B5)
`id uuid PK default gen_random_uuid()`, `user_id uuid → users ON DELETE SET NULL`, `store_payment_id uuid NOT
NULL → payment_transactions UNIQUE`, `web_payment_id uuid NULL → payment_transactions`, `amount_sar numeric
NOT NULL CHECK (>= 0)`, `status text NOT NULL CHECK in ('pending','refunded','skipped','failed')`, `reason
text NULL`, `provider_ref text NULL`, `created_at`, `decided_at timestamptz NULL`.

### 1.6 Function `grant_store_plan(p_user_id uuid, p_plan_id text, p_source text, p_payment_id uuid, p_expires_at timestamptz)`
Same RETURNS TABLE as `grant_plan` (`plan_id, name_ar, expires_at`), SECURITY DEFINER, `search_path=public`,
EXECUTE granted to service_role only.
- `p_source` must be `apple | google | test_store`; anything else raises.
- Payment checks as in `grant_plan`: `FOR UPDATE`, user/plan match, status paid; already fulfilled → return the
  current row.
- Upsert `user_subscriptions`: `plan_id`, `source`, `expires_at = p_expires_at` (the STORE's expiry, never
  `now() + duration`). Keep `started_at` when the same plan + same store chain is still running, else
  `now()`. Also set `store_product_id` / `store_original_transaction_id` from the payment row, clear
  `store_billing_issue_at` and `renewal_cancelled_at`, set `redeemed_code = NULL`.
- Mark the payment `fulfilled_at = now()`.
- Basic (non-renewing) keeps using `grant_plan` (7 days from now), with `source` = the store value.

### 1.7 Self-tests (in the migration, rolled back)
Seed rows equal §1.3; one overload of `grant_store_plan`; grants service_role only; RLS on for the 3 new
tables; a fake store payment fulfils once, sets the store expiry and is idempotent; the unique
`(provider, store_transaction_id)` rejects a duplicate.

## 2. Backend — store side (`@fastapi-backend`, agent "store")
New files only, plus mounting the router in `backend/app/main.py`:
`backend/app/services/store_purchase_service.py`, `backend/app/services/revenuecat_client.py`,
`backend/app/api/store_payments.py`, `backend/tests/test_store_purchases.py`, and settings in
`shared/config.py` (add a block; don't touch other hunks, because the file has someone else's uncommitted edits).
It may **import** helpers from `payment_service` / `subscription_service`, but must **not edit** those files;
they belong to the "guards" agent.

### 2.1 Settings (all optional; the feature stays dark without them)
`APP_IAP_ENABLED` (bool, default false), `REVENUECAT_WEBHOOK_AUTH` (secret), `REVENUECAT_SECRET_API_KEY`,
`REVENUECAT_PROJECT_ID` (if v2 API), `IAP_TEST_USER_IDS` (csv of users.user_id allowed to use the Test Store),
`STORE_CROSSOVER_AUTO_REFUND` (bool, default false), `APPLE_IAP_KEY_ID`, `APPLE_IAP_ISSUER_ID`,
`APPLE_IAP_PRIVATE_KEY` (PEM, `\n`-escaped), `APPLE_BUNDLE_ID` (default `com.rayhanai.app`).
Mind the pydantic alias trap: the env var name = the alias.

### 2.2 B2 `POST /api/v1/payments/revenuecat/webhook`
- **Auth:** `Authorization` header vs `REVENUECAT_WEBHOOK_AUTH`, compared with `hmac.compare_digest`. A missing
  secret gets 503 (RevenueCat retries); a wrong one gets 401.
- **Idempotency:** `INSERT revenuecat_events … ON CONFLICT DO NOTHING`. An event already processed returns 200.
  Unexpected errors return 5xx so RevenueCat retries (per research: retry count, timeout).
- **User:** `app_user_id` (else `original_app_user_id`, else the first UUID in `aliases`) must be an existing
  `users.user_id`. Fallback: match `users.auth_id`, with a warning, because the `/login` payload's `user_id` is
  the AUTH id while `/auth/me` returns `users.user_id`, and they differ for all 307 users. An unknown or
  anonymous user → outcome `unknown_user`, 200.
- **Store → provider/source:** APP_STORE → apple, PLAY_STORE → google, TEST_STORE → test_store. Test Store is
  processed only for `IAP_TEST_USER_IDS`; anything else gets outcome `ignored_store`.
  `livemode = environment == PRODUCTION and store != TEST_STORE`.
- **Product → plan:** `rayhan_pro_monthly`, `pro:monthly`, `pro` → pro; `rayhan_pro_plus_monthly`,
  `pro_plus:monthly`, `pro_plus` → pro_plus; `rayhan_max_monthly`, `max:monthly`, `max` → max;
  `rayhan_basic_7d`, `basic_7d` → basic. An unknown product
  → outcome `unknown_product`, 200, plus a warning.
- **Truth:** before any grant, re-read the customer from the RevenueCat REST API (per research: v1 vs v2) and
  take the expiry / refund state from there. If the API is down → 5xx (retry).
- **Events** (exact semantics per research):
  - `INITIAL_PURCHASE`, `RENEWAL`, `NON_RENEWING_PURCHASE`, and a `PRODUCT_CHANGE` that carries a new
    transaction:
    1. Insert the payment row, status paid, idempotent on `(provider, store_transaction_id)`. `initiated_by`
       is `renewal` with `period_start = purchased_at` for RENEWAL, else `user`.
    2. Map the batch when `period_type ∈ {INTRO, PROMOTIONAL}` (or a Google developer offer): first
       `store_offer_batches` live at `purchased_at`, else the offer ref. Stamp `promo_batch_id` +
       `intro_offer_terms = {"offer_sar": <amount_sar>, "offer_months": <batch.months>, "store": true}`.
    3. Grant: `grant_store_plan` for subscriptions, `grant_plan` for basic.
    4. Then the same post-grant steps the web's `_mark_paid_and_grant` does where they apply: prior snapshot
       and usage reset. **Never** receipts, VAT or a Moyasar call.
    5. ~~Seat: `claim_early_adopter_seat`~~ **O7 (2026-12-02): store purchases never claim a web seat.**
       The batch stamp stays (records/analytics). Seat release on cancel/refund finds no store seat, so it
       is a no-op for store rows. Migration 194 therefore no longer replaces `claim_early_adopter_seat`
       (its old revision A3 "livemode wall" was removed with §6b, check 7.10 and self-test [M]); the
       function stays exactly as 226 left it, and only Moyasar rows ever reach it (`_mark_paid_and_grant`).
    6. ~~Ineligible offer guard~~ dropped with the seat claim: the store decides intro eligibility; an app
       intro does not use up a web tier and vice versa.
    7. **B5 crossover:** on INITIAL_PURCHASE, livemode, when the replaced subscription was a running
       `source='payment'` plan, compute the unused web value. Use the same ratio × cash basis as
       `_upgrade_credit` / `_funding_payment_cash` (import them, don't copy). Insert `store_crossover_refunds`
       as `pending`. Only with `STORE_CROSSOVER_AUTO_REFUND=true`: call Moyasar `refund_at_provider` →
       `refunded` / `failed`. Always log `store.crossover_refund`. The web plan's renewal can't fire, because
       the row's source is now the store.
  - `CANCELLATION`:
    - a refund (cancel_reason per research, e.g. CUSTOMER_SUPPORT) → payment `refunded` +
      `refunded_amount_sar`, end the plan if it was this payment's term, release the seat as `refund` (the
      tier stays unused, plan v2 §1.4-7);
    - otherwise (auto-renew turned off) → `renewal_cancelled_at = event time` and release the seat as
      `cancelled` (web parity, §1.4-6).
  - `UNCANCELLATION` → clear `renewal_cancelled_at`, then `restore_early_adopter_seat` (web reactivate parity).
  - `EXPIRATION` → `expires_at = least(expires_at, expiration_at)` when the store chain matches.
  - `BILLING_ISSUE` → `store_billing_issue_at = now()`. A later RENEWAL clears it.
  - `TRANSFER`, `SUBSCRIPTION_PAUSED`, `REFUND_REVERSED`, `TEMPORARY_ENTITLEMENT_GRANT`, `TEST` and the rest →
    log an outcome, no state change (TRANSFER warns: the RevenueCat restore behaviour must be "keep with
    original App User ID", §6).
- Never log tokens, receipts, raw bodies or emails. `logfire.info("store.event", …)` with ids only.

### 2.3 B3 `GET /api/v1/payments/app-offers?store=apple|google&intro_eligible=<csv>` → `AppOffersResponse`
1. `APP_IAP_ENABLED` false → `{enabled:false, managed_by, current_plan, pro:null, max:null, basic:null,
   prompt:null, ends_web_plan:false}`.
2. `managed_by` comes from the running row: source `payment` → moyasar; apple/google → that store; else null.
   Billed by the **other** store → every offer null.
3. Plans: `pro`, `pro_plus`, `max`. Per plan, apply the same purchasability rules as web checkout: no
   downgrade, nothing to buy when already on it with this store. **O7 (2026-12-02): no `promo_quote`, no
   seats, no profession tier** — the offer is the live store mapping:
   - **Apple:** a live intro mapping on `rayhan_{plan}_monthly` and the product is in `intro_eligible` →
     `intro`; else `regular`. Never `promotional`.
   - **Google:** a live developer_offer mapping on `{plan}:monthly` → `developer_offer` + `offer_ref` (Play
     itself refuses it to a user who already had it); else `regular`.
   - `offer_months` = the mapped batch's months; `limited_seats` is always false. `intro_eligibility_jws`
     stays null (§2.4).
4. `basic`: `rayhan_basic_7d` / `basic_7d`, `regular`, under the same purchasability rule the web uses for
   basic.
5. `prompt = "basic_ended"` when the web's Basic-ended rule fires (`_basic_ended`) and the app has a
   discounted offer (intro / developer_offer) for this user.
6. `ends_web_plan = managed_by == "moyasar"`.
7. **Never** a count, a batch id, a tier number or a price. `offer_ref` is an opaque store id.
8. Rate-limit like the other authed payment GETs.

### 2.4 Research-driven rules (2026-10-28, `agents_reports/phase4_iap_research_2026-10-28.md`)
- **No Apple JWS signer in v1.** react-native-purchases 10.16.0 can't pass the intro-eligibility JWS: only
  native purchases-ios has `PurchaseParams.with(introductoryOfferEligibilityJWS:)`. `intro_eligibility_jws`
  is always `null`. Since O7 (2026-12-02) this is no longer a leak: the app intro is meant for every new
  subscriber, and Apple alone decides eligibility (once per Apple ID per subscription group).
- **Promotional offers are signed by RevenueCat** (`getPromotionalOffer`). The backend controls eligibility
  only by choosing whether `app-offers` returns `promotional`. Nothing is signed by us.
- **Google:** every discount offer is tagged `rc-ignore-offer`, and the app always buys an explicit
  `SubscriptionOption` (`id` = `basePlanId:offerId`, e.g. `monthly:pro-t1-a`; base plan = `monthly`). Webhook
  `product_id` for Play = `pro:monthly`.
- **Webhook delivery:** at-least-once, up to 5 retries over about 80 min, 60 s timeout, order not
  guaranteed. Dedupe on `event.id`, and always re-read state from REST **v1** `GET /v1/subscribers/{app_user_id}`
  (secret `sk_…`): it is keyed by product, Play entries are keyed without the base plan, and
  `period_type` / `store` are lowercase there.
- **Refund** = `CANCELLATION` with `cancel_reason = CUSTOMER_SUPPORT` and a negative `price`. It only fires
  for the latest period.
- **Basic** (`NON_RENEWING_PURCHASE`): `expiration_at_ms` may be null, so the expiry is computed by
  `grant_plan` (7 days). Google: consumable, so it can be rebought.
- **Optional HMAC:** if `REVENUECAT_WEBHOOK_HMAC_SECRET` is set, also verify `X-RevenueCat-Webhook-Signature:
  t=…,v1=…` (constant-time, a 5-minute tolerance on `t`).
- **Webhooks need RevenueCat's paid Pro plan.** So there is also a pull path, §2.5.

### 2.5 `POST /api/v1/payments/app-sync` (authed, rate-limited): pull reconcile
The app calls it after every purchase, restore and app launch while a store plan is running. The backend
reads REST v1 for **this** user and runs the **same** reconcile code as the webhook, so the two paths can't
drift:
- plan / expiry / renewal cancelled / billing issue / refund from the subscriber state;
- a payment row for the latest store transaction if it's missing (idempotent on `(provider,
  store_transaction_id)`). If REST gives no price, use the store's local price when present, else the plan's
  list price, with `intro_offer_terms` / `raw_payload` noting `{"amount_source": "rest_estimate"}`. A later
  webhook for the same transaction corrects the amount.
- Returns `SubscriptionState` (the same payload as `GET /payments/subscription`).
- `APP_IAP_ENABLED` false → 403 `APP_PURCHASES_DISABLED`. No REST key configured → 503.

## 3. Backend — web-side guards (`@fastapi-backend`, agent "guards")
Owns `payment_service.py`, `subscription_service.py`, `renewal_service.py`, `app_config.py`,
`backend/app/errors.py`, `api/payments.py` (existing routes only) and their tests.
- **B4 renewal skip:**
  - keep `.eq("source","payment")`;
  - add a second wall in `_renew_one`: re-read the row and refuse unless the source is `payment` and the
    funding payment's provider is `moyasar`;
  - every renewal-row lookup filters `provider = 'moyasar'`;
  - a test proves an apple/google/test_store row is never charged.
- **B6 backend:**
  - `create_checkout` refuses 409 `SUBSCRIPTION_MANAGED_BY_STORE` while a running row has source apple /
    google / test_store; cancel / reactivate refuse with the same code. The Arabic messages say «اشتراكك
    يُدار من App Store / Google Play».
  - `GET /payments/subscription` adds `managed_by` + `store_billing_issue` (additive; `cancellable` stays
    false for store rows).
  - `resolve_paid_activated_at` treats apple/google as paid. test_store does not count as paid.
  - `/payments/history` and `/{payment_id}/refund` exclude or refuse non-`moyasar` rows: the store owns those
    receipts and refunds.
  - Receipt emails and receipt numbers are never issued for non-`moyasar` rows. Audit every
    `payment_transactions` reader in `backend/`, `scripts/` and SQL for revenue sums and filter `livemode`
    plus provider. List what you changed.
- `/app/config` adds `iap_enabled` = `APP_IAP_ENABLED` (additive). Read the setting via `get_settings()`; the
  "store" agent adds the field to `shared/config.py`, so read it with `getattr(settings, "APP_IAP_ENABLED",
  False)` to stay independent.
- Add both new codes to `backend/app/errors.py` with Arabic messages; `APP_PURCHASES_DISABLED` = «الاشتراك من
  التطبيق غير متاح حالياً».

## 4. App (`@expo-mobile`, two agents with disjoint files)
Every buy entry point shows only when `appConfig.iap_enabled === true && usePurchasesAvailable()`. That way
this code can ship over the air before the stores exist and stay dark.

### 4.1 Agent "purchases" (P2, P3, P5, P7, P9 copy)
Owns:
- `mobile/src/purchases/*` except `open-paywall.ts` / `availability.ts` (calls `setAvailable`) and
  `web-checkout-links.ts`;
- `mobile/app/(app)/paywall.tsx`, `mobile/src/components/paywall/*`;
- `package.json` / `app.json` / `eas.json` env names;
- the logIn/logOut hook in `mobile/src/auth/session-store.ts`.

The work:
- **P2:** install `react-native-purchases` (10.16.x) with `npx expo install`. There's no RevenueCat config
  plugin, and `react-native-purchases-ui` isn't needed (custom paywall).
  - Android: RevenueCat requires the main Activity `launchMode` `standard` or `singleTop`; Expo's default
    `singleTask` can cancel purchases. Add a small local config plugin that sets `singleTop`, and list "push tap
    opens the conversation + deep links still work" as a QA item.
  - The Test Store key crashes release builds on purpose, so it's development profile only.
  - Call `POST /payments/app-sync` (§2.5) after every purchase / restore, and on launch while a store plan
    runs.
  - Keys: `EXPO_PUBLIC_REVENUECAT_IOS_KEY`, `EXPO_PUBLIC_REVENUECAT_ANDROID_KEY`, and
    `EXPO_PUBLIC_REVENUECAT_TEST_KEY` (development profile only, never preview/production).
  - Lazy, guarded load: a missing native module or a missing key → `available = false`, never a crash.
  - `logIn(<users.user_id>)` at session start, `logOut` at sign-out. 🚨 Take the id from **`GET /auth/me`**
    (`users.user_id`), NOT from the `/login` / signup payload: there `user_id` is the Supabase AUTH id, and the
    two never match. Never the email.
- **P3 paywall:**
  - the web plan cards' layout and copy (read `frontend/app/pricing`, `frontend/lib/pricing.ts`,
    `frontend/app/pay/[plan]/page.tsx`);
  - the offer price from the store product / discount / pricing phase, with the regular price
    struck-through. Apple wants the **billed amount as the most prominent price** and the full renewal price
    shown clearly;
  - «لأول شهرين» / «للشهر الأول» from `offer_months`, «المقاعد محدودة» when `limited_seats`;
  - the Apple 3.1.2 block: name, length, price per period, offer terms, the auto-renew line;
  - `/terms`, `/privacy`, `/promo-terms` (allowed: they're terms, not checkout), «استعادة المشتريات»,
    «إدارة الاشتراك»;
  - states: loading, disabled («الاشتراك من التطبيق غير متاح حالياً»), billed by the other store, web
    subscriber («اشتراكك مُدار من موقع ريحان», no link, O5), and `ends_web_plan` (a confirm line saying the
    web renewal stops and the unused amount goes back to the card).
- **P5:** purchase by `purchase` kind:
  - `intro` / `regular` (iOS): `purchaseStoreProduct`. There's no JWS in v1.
  - `promotional` (iOS): find the product's `discounts` entry whose `identifier === offer_ref`, then
    `getPromotionalOffer(product, discount)` → `purchaseDiscountedProduct(product, discount, offer)`.
    A missing discount or offer gives an Arabic error. Never fall back to a different price silently.
  - `developer_offer` / `regular` (Android): `purchaseSubscriptionOption(option)` with the option whose `id` is
    `monthly:<offer_ref>` (or `monthly` for regular). Never `purchaseStoreProduct` (it would auto-pick an
    offer).
  - Android Pro → Max: pass `googleProductChangeInfo {oldProductIdentifier: "pro", replacementMode:
    CHARGE_PRORATED_PRICE}`. The SDK strips `:monthly` itself and warns when it is included. iOS Pro → Max is an ordinary purchase in the same group.
  - A user cancel is silent; errors are Arabic.
  - After success, poll `GET /payments/subscription` until the plan shows (≤ 20 s), then «تم تفعيل اشتراكك»,
    else «سيظهر اشتراكك خلال دقائق».
- **P7:** Basic, a non-renewing one-time purchase. The expiry comes from the backend.
- Tests: pure offer → view-model mapping and purchase-kind dispatch (node:test via `npm test`).

### 4.2 Agent "entry" (P4, P6, settings)
Owns:
- `mobile/src/purchases/web-checkout-links.ts`;
- `mobile/src/components/markdown/links.ts`, `mobile/src/announcements/logic.ts` + their tests;
- the notice components (NoticeBanner / quota / parallel-limit);
- `mobile/app/(app)/settings.tsx` (the row only), `mobile/app/(app)/subscription.tsx`,
  `mobile/src/components/subscription/*`;
- the Basic-ended prompt hook.

The work:
- **P6:** `isWebCheckoutUrl(url)` matches the web origin or `rayhanai.com` / `www.rayhanai.com`, path `/pricing`
  or `/pay` and `/pay/*`. Answer links and announcement links that match open `openPaywall("pricing_link")`
  when entry points are visible, else **do nothing** (never the browser). `/promo-terms` stays allowed.
- **P4:**
  - the quota notice gets «ترقية الباقة» → `openPaywall("quota")`;
  - the parallel-limit notice → `openPaywall("parallel_limit")`;
  - a `prompt === "basic_ended"` from `getAppOffers` → open once per Basic term (a local flag keyed by user +
    term end).
- **Settings «الاشتراك»** row → a subscription screen showing:
  - the plan name and the renewal / end date (Latin digits), and whether renewal was cancelled;
  - `managed_by` apple → «اشتراكك يُدار من App Store» + «إدارة الاشتراك» (system subscriptions screen; use
    `Linking` to `https://apps.apple.com/account/subscriptions`);
  - google → «… Google Play» + `https://play.google.com/store/account/subscriptions?package=com.rayhanai.app`;
  - moyasar → «اشتراكك مُدار من موقع ريحان», no link;
  - none → «ترقية الباقة» (entry-gated);
  - `store_billing_issue` → «تعذّر تجديد اشتراكك — حدّث طريقة الدفع من إعدادات المتجر».

## 5. Web (`@nextjs-frontend`) — B6 UI
- `/pay/[plan]`: when `managed_by` is apple/google, or the API answers `SUBSCRIPTION_MANAGED_BY_STORE`, replace
  checkout with «اشتراكك يُدار من App Store / Google Play — للتغيير استخدم إعدادات الاشتراكات في جهازك».
- `AccountSettingsDialog` subscription section, for a store-managed plan:
  - show the label;
  - hide cancel / reactivate;
  - add the line «لإلغاء الاشتراك أو تعديله استخدم إعدادات الاشتراكات في App Store / Google Play»;
  - show the billing-issue line.
- Add `managed_by` / `store_billing_issue` to the web subscription type (import the type from
  `@/lib/contracts` if convenient). Don't edit `frontend/lib/contracts/*`.

## 6. Ops (agent "ops"): so the post-D-U-N-S work is running scripts
`scripts/store/`, every script dry-run by default with `--apply` to write:
- `asc_setup.py` (App Store Connect API, `.p8` key path from env):
  - subscription group «ريحان»;
  - the 3 subscriptions + the non-renewing `rayhan_basic_7d`;
  - SAR prices, with the nearest point reported for any price Apple lacks;
  - intro offers (pay as you go, months per batch);
  - promotional offers with ids = batch ids;
  - Arabic localizations;
  - idempotent (lists first).
- `play_setup.py` (Android Publisher API, service-account JSON): `pro` / `max` with base plan `monthly`, SAR
  prices, developer-determined offers per batch (ids hyphenated, tags per research such as `rc-ignore-offer`),
  and the one-time `basic_7d`.
- `revenuecat_setup.py` (RevenueCat API v2 where supported): entitlements `pro` / `max` / `basic`, product
  attachment, the webhook URL + auth. Whatever the API can't do goes into the runbook as clicks.
- `rollover_batch.py <filled_batch> <next_batch>`: does the store-side change (Apple: replace the intro / add
  the promotional offer; Google: deactivate / activate offers) **and** the `store_offer_batches` SQL, all
  dry-run first.
- Runbook `.claude/plans/mobile/09_phase4_go_live_runbook.md`: the owner's exact steps after D-U-N-S, in order,
  each with the command or the console click path. Include the RevenueCat setting "restore behaviour = keep
  with original App User ID".

## 7. Verification (main session, after the agents)
- Migration 194 dry-run on prod inside a transaction + ROLLBACK (self-tests green), **not applied**.
- Backend: the new suite + the touched suites run sync (CI has no pytest-asyncio).
- `cd frontend && npx tsc --noEmit && npm run lint`; `cd mobile && npx tsc --noEmit && npm test`.
- `@integration-lead` §6 (contracts + backward compatibility) and `@security-reviewer` §8 (webhook auth, no
  receipts in logs, no link-out).

## 8. What's left for after the accounts (target: nothing but these)
1. Owner: the Apple / Play / RevenueCat accounts + keys (runbook). RevenueCat **Pro plan** for webhooks
   (free under $2.5k monthly tracked revenue, then 1%). Until then `app-sync` (§2.5) keeps the app correct.
2. Run `asc_setup.py` / `play_setup.py` / `revenuecat_setup.py --apply`.
3. Set the Railway env vars (`--skip-deploys`), apply 194, deploy, set the EAS env keys, build.
4. Sandbox QA (plan 07 §7), then flip `APP_IAP_ENABLED`.
