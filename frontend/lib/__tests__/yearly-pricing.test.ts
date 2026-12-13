import assert from "node:assert/strict";
import { test } from "node:test";

import {
  OFFER_NOT_AVAILABLE_NOTICE,
  PRICING_PLANS,
  YEARLY_FULL_REFUND_CARD_NOTE,
  YEARLY_PRICING_PLANS,
  YEARLY_REFUND_DAYS,
  billingTermFromSearch,
  checkoutPath,
  checkoutRequestBody,
  findPricingPlan,
  isFullRefundQuote,
  normalizeYearlyPricing,
  offerCampaignView,
  offerSlugFromSearch,
  pricingViewFromSearch,
  pricingViewOf,
  resolveYearlyPricing,
  yearlyCheckoutView,
  yearlyExtraUsageFeature,
} from "../pricing";
import {
  CANCEL_DROPS_TERM_SWITCH,
  isYearlySubscription,
  monthlyOptionLabel,
  pendingTermSwitch,
  pendingTermSwitchPricePhrase,
  pendingTermSwitchSentence,
  readDowngradeOptions,
  scheduleDowngradeBody,
  yearlyNoMethodNote,
  yearlyRetentionOfferSentence,
  yearlyToMonthlyConfirmSentence,
  yearlyToMonthlyPickIntro,
} from "../../components/Settings/plan-change-content";
import type {
  PaymentCheckoutResponse,
  PaymentHistoryItem,
  SubscriptionState,
  YearlyPricingResponse,
} from "../../types";

/**
 * «سنوي» — yearly display data, the per-reader re-pricing, the /pay summary,
 * the full-refund receipt row and the yearly → monthly copy
 * (.claude/plans/yearly_and_extra_usage.md §0 + §3 + §4).
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/yearly-pricing.test.ts
 */

const plan = (id: string) => {
  const p = findPricingPlan(id);
  assert.ok(p, id);
  return p;
};

// ── Catalog ─────────────────────────────────────────────────────────────────

test("yearly is sold for pro / pro_plus / max only, at the owner's prices", () => {
  assert.deepEqual(
    YEARLY_PRICING_PLANS.map((p) => p.id),
    ["pro", "pro_plus", "max"],
  );
  assert.equal(plan("basic").yearly, undefined);
  assert.deepEqual(plan("pro").yearly, {
    listSar: "990.90",
    offerSar: "790.90",
    extraPoints: 100,
  });
  assert.deepEqual(plan("pro_plus").yearly, {
    listSar: "1490.90",
    offerSar: "1290.90",
    extraPoints: 250,
  });
  assert.deepEqual(plan("max").yearly, {
    listSar: "1990.90",
    offerSar: "1790.90",
    extraPoints: 500,
  });
  assert.equal(YEARLY_REFUND_DAYS, 30);
});

test("extra usage = the plan's full weekly points (owner 2026-12-12)", () => {
  for (const p of YEARLY_PRICING_PLANS) {
    const weekly = p.features.find((f) => f.endsWith("نقطة استخدام أسبوعياً"));
    assert.ok(weekly, p.id);
    assert.equal(p.yearly.extraPoints, Number(weekly.split(" ")[0]), p.id);
  }
});

test("?term=yearly opens yearly; anything else is monthly", () => {
  assert.equal(billingTermFromSearch("?term=yearly"), "yearly");
  assert.equal(billingTermFromSearch("?utm=x&term=yearly"), "yearly");
  assert.equal(billingTermFromSearch(""), "standard");
  assert.equal(billingTermFromSearch("?term=YEARLY"), "standard");
  assert.equal(billingTermFromSearch("?term=monthly"), "standard");
});

test("/pricing view: ?term=weekly|yearly open those views; the rest is monthly", () => {
  assert.equal(pricingViewFromSearch("?term=weekly"), "weekly");
  assert.equal(pricingViewFromSearch("?utm=x&term=yearly"), "yearly");
  assert.equal(pricingViewFromSearch(""), "standard");
  assert.equal(pricingViewFromSearch("?term=WEEKLY"), "standard");
  assert.equal(pricingViewFromSearch("?term=monthly"), "standard");
  // Checkout never learns a weekly term: basic is billed "standard".
  assert.equal(billingTermFromSearch("?term=weekly"), "standard");
});

test("«أسبوعي» holds basic alone; «شهري» holds pro / pro_plus / max", () => {
  const byView = (view: string) =>
    PRICING_PLANS.filter((p) => pricingViewOf(p) === view).map((p) => p.id);
  assert.deepEqual(byView("weekly"), ["basic"]);
  assert.deepEqual(byView("standard"), ["pro", "pro_plus", "max"]);
  // «الأكثر شيوعاً» is pro_plus on the monthly and the yearly view alike.
  assert.deepEqual(
    YEARLY_PRICING_PLANS.filter((p) => p.highlighted).map((p) => p.id),
    ["pro_plus"],
  );
});

test("checkout path: monthly unchanged, yearly carries ?term=yearly", () => {
  assert.equal(checkoutPath("pro"), "/pay/pro");
  assert.equal(checkoutPath("pro", "standard"), "/pay/pro");
  assert.equal(checkoutPath("max", "yearly"), "/pay/max?term=yearly");
});

test("the extra-usage bullet reads exactly as §4", () => {
  assert.equal(
    yearlyExtraUsageFeature(plan("pro").yearly?.extraPoints ?? 0),
    "+ 100 نقطة استخدام إضافي صالحة لسنة — تُستخدم عند انتهاء حدّ الـ 5 ساعات أو الحدّ الأسبوعي",
  );
});

// ── «عرض السنة الجديدة» — the checkout request (new_year_offer.md §2) ──────

test("?offer= is read as a slug, or not at all", () => {
  assert.equal(offerSlugFromSearch("?term=yearly&offer=new-year"), "new-year");
  assert.equal(offerSlugFromSearch("?offer=new_year_2027"), "new_year_2027");
  assert.equal(offerSlugFromSearch("?term=yearly"), null);
  assert.equal(offerSlugFromSearch(""), null);
  assert.equal(offerSlugFromSearch("?offer="), null);
  assert.equal(offerSlugFromSearch("?offer=a%20b"), null);
  assert.equal(offerSlugFromSearch("?offer=%00x"), null);
  assert.equal(offerSlugFromSearch(`?offer=${"a".repeat(33)}`), null);
  assert.equal(offerSlugFromSearch(`?offer=${"a".repeat(32)}`), "a".repeat(32));
});

test("checkout body: an ordinary checkout is byte-identical, offer only on yearly", () => {
  assert.equal(JSON.stringify(checkoutRequestBody("pro")), '{"plan_id":"pro"}');
  assert.equal(
    JSON.stringify(checkoutRequestBody("pro", "standard", null)),
    '{"plan_id":"pro"}',
  );
  assert.equal(
    JSON.stringify(checkoutRequestBody("max", "yearly")),
    '{"plan_id":"max","billing_term":"yearly"}',
  );
  assert.equal(
    JSON.stringify(checkoutRequestBody("max", "yearly", null)),
    '{"plan_id":"max","billing_term":"yearly"}',
  );
  assert.equal(
    JSON.stringify(checkoutRequestBody("pro", "yearly", "new-year")),
    '{"plan_id":"pro","billing_term":"yearly","offer":"new-year"}',
  );
  // A monthly checkout never carries an offer.
  assert.equal(
    JSON.stringify(checkoutRequestBody("pro", "standard", "new-year")),
    '{"plan_id":"pro"}',
  );
});

// ── Card resolution ─────────────────────────────────────────────────────────

test("anonymous card: first-year offer, list struck, renewal + refund lines", () => {
  const view = resolveYearlyPricing(plan("pro"));
  assert.ok(view);
  assert.equal(view.price, "790.90");
  assert.equal(view.listPrice, "990.90");
  assert.equal(view.isOffer, true);
  assert.equal(view.available, true);
  assert.equal(
    view.billingNote,
    "سعر العرض للسنة الأولى، ثم 990.90 ريال سنوياً — يتجدد تلقائياً",
  );
  assert.equal(view.refundNote, "استرداد كامل خلال 30 يوماً");
  assert.equal(view.refundNote, YEARLY_FULL_REFUND_CARD_NOTE);
});

test("four-digit yearly prices are grouped, Latin digits", () => {
  const view = resolveYearlyPricing(plan("pro_plus"));
  assert.ok(view);
  assert.equal(view.price, "1,290.90");
  assert.equal(view.listPrice, "1,490.90");
  assert.match(view.billingNote, /ثم 1,490\.90 ريال سنوياً/);
  assert.doesNotMatch(view.billingNote + view.price, /[٠-٩]/);
});

test("basic has no yearly card", () => {
  assert.equal(resolveYearlyPricing(plan("basic")), null);
});

const PERSONAL: YearlyPricingResponse = {
  plans: {
    pro: { price_sar: "990.90", list_sar: "990.90", offer: false },
    pro_plus: { price_sar: "1290.90", list_sar: "1490.90", offer: true },
  },
  full_refund_available: true,
  extra_points: { pro: 100, pro_plus: 250, max: 500 },
};

test("signed in, offer used: the list price alone, no strike-through", () => {
  const view = resolveYearlyPricing(plan("pro"), PERSONAL);
  assert.ok(view);
  assert.equal(view.price, "990.90");
  assert.equal(view.listPrice, null);
  assert.equal(view.isOffer, false);
  assert.equal(view.billingNote, "فترة الاشتراك سنة — يتجدد تلقائياً");
  // Owner 2026-12-09: the full refund is the first-year offer's alone.
  assert.equal(view.refundNote, null);
});

test("signed in, offer unused: the server's numbers", () => {
  const view = resolveYearlyPricing(plan("pro_plus"), PERSONAL);
  assert.ok(view);
  assert.equal(view.price, "1,290.90");
  assert.equal(view.listPrice, "1,490.90");
  assert.equal(view.isOffer, true);
  assert.equal(view.refundNote, YEARLY_FULL_REFUND_CARD_NOTE);
});

test("the receipts note states both yearly refund rules", async () => {
  const { YEARLY_REFUND_POLICY_NOTE } = await import("../pricing");
  assert.equal(
    YEARLY_REFUND_POLICY_NOTE,
    "الدفعات السنوية: استرداد كامل دون أي رسوم خلال 30 يوماً لعرض السنة الأولى، وخلال 30 يوماً لغيرها مع خصم رسوم بوابة الدفع + 0.50 ريال.",
  );
});

test("signed in, plan missing from the payload: not on sale, never discounted", () => {
  const view = resolveYearlyPricing(plan("max"), PERSONAL);
  assert.ok(view);
  assert.equal(view.available, false);
  assert.equal(view.isOffer, false);
  assert.equal(view.listPrice, null);
  assert.equal(view.price, "1,990.90");
});

test("signed in, the one-time full refund already used: no refund line", () => {
  const view = resolveYearlyPricing(plan("pro"), {
    ...PERSONAL,
    full_refund_available: false,
  });
  assert.equal(view?.refundNote, null);
});

test("an 'offer' that is not below the list price is not an offer", () => {
  const view = resolveYearlyPricing(plan("pro"), {
    ...PERSONAL,
    plans: { pro: { price_sar: "990.90", list_sar: "990.90", offer: true } },
  });
  assert.equal(view?.isOffer, false);
  assert.equal(view?.listPrice, null);
});

test("normalizeYearlyPricing drops what it cannot render", () => {
  assert.equal(normalizeYearlyPricing(null), null);
  assert.equal(normalizeYearlyPricing("<html>"), null);
  assert.equal(normalizeYearlyPricing([]), null);
  const n = normalizeYearlyPricing({
    plans: {
      pro: { price_sar: "790.90", list_sar: "990.90", offer: true },
      max: { price_sar: "", list_sar: "1990.90", offer: true },
      pro_plus: { price_sar: "abc", list_sar: "1490.90" },
      junk: 5,
    },
    full_refund_available: "yes",
    extra_points: { pro: 100, max: "500", pro_plus: -1 },
  });
  assert.ok(n);
  assert.deepEqual(Object.keys(n.plans), ["pro"]);
  assert.equal(n.plans.pro.offer, true);
  // Only a literal `true` promises a full refund.
  assert.equal(n.full_refund_available, false);
  assert.deepEqual(n.extra_points, { pro: 100 });
});

// ── /pay ────────────────────────────────────────────────────────────────────

function session(
  over: Partial<PaymentCheckoutResponse> = {},
): PaymentCheckoutResponse {
  return {
    payment_id: "p1",
    amount_halalas: 79090,
    credit_sar: "0.00",
    description: "ريحان — الاحترافية",
    publishable_key: "pk_test",
    callback_url: "https://example.test/pay/callback",
    applepay_enabled: false,
    recurring_disclosure_ar: "التجديد التلقائي مُفعّل على هذه الباقة.",
    requires_recurring_consent: true,
    billing_term: "yearly",
    term_days: 365,
    yearly: {
      offer: true,
      list_sar: "990.90",
      renews_sar: "990.90",
      refund_policy: "full_30d",
    },
    ...over,
  };
}

test("/pay yearly summary: term + renewal lines read exactly as §4", () => {
  const view = yearlyCheckoutView(session());
  assert.ok(view);
  assert.equal(view.termLine, "فترة الاشتراك سنة (365 يوماً)");
  assert.equal(view.renewLine, "يتجدد تلقائياً بعد سنة بـ 990.90 ريال");
  assert.equal(view.offer, true);
  assert.equal(view.offerSar, "790.90");
  assert.equal(view.listSar, "990.90");
  assert.equal(view.headerNote, "اشتراك سنوي · سعر العرض للسنة الأولى");
});

test("/pay yearly: the offer price is amount due + credit (an upgrade)", () => {
  const view = yearlyCheckoutView(
    session({ amount_halalas: 70000, credit_sar: "90.90" }),
  );
  assert.equal(view?.offerSar, "790.90");
});

test("/pay yearly at list price: no offer row, plain header", () => {
  const view = yearlyCheckoutView(
    session({
      amount_halalas: 149090,
      yearly: {
        offer: false,
        list_sar: "1490.90",
        renews_sar: "1490.90",
        refund_policy: null,
      },
    }),
  );
  assert.ok(view);
  assert.equal(view.offer, false);
  assert.equal(view.offerSar, null);
  assert.equal(view.headerNote, "اشتراك سنوي");
  assert.equal(view.renewLine, "يتجدد تلقائياً بعد سنة بـ 1,490.90 ريال");
});

test("/pay yearly: a missing term_days reads as 365", () => {
  assert.equal(
    yearlyCheckoutView(session({ term_days: null }))?.termLine,
    "فترة الاشتراك سنة (365 يوماً)",
  );
});

test("/pay: a monthly row (or an older backend) is never shown as yearly", () => {
  assert.equal(yearlyCheckoutView(null), null);
  assert.equal(
    yearlyCheckoutView(session({ billing_term: "standard", yearly: null })),
    null,
  );
  assert.equal(
    yearlyCheckoutView(session({ billing_term: undefined, yearly: undefined })),
    null,
  );
  assert.equal(yearlyCheckoutView(session({ yearly: null })), null);
});

// ── /pay — «عرض السنة الجديدة» (new_year_offer.md §3.3) ─────────────────────

const NEW_YEAR = "عرض السنة الجديدة";

/** Max at the campaign price 1,690.90 (list 1,990.90). */
function campaignSession(
  over: Partial<PaymentCheckoutResponse> = {},
): PaymentCheckoutResponse {
  return session({
    amount_halalas: 169090,
    yearly: {
      offer: true,
      list_sar: "1990.90",
      renews_sar: "1990.90",
      refund_policy: "full_30d",
    },
    offer_campaign: { status: "ok", title_ar: NEW_YEAR },
    ...over,
  });
}

test("/pay offer ok: the campaign names the header note and the offer row", () => {
  const s = campaignSession();
  assert.deepEqual(offerCampaignView(s), {
    headerNote: "اشتراك سنوي · عرض السنة الجديدة",
    offerPriceLabel: "سعر عرض السنة الجديدة",
    notice: null,
  });
  // Every number and the consent lines are the ordinary yearly view's.
  const view = yearlyCheckoutView(s);
  assert.ok(view);
  assert.equal(view.offerSar, "1,690.90");
  assert.equal(view.listSar, "1,990.90");
  assert.equal(view.renewLine, "يتجدد تلقائياً بعد سنة بـ 1,990.90 ريال");
  assert.equal(view.termLine, "فترة الاشتراك سنة (365 يوماً)");
});

test("/pay offer ok with an upgrade credit: still the campaign's lines", () => {
  const s = campaignSession({ amount_halalas: 158095, credit_sar: "109.95" });
  assert.equal(offerCampaignView(s)?.offerPriceLabel, "سعر عرض السنة الجديدة");
  assert.equal(yearlyCheckoutView(s)?.offerSar, "1,690.90");
});

test("/pay offer ended: a note above the summary, ordinary lines", () => {
  const s = campaignSession({
    amount_halalas: 179090,
    offer_campaign: { status: "ended", title_ar: NEW_YEAR },
  });
  assert.deepEqual(offerCampaignView(s), {
    headerNote: null,
    offerPriceLabel: null,
    notice: "انتهى عرض السنة الجديدة، وهذا سعر الاشتراك السنوي المتاح لك الآن.",
  });
  assert.equal(yearlyCheckoutView(s)?.headerNote, "اشتراك سنوي · سعر العرض للسنة الأولى");
});

test("/pay offer ended with no title: the generic ended note", () => {
  const s = campaignSession({ offer_campaign: { status: "ended", title_ar: null } });
  assert.equal(
    offerCampaignView(s)?.notice,
    "انتهى هذا العرض، وهذا سعر الاشتراك السنوي المتاح لك الآن.",
  );
});

test("/pay offer refused for any other reason: the not-available note", () => {
  const statuses = [
    "not_started",
    "not_recipient",
    "wrong_plan",
    "used",
    "not_found",
    "not_on_sale",
  ] as const;
  for (const status of statuses) {
    for (const title_ar of [NEW_YEAR, null]) {
      const view = offerCampaignView(
        campaignSession({ amount_halalas: 179090, offer_campaign: { status, title_ar } }),
      );
      assert.deepEqual(
        view,
        { headerNote: null, offerPriceLabel: null, notice: OFFER_NOT_AVAILABLE_NOTICE },
        status,
      );
    }
  }
  assert.equal(
    OFFER_NOT_AVAILABLE_NOTICE,
    "هذا العرض غير متاح لحسابك، وهذا سعر الاشتراك السنوي المتاح لك.",
  );
  // A refused offer at the LIST price (first-year offer already used) too.
  const atList = campaignSession({
    amount_halalas: 199090,
    yearly: { offer: false, list_sar: "1990.90", renews_sar: "1990.90", refund_policy: null },
    offer_campaign: { status: "used", title_ar: NEW_YEAR },
  });
  assert.equal(offerCampaignView(atList)?.notice, OFFER_NOT_AVAILABLE_NOTICE);
});

test("/pay without offer_campaign: the page exactly as before", () => {
  assert.equal(offerCampaignView(null), null);
  assert.equal(offerCampaignView(session()), null);
  assert.equal(offerCampaignView(session({ offer_campaign: null })), null);
  assert.equal(offerCampaignView(session({ offer_campaign: undefined })), null);
  // Not a yearly row: the page refuses that row anyway, no offer copy on it.
  assert.equal(
    offerCampaignView(
      campaignSession({ billing_term: "standard", yearly: null }),
    ),
    null,
  );
});

test("/pay offer ok but the row is not priced as an offer: no campaign wording", () => {
  const notOffer = campaignSession({
    amount_halalas: 199090,
    yearly: { offer: false, list_sar: "1990.90", renews_sar: "1990.90", refund_policy: null },
  });
  assert.equal(offerCampaignView(notOffer), null);
  assert.equal(
    offerCampaignView(campaignSession({ offer_campaign: { status: "ok", title_ar: "  " } })),
    null,
  );
});

test("/pay offer copy never states a date", () => {
  const texts = [
    offerCampaignView(campaignSession()),
    offerCampaignView(campaignSession({ offer_campaign: { status: "ended", title_ar: NEW_YEAR } })),
    offerCampaignView(campaignSession({ offer_campaign: { status: "used", title_ar: NEW_YEAR } })),
  ].flatMap((v) => [v?.headerNote, v?.offerPriceLabel, v?.notice]);
  for (const t of texts) {
    if (t) assert.doesNotMatch(t, /\d|يناير|ديسمبر/, t);
  }
});

// ── سجل المدفوعات ───────────────────────────────────────────────────────────

function receipt(over: Partial<PaymentHistoryItem> = {}): PaymentHistoryItem {
  return {
    payment_id: "r1",
    plan_id: "pro",
    amount_sar: "790.90",
    status: "paid",
    created_at: "2026-12-08T10:00:00Z",
    paid_at: "2026-12-08T10:00:00Z",
    refundable: true,
    refund_deadline: "2027-01-07T10:00:00Z",
    refund_quote_fee_sar: "0.00",
    refund_quote_amount_sar: "790.90",
    billing_term: "yearly",
    refund_policy: "full_30d",
    ...over,
  };
}

test("full refund = the server quoted fee 0 and the whole amount back", () => {
  assert.equal(isFullRefundQuote(receipt()), true);
  assert.equal(isFullRefundQuote(receipt({ refund_quote_amount_sar: "790.9" })), true);
  // The loop guard: a full_30d row quoted under the standard rule.
  assert.equal(
    isFullRefundQuote(
      receipt({ refund_quote_fee_sar: "24.55", refund_quote_amount_sar: "766.35" }),
    ),
    false,
  );
  assert.equal(
    isFullRefundQuote(
      receipt({ refund_quote_fee_sar: null, refund_quote_amount_sar: null }),
    ),
    false,
  );
});

// ── «التحويل إلى الشهري عند التجديد» ───────────────────────────────────────

function yearlyMax(over: Partial<SubscriptionState> = {}): SubscriptionState {
  return {
    plan_id: "max",
    plan_name_ar: "القصوى",
    expires_at: "2027-12-08T10:00:00Z",
    source: "payment",
    cancellable: true,
    renewal_cancelled_at: null,
    billing_term: "yearly",
    renewal_billing_term: null,
    downgrade_options: [
      {
        plan_id: "max",
        name_ar: "القصوى",
        price_sar: "219.90",
        promo_price_sar: null,
        promo_months: null,
      },
      {
        plan_id: "pro",
        name_ar: "الاحترافية",
        price_sar: "94.90",
        promo_price_sar: null,
        promo_months: null,
      },
      {
        plan_id: "pro_plus",
        name_ar: "الاحترافية بلس",
        price_sar: "149.90",
        promo_price_sar: null,
        promo_months: null,
      },
    ],
    ...over,
  };
}

test("a yearly subscriber may pick their own plan, monthly; a monthly one may not", () => {
  assert.equal(isYearlySubscription(yearlyMax()), true);
  assert.deepEqual(
    readDowngradeOptions(yearlyMax()).map((o) => o.plan_id),
    ["max", "pro_plus", "pro"],
  );
  assert.deepEqual(
    readDowngradeOptions(yearlyMax({ billing_term: "standard" })).map(
      (o) => o.plan_id,
    ),
    ["pro_plus", "pro"],
  );
  // An older backend (no billing_term) is monthly.
  assert.equal(isYearlySubscription(yearlyMax({ billing_term: undefined })), false);
});

test("the yearly POST names the monthly term; the monthly POST is unchanged", () => {
  const [max] = readDowngradeOptions(yearlyMax());
  assert.deepEqual(scheduleDowngradeBody(max, true), {
    plan_id: "max",
    expected_price_sar: "219.90",
    expected_promo_months: null,
    billing_term: "standard",
  });
  assert.deepEqual(Object.keys(scheduleDowngradeBody(max)).sort(), [
    "expected_price_sar",
    "expected_promo_months",
    "plan_id",
  ]);
});

test("yearly → monthly sentences", () => {
  const [max, proPlus] = readDowngradeOptions(yearlyMax());
  assert.equal(monthlyOptionLabel(max), "باقة القصوى — شهري");
  assert.equal(
    yearlyToMonthlyPickIntro("القصوى", "8 ديسمبر 2027"),
    "اختر الباقة الشهرية التي تنتقل إليها عند التجديد. يبقى اشتراكك السنوي في باقة القصوى كما هو حتى 8 ديسمبر 2027.",
  );
  assert.equal(
    yearlyToMonthlyConfirmSentence("القصوى", "8 ديسمبر 2027", proPlus),
    "يبقى اشتراكك السنوي في باقة القصوى حتى 8 ديسمبر 2027، ثم يتحوّل إلى اشتراك شهري في باقة الاحترافية بلس بسعر 149.90 ريال شهرياً.",
  );
  assert.equal(
    yearlyRetentionOfferSentence(proPlus),
    "بدلاً من الإلغاء، حوّل اشتراكك إلى الشهري في باقة الاحترافية بلس بسعر 149.90 ريال شهرياً.",
  );
  assert.match(yearlyNoMethodNote(null), /يمكنك الاشتراك الشهري بعد انتهاء اشتراكك الحالي\.$/);
  assert.equal(
    CANCEL_DROPS_TERM_SWITCH,
    "إلغاء الاشتراك يلغي أيضاً تحويلك المجدول إلى الاشتراك الشهري.",
  );
});

test("a scheduled switch to monthly: same plan, or the pending lower plan", () => {
  assert.equal(pendingTermSwitch(yearlyMax()), null);
  assert.equal(
    pendingTermSwitch(yearlyMax({ billing_term: "standard", renewal_billing_term: "standard" })),
    null,
  );

  const same = yearlyMax({
    renewal_billing_term: "standard",
    pending_price_sar: "219.90",
  });
  assert.deepEqual(pendingTermSwitch(same), { planId: "max", planName: "القصوى" });
  assert.equal(
    pendingTermSwitchPricePhrase(same, readDowngradeOptions(same)),
    "219.90 ريال شهرياً",
  );

  const lower = yearlyMax({
    renewal_billing_term: "standard",
    pending_plan_id: "pro",
    pending_plan_name_ar: "الاحترافية",
    pending_price_sar: "94.90",
  });
  assert.deepEqual(pendingTermSwitch(lower), {
    planId: "pro",
    planName: "الاحترافية",
  });
  assert.equal(
    pendingTermSwitchSentence("الاحترافية", "8 ديسمبر 2027", "94.90 ريال شهرياً"),
    "سيتحوّل اشتراكك إلى اشتراك شهري في باقة «الاحترافية» عند التجديد في 8 ديسمبر 2027، بسعر 94.90 ريال شهرياً.",
  );
});

test("yearly is public; on sale = the server named a plan for this reader", async () => {
  const { YEARLY_PUBLIC, yearlyOnSale } = await import("../pricing");
  assert.equal(YEARLY_PUBLIC, true);
  assert.equal(yearlyOnSale(null), false);
  assert.equal(yearlyOnSale(undefined), false);
  assert.equal(
    yearlyOnSale({ plans: {}, full_refund_available: true, extra_points: {} }),
    false,
  );
  assert.equal(
    yearlyOnSale({
      plans: { pro: { price_sar: "790.90", list_sar: "990.90", offer: true } },
      full_refund_available: true,
      extra_points: { pro: 100 },
    }),
    true,
  );
});

