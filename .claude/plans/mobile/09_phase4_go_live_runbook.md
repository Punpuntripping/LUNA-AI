# Mobile Phase 4b — go-live runbook (after D-U-N-S)

**Status:** WRITTEN 2026-10-28. Nothing here has been run yet. The scripts in `scripts/store/` are tested
offline only (no store account existed).
**Goal:** after D-U-N-S, the owner's work is "create the accounts and keys, then run the scripts".
**Read with:** `08_phase4b_build_spec.md` (the contract), `07_phase4_purchases.md` (§2 catalog, §7 QA),
`00_stage0_setup.md` §2 (account steps already documented), `scripts/store/README.md`.
**Facts used here:** `agents_reports/phase4_iap_research_2026-10-28.md`, Apple's App Store Connect OpenAPI spec
4.5.1, the Android Publisher v3 discovery document, and RevenueCat's API v2 pages, all read 2026-10-28.
🔎 marks a step that hasn't been verified on a live account yet.

Keep every key file in `%USERPROFILE%\.secrets\rayhan\`, the folder already used for the FCM key. Never put
key files in the repo or in OneDrive.

---

## A. Apple

1. Enrol the company: developer.apple.com/programs/enroll → Organization → D-U-N-S → pay $99. (The D-U-N-S
   lookup notes are in `00` §2. Don't re-request the number.)
2. Wait for the "Welcome to the Apple Developer Program" email.
3. App Store Connect → **Business** (older name: Agreements, Tax, and Banking) → **Paid Apps** → View and Agree.
4. Business → **Bank Accounts** → Add: the company IBAN + SWIFT.
5. Business → **Tax Forms** → W-8BEN-E (questionnaire; ZATCA number as the foreign TIN, see `00` §2).
6. Wait until the Paid Apps agreement shows **Active**. Prices, offers and sandbox purchases need it.
7. developer.apple.com/app-store/small-business-program → **Enroll** (Account Holder) for the 15% rate.
8. developer.apple.com/account → Certificates, IDs & Profiles → Identifiers → (+) → App IDs → App → Explicit
   `com.rayhanai.app`, description "Rayhan". In-App Purchase is on by default. (The first `eas build -p ios`
   can also register it.)
9. App Store Connect → Apps → (+) → **New App** → iOS:
   - name «ريحان - المساعد القانوني الذكي»;
   - primary language Arabic;
   - bundle ID `com.rayhanai.app`;
   - SKU `rayhan-ios`;
   - user access Full.
10. App Store Connect → Users and Access → **Integrations** → App Store Connect API. The first time, click
    **Request Access** (Account Holder).
11. Team Keys → (+) → name `rayhan-setup`, access **App Manager** → Generate → **Download** `AuthKey_<KEYID>.p8`
    (it downloads once) into the secrets folder. Copy the **Key ID** and the **Issuer ID** shown at the top of
    the page.
12. Integrations → **In-App Purchase** → (+) Generate → name `rayhan-iap` → **Download**
    `SubscriptionKey_<KEYID>.p8` into the secrets folder. Copy its Key ID. RevenueCat uses it to sign
    promotional offers.
13. Users and Access → **Sandbox** → Test Accounts → (+) → two testers, country/region Saudi Arabia.

## B. Google

1. Convert the Play Console account to an Organization: follow the procedure in `00_stage0_setup.md` §2
   (Google). It's irreversible; wait 72 h before submitting apps.
2. Play Console → Setup → **Payments profile** → check that the new **Organization** payments profile is
   linked and verified.
3. Play Console → Home → **Create app**:
   - app name «ريحان - المساعد القانوني الذكي»;
   - default language **Arabic – ar**;
   - App, **Free** (an app with in-app purchases is listed as free);
   - accept the declarations.
4. console.cloud.google.com → project `rayhan-a92c5` → APIs & Services → Library → enable **Google Play
   Android Developer API** and **Google Play Developer Reporting API**.
5. IAM & Admin → Service Accounts → **Create** `rayhan-play` → roles **Pub/Sub Editor** + **Monitoring Viewer**
   (RevenueCat's notifications need them) → Done.
6. `rayhan-play` → Keys → Add key → Create new key → **JSON** → save as `play-service-account.json` in the
   secrets folder. If it's refused, the org policy `iam.managed.disableServiceAccountKeyCreation` is back on;
   use the same fix as `00` §2 (FCM key).
7. Play Console → **Users and permissions** → Invite new users → the email = `client_email` from the JSON →
   **Account permissions**:
   - View app information and download bulk reports (read-only);
   - View financial data, orders, and cancellation survey responses;
   - Manage orders and subscriptions;
   - Manage store presence;
   - Release apps to testing tracks (only if `eas submit` should use this key too).

   Then Invite user.
8. Play Console → Settings → **License testing** → add the testers' Gmail addresses → License response
   `RESPOND_NORMALLY` → Save.
9. 🔎 Upload one Android build that contains the 4b code (react-native-purchases adds the BILLING permission).
   Play refuses to create products before such a bundle exists. The first upload has to be manual:
   - `cd mobile; npx eas-cli@latest build -p android --profile production`;
   - download the `.aab`;
   - Play Console → Test and release → Testing → **Internal testing** → Create new release → upload → Save →
     Review → Start rollout;
   - add the license testers to the internal-testing tester list.

## C. RevenueCat (the project exists since 2026-10-12)

1. Dashboard → account → **Billing** → upgrade to the **Pro** plan. Webhooks need it (research D: "Webhooks are
   available on our Pro plan"). It's free under $2,500 of monthly tracked revenue, then 1%.
2. Project → **Apps & providers** → + New → **App Store** → name `Rayhan iOS`, bundle ID `com.rayhanai.app` → Save.
3. That app → **In-app purchase key configuration** → upload `SubscriptionKey_<KEYID>.p8`, its Key ID and the
   Issuer ID → Save changes. (Step E6 can do this instead with `--apple-iap-key`.)
4. Optional, same app → App Store Connect API → upload `AuthKey_<KEYID>.p8` + key ID + issuer ID. RevenueCat
   then imports product names and prices.
5. Apps & providers → + New → **Play Store** → package `com.rayhanai.app` → **Service Account Credentials JSON**
   → upload `play-service-account.json` → Save. It can take **up to 36 h** to become valid.
6. Recommended 🔎: Play Store app → Google developer notifications → **Connect to Google** → copy the topic →
   Play Console → Monetize with Play → **Monetization setup** → Real-time developer notifications → paste the
   topic → Save → Send test notification.
7. Recommended 🔎: App Store app → copy the **Apple Server to Server notification URL** → App Store Connect →
   your app → **App Information** → App Store Server Notifications → paste it as the Production and the Sandbox
   URL, Version 2.
8. Apps & providers → **Test configuration** → create the **Test Store** → copy its `test_…` API key.
9. Product catalog → Products → + New → **Test Store**, four products. The price is fixed at creation and the
   API can't set it, so create them here:

   | Identifier (exactly) | Type | Duration | Price |
   |---|---|---|---|
   | `rayhan_pro_monthly` | subscription | 1 month | 94.90 SAR |
   | `rayhan_pro_monthly_offer` | subscription | 1 month | 94.90 SAR |
   | `rayhan_max_monthly` | subscription | 1 month | 289.90 SAR |
   | `rayhan_basic_7d` | non-renewing | — | 39.90 SAR |
   | `pro:monthly` | subscription | 1 month | 94.90 SAR |
   | `max:monthly` | subscription | 1 month | 289.90 SAR |
   | `basic_7d` | non-renewing | — | 39.90 SAR |

   - If SAR isn't offered, use USD at price ÷ 3.75 (the backend converts USD × 3.75).
   - The last three are for Android dev builds: they ask for the Google ids. If the form refuses `:` in an id,
     skip them and tell Claude, because Android Test Store QA then needs an app-side switch (integration check
     S2).
   - Known Test Store limit: a Test Store plan reads as `managed_by: null`, not store-managed, so restore and the
     subscription screen behave as for an unmanaged plan. Real Apple/Google sandbox (G) covers those flows.
10. Project settings → **General** → **Restore behavior** → «**Keep with original App User ID**» → Save. Leave
    "Use a different restore behavior for sandbox" off. (The backend warns on TRANSFER, spec 08 §2.2.)
11. Project settings → General → copy the **Project ID** (`proj…`).
12. Project settings → **API keys** → + New secret API key → name `rayhan-setup`, Version **V2**, permission
    **Project configuration: Read & write** → Generate → copy. Only the scripts use it, and you can revoke it
    after step E7.
13. API keys → + New secret API key → name `rayhan-backend` → Generate → copy. 🔎 The backend reads REST **v1**
    `GET /v1/subscribers` (spec 08 §2.4), so pick Version **V1** if the form offers it. If only V2 exists, tell
    Claude before step D3, because the backend client must then use v2.
14. Make the webhook secret in PowerShell:
    `python -c "import secrets; print('Bearer ' + secrets.token_urlsafe(32))"`. Save the output in the secrets
    folder. It's the exact `Authorization` header value: the same string goes to RevenueCat (E6) and Railway (D3).

## D. Database + backend

1. Ask Claude to apply **migration 194**: a dry-run first (`COMMIT` → `ROLLBACK`, self-tests green), then the
   apply, through `SUPABASE_DB_URL`. **Apply 194 BEFORE deploying the backend**; the new backend code reads its
   columns.
2. `python scripts/store/check_catalog.py --from-db` → it must end with `catalog check: OK` and must NOT say
   "store_offer_batches does not exist".
3. Railway variables on `luna-backend`, with no deploy, one per line (PowerShell):
   ```
   railway variables --service luna-backend --skip-deploys --set "APP_IAP_ENABLED=false"
   railway variables --service luna-backend --skip-deploys --set "REVENUECAT_WEBHOOK_AUTH=<value from C14>"
   railway variables --service luna-backend --skip-deploys --set "REVENUECAT_SECRET_API_KEY=<key from C13>"
   railway variables --service luna-backend --skip-deploys --set "REVENUECAT_PROJECT_ID=<id from C11>"
   railway variables --service luna-backend --skip-deploys --set "IAP_TEST_USER_IDS=<user_id>,<user_id>"
   railway variables --service luna-backend --skip-deploys --set "STORE_CROSSOVER_AUTO_REFUND=false"
   ```
   - Optional, after E6: `--set "REVENUECAT_WEBHOOK_HMAC_SECRET=<RevenueCat → Integrations → Webhooks →
     rayhan-backend → signing secret>"`.
   - `IAP_TEST_USER_IDS` takes `users.user_id` values (NOT the auth id). Find them with
     `select user_id, email from public.users where email in ('enterprise@rayhanai.com', '<tester email>');`.
   - Not needed in v1: `APPLE_IAP_KEY_ID` / `APPLE_IAP_ISSUER_ID` / `APPLE_IAP_PRIVATE_KEY`. They're for the
     intro-eligibility JWS signer, which v1 doesn't have (spec 08 §2.4).
4. Deploy the backend through the normal ship flow (after D1).
5. Check: `GET https://api.rayhanai.com/api/v1/app/config` still answers, with `iap_enabled: false`.
6. **Cloudflare:** the webhook URL is `https://api.rayhanai.com/api/v1/payments/revenuecat/webhook` (through the
   edge, so the planned origin lock never blocks it). Add that path to the Cloudflare skip rule that already lets
   the shared-secret service callers through (bot defence + Browser Integrity Check;
   [[project_cloudflare_navigation_hardening]] rule 1). After E6, RevenueCat → Integrations → Webhooks → **Send
   test event** must show **200**. A **403 is Cloudflare, not the secret** (a wrong secret gives 401, an unset
   one 503).

## E. Store catalog (repo root, PowerShell)

1. Set the variables for this shell:
   ```
   $env:ASC_KEY_ID="<key id from A11>"; $env:ASC_ISSUER_ID="<issuer id from A11>"
   $env:ASC_PRIVATE_KEY_PATH="$env:USERPROFILE\.secrets\rayhan\AuthKey_<KEYID>.p8"
   $env:PLAY_SERVICE_ACCOUNT_JSON="$env:USERPROFILE\.secrets\rayhan\play-service-account.json"
   $env:REVENUECAT_PROJECT_ID="<proj…>"; $env:REVENUECAT_V2_SECRET_KEY="<rayhan-setup key>"
   $env:REVENUECAT_WEBHOOK_AUTH="<value from C14>"
   pip install httpx "PyJWT[crypto]" "psycopg[binary]"
   ```
2. `python scripts/store/asc_setup.py --check-prices`. Exit code 2 means a SAR price has no exact Apple price
   point. **Stop here** and decide on each one: take the nearest point and move the web price to match (a
   `promo_batches` / `plans` UPDATE plus `frontend/lib/pricing.ts`), or run E3 with `--allow-nearest`.
3. `python scripts/store/asc_setup.py --from-db` → read the plan → `python scripts/store/asc_setup.py --from-db --apply`.
4. App Store Connect → your app → Subscriptions → «ريحان» → each of the 3 subscriptions → Review Information →
   upload a paywall screenshot → Save. Do the same for `rayhan_basic_7d` under In-App Purchases. (The scripts
   don't upload screenshots.)
5. `python scripts/store/play_setup.py --from-db --apply --no-activate` → Play Console → Monetize with Play →
   Subscriptions / One-time products → check the SAR prices are exactly the targets →
   `python scripts/store/play_setup.py --from-db --apply` (activates them).
6. `python scripts/store/revenuecat_setup.py` → read the plan → `python scripts/store/revenuecat_setup.py --apply`.
   - This creates the entitlements, products, attachments, the `default` offering and the webhook.
   - To upload the keys instead of C3/C5, add `--apple-iap-key <p8> --apple-iap-key-id <id> --apple-issuer-id
     <issuer> --play-service-account <json>`.
   - Copy the public keys it prints at the end.
7. Run steps E3, E5 and E6 again without `--apply`. Each one must end with `writes=0 … drift=0`.
8. RevenueCat → Integrations → Webhooks → `rayhan-backend` → **Send test event** → expect a 200 (outcome
   logged for TEST).

## F. App build (EAS, from `mobile/`)

1. Set the public SDK keys:
   ```
   npx eas-cli@latest env:set --name EXPO_PUBLIC_REVENUECAT_IOS_KEY --value appl_... --environment preview --environment production --visibility plaintext --non-interactive
   npx eas-cli@latest env:set --name EXPO_PUBLIC_REVENUECAT_ANDROID_KEY --value goog_... --environment preview --environment production --visibility plaintext --non-interactive
   npx eas-cli@latest env:set --name EXPO_PUBLIC_REVENUECAT_TEST_KEY --value test_... --environment development --visibility plaintext --non-interactive
   ```
   The `test_` key goes in **development only**: release builds crash on purpose with it. `eas.json` can't
   blank it (EAS rejects an empty `env` value — fixed 2026-11-17); the app's `__DEV__` gate in
   `src/purchases/keys.ts` ignores it in release builds anyway.
2. `npx eas-cli@latest build -p ios --profile production` → `npx eas-cli@latest submit -p ios --latest` → TestFlight.
3. `npx eas-cli@latest build -p android --profile production` → `npx eas-cli@latest submit -p android --latest`
   (internal track; the first upload was manual in B9).

## G. Sandbox QA (plan 07 §7)

QA needs `APP_IAP_ENABLED=true`, because the backend has no per-user switch. That's safe only while the
app's only installs are TestFlight / internal-track builds. If a public app build is out by then, ask for a
tester-only override first.

1. `railway variables --service luna-backend --set "APP_IAP_ENABLED=true"` (this redeploys) → wait for the
   deploy → `GET /api/v1/app/config` shows `iap_enabled: true`.
2. Test Store (development build, test key):
   - paywall → purchase → webhook → plan granted → the web shows the plan;
   - restore;
   - cancel;
   - expiry (the Test Store renews every 5 minutes, 5 times).
3. Apple sandbox + Play license testers:
   - each batch's intro shows to the right user. v1 has no eligibility JWS, so a user who already used the tier
     on the web may still get Apple's intro. Check that it logs `store.offer_ineligible` and claims no seat;
   - a lapsed user gets the promotional offer;
   - Pro → Max switch (iOS: same group; Android: `CHARGE_PRORATED_PRICE` with the Max offer) 🔎;
   - the two same-price Pro products: which intro is shown, and does the switch sheet look right 🔎;
   - refund → the seat is released;
   - web subscriber → store purchase → a `pending` row in `store_crossover_refunds` (auto-refund is off);
   - store subscriber → web `/pay` is blocked («اشتراكك يُدار من App Store / Google Play»);
   - Basic: buy, then buy again on Android (consumable); restore on a second device after signing in;
   - no link to web checkout anywhere in the app;
   - a push tap still opens the conversation (Android `singleTop`, spec 08 §4.1).
4. DB: sandbox rows have `payment_transactions.livemode = false` and claim no seats.
5. `@mobile-qa`: RTL, Arabic copy, Latin digits, dark mode, font scale 1.3.

## H. Go live and rollback

1. Go live = `APP_IAP_ENABLED=true` (set in G1) + the store builds released (Phase 5 / 6).
2. **Rollback:** `railway variables --service luna-backend --set "APP_IAP_ENABLED=false"` (redeploys).
   - The app hides every buy entry point on its next config fetch.
   - `app-sync` answers 403.
   - Existing store subscribers keep their plan. The store keeps billing them, and webhooks keep updating the
     rows.
   - To stop new store sales completely: App Store Connect → each product → Availability → remove from sale;
     Play Console → deactivate the base plans.

## H2. Pending web → app refunds (while `STORE_CROSSOVER_AUTO_REFUND=false`)

Someone with a running web plan who buys in the app gets a `pending` row with the unused web value (spec 08 B5).
The app tells them the amount comes back to their card, so clear these daily:
1. List them:
   `select id, user_id, web_payment_id, amount_sar, created_at from public.store_crossover_refunds where status = 'pending' order by created_at;`
2. For each row: Moyasar dashboard → the web payment (`payment_transactions.provider_ref` of `web_payment_id`) →
   Refund → `amount_sar`. Moyasar's refund webhook then marks the row `refunded`, and leaves the store plan and
   its seat alone.
3. A row you decide not to refund: `update public.store_crossover_refunds set status = 'skipped', reason = '<why>',
   decided_at = now() where id = '<id>';`
4. Once a few have gone through cleanly, set `STORE_CROSSOVER_AUTO_REFUND=true` to automate it.

## I. Batch rollover (ongoing, owner decision O4)

1. When the `promo.batch_near_full` alert fires, run `python scripts/store/rollover_batch.py <batch> <next>
   --from-db`. It shows the seats used and the store + SQL plan.
2. Do the rollover **the day the batch fills**. Before that, the web still sells the old batch, while the app
   has no live mapping for it and quotes the regular price.
3. `... --from-db --apply` (stores), then `... --from-db --apply-db` (one transaction; it refuses if
   `store_offer_batches` changed since the dry-run).
4. The expected sequence, from the seed (each row assumes the rows above it already ran):

   | Filled | Next | Store effect |
   |---|---|---|
   | `pro_t1_a` | `pro_t1_b` | `rayhan_pro_monthly_offer` intro 19.90 × 1 + promo `pro_t1_b`; Play `pro-t1-a` off, `pro-t1-b` on |
   | `pro_t1_b` | `none` | the Tier 1 intro is deleted; Play `pro-t1-b` off |
   | `pro_t2_a` | `none` | the `rayhan_pro_monthly` intro is deleted; Play `pro-t2-a` off |
   | `max_t1_a` | `max_t2_a` | `rayhan_max_monthly` intro becomes 189.90 × 3; Play `max-t1-a` off |
   | `max_t2_a` | `max_t2_b` | the Max intro becomes 189.90 × 1 + promo `max_t2_b`; Play `max-t2-a` off, `max-t2-b` on |
   | `max_t2_b` | `none` | the Max intro is deleted; Play `max-t2-b` off |

5. 🔎 Verify once in sandbox: deleting a running Apple intro doesn't cut the discounted months short for people
   who already took it. Apple's help doesn't say what happens to them.
