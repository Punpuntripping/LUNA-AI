import { useEffect, useRef } from "react";
import {
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { ApiClientError, followUpQuestionsApi } from "@/lib/api";
import { useChatStore } from "@/stores/chat-store";
import {
  FOLLOW_UP_POLL_MAX_MS,
  FOLLOW_UP_POLL_MS,
  parseFollowUpQuestions,
  parseWriterRequest,
  parseWriterRequests,
  sortFollowUpQuestions,
  type FollowUpQuestion,
  type WriterRequest,
} from "@/lib/contracts/follow-up-questions";

/**
 * «أسئلة المتابعة» server state (.claude/plans/search_assessor_threads.md §15).
 *
 * One query per conversation holds its open + pending questions, already
 * parsed (`parseFollowUpQuestions`). Three things write to that cache:
 *
 * - the GET (on load, after every send, on the late reply's slow refetch);
 * - the live `follow_up_questions` SSE event (`receiveLiveFollowUpQuestions`),
 *   which also opens the sheet;
 * - the late path's poll (`startFollowUpPoll`), which does the same once the
 *   rows land — or only stores them, when the user has sent another message
 *   meanwhile (`quietFollowUpPolls`).
 *
 * Which sheet is open is NOT here: it is session state in the chat store
 * (`followUpSheetByConversation`), which is what keeps a reload from ever
 * auto-opening one.
 */
export const followUpKeys = {
  all: ["follow-up-questions"] as const,
  list: (conversationId: string) => [...followUpKeys.all, conversationId] as const,
  /** «أسئلة الكاتب»: the writing requests waiting for answers (null = feature
   *  off for this user). Filled by the same GET and by the live event. */
  writer: (conversationId: string) => ["writer-requests", conversationId] as const,
};

/**
 * Most questions one sheet walks through. The send carries at most 10 answers
 * (`SendMessageRequest.question_answers`), so a long «الأسئلة المعلقة» list is
 * answered 10 at a time, «حاسم» and oldest first; the rest stay in the pill.
 */
export const FOLLOW_UP_SHEET_MAX_QUESTIONS = 10;

/** Stable empty list, so `data ?? EMPTY` never changes identity between renders. */
const EMPTY: FollowUpQuestion[] = [];

/**
 * GET the conversation's open + pending questions, validated. A backend
 * without the route (or with the feature off for this user) answers 404 —
 * read as "no questions", never as an error the chat has to show.
 */
async function fetchFollowUpQuestions(
  qc: QueryClient,
  conversationId: string,
): Promise<FollowUpQuestion[]> {
  try {
    const res = await followUpQuestionsApi.list(conversationId);
    qc.setQueryData(
      followUpKeys.writer(conversationId),
      parseWriterRequests(res?.writer_requests),
    );
    return parseFollowUpQuestions(res?.questions);
  } catch (err) {
    if (err instanceof ApiClientError && err.status === 404) return [];
    throw err;
  }
}

interface UseFollowUpQuestionsOptions {
  enabled?: boolean;
  /**
   * The latest reply's id, when that reply is flagged
   * `metadata.follow_up_questions_pending` and nothing has been sent since —
   * a page (re)loaded while its questions were still being prepared. The list
   * is then refetched every FOLLOW_UP_POLL_MS until the reply's questions show
   * up, for at most FOLLOW_UP_POLL_MAX_MS, so the line appears under it —
   * WITHOUT opening the sheet (auto-open is for a live arrival only).
   *
   * The window is counted from when this wait STARTS (the mount that first
   * sees the flagged reply), never from the reply's `created_at`: that stamp
   * is the placeholder row inserted at send time, and a deep search is older
   * than the whole window by the time it finishes.
   *
   * Stands down while the live poll (`startFollowUpPoll`) is on the same job.
   */
  awaitReplyId?: string | null;
}

export function useFollowUpQuestions(
  conversationId: string | null | undefined,
  options: UseFollowUpQuestionsOptions = {},
) {
  const qc = useQueryClient();
  const awaitMessageId = options.awaitReplyId ?? null;
  // When the wait for `awaitMessageId` began. Declared before `useQuery` so
  // this effect has run by the time the query's own effect reads the interval.
  const awaitStartedAtRef = useRef<number | null>(null);
  useEffect(() => {
    awaitStartedAtRef.current = awaitMessageId ? Date.now() : null;
  }, [awaitMessageId]);

  const query = useQuery({
    queryKey: followUpKeys.list(conversationId ?? ""),
    queryFn: () => fetchFollowUpQuestions(qc, conversationId as string),
    enabled: !!conversationId && (options.enabled ?? true),
    refetchInterval: (q) => {
      if (!conversationId || !awaitMessageId) return false;
      const startedAt = awaitStartedAtRef.current;
      if (startedAt === null) return false;
      if (Date.now() - startedAt > FOLLOW_UP_POLL_MAX_MS) return false;
      if (isFollowUpPollActive(conversationId)) return false;
      const rows = q.state.data ?? EMPTY;
      if (rows.some((row) => row.message_id === awaitMessageId)) return false;
      return FOLLOW_UP_POLL_MS;
    },
    // The sheet, the line and the pill are extras: one retry, then give up
    // quietly rather than hammer a struggling backend.
    retry: (failureCount, error) =>
      !(error instanceof ApiClientError && [401, 403, 404, 422].includes(error.status)) &&
      failureCount < 1,
  });
  return { ...query, questions: query.data ?? EMPTY };
}

/**
 * The writing requests waiting for answers, the last one first; null while the
 * writer's questions are off for this user. Reads the cache only — the
 * questions' own GET fills it.
 */
export function useWriterRequests(
  conversationId: string | null | undefined,
): WriterRequest[] | null {
  const { data } = useQuery<WriterRequest[] | null>({
    queryKey: followUpKeys.writer(conversationId ?? ""),
    queryFn: () => null,
    enabled: false,
  });
  return data ?? null;
}

/** Refetch the conversation's questions (after any send, after a skip). */
export function invalidateFollowUpQuestions(
  qc: QueryClient,
  conversationId: string,
): void {
  void qc.invalidateQueries({ queryKey: followUpKeys.list(conversationId) });
}

/**
 * Fold `incoming` rows into the conversation's cache: a row already there is
 * replaced (the newer copy wins), everything else is kept. A GET in flight is
 * cancelled first — it was asked before these rows existed and would otherwise
 * land on top of them.
 */
export function mergeFollowUpQuestions(
  qc: QueryClient,
  conversationId: string,
  incoming: FollowUpQuestion[],
): void {
  if (incoming.length === 0) return;
  const key = followUpKeys.list(conversationId);
  void qc.cancelQueries({ queryKey: key });
  qc.setQueryData<FollowUpQuestion[]>(key, (old) => {
    const incomingIds = new Set(incoming.map((q) => q.question_id));
    const kept = (old ?? []).filter((q) => !incomingIds.has(q.question_id));
    return sortFollowUpQuestions([...kept, ...incoming]);
  });
}

/** Rows of an event / a poll answer: validated, and tied to the reply that asked. */
function rowsForReply(raw: unknown, messageId: string | null): FollowUpQuestion[] {
  return parseFollowUpQuestions(raw).map((q) =>
    q.message_id === null && messageId ? { ...q, message_id: messageId } : q,
  );
}

/**
 * The live `follow_up_questions` SSE event: put the rows in the cache and open
 * the sheet on them. This (with the late path's poll below) is the ONLY place a
 * sheet opens without the user asking — a page load never reaches it.
 * `open: false` stores the rows without opening anything.
 * Returns how many questions were kept.
 */
export function receiveLiveFollowUpQuestions(
  qc: QueryClient,
  conversationId: string,
  messageId: string | null,
  rawQuestions: unknown,
  options: { open?: boolean; writerRequest?: unknown } = {},
): number {
  const rows = rowsForReply(rawQuestions, messageId);
  if (rows.length === 0) return 0;
  mergeFollowUpQuestions(qc, conversationId, rows);
  const request = parseWriterRequest(options.writerRequest);
  if (request) {
    qc.setQueryData<WriterRequest[] | null>(followUpKeys.writer(conversationId), (old) => [
      request,
      ...(old ?? []).filter((r) => r.request_id !== request.request_id),
    ]);
  }
  if (options.open === false) return rows.length;
  // Only what is still waiting for an answer opens the sheet. (A row that is
  // already `pending` was parked by a message sent from another tab.)
  const open = rows.filter((q) => q.status === "open");
  // The writer's are walked through in the order it asked them.
  if (request) {
    const at = (q: FollowUpQuestion) => request.question_ids.indexOf(q.question_id);
    open.sort((a, b) => at(a) - at(b));
  }
  if (open.length > 0) {
    useChatStore
      .getState()
      .openFollowUpSheet(
        conversationId,
        open.slice(0, FOLLOW_UP_SHEET_MAX_QUESTIONS).map((q) => q.question_id),
        "live",
      );
  }
  return rows.length;
}

// ---------------------------------------------------------------------------
// Late path — `follow_up_questions_pending`
//
// The reply went out before its questions were ready. Poll the reply's own
// questions every FOLLOW_UP_POLL_MS for up to FOLLOW_UP_POLL_MAX_MS; when they
// land, merge them and open the sheet.
//
// If the user sends another message meanwhile, the poll goes QUIET
// (`quietFollowUpPolls`, called by every send): it keeps waiting, so the
// questions still reach the line under their reply and the pill, but it no
// longer opens anything — the user has moved on.
//
// Module-level on purpose, like the send itself: the poll belongs to the
// conversation, not to whichever component happened to be mounted.
// ---------------------------------------------------------------------------

interface FollowUpPoll {
  stop: () => void;
  quiet: () => void;
}

/** conversation → asking reply → its poll. */
const polls = new Map<string, Map<string, FollowUpPoll>>();

/** True while a late-path poll is running for this conversation. */
export function isFollowUpPollActive(conversationId: string): boolean {
  return (polls.get(conversationId)?.size ?? 0) > 0;
}

/**
 * The user sent another message: whatever is still being waited for in this
 * conversation must not open a sheet when it lands (no-op when not waiting).
 */
export function quietFollowUpPolls(conversationId: string): void {
  polls.get(conversationId)?.forEach((poll) => poll.quiet());
}

export function startFollowUpPoll(
  qc: QueryClient,
  conversationId: string,
  messageId: string,
): void {
  if (typeof window === "undefined") return;
  // The same reply announced twice (a reconnect replaying the event).
  polls.get(conversationId)?.get(messageId)?.stop();

  const startedAt = Date.now();
  let stopped = false;
  let quiet = false;
  let timer: number | null = null;

  const poll: FollowUpPoll = {
    stop: () => {
      stopped = true;
      if (timer !== null) window.clearTimeout(timer);
      timer = null;
      const ofConversation = polls.get(conversationId);
      if (ofConversation?.get(messageId) === poll) {
        ofConversation.delete(messageId);
        if (ofConversation.size === 0) polls.delete(conversationId);
      }
    },
    quiet: () => {
      quiet = true;
    },
  };

  const schedule = () => {
    // The next try would start past the window → give up. The questions, if
    // they ever land, still reach the line through the next ordinary refetch.
    if (Date.now() - startedAt + FOLLOW_UP_POLL_MS > FOLLOW_UP_POLL_MAX_MS) {
      poll.stop();
      return;
    }
    timer = window.setTimeout(() => void tick(), FOLLOW_UP_POLL_MS);
  };

  const tick = async () => {
    timer = null;
    if (stopped) return;
    try {
      const res = await followUpQuestionsApi.list(conversationId, { messageId });
      if (stopped) return;
      const landed = receiveLiveFollowUpQuestions(
        qc,
        conversationId,
        messageId,
        res?.questions,
        { open: !quiet },
      );
      if (landed > 0) {
        poll.stop();
        return;
      }
    } catch (err) {
      if (stopped) return;
      // The conversation is gone, the session ended, or the route is not
      // there: nothing will ever land. A network blip just tries again.
      if (err instanceof ApiClientError && [401, 403, 404, 422].includes(err.status)) {
        poll.stop();
        return;
      }
    }
    schedule();
  };

  const ofConversation = polls.get(conversationId) ?? new Map<string, FollowUpPoll>();
  ofConversation.set(messageId, poll);
  polls.set(conversationId, ofConversation);
  schedule();
}

/**
 * What the backend does to the conversation's questions when it saves a user
 * message, mirrored in the cache the moment `message_start` confirms the send:
 * the answered ones leave the list (it holds open + pending only) and every
 * other still-open one becomes pending. The refetch that follows is the truth;
 * this only spares the pill and the lines a beat of stale state.
 */
export function applyFollowUpSend(
  qc: QueryClient,
  conversationId: string,
  answeredIds: readonly string[],
): void {
  const answered = new Set(answeredIds);
  qc.setQueryData<FollowUpQuestion[]>(followUpKeys.list(conversationId), (old) => {
    if (!old || old.length === 0) return old;
    let changed = false;
    const next: FollowUpQuestion[] = [];
    for (const q of old) {
      if (answered.has(q.question_id)) {
        changed = true;
        continue;
      }
      if (q.status === "open") {
        changed = true;
        next.push({ ...q, status: "pending" });
      } else {
        next.push(q);
      }
    }
    return changed ? next : old;
  });
}

/**
 * «تخطي» without a message — every question of the sheet was skipped, or the
 * sheet was closed (✕ / Esc) after skipping some: those go open → pending.
 * Optimistic — the pill counts them at once — and refetched
 * either way, so a failed call puts the rows back as the server has them.
 */
export function useParkFollowUpQuestions(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (questionIds: string[]) =>
      followUpQuestionsApi.park(conversationId, questionIds),
    onMutate: async (questionIds) => {
      const key = followUpKeys.list(conversationId);
      await qc.cancelQueries({ queryKey: key });
      const ids = new Set(questionIds);
      qc.setQueryData<FollowUpQuestion[]>(key, (old) =>
        old?.map((q) =>
          ids.has(q.question_id) && q.status === "open"
            ? { ...q, status: "pending" as const }
            : q,
        ),
      );
    },
    onSettled: () => invalidateFollowUpQuestions(qc, conversationId),
  });
}
