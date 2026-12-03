import type { AppOffersResponse, AppStoreOffer } from "@contracts";

import type { StorePricingPhaseShape, StoreProductShape, StoreSubscriptionOptionShape } from "../store-shapes";

// Shared builders for the purchases tests: the store objects as RevenueCat
// 10.16.0 returns them (only the fields the paywall reads), no SDK loaded.

export function offer(over: Partial<AppStoreOffer> = {}): AppStoreOffer {
  return {
    product_id: "rayhan_pro_monthly",
    purchase: "regular",
    offer_ref: null,
    intro_eligibility_jws: null,
    offer_months: null,
    limited_seats: false,
    ...over,
  };
}

export function response(over: Partial<AppOffersResponse> = {}): AppOffersResponse {
  return {
    enabled: true,
    managed_by: null,
    current_plan: "free",
    pro: null,
    pro_plus: null,
    max: null,
    basic: null,
    prompt: null,
    ends_web_plan: false,
    ...over,
  };
}

export function appleProduct(over: Partial<StoreProductShape> = {}): StoreProductShape {
  return {
    identifier: "rayhan_pro_monthly",
    price: 94.9,
    currencyCode: "SAR",
    subscriptionPeriod: "P1M",
    introPrice: null,
    discounts: null,
    subscriptionOptions: null,
    ...over,
  };
}

export function phase(amount: number, cycles: number | null, currency = "SAR"): StorePricingPhaseShape {
  return {
    billingPeriod: { unit: "MONTH", value: 1, iso8601: "P1M" },
    billingCycleCount: cycles,
    price: { amountMicros: Math.round(amount * 1_000_000), currencyCode: currency },
  };
}

export function basePlan(amount: number, id = "monthly"): StoreSubscriptionOptionShape {
  return { id, isBasePlan: true, pricingPhases: [phase(amount, null)], fullPricePhase: phase(amount, null) };
}

export function googleOffer(id: string, amount: number, months: number, full: number): StoreSubscriptionOptionShape {
  return {
    id,
    isBasePlan: false,
    pricingPhases: [phase(amount, months), phase(full, null)],
    fullPricePhase: phase(full, null),
  };
}

/** Play `pro:monthly`: base 94.90 + offer `pro-t2-a` (59.90 × 2). `price` is the
 *  DEFAULT option's (the cheapest offer), exactly the trap the model must avoid. */
export function googlePro(over: Partial<StoreProductShape> = {}): StoreProductShape {
  return {
    identifier: "pro:monthly",
    price: 59.9,
    currencyCode: "SAR",
    subscriptionPeriod: "P1M",
    introPrice: null,
    discounts: null,
    subscriptionOptions: [basePlan(94.9), googleOffer("monthly:pro-t2-a", 59.9, 2, 94.9)],
    ...over,
  };
}

/** Arabic-Indic / extended digits, written as escapes (the lint rule bans the literals). */
export const ARABIC_INDIC = /[٠-٩۰-۹]/;
