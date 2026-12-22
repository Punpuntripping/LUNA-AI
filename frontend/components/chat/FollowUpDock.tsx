"use client";

import { useCallback, useEffect, useMemo, useRef, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { useChatStore } from "@/stores/chat-store";
import type { FollowUpSendPayload } from "@/hooks/use-chat";
import {
  useFollowUpQuestions,
  useParkFollowUpQuestions,
  useWriterRequests,
} from "@/hooks/use-follow-up-questions";
import { useIsDemoConversation } from "@/hooks/use-demo-conversation";
import { CHAT_SHARE_FOR_SEARCH } from "@/lib/workspace-split";
import { trackChatSend } from "@/components/analytics/run-tracker";
import {
  FollowUpQuestionsSheet,
  type FollowUpSheetResult,
} from "@/components/chat/FollowUpQuestionsSheet";
import { writerRequestOf, type FollowUpQuestion } from "@/lib/contracts/follow-up-questions";

/** Set on <html>: how tall the composer (or the sheet over it) is now. */
export const CHAT_DOCK_HEIGHT_VAR = "--chat-dock-height";

interface FollowUpDockProps {
  conversationId: string;
  /** Send the sheet's answers as ONE ordinary user message. */
  onSendAnswers: (content: string, followUp: FollowUpSendPayload) => void;
  /** The composer. It stays mounted under the sheet — its draft and chips survive. */
  children: ReactNode;
}

/**
 * Resolves once the conversation has no send in flight. The sheet opens the
 * moment its questions arrive — a beat BEFORE the reply's `done` — and a send
 * into a turn that is still closing would be absorbed as a duplicate.
 */
function waitForConversationIdle(conversationId: string, timeoutMs = 30_000): Promise<void> {
  const running = () => conversationId in useChatStore.getState().streams;
  if (!running()) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => {
      window.clearTimeout(timer);
      unsubscribe();
      resolve();
    };
    const timer = window.setTimeout(finish, timeoutMs);
    const unsubscribe = useChatStore.subscribe(() => {
      if (!running()) finish();
    });
  });
}

/**
 * The bottom of the chat column: the composer, and — when this conversation's
 * «أسئلة المتابعة» sheet is open — the sheet over it
 * (search_assessor_threads.md §15.5).
 *
 * Both sit in the SAME grid cell, so the dock is as tall as the taller of the
 * two: an open sheet takes its room from the message list above (which stays
 * pinned to its end, see MessageList) instead of covering the reply that
 * asked. The composer underneath is hidden and inert, never unmounted.
 *
 * Which sheet is open is chat-store state (`followUpSheetByConversation`); the
 * questions come from the TanStack cache. The sheet reads its questions once,
 * on mount, and is keyed by the open's `nonce`.
 */
export function FollowUpDock({ conversationId, onSendAnswers, children }: FollowUpDockProps) {
  const sheet = useChatStore((s) => s.followUpSheetByConversation[conversationId]);
  const closeSheet = useChatStore((s) => s.closeFollowUpSheet);
  // The shared demo conversation is read-only: it has no questions to answer.
  const isDemo = useIsDemoConversation(conversationId);
  const { questions } = useFollowUpQuestions(conversationId, { enabled: !isDemo });
  const { mutate: parkQuestions } = useParkFollowUpQuestions(conversationId);

  const sheetQuestions = useMemo<FollowUpQuestion[]>(() => {
    if (!sheet) return [];
    const byId = new Map(questions.map((q) => [q.question_id, q]));
    return sheet.questionIds.flatMap((id) => {
      const q = byId.get(id);
      return q ? [q] : [];
    });
  }, [sheet, questions]);

  const sheetNonce = sheet?.nonce;
  // «أسئلة الكاتب»: null while the writer's questions are off for this user.
  const requests = useWriterRequests(conversationId);
  const writerRequest = sheet && writerRequestOf(requests ?? [], sheet.questionIds);

  // Beside an open draft the chat may be a narrow column (25%): give it the
  // room a sheet needs, as a search's sheet has.
  const asksWriter = writerRequest !== undefined;
  useEffect(() => {
    const chat = useChatStore.getState();
    if (asksWriter && chat.splitRatio < CHAT_SHARE_FOR_SEARCH) {
      chat.requestChatShare(CHAT_SHARE_FOR_SEARCH);
    }
  }, [asksWriter]);

  // On a phone an open draft covers the chat down to this dock, so its height is
  // published for the overlay (ChatLayoutClient).
  const dockRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const dock = dockRef.current;
    if (!dock || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement;
    const observer = new ResizeObserver(() => {
      root.style.setProperty(CHAT_DOCK_HEIGHT_VAR, `${dock.offsetHeight}px`);
    });
    observer.observe(dock);
    return () => {
      observer.disconnect();
      root.style.removeProperty(CHAT_DOCK_HEIGHT_VAR);
    };
  }, []);

  // The sheet goes away without a message — ✕ / Esc, or every question
  // skipped. What it names moves to «الأسئلة المعلقة» with one PATCH (the
  // questions skipped so far, or all of them; rows already pending need
  // nothing). Answers given before a ✕ are dropped, not sent.
  const handleClose = useCallback(
    (parkQuestionIds: string[]) => {
      if (parkQuestionIds.length > 0) parkQuestions(parkQuestionIds);
      closeSheet(conversationId);
    },
    [parkQuestions, closeSheet, conversationId],
  );

  const handleSubmit = useCallback(
    async (result: FollowUpSheetResult) => {
      await waitForConversationIdle(conversationId);
      // Closed (✕) while it waited: the user changed their mind — send nothing.
      const current = useChatStore.getState().followUpSheetByConversation[conversationId];
      if (!current || current.nonce !== sheetNonce) return;
      // A user submit like any other: t₀ of the run it starts.
      trackChatSend({
        conversationId,
        hasAttachment: result.attachmentIds.length > 0,
      });
      // `sendMessage` closes the sheet as it starts.
      onSendAnswers(result.content, {
        questionAnswers: result.questionAnswers,
        skippedQuestionIds: result.skippedQuestionIds,
        attachmentIds: result.attachmentIds,
        attachments: result.attachments,
        writerChoice: result.writerChoice,
      });
    },
    [conversationId, sheetNonce, onSendAnswers],
  );

  const isSheetOpen = sheet !== undefined;

  return (
    <div ref={dockRef} className="relative grid shrink-0 grid-cols-1">
      <div
        className={cn("col-start-1 row-start-1 min-w-0 self-end", isSheetOpen && "invisible")}
        // Covered by the sheet: out of the tab order and the accessibility tree.
        inert={isSheetOpen}
      >
        {children}
      </div>
      {sheet && (
        <FollowUpQuestionsSheet
          key={sheet.nonce}
          conversationId={conversationId}
          questions={sheetQuestions}
          onClose={handleClose}
          onSubmit={handleSubmit}
          writerRequest={writerRequest}
          nameSearch={requests !== null}
          className="col-start-1 row-start-1 min-w-0 self-end"
        />
      )}
    </div>
  );
}
