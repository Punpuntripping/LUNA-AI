/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { applyOcrProgress, type ExtractingState } from "../extracting";

// «تجهيز المستندات» — the web chat-store `setExtractingDocuments` rules.

describe("applyOcrProgress", () => {
  test("the first step starts the card's clock and its own bar", () => {
    assert.deepEqual(applyOcrProgress(null, { phase: "extracting", stage: "summarizing" }, 1_000), {
      stage: "summarizing",
      startedAt: 1_000,
      stageStarts: { summarizing: 1_000 },
    });
  });

  test("no stage (an older backend) = OCR, like the web", () => {
    assert.equal(applyOcrProgress(null, { phase: "extracting" }, 0)?.stage, "extracting");
    assert.equal(applyOcrProgress(null, { phase: "extracting", stage: null }, 0)?.stage, "extracting");
  });

  test("later steps advance; an earlier one never walks the card back", () => {
    const a = applyOcrProgress(null, { phase: "extracting", stage: "extracting" }, 0)!;
    const b = applyOcrProgress(a, { phase: "extracting", stage: "organizing" }, 5_000)!;
    assert.equal(b.stage, "organizing");
    assert.equal(b.startedAt, 0);
    assert.deepEqual(b.stageStarts, { extracting: 0, organizing: 5_000 }, "skipped steps get no start");
    const c = applyOcrProgress(b, { phase: "extracting", stage: "summarizing" }, 6_000);
    assert.equal(c, b, "out of order: unchanged (same object, no re-render)");
  });

  test("a repeated event returns the same state", () => {
    const a = applyOcrProgress(null, { phase: "extracting", stage: "threads" }, 0)!;
    assert.equal(applyOcrProgress(a, { phase: "extracting", stage: "threads" }, 9_000), a);
  });

  test("an unknown stage keeps the current step (OCR when nothing ran yet)", () => {
    const a: ExtractingState = { stage: "arranging", startedAt: 0, stageStarts: { arranging: 0 } };
    assert.equal(applyOcrProgress(a, { phase: "extracting", stage: "something_new" }, 1)?.stage, "arranging");
    assert.equal(applyOcrProgress(null, { phase: "extracting", stage: "something_new" }, 1)?.stage, "extracting");
    assert.equal(applyOcrProgress(null, { phase: "extracting", stage: 7 }, 1)?.stage, "extracting");
  });

  test("done (or any other phase) clears it", () => {
    const a = applyOcrProgress(null, { phase: "extracting" }, 0);
    assert.equal(applyOcrProgress(a, { phase: "done" }, 1), null);
    assert.equal(applyOcrProgress(a, { phase: "paused" }, 1), null);
    assert.equal(applyOcrProgress(null, {}, 1), null);
  });
});
