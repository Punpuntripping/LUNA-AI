/// <reference types="node" />
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { citedSourceFiles, type AngleMapSummary, type FileRefRow, type WorkspaceItemKind } from "@contracts";

import type { ArtifactInfo, ArtifactInfoMap } from "@/chat/use-workspace-lookup";

import {
  citedThreadCount,
  fileRefSourceIds,
  openableCitedFiles,
  sourceButtonIds,
  sourceButtonLabel,
  sourceKindLabel,
  viewableArtifacts,
} from "../sources-model";

function card(kind: WorkspaceItemKind, extra: Partial<ArtifactInfo> = {}): ArtifactInfo {
  return { kind, title: "", wiSeq: null, citesFiles: false, ...extra };
}

const INFO: ArtifactInfoMap = new Map<string, ArtifactInfo>([
  ["deep", card("agent_search", { subtype: "legal_synthesis", title: "الشفعة", wiSeq: 4, citesFiles: true })],
  ["quick", card("agent_search", { title: "بحث سريع", wiSeq: 5 })],
  ["merged", card("agent_search", { subtype: "extended_synthesis", title: "الجواب المدمج", wiSeq: 9 })],
  ["draft", card("agent_writing", { subtype: "memo", title: "مذكرة", wiSeq: 6 })],
  ["pins", card("pinned_texts", { subtype: "pinned_texts", wiSeq: 7 })],
  ["memo", card("note", { subtype: "memo", wiSeq: 8 })],
  ["file3", card("attachment", { title: "الحكم", wiSeq: 3 })],
  ["file2", card("attachment", { title: "العقد", wiSeq: 2 })],
]);

function refRow(wi: number, section: number | null, extra: Partial<FileRefRow> = {}): FileRefRow {
  return {
    n: 1,
    ref_id: section == null ? `F${wi}` : `F${wi}.S${section}`,
    wi_seq: wi,
    section_seq: section,
    page_from: null,
    page_to: null,
    doc_title: `ملف ${wi}`,
    what: "",
    owner: "",
    brought_by: "",
    available: true,
    ...extra,
  };
}

function map(id: string, docs: { item_id: string; wi_seq: number | null }[], angles: number) {
  return {
    map_id: id,
    documents: docs.map((d, i) => ({ index: i + 1, title: "", doc_type: null, ...d })),
    angle_count: angles,
  } satisfies Pick<AngleMapSummary, "map_id" | "documents" | "angle_count">;
}

describe("sourceButtonIds (orderSourceIds + what the sheet opens)", () => {
  test("outputs only: pinned texts / notes leave the button, «البحث الشامل» first", () => {
    assert.deepEqual(sourceButtonIds(["deep", "pins"], ["merged", "memo"], INFO), ["merged", "deep"]);
    assert.deepEqual(sourceButtonIds(["pins", "quick"], null, INFO), ["quick"]);
  });

  test("own outputs before the earlier ones the reply leans on, no repeats", () => {
    assert.deepEqual(sourceButtonIds(["draft"], ["deep", "draft"], INFO), ["draft", "deep"]);
  });

  test("nothing while the conversation's cards are loading (no 2 → 1 jump)", () => {
    assert.deepEqual(sourceButtonIds(["deep", "pins"], null, null), []);
  });

  test("a reply with no output: no button on the app (the sheet cannot open a memo) — today's state, Q1", () => {
    assert.deepEqual(sourceButtonIds(["memo", "pins"], null, INFO), []);
    assert.deepEqual(sourceButtonIds(null, undefined, INFO), []);
  });

  test("an id the list does not know yet is left out", () => {
    assert.deepEqual(sourceButtonIds(["new", "deep"], null, INFO), ["deep"]);
  });

  test("viewableArtifacts keeps order and drops what the sheet cannot show", () => {
    assert.deepEqual(viewableArtifacts(["memo", "draft", "file3", "deep"], INFO), ["draft", "deep"]);
    assert.deepEqual(viewableArtifacts(["deep"], null), []);
  });
});

describe("fileRefSourceIds", () => {
  test("only listed reports whose body cites a file are asked for file refs", () => {
    assert.deepEqual(fileRefSourceIds(["merged", "deep", "quick", "draft"], INFO), ["deep"]);
    assert.deepEqual(fileRefSourceIds(["deep"], null), []);
  });
});

describe("labels («بحث عميق», owner 2026-12-13)", () => {
  test("the button always names the FIRST output with its article — never «افتح المصادر (n)»", () => {
    assert.equal(sourceButtonLabel(["deep"], INFO), "افتح البحث العميق");
    assert.equal(sourceButtonLabel(["merged"], INFO), "افتح البحث الشامل");
    assert.equal(sourceButtonLabel(["quick"], INFO), "افتح نتيجة البحث");
    assert.equal(sourceButtonLabel(["unknown"], INFO), "افتح المصدر");
    assert.equal(sourceButtonLabel(["merged", "deep", "draft"], INFO), "افتح البحث الشامل");
    assert.equal(sourceButtonLabel(["deep", "draft"], INFO), "افتح البحث العميق");
  });

  test("row kind labels (web sourceKindLabel): every draft is «مسودة»", () => {
    assert.equal(sourceKindLabel(INFO.get("merged")), "بحث شامل");
    assert.equal(sourceKindLabel(INFO.get("deep")), "بحث عميق");
    assert.equal(sourceKindLabel(INFO.get("quick")), "نتيجة البحث");
    assert.equal(sourceKindLabel(INFO.get("draft")), "مسودة");
    assert.equal(sourceKindLabel(card("agent_search", { subtype: "brand_new" })), "نتيجة البحث");
    assert.equal(sourceKindLabel(INFO.get("pins")), "نصوص مثبّتة");
    assert.equal(sourceKindLabel(undefined), "");
  });
});

describe("«من مستنداتك» rows", () => {
  test("cited files tie to their attachment card by WI number; a file with no card drops", () => {
    const files = citedSourceFiles([[refRow(3, 7), refRow(3, 9), refRow(11, null)], [refRow(2, null)]]);
    assert.deepEqual(openableCitedFiles(files, INFO), [
      { wi_seq: 3, doc_title: "ملف 3", section_count: 2, itemId: "file3" },
      { wi_seq: 2, doc_title: "ملف 2", section_count: 0, itemId: "file2" },
    ]);
    assert.deepEqual(openableCitedFiles(files, null), []);
    assert.deepEqual(openableCitedFiles([], INFO), []);
  });
});

describe("citedThreadCount («الخيوط — n خيوط»)", () => {
  const files = [
    { wi_seq: 3, itemId: "file3" },
    { wi_seq: 2, itemId: "file2" },
  ];

  test("angles of the maps that cover a cited file; a map two files share counts once", () => {
    const maps = [
      map("m1", [{ item_id: "file3", wi_seq: 3 }, { item_id: "file2", wi_seq: 2 }], 7),
      map("m2", [{ item_id: "other", wi_seq: 12 }], 4),
    ];
    assert.equal(citedThreadCount(files, maps), 7);
  });

  test("matched by attachment id or by WI number", () => {
    assert.equal(citedThreadCount(files, [map("m1", [{ item_id: "file2", wi_seq: null }], 3)]), 3);
    assert.equal(citedThreadCount(files, [map("m1", [{ item_id: "copy", wi_seq: 3 }], 5)]), 5);
    assert.equal(
      citedThreadCount(files, [map("a", [{ item_id: "file3", wi_seq: 3 }], 2), map("b", [{ item_id: "file2", wi_seq: 2 }], 3)]),
      5,
    );
  });

  test("no row: no cited file, no map (a plan without «الخيوط»), or a bad count", () => {
    assert.equal(citedThreadCount([], [map("m1", [{ item_id: "file3", wi_seq: 3 }], 7)]), 0);
    assert.equal(citedThreadCount(files, []), 0);
    assert.equal(citedThreadCount(files, [map("m1", [{ item_id: "file3", wi_seq: 3 }], -1)]), 0);
  });
});
