"use client";

import { useCallback, useEffect } from "react";
import { X, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { ApiClientError } from "@/lib/api";
import { useSendMessage, type FollowUpSendPayload } from "@/hooks/use-chat";
import { useChatStore } from "@/stores/chat-store";
import { useSidebarStore } from "@/stores/sidebar-store";
import { useConversationDetail } from "@/hooks/use-conversations";
import { demoKeyOf, isDemoConversation } from "@/hooks/use-demo-conversation";
import { MessageList } from "@/components/chat/MessageList";
import { ConversationNotFound } from "@/components/chat/ConversationNotFound";
import { ChatInput } from "@/components/chat/ChatInput";
import { FollowUpDock } from "@/components/chat/FollowUpDock";
import { ComposerTopLine } from "@/components/chat/ComposerTopLine";
import { useOpenDraft } from "@/hooks/use-open-draft";
import { DRAFT_COPY } from "@/lib/contracts/draft-threads";
import { QuotaBanner, type FreeTrialBlock } from "@/components/chat/QuotaBanner";
import { ConversationHeaderMenu } from "@/components/chat/ConversationHeaderMenu";
import type { PlanChoicePayload } from "@/lib/contracts/extended-plan";

interface ChatContainerProps {
  conversationId: string;
  className?: string;
}

export function ChatContainer({ conversationId, className }: ChatContainerProps) {
  const {
    sendMessage,
    stopStreaming,
    regenerateMessage,
    editAndResend,
    retryMessage,
    resendLastUserMessage,
  } = useSendMessage();
  // Per-conversation: an error from a stream running in another conversation
  // must not surface here.
  const error = useChatStore(
    (s) => s.errorByConversation[conversationId] ?? null,
  );
  const setError = useChatStore((s) => s.setError);
  const isWorkspaceOpen = useChatStore(
    (s) => s.workspaceByConversation[conversationId]?.isOpen ?? false,
  );
  const draftOpen = useOpenDraft(conversationId) !== null;
  const toggleWorkspace = useChatStore((s) => s.toggleWorkspace);
  // Desktop, sidebar folded: ChatLayoutClient's floating «فتح الشريط الجانبي»
  // sits at `top-3 start-3`, over this header's start. It folds by itself now
  // when a turn's first item opens the pane, so keep the title + menu clear.
  const isSidebarOpen = useSidebarStore((s) => s.isOpen);

  const { data: convData, error: convError } = useConversationDetail(conversationId);
  const conversation = convData?.conversation;
  // 404 = this browser may not open this conversation: a stale route from an
  // account switch, a bookmark into a deleted thread, someone else's link. The
  // error used to be swallowed here, so the page rendered an empty thread with
  // a working composer and the user only found out on send. The query client
  // does not retry 401/403/404 (providers.tsx), so this is settled, not a blip.
  const isNotFound =
    convError instanceof ApiClientError && convError.status === 404;
  const caseId = conversation?.case_id ?? null;
  // Read-only shared demo conversation: the ⋯ menu drops star / rename /
  // delete (all refused server-side, all shared) for a per-user «إخفاء».
  const isDemo = isDemoConversation(conversation);

  const handleSend = useCallback(
    (content: string) => {
      void sendMessage({ conversationId, content, caseId });
    },
    [sendMessage, conversationId, caseId]
  );

  // «بحث شامل» plan card: a button is a normal send whose text is the
  // button's label, plus the choice the backend resumes the paused run with.
  // Resolves when the send ends, so the card can release its local lock.
  const handlePlanChoice = useCallback(
    (choice: PlanChoicePayload, label: string) =>
      sendMessage({ conversationId, content: label, caseId, planChoice: choice }),
    [sendMessage, conversationId, caseId]
  );

  // «أسئلة المتابعة» sheet: its answers go out as ONE ordinary user message —
  // the «السؤال من ريحان / الجواب من المستخدم» text, plus the answers
  // themselves so the backend can mark the
  // questions (search_assessor_threads.md §15.4 e).
  const handleSendAnswers = useCallback(
    (content: string, followUp: FollowUpSendPayload) => {
      void sendMessage({ conversationId, content, caseId, followUp });
    },
    [sendMessage, conversationId, caseId]
  );

  const handleDismissError = useCallback(() => {
    setError(conversationId, null);
  }, [setError, conversationId]);

  const handleStop = useCallback(() => {
    stopStreaming(conversationId);
  }, [stopStreaming, conversationId]);

  const handleRegenerate = useCallback(
    (messageId: string) => {
      void regenerateMessage({ conversationId, messageId, caseId });
    },
    [regenerateMessage, conversationId, caseId]
  );

  const handleEditResend = useCallback(
    (messageId: string, newContent: string) => {
      void editAndResend({ conversationId, messageId, newContent, caseId });
    },
    [editAndResend, conversationId, caseId]
  );

  const handleRetry = useCallback(
    (messageId: string) => {
      void retryMessage({ conversationId, messageId, caseId });
    },
    [retryMessage, conversationId, caseId]
  );

  // The free week was claimed at a limit: carry on with what was refused. A
  // points block saved nothing, so the message is still in the composer. A
  // deep-search refusal saved the turn, so the message is in the thread.
  const handleFreeTrialClaimed = useCallback(
    (block: FreeTrialBlock) => {
      if (block === "quota") {
        useChatStore.getState().requestComposerSend(conversationId);
        return;
      }
      void resendLastUserMessage({ conversationId, caseId });
    },
    [resendLastUserMessage, conversationId, caseId]
  );

  // A «المحادثة غير موجودة» left over from a send that 404'd is redundant
  // with the panel below, which says it better.
  useEffect(() => {
    if (isNotFound) setError(conversationId, null);
  }, [isNotFound, setError, conversationId]);

  // Before the composer, deliberately: nothing typed here can ever be sent, and
  // MessageList / ChatInput are not mounted at all — so no message fetch, no
  // upload target, and no second 404 from the same dead id.
  if (isNotFound) {
    return <ConversationNotFound className={className} />;
  }

  return (
    <div className={cn("flex flex-col h-full", className)}>
      <div
        dir="rtl"
        lang="ar"
        // `max-md:ps-12` clears the fixed hamburger the sidebar parks at
        // `top-3 start-3` on a phone — without it «المحادثة» and its ⋯ menu
        // render underneath the button and are unreachable.
        className={cn(
          "flex items-center justify-between border-b px-4 py-2 shrink-0 max-md:ps-12",
          !isSidebarOpen && "md:ps-14",
        )}
      >
        <div className="flex items-center gap-1">
          <h2 className="text-sm font-medium text-muted-foreground">المحادثة</h2>
          {conversation && (
            <ConversationHeaderMenu
              conversationId={conversationId}
              title={conversation.title_ar || "محادثة جديدة"}
              isStarred={conversation.is_starred}
              isDemo={isDemo}
              demoKey={demoKeyOf(conversation)}
            />
          )}
        </div>
        <Button
          variant={isWorkspaceOpen ? "secondary" : "ghost"}
          size="sm"
          onClick={() => toggleWorkspace(conversationId)}
          className="gap-1.5 text-xs"
          aria-label={isWorkspaceOpen ? "إغلاق لوحة المخرجات" : "فتح لوحة المخرجات"}
        >
          <FileText className="h-4 w-4" />
          <span className="hidden sm:inline">المخرجات</span>
        </Button>
      </div>

      <QuotaBanner
        conversationId={conversationId}
        onFreeTrialClaimed={handleFreeTrialClaimed}
      />

      {error && (
        <div
          dir="rtl"
          lang="ar"
          className="flex items-center justify-between gap-2 border-b border-destructive/20 bg-destructive/10 px-4 py-2"
        >
          <p className="text-sm text-destructive">{error}</p>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6 shrink-0 text-destructive hover:text-destructive"
            onClick={handleDismissError}
            aria-label="إغلاق"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      )}

      <MessageList
        conversationId={conversationId}
        className="flex-1 min-h-0"
        onRegenerate={handleRegenerate}
        onEditResend={handleEditResend}
        onRetry={handleRetry}
        onPlanChoice={handlePlanChoice}
      />

      {/* The composer, and the «أسئلة المتابعة» sheet over it when open. */}
      <FollowUpDock
        conversationId={conversationId}
        onSendAnswers={handleSendAnswers}
      >
        <ChatInput
          onSend={handleSend}
          onStop={handleStop}
          caseId={caseId}
          conversationId={conversationId}
          topSlot={<ComposerTopLine conversationId={conversationId} />}
          placeholder={draftOpen ? DRAFT_COPY.placeholder : undefined}
        />
      </FollowUpDock>
    </div>
  );
}
