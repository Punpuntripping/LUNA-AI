// In-app purchases (mobile Phase 4b, `.claude/plans/mobile/08_phase4b_build_spec.md`).
// Types only. The backend decides which store offer each plan shows (the live
// store mapping; app offers are uncapped and ignore web seats — plan 08 O7,
// 2026-12-02); the app only shows what these payloads say and reads every
// price from the store. Nothing here ever carries a seat count, a batch id or
// a tier number.

/** Which store a native purchase goes through. */
export type AppStore = "apple" | "google";

/** Who bills the user's running paid plan. `null` = no paid plan is running
 *  (free, an expired term, or a code / marketing / manual grant). A RevenueCat
 *  Test Store plan (dev accounts only) also reads as `null`. */
export type ManagedBy = "moyasar" | "apple" | "google" | null;

/** How the app buys one product:
 *  - `intro`: a plain purchase; the store applies the product's intro offer.
 *  - `promotional`: Apple promotional offer `offer_ref` (signed per purchase).
 *  - `developer_offer`: Google developer-determined offer `offer_ref` on the base plan.
 *  - `regular`: no discount. On Apple the backend only answers `regular` when StoreKit
 *    will not apply an intro either (it answers `intro` whenever Apple would). */
export type AppPurchaseKind = "intro" | "promotional" | "developer_offer" | "regular";

/** One purchasable product for this user, on this store, right now. */
export interface AppStoreOffer {
  /** Store product id to buy. Apple: `rayhan_pro_monthly`, `rayhan_pro_plus_monthly`,
   *  `rayhan_max_monthly`, `rayhan_basic_7d`. Google: `pro:monthly`, `pro_plus:monthly`,
   *  `max:monthly`, `basic_7d`. */
  product_id: string;
  purchase: AppPurchaseKind;
  /** Apple promotional offer identifier, or Google offer id. `null` for intro / regular. */
  offer_ref: string | null;
  /** Apple only: backend-signed compact JWS overriding the store's intro-offer
   *  eligibility (StoreKit `introductoryOfferEligibility(compactJWS:)`). Always `null`
   *  in v1 — react-native-purchases can't pass it (plan 08 §2.4). Reserved. */
  intro_eligibility_jws: string | null;
  /** Discounted months, for copy («لأول شهرين»). `null` for regular. Prices come from the store, never from here. */
  offer_months: number | null;
  /** Show «المقاعد محدودة». Always `false` since plan 08 O7 (app offers are uncapped);
   *  kept for older app builds. */
  limited_seats: boolean;
}

/** `GET /api/v1/payments/app-offers?store=apple|google&intro_eligible=<csv product ids>` (authed).
 *  `intro_eligible` = the products the DEVICE says are intro-eligible (StoreKit /
 *  RevenueCat `checkTrialOrIntroductoryPriceEligibility`); Android sends nothing. */
export interface AppOffersResponse {
  /** Backend kill switch (`APP_IAP_ENABLED`). `false` → the app hides every buy button. */
  enabled: boolean;
  managed_by: ManagedBy;
  /** Running plan id (`pro` / `pro_plus` / `max` / `basic` / …) or `null`. */
  current_plan: string | null;
  /** `null` = not purchasable for this user now (already on it, on a higher plan,
   *  or billed by the OTHER store). */
  pro: AppStoreOffer | null;
  /** Added with plan 08 O7. Optional only because a backend older than that
   *  omits it — read it as `null` when absent. */
  pro_plus?: AppStoreOffer | null;
  max: AppStoreOffer | null;
  basic: AppStoreOffer | null;
  /** `basic_ended`: a Basic term just ended and a discounted offer (intro /
   *  developer_offer) is open → the app shows the paywall once for that term. */
  prompt: "basic_ended" | null;
  /** A Pro / Pro Plus / Max store purchase now would end a running WEB plan; the
   *  unused web value is refunded to the card (plan 07 §1-6). A Basic purchase
   *  stacks and refunds nothing. The paywall says so before a subscription
   *  purchase only. */
  ends_web_plan: boolean;
}

/** How a paid term is billed (`.claude/plans/yearly_and_extra_usage.md`).
 *  `standard` = the plan's own duration (30 days; basic 7); `yearly` = 365
 *  days at the yearly price. Web only — the stores sell nothing yearly, but a
 *  yearly subscriber keeps the same `plan_id`, so the app reads them as usual. */
export type BillingTerm = "standard" | "yearly";

/** A message-only yearly offer («عرض السنة الجديدة», `.claude/plans/new_year_offer.md`
 *  §2): the answer to a yearly checkout that carried `offer: <slug>`.
 *  `ok` = the row is priced at the campaign price (`yearly.offer` true); any
 *  other status = the row is the ordinary yearly checkout and the page says why.
 *  Web only (yearly is web only). Never carries a date or a price. */
export type OfferCampaignStatus =
  | "ok"
  | "ended"
  | "not_started"
  | "not_recipient"
  | "wrong_plan"
  | "used"
  | "not_found"
  | "not_on_sale";

/** `offer_campaign` on the checkout response (ADDITIVE). `title_ar` null when
 *  the slug matched no campaign. */
export interface CheckoutOfferCampaign {
  status: OfferCampaignStatus;
  title_ar: string | null;
}

/** `GET /api/v1/payments/subscription` (and `POST /api/v1/payments/app-sync`, app only) — the existing payload (web settings),
 *  as the app reads it. `managed_by` + `store_billing_issue` are ADDITIVE (Phase 4b);
 *  older backends omit them. `store_billing_issue` = Apple billing retry / Google
 *  account hold: the app points the user to the store's own subscription screen.
 *  `billing_term` / `renewal_billing_term` / `yearly_renewal_price_sar` are ADDITIVE too
 *  (yearly); absent = `standard` / none. `yearly_renewal_price_sar` null on a yearly
 *  term = it does not renew (yearly off sale) — never fill it from a catalog. */
export interface SubscriptionState {
  plan_id: string | null;
  plan_name_ar: string | null;
  expires_at: string | null;
  source: string | null;
  cancellable: boolean;
  renewal_cancelled_at: string | null;
  managed_by?: ManagedBy;
  store_billing_issue?: boolean;
  billing_term?: BillingTerm;
  renewal_billing_term?: BillingTerm | null;
  yearly_renewal_price_sar?: string | null;
  /** 255, ADDITIVE: a plan paid on the web, waiting for the store plan to end.
   *  The app never shows it (no mention of the web inside the app). */
  upcoming_plan?: {
    plan_id: string;
    plan_name_ar: string | null;
    billing_term: BillingTerm;
    starts_at: string;
  } | null;
}

/** Why the paywall opened (analytics + copy). `paid_feature`: a paid-only
 *  feature (writer / sources / PDF-Word) was refused — SSE `paid_feature_gated`,
 *  403 `PAID_PLAN_REQUIRED`, or a locked affordance (owner 2026-11-25). */
export type PaywallReason =
  | "settings"
  | "quota"
  | "parallel_limit"
  | "basic_ended"
  | "pricing_link"
  | "paid_feature";
