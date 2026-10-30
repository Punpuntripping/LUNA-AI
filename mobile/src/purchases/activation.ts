import type { SubscriptionState } from "@contracts";

// After a store purchase (plan 08 §4.1 P5): reconcile once (`POST
// /payments/app-sync`), then poll `GET /payments/subscription` until the plan
// shows — at most 20 s — then «تم تفعيل اشتراكك», else «سيظهر اشتراكك خلال
// دقائق» (the webhook / next launch sync lands it). Pure, I/O injected.

export const ACTIVATION_TIMEOUT_MS = 20_000;
export const ACTIVATION_POLL_MS = 2_000;

export interface ActivationDeps {
  sync: () => Promise<SubscriptionState>;
  read: () => Promise<SubscriptionState>;
  now: () => number;
  sleep: (ms: number) => Promise<void>;
}

export interface ActivationResult {
  activated: boolean;
  /** The last state read (for the query cache), or null when every read failed. */
  state: SubscriptionState | null;
}

/**
 * `planId` running in `sub`. With `before` on the same plan (Basic bought again
 * stacks its term) the expiry must have moved, or it is the old term.
 */
export function planActivated(
  sub: SubscriptionState,
  planId: string,
  before: SubscriptionState | null,
  nowMs: number,
): boolean {
  if (sub.plan_id !== planId) return false;
  const ends = sub.expires_at ? Date.parse(sub.expires_at) : Number.NaN;
  if (sub.expires_at && !Number.isNaN(ends) && ends <= nowMs) return false;
  if (before && before.plan_id === planId) return sub.expires_at !== before.expires_at;
  return true;
}

export async function waitForActivation(
  planId: string,
  before: SubscriptionState | null,
  deps: ActivationDeps,
): Promise<ActivationResult> {
  const start = deps.now();
  let last: SubscriptionState | null = null;
  try {
    last = await deps.sync();
    if (planActivated(last, planId, before, deps.now())) return { activated: true, state: last };
  } catch {
    // Reconcile refused (503 / 403) or offline — keep polling the plain read.
  }
  while (deps.now() - start + ACTIVATION_POLL_MS <= ACTIVATION_TIMEOUT_MS) {
    await deps.sleep(ACTIVATION_POLL_MS);
    try {
      last = await deps.read();
      if (planActivated(last, planId, before, deps.now())) return { activated: true, state: last };
    } catch {
      // Transient — the next poll tries again.
    }
  }
  return { activated: false, state: last };
}
