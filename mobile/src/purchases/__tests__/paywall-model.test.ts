/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { offerSpan, PAYWALL_COPY, parsePaywallReason, promoMonthsPhrase } from "../catalog";
import {
  buildPaywallModel,
  DISABLED_PAYWALL,
  endsWebPlanFor,
  introEligibleIds,
  productQueries,
  type PaywallInput,
  type PlanCard,
} from "../paywall-model";
import {
  cadenceLabel,
  everyPhrase,
  formatAmount,
  formatMoney,
  lengthPhrase,
  parseIsoPeriod,
} from "../store-pricing";
import type { StoreProductShape } from "../store-shapes";

import { appleProduct, ARABIC_INDIC, googleOffer, googlePro, basePlan, offer, response } from "./fixtures";

function model(input: Partial<Omit<PaywallInput, "products">> & { products?: StoreProductShape[] }) {
  const products = new Map((input.products ?? []).map((p) => [p.identifier, p] as const));
  return buildPaywallModel({ store: input.store ?? "apple", response: input.response ?? response(), products });
}

function card(m: ReturnType<typeof model>, planId: string): PlanCard {
  const found = m.cards.find((c) => c.planId === planId);
  assert.ok(found, `card ${planId} missing`);
  return found;
}

const INTRO_2M = { price: 59.9, cycles: 2, periodUnit: "MONTH", periodNumberOfUnits: 1 };

describe("Apple offers → cards", () => {
  test("intro (pay as you go, 2 months): billed price big, regular struck, months copy, disclosure", () => {
    // The O7 catalog (2026-12-02): Apple's .99 points, uncapped (no seats line).
    const m = model({
      response: response({
        pro: offer({ purchase: "intro", offer_months: 2 }),
      }),
      products: [appleProduct({ price: 94.99, introPrice: { ...INTRO_2M, price: 59.99 } })],
    });
    const pro = card(m, "pro");
    assert.equal(pro.status, "buy");
    assert.deepEqual(pro.price, { amount: "59.99", currency: "ريال", regularAmount: "94.99", cadence: "شهرياً" });
    assert.equal(pro.billingNote, "فترة الاشتراك شهر واحد · سعر العرض لأول شهرين، ثم يعود إلى السعر المعتاد");
    assert.equal(pro.limitedSeats, false);
    assert.equal(pro.schedule, "59.99 ريال لأول شهرين، ثم 94.99 ريال شهرياً");
    assert.ok(pro.renewal?.startsWith("يتجدد الاشتراك تلقائياً كل شهر بسعر 94.99 ريال"));
    assert.match(pro.renewal ?? "", /24 ساعة/);
    assert.match(pro.renewal ?? "", /App Store/);
    assert.equal(m.campaignVisible, false);
    assert.equal(m.allSar, true);
  });

  test("four plans in the web's order, each with its store intro", () => {
    const m = model({
      response: response({
        basic: offer({ product_id: "rayhan_basic_7d" }),
        pro: offer({ purchase: "intro", offer_months: 2 }),
        pro_plus: offer({ product_id: "rayhan_pro_plus_monthly", purchase: "intro", offer_months: 2 }),
        max: offer({ product_id: "rayhan_max_monthly", purchase: "intro", offer_months: 2 }),
      }),
      products: [
        appleProduct({ identifier: "rayhan_basic_7d", price: 39.99, subscriptionPeriod: null }),
        appleProduct({ price: 94.99, introPrice: { ...INTRO_2M, price: 59.99 } }),
        appleProduct({ identifier: "rayhan_pro_plus_monthly", price: 149.99, introPrice: { ...INTRO_2M, price: 99.99 } }),
        appleProduct({ identifier: "rayhan_max_monthly", price: 219.99, introPrice: { ...INTRO_2M, price: 169.99 } }),
      ],
    });
    assert.deepEqual(
      m.cards.map((c) => [c.planId, c.status, c.price?.amount, c.price?.regularAmount]),
      [
        ["basic", "buy", "39.99", null],
        ["pro", "buy", "59.99", "94.99"],
        ["pro_plus", "buy", "99.99", "149.99"],
        ["max", "buy", "169.99", "219.99"],
      ],
    );
    assert.equal(card(m, "pro_plus").copy.nameAr, "الاحترافية بلس");
    assert.equal(card(m, "pro_plus").schedule, "99.99 ريال لأول شهرين، ثم 149.99 ريال شهرياً");
    assert.equal(m.campaignVisible, false);
  });

  test("a backend older than O7 (no `pro_plus` key) → no Pro Plus card, nothing breaks", () => {
    const old = response({ pro: offer() }) as Partial<ReturnType<typeof response>>;
    delete old.pro_plus;
    const m = model({ response: old as ReturnType<typeof response>, products: [appleProduct()] });
    assert.deepEqual(m.cards.map((c) => c.planId), ["pro"]);
  });

  test("intro the store does not carry → the regular price, no strike, no seats line", () => {
    const m = model({
      response: response({ pro: offer({ purchase: "intro", offer_months: 2, limited_seats: true }) }),
      products: [appleProduct()],
    });
    const pro = card(m, "pro");
    assert.deepEqual(pro.price, { amount: "94.90", currency: "ريال", regularAmount: null, cadence: "شهرياً" });
    assert.equal(pro.billingNote, "فترة الاشتراك شهر واحد");
    assert.equal(pro.limitedSeats, false);
    assert.equal(pro.schedule, null);
    assert.equal(m.campaignVisible, false);
  });

  test("promotional: the discount whose identifier === offer_ref, one month → «للشهر الأول»", () => {
    const m = model({
      response: response({
        pro: offer({
          product_id: "rayhan_pro_monthly",
          purchase: "promotional",
          offer_ref: "pro_t2_a",
          offer_months: 1,
        }),
      }),
      products: [
        appleProduct({
          identifier: "rayhan_pro_monthly",
          discounts: [
            { identifier: "Pro Tier 2 A", price: 9.9, cycles: 1, periodUnit: "MONTH", periodNumberOfUnits: 1 },
            { identifier: "pro_t2_a", price: 19.9, cycles: 1, periodUnit: "MONTH", periodNumberOfUnits: 1 },
          ],
        }),
      ],
    });
    const pro = card(m, "pro");
    assert.equal(pro.price?.amount, "19.90");
    assert.equal(pro.price?.regularAmount, "94.90");
    assert.equal(pro.schedule, "19.90 ريال للشهر الأول، ثم 94.90 ريال شهرياً");
    assert.match(pro.billingNote ?? "", /سعر العرض للشهر الأول/);
  });

  test("promotional the product lacks → unavailable with an Arabic note, never another price", () => {
    const m = model({
      response: response({ pro: offer({ purchase: "promotional", offer_ref: "pro_t2_a", offer_months: 2 }) }),
      products: [appleProduct({ discounts: [{ identifier: "other", price: 1, cycles: 1, periodUnit: "MONTH", periodNumberOfUnits: 1 }] })],
    });
    const pro = card(m, "pro");
    assert.equal(pro.status, "unavailable");
    assert.equal(pro.price, null);
    assert.equal(pro.unavailableNote, PAYWALL_COPY.offerUnavailable);
  });

  test("pay up front (one charge for 2 months) → the cadence is the span, not «شهرياً»", () => {
    const m = model({
      response: response({ pro: offer({ purchase: "intro", offer_months: 2 }) }),
      products: [appleProduct({ introPrice: { price: 119.8, cycles: 1, periodUnit: "MONTH", periodNumberOfUnits: 2 } })],
    });
    const pro = card(m, "pro");
    assert.equal(pro.price?.amount, "119.80");
    assert.equal(pro.price?.cadence, "لأول شهرين");
    // Struck: two regular months (189.80), not one — the strike compares like with like.
    assert.equal(pro.price?.regularAmount, "189.80");
    assert.equal(pro.schedule, "119.80 ريال لأول شهرين، ثم 94.90 ريال شهرياً");
  });

  test("store months win; offer_months is the fallback when the store's period is not in months", () => {
    const m = model({
      response: response({ pro: offer({ purchase: "intro", offer_months: 3 }) }),
      products: [appleProduct({ introPrice: { price: 9.9, cycles: 4, periodUnit: "WEEK", periodNumberOfUnits: 1 } })],
    });
    assert.match(card(m, "pro").billingNote ?? "", /لأول 3 أشهر/);
  });

  test("developer_offer on Apple is not an Apple offer → unavailable", () => {
    const m = model({
      response: response({ pro: offer({ purchase: "developer_offer", offer_ref: "pro-t1-a" }) }),
      products: [appleProduct()],
    });
    assert.equal(card(m, "pro").status, "unavailable");
  });
});

describe("Google offers → cards", () => {
  test("developer offer: the offer's first phase is billed, the base plan is the regular price", () => {
    const m = model({
      store: "google",
      response: response({
        pro: offer({ product_id: "pro:monthly", purchase: "developer_offer", offer_ref: "pro-t2-a", offer_months: 2, limited_seats: true }),
      }),
      products: [googlePro()],
    });
    const pro = card(m, "pro");
    assert.deepEqual(pro.price, { amount: "59.90", currency: "ريال", regularAmount: "94.90", cadence: "شهرياً" });
    assert.equal(pro.schedule, "59.90 ريال لأول شهرين، ثم 94.90 ريال شهرياً");
    assert.equal(pro.limitedSeats, true);
    assert.match(pro.renewal ?? "", /Google Play/);
    assert.doesNotMatch(pro.renewal ?? "", /24 ساعة|App Store/);
  });

  test("regular: the base plan's full price — never product.price (the default option may be an offer)", () => {
    const m = model({
      store: "google",
      response: response({ pro: offer({ product_id: "pro:monthly", purchase: "regular" }) }),
      products: [googlePro()],
    });
    assert.deepEqual(card(m, "pro").price, { amount: "94.90", currency: "ريال", regularAmount: null, cadence: "شهرياً" });
  });

  test("developer offer the product lacks → unavailable", () => {
    const m = model({
      store: "google",
      response: response({ max: offer({ product_id: "max:monthly", purchase: "developer_offer", offer_ref: "max-t9-z" }) }),
      products: [googlePro({ identifier: "max:monthly", subscriptionOptions: [basePlan(289.9), googleOffer("monthly:max-t1-a", 149.9, 4, 289.9)] })],
    });
    assert.equal(card(m, "max").status, "unavailable");
  });

  test("Basic (one-time, no options) → its one price, «لمدة 7 أيام», no renewal line", () => {
    const m = model({
      store: "google",
      response: response({ basic: offer({ product_id: "basic_7d", purchase: "regular" }) }),
      products: [appleProduct({ identifier: "basic_7d", price: 39.9, subscriptionPeriod: null })],
    });
    const basic = card(m, "basic");
    assert.deepEqual(basic.price, { amount: "39.90", currency: "ريال", regularAmount: null, cadence: "لمدة 7 أيام" });
    assert.equal(basic.billingNote, "ادفع مرة واحدة — بدون تجديد تلقائي");
    assert.equal(basic.renewal, null);
    assert.equal(basic.schedule, null);
  });
});

describe("paywall states", () => {
  test("enabled:false → disabled, no cards, the Arabic line", () => {
    const m = model({ response: response({ enabled: false, pro: offer() }), products: [appleProduct()] });
    assert.equal(m, DISABLED_PAYWALL);
    assert.equal(m.state, "disabled");
    assert.equal(m.message, "الاشتراك من التطبيق غير متاح حالياً");
    assert.equal(m.cards.length, 0);
  });

  test("null plans: the running plan keeps a «باقتك الحالية» card, lower plans are left out, web order", () => {
    const m = model({
      response: response({
        current_plan: "pro",
        managed_by: "apple",
        max: offer({ product_id: "rayhan_max_monthly" }),
      }),
      products: [appleProduct({ identifier: "rayhan_max_monthly", price: 289.9 })],
    });
    assert.deepEqual(
      m.cards.map((c) => [c.planId, c.status]),
      [
        ["pro", "current"],
        ["max", "buy"],
      ],
    );
    assert.equal(card(m, "pro").price, null);
    assert.equal(m.managedNotice, null);
  });

  test("web subscriber: «اشتراكك مُدار من موقع ريحان», plans still buyable, ends_web_plan confirm", () => {
    const m = model({
      response: response({ managed_by: "moyasar", current_plan: "pro", ends_web_plan: true, max: offer({ product_id: "rayhan_max_monthly" }) }),
      products: [appleProduct({ identifier: "rayhan_max_monthly", price: 289.9 })],
    });
    assert.equal(m.managedNotice, "اشتراكك مُدار من موقع ريحان");
    assert.equal(m.endsWebPlan, true);
    assert.equal(card(m, "max").status, "buy");
  });

  test("web subscriber who can only buy Basic: no ends-web-plan notice (Basic stacks, no refund)", () => {
    const m = model({
      response: response({
        managed_by: "moyasar",
        current_plan: "basic",
        ends_web_plan: true,
        basic: offer({ product_id: "rayhan_basic_7d", offer_months: null, limited_seats: false }),
      }),
      products: [appleProduct({ identifier: "rayhan_basic_7d", price: 39.9 })],
    });
    assert.equal(card(m, "basic").status, "buy");
    assert.equal(m.endsWebPlan, false);
    assert.equal(endsWebPlanFor("basic"), false);
    assert.equal(endsWebPlanFor("max"), true);
  });

  test("billed by the other store: the line, nothing to buy", () => {
    const m = model({ response: response({ managed_by: "google", current_plan: "pro" }) });
    assert.equal(m.managedNotice, "اشتراكك يُدار من Google Play");
    assert.deepEqual(
      m.cards.map((c) => c.status),
      ["current"],
    );
    assert.equal(m.endsWebPlan, false);
    assert.equal(m.message, null);
  });

  test("nothing purchasable and nothing running → «لا توجد باقات…»", () => {
    const m = model({ response: response() });
    assert.equal(m.message, PAYWALL_COPY.noPlans);
  });

  test("the store has no such product → unavailable card", () => {
    const m = model({ response: response({ pro: offer() }), products: [] });
    assert.equal(card(m, "pro").unavailableNote, PAYWALL_COPY.productUnavailable);
  });

  test("another storefront currency → its ISO code, no «بالريال السعودي» line", () => {
    const m = model({ response: response({ pro: offer() }), products: [appleProduct({ price: 34.99, currencyCode: "AED" })] });
    assert.equal(card(m, "pro").price?.currency, "AED");
    assert.equal(m.allSar, false);
  });

  test("Latin digits everywhere in the model", () => {
    const m = model({
      response: response({
        basic: offer({ product_id: "rayhan_basic_7d" }),
        pro: offer({ purchase: "intro", offer_months: 2 }),
        pro_plus: offer({ product_id: "rayhan_pro_plus_monthly", purchase: "intro", offer_months: 2 }),
        max: offer({ product_id: "rayhan_max_monthly", purchase: "promotional", offer_ref: "max_t2_c", offer_months: 4 }),
      }),
      products: [
        appleProduct({ identifier: "rayhan_basic_7d", price: 39.9, subscriptionPeriod: null }),
        appleProduct({ introPrice: INTRO_2M }),
        appleProduct({ identifier: "rayhan_pro_plus_monthly", price: 149.99, introPrice: { ...INTRO_2M, price: 99.99 } }),
        appleProduct({
          identifier: "rayhan_max_monthly",
          price: 289.9,
          discounts: [{ identifier: "max_t2_c", price: 149.9, cycles: 4, periodUnit: "MONTH", periodNumberOfUnits: 1 }],
        }),
      ],
    });
    assert.equal(m.cards.length, 4);
    assert.doesNotMatch(JSON.stringify(m), ARABIC_INDIC);
    assert.equal(card(m, "max").schedule, "149.90 ريال لأول 4 أشهر، ثم 289.90 ريال شهرياً");
  });
});

describe("copy helpers", () => {
  test("months copy: «للشهر الأول» / «لأول شهرين» / «لأول n أشهر» / «لأول n شهراً»", () => {
    assert.equal(offerSpan(1), "للشهر الأول");
    assert.equal(offerSpan(2), "لأول شهرين");
    assert.equal(offerSpan(3), "لأول 3 أشهر");
    assert.equal(offerSpan(10), "لأول 10 أشهر");
    assert.equal(offerSpan(11), "لأول 11 شهراً");
    assert.equal(promoMonthsPhrase(1), "لأول شهر");
  });

  test("periods: ISO parse, cadence, renewal and length phrases", () => {
    assert.deepEqual(parseIsoPeriod("P1M"), { unit: "month", count: 1 });
    assert.deepEqual(parseIsoPeriod("p7d"), { unit: "day", count: 7 });
    assert.equal(parseIsoPeriod("P1M2D"), null);
    assert.equal(parseIsoPeriod(null), null);
    assert.equal(cadenceLabel({ unit: "month", count: 1 }), "شهرياً");
    assert.equal(cadenceLabel({ unit: "week", count: 1 }), "أسبوعياً");
    assert.equal(everyPhrase({ unit: "month", count: 1 }), "كل شهر");
    assert.equal(everyPhrase({ unit: "month", count: 2 }), "كل شهرين");
    assert.equal(everyPhrase({ unit: "day", count: 30 }), "كل 30 يوماً");
    assert.equal(lengthPhrase({ unit: "month", count: 1 }), "شهر واحد");
    assert.equal(lengthPhrase({ unit: "day", count: 7 }), "7 أيام");
  });

  test("amounts: the currency's own decimals, Latin digits, «ريال» for SAR", () => {
    assert.equal(formatAmount({ amount: 94.9, currency: "SAR" }), "94.90");
    assert.equal(formatAmount({ amount: 1234.5, currency: "SAR" }), "1,234.50");
    assert.equal(formatAmount({ amount: 12.5, currency: "KWD" }), "12.500");
    assert.equal(formatAmount({ amount: 500, currency: "JPY" }), "500");
    assert.equal(formatMoney({ amount: 19.9, currency: "sar" }), "19.90 ريال");
  });

  test("intro eligibility: only ELIGIBLE (unknown / ineligible are not sent)", () => {
    const ids = introEligibleIds(
      {
        rayhan_pro_monthly: { status: 2 },
        rayhan_pro_plus_monthly: { status: 0 },
        rayhan_max_monthly: { status: 1 },
      },
      2,
    );
    assert.deepEqual(ids, ["rayhan_pro_monthly"]);
  });

  test("product queries: Google subscriptions by `sub:base` and `sub`; Basic as one-time", () => {
    const r = response({
      pro: offer({ product_id: "pro:monthly", purchase: "developer_offer", offer_ref: "pro-t2-a" }),
      pro_plus: offer({ product_id: "pro_plus:monthly", purchase: "developer_offer", offer_ref: "pro-plus-t1-a" }),
      max: offer({ product_id: "max:monthly" }),
      basic: offer({ product_id: "basic_7d" }),
    });
    assert.deepEqual(productQueries("google", r), {
      subscriptions: ["pro:monthly", "pro", "pro_plus:monthly", "pro_plus", "max:monthly", "max"],
      oneTime: ["basic_7d"],
    });
    assert.deepEqual(productQueries("apple", response({ pro: offer() })), {
      subscriptions: ["rayhan_pro_monthly"],
      oneTime: [],
    });
  });

  test("paywall reason param", () => {
    assert.equal(parsePaywallReason("quota"), "quota");
    assert.equal(parsePaywallReason(["basic_ended", "x"]), "basic_ended");
    assert.equal(parsePaywallReason("evil"), null);
    assert.equal(parsePaywallReason(undefined), null);
  });
});
