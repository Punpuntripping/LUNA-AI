# «عرض السنة الجديدة» — a message-only yearly offer

**Status:** ▶ **PREVIEW BACK ON 2026-12-13** (owner: "keep it, u can switch on"): wave 1 `published_at = now()`,
wave 2 back to 2026-12-29 09:00 Riyadh; both preview accounts see 1 message (RPC-verified). Still only the 2 preview
recipients — **245c (send to everyone) NOT run**; it still needs the owner's explicit "send" to the recounted numbers.
(The 12-12 pause moved the 6 messages to 2099; if ever paused again the same way, resume with:)
```sql
UPDATE public.announcements SET published_at = now()
 WHERE offer_campaign_id = 'new_year_2027' AND published_at = '2099-01-01 00:00:00+03';   -- wave 1 (3 rows)
UPDATE public.announcements SET published_at = '2026-12-29 09:00:00+03'
 WHERE offer_campaign_id = 'new_year_2027' AND published_at = '2099-01-02 00:00:00+03';   -- wave 2 (3 rows)
```
(if resuming on/after 12-29, decide with the owner which wave to show; the newer published one replaces the older.)

Built in worktree `C:\Programming\LUNA_AI_new_year` (branch `feat/new-year-offer`), 2026-12-12.
Owner approved the terms §12 line + applying 244/245 (12-12). **244 + 245 APPLIED to prod 12-12 ~14:50 Riyadh**
(verified: grant = full weekly, pricing doc updated, campaign tables RLS on / no client access, «رسائل ريحان» unchanged
for 400 sampled users). NOT pushed, no campaign row (245b), nothing sent.
⚠ Until the web deploy, /pricing + terms still say half (50/125/250) while new yearly buyers already get 100/250/500.
**Base:** origin/master `683b64d` (the main checkout is 180 commits behind: build in a new worktree off master).
**Migrations:**
- `244_extra_usage_full_weekly.sql`: extra usage on **every** yearly purchase = the weekly limit (Pro 100 · Pro Plus 250 · Max 500; was half). Owner 12-12. Apply **before** the web deploy.
- `245_offer_campaigns.sql`: schema, inert on its own.
- `245b_new_year_offer_preview.sql`: campaign + prices + 6 messages, recipients = preview accounts only.
- `245c_new_year_offer_send.sql`: recipients for everyone; aborts unless the recount equals the approved counts.

Dry-run 12-12 on prod, all four chained in one transaction and rolled back: OK. 828 recipients; each sees 1 message at its own price; 0/200 non-recipients see it.

## 0. Owner decisions (2026-12-12)

- Price = the yearly first-year offer **minus 100**: Pro **690.90** · Pro Plus **1,190.90** · Max **1,690.90**
  (list stays 990.90 / 1,490.90 / 1,990.90; renewal after the year = list).
- For everyone who uses Rayhan **now**. Active Max → the Max offer; Pro, Free and everyone else → the Pro offer.
- Reachable **only** from the message. The link stays inside the message, so a user who closes the popup finds it in /messages.
- Ends **2027-01-05** (end of day, Riyadh). The user is never told the date, only «لفترة محدودة».
- Sent again on **2026-12-29**.
- Name: «عرض السنة الجديدة».
- The message follows the «البحث الشامل» message design (§4).

Defaults from the readback (owner said "go" without changing them):

| # | Default | Why |
|---|---|---|
| D1 | "Uses Rayhan now" = sent ≥1 message before wave 1 goes out (like `used_app`), **frozen** at that moment | Same rule as «البحث الشامل». People who sign up later never get it, not even on 12-29 |
| D2 | Pro Plus (1 subscriber) → the Pro Plus offer 1,190.90. Basic, trials and lapsed users → the Pro offer | "You see your own plan's offer"; free-like users see Pro |
| D3 | Lapsed Max (1 user) → goes by today's plan (free) → the Pro offer | Plan at send time decides |
| D4 | Each person can buy **only** the plan named in their message | "For max let them see the max offer" |
| D5 | Buying at 690.90 **is** that person's first-year offer: `yearly_offer = true`, 30-day full refund (once per person), extra usage, a monthly subscriber's unused month credited | It is the same offer at a lower price, so nothing new to explain |
| D6 | Web only | Yearly is web only; the app's «رسائل ريحان» screen was never published |
| D7 | 12-29 = a **reminder** that replaces the first message (one offer message per person at a time), not sent to anyone who has already bought | Avoids two near-identical popups back to back for someone away since wave 1 |

## 1. Who gets it (live counts 2026-12-12, will be recounted at send)

Recount 2026-12-12 14:30 Riyadh with 245c's exact rule:

| Group (plan today) | People who have chatted | Gets |
|---|---|---|
| Free (497) + lapsed / no row (263) | 760 | Pro 690.90 |
| Active trial codes (marketing_lawyer_3/7/14) | 31 | Pro 690.90 |
| Active Pro (monthly) | 27 (+1 Apple-billed: left out) | Pro 690.90 |
| Active Basic | 2 | Pro 690.90 |
| Active Pro Plus | 1 | Pro Plus 1,190.90 |
| Active Max (monthly) | 6 | Max 1,690.90 |
| **Customers** | **827** | Pro 820 · Pro Plus 1 · Max 6 |
| + preview account enterprise@ (Max) | 1 | the Max message |
| **Recipient list after send** | **828** | Pro 820 · Pro Plus 1 · Max 7 |

The one left out as Apple-billed is enterprise@ itself (Pro via sandbox IAP). As the Max preview account it sees
the message, but /pay refuses it while that Apple plan runs.

Excluded at send: deleted accounts, anyone already on a yearly term (0 today), anyone billed by App Store / Google Play
(checkout refuses them, `is_store_managed`), anyone who has already used the first-year offer for their plan.

## 2. How the price is reached (and hidden)

```
message tile ──► /pay/pro?term=yearly&offer=new-year
                    │  checkout body: { plan_id, billing_term: "yearly", offer: "new-year" }
                    ▼
        yearly_campaign_price(user, plan, "new-year")   ← NEW, one read
          ok            → 690.90, stamped on the row (offer_campaign_id, yearly_offer = true)
          ended / not_recipient / wrong_plan / used
                        → today's yearly_checkout_price + a status the page explains
```

- **Hidden:** `GET /payments/yearly`, /pricing, the plan picker and the settings are **unchanged**: they never show 690.90.
  Only a checkout that carries `offer` asks for the campaign price.
- **Server-enforced:** the URL only asks for the price. The server checks that this user is on the recipient list,
  for this plan, before the end date, and has not used the offer. A forwarded link gives anyone else the normal price.
- **Settlement:** the existing re-check `min(yearly_now, quoted)` already keeps the quoted price, so a checkout opened
  at 23:59 on 01-05 settles at 690.90 like any other quote. No change.
- **Ending:** nothing to switch off. From 2027-01-06 00:00 Riyadh the link gives the normal price and the messages disappear.
  **Rollback / end early:** `UPDATE offer_campaigns SET ends_at = now() WHERE campaign_id = 'new_year_2027'`.

## 3. Build

### 3.1 Database — `245_offer_campaigns.sql` (schema only, inert)

All new tables: RLS on, **no** client policies, revoked from anon/authenticated (rule 6). Functions: service_role only.

- `offer_campaigns` (`campaign_id` text PK, `slug` text UNIQUE, `title_ar`, `starts_at`, `ends_at`, `created_at`).
- `offer_campaign_prices` (`campaign_id`, `plan_id`, `price_sar` numeric(10,2) > 0; PK campaign+plan).
- `offer_campaign_recipients` (`campaign_id`, `user_id`, `plan_id`, `added_at`; PK campaign+user = **one plan per person**).
- `payment_transactions.offer_campaign_id` text NULL → FK; CHECK `offer_campaign_id IS NULL OR (billing_term = 'yearly' AND yearly_offer)`.
- `yearly_campaign_price(p_user_id, p_plan_id, p_slug)` →
  `(price_sar, list_sar, offer, refund_policy, campaign_id, status)`, status ∈ `ok | ended | not_started | not_recipient | wrong_plan | used`.
  `used` = `yearly_offer_available()` false, or a paid campaign purchase exists. `refund_policy` follows 242
  (`full_30d` while `yearly_full_refund_available`).
- `announcements`: + `offer_campaign_id`, + `offer_plan_id`; audience CHECK + `'campaign'`;
  CHECK `(audience = 'campaign') = (offer_campaign_id IS NOT NULL AND offer_plan_id IS NOT NULL)`.
- `get_user_announcements` + one branch for `audience = 'campaign'`, visible only while **all** hold:
  1. a recipient row for (campaign, user) with `plan_id = offer_plan_id`;
  2. `now() < ends_at`;
  3. the user has no paid purchase in this campaign;
  4. it is the **newest** published message of that campaign (wave 2 replaces wave 1).
- Self-check `DO` block: a rolled-back simulation on real users (recipient / wrong plan / non-recipient / after end),
  like 241/242.

### 3.2 Backend (`backend/app`)

- `models/requests.py` — `CheckoutRequest.offer: Optional[str]` (max 32, null-byte check). Old app builds never send it.
- `services/payment_service.py` — `_yearly_campaign_price()` (same shape and errors as `_yearly_checkout_price`);
  in `create_checkout`, `yearly and offer` → campaign read first; `ok` → its price + stamp `offer_campaign_id`;
  otherwise → today's yearly path. The response gains `offer_campaign: {status, title_ar} | null` (null = no `offer`
  asked, or a malformed slug: both are the ordinary checkout). `offer` without `billing_term = yearly` is ignored. A failed
  campaign read is a 503 and writes nothing (fail-closed: never silently the ordinary price).
  `EXTRA_POINTS_FALLBACK` / `_extra_points_catalog` = the weekly limit (244).
- Tests: `tests/test_payments.py` (+ a `yearly_model.py` case per status), announcement visibility cases in
  `tests/test_announcements.py`. Both are in the CI list.

### 3.3 Web (`frontend`)

- `/pay/[plan]` — reads `?offer=` once, like `?term=`, and sends it. The yearly summary (`yearlyCheckoutView`) shows
  `اشتراك سنوي · عرض السنة الجديدة` as the header note, the struck list price, and the renew line (unchanged, 990.90).
  Note above the summary when refused:
  - ended → «انتهى عرض السنة الجديدة، وهذا سعر الاشتراك السنوي المتاح لك الآن.»
  - not_recipient / wrong_plan / used → «هذا العرض غير متاح لحسابك، وهذا سعر الاشتراك السنوي المتاح لك.»
- `lib/contracts/payments.ts` — the 2 optional response fields + `offer` on the request (additive, mobile-safe).
- «رسائل ريحان» — the «المسار» layout (lead → tiles → note) plus ONE new part: the price headline (§4.1), in the
  popup and the /messages row. Plus a new drawing (§4.3).
- Tests: `announcement-parts.test.ts` (price line parsed only when exact; art for `/pay/*?term=yearly`), a
  `yearly-pricing.test.ts` case for the campaign header.

### 3.4 Not touched

/pricing, `GET /payments/yearly`, plan picker, settings, legal pages (unless §6-Q4 says yes), mobile app, renewals,
the monthly ladder, Pro Tier 1 (still ends 2026-12-31).

## 4. The message — «البحث الشامل» design principles applied

What the «البحث الشامل» message (`9ce97cb4`, layout «المسار», 921ee20) does, and how this one follows it:

| Principle | «البحث الشامل» | «عرض السنة الجديدة» |
|---|---|---|
| Title = name — short promise | «البحث الشامل — مستوى جديد من البحث» | «عرض السنة الجديدة — سنة كاملة من ريحان بسعر خاص» |
| Opens with the owner's line | «في ريحان نطمح دايماً لتحسين تجربتكم، عشان كذا نقدّم لكم …» | **dropped (owner 12-12)**: the price is the headline instead |
| — | — | **NEW: price headline** under the title: 690.90 large + riyal symbol, 990.90 struck beside it (owner 12-12) |
| ONE short paragraph of value | what it does, in one breath | plan, monthly equivalent, extra usage (the prices are no longer repeated in it) |
| Links = link-only lines → tiles (1st solid green) | 2 tiles (demo, learn page) | **1 tile** «احصل على العرض» → /pay (Gem icon, same tab) |
| Quiet footer note after the tiles | «متاح في باقات …» | «العرض لفترة محدودة وسعره للسنة الأولى.» (monthly-credit clause dropped, owner 12-12) |
| Wordless drawing, brand colours only | file → threads → one report | 12 months → one year (§4.3) |
| `link_label` / `link_url` NULL, links in the body | yes | yes |
| Saudi register, Latin digits, single newlines = visible breaks, no bold/bullets | yes | yes |

The owner's layout rule still holds: words may change, the shape may not.

### 4.1 Wave 1 text (owner edits 12-12 applied; 3 versions differ only in plan, prices, link)

Mock-up: `.claude/plans/new_year_offer_design.html` (light/dark, 3 plans, both waves, /messages, /pay).

**Pro** (820 people). `body_md`; the first line is the price headline:

```
**690.90** ~~990.90~~

اشترك في الباقة الاحترافية سنة كاملة، يعني أقل من 58 ريال في الشهر، ومعها 100 نقطة استخدام إضافي تشتغل تلقائياً إذا خلصت حدودك.

[احصل على العرض](/pay/pro?term=yearly&offer=new-year)

العرض لفترة محدودة وسعره للسنة الأولى.
```
Title: «عرض السنة الجديدة — سنة كاملة من ريحان بسعر خاص» (smaller than today's 22px, so the price leads).

**Pro Plus** (1): `**1,190.90** ~~1,490.90~~` · «الباقة الاحترافية بلس … أقل من 100 ريال في الشهر، ومعها 250 نقطة …»
→ `/pay/pro_plus?term=yearly&offer=new-year`

**Max** (6): `**1,690.90** ~~1,990.90~~` · «الباقة القصوى … أقل من 141 ريال في الشهر، ومعها 500 نقطة …»
→ `/pay/max?term=yearly&offer=new-year`

**Price headline (web, `announcement-parts.ts`):** a body line that is exactly `**<price>** ~~<list>~~` becomes a new
`price` part, rendered under the title: the price at 46px bold with the riyal symbol (primary), the list price at 22px,
muted, struck. It is still plain markdown, so the app (whose messages screen is unpublished) would show it as bold and
struck text. When a message has a price headline, the title drops to 17px.

(Monthly equivalents: 690.90/12 = 57.58 · 1,190.90/12 = 99.24 · 1,690.90/12 = 140.91.)

### 4.2 Wave 2 (2026-12-29 09:00 Riyadh): identical to wave 1 plus one line above the paragraph

```
نذكّركم بـ«عرض السنة الجديدة»، وهو متاح لفترة محدودة.
```

### 4.3 The drawing (new, `AnnouncementArt.tsx`)

Wordless, same frame as `ComprehensiveSearchArt` (viewBox 440×132, reads right → left, light + dark):
twelve small rounded month cells in a row, drawn in green one after another; a mauve (`file-ref`) bracket closes
around all twelve (= one year), then a small four-point sparkle pops at the left end. Same draw-in animation, static
under reduced motion. Chosen by `announcementArt()` for any body link to `/pay/<plan>` with `term=yearly`
(the function learns to read that one query key). It fits any future yearly offer, not just this one.

## 5. Rollout

1. Build in worktree `C:\Programming\LUNA_AI_new_year` (branch `feat/new-year-offer` off origin/master); tests, tsc, lint.
2. Apply **244** (extra usage = weekly; live for new yearly buyers at once) and **245** (inert: no campaign row → nothing
   changes). 244 goes BEFORE the web deploy, because /pricing and the terms will say 100/250/500.
3. Push to master in a **quiet window** (a push restarts the backend and kills in-flight searches). Wait for both deploys.
4. **Preview, `245b`:** campaign row + prices + the 6 messages (wave 1 now, wave 2 on 12-29), with recipients = the
   preview accounts only (enterprise@ as Max, test@luna-legal.dev as Pro). The owner sees the popup on the web, opens
   /pay, sees 690.90 / 1,690.90 (no payment), and checks that a non-recipient's /pay with `offer=new-year` shows the
   normal price.
5. **Send, `245c`** (only after the owner says "send" to the exact counts, per the bulk-publish rule): recounts; if the
   counts differ from the approved constants it sends nothing. Otherwise it inserts the recipients and re-stamps wave 1
   `published_at = now()`. Wave 2 is already in place.
6. 2026-12-29: wave 2 appears by itself. 2027-01-06 00:00 Riyadh: the offer and its messages end by themselves.

Check purchases any time:
`SELECT plan_id, count(*), sum(amount_sar) FROM payment_transactions WHERE offer_campaign_id = 'new_year_2027' AND status = 'paid' GROUP BY 1;`

## 6. Open questions for the owner

1. **Message text** (§4.1/§4.2): owner 12-12 dropped the opening line and the monthly-credit clause and made the
   price the headline. Awaiting final approval.
2. **After the end date the messages disappear.** Default yes. The alternative is to keep them in /messages with a link
   that now gives the normal price.
3. **Send time for wave 1.** Default: right after the preview is approved. Wave 2 at 09:00 Riyadh on 12-29.
4. **Legal (optional):** one sentence in /promo-terms §6 so the campaign price clearly falls under §6's rules (once per
   plan, 30-day refund). It names no price and no date:
   «وقد نطرح لفترة محدودة سعراً خاصاً للسنة الأولى نبلّغك به برسالة داخل ريحان، وتسري عليه أحكام هذا البند.»
   Default: do **not** add it unless the owner approves.

## 7. Risks

- **App:** if the app's «رسائل ريحان» screen is ever published, campaign messages must be hidden there (a /pay link
  inside the iOS app breaks App Store rules). Nothing is needed now because that screen has never shipped.
- **Receipts SMTP is still broken** ([[receipt-smtp-down]]): buyers get no email receipt. The payment history in settings still shows it.
- The Pro message goes to ~32 people on trial codes. Their trial days stack on top of the year (243: a free term earns no credit).
