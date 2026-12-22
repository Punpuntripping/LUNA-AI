"use client";

import { useCallback, useMemo } from "react";
import { MessageCircleQuestion } from "lucide-react";
import { cn } from "@/lib/utils";
import { useChatStore, useIsConversationRunning } from "@/stores/chat-store";
import {
  FOLLOW_UP_SHEET_MAX_QUESTIONS,
  useFollowUpQuestions,
  useWriterRequests,
} from "@/hooks/use-follow-up-questions";
import {
  FOLLOW_UP_COPY,
  pendingFollowUpQuestions,
  pendingSheetIds,
} from "@/lib/contracts/follow-up-questions";

interface PendingQuestionsPillProps {
  conversationId: string;
  className?: string;
}

/**
 * «الأسئلة المعلقة (n)» — just above the message box (search_assessor_threads.md
 * §15, D28): the questions the user skipped, or left behind by typing something
 * else, across the whole conversation. A tap opens the same sheet on them
 * («حاسم» and oldest first, at most 10 a time). Renders nothing when there are
 * none.
 */
export function PendingQuestionsPill({ conversationId, className }: PendingQuestionsPillProps) {
  const { questions } = useFollowUpQuestions(conversationId);
  const pending = useMemo(() => pendingFollowUpQuestions(questions), [questions]);
  const requests = useWriterRequests(conversationId);
  const openSheet = useChatStore((s) => s.openFollowUpSheet);
  // Answers sent into a running turn would be absorbed: wait for it to end.
  const isRunning = useIsConversationRunning(conversationId);

  const handleOpen = useCallback(() => {
    openSheet(
      conversationId,
      pendingSheetIds(pending, requests ?? []).slice(0, FOLLOW_UP_SHEET_MAX_QUESTIONS),
      "pill",
    );
  }, [openSheet, conversationId, pending, requests]);

  if (pending.length === 0) return null;

  return (
    <div dir="rtl" className={cn("flex", className)}>
      <button
        type="button"
        onClick={handleOpen}
        disabled={isRunning}
        data-testid="pending-questions-pill"
        className={cn(
          "inline-flex h-8 max-w-full items-center gap-1.5 rounded-full border border-border bg-card px-3",
          "text-xs font-semibold tabular-nums text-foreground shadow-xs",
          "transition-colors hover:border-border-strong hover:bg-accent",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
          "disabled:pointer-events-none disabled:opacity-60",
          // Touch target below `md`.
          "max-md:h-9",
        )}
      >
        <MessageCircleQuestion className="h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
        <span className="truncate">{FOLLOW_UP_COPY.pendingPill(pending.length)}</span>
      </button>
    </div>
  );
}
