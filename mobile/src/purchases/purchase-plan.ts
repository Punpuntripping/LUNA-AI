import type { AppStore, AppStoreOffer, ManagedBy } from "@contracts";

import { PAYWALL_COPY, type PlanId } from "./catalog";
import {
  findAppleDiscount,
  findGoogleOption,
  googleOptionId,
  googleSubscriptionId,
  hasNoGoogleOptions,
} from "./store-pricing";
import type { StoreProductShape } from "./store-shapes";

// Which SDK call buys an offer (plan 08 §4.1 P5), pure — `purchase.ts` runs it.
//
//   iOS  intro / regular → purchaseStoreProduct (no eligibility JWS in v1, §2.4)
//   iOS  promotional     → the product discount whose identifier === offer_ref
//                          → getPromotionalOffer → purchaseDiscountedProduct
//   Android developer_offer / regular → purchaseSubscriptionOption with the
//                          option `monthly:<offer_ref>` / `monthly` — never
//                          purchaseStoreProduct, which auto-picks an offer
//   Android Pro → Max    → + product change from Pro, CHARGE_PRORATED_PRICE
//   Basic                → the one-time product (purchaseStoreProduct)
//
// An offer the store product does not carry is refused with an Arabic message:
// never a silent fallback to another price.

/** The Google Pro subscription a Max purchase replaces (`pro:monthly` → `pro`). */
export const GOOGLE_PRO_PRODUCT_ID = "pro:monthly";

export type PurchasePlan =
  | { method: "storeProduct" }
  | { method: "promotional"; discountId: string }
  | {
      method: "subscriptionOption";
      optionId: string;
      /** Google subscription id being replaced (Pro → Max), else null. */
      upgradeFrom: string | null;
    }
  | { method: "unavailable"; message: string };

export interface PurchasePlanInput {
  store: AppStore;
  planId: PlanId;
  offer: AppStoreOffer;
  product: StoreProductShape;
  /** `AppOffersResponse.managed_by` / `current_plan` at the time of the tap. */
  managedBy: ManagedBy;
  currentPlan: string | null;
}

const UNAVAILABLE: PurchasePlan = { method: "unavailable", message: PAYWALL_COPY.offerUnavailable };

function applePlan({ offer, product }: PurchasePlanInput): PurchasePlan {
  switch (offer.purchase) {
    case "intro":
    case "regular":
      return { method: "storeProduct" };
    case "promotional": {
      const discount = findAppleDiscount(product, offer.offer_ref);
      return discount ? { method: "promotional", discountId: discount.identifier } : UNAVAILABLE;
    }
    default:
      return UNAVAILABLE;
  }
}

/**
 * Pro → Max on Google replaces the running Pro subscription. The SDK wants the
 * subscription id WITHOUT the base plan: purchases-android strips `:monthly`
 * itself ("Using incorrect oldProductId … The productId should not contain the
 * basePlanId"), so `pro` is the documented form. Only when Google bills the
 * user's running Pro — a web or Apple Pro has nothing on Play to replace.
 */
function googleUpgradeFrom({ planId, managedBy, currentPlan }: PurchasePlanInput): string | null {
  return planId === "max" && managedBy === "google" && currentPlan === "pro"
    ? googleSubscriptionId(GOOGLE_PRO_PRODUCT_ID)
    : null;
}

function googlePlan(input: PurchasePlanInput): PurchasePlan {
  const { offer, product } = input;
  if (offer.purchase !== "regular" && offer.purchase !== "developer_offer") return UNAVAILABLE;
  // Basic (one-time) or a Test Store product: no subscription options, so no
  // offer the SDK could auto-pick — the product itself is the purchase.
  if (hasNoGoogleOptions(product)) return offer.purchase === "regular" ? { method: "storeProduct" } : UNAVAILABLE;
  const optionId = googleOptionId(offer);
  if (!optionId || !findGoogleOption(product, optionId)) return UNAVAILABLE;
  return { method: "subscriptionOption", optionId, upgradeFrom: googleUpgradeFrom(input) };
}

export function planPurchase(input: PurchasePlanInput): PurchasePlan {
  return input.store === "apple" ? applePlan(input) : googlePlan(input);
}

/** «إدارة الاشتراك» on Android: RevenueCat's `managementURL` only when it is a
 *  Google Play page — anything else (a web billing page) falls back to Play's
 *  own subscriptions screen. Never a link to web checkout (mobile/CLAUDE.md rule 8). */
export function playManagementUrl(managementUrl: string | null | undefined, fallback: string): string {
  const url = (managementUrl ?? "").trim();
  return /^https:\/\/play\.google\.com\//i.test(url) ? url : fallback;
}
