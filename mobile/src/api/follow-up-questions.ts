import {
  parseFollowUpQuestions,
  type FollowUpQuestion,
  type FollowUpQuestionsResponse,
  type UpdateFollowUpQuestionsRequest,
  type UpdateFollowUpQuestionsResponse,
} from "@contracts";

import { apiFetch } from "./client";

// «أسئلة المتابعة» (search_assessor_threads.md §15) —
// GET / PATCH /conversations/{id}/questions. Answering is not here: it is an
// ordinary send carrying `question_answers` (stream.ts).

/** The conversation's open + pending questions (`messageId` = one reply's
 *  only — the late path's poll). Rows come from an LLM via the backend:
 *  malformed ones are dropped by the contract parser, never thrown. */
export async function listFollowUpQuestions(
  conversationId: string,
  params: { messageId?: string } = {},
): Promise<FollowUpQuestion[]> {
  const qs = new URLSearchParams();
  qs.set("status", "open,pending");
  if (params.messageId) qs.set("message_id", params.messageId);
  const res = await apiFetch<FollowUpQuestionsResponse | null>(
    `/conversations/${encodeURIComponent(conversationId)}/questions?${qs.toString()}`,
  );
  return parseFollowUpQuestions(res?.questions);
}

/** «تخطي» without sending anything: `open` → `pending` (the server ignores
 *  rows in any other state). */
export function markFollowUpQuestionsPending(
  conversationId: string,
  questionIds: string[],
): Promise<UpdateFollowUpQuestionsResponse> {
  const body: UpdateFollowUpQuestionsRequest = { question_ids: questionIds, status: "pending" };
  return apiFetch<UpdateFollowUpQuestionsResponse>(`/conversations/${encodeURIComponent(conversationId)}/questions`, {
    method: "PATCH",
    body,
  });
}
