import type { SSEPaidFeatureGated, User, WorkspaceItemReferencesResponse } from "@contracts";

import { MSG_PAID_PLAN_REQUIRED } from "@/api/errors";
import type { ChatNotice } from "@/chat/stream-store";

// Paid-only features (owner 2026-11-25): the writer, the sources behind an
// answer, and saving a document as PDF / Word. Free and every marketing_* trial
// are refused — the server enforces all three; the app only locks the
// affordances so nobody taps into an error. Pure (unit-tested under node). The
// words are COPIED from the web: `frontend/lib/paid-features.ts`
// (PAID_FEATURE_COPY), `QuotaUpgradeDialog` (the unblock line) and
// `ReferencePanel` (PaidLockedReferences). Keep them in step by hand — the web
// copy is not in `@contracts`.

export type PaidFeature = SSEPaidFeatureGated["feature"];

export interface PaidFeatureCopy {
  title: string;
  message: string;
}

/** The web's `PAID_FEATURE_COPY` — the paywall's headline and lead per feature. */
export const PAID_FEATURE_COPY: Readonly<Record<PaidFeature, PaidFeatureCopy>> = {
  writer: {
    title: "كتابة المستندات متاحة في الباقات المدفوعة",
    message:
      "يعدّ ريحان خطة المستند في باقتك الحالية، أما كتابته كاملاً وتعديله فمتاحان في الباقات المدفوعة.",
  },
  export: {
    title: "حفظ PDF وWord متاح في الباقات المدفوعة",
    message:
      "يمكنك نسخ نص المستند في باقتك الحالية، أما حفظه ملفاً بصيغة PDF أو Word فمتاح في الباقات المدفوعة.",
  },
  sources: {
    title: "عرض المصادر متاح في الباقات المدفوعة",
    message:
      "المصادر التي يستند إليها الجواب — الأنظمة والأحكام والتعاميم ونصوصها — تظهر في الباقات المدفوعة.",
  },
};

/** QuotaUpgradeDialog's `unblockLine` when a paid feature opened it. */
export const PAID_FEATURE_UNBLOCK_LINE = "الاشتراك يفعّل هذه الميزة فوراً.";

/** The plans action on every paid-only lock (QuotaBanner, PaidLockedReferences). */
export const PAID_PLANS_CTA = "عرض الباقات";

/** ExportMenu's hint under a locked PDF / Word item. */
export const PAID_LOCKED_HINT = MSG_PAID_PLAN_REQUIRED;

const FEATURES: readonly PaidFeature[] = ["writer", "export", "sources"];

/** The web's `usePaidFeatures` rule: `false` only when the server said this
 *  account has no paid features; unknown (`undefined` / `null` — the /login
 *  payload, an older backend) counts as allowed. */
export function hasPaidFeatures(user: Pick<User, "paid_features"> | null | undefined): boolean {
  return user?.paid_features !== false;
}

/** A feature name off the wire / a route param, or null. */
export function parsePaidFeature(raw: unknown): PaidFeature | null {
  const value = Array.isArray(raw) ? raw[0] : raw;
  return FEATURES.find((f) => f === value) ?? null;
}

/** The feature whose copy a refusal shows — the web QuotaBanner falls back to
 *  the writer's copy for a name it does not know. */
export function paidFeatureOf(raw: unknown): PaidFeature {
  return parsePaidFeature(raw) ?? "writer";
}

// --- «المراجع» on an unpaid plan ---------------------------------------------

/** How many sources the server withheld (`paid_locked_count`); 0 otherwise. */
export function paidLockedCount(response: Pick<WorkspaceItemReferencesResponse, "paid_locked_count"> | null | undefined): number {
  const n = response?.paid_locked_count;
  return typeof n === "number" && Number.isFinite(n) && n > 0 ? Math.floor(n) : 0;
}

/** ReferencePanel: the paid-locked card replaces «المراجع» when the list is
 *  empty and the server counted withheld sources. */
export function showsPaidLockedReferences(
  response: Pick<WorkspaceItemReferencesResponse, "references" | "paid_locked_count"> | null | undefined,
): boolean {
  return paidLockedCount(response) > 0 && (response?.references?.length ?? 0) === 0;
}

/** «مصدر واحد» · «مصدران» · «3 مصادر» … «10 مصادر» · «11 مصدراً» (ReferencePanel). */
export function sourcesCountLabel(n: number): string {
  if (n === 1) return "مصدر واحد";
  if (n === 2) return "مصدران";
  if (n <= 10) return `${n} مصادر`;
  return `${n} مصدراً`;
}

/** The paid-locked card's line (ReferencePanel's PaidLockedReferences). */
export function paidLockedReferencesLine(count: number): string {
  return `يستند هذا المستند إلى ${sourcesCountLabel(count)}. ${PAID_FEATURE_COPY.sources.title}.`;
}

// --- the plans, opened by a refusal ------------------------------------------

/**
 * QuotaBanner opens the plans on each NEW paid-only refusal and never re-opens
 * the one the user already saw. The refusal is a fresh object per SSE event,
 * so identity is the signal. Module-scoped by the caller, so a remounted chat
 * does not open the same refusal twice.
 */
export interface PaidWallTracker {
  /** The refusal this notice still owes the plans to, or null. */
  pending: (notice: ChatNotice | null | undefined) => SSEPaidFeatureGated | null;
  markShown: (info: SSEPaidFeatureGated) => void;
}

export function createPaidWallTracker(): PaidWallTracker {
  const shown = new WeakSet<SSEPaidFeatureGated>();
  return {
    pending: (notice) => (notice?.kind === "paid_feature_gated" && !shown.has(notice.info) ? notice.info : null),
    markShown: (info) => {
      shown.add(info);
    },
  };
}

/** Is this conversation's notice still that refusal (not dismissed / replaced)? */
export function isSameRefusal(notice: ChatNotice | null | undefined, info: SSEPaidFeatureGated): boolean {
  return notice?.kind === "paid_feature_gated" && notice.info === info;
}
