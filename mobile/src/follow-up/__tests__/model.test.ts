/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { pendingFollowUpQuestions, questionsForMessage, type FollowUpQuestion } from "@contracts";

import {
  answerTextLimit,
  applyFollowUpStatuses,
  clipDocumentName,
  currentFollowUpQuestion,
  dismissedParkIds,
  followUpSessionReducer,
  isFollowUpSessionOver,
  MAX_ANSWER_TEXT_CHARS,
  MAX_REPLY_CHARS,
  mergeFollowUpQuestions,
  opensWithTextField,
  parkAfterMessage,
  resolveFollowUpSession,
  SHEET_MAX_QUESTIONS,
  startFollowUpSession,
  type FollowUpSession,
  type FollowUpSessionAction,
} from "../model";

function q(id: string, partial: Partial<FollowUpQuestion> = {}): FollowUpQuestion {
  return {
    question_id: id,
    message_id: "a1",
    text: `سؤال ${id}`,
    kind: "fact",
    priority: 2,
    options: [],
    document: "",
    seq: 1,
    status: "open",
    ...partial,
  };
}

const FORK = q("fork", {
  kind: "fork",
  text: "أي المسارين تريد؟",
  options: [
    { label: "الفسخ", description: "ينهي العقد" },
    { label: "التنفيذ", description: "" },
  ],
});
const FACT = q("fact", { text: "ما تاريخ التبليغ؟", priority: 3 });
const DOC = q("doc", { kind: "document", text: "هل لديك صك الحكم؟", document: "صك الحكم" });

function run(session: FollowUpSession, ...actions: FollowUpSessionAction[]): FollowUpSession {
  return actions.reduce(followUpSessionReducer, session);
}

describe("the cached list", () => {
  test("live rows join the list under the asking reply; the same id replaces", () => {
    const current = [q("old", { message_id: "a0", status: "pending", created_at: "2026-12-01T10:00:00Z" })];
    const live = [q("n1", { message_id: null, priority: 3 }), q("n2", { message_id: null })];
    const merged = mergeFollowUpQuestions(current, live, "a1");
    assert.deepEqual(
      merged.map((m) => [m.question_id, m.message_id]),
      [
        ["n1", "a1"],
        ["n2", "a1"],
        ["old", "a0"],
      ],
    );
    assert.equal(questionsForMessage(merged, "a1").length, 2);

    // The poll's row (with its own message id and status) replaces the live one.
    const again = mergeFollowUpQuestions(merged, [q("n1", { message_id: "a1", status: "pending", priority: 3 })], "zz");
    assert.equal(again.length, 3);
    assert.equal(again.find((m) => m.question_id === "n1")?.status, "pending");
    assert.equal(again.find((m) => m.question_id === "n1")?.message_id, "a1");
  });

  test("a row keeps its OWN reply id and date; the event's id only fills a row that came without one", () => {
    const merged = mergeFollowUpQuestions(
      undefined,
      [q("own", { message_id: "a7", created_at: "2026-12-09T10:00:00Z" }), q("bare", { message_id: null })],
      "a1",
    );
    assert.deepEqual(
      merged.map((m) => [m.question_id, m.message_id, m.created_at]).sort(),
      [
        ["bare", "a1", undefined],
        ["own", "a7", "2026-12-09T10:00:00Z"],
      ],
    );
  });

  test("merging into nothing (the list was never fetched) starts it", () => {
    assert.deepEqual(
      mergeFollowUpQuestions(undefined, [q("n1", { message_id: null })], "a1").map((m) => m.message_id),
      ["a1"],
    );
  });

  test("answered rows leave the list, parked ones turn pending, pending stays pending", () => {
    const list = [q("a"), q("b"), q("c", { status: "pending" })];
    const next = applyFollowUpStatuses(list, { answered: ["a"], pending: ["b", "c"] });
    assert.deepEqual(
      next?.map((m) => [m.question_id, m.status]),
      [
        ["b", "pending"],
        ["c", "pending"],
      ],
    );
    assert.equal(applyFollowUpStatuses(undefined, { pending: ["a"] }), undefined);
  });

  test("any user message parks every open question it did not answer", () => {
    const list = [q("a"), q("b"), q("c", { status: "pending" })];
    const typed = parkAfterMessage(list, []);
    assert.equal(pendingFollowUpQuestions(typed ?? []).length, 3);
    const answered = parkAfterMessage(list, ["a"]);
    assert.deepEqual(
      answered?.map((m) => [m.question_id, m.status]),
      [
        ["b", "pending"],
        ["c", "pending"],
      ],
    );
    assert.equal(parkAfterMessage(undefined, ["a"]), undefined);
  });
});

describe("one opening of the sheet", () => {
  test("a choice answers and moves on; the end sends ONE message", () => {
    let s = startFollowUpSession([FACT, FORK]);
    assert.equal(currentFollowUpQuestion(s)?.question_id, "fact");
    s = run(s, { type: "next", text: "  12 مارس 2025  " });
    assert.equal(currentFollowUpQuestion(s)?.question_id, "fork");
    assert.equal(isFollowUpSessionOver(s), false);
    s = run(s, { type: "choose", label: "الفسخ" });
    assert.equal(isFollowUpSessionOver(s), true);

    const outcome = resolveFollowUpSession(s);
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.equal(
      outcome.content,
      "السؤال من ريحان: ما تاريخ التبليغ؟\nالجواب من المستخدم: 12 مارس 2025\n\n" +
        "السؤال من ريحان: أي المسارين تريد؟\nالجواب من المستخدم: الفسخ",
    );
    assert.deepEqual(outcome.answers, [
      { question_id: "fact", text: "12 مارس 2025" },
      { question_id: "fork", choice: "الفسخ" },
    ]);
    assert.deepEqual(outcome.answeredIds, ["fact", "fork"]);
    assert.deepEqual(outcome.skippedIds, []);
    assert.deepEqual(outcome.attachmentIds, []);
  });

  test("answering some and skipping others: the answered are sent, the rest are skipped ids (D33)", () => {
    const s = run(startFollowUpSession([FACT, FORK, DOC]), { type: "skip" }, { type: "choose", label: "التنفيذ" }, { type: "skip" });
    const outcome = resolveFollowUpSession(s);
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.deepEqual(outcome.answeredIds, ["fork"]);
    assert.deepEqual(outcome.skippedIds, ["fact", "doc"]);
    assert.equal(outcome.content, "السؤال من ريحان: أي المسارين تريد؟\nالجواب من المستخدم: التنفيذ");
  });

  test("all skipped → park the open ones, send nothing; already-pending ones need no call", () => {
    const pending = q("p", { status: "pending" });
    const s = run(startFollowUpSession([FACT, pending, FORK]), { type: "skip" }, { type: "skip" }, { type: "skip" });
    assert.deepEqual(resolveFollowUpSession(s), { kind: "park", questionIds: ["fact", "fork"] });

    const onlyPending = run(startFollowUpSession([pending]), { type: "skip" });
    assert.deepEqual(resolveFollowUpSession(onlyPending), { kind: "none" });
  });

  test("a document question: the uploaded files are the answer, named in the text and listed for the send", () => {
    const s = run(startFollowUpSession([DOC, FACT]), { type: "next", text: "" }, { type: "next", text: "قبل شهر" });
    const outcome = resolveFollowUpSession(s, { doc: { ids: ["w1", "w2"], names: ["صك.pdf", "ملحق.pdf"] } });
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.equal(
      outcome.content,
      "السؤال من ريحان: هل لديك صك الحكم؟\nالجواب من المستخدم: أرفقت: صك.pdf، ملحق.pdf\n\n" +
        "السؤال من ريحان: ما تاريخ التبليغ؟\nالجواب من المستخدم: قبل شهر",
    );
    // Display names never reach the server.
    assert.deepEqual(outcome.answers[0], { question_id: "doc", document_ids: ["w1", "w2"] });
    assert.deepEqual(outcome.attachmentIds, ["w1", "w2"]);
  });

  test("a document question with typed text and a file carries both", () => {
    const s = run(startFollowUpSession([DOC]), { type: "next", text: "هذه نسخة غير مصدّقة" });
    const outcome = resolveFollowUpSession(s, { doc: { ids: ["w1"], names: ["صك.pdf"] } });
    assert.equal(
      outcome.kind === "send" ? outcome.content : "",
      "السؤال من ريحان: هل لديك صك الحكم؟\nالجواب من المستخدم: هذه نسخة غير مصدّقة — أرفقت: صك.pdf",
    );
  });

  test("a document question whose uploads all failed is not answered — it is parked with the rest", () => {
    const s = run(startFollowUpSession([DOC, FORK]), { type: "next", text: "" }, { type: "choose", label: "الفسخ" });
    const outcome = resolveFollowUpSession(s, { doc: { ids: [], names: [] } });
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.deepEqual(outcome.answeredIds, ["fork"]);
    assert.deepEqual(outcome.skippedIds, ["doc"]);

    const alone = run(startFollowUpSession([DOC]), { type: "next", text: "" });
    assert.deepEqual(resolveFollowUpSession(alone, {}), { kind: "park", questionIds: ["doc"] });
  });

  test("files of a non-document question are ignored", () => {
    const s = run(startFollowUpSession([FACT]), { type: "skip" });
    assert.deepEqual(resolveFollowUpSession(s, { fact: { ids: ["w1"], names: ["x.pdf"] } }), {
      kind: "park",
      questionIds: ["fact"],
    });
  });

  test("an empty «أخرى» does not answer; a blank choice does nothing", () => {
    const s = startFollowUpSession([FORK]);
    assert.equal(run(s, { type: "choose", label: "   " }), s);
    const moved = run(s, { type: "next", text: "   " });
    assert.equal(isFollowUpSessionOver(moved), true);
    assert.deepEqual(moved.answers, {});
  });

  test("actions after the last question change nothing", () => {
    const over = run(startFollowUpSession([FACT]), { type: "skip" });
    assert.equal(run(over, { type: "skip" }), over);
    assert.equal(run(over, { type: "choose", label: "x" }), over);
  });

  test("✕ before the end parks only what was skipped so far (and still open)", () => {
    const pending = q("p", { status: "pending" });
    const s = run(startFollowUpSession([FACT, pending, FORK, DOC]), { type: "skip" }, { type: "skip" }, { type: "choose", label: "الفسخ" });
    assert.deepEqual(dismissedParkIds(s), ["fact"]);
    assert.deepEqual(dismissedParkIds(startFollowUpSession([FACT, FORK])), []);
  });

  test("an opening asks at most ten (the backend's limit on question_answers)", () => {
    const many = Array.from({ length: 14 }, (_, i) => q(`q${i}`));
    assert.equal(startFollowUpSession(many).questions.length, SHEET_MAX_QUESTIONS);
  });

  test("the field opens ready for a question with nothing to tap — never for a document question", () => {
    assert.equal(opensWithTextField(FACT), true);
    assert.equal(opensWithTextField(q("ocr", { kind: "ocr" })), true);
    assert.equal(opensWithTextField(FORK), false);
    assert.equal(opensWithTextField(DOC), false);
  });
});

describe("limits", () => {
  test("typed answers share the message: more questions → a shorter limit each, never under 200", () => {
    assert.equal(answerTextLimit(FACT, 1), MAX_ANSWER_TEXT_CHARS);
    const three = answerTextLimit(FACT, 3);
    const ten = answerTextLimit(FACT, 10);
    assert.ok(three > ten);
    assert.ok(ten >= 200 && ten < 1_000);
    assert.equal(answerTextLimit(q("long", { text: "س".repeat(5_000) }), 10), 200);
    // A document question keeps room for its «أرفقت: …» line.
    assert.ok(answerTextLimit(q("d", { kind: "document", text: FACT.text }), 10) < ten);
  });

  test("ten answers at the limit fit one message", () => {
    const questions = Array.from({ length: 10 }, (_, i) => q(`q${i}`, { text: `ما تفاصيل الواقعة رقم ${i}؟` }));
    let s = startFollowUpSession(questions);
    for (const question of questions) s = run(s, { type: "next", text: "ج".repeat(answerTextLimit(question, 10)) });
    const outcome = resolveFollowUpSession(s);
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.ok(outcome.content.length <= MAX_REPLY_CHARS);
    assert.equal(outcome.answers.length, 10);
  });

  test("a reply over the limit leaves its LAST answers out — neither answered nor skipped", () => {
    const s = run(
      startFollowUpSession([q("a"), q("b"), q("c")]),
      { type: "next", text: "أ".repeat(60) },
      { type: "skip" },
      { type: "next", text: "ب".repeat(60) },
    );
    // One block is 104 characters (the two labels + «سؤال a» + 60), two are 210.
    const outcome = resolveFollowUpSession(s, {}, 150);
    assert.equal(outcome.kind, "send");
    if (outcome.kind !== "send") return;
    assert.deepEqual(outcome.answeredIds, ["a"]);
    assert.deepEqual(outcome.skippedIds, ["b"]);
    assert.ok(outcome.content.length <= 150);
  });

  test("long file names are clipped in the text, extension kept", () => {
    const long = `${"عقد".repeat(40)}.pdf`;
    const clipped = clipDocumentName(long);
    assert.ok(clipped.length <= 60);
    assert.ok(clipped.endsWith("….pdf"));
    assert.equal(clipDocumentName("  صك.pdf "), "صك.pdf");
  });
});
