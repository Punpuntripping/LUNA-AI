"use client";

import { memo, useCallback } from "react";
import { ChevronLeft } from "lucide-react";
import { cn } from "@/lib/utils";
import { useChatStore, useIsConversationRunning } from "@/stores/chat-store";
import {
  FOLLOW_UP_SHEET_MAX_QUESTIONS,
  useWriterRequests,
} from "@/hooks/use-follow-up-questions";
import {
  FOLLOW_UP_COPY,
  WRITER_QUESTIONS_COPY,
  type FollowUpQuestion,
} from "@/lib/contracts/follow-up-questions";

interface FollowUpQuestionsLineProps {
  conversationId: string;
  /** This reply's open + pending questions (`questionsForMessage`). */
  questions: FollowUpQuestion[];
  className?: string;
}

/**
 * The line under the reply that asked («أسئلة متابعة نحتاج نعرفها قبل ما تكمل
 * الإجابة» + how many) — search_assessor_threads.md §15, D23. A tap reopens the
 * sheet on that reply's questions. It is there only while the reply still has
 * an open or pending question; MessageBubble does not render it otherwise.
 *
 * Mirrors the reference's «Asking a question ›» row: a status dot, the text,
 * a chevron — a line of the reply, not a button-shaped chip.
 */
export const FollowUpQuestionsLine = memo(function FollowUpQuestionsLine({
  conversationId,
  questions,
  className,
}: FollowUpQuestionsLineProps) {
  const openSheet = useChatStore((s) => s.openFollowUpSheet);
  // A run in flight absorbs any send, so the answers would go nowhere: the
  // line waits (dimmed) until the conversation is idle again.
  const isRunning = useIsConversationRunning(conversationId);

  // The writer asked: its questions, in its order. Once its wait is over they
  // are ordinary pending questions, so the line stops saying it waits.
  const requests = useWriterRequests(conversationId);
  const request = requests?.find((r) =>
    questions.some((q) => q.asked_by === "writer" && q.request_id === r.request_id),
  );
  const waits = request !== undefined && questions.some((q) => q.status === "open");
  // Its request was served and this question was left unanswered: still the
  // writer's, whoever answers it later.
  const byWriter = request !== undefined || questions.some((q) => q.asked_by === "writer");

  const handleOpen = useCallback(() => {
    openSheet(
      conversationId,
      (request?.question_ids ?? questions.map((q) => q.question_id)).slice(0, FOLLOW_UP_SHEET_MAX_QUESTIONS),
      "line",
    );
  }, [openSheet, conversationId, questions, request]);

  if (questions.length === 0) return null;

  return (
    <button
      type="button"
      onClick={handleOpen}
      disabled={isRunning}
      data-testid="follow-up-line"
      className={cn(
        "group flex max-w-full items-center gap-2 rounded-lg py-1 text-start text-sm font-medium",
        "text-muted-foreground transition-colors hover:text-foreground",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        "disabled:pointer-events-none disabled:opacity-60",
        // Touch target below `md`, same as the bubble's action bar.
        "max-md:min-h-9",
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "flex h-4 w-4 shrink-0 items-center justify-center rounded-full",
          byWriter ? "bg-info" : "bg-primary/20",
        )}
      >
        <span className={cn("h-2 w-2 rounded-full", byWriter ? "bg-info-fg" : "bg-primary")} />
      </span>
      <span className="min-w-0">
        {!byWriter
          ? FOLLOW_UP_COPY.line
          : waits
            ? WRITER_QUESTIONS_COPY.line
            : WRITER_QUESTIONS_COPY.title}
      </span>
      <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs font-semibold tabular-nums text-foreground">
        {request?.question_ids.length ?? questions.length}
      </span>
      <ChevronLeft
        className="h-4 w-4 shrink-0 transition-transform group-hover:-translate-x-0.5"
        aria-hidden="true"
      />
    </button>
  );
});
