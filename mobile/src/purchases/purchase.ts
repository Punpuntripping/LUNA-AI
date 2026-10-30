import type { AppOffersResponse, AppStore, AppStoreOffer, SubscriptionState } from "@contracts";
import { Linking, Platform } from "react-native";
import type { CustomerInfo } from "react-native-purchases";

import { getSubscription, syncAppPurchases } from "@/api/payments";
import { useSession } from "@/auth/session-store";
import { APPLE_MANAGE_URL, GOOGLE_MANAGE_URL } from "@/components/subscription/subscription-model";
import { subscriptionKeys } from "@/components/subscription/use-subscription";
import { queryClient } from "@/lib/query-client";

import { waitForActivation } from "./activation";
import { PAYWALL_COPY, type PlanId } from "./catalog";
import { isStoreManaged } from "./launch-sync";
import type { SdkProduct } from "./offers";
import { describePurchaseError, describeRestoreError, PURCHASE_MESSAGES } from "./purchase-errors";
import { planPurchase, playManagementUrl } from "./purchase-plan";
import { purchasesApi } from "./sdk";

// Buying, restoring and «إدارة الاشتراك» through RevenueCat (plan 08 §4.1 P5).
// The SDK call per offer kind is decided by `purchase-plan.ts` (pure); this
// file runs it, then reconciles with the backend. Results are Arabic; a user
// cancel is silent.

export type BuyResult =
  | { kind: "cancelled" }
  | { kind: "error"; message: string }
  /** The plan shows on `GET /payments/subscription` → «تم تفعيل اشتراكك». */
  | { kind: "activated" }
  /** Paid, not visible within 20 s → «سيظهر اشتراكك خلال دقائق». */
  | { kind: "pending" };

export interface BuyRequest {
  store: AppStore;
  planId: PlanId;
  offer: AppStoreOffer;
  product: SdkProduct;
  /** The offers payload the card came from (`managed_by` / `current_plan` decide Pro → Max). */
  response: AppOffersResponse;
  /** The store sheet completed — the screen switches to «جارٍ تفعيل اشتراكك…». */
  onPurchased?: () => void;
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** The plan changed: every payments read (paywall, «الاشتراك») and the user's
 *  plan fields follow. */
function afterPlanChange(state: SubscriptionState | null): void {
  if (state) queryClient.setQueryData(subscriptionKeys.all, state);
  void queryClient.invalidateQueries({ queryKey: ["payments"] });
  useSession
    .getState()
    .refreshUser()
    .catch(() => undefined);
}

export async function buyOffer(req: BuyRequest): Promise<BuyResult> {
  const P = purchasesApi();
  if (!P) return { kind: "error", message: PURCHASE_MESSAGES.disabled };
  const { store, planId, offer, product, response } = req;
  const plan = planPurchase({
    store,
    planId,
    offer,
    product,
    managedBy: response.managed_by,
    currentPlan: response.current_plan,
  });
  if (plan.method === "unavailable") return { kind: "error", message: plan.message };

  // Basic bought again stacks its term: activation then means "the expiry moved".
  const before = response.current_plan === planId ? await getSubscription().catch(() => null) : null;

  try {
    switch (plan.method) {
      case "storeProduct":
        await P.purchaseStoreProduct(product);
        break;
      case "promotional": {
        // RevenueCat signs the offer (research §B1); a refusal or no offer is an Arabic error.
        const discount = product.discounts?.find((d) => d.identifier === plan.discountId);
        const signed = discount ? await P.getPromotionalOffer(product, discount) : undefined;
        if (!signed) return { kind: "error", message: PURCHASE_MESSAGES.offerUnavailable };
        await P.purchaseDiscountedProduct(product, signed);
        break;
      }
      case "subscriptionOption": {
        const option = product.subscriptionOptions?.find((o) => o.id === plan.optionId);
        if (!option) return { kind: "error", message: PURCHASE_MESSAGES.offerUnavailable };
        const change = plan.upgradeFrom
          ? {
              oldProductIdentifier: plan.upgradeFrom,
              replacementMode: P.STORE_REPLACEMENT_MODE.CHARGE_PRORATED_PRICE,
            }
          : null;
        await P.purchaseSubscriptionOption(option, change);
        break;
      }
    }
  } catch (err) {
    return describePurchaseError(err);
  }

  req.onPurchased?.();
  const result = await waitForActivation(planId, before, {
    sync: syncAppPurchases,
    read: getSubscription,
    now: Date.now,
    sleep,
  });
  afterPlanChange(result.state);
  return result.activated ? { kind: "activated" } : { kind: "pending" };
}

export interface RestoreResult {
  tone: "info" | "error";
  message: string;
}

function hasActivePurchase(info: CustomerInfo): boolean {
  return Object.keys(info.entitlements.active).length > 0 || info.activeSubscriptions.length > 0;
}

/** «استعادة المشتريات»: the store's restore, then the backend reconcile. null = cancelled. */
export async function restoreStorePurchases(): Promise<RestoreResult | null> {
  const P = purchasesApi();
  if (!P) return { tone: "error", message: PURCHASE_MESSAGES.disabled };
  let info: CustomerInfo;
  try {
    info = await P.restorePurchases();
  } catch (err) {
    const message = describeRestoreError(err);
    return message ? { tone: "error", message } : null;
  }
  const active = hasActivePurchase(info);
  let state: SubscriptionState | null = null;
  try {
    state = await syncAppPurchases();
  } catch {
    // Reconcile unavailable now — the launch sync / webhook lands it later.
  }
  afterPlanChange(state);
  if (!active) return { tone: "info", message: PAYWALL_COPY.nothingToRestore };
  return { tone: "info", message: state && isStoreManaged(state) ? PAYWALL_COPY.restored : PAYWALL_COPY.restoredPending };
}

/** «إدارة الاشتراك»: iOS's own subscriptions sheet; on Android the Play
 *  subscriptions screen. Never throws. */
export async function openManageSubscriptions(): Promise<void> {
  const P = purchasesApi();
  if (Platform.OS === "ios") {
    try {
      if (P) {
        await P.showManageSubscriptions();
        return;
      }
    } catch {
      // Fall through to the App Store page.
    }
    await Linking.openURL(APPLE_MANAGE_URL).catch(() => undefined);
    return;
  }
  let managementUrl: string | null = null;
  try {
    managementUrl = P ? (await P.getCustomerInfo()).managementURL : null;
  } catch {
    // Offline: Play's own screen still works.
  }
  await Linking.openURL(playManagementUrl(managementUrl, GOOGLE_MANAGE_URL)).catch(() => undefined);
}
