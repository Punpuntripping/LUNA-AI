"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type KeyboardEvent,
} from "react";
import TextareaAutosize from "react-textarea-autosize";
import {
  AlertCircle,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  FileText,
  FolderOpen,
  Loader2,
  MessageCircleQuestion,
  Paperclip,
  Pencil,
  X,
} from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { MyFilesMenuList } from "@/components/chat/ComposerPlusMenu";
import { cn } from "@/lib/utils";
import { ATTACHMENT_INPUT_ACCEPT } from "@/lib/attachment-limits";
import { useFilesEnabled } from "@/hooks/use-files";
import {
  useFollowUpUploads,
  type FollowUpFile,
} from "@/hooks/use-follow-up-uploads";
import {
  FOLLOW_UP_COPY,
  answerAttachmentIds,
  buildFollowUpReply,
  isFollowUpAnswered,
  toQuestionAnswers,
  type FollowUpAnswer,
  type FollowUpQuestion,
} from "@/lib/contracts/follow-up-questions";
import type { Attachment } from "@/types";
import {
  WRITER_QUESTIONS_COPY,
  buildWriterReply,
  writerWaitLeft,
  type WriterRequest,
} from "@/lib/contracts/follow-up-questions";
import {
  SheetHeader,
  WriterClock,
} from "@/components/chat/FollowUpSheetParts";

/** What the sheet hands over after its last question (one user message). */
export interface FollowUpSheetResult {
  /** The «السؤال من ريحان / الجواب من المستخدم» text (`buildFollowUpReply`). */
  content: string;
  questionAnswers: FollowUpAnswer[];
  /** The sheet's questions left without an answer → pending. */
  skippedQuestionIds: string[];
  /** Files attached to document questions. */
  attachmentIds: string[];
  /** The same files, for the optimistic bubble. */
  attachments: Attachment[];
  /** The writer goes on without the rest of the answers. */
  writerChoice?: "write_now";
}

interface FollowUpQuestionsSheetProps {
  conversationId: string;
  /**
   * The questions to walk through, in order. Read ONCE, on mount: a refetch
   * that lands while the user is answering never reshuffles the sheet. Remount
   * (a new `key`) to show another set.
   */
  questions: FollowUpQuestion[];
  /**
   * The sheet goes away WITHOUT a message. `parkQuestionIds` are the
   * still-`open` questions to move to «الأسئلة المعلقة» (one PATCH; none when
   * empty):
   * - ✕ / Esc — the ones the user pressed «تخطي» on in this sheet. Answers
   *   given so far are dropped; their questions stay as they were.
   * - past the last question with nothing answered — all of them.
   */
  onClose: (parkQuestionIds: string[]) => void;
  /** After the last question, with at least one answer. */
  onSubmit: (result: FollowUpSheetResult) => void;
  /**
   * «أسئلة الكاتب» (writer_lead_drafts.md §3.5): the writing request that waits
   * for these answers. The sheet then has the writer's header and clock, takes
   * several choices beside a typed answer, and ends with «اكتب مباشرة» /
   * «أرسل وابدأ الكتابة» instead of ✕ and «تخطي».
   */
  writerRequest?: WriterRequest;
  /** Two agents can ask: name the search on its own sheet. */
  nameSearch?: boolean;
  className?: string;
}

/** `SendMessageRequest.content` limit — the whole question/answer text
 *  (`buildFollowUpReply`, labels included) must fit in one message; the submit
 *  measures the built text itself, so longer labels can never slip past it. */
const MAX_MESSAGE_CHARS = 10_000;
/** One typed answer (`QuestionAnswer.text` takes 4,000; this leaves the message room). */
const MAX_ANSWER_CHARS = 2_000;
/** The writer's questions are few: the whole `QuestionAnswer.text`. */
const MAX_WRITER_ANSWER_CHARS = 4_000;
/** `QuestionAnswer.choice` limit: a longer one would fail the WHOLE send (422). */
const MAX_CHOICE_CHARS = 300;

/** The answer as sent: a choice never longer than the backend takes. */
function clipChoice(answer: FollowUpAnswer): FollowUpAnswer {
  if (typeof answer.choice !== "string") return answer;
  // By code point, so the cut never lands inside a surrogate pair.
  const chars = Array.from(answer.choice);
  return chars.length > MAX_CHOICE_CHARS
    ? { ...answer, choice: chars.slice(0, MAX_CHOICE_CHARS).join("") }
    : answer;
}

/** Same inset the composer carries (see `COMPOSER_SAFE_AREA` in ChatInput). */
const SHEET_SAFE_AREA = "pb-[calc(0.75rem+env(safe-area-inset-bottom))]";

const COPY = {
  previous: "السؤال السابق",
  nextQuestion: "السؤال التالي",
  choices: "الخيارات",
  otherLabel: `${FOLLOW_UP_COPY.other} — ${FOLLOW_UP_COPY.otherPlaceholder}`,
  requestedDocument: "المستند المطلوب:",
  myFilesHeading: "من الملفات",
  removeFile: "إزالة الملف",
  cancelUpload: "إلغاء الرفع",
  attaching: "جارٍ الإرفاق…",
  uploadFailed: "فشل الرفع",
  uploadingTitle: "جارٍ رفع الملفات…",
  uploadingHint: "نرسل إجاباتك فور اكتمال الرفع.",
  sendingTitle: "جارٍ إرسال إجاباتك…",
  failedTitle: "تعذّر رفع بعض الملفات",
  failedHint: "يمكنك الإرسال بدونها، أو الرجوع لإرفاقها من جديد.",
  sendWithout: "إرسال بدونها",
  back: "رجوع",
  tooLong: "الإجابات أطول من الحد المسموح للرسالة. اختصر إجابة أو أكثر ثم أرسل.",
} as const;

function isTypingTarget(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    target.closest("input, textarea, select, [contenteditable='true']") !== null
  );
}

function attachmentTypeOf(mimeType: string): Attachment["attachment_type"] {
  if (mimeType === "application/pdf") return "pdf";
  return mimeType.startsWith("image/") ? "image" : "file";
}

/**
 * «أسئلة المتابعة» — the bottom sheet over the composer
 * (.claude/plans/search_assessor_threads.md §15; design reference
 * `.claude/plans/assets/follow_up_sheet_reference.jpg`, mirrored for RTL).
 *
 * One question at a time: «1 من n», the question, numbered
 * choices (one tap answers and moves on), then the «أخرى» field with the
 * pencil and the «تخطي» pill. A question without choices opens with the field
 * focused; a `document` question adds «إرفاق ملف» / «من ملفاتي», whose files
 * upload while the user moves on.
 *
 * After the last question it hands over ONE message (`onSubmit`) — waiting for
 * uploads first — or, when nothing was answered, the ids to park (`onClose`).
 * ✕ and Esc send no message either: the questions skipped so far are parked,
 * the answers given so far are dropped.
 *
 * Not a modal: the conversation stays readable above it. `role="dialog"` so
 * assistive tech announces it and the app's other pop-ups (announcements,
 * lessons) stand down while it is up; the composer it covers is made inert by
 * `FollowUpDock`.
 */
export function FollowUpQuestionsSheet({
  conversationId,
  questions,
  onClose,
  onSubmit,
  writerRequest,
  nameSearch = false,
  className,
}: FollowUpQuestionsSheetProps) {
  const isWriter = writerRequest !== undefined;
  /** The writer is waiting on this sheet. Reopened after the wait, it can be
   *  left with ✕ like any other: nothing hangs on it. */
  const [writerWaits] = useState(
    () => writerRequest !== undefined && writerWaitLeft(writerRequest, Date.now()) > 0,
  );
  /** «اكتب مباشرة» was pressed. */
  const [writeNow, setWriteNow] = useState(false);
  const [items] = useState(() => questions);
  const total = items.length;

  const [index, setIndex] = useState(0);
  /** Furthest question reached: the forward chevron never skips past it. */
  const [maxVisited, setMaxVisited] = useState(0);
  const [direction, setDirection] = useState<"forward" | "back">("forward");
  /** Choice / typed text per question. Files are held by `uploads`. */
  const [answers, setAnswers] = useState<Record<string, FollowUpAnswer>>({});
  /**
   * The questions the user pressed «تخطي» on in this sheet (and has not gone
   * back to answer). ✕ / Esc parks exactly these.
   */
  const [skippedIds, setSkippedIds] = useState<readonly string[]>([]);
  /** What is in the «أخرى» field, per question (kept when moving between them). */
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [phase, setPhase] = useState<"asking" | "finishing">("asking");
  /** The user chose «إرسال بدونها» on the failed-uploads prompt. */
  const [ignoreFailed, setIgnoreFailed] = useState(false);
  const [sheetError, setSheetError] = useState<string | null>(null);

  const {
    files,
    error: uploadError,
    clearError: clearUploadError,
    addUploads,
    addLibraryPicks,
    remove: removeFile,
    removeForQuestion,
  } = useFollowUpUploads(conversationId);
  const filesEnabled = useFilesEnabled();
  // What had focus before the sheet took it — read during the first render,
  // i.e. before the focus effect below moves it.
  const [previousFocus] = useState<HTMLElement | null>(() =>
    typeof document !== "undefined" && document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null,
  );

  const containerRef = useRef<HTMLElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const handedOverRef = useRef(false);
  const titleId = useId();
  const counterId = useId();

  // Same rule as the composer: on a touch keyboard Enter is the newline key
  // (there is no Shift to pair with it), so the arrow button sends.
  const [isCoarsePointer] = useState(
    () =>
      typeof window !== "undefined" &&
      window.matchMedia("(pointer: coarse)").matches,
  );

  const question: FollowUpQuestion | undefined = items[index];
  const questionId = question?.question_id ?? "";
  const isLast = index === total - 1;
  const isDocument = question?.kind === "document";
  const hasChoices = (question?.options.length ?? 0) > 0;
  const draft = drafts[questionId] ?? "";
  const selectedChoices = useMemo(() => {
    const answer = answers[questionId];
    return answer?.choices ?? (answer?.choice ? [answer.choice] : []);
  }, [answers, questionId]);
  const questionFiles = useMemo(
    () => files.filter((f) => f.questionId === questionId),
    [files, questionId],
  );

  // Opened on questions that are no longer there (answered meanwhile): close.
  useEffect(() => {
    if (total === 0) onClose([]);
  }, [total, onClose]);

  // ✕ / Esc: no message. What was skipped so far goes to «الأسئلة المعلقة»
  // (only `open` rows need the PATCH); the unsent answers are dropped.
  const closeSheet = useCallback(() => {
    // The writer's sheet ends by answering, by «اكتب مباشرة» or with its clock.
    if (writerWaits) return;
    onClose(
      items
        .filter((q) => q.status === "open" && skippedIds.includes(q.question_id))
        .map((q) => q.question_id),
    );
  }, [writerWaits, items, skippedIds, onClose]);

  // The wait is over: nothing is written, and the questions stay open under
  // «الأسئلة المعلقة».
  const handleWaitOver = useCallback(() => {
    if (handedOverRef.current) return;
    onClose(items.filter((q) => q.status === "open").map((q) => q.question_id));
  }, [items, onClose]);

  // ── Focus ────────────────────────────────────────────────────────────────
  // Into the sheet when it opens and on every question: the answer field when
  // typing is the only way to answer, otherwise the sheet itself (so the
  // number keys work and a screen reader reads the new question).
  useEffect(() => {
    if (phase === "asking" && !hasChoices && !isDocument) {
      textareaRef.current?.focus({ preventScroll: true });
    } else {
      containerRef.current?.focus({ preventScroll: true });
    }
  }, [index, phase, hasChoices, isDocument]);

  // …and back where it was when the sheet goes away. Not on touch: handing
  // focus back to the composer there would pop the keyboard open.
  useEffect(() => {
    const sheet = containerRef.current;
    return () => {
      if (isCoarsePointer || !previousFocus) return;
      // Deferred: the composer underneath is inert until the sheet is gone.
      window.setTimeout(() => {
        // Still on screen: this was not a real unmount (React re-running the
        // effect) — the sheet keeps the focus it has.
        if (sheet?.isConnected) return;
        if (previousFocus.isConnected) previousFocus.focus({ preventScroll: true });
      }, 0);
    };
  }, [isCoarsePointer, previousFocus]);

  // ── Esc ──────────────────────────────────────────────────────────────────
  // Closes the sheet unless the key belongs to something on top of it (a menu,
  // another dialog) or the chat column is hidden (the pane's full page).
  useEffect(() => {
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      const sheet = containerRef.current;
      if (!sheet || sheet.getClientRects().length === 0) return;
      if (document.querySelector("[role='menu'], [role='listbox']")) return;
      const otherDialog = Array.from(document.querySelectorAll("[role='dialog']")).some(
        (el) => el !== sheet,
      );
      if (otherDialog) return;
      closeSheet();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [closeSheet]);

  // ── Moving between questions ─────────────────────────────────────────────
  const advance = useCallback(
    (nextAnswers: Record<string, FollowUpAnswer>) => {
      setAnswers(nextAnswers);
      setSheetError(null);
      clearUploadError();
      if (index < total - 1) {
        setDirection("forward");
        setIndex(index + 1);
        setMaxVisited((m) => Math.max(m, index + 1));
      } else {
        setIgnoreFailed(false);
        setPhase("finishing");
      }
    },
    [index, total, clearUploadError],
  );

  const pickChoice = useCallback(
    (label: string) => {
      if (!questionId) return;
      // A choice replaces whatever was typed for this question.
      setDrafts((d) => ({ ...d, [questionId]: "" }));
      // Answered now, even if it was skipped a moment ago.
      setSkippedIds((ids) => ids.filter((id) => id !== questionId));
      advance({ ...answers, [questionId]: { question_id: questionId, choice: label } });
    },
    [questionId, answers, advance],
  );

  /** A writer's question: a tap marks the choice, «التالي» moves on. */
  const toggleChoice = useCallback(
    (label: string) => {
      if (!question) return;
      const on = selectedChoices.includes(label);
      const picked = question.multi
        ? question.options.map((o) => o.label).filter((l) => (l === label ? !on : selectedChoices.includes(l)))
        : on
          ? []
          : [label];
      setSheetError(null);
      setAnswers((all) => ({
        ...all,
        [question.question_id]: {
          question_id: question.question_id,
          ...(picked.length > 0 ? { choice: picked[0] } : {}),
          ...(picked.length > 1 ? { choices: picked } : {}),
        },
      }));
    },
    [question, selectedChoices],
  );

  /** «أخرى» (Enter / arrow) and a document question's «التالي». */
  const submitTyped = useCallback(() => {
    if (!questionId) return;
    if (isWriter) {
      advance(answers);
      return;
    }
    const text = draft.trim();
    if (!text && questionFiles.length === 0) return;
    setSkippedIds((ids) => ids.filter((id) => id !== questionId));
    advance({
      ...answers,
      [questionId]: { question_id: questionId, ...(text ? { text } : {}) },
    });
  }, [questionId, isWriter, draft, questionFiles.length, answers, advance]);

  const writeDirectly = useCallback(() => {
    setWriteNow(true);
    setIgnoreFailed(false);
    setPhase("finishing");
  }, []);

  const skip = useCallback(() => {
    if (!questionId) return;
    removeForQuestion(questionId);
    setDrafts((d) => ({ ...d, [questionId]: "" }));
    setSkippedIds((ids) => (ids.includes(questionId) ? ids : [...ids, questionId]));
    const rest = { ...answers };
    delete rest[questionId];
    advance(rest);
  }, [questionId, removeForQuestion, answers, advance]);

  const goBack = useCallback(() => {
    if (index === 0) return;
    setSheetError(null);
    clearUploadError();
    setDirection("back");
    setIndex(index - 1);
  }, [index, clearUploadError]);

  const goForward = useCallback(() => {
    if (index >= maxVisited) return;
    setSheetError(null);
    clearUploadError();
    setDirection("forward");
    setIndex(index + 1);
  }, [index, maxVisited, clearUploadError]);

  // ── After the last question ──────────────────────────────────────────────
  const uploading = files.filter((f) => f.status === "uploading");
  const failed = files.filter((f) => f.status === "failed");
  const waitingForUploads = phase === "finishing" && uploading.length > 0;
  const askingAboutFailed =
    phase === "finishing" && uploading.length === 0 && failed.length > 0 && !ignoreFailed;

  useEffect(() => {
    if (phase !== "finishing" || handedOverRef.current) return;
    if (waitingForUploads || askingAboutFailed) return;

    const merged: Record<string, FollowUpAnswer> = {};
    const attachments: Attachment[] = [];
    const seenItems = new Set<string>();
    for (const q of items) {
      const typed = isWriter ? (drafts[q.question_id] ?? "").trim() : "";
      const base = typed
        ? { ...(answers[q.question_id] ?? { question_id: q.question_id }), text: typed }
        : answers[q.question_id];
      const done = files.filter(
        (f) => f.questionId === q.question_id && f.status === "completed" && f.itemId,
      );
      if (!base && done.length === 0) continue;
      merged[q.question_id] = {
        question_id: q.question_id,
        ...(base?.choice ? { choice: base.choice } : {}),
        ...(base?.choices ? { choices: base.choices } : {}),
        ...(base?.text ? { text: base.text } : {}),
        ...(done.length > 0
          ? {
              document_ids: done.map((f) => f.itemId as string),
              document_names: done.map((f) => f.name),
            }
          : {}),
      };
      for (const f of done) {
        const itemId = f.itemId as string;
        if (seenItems.has(itemId)) continue;
        seenItems.add(itemId);
        attachments.push({
          id: f.id,
          document_id: itemId,
          attachment_type: attachmentTypeOf(f.mimeType),
          filename: f.name,
          file_size: f.size,
          kind: "attachment",
        });
      }
    }

    const answeredIds = new Set(
      items.filter((q) => isFollowUpAnswered(merged[q.question_id])).map((q) => q.question_id),
    );
    if (answeredIds.size === 0 && !isWriter) {
      // Everything skipped: nothing to send. Only `open` rows need parking.
      handedOverRef.current = true;
      onClose(items.filter((q) => q.status === "open").map((q) => q.question_id));
      return;
    }

    // Nothing answered on the writer's sheet means «اكتب مباشرة» as well.
    const goOn = isWriter && (writeNow || answeredIds.size === 0);
    const content = isWriter
      ? buildWriterReply(items, merged) || WRITER_QUESTIONS_COPY.writeNow
      : buildFollowUpReply(items, merged);
    if (content.length > MAX_MESSAGE_CHARS) {
      setSheetError(COPY.tooLong);
      setWriteNow(false);
      setPhase("asking");
      return;
    }
    handedOverRef.current = true;
    onSubmit({
      content,
      questionAnswers: toQuestionAnswers(items, merged).map(clipChoice),
      skippedQuestionIds: items
        .filter((q) => !answeredIds.has(q.question_id))
        .map((q) => q.question_id),
      attachmentIds: answerAttachmentIds(merged),
      attachments,
      ...(goOn ? { writerChoice: "write_now" as const } : {}),
    });
  }, [
    phase,
    waitingForUploads,
    askingAboutFailed,
    items,
    answers,
    drafts,
    isWriter,
    writeNow,
    files,
    onSubmit,
    onClose,
  ]);

  const backToAsking = useCallback(() => {
    // To the first question holding a failed file, so the user can fix it.
    const firstFailed = files.find((f) => f.status === "failed");
    const at = firstFailed
      ? items.findIndex((q) => q.question_id === firstFailed.questionId)
      : total - 1;
    setDirection("back");
    setIndex(at >= 0 ? at : total - 1);
    setWriteNow(false);
    setPhase("asking");
  }, [files, items, total]);

  // ── Keys inside the sheet ────────────────────────────────────────────────
  const handleSheetKeyDown = useCallback(
    (e: KeyboardEvent<HTMLElement>) => {
      if (phase !== "asking" || !question) return;
      if (e.metaKey || e.ctrlKey || e.altKey || isTypingTarget(e.target)) return;
      // The number on the box is also its key.
      const n = Number(e.key);
      if (Number.isInteger(n) && n >= 1 && n <= question.options.length) {
        e.preventDefault();
        (isWriter ? toggleChoice : pickChoice)(question.options[n - 1].label);
      }
    },
    [phase, question, isWriter, toggleChoice, pickChoice],
  );

  const handleDraftChange = useCallback(
    (e: ChangeEvent<HTMLTextAreaElement>) => {
      const value = e.target.value;
      setDrafts((d) => ({ ...d, [questionId]: value }));
      setSheetError(null);
    },
    [questionId],
  );

  const handleDraftKeyDown = useCallback(
    (e: KeyboardEvent<HTMLTextAreaElement>) => {
      if (isCoarsePointer) return;
      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
        e.preventDefault();
        submitTyped();
      }
    },
    [isCoarsePointer, submitTyped],
  );

  // iOS does not resize the layout for the keyboard: keep the field above it.
  const handleDraftFocus = useCallback(() => {
    requestAnimationFrame(() => {
      textareaRef.current?.scrollIntoView({ block: "nearest" });
    });
  }, []);

  const handleFilesPicked = useCallback(
    (e: ChangeEvent<HTMLInputElement>) => {
      const picked = Array.from(e.target.files ?? []);
      e.target.value = "";
      if (picked.length > 0 && questionId) addUploads(questionId, picked);
    },
    [questionId, addUploads],
  );

  if (!question) return null;

  const named = isWriter || nameSearch;
  const isCritical = question.priority === 3 && !isWriter;
  const showCounter = total > 1;
  const showMeta = phase === "asking" && !isWriter && (showCounter || isCritical);
  const canStepBack = index > 0;
  const canStepForward = index < maxVisited;
  const hasTyped = draft.trim().length > 0;
  const canMoveOn = hasTyped || (isDocument && questionFiles.length > 0);
  const moveOnLabel = isLast ? FOLLOW_UP_COPY.send : FOLLOW_UP_COPY.next;
  const error = sheetError ?? uploadError;

  return (
    <div
      dir="rtl"
      lang="ar"
      className={cn("bg-background px-3 pt-2 sm:px-4", SHEET_SAFE_AREA, className)}
    >
      <section
        ref={containerRef}
        role="dialog"
        aria-modal="false"
        aria-labelledby={titleId}
        aria-describedby={showMeta && showCounter ? counterId : undefined}
        tabIndex={-1}
        data-follow-up-sheet=""
        data-testid="follow-up-sheet"
        onKeyDown={handleSheetKeyDown}
        className={cn(
          "relative mx-auto flex w-full max-w-3xl flex-col overflow-hidden",
          named ? "max-h-[min(470px,62dvh)]" : "max-h-[min(26rem,calc(100dvh-10rem))]",
          "rounded-2xl border bg-card text-card-foreground shadow-md outline-none",
          "animate-follow-up-sheet-in motion-reduce:animate-none",
        )}
      >
        {named && (
          <SheetHeader
            byWriter={isWriter || question.asked_by === "writer"}
            request={writerRequest}
            closable={!writerWaits}
            step={
              isWriter && showCounter && phase === "asking"
                ? { index, total, onBack: goBack, counterId, backLabel: COPY.previous }
                : null
            }
          />
        )}
        {!writerWaits && (
        <button
          type="button"
          onClick={closeSheet}
          aria-label={FOLLOW_UP_COPY.close}
          title={FOLLOW_UP_COPY.close}
          className={cn(
            "absolute end-2 top-2 z-10 flex h-8 w-8 items-center justify-center rounded-full",
            "text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
        )}

        {phase === "finishing" ? (
          <FinishingView
            titleId={titleId}
            uploading={uploading}
            failed={askingAboutFailed ? failed : []}
            onSendWithout={() => setIgnoreFailed(true)}
            onBack={backToAsking}
          />
        ) : (
          <>
            {/* Question + its choices: the part that scrolls when it is long. */}
            <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-3 sm:px-5 sm:pt-3.5">
              {showMeta && (
                <div className="mb-1 flex min-h-6 flex-wrap items-center gap-2 pe-8">
                  {showCounter && (
                    <span
                      id={counterId}
                      className="text-xs font-medium tabular-nums text-muted-foreground"
                    >
                      {FOLLOW_UP_COPY.counter(index + 1, total)}
                    </span>
                  )}
                  {(canStepBack || canStepForward) && (
                    <span className="flex items-center">
                      <StepButton
                        label={COPY.previous}
                        disabled={!canStepBack}
                        onClick={goBack}
                      >
                        {/* RTL: «back» points right. */}
                        <ChevronRight className="h-4 w-4" aria-hidden="true" />
                      </StepButton>
                      <StepButton
                        label={COPY.nextQuestion}
                        disabled={!canStepForward}
                        onClick={goForward}
                      >
                        <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                      </StepButton>
                    </span>
                  )}
                  {isCritical && (
                    <span className="rounded-full bg-warning px-2 py-px text-[11px] font-bold text-warning-fg">
                      {FOLLOW_UP_COPY.critical}
                    </span>
                  )}
                </div>
              )}

              {/* The live region stays; only what is inside it changes, so a
                  screen reader hears each new question. */}
              <div aria-live="polite">
              <div
                key={questionId}
                className={cn(
                  "animate-in fade-in duration-200 motion-reduce:animate-none",
                  direction === "forward"
                    ? "slide-in-from-left-3"
                    : "slide-in-from-right-3",
                )}
              >
                {isWriter && question.asked_by === "search" && (
                  <p className="mb-1 flex w-fit items-center gap-1.5 rounded-full bg-brand-soft px-2.5 py-0.5 text-xs font-semibold text-brand-soft-fg">
                    <MessageCircleQuestion className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                    {WRITER_QUESTIONS_COPY.reused}
                  </p>
                )}
                <h2
                  id={titleId}
                  className={cn(
                    "text-base font-semibold leading-7 text-foreground [text-wrap:pretty]",
                    !showMeta && !named && "pe-8",
                  )}
                >
                  {question.text}
                </h2>

                {isWriter && question.multi && (
                  <p className="text-xs text-muted-foreground">{WRITER_QUESTIONS_COPY.multi}</p>
                )}

                {hasChoices && (
                  <ol className="mt-1.5 divide-y divide-border/70" aria-label={COPY.choices}>
                    {question.options.map((option, i) => {
                      const selected = selectedChoices.includes(option.label);
                      const box = isWriter && question.multi;
                      return (
                        <li key={option.label}>
                          <button
                            type="button"
                            onClick={() => (isWriter ? toggleChoice : pickChoice)(option.label)}
                            aria-pressed={selected}
                            aria-keyshortcuts={String(i + 1)}
                            data-testid="follow-up-choice"
                            className={cn(
                              "group -mx-2 flex w-[calc(100%+1rem)] items-center gap-2.5 rounded-lg px-2 py-1.5 text-start",
                              // Hover only where there is a pointer to hover
                              // with: on touch it would stick to whichever
                              // row sits under the last tap.
                              "transition-colors active:bg-accent [@media(hover:hover)]:hover:bg-accent/70",
                              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                            )}
                          >
                            <span
                              aria-hidden="true"
                              className={cn(
                                "flex h-6 w-6 shrink-0 items-center justify-center rounded-md",
                                "text-xs font-semibold tabular-nums transition-colors",
                                selected
                                  ? "bg-primary text-primary-foreground"
                                  : box
                                    ? "border-[1.5px] border-border-strong"
                                    : "bg-muted text-muted-foreground [@media(hover:hover)]:group-hover:bg-surface-3 [@media(hover:hover)]:group-hover:text-foreground",
                              )}
                            >
                              {isWriter && selected ? (
                                <Check className="h-3.5 w-3.5" strokeWidth={3} />
                              ) : box ? null : (
                                i + 1
                              )}
                            </span>
                            <span className="min-w-0 flex-1">
                              <span className="block text-sm font-bold leading-6 text-foreground">
                                {option.label}
                              </span>
                              {option.description && (
                                <span className="block text-xs leading-5 text-muted-foreground">
                                  {option.description}
                                </span>
                              )}
                            </span>
                          </button>
                        </li>
                      );
                    })}
                  </ol>
                )}

                {isDocument && (
                  <div className="mt-2 pb-2">
                    {question.document && (
                      <p className="mb-2 flex items-center gap-1.5 text-sm text-muted-foreground">
                        <FileText className="h-4 w-4 shrink-0" aria-hidden="true" />
                        <span>
                          {COPY.requestedDocument}{" "}
                          <span className="font-semibold text-foreground">
                            {question.document}
                          </span>
                        </span>
                      </p>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        ref={fileInputRef}
                        type="file"
                        multiple
                        accept={ATTACHMENT_INPUT_ACCEPT}
                        className="hidden"
                        onChange={handleFilesPicked}
                      />
                      <button
                        type="button"
                        onClick={() => fileInputRef.current?.click()}
                        data-testid="follow-up-attach"
                        className={ATTACH_BUTTON}
                      >
                        <Paperclip className="h-4 w-4 shrink-0" aria-hidden="true" />
                        {FOLLOW_UP_COPY.attach}
                      </button>
                      {filesEnabled && (
                        <DropdownMenu dir="rtl">
                          <DropdownMenuTrigger asChild>
                            <button type="button" className={ATTACH_BUTTON}>
                              <FolderOpen className="h-4 w-4 shrink-0" aria-hidden="true" />
                              {FOLLOW_UP_COPY.fromMyFiles}
                            </button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent side="top" align="start" className="w-72">
                            <DropdownMenuLabel className="flex items-center gap-1.5 text-xs font-normal text-muted-foreground">
                              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                              {COPY.myFilesHeading}
                            </DropdownMenuLabel>
                            <MyFilesMenuList
                              onPick={(pick) => addLibraryPicks(questionId, [pick])}
                            />
                          </DropdownMenuContent>
                        </DropdownMenu>
                      )}
                    </div>
                    <FileChips files={questionFiles} onRemove={removeFile} className="mt-2" />
                  </div>
                )}
              </div>
              </div>
            </div>

            {/* «أخرى» + «تخطي» — always in reach, whatever scrolls above. */}
            <div className="shrink-0 px-4 pb-3 sm:px-5">
              <div
                className={cn(
                  "group/other flex items-end gap-2 pt-2",
                  (hasChoices || isDocument) && "border-t border-border/70",
                  !hasChoices && !isDocument && "mt-1",
                )}
              >
                <span
                  aria-hidden="true"
                  className={cn(
                    "mb-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-md transition-colors",
                    "bg-muted text-muted-foreground",
                    "group-focus-within/other:bg-brand-soft group-focus-within/other:text-brand-soft-fg",
                  )}
                >
                  <Pencil className="h-3 w-3" />
                </span>
                <TextareaAutosize
                  ref={textareaRef}
                  dir="rtl"
                  lang="ar"
                  value={draft}
                  onChange={handleDraftChange}
                  onKeyDown={handleDraftKeyDown}
                  onFocus={handleDraftFocus}
                  placeholder={
                    !hasChoices
                      ? FOLLOW_UP_COPY.otherPlaceholder
                      : isWriter
                        ? WRITER_QUESTIONS_COPY.own
                        : FOLLOW_UP_COPY.other
                  }
                  aria-label={COPY.otherLabel}
                  maxLength={isWriter ? MAX_WRITER_ANSWER_CHARS : MAX_ANSWER_CHARS}
                  minRows={1}
                  maxRows={4}
                  enterKeyHint={isLast ? "send" : "next"}
                  data-testid="follow-up-other"
                  className={cn(
                    "min-w-0 flex-1 resize-none bg-transparent py-1 text-base leading-6 text-foreground sm:text-sm",
                    "placeholder:text-muted-foreground focus:outline-none",
                  )}
                />
                {canMoveOn &&
                  !isWriter &&
                  (isDocument ? (
                    <button
                      type="button"
                      onClick={submitTyped}
                      data-testid="follow-up-next"
                      className={cn(
                        "h-8 shrink-0 rounded-full bg-primary px-3.5 text-sm font-bold text-primary-foreground",
                        "transition-colors hover:bg-primary-hover",
                        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
                      )}
                    >
                      {moveOnLabel}
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={submitTyped}
                      aria-label={moveOnLabel}
                      title={moveOnLabel}
                      data-testid="follow-up-next"
                      className={cn(
                        "flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground",
                        "transition-colors hover:bg-primary-hover",
                        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
                      )}
                    >
                      <ArrowUp className="h-4 w-4" aria-hidden="true" />
                    </button>
                  ))}
                {!isWriter && (
                <button
                  type="button"
                  onClick={skip}
                  data-testid="follow-up-skip"
                  className={cn(
                    "h-8 shrink-0 rounded-full border border-border-strong px-3.5 text-sm font-bold text-foreground",
                    "transition-colors hover:bg-accent",
                    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  )}
                >
                  {FOLLOW_UP_COPY.skip}
                </button>
                )}
              </div>
              {writerRequest && (
                <div className="flex flex-wrap items-center gap-2 pt-2">
                  <WriterClock request={writerRequest} onOver={handleWaitOver} />
                  <button
                    type="button"
                    onClick={writeDirectly}
                    data-testid="writer-write-now"
                    className={cn(
                      WRITER_BUTTON,
                      "border border-border-strong text-foreground hover:bg-accent",
                    )}
                  >
                    {WRITER_QUESTIONS_COPY.writeNow}
                  </button>
                  <button
                    type="button"
                    onClick={submitTyped}
                    data-testid="follow-up-next"
                    className={cn(WRITER_BUTTON, "bg-primary text-primary-foreground hover:bg-primary-hover")}
                  >
                    {isLast ? WRITER_QUESTIONS_COPY.send : FOLLOW_UP_COPY.next}
                  </button>
                </div>
              )}
              {error && (
                <p role="alert" className="mt-2 text-xs text-destructive">
                  {error}
                </p>
              )}
            </div>
          </>
        )}
      </section>
    </div>
  );
}

const WRITER_BUTTON = cn(
  "h-8 whitespace-nowrap rounded-full px-3.5 text-sm font-semibold transition-colors max-md:h-10 max-md:flex-1",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
);

const ATTACH_BUTTON = cn(
  "inline-flex h-8 items-center gap-1.5 rounded-lg border bg-background px-3 text-sm font-semibold text-foreground",
  "transition-colors hover:bg-accent",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
);

/** A small chevron beside «1 من n». */
function StepButton({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className={cn(
        "flex h-6 w-6 items-center justify-center rounded-md text-muted-foreground transition-colors",
        "hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-35",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
      )}
    >
      {children}
    </button>
  );
}

/** The files of a document question: name, progress, and a way to drop each. */
function FileChips({
  files,
  onRemove,
  className,
}: {
  files: FollowUpFile[];
  onRemove?: (id: string) => void;
  className?: string;
}) {
  if (files.length === 0) return null;
  return (
    <ul className={cn("flex flex-wrap gap-2", className)}>
      {files.map((file) => {
        const isUploading = file.status === "uploading";
        const isFailed = file.status === "failed";
        const pct = Math.round((file.progress || 0) * 100);
        return (
          <li
            key={file.id}
            data-testid="follow-up-file"
            data-status={file.status}
            className={cn(
              "relative flex max-w-full items-center gap-2 overflow-hidden rounded-lg border bg-muted/50 py-1.5 ps-2.5 text-sm",
              onRemove ? "pe-1" : "pe-2.5",
              isFailed && "border-destructive/40",
            )}
          >
            {isUploading ? (
              <Loader2
                className="h-4 w-4 shrink-0 animate-spin text-muted-foreground"
                aria-hidden="true"
              />
            ) : isFailed ? (
              <AlertCircle className="h-4 w-4 shrink-0 text-destructive" aria-hidden="true" />
            ) : (
              <Check className="h-4 w-4 shrink-0 text-success-fg" aria-hidden="true" />
            )}
            <span className="min-w-0 max-w-[13rem] truncate text-foreground" title={file.name}>
              {file.name}
            </span>
            {isUploading && (
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
                {file.fromLibrary ? COPY.attaching : `${pct}%`}
              </span>
            )}
            {isFailed && (
              <span
                className="shrink-0 text-xs text-destructive"
                title={file.error ?? undefined}
              >
                {COPY.uploadFailed}
              </span>
            )}
            {onRemove && (
              <button
                type="button"
                onClick={() => onRemove(file.id)}
                aria-label={`${isUploading ? COPY.cancelUpload : COPY.removeFile}: ${file.name}`}
                className={cn(
                  "flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted-foreground",
                  "transition-colors hover:bg-accent hover:text-foreground",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                )}
              >
                <X className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            )}
            {isUploading && !file.fromLibrary && (
              <span
                aria-hidden="true"
                className="absolute inset-x-0 bottom-0 h-0.5 bg-border/60"
              >
                <span
                  className="block h-full bg-primary transition-[width] duration-200"
                  style={{ width: `${pct}%` }}
                />
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/** After the last question: uploads still running, a failed one, or the send. */
function FinishingView({
  titleId,
  uploading,
  failed,
  onSendWithout,
  onBack,
}: {
  titleId: string;
  uploading: FollowUpFile[];
  /** Non-empty only while the user must decide what to do about them. */
  failed: FollowUpFile[];
  onSendWithout: () => void;
  onBack: () => void;
}) {
  const askFailed = failed.length > 0;
  const isUploading = uploading.length > 0;
  const title = askFailed
    ? COPY.failedTitle
    : isUploading
      ? COPY.uploadingTitle
      : COPY.sendingTitle;

  return (
    <div className="px-4 py-3.5 sm:px-5 sm:py-4" data-testid="follow-up-finishing">
      <div role="status" aria-live="polite" className="flex items-center gap-2 pe-8">
        {askFailed ? (
          <AlertCircle className="h-4 w-4 shrink-0 text-destructive" aria-hidden="true" />
        ) : (
          <Loader2 className="h-4 w-4 shrink-0 animate-spin text-primary" aria-hidden="true" />
        )}
        <h2 id={titleId} className="text-base font-semibold leading-7 text-foreground">
          {title}
        </h2>
      </div>

      {(askFailed || isUploading) && (
        <p className="mt-1 text-sm leading-6 text-muted-foreground">
          {askFailed ? COPY.failedHint : COPY.uploadingHint}
        </p>
      )}

      <FileChips files={askFailed ? failed : uploading} className="mt-2" />

      {(askFailed || isUploading) && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {askFailed && (
            <button
              type="button"
              onClick={onSendWithout}
              className={cn(
                "h-8 rounded-full bg-primary px-3.5 text-sm font-bold text-primary-foreground",
                "transition-colors hover:bg-primary-hover",
                "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-card",
              )}
            >
              {COPY.sendWithout}
            </button>
          )}
          <button
            type="button"
            onClick={onBack}
            className={cn(
              "h-8 rounded-full border border-border-strong px-3.5 text-sm font-bold text-foreground",
              "transition-colors hover:bg-accent",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            {COPY.back}
          </button>
        </div>
      )}
    </div>
  );
}
