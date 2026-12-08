import { arNumber, arResetDate } from "@/lib/contracts/numerals";
import type { UsageBar, UsageExtra, UsageReport } from "@/types";

/**
 * «الاستخدام الإضافي» — the yearly subscriber's extra balance, as the web
 * shows it (`.claude/plans/yearly_and_extra_usage.md` §0 + §4). Pure: no React,
 * no store, so every sentence can be read (and tested) here.
 *
 * Two surfaces, nothing to click on either:
 *   - the composer notice — one line above the message box while messages are
 *     being paid from the balance: «انتهى حدّ الـ 5 ساعات — رسائلك الآن من
 *     الاستخدام الإضافي (متبقٍّ 35 من 50)». Driven by the SSE `extra_usage`
 *     event on a send, and by `usage.extra.active` when the chat loads;
 *   - the third bar in حدود الاستخدام — what is left of what was granted, and
 *     until when it is valid.
 *
 * Points are 1 USD = 100 and arrive fractional; both surfaces show whole
 * numbers (Latin digits, `arNumber`). The REMAINING figure is rounded DOWN —
 * a balance must never read higher than it is — except that a sliver below 1
 * reads «أقل من 1» rather than a misleading «0» while it still pays for a
 * message. The granted figure is rounded to nearest.
 */

/** The ord window whose limit was used up. */
export type ExtraUsagePeriod = "session" | "weekly";

/** The plans that can hold an extra balance (it comes with yearly pro+ only). */
export const EXTRA_USAGE_PLAN_IDS: ReadonlySet<string> = new Set([
  "pro",
  "pro_plus",
  "max",
]);

/** What the composer notice renders. */
export interface ExtraUsageNotice {
  /** null = active, but the binding window could not be told (older report). */
  period: ExtraUsagePeriod | null;
  remaining: number;
  granted: number;
  /** When the used-up window frees again — the notice clears then. */
  resetsAt: string | null;
  expiresAt: string | null;
  /**
   * When this answer was learned (ms epoch). A usage report fetched BEFORE it
   * must never overwrite it — the SSE event is the fresher truth.
   */
  at: number;
}

function finiteNonNegative(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : null;
}

function isoOrNull(value: unknown): string | null {
  return typeof value === "string" && !Number.isNaN(Date.parse(value))
    ? value
    : null;
}

function periodOrNull(value: unknown): ExtraUsagePeriod | null {
  return value === "session" || value === "weekly" ? value : null;
}

/**
 * The SSE `extra_usage` payload → a notice, or null when it is not usable (no
 * granted balance, non-numeric points). An unknown `period` keeps the notice
 * with the generic wording rather than dropping it.
 */
export function extraUsageNoticeFromEvent(
  payload: unknown,
  at: number,
): ExtraUsageNotice | null {
  if (!payload || typeof payload !== "object") return null;
  const e = payload as Record<string, unknown>;
  const remaining = finiteNonNegative(e.remaining_points);
  const granted = finiteNonNegative(e.granted_points);
  if (remaining === null || granted === null || granted <= 0) return null;
  return {
    period: periodOrNull(e.period),
    remaining,
    granted,
    resetsAt: isoOrNull(e.resets_at),
    expiresAt: isoOrNull(e.expires_at),
    at,
  };
}

/**
 * The window that is binding the user right now, read from the report's bars:
 * among session / weekly at or over a positive limit, the one that frees up
 * LAST — the server's own rule for which breach it reports
 * (`shared/quota.check`: max by resets_at), so the notice names the same
 * window the SSE event would.
 */
export function bindingWindow(
  report: UsageReport | null | undefined,
): { period: ExtraUsagePeriod; resetsAt: string | null } | null {
  const candidates: { period: ExtraUsagePeriod; bar: UsageBar | null }[] = [
    { period: "session", bar: report?.points?.session ?? null },
    { period: "weekly", bar: report?.points?.weekly ?? null },
  ];
  let best: { period: ExtraUsagePeriod; resetsAt: string | null; t: number } | null =
    null;
  for (const { period, bar } of candidates) {
    if (!bar || bar.limit === null || bar.limit <= 0) continue;
    if (!(bar.used >= bar.limit)) continue;
    const resetsAt = isoOrNull(bar.resets_at);
    const t = resetsAt ? Date.parse(resetsAt) : -Infinity;
    // `>`: on a tie the first candidate (session) wins — the server's rule
    // (`max()` keeps the first maximal breach), so both name the same window.
    if (!best || t > best.t) best = { period, resetsAt, t };
  }
  return best ? { period: best.period, resetsAt: best.resetsAt } : null;
}

/**
 * `usage.extra` on load → a notice, or null when nothing is being paid from
 * the balance (`extra` null, or `active` not literally true). `at` = when the
 * report was fetched (TanStack's `dataUpdatedAt`).
 */
export function extraUsageNoticeFromReport(
  report: UsageReport | null | undefined,
  at: number,
): ExtraUsageNotice | null {
  const extra = report?.extra;
  if (!extra || extra.active !== true) return null;
  const remaining = finiteNonNegative(extra.remaining_points);
  const granted = finiteNonNegative(extra.granted_points);
  if (remaining === null || granted === null || granted <= 0) return null;
  // The server names the binding window itself (same rule as the gate, the
  // session winning a tie); the bars are only the fallback for an older
  // backend that does not send `period`.
  const serverPeriod = periodOrNull(extra.period);
  const binding = serverPeriod
    ? { period: serverPeriod, resetsAt: isoOrNull(extra.resets_at) }
    : bindingWindow(report);
  return {
    period: binding?.period ?? null,
    remaining,
    granted,
    resetsAt: binding?.resetsAt ?? null,
    expiresAt: isoOrNull(extra.expires_at),
    at,
  };
}

/** A remaining balance → «34» (rounded down), «أقل من 1» for a sliver, «0». */
export function formatRemainingPoints(value: number): string {
  if (!(value > 0)) return "0";
  if (value < 1) return "أقل من 1";
  return arNumber(Math.floor(value));
}

/** A granted total → nearest whole number («50», «140»). */
export function formatGrantedPoints(value: number): string {
  return arNumber(Math.max(0, value));
}

/**
 * The composer line:
 *   session → «انتهى حدّ الـ 5 ساعات — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)»
 *   weekly  → «انتهى الحدّ الأسبوعي — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)»
 *   unknown → «انتهى حدّ الاستخدام — …»
 */
export function extraUsageNoticeText(notice: ExtraUsageNotice): string {
  const head =
    notice.period === "session"
      ? "انتهى حدّ الـ 5 ساعات"
      : notice.period === "weekly"
        ? "انتهى الحدّ الأسبوعي"
        : "انتهى حدّ الاستخدام";
  return `${head} — رسائلك الآن من الاستخدام الإضافي (متبقٍّ ${formatRemainingPoints(notice.remaining)} من ${formatGrantedPoints(notice.granted)})`;
}

/** The notice's window has freed up (`resetsAt` passed) — time to clear it. */
export function extraUsageNoticeExpired(
  notice: ExtraUsageNotice,
  now: number,
): boolean {
  if (!notice.resetsAt) return false;
  const t = Date.parse(notice.resetsAt);
  return !Number.isNaN(t) && t <= now;
}

/** The third bar in حدود الاستخدام. */
export interface ExtraUsageBarView {
  /** «متبقٍّ 35 من 50 نقطة». */
  summary: string;
  /** Share of the grant already spent, 0..100 — the bar fills as it is used,
   *  like every other bar in the dialog. */
  usedPct: number;
  /** «صالح حتى 8 ديسمبر 2027» (Gregorian, Latin digits); null with no date. */
  validUntil: string | null;
}

/** «الاستخدام الإضافي» — the bar's label. */
export const EXTRA_USAGE_LABEL = "الاستخدام الإضافي";

/**
 * `usage.extra` → the bar, or null when there is no balance to show (`extra`
 * null — every monthly subscriber — or nothing granted).
 */
export function extraUsageBarView(
  extra: UsageExtra | null | undefined,
): ExtraUsageBarView | null {
  if (!extra) return null;
  const granted = finiteNonNegative(extra.granted_points);
  const remaining = finiteNonNegative(extra.remaining_points) ?? 0;
  if (granted === null || granted <= 0) return null;
  const left = Math.min(remaining, granted);
  const usedPct = Math.max(
    0,
    Math.min(100, Math.round(((granted - left) / granted) * 100)),
  );
  const date = arResetDate(extra.expires_at);
  return {
    summary: `متبقٍّ ${formatRemainingPoints(left)} من ${formatGrantedPoints(granted)} نقطة`,
    usedPct,
    validUntil: date ? `صالح حتى ${date}` : null,
  };
}
