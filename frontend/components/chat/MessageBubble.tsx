"use client";

import {
  BookOpen,
  BookText,
  FileText,
  FileSearch,
  Gavel,
  ImageIcon,
  AlertCircle,
  PenLine,
  RefreshCw,
  Pencil,
  StickyNote,
  ThumbsUp,
  ThumbsDown,
  HelpCircle,
} from "lucide-react";
import { memo, useState, useCallback, useMemo, useRef, useEffect, type KeyboardEvent } from "react";
import TextareaAutosize from "react-textarea-autosize";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Tooltip,
  TooltipTrigger,
  TooltipContent,
  TooltipProvider,
} from "@/components/ui/tooltip";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { CopyMenu } from "@/components/common/CopyMenu";
import { cn } from "@/lib/utils";
import { getRelativeTimeAr } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth-store";
import { StreamingText } from "@/components/chat/StreamingText";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { NextStepChips } from "@/components/chat/NextStepChips";
import { TemplatesUsedLine } from "@/components/chat/TemplatesUsedLine";
import { FollowUpQuestionsLine } from "@/components/chat/FollowUpQuestionsLine";
import type { FollowUpQuestion } from "@/lib/contracts/follow-up-questions";
import { WiBadge } from "@/components/workspace/WiBadge";
import { getDoneAt } from "@/components/analytics/run-tracker";
import { useAnswerSeen } from "@/components/analytics/useAnswerSeen";
import { parseLibraryLinks, type LibraryLink } from "@/lib/contracts/library-links";
import { parseQuoteRefs, withQuoteRefs } from "@/lib/contracts/quote-refs";
import { QuoteRefMarker } from "@/components/chat/QuoteRefMarker";
import { PlanCard, type PlanChoiceHandler } from "@/components/chat/PlanCard";
import { parseExtendedPlan } from "@/lib/contracts/extended-plan";
import type {
  Attachment,
  Message,
  NextStep,
  TemplateUsed,
  WorkspaceItemKind,
} from "@/types";

type FeedbackState = "none" | "up" | "down";

/** What the chips need to name a workspace_item they link to. */
export interface ArtifactLookupEntry {
  kind: WorkspaceItemKind;
  title: string;
  /** ``metadata.subtype`` — names the artifact far better than kind does
   *  («التحليل القانوني» rather than «المسودة»). */
  subtype?: string | null;
  /** ``wi_seq`` — the «WI-3» alias the reply text itself may cite. */
  wi_seq?: number | null;
}

export type ArtifactLookup = Record<string, ArtifactLookupEntry>;

interface MessageBubbleProps {
  message: Message;
  streamingContent?: string;
  /** Called when user clicks Regenerate on an assistant message */
  onRegenerate?: (messageId: string) => void;
  /** Called when user edits their own message and clicks Save & Send */
  onEditResend?: (messageId: string, newContent: string) => void;
  /** Called when user clicks Retry on a failed message */
  onRetry?: (messageId: string) => void;
  /**
   * Workspace item ids associated with this assistant message (Window C).
   * When non-empty an inline "المصدر" chip renders next to the model badge.
   * Passed through unchanged for user / streaming bubbles where it is
   * always undefined.
   */
  artifactIds?: string[] | null;
  /** Resolve ``artifactIds[i]`` to its workspace_item kind + title. */
  artifactLookup?: ArtifactLookup;
  /** Open a workspace item in the pane (used by chip click). */
  onOpenArtifact?: (itemId: string) => void;
  /**
   * First ``agent_search`` artifact of this message — the target of ``[n]``
   * citation clicks. A plain string rather than a per-render closure so
   * ``memo(MessageBubble)`` and the memoized ``MarkdownRenderer`` under it
   * stay cache hits while another message streams.
   */
  citationArtifactId?: string;
  /** Navigate to reference ``n`` inside ``artifactId`` (identity-stable). */
  onCitationNavigate?: (artifactId: string, n: number) => void;
  /**
   * Earlier workspace_items this reply leans on without publishing a new
   * card (a reply built from a prior report). They open through the same
   * «افتح …» button as the turn's own cards, so every answer with a source
   * looks the same. Persisted ``messages.referenced_item_ids``, or the live
   * ``chat-store.referencedItemsByMessage`` entry before a reload.
   */
  referencedItemIds?: string[];
  /**
   * «القوالب المستخدمة في الكتابة»: the templates this answer's draft was built
   * on (persisted ``metadata.templates_used`` or the live SSE fallback).
   * ``undefined`` = the turn drafted nothing; ``[]`` = drafted without a
   * template. Passed for EVERY assistant message, not only the latest.
   */
  templatesUsed?: TemplateUsed[];
  /**
   * «أسئلة المتابعة»: this reply's questions that are still open or pending
   * (`questionsForMessage`). ``undefined`` when it has none — the line under
   * the reply shows only while there are some. Passed for EVERY assistant
   * message, not only the latest.
   */
  followUpQuestions?: FollowUpQuestion[];
  /**
   * next_step_suggestions plan §3.7: true only for the LAST message of the
   * thread when it is an assistant reply. Chips render only there, so they
   * vanish the moment the user sends a new message.
   */
  isLatestAssistant?: boolean;
  /**
   * Validated next-step chips for this message (persisted
   * ``metadata.next_steps`` or the live ``next_steps`` SSE fallback). Only
   * passed for the latest assistant message.
   */
  nextSteps?: NextStep[];
  /**
   * «بحث شامل» plan-card button → sends the choice as a normal message
   * (ChatContainer → useSendMessage). Only the card row uses it; it is live
   * only while that row is the latest message (``isLatestAssistant``).
   */
  onPlanChoice?: PlanChoiceHandler;
}

export const MessageBubble = memo(function MessageBubble({
  message,
  streamingContent,
  onRegenerate,
  onEditResend,
  onRetry,
  artifactIds,
  artifactLookup,
  onOpenArtifact,
  citationArtifactId,
  onCitationNavigate,
  referencedItemIds,
  templatesUsed,
  followUpQuestions,
  isLatestAssistant,
  nextSteps,
  onPlanChoice,
}: MessageBubbleProps) {
  const [feedback, setFeedback] = useState<FeedbackState>("none");
  const [isEditing, setIsEditing] = useState(false);
  const [editContent, setEditContent] = useState("");
  const editTextareaRef = useRef<HTMLTextAreaElement>(null);
  // Narrow selectors (strings) so settled bubbles never re-render on other
  // auth-store changes. `call_name` wins — see lib/user-name.ts.
  const callName = useAuthStore((s) => s.user?.call_name);
  const fullName = useAuthStore((s) => s.user?.full_name_ar);
  const userName = callName || fullName || "أنت";

  const isUser = message.role === "user";
  const isCurrentlyStreaming = message.isStreaming && streamingContent !== undefined;
  const isCompleted = !isCurrentlyStreaming && !message.isOptimistic;
  const metadataKind = message.metadata?.kind;
  const isAgentQuestion = metadataKind === "agent_question";
  const isAgentAnswer = metadataKind === "agent_answer";
  const agentSuggestions = isAgentQuestion ? message.metadata?.suggestions : undefined;
  // «بحث شامل» plan card (extended_search.md §4.4): an agent_question row
  // paused with ``pause_reason = "extended_plan"``. A malformed card falls
  // back to the row's text (the same plan in words). Memoized on the raw value
  // so the card's props keep their identity while another message streams.
  const rawExtendedPlan =
    isAgentQuestion && message.metadata?.pause_reason === "extended_plan"
      ? message.metadata?.extended_plan
      : undefined;
  const planCard = useMemo(
    () => (rawExtendedPlan === undefined ? null : parseExtendedPlan(rawExtendedPlan)),
    [rawExtendedPlan]
  );
  // Window C: assistant messages whose agent run produced one or more
  // workspace_items get an inline source chip + clickable citations.
  // Defensive check — backend may not yet populate this field.
  const hasArtifacts =
    !isUser &&
    !isAgentQuestion &&
    Array.isArray(artifactIds) &&
    artifactIds.length > 0;
  // The cards the «افتح …» button opens: this turn's own, then earlier ones
  // the reply leans on. One button for both (owner, 2026-11-03): a reply
  // built from a prior report gets the same green CTA as a search reply.
  // ``hasArtifacts`` stays own-cards-only — citations resolve against it.
  const referencedOnly =
    !isUser && !isAgentQuestion && Array.isArray(referencedItemIds)
      ? referencedItemIds.filter((id) => !artifactIds?.includes(id))
      : [];
  const openIds = hasArtifacts
    ? [...artifactIds!, ...referencedOnly]
    : referencedOnly;
  // OCR page-budget notices for this turn's files (persisted
  // ``metadata.ocr_notices``; arrives with the refetch at done).
  const rawOcrNotices = !isUser && !isAgentQuestion ? message.metadata?.ocr_notices : undefined;
  const ocrNotices = Array.isArray(rawOcrNotices)
    ? rawOcrNotices.filter((n): n is string => typeof n === "string" && n.trim() !== "")
    : [];
  // «اقرأ الحكم كاملًا»: the ruling pages this reply quotes or corrects
  // (persisted ``metadata.library_links``; it arrives with the refetch at done).
  const libraryLinks =
    !isUser && !isAgentQuestion ? parseLibraryLinks(message.metadata?.library_links) : [];
  // A reply built from a prior report: its quotes sit behind the text's
  // ``[n]`` and open in place (persisted ``metadata.quote_refs``; like the
  // links, it arrives with the refetch at done). Memoized on the raw value so
  // the renderer below stays a cache hit while another message streams.
  const rawQuoteRefs = !isUser && !isAgentQuestion ? message.metadata?.quote_refs : undefined;
  const quoteRefs = useMemo(() => parseQuoteRefs(rawQuoteRefs), [rawQuoteRefs]);
  const renderQuoteCitation = useMemo(
    () =>
      quoteRefs.length > 0
        ? (n: number) => (
            <QuoteRefMarker n={n} quote={quoteRefs.find((r) => r.n === n)} />
          )
        : undefined,
    [quoteRefs]
  );
  // «القوالب المستخدمة في الكتابة»: any settled assistant answer whose turn
  // drafted something — never mid-stream, never on a failed row or the
  // agent_question callout.
  const hasTemplatesUsed =
    !isUser &&
    !isAgentQuestion &&
    isCompleted &&
    !message.isFailed &&
    Array.isArray(templatesUsed);

  // «أسئلة المتابعة» line: any settled answer that still has a question open
  // or pending — never mid-stream, never on a failed row or the
  // agent_question callout.
  const hasFollowUpQuestions =
    !isUser &&
    !isAgentQuestion &&
    isCompleted &&
    !message.isFailed &&
    Array.isArray(followUpQuestions) &&
    followUpQuestions.length > 0;

  // Next-step chips (next_step_suggestions D3): latest settled answer only —
  // never mid-stream, never on an optimistic/failed row, never on the
  // agent_question callout (its own read-only ``suggestions`` render below).
  const hasNextSteps =
    !isUser &&
    !isAgentQuestion &&
    isLatestAssistant === true &&
    isCompleted &&
    !message.isFailed &&
    Array.isArray(nextSteps) &&
    nextSteps.length > 0;

  // `answer_seen` (product_analytics §3b / T15) — "rendered" is not "seen",
  // and here that distinction IS the metric: the honest denominator for
  // "answers generated but never read". Armed only for a settled assistant
  // answer whose run completed in THIS tab; `getDoneAt` is a plain read
  // re-evaluated each render, and the render that fills this bubble with the
  // finished answer is exactly the one that flips it non-null and starts the
  // observer. Declared before the `isUser` early return so hook order is
  // identical on both branches.
  const isAnswerBubble =
    !isUser && !isAgentQuestion && isCompleted && !message.isFailed;
  const answerDoneAt = isAnswerBubble ? getDoneAt(message.message_id) : null;
  const answerSeenRef = useAnswerSeen({
    messageId: message.message_id,
    conversationId: message.conversation_id,
    doneAt: answerDoneAt,
  });

  // Focus the textarea when entering edit mode
  useEffect(() => {
    if (isEditing && editTextareaRef.current) {
      editTextareaRef.current.focus();
      const len = editTextareaRef.current.value.length;
      editTextareaRef.current.setSelectionRange(len, len);
    }
  }, [isEditing]);

  const handleRegenerate = useCallback(() => {
    onRegenerate?.(message.message_id);
  }, [onRegenerate, message.message_id]);

  const handleRetry = useCallback(() => {
    onRetry?.(message.message_id);
  }, [onRetry, message.message_id]);

  const handleFeedback = useCallback((type: "up" | "down") => {
    setFeedback((prev) => (prev === type ? "none" : type));
  }, []);

  const handleStartEdit = useCallback(() => {
    setEditContent(message.content);
    setIsEditing(true);
  }, [message.content]);

  const handleCancelEdit = useCallback(() => {
    setIsEditing(false);
    setEditContent("");
  }, []);

  const handleSaveEdit = useCallback(() => {
    const trimmed = editContent.trim();
    if (!trimmed || trimmed === message.content) {
      handleCancelEdit();
      return;
    }
    onEditResend?.(message.message_id, trimmed);
    setIsEditing(false);
    setEditContent("");
  }, [editContent, message.content, message.message_id, onEditResend, handleCancelEdit]);

  const handleEditKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handleSaveEdit();
      }
      if (e.key === "Escape") {
        handleCancelEdit();
      }
    },
    [handleSaveEdit, handleCancelEdit]
  );

  // Rebuilt only when the target artifact changes; the stable identity keeps
  // the memoized MarkdownRenderer from re-parsing on unrelated re-renders.
  const handleCitationClick = useCallback(
    (n: number) => {
      if (citationArtifactId) onCitationNavigate?.(citationArtifactId, n);
    },
    [citationArtifactId, onCitationNavigate]
  );

  const displayContent = isCurrentlyStreaming ? streamingContent : message.content;
  // What both «نسخ» menus copy: the live stream while it is still arriving,
  // the settled content after — with the quotes its [n] open, so a pasted
  // number still points at something. CopyMenu derives the «النسخ لناجز» text.
  const copyText = isCurrentlyStreaming
    ? (streamingContent ?? "")
    : withQuoteRefs(message.content, quoteRefs);

  // ==========================================================================
  // USER MESSAGE — compact tinted bubble at the inline-end. The shrink-wrapped
  // shape (vs the assistant's full-column prose) is what marks it as the
  // question; no visible sender chrome — the label is screen-reader-only.
  // ==========================================================================
  if (isUser) {
    return (
      <TooltipProvider delayDuration={300}>
        <div
          dir="rtl"
          lang="ar"
          className={cn(
            "flex flex-col items-start gap-1.5 mb-3 group/bubble",
            message.isOptimistic && !message.isFailed && "opacity-70"
          )}
        >
          {/* Sender name — small caption on the same right rail the bubble
              starts from */}
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-muted-foreground select-none">
              {userName}
            </span>
            {isAgentAnswer && (
              <span className="text-xs font-medium text-muted-foreground bg-muted/60 rounded px-1.5 py-0.5 select-none">
                (جواب)
              </span>
            )}
          </div>

          {/* Body / edit mode */}
          {isEditing ? (
            <div className="w-full space-y-2">
              <TextareaAutosize
                ref={editTextareaRef}
                dir="rtl"
                lang="ar"
                value={editContent}
                onChange={(e) => setEditContent(e.target.value)}
                onKeyDown={handleEditKeyDown}
                minRows={1}
                maxRows={6}
                className={cn(
                  "w-full resize-none bg-background rounded-lg border px-3 py-2 text-sm",
                  "placeholder:text-muted-foreground",
                  "focus:outline-none focus:ring-2 focus:ring-primary/40"
                )}
              />
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  className="h-7 text-xs px-3"
                  onClick={handleSaveEdit}
                  disabled={!editContent.trim()}
                >
                  حفظ وإرسال
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 text-xs px-3"
                  onClick={handleCancelEdit}
                >
                  إلغاء
                </Button>
              </div>
            </div>
          ) : (
            <div className="flex w-full items-center justify-start gap-1">
              {isCurrentlyStreaming ? (
                <div
                  dir="auto"
                  className="w-fit max-w-[85%] sm:max-w-[80%] rounded-2xl bg-muted px-4 py-2.5 text-start text-sm leading-[1.75] text-foreground"
                >
                  <StreamingText content={streamingContent ?? ""} />
                </div>
              ) : (
                <div
                  dir="auto"
                  className="w-fit max-w-[85%] sm:max-w-[80%] rounded-2xl bg-muted px-4 py-2.5 text-start text-sm leading-[1.75] text-foreground whitespace-pre-wrap"
                >
                  {displayContent}
                </div>
              )}

              {/* Gutter actions — beside the bubble on its outer (inline-end)
                  side so they consume no vertical space; the question→answer
                  gap must stay tighter than the between-turns gap */}
              {isCompleted && !message.isFailed && (
                <div
                  className={cn(
                    "flex items-center gap-0.5",
                    "opacity-0 group-hover/bubble:opacity-100 group-focus-within/bubble:opacity-100 transition-opacity duration-200",
                    // The «نسخ» menu portals out of the bubble, taking hover
                    // and focus with it — hold the row visible while it is
                    // open. `aria-expanded`, not `data-state`: the tooltip's
                    // data-state overwrites the menu's on the shared trigger.
                    "has-[[aria-expanded=true]]:opacity-100",
                    "max-sm:opacity-100"
                  )}
                >
                  <CopyMenu variant="icon" text={copyText} />

                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-7 w-7 max-md:h-9 max-md:w-9 text-muted-foreground hover:text-foreground"
                        onClick={handleStartEdit}
                        aria-label="تعديل"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">
                      <p className="text-xs">تعديل</p>
                    </TooltipContent>
                  </Tooltip>

                  <span className="ps-1 text-xs text-muted-foreground select-none max-sm:hidden">
                    {getRelativeTimeAr(message.created_at)}
                  </span>
                </div>
              )}
            </div>
          )}

          {/* Failed indicator + retry */}
          {message.isFailed && (
            <div className="flex items-center gap-2">
              <AlertCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
              <span className="text-xs text-destructive">فشل إرسال الرسالة</span>
              <Button
                variant="outline"
                size="sm"
                className="h-6 text-xs px-2 gap-1 border-destructive/50 text-destructive hover:text-destructive hover:bg-destructive/10"
                onClick={handleRetry}
              >
                <RefreshCw className="h-3 w-3" />
                إعادة المحاولة
              </Button>
            </div>
          )}

          {/* Attachments */}
          <AttachmentList
            attachments={message.attachments}
            artifactLookup={artifactLookup}
            onOpenArtifact={onOpenArtifact}
            className="justify-end"
          />

        </div>
      </TooltipProvider>
    );
  }

  // ==========================================================================
  // ASSISTANT MESSAGE — unframed full-column prose on the page background;
  // the shape asymmetry against the user's compact bubble is what pairs a
  // question with its answer. Only the agent-question callout and the failed
  // state keep a card frame.
  // ==========================================================================
  const isFramed = isAgentQuestion || message.isFailed;

  return (
    <TooltipProvider delayDuration={300}>
      <div
        dir="rtl"
        lang="ar"
        // `answer_seen` observes THIS element (assistant bubbles only; the ref
        // is inert on every other branch). See useAnswerSeen — T15.
        ref={answerSeenRef}
        // Tour anchor `chat-thread` — RETIRED from the script when the tour was
        // cut to five steps (a whole step spent saying the thread is a thread).
        // Kept: still declared in TOUR_ANCHOR_IDS, so restoring that step is a
        // copy-only change. Inert either way — an attribute the tour engine
        // resolves with `[data-tour="chat-thread"]`, no behaviour, no layout.
        data-tour="chat-thread"
        className={cn(
          "w-full group/bubble",
          // An agent question binds tightly to the user's upcoming reply;
          // a settled answer closes the turn with a wide gap before the next.
          isAgentQuestion ? "mb-3" : "mb-10",
          message.isOptimistic && !message.isFailed && "opacity-70"
        )}
      >
        {/* Sender name — mirrors the user caption, same rail */}
        <div className="mb-1.5 flex items-center">
          <span className="text-xs font-medium text-muted-foreground select-none">
            ريحان
          </span>
        </div>
        <div
          // Tour anchor `shamil-plan-card` — the «بحث شامل — الخطة المقترحة»
          // card's frame («البحث الشامل» step 3, and that tour's "the chat has
          // painted" probe). Inert attribute; absent on every other row.
          data-tour={planCard ? "shamil-plan-card" : undefined}
          className={cn(
            "text-foreground text-sm leading-[1.75]",
            // Justified paragraphs (flush at both edges, like a legal document)
            // + Arabic-comfortable line-height. On the container rather than
            // MarkdownRenderer so the streaming path gets the same treatment.
            //
            // The justification itself starts at `sm` (640px): at ~340px of
            // usable width Arabic justify stretches inter-word space into
            // visible rivers down the column, so a phone gets ragged-right.
            // The line-height is unconditional — it is comfort, not alignment.
            !isAgentQuestion &&
              "sm:[text-justify:inter-word] sm:[&_li]:text-justify [&_li]:leading-[1.85] sm:[&_p]:text-justify [&_p]:leading-[1.85]",
            isFramed &&
              "relative w-fit max-w-full rounded-2xl border bg-card px-4 py-3 shadow-sm",
            message.isFailed && "border-destructive border-2",
            isAgentQuestion &&
              "border-primary/40 bg-primary/[0.04] border-s-4 border-s-primary/70"
          )}
        >
          {/* Agent question header (the plan card carries its own title) */}
          {isAgentQuestion && !planCard && (
            <div className="flex items-center gap-1.5 mb-1.5">
              <HelpCircle className="h-3.5 w-3.5 text-primary" />
              <span className="text-xs font-semibold text-primary">
                السؤال
              </span>
            </div>
          )}

          {/* OCR page-budget notices (ocr_page_budget.md): which pages of the
              turn's files were extracted — above the answer that rests on them. */}
          {ocrNotices.length > 0 && (
            <div
              role="note"
              className="mb-2.5 rounded-md border border-warning-fg/25 bg-warning px-3 py-2 text-xs leading-relaxed text-warning-fg tabular-nums [text-justify:auto] text-start"
            >
              {ocrNotices.map((line, i) => (
                <p key={i}>{line}</p>
              ))}
            </div>
          )}

          {/* Content — a plan card replaces the row's text */}
          {planCard ? (
            <PlanCard
              card={planCard}
              conversationId={message.conversation_id}
              isLatest={isLatestAssistant === true}
              onChoose={onPlanChoice}
            />
          ) : isCurrentlyStreaming ? (
            <StreamingText content={streamingContent ?? ""} />
          ) : (
            <MarkdownRenderer
              content={displayContent ?? ""}
              onCitationClick={
                hasArtifacts && citationArtifactId
                  ? handleCitationClick
                  : undefined
              }
              renderCitation={renderQuoteCitation}
            />
          )}

          {/* Sources — one always-visible row: for a legal answer, source
              presence is content, not chrome, so it never hides behind
              hover. Hidden during streaming — the SSE events attach to the
              assistant message_id and the bubble re-renders with them once
              settled. */}
          {!isCurrentlyStreaming && (openIds.length > 0 || libraryLinks.length > 0) && (
            <div className="flex flex-wrap items-center gap-1.5 mt-3">
              <ArtifactChip
                artifactIds={openIds}
                artifactLookup={artifactLookup}
                onOpenArtifact={onOpenArtifact}
              />
              <LibraryLinkButtons links={libraryLinks} />
            </div>
          )}

          {/* Templates the draft was built on — every settled writing turn. */}
          {hasTemplatesUsed && (
            <TemplatesUsedLine
              templates={templatesUsed!}
              messageId={message.message_id}
              className="mt-2.5"
            />
          )}

          {/* Agent question suggestions (read-only chips — the user types their reply
              into the normal chat input; clicking a chip is a future enhancement) */}
          {isAgentQuestion && !planCard && agentSuggestions && agentSuggestions.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mt-2.5">
              {agentSuggestions.map((s, i) => (
                <span
                  key={i}
                  className="text-xs text-muted-foreground bg-muted/60 rounded-full px-2.5 py-1"
                >
                  {s}
                </span>
              ))}
            </div>
          )}

          {/* «أسئلة المتابعة» — the line that reopens this reply's sheet. */}
          {hasFollowUpQuestions && (
            <FollowUpQuestionsLine
              conversationId={message.conversation_id}
              questions={followUpQuestions!}
              className="mt-3"
            />
          )}

          {/* Next-step chips — click pastes the prompt into the composer
              (never sends). Latest settled answer only; see hasNextSteps. */}
          {hasNextSteps && (
            <NextStepChips
              steps={nextSteps!}
              conversationId={message.conversation_id}
              messageId={message.message_id}
              family={
                typeof message.metadata?.agent_family === "string"
                  ? message.metadata.agent_family
                  : null
              }
              className="mt-3"
            />
          )}

          {/* Failed indicator + retry */}
          {message.isFailed && (
            <div className="flex items-center gap-2 mt-2">
              <AlertCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
              <span className="text-xs text-destructive">فشل إرسال الرسالة</span>
              <Button
                variant="outline"
                size="sm"
                className="h-6 text-xs px-2 gap-1 border-destructive/50 text-destructive hover:text-destructive hover:bg-destructive/10 ms-auto"
                onClick={handleRetry}
              >
                <RefreshCw className="h-3 w-3" />
                إعادة المحاولة
              </Button>
            </div>
          )}

          {/* Attachments */}
          <AttachmentList
            attachments={message.attachments}
            artifactLookup={artifactLookup}
            onOpenArtifact={onOpenArtifact}
            className="mt-2"
          />

          {/* Action bar — actions at the start, model + timestamp meta at the
              end; height reserved so the hover reveal never shifts layout */}
          {isCompleted && !message.isFailed && (
            <div
              className={cn(
                // `max-md:h-11` — the reserved row has to clear the 36px
                // touch-target buttons below `md` (3.4), or the taller icons
                // spill out of the 32px slot the desktop bar reserves.
                "flex h-8 max-md:h-11 items-center gap-0.5 mt-1.5",
                "opacity-0 group-hover/bubble:opacity-100 group-focus-within/bubble:opacity-100 transition-opacity duration-200",
                // The «نسخ» menu portals out of the bubble, taking hover
                // and focus with it — hold the row visible while it is
                // open. `aria-expanded`, not `data-state`: the tooltip's
                // data-state overwrites the menu's on the shared trigger.
                "has-[[aria-expanded=true]]:opacity-100",
                "max-sm:opacity-100"
              )}
            >
              <CopyMenu variant="icon" text={copyText} />

              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-7 w-7 max-md:h-9 max-md:w-9 text-muted-foreground hover:text-foreground"
                    onClick={handleRegenerate}
                    aria-label="إعادة التوليد"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  <p className="text-xs">إعادة التوليد</p>
                </TooltipContent>
              </Tooltip>

              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className={cn(
                      "h-7 w-7 max-md:h-9 max-md:w-9",
                      feedback ==="up"
                        ? "text-primary"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                    onClick={() => handleFeedback("up")}
                    aria-label="إعجاب"
                  >
                    <ThumbsUp
                      className={cn(
                        "h-3.5 w-3.5",
                        feedback === "up" && "fill-primary"
                      )}
                    />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  <p className="text-xs">إعجاب</p>
                </TooltipContent>
              </Tooltip>

              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon"
                    className={cn(
                      "h-7 w-7 max-md:h-9 max-md:w-9",
                      feedback ==="down"
                        ? "text-destructive"
                        : "text-muted-foreground hover:text-foreground"
                    )}
                    onClick={() => handleFeedback("down")}
                    aria-label="عدم إعجاب"
                  >
                    <ThumbsDown
                      className={cn(
                        "h-3.5 w-3.5",
                        feedback === "down" && "fill-destructive"
                      )}
                    />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  <p className="text-xs">عدم إعجاب</p>
                </TooltipContent>
              </Tooltip>

              <span className="ms-auto flex items-center gap-1.5 text-xs text-muted-foreground select-none">
                {message.model && (
                  <>
                    <span dir="ltr" className="[unicode-bidi:isolate]">
                      {message.model}
                    </span>
                    <span aria-hidden="true">·</span>
                  </>
                )}
                <span>{getRelativeTimeAr(message.created_at)}</span>
              </span>
            </div>
          )}

          {/* Failed state keeps its timestamp inside the card */}
          {message.isFailed && (
            <div className="flex items-center mt-2">
              <span className="text-xs text-muted-foreground select-none">
                {getRelativeTimeAr(message.created_at)}
              </span>
            </div>
          )}
        </div>
      </div>
    </TooltipProvider>
  );
});

// ============================================================================
// Artifact chip (Window C)
// ============================================================================

interface ArtifactChipProps {
  artifactIds: string[];
  artifactLookup?: ArtifactLookup;
  onOpenArtifact?: (itemId: string) => void;
}

/**
 * Arabic name of the artifact WITH the definite article, for «افتح ال…».
 *
 * A lookup, not morphology — same reasoning as ReferencePanel's
 * DEFINITE_DOC_TYPE: «ملخص المحادثة» and «نتيجة البحث» are already definite by
 * إضافة and take no «ال» at all, so prefixing programmatically would mangle
 * them. Subtype wins over kind because it is what the reader recognises: the
 * card they are about to open says «تحليل قانوني», not «مسودة».
 */
const DEFINITE_SUBTYPE: Record<string, string> = {
  report: "التقرير",
  contract: "العقد",
  memo: "المذكرة",
  summary: "الملخص",
  memory_file: "الذاكرة",
  legal_opinion: "الرأي القانوني",
  legal_synthesis: "التحليل القانوني",
  extended_synthesis: "البحث الشامل",
};

const DEFINITE_KIND: Record<WorkspaceItemKind, string> = {
  attachment: "المرفق",
  note: "الملاحظة",
  agent_search: "نتيجة البحث",
  agent_writing: "المسودة",
  convo_context: "ملخص المحادثة",
  references: "المراجع",
  pinned_texts: "النصوص المثبّتة",
};

/** «المصدر» is the honest fallback while the workspace list is still loading. */
function definiteArtifactName(entry: ArtifactLookupEntry | undefined): string {
  if (!entry) return "المصدر";
  const bySubtype = entry.subtype ? DEFINITE_SUBTYPE[entry.subtype] : undefined;
  return bySubtype ?? DEFINITE_KIND[entry.kind] ?? "المصدر";
}

/**
 * «افتح التحليل القانوني» — the link to this turn's workspace_item(s),
 * rendered in the chips row under an assistant message.
 *
 * - One artifact → a solid primary button naming what it opens. Deliberately
 *   the loudest thing in the row and styled like the library's «فتح النظام في
 *   ريحان» CTA: for a legal answer the source IS the answer's backing, and the
 *   old 10px grey «المصدر» pill read as chrome people scrolled past.
 * - Multiple artifacts → the same button as a DropdownMenu trigger; clicking a
 *   row opens that id.
 */
function ArtifactChip({
  artifactIds,
  artifactLookup,
  onOpenArtifact,
}: ArtifactChipProps) {
  if (artifactIds.length === 0) return null;

  const baseButtonClass = "h-8 gap-1.5 px-3 text-xs";

  if (artifactIds.length === 1) {
    const id = artifactIds[0];
    const seq = artifactLookup?.[id]?.wi_seq;
    return (
      <Button
        size="sm"
        // Tour anchor `artifact-chip` (step 1) — the «افتح التحليل القانوني
        // WI-1» CTA
        // the user is asked to click. Inert attribute; both branches of this
        // chip carry it, and only one ever renders per message.
        data-tour="artifact-chip"
        className={baseButtonClass}
        onClick={() => onOpenArtifact?.(id)}
      >
        <BookOpen className="h-3.5 w-3.5" />
        افتح {definiteArtifactName(artifactLookup?.[id])}
        {/* The alias the reply body may have named («… (WI-1)»). Rendered as
            plain dimmed text rather than a WiBadge — inside a solid primary
            CTA a bordered grey pill reads as a second button. */}
        {seq !== null && seq !== undefined && (
          <span dir="ltr" className="font-mono text-xs opacity-70">
            WI-{seq}
          </span>
        )}
      </Button>
    );
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          size="sm"
          data-tour="artifact-chip"
          className={baseButtonClass}
          aria-label="فتح المصادر"
        >
          <BookOpen className="h-3.5 w-3.5" />
          افتح المصادر ({artifactIds.length})
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-[220px]">
        {artifactIds.map((id) => {
          const entry = artifactLookup?.[id];
          const label = entry?.title || definiteArtifactName(entry);
          return (
            <DropdownMenuItem
              key={id}
              onClick={() => onOpenArtifact?.(id)}
              className="text-xs"
            >
              <FileSearch className="h-3 w-3 me-1.5 shrink-0 text-muted-foreground" />
              <span className="truncate">{label}</span>
              {/* Alias at the row's end: with several cards on one turn this is
                  what tells «WI-2» from «WI-3» before opening either. */}
              <WiBadge seq={entry?.wi_seq} className="ms-auto" />
            </DropdownMenuItem>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * «اقرأ الحكم كاملًا» — one outline button per ruling the reply's text comes
 * from, beside the green «افتح …» CTA (which stays the loudest thing in the
 * row). Opens the ruling's library page in a new tab so the chat stays put.
 * With two or more, each names its ruling, or they would read as duplicates.
 */
function LibraryLinkButtons({ links }: { links: LibraryLink[] }) {
  if (links.length === 0) return null;
  const named = links.length > 1;
  return (
    <>
      {links.map((link) => (
        <a
          key={link.url}
          href={link.url}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(
            buttonVariants({ variant: "outline", size: "sm" }),
            "h-8 max-w-full gap-1.5 px-3 text-xs"
          )}
        >
          <Gavel className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">
            {named && link.title ? `${link.label}: ${link.title}` : link.label}
          </span>
        </a>
      ))}
    </>
  );
}

// ============================================================================
// Attachment chips
// ============================================================================

interface AttachmentListProps {
  attachments: Attachment[];
  /** Resolves ``attachment.document_id`` → workspace_item {kind, title}. */
  artifactLookup?: ArtifactLookup;
  /** Open the attachment's workspace_item in the pane (chip click). */
  onOpenArtifact?: (itemId: string) => void;
  className?: string;
}

/**
 * Renders a message's attachments as chips.
 *
 * A chat attachment is a ``workspace_items`` row (``kind='attachment'``); the
 * message's ``attachment.document_id`` is that item's ``item_id``. When the
 * id resolves in ``artifactLookup`` (i.e. it's a live workspace item) the chip
 * becomes a button that opens it in the pane via ``onOpenArtifact`` — the same
 * AttachmentRenderer the workspace list uses. The lookup also supplies the
 * title, which fixes the empty filename the messages API returns for
 * workspace-item attachments (its join targets ``case_documents``, which a
 * chat attachment has no row in).
 */
function AttachmentList({
  attachments,
  artifactLookup,
  onOpenArtifact,
  className,
}: AttachmentListProps) {
  if (attachments.length === 0) return null;
  return (
    <div className={cn("flex flex-wrap gap-2", className)}>
      {attachments.map((att) => (
        <AttachmentChip
          key={att.id}
          attachment={att}
          // Title from the workspace-list cache when present (fixes the empty
          // filename the messages API returns for workspace-item attachments);
          // a fresh same-session attachment falls back to its own filename.
          resolvedTitle={artifactLookup?.[att.document_id]?.title}
          // Kind from the API row (migration 088 embeds it) with the
          // workspace-list cache as fallback for legacy cached rows.
          resolvedKind={att.kind ?? artifactLookup?.[att.document_id]?.kind}
          // NOT gated on artifactLookup: opening fetches the item by id, so a
          // just-uploaded attachment is clickable immediately — not only after
          // the list cache refreshes on a full reload (the "per new sign-in"
          // bug). Every message attachment is a workspace item.
          onOpen={onOpenArtifact}
        />
      ))}
    </div>
  );
}

interface AttachmentChipProps {
  attachment: Attachment;
  resolvedTitle?: string;
  resolvedKind?: WorkspaceItemKind;
  onOpen?: (itemId: string) => void;
}

/**
 * Per-kind chip presentation so the user can tell an *uploaded file* apart
 * from an item *attached from within the conversation* (blog import, note,
 * draft). Mirrors the composer chips: blogs keep the BookText/text-primary
 * look of ``BlogChip``. ``hint`` doubles as the hover tooltip (native title).
 */
const CHIP_STYLE_BY_KIND: Partial<
  Record<WorkspaceItemKind, { icon: typeof FileText; iconClass: string; hint: string }>
> = {
  agent_search: {
    icon: BookText,
    iconClass: "text-primary",
    hint: "مدونة/تحليل مرفق من المحادثة",
  },
  note: {
    icon: StickyNote,
    iconClass: "text-primary",
    hint: "ملاحظة مرفقة من المحادثة",
  },
  agent_writing: {
    icon: PenLine,
    iconClass: "text-primary",
    hint: "مسودة مرفقة من المحادثة",
  },
};

function AttachmentChip({
  attachment,
  resolvedTitle,
  resolvedKind,
  onOpen,
}: AttachmentChipProps) {
  const kindStyle = resolvedKind ? CHIP_STYLE_BY_KIND[resolvedKind] : undefined;
  const Icon =
    kindStyle?.icon ??
    (attachment.attachment_type === "image" ? ImageIcon : FileText);
  const hint = kindStyle?.hint ?? "ملف مرفوع";
  const name = resolvedTitle || attachment.filename || "مرفق";
  const inner = (
    <>
      <Icon
        className={cn(
          "h-3.5 w-3.5 shrink-0",
          kindStyle?.iconClass ?? "text-muted-foreground",
        )}
      />
      <span className="text-xs text-muted-foreground truncate max-w-[160px]">
        {name}
      </span>
    </>
  );

  if (!onOpen || !attachment.document_id) {
    return (
      <div
        title={hint}
        className="flex items-center gap-1.5 rounded-md bg-muted/50 px-2 py-1"
      >
        {inner}
      </div>
    );
  }

  return (
    <button
      type="button"
      onClick={() => onOpen(attachment.document_id)}
      title={hint}
      className={cn(
        "flex items-center gap-1.5 rounded-md bg-muted/50 px-2 py-1",
        "hover:bg-muted transition-colors cursor-pointer",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
      aria-label={`فتح المرفق ${name}`}
    >
      {inner}
    </button>
  );
}
