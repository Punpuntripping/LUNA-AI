/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { ApiError } from "@/api/errors";
import { StreamNotSentError } from "@/api/stream-errors";

import { FOLLOW_UP_SHEET_FEATURE, placeholderPollMs, type FollowUpQuestion } from "@contracts";

import { buildChatItems } from "../chat-items";
import { chronological } from "../message-cache";
import { MSG_SEND_FAILED, settledAutoOpens, type FollowUpSink } from "../run-send";
import { selectDeepSearchProgress, selectExtracting, selectRunningAgent } from "../stream-store";
import { frame, harness, msg, tick } from "./helpers";

const C1 = "c1";
const C2 = "c2";
const START = { user_message_id: "u1", assistant_message_id: "a1", conversation_id: C1 };
const DONE = { message_id: "a1", usage: { prompt_tokens: 1, completion_tokens: 2 } };

async function startSend(h: ReturnType<typeof harness>, content = "ما حكم الشفعة؟", conv = C1) {
  let committed = 0;
  const promise = h.engine.send({ conversationId: conv, content, onCommitted: () => (committed += 1) });
  await tick();
  return { promise, committed: () => committed };
}

describe("send — happy path", () => {
  test("message_start → tokens → chips → done writes the final row before clearing", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "old", role: "assistant", content: "سابق" })]);
    const { promise, committed } = await startSend(h);

    // Optimistic row first, chips not released yet.
    assert.equal(h.cache.rows(C1)[0].isOptimistic, true);
    assert.equal(committed(), 0);

    const s = h.streams[0];
    s.push(frame("message_start", START));
    await tick();
    assert.equal(committed(), 1);
    assert.equal(h.cache.rows(C1)[0].message_id, "u1");
    assert.equal(h.store.getState().streams[C1].phase, "streaming");

    s.push(frame("token", { text: "الشفعة " }));
    s.push(frame("token", { text: "حق" }));
    s.push(frame("templates_used", { items: [] }));
    s.push(
      frame("next_steps", {
        items: [{ kind: "draft", label: "صياغة مذكرة", prompt: "اكتب مذكرة" }],
      }),
    );
    s.push(frame("done", { ...DONE, artifact_ids: ["wi1"], referenced_item_ids: null }));
    const result = await promise;

    assert.deepEqual(result, { status: "done", assistantMessageId: "a1" });
    const answer = h.cache.rows(C1)[0];
    assert.equal(answer.message_id, "a1");
    assert.equal(answer.content, "الشفعة حق");
    assert.deepEqual(answer.artifact_ids, ["wi1"]);
    assert.equal(answer.metadata?.next_steps?.length, 1);
    assert.deepEqual(answer.metadata?.templates_used, []);
    assert.equal(h.store.getState().streams[C1], undefined);
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
    assert.equal(h.cache.count("invalidate:lists"), 1);
    assert.equal(h.cache.count(`invalidate:workspace:${C1}`), 1);
    assert.equal(h.posts.length, 1);
    assert.equal(committed(), 1);
  });

  test("done fills an empty placeholder that a refetch already brought in", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("token", { text: "جواب" }));
    await tick();
    h.cache.setMessages(C1, (d) => ({
      ...d!,
      pages: [{ ...d!.pages[0], messages: [msg({ message_id: "a1", role: "assistant" }), ...d!.pages[0].messages] }],
    }));
    s.push(frame("done", DONE));
    await promise;
    const rows = h.cache.rows(C1).filter((m) => m.message_id === "a1");
    assert.equal(rows.length, 1);
    assert.equal(rows[0].content, "جواب");
  });

  test("tokens are paced: several tokens inside one flush window = one store update", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    await tick();
    let updates = 0;
    const unsub = h.store.api.subscribe(() => (updates += 1));
    s.push(frame("token", { text: "أ" }) + frame("token", { text: "ب" }) + frame("token", { text: "ج" }));
    await tick();
    assert.equal(updates, 0, "nothing published before the flush tick");
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(updates, 1);
    assert.equal(h.store.getState().streams[C1].content, "أبج");
    unsub();
    s.push(frame("done", DONE));
    await promise;
  });

  test("tokens before message_start are ignored", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("token", { text: "تسرّب" }));
    s.push(frame("message_start", START));
    s.push(frame("token", { text: "سليم" }));
    s.push(frame("done", DONE));
    await promise;
    assert.equal(h.cache.rows(C1)[0].content, "سليم");
  });
});

describe("send — deep search progress around done", () => {
  test("agent_progress(done) BEFORE done seals the chip", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "planning", text: "تخطيط" }));
    s.push(frame("status", { text: "بحث في الأنظمة: الشفعة" }));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { sources: 12 } }));
    s.push(frame("agent_progress", { stage: "done", text: "", data: { sources: 14 } }));
    s.push(frame("agent_run_finished", { agent_family: "deep_search" }));
    s.push(frame("token", { text: "نص" }));
    s.push(frame("done", DONE));
    await promise;
    const summary = h.store.getState().summaries.a1;
    assert.ok(summary);
    assert.equal(summary.sources, 14);
    assert.ok(summary.log.includes("بحث في الأنظمة: الشفعة"));
    assert.equal(summary.extended, false, "an ordinary deep search");
  });

  test("a «بحث شامل» run (data.searches seen) seals an extended chip", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { searches: { total: 3, done: 0 } } }));
    s.push(frame("agent_progress", { stage: "aggregating", text: "", data: { sources: 30, searches: { total: 3, done: 3 } } }));
    s.push(frame("agent_progress", { stage: "done", text: "" }));
    s.push(frame("token", { text: "نص" }));
    s.push(frame("done", DONE));
    await promise;
    assert.equal(h.store.getState().summaries.a1?.extended, true);
  });

  test("agent_run_finished parks the run so done still seals; a late agent_progress is a no-op", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "writing", text: "كتابة", data: { sources: 5 } }));
    s.push(frame("agent_run_finished", { agent_family: "deep_search" }));
    s.push(frame("token", { text: "نص" }));
    s.push(frame("done", DONE));
    s.push(frame("agent_progress", { stage: "done", text: "", data: { sources: 99 } }));
    await promise;
    assert.equal(h.store.getState().summaries.a1.sources, 5);
    assert.equal(h.store.getState().streams[C1], undefined);
  });

  test("a run that never left planning seals no chip (the planner handed the request back)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "planning", text: "تحليل السؤال وتخطيط البحث" }));
    s.push(frame("agent_run_finished", { agent_family: "deep_search" }));
    s.push(frame("token", { text: "ما الزاوية التي تريدها؟" }));
    s.push(frame("done", DONE));
    await promise;
    assert.equal(h.store.getState().summaries.a1, undefined);
  });

  test("stage never walks backwards and empty stage/text are tolerated", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "evaluating", text: "تقييم" }));
    s.push(frame("agent_progress", { stage: "searching", text: "متأخر", data: { queries: 4 } }));
    // The backend may send "" for stage/text.
    s.push(`event: agent_progress\ndata: {"stage":"","text":""}\n\n`);
    await tick();
    const p = h.store.getState().streams[C1].progress!;
    assert.equal(p.stage, "evaluating");
    assert.equal(p.text, "تقييم");
    assert.equal(p.queries, 4);
    s.push(frame("done", DONE));
    await promise;
  });
});

describe("send — agent_question", () => {
  test("agent_question then done → paused, live bubble gone, no row written", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "planning", text: "تخطيط" }));
    s.push(frame("token", { text: "جزء" }));
    s.push(frame("agent_question", { run_id: "r1", question: "أي محكمة؟", suggestions: ["العامة"] } as never));
    await tick();
    assert.equal(h.store.getState().streams[C1], undefined, "cleared on the question");
    s.push(frame("done", DONE));
    const result = await promise;
    assert.deepEqual(result, { status: "paused" });
    assert.equal(h.cache.rows(C1).some((m) => m.message_id === "a1"), false);
    assert.equal(h.store.getState().summaries.a1, undefined, "a pause seals nothing");
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
  });
});

describe("send — refusals restore the composer", () => {
  test("duplicate: optimistic removed, notice, refetch, text returned", async () => {
    const h = harness();
    const { promise, committed } = await startSend(h, "سؤال مكرر");
    h.streams[0].push(
      frame("duplicate", { assistant_message_id: "a0", conversation_id: C1, detail: "ما زال يتم إنشاء الرد" }),
    );
    const result = await promise;
    assert.equal(result.status, "refused");
    assert.equal(result.status === "refused" && result.reason, "duplicate");
    assert.equal(result.status === "refused" && result.restoreText, "سؤال مكرر");
    assert.equal(h.cache.rows(C1).length, 0);
    assert.deepEqual(h.store.getState().notices[C1], { kind: "duplicate", detail: "ما زال يتم إنشاء الرد" });
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
    assert.equal(committed(), 0, "chips stay");
  });

  test("quota_exceeded: nothing persisted, notice carries the payload", async () => {
    const h = harness();
    const { promise, committed } = await startSend(h, "نص المستخدم");
    const info = {
      meter: "ord" as const,
      period: "session" as const,
      used: 5,
      limit: 5,
      resets_at: "2026-10-15T15:00:00Z",
      message_ar: "وصلت إلى الحد",
    };
    h.streams[0].push(frame("quota_exceeded", info));
    const result = await promise;
    assert.equal(result.status === "refused" && result.reason, "quota");
    assert.equal(result.status === "refused" && result.restoreText, "نص المستخدم");
    assert.deepEqual(h.store.getState().notices[C1], { kind: "quota", info });
    assert.equal(h.cache.rows(C1).length, 0);
    assert.equal(committed(), 0);
    assert.equal(h.store.getState().streams[C1], undefined);
  });

  test("parallel_limit: refused with the server detail", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const info = { detail: "لديك محادثتان قيد الإجابة", limit: 2, running: 2, running_conversation_ids: [C2], upgrade_plan: null };
    h.streams[0].push(frame("parallel_limit", info));
    const result = await promise;
    assert.equal(result.status === "refused" && result.reason, "parallel_limit");
    assert.deepEqual(h.store.getState().notices[C1], { kind: "parallel_limit", info });
  });

  test("attachment-only send refused → nothing to restore (never «مرفق»)", async () => {
    const h = harness();
    const promise = h.engine.send({
      conversationId: C1,
      content: "  ",
      attachmentIds: ["wi9"],
      optimisticAttachments: [
        { id: "f1", document_id: "wi9", attachment_type: "pdf", filename: "عقد.pdf", kind: "attachment" },
      ],
    });
    await tick();
    assert.equal(h.posts[0].content, "مرفق");
    h.streams[0].push(frame("quota_exceeded", { meter: "ocr", period: "daily", used: 1, limit: 1, resets_at: "", message_ar: "حد" }));
    const result = await promise;
    assert.equal(result.status === "refused" && result.restoreText, null);
  });
});

describe("send — deep_search_gated (plan gate, migration 197)", () => {
  test("the turn is ANSWERED: refusal text saved as the reply, user row kept, banner set", async () => {
    const h = harness();
    const { promise, committed } = await startSend(h, "قارن بين نظامي العمل والخدمة المدنية");
    const info = {
      reason: "free_limit" as const,
      plan_id: "free",
      upgrade_options: ["basic", "pro", "max"],
      resets_at: "2026-11-19T09:00:00+00:00",
      message_ar: "استخدمت البحث العميق المتاح في باقتك لهذه الفترة.",
    };
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("deep_search_gated", info));
    s.push(frame("token", { text: "يحتاج هذا الطلب إلى بحث عميق." }));
    s.push(frame("done", DONE));
    const result = await promise;

    // Not a refusal: the send committed and the answer is the refusal text.
    assert.deepEqual(result, { status: "done", assistantMessageId: "a1" });
    assert.equal(committed(), 1);
    const [answer, user] = h.cache.rows(C1);
    assert.equal(answer.message_id, "a1");
    assert.equal(answer.content, "يحتاج هذا الطلب إلى بحث عميق.");
    assert.equal(user.message_id, "u1");
    assert.deepEqual(h.store.getState().notices[C1], { kind: "deep_search_gated", info });
  });

  test("the next send clears the banner", async () => {
    const h = harness();
    h.store.setNotice(C1, {
      kind: "deep_search_gated",
      info: { reason: "low_points", plan_id: "basic", upgrade_options: [], resets_at: null, message_ar: "رصيدك المتبقي لا يكفي لبدء بحث عميق جديد." },
    });
    await startSend(h);
    assert.equal(h.store.getState().notices[C1], undefined);
  });
});

describe("send — paid_feature_gated (paid-only features, owner 2026-11-25)", () => {
  const info = {
    feature: "writer" as const,
    plan_id: "free",
    upgrade_options: ["basic", "pro", "max"],
    message_ar: "كتابة المستندات متاحة في الباقات المدفوعة.",
  };

  test("the turn is ANSWERED: the reply is saved, the user row kept, the banner set", async () => {
    const h = harness();
    const { promise, committed } = await startSend(h, "اكتب لي مذكرة دفاع");
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("paid_feature_gated", info));
    s.push(frame("token", { text: "هذه خطة المذكرة." }));
    s.push(frame("done", DONE));
    const result = await promise;

    assert.deepEqual(result, { status: "done", assistantMessageId: "a1" });
    assert.equal(committed(), 1);
    const [answer, user] = h.cache.rows(C1);
    assert.equal(answer.content, "هذه خطة المذكرة.");
    assert.equal(user.message_id, "u1");
    assert.deepEqual(h.store.getState().notices[C1], { kind: "paid_feature_gated", info });
    assert.equal(h.posts.length, 1, "never re-sent");
  });

  test("the next send clears the banner", async () => {
    const h = harness();
    h.store.setNotice(C1, { kind: "paid_feature_gated", info });
    await startSend(h);
    assert.equal(h.store.getState().notices[C1], undefined);
  });

  test("it is per conversation", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("paid_feature_gated", info));
    h.streams[0].push(frame("done", DONE));
    await promise;
    assert.equal(h.store.getState().notices[C2], undefined);
  });
});

describe("send — free_trial_started (first-message trial, migration 253)", () => {
  const info = {
    plan_id: "marketing_lawyer_3",
    expires_at: "2026-12-06T10:00:00+00:00",
    days: 3,
    message_ar: "بدأت تجربتك المجانية — 3 أيام",
  };

  test("the answer streams as usual and the banner shows the good news", async () => {
    const h = harness();
    const { promise, committed } = await startSend(h, "سؤالي الأول");
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("free_trial_started", info));
    s.push(frame("token", { text: "الجواب." }));
    s.push(frame("done", DONE));
    const result = await promise;

    assert.deepEqual(result, { status: "done", assistantMessageId: "a1" });
    assert.equal(committed(), 1);
    assert.equal(h.cache.rows(C1)[0].content, "الجواب.");
    assert.deepEqual(h.store.getState().notices[C1], { kind: "free_trial_started", info });
    assert.equal(h.posts.length, 1, "never re-sent");
  });
});

describe("send — ocr_progress («تجهيز المستندات»)", () => {
  test("steps advance monotonically, each timed from when it was first seen; done clears", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    await tick();
    assert.equal(selectExtracting(h.store.getState(), C1), null);

    const t0 = h.clock.now;
    s.push(frame("ocr_progress", { phase: "extracting" })); // older backend: no stage = OCR
    await tick();
    assert.deepEqual(selectExtracting(h.store.getState(), C1), {
      stage: "extracting",
      startedAt: t0,
      stageStarts: { extracting: t0 },
    });

    h.clock.now += 4_000;
    s.push(frame("ocr_progress", { phase: "extracting", stage: "arranging" }));
    await tick();
    h.clock.now += 1_000;
    // Out of order (a repeated bare phase): the card never walks back.
    s.push(frame("ocr_progress", { phase: "extracting" }));
    await tick();
    const mid = selectExtracting(h.store.getState(), C1);
    assert.equal(mid?.stage, "arranging");
    assert.equal(mid?.startedAt, t0);
    assert.deepEqual(mid?.stageStarts, { extracting: t0, arranging: t0 + 4_000 });

    s.push(frame("ocr_progress", { phase: "done", notices: ["استخرجنا 100 صفحة من أصل 606"] }));
    await tick();
    assert.equal(selectExtracting(h.store.getState(), C1), null);

    s.push(frame("token", { text: "الجواب" }));
    s.push(frame("done", DONE));
    assert.deepEqual(await promise, { status: "done", assistantMessageId: "a1" });
  });

  test("a stage this build does not know keeps the current one (never an unknown key)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("ocr_progress", { phase: "extracting", stage: "summarizing" }));
    s.push(`event: ocr_progress
data: {"phase":"extracting","stage":"reticulating"}

`);
    await tick();
    assert.equal(selectExtracting(h.store.getState(), C1)?.stage, "summarizing");
    s.push(frame("done", DONE));
    await promise;
  });

  test("the live entry owns it: gone with the stream, per conversation, reset by a new send", async () => {
    const h = harness();
    const first = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("ocr_progress", { phase: "extracting", stage: "threads" }));
    await tick();
    assert.equal(selectExtracting(h.store.getState(), C1)?.stage, "threads");
    assert.equal(selectExtracting(h.store.getState(), C2), null);

    // A dropped stream: the run is detached and the placeholder says «ريحان يفكّر».
    h.streams[0].fail();
    assert.deepEqual(await first.promise, { status: "detached" });
    assert.equal(selectExtracting(h.store.getState(), C1), null);

    const second = await startSend(h, "سؤال آخر");
    assert.equal(selectExtracting(h.store.getState(), C1), null);
    h.streams[1].push(frame("message_start", { ...START, user_message_id: "u2", assistant_message_id: "a2" }));
    h.streams[1].push(frame("done", { ...DONE, message_id: "a2" }));
    await second.promise;
  });
});

describe("send — errors", () => {
  test("error before message_start → failed row + banner", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("error", { detail: "الخدمة غير متاحة", code: "QUOTA_UNAVAILABLE" }));
    const result = await promise;
    assert.deepEqual(result, { status: "failed", message: "الخدمة غير متاحة" });
    assert.equal(h.cache.rows(C1)[0].isFailed, true);
    assert.equal(h.store.getState().errors[C1], "الخدمة غير متاحة");
  });

  test("error after message_start → banner, real row untouched, refetch", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("token", { text: "بداية" }));
    s.push(frame("error", { detail: "Internal error" }));
    const result = await promise;
    assert.equal(result.status, "failed");
    assert.equal(h.store.getState().errors[C1], "حدث خطأ أثناء المعالجة", "never English");
    assert.equal(h.cache.rows(C1)[0].message_id, "u1");
    assert.equal(h.cache.rows(C1)[0].isFailed, undefined);
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
  });

  test("StreamNotSentError (4xx / dead session) → failed at once, no recovery read", async () => {
    const h = harness({
      openStream: async () => {
        throw new StreamNotSentError(new ApiError({ kind: "http", status: 429, message: "تم تجاوز الحد المسموح من الطلبات" }));
      },
    });
    const result = await h.engine.send({ conversationId: C1, content: "سؤال" });
    assert.deepEqual(result, { status: "failed", message: "تم تجاوز الحد المسموح من الطلبات" });
    assert.equal(h.cache.count(`fetch:${C1}`), 0);
    assert.equal(h.cache.rows(C1)[0].isFailed, true);
  });
});

describe("send — drop BEFORE message_start (never re-POST)", () => {
  test("server has our row + placeholder → adopt, then poll fills it and auto-opens the output", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "old-a", role: "assistant", content: "قديم" })]);
    h.cache.server = async () => ({
      messages: [
        msg({ message_id: "a1", role: "assistant", content: "" }),
        msg({ message_id: "u1", role: "user", content: "ما حكم الشفعة؟" }),
        msg({ message_id: "old-a", role: "assistant", content: "قديم" }),
      ],
      has_more: false,
      run_active: true,
    });
    const { promise, committed } = await startSend(h);
    h.streams[0].fail();
    const result = await promise;

    assert.deepEqual(result, { status: "adopted", settled: false });
    assert.equal(h.posts.length, 1, "never re-POSTed");
    assert.equal(committed(), 1);
    assert.deepEqual(
      h.cache.rows(C1).map((m) => m.message_id),
      ["a1", "u1", "old-a"],
      "optimistic row replaced by the server rows",
    );

    // The poll lands with the finished answer → auto-open its agent output.
    h.cache.workspace = [{ item_id: "wi1", kind: "agent_search", title: "بحث" }];
    h.engine.noteMessagesPage(C1, {
      messages: [msg({ message_id: "a1", role: "assistant", content: "تم", artifact_ids: ["wi1"] })],
      has_more: false,
    });
    await tick();
    assert.equal(h.store.getState().autoOpen[C1]?.itemId, "wi1");
  });

  test("clean close without any event before message_start → recovery too", async () => {
    const h = harness();
    h.cache.server = async () => ({
      messages: [
        msg({ message_id: "a1", role: "assistant", content: "جاهز" }),
        msg({ message_id: "u1", role: "user", content: "ما حكم الشفعة؟" }),
      ],
      has_more: false,
    });
    const { promise } = await startSend(h);
    h.streams[0].close();
    assert.deepEqual(await promise, { status: "adopted", settled: true });
    assert.equal(h.posts.length, 1);
  });

  test("server does not have it → failed with retry, still one POST", async () => {
    const h = harness();
    h.cache.server = async () => ({ messages: [], has_more: false });
    const { promise, committed } = await startSend(h);
    h.streams[0].fail();
    const result = await promise;
    assert.deepEqual(result, { status: "failed", message: MSG_SEND_FAILED });
    assert.equal(h.cache.rows(C1)[0].isFailed, true);
    assert.equal(h.posts.length, 1);
    assert.equal(committed(), 0);
  });

  test("an identical OLDER message is not adopted (baseline ids)", async () => {
    const h = harness();
    const old = [
      msg({ message_id: "a0", role: "assistant", content: "جواب" }),
      msg({ message_id: "u0", role: "user", content: "ما حكم الشفعة؟" }),
    ];
    h.cache.seed(C1, old);
    h.cache.server = async () => ({ messages: old, has_more: false });
    const { promise } = await startSend(h);
    h.streams[0].fail();
    assert.equal((await promise).status, "failed");
  });

  test("offline during the check: retries the read, adopts when it answers", async () => {
    const h = harness();
    let calls = 0;
    h.cache.server = async () => {
      calls += 1;
      if (calls < 3) throw new Error("offline");
      return {
        messages: [
          msg({ message_id: "a1", role: "assistant", content: "" }),
          msg({ message_id: "u1", role: "user", content: "ما حكم الشفعة؟" }),
        ],
        has_more: false,
      };
    };
    const { promise } = await startSend(h);
    h.streams[0].fail();
    assert.equal((await promise).status, "adopted");
    assert.equal(calls, 3);
    assert.equal(h.posts.length, 1);
  });

  test("network error opening the POST (unknown if sent) → recovery, not failure", async () => {
    const h = harness({
      openStream: async () => {
        throw new ApiError({ kind: "network", status: 0, message: "x" });
      },
    });
    h.cache.server = async () => ({
      messages: [
        msg({ message_id: "a1", role: "assistant", content: "" }),
        msg({ message_id: "u1", role: "user", content: "سؤال" }),
      ],
      has_more: false,
    });
    const result = await h.engine.send({ conversationId: C1, content: "سؤال" });
    assert.equal(result.status, "adopted");
    assert.equal(h.posts.length, 1);
  });
});

describe("send — drop AFTER message_start", () => {
  test("network drop → detached: «ريحان يفكّر» placeholder + refetch, no re-POST, no adopt read", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("token", { text: "جزء من الجواب" }));
    await tick();
    s.fail();
    const result = await promise;
    assert.deepEqual(result, { status: "detached" });
    const top = h.cache.rows(C1)[0];
    assert.equal(top.message_id, "a1");
    assert.equal(top.content, "", "back to thinking — the run fills it");
    assert.equal(h.cache.count(`fetch:${C1}`), 0);
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
    assert.equal(h.posts.length, 1);
    assert.equal(h.store.getState().streams[C1], undefined);
  });

  test("idle watchdog (no byte for the timeout) → detached", async () => {
    const h = harness({ idleTimeoutMs: 30 });
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    const result = await promise;
    assert.deepEqual(result, { status: "detached" });
    assert.ok(h.streams[0].cancelled);
  });

  test("heartbeats keep the watchdog quiet", async () => {
    const h = harness({ idleTimeoutMs: 40 });
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    for (let i = 0; i < 4; i++) {
      await new Promise((r) => setTimeout(r, 20));
      s.push(frame("heartbeat", {}));
    }
    s.push(frame("token", { text: "تم" }));
    s.push(frame("done", DONE));
    assert.equal((await promise).status, "done");
  });

  test("AppState active: a silent stream is recovered, a fresh one is left alone", async () => {
    const h = harness({ resumeStaleMs: 10_000 });
    const a = await startSend(h, "أول", C1);
    const b = await startSend(h, "ثان", C2);
    h.streams[0].push(frame("message_start", START));
    await tick();
    h.clock.now += 15_000; // backgrounded
    h.streams[1].push(frame("message_start", { user_message_id: "u2", assistant_message_id: "a2", conversation_id: C2 }));
    await tick();
    h.engine.onAppActive();
    assert.deepEqual(await a.promise, { status: "detached" });
    assert.equal(h.engine.isSending(C2), true);
    h.streams[1].push(frame("done", { ...DONE, message_id: "a2" }));
    assert.equal((await b.promise).status, "done");
  });
});

describe("QA N2 — airplane mode mid-answer never produces a ghost send", () => {
  const Q = "ما هي مدة الإشعار؟";

  /** The conversation as it was opened: an answered turn, nothing running. */
  function seedIdle(h: ReturnType<typeof harness>) {
    h.cache.data.set(C1, {
      pages: [
        {
          messages: [
            msg({ message_id: "a0", role: "assistant", content: "جواب سابق" }),
            msg({ message_id: "u0", role: "user", content: "سؤال سابق" }),
          ],
          has_more: false,
          run_active: false,
        },
      ],
      pageParams: [undefined],
    });
  }

  async function dropMidAnswer(h: ReturnType<typeof harness>) {
    const { promise } = await startSend(h, Q);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "searching", text: "البحث", data: { sources: 7 } }));
    await tick();
    s.fail(); // airplane mode
    return promise;
  }

  function items(h: ReturnType<typeof harness>) {
    const data = h.cache.getMessages(C1);
    const live = h.store.getState().streams[C1];
    return buildChatItems(
      chronological(data),
      { phase: live?.phase ?? null, assistantMessageId: live?.assistantMessageId ?? null },
      data?.pages[0]?.run_active,
      h.clock.now,
    );
  }

  test("the stale `run_active: false` of the last fetch no longer turns the placeholder into a failed bubble", async () => {
    const h = harness();
    seedIdle(h);
    assert.deepEqual(await dropMidAnswer(h), { status: "detached" });

    const list = items(h);
    assert.equal(list[list.length - 1].kind, "thinking", "«ريحان يفكّر», not «تعذّر إكمال الرد» + retry");
    assert.equal(list.filter((i) => i.kind === "failed").length, 0);
    const users = list.filter((i) => i.kind === "user" && i.message.content === Q);
    assert.equal(users.length, 1, "exactly one bubble for the question");
    assert.equal(users[0].kind === "user" && users[0].message.message_id, "u1");
    assert.equal(h.store.getState().errors[C1], undefined, "no failure banner");
    assert.equal(h.posts.length, 1);

    // The poll keeps running (fast cadence) until the network returns.
    const first = h.cache.getMessages(C1)?.pages[0];
    assert.equal(placeholderPollMs(first?.messages[0], first?.run_active, h.clock.now), 4000);
  });

  test("regenerate on the detached placeholder is refused — the server already has that send", async () => {
    const h = harness();
    seedIdle(h);
    await dropMidAnswer(h);
    assert.deepEqual(await h.engine.regenerate(C1, "a1"), { status: "skipped" });
    assert.equal(h.posts.length, 1, "no second POST");
    assert.equal(h.cache.rows(C1).filter((m) => m.role === "user" && m.content === Q).length, 1);
  });

  test("once the server says nothing runs, the dead placeholder's retry re-sends (the run is really gone)", async () => {
    const h = harness();
    seedIdle(h);
    await dropMidAnswer(h);
    h.cache.data.set(C1, {
      pages: [
        {
          messages: [
            msg({ message_id: "a1", role: "assistant", content: "" }),
            msg({ message_id: "u1", role: "user", content: Q }),
          ],
          has_more: false,
          run_active: false,
        },
      ],
      pageParams: [undefined],
    });
    const p = h.engine.regenerate(C1, "a1");
    await tick();
    assert.equal(h.posts.length, 2);
    h.streams[1].push(frame("duplicate", { detail: "مكرر", assistant_message_id: "ax", conversation_id: C1 }));
    await p;
  });

  test("the answer fills in from the poll — no reopen, no extra rows", async () => {
    const h = harness();
    seedIdle(h);
    await dropMidAnswer(h);
    const page = {
      messages: [
        msg({ message_id: "a1", role: "assistant", content: "مدة الإشعار ستون يوماً" }),
        msg({ message_id: "u1", role: "user", content: Q }),
        msg({ message_id: "a0", role: "assistant", content: "جواب سابق" }),
        msg({ message_id: "u0", role: "user", content: "سؤال سابق" }),
      ],
      has_more: false,
      run_active: false,
    };
    h.cache.data.set(C1, { pages: [page], pageParams: [undefined] }); // the refetch
    h.engine.noteMessagesPage(C1, page);
    assert.deepEqual(
      items(h).map((i) => i.kind),
      ["user", "assistant", "user", "assistant"],
    );
  });
});

describe("QA N4 — the tracker survives a dropped / backgrounded stream", () => {
  async function deepSearchUntilDrop(h: ReturnType<typeof harness>, drop: "network" | "resume") {
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "planning", text: "تخطيط" }));
    s.push(frame("agent_progress", { stage: "searching", text: "البحث في الأنظمة", data: { sources: 7 } }));
    await tick();
    if (drop === "network") {
      s.fail();
    } else {
      h.clock.now += 60_000; // backgrounded, the OS killed the socket
      h.engine.onAppActive();
    }
    return promise;
  }

  for (const drop of ["network", "resume"] as const) {
    test(`${drop}: the placeholder keeps the last tracker; the answer seals it into the chip`, async () => {
      const h = harness();
      assert.deepEqual(await deepSearchUntilDrop(h, drop), { status: "detached" });
      const state = h.store.getState();
      assert.equal(state.streams[C1], undefined, "live entry gone (the poll takes over)");
      assert.equal(selectRunningAgent(state, C1), "deep_search");
      const progress = selectDeepSearchProgress(state, C1);
      assert.equal(progress?.stage, "searching");
      assert.equal(progress?.sources, 7);

      h.engine.noteMessagesPage(C1, {
        messages: [msg({ message_id: "a1", role: "assistant", content: "الجواب" })],
        has_more: false,
      });
      const after = h.store.getState();
      assert.equal(after.parked[C1], undefined);
      assert.equal(selectDeepSearchProgress(after, C1), null);
      assert.equal(after.summaries.a1?.sources, 7);
    });
  }

  test("Stop parks it too; a new send in the conversation clears it", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("agent_run_started", { agent_family: "deep_search" }));
    h.streams[0].push(frame("agent_progress", { stage: "evaluating", text: "تقييم" }));
    await tick();
    h.engine.stop(C1);
    await promise;
    assert.equal(selectDeepSearchProgress(h.store.getState(), C1)?.stage, "evaluating");

    const next = await startSend(h, "سؤال آخر");
    assert.equal(h.store.getState().parked[C1], undefined);
    assert.equal(selectDeepSearchProgress(h.store.getState(), C1), null, "the new send's own (empty) tracker");
    h.streams[1].push(frame("duplicate", { detail: "مكرر", assistant_message_id: "ax", conversation_id: C1 }));
    await next.promise;
  });

  test("a run without an agent parks nothing (generic phrase, as before)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("token", { text: "نص" }));
    await tick();
    h.streams[0].fail();
    await promise;
    assert.equal(h.store.getState().parked[C1], undefined);
    assert.equal(selectRunningAgent(h.store.getState(), C1), null);
  });

  test("a placeholder that disappears (paused turn) drops the parked tracker without a chip", async () => {
    const h = harness();
    await deepSearchUntilDrop(h, "network");
    h.engine.noteMessagesPage(C1, { messages: [], has_more: false });
    assert.equal(h.store.getState().parked[C1], undefined);
    assert.equal(h.store.getState().summaries.a1, undefined);
  });
});

describe("Stop", () => {
  test("after message_start: abort + placeholder + invalidate; partial text not saved", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("token", { text: "نص جزئي" }));
    await tick();
    h.engine.stop(C1);
    const result = await promise;
    assert.deepEqual(result, { status: "stopped" });
    assert.equal(h.cache.rows(C1)[0].content, "");
    assert.equal(h.cache.count(`invalidate:messages:${C1}`), 1);
    assert.equal(h.posts.length, 1);
  });

  test("during the pre-start recovery wait → stopped, no failure banner", async () => {
    let release!: () => void;
    const h = harness({
      sleep: (_ms, signal) =>
        new Promise((resolve, reject) => {
          release = resolve;
          signal.addEventListener("abort", () => reject(new Error("aborted")), { once: true });
        }),
    });
    const { promise } = await startSend(h);
    h.streams[0].fail();
    await tick();
    assert.equal(h.store.getState().streams[C1].phase, "recovering");
    h.engine.stop(C1);
    assert.deepEqual(await promise, { status: "stopped" });
    assert.equal(h.store.getState().errors[C1], undefined);
    void release;
  });
});

describe("parallel conversations", () => {
  test("two conversations stream side by side without crossing", async () => {
    const h = harness();
    const a = await startSend(h, "سؤال أ", C1);
    const b = await startSend(h, "سؤال ب", C2);
    const [s1, s2] = h.streams;
    s1.push(frame("message_start", START));
    s2.push(frame("message_start", { user_message_id: "u2", assistant_message_id: "a2", conversation_id: C2 }));
    s1.push(frame("token", { text: "ألف" }));
    s2.push(frame("token", { text: "باء" }));
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(h.store.getState().streams[C1].content, "ألف");
    assert.equal(h.store.getState().streams[C2].content, "باء");

    s1.push(frame("done", DONE));
    assert.equal((await a.promise).status, "done");
    assert.equal(h.store.getState().streams[C1], undefined);
    assert.equal(h.store.getState().streams[C2].content, "باء", "C2 keeps streaming");

    s2.push(frame("token", { text: " تاء" }));
    s2.push(frame("done", { ...DONE, message_id: "a2" }));
    assert.equal((await b.promise).status, "done");
    assert.equal(h.cache.rows(C2)[0].content, "باء تاء");
    assert.equal(h.cache.rows(C1)[0].content, "ألف");
  });

  test("a re-send in the SAME conversation supersedes the first", async () => {
    const h = harness();
    const first = await startSend(h, "الأول");
    const second = await startSend(h, "الثاني");
    assert.deepEqual(await first.promise, { status: "superseded" });
    assert.equal(h.cache.rows(C1).some((m) => m.content === "الأول"), false);
    h.streams[1].push(frame("message_start", START));
    h.streams[1].push(frame("token", { text: "رد" }));
    h.streams[1].push(frame("done", DONE));
    assert.equal((await second.promise).status, "done");
  });
});

describe("auto-open", () => {
  test("agent outputs open once per item; notes / attachments / null kinds never", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("workspace_item_created", { item_id: "n1", kind: "note", title: "ملاحظة", created_by: "agent" }));
    s.push(`event: workspace_item_created\ndata: {"item_id":"x1","kind":null,"title":"","created_by":null}\n\n`);
    s.push(frame("workspace_item_created", { item_id: "wi1", kind: "agent_search", title: "بحث", created_by: "agent" }));
    await tick();
    const first = h.store.getState().autoOpen[C1];
    assert.equal(first?.itemId, "wi1");
    h.store.consumeAutoOpen(C1, "wi1");

    s.push(frame("workspace_item_created", { item_id: "wi1", kind: "agent_search", title: "بحث", created_by: "agent" }));
    s.push(frame("token", { text: "نص" }));
    s.push(frame("done", { ...DONE, artifact_ids: ["wi1"] }));
    await promise;
    assert.equal(h.store.getState().autoOpen[C1], undefined, "same item never re-opens");

    // A later recovery/refetch of the same turn does not reopen it either.
    h.cache.workspace = [{ item_id: "wi1", kind: "agent_search", title: "بحث" }];
    h.engine.noteMessagesPage(C1, {
      messages: [msg({ message_id: "a1", role: "assistant", content: "نص", artifact_ids: ["wi1"] })],
      has_more: false,
    });
    await tick();
    assert.equal(h.store.getState().autoOpen[C1], undefined);
  });

  test("agent_writing opens too", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("workspace_item_created", { item_id: "d1", kind: "agent_writing", title: "مذكرة", created_by: "agent" }));
    s.push(frame("done", DONE));
    await promise;
    assert.deepEqual(h.store.getState().autoOpen[C1], { itemId: "d1", kind: "agent_writing", title: "مذكرة", seq: 1 });
  });

  test("«بحث شامل»: reports never open, the merged answer does — and `done` opens nothing more", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { searches: { total: 3, done: 0 } } }));
    s.push(frame("workspace_item_created", { item_id: "r2", kind: "agent_search", title: "تقرير 2", created_by: "agent" }));
    s.push(frame("workspace_item_created", { item_id: "r1", kind: "agent_search", title: "تقرير 1", created_by: "agent" }));
    await tick();
    assert.equal(h.store.getState().autoOpen[C1], undefined, "reports are only filed into «المخرجات»");
    assert.equal(h.cache.count(`invalidate:workspace:${C1}`), 2, "…and the list still refreshes for each");
    s.push(frame("workspace_item_created", {
      item_id: "m1", kind: "agent_search", title: "جواب مدمج", created_by: "agent", subtype: "extended_synthesis",
    }));
    await tick();
    assert.equal(h.store.getState().autoOpen[C1]?.itemId, "m1", "the merged answer opens");
    h.store.consumeAutoOpen(C1, "m1");
    s.push(frame("done", DONE));
    await promise;
    assert.equal(h.store.getState().autoOpen[C1], undefined, "a merged run opens no report at done");
  });

  test("«بحث شامل» with no merged answer: its FIRST report opens at done (owner Q3)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { searches: { total: 2, done: 0 } } }));
    s.push(frame("workspace_item_created", { item_id: "r2", kind: "agent_search", title: "تقرير 2", created_by: "agent" }));
    s.push(frame("workspace_item_created", { item_id: "r1", kind: "agent_search", title: "تقرير 1", created_by: "agent" }));
    s.push(frame("token", { text: "نص" }));
    await tick();
    assert.equal(h.store.getState().autoOpen[C1], undefined, "nothing opens mid-run");
    s.push(frame("done", { ...DONE, artifact_ids: ["r2", "r1"] }));
    await promise;
    assert.deepEqual(h.store.getState().autoOpen[C1], { itemId: "r2", kind: "agent_search", title: "تقرير 2", seq: 1 });
  });

  test("an ordinary deep search (no `data.searches`) still opens its report as it lands", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_progress", { stage: "searching", text: "" }));
    s.push(frame("workspace_item_created", {
      item_id: "r1", kind: "agent_search", title: "تقرير", created_by: "agent", subtype: "legal_synthesis",
    }));
    await tick();
    assert.equal(h.store.getState().autoOpen[C1]?.itemId, "r1");
    s.push(frame("done", DONE));
    await promise;
  });

  test("answered while detached: a merged answer is the only card the poll raises", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    await tick();
    h.streams[0].fail();
    assert.equal((await promise).status, "detached");

    // Server order: newest first — the merged answer, then its reports.
    h.cache.workspace = [
      { item_id: "m1", kind: "agent_search", title: "جواب مدمج", subtype: "extended_synthesis" },
      { item_id: "r2", kind: "agent_search", title: "تقرير 2", subtype: "legal_synthesis" },
      { item_id: "r1", kind: "agent_search", title: "تقرير 1", subtype: "legal_synthesis" },
    ];
    h.engine.noteMessagesPage(C1, {
      messages: [msg({ message_id: "a1", role: "assistant", content: "تم", artifact_ids: ["r1", "r2", "m1"] })],
      has_more: false,
    });
    await tick();
    assert.equal(h.store.getState().autoOpen[C1]?.itemId, "m1");
  });
});

describe("settledAutoOpens", () => {
  test("the outputs; a merged answer alone when there is one; never notes / null kinds", () => {
    const report = { item_id: "r", kind: "agent_search" as const, subtype: "legal_synthesis" };
    const draft = { item_id: "d", kind: "agent_writing" as const };
    const note = { item_id: "n", kind: "note" as const };
    const odd = { item_id: "x", kind: null };
    const merged = { item_id: "m", kind: "agent_search" as const, subtype: "extended_synthesis" };
    assert.deepEqual(settledAutoOpens([report, note, draft, odd]), [report, draft]);
    assert.deepEqual(settledAutoOpens([merged, report, note]), [merged]);
    assert.deepEqual(settledAutoOpens([note, odd]), []);
  });
});

describe("workspace item events", () => {
  test("updated / locked / unlocked refresh the list AND the item's detail", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("workspace_item_locked", { item_id: "d1", locked_until: "2026-10-15T10:05:00Z" }));
    s.push(frame("workspace_item_updated", { item_id: "d1" }));
    s.push(frame("workspace_item_unlocked", { item_id: "d1" }));
    s.push(frame("workspace_item_updated", { item_id: "d2" }));
    s.push(frame("done", DONE));
    await promise;
    assert.equal(h.cache.count("invalidate:item:d1"), 3);
    assert.equal(h.cache.count("invalidate:item:d2"), 1);
    assert.ok(h.cache.count(`invalidate:workspace:${C1}`) >= 4);
  });
});

describe("retry / regenerate", () => {
  test("retry removes the failed row and sends its text as a new POST", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "f1", role: "user", content: "أعد", isFailed: true })]);
    const p = h.engine.retry(C1, "f1");
    await tick();
    assert.equal(h.cache.rows(C1).some((m) => m.message_id === "f1"), false);
    assert.equal(h.posts[0].content, "أعد");
    h.streams[0].push(frame("quota_exceeded", { meter: "ord", period: "daily", used: 1, limit: 1, resets_at: "", message_ar: "حد" }));
    await p;
  });

  test("retry refused by the server keeps the failed row — its text is never lost (QA F4)", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "f1", role: "user", content: "نص لا يضيع", isFailed: true })]);
    const p = h.engine.retry(C1, "f1");
    await tick();
    h.streams[0].push(frame("quota_exceeded", { meter: "ord", period: "monthly", used: 6, limit: 5, resets_at: "", message_ar: "حد" }));
    const result = await p;
    assert.equal(result.status, "refused");
    // The composer may hold newer text: nothing is restored there…
    assert.equal(result.status === "refused" && result.restoreText, null);
    // …the failed bubble comes back instead (once — the optimistic retry row is gone).
    const users = h.cache.rows(C1).filter((m) => m.role === "user");
    assert.equal(users.length, 1);
    assert.equal(users[0].message_id, "f1");
    assert.equal(users[0].content, "نص لا يضيع");
    assert.equal(users[0].isFailed, true);
    assert.equal(users[0].isOptimistic, false);
    assert.deepEqual(h.store.getState().notices[C1]?.kind, "quota");
  });

  test("retry refused by the parallel cap also keeps the failed row", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "f1", role: "user", content: "نص ثان", isFailed: true })]);
    const p = h.engine.retry(C1, "f1");
    await tick();
    h.streams[0].push(frame("parallel_limit", { detail: "حد التوازي", limit: 1, running: 1, running_conversation_ids: [], upgrade_plan: null }));
    const result = await p;
    assert.equal(result.status === "refused" && result.reason, "parallel_limit");
    const users = h.cache.rows(C1).filter((m) => m.role === "user");
    assert.deepEqual(
      users.map((m) => [m.message_id, m.content, m.isFailed]),
      [["f1", "نص ثان", true]],
    );
  });

  test("retry answered «duplicate» does not resurrect the failed row (the server has it)", async () => {
    const h = harness();
    h.cache.seed(C1, [msg({ message_id: "f1", role: "user", content: "مكرر", isFailed: true })]);
    const p = h.engine.retry(C1, "f1");
    await tick();
    h.streams[0].push(frame("duplicate", { assistant_message_id: "a0", conversation_id: C1, detail: "رسالة مكررة" }));
    const result = await p;
    assert.equal(result.status === "refused" && result.reason, "duplicate");
    assert.equal(h.cache.rows(C1).some((m) => m.message_id === "f1"), false);
  });

  test("regenerate refused → no text restored (the question is still listed)", async () => {
    const h = harness();
    h.cache.seed(C1, [
      msg({ message_id: "a0", role: "assistant", content: "جواب" }),
      msg({ message_id: "u0", role: "user", content: "السؤال الأصلي" }),
    ]);
    const p = h.engine.regenerate(C1, "a0");
    await tick();
    h.streams[0].push(frame("quota_exceeded", { meter: "ord", period: "monthly", used: 6, limit: 5, resets_at: "", message_ar: "حد" }));
    const result = await p;
    assert.equal(result.status === "refused" && result.restoreText, null);
  });

  test("regenerate re-sends the preceding user message", async () => {
    const h = harness();
    h.cache.seed(C1, [
      msg({ message_id: "a0", role: "assistant", content: "جواب" }),
      msg({ message_id: "u0", role: "user", content: "السؤال الأصلي" }),
    ]);
    const p = h.engine.regenerate(C1, "a0");
    await tick();
    assert.equal(h.posts[0].content, "السؤال الأصلي");
    h.streams[0].push(frame("parallel_limit", { detail: "حد", limit: 1, running: 1, running_conversation_ids: [], upgrade_plan: null }));
    await p;
  });
});

describe("send — «بحث شامل» plan choice", () => {
  const CHOICE = { run_id: "r1", option: "plan" as const };
  const TAG = { kind: "agent_answer", run_id: "r1", plan_choice: "plan" };
  const QUOTA = { meter: "ord" as const, period: "daily" as const, used: 1, limit: 1, resets_at: "", message_ar: "حد" };

  test("the POST carries plan_choice; the optimistic and the confirmed rows are tagged agent_answer", async () => {
    const h = harness();
    const promise = h.engine.send({ conversationId: C1, content: "نفّذ الخطة", planChoice: CHOICE });
    await tick();
    assert.deepEqual(h.posts[0].payload, {
      content: "نفّذ الخطة",
      attachment_ids: null,
      client_features: [FOLLOW_UP_SHEET_FEATURE],
      plan_choice: CHOICE,
    });
    assert.deepEqual(h.cache.rows(C1)[0].metadata, TAG);
    h.streams[0].push(frame("message_start", START));
    await tick();
    assert.equal(h.cache.rows(C1)[0].message_id, "u1");
    assert.deepEqual(h.cache.rows(C1)[0].metadata, TAG);
    h.streams[0].push(frame("done", DONE));
    await promise;
  });

  test("a typed send carries no plan_choice and no metadata", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    assert.equal("plan_choice" in h.posts[0].payload, false);
    assert.equal(h.cache.rows(C1)[0].metadata, undefined);
    h.streams[0].push(frame("quota_exceeded", QUOTA));
    await promise;
  });

  test("refused → the label never goes back into the composer (the card's buttons come back)", async () => {
    const h = harness();
    const promise = h.engine.send({ conversationId: C1, content: "نفّذ الخطة", planChoice: CHOICE });
    await tick();
    h.streams[0].push(frame("quota_exceeded", QUOTA));
    const result = await promise;
    assert.equal(result.status === "refused" && result.restoreText, null);
    assert.equal(h.cache.rows(C1).length, 0);
  });

  test("retrying a failed plan-card answer re-sends the same choice", async () => {
    const h = harness();
    h.cache.seed(C1, [
      msg({
        message_id: "f1",
        role: "user",
        content: "نفّذ الأوفر",
        isFailed: true,
        metadata: { kind: "agent_answer", run_id: "r1", plan_choice: "cheaper" },
      }),
    ]);
    const p = h.engine.retry(C1, "f1");
    await tick();
    assert.deepEqual(h.posts[0].payload.plan_choice, { run_id: "r1", option: "cheaper" });
    h.streams[0].push(frame("quota_exceeded", QUOTA));
    await p;
  });

  test("agent_progress data.searches feeds the tracker: kept when omitted, done only goes up", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const s = h.streams[0];
    s.push(frame("message_start", START));
    s.push(frame("agent_run_started", { agent_family: "deep_search" }));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { searches: { total: 4, done: 0 } } }));
    await tick();
    assert.deepEqual(selectDeepSearchProgress(h.store.getState(), C1)?.searches, { total: 4, done: 0 });
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { sources: 9 } }));
    s.push(frame("agent_progress", { stage: "searching", text: "", data: { searches: { total: 4, done: 2 } } }));
    s.push(frame("agent_progress", { stage: "evaluating", text: "", data: { searches: { total: 4, done: 1 } } }));
    await tick();
    assert.deepEqual(selectDeepSearchProgress(h.store.getState(), C1)?.searches, { total: 4, done: 2 });
    s.push(frame("done", DONE));
    await promise;
  });
});

describe("«أسئلة المتابعة» (search_assessor_threads.md §15)", () => {
  /** Records what the engine hands the follow-up controller. */
  function sink() {
    const calls: string[] = [];
    const questions: { conversationId: string; messageId: string; questions: FollowUpQuestion[] }[] = [];
    const followUps: FollowUpSink = {
      questions: (conversationId, messageId, qs) => {
        calls.push(`questions:${conversationId}:${messageId}:${qs.length}`);
        questions.push({ conversationId, messageId, questions: qs });
      },
      pending: (conversationId, messageId, options) => {
        calls.push(`pending:${conversationId}:${messageId}:${options?.autoOpen === false ? "list" : "open"}`);
      },
      sendStarted: (conversationId) => {
        calls.push(`send:${conversationId}`);
      },
      reset: () => {
        calls.push("reset");
      },
    };
    return { followUps, calls, questions };
  }

  const Q1 = "11111111-1111-4111-8111-111111111111";
  const Q2 = "22222222-2222-4222-8222-222222222222";
  // The event's rows as the wire carries them: each with its own `message_id`
  // and `created_at`.
  const ASKED_AT = "2026-12-09T10:00:00Z";
  const ROWS = [
    {
      question_id: Q1,
      message_id: "a1",
      text: "ما تاريخ التبليغ؟",
      kind: "fact",
      priority: 3,
      options: [],
      document: "",
      seq: 1,
      status: "open",
      created_at: ASKED_AT,
    },
    {
      question_id: Q2,
      message_id: "a1",
      text: "أي المسارين تريد؟",
      kind: "fork",
      priority: 2,
      options: [
        { label: "الفسخ", description: "ينهي العقد" },
        { label: "التنفيذ", description: "يُلزم الطرف الآخر" },
      ],
      document: "",
      seq: 2,
      status: "open",
      created_at: ASKED_AT,
    },
  ];
  /** Rows straight off the wire — untyped until the parser has seen them. */
  const wire = (rows: unknown[]) => rows as unknown as FollowUpQuestion[];

  test("EVERY send declares the sheet (`client_features`), typed or not", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    assert.deepEqual(h.posts[0].payload.client_features, [FOLLOW_UP_SHEET_FEATURE]);
    assert.equal("question_answers" in h.posts[0].payload, false);
    assert.equal("skipped_question_ids" in h.posts[0].payload, false);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("token", { text: "جواب" }));
    h.streams[0].push(frame("done", DONE));
    await promise;

    // A regenerate is a send too.
    h.cache.seed(C1, [
      msg({ message_id: "a1", role: "assistant", content: "جواب" }),
      msg({ message_id: "u1", role: "user", content: "ما حكم الشفعة؟" }),
    ]);
    const again = h.engine.regenerate(C1, "a1");
    await tick();
    assert.deepEqual(h.posts[1].payload.client_features, [FOLLOW_UP_SHEET_FEATURE]);
    h.streams[1].push(frame("quota_exceeded", { meter: "ord", period: "daily", used: 1, limit: 1, resets_at: "", message_ar: "حد" }));
    await again;
  });

  test("`follow_up_questions` after the tokens → parsed rows go to the sink with the reply's id; the turn still ends normally", async () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    const { promise } = await startSend(h);
    assert.deepEqual(s.calls, [`send:${C1}`]);
    const stream = h.streams[0];
    stream.push(frame("message_start", START));
    stream.push(frame("token", { text: "الخلاصة" }));
    stream.push(frame("follow_up_questions", { message_id: "a1", questions: wire([...ROWS, { text: "بلا معرّف" }, null]) }));
    stream.push(frame("next_steps", { items: [{ kind: "draft", label: "صياغة مذكرة", prompt: "اكتب مذكرة" }] }));
    stream.push(frame("done", DONE));
    const result = await promise;

    assert.deepEqual(result, { status: "done", assistantMessageId: "a1" });
    assert.deepEqual(s.calls, [`send:${C1}`, `questions:${C1}:a1:2`]);
    // «حاسم» first; the malformed rows were dropped, the choices kept.
    assert.deepEqual(
      s.questions[0].questions.map((q) => [q.question_id, q.priority, q.status, q.options.length]),
      [
        [Q1, 3, "open", 0],
        [Q2, 2, "open", 2],
      ],
    );
    // Each row keeps its own reply id and date.
    assert.deepEqual(
      s.questions[0].questions.map((q) => [q.message_id, q.created_at]),
      [
        ["a1", ASKED_AT],
        ["a1", ASKED_AT],
      ],
    );
    assert.equal(h.cache.rows(C1)[0].content, "الخلاصة");
    assert.equal(h.cache.rows(C1)[0].metadata?.next_steps?.length, 1);
    // The list is refetched when the turn ends.
    assert.equal(h.cache.count(`invalidate:follow-ups:${C1}`), 1);
  });

  test("an event without a message id belongs to the reply being written; an empty list opens nothing", async () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    const { promise } = await startSend(h);
    const stream = h.streams[0];
    stream.push(frame("message_start", START));
    stream.push(frame("follow_up_questions", { message_id: "", questions: wire([]) }));
    stream.push(frame("follow_up_questions", { message_id: "", questions: wire([ROWS[0]]) }));
    stream.push(frame("done", DONE));
    await promise;
    assert.deepEqual(s.calls, [`send:${C1}`, `questions:${C1}:a1:1`]);
  });

  test("`follow_up_questions_pending` → the sink polls for that reply", async () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    const { promise } = await startSend(h);
    const stream = h.streams[0];
    stream.push(frame("message_start", START));
    stream.push(frame("token", { text: "الخلاصة" }));
    stream.push(frame("follow_up_questions_pending", { message_id: "a1" }));
    stream.push(frame("done", DONE));
    await promise;
    assert.deepEqual(s.calls, [`send:${C1}`, `pending:${C1}:a1:open`]);
  });

  test("an engine without a sink ignores both events (and unknown event names never reach it)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    const stream = h.streams[0];
    stream.push(frame("message_start", START));
    stream.push(frame("follow_up_questions", { message_id: "a1", questions: wire(ROWS) }));
    stream.push(frame("follow_up_questions_pending", { message_id: "a1" }));
    stream.push('event: some_future_event\ndata: {"x":1}\n\n');
    stream.push(frame("token", { text: "جواب" }));
    stream.push(frame("done", DONE));
    assert.deepEqual(await promise, { status: "done", assistantMessageId: "a1" });
    assert.equal(h.cache.rows(C1)[0].content, "جواب");
  });

  test("the sheet's message: answers + skipped ids ride on the POST; the list is parked when the server takes it", async () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    let released = 0;
    const promise = h.engine.send({
      conversationId: C1,
      content: "السؤال من ريحان: أي المسارين تريد؟\nالجواب من المستخدم: الفسخ",
      attachmentIds: ["doc1"],
      followUp: { answers: [{ question_id: Q2, choice: "الفسخ" }], skippedIds: [Q1] },
      onCommitted: () => (released += 1),
    });
    await tick();
    const payload = h.posts[0].payload;
    assert.deepEqual(payload.question_answers, [{ question_id: Q2, choice: "الفسخ" }]);
    assert.deepEqual(payload.skipped_question_ids, [Q1]);
    assert.deepEqual(payload.attachment_ids, ["doc1"]);
    assert.deepEqual(payload.client_features, [FOLLOW_UP_SHEET_FEATURE]);
    // Nothing is touched before the server took the message.
    assert.equal(h.cache.log.some((l) => l.startsWith("park:follow-ups")), false);

    h.streams[0].push(frame("message_start", START));
    await tick();
    assert.equal(released, 1);
    assert.equal(h.cache.count(`park:follow-ups:${C1}:${Q2}`), 1);
    h.streams[0].push(frame("token", { text: "نكمل" }));
    h.streams[0].push(frame("done", DONE));
    await promise;
    assert.equal(h.posts.length, 1);
  });

  test("any message parks the open questions (no answers → nothing leaves the list)", async () => {
    const h = harness();
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    await tick();
    assert.equal(h.cache.count(`park:follow-ups:${C1}:`), 1);
    h.streams[0].push(frame("done", DONE));
    await promise;
  });

  test("a refused answer message hands no text back and parks nothing", async () => {
    const h = harness();
    const promise = h.engine.send({
      conversationId: C1,
      content: "السؤال من ريحان: أي المسارين تريد؟\nالجواب من المستخدم: الفسخ",
      followUp: { answers: [{ question_id: Q2, choice: "الفسخ" }], skippedIds: [] },
    });
    await tick();
    h.streams[0].push(frame("quota_exceeded", { meter: "ord", period: "daily", used: 1, limit: 1, resets_at: "", message_ar: "حد" }));
    const result = await promise;
    assert.equal(result.status, "refused");
    assert.equal(result.status === "refused" ? result.restoreText : "?", null);
    assert.equal(h.cache.log.some((l) => l.startsWith("park:follow-ups")), false);
    assert.equal(h.cache.rows(C1).length, 0);
  });

  test("«إعادة المحاولة» on a failed answer message sends the same answers again", async () => {
    const followUp = { answers: [{ question_id: Q2, choice: "الفسخ" }], skippedIds: [Q1] };
    const h = harness({
      openStream: async () => {
        throw new StreamNotSentError(new ApiError({ kind: "http", status: 422, message: "تعذّر" }));
      },
    });
    const first = await h.engine.send({ conversationId: C1, content: "السؤال من ريحان: أي المسارين تريد؟\nالجواب من المستخدم: الفسخ", followUp });
    assert.equal(first.status, "failed");
    const failed = h.cache.rows(C1)[0];
    assert.equal(failed.isFailed, true);

    // Still refused by the transport: the failed row is new, its payload kept.
    const second = await h.engine.retry(C1, failed.message_id);
    assert.equal(second.status, "failed");
    assert.deepEqual(h.posts[1].payload.question_answers, followUp.answers);
    assert.deepEqual(h.posts[1].payload.skipped_question_ids, followUp.skippedIds);
    const failedAgain = h.cache.rows(C1)[0];
    await h.engine.retry(C1, failedAgain.message_id);
    assert.deepEqual(h.posts[2].payload.question_answers, followUp.answers);

    // A typed message that failed carries none.
    const typed = await h.engine.send({ conversationId: C2, content: "سؤال" });
    assert.equal(typed.status, "failed");
    await h.engine.retry(C2, h.cache.rows(C2)[0].message_id);
    assert.equal("question_answers" in h.posts[h.posts.length - 1].payload, false);
  });

  test("a reply that arrives by poll (stream lost) refreshes the list and never raises the sheet", async () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    const { promise } = await startSend(h);
    h.streams[0].push(frame("message_start", START));
    await tick();
    h.streams[0].fail();
    assert.deepEqual(await promise, { status: "detached" });
    const before = h.cache.count(`invalidate:follow-ups:${C1}`);

    h.engine.noteMessagesPage(C1, {
      messages: [
        msg({ message_id: "a1", role: "assistant", content: "الخلاصة", metadata: { follow_up_questions_pending: true } }),
        msg({ message_id: "u1", role: "user", content: "ما حكم الشفعة؟" }),
      ],
      has_more: false,
    });
    assert.equal(h.cache.count(`invalidate:follow-ups:${C1}`), before + 1);
    // Still being drafted server-side: polled into the list only.
    assert.deepEqual(s.calls, [`send:${C1}`, `pending:${C1}:a1:list`]);
  });

  test("reset (sign-out) resets the sink", () => {
    const s = sink();
    const h = harness({ followUps: s.followUps });
    h.engine.reset();
    assert.deepEqual(s.calls, ["reset"]);
  });
});

test("reset aborts in-flight sends and clears state", async () => {
  const h = harness();
  const { promise } = await startSend(h);
  h.streams[0].push(frame("message_start", START));
  await tick();
  h.engine.reset();
  assert.equal((await promise).status, "superseded");
  assert.deepEqual(h.store.getState().streams, {});
  assert.equal(h.engine.isSending(C1), false);
});

describe("onQueued — a new chat moves to its conversation once the bubble is there", () => {
  test("fires once, after the optimistic row is cached and before the POST", async () => {
    const h = harness();
    h.cache.seed(C1, []); // a just-created conversation (useCreateConversation seeds it empty)
    const seen: { rows: number; optimistic: boolean; posts: number }[] = [];
    const promise = h.engine.send({
      conversationId: C1,
      content: "سؤالي الأول",
      onQueued: () => {
        const rows = h.cache.rows(C1);
        seen.push({ rows: rows.length, optimistic: rows[0]?.isOptimistic === true, posts: h.posts.length });
      },
    });
    await tick();
    assert.deepEqual(seen, [{ rows: 1, optimistic: true, posts: 0 }]);

    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("done", DONE));
    assert.equal((await promise).status, "done");
    assert.equal(seen.length, 1, "never again");
  });

  test("a refusal still reports queued first (the screen moves back on the result)", async () => {
    const h = harness();
    h.cache.seed(C1, []);
    let queued = 0;
    const promise = h.engine.send({ conversationId: C1, content: "نص", onQueued: () => (queued += 1) });
    await tick();
    assert.equal(queued, 1);
    h.streams[0].push(
      frame("quota_exceeded", { meter: "ord", period: "daily", used: 1, limit: 1, resets_at: "", message_ar: "حد" }),
    );
    const result = await promise;
    assert.equal(result.status, "refused");
    assert.equal(h.cache.rows(C1).length, 0, "the bubble is gone again");
  });

  test("a throwing callback never stops the send", async () => {
    const h = harness();
    const promise = h.engine.send({
      conversationId: C1,
      content: "نص",
      onQueued: () => {
        throw new Error("boom");
      },
    });
    await tick();
    assert.equal(h.posts.length, 1);
    h.streams[0].push(frame("message_start", START));
    h.streams[0].push(frame("done", DONE));
    assert.equal((await promise).status, "done");
  });
});
