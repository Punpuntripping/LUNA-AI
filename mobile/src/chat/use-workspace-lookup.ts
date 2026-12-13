import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import type { Message, WorkspaceItemKind } from "@contracts";

import { listConversationWorkspace } from "@/api/workspace";
import { bodyCitesFiles } from "@/components/file-refs/file-refs-model";

import { workspaceKeys } from "./keys";

// id → kind for the conversation's workspace items, so a bubble knows which
// of its `artifact_ids` is the `agent_search` its `[n]` citations point at
// (plan R1, web MessageList.tsx `artifactLookup`). Same query key the send
// engine reads/invalidates, so a `workspace_item_created` refreshes it.
// Fetched only once some message carries artifact ids.

export type ArtifactKinds = ReadonlyMap<string, WorkspaceItemKind>;

/** What the «افتح ال…» button needs to name a card (web MessageList `artifactLookup`). */
export interface ArtifactInfo {
  kind: WorkspaceItemKind;
  subtype?: string;
  title: string;
  /** `wi_seq` — the «WI-3» alias the reply text itself may cite (web `artifactLookup`). */
  wiSeq: number | null;
  /** A report whose body cites the user's files (`[F3·S7]`) — only these are
   *  asked for their file refs by the button's «من مستنداتك» (web `hasFileRefs`). */
  citesFiles: boolean;
}
export type ArtifactInfoMap = ReadonlyMap<string, ArtifactInfo>;

export function useArtifactKinds(conversationId: string | undefined, enabled: boolean): ArtifactKinds {
  const info = useArtifactInfo(conversationId, enabled);
  return useMemo(() => {
    const map = new Map<string, WorkspaceItemKind>();
    for (const [id, entry] of info ?? []) map.set(id, entry.kind);
    return map;
  }, [info]);
}

/** `null` until the list has loaded (or while it is not asked for): the
 *  «افتح …» button holds back until then (`orderSourceIds`), so its count never
 *  jumps from 2 to 1 when a card turns out not to be an output. */
export function useArtifactInfo(conversationId: string | undefined, enabled: boolean): ArtifactInfoMap | null {
  const { data } = useQuery({
    queryKey: workspaceKeys.byConversation(conversationId ?? ""),
    queryFn: () => listConversationWorkspace(conversationId as string),
    enabled: !!conversationId && enabled,
    staleTime: 30_000,
  });
  return useMemo(() => {
    if (!data) return null;
    const map = new Map<string, ArtifactInfo>();
    for (const item of data?.items ?? []) {
      if (!item.kind) continue;
      const subtype = (item.metadata as { subtype?: unknown } | undefined)?.subtype;
      map.set(item.item_id, {
        kind: item.kind,
        subtype: typeof subtype === "string" ? subtype : undefined,
        title: item.title,
        wiSeq: item.wi_seq ?? null,
        citesFiles: item.kind === "agent_search" && bodyCitesFiles(item.content_md),
      });
    }
    return map;
  }, [data]);
}

/** First `agent_search` id among the message's artifacts (R1), or null. */
export function citationTarget(message: Pick<Message, "artifact_ids">, kinds: ArtifactKinds): string | null {
  for (const id of message.artifact_ids ?? []) if (kinds.get(id) === "agent_search") return id;
  return null;
}
