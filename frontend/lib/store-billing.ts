import type { AppStore, ErrorCode, ManagedBy } from "@/lib/contracts";
import { AR_DATE_LOCALE } from "@/lib/format/numerals";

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

// ── App → web switch (migration 255, owner 2026-12-19) ─────────────────────
//
// Since 255 the web DOES sell to an app subscriber — once they have turned the
// store renewal off themselves (only they can: Apple gives us no way to). The
// plan bought here then waits and starts when the app plan ends; nothing is
// credited or refunded. Renewal still on → 409 `SUBSCRIPTION_MANAGED_BY_STORE`
// (the page shows how to turn it off); a plan already waiting → 409
// `PAYMENT_UPCOMING_PLAN_PENDING`. These words live on the WEB only: the app
// never points to the website (Apple / Google anti-steering).

/** Error code the backend sends when a web plan already waits to start. */
export const PAYMENT_UPCOMING_PLAN_PENDING =
  "PAYMENT_UPCOMING_PLAN_PENDING" satisfies ErrorCode;

/** Where each store keeps «إلغاء الاشتراك» (= turn off renewal; the plan
 *  stays active to the end of its period). Store words stay as the stores
 *  write them in Arabic. */
export const STORE_RENEWAL_OFF_STEPS: Record<AppStore, string[]> = {
  apple: [
    "افتح «الإعدادات» في iPhone ثم اضغط على اسمك.",
    "اختر «الاشتراكات» ثم «ريحان».",
    "اضغط «إلغاء الاشتراك».",
  ],
  google: [
    "افتح تطبيق Google Play ثم اضغط على صورة حسابك.",
    "اختر «المدفوعات والاشتراكات» ثم «الاشتراكات» ثم «ريحان».",
    "اضغط «إلغاء الاشتراك».",
  ],
};

/** «1 يناير 2027»-style day, the same Latin-digit Arabic locale as the
 *  settings dialog's term dates. null for a missing / unreadable value. */
export function formatStoreSwitchDate(
  iso: string | null | undefined,
): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  return new Intl.DateTimeFormat(AR_DATE_LOCALE, {
    year: "numeric",
    month: "long",
    day: "numeric",
  }).format(new Date(at));
}
