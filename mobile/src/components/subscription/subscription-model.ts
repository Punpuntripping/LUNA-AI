import type { AppStore, ManagedBy, SubscriptionState } from "@contracts";

import { formatDate } from "@/lib/format";

// Settings «الاشتراك» (plan 07 P4, plan 08 §4.2) — what the screen says about
// `GET /payments/subscription`, pure (unit-tested under node). Words from the
// web's AccountSettingsDialog subscription section where it has them; the
// store lines are the owner's (plan 08 §4.2, O5).

/** The screen's route (`app/(app)/subscription.tsx`). Cast `as Href` at the
 *  call site, like MESSAGES_PATH (typed routes learn it on the next start). */
export const SUBSCRIPTION_PATH = "/subscription";

/** The system subscription screens («إدارة الاشتراك»). */
export const APPLE_MANAGE_URL = "https://apps.apple.com/account/subscriptions";
export const GOOGLE_MANAGE_URL = "https://play.google.com/store/account/subscriptions?package=com.rayhanai.app";

/** Plans that renew (web `RENEWING_PLAN_IDS`); Basic is a one-time 7-day term. */
const RENEWING_PLAN_IDS: ReadonlySet<string> = new Set(["pro", "pro_plus", "max"]);

/**
 * The catalog's rank — the web's `pricingPlansAbove` orders `PRICING_PLANS` by
 * LIST price (basic < pro < «الاحترافية بلس» < max), which is the server's
 * `payment_service.PLAN_RANK`. A plan with no card here (a grant such as
 * `marketing_*` or `dev`) has no rank.
 */
const PLAN_RANK: ReadonlyMap<string, number> = new Map([
  ["basic", 1],
  ["pro", 2],
  ["pro_plus", 3],
  ["max", 4],
]);
const TOP_RANK = 4;

/**
 * Is there a plan above `planId` to upgrade to — the web's
 * `pricingPlansAbove(planId).length > 0`? Pro Plus → yes (Max). Max → no. An
 * unranked grant → no: nothing can be proven a step up (`marketing_lawyer`
 * would be offered Basic, a downgrade) — fail quiet, as the web does.
 */
export function hasPlanAbove(planId: string | null | undefined): boolean {
  const rank = planId ? PLAN_RANK.get(planId) : undefined;
  return rank !== undefined && rank < TOP_RANK;
}

/** Rank of the lowest plan that renews (pro) — a downgrade never lands on Basic. */
const LOWEST_RENEWING_RANK = 2;

/** Is there a renewing plan below `planId` (Pro Plus → Pro, Max → Pro Plus / Pro)? */
export function hasRenewingPlanBelow(planId: string | null | undefined): boolean {
  const rank = planId ? PLAN_RANK.get(planId) : undefined;
  return rank !== undefined && RENEWING_PLAN_IDS.has(planId ?? "") && rank > LOWEST_RENEWING_RANK;
}

export const FREE_PLAN_LABEL = "الباقة المجانية";
export const BILLING_ISSUE_LINE = "تعذّر تجديد اشتراكك — حدّث طريقة الدفع من إعدادات المتجر";

const MANAGED_LINES: Record<Exclude<ManagedBy, null>, string> = {
  apple: "اشتراكك يُدار من App Store",
  google: "اشتراكك يُدار من Google Play",
  // O5: a web subscriber sees this line and nothing to tap.
  moyasar: "اشتراكك مُدار من موقع ريحان",
};

export interface SubscriptionView {
  /** «باقة الاحترافية» while a term runs, else «الباقة المجانية». */
  plan: string;
  /** «تنتهي في …» / «يتجدد في …» (Arabic month, Latin digits), or null. */
  dateLine: string | null;
  /** The web's «لن يُجدَّد اشتراكك …» when renewal was cancelled, or null. */
  cancelledNote: string | null;
  /** Store billing retry / account hold, or null. */
  billingIssue: string | null;
  /** Who bills the running plan, or null. */
  managedLine: string | null;
  /** «إدارة الاشتراك» target (App Store / Google Play only), or null. */
  manageUrl: string | null;
  /** «ترقية الباقة» may show (the screen also needs the purchase entry points). */
  canUpgrade: boolean;
  /** «تغيير الباقة» → Apple's own subscriptions sheet, where the App Store lists
   *  the group's levels and moves a downgrade to the next renewal. iPhone + an
   *  App Store plan with a renewing plan below it only (owner 2026-12-03:
   *  app-only — Android has no in-app downgrade, the backend offers none). */
  canChangePlanInStore: boolean;
}

/** `managed_by` as sent; an older backend omits it → read it off `source`
 *  the way the backend does (`payment` → moyasar, a store → that store). */
function managedBy(sub: SubscriptionState, running: boolean): ManagedBy {
  if (sub.managed_by !== undefined) return sub.managed_by;
  if (!running) return null;
  if (sub.source === "payment") return "moyasar";
  if (sub.source === "apple" || sub.source === "google") return sub.source;
  return null;
}

/**
 * `deviceStore` = the store this install buys from (iOS → apple, Android →
 * google), null when unknown. A store subscriber can only upgrade through the
 * store that bills them: the other store's paywall has nothing to sell (the
 * backend's /app/offers answers empty for it).
 */
export function subscriptionView(
  sub: SubscriptionState,
  nowMs: number = Date.now(),
  deviceStore: AppStore | null = null,
): SubscriptionView {
  const planId = sub.plan_id;
  const endsAt = sub.expires_at ? Date.parse(sub.expires_at) : Number.NaN;
  // The row keeps the last plan after its term ends (the server folds it to
  // free at read time): a past expiry is the free plan. No expiry = a
  // non-expiring grant; an unreadable one never hides the plan.
  const running = !!planId && planId !== "free" && (sub.expires_at === null || Number.isNaN(endsAt) || endsAt > nowMs);
  const date = running && !Number.isNaN(endsAt) ? formatDate(endsAt) : "";
  const managed = managedBy(sub, running);
  const cancelled = running && !!sub.renewal_cancelled_at;
  const storeRenews = (managed === "apple" || managed === "google") && RENEWING_PLAN_IDS.has(planId ?? "");

  let dateLine: string | null = null;
  if (date && !cancelled) dateLine = storeRenews ? `يتجدد في ${date}` : `تنتهي في ${date}`;

  return {
    plan: running ? (sub.plan_name_ar ? `باقة ${sub.plan_name_ar}` : "باقتك الحالية") : FREE_PLAN_LABEL,
    dateLine,
    cancelledNote: cancelled
      ? `لن يُجدَّد اشتراكك — تبقى باقتك فعّالة${date ? ` حتى ${date}` : ""} ثم تنتقل إلى الباقة المجانية.`
      : null,
    billingIssue: sub.store_billing_issue === true ? BILLING_ISSUE_LINE : null,
    managedLine: managed ? MANAGED_LINES[managed] : null,
    // A store Basic is a one-time purchase: the store's subscriptions screen has nothing to manage.
    manageUrl:
      planId === "basic" ? null : managed === "apple" ? APPLE_MANAGE_URL : managed === "google" ? GOOGLE_MANAGE_URL : null,
    // A running plan: only with a plan above it (web `pricingPlansAbove` — none
    // for Max or an unranked grant; Max for Pro Plus). No plan: the paywall.
    // A store subscriber: a plan above it, bought in the store that bills it —
    // Apple (same subscription group) and Google (prorated replacement) treat
    // that purchase as an upgrade. A web subscriber: nothing to tap (O5).
    canUpgrade:
      managed === null
        ? !running || hasPlanAbove(planId)
        : (managed === "apple" || managed === "google") && managed === deviceStore && running && hasPlanAbove(planId),
    canChangePlanInStore: managed === "apple" && deviceStore === "apple" && running && hasRenewingPlanBelow(planId),
  };
}
