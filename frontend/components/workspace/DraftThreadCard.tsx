"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, FileText } from "lucide-react";
import { cn, getRelativeTimeAr } from "@/lib/utils";
import { useChatStore } from "@/stores/chat-store";
import { trackWiOpened } from "@/components/analytics/run-tracker";
import { DraftBaseLink } from "@/components/workspace/DraftBar";
import { workspaceCardLabel } from "@/lib/workspace-labels";
import {
  DRAFT_COPY,
  basedOnDraftNo,
  type DraftThread,
} from "@/lib/contracts/draft-threads";
import type { WorkspaceItem } from "@/types";

interface DraftThreadCardProps {
  thread: DraftThread;
  onOpen?: (itemId: string) => void;
}

const FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring";

/**
 * One document in «المسودات»: the latest draft on the card, the earlier ones
 * peeking out behind it until they are asked for
 * (.claude/plans/writer_lead_drafts.md §3.7).
 */
export function DraftThreadCard({ thread, onOpen }: DraftThreadCardProps) {
  const { latest, base } = thread;
  const conversationId = latest.conversation_id;
  const openWorkspaceItem = useChatStore((s) => s.openWorkspaceItem);
  const earlier = thread.drafts.slice(0, -1).reverse();

  // A chip in the chat rings a card (`highlightWorkspaceItem`): any draft of the
  // thread rings this one, and an earlier draft is shown for it.
  const highlightedId = useChatStore((s) => {
    const id = conversationId
      ? s.workspaceByConversation[conversationId]?.highlightedItemId
      : null;
    return id && thread.drafts.some((d) => d.item_id === id) ? id : null;
  });
  const [expanded, setExpanded] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!highlightedId) return;
    if (highlightedId !== latest.item_id) setExpanded(true);
    rootRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [highlightedId, latest.item_id]);

  function open(item: WorkspaceItem) {
    // `wi_opened`, like WorkspaceCard: a card the user chose to read.
    trackWiOpened(item.item_id, item.kind, item.created_at);
    if (onOpen) onOpen(item.item_id);
    else if (item.conversation_id) openWorkspaceItem(item.conversation_id, item.item_id);
  }

  const subtype = (latest.metadata as { subtype?: string } | undefined)?.subtype;
  const showEarlier = earlier.length > 0 && expanded;

  return (
    <div ref={rootRef} className="relative" data-testid="draft-thread">
      <div
        id={`workspace-item-${latest.item_id}`}
        className={cn(
          "relative z-[2] rounded-lg border bg-card transition-[box-shadow,border-color] duration-300",
          "[&:has([data-hit]:hover)]:border-border-strong",
          highlightedId && "ring-2 ring-primary ring-offset-2 ring-offset-background",
        )}
      >
        <button
          type="button"
          data-hit=""
          onClick={() => open(latest)}
          className={cn("flex w-full gap-3 rounded-lg px-3 pb-2.5 pt-3 text-start", FOCUS)}
        >
          <FileText className="mt-1 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-semibold leading-relaxed text-foreground">
              {latest.title}
            </span>
            <span className="mt-1 flex flex-wrap items-center gap-y-1 text-xs tabular-nums text-muted-foreground">
              <span className="me-2 inline-flex items-center rounded-full bg-info px-2 py-px font-medium text-info-fg">
                {workspaceCardLabel(latest.kind, subtype)}
              </span>
              <span className="font-semibold text-foreground">
                {DRAFT_COPY.no(latest.draft_no as number)}
              </span>
              <DraftMeta draft={latest} thread={thread} />
            </span>
          </span>
        </button>

        {base && (
          <DraftBaseLink
            base={base}
            onOpen={() => open(base)}
            className="pb-2.5 pe-10 ps-3"
          />
        )}

        {earlier.length > 0 && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            aria-expanded={expanded}
            data-testid="earlier-drafts-toggle"
            className={cn(
              "flex w-full items-center gap-1.5 rounded-b-lg border-t px-3 py-1.5 text-xs font-medium text-text-secondary",
              "transition-colors hover:bg-accent max-md:py-2.5",
              FOCUS,
            )}
          >
            {expanded ? (
              <ChevronUp className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {expanded ? DRAFT_COPY.hideEarlier : DRAFT_COPY.earlierCount(earlier.length)}
          </button>
        )}
      </div>

      {/* The drafts behind the card: one edge, or two for more than one. */}
      {earlier.length > 0 && !expanded && (
        <div aria-hidden="true">
          <div className="relative z-[1] mx-2.5 -mt-px h-[7px] rounded-b-lg border border-t-0 bg-surface-2" />
          {earlier.length > 1 && (
            <div className="mx-5 -mt-px h-[7px] rounded-b-lg border border-t-0 bg-surface-3" />
          )}
        </div>
      )}

      {showEarlier && (
        <ul className="ms-5 space-y-1.5 border-s-2 pb-1 pe-0 ps-2.5 pt-2">
          {earlier.map((draft) => (
            <li key={draft.item_id}>
              <button
                type="button"
                id={`workspace-item-${draft.item_id}`}
                onClick={() => open(draft)}
                className={cn(
                  "block w-full rounded-lg border bg-surface-2 px-3 py-2 text-start transition-colors hover:border-border-strong",
                  FOCUS,
                  highlightedId === draft.item_id && "border-primary",
                )}
              >
                <span className="text-sm font-semibold text-foreground">
                  {DRAFT_COPY.no(draft.draft_no as number)}
                </span>
                <span className="mt-px flex flex-wrap items-center text-xs tabular-nums text-muted-foreground">
                  <DraftMeta draft={draft} thread={thread} leading />
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** «ملخّصة إلى النصف · مبنية على المسودة 1 · منذ ساعة». `leading`: nothing is
 *  before it on the line, so its first part carries no «·». */
function DraftMeta({
  draft,
  thread,
  leading = false,
}: {
  draft: WorkspaceItem;
  thread: DraftThread;
  leading?: boolean;
}) {
  const from = basedOnDraftNo(draft, thread);
  const parts = [
    draft.change_label,
    from === null ? null : DRAFT_COPY.basedOnDraft(from),
    getRelativeTimeAr(draft.created_at),
  ].filter((p): p is string => !!p);
  return (
    <>
      {parts.map((part, i) => (
        <span key={part}>
          {(i > 0 || !leading) && (
            <span aria-hidden="true" className="mx-1.5">
              ·
            </span>
          )}
          {part}
        </span>
      ))}
    </>
  );
}
