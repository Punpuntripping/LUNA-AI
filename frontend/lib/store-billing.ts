import type { AppStore, ErrorCode, ManagedBy } from "@/lib/contracts";

/**
 * Plans billed by the App Store / Google Play (mobile Phase 4b,
 * `.claude/plans/mobile/08_phase4b_build_spec.md` §3 + §5).
 *
 * The store owns the billing for these plans: the web never sells, cancels or
 * reactivates one. The backend enforces it by refusing checkout, cancel and
 * reactivate with HTTP 409 `SUBSCRIPTION_MANAGED_BY_STORE`. The helpers here
 * only decide what the web SHOWS.
 */

/** Error code the backend sends when a store bills the plan. */
export const SUBSCRIPTION_MANAGED_BY_STORE =
  "SUBSCRIPTION_MANAGED_BY_STORE" satisfies ErrorCode;

/** The stores' own product names. Apple and Google market them in Latin
 *  here and don't translate them, so they stay in Latin inside Arabic copy
 *  (render them in a `dir="ltr"` span). */
export const STORE_NAMES: Record<AppStore, string> = {
  apple: "App Store",
  google: "Google Play",
};

/**
 * Which store bills the running plan, or `null` when the web owns it
 * (`moyasar`), no paid plan is running, or the backend predates the field.
 * A missing field means `null`. Any value the contract doesn't list
 * (e.g. a future `test_store`) also maps to `null`, so it never shows as
 * a real store.
 */
export function storeManagingPlan(
  managedBy: ManagedBy | undefined,
): AppStore | null {
  return managedBy === "apple" || managedBy === "google" ? managedBy : null;
}
