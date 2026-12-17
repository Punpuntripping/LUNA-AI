import {
  FOLLOW_UP_REPLY_SEPARATOR,
  answerAttachmentIds,
  buildFollowUpReply,
  followUpReplyBlock,
  isFollowUpAnswered,
  sortFollowUpQuestions,
  toQuestionAnswers,
  type FollowUpAnswer,
  type FollowUpQuestion,
} from "@contracts";

// «أسئلة المتابعة» — what the sheet does with its questions (plan
// search_assessor_threads.md §15.2). Pure: no React, no network — `npm test`
// covers it. The shapes, the Arabic copy and the question/answer text
// («السؤال من ريحان: …» / «الجواب من المستخدم: …») are the shared
// contract's (`@contracts` follow-up-questions.ts); this file only adds the
// phone's flow around them.
//
//   one question at a time → a choice / typed text / files answers it and moves
//   on, «تخطي» parks it → after the last one ONE message carries every answer
//   (`resolveFollowUpSession` → "send"), or nothing was answered and the open
//   ones are parked without a message ("park").

/** `SendMessageRequest.question_answers` takes 10 (backend requests.py): a
 *  longer «الأسئلة المعلقة» list is answered ten at a time. */
export const SHEET_MAX_QUESTIONS = 10;
/** `QuestionAnswer.document_ids` takes 10. */
export const MAX_DOCUMENTS_PER_QUESTION = 10;
/** `QuestionAnswer.choice` / `.text` limits. */
export const MAX_CHOICE_CHARS = 300;
export const MAX_ANSWER_TEXT_CHARS = 4_000;
/** The whole answer message is one user message (web + backend: 10,000). */
export const MAX_REPLY_CHARS = 10_000;
const MIN_ANSWER_TEXT_CHARS = 200;
/** Room kept for «أرفقت: …» on a document question's answer line. */
const DOCUMENT_LINE_RESERVE = 240;
const MAX_DOCUMENT_NAME_CHARS = 60;

// ── The cached list ────────────────────────────────────────────────────────

/** Live rows (the SSE event, the late poll) into the conversation's list:
 *  same id replaces, new ids join. Every row carries its own `message_id`
 *  (and `created_at`) — that one is kept; `messageId` (the reply the event or
 *  the poll is about) only stands in for a row that came without one. */
export function mergeFollowUpQuestions(
  current: readonly FollowUpQuestion[] | undefined,
  incoming: readonly FollowUpQuestion[],
  messageId: string | null,
): FollowUpQuestion[] {
  const byId = new Map<string, FollowUpQuestion>();
  for (const q of current ?? []) byId.set(q.question_id, q);
  for (const q of incoming) {
    const known = byId.get(q.question_id);
    byId.set(q.question_id, { ...known, ...q, message_id: q.message_id ?? known?.message_id ?? messageId });
  }
  return sortFollowUpQuestions([...byId.values()]);
}

/** What the server is about to do with these rows, shown at once: answered
 *  ones leave the list (it holds open + pending only), parked ones turn
 *  pending. The refetch after the send settles it. */
export function applyFollowUpStatuses(
  current: readonly FollowUpQuestion[] | undefined,
  change: { answered?: readonly string[]; pending?: readonly string[] },
): FollowUpQuestion[] | undefined {
  if (!current) return undefined;
  const answered = new Set(change.answered ?? []);
  const pending = new Set(change.pending ?? []);
  return current
    .filter((q) => !answered.has(q.question_id))
    .map((q) => (pending.has(q.question_id) && q.status === "open" ? { ...q, status: "pending" as const } : q));
}

/** The server's rule for ANY user message (§15.4 e), applied to the cached
 *  list: the questions the message answers are done, every other open one is
 *  parked in «الأسئلة المعلقة». */
export function parkAfterMessage(
  current: readonly FollowUpQuestion[] | undefined,
  answeredIds: readonly string[],
): FollowUpQuestion[] | undefined {
  return applyFollowUpStatuses(current, {
    answered: answeredIds,
    pending: (current ?? []).filter((q) => q.status === "open").map((q) => q.question_id),
  });
}

// ── One opening of the sheet ───────────────────────────────────────────────

export interface FollowUpSession {
  /** What this opening asks, in order (at most SHEET_MAX_QUESTIONS). */
  questions: FollowUpQuestion[];
  /** The question on screen; `questions.length` = past the last one. */
  index: number;
  /** The choice / typed text per question. Files are read from the upload
   *  chips when the message is built — they may still be uploading. */
  answers: Record<string, FollowUpAnswer>;
  /** «تخطي» was pressed on these. */
  skipped: string[];
}

export type FollowUpSessionAction =
  /** A numbered choice was tapped. */
  | { type: "choose"; label: string }
  /** «التالي» / «إرسال»: the typed text ("" = only files, on a document question). */
  | { type: "next"; text: string }
  | { type: "skip" };

export function startFollowUpSession(questions: readonly FollowUpQuestion[]): FollowUpSession {
  return { questions: questions.slice(0, SHEET_MAX_QUESTIONS), index: 0, answers: {}, skipped: [] };
}

export function currentFollowUpQuestion(session: FollowUpSession): FollowUpQuestion | null {
  return session.questions[session.index] ?? null;
}

export function isFollowUpSessionOver(session: FollowUpSession): boolean {
  return session.index >= session.questions.length;
}

export function followUpSessionReducer(session: FollowUpSession, action: FollowUpSessionAction): FollowUpSession {
  const question = currentFollowUpQuestion(session);
  if (!question) return session;
  const id = question.question_id;
  const index = session.index + 1;
  const skipped = session.skipped.filter((s) => s !== id);
  switch (action.type) {
    case "choose": {
      const choice = action.label.trim().slice(0, MAX_CHOICE_CHARS);
      if (!choice) return session;
      return { ...session, index, skipped, answers: { ...session.answers, [id]: { question_id: id, choice } } };
    }
    case "next": {
      const text = action.text.trim().slice(0, MAX_ANSWER_TEXT_CHARS);
      const answers = { ...session.answers };
      if (text) answers[id] = { question_id: id, text };
      else delete answers[id];
      return { ...session, index, skipped, answers };
    }
    case "skip": {
      const answers = { ...session.answers };
      delete answers[id];
      return { ...session, index, answers, skipped: [...skipped, id] };
    }
  }
}

/** A question with nothing to tap: the «أخرى» field is the answer (D25). */
export function opensWithTextField(question: FollowUpQuestion): boolean {
  return question.kind !== "document" && question.options.length === 0;
}

/**
 * How long one typed answer may be, so that every answer of this opening fits
 * the single message together: an even share of the message per question,
 * minus this question's own frame — «السؤال من ريحان: <question>» /
 * «الجواب من المستخدم: » and the blank line after it, measured by the shared
 * contract's `followUpReplyBlock` so it always matches the text sent.
 */
export function answerTextLimit(question: FollowUpQuestion, questionCount: number): number {
  const share = Math.floor(MAX_REPLY_CHARS / Math.max(1, questionCount));
  const frame =
    followUpReplyBlock(question.text, "").length +
    FOLLOW_UP_REPLY_SEPARATOR.length +
    (question.kind === "document" ? DOCUMENT_LINE_RESERVE : 0);
  return Math.max(MIN_ANSWER_TEXT_CHARS, Math.min(MAX_ANSWER_TEXT_CHARS, share - frame));
}

/** The uploaded files of one document question (completed uploads only). */
export interface FollowUpDocuments {
  ids: string[];
  names: string[];
}

/** «عقد الإيجار….pdf» — a long file name never crowds the question/answer text. */
export function clipDocumentName(name: string): string {
  const trimmed = name.trim();
  if (trimmed.length <= MAX_DOCUMENT_NAME_CHARS) return trimmed;
  const dot = trimmed.lastIndexOf(".");
  const ext = dot > 0 && trimmed.length - dot <= 6 ? trimmed.slice(dot) : "";
  return `${trimmed.slice(0, MAX_DOCUMENT_NAME_CHARS - ext.length - 1)}…${ext}`;
}

export type FollowUpOutcome =
  /** Send ONE message with these answers. */
  | {
      kind: "send";
      content: string;
      answers: FollowUpAnswer[];
      answeredIds: string[];
      /** Passed without an answer → pending. */
      skippedIds: string[];
      attachmentIds: string[];
    }
  /** Nothing was answered: park these (still `open`) without a message. */
  | { kind: "park"; questionIds: string[] }
  /** Nothing answered, nothing to park. */
  | { kind: "none" };

/**
 * What a finished opening does. `documents` = the completed uploads per
 * document question at this moment (the caller waits for the uploads first).
 *
 * A reply that would pass the message limit leaves its LAST answers out — they
 * stay as they were (the server parks what a message did not answer); the
 * typed-text limit (`answerTextLimit`) makes this a far corner.
 */
export function resolveFollowUpSession(
  session: FollowUpSession,
  documents: Readonly<Record<string, FollowUpDocuments | undefined>> = {},
  maxChars: number = MAX_REPLY_CHARS,
): FollowUpOutcome {
  const answers: Record<string, FollowUpAnswer | undefined> = {};
  for (const q of session.questions) {
    const base = session.answers[q.question_id];
    const docs = q.kind === "document" ? documents[q.question_id] : undefined;
    const ids = (docs?.ids ?? []).slice(0, MAX_DOCUMENTS_PER_QUESTION);
    const answer: FollowUpAnswer = { ...(base ?? {}), question_id: q.question_id };
    if (ids.length > 0) {
      answer.document_ids = ids;
      answer.document_names = (docs?.names ?? []).slice(0, ids.length).map(clipDocumentName);
    }
    if (isFollowUpAnswered(answer)) answers[q.question_id] = answer;
  }

  const answered = session.questions.filter((q) => answers[q.question_id] !== undefined);
  const leftOut = new Set<string>();
  let content = buildFollowUpReply(session.questions, answers);
  while (content.length > maxChars && answered.length > leftOut.size) {
    const last = answered[answered.length - 1 - leftOut.size];
    leftOut.add(last.question_id);
    delete answers[last.question_id];
    content = buildFollowUpReply(session.questions, answers);
  }

  if (!content) {
    // Every question was passed: skipped, or advanced with nothing to send.
    const questionIds = session.questions
      .filter((q) => q.status === "open" && !leftOut.has(q.question_id))
      .map((q) => q.question_id);
    return questionIds.length > 0 ? { kind: "park", questionIds } : { kind: "none" };
  }
  const sent = toQuestionAnswers(session.questions, answers);
  const answeredIds = sent.map((a) => a.question_id);
  return {
    kind: "send",
    content,
    answers: sent,
    answeredIds,
    skippedIds: session.questions
      .map((q) => q.question_id)
      .filter((id) => !answeredIds.includes(id) && !leftOut.has(id)),
    attachmentIds: answerAttachmentIds(answers),
  };
}

/** ✕ (or the sheet going away) before the end: the answers are dropped, the
 *  questions already skipped are parked; the rest stay open. */
export function dismissedParkIds(session: FollowUpSession): string[] {
  const skipped = new Set(session.skipped);
  return session.questions.filter((q) => q.status === "open" && skipped.has(q.question_id)).map((q) => q.question_id);
}
