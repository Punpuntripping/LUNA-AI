import assert from "node:assert/strict";
import { test } from "node:test";

import {
  FOLLOW_UP_ANSWER_LABEL,
  FOLLOW_UP_QUESTION_LABEL,
  FOLLOW_UP_REPLY_SEPARATOR,
  answerAttachmentIds,
  buildFollowUpReply,
  followUpReplyBlock,
  isFollowUpAnswered,
  parseFollowUpQuestions,
  pendingFollowUpQuestions,
  questionsForMessage,
  toQuestionAnswers,
  type FollowUpQuestion,
} from "../follow-up-questions";
import { SSE_EVENT_NAMES, isSSEEventName } from "../sse";

const ROW = {
  question_id: "q1",
  message_id: "m1",
  text: "أي جهة أصدرت الحكم بعدم الاختصاص؟",
  kind: "fork",
  priority: 3,
  options: [
    { label: "المحكمة العامة", description: "لا نص يجيز التصدي" },
    { label: "ديوان المظالم", description: "" },
  ],
  document: "",
  seq: 1,
  status: "open",
};

test("a valid row survives with its choices", () => {
  const [q] = parseFollowUpQuestions([ROW]);
  assert.equal(q.question_id, "q1");
  assert.equal(q.priority, 3);
  assert.deepEqual(q.options.map((o) => o.label), ["المحكمة العامة", "ديوان المظالم"]);
});

test("malformed rows are dropped, duplicates keep the first", () => {
  const out = parseFollowUpQuestions([ROW, { ...ROW, text: "مكرر" }, { text: "بلا معرّف" }, null, "x"]);
  assert.deepEqual(out.map((q) => q.text), [ROW.text]);
  assert.deepEqual(parseFollowUpQuestions(undefined), []);
});

test("fact and document questions never carry choices; choices cap at 3", () => {
  const [fact] = parseFollowUpQuestions([{ ...ROW, kind: "fact" }]);
  assert.deepEqual(fact.options, []);
  const [doc] = parseFollowUpQuestions([{ ...ROW, kind: "document", document: " صك الحكم " }]);
  assert.deepEqual(doc.options, []);
  assert.equal(doc.document, "صك الحكم");
  const many = ["أ", "ب", "ج", "د"].map((label) => ({ label, description: "" }));
  const [fork] = parseFollowUpQuestions([{ ...ROW, options: [...many, "أ"] }]);
  assert.deepEqual(fork.options.map((o) => o.label), ["أ", "ب", "ج"]);
});

test("unknown kind reads as fact; any priority but 3 reads as 2", () => {
  const [q] = parseFollowUpQuestions([{ ...ROW, kind: "weird", priority: 1 }]);
  assert.equal(q.kind, "fact");
  assert.equal(q.priority, 2);
});

test("«حاسم» first, then by seq", () => {
  const out = parseFollowUpQuestions([
    { ...ROW, question_id: "a", priority: 2, seq: 1 },
    { ...ROW, question_id: "b", priority: 3, seq: 2 },
    { ...ROW, question_id: "c", priority: 2, seq: 3 },
  ]);
  assert.deepEqual(out.map((q) => q.question_id), ["b", "a", "c"]);
});

test("line and pill selections", () => {
  const qs = parseFollowUpQuestions([
    { ...ROW, question_id: "a", status: "open" },
    { ...ROW, question_id: "b", status: "pending" },
    { ...ROW, question_id: "c", status: "answered" },
    { ...ROW, question_id: "d", status: "pending", message_id: "m2" },
  ]);
  assert.deepEqual(questionsForMessage(qs, "m1").map((q) => q.question_id), ["a", "b"]);
  assert.deepEqual(pendingFollowUpQuestions(qs).map((q) => q.question_id), ["b", "d"]);
});

test("the reply: «السؤال من ريحان» / «الجواب من المستخدم» per answer — choice, «أخرى» text, a file; unanswered left out", () => {
  const qs: FollowUpQuestion[] = parseFollowUpQuestions([
    { ...ROW, question_id: "a", seq: 1 },
    { ...ROW, question_id: "b", seq: 2, kind: "fact", text: "متى تبلّغت؟" },
    { ...ROW, question_id: "c", seq: 3, kind: "document", text: "أرفق صك الحكم.", document: "صك الحكم" },
    { ...ROW, question_id: "d", seq: 4, kind: "fact", text: "سؤال متروك؟" },
  ]);
  const answers = {
    a: { question_id: "a", choice: "المحكمة العامة" },
    b: { question_id: "b", text: "  28/10/2026 " },
    c: { question_id: "c", document_ids: ["f1"], document_names: ["صك.pdf"] },
    d: { question_id: "d", text: "  " },
  };
  assert.equal(
    buildFollowUpReply(qs, answers),
    "السؤال من ريحان: أي جهة أصدرت الحكم بعدم الاختصاص؟\nالجواب من المستخدم: المحكمة العامة\n\n" +
      "السؤال من ريحان: متى تبلّغت؟\nالجواب من المستخدم: 28/10/2026\n\n" +
      "السؤال من ريحان: أرفق صك الحكم.\nالجواب من المستخدم: أرفقت: صك.pdf",
  );
  assert.deepEqual(toQuestionAnswers(qs, answers), [
    { question_id: "a", choice: "المحكمة العامة" },
    { question_id: "b", text: "  28/10/2026 " },
    { question_id: "c", document_ids: ["f1"] },
  ]);
  assert.deepEqual(answerAttachmentIds(answers), ["f1"]);
  assert.equal(isFollowUpAnswered(answers.d), false);
  assert.equal(buildFollowUpReply(qs, {}), "");
});

test("one block = the shared labels; the frame alone is what a length budget sets aside", () => {
  assert.equal(FOLLOW_UP_QUESTION_LABEL, "السؤال من ريحان:");
  assert.equal(FOLLOW_UP_ANSWER_LABEL, "الجواب من المستخدم:");
  assert.equal(followUpReplyBlock("متى تبلّغت؟", "أمس"), "السؤال من ريحان: متى تبلّغت؟\nالجواب من المستخدم: أمس");
  const frame = followUpReplyBlock("متى تبلّغت؟", "");
  assert.equal(frame.length + "أمس".length, followUpReplyBlock("متى تبلّغت؟", "أمس").length);
  assert.equal(FOLLOW_UP_REPLY_SEPARATOR, "\n\n");
});

test("the two events are known SSE names", () => {
  assert.ok(isSSEEventName("follow_up_questions"));
  assert.ok(isSSEEventName("follow_up_questions_pending"));
  assert.equal(SSE_EVENT_NAMES.length, 30);
});
