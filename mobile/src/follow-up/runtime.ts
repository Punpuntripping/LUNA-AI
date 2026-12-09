import type { FollowUpQuestion } from "@contracts";

import { listFollowUpQuestions } from "@/api/follow-up-questions";
import { followUpKeys } from "@/chat/keys";
import type { FollowUpSink } from "@/chat/run-send";
import { queryClient } from "@/lib/query-client";

import { createFollowUpController } from "./controller";
import { mergeFollowUpQuestions } from "./model";
import { createFollowUpStore, type FollowUpStore } from "./store";

// Production wiring of «أسئلة المتابعة»: the TanStack cache (the questions),
// the sheet store and the controller the send engine feeds (chat-engine.ts).
// One of each for the whole app, keyed per conversation.

export const followUpStore: FollowUpStore = createFollowUpStore();

const controller = createFollowUpController({
  fetchForMessage: (conversationId, messageId) => listFollowUpQuestions(conversationId, { messageId }),
  merge: (conversationId, questions, messageId) => {
    queryClient.setQueryData<FollowUpQuestion[]>(followUpKeys.list(conversationId), (old) =>
      mergeFollowUpQuestions(old, questions, messageId),
    );
  },
  open: (conversationId, questions) => {
    followUpStore.open(conversationId, questions, "live");
  },
  close: (conversationId) => followUpStore.close(conversationId),
});

/** What the send engine feeds. Its reset (sign-out, with the engine's) stops
 *  the polls and drops any open sheet — nothing of one account survives. */
export const followUps: FollowUpSink = {
  questions: controller.questions,
  pending: controller.pending,
  sendStarted: controller.sendStarted,
  reset: () => {
    controller.reset();
    followUpStore.reset();
  },
};
