/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { NO_MERGE_TEXT_AR, fillPercent } from "@contracts";

import {
  DONE_LINE,
  applyProgress,
  deepSearchCardState,
  deepSearchCells,
  deepSearchDetail,
  deepSearchExtras,
  deepSearchLiveLabel,
  deepSearchPhrases,
  formatSearches,
  formatSearchesShort,
  markStepStart,
  mergeSearches,
  type DeepSearchProgressState,
} from "../deep-search-progress";

// «بحث شامل» — `data.searches` on agent_progress (web chat-store
// `mergeSearches` + DeepSearchProgress `formatSearchesAr`).

describe("mergeSearches", () => {
  test("a missing or malformed block keeps the previous value", () => {
    const prev = { total: 4, done: 1 };
    assert.equal(mergeSearches(prev, undefined), prev);
    assert.equal(mergeSearches(prev, null), prev);
    assert.equal(mergeSearches(prev, { total: 0, done: 0 }), prev);
    assert.equal(mergeSearches(prev, { total: "4", done: 1 }), prev);
    assert.equal(mergeSearches(prev, { total: Number.NaN, done: 1 }), prev);
    assert.equal(mergeSearches(null, { done: 1 }), null);
  });

  test("done only goes up and never passes total", () => {
    assert.deepEqual(mergeSearches(null, { total: 4, done: 0 }), { total: 4, done: 0 });
    assert.deepEqual(mergeSearches({ total: 4, done: 2 }, { total: 4, done: 1 }), { total: 4, done: 2 });
    assert.deepEqual(mergeSearches({ total: 4, done: 2 }, { total: 4, done: 9 }), { total: 4, done: 4 });
    assert.deepEqual(mergeSearches(null, { total: 3.4, done: -2 }), { total: 3, done: 0 });
  });
});

describe("applyProgress — searches", () => {
  test("an ordinary deep search has none; an event without the block keeps the last one", () => {
    const first = applyProgress(null, { stage: "planning", text: "" }, 0);
    assert.equal(first.searches, null);
    const withSearches = applyProgress(first, { stage: "searching", data: { searches: { total: 3, done: 1 } } }, 1);
    assert.deepEqual(withSearches.searches, { total: 3, done: 1 });
    const later = applyProgress(withSearches, { stage: "searching", data: { sources: 12 } }, 2);
    assert.deepEqual(later.searches, { total: 3, done: 1 });
    assert.equal(later.sources, 12);
  });
});

describe("formatSearches", () => {
  test("Arabic agreement like the web, Latin digits", () => {
    assert.equal(formatSearches({ total: 2, done: 0 }), "بحثان متوازيان · اكتمل 0");
    assert.equal(formatSearches({ total: 4, done: 1 }), "4 بحوث متوازية · اكتمل 1");
    assert.equal(formatSearches({ total: 10, done: 10 }), "10 بحوث متوازية · اكتمل 10");
    assert.equal(formatSearches({ total: 11, done: 3 }), "11 بحثًا متوازيًا · اكتمل 3");
    assert.doesNotMatch(formatSearches({ total: 12, done: 7 }), /[٠-٩۰-۹]/);
  });
});

// The card (web DeepSearchProgress): «بحث عميق» 3 + 2, «بحث شامل» 3 + 3 with
// «دمج المصادر» derived client-side, per-cell bars, rotating phrases.

function run(patch: Partial<DeepSearchProgressState>): DeepSearchProgressState {
  return {
    stage: "planning",
    text: null,
    sources: 0,
    queries: 0,
    topicsSeen: 0,
    searches: null,
    startedAt: 0,
    log: [],
    ...patch,
  };
}

describe("deepSearchCells", () => {
  test("«بحث عميق»: five cells, 3 + 2, a dashed seam before evaluation", () => {
    const progress = run({ stage: "evaluating" });
    const card = deepSearchCardState(progress);
    assert.equal(card.extended, false);
    const cells = deepSearchCells(progress, card, { planning: 0, searching: 10_000, evaluating: 20_000 }, 30_000);
    assert.deepEqual(
      cells.map((c) => [c.key, c.span, c.status]),
      [
        ["planning", 2, "done"],
        ["searching", 2, "active"],
        ["evaluating", 2, "active"],
        ["aggregating", 3, "pending"],
        ["writing", 3, "pending"],
      ],
    );
    assert.deepEqual(
      cells.map((c) => c.seamBefore),
      [false, false, true, false, false],
    );
    assert.equal(cells[0].fill, 100);
    assert.ok(cells[1].fill > 0 && cells[1].fill < 100, "searching keeps creeping beside evaluation");
    assert.equal(cells[3].fill, 0);
    assert.deepEqual(
      cells.map((c) => c.label),
      ["تخطيط البحث", "البحث في الأنظمة والأحكام", "تقييم النتائج وترتيبها", "كتابة الإجابة", "عرض الإجابة"],
    );
  });

  test("searching with no start of its own creeps from evaluation's", () => {
    const progress = run({ stage: "evaluating" });
    const card = deepSearchCardState(progress);
    const cells = deepSearchCells(progress, card, { evaluating: 0 }, 20_000);
    assert.equal(cells[1].fill, fillPercent("active", 20_000, 35_000), "20 s on searching's own 35 s constant");
    assert.equal(cells[2].fill, fillPercent("active", 20_000, 20_000));
    const unseen = deepSearchCells(progress, card, {}, 20_000);
    assert.equal(unseen[1].fill, 0, "no start at all → starts now");
  });

  test("«بحث شامل»: six cells 3 + 3; merging is active once every search is done", () => {
    const progress = run({ stage: "aggregating", searches: { total: 3, done: 3 }, text: "دمج التقارير" });
    const card = deepSearchCardState(progress);
    assert.equal(card.extended, true);
    assert.equal(card.merging, true);
    assert.equal(card.activeKey, "merging");
    const cells = deepSearchCells(progress, card, {}, 0);
    assert.deepEqual(
      cells.map((c) => [c.key, c.span, c.status]),
      [
        ["planning", 2, "done"],
        ["searching", 2, "done"],
        ["evaluating", 2, "done"],
        ["aggregating", 2, "done"],
        ["merging", 2, "active"],
        ["writing", 2, "pending"],
      ],
    );
    assert.equal(cells[3].label, "كتابة التقارير");
    assert.equal(cells[4].label, "دمج المصادر");
    assert.equal(deepSearchLiveLabel(card), "دمج المصادر");
  });

  test("«بحث شامل»: one report only (NO_MERGE_TEXT_AR) → no merge, reports still active", () => {
    const progress = run({ stage: "aggregating", searches: { total: 3, done: 3 }, text: NO_MERGE_TEXT_AR });
    const card = deepSearchCardState(progress);
    assert.equal(card.merging, false);
    assert.equal(card.activeKey, "aggregating");
    const pending = run({ stage: "aggregating", searches: { total: 3, done: 2 } });
    assert.equal(deepSearchCardState(pending).merging, false);
  });

  test("done: every cell full, no active step, the done line", () => {
    const progress = run({ stage: "done", text: "x" });
    const card = deepSearchCardState(progress);
    assert.equal(card.isDone, true);
    assert.equal(card.activeKey, null);
    assert.ok(deepSearchCells(progress, card, {}, 0).every((c) => c.status === "done" && c.fill === 100));
    assert.equal(deepSearchDetail(progress, card, 0), DONE_LINE);
    assert.equal(deepSearchLiveLabel(card), DONE_LINE);
  });
});

describe("deepSearchDetail", () => {
  test("the active step's phrase rotates; writing shows the backend's own line", () => {
    const planning = run({ stage: "planning", text: "ignored" });
    const card = deepSearchCardState(planning);
    assert.equal(deepSearchDetail(planning, card, 0), "تحليل السؤال…");
    assert.equal(deepSearchDetail(planning, card, 4), "تحديد نطاق البحث…");
    const writing = run({ stage: "writing", text: "إعداد الملخّص" });
    assert.equal(deepSearchPhrases(deepSearchCardState(writing)), undefined);
    assert.equal(deepSearchDetail(writing, deepSearchCardState(writing), 2), "إعداد الملخّص");
    const silent = run({ stage: "writing" });
    assert.equal(deepSearchDetail(silent, deepSearchCardState(silent), 0), "");
  });

  test("«بحث شامل» has its own planning and merging phrases", () => {
    const planning = run({ stage: "planning", searches: { total: 4, done: 0 } });
    assert.deepEqual(deepSearchPhrases(deepSearchCardState(planning)), ["تجهيز البحوث المتوازية…"]);
    const merging = run({ stage: "aggregating", searches: { total: 4, done: 4 } });
    assert.equal(deepSearchDetail(merging, deepSearchCardState(merging), 0), "دمج التقارير في جواب واحد…");
  });
});

describe("markStepStart", () => {
  test("records a step's first sighting once; same object otherwise", () => {
    const a = markStepStart({}, "planning", 5);
    assert.deepEqual(a, { planning: 5 });
    assert.equal(markStepStart(a, "planning", 9), a);
    assert.equal(markStepStart(a, null, 9), a);
    assert.deepEqual(markStepStart(a, "searching", 9), { planning: 5, searching: 9 });
  });
});

describe("deepSearchExtras", () => {
  test("«بحث عميق»: sources from 380 px up", () => {
    const progress = run({ stage: "searching", sources: 24 });
    assert.deepEqual(deepSearchExtras(progress, 393), { searches: null, sources: "24 مصدرًا" });
    assert.deepEqual(deepSearchExtras(progress, 375), { searches: null, sources: null });
    assert.deepEqual(deepSearchExtras(run({ stage: "searching" }), 430), { searches: null, sources: null });
  });

  test("«بحث شامل» on a phone: the short searches count, no sources", () => {
    const progress = run({ stage: "searching", sources: 2, searches: { total: 4, done: 1 } });
    assert.deepEqual(deepSearchExtras(progress, 430), { searches: "اكتمل 1 من 4", sources: null });
    assert.deepEqual(deepSearchExtras(progress, 700), { searches: "4 بحوث متوازية · اكتمل 1", sources: "مصدران" });
  });

  test("formatSearchesShort — Latin digits", () => {
    assert.equal(formatSearchesShort({ total: 12, done: 7 }), "اكتمل 7 من 12");
  });
});
