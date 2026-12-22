"use client";

import { Loader2, PenLine } from "lucide-react";
import { PendingQuestionsPill } from "@/components/chat/PendingQuestionsPill";
import { useOpenDraft, useWriterLine } from "@/hooks/use-open-draft";
import { useFollowUpQuestions, useWriterRequests } from "@/hooks/use-follow-up-questions";
import { pendingSheetIds, writerRequestOf } from "@/lib/contracts/follow-up-questions";
import { DRAFT_COPY } from "@/lib/contracts/draft-threads";

/**
 * The line over the message box (.claude/plans/writer_lead_drafts.md §3.7): what
 * the writer is doing, else the draft on screen that a request applies to, else
 * «الأسئلة المعلقة». Questions the writer still waits for stay reachable beside
 * the draft too.
 */
export function ComposerTopLine({ conversationId }: { conversationId: string }) {
  const draft = useOpenDraft(conversationId);
  const writing = useWriterLine(conversationId, draft !== null);
  const { questions } = useFollowUpQuestions(conversationId);
  const requests = useWriterRequests(conversationId);

  if (writing) {
    return (
      <p
        dir="rtl"
        role="status"
        data-testid="writer-line"
        className="mb-2 flex items-center gap-1.5 text-xs tabular-nums text-muted-foreground"
      >
        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" aria-hidden="true" />
        {writing}
      </p>
    );
  }

  const pill = <PendingQuestionsPill conversationId={conversationId} className="mb-2" />;
  if (!draft) return pill;

  const writerAsks =
    requests !== null && writerRequestOf(requests, pendingSheetIds(questions, requests)) !== undefined;
  return (
    <>
      {writerAsks && pill}
      <p
        dir="rtl"
        data-testid="composer-target"
        className="mb-2 flex min-w-0 items-center gap-1.5 text-xs tabular-nums text-muted-foreground"
      >
        <PenLine className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span className="truncate">
          {DRAFT_COPY.target}{" "}
          <b className="font-semibold text-foreground">{DRAFT_COPY.no(draft.no)}</b>، {draft.item.title}
        </span>
      </p>
    </>
  );
}
