import type { PaywallReason } from "@contracts";

import type { ChatNotice } from "@/chat/stream-store";

// The buy action on a refusal banner (plan 07 P4, plan 08 §4.2) — the web's
// QuotaBanner rules and words, pure (unit-tested under node). The banner shows
// it only while purchase entry points are visible (`useIapEntryVisible`).

export interface NoticeUpgrade {
  label: string;
  reason: PaywallReason;
}

/**
 * - `quota` (a window ran out): only when the server found a plan that would
 *   unblock this send (`upgrade_options` non-empty); «عرض الباقات» for a free
 *   user, «ترقية الباقة» for a paying one.
 * - `quota` with `reason: "parallel_reserve"`: not out of points — no pitch.
 * - `parallel_limit`: «عرض باقة «القصوى»» only when Max would lift the cap.
 * - `paid_feature_gated`: always «عرض الباقات».
 * - `duplicate`, `free_trial_started`: nothing to sell.
 */
export function noticeUpgrade(notice: ChatNotice): NoticeUpgrade | null {
  switch (notice.kind) {
    case "quota": {
      const info = notice.info;
      if (info.reason === "parallel_reserve" || (info.upgrade_options?.length ?? 0) === 0) return null;
      return { label: info.plan_id === "free" ? "عرض الباقات" : "ترقية الباقة", reason: "quota" };
    }
    case "parallel_limit":
      return notice.info.upgrade_plan === "max" ? { label: "عرض باقة «القصوى»", reason: "parallel_limit" } : null;
    case "deep_search_gated": {
      // Web QuotaBanner: the plan gate's refusal offers a plan exactly like a
      // quota refusal — only when one would clear it.
      const info = notice.info;
      if ((info.upgrade_options?.length ?? 0) === 0) return null;
      return { label: info.plan_id === "free" ? "عرض الباقات" : "ترقية الباقة", reason: "quota" };
    }
    case "paid_feature_gated":
      // Web QuotaBanner: a paid-only refusal always offers «عرض الباقات» —
      // nothing was spent; the plans are the only way to the feature.
      return { label: "عرض الباقات", reason: "paid_feature" };
    case "duplicate":
    case "free_trial_started":
      return null;
  }
}

/** The action's test id — the web QuotaBanner's `data-testid` per refusal. */
export function noticeUpgradeTestId(reason: PaywallReason): string {
  switch (reason) {
    case "parallel_limit":
      return "parallel-limit-upgrade";
    case "paid_feature":
      return "paid-feature-open";
    default:
      return "quota-upgrade-open";
  }
}
