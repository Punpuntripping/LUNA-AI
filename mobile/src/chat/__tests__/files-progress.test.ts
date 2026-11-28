/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { filesCard } from "../files-progress";

// «تجهيز المستندات» — the web FilesProgress card: five cells (3 + 2), each its
// own bar, a step ✓ only once a later step really started.

describe("filesCard", () => {
  test("no slice yet: the first step, timer at zero, nothing filled", () => {
    const card = filesCard(null, 5_000);
    assert.equal(card.detail, "ريحان يستخرج المستندات");
    assert.equal(card.liveLabel, "استخراج المستندات");
    assert.equal(card.elapsedMs, 0);
    assert.deepEqual(
      card.cells.map((c) => [c.key, c.status, c.span]),
      [
        ["extracting", "active", 2],
        ["summarizing", "pending", 2],
        ["arranging", "pending", 2],
        ["organizing", "pending", 3],
        ["threads", "pending", 3],
      ],
    );
    assert.ok(card.cells.every((c) => c.fill === 0 && !c.seamBefore));
  });

  test("a later step: earlier cells full (skipped ones too), the active one creeps", () => {
    const card = filesCard(
      { stage: "arranging", startedAt: 1_000, stageStarts: { extracting: 1_000, arranging: 31_000 } },
      76_000,
    );
    assert.equal(card.detail, "ريحان يرتب المستندات");
    assert.equal(card.liveLabel, "ترتيب المستندات");
    assert.equal(card.elapsedMs, 75_000);
    const [extracting, summarizing, arranging, organizing] = card.cells;
    assert.equal(extracting.fill, 100);
    assert.equal(summarizing.status, "done", "skipped: fills when a later step starts");
    assert.equal(summarizing.fill, 100);
    assert.equal(arranging.status, "active");
    assert.ok(arranging.fill > 80 && arranging.fill < 100, `45 s into a 45 s step ≈ 92% (got ${arranging.fill})`);
    assert.equal(organizing.fill, 0);
  });

  test("one-word names for phones", () => {
    assert.deepEqual(
      filesCard(null, 0).cells.map((c) => c.short),
      ["الاستخراج", "التلخيص", "الترتيب", "التنظيم", "الخيوط"],
    );
  });
});
