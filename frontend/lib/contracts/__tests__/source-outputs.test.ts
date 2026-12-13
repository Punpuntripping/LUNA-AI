import assert from "node:assert/strict";
import { test } from "node:test";

import type { FileRefRow } from "../file-refs";
import {
  SOURCE_OUTPUTS_AR,
  citedSourceFiles,
  isOutputCard,
  orderSourceIds,
  type SourceCardInfo,
} from "../source-outputs";

const CARDS: Record<string, SourceCardInfo> = {
  merged: { kind: "agent_search", subtype: "extended_synthesis" },
  deep1: { kind: "agent_search", subtype: "legal_synthesis" },
  deep2: { kind: "agent_search", subtype: "legal_synthesis" },
  quick: { kind: "agent_search", subtype: null },
  draft: { kind: "agent_writing", subtype: "defense_brief" },
  pins: { kind: "pinned_texts", subtype: "pinned_texts" },
  memo: { kind: "note", subtype: "memo" },
  file: { kind: "attachment" },
  summary: { kind: "convo_context" },
  refs: { kind: "references" },
};
const lookup = (id: string) => CARDS[id];

test("outputs = every search card (quick search included) and every draft", () => {
  for (const id of ["merged", "deep1", "quick", "draft"]) assert.ok(isOutputCard(CARDS[id]), id);
  for (const id of ["pins", "memo", "file", "summary", "refs"]) assert.ok(!isOutputCard(CARDS[id]), id);
});

test("supporting cards leave the button", () => {
  assert.deepEqual(orderSourceIds(["deep1", "pins"], [], lookup), ["deep1"]);
  assert.deepEqual(orderSourceIds(["deep1", "memo", "pins"], ["summary"], lookup), ["deep1"]);
});

test("quick search stays when it sits beside another output (owner 12-13)", () => {
  assert.deepEqual(orderSourceIds(["quick", "pins"], ["deep1"], lookup), ["quick", "deep1"]);
});

test("«البحث الشامل» first, then this turn, then earlier outputs", () => {
  assert.deepEqual(
    orderSourceIds(["deep1", "deep2", "merged", "pins"], [], lookup),
    ["merged", "deep1", "deep2"],
  );
  // A follow-up leaning on an earlier «بحث شامل»: it still comes first.
  assert.deepEqual(orderSourceIds(["draft"], ["deep1", "merged"], lookup), [
    "merged",
    "draft",
    "deep1",
  ]);
});

test("a reply with no output keeps every card (Q1)", () => {
  assert.deepEqual(orderSourceIds(["memo"], [], lookup), ["memo"]);
  assert.deepEqual(orderSourceIds(["memo", "pins"], [], lookup), ["memo", "pins"]);
});

test("nothing while the card list is loading; duplicates and blanks ignored", () => {
  assert.deepEqual(orderSourceIds(["deep1", "pins"], [], null), []);
  assert.deepEqual(orderSourceIds([], [], lookup), []);
  assert.deepEqual(orderSourceIds(["deep1", ""], ["deep1"], lookup), ["deep1"]);
});

test("an unknown id (deleted card) counts as supporting material", () => {
  assert.deepEqual(orderSourceIds(["deep1", "gone"], [], lookup), ["deep1"]);
  assert.deepEqual(orderSourceIds(["gone"], [], lookup), ["gone"]);
});

function row(wi_seq: number, section_seq: number | null, available = true): FileRefRow {
  return {
    n: 1,
    ref_id: section_seq == null ? `F${wi_seq}` : `F${wi_seq}.S${section_seq}`,
    wi_seq,
    section_seq,
    page_from: null,
    page_to: null,
    doc_title: `ملف ${wi_seq}`,
    what: "",
    owner: "",
    brought_by: "",
    available,
  };
}

test("cited files: distinct sections across outputs, first-seen order, deleted dropped", () => {
  const files = citedSourceFiles([
    [row(3, 7), row(3, 2), row(1, null)],
    null,
    [row(3, 7), row(5, 1, false), row(2, 4)],
  ]);
  assert.deepEqual(files, [
    { wi_seq: 3, doc_title: "ملف 3", section_count: 2 },
    { wi_seq: 1, doc_title: "ملف 1", section_count: 0 },
    { wi_seq: 2, doc_title: "ملف 2", section_count: 1 },
  ]);
  assert.deepEqual(citedSourceFiles([]), []);
});

test("Arabic counts, Latin digits", () => {
  assert.equal(SOURCE_OUTPUTS_AR.sections(0), "المستند كاملاً");
  assert.equal(SOURCE_OUTPUTS_AR.sections(1), "قسم واحد");
  assert.equal(SOURCE_OUTPUTS_AR.sections(2), "قسمان");
  assert.equal(SOURCE_OUTPUTS_AR.sections(3), "3 أقسام");
  assert.equal(SOURCE_OUTPUTS_AR.sections(13), "13 قسماً");
  assert.equal(SOURCE_OUTPUTS_AR.threads(1), "الخيوط — خيط واحد");
  assert.equal(SOURCE_OUTPUTS_AR.threads(7), "الخيوط — 7 خيوط");
  assert.equal(SOURCE_OUTPUTS_AR.threads(12), "الخيوط — 12 خيطاً");
});
