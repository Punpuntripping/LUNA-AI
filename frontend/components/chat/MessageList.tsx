"use client";

import {
  Fragment,
  memo,
  useEffect,
  useRef,
  useCallback,
  useMemo,
  useState,
} from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { useMessages, PLACEHOLDER_MAX_AGE_MS } from "@/hooks/use-messages";
import { useConversationWorkspace } from "@/hooks/use-workspace";
import { useIsDemoConversation } from "@/hooks/use-demo-conversation";
import { parseNextSteps } from "@/lib/next-steps";
import { parseTemplatesUsed } from "@/lib/templates-used";
import { useFollowUpQuestions } from "@/hooks/use-follow-up-questions";
import {
  questionsForMessage,
  type FollowUpQuestion,
} from "@/lib/contracts/follow-up-questions";
import { useChatStore, useIsStreaming } from "@/stores/chat-store";
import { useTourStore } from "@/stores/tour-store";
import { wiPreviewVisibleContent } from "@/lib/contracts/wi-preview";
import { hasFileRefTag } from "@/lib/source-menu";
import {
  MessageBubble,
  type ArtifactLookup,
} from "@/components/chat/MessageBubble";
import { isThreadDraft } from "@/lib/contracts/draft-threads";
import { TypingIndicator } from "@/components/chat/TypingIndicator";
import { DeepSearchProgress } from "@/components/chat/DeepSearchProgress";
import { FilesProgress } from "@/components/chat/FilesProgress";
import { DeepSearchSummaryChip } from "@/components/chat/DeepSearchSummaryChip";
import { FailedResponseBubble } from "@/components/chat/FailedResponseBubble";
import { ScrollToBottom } from "@/components/chat/ScrollToBottom";
import { LibraryGreeting } from "@/components/chat/LibraryGreeting";
import type { PlanChoiceHandler } from "@/components/chat/PlanCard";
import type { Message, TemplateUsed } from "@/types";

/**
 * Layer 1: an assistant row with no content yet is an in-flight placeholder —
 * the backend inserts the assistant message empty at run start and only fills
 * it when the pipeline completes. It must never render as a finished (blank)
 * card; the list shows a thinking indicator for it instead.
 */
function isEmptyAssistantRow(m: Message): boolean {
  return (
    m.role === "assistant" &&
    !m.isOptimistic &&
    (m.content ?? "").trim() === "" &&
    !(m.artifact_ids && m.artifact_ids.length > 0)
  );
}

/** Pixel threshold: user is considered "near bottom" if within this distance. */
const NEAR_BOTTOM_THRESHOLD = 100;

interface MessageListProps {
  conversationId: string;
  className?: string;
  /** Called when user clicks Regenerate on an assistant message */
  onRegenerate?: (messageId: string) => void;
  /** Called when user edits their own message and clicks Save & Send */
  onEditResend?: (messageId: string, newContent: string) => void;
  /** Called when user clicks Retry on a failed message */
  onRetry?: (messageId: string) => void;
  /** «بحث شامل» plan-card button → send the choice (see PlanCard). */
  onPlanChoice?: PlanChoiceHandler;
}

export function MessageList({
  conversationId,
  className,
  onRegenerate,
  onEditResend,
  onRetry,
  onPlanChoice,
}: MessageListProps) {
  const {
    data,
    isLoading,
    isFetchingNextPage,
    hasNextPage,
    fetchNextPage,
  } = useMessages(conversationId);

  // Every stream read is keyed by THIS conversation's id (parallel
  // conversations: several can stream at once, each in its own slot).
  const streamingMessageId = useChatStore(
    (s) => s.streams[conversationId]?.messageId ?? null,
  );
  // Deliberately NOT the content string: the list must not re-render per
  // reveal frame. StreamingMessageRow (bottom of file) is the only content
  // subscriber; the list only needs the empty→non-empty flip to swap the
  // typing indicator for the live bubble.
  const hasStreamContent = useChatStore(
    (s) => (s.streams[conversationId]?.content.length ?? 0) > 0,
  );
  const isStreaming = useIsStreaming(conversationId);
  const libraryGreeting = useChatStore((s) => s.libraryGreeting);

  // Window C: artifact lookup keyed by workspace_item.item_id → {kind, title}.
  // Re-uses the workspace list query the WorkspacePane already loads so this
  // is free of additional network cost in steady state.
  const {
    data: workspaceData,
    isError: workspaceError,
    isFetching: workspaceFetching,
  } = useConversationWorkspace(conversationId);
  const artifactLookup = useMemo(() => {
    const out: ArtifactLookup = {};
    for (const item of workspaceData?.items ?? []) {
      out[item.item_id] = {
        kind: item.kind,
        title: item.title,
        // Same read as WorkspaceCard's badge, so the «افتح ال…» button names
        // the card by exactly what the card itself calls itself.
        // A draft of a thread is «المسودة» whatever document it is.
        subtype: isThreadDraft(item)
          ? undefined
          : (item.metadata as { subtype?: string } | undefined)?.subtype,
        // Migration 052 alias: lets the chips echo the «WI-1» the reply text
        // cites, so the sentence and the button name the same thing.
        // A draft goes by its number in the thread, not by a «WI-1».
        wi_seq: isThreadDraft(item) ? undefined : item.wi_seq,
        // «من مستنداتك» under the button: only a report whose (visible) body
        // carries a file tag can have file refs — the others are never asked.
        hasFileRefs:
          item.kind === "agent_search" && hasFileRefTag(wiPreviewVisibleContent(item)),
      };
    }
    return out;
  }, [workspaceData?.items]);
  // The «افتح …» button lists outputs only, so it waits until the card list can
  // say what each card is (sources_button_outputs.md §1): not loaded yet, or —
  // on the latest reply only — a refetch in flight while one of its cards is
  // missing (a card its run just created). Older replies never wait on a
  // refetch: a card missing there is gone, and holding them back would blink
  // every button on each refetch. A failed list answers with what it has:
  // every card unknown, so the button keeps them all, as before.
  const workspaceListLoading = workspaceData === undefined && !workspaceError;
  const lookupPendingFor = (ids: readonly string[], isLatest: boolean): boolean =>
    workspaceListLoading ||
    (isLatest && workspaceFetching && ids.some((id) => !artifactLookup[id]));

  const openWorkspaceItem = useChatStore((s) => s.openWorkspaceItem);
  const openWorkspaceItemAtReference = useChatStore(
    (s) => s.openWorkspaceItemAtReference,
  );
  // Phase E (§9 O5): item ids the planner referenced for each assistant
  // message in this conversation. Reading the whole map is cheap (keyed by
  // message_id, sparse) and means a new SSE event causes an O(1) selector
  // re-render even when the message-cache is otherwise stale.
  const referencedItemsByMessage = useChatStore(
    (s) => s.referencedItemsByMessage,
  );
  // deep_search_progress_bar plan: sealed receipts of finished deep_search
  // runs, keyed by assistant message_id. Written ONCE per run (at `done`), so
  // subscribing to the whole record costs the list a single extra render —
  // the live progress slice is deliberately NOT read here (that would
  // re-render the list on every progress event).
  const deepSearchSummaries = useChatStore((s) => s.deepSearchSummaries);
  // next_step_suggestions §3.7: chips from the live `next_steps` SSE event,
  // keyed by message_id — the fallback for the window where the post-stream
  // refetch has replaced the cached row before the server persisted
  // `metadata.next_steps`. Written once per run, so the extra render is free.
  const nextStepsByMessage = useChatStore((s) => s.nextStepsByMessage);
  // «القوالب المستخدمة في الكتابة»: live `templates_used` SSE items keyed by
  // message_id — fallback until the refetched row carries
  // `metadata.templates_used`.
  const templatesUsedByMessage = useChatStore((s) => s.templatesUsedByMessage);
  // The shared demo conversation replaces its composer with a CTA, so a chip
  // there would paste into nothing — suppress them.
  const isDemo = useIsDemoConversation(conversationId);

  const handleOpenArtifact = useCallback(
    (itemId: string) => {
      openWorkspaceItem(conversationId, itemId);
    },
    [openWorkspaceItem, conversationId],
  );

  // The button's «الخيوط» row → «المخرجات» › «الملفات» › «الخيوط»: the same
  // pane moves as the «البحث الشامل» tour's step 2 (open the pane, back to its
  // list, ask for «الخيوط»), asked once so the next visit opens on «الملفات».
  const handleOpenThreads = useCallback(() => {
    const chat = useChatStore.getState();
    if (!chat.workspaceByConversation[conversationId]?.isOpen) {
      chat.toggleWorkspace(conversationId);
    }
    useChatStore.getState().closeWorkspaceItem(conversationId);
    useTourStore.getState().requestPaneThreads(conversationId, { once: true });
  }, [conversationId]);

  // Citation clicks always target the message's first agent_search artifact.
  // The id itself is resolved per message in the render loop (a value-stable
  // string); this navigate callback is identity-stable, so memo(MessageBubble)
  // and the memoized MarkdownRenderer under it never re-render — the old
  // per-render closure here defeated both memos on every stream token.
  const handleCitationNavigate = useCallback(
    (artifactId: string, n: number) => {
      openWorkspaceItemAtReference(conversationId, artifactId, n);
    },
    [openWorkspaceItemAtReference, conversationId],
  );

  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const prevMessageCountRef = useRef(0);
  const isInitialLoadRef = useRef(true);

  // -----------------------------------------------
  // Smart scroll state
  // -----------------------------------------------
  const [isNearBottom, setIsNearBottom] = useState(true);
  const [newMessageCount, setNewMessageCount] = useState(0);
  const isNearBottomRef = useRef(true);
  const rafIdRef = useRef<number | null>(null);

  // Flatten pages into a single array, reversing since API returns newest-first.
  // Dedupe by message_id — the SSE `done` handler optimistically prepends the
  // assistant message into page 0 just before the post-stream invalidate
  // refetches the list, so the same id can land in two pages until the next
  // render settles. Skipping the second occurrence keeps React's keyed-children
  // happy without losing the no-flash UX.
  const messages: Message[] = useMemo(() => {
    if (!data?.pages) return [];
    const seen = new Set<string>();
    const all: Message[] = [];
    // Pages are in order [newest, older, oldest...]
    // We need oldest-first for display, so reverse pages then reverse messages within
    for (let i = data.pages.length - 1; i >= 0; i--) {
      const page = data.pages[i];
      // Messages within a page are newest-first, so reverse them
      for (const m of [...page.messages].reverse()) {
        if (seen.has(m.message_id)) continue;
        seen.add(m.message_id);
        all.push(m);
      }
    }
    return all;
  }, [data?.pages]);

  // next_step_suggestions D3: chips belong to the LATEST assistant reply only,
  // i.e. the last row of the thread. Once the user sends, their (optimistic)
  // message becomes the last row and the chips disappear on their own.
  const lastMessage = messages.length > 0 ? messages[messages.length - 1] : null;
  const latestAssistantId =
    lastMessage && lastMessage.role === "assistant" ? lastMessage.message_id : null;
  const latestAssistantMetadataSteps =
    lastMessage && lastMessage.role === "assistant"
      ? lastMessage.metadata?.next_steps
      : undefined;
  // Memoised so the array identity is stable across renders and
  // memo(MessageBubble) stays a cache hit while another row streams.
  const latestNextSteps = useMemo(() => {
    if (!latestAssistantId || isDemo) return undefined;
    // Persisted metadata wins (survives reload); the live SSE copy covers the
    // gap before the server row carries it.
    const persisted = parseNextSteps(latestAssistantMetadataSteps);
    if (persisted.length > 0) return persisted;
    const live = nextStepsByMessage[latestAssistantId];
    return live && live.length > 0 ? live : undefined;
  }, [latestAssistantId, latestAssistantMetadataSteps, nextStepsByMessage, isDemo]);

  // «القوالب المستخدمة في الكتابة» — shown under EVERY assistant answer that
  // drafted something (not only the latest). Persisted metadata wins; the live
  // SSE copy covers the gap. Memoised into one map so each row's array keeps
  // its identity across renders (memo(MessageBubble) stays a cache hit).
  // Absent key = the turn drafted nothing; `[]` = drafted without a template.
  const templatesUsedById = useMemo(() => {
    const out: Record<string, TemplateUsed[]> = {};
    for (const m of messages) {
      if (m.role !== "assistant") continue;
      const persisted = parseTemplatesUsed(m.metadata?.templates_used);
      const value = persisted ?? templatesUsedByMessage[m.message_id];
      if (value !== undefined) out[m.message_id] = value;
    }
    return out;
  }, [messages, templatesUsedByMessage]);

  // «أسئلة المتابعة» (search_assessor_threads.md §15): the conversation's open
  // + pending questions, grouped by the reply that asked them — the line under
  // that reply shows while it has any. Built from the questions alone (not the
  // message list) so each reply's array keeps its identity across message
  // refetches and memo(MessageBubble) stays a cache hit.
  //
  // `awaitReplyId`: the page was (re)loaded while the latest reply's questions
  // were still being prepared (the backend clears the flag once they land, or
  // when there are none) — refetch for a while, counted from now, until they
  // show up. That only makes the line appear; a sheet never opens on its own
  // outside a live arrival.
  const awaitsLateQuestions =
    lastMessage !== null &&
    lastMessage.role === "assistant" &&
    lastMessage.metadata?.follow_up_questions_pending === true;
  const { questions: followUpQuestions } = useFollowUpQuestions(conversationId, {
    enabled: !isDemo,
    awaitReplyId: awaitsLateQuestions ? lastMessage.message_id : null,
  });
  const followUpByMessage = useMemo(() => {
    const out: Record<string, FollowUpQuestion[]> = {};
    for (const q of followUpQuestions) {
      const messageId = q.message_id;
      if (!messageId || messageId in out) continue;
      const own = questionsForMessage(followUpQuestions, messageId);
      if (own.length > 0) out[messageId] = own;
    }
    return out;
  }, [followUpQuestions]);

  // -----------------------------------------------
  // Scroll position tracking (throttled via rAF)
  // -----------------------------------------------
  const handleScroll = useCallback(() => {
    // Cancel any pending rAF to avoid stacking
    if (rafIdRef.current !== null) return;

    rafIdRef.current = requestAnimationFrame(() => {
      rafIdRef.current = null;
      const container = scrollContainerRef.current;
      if (!container) return;

      const distanceFromBottom =
        container.scrollHeight - container.scrollTop - container.clientHeight;
      const nearBottom = distanceFromBottom <= NEAR_BOTTOM_THRESHOLD;

      // Only update state (and trigger re-render) when the value changes
      if (nearBottom !== isNearBottomRef.current) {
        isNearBottomRef.current = nearBottom;
        setIsNearBottom(nearBottom);

        // When user scrolls back to bottom, clear the new message badge
        if (nearBottom) {
          setNewMessageCount(0);
        }
      }
    });
  }, []);

  // Cleanup rAF on unmount
  useEffect(() => {
    return () => {
      if (rafIdRef.current !== null) {
        cancelAnimationFrame(rafIdRef.current);
      }
    };
  }, []);

  // -----------------------------------------------
  // Auto-scroll to bottom (smart: respects user intent)
  // -----------------------------------------------
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;

    const currentCount = messages.length;
    const isNewMessage = currentCount > prevMessageCountRef.current;
    prevMessageCountRef.current = currentCount;

    // On initial load, always scroll instantly to bottom
    if (isInitialLoadRef.current && currentCount > 0) {
      isInitialLoadRef.current = false;
      container.scrollTop = container.scrollHeight;
      // Mark user as "near bottom" after initial scroll
      isNearBottomRef.current = true;
      setIsNearBottom(true);
      return;
    }

    // Streaming transitions (indicator mounts, first token lands): pin to
    // bottom if the user is there. Per-frame growth is followed by the
    // imperative store subscription below, not by this effect.
    if (isStreaming && isNearBottomRef.current) {
      container.scrollTop = container.scrollHeight;
      return;
    }

    // New message arrived (not streaming): scroll if near bottom, else bump badge
    if (isNewMessage && !isStreaming) {
      if (isNearBottomRef.current) {
        container.scrollTo({ top: container.scrollHeight, behavior: "smooth" });
      } else {
        // User is scrolled up — increment new message badge count
        setNewMessageCount((prev) => prev + 1);
      }
    }
  }, [messages.length, isStreaming, hasStreamContent]);

  // Pin-to-bottom while text streams in. Reveal frames update streamingContent
  // up to once per animation frame; subscribing imperatively lets us follow
  // the growth with a bare scrollTop write — zero React re-renders involved.
  useEffect(() => {
    if (!isStreaming) return;
    return useChatStore.subscribe((state, prev) => {
      if (
        state.streams[conversationId]?.content ===
        prev.streams[conversationId]?.content
      ) {
        return;
      }
      if (!isNearBottomRef.current) return;
      const container = scrollContainerRef.current;
      if (container) container.scrollTop = container.scrollHeight;
    });
  }, [isStreaming, conversationId]);

  // iOS keyboard resilience (mobile_compatibility §3.7). Opening the keyboard
  // shrinks the VISUAL viewport without reflowing the layout viewport — Safari
  // does not honour `interactiveWidget: "resizes-content"` — so the newest
  // message ends up behind the keys with no scroll event to react to. The
  // `visualViewport` resize is the only signal that fires, and re-running the
  // same pin-to-bottom write keeps the reader where they were. Guarded by
  // `isNearBottomRef` so a user reading history is never yanked down.
  useEffect(() => {
    const viewport = window.visualViewport;
    if (!viewport) return;
    const handleViewportResize = () => {
      if (!isNearBottomRef.current) return;
      const container = scrollContainerRef.current;
      if (container) container.scrollTop = container.scrollHeight;
    };
    viewport.addEventListener("resize", handleViewportResize);
    return () => viewport.removeEventListener("resize", handleViewportResize);
  }, []);

  // The list itself changed height — the «أسئلة المتابعة» sheet opened or
  // closed over the composer, the composer grew a line, the window resized.
  // A shorter list would otherwise hide the reply that was at the bottom.
  // Same rule as above: only a reader who was at the bottom is kept there.
  //
  // "Was at the bottom" is measured here against the height the list had
  // BEFORE the change. `isNearBottomRef` cannot answer that: a shrinking list
  // can fire a scroll event of its own in the same frame (the browser settling
  // an earlier smooth scroll), and the handler above has by then measured
  // against the new height and said "scrolled up".
  const hasScrollContainer = !isLoading && (messages.length > 0 || isStreaming);
  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!hasScrollContainer || !container) return;
    if (typeof ResizeObserver === "undefined") return;
    let lastHeight = container.clientHeight;
    const observer = new ResizeObserver(() => {
      const height = container.clientHeight;
      if (height === lastHeight) return;
      const wasNearBottom =
        container.scrollHeight - container.scrollTop - lastHeight <=
        NEAR_BOTTOM_THRESHOLD;
      lastHeight = height;
      if (!wasNearBottom) return;
      container.scrollTop = container.scrollHeight;
      if (!isNearBottomRef.current) {
        isNearBottomRef.current = true;
        setIsNearBottom(true);
      }
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, [hasScrollContainer]);

  // Reset initial load flag when conversation changes
  useEffect(() => {
    isInitialLoadRef.current = true;
    prevMessageCountRef.current = 0;
    isNearBottomRef.current = true;
    setIsNearBottom(true);
    setNewMessageCount(0);
  }, [conversationId]);

  // -----------------------------------------------
  // Scroll-to-bottom button handler
  // -----------------------------------------------
  const scrollToBottom = useCallback(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    container.scrollTo({ top: container.scrollHeight, behavior: "smooth" });
    // Optimistically set near bottom so button hides immediately
    isNearBottomRef.current = true;
    setIsNearBottom(true);
    setNewMessageCount(0);
  }, []);

  // -----------------------------------------------
  // Intersection observer for infinite scroll (load older messages)
  // -----------------------------------------------
  const observerRef = useRef<IntersectionObserver | null>(null);
  const topSentinelCallback = useCallback(
    (node: HTMLDivElement | null) => {
      if (observerRef.current) observerRef.current.disconnect();
      if (!node) return;

      observerRef.current = new IntersectionObserver(
        (entries) => {
          if (entries[0].isIntersecting && hasNextPage && !isFetchingNextPage) {
            void fetchNextPage();
          }
        },
        { threshold: 0.1 }
      );
      observerRef.current.observe(node);
    },
    [hasNextPage, isFetchingNextPage, fetchNextPage]
  );

  // Loading skeleton
  if (isLoading) {
    return (
      <div className={cn("flex-1 flex flex-col gap-4 p-4", className)}>
        {[1, 2, 3].map((i) => (
          // Mirrors the settled layout: everything anchors to the inline-start
          // (right in RTL) — user rows compact, assistant rows wide.
          <div
            key={i}
            className={cn(
              "rounded-2xl h-16 animate-pulse bg-muted me-auto",
              i % 2 === 0 ? "w-5/6" : "w-1/2"
            )}
          />
        ))}
      </div>
    );
  }

  // Empty state
  if (messages.length === 0 && !isStreaming) {
    // A library signup landed here: Rayhan's question about the carried page.
    if (libraryGreeting?.conversationId === conversationId) {
      return <LibraryGreeting greeting={libraryGreeting} className={className} />;
    }
    return (
      <div
        dir="rtl"
        lang="ar"
        className={cn(
          "flex-1 flex items-center justify-center text-center p-8",
          className
        )}
      >
        <p className="text-sm text-muted-foreground">
          ابدأ المحادثة بإرسال رسالة
        </p>
      </div>
    );
  }

  // Layer 1: if an empty placeholder is already in the list it renders its own
  // thinking indicator above — don't also show the standalone one (avoids two).
  const hasIncompletePlaceholder = messages.some(isEmptyAssistantRow);

  return (
    <div
      ref={scrollContainerRef}
      onScroll={handleScroll}
      className={cn("flex-1 overflow-y-auto relative", className)}
    >
      <div className="flex flex-col p-4 min-h-full max-w-3xl mx-auto w-full">
        {/* Top sentinel for infinite scroll */}
        <div ref={topSentinelCallback} className="h-1 shrink-0" />

        {/* Fetching older messages indicator */}
        {isFetchingNextPage && (
          <div className="flex justify-center py-3">
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
        )}

        {/* Messages */}
        {messages.map((msg, idx) => {
          // `isStreaming` is already scoped to this conversation, so the
          // global stream is only ever applied to its own conversation.
          const isStreamingThis =
            isStreaming &&
            (msg.isStreaming ||
              (streamingMessageId !== null &&
                msg.message_id === streamingMessageId));
          // Layer 1: never render an empty assistant placeholder as a finished
          // card. Show the thinking state until content lands — independent of
          // `isStreaming`, so it survives a dropped stream, reconnect, or a
          // page refresh while the run is still in flight.
          const isEmptyContent = isStreamingThis
            ? !hasStreamContent
            : (msg.content ?? "").trim() === "";
          if (
            msg.role === "assistant" &&
            !msg.isOptimistic &&
            isEmptyContent &&
            !(msg.artifact_ids && msg.artifact_ids.length > 0)
          ) {
            // The run behind this placeholder is dead once it's older than the
            // background-recovery window (the useMessages poll has given up)
            // AND no stream is feeding it here — e.g. the request died on
            // logout / a server restart. Convert the perpetual "ريحان يحلّل"
            // spinner into a failed bubble with a retry so it never spins
            // forever. An actively-streaming run (isStreamingThis) is never
            // failed, no matter how long it's been silent.
            //
            // When the server reports `run_active` it is the truth for the
            // newest row: false = nothing is running (the run died with a
            // restart) → fail now instead of spinning for the whole window;
            // true = still running → keep thinking however long it takes.
            // Older rows, and older backends without the field, use the age.
            const ageMs = Date.now() - new Date(msg.created_at).getTime();
            const runActive = data?.pages?.[0]?.run_active;
            const isNewest = idx === messages.length - 1;
            const isDead =
              !isStreamingThis &&
              (runActive === false ||
                ((!isNewest || runActive === undefined) &&
                  ageMs >= PLACEHOLDER_MAX_AGE_MS));
            if (isDead) {
              // A dead placeholder superseded by a newer turn (e.g. after a
              // retry) is just noise — drop it so only a still-relevant
              // failure shows.
              if (idx !== messages.length - 1) return null;
              return (
                <FailedResponseBubble
                  key={msg.message_id}
                  createdAt={msg.created_at}
                  // Retry = regenerate: re-run the user message that preceded
                  // this dead placeholder.
                  onRetry={
                    onRegenerate
                      ? () => onRegenerate(msg.message_id)
                      : undefined
                  }
                />
              );
            }
            return (
              // Inline-start (right in RTL) — same edge the answer text will
              // occupy, so the indicator morphs into the response in place.
              <div key={msg.message_id} className="flex justify-start mb-10">
                <ThinkingRow conversationId={conversationId} />
              </div>
            );
          }
          // Hot-path isolation: the row bound to the live stream subscribes
          // to the streaming buffer itself, so each reveal frame re-renders
          // it alone while every settled bubble above stays untouched.
          if (isStreamingThis) {
            return (
              <StreamingMessageRow
                key={msg.message_id}
                message={msg}
                conversationId={conversationId}
              />
            );
          }
          const ids = msg.artifact_ids;
          // Window B Tasks 5–7: prefer the persisted row value over the
          // store-only entry. The store is populated live by the
          // ``referenced_existing_item`` SSE event but does not survive a
          // refresh; the persisted column on ``messages.referenced_item_ids``
          // is the durable source.
          const referencedIds =
            (Array.isArray(msg.referenced_item_ids) && msg.referenced_item_ids.length > 0
              ? msg.referenced_item_ids
              : undefined) ?? referencedItemsByMessage[msg.message_id];
          const lookupPending =
            msg.role === "assistant" &&
            lookupPendingFor(
              [...(ids ?? []), ...(referencedIds ?? [])],
              msg.message_id === latestAssistantId,
            );
          // deep_search receipt: the live tracker collapses into this chip
          // once the run seals (session-only — absent after a reload).
          const deepSearchSummary = deepSearchSummaries[msg.message_id];
          return (
            <Fragment key={msg.message_id}>
              {deepSearchSummary && (
                <DeepSearchSummaryChip summary={deepSearchSummary} />
              )}
              <MessageBubble
                message={msg}
                onRegenerate={onRegenerate}
                onEditResend={onEditResend}
                onRetry={onRetry}
                artifactIds={ids}
                artifactLookup={artifactLookup}
                artifactLookupPending={lookupPending}
                onOpenArtifact={handleOpenArtifact}
                onOpenThreads={handleOpenThreads}
                isDemo={isDemo}
                citationArtifactId={ids?.find(
                  (id) => artifactLookup[id]?.kind === "agent_search",
                )}
                onCitationNavigate={handleCitationNavigate}
                referencedItemIds={referencedIds}
                templatesUsed={templatesUsedById[msg.message_id]}
                followUpQuestions={followUpByMessage[msg.message_id]}
                isLatestAssistant={msg.message_id === latestAssistantId}
                nextSteps={
                  msg.message_id === latestAssistantId
                    ? latestNextSteps
                    : undefined
                }
                // The demo conversation has no composer and refuses sends —
                // its plan card (if any) stays read-only.
                onPlanChoice={isDemo ? undefined : onPlanChoice}
              />
            </Fragment>
          );
        })}

        {/* Typing indicator: streaming started but no content yet — unless an
            empty placeholder row is already showing its own (Layer 1). */}
        {isStreaming && !hasStreamContent && !hasIncompletePlaceholder && (
          <div className="flex justify-start mb-10">
            <ThinkingRow conversationId={conversationId} />
          </div>
        )}

        {/* Streaming assistant bubble (when message_id hasn't been added to the query cache yet) */}
        {isStreaming &&
          streamingMessageId &&
          hasStreamContent &&
          !messages.some((m) => m.message_id === streamingMessageId) && (
            <StreamingMessageRow
              conversationId={conversationId}
              message={{
                message_id: streamingMessageId,
                conversation_id: conversationId,
                role: "assistant",
                content: "",
                attachments: [],
                created_at: new Date().toISOString(),
                // Window C: stream-in-progress bubbles never carry artifacts;
                // the chip and citation clicks stay disabled until the message
                // is replaced by the canonical row from the messages cache.
                artifact_ids: undefined,
                isStreaming: true,
              }}
            />
          )}

        {/* Bottom spacer */}
        <div className="h-1 shrink-0" />
      </div>

      {/* Scroll-to-bottom floating button — sticky to viewport bottom of scroll area */}
      <div className="sticky bottom-0 h-0 w-full pointer-events-none">
        <ScrollToBottom
          visible={!isNearBottom}
          newMessageCount={newMessageCount}
          onClick={scrollToBottom}
        />
      </div>
    </div>
  );
}

/**
 * The "assistant is working" row, in both slots where MessageList shows one
 * (the empty-placeholder path and the standalone path).
 *
 * The steps on this turn's files (``ocr_progress``) run before the router picks
 * a family, so their card («تجهيز المستندات») wins while on. ``deep_search``
 * runs for minutes, so it gets the live step tracker («بحث عميق» / «بحث شامل»);
 * every other family keeps the generic TypingIndicator. The reads live HERE
 * rather than in MessageList so these flips re-render this 1-line component
 * instead of the whole list.
 */
const ThinkingRow = memo(function ThinkingRow({
  conversationId,
}: {
  conversationId: string;
}) {
  const isExtracting = useChatStore(
    (s) => s.streams[conversationId]?.extractingDocuments ?? false,
  );
  const isDeepSearch = useChatStore(
    (s) => s.streams[conversationId]?.runningAgentFamily === "deep_search",
  );
  if (isExtracting) return <FilesProgress conversationId={conversationId} />;
  return isDeepSearch ? (
    <DeepSearchProgress conversationId={conversationId} />
  ) : (
    <TypingIndicator conversationId={conversationId} />
  );
});

/**
 * The sole subscriber of the per-frame streaming buffer. Isolating the
 * ``streamingContent`` read here means each reveal frame re-renders only this
 * one row — MessageList and every settled bubble above it stay untouched.
 */
const StreamingMessageRow = memo(function StreamingMessageRow({
  message,
  conversationId,
}: {
  message: Message;
  conversationId: string;
}) {
  const streamingContent = useChatStore(
    (s) => s.streams[conversationId]?.content ?? "",
  );
  const streamingMessage = useMemo(
    () => (message.isStreaming ? message : { ...message, isStreaming: true }),
    [message],
  );
  return (
    <MessageBubble
      message={streamingMessage}
      streamingContent={streamingContent}
    />
  );
});
