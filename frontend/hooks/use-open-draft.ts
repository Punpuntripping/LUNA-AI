import { useMemo } from "react";
import type { QueryClient } from "@tanstack/react-query";
import {
  useConversationWorkspace,
  useWorkspaceItem,
  workspaceKeys,
} from "@/hooks/use-workspace";
import { useWriterRequests } from "@/hooks/use-follow-up-questions";
import { useChatStore } from "@/stores/chat-store";
import {
  draftPosition,
  isThreadDraft,
  writerProgressLine,
  type DraftPosition,
} from "@/lib/contracts/draft-threads";
import { writerRequestOf } from "@/lib/contracts/follow-up-questions";
import type { WorkspaceItem, WorkspaceItemListResponse } from "@/types";

const NO_ITEMS: WorkspaceItem[] = [];

/** The draft on screen, and its place in its thread. null when what is open is
 *  not a draft of a thread (always so while the feature is off). */
export function useOpenDraft(
  conversationId: string | null | undefined,
): (DraftPosition & { item: WorkspaceItem }) | null {
  const openItemId = useChatStore((s) =>
    conversationId ? (s.workspaceByConversation[conversationId]?.openItemId ?? null) : null,
  );
  // Both are the pane's own queries: a cache read, not a second request.
  const { data: list } = useConversationWorkspace(openItemId ? (conversationId ?? undefined) : undefined);
  const { data: detail } = useWorkspaceItem(openItemId ?? undefined);
  return useMemo(() => {
    if (!openItemId) return null;
    const items = list?.items ?? NO_ITEMS;
    const item = items.find((i) => i.item_id === openItemId) ?? (detail?.item_id === openItemId ? detail : null);
    const position = draftPosition(item, items);
    return item && position ? { ...position, item } : null;
  }, [openItemId, list, detail]);
}

/** The same draft's id at the moment of a send, read off the caches. */
export function openDraftId(qc: QueryClient, conversationId: string): string | null {
  const id = useChatStore.getState().workspaceByConversation[conversationId]?.openItemId;
  if (!id) return null;
  const item =
    qc
      .getQueryData<WorkspaceItemListResponse>(workspaceKeys.byConversation(conversationId))
      ?.items.find((i) => i.item_id === id) ??
    qc.getQueryData<WorkspaceItem>(workspaceKeys.detail(id));
  return isThreadDraft(item) ? id : null;
}

/** What the writer is doing now («الكاتب يكتب المسودة 2…»), or null. */
export function useWriterLine(conversationId: string | null | undefined, draftOpen: boolean): string | null {
  const progress = useChatStore((s) =>
    conversationId ? (s.streams[conversationId]?.writerProgress ?? null) : null,
  );
  return writerProgressLine(progress, draftOpen);
}

/** The writer's sheet is up: it waits for answers about the draft on screen. */
export function useWriterIsAsking(conversationId: string): boolean {
  const sheet = useChatStore((s) => s.followUpSheetByConversation[conversationId]);
  const requests = useWriterRequests(conversationId);
  return sheet !== undefined && writerRequestOf(requests ?? [], sheet.questionIds) !== undefined;
}
