import type { AppOffersResponse, SubscriptionState } from "@contracts";

// The Basic-ended paywall (plan 07 P4, plan 08 §4.2; web BasicEndedOfferTrigger):
// when `GET /payments/app-offers` says `prompt: "basic_ended"`, the paywall
// opens by itself ONCE per ended Basic term — remembered on this device per
// user, keyed by the term (plan + expiry from `GET /payments/subscription`) —
// and at most once per app session. Pure, with the I/O injected: unit-tested
// under node. Every failure is silent and fails closed (no prompt).

/** Between two server checks (launch / each return to the foreground). */
export const CHECK_MIN_INTERVAL_MS = 60_000;

/** The ended term the prompt is about: `<plan>|<expires_at>`, or null when the
 *  subscription carries no term end (nothing to key the "shown" flag on). */
export function basicEndedTermKey(sub: Pick<SubscriptionState, "plan_id" | "expires_at">): string | null {
  const endsAt = sub.expires_at?.trim();
  return endsAt ? `${sub.plan_id ?? ""}|${endsAt}` : null;
}

/** SecureStore key for one user's flag (keys allow `[A-Za-z0-9._-]` only), or
 *  null for an id that does not fit — then the prompt never opens. */
export function basicEndedStorageKey(userId: string): string | null {
  return /^[A-Za-z0-9-]{1,64}$/.test(userId) ? `rayhan.paywall.basic_ended.${userId}` : null;
}

export interface BasicEndedDeps {
  getOffers: () => Promise<Pick<AppOffersResponse, "enabled" | "prompt">>;
  getSubscription: () => Promise<Pick<SubscriptionState, "plan_id" | "expires_at">>;
  /** The term key last shown to this user; null = never. Throws when unreadable. */
  readShown: (userId: string) => Promise<string | null>;
  writeShown: (userId: string, termKey: string) => Promise<void>;
  /** Re-checked right before opening: entry points still visible, same user signed in. */
  stillWanted: (userId: string) => boolean;
  /** Present the paywall (the host waits for the screen to be free). */
  open: () => void;
  now: () => number;
}

export interface BasicEndedPrompt {
  /** One check for this signed-in user. Resolves true when the paywall was opened. */
  check: (userId: string) => Promise<boolean>;
}

export function createBasicEndedPrompt(deps: BasicEndedDeps): BasicEndedPrompt {
  /** Users whose prompt is settled for this session (opened, or already shown). */
  const settled = new Set<string>();
  const lastCheckAt = new Map<string, number>();
  let inFlight = false;

  const run = async (userId: string): Promise<boolean> => {
    const offers = await deps.getOffers();
    if (!offers.enabled || offers.prompt !== "basic_ended") return false;
    const termKey = basicEndedTermKey(await deps.getSubscription());
    if (termKey === null) return false;
    if ((await deps.readShown(userId)) === termKey) {
      settled.add(userId);
      return false;
    }
    if (settled.has(userId) || !deps.stillWanted(userId)) return false;
    settled.add(userId);
    deps.open();
    await deps.writeShown(userId, termKey);
    return true;
  };

  return {
    check: async (userId) => {
      if (inFlight || settled.has(userId)) return false;
      const now = deps.now();
      const last = lastCheckAt.get(userId);
      if (last !== undefined && now - last < CHECK_MIN_INTERVAL_MS) return false;
      lastCheckAt.set(userId, now);
      inFlight = true;
      try {
        return await run(userId);
      } catch {
        return false;
      } finally {
        inFlight = false;
      }
    },
  };
}
