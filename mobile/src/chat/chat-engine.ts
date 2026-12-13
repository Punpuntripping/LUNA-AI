import type { QueryClient } from "@tanstack/react-query";

import type { FollowUpQuestion } from "@contracts";

import { listMessages, MESSAGE_PAGE_SIZE } from "@/api/messages";
import { openMessageStream } from "@/api/stream";
import { listConversationWorkspace } from "@/api/workspace";
import { parkAfterMessage } from "@/follow-up/model";
import { followUps } from "@/follow-up/runtime";
import { queryClient } from "@/lib/query-client";

import { conversationKeys, followUpKeys, messageKeys, workspaceKeys } from "./keys";
import type { ChatCacheAdapter, MessagesData } from "./message-cache";
import { createChatEngine, type ChatEngine } from "./run-send";
import { streamStore } from "./stream-store";

// Production wiring of the pure send engine: TanStack cache + expo/fetch
// stream + the app's stream store. One engine for the whole app (sends in
// different conversations run side by side; it keys everything per id).

export function createQueryCacheAdapter(qc: QueryClient): ChatCacheAdapter {
  return {
    getMessages: (id) => qc.getQueryData<MessagesData>(messageKeys.list(id)),
    setMessages: (id, updater) => {
      qc.setQueryData<MessagesData>(messageKeys.list(id), (old) => updater(old));
    },
    cancelMessages: (id) => qc.cancelQueries({ queryKey: messageKeys.list(id) }),
    invalidateMessages: (id) => {
      void qc.invalidateQueries({ queryKey: messageKeys.list(id) });
    },
    invalidateConversationLists: () => {
      void qc.invalidateQueries({ queryKey: conversationKeys.lists() });
    },
    invalidateWorkspace: (id) => {
      void qc.invalidateQueries({ queryKey: workspaceKeys.byConversation(id) });
    },
    invalidateWorkspaceItem: (itemId) => {
      // Exact: the item's signed-file URL (`[...detail, "file"]`) is unaffected.
      void qc.invalidateQueries({ queryKey: workspaceKeys.detail(itemId), exact: true });
    },
    fetchLatestMessages: (id) => listMessages(id, { limit: MESSAGE_PAGE_SIZE }),
    lookupWorkspaceItems: async (id, itemIds) => {
      const res = await qc.fetchQuery({
        queryKey: workspaceKeys.byConversation(id),
        queryFn: () => listConversationWorkspace(id),
        staleTime: 0,
      });
      const wanted = new Set(itemIds);
      return res.items
        .filter((item) => wanted.has(item.item_id))
        .map((item) => {
          const subtype = (item.metadata as { subtype?: unknown } | undefined)?.subtype;
          return {
            item_id: item.item_id,
            kind: item.kind ?? null,
            title: item.title ?? "",
            subtype: typeof subtype === "string" ? subtype : null,
          };
        });
    },
    invalidateFollowUps: (id) => {
      void qc.invalidateQueries({ queryKey: followUpKeys.list(id), exact: true });
    },
    parkFollowUps: (id, answeredIds) => {
      qc.setQueryData<FollowUpQuestion[]>(followUpKeys.list(id), (old) => parkAfterMessage(old, answeredIds));
    },
  };
}

export const chatEngine: ChatEngine = createChatEngine({
  openStream: openMessageStream,
  cache: createQueryCacheAdapter(queryClient),
  store: streamStore,
  followUps,
});
