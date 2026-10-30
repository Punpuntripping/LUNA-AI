import type { SubscriptionState } from "@contracts";

// Pull reconcile on launch (plan 08 §2.5 / §4.1 P2): once the purchases SDK has
// this user, `POST /payments/app-sync` runs only when the subscription is
// store-managed (`managed_by` apple / google) — a free or web user never costs a
// RevenueCat REST read — and at most once per user per interval, one at a time.
// Pure, I/O injected; every failure is quiet (the next launch retries).

export const LAUNCH_SYNC_MIN_INTERVAL_MS = 10 * 60_000;

export interface LaunchSyncDeps {
  /** The subscription as cached (query cache), else read from the server. */
  readSubscription: () => Promise<SubscriptionState>;
  sync: () => Promise<SubscriptionState>;
  /** The reconciled state → the query cache. */
  store: (state: SubscriptionState) => void;
  /** Still this user's session when the sync would start. */
  stillCurrent: (userId: string) => boolean;
  /** Quiet failure report — a stage name only, never the error text. */
  onError: (stage: "read" | "sync") => void;
  now: () => number;
}

export function isStoreManaged(sub: Pick<SubscriptionState, "managed_by">): boolean {
  return sub.managed_by === "apple" || sub.managed_by === "google";
}

export interface LaunchSync {
  /** Resolves true when a sync ran and succeeded. */
  run: (userId: string) => Promise<boolean>;
}

export function createLaunchSync(deps: LaunchSyncDeps): LaunchSync {
  const lastRun = new Map<string, number>();
  let inFlight = false;

  return {
    run: async (userId) => {
      if (inFlight) return false;
      const now = deps.now();
      const last = lastRun.get(userId);
      if (last !== undefined && now - last < LAUNCH_SYNC_MIN_INTERVAL_MS) return false;
      lastRun.set(userId, now);
      inFlight = true;
      try {
        let sub: SubscriptionState;
        try {
          sub = await deps.readSubscription();
        } catch {
          deps.onError("read");
          return false;
        }
        if (!isStoreManaged(sub) || !deps.stillCurrent(userId)) return false;
        try {
          deps.store(await deps.sync());
          return true;
        } catch {
          deps.onError("sync");
          return false;
        }
      } finally {
        inFlight = false;
      }
    },
  };
}
