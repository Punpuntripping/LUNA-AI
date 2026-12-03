/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import type { ManagedBy } from "@contracts";

import type { PlanId } from "../catalog";
import { planPurchase, playManagementUrl, type PurchasePlanInput } from "../purchase-plan";
import { googleBasePlanId, googleOptionId, googleSubscriptionId } from "../store-pricing";

import { appleProduct, basePlan, googleOffer, googlePro, offer } from "./fixtures";

function input(over: Partial<PurchasePlanInput>): PurchasePlanInput {
  return {
    store: "apple",
    planId: "pro",
    offer: offer(),
    product: appleProduct(),
    managedBy: null,
    currentPlan: "free",
    ...over,
  };
}

const UNAVAILABLE = { method: "unavailable", message: "هذا العرض غير متاح حالياً، حاول لاحقاً" };

describe("iOS dispatch", () => {
  test("intro and regular → purchaseStoreProduct (no eligibility JWS in v1)", () => {
    assert.deepEqual(planPurchase(input({ offer: offer({ purchase: "intro" }) })), { method: "storeProduct" });
    assert.deepEqual(planPurchase(input({ offer: offer({ purchase: "regular" }) })), { method: "storeProduct" });
  });

  test("promotional → the discount whose identifier === offer_ref (not the reference name)", () => {
    const product = appleProduct({
      discounts: [
        { identifier: "Max Tier 2", price: 1, cycles: 1, periodUnit: "MONTH", periodNumberOfUnits: 1 },
        { identifier: "max_t2_a", price: 189.9, cycles: 3, periodUnit: "MONTH", periodNumberOfUnits: 1 },
      ],
    });
    assert.deepEqual(
      planPurchase(input({ planId: "max", product, offer: offer({ purchase: "promotional", offer_ref: "max_t2_a" }) })),
      { method: "promotional", discountId: "max_t2_a" },
    );
  });

  test("promotional with no matching discount / no offer_ref → Arabic refusal", () => {
    assert.deepEqual(planPurchase(input({ offer: offer({ purchase: "promotional", offer_ref: "max_t2_a" }) })), UNAVAILABLE);
    assert.deepEqual(planPurchase(input({ offer: offer({ purchase: "promotional", offer_ref: null }) })), UNAVAILABLE);
  });

  test("a Google kind on iOS → refused", () => {
    assert.deepEqual(planPurchase(input({ offer: offer({ purchase: "developer_offer", offer_ref: "pro-t1-a" }) })), UNAVAILABLE);
  });

  test("Pro → Max on iOS is an ordinary purchase in the group", () => {
    assert.deepEqual(
      planPurchase(input({ planId: "max", managedBy: "apple", currentPlan: "pro", offer: offer({ product_id: "rayhan_max_monthly" }) })),
      { method: "storeProduct" },
    );
  });
});

describe("Android dispatch", () => {
  const google = (over: Partial<PurchasePlanInput>) => input({ store: "google", product: googlePro(), ...over });

  test("developer_offer → option `monthly:<offer_ref>`; regular → base plan `monthly`", () => {
    assert.deepEqual(
      planPurchase(google({ offer: offer({ product_id: "pro:monthly", purchase: "developer_offer", offer_ref: "pro-t2-a" }) })),
      { method: "subscriptionOption", optionId: "monthly:pro-t2-a", upgradeFrom: null },
    );
    assert.deepEqual(planPurchase(google({ offer: offer({ product_id: "pro:monthly", purchase: "regular" }) })), {
      method: "subscriptionOption",
      optionId: "monthly",
      upgradeFrom: null,
    });
  });

  test("an offer the product lacks, or an Apple kind → refused (never purchaseStoreProduct)", () => {
    assert.deepEqual(
      planPurchase(google({ offer: offer({ product_id: "pro:monthly", purchase: "developer_offer", offer_ref: "pro-t1-b" }) })),
      UNAVAILABLE,
    );
    assert.deepEqual(planPurchase(google({ offer: offer({ product_id: "pro:monthly", purchase: "intro" }) })), UNAVAILABLE);
    assert.deepEqual(
      planPurchase(google({ offer: offer({ product_id: "pro:monthly", purchase: "promotional", offer_ref: "x" }) })),
      UNAVAILABLE,
    );
  });

  test("Pro → Max replaces the Play Pro subscription with CHARGE_PRORATED_PRICE — only when Google bills a running Pro", () => {
    const max = googlePro({ identifier: "max:monthly", subscriptionOptions: [basePlan(289.9), googleOffer("monthly:max-t1-a", 149.9, 4, 289.9)] });
    const buyMax = (managedBy: ManagedBy, currentPlan: string | null, planId: PlanId = "max") =>
      planPurchase(
        google({
          planId,
          product: max,
          managedBy,
          currentPlan,
          offer: offer({ product_id: "max:monthly", purchase: "developer_offer", offer_ref: "max-t1-a" }),
        }),
      );
    assert.deepEqual(buyMax("google", "pro"), { method: "subscriptionOption", optionId: "monthly:max-t1-a", upgradeFrom: "pro" });
    assert.equal((buyMax("moyasar", "pro") as { upgradeFrom: string | null }).upgradeFrom, null);
    assert.equal((buyMax("apple", "pro") as { upgradeFrom: string | null }).upgradeFrom, null);
    assert.equal((buyMax("google", "basic") as { upgradeFrom: string | null }).upgradeFrom, null);
    assert.equal((buyMax(null, "free") as { upgradeFrom: string | null }).upgradeFrom, null);
    // Pro Plus on Play → Max replaces `pro_plus`; Pro → Pro Plus replaces `pro`
    assert.equal((buyMax("google", "pro_plus") as { upgradeFrom: string | null }).upgradeFrom, "pro_plus");
    assert.equal((buyMax("google", "pro", "pro_plus") as { upgradeFrom: string | null }).upgradeFrom, "pro");
    // never a downgrade / the same plan
    assert.equal((buyMax("google", "max", "pro_plus") as { upgradeFrom: string | null }).upgradeFrom, null);
    assert.equal((buyMax("google", "max") as { upgradeFrom: string | null }).upgradeFrom, null);
  });

  test("Basic (one-time) and Test Store products have no options → the product itself, regular only", () => {
    const basic = appleProduct({ identifier: "basic_7d", price: 39.9, subscriptionPeriod: null });
    assert.deepEqual(planPurchase(google({ planId: "basic", product: basic, offer: offer({ product_id: "basic_7d" }) })), {
      method: "storeProduct",
    });
    assert.deepEqual(
      planPurchase(google({ product: basic, offer: offer({ product_id: "basic_7d", purchase: "developer_offer", offer_ref: "x" }) })),
      UNAVAILABLE,
    );
  });

  test("ids: base plan / subscription id / option id", () => {
    assert.equal(googleBasePlanId("pro:monthly"), "monthly");
    assert.equal(googleBasePlanId("pro"), "monthly");
    assert.equal(googleSubscriptionId("pro:monthly"), "pro");
    assert.equal(googleOptionId(offer({ product_id: "max:monthly", purchase: "developer_offer", offer_ref: "max-t2-a" })), "monthly:max-t2-a");
    assert.equal(googleOptionId(offer({ product_id: "max:monthly", purchase: "developer_offer", offer_ref: null })), null);
    assert.equal(googleOptionId(offer({ product_id: "max:monthly", purchase: "regular" })), "monthly");
  });
});

describe("«إدارة الاشتراك» on Android", () => {
  const FALLBACK = "https://play.google.com/store/account/subscriptions?package=com.rayhanai.app";

  test("RevenueCat's managementURL only when it is a Google Play page", () => {
    const play = "https://play.google.com/store/account/subscriptions?sku=pro&package=com.rayhanai.app";
    assert.equal(playManagementUrl(play, FALLBACK), play);
    assert.equal(playManagementUrl("https://rayhanai.com/pricing", FALLBACK), FALLBACK);
    assert.equal(playManagementUrl("https://play.google.com.evil.example/x", FALLBACK), FALLBACK);
    assert.equal(playManagementUrl(null, FALLBACK), FALLBACK);
  });
});
