# Yearly subscriptions + included extra usage — plan & build contract

Status: **PUBLIC 2026-12-09 ~15:00 Riyadh** (master 150b682; 239 + 240 + 242 + 239b applied,
YEARLY_ENABLED=true, YEARLY_USERS="" = everyone, web YEARLY_PUBLIC = true, legal published).
Refund rule CHANGED by the owner at launch — see the 2026-12-09 entry below.
Worktree `C:\Programming\LUNA_AI_yearly`, branch `feat/yearly-subscriptions` (off 8ca640b).
Migrations **239** (yearly) and **240** (extra usage). 238 is claimed by search-assessor.

- 2026-12-08: 239 + 240 written; **prod dry-run (one transaction, ROLLBACK) ALL 32 CHECKS PASSED**
  (scratch script `dryrun_239_240.py`): md5/ACL guards, 240 self-check (windows identical for
  484 active users), offer → list after use, month→year stacking +365, yearly upgrade = now()+365
  (trigger workaround holds), top-up 250−38=212, restore/subtract refunds put billing_term back,
  void idempotent, once-per-person full refund, renewals/monthly grant no extra. Verified after:
  no column/table persisted, receipt seq 96 = max receipt 96 (gapless).
- Web §4 BUILT (tsc + lint + 238/238 tests green; `next build` compiles, static gen needs live
  env so /pricing ISR not confirmed by a build). Contracts additive only (mobile has no
  exhaustive SSE switch). /pay refuses to mount the form if a yearly ask comes back non-yearly.
  Yearly cards DO show «استرداد كامل خلال 30 يوماً» — pending owner call (§7).
- Decision 12-08 (mine, from web review): extra usage admits ONLY on a genuine window breach;
  a parallel-reserve-only shortfall blocks as today (else the composer says «انتهى حدّ الـ 5
  ساعات» while points remain). Usage report `extra` gains `period` + `resets_at` (additive).
- Backend §3 BUILT. 4 changed suites: 697 passed, 4 failed — the same 4 fail on clean master
  8ca640b (`claim_x_first_purchase` stale mocks), verified in a throwaway worktree. New test
  model `backend/tests/yearly_model.py` needs `git add -f`.
- Review 12-08 (mine): refund path OK (full = fee 0 + 30d; renewal always; new purchase only
  while unused; unreadable → 503). Gate OK (breach-only admission). 240 grant expiry changed
  `interval '1 year'` → `'365 days'` (1 year = 366 d across 29 Feb → would outlive the 365-d
  term); dry-run re-run green. Web now prefers the report's `extra.period/resets_at`, falls back
  to the bars; tie → session on both sides. Web 240/240.
- NOT committed (owner has not asked). Open: «بحث شامل» stays closed while on extra usage
  (`agents/deep_search_v4/extended/eligibility.py:115` reads gate.remaining ≤ 0) — agents code,
  owner call.
- 12-08 owner: test extra usage on xl0rch@gmail.com BEFORE launch — "Pro, tiny limits" (stays
  Pro, points_session_override = 1, manual grant 50 pts) — free was rejected because free has no
  session/weekly window, so extra would never fire. Go-live = "tonight, off-peak": scheduled
  20:03 Riyadh (session cron): quiet check → apply 239+240 → push 193f7aa:master (backend only;
  web commit 9e626b8 stays on the branch) → verify → account setup. Branch commits: 193f7aa
  (backend+SQL+tests), 9e626b8 (web + legal drafts, NOT for master yet).
- 12-08 owner: «بحث شامل» + «وكيل لتحليل المستندات» added to the Pro / Pro Plus / Max feature
  lists (web `lib/pricing.ts` + app `mobile/src/purchases/catalog.ts`, owner's wording verbatim;
  both features already live for these plans — شامل plan-gated in code, attachment agent on for
  everyone). App needs an OTA to show them.
- 12-08 owner: "commit and ship to the test accounts" → TEST-ACCOUNTS PHASE:
  backend `YEARLY_ENABLED` (default False) + `YEARLY_USERS` gate the SALE only
  (`payment_service.yearly_sale_enabled` inside `_yearly_checkout_price` → checkout +
  GET /payments/yearly; renewals never gated). Web `YEARLY_PUBLIC = false`: toggle, yearly
  cards and the settings link render only when `/payments/yearly` names a plan for the
  signed-in reader — no yearly markup in the static HTML. Allowlist = enterprise@rayhanai.com
  (32c10d30…) + xl0rch@gmail.com (c5f4cff0…); test@luna-legal.dev stays OFF = the negative
  check. Prices go live via 239b's three plan UPDATEs only — its product_docs part waits for
  the public launch (it would tell every user about yearly). Legal drafts are a separate
  branch commit, NOT shipped. Public launch later = YEARLY_USERS "" + YEARLY_PUBLIC true +
  full 239b + legal.
- Legal drafts written: `terms-ar.md` §5.2 / §5.5 / new §5.11 (yearly) / §5.12 (extra usage);
  `promo-terms-ar.md` §1.5 + new §6 (yearly first-year offer; old §6 → §7). «آخر تحديث» NOT
  moved yet — set it to the launch day.
- **GO-LIVE 2026-12-08 22:19–22:25 Riyadh** (cron fired late; 22:00 is as quiet as 20:00 — 311 vs
  321 calls/14 d; 0 in-flight turns at both checks). 239 + 240 APPLIED (notices: 0 yearly prices,
  0 non-default terms; 240 self-check identical for 495 users; RLS on; receipt seq 98 = max).
  Railway luna-backend: YEARLY_ENABLED=true, YEARLY_USERS=32c10d30…,c5f4cff0… (skip-deploy).
  Pushed 6aa25e0:master (ff from 8ca640b) → backend + frontend SUCCESS, observability sha 6aa25e0.
  Prices 990.90/790.90 · 1490.90/1290.90 · 1990.90/1790.90 set (239b's plan UPDATEs ONLY —
  product_docs untouched). Gate check: enterprise@ → [max, pro, pro_plus]; test@luna-legal.dev →
  {}. Public /pricing: both new lines present, no `pricing-term-toggle` / `pricing-panel-yearly`
  / yearly price in the HTML. xl0rch: points_session_override = 1, manual grant 50 (expires
  2027-12-08), extra_usage_state 50/50. NOTE: with k > 0 parallel runs the reserve 5×(k+1)
  exceeds the 1-pt limit — test one conversation at a time.
  RESTORE after the test: `UPDATE user_subscriptions SET points_session_override = NULL WHERE
  user_id = 'c5f4cff0-…'` + void the manual grant.
- Same evening, unrelated: migration **241** (Pro profession offer 19.90 → 39.90 × 2) applied —
  see the header of `shared/db/migrations/241_pro_t1_39_90.sql`. Branch commit
  only; rides the next master push.
- **PUBLIC LAUNCH 2026-12-09** (owner: "i have tested the usage data, u can commit and publish to
  the whole"; xl0rch test: 2 messages on extra, 1.41 pts). Asked about the unapproved legal text →
  owner CHANGED THE REFUND RULE: "the full month refund is on the offer only, otherwise it will
  revert to a refund within the first week + the fees". Built: **242** (yearly_checkout_price
  stamps full_30d on an OFFER sale only; once per person unchanged); backend — renewals never
  stamped/never full, `YEARLY_REFUND_WINDOW` 7 days + fee for any other yearly row, list-price
  sale never stamped full_30d even if the DB says so; web — «استرداد كامل خلال 30 يوماً» only on
  offer cards, receipts note states both rules; 239b refund paragraph + legal §5.11 / promo §6.3
  rewritten, «آخر تحديث» 9 ديسمبر 2026م (LEGAL_VERSION not bumped). Backend 709 pass + 4 known;
  web 242/242. Sequence: quiet (0 in flight) → 242 applied → YEARLY_USERS "" (skip-deploy) →
  push 150b682:master (6aa25e0..150b682: 241 file, plan, YEARLY_PUBLIC, legal, refund rule) →
  both deploys SUCCESS on 150b682 → test@luna-legal.dev now offered all 3 plans → /pricing has the
  toggle, yearly panel, offer prices, refund line; /terms + /promo-terms show the new clauses →
  239b applied (product_docs yearly + extra usage sections) → xl0rch restored (override NULL,
  manual grant voided 'manual_test_ended').
- **2026-12-09 — month → year starts TODAY, credited, any plan (migration 243).** Owner: "we
  should collect the money from the day the user accept the offer, for the upgrade or downgrade,
  the logic is we minus the days left (if max subscribed with 160 and left 15 days then
  1790.9-80)". Replaces the §0 default "same plan stacks, no credit". Now a MONTHLY subscriber
  buying ANY yearly plan (same, higher, LOWER) pays the yearly price minus the unused share of
  the cash they paid for the month (cash basis, clamped to one period), and the year starts the
  day it is paid. Monthly → lower MONTHLY is still refused (scheduled); a running yearly term
  still sells only a higher yearly plan. **243**: grant_plan switches (now()+365, started_at
  now) instead of stacking when a yearly row over a running monthly same-plan term carries
  `upgrade_credit_sar > 0` — keyed on the credit so the year never starts today without one
  (or stacks with one), the old backend's uncredited rows keep stacking (deploy order safe), and
  a free/code term underneath still stacks; paid days beyond one period carry onto the year.
  stamp_payment_prior_snapshot snapshots that switch in full (prior_plan_id = same plan) so a
  refund RESTORES the month (revoke unchanged; the assignment trigger only fires on a plan_id
  change). product_docs.pricing + terms §11 bullet rewritten. Backend: `_upgrade_credit(new_term)`,
  downgrade guard skips month → year, «(ترقية)» only on a move up. Prod dry-run (ROLLBACK) 13/13:
  credited switch 365d + restore, uncredited stacks 380d, 45-day month → 380d, max → yearly pro
  + restore, yearly renewal stacks, code grant stacks; no receipt number consumed.
- STILL OPEN (owner): «بحث شامل» closed while on extra usage; year-2 renewals grant no extra
  usage; no renewal reminder email (SMTP broken) before a yearly renewal charges; app catalog
  lines need an OTA; Pro profession offer (39.90 × 2) still ends 2026-12-31.

---

## 0. Owner decisions (2026-12-08)

### Yearly
| | Pro | Pro Plus | Max |
|---|---|---|---|
| Yearly list price (renewals) | **990.90** | **1,490.90** | **1,990.90** |
| Yearly offer (first year only) | **790.90** | **1,290.90** | **1,790.90** |

- Offer = **first year only**, then renews at the yearly list price. **Once per person per plan.**
  No seat cap, no end date. A refunded offer purchase **counts as used**.
- **Refund: 100 % (no fee deducted, Rayhan absorbs the gateway fee) within 30 days of ANY yearly
  charge** — the first payment and every automatic yearly renewal.
- **Loop guard:** the 30-day full refund on a NEW yearly purchase (initiated_by='user') works
  **once per person**. After one such refund, later new yearly purchases get the standard rule
  (24 h, gateway fee + 1.15 + 0.50). Renewal charges are always 100 % within 30 days.
- **Web only.** No App Store / Google Play yearly products. The app keeps working for yearly
  subscribers (same plan ids) but sells nothing yearly.

### Extra usage («الاستخدام الإضافي»)
- **Only for YEARLY subscribers** (monthly subscribers get none). Not purchasable yet
  ("we will figure out how to charge it later") — but build it as a balance of grants so paid
  packs slot in later as another grant source.
- **Amount = the plan's weekly points ÷ 2:** Pro **50**, Pro Plus **125**, Max **250**.
- **Granted with each NEW yearly subscription** (a new purchase, incl. monthly→yearly and a
  yearly upgrade). **Renewals grant nothing. No refill.** An upgrade **tops the balance up to the
  new plan's amount**.
- **Each grant has its own expiry («تاريخ صلاحية»): 1 year** from the grant.
- Used **automatically** whenever the 5-hour session limit OR the weekly limit is used up.
- UI: a **notice line above the composer** + a **third bar** «الاستخدام الإضافي» in
  حدود الاستخدام. Nothing to click.

### Defaults I chose (owner may override — listed in §7)
- Yearly entitlements = the monthly plan's exactly (same `plan_id`); OCR + library allowances
  keep refreshing every 30 days.
- While a yearly term runs, checkout sells only a **higher yearly plan** (upgrade now, credited).
  Monthly / same / lower → refused; the user schedules «التحويل إلى الشهري» at renewal instead.
- ~~Monthly → yearly, **same plan**: the year is added onto the running month (stacking, no credit,
  same as today's same-plan re-purchase).~~ SUPERSEDED 2026-12-09 (owner, migration 243): monthly →
  yearly on ANY plan (same, higher, lower) starts the year the day it is paid and credits the
  unused month (cash basis). Monthly → yearly **higher plan**: credited like today's upgrades
  (cash basis).
- Yearly purchases never claim or release early-adopter seats / promo batches.
- Spend on extra usage does **not** count toward the session / weekly windows.
- A message admitted while within limits that overshoots stays free (today's rule). A message
  admitted on extra usage is billed in full to the extra balance; an overdraw past 0 is absorbed.

---

## 1. Design in one paragraph

Yearly is **not** a new plan. A yearly subscriber's `user_subscriptions.plan_id` stays
`pro` / `pro_plus` / `max`, so every entitlement check (quota, deep-search gate, paid-only
features, parallel caps, library, app) keeps working untouched. What changes is the **billing
term**: `payment_transactions.billing_term='yearly'` + `term_days=365`, and
`user_subscriptions.billing_term='yearly'`. `get_user_quota_state` computes allowance periods
from `plans.duration_days` (30), so a yearly subscriber's OCR/library allowances still refresh
monthly for free. Extra usage is a ledger: **grants** (`extra_usage_grants`, each with
`expires_at`) and **spend** (the `llm_calls` of user messages tagged in `extra_usage_messages`).
The balance is derived at read time with FIFO-by-expiry allocation — never a stored counter.

---

## 2. DB contract

### 239_yearly_subscriptions.sql (dark: yearly prices stay NULL until the launch switch)

**plans**
- `yearly_price_sar numeric(10,2) NULL` CHECK ≥ 0
- `yearly_offer_price_sar numeric(10,2) NULL` CHECK ≥ 0 AND (yearly_price_sar IS NULL OR ≤ yearly_price_sar)
- NULL `yearly_price_sar` = yearly not on sale for that plan. Launch switch (bottom of the file,
  commented) sets pro 990.90/790.90, pro_plus 1490.90/1290.90, max 1990.90/1790.90.

**payment_transactions**
- `billing_term text NOT NULL DEFAULT 'standard'` CHECK IN ('standard','yearly')
- `term_days integer NULL` CHECK > 0 — NULL = the plan's `duration_days`
- `yearly_offer boolean NOT NULL DEFAULT false`
- `refund_policy text NULL` CHECK IN ('full_30d')
- `prior_billing_term text NULL` CHECK IN ('standard','yearly') — snapshot for an upgrade refund
- table CHECKs: `billing_term='yearly' ⇒ term_days IS NOT NULL`; `yearly_offer ⇒ billing_term='yearly'`;
  `refund_policy IS NOT NULL ⇒ billing_term='yearly'`

**user_subscriptions**
- `billing_term text NOT NULL DEFAULT 'standard'` CHECK IN ('standard','yearly')
- `renewal_billing_term text NULL` CHECK IN ('standard','yearly') — a scheduled term change at
  the next renewal (paired with the existing `renewal_plan_id` + promise columns)
- `user_subscriptions_live` is NOT rebuilt (rebuilding it blind is the 120/129 trap).

**Functions (all SECURITY DEFINER, search_path public, EXECUTE revoked from anon/authenticated, granted to service_role)**
- `grant_plan(p_user_id, p_plan_id, p_source, p_payment_id)` — SAME signature, md5-guarded
  replace. With a payment: duration = `COALESCE(payment.term_days, plans.duration_days)`, and
  `user_subscriptions.billing_term := payment.billing_term`. Because the BEFORE UPDATE trigger
  `handle_subscription_assignment` rewrites `expires_at = now()+plans.duration_days` on every
  plan_id change, a yearly grant writes `expires_at` (and `billing_term`) in a **second UPDATE
  that does not touch plan_id**. Without a payment: billing_term kept when same plan + active,
  else 'standard'. Same-plan active → stacks (unchanged rule).
- `stamp_payment_prior_snapshot(p_payment_id)` — also stamps `prior_billing_term`.
- `revoke_plan_grant(p_payment_id)` — 'subtracted' branch subtracts
  `COALESCE(payment.term_days, plans.duration_days)`; 'restored' branch also restores
  `billing_term := COALESCE(prior_billing_term,'standard')` (in the expires_at-only UPDATE).
- `yearly_offer_available(p_user_id uuid, p_plan_id text) → boolean` — plan has a non-NULL
  `yearly_offer_price_sar` AND no `provider='moyasar'` row for (user, plan) with
  `yearly_offer AND status IN ('paid','refunded')`.
- `yearly_full_refund_available(p_user_id uuid, p_exclude_payment_id uuid DEFAULT NULL) → boolean`
  — no `provider='moyasar'` row for the user with `refund_policy='full_30d' AND
  initiated_by='user' AND status='refunded'` (other than p_exclude_payment_id).
- `yearly_checkout_price(p_user_id uuid, p_plan_id text) → TABLE(price_sar numeric,
  list_sar numeric, offer boolean, refund_policy text)` — no row when yearly is not on sale.
  price = offer when `yearly_offer_available`, else list. refund_policy = 'full_30d' when
  `yearly_full_refund_available(p_user_id)`, else NULL.

### 240_extra_usage.sql

**extra_usage_grants** — RLS ON, no client policy (service role only)
`grant_id uuid PK default gen_random_uuid()`, `user_id uuid NOT NULL → users ON DELETE CASCADE`,
`points numeric(10,2) NOT NULL CHECK > 0`, `source text NOT NULL CHECK IN
('yearly_subscription','manual','purchase')`, `plan_id text NULL`, `payment_id uuid NULL →
payment_transactions ON DELETE SET NULL`, `granted_at timestamptz NOT NULL default now()`,
`expires_at timestamptz NOT NULL` CHECK > granted_at, `voided_at timestamptz NULL`,
`void_reason text NULL`, `created_at`. Index (user_id, expires_at). UNIQUE (payment_id) WHERE
payment_id IS NOT NULL (idempotent grant per payment).

**extra_usage_messages** — RLS ON, no client policy
`message_id uuid PK` (= the USER message id; `llm_calls.message_id` carries it),
`user_id uuid NOT NULL → users ON DELETE CASCADE`, `period text NOT NULL CHECK IN
('session','weekly')` (the limit that was used up), `created_at timestamptz NOT NULL default now()`.
Index (user_id, created_at).

**Functions**
- `extra_usage_state(p_user_id uuid) → TABLE(granted_points numeric, remaining_points numeric,
  spent_points numeric, next_expires_at timestamptz, active_grants integer)` — STABLE.
  Spend events = per tagged message, Σ `llm_calls.cost_usd × 100` over its calls with
  `subtype IS DISTINCT FROM 'ocr_extraction'`, at `extra_usage_messages.created_at`.
  Allocation: events in time order; each goes to grants not voided, `granted_at ≤ t <
  expires_at`, with capacity left, earliest `expires_at` first; overflow absorbed. Result over
  grants active NOW (not voided, not expired): granted = Σ points, remaining = Σ (points −
  allocated) ≥ 0, next_expires_at = min expires_at among those with remaining > 0.
  Zero/NULL-safe when the user has no grants (one row of zeros, next_expires_at NULL).
- `grant_extra_usage_for_payment(p_payment_id uuid) → numeric` (points granted; 0 = nothing).
  Applies iff the row is `provider='moyasar'`, `status='paid'`, `billing_term='yearly'`,
  `initiated_by='user'`, plan in (pro, pro_plus, max). Amount = floor(plans.points_weekly / 2).
  Top-up: points = amount − current remaining of the user's ACTIVE `source='yearly_subscription'`
  grants (floor 0). Inserts one grant `expires_at = now() + interval '1 year'`. Idempotent
  (existing grant for that payment → returns its points, no insert). Locks the user's
  subscription row FOR UPDATE to serialise.
- `void_extra_usage_for_payment(p_payment_id uuid) → integer` — sets `voided_at=now(),
  void_reason='refund'` on that payment's unvoided grants. Idempotent.
- `get_user_usage_windows(p_user_id)` — same RETURNS, md5-guarded replace: session SUM, weekly
  SUM, weekly_oldest, monthly SUM and monthly_oldest **exclude calls whose message_id is in
  extra_usage_messages**. The session ANCHOR/tiles and the OCR pages stay unfiltered.

---

## 3. Backend contract

**Checkout** — `POST /payments/checkout` body gains optional `billing_term: "standard"|"yearly"`
(default "standard"; additive, the app never sends it).
- Yearly: plan must be pro/pro_plus/max with a `yearly_checkout_price` row → else 400
  PAYMENT_PLAN_NOT_PURCHASABLE. RPC failure → 503 PAYMENT_PRICING_UNAVAILABLE (never fall back).
- Guards in order: store-managed (existing) → downgrade-by-rank (existing) → NEW yearly-active:
  current sub `billing_term='yearly'`, `source='payment'`, still active, and the request is not a
  yearly purchase of a strictly higher plan → 409 **PAYMENT_YEARLY_ACTIVE**
  «اشتراكك السنوي فعّال. يمكنك الترقية إلى باقة سنوية أعلى، أو التحويل إلى الاشتراك الشهري من إعدادات الحساب ويبدأ التحويل عند التجديد.»
- Credit: `_upgrade_credit` measures the CURRENT term: term length = 365 when the current sub is
  yearly else the plan's duration_days; old price = the funding payment's cash (cash basis) —
  must find the yearly payment. Ceiling/floor unchanged.
- Row stamps for yearly: billing_term, term_days=365, yearly_offer, refund_policy; NO
  promo/batch/intro/seat columns.
- Response adds `billing_term`, `term_days`, `yearly` = null | `{"offer": bool, "list_sar":
  "990.90", "renews_sar": "990.90", "refund_policy": "full_30d"|null}`. Recurring consent
  required (auto-renews); DISCLOSURE_VERSION unchanged — /pay shows amount + cadence.
- `GET /payments/yearly` (authed) → `{"plans": {"pro": {"price_sar","list_sar","offer"}, …},
  "full_refund_available": bool, "extra_points": {"pro":50,"pro_plus":125,"max":250}}`; plans
  missing when not on sale.

**Fulfilment** (`_mark_paid_and_grant`, verify + webhook paths): yearly rows skip every
seat/batch/intro step; `grant_plan` does the term; usage reset + card capture as today; then
`grant_extra_usage_for_payment` (idempotent; failure logged, never fails the grant).
`_revalidate_credited_charge` re-derives yearly prices from `yearly_checkout_price`.

**Refunds**: a `refund_policy='full_30d'` row is refundable for **30 days from paid_at**, at the
**full amount_sar, fee 0.00** — for `initiated_by='user'` rows only while
`yearly_full_refund_available(user, exclude=this row)`; otherwise the standard 24 h + fee rule.
Explicit `amount` always passed to Moyasar. After refund: `revoke_plan_grant` (term-aware) +
`void_extra_usage_for_payment`; the webhook `_mark_refunded` path voids too (idempotent). Make
sure a refunded RENEWAL can never be re-charged by the sweep. `transaction_summary` / history
add `billing_term`, `refund_policy`, and quote fee 0 / full amount / 30-day deadline.

**Renewals** (`renewal_service._renew_one`): `billing_term='yearly'` with no scheduled change →
price = `plans.yearly_price_sar` (list; NULL = off sale → term lapses like an unpriced plan),
row `billing_term='yearly'`, `term_days=365`, `refund_policy='full_30d'`, no seat logic,
`_keep_the_billing_date` uses 365. A scheduled `renewal_billing_term='standard'` → the monthly
path (same plan allowed when the term changes) at the promised monthly price. Renewals never
grant extra usage.

**Subscription settings**: `GET /payments/subscription` adds `billing_term`,
`renewal_billing_term`, and the yearly renewal amount. `POST /subscription/downgrade` accepts
optional `billing_term` target (default "standard"). Yearly subscribers may schedule: same plan
monthly, or a lower plan monthly (promise = today's monthly quote, as now). Monthly subscribers:
unchanged (lower plans only). DELETE clears `renewal_billing_term` too.

**Quota gate** (`shared/quota.check`): after the ord windows are evaluated, if there is a breach
(limit or parallel_reserve) and the effective plan ∈ {pro, pro_plus, max}: read
`extra_usage_state`; remaining > 0 (and ≥ the parallel reserve when k > 0) → ADMIT on extra
(returns the normal gate result plus an extra-usage admission: binding period, remaining,
granted, next_expires_at, the binding window's resets_at). Otherwise raise exactly as today.
An unreadable extra state → the normal block. OCR / web meters unaffected.
`current_usage_report` adds `extra` = null | `{"granted_points", "remaining_points",
"expires_at", "active"}` (`active` = an ord window is at/over its limit AND remaining > 0).

**Message send** (`message_service`): on an extra admission, after the user message is saved,
insert `extra_usage_messages(message_id=user_message_id, user_id, period)` before the pipeline
starts (insert failure → log + continue), log `message.extra_usage`, and emit SSE
**`extra_usage`** `{"period": "session"|"weekly", "remaining_points": number,
"granted_points": number, "expires_at": iso|null, "resets_at": iso|null}`. Check that resumed
runs keep billing to the same tagged message id.

New ErrorCode: `PAYMENT_YEARLY_ACTIVE` (409).

---

## 4. Web contract (rayhanai.com only)

- `lib/pricing.ts`: per paid plan `yearly: {listSar, offerSar, extraPoints}` (display only; the
  server decides the real price). `YEARLY_REFUND_DAYS = 30`. Latin digits only.
- `/pricing` + landing `PricingSection`: a «شهري | سنوي» toggle (default شهري; `?term=yearly`
  opens on سنوي). Yearly view hides Basic; cards show the offer price for the first year with the
  list struck through, «ثم 990.90 ريال سنوياً — يتجدد تلقائياً», a bullet «+ 50 نقطة استخدام
  إضافي صالحة لسنة — تُستخدم عند انتهاء حدّ الـ 5 ساعات أو الحدّ الأسبوعي», and «استرداد كامل
  خلال 30 يوماً». Logged in: `GET /payments/yearly` replaces the offer with the list price once
  used. CTA → `/pay/{plan}?term=yearly`.
- `/pay/[plan]`: reads `term`; sends `billing_term`; the order summary shows the amount, «فترة
  الاشتراك سنة (365 يوماً)», and «يتجدد تلقائياً بعد سنة بـ 990.90 ريال» directly above the
  recurring-consent box (the consent contract: amount + cadence must stay visible there).
  Handles 409 PAYMENT_YEARLY_ACTIVE with the server's Arabic detail.
- `PaymentHistoryDialog`: «اشتراك سنوي» label; full-refund rows show the full amount, no fee
  line, the 30-day deadline.
- Account settings subscription section: «سنوي» + renewal date and amount; plan-change dialog
  offers yearly subscribers «التحويل إلى الشهري عند التجديد» (same + lower plans); monthly
  subscribers get a link to the yearly plans.
- `UsageLimitsDialog`: third bar «الاستخدام الإضافي» (remaining of granted, «صالح حتى …»),
  hidden when `extra` is null.
- Composer notice from the SSE `extra_usage` event and from `usage.extra.active` on load:
  «انتهى حدّ الـ 5 ساعات — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)» / «انتهى الحدّ
  الأسبوعي — …». Contracts in `frontend/lib/contracts` are additive only (the app shares them).

Legal copy (DRAFT, owner approves before launch): `terms-ar.md` §5 yearly clause (term,
auto-renewal at the yearly list price, 30-day full refund on each yearly charge, one full refund
per person for new purchases), `promo-terms-ar.md` yearly offer clause (first year, once per
person per plan, a refund counts as used), extra-usage clause (yearly perk, 1-year validity, no
cash value, used only after limits, voided on refund). `product_docs.pricing` updated at launch.

---

## 5. Out of scope (later)
Buying extra points · yearly in App Store / Google Play · renewal reminder emails (SMTP still
broken) · granting extra usage on renewals.

## 6. Launch order
1. Dry-run 239 + 240 against prod with ROLLBACK → apply → record in schema_migrations.
2. Push backend (off-peak — any backend push kills in-flight searches) → verify health +
   `/openapi.json` has `billing_term`.
3. Launch switch SQL (yearly prices) → verify `GET /payments/yearly`.
4. Frontend deploy → verify /pricing toggle, /pay/pro?term=yearly (no payment).
5. product_docs pricing row. 6. A real yearly purchase + refund smoke (owner's card).

## 7. Open points for the owner
- Year 2: renewals grant no extra usage (per "with each new subscription") — confirm.
- Advertising «استرداد كامل خلال 30 يوماً» on the yearly cards (refund copy has lived only at
  the refund action since 2026-08).
- Legal copy approval.
- 990–1,990 SAR auto-renewal charges go out with NO reminder email (SMTP broken).
