"use client";

import { ArrowLeft, ArrowRight, Link2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useChatStore } from "@/stores/chat-store";
import { useOpenDraft, useWriterIsAsking, useWriterLine } from "@/hooks/use-open-draft";
import { DRAFT_COPY, basedOnDraftNo } from "@/lib/contracts/draft-threads";
import type { WorkspaceItem } from "@/types";

/** The writer is writing over this draft, or waits for answers about it: moving
 *  between drafts then would change what the request is about. */
export function useDraftNavigationLocked(conversationId: string): boolean {
  const asking = useWriterIsAsking(conversationId);
  const writing = useWriterLine(conversationId, true) !== null;
  return asking || writing;
}

/**
 * The top of an open draft: which one it is, what changed, back and forward, and
 * «أنت تقرأ مسودة سابقة…» on any but the latest. Renders nothing for an item
 * that is not a draft of a thread.
 */
export function DraftBar({ conversationId }: { conversationId: string }) {
  const draft = useOpenDraft(conversationId);
  const locked = useDraftNavigationLocked(conversationId);
  const openWorkspaceItem = useChatStore((s) => s.openWorkspaceItem);
  if (!draft) return null;

  const { item, thread, no, of, isLatest, previous, next } = draft;
  const from = basedOnDraftNo(item, thread);
  const sub = [item.change_label, from === null ? null : DRAFT_COPY.basedOnDraft(from)]
    .filter(Boolean)
    .join(" · ");
  const go = (target: WorkspaceItem | null) => () => {
    if (target) openWorkspaceItem(conversationId, target.item_id);
  };

  return (
    <>
      <div
        dir="rtl"
        data-testid="draft-bar"
        className="flex shrink-0 flex-wrap items-center gap-x-3.5 gap-y-2 border-b px-4 py-2.5 max-md:px-3 max-md:py-2"
      >
        <div className="min-w-[190px] flex-1" aria-live="polite">
          <div className="flex flex-wrap items-center gap-2 tabular-nums">
            <strong className="text-base font-bold text-foreground">{DRAFT_COPY.noOf(no, of)}</strong>
            {of !== null && (
              <span
                className={cn(
                  "inline-flex items-center rounded-full px-2 py-px text-xs font-medium",
                  isLatest ? "bg-brand-soft text-brand-soft-fg" : "bg-warning text-warning-fg",
                )}
              >
                {isLatest ? DRAFT_COPY.latest : DRAFT_COPY.earlier}
              </span>
            )}
          </div>
          {sub && <p className="mt-0.5 text-xs tabular-nums text-muted-foreground">{sub}</p>}
        </div>
        {of !== null && (
          <div className="flex gap-1.5 max-md:w-full">
            <Button
              variant="outline"
              size="sm"
              className={NAV_BUTTON}
              onClick={go(previous)}
              disabled={!previous || locked}
              data-testid="draft-previous"
            >
              {/* RTL: «back» points right. */}
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
              {DRAFT_COPY.back}
            </Button>
            <Button
              variant="outline"
              size="sm"
              className={NAV_BUTTON}
              onClick={go(next)}
              disabled={!next || locked}
              data-testid="draft-next"
            >
              {DRAFT_COPY.forward}
              <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            </Button>
          </div>
        )}
        {thread.base && (
          <DraftBaseLink
            base={thread.base}
            onOpen={go(thread.base)}
            disabled={locked}
            className="w-full"
          />
        )}
      </div>
      {!isLatest && (
        <p
          dir="rtl"
          data-testid="earlier-draft-notice"
          className="shrink-0 bg-warning px-4 py-1.5 text-xs leading-relaxed text-warning-fg"
        >
          {DRAFT_COPY.earlierNotice}
        </p>
      )}
    </>
  );
}

const NAV_BUTTON = "gap-1.5 border-border-strong bg-transparent font-medium max-md:h-10 max-md:flex-1 max-md:px-2 max-md:text-sm";

/** «مبنية على: خطاب الموقف القانوني للموكلة، المسودة 3» */
export function DraftBaseLink({
  base,
  onOpen,
  disabled,
  className,
}: {
  base: WorkspaceItem;
  onOpen: () => void;
  disabled?: boolean;
  className?: string;
}) {
  return (
    <div className={cn("flex items-baseline gap-1.5 text-xs leading-relaxed text-muted-foreground", className)}>
      <Link2 className="h-3 w-3 shrink-0 self-center" aria-hidden="true" />
      <span>
        {DRAFT_COPY.basedOn}{" "}
        <button
          type="button"
          onClick={onOpen}
          disabled={disabled}
          data-testid="draft-base"
          className={cn(
            "text-start font-medium text-foreground underline decoration-border-strong underline-offset-4",
            "transition-colors hover:decoration-current disabled:pointer-events-none max-md:py-1.5",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          {DRAFT_COPY.reference(base.title, base.draft_no as number)}
        </button>
      </span>
    </div>
  );
}
