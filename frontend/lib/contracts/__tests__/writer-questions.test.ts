import assert from "node:assert/strict";
import { test } from "node:test";

import {
  WRITER_WAIT_MS,
  buildFollowUpReply,
  parseFollowUpQuestions,
  parseWriterRequest,
  parseWriterRequests,
  pendingSheetIds,
  toQuestionAnswers,
  writerRequestLine,
  writerRequestOf,
  writerWaitLabel,
  writerWaitLeft,
  type WriterRequest,
} from "../follow-up-questions";

const options = [{ label: "الأول" }, { label: "الثاني" }];

function question(id: string, extra: object = {}) {
  return { question_id: id, message_id: "m", text: `سؤال ${id}`, kind: "fork", priority: 3, options, seq: 1, status: "open", ...extra };
}

const request: WriterRequest = {
  request_id: "r1",
  before: "summarize",
  asked_at: "2026-12-22T10:00:00+00:00",
  item_id: "i",
  draft_no: 1,
  question_ids: ["w1", "s1"],
};

test("a search question parses exactly as before", () => {
  const [q] = parseFollowUpQuestions([question("s1")]);
  assert.equal("asked_by" in q || "multi" in q || "request_id" in q, false);
});

test("a writer's question keeps its owner, its request and «several choices»", () => {
  const [q] = parseFollowUpQuestions([question("w1", { asked_by: "writer", multi: true, request_id: "r1" })]);
  assert.equal(q.asked_by, "writer");
  assert.equal(q.multi, true);
  assert.equal(q.request_id, "r1");
  // One choice left after validation is not «several».
  const [one] = parseFollowUpQuestions([question("w2", { multi: true, options: [{ label: "وحيد" }] })]);
  assert.equal(one.multi, undefined);
});

test("writer_requests: absent = the feature is off, malformed rows are dropped", () => {
  assert.equal(parseWriterRequests(undefined), null);
  assert.deepEqual(parseWriterRequests([]), []);
  assert.deepEqual(parseWriterRequests([request, { request_id: "x" }, null]), [request]);
  assert.equal(parseWriterRequest({ ...request, before: "later" })?.before, "new_document");
  assert.equal(parseWriterRequest({ ...request, draft_no: null })?.draft_no, null);
});

test("the header line and the clock", () => {
  assert.equal(writerRequestLine(request), "قبل التلخيص، عن المسودة 1");
  assert.equal(writerRequestLine({ ...request, before: "new_document", draft_no: null }), "قبل كتابة المستند");
  const asked = Date.parse(request.asked_at);
  assert.equal(writerWaitLeft(request, asked), WRITER_WAIT_MS);
  assert.equal(writerWaitLeft(request, asked - 60_000), WRITER_WAIT_MS);
  assert.equal(writerWaitLeft(request, asked + WRITER_WAIT_MS), 0);
  assert.equal(writerWaitLeft({ ...request, asked_at: "" }, asked), 0);
  assert.equal(writerWaitLabel(WRITER_WAIT_MS), "بقي نحو 10 دقائق");
  assert.equal(writerWaitLabel(120_000), "بقي نحو دقيقتين");
  assert.equal(writerWaitLabel(60_000), "بقي نحو دقيقة");
  assert.equal(writerWaitLabel(59_999), "بقي أقل من دقيقة");
});

test("one owner per sheet: the writer's waiting questions first, in its order", () => {
  const all = parseFollowUpQuestions([
    question("s2", { status: "pending" }),
    question("s1", { status: "pending", asked_by: "search", request_id: "r1" }),
    question("w1", { status: "pending", asked_by: "writer", request_id: "r1" }),
  ]);
  assert.deepEqual(pendingSheetIds(all, [request]), ["w1", "s1"]);
  assert.deepEqual(pendingSheetIds(all.filter((q) => q.question_id === "s2"), [request]), ["s2"]);
  assert.equal(writerRequestOf([request], ["w1", "s1"]), request);
  assert.equal(writerRequestOf([request], ["w1", "s2"]), undefined);
  assert.equal(writerRequestOf([request], []), undefined);
});

test("the message and the answers: every choice, and the user's own words uncut", () => {
  const questions = parseFollowUpQuestions([
    question("w1", { asked_by: "writer", multi: true, seq: 1 }),
    question("w2", { asked_by: "writer", seq: 2 }),
  ]);
  const long = "استخدم كل الحجج. ".repeat(230).trim();
  const answers = {
    w1: { question_id: "w1", choice: "الأول", choices: ["الأول", "الثاني"], text: long },
  };
  assert.equal(buildFollowUpReply(questions, answers), `السؤال من ريحان: سؤال w1\nالجواب من المستخدم: الأول، الثاني — ${long}`);
  assert.deepEqual(toQuestionAnswers(questions, answers), [answers.w1]);
  assert.equal(buildFollowUpReply(questions, {}), "");
});
