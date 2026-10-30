import type { PaywallReason } from "@contracts";
import { router, type Href } from "expo-router";

/** The paywall route (`app/(app)/paywall.tsx`). Cast like MESSAGES_PATH: the
 *  generated typed-routes file only learns a new route on the next `expo start`. */
export const PAYWALL_PATH = "/paywall";

/** The one way into the paywall (plan 08 §4). Every entry point passes its reason. */
export function openPaywall(reason: PaywallReason): void {
  router.push({ pathname: PAYWALL_PATH, params: { reason } } as unknown as Href);
}
