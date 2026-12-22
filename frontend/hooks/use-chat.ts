import { useCallback } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { messagesApi } from "@/lib/api";
import { useChatStore } from "@/stores/chat-store";
import { useSidebarStore } from "@/stores/sidebar-store";
import { useEduStore } from "@/stores/edu-store";
import { useInstallNudgeStore } from "@/stores/install-nudge-store";
import { messageKeys } from "@/hooks/use-messages";
import { conversationKeys } from "@/hooks/use-conversations";
import { workspaceKeys } from "@/hooks/use-workspace";
import { isMobileViewport } from "@/hooks/use-media-query";
import { parseNextSteps } from "@/lib/next-steps";
import { chatShareForOpenedItem } from "@/lib/workspace-split";
import {
  RUN_AUTO_OPEN_START,
  cardToOpenAtDone,
  onCardCreated,
  type CreatedCard,
  type RunAutoOpen,
} from "@/lib/workspace-auto-open";
import { parseTemplatesUsed } from "@/lib/templates-used";
import { extraUsageNoticeFromEvent } from "@/lib/extra-usage";
import type { PlanChoicePayload } from "@/lib/contracts/extended-plan";
import type {
  FollowUpAnswer,
  SSEFollowUpQuestions,
  SSEFollowUpQuestionsPending,
} from "@/lib/contracts/follow-up-questions";
import {
  applyFollowUpSend,
  invalidateFollowUpQuestions,
  quietFollowUpPolls,
  receiveLiveFollowUpQuestions,
  startFollowUpPoll,
} from "@/hooks/use-follow-up-questions";
// Chat-depth analytics (product_analytics §3b). Every call below is
// fire-and-forget and individually guarded inside the tracker — a tracking
// failure must never touch the stream (T9).
import {
  getRunToken,
  noteRunAborted,
  noteRunFamily,
  noteRunStage,
  trackFirstToken,
  trackMessageStart,
  trackRunDone,
  trackRunFailed,
  trackRunPaused,
  trackWiCreated,
} from "@/components/analytics/run-tracker";
import { openDraftId } from "@/hooks/use-open-draft";
import { flushPendingEdits } from "@/lib/pending-edits";
import { isThreadDraft } from "@/lib/contracts/draft-threads";
import { useRunVisibility } from "@/components/analytics/useRunVisibility";
import type {
  Attachment,
  Message,
  MessageListResponse,
  NextStep,
  SSEMessageStart,
  SSEToken,
  SSEDone,
  SSEDuplicate,
  SSEQuotaExceeded,
  SSEParallelLimit,
  SSEDeepSearchGated,
  SSEPaidFeatureGated,
  SSEAgentProgress,
  SSEStatus,
  SSEOcrProgress,
  SSEAgentRunStarted,
  SSEAgentRunFinished,
  SSEAgentQuestion,
  SSEAgentResumed,
  SSEWorkspaceItemCreated,
  SSEWorkspaceItemUpdated,
  SSEWriterProgress,
  SSEWorkspaceItemLocked,
  SSEWorkspaceItemUnlocked,
  SSEReferencedExistingItem,
  SSENextSteps,
  SSETemplatesUsed,
  TemplateUsed,
  WorkspaceItem,
  WorkspaceItemListResponse,
} from "@/types";

interface SendMessageParams {
  conversationId: string;
  content: string;
  caseId?: string | null;
  /**
   * «بحث شامل» plan-card button: `content` is then the button's label. The
   * send carries no composer attachments and, if refused, puts nothing back
   * in the composer (the card's buttons come back instead).
   */
  planChoice?: PlanChoicePayload | null;
  /**
   * «أسئلة المتابعة» sheet: `content` is then the «السؤال من ريحان / الجواب من
   * المستخدم» text the sheet built (`buildFollowUpReply`). Like a plan-card
   * button, the send carries none of
   * the composer's chips — only the files attached to document questions —
   * and, if refused, puts nothing back in the composer (nothing was saved, so
   * the questions are still open under their reply).
   */
  followUp?: FollowUpSendPayload | null;
}

/** What the «أسئلة المتابعة» sheet sends (search_assessor_threads.md §15.4 e). */
export interface FollowUpSendPayload {
  /** The answers, as `SendMessagePayload.question_answers`. */
  questionAnswers: FollowUpAnswer[];
  /** The sheet's questions left without an answer → pending. */
  skippedQuestionIds: string[];
  /** Files attached to document questions — the ONLY attachments of this send. */
  attachmentIds: string[];
  /** The same files, for the optimistic bubble. */
  attachments: Attachment[];
  /** «اكتب مباشرة» on the writer's questions. */
  writerChoice?: "write_now";
}

/**
 * The follow-up payload of a sheet send whose optimistic row is still
 * unconfirmed, keyed by that row's id — so «إعادة المحاولة» on a failed send
 * re-sends the ANSWERS, not just their text. Dropped once the server confirms
 * the send (or refuses it and the row is removed).
 */
const followUpByOptimisticId = new Map<string, FollowUpSendPayload>();

interface RegenerateParams {
  conversationId: string;
  messageId: string;
  caseId?: string | null;
}

interface EditAndResendParams {
  conversationId: string;
  messageId: string;
  newContent: string;
  caseId?: string | null;
}

interface RetryParams {
  conversationId: string;
  messageId: string;
  caseId?: string | null;
}

interface ResendLastParams {
  conversationId: string;
  caseId?: string | null;
}

/** Resolves once this conversation has no live stream (or after `timeoutMs`). */
function waitForStreamEnd(
  conversationId: string,
  timeoutMs = 15_000,
): Promise<void> {
  const streaming = () =>
    useChatStore.getState().streams[conversationId]?.isStreaming ?? false;
  if (!streaming()) return Promise.resolve();
  return new Promise((resolve) => {
    const finish = () => {
      clearTimeout(timer);
      unsubscribe();
      resolve();
    };
    const timer = setTimeout(finish, timeoutMs);
    const unsubscribe = useChatStore.subscribe(() => {
      if (!streaming()) finish();
    });
  });
}

interface UseSendMessageReturn {
  sendMessage: (params: SendMessageParams) => Promise<void>;
  /** Stop THIS conversation's stream (other conversations keep streaming). */
  stopStreaming: (conversationId: string) => void;
  /** Re-sends the user message that preceded the given assistant message */
  regenerateMessage: (params: RegenerateParams) => Promise<void>;
  /** Sends edited content as a new message in the conversation */
  editAndResend: (params: EditAndResendParams) => Promise<void>;
  /** Re-sends a failed message using its original content */
  retryMessage: (params: RetryParams) => Promise<void>;
  /** Re-sends the conversation's latest user message as a new turn */
  resendLastUserMessage: (params: ResendLastParams) => Promise<void>;
}

/**
 * Core SSE streaming hook.
 * Handles optimistic updates, SSE stream parsing, and cache invalidation.
 */
export function useSendMessage(): UseSendMessageReturn {
  const qc = useQueryClient();
  // tab_hidden / tab_visible / page_leave have exactly ONE owner so no
  // visibility event is ever counted twice. Mounted from here because this
  // hook is alive for precisely as long as a chat surface is: its listeners
  // are module-level and reference-counted, so the two call sites of
  // useSendMessage still install one set.
  useRunVisibility();
  const { setError, setAbortController } = useChatStore.getState();

  const runSend = useCallback(
    async (
      { conversationId, content, planChoice, followUp }: SendMessageParams,
      sendId: number,
      initialRunToken: number | null,
    ) => {
      // parallel_conversations plan §3: this send owns
      // `streams[conversationId]` while `sendId` matches. A re-send in the
      // SAME conversation replaces the entry; from then on this send must not
      // touch it. Other conversations are never affected.
      const ownsStream = () =>
        useChatStore.getState().streams[conversationId]?.sendId === sendId;
      // Weaker check for SSE events: the entry may already be gone (e.g.
      // `agent_question` → finishStreaming, then `done`) and the event must
      // still run — it only has to not belong to a superseded send.
      const isSuperseded = () => {
        const cur = useChatStore.getState().streams[conversationId];
        return cur !== undefined && cur.sendId !== sendId;
      };
      // This send's own reconnect budget — never shared with other sends.
      let reconnectAttempts = 0;

      // 0. Collect already-uploaded attachment ids.
      //
      // Phase 2 (upload reliability): files are uploaded the moment the
      // user picks them via the resumable TUS flow in ChatInput. By the
      // time send runs every kept pending file should be in status
      // 'completed' with a valid item_id (ChatInput blocks send while
      // any upload is in flight). Failed / cancelled files contribute
      // no attachment_ids — we silently drop them so the message still
      // sends with whatever made it through.
      //
      // A plan-card button answers the card — it never carries (or releases)
      // the chips the user may have staged in the composer meanwhile. The
      // same goes for the «أسئلة المتابعة» sheet, whose files are its own.
      const composer = useChatStore.getState();
      const detached = Boolean(planChoice) || Boolean(followUp);
      const pendingFiles = detached ? [] : composer.pendingFiles;
      const pendingBlogs = detached ? [] : composer.pendingBlogs;
      const pendingLibraryItems = detached ? [] : composer.pendingLibraryItems;
      const attachmentIds: string[] = pendingFiles
        .filter((pf) => pf.uploadStatus === "completed" && pf.itemId)
        .map((pf) => pf.itemId as string);

      // Pasted blog chips (blog_import plan §D4): their notes were imported at
      // paste time; ready chips contribute their note item_ids alongside file
      // attachments so the note links to this message like any attachment.
      attachmentIds.push(
        ...pendingBlogs
          .filter((pb) => pb.status === "ready" && pb.itemId)
          .map((pb) => pb.itemId as string),
      );

      // Carried library pages (simple_search_family §8): the `references` item
      // was created at attach time, so a ready chip contributes its item_id the
      // same way. This is the WHOLE send-side change — `attachment_ids` already
      // accepts any owned workspace item, so the request payload is untouched.
      attachmentIds.push(
        ...pendingLibraryItems
          .filter((li) => li.status === "ready" && li.itemId)
          .map((li) => li.itemId as string),
      );

      // Build optimistic attachment list from pending files (for UI display).
      // We carry every pending file into the optimistic bubble so the user
      // sees what they intended to attach; the server-side state of the row
      // is the source of truth for what the agent actually receives.
      const optimisticAttachments: Attachment[] = pendingFiles.map((pf) => ({
        id: pf.id,
        document_id: pf.itemId ?? pf.id,
        attachment_type: (pf.mimeType === "application/pdf"
          ? "pdf"
          : pf.mimeType.startsWith("image/")
            ? "image"
            : "file") as "pdf" | "image" | "file",
        filename: pf.displayName ?? pf.name,
        file_size: pf.size,
        kind: "attachment" as const,
      }));

      // Ready blog chips join the optimistic bubble too.
      optimisticAttachments.push(
        ...pendingBlogs
          .filter((pb) => pb.status === "ready" && pb.itemId)
          .map((pb) => ({
            id: pb.id,
            document_id: pb.itemId as string,
            attachment_type: "file" as const,
            filename: (pb.title ?? "").trim() || "مدونة",
            file_size: 0,
            kind: "agent_search" as const,
          })),
      );

      // …and so do carried library pages.
      optimisticAttachments.push(
        ...pendingLibraryItems
          .filter((li) => li.status === "ready" && li.itemId)
          .map((li) => ({
            id: li.id,
            document_id: li.itemId as string,
            attachment_type: "file" as const,
            filename: (li.title ?? "").trim() || "صفحة من المكتبة",
            file_size: 0,
            kind: "references" as const,
          })),
      );

      // «أسئلة المتابعة» sheet: the files attached to its document questions
      // ride the same `attachment_ids` — merged with nothing else (the
      // composer's chips were left out above).
      if (followUp) {
        attachmentIds.push(...followUp.attachmentIds);
        optimisticAttachments.push(...followUp.attachments);
      }

      // Composer attachments are released only once the backend CONFIRMS the
      // send (`message_start`). The quota gate now rejects BEFORE anything is
      // persisted, so a blocked send must leave the chips exactly where they
      // were — the OCR meter blocks precisely when files are attached, and
      // making the user re-pick their PDFs after subscribing is the worst
      // possible moment to lose them. `message_start` lands within a round-trip
      // of the POST, so the chips never visibly linger on the happy path.
      //
      // Releases exactly the chips THIS send carried, by id: with several
      // conversations in flight, `message_start` can land after the user has
      // moved to another conversation and attached new files there — a
      // blanket clear would eat those.
      const sentFileIds = new Set(pendingFiles.map((pf) => pf.id));
      const sentBlogIds = new Set(pendingBlogs.map((pb) => pb.id));
      const sentLibraryIds = new Set(pendingLibraryItems.map((li) => li.id));
      const releaseComposerAttachments = () => {
        const s = useChatStore.getState();
        for (const pf of s.pendingFiles) {
          if (sentFileIds.has(pf.id)) s.removePendingFile(pf.id);
        }
        for (const pb of s.pendingBlogs) {
          if (sentBlogIds.has(pb.id)) s.removePendingBlog(pb.id);
        }
        for (const li of s.pendingLibraryItems) {
          if (sentLibraryIds.has(li.id)) s.removePendingLibraryItem(li.id);
        }
      };

      // If no text but files are pending, use a default (backend requires min_length=1)
      const messageContent = content || (optimisticAttachments.length > 0 ? "مرفق" : "");
      if (!messageContent) return;

      // A plan-card answer looks like the row the backend saves for it
      // ({kind: "agent_answer", run_id, plan_choice}) — the bubble shows
      // «(جواب)» and a failed send can be retried with the same choice.
      const optimisticMetadata: Message["metadata"] = planChoice
        ? {
            kind: "agent_answer",
            run_id: planChoice.run_id,
            plan_choice: planChoice.option,
          }
        : undefined;

      // 1. Create optimistic user message
      const optimisticId = `optimistic-${Date.now()}`;
      if (followUp) followUpByOptimisticId.set(optimisticId, followUp);
      const optimisticMessage: Message = {
        message_id: optimisticId,
        conversation_id: conversationId,
        role: "user",
        content: messageContent,
        attachments: optimisticAttachments,
        created_at: new Date().toISOString(),
        // Window C: user messages never carry artifact_ids; explicit so the
        // shape stays consistent with backend MessageResponse.
        artifact_ids: undefined,
        ...(optimisticMetadata ? { metadata: optimisticMetadata } : {}),
        isOptimistic: true,
      };

      // Cancel any in-flight queries so they don't overwrite our optimistic update
      await qc.cancelQueries({ queryKey: messageKeys.list(conversationId) });

      // Add optimistic message to the query cache
      qc.setQueryData<{ pages: MessageListResponse[]; pageParams: (string | undefined)[] }>(
        messageKeys.list(conversationId),
        (old) => {
          if (!old) {
            return {
              pages: [{ messages: [optimisticMessage], has_more: false }],
              pageParams: [undefined],
            };
          }
          const newPages = [...old.pages];
          // Prepend to the first page (newest messages)
          newPages[0] = {
            ...newPages[0],
            messages: [optimisticMessage, ...newPages[0].messages],
          };
          return { ...old, pages: newPages };
        }
      );

      // Analytics identity of THIS send (product_analytics §3b). `chat_send`
      // already opened the run in ChatInput, so this reads that run's token;
      // `message_start` refreshes it for the paths that submit without the
      // composer (regenerate / retry / edit-and-resend). Every terminal exit
      // below hands the token back so a superseded run's late abort can never
      // rewrite the state of the run that replaced it.
      let analyticsRunToken = initialRunToken;

      let assistantMessageId: string | null = null;
      // Which of this run's new cards open the pane (lib/workspace-auto-open).
      // «بحث شامل»: its reports land one by one and are only filed into
      // «المخرجات» — the pane never opens for them; the merged answer
      // (subtype extended_synthesis) opens, on full page. A run that ends
      // with no merged answer opens its first report at `done` (owner Q3).
      let runAutoOpen: RunAutoOpen = RUN_AUTO_OPEN_START;
      // Auto-open is a DESKTOP affordance: there the pane appears beside the
      // still-visible thread. On a phone it is a full-viewport overlay, so
      // opening it mid-stream yanks the user off the answer they are reading —
      // with no back button to undo it. Discovery is covered either way: the
      // assistant bubble renders its «افتح البحث العميق …» button the moment
      // the run seals.
      const autoOpenCard = (card: CreatedCard) => {
        const chat = useChatStore.getState();
        // On a phone only over an open draft: the user is already in the pane,
        // and the new draft takes the place of the one they asked to change.
        if (isMobileViewport() && !(isThreadDraft(card) && openDraftId(qc, conversationId))) {
          return;
        }
        const paneWasOpen =
          chat.workspaceByConversation[conversationId]?.isOpen ?? false;
        // A legal analysis or «بحث شامل» gets the room: chat at 40%, pane 60%
        // (owner 2026-12-10); the writer's output: chat at 25%. Before the
        // open, so a pane that mounts now starts at that split.
        const chatShare = chatShareForOpenedItem(card.kind, card.subtype);
        if (chatShare !== null) {
          chat.requestChatShare(chatShare);
        }
        chat.openWorkspaceItem(conversationId, card.item_id);
        // The turn's first item opens the pane: fold the sidebar so the chat
        // and the item share the page (owner 2026-11-27). Only for the
        // conversation on screen — a run finishing in another conversation
        // leaves the sidebar alone.
        if (
          !paneWasOpen &&
          window.location.pathname === `/chat/${conversationId}`
        ) {
          useSidebarStore.getState().setOpen(false);
        }
      };
      // Layer 2: flips true once the backend confirms the run is committed
      // (message_start arrives → user row saved, placeholder created, slot
      // reserved). After that, a dropped stream must NOT re-POST — the run
      // finishes in the background, so we recover it with a read-only poll.
      let messageStartSeen = false;
      // next_step_suggestions §3.7: chips from the `next_steps` SSE event
      // (arrives after the last token, before `done`). Held here so `done`
      // can fold them into the cached row's metadata in the same write that
      // inserts the final content — the chips appear without a refetch.
      let liveNextSteps: NextStep[] = [];
      // «القوالب المستخدمة في الكتابة»: the `templates_used` event (arrives
      // before the chat tokens on a writing turn). `undefined` = this turn
      // drafted nothing; `[]` = drafted without a template. Folded into the
      // cached row's metadata at `done`, like `liveNextSteps`.
      let liveTemplatesUsed: TemplateUsed[] | undefined;

      // The draft on screen: what a change asked for here applies to. Its hand
      // edits are saved first, so the writer builds on what the user sees. When
      // they cannot be saved nothing is sent — a new draft without them would
      // look like they were lost.
      const openItemId = openDraftId(qc, conversationId);
      if (openItemId && !(await flushPendingEdits(openItemId))) {
        noteRunAborted(analyticsRunToken);
        followUpByOptimisticId.delete(optimisticId);
        removeOptimisticMessage(qc, conversationId, optimisticId);
        if (content && !planChoice && !followUp) {
          useChatStore.getState().injectComposerText(content, conversationId);
        }
        setError(conversationId, "تعذّر حفظ تعديلاتك على المسودة المفتوحة، فلم تُرسل رسالتك. حاول مرة أخرى.");
        return;
      }
      // Phone: the open draft covers the thread. Once this run is over, a reply
      // that brought no draft and no questions is under it — uncover it.
      let writerShowed = false;
      const uncoverReply = () => {
        if (!openItemId || writerShowed || !isMobileViewport()) return;
        useChatStore.getState().closeWorkspace(conversationId);
      };

      const sendOptions = {
        attachment_ids: attachmentIds.length ? attachmentIds : undefined,
        plan_choice: planChoice ?? undefined,
        question_answers: followUp?.questionAnswers,
        skipped_question_ids: followUp?.skippedQuestionIds,
        open_item_id: openItemId ?? undefined,
        writer_choice: followUp?.writerChoice,
      };

      // Retry loop: attempt SSE connection up to (1 + maxReconnectAttempts) times.
      // The user message is already saved in the DB before this loop, so on retry we
      // only re-establish the SSE stream — we never re-send the user message.
      let attemptSucceeded = false;

      while (!attemptSucceeded) {
        // Stopped (or superseded by a same-conversation re-send) while
        // backing off between attempts — there is no stream to re-establish.
        if (!ownsStream()) {
          noteRunAborted(analyticsRunToken);
          return;
        }
        // Create a fresh AbortController for each attempt so a previous abort signal
        // (from stopStreaming) does not immediately cancel a retry attempt.
        const attemptController = new AbortController();
        setAbortController(conversationId, attemptController);

        try {
          const response = await messagesApi.send(
            conversationId,
            messageContent,
            attemptController.signal,
            sendOptions,
          );

          if (!response.ok) {
            // HTTP error — only 5xx errors are retryable
            const isServerError = response.status >= 500;
            if (isServerError) {
              // Let the outer catch handle retry logic via a thrown error
              const err = Object.assign(new Error("Server error"), { status: response.status });
              throw err;
            }
            // 4xx and other non-retryable HTTP errors: fail immediately
            let errorDetail = "حدث خطأ أثناء إرسال الرسالة";
            try {
              const errorBody = await response.json();
              if (typeof errorBody.detail === "string") {
                errorDetail = errorBody.detail;
              }
            } catch {
              // Use default Arabic error
            }
            markOptimisticFailed(qc, conversationId, optimisticId);
            setError(conversationId, errorDetail);
            useChatStore.getState().resetReconnect(conversationId);
            // Nothing is running — stop reporting this send as in_flight.
            noteRunAborted(analyticsRunToken);
            return;
          }

          if (!response.body) {
            markOptimisticFailed(qc, conversationId, optimisticId);
            setError(conversationId, "لم يتم استلام استجابة من الخادم");
            useChatStore.getState().resetReconnect(conversationId);
            noteRunAborted(analyticsRunToken);
            return;
          }

          // 4. Parse SSE stream
          const reader = response.body.getReader();
          const decoder = new TextDecoder("utf-8");
          let buffer = "";
          let currentEvent = "";

          try {
            while (true) {
              const { done, value } = await reader.read();
              if (done) break;

              buffer += decoder.decode(value, { stream: true });
              const lines = buffer.split("\n");
              // Keep the last incomplete line in the buffer
              buffer = lines.pop() ?? "";

              for (const line of lines) {
                if (line.startsWith("event: ")) {
                  currentEvent = line.slice(7).trim();
                } else if (line.startsWith("data: ")) {
                  const jsonStr = line.slice(6);
                  handleSSEEvent(currentEvent, jsonStr);
                  currentEvent = "";
                }
                // Empty lines are event delimiters — we already handle per-line
              }
            }

            // Process any remaining buffer
            if (buffer.trim()) {
              const lines = buffer.split("\n");
              for (const line of lines) {
                if (line.startsWith("event: ")) {
                  currentEvent = line.slice(7).trim();
                } else if (line.startsWith("data: ")) {
                  const jsonStr = line.slice(6);
                  handleSSEEvent(currentEvent, jsonStr);
                  currentEvent = "";
                }
              }
            }
          } catch (streamErr) {
            // AbortError is expected when the user presses stop — do not retry
            if (streamErr instanceof DOMException && streamErr.name === "AbortError") {
              void qc.invalidateQueries({ queryKey: messageKeys.list(conversationId) });
              useChatStore.getState().resetReconnect(conversationId);
              // Cancelled (Stop button, or superseded by a newer send) — this
              // run is over. Token-scoped, so it can only ever end ITS OWN run.
              noteRunAborted(analyticsRunToken);
              return;
            }
            // Any other mid-stream read error propagates to the retry logic below
            throw streamErr;
          }

          // 5. Stream completed successfully
          attemptSucceeded = true;
          void qc.invalidateQueries({ queryKey: messageKeys.list(conversationId) });
          void qc.invalidateQueries({ queryKey: conversationKeys.lists() });

        } catch (err) {
          // User intentionally aborted — never retry
          if (err instanceof DOMException && err.name === "AbortError") {
            void qc.invalidateQueries({ queryKey: messageKeys.list(conversationId) });
            useChatStore.getState().resetReconnect(conversationId);
            noteRunAborted(analyticsRunToken);
            return;
          }

          // Layer 2: the run is already committed server-side (we received
          // message_start). The backend keeps it alive in the background after
          // a disconnect (detach-to-background), so re-POSTing would only
          // collide with it (dedup-rejected) and never surface the answer.
          // Instead, recover read-only: refresh so the placeholder shows as
          // "thinking" (Layer 1); useMessages.refetchInterval then polls until
          // the background run fills it. The running pipeline is never touched.
          if (messageStartSeen) {
            void qc.invalidateQueries({ queryKey: messageKeys.list(conversationId) });
            useChatStore.getState().finishStreaming(conversationId);
            return;
          }

          // Determine if the error is retryable:
          //   - TypeError means fetch itself failed (network unreachable, DNS, etc.)
          //   - An object with a status >= 500 is a server error
          const isNetworkError = err instanceof TypeError;
          const isServerError =
            err !== null &&
            typeof err === "object" &&
            "status" in err &&
            typeof (err as { status: unknown }).status === "number" &&
            (err as { status: number }).status >= 500;
          const isRetryable = isNetworkError || isServerError;

          const { maxReconnectAttempts, startReconnect, resetReconnect } =
            useChatStore.getState();

          if (isRetryable && reconnectAttempts < maxReconnectAttempts) {
            // Exponential backoff: 1 s, 2 s, 4 s, 8 s, 16 s — capped at 30 s
            const delay = Math.min(1000 * Math.pow(2, reconnectAttempts), 30000);
            reconnectAttempts += 1;
            startReconnect(conversationId, reconnectAttempts);
            await new Promise<void>((resolve) => setTimeout(resolve, delay));
            // Loop continues — re-establishes the SSE stream without touching the
            // optimistic user message or re-submitting to the DB
          } else {
            // Non-retryable error or max retries exceeded
            resetReconnect(conversationId);
            // The retry budget is spent and no run survives it.
            noteRunAborted(analyticsRunToken);
            markOptimisticFailed(qc, conversationId, optimisticId);
            if (reconnectAttempts >= maxReconnectAttempts) {
              setError(
                conversationId,
                "فشل الاتصال بعد عدة محاولات. يرجى المحاولة مرة أخرى.",
              );
            } else {
              setError(conversationId, "حدث خطأ غير متوقع. يرجى المحاولة مرة أخرى.");
            }
            return;
          }
        }
      }

      function handleSSEEvent(eventType: string, jsonStr: string): void {
        // A same-conversation re-send replaced this send: every later event
        // belongs to a dead stream and must not touch the new one's state.
        if (isSuperseded()) return;
        try {
          const data = JSON.parse(jsonStr);

          switch (eventType) {
            case "message_start": {
              const payload = data as SSEMessageStart;
              assistantMessageId = payload.assistant_message_id;
              messageStartSeen = true;
              // Bind the run to its real assistant message id. No event —
              // `chat_send` already stamped t₀ at user submit, and a
              // reconnect must never restart that clock (T14).
              analyticsRunToken = trackMessageStart({
                conversationId,
                messageId: payload.assistant_message_id,
                token: analyticsRunToken,
              });
              // The send is committed server-side — only now do the composer
              // chips go away. See `releaseComposerAttachments`.
              releaseComposerAttachments();
              // Re-assert the user message from the real id. The normal path
              // swaps the optimistic row in place; but a brand-new
              // conversation's initial messages-fetch can land empty (before
              // the user row is persisted) and wipe the optimistic bubble — in
              // that case this re-adds it so the message never disappears.
              reinstateUserMessage(
                qc,
                conversationId,
                optimisticId,
                payload.user_message_id,
                messageContent,
                optimisticAttachments,
                optimisticMetadata,
              );
              // «أسئلة المتابعة»: the backend saved the user message, and in
              // the same step marked this send's answers and parked every
              // other open question of the conversation as pending — on ANY
              // user message. Mirror that now (the pill and the lines update
              // at once) and refetch the truth.
              followUpByOptimisticId.delete(optimisticId);
              applyFollowUpSend(
                qc,
                conversationId,
                followUp?.questionAnswers.map((a) => a.question_id) ?? [],
              );
              invalidateFollowUpQuestions(qc, conversationId);
              // Start streaming the assistant message into THIS
              // conversation's slot — other conversations never see it.
              useChatStore
                .getState()
                .startStreaming(conversationId, payload.assistant_message_id);
              break;
            }
            case "duplicate": {
              // Backend rejected this send: a pipeline is already running for
              // this conversation (per-conversation dedup). Drop our optimistic
              // duplicate user message and refetch — the existing in-flight
              // assistant message will fill in on completion. Do NOT mark the
              // message failed or retry; this is expected, not an error.
              const payload = data as SSEDuplicate;
              followUpByOptimisticId.delete(optimisticId);
              removeOptimisticMessage(qc, conversationId, optimisticId);
              useChatStore.getState().finishStreaming(conversationId);
              useChatStore.getState().resetReconnect(conversationId);
              void qc.invalidateQueries({
                queryKey: messageKeys.list(conversationId),
              });
              // Surface a brief, non-error notice so the user understands the
              // resend was absorbed rather than silently dropped. The in-flight
              // run fills the card via useMessages.refetchInterval (Layer 2) —
              // we never re-POST, so the running pipeline is untouched.
              useChatStore.getState().setError(conversationId, payload.detail);
              break;
            }
            case "quota_exceeded": {
              // Per-user quota gate (shared/quota) rejected this send. The gate
              // runs BEFORE any write, so the server persisted nothing: no user
              // row, no assistant placeholder, no attachment links.
              //
              // So the client must put the user back exactly where they were.
              // Drop the optimistic bubble (there is no server row for it to
              // resolve into — left alone it would vanish on the next refetch
              // anyway, which reads as the app eating the message), and return
              // the text to the composer. The attachment chips were never
              // released (see `releaseComposerAttachments`), so one Enter
              // re-sends the identical message once the user subscribes.
              //
              // `content`, not `messageContent`: the latter substitutes the
              // «مرفق» placeholder for an attachments-only send, and injecting
              // that literal into an empty composer would put a word there the
              // user never typed.
              const payload = data as SSEQuotaExceeded;
              // `chat_send` was measured on purpose (a refused send is still
              // an intent), but no run exists — close it out so run_state
              // stops saying `in_flight`. No event: the refusal itself is the
              // public funnel's `quota_blocked`, not a chat-depth event.
              noteRunAborted(analyticsRunToken);
              followUpByOptimisticId.delete(optimisticId);
              removeOptimisticMessage(qc, conversationId, optimisticId);
              // A plan-card click was never typed: its buttons come back
              // (the card is the latest row again) — nothing to put back.
              // Sheet answers likewise: nothing was saved, so the questions
              // are still open under their reply, one tap from the sheet.
              if (content && !planChoice && !followUp) {
                useChatStore
                  .getState()
                  .injectComposerText(content, conversationId);
              }
              useChatStore.getState().finishStreaming(conversationId);
              useChatStore.getState().resetReconnect(conversationId);
              // `reason: "parallel_reserve"` rides the same event: the user is
              // NOT out of points, so QuotaBanner shows `detail` without the
              // upgrade pitch — it reads `reason` itself.
              useChatStore
                .getState()
                .setNotice(conversationId, { kind: "quota", info: payload });
              // A points LIMIT refusal means «الاستخدام الإضافي» could not pay
              // for this send either (spent, expired, or not held) — the
              // composer's «رسائلك الآن من الاستخدام الإضافي» would now
              // contradict the banner. A reserve refusal leaves it: the
              // balance still pays for a single run.
              if (payload.meter === "ord" && payload.reason !== "parallel_reserve") {
                useChatStore.getState().setExtraUsage(null);
              }
              break;
            }
            case "extra_usage": {
              // yearly_and_extra_usage.md §3: this send was ADMITTED on the
              // extra balance (a window is used up). Not a refusal — the turn
              // runs as usual; only the composer notice changes, and it is
              // account-wide (stores/chat-store `extraUsage`).
              const notice = extraUsageNoticeFromEvent(data, Date.now());
              if (notice) useChatStore.getState().setExtraUsage(notice);
              break;
            }
            case "parallel_limit": {
              // The per-plan cap on conversations answering at the same time
              // (parallel_conversations plan §2) refused this send. Same
              // contract as `quota_exceeded`: checked before any write, so the
              // server persisted nothing — put the user back exactly where
              // they were (composer text back, chips never released, no
              // optimistic bubble) and explain why.
              const payload = data as SSEParallelLimit;
              noteRunAborted(analyticsRunToken);
              followUpByOptimisticId.delete(optimisticId);
              removeOptimisticMessage(qc, conversationId, optimisticId);
              if (content && !planChoice && !followUp) {
                useChatStore
                  .getState()
                  .injectComposerText(content, conversationId);
              }
              useChatStore.getState().finishStreaming(conversationId);
              useChatStore.getState().setNotice(conversationId, {
                kind: "parallel_limit",
                info: payload,
              });
              break;
            }
            case "deep_search_gated": {
              // The plan gate refused to START a deep search (migration 197).
              // NOT a refused send: the turn is saved and the Arabic refusal
              // streams in as ordinary tokens, then `done` — so the optimistic
              // message, the stream and the composer are all left alone. Only
              // the upgrade offer rides here (QuotaBanner renders it).
              // `message_start` already ran `startStreaming`, which clears
              // notices, so this one survives until the next send.
              const payload = data as SSEDeepSearchGated;
              useChatStore.getState().setNotice(conversationId, {
                kind: "deep_search_gated",
                info: payload,
              });
              break;
            }
            case "paid_feature_gated": {
              // A paid-only feature was refused (owner 2026-11-25). Like
              // `deep_search_gated` the turn is saved and the reply streams in
              // as tokens; this only carries the upgrade offer to QuotaBanner.
              const payload = data as SSEPaidFeatureGated;
              useChatStore.getState().setNotice(conversationId, {
                kind: "paid_feature_gated",
                info: payload,
              });
              break;
            }
            case "token": {
              const payload = data as SSEToken;
              useChatStore.getState().appendToken(conversationId, payload.text);
              // FIRST token only — the tracker drops every subsequent call.
              // A long run emits thousands of these (T16).
              trackFirstToken(analyticsRunToken);
              break;
            }
            case "agent_progress": {
              // deep_search live progress (deep_search_progress_bar plan).
              // Feeds ``DeepSearchProgress`` — the ONLY subscriber of the
              // progress slice, so a progress event never re-renders the
              // message list.
              const payload = data as SSEAgentProgress;
              useChatStore
                .getState()
                .setDeepSearchProgress(conversationId, payload);
              // Analytics: record the stage, emit NOTHING (T16). Its whole
              // value is answering "which stage were they looking at when
              // they gave up" — `tab_hidden` reads it back off the run.
              noteRunStage(analyticsRunToken, payload.stage);
              // The terminal event carries the run totals. Seal here as well
              // as on `done`: this way the chip survives regardless of the
              // order the backend emits agent_progress(done) /
              // agent_run_finished / done in.
              if (payload.stage === "done" && assistantMessageId) {
                useChatStore
                  .getState()
                  .sealDeepSearchSummary(conversationId, assistantMessageId);
              }
              break;
            }
            case "ocr_progress": {
              // The OCR step before the answer (ocr_page_budget.md): while it
              // runs the typing indicator says «ريحان يستخرج المستندات». The
              // notices are persisted on the reply (metadata.ocr_notices) and
              // render with the bubble once it lands.
              const payload = data as SSEOcrProgress;
              useChatStore
                .getState()
                .setExtractingDocuments(
                  conversationId,
                  payload.phase === "extracting",
                  payload.stage,
                );
              break;
            }
            case "status": {
              // Free-text Arabic progress line the backend has always emitted
              // (~50 sites, batch-flushed just before the answer tokens) and
              // the frontend used to drop. It now populates the expanded log
              // of the deep_search summary chip. No-op when no deep_search run
              // is in flight, so other families are unaffected.
              const payload = data as SSEStatus;
              useChatStore
                .getState()
                .appendDeepSearchLog(conversationId, payload.text ?? "");
              break;
            }
            case "done": {
              const payload = data as SSEDone;
              // Analytics FIRST: `was_visible` is read at this exact moment
              // (an answer that landed in a backgrounded tab is the point of
              // the metric), and the `done` stamp has to exist before the
              // cache write below re-renders the bubble — that is what arms
              // `answer_seen` for this message.
              trackRunDone(
                analyticsRunToken,
                assistantMessageId ?? payload.message_id ?? null,
              );
              // The paced reveal may still hold tail text in its buffer —
              // publish it so the stream's content is the complete answer
              // before it is persisted into the cache.
              useChatStore.getState().flushStreamBuffer(conversationId);
              // Seal the deep_search summary against the assistant message id
              // BEFORE finishStreaming() drops the progress slice — that is
              // what turns the live tracker into the collapsed chip above the
              // finished bubble. No-op for non-deep_search runs and for the
              // pause path (agent_question already cleared both slots).
              if (assistantMessageId) {
                useChatStore
                  .getState()
                  .sealDeepSearchSummary(conversationId, assistantMessageId);
              }
              // Inject assistant message into cache BEFORE clearing streaming state
              // so there's no flash (streaming bubble disappears → same text reappears from server)
              const finalContent =
                useChatStore.getState().streams[conversationId]?.content ?? "";
              if (assistantMessageId && finalContent) {
                qc.setQueryData<{ pages: MessageListResponse[]; pageParams: (string | undefined)[] }>(
                  messageKeys.list(conversationId),
                  (old) => {
                    if (!old) return old;
                    // Dedupe: the post-stream invalidate (around line 272) refetches
                    // the messages list and the server now returns the persisted
                    // assistant message. If that refetch lands before this `done`
                    // handler, prepending again produces a duplicate `message_id`
                    // (React keyed-children warning). Skip the prepend when the id
                    // is already present anywhere in the cached pages.
                    const alreadyPresent = old.pages.some((page) =>
                      page.messages.some(
                        (m) => m.message_id === assistantMessageId,
                      ),
                    );
                    if (alreadyPresent) {
                      // Usually the row is the EMPTY placeholder the backend
                      // inserted at run start, pulled in by a mid-stream
                      // refetch. Fill it in place — leaving it empty would
                      // flash the thinking indicator between finishStreaming
                      // and the post-stream refetch landing.
                      return {
                        ...old,
                        pages: old.pages.map((page) => ({
                          ...page,
                          messages: page.messages.map((m) =>
                            m.message_id === assistantMessageId &&
                            (m.content ?? "").trim() === ""
                              ? {
                                  ...m,
                                  content: finalContent,
                                  artifact_ids: payload.artifact_ids ?? null,
                                  referenced_item_ids:
                                    payload.referenced_item_ids ?? null,
                                  metadata: withTemplatesUsed(
                                    withNextSteps(m.metadata, liveNextSteps),
                                    liveTemplatesUsed,
                                  ),
                                }
                              : m,
                          ),
                        })),
                      };
                    }
                    const newPages = [...old.pages];
                    newPages[0] = {
                      ...newPages[0],
                      messages: [
                        {
                          message_id: assistantMessageId!,
                          conversation_id: conversationId,
                          role: "assistant" as const,
                          content: finalContent,
                          attachments: [],
                          created_at: new Date().toISOString(),
                          // Window B Tasks 5–7: read the linkage from the live
                          // `done` event so MessageBubble's `hasArtifacts`
                          // gate flips True immediately — no wait for the
                          // post-stream invalidate + refetch. Backend echoes
                          // null when the turn produced nothing.
                          artifact_ids: payload.artifact_ids ?? null,
                          referenced_item_ids: payload.referenced_item_ids ?? null,
                          metadata: withTemplatesUsed(
                            withNextSteps(undefined, liveNextSteps),
                            liveTemplatesUsed,
                          ),
                        },
                        ...newPages[0].messages,
                      ],
                    };
                    return { ...old, pages: newPages };
                  }
                );
              }
              // Clear streaming state without aborting the fetch
              useChatStore.getState().finishStreaming(conversationId);
              uncoverReply();
              // «بحث شامل» run that filed reports but no merged answer: its
              // first report opens now, the way the merged answer would have
              // (owner Q3). Every other run: nothing more to open.
              const lateCard = cardToOpenAtDone(runAutoOpen);
              runAutoOpen = RUN_AUTO_OPEN_START;
              if (lateCard) autoOpenCard(lateCard);
              // «سلسلة تعلّم ريحان» — one completed turn. Counted HERE and not
              // at submit on purpose: a send that never produced an answer
              // (quota block, transport failure) is not a turn the user spent,
              // and counting it would drift every lesson early.
              //
              // The demo conversation cannot reach this line — its composer is
              // replaced with a CTA (`DEMO_COMPOSER_HINT`), so no stream can
              // start there and lesson zero costs the user no turns.
              //
              // Every gate lives in the store; this call site stays dumb and is
              // safe to over-fire.
              useEduStore.getState().bumpTurn();
              // «ثبّت ريحان» nudge — same contract: dumb call, gates in the store.
              // AFTER bumpTurn so a lesson that wins this turn blocks the card.
              useInstallNudgeStore.getState().noteTurn();
              break;
            }
            case "workspace_item_created": {
              const payload = data as SSEWorkspaceItemCreated;
              // Denominator of WI click-through. The auto-open below is NOT
              // an open: `wi_opened` fires only from a WorkspaceCard click.
              trackWiCreated(payload.item_id, payload.kind);
              void qc.invalidateQueries({
                queryKey: workspaceKeys.byConversation(conversationId),
              });
              // «النصوص المثبّتة» never opens (supporting material, written
              // while the search still runs); a «بحث شامل» report is only
              // filed; the merged answer and every other card open (desktop).
              // A «بحث شامل» run is the one whose tracker lists searches.
              const inShamilRun =
                (useChatStore.getState().streams[conversationId]?.deepSearchProgress
                  ?.searches ?? null) !== null;
              const decision = onCardCreated(runAutoOpen, payload, inShamilRun);
              runAutoOpen = decision.state;
              if (decision.open) autoOpenCard(payload);
              if (isThreadDraft(payload)) writerShowed = true;
              break;
            }
            case "agent_run_started": {
              const payload = data as SSEAgentRunStarted;
              useChatStore
                .getState()
                .startAgentRun(conversationId, payload.agent_family, payload.subtype ?? null);
              // Analytics: the router's choice, recorded on the run and
              // stamped onto every run/visibility event from here on. No event
              // of its own. A general_qa run and a five-minute deep_search run
              // have completely different abandonment profiles, so a blended
              // wait-tolerance number describes nobody.
              noteRunFamily(analyticsRunToken, payload.agent_family);
              break;
            }
            case "agent_run_finished": {
              const _payload = data as SSEAgentRunFinished;
              useChatStore.getState().finishAgentRun(conversationId);
              break;
            }
            case "agent_question": {
              // Agent paused via ask_user. The orchestrator already persisted the
              // question as a 'assistant' message with metadata.kind='agent_question'
              // and will emit `done` immediately after, which triggers the messages
              // refetch — so we only need to clear the running-spinner here. The
              // question bubble will appear once the cache invalidation in the
              // post-stream block lands.
              const _payload = data as SSEAgentQuestion;
              // The run is alive but waiting on the user. Its own state:
              // abandonment here (the agent asked, nobody answered) is a
              // distinct and expensive failure mode with its own number.
              trackRunPaused(analyticsRunToken);
              useChatStore.getState().finishAgentRun(conversationId);
              // Also clear any in-progress streaming bubble — the assistant
              // message that arrives via refetch is the canonical question.
              // This pair also tears down the deep_search tracker: the run is
              // alive but paused, so it must stop showing "searching", and
              // nothing is sealed (no chip on a question bubble).
              useChatStore.getState().finishStreaming(conversationId);
              break;
            }
            case "agent_resumed": {
              // Server resumed a paused agent_run after the user replied.
              // Surface the spinner again so the UI shows the agent is working.
              const payload = data as SSEAgentResumed;
              useChatStore
                .getState()
                .startAgentRun(conversationId, payload.agent_family, null);
              // Same fact as `agent_run_started`, different SSE name: a run
              // resumed after `ask_user` never re-announces its start, so
              // without this the whole resumed leg — the one whose
              // abandonment `run_paused` exists to measure — would report a
              // null family.
              noteRunFamily(analyticsRunToken, payload.agent_family);
              break;
            }
            case "workspace_item_updated": {
              const payload = data as SSEWorkspaceItemUpdated;
              void qc.invalidateQueries({
                queryKey: workspaceKeys.byConversation(conversationId),
              });
              void qc.invalidateQueries({
                queryKey: workspaceKeys.detail(payload.item_id),
              });
              if (payload.open) {
                // «ارجع للمسودة الأولى»: the user asked to see it.
                writerShowed = true;
                useChatStore.getState().openWorkspaceItem(conversationId, payload.item_id);
              }
              break;
            }
            case "writer_progress": {
              useChatStore
                .getState()
                .setWriterProgress(conversationId, data as SSEWriterProgress);
              break;
            }
            case "workspace_item_locked": {
              const payload = data as SSEWorkspaceItemLocked;
              patchWorkspaceItemLock(qc, conversationId, payload.item_id, payload.locked_until);
              break;
            }
            case "workspace_item_unlocked": {
              const payload = data as SSEWorkspaceItemUnlocked;
              patchWorkspaceItemLock(qc, conversationId, payload.item_id, null);
              break;
            }
            case "referenced_existing_item": {
              // Phase E (full_redesign §3.4a / §6.3 / §9 O5):
              // Planner's responder decided a prior workspace_item already
              // covers this question — no new card was published. Stash the
              // referenced item_id against the in-flight assistant message
              // so the MessageBubble can render a clickable chip
              // ("راجع البطاقة السابقة") that jumps to and highlights the
              // existing card in the workspace pane.
              const payload = data as SSEReferencedExistingItem;
              if (assistantMessageId) {
                useChatStore
                  .getState()
                  .recordReferencedItem(assistantMessageId, payload.item_id);
              }
              break;
            }
            case "next_steps": {
              // next_step_suggestions §3.6/§3.7: 0–3 clickable follow-ups for
              // the answer just streamed. Folded into the cached row's
              // metadata at `done` (see `liveNextSteps`), AND stashed on the
              // store keyed by message id — the fallback MessageList reads if
              // the post-stream refetch lands before the server row carries
              // `metadata.next_steps`. Never rendered mid-stream: the bubble
              // only shows chips once it is settled and the latest reply.
              const payload = data as SSENextSteps;
              const items = parseNextSteps(payload.items);
              if (items.length === 0) break;
              liveNextSteps = items;
              if (assistantMessageId) {
                useChatStore
                  .getState()
                  .recordNextSteps(assistantMessageId, items);
              }
              break;
            }
            case "templates_used": {
              // Which templates the writer's draft was built on. Same dual
              // path as `next_steps`: folded into the cached row's metadata at
              // `done`, AND stashed on the store keyed by message id for the
              // window before the refetched server row carries
              // `metadata.templates_used`. An empty list is meaningful (the
              // draft was built without a template) and IS recorded.
              const payload = data as SSETemplatesUsed;
              const items = parseTemplatesUsed(payload.items);
              if (items === undefined) break;
              liveTemplatesUsed = items;
              if (assistantMessageId) {
                useChatStore
                  .getState()
                  .recordTemplatesUsed(assistantMessageId, items);
              }
              break;
            }
            case "follow_up_questions": {
              // «أسئلة المتابعة» (search_assessor_threads.md §15.4 c): the
              // reply's questions, ready with it — after its tokens, before
              // `next_steps` / `done`. Into the questions cache, and the sheet
              // slides up by itself. This live arrival (and the late path
              // below) is the only way a sheet opens unasked; a page load
              // only ever shows the line and the pill.
              const payload = data as SSEFollowUpQuestions;
              receiveLiveFollowUpQuestions(
                qc,
                conversationId,
                followUpReplyId(payload.message_id, assistantMessageId),
                payload.questions,
                { writerRequest: payload.writer_request },
              );
              if (payload.writer_request) writerShowed = true;
              break;
            }
            case "follow_up_questions_pending": {
              // The reply went out before its questions were ready: poll for
              // them, and open the sheet when they land — unless the user has
              // sent another message meanwhile (every send quiets the poll:
              // the rows still land under the reply, nothing opens).
              const payload = data as SSEFollowUpQuestionsPending;
              const replyId = followUpReplyId(payload.message_id, assistantMessageId);
              if (replyId) startFollowUpPoll(qc, conversationId, replyId);
              break;
            }
            case "heartbeat":
              // Keep-alive ping from server — ignore silently
              break;
            case "error": {
              const errorMsg = (data as { detail?: string }).detail ?? "حدث خطأ أثناء المعالجة";
              // Flag the bubble failed, not just the banner. Without this the
              // optimistic message sat in its "sending" state with no retry
              // affordance, so a user whose turn died had no way back other
              // than retyping the question — which is exactly what the
              // orphaned-turn forensics showed them doing, twice, before
              // leaving. `retryMessage` re-sends from the failed bubble.
              // Carries the stage the run died at; also drops the run out of
              // `in_flight` so a later page_leave isn't read as abandoning a
              // live run — nobody is waiting for an answer that isn't coming.
              trackRunFailed(analyticsRunToken);
              markOptimisticFailed(qc, conversationId, optimisticId);
              useChatStore.getState().setError(conversationId, errorMsg);
              break;
            }
            default:
              // An event this build does not know (a newer backend): ignored.
              break;
          }
        } catch {
          // JSON parse error — skip malformed event
        }
      }
    },
    [qc, setError, setAbortController]
  );

  const sendMessage = useCallback(
    async (params: SendMessageParams) => {
      // Analytics identity of THIS send, read synchronously: `chat_send` was
      // fired by ChatInput an instant ago, so the latest run token is ours.
      // Reading it after an await could pick up another conversation's send.
      const runToken = getRunToken();
      // «أسئلة المتابعة»: the user has moved on. Late questions still on their
      // way no longer open the sheet (they join the line / the pill instead),
      // and a sheet left open closes — its questions are about to be parked.
      quietFollowUpPolls(params.conversationId);
      useChatStore.getState().closeFollowUpSheet(params.conversationId);
      // Claim the conversation. Supersedes ONLY a send still in flight in the
      // SAME conversation (regenerate / edit / retry funnel through here);
      // streams in other conversations keep running untouched.
      const sendId = useChatStore.getState().beginSend(params.conversationId);
      try {
        await runSend(params, sendId, runToken);
      } finally {
        // Every exit — done, refusal, error, abort, retry budget spent —
        // releases the slot, so nothing stale counts toward the parallel cap.
        useChatStore.getState().endSend(params.conversationId, sendId);
        // …and refetches the questions: whatever this send did to them
        // (answered, parked, refused and so untouched) is now the server's.
        invalidateFollowUpQuestions(qc, params.conversationId);
      }
    },
    [runSend, qc],
  );

  const stopStreaming = useCallback((conversationId: string) => {
    useChatStore.getState().stopStreaming(conversationId);
  }, []);

  /**
   * Find all messages in the query cache for a conversation, flattened
   * in chronological order (oldest first).
   */
  const getMessagesFromCache = useCallback(
    (conversationId: string): Message[] => {
      const cached = qc.getQueryData<{
        pages: MessageListResponse[];
        pageParams: (string | undefined)[];
      }>(messageKeys.list(conversationId));
      if (!cached?.pages) return [];

      const all: Message[] = [];
      // Pages are [newest, older, oldest...], messages within each are newest-first
      for (let i = cached.pages.length - 1; i >= 0; i--) {
        const page = cached.pages[i];
        all.push(...[...page.messages].reverse());
      }
      return all;
    },
    [qc]
  );

  /**
   * Regenerate: find the user message that preceded the given assistant message
   * and re-send it through the normal sendMessage flow.
   */
  const regenerateMessage = useCallback(
    async ({ conversationId, messageId, caseId }: RegenerateParams) => {
      const messages = getMessagesFromCache(conversationId);
      const assistantIdx = messages.findIndex((m) => m.message_id === messageId);
      if (assistantIdx < 0) return;

      // Walk backwards from the assistant message to find the preceding user message
      let userContent: string | null = null;
      for (let i = assistantIdx - 1; i >= 0; i--) {
        if (messages[i].role === "user") {
          userContent = messages[i].content;
          break;
        }
      }

      if (!userContent) return;

      await sendMessage({ conversationId, content: userContent, caseId });
    },
    [sendMessage, getMessagesFromCache]
  );

  /**
   * Edit and resend: send the new (edited) content as a fresh message.
   * The original message stays in history.
   */
  const editAndResend = useCallback(
    async ({ conversationId, newContent, caseId }: EditAndResendParams) => {
      if (!newContent.trim()) return;
      await sendMessage({ conversationId, content: newContent, caseId });
    },
    [sendMessage]
  );

  /**
   * Retry: re-send a failed message using its original content.
   */
  const retryMessage = useCallback(
    async ({ conversationId, messageId, caseId }: RetryParams) => {
      const messages = getMessagesFromCache(conversationId);
      const failedMsg = messages.find((m) => m.message_id === messageId);
      if (!failedMsg) return;

      // A failed plan-card click retries as the same choice (its optimistic
      // row carries {run_id, plan_choice}, see runSend).
      const meta = failedMsg.metadata;
      const option = meta?.plan_choice;
      const planChoice: PlanChoicePayload | null =
        meta?.kind === "agent_answer" &&
        typeof meta.run_id === "string" &&
        (option === "plan" || option === "cheaper" || option === "ordinary")
          ? { run_id: meta.run_id, option }
          : null;
      // A failed sheet send retries with its answers (see the map's comment).
      const followUp = followUpByOptimisticId.get(messageId) ?? null;
      followUpByOptimisticId.delete(messageId);

      // Remove the failed message from cache before re-sending
      qc.setQueryData<{
        pages: MessageListResponse[];
        pageParams: (string | undefined)[];
      }>(messageKeys.list(conversationId), (old) => {
        if (!old) return old;
        return {
          ...old,
          pages: old.pages.map((page) => ({
            ...page,
            messages: page.messages.filter((m) => m.message_id !== messageId),
          })),
        };
      });

      await sendMessage({
        conversationId,
        content: failedMsg.content,
        caseId,
        planChoice,
        followUp,
      });
    },
    [sendMessage, getMessagesFromCache, qc]
  );

  /**
   * Resend after a deep-search refusal. Unlike a points block, that turn was
   * saved and answered, so the message is in the thread and not in the composer.
   * Waits out the refusal's stream, because a fast tap can land before `done`
   * and the backend absorbs a send while a run is live. Same shape as
   * `regenerateMessage`: the earlier turn stays in history.
   */
  const resendLastUserMessage = useCallback(
    async ({ conversationId, caseId }: ResendLastParams) => {
      await waitForStreamEnd(conversationId);
      const messages = getMessagesFromCache(conversationId);
      for (let i = messages.length - 1; i >= 0; i--) {
        if (messages[i].role === "user") {
          await sendMessage({
            conversationId,
            content: messages[i].content,
            caseId,
          });
          return;
        }
      }
    },
    [sendMessage, getMessagesFromCache]
  );

  return {
    sendMessage,
    stopStreaming,
    regenerateMessage,
    editAndResend,
    retryMessage,
    resendLastUserMessage,
  };
}

// -----------------------------------------------
// Helper: which reply a follow-up questions event belongs to
// -----------------------------------------------

/** The event's own `message_id`, else the reply this stream is writing. */
function followUpReplyId(raw: unknown, fallback: string | null): string | null {
  return typeof raw === "string" && raw.trim() !== "" ? raw.trim() : fallback;
}

// -----------------------------------------------
// Helper: fold live next-step chips into a message's metadata
// -----------------------------------------------

/**
 * Merge `next_steps` into `metadata` without touching its other keys. Returns
 * the metadata unchanged when there are no chips, so a turn without them keeps
 * its exact shape (and `undefined` stays `undefined`).
 */
function withNextSteps(
  metadata: Message["metadata"],
  nextSteps: NextStep[],
): Message["metadata"] {
  if (nextSteps.length === 0) return metadata;
  return { ...(metadata ?? {}), next_steps: nextSteps };
}

/**
 * Merge `templates_used` into `metadata`. Only sets the key when the live
 * value is defined — an empty list is kept (it means "drafted without a
 * template"), while `undefined` leaves the metadata untouched.
 */
function withTemplatesUsed(
  metadata: Message["metadata"],
  templatesUsed: TemplateUsed[] | undefined,
): Message["metadata"] {
  if (templatesUsed === undefined) return metadata;
  return { ...(metadata ?? {}), templates_used: templatesUsed };
}

// -----------------------------------------------
// Helper: mark an optimistic message as failed
// -----------------------------------------------

function markOptimisticFailed(
  qc: ReturnType<typeof useQueryClient>,
  conversationId: string,
  optimisticId: string
): void {
  qc.setQueryData<{ pages: MessageListResponse[]; pageParams: (string | undefined)[] }>(
    messageKeys.list(conversationId),
    (old) => {
      if (!old) return old;
      return {
        ...old,
        pages: old.pages.map((page) => ({
          ...page,
          messages: page.messages.map((msg) =>
            msg.message_id === optimisticId
              ? { ...msg, isFailed: true, isOptimistic: false }
              : msg
          ),
        })),
      };
    }
  );
}

// -----------------------------------------------
// Helper: remove an optimistic message entirely
// -----------------------------------------------

/**
 * Drop an optimistic user message from the cache. Used when a send is rejected
 * as a duplicate (a pipeline is already running for the conversation): the
 * optimistic bubble is a duplicate of the message that's already being
 * answered, so we remove it rather than leaving it stuck or flagging it failed.
 */
function removeOptimisticMessage(
  qc: ReturnType<typeof useQueryClient>,
  conversationId: string,
  optimisticId: string
): void {
  qc.setQueryData<{ pages: MessageListResponse[]; pageParams: (string | undefined)[] }>(
    messageKeys.list(conversationId),
    (old) => {
      if (!old) return old;
      return {
        ...old,
        pages: old.pages.map((page) => ({
          ...page,
          messages: page.messages.filter((m) => m.message_id !== optimisticId),
        })),
      };
    }
  );
}

// -----------------------------------------------
// Helper: replace optimistic ID with real server ID
// -----------------------------------------------

/**
 * Patch the lock state of a workspace_item across both the detail cache and
 * the conversation list cache so the NoteEditor's lock UI flips immediately
 * without a network refetch. ``locked_until = null`` clears the lock.
 */
function patchWorkspaceItemLock(
  qc: ReturnType<typeof useQueryClient>,
  conversationId: string,
  itemId: string,
  lockedUntil: string | null,
): void {
  const apply = <T extends Pick<WorkspaceItem, "item_id" | "metadata">>(
    item: T,
  ): T => ({
    ...item,
    metadata: {
      ...(item.metadata ?? {}),
      locked_until: lockedUntil,
    },
    locked_by_agent_until: lockedUntil,
  } as T);

  qc.setQueryData<WorkspaceItem>(workspaceKeys.detail(itemId), (old) =>
    old && old.item_id === itemId ? apply(old) : old,
  );

  qc.setQueryData<WorkspaceItemListResponse>(
    workspaceKeys.byConversation(conversationId),
    (old) => {
      if (!old) return old;
      return {
        ...old,
        items: old.items.map((it) => (it.item_id === itemId ? apply(it) : it)),
      };
    },
  );
}

/**
 * Upsert the user message into the cache once the server confirms it
 * (message_start). Normally this just swaps the optimistic row's id in place.
 * But the initial messages-fetch for a brand-new conversation can resolve
 * empty (before the user row is persisted) and wipe the optimistic bubble — in
 * that case the optimistic id is gone, so we re-add the user message from the
 * real id + content so it never disappears mid-run.
 */
function reinstateUserMessage(
  qc: QueryClient,
  conversationId: string,
  optimisticId: string,
  realId: string,
  content: string,
  attachments: Attachment[],
  metadata?: Message["metadata"],
): void {
  qc.setQueryData<{ pages: MessageListResponse[]; pageParams: (string | undefined)[] }>(
    messageKeys.list(conversationId),
    (old) => {
      const base =
        old ?? { pages: [{ messages: [], has_more: false }], pageParams: [undefined] };
      const present = base.pages.some((p) =>
        p.messages.some(
          (m) => m.message_id === optimisticId || m.message_id === realId,
        ),
      );
      if (present) {
        // Optimistic (or real) row still in cache → swap the id in place.
        return {
          ...base,
          pages: base.pages.map((page) => ({
            ...page,
            messages: page.messages.map((msg) =>
              msg.message_id === optimisticId
                ? { ...msg, message_id: realId, isOptimistic: false }
                : msg,
            ),
          })),
        };
      }
      // Optimistic row was clobbered by an empty fetch → re-add it.
      const restored: Message = {
        message_id: realId,
        conversation_id: conversationId,
        role: "user",
        content,
        attachments,
        created_at: new Date().toISOString(),
        artifact_ids: undefined,
        ...(metadata ? { metadata } : {}),
      };
      const pages = base.pages.length ? base.pages : [{ messages: [], has_more: false }];
      const newPages = [...pages];
      newPages[0] = { ...newPages[0], messages: [restored, ...newPages[0].messages] };
      return { ...base, pages: newPages };
    },
  );
}
