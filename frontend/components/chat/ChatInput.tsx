"use client";

import {
  useState,
  useCallback,
  useRef,
  useEffect,
  type ClipboardEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import TextareaAutosize from "react-textarea-autosize";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Send, Sparkles, Plus } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { AR_NUM_LOCALE } from "@/lib/format/numerals";
import {
  useChatStore,
  useIsConversationRunning,
  useRunningCount,
} from "@/stores/chat-store";
import { useMaxParallelRuns } from "@/hooks/use-usage";
import { ExtraUsageNotice } from "@/components/chat/ExtraUsageNotice";
import { useSidebarStore } from "@/stores/sidebar-store";
import {
  DEMO_COMPOSER_CTA,
  DEMO_COMPOSER_HINT,
  DEMO_DISABLED_HINT,
  useIsDemoConversation,
} from "@/hooks/use-demo-conversation";
import { FilePreview } from "@/components/chat/FilePreview";
import { BlogChips } from "@/components/chat/BlogChip";
import { LibraryItemChips } from "@/components/chat/LibraryItemChip";
import { TemplateChip } from "@/components/chat/TemplateChip";
import { ComposerPlusMenu } from "@/components/chat/ComposerPlusMenu";
import { QuotaUpgradeDialog } from "@/components/chat/QuotaUpgradeDialog";
import {
  FREE_OCR_PAGES,
  freeTrialOcrPages,
} from "@/components/promo/free-trial-content";
import { useFreeTrialStore } from "@/stores/free-trial-store";
// Chat-depth analytics (product_analytics §3b). Fire-and-forget, individually
// guarded inside the tracker — a tracking failure must never block a send (T9).
import {
  trackChatSend,
  trackConversationOpened,
  trackNextStepSent,
} from "@/components/analytics/run-tracker";
import { api, workspaceApi, ApiClientError } from "@/lib/api";
import { workspaceKeys } from "@/hooks/use-workspace";
import { conversationKeys } from "@/hooks/use-conversations";
import {
  runResumableUpload,
  type ImperativeUploadHandle,
} from "@/hooks/use-resumable-upload";
import { fileKeys, useFilesEnabled } from "@/hooks/use-files";
import { useFileMatchQueue } from "@/hooks/use-file-match-queue";
import {
  ATTACHMENT_INPUT_ACCEPT,
  MAX_ATTACHMENT_FILES,
  attachmentBatchError,
} from "@/lib/attachment-limits";
import { FileMatchDialog } from "@/components/files/FileMatchDialog";
import {
  fileMatchRequestFor,
  planMatchedUpload,
  replacedUploadCleanup,
  type FileMatch,
  type FileMatchDecision,
} from "@/lib/contracts";
import type {
  LibraryFilePick,
  LibraryItemRef,
  PendingBlog,
  PendingFile,
  PendingLibraryItem,
  PendingTemplate,
} from "@/types";

interface ChatInputProps {
  onSend: (content: string) => void;
  onStop?: () => void;
  disabled?: boolean;
  className?: string;
  /** When set, file uploads are enabled. */
  caseId?: string | null;
  /** Conversation the chat input belongs to; needed for attachment uploads. */
  conversationId?: string | null;
  /**
   * New-chat mode: called when files are picked but no conversation exists yet.
   * The handler creates + stores the conversation, then navigates to it; the
   * picked files are stashed in the chat-store and the destination ChatInput
   * resumes their uploads. When provided, the attach button is enabled even
   * without a ``conversationId``.
   */
  onRequireConversation?: (files: File[]) => void;
  /**
   * Rendered at the top of the composer's rail, above the chips and the text
   * box — «الأسئلة المعلقة (n)» (`PendingQuestionsPill`). Not shown on the
   * read-only demo conversation.
   */
  topSlot?: ReactNode;
  /** The hint in the empty box, when a draft is open. */
  placeholder?: string;
}

/**
 * `viewportFit: "cover"` (app/layout.tsx) lets the page paint under the home
 * indicator, so the composer's bottom padding has to carry the inset itself or
 * the send button sits under the system bar. `env()` is 0 everywhere else, so
 * this is a no-op on desktop rather than a `max-md:` special case. The 0.75rem
 * is the wrapper's own `py-3`, written as a literal rem to match the
 * arbitrary-value convention the FAB and the anon CTA sheet already use.
 */
const COMPOSER_SAFE_AREA = "pb-[calc(0.75rem+env(safe-area-inset-bottom))]";

const MAX_CHARS = 10_000;
// File count, size and type limits live in lib/attachment-limits (shared with
// the «أسئلة المتابعة» sheet, which uploads through the same path).
const MAX_FILES = MAX_ATTACHMENT_FILES;
// Blog paste-chips (blog_import plan §D4): max pasted blogs held in the
// composer at once. A blog token is 32 lowercase hex chars.
const MAX_BLOG_CHIPS = 3;
// Library carry-chips (simple_search_family §8): max library pages held in the
// composer at once. Same budget as blogs — each one costs a `references`
// workspace item and a slice of the turn's context, and a lookup question is
// about ONE object by definition (D5). Excess refs in the carry slot are
// dropped rather than queued.
const MAX_LIBRARY_CHIPS = 3;

export function ChatInput({
  onSend,
  onStop,
  disabled,
  className,
  conversationId,
  onRequireConversation,
  topSlot,
  placeholder = "اكتب رسالتك هنا...",
}: ChatInputProps) {
  const [content, setContent] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  // INPUT MODALITY, not viewport (mobile_compatibility §1.3): on a coarse
  // pointer Enter is the keyboard's newline key and there is no Shift to pair
  // with it, so send-on-Enter makes a multi-line legal question impossible to
  // type. Deliberately NOT `useIsMobile` — a 768px iPad with a hardware
  // keyboard should keep the desktop behaviour. Read once per mount: the
  // pointer type of a session does not change under us, and re-reading per
  // keystroke would cost a layout query on the hot path. `typeof window`
  // guards the SSR pass; nothing it feeds is rendered, so no hydration risk.
  const [isCoarsePointer] = useState(
    () =>
      typeof window !== "undefined" &&
      window.matchMedia("(pointer: coarse)").matches,
  );
  const fileInputRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  // Keep live cancel handles keyed by pendingFile.id so removePendingFile
  // can abort the matching tus upload. The handle is dropped once the
  // upload terminates (completed/failed/cancelled).
  const uploadHandlesRef = useRef<Map<string, ImperativeUploadHandle>>(new Map());
  // «الملفات» same-file approval (my_files.md §3.8, D12) — all of it inert
  // unless the feature is on for this user. `replacedRef`: chips the user
  // pointed at an EXISTING item («استخدام الموجود»), whose new upload must be
  // cleaned up whenever its next event lands. `closedKeysRef`: chips already
  // sent — a match answer landing after the send never opens the popup.
  const filesEnabled = useFilesEnabled();
  const replacedRef = useRef<Set<string>>(new Set());
  const closedKeysRef = useRef<Set<string>>(new Set());
  const qc = useQueryClient();
  const router = useRouter();
  // The ONE shared demo conversation is read-only for everyone (D2). Every
  // send path is refused server-side anyway; this replaces the composer with
  // the conversion affordance instead of letting the user type into a wall.
  const isDemo = useIsDemoConversation(conversationId);

  // parallel_conversations plan §3: lock (and offer Stop) only while THIS
  // conversation has a send in flight — a stream in another conversation no
  // longer freezes every composer.
  const isStreaming = useIsConversationRunning(conversationId);
  // Pre-gate on the plan's parallel cap. The server stays authoritative (an
  // over-cap send is refused with `parallel_limit`); this only spares the user
  // a round-trip. `/usage` is fetched only once another conversation is
  // actually running, and an unknown cap (`null`) never gates.
  const runningCount = useRunningCount();
  const othersRunning = runningCount - (isStreaming ? 1 : 0);
  const parallelCap = useMaxParallelRuns(othersRunning > 0);
  const atParallelCap =
    !isStreaming && parallelCap !== null && othersRunning >= parallelCap;
  const pendingFiles = useChatStore((s) => s.pendingFiles);
  const addPendingFile = useChatStore((s) => s.addPendingFile);
  const removePendingFile = useChatStore((s) => s.removePendingFile);
  const updatePendingFile = useChatStore((s) => s.updatePendingFile);
  const clearPendingFiles = useChatStore((s) => s.clearPendingFiles);
  const pendingBlogs = useChatStore((s) => s.pendingBlogs);
  const addPendingBlog = useChatStore((s) => s.addPendingBlog);
  const removePendingBlog = useChatStore((s) => s.removePendingBlog);
  const updatePendingBlog = useChatStore((s) => s.updatePendingBlog);
  const clearPendingBlogs = useChatStore((s) => s.clearPendingBlogs);
  const pendingLibraryItems = useChatStore((s) => s.pendingLibraryItems);
  const addPendingLibraryItem = useChatStore((s) => s.addPendingLibraryItem);
  const removePendingLibraryItem = useChatStore(
    (s) => s.removePendingLibraryItem,
  );
  const updatePendingLibraryItem = useChatStore(
    (s) => s.updatePendingLibraryItem,
  );
  const clearPendingLibraryItems = useChatStore(
    (s) => s.clearPendingLibraryItems,
  );
  const pendingTemplate = useChatStore((s) => s.pendingTemplate);
  const setPendingTemplate = useChatStore((s) => s.setPendingTemplate);

  // The new upload of a replaced chip left something behind: cancel its
  // session, or delete its finished item. Then refresh the pane and «الملفات»
  // so no orphan shows. Best-effort — a failure leaves what is there today.
  const cleanUpReplacedUpload = useCallback(
    (
      pendingId: string,
      cleanup: "none" | "cancel_upload" | "delete_new_item",
      newItemId: string | null,
    ) => {
      const refresh = () => {
        if (conversationId) {
          void qc.invalidateQueries({
            queryKey: workspaceKeys.byConversation(conversationId),
          });
        }
        // The library list only — never the once-per-session status query.
        void qc.invalidateQueries({ queryKey: fileKeys.list() });
      };
      if (cleanup === "cancel_upload") {
        const handle = uploadHandlesRef.current.get(pendingId);
        uploadHandlesRef.current.delete(pendingId);
        if (handle) handle.cancel();
        else if (newItemId) {
          workspaceApi.cancelAttachment(newItemId).catch(() => undefined);
        }
        // The cancel call itself runs inside the handle; refresh once it has
        // had time to land as well as now.
        refresh();
        window.setTimeout(refresh, 1500);
      } else if (cleanup === "delete_new_item" && newItemId) {
        workspaceApi.delete(newItemId).catch(() => undefined).finally(refresh);
      }
    },
    [conversationId, qc],
  );

  // One answer from the approval popup, applied to one chip. The decision is
  // `planMatchedUpload` (lib/contracts/files.ts, unit-tested); this only
  // carries it out. «استخدام الموجود» re-points the chip at the existing item
  // through the same field every ready attachment uses (`itemId` with
  // `uploadStatus: "completed"` → `attachment_ids` in use-chat.ts).
  const applyMatchDecision = useCallback(
    (pendingId: string, match: FileMatch, decision: FileMatchDecision) => {
      const pf = useChatStore.getState().pendingFiles.find((f) => f.id === pendingId);
      if (!pf || closedKeysRef.current.has(pendingId)) return;
      const plan = planMatchedUpload({
        match,
        answer: decision,
        upload: { status: pf.uploadStatus, itemId: pf.itemId },
      });
      if (!plan.useExisting) return;

      replacedRef.current.add(pendingId);
      updatePendingFile(pendingId, {
        itemId: match.item_id,
        uploadStatus: "completed",
        uploadProgress: 1,
        errorMessage: null,
        displayName: match.title,
        // A reused file is not read again: no pages to count against OCR.
        pageCount: undefined,
      });
      // `cancel_upload_once_started` waits for /init (see onInitialized).
      if (plan.cleanup === "cancel_upload" || plan.cleanup === "delete_new_item") {
        cleanUpReplacedUpload(pendingId, plan.cleanup, pf.itemId);
      }
    },
    [updatePendingFile, cleanUpReplacedUpload],
  );

  const matchQueue = useFileMatchQueue({
    enabled: filesEnabled,
    isStillPending: (key) =>
      !closedKeysRef.current.has(key) &&
      useChatStore.getState().pendingFiles.some((f) => f.id === key),
    onDecision: applyMatchDecision,
  });
  const checkForMatch = matchQueue.check;
  const dismissMatchPopup = matchQueue.dismissAll;
  const dropMatchQuestion = matchQueue.drop;

  // Block send while any attachment is still uploading (or a pasted blog is
  // still importing). Failed / cancelled entries don't block — the user can
  // either remove them or send anyway (only `completed`/`ready` entries
  // contribute attachment_ids in use-chat.ts).
  const hasInFlightUpload =
    pendingFiles.some(
      (f) => f.uploadStatus === "queued" || f.uploadStatus === "uploading",
    ) ||
    pendingBlogs.some((b) => b.status === "loading") ||
    pendingLibraryItems.some((i) => i.status === "loading");

  // Only count files the user can actually send. Failed/cancelled files in
  // the queue would otherwise let the send button activate with an empty
  // textarea, then fire a send with zero attachment_ids and no text — which
  // either no-ops or sends a blank message. Match the user's expectation:
  // the queue counts only if at least one file is `completed`.
  const sendableFileCount = pendingFiles.filter(
    (f) => f.uploadStatus === "completed",
  ).length;

  // Ready blog chips count like completed files for send purposes.
  const sendableBlogCount = pendingBlogs.filter(
    (b) => b.status === "ready" && b.itemId,
  ).length;

  // Ready library chips likewise — «تحدّث مع ريحان عن هذه الصفحة» has to be able
  // to send with the page alone and no typed text.
  const sendableLibraryCount = pendingLibraryItems.filter(
    (i) => i.status === "ready" && i.itemId,
  ).length;

  const canSend =
    (content.trim().length > 0 ||
      sendableFileCount > 0 ||
      sendableBlogCount > 0 ||
      sendableLibraryCount > 0 ||
      pendingTemplate !== null) &&
    !isStreaming &&
    !atParallelCap &&
    !disabled &&
    !hasInFlightUpload;

  // When the user navigates from one conversation to another, the chat-store
  // is a global singleton so its `pendingFiles` array would otherwise carry
  // the previous conversation's attachments into the new one — visually
  // "pinned" and incorrectly attributed. Abort any in-flight uploads tied
  // to the prior conversation, drop the cancel handles, and clear the queue
  // (blog chips too — their notes belong to the prior conversation).
  // Keyed on `conversationId` so the effect re-runs only on navigation.
  useEffect(() => {
    const handles = uploadHandlesRef.current;
    handles.forEach((h) => h.cancel());
    handles.clear();
    clearPendingFiles();
    clearPendingBlogs();
    clearPendingLibraryItems();
    setPendingTemplate(null);
    // An open same-file popup belongs to the chips just cleared.
    dismissMatchPopup();
    // A next-step chip pasted in another conversation must not attribute
    // this conversation's next send to it.
    useChatStore.getState().clearPastedNextStep();
  }, [
    conversationId,
    clearPendingFiles,
    clearPendingBlogs,
    clearPendingLibraryItems,
    setPendingTemplate,
    dismissMatchPopup,
  ]);

  // Analytics `conversation_opened` (product_analytics §3b). The composer is
  // the one component mounted for exactly one conversation at a time, which
  // makes it the cheapest honest hook for "this conversation was loaded".
  // It is the event that reframes abandonment: a user who closed the tab
  // during a five-minute deep_search and read the answer the next morning has
  // not churned. Chat is authed, so that join works across sessions without
  // any persistent anonymous identifier. Deduped inside the tracker, so a
  // remount cannot inflate the count.
  useEffect(() => {
    if (!conversationId) return;
    trackConversationOpened(conversationId);
  }, [conversationId]);

  // Abort any live tus uploads on unmount (e.g. user navigates away
  // mid-upload). Cancel handles also call the backend cancel endpoint
  // best-effort.
  useEffect(() => {
    const handles = uploadHandlesRef.current;
    return () => {
      handles.forEach((h) => h.cancel());
      handles.clear();
    };
  }, []);

  // New-chat handoff: prefill the composer with any draft text carried from the
  // empty page when the user attached a file before sending. Runs once on mount;
  // a no-op on every normal mount (the slot is null).
  //
  // ⚠ DESTINATION ONLY. Every writer of these two slots stashes them from a
  // composer that has NO conversation and then navigates to one that does, so
  // draining them here without a `conversationId` can only mean this composer is
  // the SOURCE — or the transient /chat the AuthGuard intent bounces through on
  // its way to a brand-new conversation, which would eat the question an
  // anonymous reader typed into «اسأل ريحان» before signing up. The guard is
  // what makes that bounce invisible.
  useEffect(() => {
    if (!conversationId) return;
    const draft = useChatStore.getState().pendingComposerDraft;
    if (draft) {
      setContent(draft);
      useChatStore.getState().setPendingComposerDraft(null);
    }
    // Template chip carried across the create-on-attach navigation (the
    // conversationId clear-effect above already ran and wiped the live slot;
    // restore it from the carry slot the source ChatInput stashed).
    const carriedTemplate = useChatStore.getState().pendingTemplateCarry;
    if (carriedTemplate) {
      useChatStore.getState().setPendingTemplateCarry(null);
      useChatStore.getState().setPendingTemplate(carriedTemplate);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Live composer injection (onboarding starter questions, next-step chips):
  // fires while the composer is already mounted — the mount-time
  // pendingComposerDraft read above can't cover that. REPLACES the text,
  // focuses the box, clears the slot (the clear re-runs the effect with null;
  // the guard makes it a no-op). Never sends. TextareaAutosize re-measures on
  // the value change, so the box grows to fit the pasted prompt.
  const composerInjection = useChatStore((s) => s.composerInjection);
  useEffect(() => {
    if (!composerInjection) return;
    // Targeted at another conversation's composer (a refused send handing its
    // text back) — leave the slot for that composer to pick up.
    if (
      composerInjection.conversationId !== undefined &&
      composerInjection.conversationId !== conversationId
    ) {
      return;
    }
    const text = composerInjection.text;
    setContent(text);
    useChatStore.getState().clearComposerInjection();
    const el = textareaRef.current;
    if (!el) return;
    el.focus();
    // Caret at the end, after React has committed the new value — so the user
    // can keep typing straight onto the pasted prompt. No cleanup on purpose:
    // the clear above re-runs this effect (with null) before the frame fires,
    // and cancelling there would drop the caret move.
    requestAnimationFrame(() => {
      const box = textareaRef.current;
      if (!box) return;
      const end = box.value.length;
      box.setSelectionRange(end, end);
      box.scrollTop = box.scrollHeight;
    });
  }, [composerInjection, conversationId]);

  const handleChange = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      setContent(e.target.value);
    },
    [],
  );

  const handleSend = useCallback(() => {
    const trimmed = content.trim();
    const template = useChatStore.getState().pendingTemplate;
    if (
      !trimmed &&
      pendingFiles.length === 0 &&
      pendingBlogs.length === 0 &&
      pendingLibraryItems.length === 0 &&
      !template
    ) {
      return;
    }

    // Template chip → explicit directive line appended to the outgoing text.
    // The writer_planner picks قوالبي templates by matching the user's words
    // against its <my_templates> titles, so a verbatim «استخدم القالب: ...»
    // line is the strongest signal it can consume — no id travels over the
    // wire, and the directive stays visible in the message history.
    const outgoing = template
      ? [trimmed, `استخدم القالب: «${template.title.trim()}»`]
          .filter(Boolean)
          .join("\n\n")
      : trimmed;

    if (outgoing.length > MAX_CHARS) {
      setValidationError(
        `الحد الأقصى ${MAX_CHARS.toLocaleString(AR_NUM_LOCALE)} حرف`,
      );
      return;
    }

    setValidationError(null);

    // Sending never waits on the same-file popup: an open one counts as
    // «رفع نسخة جديدة», and a match answer that lands later is ignored for
    // every chip this send carries.
    for (const f of useChatStore.getState().pendingFiles) closedKeysRef.current.add(f.id);
    dismissMatchPopup();

    // `chat_send` — t₀ for the whole run, and USER SUBMIT ONLY (T14). Fired
    // here, BEFORE the POST, so a send the quota gate refuses is still
    // measured; and never from use-chat's SSE (re)connect path, or every
    // reconnect would look like a fresh question and wait tolerance would be
    // measured against the wrong clock. Read from the store rather than the
    // render-scope counts so this stays out of the callback's dependencies.
    const store = useChatStore.getState();
    trackChatSend({
      conversationId: conversationId ?? null,
      hasAttachment:
        store.pendingFiles.some((f) => f.uploadStatus === "completed") ||
        store.pendingBlogs.some((b) => b.status === "ready" && !!b.itemId) ||
        store.pendingLibraryItems.some(
          (i) => i.status === "ready" && !!i.itemId,
        ),
    });

    // `next_step_sent` (next_step_suggestions §3.8): the first send after a
    // chip paste reports whether the user edited the pasted prompt. Consumed
    // here so only that one send is attributed to the chip.
    const pastedStep = store.consumePastedNextStep();
    if (pastedStep) {
      trackNextStepSent({
        kind: pastedStep.kind,
        edited: trimmed !== pastedStep.text.trim(),
        conversationId: conversationId ?? null,
      });
    }

    onSend(outgoing);
    setContent("");
    if (template) setPendingTemplate(null);
  }, [
    content,
    conversationId,
    onSend,
    pendingFiles.length,
    pendingBlogs.length,
    pendingLibraryItems.length,
    setPendingTemplate,
    dismissMatchPopup,
  ]);

  // The free week was claimed from a refused send: finish that send through the
  // normal path, so its text, chips and analytics are exactly what Enter would
  // have sent. One-shot by design (see `composerSendRequest`).
  const composerSendRequest = useChatStore((s) => s.composerSendRequest);
  useEffect(() => {
    if (
      !composerSendRequest ||
      composerSendRequest.conversationId !== conversationId
    ) {
      return;
    }
    useChatStore.getState().clearComposerSendRequest();
    if (canSend) handleSend();
  }, [composerSendRequest, conversationId, canSend, handleSend]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      // Touch keyboards: Enter inserts a newline (default action, not
      // prevented) and the send button is the only way to send.
      if (isCoarsePointer) return;
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (canSend) handleSend();
      }
    },
    [canSend, handleSend, isCoarsePointer],
  );

  /**
   * iOS shrinks the VISUAL viewport when the keyboard opens but does not
   * reflow the layout viewport (`interactiveWidget: "resizes-content"` is not
   * honoured), so a focused composer can end up behind the keyboard. Scrolling
   * it into view after a frame — once the keyboard animation has told the
   * browser the new visual viewport — lifts it back above the keys.
   */
  const handleTextareaFocus = useCallback(() => {
    requestAnimationFrame(() => {
      textareaRef.current?.scrollIntoView({ block: "nearest" });
    });
  }, []);

  /**
   * Wraps `removePendingFile` so the matching tus upload (if any) is
   * aborted alongside the store removal. The backend cancel endpoint
   * runs best-effort inside `cancel`. A FINISHED upload has no handle left:
   * its item is deleted instead, so a file the user took back before sending
   * is never read, summarised or used by the next turn (convo 71f57f5c,
   * 2026-12-10).
   */
  const handleRemoveFile = useCallback(
    (id: string) => {
      // A chip pointed at an existing file: its own upload is already being
      // cleaned up (or will be, the moment /init returns) — removing the chip
      // just un-attaches the existing file and never touches that item.
      if (replacedRef.current.has(id)) {
        removePendingFile(id);
        return;
      }
      const handle = uploadHandlesRef.current.get(id);
      if (handle) {
        handle.cancel();
        uploadHandlesRef.current.delete(id);
      } else {
        const pf = useChatStore.getState().pendingFiles.find((f) => f.id === id);
        if (pf && !pf.fromLibrary && pf.uploadStatus === "completed" && pf.itemId) {
          // Same delete + pane/«الملفات» refresh as a replaced chip's copy.
          cleanUpReplacedUpload(id, "delete_new_item", pf.itemId);
        }
      }
      removePendingFile(id);
      dropMatchQuestion(id);
    },
    [removePendingFile, dropMatchQuestion, cleanUpReplacedUpload],
  );

  // The free week, offered the moment the attached PDFs run past the free plan
  // instead of after a refused send. Once per composer: dismissing it must not
  // bring it back on every file, and a send still reaches the limit dialog.
  // Skipped past what the week covers, so nobody spends it on a file that would
  // still be refused.
  const [pdfOfferPages, setPdfOfferPages] = useState<number | null>(null);
  const pdfOfferShownRef = useRef(false);
  const maybeOfferFreeWeek = useCallback(() => {
    if (pdfOfferShownRef.current) return;
    const trial = useFreeTrialStore.getState();
    if (!trial.eligible) return;
    const pages = useChatStore
      .getState()
      .pendingFiles.reduce((sum, f) => sum + (f.pageCount ?? 0), 0);
    if (pages <= FREE_OCR_PAGES || pages > freeTrialOcrPages(trial.days)) return;
    pdfOfferShownRef.current = true;
    setPdfOfferPages(pages);
  }, []);

  // Kick off resumable uploads for a list of already-validated files. Requires
  // an existing conversation. Shared by the file picker (when a conversation is
  // present) and the post-create consume effect (files carried over from a brand
  // new chat). Status flips through the chat-store via updatePendingFile so the
  // AttachmentUploadCard re-renders with live progress.
  const startUploads = useCallback(
    (files: File[], options: { matchExisting?: boolean } = {}) => {
      if (!conversationId || files.length === 0) return;

      for (const file of files) {
        const pendingId = `file-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const pendingFile: PendingFile = {
          id: pendingId,
          file,
          previewUrl: file.type.startsWith("image/")
            ? URL.createObjectURL(file)
            : "",
          name: file.name,
          size: file.size,
          mimeType: file.type,
          uploadStatus: "queued",
          uploadProgress: 0,
          itemId: null,
          errorMessage: null,
        };

        addPendingFile(pendingFile);

        // Every guard below is a no-op unless this chip was replaced by an
        // existing file — always the case with «الملفات» off.
        const replaced = () => replacedRef.current.has(pendingId);
        const handle = runResumableUpload(
          { kind: "attachment", conversationId },
          file,
          qc,
          {
            onInitialized: (itemId) => {
              if (replaced()) {
                cleanUpReplacedUpload(pendingId, replacedUploadCleanup("started"), itemId);
                return;
              }
              updatePendingFile(pendingId, { itemId, uploadStatus: "uploading" });
            },
            onPageCount: (pages) => {
              if (replaced()) return;
              updatePendingFile(pendingId, { pageCount: pages });
              maybeOfferFreeWeek();
            },
            onProgress: (s) => {
              if (replaced()) return;
              if (s.status === "uploading" || s.status === "finalizing") {
                updatePendingFile(pendingId, {
                  uploadStatus: "uploading",
                  uploadProgress: s.progress,
                });
              }
            },
            onCompleted: (row) => {
              uploadHandlesRef.current.delete(pendingId);
              if (replaced()) {
                // Finalize won the race against the cancel: delete the copy.
                cleanUpReplacedUpload(
                  pendingId,
                  replacedUploadCleanup("completed"),
                  "item_id" in row ? row.item_id : null,
                );
                return;
              }
              updatePendingFile(pendingId, {
                uploadStatus: "completed",
                uploadProgress: 1,
                // For attachment uploads `row` is a WorkspaceItem; pull the
                // canonical item_id off the row in case it differs from the
                // one /init returned (shouldn't, but defensive).
                itemId: "item_id" in row ? row.item_id : null,
              });
            },
            onFailed: (error) => {
              uploadHandlesRef.current.delete(pendingId);
              if (replaced()) return;
              updatePendingFile(pendingId, {
                uploadStatus: "failed",
                errorMessage: error,
              });
            },
            onCancelled: () => {
              uploadHandlesRef.current.delete(pendingId);
              // No state update — handleRemoveFile already removed the
              // pendingFile from the store before invoking cancel.
            },
          },
        );
        uploadHandlesRef.current.set(pendingId, handle);

        // Same file already here? Asked BESIDE the upload, never before it:
        // the upload is not delayed, and a failed / slow answer is dropped.
        if (options.matchExisting) {
          checkForMatch(pendingId, fileMatchRequestFor(file, conversationId));
        }
      }
    },
    [
      conversationId,
      addPendingFile,
      updatePendingFile,
      maybeOfferFreeWeek,
      qc,
      cleanUpReplacedUpload,
      checkForMatch,
    ],
  );

  // New-chat handoff: when files were picked before a conversation existed, the
  // create-conversation flow stashed them in the store and navigated here. Now
  // that a conversation id is present, resume their uploads. Declared AFTER the
  // conversationId-change clear effect above so the carried files aren't wiped
  // by it on mount; clears the slot first so a re-run is a no-op.
  useEffect(() => {
    if (!conversationId) return;
    const carried = useChatStore.getState().pendingAttachFiles;
    if (carried.length === 0) return;
    useChatStore.getState().clearPendingAttachFiles();
    startUploads(carried);
  }, [conversationId, startUploads]);

  // Import pasted blog tokens as kind='agent_search' workspace items with a
  // real المراجع panel (blog_import plan §D4) — the blog twin of startUploads:
  // fire at paste time (pre-send), track per-chip status in the store, and let
  // the send path collect the itemIds. ``createdByChip`` records whether THIS
  // import created the item (vs. server dedup returning an existing one) so
  // chip removal never deletes an item that existed before the paste.
  const importBlogTokens = useCallback(
    (tokens: string[]) => {
      if (!conversationId || tokens.length === 0) return;

      for (const token of tokens) {
        const chipId = `blog-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const chip: PendingBlog = {
          id: chipId,
          token,
          title: null,
          status: "loading",
          itemId: null,
          createdByChip: false,
          errorMessage: null,
        };
        addPendingBlog(chip);

        api
          .createBlogItem(conversationId, token)
          .then((res) => {
            updatePendingBlog(chipId, {
              status: "ready",
              itemId: res.item.item_id,
              title: res.item.title,
              createdByChip: !res.already_attached,
            });
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
            // The import may have retitled a fresh «محادثة جديدة» after the
            // blog — refresh the sidebar so the new title shows.
            void qc.invalidateQueries({ queryKey: conversationKeys.all });
          })
          .catch((err) => {
            updatePendingBlog(chipId, {
              status: "failed",
              errorMessage:
                err instanceof ApiClientError
                  ? err.message
                  : "تعذّر استيراد المدونة",
            });
          });
      }
    },
    [conversationId, addPendingBlog, updatePendingBlog, qc],
  );

  // New-chat handoff for pasted blogs: tokens pasted before a conversation
  // existed were stashed in ``pendingBlogTokens`` (the pendingAttachFiles
  // twin). Now that a conversation id is present, import them. Declared AFTER
  // the conversationId-change clear effect so the fresh chips aren't wiped.
  useEffect(() => {
    if (!conversationId) return;
    const carried = useChatStore.getState().pendingBlogTokens;
    if (carried.length === 0) return;
    useChatStore.getState().clearPendingBlogTokens();
    importBlogTokens(carried);
  }, [conversationId, importBlogTokens]);

  // Carry a library page into this conversation as a ``kind='references'``
  // workspace item (simple_search_family §8 / §12a C3) — the library twin of
  // ``importBlogTokens``: fire on arrival (pre-send), track per-chip status in
  // the store, and let the send path collect the itemIds into the EXISTING
  // ``attachment_ids`` array. ``createdByChip`` is set only when the server
  // says this call created the item, so removing a chip never deletes a card
  // that was already in the conversation.
  const importLibraryRefs = useCallback(
    (refs: LibraryItemRef[]) => {
      if (!conversationId || refs.length === 0) return;

      for (const ref of refs) {
        const chipId = `lib-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const chip: PendingLibraryItem = {
          id: chipId,
          pageType: ref.pageType,
          pageId: ref.pageId,
          title: ref.title,
          status: "loading",
          itemId: null,
          createdByChip: false,
          errorMessage: null,
        };
        addPendingLibraryItem(chip);

        api
          .createLibraryItem(conversationId, ref.pageType, ref.pageId)
          .then((res) => {
            updatePendingLibraryItem(chipId, {
              status: "ready",
              itemId: res.item.item_id,
              // Prefer the server's title — it is the canonical document name;
              // the page heading we carried was only a placeholder.
              title: (res.item.title ?? "").trim() || ref.title,
              createdByChip: res.already_attached === false,
            });
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
            // The carry may have retitled a fresh «محادثة جديدة» after the
            // page — refresh the sidebar so the new title shows.
            void qc.invalidateQueries({ queryKey: conversationKeys.all });
          })
          .catch((err) => {
            updatePendingLibraryItem(chipId, {
              status: "failed",
              errorMessage:
                err instanceof ApiClientError
                  ? err.message
                  : "تعذّر إضافة الصفحة إلى المحادثة",
            });
          });
      }
    },
    [conversationId, addPendingLibraryItem, updatePendingLibraryItem, qc],
  );

  // New-chat handoff for carried library pages: «تحدّث مع ريحان عن هذه الصفحة»
  // stashes the page in ``pendingLibraryRefs`` (the pendingBlogTokens twin) and
  // navigates — from the library page for a brand-new chat, from the
  // destination picker for an existing one, and from the AuthGuard intent after
  // an anonymous visitor signs in. All three land here. Declared AFTER the
  // conversationId-change clear effect so the fresh chips aren't wiped, and the
  // slot is cleared BEFORE the import so a re-run is a no-op.
  useEffect(() => {
    if (!conversationId) return;
    const carried = useChatStore.getState().pendingLibraryRefs;
    if (carried.length === 0) return;
    useChatStore.getState().clearPendingLibraryRefs();
    // Dedup by (pageType, pageId) against the live chips, then cap. Two carries
    // of the same page would otherwise send the same item_id twice.
    const liveItems = useChatStore.getState().pendingLibraryItems;
    const seen = new Set(liveItems.map((i) => `${i.pageType}:${i.pageId}`));
    const fresh = carried.filter((ref) => {
      const key = `${ref.pageType}:${ref.pageId}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
    const room = MAX_LIBRARY_CHIPS - liveItems.length;
    if (room <= 0 || fresh.length === 0) return;
    importLibraryRefs(fresh.slice(0, room));
  }, [conversationId, importLibraryRefs]);

  // «الملفات» → the conversation (my_files.md §3.5, Phase 3). A picked library
  // file becomes an ordinary attachment chip (`pendingFiles`, `fromLibrary`)
  // whose item comes from the attach-from-file call instead of an upload: no
  // bytes, no OCR pages, no new summary. Marked in `replacedRef` like a
  // «استخدام الموجود» chip, so removing it never deletes an item and no upload
  // event ever touches it. The send path collects its `itemId` exactly like a
  // finished upload's.
  const attachLibraryFiles = useCallback(
    (picks: LibraryFilePick[]) => {
      if (!conversationId || picks.length === 0) return;
      for (const pick of picks) {
        const pendingId = `libfile-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
        const name = (pick.filename ?? "").trim() || pick.title.trim() || "ملف";
        const mimeType = pick.mimeType ?? "";
        replacedRef.current.add(pendingId);
        addPendingFile({
          id: pendingId,
          file: new File([], name, { type: mimeType }),
          previewUrl: "",
          name,
          size: 0,
          mimeType,
          uploadStatus: "uploading",
          uploadProgress: 0,
          itemId: null,
          errorMessage: null,
          displayName: pick.title.trim() || name,
          fromLibrary: true,
          libraryFileId: pick.fileId,
        });
        workspaceApi
          .attachFromFile(conversationId, pick.fileId)
          .then((row) => {
            updatePendingFile(pendingId, {
              itemId: row.item_id,
              uploadStatus: "completed",
              uploadProgress: 1,
              displayName: (row.title ?? "").trim() || pick.title.trim() || name,
            });
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
          })
          .catch((err) => {
            updatePendingFile(pendingId, {
              uploadStatus: "failed",
              errorMessage:
                err instanceof ApiClientError ? err.message : "تعذّر إرفاق الملف",
            });
          });
      }
    },
    [conversationId, addPendingFile, updatePendingFile, qc],
  );

  // New-chat handoff for «الملفات» picks (the pendingBlogTokens twin): picked
  // on the empty page, attached once the conversation exists. Declared AFTER
  // the conversationId-change clear effect so the fresh chips aren't wiped.
  useEffect(() => {
    if (!conversationId) return;
    const carried = useChatStore.getState().pendingLibraryFilePicks;
    if (carried.length === 0) return;
    useChatStore.getState().clearPendingLibraryFilePicks();
    attachLibraryFiles(carried);
  }, [conversationId, attachLibraryFiles]);

  // The «+» → «مرفق» → «من الملفات» entry point. Dedups against the chips
  // already holding the same file, shares MAX_FILES with uploads, and rides
  // the create-on-attach flow when no conversation exists yet.
  const queueLibraryFiles = useCallback(
    (picks: LibraryFilePick[]) => {
      const store = useChatStore.getState();
      const held = new Set([
        ...store.pendingLibraryFilePicks.map((p) => p.fileId),
        ...store.pendingFiles.flatMap((f) => (f.libraryFileId ? [f.libraryFileId] : [])),
      ]);
      const fresh = picks.filter((p) => !held.has(p.fileId));
      if (fresh.length === 0) return;
      const used = store.pendingFiles.length + store.pendingLibraryFilePicks.length;
      if (used + fresh.length > MAX_FILES) {
        setValidationError(`الحد الأقصى ${MAX_FILES} ملفًا`);
        return;
      }
      setValidationError(null);

      if (!conversationId) {
        if (!onRequireConversation) {
          setValidationError("ابدأ محادثة أولاً قبل إرفاق الملفات");
          return;
        }
        store.setPendingLibraryFilePicks([...store.pendingLibraryFilePicks, ...fresh]);
        if (content.trim()) store.setPendingComposerDraft(content);
        if (store.pendingTemplate) store.setPendingTemplateCarry(store.pendingTemplate);
        onRequireConversation([]);
        return;
      }
      attachLibraryFiles(fresh);
    },
    [conversationId, onRequireConversation, content, attachLibraryFiles],
  );

  // Queue blog tokens as composer chips — the single entry point shared by
  // the paste handler, the «مدونة → من مدوناتي» menu list, and the «إضافة
  // رابط» dialog. Dedups against live chips AND the new-chat carry slot,
  // enforces MAX_BLOG_CHIPS, and rides the create-on-attach flow when no
  // conversation exists yet (carrying the draft + any template chip across
  // the navigation). Returns true when at least one token was queued.
  const queueBlogTokens = useCallback(
    (tokens: string[], draft: string): boolean => {
      const store = useChatStore.getState();
      const already = new Set([
        ...store.pendingBlogs.map((b) => b.token),
        ...store.pendingBlogTokens,
      ]);
      const fresh = tokens.filter(
        (t, i) => !already.has(t) && tokens.indexOf(t) === i,
      );
      if (fresh.length === 0) return false;

      const room =
        MAX_BLOG_CHIPS -
        (store.pendingBlogs.length + store.pendingBlogTokens.length);
      if (room <= 0) {
        setValidationError(`الحد الأقصى ${MAX_BLOG_CHIPS} مدونات في الرسالة`);
        return false;
      }
      setValidationError(null);
      const capped = fresh.slice(0, room);

      // Brand-new chat: stash the tokens (+ draft + template chip) and ride
      // the same create-then-navigate flow the file picker uses.
      if (!conversationId) {
        if (!onRequireConversation) {
          setValidationError("ابدأ محادثة أولاً قبل إضافة المدونات");
          return false;
        }
        store.setPendingBlogTokens([...store.pendingBlogTokens, ...capped]);
        if (draft.trim()) store.setPendingComposerDraft(draft);
        if (store.pendingTemplate) {
          store.setPendingTemplateCarry(store.pendingTemplate);
        }
        onRequireConversation([]);
        return true;
      }

      importBlogTokens(capped);
      return true;
    },
    [conversationId, onRequireConversation, importBlogTokens],
  );

  // Detect blog share-links in pasted text: each unique ``/blog/<32-hex>``
  // URL becomes a chip (the URL itself is stripped from the inserted text —
  // "like an attachment"). Ordinary pastes fall through untouched. In a
  // brand-new chat the tokens ride the create-on-attach flow via the store
  // slot; the destination ChatInput's consume effect imports them.
  const handlePaste = useCallback(
    (e: ClipboardEvent<HTMLTextAreaElement>) => {
      const text = e.clipboardData?.getData("text") ?? "";
      if (!text || !text.toLowerCase().includes("/blog/")) return;

      // Fresh regexes per call — module-level /g regexes carry lastIndex.
      const tokenRe = /\/blog\/([0-9a-f]{32})(?![0-9a-f])/gi;
      const stripRe = /(?:https?:\/\/[^\s]*)?\/blog\/[0-9a-f]{32}[^\s]*/gi;

      const already = new Set(pendingBlogs.map((b) => b.token));
      const tokens: string[] = [];
      for (const m of text.matchAll(tokenRe)) {
        const token = m[1].toLowerCase();
        if (!already.has(token) && !tokens.includes(token)) tokens.push(token);
      }
      if (tokens.length === 0) return; // no NEW blog links — ordinary paste

      e.preventDefault();

      // Insert the pasted text minus the blog URLs at the caret position.
      const remainder = text.replace(stripRe, " ").replace(/\s{2,}/g, " ").trim();
      const target = e.currentTarget;
      const start = target.selectionStart ?? content.length;
      const end = target.selectionEnd ?? content.length;
      const nextContent = remainder
        ? content.slice(0, start) + remainder + content.slice(end)
        : content;

      const queued = queueBlogTokens(tokens, nextContent);
      if (queued && remainder) setContent(nextContent);
    },
    [pendingBlogs, content, queueBlogTokens],
  );

  // Remove a blog chip. If this chip's import CREATED the item (not a dedup
  // reuse), delete it too — an accidental paste shouldn't leave a stray
  // workspace item behind. Best-effort: a failed delete leaves the item in
  // the pane where the user can remove it manually.
  const handleRemoveBlog = useCallback(
    (id: string) => {
      const blog = useChatStore.getState().pendingBlogs.find((b) => b.id === id);
      removePendingBlog(id);
      if (blog?.itemId && blog.createdByChip && conversationId) {
        workspaceApi
          .delete(blog.itemId)
          .then(() => {
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
          })
          .catch(() => {});
      }
    },
    [removePendingBlog, conversationId, qc],
  );

  // Remove a library chip. Deletes the underlying ``references`` item only when
  // THIS chip's carry created it (the server said ``already_attached: false``) —
  // never one the conversation already held, and never on an unknown flag.
  const handleRemoveLibraryItem = useCallback(
    (id: string) => {
      const item = useChatStore
        .getState()
        .pendingLibraryItems.find((i) => i.id === id);
      removePendingLibraryItem(id);
      if (item?.itemId && item.createdByChip && conversationId) {
        workspaceApi
          .delete(item.itemId)
          .then(() => {
            void qc.invalidateQueries({
              queryKey: workspaceKeys.byConversation(conversationId),
            });
          })
          .catch(() => {});
      }
    },
    [removePendingLibraryItem, conversationId, qc],
  );

  const handleFileSelect = useCallback(
    (e: React.ChangeEvent<HTMLInputElement>) => {
      const picked = Array.from(e.target.files ?? []);
      e.target.value = "";
      if (picked.length === 0) return;

      setValidationError(null);

      // Validate count + each file's type/size up front so the new-chat path
      // never creates a conversation for an invalid selection.
      if (pendingFiles.length + picked.length > MAX_FILES) {
        setValidationError(`الحد الأقصى ${MAX_FILES} ملفًا`);
        return;
      }
      const batchError = attachmentBatchError(picked);
      if (batchError) {
        setValidationError(batchError);
        return;
      }

      // Brand-new chat with no conversation yet: hand the validated files to the
      // create-then-upload flow (creates + stores the conversation, navigates,
      // and the destination ChatInput resumes the uploads via the effect above).
      // Carry the typed draft too so it isn't lost across the navigation.
      if (!conversationId) {
        if (onRequireConversation) {
          const store = useChatStore.getState();
          if (content.trim()) {
            store.setPendingComposerDraft(content);
          }
          // A template chip attached before the conversation existed rides
          // the carry slot — the destination's clear effect wipes the live one.
          if (store.pendingTemplate) {
            store.setPendingTemplateCarry(store.pendingTemplate);
          }
          onRequireConversation(picked);
        } else {
          setValidationError("ابدأ محادثة أولاً قبل إضافة المرفقات");
        }
        return;
      }

      startUploads(picked, { matchExisting: true });
    },
    [pendingFiles.length, conversationId, onRequireConversation, content, startUploads],
  );

  const handleAddFile = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  // قالب pick from the «+» menu — single chip; picking another replaces it.
  const handlePickTemplate = useCallback(
    (template: PendingTemplate) => {
      setValidationError(null);
      setPendingTemplate(template);
    },
    [setPendingTemplate],
  );

  // مدونة pick (list item or validated link dialog) from the «+» menu.
  const handleAddBlogTokens = useCallback(
    (tokens: string[]) => {
      queueBlogTokens(tokens, content);
    },
    [queueBlogTokens, content],
  );

  const handleStopClick = useCallback(() => {
    onStop?.();
  }, [onStop]);

  // D7: the demo's only exit is a real conversation. Mirrors the sidebar /
  // /chats "new chat" flow exactly — no row is persisted here; `/chat` is the
  // empty composer and creates the conversation on the first send.
  const handleStartRealChat = useCallback(() => {
    useSidebarStore.getState().setSelectedConversation(null);
    router.push("/chat");
  }, [router]);

  // ==========================================================================
  // DEMO CONVERSATION — hint bar in place of the composer (plan §4.2 / D7).
  // Declared AFTER every hook above so the hook order is identical in both
  // branches; only the returned tree differs.
  // ==========================================================================
  if (isDemo) {
    return (
      <div
        dir="rtl"
        lang="ar"
        className={cn(
          "border-t bg-background px-4 py-3",
          COMPOSER_SAFE_AREA,
          className,
        )}
      >
        {/* Same max-w-3xl rail as the composer it replaces, so the thread
            column doesn't jump when the user opens the demo. */}
        <div className="mx-auto w-full max-w-3xl">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-border bg-muted/40 px-4 py-3">
            <div className="flex items-center gap-2">
              {/* The composer «+», rendered here DISABLED and nowhere else on
                  this screen.

                  The demo replaces the whole composer with this bar, so the
                  attachment «+» — the last step of «جولة المخرجات» and the one
                  control that explains OCR — had nothing to point at. A twin of
                  ComposerPlusMenu's trigger (same ghost/icon/h-10 shape, same
                  aria-label) keeps the tour's finger on a real «+» in the real
                  place, and reads as "greyed out here" rather than as a control
                  the demo forgot to wire.

                  `title` sits on the WRAPPER, not the button: browsers suppress
                  pointer events on a disabled control, so its own tooltip would
                  never surface — same trick as WorkspaceAddMenu. */}
              <span title={DEMO_DISABLED_HINT} className="inline-flex">
                <Button
                  variant="ghost"
                  size="icon"
                  data-tour="composer-add"
                  className="h-10 w-10 shrink-0"
                  aria-label="إضافة إلى الرسالة"
                  disabled
                >
                  <Plus className="h-5 w-5" />
                </Button>
              </span>
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Sparkles className="h-4 w-4 shrink-0 text-primary" />
                {DEMO_COMPOSER_HINT}
              </p>
            </div>
            <Button
              size="sm"
              className="gap-1.5"
              onClick={handleStartRealChat}
              data-testid="demo-start-real-chat"
            >
              <Plus className="h-4 w-4" />
              {DEMO_COMPOSER_CTA}
            </Button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      dir="rtl"
      lang="ar"
      className={cn(
        "border-t bg-background px-4 py-3",
        COMPOSER_SAFE_AREA,
        className,
      )}
    >
      {/* Same column rail as MessageList so the composer aligns with the thread */}
      <div className="mx-auto w-full max-w-3xl">
      {topSlot}

      {pendingFiles.length > 0 && (
        <FilePreview
          files={pendingFiles}
          onRemove={handleRemoveFile}
          className="mb-2"
        />
      )}

      {pendingBlogs.length > 0 && (
        <BlogChips
          blogs={pendingBlogs}
          onRemove={handleRemoveBlog}
          className="mb-2"
        />
      )}

      {pendingLibraryItems.length > 0 && (
        <LibraryItemChips
          items={pendingLibraryItems}
          onRemove={handleRemoveLibraryItem}
          className="mb-2"
        />
      )}

      {pendingTemplate && (
        <TemplateChip
          template={pendingTemplate}
          onRemove={() => setPendingTemplate(null)}
          className="mb-2"
        />
      )}

      {validationError && (
        <p className="text-xs text-destructive mb-2">{validationError}</p>
      )}

      {atParallelCap && (
        <p
          className="text-xs text-muted-foreground mb-2"
          data-testid="parallel-cap-note"
        >
          {parallelCap === 1 ? (
            <>
              محادثة أخرى قيد الإجابة — تتيح باقة «القصوى» حتى 5 محادثات
              متزامنة.{" "}
              <Link
                href="/pricing"
                className="font-medium text-primary underline-offset-4 hover:underline"
              >
                عرض الباقات
              </Link>
            </>
          ) : (
            "وصلت إلى الحدّ الأقصى للمحادثات المتزامنة — انتظر اكتمال إحداها."
          )}
        </p>
      )}

      {/* «الاستخدام الإضافي» is paying for messages right now (yearly §4).
          Renders nothing otherwise. */}
      <ExtraUsageNotice className="mb-2" />

      <div className="relative flex items-end gap-2">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept={ATTACHMENT_INPUT_ACCEPT}
          className="hidden"
          onChange={handleFileSelect}
        />

        <TextareaAutosize
          ref={textareaRef}
          dir="rtl"
          lang="ar"
          value={content}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          onFocus={handleTextareaFocus}
          placeholder={placeholder}
          minRows={1}
          maxRows={6}
          readOnly={isStreaming}
          disabled={disabled}
          className={cn(
            "flex-1 resize-none rounded-xl border bg-muted/50 px-4 py-2.5 text-sm",
            "placeholder:text-muted-foreground",
            "focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-1",
            "disabled:cursor-not-allowed disabled:opacity-50",
            isStreaming && "cursor-not-allowed opacity-70",
          )}
        />

        <ComposerPlusMenu
          disabled={isStreaming || disabled}
          canAttach={!!conversationId || !!onRequireConversation}
          onPickFiles={handleAddFile}
          onPickTemplate={handlePickTemplate}
          onAddBlogTokens={handleAddBlogTokens}
          onPickLibraryFiles={filesEnabled ? queueLibraryFiles : undefined}
        />

        {isStreaming ? (
          <button
            type="button"
            onClick={handleStopClick}
            aria-label="إيقاف"
            className={cn(
              "inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-md",
              // Rayhan's own danger family (--error-bg / --error-fg): warm clay,
              // not the raw --destructive red. Tinted at rest, solid on hover —
              // the button commits to the danger colour as you reach for it.
              "border border-error-fg bg-error text-error-fg",
              "ring-offset-background transition-colors",
              "hover:border-error-fg hover:bg-error-fg hover:text-error",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-error-fg focus-visible:ring-offset-2",
            )}
          >
            <span
              aria-hidden="true"
              className="block h-[9px] w-[9px] rounded-[2px] bg-current"
            />
          </button>
        ) : (
          <Button
            size="icon"
            className="h-10 w-10 shrink-0"
            onClick={handleSend}
            disabled={!canSend}
            aria-label={
              hasInFlightUpload
                ? "جارٍ رفع المرفقات"
                : atParallelCap
                  ? "وصلت إلى الحدّ الأقصى للمحادثات المتزامنة"
                  : "إرسال"
            }
          >
            <Send className="h-4 w-4" />
          </Button>
        )}
      </div>
      </div>
      {filesEnabled && (
        <FileMatchDialog key={matchQueue.dialogKey} {...matchQueue.dialogProps} />
      )}
      {pdfOfferPages !== null && (
        <QuotaUpgradeDialog
          open
          onOpenChange={(next) => {
            if (!next) setPdfOfferPages(null);
          }}
          currentPlanId="free"
          documentPages={pdfOfferPages}
          onFreeTrialClaimed={() => setPdfOfferPages(null)}
        />
      )}
    </div>
  );
}
