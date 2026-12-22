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
  /** «أسئلة الكاتب» (writer_lead_drafts.md §3.5) — who first asked it. Absent on
   *  a backend without the feature: a question of the search. */
  asked_by?: "search" | "writer";
  /** Several choices can apply together («اختر ما ينطبق»). */
  multi?: boolean;
  /** The writing request that waits for this answer. Set on the writer's own
   *  questions and on a search question it asks again. */
  request_id?: string;
}

/** What the writer was asked to do when it stopped to ask. */
export type WriterRequestBefore = "summarize" | "expand" | "rewrite" | "edit" | "new_document";

/** A writing request waiting for the answers to its questions. */
export interface WriterRequest {
  request_id: string;
  before: WriterRequestBefore;
  /** ISO time the questions were asked: the wait counts from here. */
  asked_at: string;
  /** The draft it is about; null for a new document. */
  item_id: string | null;
  draft_no: number | null;
  /** In the order asked. */
  question_ids: string[];
}

/** One answer, as sent on `SendMessagePayload.question_answers`. */
export interface FollowUpAnswer {
  question_id: string;
  /** The picked choice's label. */
  choice?: string | null;
  /** Every picked label of a `multi` question (the first also in `choice`). */
  choices?: string[];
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
  /** Present when the writer asks: the request that waits for these answers. */
  writer_request?: WriterRequest | null;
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
  /** With `include=writer`, and only while the writer's questions are on for the
   *  user: the requests still waiting, the last one first. */
  writer_requests?: WriterRequest[];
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

/** Declared the same way by a client that shows «أسئلة الكاتب» with several
 *  choices, the wait and «اكتب مباشرة». Without it the writer's questions come
 *  as the reply's text. */
export const WRITER_QUESTIONS_FEATURE = "writer_questions";

/** How long the writer waits for the answers. After that nothing is written and
 *  the questions stay under «الأسئلة المعلقة». */
export const WRITER_WAIT_MS = 10 * 60_000;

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

export const WRITER_QUESTIONS_COPY = {
  title: "أسئلة الكاتب",
  /** The header of the search's own sheet, once two agents can ask. */
  searchTitle: "أسئلة المتابعة من البحث",
  /** On a search question the writer asks again. */
  reused: "سؤال من البحث لم تُجب عنه، والمستند يتوقف عليه",
  multi: "اختر ما ينطبق",
  own: "أو اكتب إجابتك",
  waiting: "الكاتب ينتظر إجاباتك",
  /** The line under the reply that asked. */
  line: "الكاتب ينتظر إجاباتك قبل أن يكتب",
  writeNow: "اكتب مباشرة",
  send: "أرسل وابدأ الكتابة",
  /** First line of the message the sheet sends. */
  replyIntro: "إجاباتي للكاتب:",
} as const;

const WRITER_BEFORE_AR: Record<WriterRequestBefore, string> = {
  summarize: "قبل التلخيص",
  expand: "قبل التوسيع",
  rewrite: "قبل إعادة الصياغة",
  edit: "قبل التعديل",
  new_document: "قبل كتابة المستند",
};

/** «قبل التلخيص، عن المسودة 1» — the line under «أسئلة الكاتب». */
export function writerRequestLine(request: WriterRequest): string {
  const before = WRITER_BEFORE_AR[request.before];
  return request.draft_no === null ? before : `${before}، عن المسودة ${request.draft_no}`;
}

/** Milliseconds left of the wait; 0 once it is over (or the time is unreadable). */
export function writerWaitLeft(request: WriterRequest, now: number): number {
  const asked = Date.parse(request.asked_at);
  if (!Number.isFinite(asked)) return 0;
  // A clock running behind the server's never shows more than the whole wait.
  return Math.min(WRITER_WAIT_MS, Math.max(0, asked + WRITER_WAIT_MS - now));
}

/** «بقي نحو 10 دقائق». */
export function writerWaitLabel(leftMs: number): string {
  if (leftMs < 60_000) return "بقي أقل من دقيقة";
  const m = Math.ceil(leftMs / 60_000);
  if (m === 1) return "بقي نحو دقيقة";
  if (m === 2) return "بقي نحو دقيقتين";
  return `بقي نحو ${m} ${m > 10 ? "دقيقة" : "دقائق"}`;
}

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
    ...(item.asked_by === "writer" || item.asked_by === "search" ? { asked_by: item.asked_by } : {}),
    ...(item.multi === true && options.length > 1 ? { multi: true } : {}),
    ...(typeof item.request_id === "string" && item.request_id ? { request_id: item.request_id } : {}),
  };
}

/** One waiting request of the SSE event or the GET response; null when malformed. */
export function parseWriterRequest(raw: unknown): WriterRequest | null {
  if (!isZodLikeObject(raw)) return null;
  const request_id = trimmedNonEmpty(raw.request_id);
  const question_ids = Array.isArray(raw.question_ids)
    ? raw.question_ids.filter((id): id is string => typeof id === "string" && id !== "")
    : [];
  if (request_id === null || question_ids.length === 0) return null;
  const draftNo = Number(raw.draft_no);
  return {
    request_id,
    before: (typeof raw.before === "string" && raw.before in WRITER_BEFORE_AR
      ? raw.before
      : "new_document") as WriterRequestBefore,
    asked_at: typeof raw.asked_at === "string" ? raw.asked_at : "",
    item_id: trimmedNonEmpty(raw.item_id),
    draft_no: Number.isInteger(draftNo) && draftNo > 0 ? draftNo : null,
    question_ids,
  };
}

/** The `writer_requests` of the GET response. null when the key is absent: the
 *  writer's questions are off for this user. */
export function parseWriterRequests(raw: unknown): WriterRequest[] | null {
  if (!Array.isArray(raw)) return null;
  return raw.flatMap((r) => parseWriterRequest(r) ?? []);
}

/** The request a sheet on `questionIds` answers; undefined for a search's sheet. */
export function writerRequestOf(
  requests: readonly WriterRequest[],
  questionIds: readonly string[],
): WriterRequest | undefined {
  if (questionIds.length === 0) return undefined;
  return requests.find((r) => questionIds.every((id) => r.question_ids.includes(id)));
}

/**
 * What a tap on «الأسئلة المعلقة» opens: the last writing request's questions if
 * any are waiting, else the search's. One owner per sheet, so its header always
 * says who asks.
 */
export function pendingSheetIds(
  questions: readonly FollowUpQuestion[],
  requests: readonly WriterRequest[],
): string[] {
  const pending = questions.filter((q) => q.status === "pending").map((q) => q.question_id);
  for (const r of requests) {
    const own = r.question_ids.filter((id) => pending.includes(id));
    if (own.length > 0) return own;
  }
  return pending;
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

function answerLine(answer: FollowUpAnswer, separator = " — "): string {
  const parts: string[] = [];
  const choice = (answer.choice ?? "").trim();
  const text = (answer.text ?? "").trim();
  if (answer.choices && answer.choices.length > 0) parts.push(...answer.choices);
  else if (choice) parts.push(choice);
  if (text) parts.push(text);
  const files = (answer.document_names ?? []).map((n) => n.trim()).filter(Boolean);
  if (answer.document_ids && answer.document_ids.length > 0) {
    parts.push(files.length > 0 ? `أرفقت: ${files.join("، ")}` : "أرفقت المستند");
  }
  return parts.join(separator);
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

/**
 * The user message the writer's sheet sends: «إجاباتي للكاتب:», then each answered
 * question with its answer under it. "" when nothing was answered.
 */
export function buildWriterReply(
  questions: FollowUpQuestion[],
  answers: Record<string, FollowUpAnswer | undefined>,
): string {
  const blocks = questions.flatMap((q) => {
    const a = answers[q.question_id];
    return isFollowUpAnswered(a) ? [`${q.text}\n${answerLine(a as FollowUpAnswer, "، ")}`] : [];
  });
  return blocks.length === 0
    ? ""
    : `${WRITER_QUESTIONS_COPY.replyIntro}\n${blocks.join(FOLLOW_UP_REPLY_SEPARATOR)}`;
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
