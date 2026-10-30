import type { AppOffersResponse, AppStore } from "@contracts";
import { Platform } from "react-native";
import type { PurchasesStoreProduct } from "react-native-purchases";

import { getAppOffers } from "@/api/payments";

import { APPLE_SUBSCRIPTION_PRODUCT_IDS } from "./catalog";
import { introEligibleIds, productQueries } from "./paywall-model";
import { purchasesApi, type PurchasesApi } from "./sdk";
import type { StoreProductShape } from "./store-shapes";

// Loading the paywall (plan 08 §4.1 P3): the device's intro eligibility (iOS)
// → `GET /payments/app-offers` (the backend picks each plan's offer) → the
// store products those offers name. The view-model is built from this in
// `paywall-model.ts` (pure).

/** Compile-time proof that the SDK's product is readable as the pure shape. */
type AssertShape<T extends StoreProductShape> = T;
export type SdkProduct = AssertShape<PurchasesStoreProduct>;

/** The store this device buys through. */
export const DEVICE_STORE: AppStore = Platform.OS === "ios" ? "apple" : "google";

export interface PaywallData {
  store: AppStore;
  response: AppOffersResponse;
  /** By `identifier` (Apple product id, Google `sub:basePlan`, one-time id). */
  products: ReadonlyMap<string, SdkProduct>;
}

/** `unavailable` = the SDK is not usable on this install (no native module / key). */
export type PaywallLoad = { kind: "unavailable" } | { kind: "loaded"; data: PaywallData };

/** iOS: the subscription products StoreKit says this Apple ID may still get an
 *  intro offer on. A failed check sends none — the backend then quotes without intro. */
async function deviceIntroEligible(P: PurchasesApi): Promise<string[]> {
  try {
    const result = await P.checkTrialOrIntroductoryPriceEligibility([...APPLE_SUBSCRIPTION_PRODUCT_IDS]);
    return introEligibleIds(result, P.INTRO_ELIGIBILITY_STATUS.INTRO_ELIGIBILITY_STATUS_ELIGIBLE);
  } catch {
    return [];
  }
}

async function fetchProducts(
  P: PurchasesApi,
  store: AppStore,
  response: AppOffersResponse,
): Promise<Map<string, SdkProduct>> {
  const { subscriptions, oneTime } = productQueries(store, response);
  const none: PurchasesStoreProduct[] = [];
  const [subs, once] = await Promise.all([
    subscriptions.length > 0 ? P.getProducts(subscriptions, P.PRODUCT_CATEGORY.SUBSCRIPTION) : none,
    oneTime.length > 0 ? P.getProducts(oneTime, P.PRODUCT_CATEGORY.NON_SUBSCRIPTION) : none,
  ]);
  const products = new Map<string, SdkProduct>();
  for (const p of [...subs, ...once]) {
    if (!products.has(p.identifier)) products.set(p.identifier, p);
  }
  return products;
}

export async function loadPaywall(): Promise<PaywallLoad> {
  const P = purchasesApi();
  if (!P) return { kind: "unavailable" };
  const store = DEVICE_STORE;
  const eligible = store === "apple" ? await deviceIntroEligible(P) : [];
  const response = await getAppOffers(store, eligible);
  const products = response.enabled === true ? await fetchProducts(P, store, response) : new Map<string, SdkProduct>();
  return { kind: "loaded", data: { store, response, products } };
}
