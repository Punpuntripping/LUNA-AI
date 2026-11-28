import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import type { FileMatch, FileMatchDecision, FileMatchRequest, WorkspaceItemListResponse } from "@contracts";

import { workspaceKeys } from "@/chat/keys";
import { useFileMatch } from "@/files/use-files";

import { decisionsFor, dropMatch, enqueueMatch, shouldProposeMatch, type FileMatchItem } from "./file-match";

// #12 — port of the web's hooks/use-file-match-queue.ts: ask `POST
// /files/match` for a picked file and queue a question per match in ONE popup.
// Files matched in quick succession join the open popup; once it resolves, the
// next match opens a fresh one (`dialogKey`).
//
// Never in the upload's way: `check` is fire-and-forget, runs beside the
// upload, and a failed or slow call is dropped silently. Same-conversation
// copies only (`shouldProposeMatch`).

export interface FileMatchQueueOptions {
  /** `useFilesEnabled()` — false → `check` does nothing (no request). */
  enabled: boolean;
  /** The conversation the chips belong to (its workspace list is read to
   *  never propose a «ننصح بإعادة إرفاق هذا الملف» file). */
  conversationId: string | null;
  /** Is this chip still waiting in the composer (not removed, not sent)?
   *  Asked when the match answer lands. */
  isStillPending: (key: string) => boolean;
  /** One call per file when the popup resolves (closed = «رفع نسخة جديدة»). */
  onDecision: (key: string, match: FileMatch, decision: FileMatchDecision) => void;
}

export interface FileMatchQueue {
  check: (key: string, request: FileMatchRequest | null) => void;
  /** Close without answers — every queued file keeps its new upload. */
  dismissAll: () => void;
  /** A chip left the composer: drop its question. */
  drop: (key: string) => void;
  /** The popup's questions (open while non-empty). */
  items: FileMatchItem[];
  /** Fired once per showing with the answers (missing = «رفع نسخة جديدة»). */
  resolve: (decisions: Record<string, FileMatchDecision>) => void;
  /** Changes per showing, so each popup starts clean (mount with `key`). */
  dialogKey: string;
}

export function useFileMatchQueue({ enabled, conversationId, isStillPending, onDecision }: FileMatchQueueOptions): FileMatchQueue {
  const qc = useQueryClient();
  const { mutateAsync: askMatch } = useFileMatch();
  // The ref is the source of truth (several answers can land in one tick);
  // the state mirrors it for rendering.
  const queueRef = useRef<FileMatchItem[]>([]);
  const [items, setItems] = useState<FileMatchItem[]>([]);
  const [showing, setShowing] = useState(0);
  const setQueue = useCallback((next: FileMatchItem[]) => {
    queueRef.current = next;
    setItems(next);
  }, []);

  // Latest callbacks without re-creating `check` on every render.
  const optionsRef = useRef({ conversationId, isStillPending, onDecision });
  useEffect(() => {
    optionsRef.current = { conversationId, isStillPending, onDecision };
  });

  const reattachAdvised = useCallback(
    (itemId: string): boolean => {
      const convo = optionsRef.current.conversationId;
      if (!convo) return false;
      const list = qc.getQueryData<WorkspaceItemListResponse>(workspaceKeys.byConversation(convo));
      return list?.items.some((i) => i.item_id === itemId && i.reattach_advised === true) ?? false;
    },
    [qc],
  );

  const check = useCallback(
    (key: string, request: FileMatchRequest | null) => {
      if (!enabled || !request) return;
      askMatch(request)
        .then((res) => {
          const match = res?.match;
          const propose = shouldProposeMatch(match, {
            stillPending: optionsRef.current.isStillPending(key),
            reattachAdvised: !!match?.item_id && reattachAdvised(match.item_id),
          });
          if (!propose) return;
          setQueue(enqueueMatch(queueRef.current, { key, match }));
        })
        .catch(() => undefined);
    },
    [enabled, askMatch, reattachAdvised, setQueue],
  );

  const resolve = useCallback(
    (decisions: Record<string, FileMatchDecision>) => {
      const queued = queueRef.current;
      setQueue([]);
      setShowing((n) => n + 1);
      for (const d of decisionsFor(queued, decisions)) optionsRef.current.onDecision(d.key, d.match, d.decision);
    },
    [setQueue],
  );

  const dismissAll = useCallback(() => {
    if (queueRef.current.length > 0) resolve({});
  }, [resolve]);

  const drop = useCallback(
    (key: string) => {
      const current = queueRef.current;
      if (!current.some((i) => i.key === key)) return;
      const next = dropMatch(current, key);
      setQueue(next);
      // The last question left: the next popup must start clean.
      if (next.length === 0) setShowing((n) => n + 1);
    },
    [setQueue],
  );

  return { check, dismissAll, drop, items, resolve, dialogKey: `file-match-${showing}` };
}
