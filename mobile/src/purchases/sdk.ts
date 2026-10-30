import type { SubscriptionState } from "@contracts";
import { NativeModules, Platform } from "react-native";

import { getSubscription, syncAppPurchases } from "@/api/payments";
import { subscriptionKeys } from "@/components/subscription/use-subscription";
import { queryClient } from "@/lib/query-client";
import { reportQuietFailure } from "@/observability/sentry";
import { useUpdateGate } from "@/stores/update-gate";

import { usePurchasesAvailability } from "./availability";
import { REVENUECAT_KEYS, selectRevenueCatKey } from "./keys";
import { createLaunchSync } from "./launch-sync";
import { purchaseErrorCode } from "./purchase-errors";

// react-native-purchases (RevenueCat), loaded lazily and only when its native
// module is in this binary (plan 08 §4.1 P2). Every dev build made before
// Phase 4b, Expo Go and web lack it — there the SDK would run in its mock
// "preview" mode, so the app treats it as absent: `available` stays false and
// every buy entry point stays hidden. A missing key does the same. Never throws.
//
// Identity: RevenueCat's app user id = the opaque `purchases_user_id` from
// `GET /auth/me` (security review 2026-10-28 M1). 🚨 Never `user_id` (it leaks in
// email links and anyone with the public SDK key could `logIn` as it), never the
// /login payload's auth id, never the email. Missing → purchases stay off.

type PurchasesModule = typeof import("react-native-purchases");
export type PurchasesApi = PurchasesModule["default"];

let loaded: PurchasesApi | null | undefined;

function load(): PurchasesApi | null {
  if (loaded !== undefined) return loaded;
  loaded = null;
  if (Platform.OS !== "ios" && Platform.OS !== "android") return null;
  // The same check the SDK makes before its Expo Go / browser fallback.
  if (!NativeModules.RNPurchases) return null;
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- guarded native load
    loaded = (require("react-native-purchases") as PurchasesModule).default;
  } catch {
    loaded = null;
  }
  return loaded;
}

let configured = false;
/** The app user id RevenueCat currently has (null = signed out / anonymous). */
let currentUserId: string | null = null;

// configure / logIn / logOut never overlap: a sign-out right after a sign-in
// runs after it, in order.
let queue: Promise<void> = Promise.resolve();
function enqueue(task: () => Promise<void>): Promise<void> {
  queue = queue.then(task).catch(() => undefined);
  return queue;
}

function setAvailable(available: boolean): void {
  usePurchasesAvailability.getState().setAvailable(available);
}

/** The configured SDK for the signed-in user, or null (purchases unavailable). */
export function purchasesApi(): PurchasesApi | null {
  return configured && currentUserId !== null && usePurchasesAvailability.getState().available ? load() : null;
}

/** Session start (a `/auth/me` user): configure once, else switch user. An
 *  older backend sends no `purchases_user_id`: purchases stay off (never `user_id`). */
export function identifyPurchaser(purchasesUserId: string | null | undefined): Promise<void> {
  const userId = purchasesUserId?.trim() || null;
  if (userId === null) return resetPurchaser();
  return enqueue(async () => {
    const P = load();
    if (!P) return;
    try {
      if (!configured) {
        const key = selectRevenueCatKey({
          platform: Platform.OS === "ios" ? "ios" : "android",
          dev: __DEV__,
          ...REVENUECAT_KEYS,
        });
        if (!key) return;
        // Configured straight with the user id: no anonymous RevenueCat user first.
        P.configure({ apiKey: key.apiKey, appUserID: userId });
        configured = true;
        currentUserId = userId;
      } else if (currentUserId !== userId) {
        await P.logIn(userId);
        currentUserId = userId;
      }
      setAvailable(true);
      startLaunchSync(userId);
    } catch (err) {
      setAvailable(false);
      reportQuietFailure("purchases", configured ? "login" : "configure", purchaseErrorCode(err) ?? "unknown", false);
    }
  });
}

/** Sign-out (manual or forced): purchases off, RevenueCat back to anonymous. Never throws. */
export function resetPurchaser(): Promise<void> {
  setAvailable(false);
  stopLaunchSync();
  return enqueue(async () => {
    setAvailable(false);
    const P = load();
    if (!P || !configured || currentUserId === null) return;
    currentUserId = null;
    try {
      await P.logOut();
    } catch {
      // Already anonymous, or offline: the next sign-in's logIn replaces the id.
    }
  });
}

// -----------------------------------------------
// Launch reconcile (plan 08 §2.5): store-managed plans only, debounced.
// -----------------------------------------------

const launchSync = createLaunchSync({
  readSubscription: async () =>
    queryClient.getQueryData<SubscriptionState>(subscriptionKeys.all) ??
    (await queryClient.fetchQuery({ queryKey: subscriptionKeys.all, queryFn: getSubscription })),
  sync: syncAppPurchases,
  store: (state) => queryClient.setQueryData(subscriptionKeys.all, state),
  stillCurrent: (userId) => currentUserId === userId,
  onError: (stage) => reportQuietFailure("purchases", `launch_${stage}`, "failed", false),
  now: Date.now,
});

let stopGateWatch: (() => void) | null = null;

function stopLaunchSync(): void {
  stopGateWatch?.();
  stopGateWatch = null;
}

/** Runs once `/app/config` says `iap_enabled` (the reconcile route 403s while it is off). */
function startLaunchSync(userId: string): void {
  stopLaunchSync();
  if (useUpdateGate.getState().iapEnabled) {
    void launchSync.run(userId);
    return;
  }
  stopGateWatch = useUpdateGate.subscribe((s) => {
    if (!s.iapEnabled) return;
    stopLaunchSync();
    void launchSync.run(userId);
  });
}
