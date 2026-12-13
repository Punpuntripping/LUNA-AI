import assert from "node:assert/strict";
import { test } from "node:test";

import type { AngleMapDocument } from "../contracts/angles";
import {
  citedThreadCount,
  hasFileRefTag,
  openableCitedFiles,
} from "../source-menu";

/**
 * «افتح …» under an answer — the web button's shape, its «من مستنداتك» rows and
 * its «الخيوط» count (.claude/plans/sources_button_outputs.md §1).
 *
 * Run:  cd frontend && npx tsx --test lib/__tests__/source-menu.test.ts
 */

test("a body cites a file only through an F-tag; library [n] never counts", () => {
  assert.equal(hasFileRefTag("يجب على المدعي [F3·S7] أن …"), true);
  assert.equal(hasFileRefTag("كما في المستند [F2]."), true);
  assert.equal(hasFileRefTag("[f-3-s07] و [F3·S7، F3·S9]"), true);
  assert.equal(hasFileRefTag("المادة 74 [4] و [4,17]"), false);
  assert.equal(hasFileRefTag(""), false);
  assert.equal(hasFileRefTag(null), false);
  assert.equal(hasFileRefTag(undefined), false);
  // No `lastIndex` carried between calls (a global regex would alternate).
  for (let i = 0; i < 3; i++) assert.equal(hasFileRefTag("نص [F1]"), true);
});

const FILES = [
  { wi_seq: 3, doc_title: "صحيفة الدعوى", section_count: 2 },
  { wi_seq: 1, doc_title: "العقد", section_count: 0 },
  { wi_seq: 9, doc_title: "ملف محذوف من المحادثة", section_count: 1 },
];

test("a cited file opens its attachment card; one with no card is left out", () => {
  const byWi = new Map([
    [1, "att-1"],
    [3, "att-3"],
  ]);
  assert.deepEqual(openableCitedFiles(FILES, byWi), [
    { wi_seq: 3, doc_title: "صحيفة الدعوى", section_count: 2, itemId: "att-3" },
    { wi_seq: 1, doc_title: "العقد", section_count: 0, itemId: "att-1" },
  ]);
  assert.deepEqual(openableCitedFiles([], byWi), []);
  assert.deepEqual(openableCitedFiles(FILES, new Map()), []);
});

function doc(index: number, item_id: string, wi_seq: number | null): AngleMapDocument {
  return { index, item_id, title: item_id, doc_type: null, wi_seq };
}

test("«الخيوط»: threads of the maps holding a cited file; a shared map counts once", () => {
  const maps = [
    // Both cited files in ONE map (one message group) → counted once.
    { map_id: "m1", documents: [doc(1, "att-3", 3), doc(2, "att-1", 1)], angle_count: 7 },
    // A map of files the answer does not cite.
    { map_id: "m2", documents: [doc(1, "att-5", 5)], angle_count: 4 },
    // Matched by WI number when the item id differs (a re-attached copy).
    { map_id: "m3", documents: [doc(1, "other", 3)], angle_count: 2 },
  ];
  const files = [
    { wi_seq: 3, itemId: "att-3" },
    { wi_seq: 1, itemId: "att-1" },
  ];
  assert.equal(citedThreadCount(maps, files), 9);
  assert.equal(citedThreadCount(maps.slice(0, 1), files), 7);
  // The same map listed twice is still one map.
  assert.equal(citedThreadCount([maps[0], maps[0]], files), 7);
});

test("no row: no cited file, no map (free plan), or a map with no threads", () => {
  const maps = [{ map_id: "m1", documents: [doc(1, "att-3", 3)], angle_count: 6 }];
  assert.equal(citedThreadCount(maps, []), 0);
  assert.equal(citedThreadCount([], [{ wi_seq: 3, itemId: "att-3" }]), 0);
  assert.equal(
    citedThreadCount(
      [{ map_id: "m1", documents: [doc(1, "att-3", 3)], angle_count: 0 }],
      [{ wi_seq: 3, itemId: "att-3" }],
    ),
    0,
  );
  // A document with no WI number matches by item id only.
  assert.equal(
    citedThreadCount(
      [{ map_id: "m1", documents: [doc(1, "x", null)], angle_count: 5 }],
      [{ wi_seq: 3, itemId: "att-3" }],
    ),
    0,
  );
});
