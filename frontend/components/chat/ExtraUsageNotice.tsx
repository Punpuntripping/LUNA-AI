"use client";

import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { usageApi } from "@/lib/api";
import { usageKeys } from "@/hooks/use-usage";
import { useAuthStore } from "@/stores/auth-store";
import { useChatStore } from "@/stores/chat-store";
import {
  EXTRA_USAGE_PLAN_IDS,
  extraUsageNoticeFromReport,
  extraUsageNoticeText,
} from "@/lib/extra-usage";
import { cn } from "@/lib/utils";
import type { UsageReport } from "@/types";

/** setTimeout's ceiling (~24.8 days). The weekly window is 7, so never hit. */
const MAX_TIMEOUT_MS = 2_147_483_647;

/**
 * The line above the composer while «الاستخدام الإضافي» pays for the user's
 * messages (`.claude/plans/yearly_and_extra_usage.md` §0 + §4):
 * «انتهى حدّ الـ 5 ساعات — رسائلك الآن من الاستخدام الإضافي (متبقٍّ 35 من 50)».
 *
 * Nothing to click and nothing to dismiss: it states where the next message is
 * paid from, and it goes away on its own. The same quiet register as the
 * parallel-cap note beside it — information, not a warning (the user is NOT
 * blocked; that is QuotaBanner's job).
 *
 * Where the state comes from (`useChatStore().extraUsage`, account-wide):
 *   - the SSE `extra_usage` event on a send (`hooks/use-chat.ts`);
 *   - `/usage` → `extra.active` when the chat loads, so a user who opens the
 *     app mid-window sees it before sending. Read only for pro / pro_plus /
 *     max (the only plans that can hold a balance), on the composer's shared
 *     `usageKeys.current()` query, at most every 5 minutes;
 *   - cleared at the binding window's `resets_at`, by a later report that says
 *     inactive, and by a points refusal (use-chat).
 */
export function ExtraUsageNotice({ className }: { className?: string }) {
  useExtraUsageSync();
  const notice = useChatStore((s) => s.extraUsage);
  if (!notice) return null;
  return (
    <p
      className={cn("text-xs text-muted-foreground", className)}
      role="status"
      data-testid="extra-usage-notice"
      data-period={notice.period ?? "unknown"}
    >
      {extraUsageNoticeText(notice)}
    </p>
  );
}

/**
 * Keeps `extraUsage` honest between sends: applies a NEWER usage report (one
 * fetched after the store's answer — an SSE event is never overwritten by a
 * report that was already on its way), and clears the notice the moment the
 * used-up window resets.
 */
function useExtraUsageSync() {
  const planId = useAuthStore((s) => s.user?.plan_id ?? null);
  const eligible = planId !== null && EXTRA_USAGE_PLAN_IDS.has(planId);

  const { data, dataUpdatedAt } = useQuery<UsageReport>({
    queryKey: usageKeys.current(),
    queryFn: usageApi.get,
    enabled: eligible,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });

  useEffect(() => {
    if (!data || !dataUpdatedAt) return;
    const { extraUsage, setExtraUsage } = useChatStore.getState();
    if (extraUsage && extraUsage.at >= dataUpdatedAt) return;
    const next = extraUsageNoticeFromReport(data, dataUpdatedAt);
    if (next === null && extraUsage === null) return;
    setExtraUsage(next);
  }, [data, dataUpdatedAt]);

  const resetsAt = useChatStore((s) => s.extraUsage?.resetsAt ?? null);
  useEffect(() => {
    if (!resetsAt) return;
    const at = Date.parse(resetsAt);
    if (Number.isNaN(at)) return;
    const clear = () => {
      const { extraUsage, setExtraUsage } = useChatStore.getState();
      // Only the notice this timer was armed for — a newer event may have
      // replaced it with a different window.
      if (extraUsage && extraUsage.resetsAt === resetsAt) setExtraUsage(null);
    };
    const delay = at - Date.now();
    if (delay <= 0) {
      clear();
      return;
    }
    const id = window.setTimeout(clear, Math.min(delay, MAX_TIMEOUT_MS));
    return () => window.clearTimeout(id);
  }, [resetsAt]);
}
