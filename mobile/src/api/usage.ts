import { apiFetch } from "./client";

// GET /usage — read by the composer (the plan's cap on conversations answering
// at the same time, parallel_conversations plan) and by «حدود الاستخدام»
// (settings). The shapes mirror the web's `UsageReport` (frontend/types).

/** One progress bar. `limit: null` = unlimited, `limit: 0` = not in the plan. */
export interface UsageBar {
  used: number;
  limit: number | null;
  pct: number;
  /** Null when nothing was used (a rolling window has no countdown then). */
  resets_at: string | null;
}

export interface UsagePlan {
  plan_id: string;
  name_ar: string | null;
  expires_at: string | null;
  expired: boolean;
}

export interface UsageReport {
  /** No plan assigned: `plan` and every bar are null. */
  locked?: boolean;
  plan?: UsagePlan | null;
  points?: { session: UsageBar | null; weekly: UsageBar | null; monthly: UsageBar | null };
  ocr?: { monthly: UsageBar | null };
  /** «فتح المصادر» — absent on a backend that predates it. */
  library?: { period: UsageBar | null };
  max_parallel_runs?: number;
}

export function getUsage(): Promise<UsageReport> {
  return apiFetch<UsageReport>("/usage");
}

/** Defaults to 1 when the field is missing or not a positive integer (web `maxParallelRuns`). */
export function maxParallelRuns(report: UsageReport | undefined): number {
  const raw = report?.max_parallel_runs;
  return typeof raw === "number" && Number.isInteger(raw) && raw >= 1 ? raw : 1;
}
