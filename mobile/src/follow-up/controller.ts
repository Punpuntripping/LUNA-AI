import { FOLLOW_UP_POLL_MAX_MS, FOLLOW_UP_POLL_MS, type FollowUpQuestion } from "@contracts";

import { ApiError } from "@/api/errors";
import type { FollowUpSink } from "@/chat/run-send";

// «أسئلة المتابعة» — what happens when a reply's questions reach the app
// (plan search_assessor_threads.md §15.4 c). Pure: the network, the query
// cache, the sheet and the clock are injected — tested in __tests__.
//
//   `follow_up_questions` (live)      → into the list, and the sheet slides up
//   `follow_up_questions_pending`     → poll GET …/questions?message_id= every
//                                       3 s for up to 2 min; when they land →
//                                       into the list, and the sheet slides up
//                                       UNLESS the user sent another message
//                                       meanwhile (then only the list)
//   any send starting                 → the sheet of that conversation closes
//                                       (the server parks what it did not
//                                       answer — «الأسئلة المعلقة»)
//
// The sheet never opens from here on loading a conversation: only these two
// live paths call `open` — and only with the reply's questions that are still
// `open` (as the web does). A row that is already `pending` was parked by a
// message sent meanwhile: it joins the list and waits behind the
// «الأسئلة المعلقة» pill.
//
// The poll gives up at once when the server's answer cannot change — the
// session ended, the conversation is not the user's or is gone, the route is
// not there (`isFinalFollowUpError`). A network failure or a 5xx is just
// another round, until the 2 minutes are over.

export interface FollowUpControllerDeps {
  /** GET the reply's open + pending questions. */
  fetchForMessage(conversationId: string, messageId: string): Promise<FollowUpQuestion[]>;
  /** Put rows into the conversation's cached list (`messageId` = the reply
   *  the event / the poll is about — only for a row without its own). */
  merge(conversationId: string, questions: FollowUpQuestion[], messageId: string): void;
  /** Slide the sheet up with these — the reply's still-open questions (the
   *  screen decides whether it is there). */
  open(conversationId: string, questions: FollowUpQuestion[]): void;
  close(conversationId: string): void;
  now?: () => number;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
  pollMs?: number;
  pollMaxMs?: number;
}

export interface FollowUpController extends FollowUpSink {
  /** Polls still running (tests, diagnostics). */
  pollCount(): number;
}

interface Poll {
  conversationId: string;
  messageId: string;
  startedAt: number;
  /** False once the user sent another message: the questions only join the list. */
  autoOpen: boolean;
  timer: unknown;
  stopped: boolean;
}

/** What the list holds: open + pending. */
function askable(questions: readonly FollowUpQuestion[]): FollowUpQuestion[] {
  return questions.filter((q) => q.status === "open" || q.status === "pending");
}

/** What slides the sheet up on its own: only what still waits for an answer. */
function stillOpen(questions: readonly FollowUpQuestion[]): FollowUpQuestion[] {
  return questions.filter((q) => q.status === "open");
}

/** HTTP answers after which asking again is pointless (the web's list, plus
 *  426 — this build is blocked until it is updated). */
const FINAL_STATUSES: readonly number[] = [401, 403, 404, 422, 426];

/** True when the late path must stop asking for a reply's questions: nothing
 *  will ever land. Offline, a timeout, a 5xx or a rate limit are not final. */
export function isFinalFollowUpError(error: unknown): boolean {
  return error instanceof ApiError && FINAL_STATUSES.includes(error.status);
}

export function createFollowUpController(deps: FollowUpControllerDeps): FollowUpController {
  const now = deps.now ?? Date.now;
  const setTimer = deps.setTimer ?? ((fn, ms) => setTimeout(fn, ms));
  const clearTimer = deps.clearTimer ?? ((handle) => clearTimeout(handle as ReturnType<typeof setTimeout>));
  const pollMs = deps.pollMs ?? FOLLOW_UP_POLL_MS;
  const pollMaxMs = deps.pollMaxMs ?? FOLLOW_UP_POLL_MAX_MS;

  const polls = new Map<string, Poll>();
  const keyOf = (conversationId: string, messageId: string) => `${conversationId}:${messageId}`;

  const stop = (poll: Poll) => {
    poll.stopped = true;
    if (poll.timer !== null) clearTimer(poll.timer);
    poll.timer = null;
    const key = keyOf(poll.conversationId, poll.messageId);
    if (polls.get(key) === poll) polls.delete(key);
  };

  const schedule = (poll: Poll) => {
    poll.timer = setTimer(() => {
      poll.timer = null;
      void check(poll);
    }, pollMs);
  };

  const check = async (poll: Poll) => {
    if (poll.stopped) return;
    let found: FollowUpQuestion[] = [];
    try {
      found = askable(await deps.fetchForMessage(poll.conversationId, poll.messageId));
    } catch (error) {
      if (poll.stopped) return;
      if (isFinalFollowUpError(error)) {
        stop(poll);
        return;
      }
      // Offline or the server is busy — the next round asks again.
    }
    if (poll.stopped) return;
    if (found.length > 0) {
      stop(poll);
      deps.merge(poll.conversationId, found, poll.messageId);
      const opening = stillOpen(found);
      if (poll.autoOpen && opening.length > 0) deps.open(poll.conversationId, opening);
      return;
    }
    if (now() - poll.startedAt >= pollMaxMs) {
      stop(poll);
      return;
    }
    schedule(poll);
  };

  return {
    questions(conversationId, messageId, questions) {
      const existing = polls.get(keyOf(conversationId, messageId));
      if (existing) stop(existing);
      const rows = askable(questions);
      if (rows.length === 0) return;
      deps.merge(conversationId, rows, messageId);
      const opening = stillOpen(rows);
      if (opening.length > 0) deps.open(conversationId, opening);
    },

    pending(conversationId, messageId, options) {
      const key = keyOf(conversationId, messageId);
      const running = polls.get(key);
      if (running) {
        // Asked again for the same reply: the stricter wish wins.
        if (options?.autoOpen === false) running.autoOpen = false;
        return;
      }
      const poll: Poll = {
        conversationId,
        messageId,
        startedAt: now(),
        autoOpen: options?.autoOpen !== false,
        timer: null,
        stopped: false,
      };
      polls.set(key, poll);
      schedule(poll);
    },

    sendStarted(conversationId) {
      for (const poll of polls.values()) {
        if (poll.conversationId === conversationId) poll.autoOpen = false;
      }
      deps.close(conversationId);
    },

    reset() {
      for (const poll of [...polls.values()]) stop(poll);
    },

    pollCount: () => polls.size,
  };
}
