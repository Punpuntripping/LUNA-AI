import type { AppOffersResponse, AppStore, SubscriptionState } from "@contracts";

import { apiFetch } from "./client";

// /api/v1/payments/* as the app reads it (Phase 4b, plan 08). The app never
// calls checkout, refund or cancel: Apple / Google own those.

/** What this user can buy on this store now. `introEligible` = product ids the
 *  device reports as intro-eligible (iOS only; the backend still decides). */
export function getAppOffers(store: AppStore, introEligible: readonly string[] = []): Promise<AppOffersResponse> {
  const params = new URLSearchParams({ store });
  if (introEligible.length > 0) params.set("intro_eligible", introEligible.join(","));
  return apiFetch<AppOffersResponse>(`/payments/app-offers?${params.toString()}`);
}

/** The running plan, for the settings «الاشتراك» row. */
export function getSubscription(): Promise<SubscriptionState> {
  return apiFetch<SubscriptionState>("/payments/subscription");
}

/** Pull reconcile (plan 08 §2.5): the backend re-reads RevenueCat for this user
 *  and returns the resulting state. Call after a purchase / restore and on launch
 *  while a store plan runs — it works even before webhooks are on. */
export function syncAppPurchases(): Promise<SubscriptionState> {
  return apiFetch<SubscriptionState>("/payments/app-sync", { method: "POST" });
}
