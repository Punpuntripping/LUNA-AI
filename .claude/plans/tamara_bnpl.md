# Tamara — buy now, pay later on YEARLY plans (migration 247)

Owner decisions (2026-12-12): BNPL on **yearly subscriptions only**, never monthly.
Tamara merchant account accepted (merchant P4949990, live keys from partners.tamara.co).

## What a Tamara purchase is

- The SAME yearly sale as the card one: `payment_service.create_checkout(..., provider="tamara")`
  prices it (first-year offer / list / campaign / month→year credit), runs every guard,
  supersedes the open quote and inserts the row. Only `provider` differs.
- OURS like a Moyasar row (247): receipt number, grant, extra usage (الاستخدام الإضافي),
  history, self-serve refund (through Tamara's simplified refund, explicit amount).
- NEVER: a card token, a renewal (renewal_service refuses a term whose funding payment is
  not Moyasar → a Tamara term simply ends after 365 days), a VAT line on the Tamara order
  (our receipts carry no tax language), the customer's phone stored by us.

## Flow

1. `/pay/{plan}?term=yearly` → `POST /payments/checkout` answers `tamara_available`.
2. The «أو قسّم المبلغ على دفعات مع تمارا» box (phone 05…) → `POST /payments/tamara/checkout`
   → Tamara pre-check (2s cap; `false` = 409 PAYMENT_TAMARA_NOT_ELIGIBLE, no answer = try)
   → `POST /checkout` at Tamara (single checkout; if the account has it off, one retry as
   PAY_BY_INSTALMENTS × 4) → row gets `provider_ref = order_id` → browser to `checkout_url`.
3. Tamara returns to `/pay/callback?provider=tamara&payment_id=…` (success, failure and
   cancel alike) → `POST /payments/tamara/verify`.
4. Tamara also POSTs `/api/v1/payments/webhook/tamara?tamaraToken=…` (HS256 JWT,
   iss "Tamara", exp ≈ 15 min).
5. Both run `tamara_service._settle`: re-fetch `GET /orders/{id}`, check it names OUR
   payment for OUR amount, then approved → authorise → capture; **paid + grant only when
   Tamara reports `fully_captured`** (`payment_service._mark_paid_and_grant`).
   declined / expired / canceled → failed; fully/partially_refunded → refunded (revoke).

## Config (luna-backend)

| Var | Value |
|---|---|
| `TAMARA_API_URL` | `https://api.tamara.co` (live) — default is the sandbox host |
| `TAMARA_API_TOKEN` | merchant API token (Bearer) |
| `TAMARA_NOTIFICATION_TOKEN` | the portal's Notification Token (HS256 key) |
| `TAMARA_PUBLIC_KEY` | widgets only — unused today |
| `TAMARA_ENABLED` | `true` to offer it |
| `TAMARA_USERS` | comma-separated `users.user_id`; empty = everyone |

## Deploy order

1. Migration 247 (provider CHECK + receipt trigger + extra-usage grant admit 'tamara').
2. Backend with the env vars (TAMARA_ENABLED + TAMARA_USERS = test accounts first).
3. Frontend.
4. Tamara portal → Settings → Webhooks: type Order, events Approved (mandatory),
   Authorised, Captured, Canceled, Refunded, Expired, Declined →
   `https://api.rayhanai.com/api/v1/payments/webhook/tamara`.
5. Check the webhook path is not challenged at the Cloudflare edge (like /webhook/moyasar).

## Go-live = Tamara's sandbox UAT first (their email, 2026-12-13)

Live online checkout stays OFF ("Merchant is not found" on live `POST /checkout`)
until Tamara's integration engineer approves sandbox testing. Sandbox values live in
the repo-root `.env` as `TAMARA_SANDBOX_*` (notification token + public key; the
sandbox API TOKEN is still missing). Sandbox portal: partners-sandbox.tamara.co
(login set via Tamara's activation email).

Checklist (docs.tamara.co/docs/online-go-live-testing-checklist) vs this build:

| Item | Status |
|---|---|
| Pre-check, greyed out when ineligible | ✅ checked at click (eligibility needs the phone, which we never hold); a `false` greys the button for that number |
| Logo + label at the payment option | ✅ official Arabic gradient badge (brand assets v2), 32px, + «دفعات شهرية. متوافقة مع الشريعة الإسلامية.» |
| Promo widgets (product/cart) | ⏳ optional (custom widgets allowed) — not built; pricing cards could say "or pay in N payments with Tamara" once the account's plans are known |
| Checkout language = site | ✅ `ar_SA` |
| Success / cancel / failure redirects | ✅ all three return to `/pay/callback?provider=tamara`; test the Declined number 536422337 |
| Approved webhook → authorise | ✅ (`_settle`; auto-authorisation also handled) |
| Capture | ✅ full capture right after authorisation (digital, delivered at once) |
| Cancel API | N/A — we capture immediately (Tamara: "not applicable if auto-capture"); say so to the engineer |
| Refund (full + partial) | ✅ simplified refund, explicit amount; Tamara only, never a wallet |
| Customer communication names Tamara | ✅ receipt «طريقة الدفع: تمارا — الدفع بالتقسيط» (receipt SMTP itself is still down) |
| `order_reference_id` never reused | ✅ = our payment_id, a fresh row per attempt |
| discount field | N/A for coupons (yearly takes none); try the New Year offer as `discount` in sandbox |

Sandbox test numbers: eligibility true 966501234567, false 966504591298; checkout
success = any random 5X (not 52…, not 511111111 / 512345678 / 500000000); declined =
536422337; OTP = the 4 digits shown on screen; Nafath = "Regenerate ID No."; 3DS
password `Checkout1!`.

## Live-site sandbox run (2026-12-13, master 0a3f611)

Deployed with TAMARA_API_URL = sandbox, TAMARA_USERS = enterprise@, xl0rch, test@luna-legal.dev.
Webhook registered by API (`POST /webhooks`, id e6a5bc06-5ce4-44c2-ab4c-9e5480c29eff).

| Case | Result |
|---|---|
| Purchase (0501234567, yearly Pro 790.90, 4 payments) | PASS: paid, receipt 103, plan to 2027-12-13, extra usage 100; Tamara fully_captured |
| Refund from «سجل المدفوعات» | PASS: refunded in full, extra usage voided, plan restored; Tamara fully_refunded |
| Decline (0536422337) | PASS: «لم تكتمل عملية الدفع… ولم يُخصم منك أي مبلغ»; row failed, nothing granted |
| Cancel on Tamara's page (✕ → «إلغاء عملية الدفع والرجوع للمتجر») | PASS: same failure page; row failed, livemode false (0a3f611 working) |
| Webhooks | **FAIL: none reached the backend.** NOT Cloudflare (checked 12-13 in Security Analytics: zero requests from Tamara on the path in 24 h; registration correct, all 7 events). Tamara's sandbox never attempted delivery: asked their engineer. Optional hardening: add the path to custom rule 1's skips. |

Live API token: generated 2026-12-13 in partners.tamara.co (API tokens → Generate new token, email OTP to mohammed.othman@); in repo-root `.env` only; a read-only live call answers 404 «Order is not found» (token accepted). The 12-12 System token stays active, unused (its value can't be read: Copy gives a 5-char mask). No live webhook registered yet: do it at go-live with the live token.

Fixed during the run: the badge through `/_next/image` was refused by the origin lock (7b40a7d,
`unoptimized`); sandbox rows were written livemode = TRUE (0a3f611).

## Official widget (2026-12-13 — go-live checklist "Brand Guidelines")

Tamara's KSA widget guidelines (docs.tamara.co/docs/tamara-widget-implementation-guidelines-saudi-arabia)
require on the Tamara box: Tamara logo, its messaging, and a CTA that opens Tamara's OWN popup.
Our box had the badge + «متوافقة مع الشريعة الإسلامية» only. Now:

- Server: `create_checkout` returns `tamara_widget = {public_key, sandbox}` (only when `tamara_available`);
  `tamara_client.widget_config()` reads `TAMARA_PUBLIC_KEY`, environment from `TAMARA_API_URL`.
  The public key is Tamara's browser key by design. Going live = the same backend-vars swap.
- Page: `components/pricing/TamaraWidget.tsx` loads `https://cdn[-sandbox].tamara.co/widget-v2/tamara-widget.js`
  and renders `<tamara-widget type="tamara-summary" inline-type="6" amount="DDDD.dd">` — inline-type 6 =
  "Single Checkout Page", the variant Tamara's direct-widgets doc names for a checkout page on a
  single-checkout account. Copy (Tamara's): «قسمها على 4 دفعات - بدون رسوم تأخير، متوافقة مع الشريعة الإسلامية»;
  click → Tamara's popup «خطط دفع تناسب احتياجك» (plans per merchant config: live 2/3/4).
  White rounded container once painted (guidelines §1.5.1; white in dark mode too).
  Fallback = our badge + «دفعات شهرية…» until it paints, and for good if it never does.
- CSP (`next.config.mjs`, baked at build): script/img/font/connect + `cdn.tamara.co`, `cdn-sandbox.tamara.co`;
  connect + `cdn-sandbox.tamaratech.co` (sandbox merchant config). Measured: no iframe, no Tamara API call.
  New Relic beacon `bam.nr-data.net` deliberately blocked (widget + popup work without it).
- Verified locally 2026-12-13 (branch frontend → live backend, `tamara_widget` injected in the test browser):
  desktop + 390px + dark mode, popup opens, Tamara CDN blocked → fallback shown.
- DEPLOYED 2026-12-13 (b1fca02, both services). Live check as test@luna-legal.dev: widget painted from the real
  `tamara_widget` field (sandbox script, 990.90), popup opens, the only CSP blocks = New Relic, card form loads,
  «الدفع بالتقسيط عبر تمارا» → Tamara sandbox checkout → cancel → «لم تكتمل عملية الدفع»; row failed, livemode false.

## Open owner decisions

- Refund fee on a 7-day (non-offer) Tamara refund: today the flat 3.40 SAR
  (`TAMARA_REFUND_FEE_HALALAS`), same as a card refund with no recorded fee.
  Tamara's own fee on refunded orders is unknown.
- A PARTIAL refund issued by hand in the Tamara portal is treated as a refund of the
  payment (the plan is revoked), exactly like a Moyasar dashboard refund.
- No reconcile sweep: an order approved while BOTH the callback page and the webhook fail
  expires after 72h unauthorised (the customer is not charged).
- Settings «اشتراكي» may still say a Tamara-bought yearly term renews.
