import { router, type Href } from "expo-router";

import { useSession } from "@/auth/session-store";
import { modalCoordinator } from "@/lib/modal-coordinator";
import { isIapEntryVisible } from "@/purchases/entry";
import { PAYWALL_PATH } from "@/purchases/open-paywall";
import { hasPaidFeatures, type PaidFeature } from "@/purchases/paid-features";
import { showToast } from "@/stores/toast";

// The RN half of the paid-only features (rules + words: src/purchases/paid-features.ts).

/** The web's `usePaidFeatures()` — `/auth/me` `paid_features`, unknown = allowed. */
export function usePaidFeatures(): boolean {
  return useSession((s) => hasPaidFeatures(s.user));
}

/**
 * The paywall opened BY a paid-only feature — the web's `QuotaUpgradeDialog
 * paidFeature`: PaywallView reads `feature` and heads the plans with that
 * feature's copy. Callers check purchase entry points first (store rules).
 */
export function openPaidFeaturePaywall(feature: PaidFeature): void {
  router.push({ pathname: PAYWALL_PATH, params: { reason: "paid_feature", feature } } as unknown as Href);
}

/**
 * A locked affordance was tapped, or the server refused (403
 * `PAID_PLAN_REQUIRED`): the plans for `feature` once any closing sheet has
 * settled — or, while the app sells nothing (`isIapEntryVisible()` false),
 * `fallback` (Arabic) as a toast and no purchase route at all.
 */
export function showPaidFeatureWall(feature: PaidFeature, fallback: string): void {
  if (!isIapEntryVisible()) {
    showToast(fallback);
    return;
  }
  modalCoordinator.whenSettled(() => {
    if (isIapEntryVisible()) openPaidFeaturePaywall(feature);
  });
}

/** A 403 `PAID_PLAN_REQUIRED` means `/auth/me` was stale (the plan ended):
 *  re-read it so the locks and the references cache key follow. */
export function syncPaidFeatures(): void {
  useSession
    .getState()
    .refreshUser()
    .catch(() => undefined);
}
