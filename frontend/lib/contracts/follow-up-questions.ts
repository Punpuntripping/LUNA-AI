/**
 * «أسئلة المتابعة» — the follow-up questions sheet under a deep-search reply
 * (.claude/plans/search_assessor_threads.md §15).
 *
 * The search assessor reads every deep-search report and drafts what the user
 * must still tell us. The kept questions (priority 3 «حاسم» and 2 «مهم» only)
 * reach the client two ways:
 *
 * - live: the `follow_up_questions` SSE event, after the reply's tokens and
 *   before `next_steps` / `done` → the sheet slides up on its own;
 *   or `follow_up_questions_pending` when they were not ready in time → poll
 *   `GET /conversations/{id}/questions?message_id=…` every
 *   {@link FOLLOW_UP_POLL_MS} for up to {@link FOLLOW_UP_POLL_MAX_MS};
 * - on load: `GET /conversations/{id}/questions` (status open + pending) →
 *   the line under each asking reply and the «الأسئلة المعلقة (n)» pill.
 *   Never auto-opens on load.
 *
 * Answering sends ONE ordinary user message: `content` = {@link buildFollowUpReply}
 * («السؤال من ريحان: …» / «الجواب من المستخدم: …» per answered question),
 * `question_answers` = the answers, `skipped_question_ids` = the skipped ones,
 * `attachment_ids` = the files attached to document questions. The backend marks
 * the rows; every other still-open question of the conversation becomes pending.
 *
 * Pure TypeScript — shared by web (`@/lib/contracts`) and mobile (`@contracts`).
 */

import { isZodLikeObject, trimmedNonEmpty } from "./next-steps";

/** `fact` — a fact only the user knows (text answer only).
 *  `ocr` — a word / number the extraction could not read.
 *  `fork` — the answer decides between two or three paths (choices).
 *  `priority` — which open point to pursue first (choices).
 *  `document` — a paper the user holds: attach it (📎). */
export type FollowUpQuestionKind = "fact" | "ocr" | "fork" | "priority" | "document";

/** `open` — just asked, not acted on. `pending` — skipped, or the user moved on
 *  (shows in «الأسئلة المعلقة»). `answered` — sent. `closed` — a later search
 *  found the answer. */
export type FollowUpQuestionStatus = "open" | "pending" | "answered" | "closed";

/** 3 = «حاسم» (tagged), 2 = «مهم» (no tag). 1 «تكميلي» is never sent. */
export type FollowUpPriority = 2 | 3;

export interface FollowUpChoice {
  /** The choice itself — short, bold in the sheet. */
  label: string;
  /** One grey line under it: what this answer changes. May be "". */
  description: string;
}

export interface FollowUpQuestion {
  question_id: string;
  /** The assistant reply that asked it (the line sits under that reply). */
  message_id: string | null;
  text: string;
  kind: FollowUpQuestionKind;
  priority: FollowUpPriority;
  /** 0–3 model choices. Always [] for `fact` and `document`. The client adds
   *  «أخرى» and «تخطي» itself — never part of this list. */
  options: FollowUpChoice[];
  /** The paper asked for (kind `document` only), e.g. «صك الحكم». "" otherwise. */
  document: string;
  /** Order under its reply (1-based). */
  seq: number;
  status: FollowUpQuestionStatus;
  created_at?: string;
}

/** One answer, as sent on `SendMessagePayload.question_answers`. */
export interface FollowUpAnswer {
  question_id: string;
  /** The picked choice's label. */
  choice?: string | null;
  /** «أخرى» free text (or the text answer of a fact question). */
  text?: string | null;
  /** Files attached to a document question (also listed in `attachment_ids`). */
  document_ids?: string[];
  /** Display names of those files — only used to build the reply text
   *  ({@link buildFollowUpReply}), never sent. */
  document_names?: string[];
}

// ── SSE ────────────────────────────────────────────────────────────────────

/** `event: follow_up_questions` — the reply's questions, ready now. */
export interface SSEFollowUpQuestions {
  message_id: string;
  questions: FollowUpQuestion[];
}

/** `event: follow_up_questions_pending` — the questions are still being drafted;
 *  poll `GET …/questions?message_id=` and open the sheet when they land, unless
 *  the user has sent another message meanwhile. */
export interface SSEFollowUpQuestionsPending {
  message_id: string;
}

// ── REST ───────────────────────────────────────────────────────────────────

/** `GET /api/v1/conversations/{id}/questions?status=open,pending[&message_id=]` */
export interface FollowUpQuestionsResponse {
  questions: FollowUpQuestion[];
}

/** `PATCH /api/v1/conversations/{id}/questions` — «تخطي» without sending anything
 *  (e.g. ✕ after skipping all). Only `open` → `pending`. */
export interface UpdateFollowUpQuestionsRequest {
  question_ids: string[];
  status: "pending";
}

export interface UpdateFollowUpQuestionsResponse {
  updated: number;
}

// ── Constants ──────────────────────────────────────────────────────────────

/** Declared on every send by a client that shows the sheet
 *  (`SendMessagePayload.client_features`). Without it the responder keeps
 *  asking its own question in the bubble (old app builds). */
export const FOLLOW_UP_SHEET_FEATURE = "follow_up_sheet";

export const FOLLOW_UP_POLL_MS = 3_000;
export const FOLLOW_UP_POLL_MAX_MS = 120_000;
export const FOLLOW_UP_MAX_OPTIONS = 3;

/** The two labels of one answered question in the sent message
 *  ({@link buildFollowUpReply}): who asked and who answered, so every agent
 *  reading the conversation sees it without a special rule. Messages sent
 *  before them (and old app builds) carry «س: …» / «ج: …» instead — the agents'
 *  prompts explain both forms. */
export const FOLLOW_UP_QUESTION_LABEL = "السؤال من ريحان:";
export const FOLLOW_UP_ANSWER_LABEL = "الجواب من المستخدم:";
/** Between two question/answer blocks of the message. */
export const FOLLOW_UP_REPLY_SEPARATOR = "\n\n";

/**
 * One block of the message: «السؤال من ريحان: <question>» then
 * «الجواب من المستخدم: <answer>» on the next line. With `answer` = "" it is the
 * frame alone — what a length budget sets aside for one question (the app's
 * `answerTextLimit` measures it here, so it cannot drift from the text sent;
 * the web checks the built message itself).
 */
export function followUpReplyBlock(question: string, answer: string): string {
  return `${FOLLOW_UP_QUESTION_LABEL} ${question}\n${FOLLOW_UP_ANSWER_LABEL} ${answer}`;
}

export const FOLLOW_UP_COPY = {
  /** The line under the asking reply (reopens the sheet). */
  line: "أسئلة متابعة نحتاج نعرفها قبل ما تكمل الإجابة",
  /** The pill above the composer. */
  pendingPill: (n: number) => `الأسئلة المعلقة (${n})`,
  /** «1 من 3» in the sheet header. */
  counter: (i: number, n: number) => `${i} من ${n}`,
  other: "أخرى",
  otherPlaceholder: "اكتب إجابتك",
  skip: "تخطي",
  next: "التالي",
  send: "إرسال",
  attach: "إرفاق ملف",
  fromMyFiles: "من ملفاتي",
  critical: "حاسم",
  close: "إغلاق",
} as const;

// ── Parsing ────────────────────────────────────────────────────────────────

const KINDS: readonly string[] = ["fact", "ocr", "fork", "priority", "document"];
const STATUSES: readonly string[] = ["open", "pending", "answered", "closed"];
const NO_CHOICE_KINDS: readonly string[] = ["fact", "document"];

function parseChoice(item: unknown): FollowUpChoice | null {
  if (typeof item === "string") {
    const label = trimmedNonEmpty(item);
    return label === null ? null : { label, description: "" };
  }
  if (!isZodLikeObject(item)) return null;
  const label = trimmedNonEmpty(item.label);
  if (label === null) return null;
  const description = typeof item.description === "string" ? item.description.trim() : "";
  return { label, description };
}

function parseQuestion(item: unknown, index: number): FollowUpQuestion | null {
  if (!isZodLikeObject(item)) return null;
  const question_id = trimmedNonEmpty(item.question_id);
  const text = trimmedNonEmpty(item.text);
  if (question_id === null || text === null) return null;
  const kind = (typeof item.kind === "string" && KINDS.includes(item.kind) ? item.kind : "fact") as FollowUpQuestionKind;
  const priority: FollowUpPriority = Number(item.priority) === 3 ? 3 : 2;
  const status = (
    typeof item.status === "string" && STATUSES.includes(item.status) ? item.status : "open"
  ) as FollowUpQuestionStatus;
  const seen = new Set<string>();
  const options: FollowUpChoice[] = [];
  if (!NO_CHOICE_KINDS.includes(kind) && Array.isArray(item.options)) {
    for (const raw of item.options) {
      const choice = parseChoice(raw);
      if (choice === null || seen.has(choice.label)) continue;
      seen.add(choice.label);
      options.push(choice);
      if (options.length >= FOLLOW_UP_MAX_OPTIONS) break;
    }
  }
  const seqRaw = Number(item.seq);
  return {
    question_id,
    message_id: trimmedNonEmpty(item.message_id),
    text,
    kind,
    priority,
    options,
    document: kind === "document" && typeof item.document === "string" ? item.document.trim() : "",
    seq: Number.isFinite(seqRaw) && seqRaw > 0 ? seqRaw : index + 1,
    status,
    ...(typeof item.created_at === "string" ? { created_at: item.created_at } : {}),
  };
}

/**
 * Validate the `questions` of the SSE event or the GET response. Malformed rows
 * are DROPPED (they come from an LLM via the backend — never worth breaking a
 * render); duplicates by `question_id` keep the first. Sorted «حاسم» first,
 * then by reply, then `seq`.
 */
export function parseFollowUpQuestions(raw: unknown): FollowUpQuestion[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: FollowUpQuestion[] = [];
  raw.forEach((item, i) => {
    const q = parseQuestion(item, i);
    if (q === null || seen.has(q.question_id)) return;
    seen.add(q.question_id);
    out.push(q);
  });
  return sortFollowUpQuestions(out);
}

/** «حاسم» first; then oldest reply first (created_at), then `seq`. Stable. */
export function sortFollowUpQuestions(questions: FollowUpQuestion[]): FollowUpQuestion[] {
  return questions
    .map((q, i) => ({ q, i }))
    .sort((a, b) => {
      if (a.q.priority !== b.q.priority) return b.q.priority - a.q.priority;
      const ca = a.q.created_at ?? "";
      const cb = b.q.created_at ?? "";
      if (ca !== cb) return ca < cb ? -1 : 1;
      if (a.q.seq !== b.q.seq) return a.q.seq - b.q.seq;
      return a.i - b.i;
    })
    .map(({ q }) => q);
}

/** The questions the line under `messageId` reopens (open + pending). */
export function questionsForMessage(questions: FollowUpQuestion[], messageId: string): FollowUpQuestion[] {
  return questions.filter(
    (q) => q.message_id === messageId && (q.status === "open" || q.status === "pending"),
  );
}

/** The questions behind «الأسئلة المعلقة (n)». */
export function pendingFollowUpQuestions(questions: FollowUpQuestion[]): FollowUpQuestion[] {
  return questions.filter((q) => q.status === "pending");
}

/** An answer carries something to send (a choice, text or a file). */
export function isFollowUpAnswered(answer: FollowUpAnswer | undefined | null): boolean {
  if (!answer) return false;
  return Boolean(
    (answer.choice && answer.choice.trim()) ||
      (answer.text && answer.text.trim()) ||
      (answer.document_ids && answer.document_ids.length > 0),
  );
}

function answerLine(answer: FollowUpAnswer): string {
  const parts: string[] = [];
  const choice = (answer.choice ?? "").trim();
  const text = (answer.text ?? "").trim();
  if (choice) parts.push(choice);
  if (text) parts.push(text);
  const files = (answer.document_names ?? []).map((n) => n.trim()).filter(Boolean);
  if (answer.document_ids && answer.document_ids.length > 0) {
    parts.push(files.length > 0 ? `أرفقت: ${files.join("، ")}` : "أرفقت المستند");
  }
  return parts.join(" — ");
}

/**
 * The user message the sheet sends: one «السؤال من ريحان: …» /
 * «الجواب من المستخدم: …» block per answered question ({@link followUpReplyBlock}),
 * in the order given, a blank line between blocks. Unanswered entries are left
 * out (they go to `skipped_question_ids`). Returns "" when nothing was answered.
 * (The block used to be «س: …» / «ج: …»; older messages and old app builds
 * keep that form.)
 */
export function buildFollowUpReply(
  questions: FollowUpQuestion[],
  answers: Record<string, FollowUpAnswer | undefined>,
): string {
  const blocks: string[] = [];
  for (const q of questions) {
    const a = answers[q.question_id];
    if (!isFollowUpAnswered(a)) continue;
    blocks.push(followUpReplyBlock(q.text, answerLine(a as FollowUpAnswer)));
  }
  return blocks.join(FOLLOW_UP_REPLY_SEPARATOR);
}

/** `question_answers` for the send payload (drops display-only names). */
export function toQuestionAnswers(
  questions: FollowUpQuestion[],
  answers: Record<string, FollowUpAnswer | undefined>,
): FollowUpAnswer[] {
  const out: FollowUpAnswer[] = [];
  for (const q of questions) {
    const a = answers[q.question_id];
    if (!isFollowUpAnswered(a)) continue;
    const { document_names: _names, ...rest } = a as FollowUpAnswer;
    void _names;
    out.push({ ...rest, question_id: q.question_id });
  }
  return out;
}

/** Every file attached across the answers, deduplicated, for `attachment_ids`. */
export function answerAttachmentIds(answers: Record<string, FollowUpAnswer | undefined>): string[] {
  const out: string[] = [];
  for (const a of Object.values(answers)) {
    for (const id of a?.document_ids ?? []) if (!out.includes(id)) out.push(id);
  }
  return out;
}
